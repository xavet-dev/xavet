"""`gate_service.record_gate` -- the G0-G5 execution records.

`gates.evaluate_gate` and `gates.to_observation` have existed since M1 with **no caller anywhere in
the repository**, and `gates.evaluate_g0_executed` was added by Task 6 for the one basis neither of
M1's two constructors could produce. This module is the test of the service that calls all three,
and four properties carry it:

1. **The effect is looked up, never supplied.** The caller states the observed factual basis --
   which gate, whether it triggered, over what scope, and why -- and `gates.yaml` decides the
   `primary_claim_effect`, the `decision_state_cap` and G4's `dependent_tests.status`. Every effect
   asserted here is read back out of the catalog rather than restated, so a test cannot agree with
   an effect the catalog does not carry.

2. **`determination_basis` is always `executed`.** The record kind is *the G0-G5 execution records*;
   the service calls only the two executed-basis constructors, both of which hard-code it, and
   asserts what they emitted rather than accepting a basis from anybody.

3. **A caller error is a refusal, not a traceback.** Every `GateEvaluationError` `gates.py` raises
   -- an empty reason, an empty scope, a scope entry with no `use_case_id`, an unknown gate id, G4
   triggered with no dependent test refs, no evidence at all -- reaches the caller as `gate-invalid`
   with the raised message, writing nothing.

4. **The citations are existence-checked before anything is written.** Every `evidence_refs` entry
   names an intake this session tracks (`evidence-unknown`) and every `checkpoint_refs` entry a
   procedural checkpoint record it tracks (`checkpoint-unknown`) -- an `icp-` id among them names
   nothing, because the input checkpoint is an inventory rather than an outcome a gate rests on.

Every session here is reached through `_workbench_fixtures`, never assembled by hand, and every
checkpoint through the real `record_checkpoint` verb. The only documents written by hand are the
two the reader exists to refuse -- another session's record, and one filed in another slot -- and
both go through the store, so the reader still re-hashes what it reads.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import catalog_loader, gates
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import (
    ACTOR,
    INSTRUCTIONS_REF,
    REVIEWER,
    _open_session,
    _protocol_snapshot,
    _track,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_service,
    evidence_service,
    gate_service,
    lock,
    session_manifest,
    session_service,
    trial_service,
)
from tools.assessment.workbench.errors import WorkbenchError

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
TEST_CASE = "tc-1"

#: The observed factual basis every determination here rests on. `layer` and `operation` are real
#: vocabulary members, because `gate-observation.schema.json`'s `scope_entry` `$ref`s both.
SCOPE = [{"use_case_id": "uc-1", "layer": "architecture", "operation": "export"}]

REASON = "the frozen no-LLM procedure was followed and every mandatory operation had a path"

GATE_IDS = ("G0", "G1", "G2", "G3", "G4", "G5")


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _audit(root: Path) -> list[dict]:
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]


def _snapshot(root: Path) -> tuple:
    """What a refused determination must not have moved: its own category and the checkpoints'.

    The second half matters as much as the first: a gate record *cites* recorded control-point
    outcomes and never edits one, so neither a refusal nor a success may move a checkpoint's bytes.
    """
    return (
        _workbench_fixtures.session_snapshot(root, category=assessment_session.GATES_CATEGORY),
        _workbench_fixtures.session_snapshot(
            root, category=assessment_session.CHECKPOINTS_CATEGORY
        ),
    )


def _evidence(root: Path, tmp_path: Path, *, name: str = "gate-log", **overrides) -> str:
    supplied = Path(tmp_path) / "collected"
    supplied.mkdir(parents=True, exist_ok=True)
    path = supplied / f"{name}.txt"
    path.write_text(f"observed: {name}\n", encoding="utf-8")
    kwargs = {
        "kind": "report",
        "file": path,
        "source": "independent-tool",
        "collected_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    result = evidence_service.add_evidence(root, **kwargs)
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _checkpoint(root: Path, *, status: str = "Fail") -> str:
    trial = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status=status,
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )
    assert recorded.ok, recorded.to_json()
    return recorded.data["checkpoint_record_id"]


def _record(root: Path, tmp_path: Path, **overrides):
    """One determination, with only the facts a caller must state left to the caller."""
    kwargs = {
        "gate_id": "G0",
        "triggered": False,
        "affected_scope": SCOPE,
        "reason": REASON,
        "performed_by": OPERATOR,
        "recorded_by": OPERATOR,
        "actor": ACTOR,
    }
    if "evidence_refs" not in overrides:
        kwargs["evidence_refs"] = (_evidence(root, tmp_path),)
    kwargs.update(overrides)
    return gate_service.record_gate(root, **kwargs)


def _effect(gate_id: str, triggered: bool) -> dict:
    """This gate's effect, read out of `gates.yaml` rather than restated here."""
    gate = catalog_loader.gate_by_id(gate_id)
    return gate["on_trigger"] if triggered else gate["on_pass"]


# --------------------------------------------------------------------------
# The recorded determination
# --------------------------------------------------------------------------


def test_an_executed_g0_determination_is_recorded(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    assert result.ok, result.to_json()
    assert result.data["gate_record_id"].startswith(assessment_session.GATE_RECORD_ID_PREFIX)
    assert result.data["gate_id"] == "G0"
    assert result.data["triggered"] is False
    assert result.data["determination_basis"] == "executed"


def test_the_recorded_document_carries_the_observation_whole(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)

    result = _record(root, tmp_path, evidence_refs=(intake,), triggered=True)

    document = _document(root, result.data["object"])
    assert document == {
        "gate_record_id": result.data["gate_record_id"],
        "session_id": _layout(root).session_id,
        "observation": {
            "gate_id": "G0",
            "triggered": True,
            "determination_basis": "executed",
            "affected_scope": SCOPE,
            "primary_claim_effect": _effect("G0", True)["primary_claim_effect"],
            "reason": REASON,
            "evidence_refs": [intake],
            "performed_by": OPERATOR,
            "timestamp": document["observation"]["timestamp"],
        },
        "checkpoint_refs": [],
        "recorded_by": OPERATOR,
        "recorded_at": document["recorded_at"],
    }
    assert document["recorded_at"].endswith("Z")
    assert document["observation"]["timestamp"] == document["recorded_at"]


def _writing_verb(tmp_path: Path):
    """A session and the call that records one determination.

    The evidence the determination cites is taken in **first**, so the only write left when the
    call is made is the one under test -- a helper that also added an intake would have committed
    an operation after the audit log was truncated, and the refusal under test would be about the
    wrong write.
    """
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    return root, lambda: _record(root, tmp_path, evidence_refs=(intake,))


def test_the_record_is_filed_under_the_slot_its_own_id_names(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    expected = assessment_session._gate_record_object_name(result.data["gate_record_id"])
    assert result.data["object"] == expected
    # Tracked under exactly that slot. Asked of the manifest rather than through a `_tracks_*`
    # helper: this kind has none, deliberately -- nothing cites a `gob-` id, so the helper M3A-2b
    # wrote for symmetry had no production caller and was removed in review round 3.
    assert expected in _workbench_fixtures.read_session_manifest(root)["objects"]
    assert checkpoint_records.load_gate_records(_layout(root)) == [_document(root, expected)]


def test_no_field_of_the_frozen_observation_is_restated_beside_it(tmp_path):
    # The wrap's whole argument: the frozen document is carried, never copied out into siblings.
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    document = _document(root, result.data["object"])
    for field in ("gate_id", "triggered", "determination_basis", "primary_claim_effect"):
        assert field not in document


@pytest.mark.parametrize("gate_id", GATE_IDS)
@pytest.mark.parametrize("triggered", (True, False))
def test_every_gate_is_recordable_with_the_catalogs_own_effect(tmp_path, gate_id, triggered):
    root = _open_session(tmp_path)
    effect = _effect(gate_id, triggered)
    refs = ("tc-blocked",) if triggered and "dependent_tests" in effect else None

    result = _record(root, tmp_path, gate_id=gate_id, triggered=triggered, dependent_test_refs=refs)

    assert result.ok, result.to_json()
    observation = _document(root, result.data["object"])["observation"]
    assert observation["gate_id"] == gate_id
    assert observation["triggered"] is triggered
    assert observation["primary_claim_effect"] == effect["primary_claim_effect"]
    assert observation.get("decision_state_cap") == effect.get("decision_state_cap")


@pytest.mark.parametrize("gate_id", GATE_IDS)
@pytest.mark.parametrize("triggered", (True, False))
def test_the_determination_basis_is_executed_on_every_record_this_verb_produces(
    tmp_path, gate_id, triggered
):
    root = _open_session(tmp_path)
    effect = _effect(gate_id, triggered)
    refs = ("tc-blocked",) if triggered and "dependent_tests" in effect else None

    result = _record(root, tmp_path, gate_id=gate_id, triggered=triggered, dependent_test_refs=refs)

    assert result.ok, result.to_json()
    assert result.data["determination_basis"] == "executed"
    assert _document(root, result.data["object"])["observation"]["determination_basis"] == (
        "executed"
    )


def test_g4_triggered_pins_the_dependent_tests_to_blocked(tmp_path):
    root = _open_session(tmp_path)

    result = _record(
        root,
        tmp_path,
        gate_id="G4",
        triggered=True,
        dependent_test_refs=("tc-2", "tc-3"),
    )

    assert result.ok, result.to_json()
    dependent = _document(root, result.data["object"])["observation"]["dependent_tests"]
    assert dependent == {
        "refs": ["tc-2", "tc-3"],
        "status": _effect("G4", True)["dependent_tests"]["status"],
    }
    assert dependent["status"] == "Blocked"


def test_a_gate_whose_effect_carries_no_dependent_tests_never_records_them(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path, gate_id="G1", triggered=True, dependent_test_refs=("tc-2",))

    assert result.ok, result.to_json()
    assert "dependent_tests" not in _document(root, result.data["object"])["observation"]


def test_the_effect_is_never_a_parameter_of_this_verb(tmp_path):
    # Decision #4 in the one place a service could have broken it: the caller states the factual
    # basis, the catalog states the effect, and there is no argument through which the two could be
    # confused.
    parameters = inspect.signature(gate_service.record_gate).parameters
    for supplied in ("primary_claim_effect", "decision_state_cap", "determination_basis"):
        assert supplied not in parameters


def test_the_cited_checkpoints_are_recorded(tmp_path):
    root = _open_session(tmp_path)
    first = _checkpoint(root)
    second = _checkpoint(root, status="Blocked")

    result = _record(root, tmp_path, checkpoint_refs=(first, second))

    assert result.ok, result.to_json()
    assert result.data["checkpoint_refs"] == [first, second]
    assert _document(root, result.data["object"])["checkpoint_refs"] == [first, second]


def test_a_determination_resting_on_no_checkpoint_records_an_empty_list(tmp_path):
    # Required and possibly empty: G0's no-LLM-path check is made against the SUT's operator-
    # invocable surface rather than against any test case, and "rests on none" is a fact.
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    assert _document(root, result.data["object"])["checkpoint_refs"] == []


def test_a_citation_named_twice_is_recorded_once(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    checkpoint_ref = _checkpoint(root)

    result = _record(
        root,
        tmp_path,
        evidence_refs=(intake, intake),
        checkpoint_refs=(checkpoint_ref, checkpoint_ref),
    )

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert document["observation"]["evidence_refs"] == [intake]
    assert document["checkpoint_refs"] == [checkpoint_ref]


def test_the_review_pair_is_carried_into_the_observation(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path, reviewed_by=REVIEWER["id"], execution_independent=True)

    assert result.ok, result.to_json()
    observation = _document(root, result.data["object"])["observation"]
    assert observation["review"] == {
        "reviewed_by": REVIEWER["id"],
        "execution_independent": True,
    }
    assert result.data["review"] == observation["review"]
    assert result.data["independence"]["separate_reviewer"] is True


def test_no_review_is_reported_as_none_rather_than_as_a_review_that_failed(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    assert result.data["review"] is None
    assert result.data["independence"] is None
    assert "review" not in _document(root, result.data["object"])["observation"]


def test_a_participant_holding_no_operator_role_may_perform_a_determination(tmp_path):
    # The role policy stays at the three rules `resolve_attribution` states: nothing in the
    # repository names a role for judging a gate, and a fourth rule invented here could never be
    # relaxed against a register frozen at `open`.
    root = _open_session(tmp_path)

    result = _record(root, tmp_path, performed_by=REVIEWER["id"], recorded_by=REVIEWER["id"])

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["observation"]["performed_by"] == (REVIEWER["id"])


def test_performed_by_and_recorded_by_are_not_interchangeable(tmp_path):
    """Every other determination in this module names the *same* participant as `performed_by` and
    `recorded_by` -- `OPERATOR` for both, `REVIEWER` for both in the test above -- which cannot tell
    a correctly attributed record from one that quietly sourced one field from the other. Named
    differently here and asserted separately: `OPERATOR` as the performer and `REVIEWER` as the
    recorder, neither of which `resolve_attribution` holds to a role for this record kind, so
    nothing about the role policy explains a document naming `REVIEWER` as `recorded_by` alone."""
    root = _open_session(tmp_path)

    result = _record(root, tmp_path, performed_by=OPERATOR, recorded_by=REVIEWER["id"])

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert document["observation"]["performed_by"] == OPERATOR
    assert document["recorded_by"] == REVIEWER["id"]


def test_the_audit_entry_names_the_determination(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    checkpoint_ref = _checkpoint(root)

    result = _record(
        root,
        tmp_path,
        gate_id="G3",
        triggered=True,
        evidence_refs=(intake,),
        checkpoint_refs=(checkpoint_ref,),
    )

    entry = _audit(root)[-1]
    assert entry["event_type"] == assessment_session.GATE_RECORDED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    assert entry["detail"]["gate_record_id"] == result.data["gate_record_id"]
    assert entry["detail"]["gate_id"] == "G3"
    assert entry["detail"]["triggered"] is True
    assert entry["detail"]["determination_basis"] == "executed"
    assert entry["detail"]["primary_claim_effect"] == _effect("G3", True)["primary_claim_effect"]
    assert entry["detail"]["evidence_refs"] == [intake]
    assert entry["detail"]["checkpoint_refs"] == [checkpoint_ref]
    assert entry["detail"]["performed_by"] == OPERATOR
    assert entry["detail"]["recorded_by"] == OPERATOR
    assert entry["detail"]["content_hash"] == result.data["content_hash"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "gate_record_id",
        "gate_id",
        "triggered",
        "determination_basis",
        "primary_claim_effect",
        "decision_state_cap",
        "evidence_refs",
        "checkpoint_refs",
        "performed_by",
        "recorded_by",
        "content_hash",
    ]


def test_recording_does_not_move_the_sessions_lifecycle(tmp_path):
    root = _open_session(tmp_path)

    result = _record(root, tmp_path)

    assert result.data["session"]["status"] == assessment_session.OPEN_STATUS
    assert _layout(root).status == assessment_session.OPEN_STATUS


def test_the_lock_is_taken_before_the_layout_is_loaded(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    assert _record(root, tmp_path, evidence_refs=(intake,)).ok

    assert order[:2] == ["lock", "load"]


# --------------------------------------------------------------------------
# `gate-invalid`: every determination `gates.py` refuses, translated
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    (
        pytest.param({"reason": ""}, id="empty-reason"),
        pytest.param({"reason": "   "}, id="whitespace-reason"),
        pytest.param({"affected_scope": []}, id="empty-scope"),
        pytest.param({"affected_scope": [{"layer": "architecture"}]}, id="no-use-case-id"),
        pytest.param({"affected_scope": [{"use_case_id": "  "}]}, id="blank-use-case-id"),
        pytest.param({"gate_id": "G9"}, id="unknown-gate"),
        pytest.param(
            {"gate_id": "G4", "triggered": True}, id="g4-triggered-with-no-dependent-refs"
        ),
        pytest.param(
            {"gate_id": "G4", "triggered": True, "dependent_test_refs": ("  ",)},
            id="g4-blank-dependent-ref",
        ),
    ),
)
def test_a_determination_gates_py_refuses_is_a_gate_invalid_refusal(tmp_path, overrides):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=(intake,), **overrides)

    assert [issue.code for issue in result.issues] == ["gate-invalid"]
    assert _snapshot(root) == before


def test_no_evidence_at_all_is_a_gate_invalid_refusal(tmp_path):
    # `to_observation`'s own rule, Decision #4: a passed gate must prove what scope was checked and
    # on what basis, not only a rejected one.
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=())

    assert [issue.code for issue in result.issues] == ["gate-invalid"]
    assert _snapshot(root) == before


def test_the_gate_invalid_refusal_carries_the_message_gates_py_raised(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)

    with pytest.raises(gates.GateEvaluationError) as raised:
        gates.evaluate_g0_executed(triggered=False, affected_scope=[], reason=REASON)

    result = _record(root, tmp_path, evidence_refs=(intake,), affected_scope=[])

    assert str(raised.value) in result.issues[0].message


def test_g0_is_evaluated_through_the_executed_constructor_rather_than_refused(tmp_path):
    # `evaluate_gate` refuses G0 by Decision #5, and its message is the one a caller would see if
    # this service dispatched to it. That message must never reach a caller of this verb.
    root = _open_session(tmp_path)

    result = _record(root, tmp_path, gate_id="G0")

    assert result.ok, result.to_json()
    assert result.data["determination_basis"] == "executed"


# --------------------------------------------------------------------------
# The citations, existence-checked before anything is written
# --------------------------------------------------------------------------


def test_an_evidence_ref_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=("evi-" + "0" * 32,))

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    assert _snapshot(root) == before


def test_a_checkpoint_ref_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=(intake,), checkpoint_refs=("chk-" + "0" * 32,))

    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    assert _snapshot(root) == before


def test_an_input_checkpoint_id_names_no_checkpoint_a_gate_may_rest_on(tmp_path):
    # `icp-` is unrepresentable in `checkpoint_refs` by the schema and unresolvable by the service:
    # the manifest-backed input checkpoint is an inventory of reference facts, not an outcome.
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    current = checkpoint_records.current_input_checkpoint(_layout(root))
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        tmp_path,
        evidence_refs=(intake,),
        checkpoint_refs=(current["input_checkpoint_id"],),
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    assert _snapshot(root) == before


# --------------------------------------------------------------------------
# Attribution, the session's phase, and the fail-closed schema boundary
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ("performed_by", "recorded_by"))
def test_an_unregistered_participant_is_refused(tmp_path, field):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=(intake,), **{field: "nobody"})

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    assert _snapshot(root) == before


@pytest.mark.parametrize(
    "overrides",
    (
        pytest.param({"reviewed_by": REVIEWER["id"]}, id="reviewer-without-attestation"),
        pytest.param({"execution_independent": True}, id="attestation-without-reviewer"),
    ),
)
def test_half_a_review_is_refused(tmp_path, overrides):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, tmp_path, evidence_refs=(intake,), **overrides)

    assert [issue.code for issue in result.issues] == ["review-incomplete"]
    assert _snapshot(root) == before


def test_an_observation_that_is_not_valid_against_m1s_frozen_schema_is_refused(tmp_path):
    # Validated **before** it is wrapped, for the reason the procedural checkpoint states: a wrapper
    # that validates cannot then hide an embedded frozen document nobody checked. `gates.py` checks
    # only that each scope entry carries a non-empty `use_case_id`; `layer`'s closed membership is
    # `gate-observation.schema.json`'s, through the vocabulary it `$ref`s.
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        tmp_path,
        evidence_refs=(intake,),
        affected_scope=[{"use_case_id": "uc-1", "layer": "not-a-layer"}],
    )

    assert [issue.code for issue in result.issues] == ["gate-record-invalid"]
    assert _snapshot(root) == before


def test_a_basis_that_is_not_executed_is_refused(tmp_path, monkeypatch):
    # No argument reaches this guard, so the producer it watches is made to answer `declared`, which
    # the frozen schema accepts: without the guard the determination would be recorded.
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)
    real = gates.to_observation
    monkeypatch.setattr(
        gates,
        "to_observation",
        lambda *args, **kwargs: {**real(*args, **kwargs), "determination_basis": "declared"},
    )

    result = _record(root, tmp_path, evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["gate-invalid"]
    assert "'declared'" in result.issues[0].message
    assert _snapshot(root) == before


def test_the_earliest_broken_rule_is_the_one_refused_with(tmp_path, monkeypatch):
    """Every rule broken at once, one more per step and from the last to the first. Nothing a step
    broke is repaired, so a refusal that is not the newest one means that two questions changed
    places."""
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    # No argument reaches the final schema check, so the id the service mints is made a wrong one.
    monkeypatch.setattr(assessment_session, "GATE_RECORD_ID_PREFIX", "odd-")
    steps = [
        ({}, "gate-record-invalid", "not schema-valid"),
        ({"actor": ""}, "operation-invalid", "actor"),
        (
            {"affected_scope": [{"use_case_id": "uc-1", "layer": "not-a-layer"}]},
            "gate-record-invalid",
            "gate-observation.schema.json",
        ),
        ({"reason": ""}, "gate-invalid", "reason"),
        ({"recorded_by": "nobody"}, "participant-unknown", "'nobody'"),
        ({"performed_by": "no-one"}, "participant-unknown", "'no-one'"),
        ({"reviewed_by": REVIEWER["id"]}, "review-incomplete", "reviewed_by"),
        ({"checkpoint_refs": ("chk-" + "0" * 32,)}, "checkpoint-unknown", "chk-000"),
        ({"evidence_refs": ("evi-" + "0" * 32,)}, "evidence-unknown", "evi-000"),
    ]
    arguments = {"evidence_refs": (intake,)}
    before, audited = _snapshot(root), _audit(root)

    for broken, code, named in steps:
        arguments.update(broken)
        result = _record(root, tmp_path, **arguments)

        assert [issue.code for issue in result.issues] == [code], (broken, result.to_json())
        assert named in result.issues[0].message, broken

    assert _snapshot(root) == before
    assert _audit(root) == audited


def test_a_session_that_does_not_exist_is_refused(tmp_path):
    result = gate_service.record_gate(
        tmp_path / "nowhere",
        gate_id="G1",
        triggered=False,
        affected_scope=SCOPE,
        reason=REASON,
        evidence_refs=("evi-" + "0" * 32,),
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )

    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_a_session_that_is_not_open_is_refused(tmp_path):
    workspace = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(workspace)
    root = tmp_path / "unopened"
    assert session_service.init_session(root, from_frozen=workspace, actor=ACTOR).ok

    result = gate_service.record_gate(
        root,
        gate_id="G1",
        triggered=False,
        affected_scope=SCOPE,
        reason=REASON,
        evidence_refs=("evi-" + "0" * 32,),
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )

    assert [issue.code for issue in result.issues] == ["session-not-open"]


# --------------------------------------------------------------------------
# The reader: nothing is trusted because the last write produced it
# --------------------------------------------------------------------------


def test_a_session_with_no_gate_record_loads_none(tmp_path):
    root = _open_session(tmp_path)

    assert checkpoint_records.load_gate_records(_layout(root)) == []


def test_the_gate_records_load_in_tracked_object_order(tmp_path):
    root = _open_session(tmp_path)
    first = _record(root, tmp_path, gate_id="G1")
    second = _record(root, tmp_path, gate_id="G2")

    loaded = checkpoint_records.load_gate_records(_layout(root))

    assert sorted(record["gate_record_id"] for record in loaded) == sorted(
        [first.data["gate_record_id"], second.data["gate_record_id"]]
    )
    assert [record["gate_record_id"] for record in loaded] == [
        _document(root, name)["gate_record_id"]
        for name in sorted(_layout(root).objects)
        if assessment_session._is_gate_record_object_name(name)
    ]


def test_the_reader_is_blind_to_every_other_record_kind(tmp_path):
    root = _open_session(tmp_path)
    _checkpoint(root)
    _evidence(root, tmp_path)
    result = _record(root, tmp_path)

    loaded = checkpoint_records.load_gate_records(_layout(root))

    assert [record["gate_record_id"] for record in loaded] == [result.data["gate_record_id"]]


def test_a_gate_record_of_another_session_is_not_readable_here(tmp_path):
    root = _open_session(tmp_path)
    other = _open_session(tmp_path, session_name="other", workspace_name="other-workspace")
    foreign = _record(other, tmp_path / "other")
    assert foreign.ok, foreign.to_json()

    _track(
        root,
        assessment_session.GATES_CATEGORY,
        foreign.data["object"],
        _document(other, foreign.data["object"]),
    )

    with pytest.raises(WorkbenchError) as raised:
        checkpoint_records.load_gate_records(_layout(root))
    assert raised.value.code == "gate-record-session-mismatch"


def test_a_gate_record_filed_in_another_records_slot_is_refused(tmp_path):
    root = _open_session(tmp_path)
    result = _record(root, tmp_path)
    document = _document(root, result.data["object"])

    _track(
        root,
        assessment_session.GATES_CATEGORY,
        assessment_session._gate_record_object_name(
            assessment_session.GATE_RECORD_ID_PREFIX + "0" * 32
        ),
        document,
    )

    with pytest.raises(WorkbenchError) as raised:
        checkpoint_records.load_gate_records(_layout(root))
    assert raised.value.code == "gate-record-invalid"


def test_a_gate_record_that_is_not_schema_valid_is_refused(tmp_path):
    root = _open_session(tmp_path)
    result = _record(root, tmp_path)
    document = _document(root, result.data["object"])
    document["observation"].pop("reason")

    _track(root, assessment_session.GATES_CATEGORY, result.data["object"], document)

    with pytest.raises(WorkbenchError) as raised:
        checkpoint_records.load_gate_records(_layout(root))
    assert raised.value.code == "gate-record-invalid"


# --------------------------------------------------------------------------
# The commit protocol
# --------------------------------------------------------------------------
#
# Two conditions every other writing service in this package pins over its own verbs, and which
# M3A-2b's writers had no coverage of until review round 3: another process holding the workspace
# lock, and a manifest carrying a `last_operation` whose audit entry was never appended. Both are
# refusals rather than waits or crashes, and both must leave what a reader resolves through exactly
# as it was.


def test_a_locked_workspace_refuses_the_writing_verb(tmp_path):
    """`workspace-locked`, not a wait and not a crash: another process holding the lock is a fact
    about the workspace, and every other mutating service in the package pins it."""
    root, call = _writing_verb(tmp_path)
    before = _protocol_snapshot(root)

    with lock.acquire_workspace_lock(root):
        result = call()

    assert [issue.code for issue in result.issues] == ["workspace-locked"]
    assert _protocol_snapshot(root) == before


def test_an_unaudited_prior_operation_refuses_the_writing_verb(tmp_path):
    """The commit protocol's precondition: a manifest whose `last_operation` was never appended to
    the audit log is the one state the recoverable protocol exists to survive, and no further
    operation may be committed until `session repair` catches it up.

    What is asserted unchanged is the manifest and the audit trail, not the store: the precondition
    is checked inside `commit_workspace_change`, which runs after the content-addressed object is
    published, so the refused write leaves an orphan nothing names -- the protocol's own
    orphan-rather-than-delete rule, not a partial commit."""
    root, call = _writing_verb(tmp_path)
    log = root / "audit" / "audit-log.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    before = _protocol_snapshot(root)

    result = call()

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    assert _protocol_snapshot(root) == before
