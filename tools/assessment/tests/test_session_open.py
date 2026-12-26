"""`session open --confirm`, the freezing transition.

Opening is the session's counterpart of `plan freeze`: after it, the participant register, the
developer declarations and the plan binding are immutable, and recording may begin. Two things about
it are ordering decisions rather than implementation details, and most of this module is about them.

**`status == "open"` is checked first**, before every other condition. An open session's status is
never `declaring`, so any other ordering would make the idempotent branch unreachable, and a script
that opens twice must not fail the second time. The one thing ahead of it, from M3A-2b's Task 13, is
`closed`: a closed session is not open either, so it would otherwise fall through into the ordinary
checks and "closing is terminal" would be documentation rather than behavior.

**`--confirm` is checked last.** An assessor who confirmed an unopenable session is told what is
actually wrong with it, not that they forgot a flag.

The completeness check reads the **bound plan of record** to learn which instruction sets the
operator will need -- one declaration per distinct `developer_instructions_ref` among its test
cases -- rather than trusting the operator to have declared the right ones.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    declaration_service,
    participant_register,
    participant_service,
    session_close_service,
    session_manifest,
    session_service,
)
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor-1"

REFS = (
    "docs/dev/edit-requirements.md",
    "docs/dev/generate-implementation.md",
    "docs/dev/run-tests.md",
)


def _plan_with_refs(*refs: str) -> dict:
    """An `assessment_plan`-shaped artifact whose test cases name `refs`.

    Only the field the completeness check reads is populated: this is a bundle fixture, not a plan
    the planner produced, and inventing the rest would assert agreement with a builder this test has
    nothing to say about.
    """
    return {
        "test_cases": [
            {"id": f"tc-{index}", "developer_instructions_ref": ref}
            for index, ref in enumerate(refs, 1)
        ]
    }


def _session_bound_to(tmp_path: Path, plan) -> Path:
    """A session bound to a bundle whose `assessment_plan` is exactly `plan`.

    Takes the artifact whole rather than only its refs, because the shape guards below bind to
    bundles that are not plan-shaped at all -- a JSON array, a bare string -- which is precisely the
    content `read_bound_artifact` verifies and does not schema-check.
    """
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source, artifact_contents={"assessment_plan": plan})
    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    assert result.ok, result.to_json()
    return tmp_path / "session"


def _session(tmp_path: Path, *refs: str) -> Path:
    return _session_bound_to(tmp_path, _plan_with_refs(*refs))


def _participant(identifier: str = "op-1", roles=("operator",)) -> dict:
    return {
        "id": identifier,
        "name": "Alex Operator",
        "organization": "Independent Assessors Ltd",
        "roles": list(roles),
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": True,
            "relationship_to_sut": "none",
        },
    }


def _file(tmp_path: Path, name: str) -> Path:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    path = incoming / name
    path.write_bytes(f"# {name}\n".encode())
    return path


def _declare_all(root: Path, tmp_path: Path, *refs: str) -> None:
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )
    for ref in refs:
        declaration_service.declare(
            root,
            kind="developer-instructions",
            ref=ref,
            file=_file(tmp_path, Path(ref).name),
            actor=ACTOR,
        )


def _ready(tmp_path: Path, *refs: str) -> Path:
    root = _session(tmp_path, *refs)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    _declare_all(root, tmp_path, *refs)
    return root


def _status(root: Path) -> str:
    return session_manifest._load_layout(root).status


def _audit_lines(root: Path) -> list:
    # Through the shared helper, which frames the file exactly as `audit.read_audit_log` does: this
    # module compares *line counts*, which is the assertion `read_text(...).splitlines()` would get
    # wrong first -- it breaks on characters that do not end a JSON-Lines record.
    return _workbench_fixtures.read_audit_log_lines(root)


# --------------------------------------------------------------------------
# The success path
# --------------------------------------------------------------------------


def test_a_complete_session_opens(tmp_path):
    root = _ready(tmp_path, *REFS)

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["opened"] is True
    assert result.data["idempotent"] is False
    assert result.data["session"]["status"] == "open"


def test_the_audit_entry_records_what_was_frozen(tmp_path):
    root = _ready(tmp_path, *REFS)

    session_service.open_session(root, actor="assessor-opener", confirmed=True)

    event = json.loads(_audit_lines(root)[-1])
    assert event["event_type"] == "session-opened"
    assert event["actor"] == "assessor-opener"
    assert event["detail"]["participant_count"] == 1
    assert sorted(event["detail"]["declared_kinds"]) == sorted(
        ["configuration-baseline"] + [f"developer-instructions:{ref}" for ref in REFS]
    )


def test_a_plan_with_no_test_cases_needs_only_a_baseline(tmp_path):
    # A real state -- a scope that resolved to nothing applicable -- not an error.
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()


@pytest.mark.parametrize("roles", [("operator",), ("reviewer",), ("developer",), ("approver",)])
def test_one_participant_of_any_single_role_opens(tmp_path, roles):
    # `register-incomplete` fires only on an empty or absent register. No role is required, because
    # no record yet exists whose role requirement could be stated -- and the register is frozen
    # here, so a requirement guessed now could not be relaxed later.
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(roles=roles), actor=ACTOR)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()


# --------------------------------------------------------------------------
# Idempotence, and the ordering that makes it reachable
# --------------------------------------------------------------------------


def test_opening_twice_is_an_idempotent_success(tmp_path):
    root = _ready(tmp_path, *REFS)
    session_service.open_session(root, actor=ACTOR, confirmed=True)
    lines_before = len(_audit_lines(root))

    again = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert again.ok, again.to_json()
    assert again.data["idempotent"] is True
    assert len(_audit_lines(root)) == lines_before


def test_an_open_session_missing_a_declaration_is_still_idempotent(tmp_path):
    # `status == "open"` is checked first. Deleting a declaration out of band is the only way an
    # open session can lack one -- check 5 ran before it opened -- and the answer must still be the
    # idempotent success, not a complaint about a state the session already passed through.
    root = _ready(tmp_path, *REFS)
    session_service.open_session(root, actor=ACTOR, confirmed=True)
    layout = session_manifest._load_layout(root)
    for name in layout.objects:
        if name.startswith("developer_instructions_") and not name.endswith("_bytes"):
            layout.path_for(name).unlink()
            break

    again = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert again.ok, again.to_json()
    assert again.data["idempotent"] is True


def test_an_unconfirmed_unopenable_session_reports_its_real_problem(tmp_path):
    # Confirmation is checked last precisely so this answer is the useful one.
    root = _session(tmp_path, *REFS)

    result = session_service.open_session(root, actor=ACTOR, confirmed=False)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["register-not-recorded"]


def test_a_complete_but_unconfirmed_session_is_told_to_confirm(tmp_path):
    root = _ready(tmp_path, *REFS)

    result = session_service.open_session(root, actor=ACTOR, confirmed=False)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["confirmation-required"]
    assert _status(root) == "declaring"


@pytest.mark.parametrize("confirmed", [False, "true", 1, None])
def test_only_a_real_true_confirms(tmp_path, confirmed):
    # `confirmed is True`, so a stringly-typed value could never authorize the transition.
    root = _ready(tmp_path, *REFS)

    result = session_service.open_session(root, actor=ACTOR, confirmed=confirmed)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["confirmation-required"]


# --------------------------------------------------------------------------
# Refusals -- each leaving the status and the audit log unchanged
# --------------------------------------------------------------------------


def _assert_unchanged(root: Path, before_status: str, before_lines: int) -> None:
    assert _status(root) == before_status
    assert len(_audit_lines(root)) == before_lines


def test_a_session_with_no_register_is_refused(tmp_path):
    root = _session(tmp_path, *REFS)
    before, lines = _status(root), len(_audit_lines(root))

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["register-not-recorded"]
    _assert_unchanged(root, before, lines)


def test_a_session_with_no_baseline_is_refused(tmp_path):
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    before, lines = _status(root), len(_audit_lines(root))

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    assert "configuration-baseline" in result.issues[0].message
    _assert_unchanged(root, before, lines)


def test_a_missing_instruction_set_is_named_in_the_refusal(tmp_path):
    # Two of three declared: the refusal names the third rather than saying "something is missing".
    root = _session(tmp_path, *REFS)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    _declare_all(root, tmp_path, REFS[0], REFS[1])
    before, lines = _status(root), len(_audit_lines(root))

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    assert REFS[2] in result.issues[0].message
    assert REFS[0] not in result.issues[0].message
    _assert_unchanged(root, before, lines)


def test_a_declaration_whose_ref_matches_no_test_case_does_not_count(tmp_path):
    # It is recorded -- an assessor may declare more than the plan requires -- but it satisfies
    # nothing, because the requirement comes from the plan of record.
    root = _session(tmp_path, *REFS)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    _declare_all(root, tmp_path, REFS[0], REFS[1], "docs/dev/unrelated.md")

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    assert REFS[2] in result.issues[0].message


def test_a_drifted_plan_binding_is_refused_before_anything_else(tmp_path):
    # The binding is check 2, ahead of the register (3-4) and the declarations (5), so a session
    # that is *also* broken in those later ways must still be told about the binding and only about
    # the binding: an assessor whose plan of record has drifted is not helped by being sent to fix
    # a register first. Both later checks are therefore broken here as well -- against a session
    # where everything else passes, the ordering claim is not exercised at all and this test would
    # go on passing with the checks in any order.
    root = _ready(tmp_path, *REFS)
    source = tmp_path / "workspace" / "frozen"
    published = next(p for p in source.iterdir() if p.name.startswith("assessment_plan-"))
    published.write_text('{"tampered": true}', encoding="utf-8")
    layout = session_manifest._load_layout(root)
    layout.path_for("participant_register").unlink()
    layout.path_for(
        assessment_session.declaration_object_name("configuration-baseline", None)
    ).unlink()
    before, lines = _status(root), len(_audit_lines(root))

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["plan-binding-drift"]
    _assert_unchanged(root, before, lines)


def test_an_emptied_register_is_refused_before_the_emptiness_rule_is_reached(tmp_path):
    # `register-incomplete` (check 4) states the rule that a register which can attribute nothing is
    # not a register. It cannot fire today, and that is not an oversight: the same rule is expressed
    # by `participant-register.schema.json`'s `minItems: 1`, which `load_participant_register`
    # applies one step earlier on every read -- so an emptied register is refused as
    # `participant-register-invalid` at check 3 and never reaches check 4. The check stays as the
    # fail-closed boundary every service puts over its own transition, and this test pins *which* of
    # the two enforcement points answers, so a schema relaxation surfaces here rather than as a
    # session opened with nobody in it.
    from tools.assessment.workbench import storage

    root = _ready(tmp_path, *REFS)
    layout = session_manifest._load_layout(root)
    register = participant_register.load_participant_register(layout)
    path = storage.write_content_addressed_object(
        root / "participants", "participant_register", {**register, "participants": []}
    )
    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"]["participant_register"] = str(path.relative_to(root))
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["participant-register-invalid"]
    assert _status(root) == "declaring"


def test_an_unaudited_prior_operation_is_refused(tmp_path):
    root = _ready(tmp_path, *REFS)
    log = root / "audit" / "audit-log.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    before = _status(root)

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    assert _status(root) == before


def test_every_refusal_carries_the_pre_transition_summary(tmp_path):
    root = _session(tmp_path, *REFS)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert not result.ok
    assert result.data["status"] == "declaring"
    assert result.data["participant_count"] == 1
    assert result.data["declared_kinds"] == []
    assert result.data["plan_binding"]["freeze_id"]


def test_a_root_that_is_not_a_session_is_refused(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = session_service.open_session(tmp_path / "elsewhere", actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


# --------------------------------------------------------------------------
# What an open session refuses
# --------------------------------------------------------------------------


def test_add_participant_refuses_once_the_session_is_open(tmp_path):
    root = _ready(tmp_path, *REFS)
    session_service.open_session(root, actor=ACTOR, confirmed=True)

    result = participant_service.add_participant(
        root, participant=_participant("rev-1", roles=("reviewer",)), actor=ACTOR
    )

    assert [issue.code for issue in result.issues] == ["session-open"]


def test_declare_refuses_once_the_session_is_open(tmp_path):
    root = _ready(tmp_path, *REFS)
    session_service.open_session(root, actor=ACTOR, confirmed=True)

    result = declaration_service.declare(
        root,
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json"),
        actor=ACTOR,
    )

    assert [issue.code for issue in result.issues] == ["session-open"]


def test_required_instruction_refs_reads_the_bound_plan(tmp_path):
    root = _session(tmp_path, *REFS)
    layout = session_manifest._load_layout(root)

    assert bound_plan.required_instruction_refs(layout) == sorted(REFS)


# --------------------------------------------------------------------------
# A bound plan whose *shape* is not a plan
# --------------------------------------------------------------------------


#: Every bound `assessment_plan` that verifies against its recorded digest, parses as JSON, and is
#: still not something instruction references can be read out of. `read_bound_artifact` promises
#: only the first two -- the bundle lives in another root this session never writes, and its content
#: is untrusted -- so each of these reaches `required_instruction_refs` as a
#: perfectly valid JSON value of the wrong shape.
UNUSABLE_PLANS = (
    "not an object",
    ["tc-1", "tc-2"],
    7,
    {"test_cases": "tc-1"},
    {"test_cases": [42]},
    {"test_cases": [{"id": "tc-1", "developer_instructions_ref": 5}]},
)


@pytest.mark.parametrize("plan", UNUSABLE_PLANS)
def test_a_bound_plan_of_the_wrong_shape_is_refused_not_an_attribute_error(tmp_path, plan):
    # Without the shape guards each of these raises `AttributeError` or `TypeError` out of a
    # service whose module contract is that it returns a `Result` and does not raise -- which the
    # CLI reports as exit 3, the code `main.py` reserves for a genuine programming bug, for a
    # published bundle somebody edited out of band.
    root = _session_bound_to(tmp_path, plan)
    layout = session_manifest._load_layout(root)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.required_instruction_refs(layout)

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert caught.value.issue.location == "plan_binding.assessment_plan"


@pytest.mark.parametrize("plan", UNUSABLE_PLANS)
def test_open_refuses_a_plan_of_the_wrong_shape_rather_than_raising(tmp_path, plan):
    # The boundary that matters: `_declaration_completeness_issues` catches `WorkbenchError`, so a
    # refusal here becomes an ordinary issue on an ordinary failed `Result` -- exit 1 with something
    # to act on, not a traceback.
    root = _session_bound_to(tmp_path, plan)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]
    assert _status(root) == "declaring"


def test_a_plan_with_no_test_cases_still_requires_nothing(tmp_path):
    # The tolerated shape, kept explicit beside the refused ones: an absent (or empty) `test_cases`
    # is a real state -- a scope that resolved to nothing applicable -- and not a malformed plan.
    layout = session_manifest._load_layout(_session_bound_to(tmp_path, {"plan_version": 1}))

    assert bound_plan.required_instruction_refs(layout) == []


def test_opening_a_closed_session_is_refused_before_the_idempotent_branch(tmp_path):
    """`closed` is terminal, and terminal has to include this transition.

    The idempotent branch is `open_session`'s first check, and a closed session is not open -- so
    without an explicit refusal ahead of it a closed session would fall through into checks 2-7 and
    be re-opened by whichever of them it happened to pass. Asserted through the real verbs rather
    than a hand-written manifest, because a session reached any other way is a state no supported
    command sequence produces.
    """
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True
    )
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok
    lines = len(_audit_lines(root))

    result = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["session-closed"]
    assert _status(root) == "closed"
    assert len(_audit_lines(root)) == lines
