"""The method registry and the dispatch onto the M2Da services (M2Db-1).

`session.py` (task 5) decides whether a frame may be served. This layer decides what it *means* --
and it is where the last three of the ten transport error codes are produced, so the suite is
organized around the error table of `docs/assessor-workbench-protocol.md` section 4.1 and its
response-class table in section 4, not around the implementation's functions.

Five properties are asserted throughout, because each is a way this layer can be wrong while every
individual case still looks right:

* **Verbatim, and against the service called directly.** Each method's frame is compared with what
  the M2Da service returns when called on its own, in the same workspace. A reshaping, a sort, a
  dropped key or a "convenient" derived field fails that comparison; a test asserting only "some
  data is present" would not.
* **Exactly one service call per method.** Spies are installed on *all five* service attributes at
  once, so the claim is not merely "the expected one ran" but "no other one did" -- which is what
  makes "no assessment logic in the protocol package" checkable rather than asserted.
* **The service is reached through the module attribute.** Every spy here is a `monkeypatch.setattr`
  on the module, so a registry that had captured bound functions at import time would make this whole
  suite silently test a different program. That is the defect the M2Da convention exists to prevent,
  and it is load-bearing for the `WorkbenchError` parity case below.
* **A failure of the assessment is never a failure of the transport.** `Result(ok=False)` and a
  raised `WorkbenchError` both arrive as *successful* frames carrying a failed result -- the second
  asserted to equal what the CLI reports for the very same fault, so the two front ends cannot drift
  into two opinions about one event.
* **Every frame this layer emits validates against the committed response envelope.** A hand-built
  frame no schema ever sees is exactly how two implementations drift.
"""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from typing import Any, Optional

import pytest
from jsonschema import Draft202012Validator

from tools.assessment.tests import _epb_selection
from tools.assessment.tests._protocol_fixtures import (
    ACTOR,
    SCHEMAS_DIR,
    validator_for,
)
from tools.assessment.tests._wheel_inventory import EXPECTED_PROTOCOL_MODULES, REQUIRED_MODULES
from tools.assessment.workbench import intake_service, plan_service, scope_service, workspace
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError
from tools.assessment.workbench.protocol import dispatch, session

#: The raw-mode profile whose selected facts need no ARXML resolution -- the same one the CLI plan
#: suite builds against.
PROFILE_NAME = "g0-chat-only"

#: A fixed instant, so a build is reproducible without stubbing a clock.
DETECTED_AT = "2026-07-30T09:00:00Z"

#: The v1.0 read-only surface, restated here rather than imported from the implementation: a suite
#: that took the registry's word for what the registry contains would prove only self-consistency.
#: `session.initialize` is deliberately absent -- it dispatches onto no application service.
V1_READ_ONLY_METHODS = (
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)

#: Which M2Da service each method must reach, as `(module, attribute)`. This is the parity contract
#: of `docs/assessor-workbench-protocol.md` section 3, written down independently of the registry.
EXPECTED_SERVICES = {
    "workspace.show": (workspace, "open_workspace"),
    "workspace.validate": (workspace, "validate_workspace"),
    "intake.show": (intake_service, "get_profile_view"),
    "scope.show": (scope_service, "get_scope_view"),
    "plan.show": (plan_service, "get_plan_review_view"),
}

#: Every M2Da service the protocol may reach at all. Spied on together, so "exactly one" is a claim
#: about all five rather than about the one under test.
ALL_SERVICE_ATTRIBUTES = tuple(sorted(EXPECTED_SERVICES.values(), key=lambda pair: pair[1]))

#: The seven mutating methods M2Dc adds. None is reachable in v1.0.
FUTURE_METHODS = (
    "workspace.init",
    "workspace.repair",
    "intake.import-profile",
    "intake.import-reference",
    "plan.build",
    "plan.review.confirm",
    "plan.freeze",
)

#: The CLI verb each read-only method mirrors, for the structural-parity comparison.
CLI_ARGV = {
    "workspace.show": ("workspace", "show"),
    "workspace.validate": ("workspace", "validate"),
    "intake.show": ("intake", "show"),
    "scope.show": ("scope", "show"),
    "plan.show": ("plan", "review"),
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def call(method: str, params: Optional[dict[str, Any]] = None, id_: str = "1") -> session.Call:
    return session.Call(id=id_, method=method, params={} if params is None else params)


class _ServiceSpy:
    """Records every call and returns a canned `Result`, or raises a canned exception.

    The same shape M2Da's own CLI suites use (`_cli_runs.py:_ServiceSpy`), so a reader moving
    between the two front ends meets one idea rather than two.
    """

    def __init__(self, result: Any = None, raises: Optional[BaseException] = None) -> None:
        self.result = Result.success({"spied": True}) if result is None else result
        self.raises = raises
        self.calls: list = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


def spy_on_every_service(monkeypatch) -> dict[str, _ServiceSpy]:
    """Replace all five M2Da service functions with spies, keyed by attribute name."""
    spies: dict[str, _ServiceSpy] = {}
    for module, attribute in ALL_SERVICE_ATTRIBUTES:
        spy = _ServiceSpy()
        monkeypatch.setattr(module, attribute, spy)
        spies[attribute] = spy
    return spies


def listing(root: Path) -> list:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def fingerprint(root: Path) -> tuple:
    """Everything a read must leave untouched: the whole tree, its bytes, and its mtimes.

    The mtimes matter as much as the bytes: a service that rewrote a file with identical content
    would still have written, and `workspace.validate` promises it never does.
    """
    files = tuple(
        (str(path.relative_to(root)), path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    )
    return (listing(root), files)


def assert_error(
    response: dict[str, Any],
    code: str,
    id_: Optional[str],
    validator: Draft202012Validator,
) -> dict[str, Any]:
    """One refusal, checked as a whole frame: the code, the correlation id, and conformance to the
    committed envelope. Asserting the code alone would let a malformed frame carrying the right code
    pass."""
    validator.validate(response)
    assert response["protocol"] == session.PROTOCOL_TOKEN
    assert response["id"] == id_
    assert response["error"]["code"] == code
    assert response["error"]["message"]
    assert "result" not in response
    return response


# --------------------------------------------------------------------------
# Fixtures: one real workspace per module, copied per test
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def built_source(
    tmp_path_factory, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
) -> Path:
    """A workspace with the profile and reference material imported and the bundle built.

    Built rather than merely initialized so that all five methods have something real to answer:
    `plan.show` on a workspace with no bundle would be an ordinary `ok: false`, which is a case worth
    having but a poor one to prove "the result reaches the client verbatim" against.
    """
    root = tmp_path_factory.mktemp("dispatch-built") / "ws"
    assert workspace.init_workspace(root, actor=ACTOR).ok
    assert intake_service.import_profile(
        root, _epb_selection.load_profile(PROFILE_NAME), actor=ACTOR
    ).ok
    imported = intake_service.import_reference_material(
        root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        actor=ACTOR,
    )
    assert imported.ok, imported.to_json()
    built = plan_service.build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)
    assert built.ok, built.to_json()
    return root


@pytest.fixture()
def built(built_source, tmp_path) -> Path:
    root = tmp_path / "ws"
    shutil.copytree(built_source, root)
    return root


# --------------------------------------------------------------------------
# The registry itself
# --------------------------------------------------------------------------


def test_the_registry_is_exactly_the_v1_read_only_surface():
    assert tuple(dispatch.REGISTRY) == V1_READ_ONLY_METHODS
    assert dispatch.Dispatcher().methods == V1_READ_ONLY_METHODS


def test_session_initialize_is_not_in_the_registry():
    """It dispatches onto no application service and `session.py` answers it itself. Its absence is
    also why it is absent from the advertised capability list: a client cannot discover the method it
    must already have called in order to discover anything."""
    assert session.SESSION_INITIALIZE not in dispatch.REGISTRY
    assert session.SESSION_INITIALIZE not in dispatch.Dispatcher().methods


def test_the_capability_list_is_the_registrys_keys_and_not_a_second_literal():
    """Extensibility rules 2 and 6: the method surface is named in exactly one place. A dispatcher
    given a sixth row advertises six -- so task 7's wiring has a single source of truth."""
    grown = dict(dispatch.REGISTRY)
    grown["plan.freeze"] = dispatch.REGISTRY["plan.show"]

    assert dispatch.Dispatcher(grown).methods == (*V1_READ_ONLY_METHODS, "plan.freeze")


def test_every_registry_row_names_its_documented_service():
    for name, (module, attribute) in EXPECTED_SERVICES.items():
        row = dispatch.REGISTRY[name]
        assert row.module is module
        assert row.function == attribute
        assert row.service is getattr(module, attribute)


def test_every_registry_row_names_schemas_that_exist_and_belong_to_it():
    """A row pointing at a schema that does not exist is a defect in this server that must surface
    at test time, not as a validation that silently passes."""
    for name, row in dispatch.REGISTRY.items():
        stem = name.replace(".", "-")
        assert row.params_schema == f"method-{stem}-params"
        assert row.result_schema == f"method-{stem}-result"
        assert session.load_schema(row.params_schema)["$id"].endswith(f"{row.params_schema}:v1")
        assert session.load_schema(row.result_schema)["$id"].endswith(f"{row.result_schema}:v1")


def test_the_service_is_resolved_through_the_module_attribute_not_captured_at_import(monkeypatch):
    """M2Da's own convention, and load-bearing here: a registry holding bound functions would look
    identical and make every spy in this suite silently test a different program."""
    spy = _ServiceSpy()
    monkeypatch.setattr(scope_service, "get_scope_view", spy)

    assert dispatch.REGISTRY["scope.show"].service is spy


def test_the_dispatch_module_is_declared_in_the_packaging_inventory():
    module = "tools/assessment/workbench/protocol/dispatch.py"
    assert module in EXPECTED_PROTOCOL_MODULES
    assert module in REQUIRED_MODULES


# --------------------------------------------------------------------------
# Each method calls exactly one service and returns its `Result` verbatim
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_each_method_returns_the_services_own_result_verbatim(method, built, response_validator):
    module, attribute = EXPECTED_SERVICES[method]
    direct = getattr(module, attribute)(built).to_json()

    response = dispatch.Dispatcher().dispatch(call(method, {"root": str(built)}, id_="7"))

    response_validator.validate(response)
    assert response["protocol"] == session.PROTOCOL_TOKEN
    assert response["id"] == "7"
    assert "error" not in response
    assert response["result"] == direct


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_each_method_calls_exactly_one_service_function(method, monkeypatch):
    spies = spy_on_every_service(monkeypatch)
    _, expected = EXPECTED_SERVICES[method]

    dispatch.Dispatcher().dispatch(call(method, {"root": "/srv/assessments/ws-0001"}))

    assert [name for name, spy in spies.items() if spy.calls] == [expected]
    assert spies[expected].calls == [((), {"root": "/srv/assessments/ws-0001"})]


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_each_methods_result_validates_against_its_own_declared_result_schema(method, built):
    """The registry's `result_schema` is the per-method half of extensibility rule 2, and this is
    what binds it to something real: a row naming a schema its method's output does not satisfy is a
    contract nobody is holding to."""
    response = dispatch.Dispatcher().dispatch(call(method, {"root": str(built)}))

    validator_for(dispatch.REGISTRY[method].result_schema).validate(response["result"])


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_each_method_matches_what_the_cli_reports_for_the_same_workspace(method, built, capsys):
    """Structural parity, method by method: the CLI prints indented key-sorted JSON, so the claim is
    `response["result"] == json.loads(cli stdout)`, never byte equality."""
    response = dispatch.Dispatcher().dispatch(call(method, {"root": str(built)}))

    cli_main.main([*CLI_ARGV[method], "--workspace", str(built), "--format", "json"])

    assert response["result"] == json.loads(capsys.readouterr().out)


# --------------------------------------------------------------------------
# `method-unknown`
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", FUTURE_METHODS)
def test_every_future_mutating_method_is_unknown(method, response_validator):
    """None of M2Dc's seven is reachable in v1.0. Named explicitly rather than covered by a
    "some unknown name" case, because each is a name a client will really send once M2Dc ships and
    each must be refused *now* in the way the contract promises."""
    response = dispatch.Dispatcher().dispatch(call(method, {"root": "/srv/ws"}, id_="9"))

    assert_error(response, "method-unknown", "9", response_validator)
    assert method in response["error"]["message"]


def test_no_mutating_service_is_reachable_through_any_registry_row(monkeypatch):
    """The other half of the same claim: not one of the seven is *behind* a method under a different
    name. A registry row pointing at `freeze_plan` would satisfy the name check above and still put a
    state transition on a read-only surface."""
    mutating = {
        "init_workspace",
        "repair_workspace",
        "import_profile",
        "import_reference_material",
        "build_plan",
        "review_plan",
        "freeze_plan",
    }

    assert {row.function for row in dispatch.REGISTRY.values()} & mutating == set()


def test_plan_review_the_old_name_is_itself_unknown(response_validator):
    """The read-only plan view is `plan.show`, so it cannot collide with the future
    `plan.review.confirm`. `plan.review` answering anything would mean the rename half-landed."""
    response = dispatch.Dispatcher().dispatch(call("plan.review", {"root": "/srv/ws"}))

    assert_error(response, "method-unknown", "1", response_validator)


@pytest.mark.parametrize(
    "method", ["", "workspace.Show", "workspace.show ", "session.initialize", "plan"]
)
def test_a_near_miss_method_name_is_unknown_rather_than_helpfully_corrected(
    method, response_validator
):
    """A dispatcher that trimmed, lower-cased or prefix-matched would make the method surface larger
    than the frozen contract says it is, and differently larger in each implementation."""
    response = dispatch.Dispatcher().dispatch(call(method, {"root": "/srv/ws"}))

    assert_error(response, "method-unknown", "1", response_validator)


def test_an_unknown_method_reaches_no_service_at_all(monkeypatch):
    spies = spy_on_every_service(monkeypatch)

    dispatch.Dispatcher().dispatch(call("plan.freeze", {"root": "/srv/ws"}))

    assert [name for name, spy in spies.items() if spy.calls] == []


def test_an_unknown_method_name_is_not_quoted_back_unbounded(response_validator):
    """A frame is untrusted input of unbounded size; a diagnostic that echoed all of it would put
    arbitrary content into one frame and into the server's log."""
    response = dispatch.Dispatcher().dispatch(call("x" * 10_000, {"root": "/srv/ws"}))

    assert_error(response, "method-unknown", "1", response_validator)
    assert len(response["error"]["message"]) <= session.MAX_MESSAGE_CHARS


# --------------------------------------------------------------------------
# `params-invalid`
# --------------------------------------------------------------------------


PARAMS_INVALID_CASES = {
    "missing-root": {},
    "root-not-a-string": {"root": 7},
    "root-null": {"root": None},
    "root-empty-string": {"root": ""},
    "unknown-key": {"root": "/srv/ws", "profile_id": "p-1"},
    "root-is-an-object": {"root": {"path": "/srv/ws"}},
}


@pytest.mark.parametrize("case", sorted(PARAMS_INVALID_CASES))
@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_params_that_fail_the_methods_own_schema_are_params_invalid(
    method, case, monkeypatch, response_validator
):
    spies = spy_on_every_service(monkeypatch)

    response = dispatch.Dispatcher().dispatch(call(method, PARAMS_INVALID_CASES[case], id_="3"))

    assert_error(response, "params-invalid", "3", response_validator)
    # The service is never reached: a refused frame runs no assessment code.
    assert [name for name, spy in spies.items() if spy.calls] == []


def test_the_params_check_is_the_methods_own_committed_schema(built):
    """Whichever way the implementation happens to spell the check, a params object the frozen schema
    accepts must not be refused, and one it rejects must not be served."""
    validator = validator_for("method-scope-show-params")
    corpus = [{"root": str(built)}, *PARAMS_INVALID_CASES.values()]

    for params in corpus:
        response = dispatch.Dispatcher().dispatch(call("scope.show", params))
        refused = response.get("error", {}).get("code") == "params-invalid"
        assert refused == (not validator.is_valid(params)), params

    # Non-vacuous: the corpus really does contain both verdicts.
    assert any(validator.is_valid(params) for params in corpus)
    assert any(not validator.is_valid(params) for params in corpus)


def test_the_params_message_names_where_the_violation_is(response_validator):
    response = dispatch.Dispatcher().dispatch(call("scope.show", {"root": 7}))

    assert_error(response, "params-invalid", "1", response_validator)
    assert "$.root" in response["error"]["message"]


def test_the_params_message_is_bounded(response_validator):
    """A validator's message embeds the value it rejected, and params are untrusted input of
    unbounded size: without the cap, a client sending a 100 000-character key would be answered with
    a 100 000-character diagnostic -- in one frame, and in the server's stderr log."""
    response = dispatch.Dispatcher().dispatch(
        call("scope.show", {"root": "/srv/ws", "note": "x" * 100_000})
    )

    assert_error(response, "params-invalid", "1", response_validator)
    assert len(response["error"]["message"]) <= session.MAX_MESSAGE_CHARS


# --------------------------------------------------------------------------
# Response classes: a failed assessment is not a failed transport
# --------------------------------------------------------------------------


def test_a_failed_result_is_delivered_as_a_success_frame(monkeypatch, response_validator):
    """`ok: false` is a legitimate answer about the assessment -- the CLI's exit 1 -- and a client
    must not treat it as a failure of the call."""
    failed = Result.failure(Issue(code="profile-not-imported", message="no profile yet"))
    monkeypatch.setattr(scope_service, "get_scope_view", _ServiceSpy(failed))

    response = dispatch.Dispatcher().dispatch(call("scope.show", {"root": "/srv/ws"}, id_="4"))

    response_validator.validate(response)
    assert "error" not in response
    assert response["id"] == "4"
    assert response["result"] == failed.to_json()
    assert response["result"]["ok"] is False


@pytest.mark.parametrize("method", ["scope.show", "plan.show"])
def test_a_failed_result_reaches_the_client_from_a_real_service(method, built, response_validator):
    """The same claim without a spy: a workspace with no profile and no bundle answers with issues,
    and those issues arrive in a *successful* frame.

    Driven through two methods rather than one because they refuse for different reasons -- there is
    no profile to resolve scope against, and no frozen bundle to review -- and a `ok: false` path
    proven for one service is not proven for the other.
    """
    empty = Path(str(built) + f"-empty-{method.split('.')[0]}")
    assert workspace.init_workspace(empty, actor=ACTOR).ok

    response = dispatch.Dispatcher().dispatch(call(method, {"root": str(empty)}))

    response_validator.validate(response)
    assert "error" not in response
    assert response["result"]["ok"] is False
    assert response["result"]["issues"]


def test_a_workbench_error_is_converted_with_as_result_and_is_not_an_internal_error(
    monkeypatch, response_validator
):
    """The exact precedent is `cli/main.py:_invoke`'s `return exc.as_result()`. A protocol calling
    this `internal-error` would be a second, contradictory opinion about one event, and would hide an
    ordinary refusal behind a transport fault."""
    raised = WorkbenchError(code="workspace-not-found", message="no workspace at /srv/ws")
    monkeypatch.setattr(workspace, "open_workspace", _ServiceSpy(raises=raised))

    response = dispatch.Dispatcher().dispatch(call("workspace.show", {"root": "/srv/ws"}, id_="5"))

    response_validator.validate(response)
    assert "error" not in response
    assert response["result"] == raised.as_result().to_json()
    assert response["result"]["ok"] is False
    assert [issue["code"] for issue in response["result"]["issues"]] == ["workspace-not-found"]


def test_a_workbench_error_reaches_the_client_exactly_as_the_cli_reports_it(
    monkeypatch, capsys, tmp_path
):
    """Both front ends, one fault, one answer. Only possible to assert because both reach the service
    through the module attribute -- one spy really is the function both call."""
    raised = WorkbenchError(code="workspace-invalid", message="manifest is unreadable")
    monkeypatch.setattr(workspace, "open_workspace", _ServiceSpy(raises=raised))

    response = dispatch.Dispatcher().dispatch(call("workspace.show", {"root": str(tmp_path)}))
    exit_code = cli_main.main(
        ["workspace", "show", "--workspace", str(tmp_path), "--format", "json"]
    )

    assert response["result"] == json.loads(capsys.readouterr().out)
    # The CLI's exit 1 -- a reportable failure -- not its exit 3. The protocol's counterpart is a
    # *successful* frame carrying that failed result, which is the whole point of the comparison.
    assert exit_code == cli_main.EXIT_ISSUE


def test_an_unexpected_exception_is_internal_error_with_a_sanitized_message(
    monkeypatch, response_validator
):
    stderr = io.StringIO()
    monkeypatch.setattr(
        plan_service,
        "get_plan_review_view",
        _ServiceSpy(raises=ZeroDivisionError("secret detail /home/assessor/private")),
    )

    response = dispatch.Dispatcher(stderr=stderr).dispatch(
        call("plan.show", {"root": "/srv/ws"}, id_="6")
    )

    assert_error(response, "internal-error", "6", response_validator)
    assert response["error"]["message"] == dispatch.INTERNAL_ERROR_MESSAGE
    # The exception's own text never reaches the wire; the traceback reaches stderr and only stderr.
    assert "secret detail" not in json.dumps(response)
    assert "ZeroDivisionError" in stderr.getvalue()
    assert "secret detail" in stderr.getvalue()


def test_a_service_returning_something_other_than_a_result_is_an_internal_error(
    monkeypatch, response_validator
):
    """A wiring bug in this server, not a workspace issue. Pretending otherwise would hand a client
    a code it might try to act on."""
    stderr = io.StringIO()
    monkeypatch.setattr(scope_service, "get_scope_view", _ServiceSpy({"ok": True}))

    response = dispatch.Dispatcher(stderr=stderr).dispatch(call("scope.show", {"root": "/srv/ws"}))

    assert_error(response, "internal-error", "1", response_validator)
    assert "expected a Result" in stderr.getvalue()


def test_a_keyboard_interrupt_is_not_swallowed_as_an_internal_error(monkeypatch):
    """`internal-error` is for an exception this server did not anticipate, not for the operator
    asking it to stop. A `BaseException` caught here would make Ctrl-C answer a frame and continue."""
    monkeypatch.setattr(scope_service, "get_scope_view", _ServiceSpy(raises=KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        dispatch.Dispatcher(stderr=io.StringIO()).dispatch(call("scope.show", {"root": "/srv/ws"}))


def test_the_traceback_goes_to_stderr_and_never_to_stdout(monkeypatch, capsys):
    monkeypatch.setattr(scope_service, "get_scope_view", _ServiceSpy(raises=RuntimeError("boom")))

    dispatch.Dispatcher().dispatch(call("scope.show", {"root": "/srv/ws"}))

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "RuntimeError: boom" in captured.err


def test_a_dispatcher_keeps_serving_after_an_internal_error(monkeypatch, built):
    """One failed request is not a failed session -- the contract says a session survives a refusal,
    and an unexpected exception is the refusal most likely to have left something behind."""
    dispatcher = dispatch.Dispatcher(stderr=io.StringIO())
    broken = _ServiceSpy(raises=RuntimeError("boom"))
    monkeypatch.setattr(scope_service, "get_scope_view", broken)

    first = dispatcher.dispatch(call("scope.show", {"root": str(built)}, id_="1"))
    monkeypatch.undo()
    second = dispatcher.dispatch(call("scope.show", {"root": str(built)}, id_="2"))

    assert first["error"]["code"] == "internal-error"
    assert second["result"]["ok"] is True


# --------------------------------------------------------------------------
# The read-only guarantee
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_every_v1_method_leaves_the_workspace_byte_identical(method, built):
    """`workspace.validate` and `plan.show` are the two the contract marks **never**/**no** writes,
    but the whole v1.0 surface is read-only, so the snapshot is taken for all five. The comparison is
    the entire tree -- names, bytes and mtimes -- because a lock file appearing, an audit line being
    appended or a manifest being rewritten with identical content are all writes."""
    before = fingerprint(built)

    response = dispatch.Dispatcher().dispatch(call(method, {"root": str(built)}))

    assert "error" not in response
    assert fingerprint(built) == before


def test_a_refused_request_writes_nothing_either(built):
    dispatcher = dispatch.Dispatcher(stderr=io.StringIO())
    before = fingerprint(built)

    dispatcher.dispatch(call("plan.freeze", {"root": str(built), "actor": ACTOR}))
    dispatcher.dispatch(call("workspace.show", {}))

    assert fingerprint(built) == before


# --------------------------------------------------------------------------
# The closed error-code set
# --------------------------------------------------------------------------


def test_every_error_code_this_layer_produces_is_in_the_contracts_closed_set():
    """The codes the implementation can emit and the codes the frozen schema allows are one set. A
    code spelled only in the implementation is a frame no conforming client can classify."""
    error_schema = json.loads(
        (SCHEMAS_DIR / "protocol-error.schema.json").read_text(encoding="utf-8")
    )
    allowed = set(error_schema["properties"]["code"]["enum"])

    assert set(dispatch.DISPATCH_ERROR_CODES) <= allowed
    # Together with framing's two and the session layer's six, this layer's three complete the set --
    # no code in the contract is unreachable, and none reachable is outside it.
    from tools.assessment.workbench.protocol import framing

    produced = (
        set(framing.WIRE_CODES_BY_REASON.values())
        | set(session.SESSION_ERROR_CODES)
        | set(dispatch.DISPATCH_ERROR_CODES)
    )
    assert produced == allowed


def test_the_three_codes_this_layer_owns_are_exactly_its_own():
    """`params-invalid` is shared with the session layer on purpose -- one rule, one code -- and the
    other two are produced nowhere else."""
    assert dispatch.PARAMS_INVALID is session.PARAMS_INVALID
    assert {dispatch.METHOD_UNKNOWN, dispatch.INTERNAL_ERROR} & set(
        session.SESSION_ERROR_CODES
    ) == set()
