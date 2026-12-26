"""The handshake, the version check and the session state machine (M2Db-1).

Framing (task 3) decides whether a line is a frame at all. This layer decides whether a frame is a
*request* -- and it is where six of the ten transport error codes are produced, so the suite is
organized around the error table of `docs/assessor-workbench-protocol.md` section 4.1 rather than
around the implementation's functions.

Three properties are asserted throughout, because each is a way the layer can be wrong while every
individual case still looks right:

* **Every frame this layer emits validates against the committed response envelope**, including the
  uncorrelated `id: null` ones. A hand-built error frame that no schema ever sees is exactly how two
  implementations drift, and the `id: null` case is the one a client is most likely to mishandle.
* **The capability list is asserted as a subset, never as an equality.** Extensibility rule 3 says
  the list is open; a test pinning it closed would reimpose in the suite precisely the assumption the
  contract forbids, and would have to be edited by the M2Dc task that adds a method -- which is rule 6
  violated through the test file instead of through a schema.
* **A frame refused before the id registry consumes nothing, and one refused after it does not.**
  The session stays usable after every refusal; the id of a frame refused at steps 1-4 of section
  4.2's precedence is not registered, so a client told `handshake-required` can retry the very same
  frame. The registry is step 5, so `params-invalid` (step 7, and `method-unknown` at step 6 in the
  dispatcher) is answered *under an id already spent* and a corrected retry needs a new one. Both
  halves are contract-visible, neither is implied by any single case, and asserting only the first
  is how the document came to state it unqualified.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import pytest
from jsonschema import Draft202012Validator

from tools.assessment.tests import _protocol_fixtures
from tools.assessment.tests._protocol_fixtures import (
    HANDSHAKE_PARAMS,
    PROTOCOL_DIR,
    REPO_ROOT,
    SCHEMAS_DIR,
    request,
)
from tools.assessment.workbench.protocol import framing, session

#: The five read-only capabilities v1.0 advertises. `session.initialize` is deliberately **not**
#: among them: a client cannot discover the method it must already have called to discover anything.
#: Restated here rather than imported from the implementation -- a suite that took the registry's
#: word for what the registry contains would prove only self-consistency.
V1_READ_ONLY_METHODS = (
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_OMIT = _protocol_fixtures.OMIT


def new_session(methods=V1_READ_ONLY_METHODS, **kwargs) -> session.Session:
    return session.Session(methods, **kwargs)


def initialized_session(**kwargs) -> session.Session:
    live = new_session(**kwargs)
    outcome = live.accept(request("handshake", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))
    assert outcome.response is not None and "result" in outcome.response
    return live


@pytest.fixture(scope="module")
def handshake_validator() -> Draft202012Validator:
    schema = json.loads(
        (SCHEMAS_DIR / "protocol-handshake-result.schema.json").read_text(encoding="utf-8")
    )
    return Draft202012Validator(schema)


def assert_error(
    response: Optional[dict[str, Any]],
    code: str,
    id_: Optional[str],
    validator: Draft202012Validator,
) -> dict[str, Any]:
    """One refusal, checked as a whole frame: the code, the correlation id, and conformance to the
    committed envelope. Asserting the code alone would let a malformed frame carrying the right code
    pass."""
    assert response is not None
    validator.validate(response)
    assert response["protocol"] == session.PROTOCOL_TOKEN
    assert response["id"] == id_
    assert response["error"]["code"] == code
    assert response["error"]["message"]
    assert "result" not in response
    return response


# --------------------------------------------------------------------------
# The handshake
# --------------------------------------------------------------------------


def test_the_handshake_returns_the_server_version_the_contract_version_and_the_capabilities(
    response_validator, handshake_validator
):
    live = new_session()

    outcome = live.accept(request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))

    assert outcome.call is None
    response = outcome.response
    assert response is not None
    response_validator.validate(response)
    assert response["protocol"] == session.PROTOCOL_TOKEN
    assert response["id"] == "1"

    result = response["result"]
    handshake_validator.validate(result)
    # Key order is part of the fixture bytes both languages round-trip; see
    # `fixtures/framing/accept/handshake-response.bin`.
    assert list(result) == ["server_version", "protocol_version", "methods"]
    assert result["protocol_version"] == session.PROTOCOL_VERSION == "1.0"
    assert result["server_version"]
    # Subset, never equality: extensibility rule 3. A server that grew a sixth capability still
    # satisfies this, which is the whole claim.
    assert set(V1_READ_ONLY_METHODS) <= set(result["methods"])
    assert live.initialized


def test_the_capability_list_advertises_what_the_server_can_dispatch_and_not_a_literal_list():
    """The list is the server's own, not a constant this module happens to agree with: a session
    told about a seventh method advertises it, and one told about fewer advertises fewer. That is
    what makes task 7's wiring -- the dispatcher's registry keys -- the single source of truth."""
    grown = new_session(methods=(*V1_READ_ONLY_METHODS, "plan.freeze"))

    result = grown.accept(request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS)).response[
        "result"
    ]

    assert "plan.freeze" in result["methods"]
    assert set(V1_READ_ONLY_METHODS) <= set(result["methods"])


def test_the_server_version_is_the_distributions_own_version():
    """`server_version` is informational, but it must not be *fictional*: a client reporting it in a
    bug report has to be naming something that can be installed."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    assert declared is not None

    assert session.server_version() == declared.group(1)
    assert new_session().handshake_result()["server_version"] == declared.group(1)


def test_the_server_version_falls_back_visibly_when_the_distribution_is_not_installed(monkeypatch):
    """A source checkout run without `pip install -e .` has no distribution metadata to read, and the
    documented answer is a visibly non-numeric placeholder rather than a plausible version: a *wrong*
    version in a bug report is worse than an obviously absent one. Untested, the fallback would be
    free to become a guess -- and the one environment that exercises it is the one nobody runs the
    suite in.
    """

    def absent(_name: str) -> str:
        raise session.metadata.PackageNotFoundError(session.DISTRIBUTION_NAME)

    monkeypatch.setattr(session.metadata, "version", absent)

    assert session.server_version() == session.UNKNOWN_SERVER_VERSION
    assert session.Session(V1_READ_ONLY_METHODS).handshake_result()["server_version"] == "0+unknown"


def test_an_unknown_schema_name_is_a_load_error_rather_than_a_permissive_validator():
    """`load_schema` raises deliberately: a registry row naming a schema that does not exist is a
    defect in this server, and the alternative -- an empty schema -- is a validator that accepts
    every params object ever sent. That failure is invisible in every test of a *known* schema, so
    it is asserted here."""
    with pytest.raises(FileNotFoundError) as caught:
        session.load_schema("method-plan-freeze-params")

    assert "package data" in str(caught.value)
    # And the loader really does find the schemas that exist, so the raise is not the only outcome.
    assert session.load_schema("protocol-envelope-request")["$id"].endswith(":v1")


def test_the_handshake_frame_matches_the_committed_framing_fixture():
    """The bytes both languages round-trip are the bytes a real handshake produces. Without this the
    shared fixture would document a shape nothing emits -- the quiet way a conformance corpus stops
    describing the implementation it was written for.

    The fixture's capability list is the canonical v1.0 one, so the session is given exactly that;
    `server_version` is pinned to the fixture's for the same reason, since the distribution's version
    moves and the frozen bytes do not.
    """
    fixture = json.loads(
        (PROTOCOL_DIR / "fixtures" / "framing" / "accept" / "handshake-response.bin").read_bytes()
    )
    live = new_session(server_version=fixture["result"]["server_version"])

    response = live.accept(
        request(fixture["id"], session.SESSION_INITIALIZE, HANDSHAKE_PARAMS)
    ).response

    assert response == fixture


# --------------------------------------------------------------------------
# `handshake-required` and `handshake-duplicate`
# --------------------------------------------------------------------------


@pytest.mark.parametrize("method", V1_READ_ONLY_METHODS)
def test_a_service_method_before_the_handshake_is_handshake_required(method, response_validator):
    live = new_session()

    outcome = live.accept(request("1", method, {"root": "/srv/assessments/ws-0001"}))

    assert outcome.call is None
    assert_error(outcome.response, "handshake-required", "1", response_validator)
    assert not live.initialized


def test_a_second_handshake_is_handshake_duplicate(response_validator):
    live = initialized_session()

    outcome = live.accept(request("2", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))

    assert outcome.call is None
    assert_error(outcome.response, "handshake-duplicate", "2", response_validator)
    # The first handshake stands: a duplicate is refused, not a re-negotiation that half-lands.
    assert live.initialized


def test_a_refused_pre_handshake_frame_does_not_consume_its_id(response_validator):
    """The id registry records accepted frames. A client told `handshake-required` retries the same
    frame after initializing, and must not then be told `id-duplicate` about its own first attempt."""
    live = new_session()
    frame = request("7", "scope.show", {"root": "/srv/assessments/ws-0001"})

    assert_error(live.accept(frame).response, "handshake-required", "7", response_validator)
    live.accept(request("handshake", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))
    outcome = live.accept(frame)

    assert outcome.response is None
    assert outcome.call == session.Call(
        id="7", method="scope.show", params={"root": "/srv/assessments/ws-0001"}
    )


# --------------------------------------------------------------------------
# `protocol-version-unsupported`
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "protocol", ["xavet/2", "xavet/0", "xavet/1.0", "XAVET/1", "", "jsonrpc-2.0", 1, None]
)
def test_a_frame_whose_protocol_is_not_xavet_1_is_unsupported(protocol, response_validator):
    live = initialized_session()

    outcome = live.accept(request("2", "workspace.show", {"root": "/x"}, protocol=protocol))

    assert outcome.call is None
    assert_error(outcome.response, "protocol-version-unsupported", "2", response_validator)


def test_the_version_check_applies_to_the_handshake_frame_itself(response_validator):
    """The handshake is not exempt: a client speaking `xavet/2` must be refused *before* it is told
    what this server can do, not after."""
    live = new_session()

    outcome = live.accept(
        request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS, protocol="xavet/2")
    )

    assert_error(outcome.response, "protocol-version-unsupported", "1", response_validator)
    assert not live.initialized


def test_an_unsupported_version_with_no_usable_id_is_uncorrelated(response_validator):
    outcome = new_session().accept(request(_OMIT, "workspace.show", protocol="xavet/2"))

    assert_error(outcome.response, "protocol-version-unsupported", None, response_validator)


# --------------------------------------------------------------------------
# `request-invalid`
# --------------------------------------------------------------------------


REQUEST_INVALID_CASES = {
    "missing-method": (request("3", _OMIT), "3"),
    "non-string-method": (request("3", 5), "3"),
    "empty-method": (request("3", ""), "3"),
    "missing-id": (request(_OMIT), None),
    "non-string-id": (request(4), None),
    "empty-id": (request(""), None),
    "null-id": (request(None), None),
    "missing-protocol": (request("3", protocol=_OMIT), "3"),
    "non-object-params": (request("3", "workspace.show", params=["/x"]), "3"),
    "unknown-envelope-key": (request("3", "workspace.show", extra_key=1), "3"),
    "response-shaped-frame": ({"protocol": "xavet/1", "id": "3", "result": {}}, "3"),
}


@pytest.mark.parametrize("case", sorted(REQUEST_INVALID_CASES))
def test_an_envelope_violation_is_request_invalid(case, response_validator):
    frame, expected_id = REQUEST_INVALID_CASES[case]
    live = initialized_session()

    outcome = live.accept(frame)

    assert outcome.call is None
    assert_error(outcome.response, "request-invalid", expected_id, response_validator)


def test_request_invalid_echoes_a_usable_id_and_otherwise_carries_null(response_validator):
    """The one rule in the error table that is about *correlation* rather than about a fault: an id
    that is present and a non-empty string is echoed even though the rest of the frame is rejected,
    because a client that can correlate a refusal can act on it."""
    live = initialized_session()

    echoed = live.accept(request("keeps-its-id", _OMIT))
    uncorrelated = live.accept(request(_OMIT, _OMIT))

    assert_error(echoed.response, "request-invalid", "keeps-its-id", response_validator)
    assert_error(uncorrelated.response, "request-invalid", None, response_validator)


#: An `id` that is a non-empty JSON string and still cannot be echoed: `"\udcff"` is a legal JSON
#: escape both reference implementations decode, and the code point it denotes has no UTF-8 encoding.
UNENCODABLE_ID = "\udcff"


def test_an_id_with_no_utf8_encoding_is_request_invalid_and_uncorrelated(response_validator):
    """A frame is UTF-8 bytes (§1 point 8), so an id that is not is not a correlation identifier.

    Every answer to such a frame -- a result, any refusal, even `internal-error` -- would have to
    echo an id no frame can carry, so the encoder would raise where the answer should have been.
    Refused here instead, uncorrelated, with the session untouched: the alternative was a
    `UnicodeEncodeError` escaping the loop and killing the process on a frame the envelope schema
    itself accepts.
    """
    live = initialized_session()

    outcome = live.accept(request(UNENCODABLE_ID, "workspace.show", {"root": "/x"}))

    assert outcome.call is None
    assert_error(outcome.response, "request-invalid", None, response_validator)
    assert "surrogate" in outcome.response["error"]["message"]
    # The whole point: the answer is a frame that can actually be written.
    assert framing.encode_frame(outcome.response)


def test_an_unencodable_id_is_not_usable_and_spends_nothing(response_validator):
    """`usable_id` is the single rule the whole layer correlates by, so the encodability test lives
    there rather than in one caller. And the refusal happens at step 3 of §4.2's precedence, above
    the id registry -- so it consumes nothing, which is what lets the same client retry under a
    corrected id."""
    live = initialized_session()

    assert session.usable_id({"id": UNENCODABLE_ID}) is None
    assert session.usable_id({"id": "1"}) == "1"

    live.accept(request(UNENCODABLE_ID, "workspace.show", {"root": "/x"}))
    served = live.accept(request("2", "workspace.show", {"root": "/x"}))

    assert served.call is not None and served.call.id == "2"


def test_a_diagnostic_quoting_an_unencodable_value_is_still_a_writable_frame(response_validator):
    """The other half of the same fault: a validator message embeds the value it rejected, and that
    value is the peer's. Without sanitizing it, a *correct* refusal -- `params-invalid` naming a
    surrogate-bearing root -- would itself be a frame that cannot be encoded, and the client would
    get `internal-error` in place of the diagnostic it was owed."""
    live = session.Session(("workspace.show",))

    # A params violation whose *diagnostic* quotes the offending value back: `client_version` is a
    # string by schema, and this one is a list holding a code point with no UTF-8 encoding.
    outcome = live.accept(
        request(
            "1", session.SESSION_INITIALIZE, {"client": "c", "client_version": [UNENCODABLE_ID]}
        )
    )

    assert_error(outcome.response, "params-invalid", "1", response_validator)
    assert framing.encode_frame(outcome.response), "the diagnostic must be a writable frame"
    assert "\\udcff" in outcome.response["error"]["message"], (
        "the code point is spelled out rather than dropped, so the message still names the value"
    )


def test_the_envelope_check_agrees_with_the_committed_request_envelope_schema():
    """The implementation's acceptance and the frozen schema's are the same judgement, case by case.
    Whichever way the implementation happens to spell the check, a frame the schema accepts must not
    be refused as `request-invalid`, and one it rejects must not be accepted.

    With exactly one deliberate exception, asserted below rather than left implicit: JSON Schema
    judges *decoded* values, where a lone surrogate is an ordinary string, and has no keyword for
    "encodable as UTF-8". The transport does have that requirement, so the implementation is
    necessarily the stricter of the two -- in one case, and only this one.
    """
    envelope = json.loads(
        (SCHEMAS_DIR / "protocol-envelope-request.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(envelope)

    corpus = [frame for frame, _ in REQUEST_INVALID_CASES.values()] + [
        request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS),
        request("2", "workspace.show", {"root": "/srv/assessments/ws-0001"}),
        request("3", "plan.freeze", {"root": "/x", "actor": "an assessor"}),
        request("4", "workspace.show"),
        request("5", "workspace.show", {}),
    ]

    for frame in corpus:
        live = initialized_session()
        outcome = live.accept(frame)
        refused_as_invalid = (
            outcome.response is not None
            and outcome.response.get("error", {}).get("code") == "request-invalid"
        )
        assert refused_as_invalid == (not validator.is_valid(frame)), frame

    # Non-vacuous: the corpus really does contain both verdicts.
    assert any(validator.is_valid(frame) for frame in corpus)
    assert any(not validator.is_valid(frame) for frame in corpus)

    # The documented exception, pinned so it stays one case rather than becoming a habit.
    unencodable = request(UNENCODABLE_ID, "workspace.show", {"root": "/x"})
    assert validator.is_valid(unencodable), "the schema cannot express UTF-8 encodability"
    refusal = initialized_session().accept(unencodable)
    assert refusal.response["error"]["code"] == "request-invalid"


# --------------------------------------------------------------------------
# `id-duplicate`
# --------------------------------------------------------------------------


def test_an_id_reused_anywhere_in_the_session_is_a_duplicate(response_validator):
    """v1's server is sequential, so `id-duplicate` is about the *session*, not about an in-flight
    collision: an id is spent once, however long ago and whatever method spent it."""
    live = initialized_session()
    first = live.accept(request("2", "workspace.show", {"root": "/x"}))
    assert first.call is not None

    for _ in range(3):
        live.accept(request(f"filler-{_}", "scope.show", {"root": "/x"}))

    outcome = live.accept(request("2", "plan.show", {"root": "/y"}))

    assert outcome.call is None
    assert_error(outcome.response, "id-duplicate", "2", response_validator)


def test_the_handshakes_own_id_is_registered_too(response_validator):
    live = new_session()
    live.accept(request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))

    outcome = live.accept(request("1", "workspace.show", {"root": "/x"}))

    assert_error(outcome.response, "id-duplicate", "1", response_validator)


def test_two_sessions_do_not_share_an_id_registry():
    """Non-vacuity for the registry: an id spent in one session must be free in the next, or the
    guard would be a process-wide leak rather than session state."""
    first, second = initialized_session(), initialized_session()
    first.accept(request("2", "workspace.show", {"root": "/x"}))

    outcome = second.accept(request("2", "workspace.show", {"root": "/x"}))

    assert outcome.response is None
    assert outcome.call is not None


# --------------------------------------------------------------------------
# `params-invalid` on the handshake
# --------------------------------------------------------------------------


HANDSHAKE_PARAMS_INVALID_CASES = {
    "missing-params": None,
    "missing-client": {"client_version": "0.1.0"},
    "missing-client-version": {"client": "headless"},
    "empty-client": {"client": "", "client_version": "0.1.0"},
    "non-string-client-version": {"client": "headless", "client_version": 1},
    "unknown-key": {"client": "headless", "client_version": "0.1.0", "capabilities": []},
}


@pytest.mark.parametrize("case", sorted(HANDSHAKE_PARAMS_INVALID_CASES))
def test_handshake_params_that_fail_their_schema_are_params_invalid(case, response_validator):
    """The handshake is the one method this layer answers itself, so it is also the one whose params
    schema this layer must apply. The other five are the dispatcher's (task 6) -- the code is the
    same because the rule is the same."""
    live = new_session()

    outcome = live.accept(
        request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS_INVALID_CASES[case])
    )

    assert_error(outcome.response, "params-invalid", "1", response_validator)
    # A failed handshake is not a handshake: the session is still waiting for one.
    assert not live.initialized
    # ... under a *new* id, because the refused one was spent -- see the case below, which is why
    # this retry deliberately does not reuse "1".
    assert live.accept(request("2", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS)).response[
        "result"
    ]


def test_params_invalid_spends_its_id_so_a_corrected_retry_needs_a_new_one(response_validator):
    """The other half of "a refused frame consumes nothing", and the half the frozen document used
    to state wrongly (§4.2, corrected).

    The id registry is step 5 of the precedence and params validation is step 7, so a frame answered
    `params-invalid` was answered *under an id the session now considers used*. A client that
    corrected its payload and re-sent it under the same id would be told `id-duplicate` -- which is
    what `id-duplicate` meaning "reused anywhere in this session" requires, since a request that was
    answered has been answered whether the answer was a result or a refusal. Documented rather than
    changed: moving the registry below validation would make an answered id reusable.
    """
    live = new_session()

    assert_error(
        live.accept(request("1", session.SESSION_INITIALIZE, {"client": "headless"})).response,
        "params-invalid",
        "1",
        response_validator,
    )
    retry = live.accept(request("1", session.SESSION_INITIALIZE, HANDSHAKE_PARAMS))

    assert_error(retry.response, "id-duplicate", "1", response_validator)
    assert not live.initialized


def test_an_accepted_service_frame_spends_its_id_before_the_dispatcher_ever_sees_it(
    response_validator,
):
    """The same rule for the five service methods, at the boundary this layer owns.

    `method-unknown` and `params-invalid` are the dispatcher's (steps 6 and 7), and this layer has
    already registered the id by the time it hands the `Call` over -- so whatever the dispatcher
    answers, the id is gone. Asserted here on a frame that would fail *both* of the dispatcher's
    checks, so the claim does not depend on which one it fails.
    """
    live = initialized_session()
    frame = request("2", "plan.freeze", {})

    assert live.accept(frame).call == session.Call(id="2", method="plan.freeze", params={})
    assert_error(live.accept(frame).response, "id-duplicate", "2", response_validator)


# --------------------------------------------------------------------------
# Accepted requests, and framing refusals crossing this layer
# --------------------------------------------------------------------------


def test_an_accepted_service_request_is_handed_on_untouched():
    live = initialized_session()
    params = {"root": "/srv/assessments/ws-0001"}

    outcome = live.accept(request("2", "scope.show", params))

    assert outcome.response is None
    assert outcome.call == session.Call(id="2", method="scope.show", params=params)


def test_an_unknown_method_is_handed_on_rather_than_refused_here():
    """`method-unknown` is the dispatcher's answer, not this layer's: the envelope deliberately does
    not know which methods exist (extensibility rule 1), and a session that refused an unrecognized
    name here would be that knowledge smuggled back in."""
    live = initialized_session()

    outcome = live.accept(request("2", "plan.freeze", {"root": "/x"}))

    assert outcome.response is None
    assert outcome.call is not None and outcome.call.method == "plan.freeze"


def test_a_request_without_params_is_handed_on_with_an_empty_mapping():
    live = initialized_session()

    outcome = live.accept(request("2", "workspace.show"))

    assert outcome.call == session.Call(id="2", method="workspace.show", params={})


def test_accept_does_not_mutate_the_frame_it_was_given():
    live = initialized_session()
    frame = request("2", "workspace.show", {"root": "/x"})
    before = json.dumps(frame, sort_keys=True)

    live.accept(frame)

    assert json.dumps(frame, sort_keys=True) == before


def test_a_framing_refusal_becomes_an_uncorrelated_error_frame(response_validator):
    """The bridge between the two layers: framing yields a classified `FrameError` for a line that
    never became an object, and this layer is what turns it into something a client can read. `id` is
    `null` by necessity -- there was no envelope to carry one."""
    for reason in (framing.REASON_EMPTY_LINE, framing.REASON_MALFORMED_JSON):
        response = new_session().refuse_frame(framing.FrameError(reason, "a detail"))

        assert_error(response, "frame-invalid", None, response_validator)

    oversized = new_session().refuse_frame(
        framing.FrameError(framing.REASON_FRAME_TOO_LARGE, "a detail")
    )

    assert_error(oversized, "frame-too-large", None, response_validator)


def test_a_framing_refusal_does_not_change_the_session_state():
    """A bad line is answered and the session carries on -- it is neither a handshake nor an id."""
    live = initialized_session()
    live.refuse_frame(framing.FrameError(framing.REASON_EMPTY_LINE, "a detail"))

    outcome = live.accept(request("2", "workspace.show", {"root": "/x"}))

    assert live.initialized
    assert outcome.call is not None


# --------------------------------------------------------------------------
# Message discipline
# --------------------------------------------------------------------------


def test_an_error_message_never_quotes_an_unbounded_amount_of_the_offending_frame():
    """A frame is untrusted input of unbounded size. A validator message that embedded the offending
    value verbatim would put megabytes of arbitrary content into a diagnostic that ends up in logs --
    and, being a single line by construction, into one enormous response frame."""
    live = initialized_session()

    outcome = live.accept(request(["ü" * 100_000], "workspace.show", {"root": "/x"}))

    message = outcome.response["error"]["message"]
    assert outcome.response["error"]["code"] == "request-invalid"
    assert len(message) <= 500
    assert len(message) <= session.MAX_MESSAGE_CHARS
    assert "ü" * 1000 not in message
    assert "\n" not in message and "\r" not in message


def test_every_error_code_this_layer_produces_is_in_the_contracts_closed_set():
    """The code set is closed within a major version, and the schema's `enum` is its statement of
    that. A code spelled slightly differently here would validate nowhere."""
    error_schema = json.loads(
        (SCHEMAS_DIR / "protocol-error.schema.json").read_text(encoding="utf-8")
    )

    assert set(session.SESSION_ERROR_CODES) <= set(error_schema["properties"]["code"]["enum"])
    assert set(session.SESSION_ERROR_CODES) == {
        "request-invalid",
        "protocol-version-unsupported",
        "handshake-required",
        "handshake-duplicate",
        "id-duplicate",
        "params-invalid",
    }


# --------------------------------------------------------------------------
# The outcome type's own invariant
# --------------------------------------------------------------------------


def test_a_session_outcome_carries_exactly_one_of_response_and_call():
    """The same invariant as `FrameOutcome`, and the same reason: "no answer yet" and "an empty
    answer" must not be the same value."""
    with pytest.raises(ValueError):
        session.SessionOutcome(response=None, call=None)
    with pytest.raises(ValueError):
        session.SessionOutcome(
            response={"protocol": "xavet/1", "id": "1", "result": {}},
            call=session.Call(id="1", method="workspace.show", params={}),
        )
