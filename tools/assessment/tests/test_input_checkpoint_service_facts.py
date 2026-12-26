"""`record_input_fact`: the answer it records, the tolerance it verifies, and every refusal."""

from __future__ import annotations

import pytest

from tools.assessment import input_checkpoint
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._input_checkpoints import (
    OPERATOR,
    SHARED_GAP_CLAIM,
    _audit,
    _bound_manifest,
    _canonical_ids,
    _current,
    _document,
    _evidence,
    _record,
    _snapshot,
    _start,
    _wrote_nothing,
)
from tools.assessment.tests._session_records import ACTOR, INSTRUCTIONS_REF, REVIEWER, _open_session
from tools.assessment.workbench import assessment_session, session_manifest

# --------------------------------------------------------------------------
# `record_input_fact`
# --------------------------------------------------------------------------


def test_recording_a_fact_fills_exactly_that_entry(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[1]

    result = _record(root, canonical_id, evidence_refs=(intake,), note="found under a new name")

    assert result.ok, result.to_json()
    facts = {fact["canonical_id"]: fact for fact in _current(root)["facts"]}
    recorded = facts[canonical_id]
    assert recorded["state"] == input_checkpoint.STATE_EXACT
    assert recorded["expected_sut_id"] == "/SUT/" + canonical_id
    assert recorded["inspection_method"] == "read back through the SUT's model browser"
    assert recorded["evidence_refs"] == [intake]
    assert recorded["recorded_by"] == OPERATOR
    assert recorded["notes"] == "found under a new name"
    assert "recorded_at" in recorded
    # Every other entry is still exactly as it was seeded.
    for other in _canonical_ids(root):
        if other != canonical_id:
            assert set(facts[other]) == set(input_checkpoint.SEEDED_FACT_FIELDS)


def test_the_recorded_fact_satisfies_the_pure_rules_it_will_be_read_back_under(tmp_path):
    # The service writes what `fact_issues` checks, which is the whole reason `input-fact` populates
    # `tolerance_reasons` from the same function: a record that failed its own rule the moment it was
    # read back would be one rule with two spellings.
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,))
    assert result.ok, result.to_json()

    manifest = _bound_manifest(root)
    answered = [fact for fact in _current(root)["facts"] if "state" in fact]
    # Both halves asserted, because either alone is vacuous: with the verb broken and refusing
    # everything, no fact carries a `state` and the loop below would execute zero assertions while
    # still passing -- which is exactly what this test did before review round 3.
    assert len(answered) == 1
    for fact in answered:
        assert input_checkpoint.fact_issues(fact, manifest=manifest) == ()


def test_a_recorded_fact_leaves_the_rest_unrecorded(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]

    result = _record(root, canonical_id, evidence_refs=(intake,))

    assert result.data["unrecorded"] == [
        other for other in _canonical_ids(root) if other != canonical_id
    ]
    assert input_checkpoint.unrecorded(_current(root)) == tuple(result.data["unrecorded"])


def test_the_record_result_carries_the_documented_shape(tmp_path):
    root = _open_session(tmp_path)
    started = _start(root)
    intake = _evidence(root, tmp_path)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,))

    assert set(result.data) == {
        "session",
        "input_checkpoint_id",
        "canonical_id",
        "state",
        "fact",
        "unrecorded",
        "object",
        "path",
        "content_hash",
    }
    assert result.data["input_checkpoint_id"] == started.data["input_checkpoint_id"]
    assert result.data["state"] == input_checkpoint.STATE_EXACT


def test_the_record_audit_entry_names_the_fact_and_the_state(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]

    result = _record(root, canonical_id, evidence_refs=(intake,))

    entry = _audit(root)[-1]
    assert entry["event_type"] == assessment_session.INPUT_FACT_RECORDED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    assert entry["detail"]["canonical_id"] == canonical_id
    assert entry["detail"]["state"] == input_checkpoint.STATE_EXACT
    assert entry["detail"]["recorded_by"] == OPERATOR
    assert entry["detail"]["content_hash"] == result.data["content_hash"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "input_checkpoint_id",
        "canonical_id",
        "state",
        "recorded_by",
        "evidence_refs",
        "content_hash",
    ]


@pytest.mark.parametrize(
    "state",
    [
        input_checkpoint.STATE_EXACT,
        input_checkpoint.STATE_MISSING,
        input_checkpoint.STATE_UNINSPECTABLE,
    ],
)
def test_every_state_but_accepted_lossy_is_recorded_without_a_tolerance(tmp_path, state):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]

    result = _record(root, canonical_id, state=state, evidence_refs=(intake,))

    assert result.ok, result.to_json()
    assert result.data["fact"]["state"] == state
    assert "tolerance_claim" not in result.data["fact"]
    assert "tolerance_reasons" not in result.data["fact"]


def test_accepted_lossy_records_every_matching_gap_reason_verbatim(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]

    result = _record(
        root,
        canonical_id,
        state=input_checkpoint.STATE_ACCEPTED_LOSSY,
        tolerance_claim=dict(SHARED_GAP_CLAIM),
        evidence_refs=(intake,),
    )

    assert result.ok, result.to_json()
    fact = result.data["fact"]
    assert fact["tolerance_claim"] == SHARED_GAP_CLAIM
    assert fact["tolerance_reasons"] == list(
        input_checkpoint.declared_tolerance_reasons(_bound_manifest(root), **SHARED_GAP_CLAIM)
    )
    assert len(fact["tolerance_reasons"]) == 2


def test_a_mapping_rule_alone_satisfies_the_identity_rule(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)

    result = _record(
        root,
        _canonical_ids(root)[0],
        expected_sut_id=None,
        mapping_rule="canonical id, lowercased, with `/` replaced by `_`",
        evidence_refs=(intake,),
    )

    assert result.ok, result.to_json()
    assert "expected_sut_id" not in result.data["fact"]
    assert result.data["fact"]["mapping_rule"].startswith("canonical id")


def test_both_the_id_and_the_rule_together_are_accepted(tmp_path):
    # At least one, not exactly one: a rule and the id it produced for this fact are different facts,
    # and recording each is not a contradiction (`input-checkpoint-record.schema.json`'s own words).
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)

    result = _record(
        root,
        _canonical_ids(root)[0],
        mapping_rule="canonical id with the project prefix stripped",
        evidence_refs=(intake,),
    )

    assert result.ok, result.to_json()
    assert "expected_sut_id" in result.data["fact"]
    assert "mapping_rule" in result.data["fact"]


def test_recording_a_fact_again_replaces_the_answer_and_is_audited(tmp_path):
    # A correction while the checkpoint is in progress. The previous version of the document stays
    # on disk orphaned rather than being deleted, and the audit trail carries both acts.
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]
    _record(root, canonical_id, evidence_refs=(intake,))

    result = _record(
        root,
        canonical_id,
        state=input_checkpoint.STATE_UNINSPECTABLE,
        evidence_refs=(intake,),
        inspection_method="the SUT exposes no way to read this back",
    )

    assert result.ok, result.to_json()
    facts = {fact["canonical_id"]: fact for fact in _current(root)["facts"]}
    assert facts[canonical_id]["state"] == input_checkpoint.STATE_UNINSPECTABLE
    assert facts[canonical_id]["inspection_method"] == "the SUT exposes no way to read this back"
    recorded = [
        entry
        for entry in _audit(root)
        if entry["event_type"] == assessment_session.INPUT_FACT_RECORDED_OPERATION_TYPE
    ]
    assert len(recorded) == 2


def test_a_re_recorded_fact_keeps_no_field_of_the_answer_it_replaces(tmp_path):
    # The first answer uses every optional field, the second none of them but the identity. An entry
    # merged into the old one would still be schema-valid with the old note or mapping rule in it.
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]
    first = _record(
        root,
        canonical_id,
        state=input_checkpoint.STATE_ACCEPTED_LOSSY,
        mapping_rule="the canonical name, upper-cased",
        tolerance_claim=SHARED_GAP_CLAIM,
        note="read from the exported file",
        evidence_refs=(intake,),
    )
    assert first.ok, first.to_json()
    optional = {"mapping_rule", "tolerance_claim", "tolerance_reasons", "notes"}
    assert optional <= set(first.data["fact"])

    second = _record(root, canonical_id, evidence_refs=(intake,))

    assert second.ok, second.to_json()
    recorded = _current(root)["facts"][0]
    assert recorded == second.data["fact"]
    assert set(recorded) == {
        *input_checkpoint.SEEDED_FACT_FIELDS,
        "state",
        "expected_sut_id",
        "inspection_method",
        "evidence_refs",
        "recorded_by",
        "recorded_at",
    }


def test_record_refuses_a_canonical_id_the_manifest_does_not_select(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, "ref-invented-1", evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-fact-unknown"]
    assert "ref-invented-1" in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_fact_naming_neither_an_id_nor_a_rule(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], expected_sut_id=None, evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-fact-invalid"]
    assert input_checkpoint.REASON_SUT_IDENTITY_MISSING in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_fact_with_no_inspection_method(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], inspection_method="", evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-fact-invalid"]
    assert input_checkpoint.REASON_INSPECTION_METHOD_MISSING in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_fact_citing_no_evidence(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=())

    assert [issue.code for issue in result.issues] == ["input-fact-invalid"]
    assert input_checkpoint.REASON_EVIDENCE_REFS_MISSING in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_names_every_fault_at_once(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        expected_sut_id=None,
        inspection_method="",
        evidence_refs=(),
    )

    assert [issue.code for issue in result.issues] == ["input-fact-invalid"]
    message = result.issues[0].message
    assert input_checkpoint.REASON_SUT_IDENTITY_MISSING in message
    assert input_checkpoint.REASON_INSPECTION_METHOD_MISSING in message
    assert input_checkpoint.REASON_EVIDENCE_REFS_MISSING in message
    _wrote_nothing(root, before)


def test_record_refuses_a_state_outside_the_frozen_four(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], state="probably-fine", evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-fact-invalid"]
    assert input_checkpoint.REASON_STATE_UNRECOGNIZED in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_accepted_lossy_with_no_tolerance_claim(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        state=input_checkpoint.STATE_ACCEPTED_LOSSY,
        evidence_refs=(intake,),
    )

    assert [issue.code for issue in result.issues] == ["input-fact-tolerance-invalid"]
    assert input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_tolerance_claim_on_any_other_state(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        tolerance_claim=dict(SHARED_GAP_CLAIM),
        evidence_refs=(intake,),
    )

    assert [issue.code for issue in result.issues] == ["input-fact-tolerance-invalid"]
    assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNEXPECTED in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_tolerance_claim_the_frozen_bundle_does_not_declare(tmp_path):
    # The whole of what makes `accepted-lossy` verified rather than asserted.
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        state=input_checkpoint.STATE_ACCEPTED_LOSSY,
        tolerance_claim={"layer": "verification", "operation": "test"},
        evidence_refs=(intake,),
    )

    assert [issue.code for issue in result.issues] == ["input-fact-tolerance-invalid"]
    assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_a_malformed_tolerance_claim(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        state=input_checkpoint.STATE_ACCEPTED_LOSSY,
        tolerance_claim={"layer": "architecture"},
        evidence_refs=(intake,),
    )

    assert [issue.code for issue in result.issues] == ["input-fact-tolerance-invalid"]
    assert input_checkpoint.REASON_TOLERANCE_CLAIM_MALFORMED in result.issues[0].message
    _wrote_nothing(root, before)


def test_record_refuses_an_evidence_ref_this_session_does_not_track(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    before = _snapshot(root)

    result = _record(
        root,
        _canonical_ids(root)[0],
        evidence_refs=(assessment_session.EVIDENCE_ID_PREFIX + "0" * 32,),
    )

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    _wrote_nothing(root, before)


def test_record_refuses_a_session_with_no_input_checkpoint(tmp_path):
    root = _open_session(tmp_path)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-checkpoint-missing"]
    _wrote_nothing(root, before)


def test_record_refuses_a_closed_checkpoint(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,), closed=True
    )
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["input-checkpoint-closed"]
    _wrote_nothing(root, before)


def test_record_refuses_a_recorder_who_is_not_an_operator(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root, _canonical_ids(root)[0], evidence_refs=(intake,), recorded_by=REVIEWER["id"]
    )

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    _wrote_nothing(root, before)


def test_record_refuses_a_recorder_the_register_does_not_carry(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    before = _snapshot(root)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,), recorded_by="nobody")

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    _wrote_nothing(root, before)


def test_the_earliest_broken_rule_is_the_one_refused_with(tmp_path):
    """Every rule broken at once, one more per step and from the last to the first. Nothing a step
    broke is repaired, so a refusal that is not the newest one means that two questions changed
    places."""
    root = _open_session(tmp_path)
    _start(root)
    arguments = {
        "canonical_id": _canonical_ids(root)[0],
        "evidence_refs": (_evidence(root, tmp_path),),
    }
    unknown = assessment_session.EVIDENCE_ID_PREFIX + "0" * 32
    steps = [
        # No rule asks about an empty note; the schema of the record refuses it.
        ({"note": ""}, "input-checkpoint-invalid", "not schema-valid"),
        ({"actor": ""}, "operation-invalid", "actor"),
        ({"recorded_by": "nobody"}, "participant-unknown", "'nobody'"),
        ({"evidence_refs": (unknown,)}, "evidence-unknown", unknown),
        (
            {"inspection_method": ""},
            "input-fact-invalid",
            input_checkpoint.REASON_INSPECTION_METHOD_MISSING,
        ),
        ({"canonical_id": "ref-req-none"}, "input-fact-unknown", "'ref-req-none'"),
    ]
    before, audited = _snapshot(root), _audit(root)

    for broken, code, named in steps:
        arguments.update(broken)
        result = _record(root, **arguments)

        assert [issue.code for issue in result.issues] == [code], (broken, result.to_json())
        assert named in result.issues[0].message, broken

    _wrote_nothing(root, before)
    assert _audit(root) == audited


def test_record_takes_the_lock_before_it_loads_the_manifest(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    # Read before the spy is installed: the spy asserts the lock is held at the instant the manifest
    # is read, and this module's own helpers read it too.
    canonical_id = _canonical_ids(root)[0]
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    assert _record(root, canonical_id, evidence_refs=(intake,)).ok

    assert order[:2] == ["lock", "load"]


def test_record_acts_on_the_superseding_checkpoint(tmp_path):
    root = _open_session(tmp_path)
    first = _start(root).data["input_checkpoint_id"]
    second = _start(root, supersedes=first).data["input_checkpoint_id"]
    intake = _evidence(root, tmp_path)

    result = _record(root, _canonical_ids(root)[0], evidence_refs=(intake,))

    assert result.data["input_checkpoint_id"] == second
    assert input_checkpoint.unrecorded(_document(root, f"checkpoint-{first}")) == tuple(
        _canonical_ids(root)
    )
