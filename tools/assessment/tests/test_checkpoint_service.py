"""`checkpoint_service.record_checkpoint` -- the recorded operator result, and the conflict rule.

Four properties carry this module, and the first is the one the plan calls *the single most
important rule this plan adds*:

1. **A conflict is never passed by assertion.** The service *derives* the conflict answer over
   exactly the cited intakes, for the record's one `claim_type`, through the one resolution-aware
   spelling `admissibility.precedence_with_resolutions` -- nothing about a conflict is supplied by
   the caller. `status: Pass` is refused while any pair stands (`checkpoint-conflict-unresolved`,
   naming them) and refused again when no admissible cited item *governs* the claim
   (`checkpoint-ungoverned`). `Fail`, `Blocked` and `N/A` carry neither requirement: a conflict does
   not stop an assessor recording what they observed, it stops them recording a pass.

2. **A resolution is cited, never asserted.** A checkpoint citing an `unresolvable` resolution is
   pinned to `Blocked` (`checkpoint-blocked-by-resolution`); a covering `subject-mismatch` resolution
   removes the pair and names the winner, so the re-record carrying `supersedes` may reach `Pass`.

3. **The wrap is validated before it is wrapped.** M1's frozen `operator-checkpoint` document is
   assembled and validated against its own schema *first*, so a wrapper that validates cannot hide an
   embedded document that does not.

4. **The back-reference is maintained by the service, in the same commit.** `checkpoint_refs` on the
   cited trial grows by exactly the new id -- the one carve-out that writes a `closed` trial, and
   the reason both trial content hashes are in the audit `detail`.

Every session here is reached through `_workbench_fixtures.make_open_session`, never assembled by
hand, for the reason that fixture's docstring gives. The two states no verb can reach yet -- a
recorded evidence *resolution* (Task 10) and an intake bound to a checkpoint (Task 12) -- are the
only documents written by hand, and each is written schema-valid through the store, so the reader
under test still re-hashes and re-validates what it reads.

This file covers the record, its back-reference, its control point, the refusals, the reader's
re-checks and the commit protocol. The rest of the group has its own files:

- `test_checkpoint_service_conflicts.py`: properties 1 and 2, and which evidence supports a `Pass`;
- `test_checkpoint_service_supersession.py`: the `supersedes` chain, and one current outcome per
  control point;
- `test_checkpoint_service_view.py`: `get_checkpoint_view` and its defensive readers;
- `test_checkpoint_service_oracle.py`: a `Pass` against the architecture oracle, over the sessions
  of `_epb_session`.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import admissibility, schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._checkpoints import (
    DIGEST_A,
    DIGEST_B,
    OPERATOR,
    TEST_CASE,
    _audit,
    _conflicting_pair,
    _document,
    _evidence,
    _layout,
    _record,
    _snapshot,
    _start_trial,
    _write_resolution,
)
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
    bound_plan,
    checkpoint_records,
    checkpoint_rules,
    checkpoint_service,
    evidence_service,
    lock,
    participant_register,
    resolution_service,
    session_manifest,
    session_service,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.errors import WorkbenchError

#: The one verb this module writes with. Named as a tuple so the two protocol tests below read the
#: same way as their siblings in `test_input_checkpoint_service.py` and `test_gate_execution_
#: service.py`, which have three and one respectively.
_WRITING_VERBS = ("record_checkpoint",)


def _writing_verbs(tmp_path: Path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    return root, {"record_checkpoint": lambda: _record(root, trial_ref=trial_id)}


# --------------------------------------------------------------------------
# The fixture plan now carries real control points
# --------------------------------------------------------------------------


def test_the_fixture_plan_gives_every_test_case_real_control_points(tmp_path):
    # No checkpoint can resolve an index against a test case that declares none, which is why the
    # shared fixture's plan carries them from this task on. Asserted here rather than assumed:
    # every index below addresses *this* array.
    root = _open_session(tmp_path)
    cases = bound_plan.bound_test_cases(_layout(root), purpose="a checkpoint answers")

    assert [case["id"] for case in cases] == [TEST_CASE]
    assert list(cases[0]["control_points"]) == list(_workbench_fixtures.FIXTURE_CONTROL_POINTS)
    assert len(_workbench_fixtures.FIXTURE_CONTROL_POINTS) >= 2
    assert all(
        isinstance(text, str) and text for text in _workbench_fixtures.FIXTURE_CONTROL_POINTS
    )


def test_the_control_points_are_a_fixture_parameter(tmp_path):
    # A test case with *no* control points is a refusal a test has to be able to reach, exactly as
    # a manifest selecting no facts is.
    root = _open_session(tmp_path, control_points=())
    cases = bound_plan.bound_test_cases(_layout(root), purpose="a checkpoint answers")

    assert cases[0]["control_points"] == []


def test_the_composed_fixture_reaches_a_session_with_a_recorded_checkpoint(tmp_path):
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    layout = _layout(root)
    records = checkpoint_records.load_checkpoints(layout)

    assert len(records) == 1
    assert session_manifest._tracks_checkpoint(layout, records[0]["checkpoint_record_id"])


# --------------------------------------------------------------------------
# What one recorded operator result is
# --------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["Fail", "Blocked", "N/A"])
def test_a_checkpoint_is_recorded_for_every_status_that_needs_no_evidence(tmp_path, status):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id, status=status)

    assert result.ok, result.to_json()
    assert result.data["status"] == status
    document = _document(root, result.data["object"])
    assert document["checkpoint"]["status"] == status


def test_a_pass_is_recorded_when_an_admissible_cited_item_governs_the_claim(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)

    result = _record(root, trial_ref=trial_id, status="Pass", evidence_refs=(intake,))

    assert result.ok, result.to_json()
    assert result.data["governing"] == intake
    assert result.data["unresolved"] == []


def test_the_record_carries_the_session_bindings_and_wraps_the_frozen_shape_whole(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)

    result = _record(
        root,
        trial_ref=trial_id,
        control_point_index=1,
        status="Pass",
        evidence_refs=(intake,),
        subject_artifact_digest=DIGEST_A,
        note="the second control point held",
    )

    document = _document(root, result.data["object"])
    record_id = result.data["checkpoint_record_id"]
    assert record_id.startswith(assessment_session.CHECKPOINT_ID_PREFIX)
    assert document["checkpoint_record_id"] == record_id
    assert document["session_id"] == _layout(root).session_id
    assert document["trial_ref"] == trial_id
    assert document["control_point_index"] == 1
    assert document["control_point"] == _workbench_fixtures.FIXTURE_CONTROL_POINTS[1]
    assert document["claim_type"] == admissibility.CLAIM_STATE
    assert document["subject_artifact_digest"] == DIGEST_A
    assert document["evidence_refs"] == [intake]
    assert document["resolution_refs"] == []
    assert document["recorded_by"] == OPERATOR
    assert "supersedes" not in document
    # M1's frozen shape, whole, with the one id written into both halves.
    checkpoint = document["checkpoint"]
    assert checkpoint["checkpoint_id"] == record_id
    assert checkpoint["test_case_ref"] == TEST_CASE
    assert checkpoint["status"] == "Pass"
    assert checkpoint["performed_by"] == OPERATOR
    assert checkpoint["evidence_refs"] == [intake]
    assert checkpoint["notes"] == "the second control point held"
    assert "review" not in checkpoint


def test_no_derived_conflict_answer_reaches_the_record(tmp_path):
    # Derived on every read and stored nowhere -- `admissibility.py`'s own rule, and the schema is
    # `unevaluatedProperties: false` with no property one could be written to.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)

    result = _record(root, trial_ref=trial_id, status="Pass", evidence_refs=(intake,))

    document = _document(root, result.data["object"])
    for absent in ("governing", "unresolved", "admissibility", "conflicts", "precedence"):
        assert absent not in document


def test_the_record_is_filed_under_the_slot_its_own_id_names(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id)

    record_id = result.data["checkpoint_record_id"]
    assert result.data["object"] == assessment_session._checkpoint_object_name(record_id)
    layout = _layout(root)
    assert session_manifest._tracks_checkpoint(layout, record_id)
    assert not session_manifest._tracks_input_checkpoint(layout, record_id)
    assert Path(result.data["path"]).parent.name == assessment_session.CHECKPOINTS_CATEGORY


def test_the_review_pair_is_recorded_inside_the_frozen_shape(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(
        root,
        trial_ref=trial_id,
        reviewed_by=REVIEWER["id"],
        execution_independent=True,
    )

    document = _document(root, result.data["object"])
    assert document["checkpoint"]["review"] == {
        "reviewed_by": REVIEWER["id"],
        "execution_independent": True,
    }
    assert result.data["independence"]["separate_reviewer"] is True


def test_half_a_review_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, reviewed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["review-incomplete"]
    assert _snapshot(root) == before


def test_the_recording_audit_entry_names_both_trial_content_hashes(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    trial_before = _document(root, assessment_session._trial_object_name(trial_id))

    result = _record(root, trial_ref=trial_id)

    entry = _audit(root)[-1]
    assert entry["event_type"] == assessment_session.CHECKPOINT_RECORDED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    detail = entry["detail"]
    assert detail["checkpoint_record_id"] == result.data["checkpoint_record_id"]
    assert detail["trial_ref"] == trial_id
    assert detail["status"] == "Fail"
    assert detail["content_hash"] == result.data["content_hash"]
    # Both halves of the one carve-out that writes a closed trial, so a correction to a
    # system-maintained back-reference is visible in the audit trail rather than only on disk.
    assert detail["trial_content_hash_before"] == storage.content_digest(trial_before)
    trial_after = _document(root, assessment_session._trial_object_name(trial_id))
    assert detail["trial_content_hash_after"] == storage.content_digest(trial_after)
    assert detail["trial_content_hash_before"] != detail["trial_content_hash_after"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "checkpoint_record_id",
        "trial_ref",
        "control_point_index",
        "status",
        "claim_type",
        "performed_by",
        "recorded_by",
        "evidence_refs",
        "resolution_refs",
        "supersedes",
        "trial_content_hash_before",
        "trial_content_hash_after",
        "content_hash",
    ]


def test_the_record_and_the_trials_back_reference_land_in_one_commit(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before, audited = _workbench_fixtures.read_session_manifest(root), _audit(root)

    result = _record(root, trial_ref=trial_id)

    assert result.ok, result.to_json()
    (entry,) = _audit(root)[len(audited) :]
    after = _workbench_fixtures.read_session_manifest(root)
    moved = {name for name, path in after["objects"].items() if before["objects"].get(name) != path}
    trial_object = assessment_session._trial_object_name(trial_id)
    assert moved == {result.data["object"], trial_object}
    # The one entry names the bytes the manifest tracks, of both documents.
    assert entry["detail"]["content_hash"] == storage.content_digest(
        _document(root, result.data["object"])
    )
    assert entry["detail"]["trial_content_hash_after"] == storage.content_digest(
        _document(root, trial_object)
    )
    assert result.data["trial_content_hash"] == entry["detail"]["trial_content_hash_after"]


def test_a_refused_commit_tracks_neither_the_record_nor_the_back_reference(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    trial_before = trial_records.load_trial(_layout(root), trial_id)
    protocol, stored = _protocol_snapshot(root), _snapshot(root)

    def refuse(*_args, **_kwargs):
        raise WorkbenchError(code="write-failed", message="planted", location="session.yaml")

    # The manifest is the commit point, and both documents are in the store by then.
    monkeypatch.setattr(storage, "atomic_replace_manifest", refuse)

    result = _record(root, trial_ref=trial_id)

    assert [issue.code for issue in result.issues] == ["write-failed"]
    assert _protocol_snapshot(root) == protocol
    assert checkpoint_records.load_checkpoints(_layout(root)) == []
    assert trial_records.load_trial(_layout(root), trial_id) == trial_before
    # One orphan of each: the commit was refused, not the write.
    orphans = [len(now[2]) - len(then[2]) for now, then in zip(_snapshot(root), stored)]
    assert orphans == [1, 1]


def test_recording_takes_the_lock_before_it_loads_the_manifest(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    assert _record(root, trial_ref=trial_id).ok

    assert order[:2] == ["lock", "load"]


# --------------------------------------------------------------------------
# The trial's back-reference
# --------------------------------------------------------------------------


def test_the_cited_trial_gains_exactly_the_new_id_and_nothing_else_changes(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    trial_object = assessment_session._trial_object_name(trial_id)
    before = _document(root, trial_object)

    result = _record(root, trial_ref=trial_id)

    after = _document(root, trial_object)
    assert after["checkpoint_refs"] == [result.data["checkpoint_record_id"]]
    assert {key: value for key, value in after.items() if key != "checkpoint_refs"} == {
        key: value for key, value in before.items() if key != "checkpoint_refs"
    }


def test_a_second_checkpoint_appends_to_the_same_back_reference(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    first = _record(root, trial_ref=trial_id, control_point_index=0)
    second = _record(root, trial_ref=trial_id, control_point_index=1)

    after = _document(root, assessment_session._trial_object_name(trial_id))
    assert after["checkpoint_refs"] == [
        first.data["checkpoint_record_id"],
        second.data["checkpoint_record_id"],
    ]


def test_a_closed_trial_still_takes_the_back_reference(tmp_path):
    # The one carve-out: a system-maintained back-reference is not an operator edit, and the
    # alternative leaves a field frozen at Release 0.1 permanently empty.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    closed = trial_service.close_trial(
        root,
        trial_id=trial_id,
        final_state="the export completed",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert closed.ok, closed.to_json()

    result = _record(root, trial_ref=trial_id)

    assert result.ok, result.to_json()
    after = _document(root, assessment_session._trial_object_name(trial_id))
    assert after["checkpoint_refs"] == [result.data["checkpoint_record_id"]]
    assert after["status"] == assessment_session.TRIAL_CLOSED_STATUS


def test_append_checkpoint_ref_returns_the_mutated_trial_without_writing_it(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    layout = _layout(root)
    record_id = assessment_session.CHECKPOINT_ID_PREFIX + "a" * 32

    updated = trial_service.append_checkpoint_ref(layout, trial_id, record_id)

    assert updated["checkpoint_refs"] == [record_id]
    # Returned rather than written: the write belongs to the one commit that also writes the
    # checkpoint, so the two documents can never disagree about what happened.
    assert _document(root, assessment_session._trial_object_name(trial_id))["checkpoint_refs"] == []


def test_append_checkpoint_ref_refuses_a_reference_the_schema_would_not_accept(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    layout = _layout(root)

    with pytest.raises(Exception) as excinfo:
        trial_service.append_checkpoint_ref(layout, trial_id, "not-a-checkpoint-id")

    assert excinfo.value.code == "trial-invalid"


def test_append_checkpoint_ref_does_not_repeat_an_id_it_already_carries(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    result = _record(root, trial_ref=trial_id)
    record_id = result.data["checkpoint_record_id"]

    updated = trial_service.append_checkpoint_ref(_layout(root), trial_id, record_id)

    assert updated["checkpoint_refs"] == [record_id]


def test_the_two_texts_that_denied_a_closed_trial_write_name_the_carve_out():
    # Both denying texts carry a dated amendment naming this single carve-out, because a rule the
    # code has an exception to and the prose does not is a rule a reader cannot trust.
    message = trial_service._closed_trial_issue(
        {"trial_id": "tri-x", "status": assessment_session.TRIAL_CLOSED_STATUS}, "recording"
    ).message
    assert "checkpoint_refs" in message
    assert "2026-09-04" in message

    schema_path = (
        Path(trial_service.__file__).resolve().parents[1]
        / "schemas"
        / "trial-execution-record.schema.json"
    )
    description = json.loads(schema_path.read_text(encoding="utf-8"))["properties"][
        "checkpoint_refs"
    ]["description"]
    assert "2026-09-04" in description
    assert "Empty on every record this milestone can write" in description
    assert "back-reference" in description


# --------------------------------------------------------------------------
# The control point is resolved through the bound plan
# --------------------------------------------------------------------------


def test_the_control_point_text_is_copied_verbatim_from_the_bound_plan(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    for index, text in enumerate(_workbench_fixtures.FIXTURE_CONTROL_POINTS):
        result = _record(root, trial_ref=trial_id, control_point_index=index)
        assert result.ok, result.to_json()
        assert result.data["control_point"] == text


@pytest.mark.parametrize(
    "index",
    [2, 7, -1, True, False, 1.0, "0", None],
    ids=["past-the-end", "far-past", "negative", "true", "false", "float", "string", "none"],
)
def test_an_index_outside_the_bound_test_cases_control_points_is_refused(tmp_path, index):
    """Ints only, and **`bool` is not an int here** though Python says it is: `True == 1` indexes
    the second control point and `False == 0` the first, so a caller handing this a flag would
    silently answer a control point it never named. A parametrize list of ints alone would not have
    noticed. `1.0`, `"0"` and `None` are the same question asked of the other shapes an argument
    arrives in."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, control_point_index=index)

    assert [issue.code for issue in result.issues] == ["control-point-unknown"]
    assert _snapshot(root) == before


def test_a_test_case_declaring_no_control_points_is_refused(tmp_path):
    root = _open_session(tmp_path, control_points=())
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id, control_point_index=0)

    assert [issue.code for issue in result.issues] == ["control-point-unknown"]


def test_a_single_control_point_test_case_answers_index_zero_and_nothing_else(tmp_path):
    """The boundary the shared fixture's two control points cannot reach.

    `test-case.schema.json` sets `control_points` `minItems: 1`, so a case declaring exactly one is
    the smallest legal plan a checkpoint can be recorded against -- and the one where "index into
    that array" and "the last index" are the same number. Index 0 records and copies the one text
    verbatim; index 1, which is a legal index of the *fixture's* array, is outside this one and is
    the same `control-point-unknown` refusal an index of 7 is.
    """
    only = "the exported ARXML is written to the path the instructions name"
    root = _open_session(tmp_path, control_points=(only,))
    trial_id = _start_trial(root)

    recorded = _record(root, trial_ref=trial_id, control_point_index=0)
    assert recorded.ok, recorded.to_json()
    assert recorded.data["control_point"] == only
    assert recorded.data["control_point_index"] == 0

    before = _snapshot(root)
    refused = _record(root, trial_ref=trial_id, control_point_index=1)
    assert [issue.code for issue in refused.issues] == ["control-point-unknown"]
    assert _snapshot(root) == before


def test_a_bound_test_case_whose_control_points_cannot_be_read_is_a_binding_refusal(tmp_path):
    root = _open_session(tmp_path, control_points="not an array")
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id)

    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]


# --------------------------------------------------------------------------
# Every refusal writes nothing
# --------------------------------------------------------------------------


def test_a_trial_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _record(root, trial_ref="tri-" + "0" * 32)

    assert [issue.code for issue in result.issues] == ["trial-unknown"]
    assert _snapshot(root) == before


def test_an_evidence_ref_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, evidence_refs=("evi-" + "0" * 32,))

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    assert _snapshot(root) == before


def test_a_resolution_ref_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, resolution_refs=("res-" + "0" * 32,))

    assert [issue.code for issue in result.issues] == ["resolution-unknown"]
    assert _snapshot(root) == before


def test_a_performer_who_does_not_hold_the_operator_role_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    assert _snapshot(root) == before


def test_the_recorder_is_resolved_without_a_role_requirement(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id, recorded_by=REVIEWER["id"])

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["recorded_by"] == REVIEWER["id"]


def test_a_recorder_the_register_does_not_carry_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, recorded_by="nobody")

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    assert _snapshot(root) == before


def test_a_status_outside_the_frozen_test_status_set_is_refused(tmp_path):
    # The embedded M1 document is validated against its own schema *before* it is wrapped, so a
    # wrapper that validates cannot hide an embedded document that does not.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, status="pass")

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert _snapshot(root) == before


def test_a_claim_type_outside_the_vocabulary_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, claim_type="whatever")

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert _snapshot(root) == before


# --------------------------------------------------------------------------
# Shape before semantics: a malformed `subject_artifact_digest`
#
# Added review round 9. `_status_refusal` consulted the caller's `subject_artifact_digest` before
# anything held it to the `sha256:` shape the record schema fixes, so `deadbeef` -- which is not a
# digest at all -- came back as `checkpoint-subject-mismatch`: a semantic ruling that the operator's
# digest disagrees with the evidence, about a value no evidence could ever have agreed with. The
# write was refused either way; what was wrong was the code and the order.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "deadbeef",
        "sha256:",
        "sha256:" + "0" * 63,
        "sha256:" + "0" * 65,
        "sha256:" + "A" * 64,
        "sha256:" + "0" * 64 + "\n",
        "\n" + "sha256:" + "0" * 64,
    ],
)
def test_a_subject_artifact_digest_that_is_not_a_digest_is_a_shape_refusal(tmp_path, value):
    """`checkpoint-invalid` at `subject_artifact_digest`, from the record schema's own
    `$defs/sha256_digest` pattern -- the same seven values
    `test_checkpoint_record_schema.py::test_the_subject_artifact_digest_is_held_to_the_sha256_pattern`
    holds that pattern to, asked here of the caller's argument instead of the assembled record."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, subject_artifact_digest=value)

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert result.issues[0].location == "subject_artifact_digest"
    assert _snapshot(root) == before


def test_a_malformed_subject_digest_is_refused_before_the_support_predicate(tmp_path):
    """The ordering this section exists for. Everything else about this record is governed: a `Pass`
    whose one cited item governs the claim and binds `DIGEST_B`. With `DIGEST_A` declared that is
    `checkpoint-subject-mismatch` (`test_checkpoint_service_conflicts.py::
    test_a_pass_may_not_rest_on_evidence_about_another_state_of_the_artifact`), and the point here
    is that a *malformed* digest is not that: nothing about the evidence is wrong, the value is not
    a digest.
    """
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    other_state = _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_B,
    )
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(other_state,),
        subject_artifact_digest="deadbeef",
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert result.issues[0].location == "subject_artifact_digest"
    assert _snapshot(root) == before


def test_a_malformed_subject_digest_is_refused_before_the_resolution_binding_rule(tmp_path):
    """The other consumer of the same argument. `_resolution_binding_refusal` compares a cited
    ruling's verified digest with this record's own, so a malformed value reached it too and came
    back as `resolution-subject-mismatch` -- the same inversion, one rule earlier.
    """
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    blocked = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_A,
    )
    assert blocked.ok, blocked.to_json()
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        supersedes=blocked.data["checkpoint_record_id"],
        subject_artifact_digest="deadbeef",
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert result.issues[0].location == "subject_artifact_digest"
    assert _snapshot(root) == before


def test_the_subject_digest_shape_is_read_from_the_schema_rather_than_respelled(tmp_path):
    """One spelling. The shape check of `checkpoint_records` and the record schema's own
    `sha256_digest` pattern are the same string, because the check reads it from the schema -- a
    second copy in Python is what would let a record the writer accepted be one the schema
    rejects."""
    document = schema.load_schema(assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME)

    assert (
        checkpoint_records._subject_digest_pattern()
        == document["$defs"]["sha256_digest"]["pattern"]
    )


def test_a_missing_session_is_refused(tmp_path):
    result = checkpoint_service.record_checkpoint(
        tmp_path / "nowhere",
        trial_ref="tri-" + "0" * 32,
        control_point_index=0,
        status="Fail",
        claim_type=admissibility.CLAIM_STATE,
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

    result = _record(root, trial_ref="tri-" + "0" * 32)

    assert [issue.code for issue in result.issues] == ["session-not-open"]


# --------------------------------------------------------------------------
# The reader re-checks on every read
# --------------------------------------------------------------------------


def test_another_sessions_checkpoint_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    other = _open_session(tmp_path, session_name="other", workspace_name="other-workspace")
    other_trial = _start_trial(other)
    foreign = _record(other, trial_ref=other_trial)
    document = _document(other, foreign.data["object"])
    _track(root, assessment_session.CHECKPOINTS_CATEGORY, foreign.data["object"], document)

    result = _record(root, trial_ref=trial_id, supersedes=foreign.data["checkpoint_record_id"])

    assert [issue.code for issue in result.issues] == ["checkpoint-session-mismatch"]


def test_a_checkpoint_filed_in_another_slot_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    recorded = _record(root, trial_ref=trial_id)
    document = _document(root, recorded.data["object"])
    other_id = assessment_session.CHECKPOINT_ID_PREFIX + "e" * 32
    _track(
        root,
        assessment_session.CHECKPOINTS_CATEGORY,
        assessment_session._checkpoint_object_name(other_id),
        document,
    )

    result = _record(root, trial_ref=trial_id, supersedes=other_id)

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]


def test_a_checkpoint_document_that_is_not_schema_valid_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    recorded = _record(root, trial_ref=trial_id)
    document = copy.deepcopy(_document(root, recorded.data["object"]))
    del document["claim_type"]
    _track(root, assessment_session.CHECKPOINTS_CATEGORY, recorded.data["object"], document)

    result = _record(root, trial_ref=trial_id, supersedes=recorded.data["checkpoint_record_id"])

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]


def test_load_checkpoints_reports_every_tracked_record_in_a_stable_order(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, control_point_index=0)
    second = _record(root, trial_ref=trial_id, control_point_index=1)

    records = checkpoint_records.load_checkpoints(_layout(root))

    assert sorted(record["checkpoint_record_id"] for record in records) == sorted(
        [first.data["checkpoint_record_id"], second.data["checkpoint_record_id"]]
    )
    assert records == checkpoint_records.load_checkpoints(_layout(root))
    # The input checkpoint shares the directory and is never read as a procedural record.
    assert all(
        record["checkpoint_record_id"].startswith(assessment_session.CHECKPOINT_ID_PREFIX)
        for record in records
    )


# --------------------------------------------------------------------------
# The service layering stays acyclic
# --------------------------------------------------------------------------


def test_the_role_policy_states_this_records_rule_where_the_others_are_stated():
    """A role check appearing in a service the attribution docstring says nothing about would be a
    second, unstated policy beside the one M3A-2a wrote down. The procedural checkpoint is the third
    act something other than a plan states a role for, so the policy gains a third stated rule --
    and says, in the same place, that `recorded_by` is held to none."""
    docstring = participant_register.resolve_attribution.__doc__
    assert "procedural" in docstring
    # Three as this milestone left it; M3C Task 6 states the fourth, for a comparison.
    assert "Those four are the whole policy" in docstring
    assert "Those three are the whole policy" not in docstring
    assert checkpoint_service.CHECKPOINT_PERFORMER_ROLE == "operator"


def test_the_derivation_goes_through_the_evidence_services_own_helper():
    # Integrity verification and collector registration are `_derive_admissibility`'s computations
    # and stay so: a checkpoint re-implementing them would be one rule with two spellings.
    signature = inspect.signature(evidence_service._derive_admissibility)
    assert signature.parameters["checkpoint_ref"].default is None
    assert signature.parameters["checkpoint_ref"].kind is inspect.Parameter.KEYWORD_ONLY
    source = inspect.getsource(checkpoint_service.record_checkpoint)
    assert "_derive_admissibility" in source
    assert "classify_admissibility" not in source
    # The two places a writer derives the answer, and the one derivation both of them ask.
    for derives in (
        checkpoint_service._prepared_checkpoint,
        resolution_service._checkpoint_precedence,
    ):
        source = inspect.getsource(derives)
        assert "checkpoint_rules._cited_items(" in source
        assert "classify_admissibility" not in source
    derivation = inspect.getsource(checkpoint_rules._cited_items)
    assert "evidence_service._derive_admissibility(" in derivation


# --------------------------------------------------------------------------
# The commit protocol, over every verb this module adds
# --------------------------------------------------------------------------
#
# Two conditions every other writing service in this package pins over its own verbs, and which
# M3A-2b's six writers had no coverage of at all until review round 3: another process holding the
# workspace lock, and a manifest carrying a `last_operation` whose audit entry was never appended.
# Both are refusals rather than waits or crashes, and both must leave what a reader resolves through
# exactly as it was.


@pytest.mark.parametrize("verb", _WRITING_VERBS)
def test_a_locked_workspace_refuses_every_writing_verb(tmp_path, verb):
    """`workspace-locked`, not a wait and not a crash: another process holding the lock is a fact
    about the workspace, and every other mutating service in the package pins it."""
    root, calls = _writing_verbs(tmp_path)
    before = _protocol_snapshot(root)

    with lock.acquire_workspace_lock(root):
        result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["workspace-locked"]
    assert _protocol_snapshot(root) == before


@pytest.mark.parametrize("verb", _WRITING_VERBS)
def test_an_unaudited_prior_operation_refuses_every_writing_verb(tmp_path, verb):
    """The commit protocol's precondition, over this module's writers: a manifest whose
    `last_operation` was never appended to the audit log is the one state the recoverable protocol
    exists to survive, and no further operation may be committed until `session repair` catches it
    up.

    What is asserted unchanged is the manifest and the audit trail, not the store: the precondition
    is checked inside `commit_workspace_change`, which runs after the content-addressed object is
    published, so the refused write leaves an orphan nothing names -- the protocol's own
    orphan-rather-than-delete rule, not a partial commit."""
    root, calls = _writing_verbs(tmp_path)
    log = root / "audit" / "audit-log.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    before = _protocol_snapshot(root)

    result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    assert _protocol_snapshot(root) == before
