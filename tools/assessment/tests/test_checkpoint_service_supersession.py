"""Checkpoints that supersede one another: the evidence bound along the chain, the re-record, and
the one current outcome of a control point."""

from __future__ import annotations

from pathlib import Path

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._checkpoints import (
    DIGEST_A,
    OPERATOR,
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
from tools.assessment.tests._session_records import ACTOR, _open_session
from tools.assessment.workbench import (
    assessment_session,
    session_manifest,
    trial_records,
    trial_service,
)


def _bind_intake_to_checkpoint(root: Path, intake_id: str, checkpoint_ref: str) -> None:
    name = assessment_session._evidence_object_name(intake_id)
    document = _document(root, name)
    document["binding"]["checkpoint_ref"] = checkpoint_ref
    _workbench_fixtures.retrack_as_recorded(root, name, document)


# --------------------------------------------------------------------------
# The checkpoint binding dimension, across the supersedes chain
# --------------------------------------------------------------------------


def test_evidence_bound_to_a_superseded_checkpoint_still_binds_through_the_chain(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)
    first = _record(root, trial_ref=trial_id, status="Blocked", evidence_refs=(intake,))
    _bind_intake_to_checkpoint(root, intake, first.data["checkpoint_record_id"])
    second = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        evidence_refs=(intake,),
        supersedes=first.data["checkpoint_record_id"],
    )
    assert second.ok, second.to_json()

    third = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        evidence_refs=(intake,),
        supersedes=second.data["checkpoint_record_id"],
    )

    assert third.ok, third.to_json()
    assert third.data["governing"] == intake


def test_evidence_bound_to_another_checkpoint_is_excluded_from_the_claim(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)
    other = _record(root, trial_ref=trial_id, control_point_index=1)
    _bind_intake_to_checkpoint(root, intake, other.data["checkpoint_record_id"])

    result = _record(root, trial_ref=trial_id, status="Pass", evidence_refs=(intake,))

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]


def test_an_item_bound_to_no_checkpoint_is_not_excluded(tmp_path):
    # `unbound-to-checkpoint` is the common case: a `chk-` id is minted at record time, so evidence
    # collected earlier cannot cite one.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)

    result = _record(root, trial_ref=trial_id, status="Pass", evidence_refs=(intake,))

    assert result.ok, result.to_json()


def test_session_level_evidence_is_not_excluded_by_the_checkpoints_trial(tmp_path):
    """Every cited item is classified against the **checkpoint's** trial, and trial-less evidence
    still takes part.

    The comment this test used to carry was wrong, and the design it defended had a hole (review
    round 5). It claimed handing every item the checkpoint's trial "would manufacture a spurious
    `trial-mismatch` on legitimately session-level evidence" -- but `classify_admissibility`'s trial
    block is an `if/elif` chain whose second branch is `elif trial_ref is None`, so an item naming no
    trial never reaches the comparison at all, with or without a trial argument. It comes back
    `unbound-to-trial`, which is deliberately not a `BINDING_FAILURE_REASONS` member, so it is
    considered for the claim exactly as it is here. The assertion was right; the reason was not.
    """
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    session_level = _evidence(root, tmp_path, name="session-level")

    result = _record(root, trial_ref=trial_id, status="Pass", evidence_refs=(session_level,))

    assert result.ok, result.to_json()
    assert result.data["governing"] == session_level


def test_evidence_bound_to_another_trial_cannot_govern_this_checkpoints_pass(tmp_path):
    """The hole the old design left, closed (review round 5).

    An item bound to trial A resolved cleanly against the trial it *named*, so it came back
    `independently-obtained` and governed a `Pass` recorded for trial B -- reachable through
    supported commands only, with `excluded: []` and no diagnostic anywhere, and `validate` and
    `close` reusing the same derivation stayed clean too. A checkpoint answers one control point of
    **one attempt**: its `Pass` may rest on evidence collected within that attempt or outside every
    attempt, and on nothing else.
    """
    root = _open_session(tmp_path)
    other_trial = _start_trial(root)
    this_trial = _start_trial(root)
    elsewhere = _evidence(root, tmp_path, name="collected-in-trial-a", trial_ref=other_trial)

    result = _record(root, trial_ref=this_trial, status="Pass", evidence_refs=(elsewhere,))

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]
    assert result.data["excluded"] == [elsewhere]
    assert result.data["governing"] is None


def test_a_cross_trial_item_is_excluded_rather_than_refused_for_a_fail(tmp_path):
    # Exclusion from the claim, not a refusal of the record: `Fail`, `Blocked` and `N/A` carry
    # neither the governing requirement nor the conflict one, so the item is reported as excluded
    # and the observation is still recordable.
    root = _open_session(tmp_path)
    other_trial = _start_trial(root)
    this_trial = _start_trial(root)
    elsewhere = _evidence(root, tmp_path, name="collected-in-trial-a", trial_ref=other_trial)

    result = _record(root, trial_ref=this_trial, status="Fail", evidence_refs=(elsewhere,))

    assert result.ok, result.to_json()
    assert result.data["excluded"] == [elsewhere]


# --------------------------------------------------------------------------
# Supersession
# --------------------------------------------------------------------------


def test_a_re_record_tracks_both_records_and_the_audit_trail_names_both(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, status="Blocked")

    second = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        supersedes=first.data["checkpoint_record_id"],
    )

    layout = _layout(root)
    assert session_manifest._tracks_checkpoint(layout, first.data["checkpoint_record_id"])
    assert session_manifest._tracks_checkpoint(layout, second.data["checkpoint_record_id"])
    document = _document(root, second.data["object"])
    assert document["supersedes"] == first.data["checkpoint_record_id"]
    detail = _audit(root)[-1]["detail"]
    assert detail["checkpoint_record_id"] == second.data["checkpoint_record_id"]
    assert detail["supersedes"] == first.data["checkpoint_record_id"]


def test_a_doubled_citation_is_one_citation(tmp_path):
    """`_cited`'s rule, over both of this verb's citation lists.

    An item named twice is one item the record rests on, not two -- and a derivation over the
    doubled list would rank one document against itself, which `precedence` would report as a
    conflict between an item and its own copy. The gate record's equivalent was tested from the
    start; these two were not."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    blocked = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second, first),
        subject_artifact_digest=DIGEST_A,
    )
    assert blocked.ok, blocked.to_json()
    assert blocked.data["evidence_refs"] == [first, second]
    assert _document(root, blocked.data["object"])["evidence_refs"] == [first, second]

    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution, resolution),
        subject_artifact_digest=DIGEST_A,
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert passed.ok, passed.to_json()
    assert passed.data["resolution_refs"] == [resolution]
    assert _document(root, passed.data["object"])["resolution_refs"] == [resolution]


def test_a_supersedes_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        supersedes=assessment_session.CHECKPOINT_ID_PREFIX + "f" * 32,
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    assert _snapshot(root) == before


# --------------------------------------------------------------------------
# One control point, one current outcome
# --------------------------------------------------------------------------
#
# The other half of supersession, and the half nothing enforced until review round 3. A superseded
# record no longer answers its control point (`session_close_checks._unrecorded_control_points`),
# the read view reports `superseded_by` as *this* outcome's correction, and M3C reads one verdict
# per control point -- so a `supersedes` pointing anywhere but at this control point's current
# record either erases an answer or leaves two standing, and neither is detectable afterwards.


def test_a_second_record_for_an_already_answered_control_point_is_refused(tmp_path):
    """Two current records for one control point would be two contradictory outcomes with no rule
    saying which governs, and nothing downstream could pick between them: `close`'s completeness
    check counts the control point as answered, `superseded_by` is `None` on both, and
    `session validate` had nothing to say. The correction is a superseding record, always."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, status="Fail")
    assert first.ok, first.to_json()
    before = _snapshot(root)

    result = _record(root, trial_ref=trial_id, status="N/A")

    assert [issue.code for issue in result.issues] == ["checkpoint-exists"]
    assert first.data["checkpoint_record_id"] in result.issues[0].message
    assert "--supersedes" in result.issues[0].message
    assert result.issues[0].location == "control_point_index"
    assert _snapshot(root) == before


def test_a_second_record_is_accepted_once_it_supersedes_the_current_one(tmp_path):
    """The refusal above is about a *second current* answer, not about a second record: the
    supported correction still works, and works repeatedly."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, status="Blocked")
    second = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        supersedes=first.data["checkpoint_record_id"],
    )
    assert second.ok, second.to_json()

    third = _record(
        root,
        trial_ref=trial_id,
        status="N/A",
        supersedes=second.data["checkpoint_record_id"],
    )

    assert third.ok, third.to_json()
    assert third.data["supersedes"] == second.data["checkpoint_record_id"]


def test_another_control_point_of_the_same_trial_is_not_already_answered(tmp_path):
    """The rule is per `(trial, control point)`, not per trial: the fixture plan declares two
    control points and each is answered on its own."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, control_point_index=0)
    assert first.ok, first.to_json()

    second = _record(root, trial_ref=trial_id, control_point_index=1)

    assert second.ok, second.to_json()
    assert second.data["control_point_index"] == 1


def test_the_same_control_point_of_another_trial_is_not_already_answered(tmp_path):
    """And per trial as well as per index: two attempts at one test case are two attempts, and the
    control point of each is answered by its own record."""
    root = _open_session(tmp_path)
    first_trial = _start_trial(root)
    assert _record(root, trial_ref=first_trial).ok
    result = trial_service.close_trial(
        root,
        trial_id=first_trial,
        final_state="the export completed",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert result.ok, result.to_json()
    second_trial = _start_trial(root)

    second = _record(root, trial_ref=second_trial)

    assert second.ok, second.to_json()


def test_superseding_an_already_superseded_record_is_refused_naming_the_current_one(tmp_path):
    """`start_input_checkpoint`'s rule, applied to the other checkpoint kind: superseding a record
    that is already superseded would leave two records nothing supersedes, and "which one answers
    this control point" would have no single answer. Not a missing record -- the existence of a
    different current one, which is what the refusal names."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, status="Blocked")
    second = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        supersedes=first.data["checkpoint_record_id"],
    )
    assert second.ok, second.to_json()
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status="N/A",
        supersedes=first.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-exists"]
    assert second.data["checkpoint_record_id"] in result.issues[0].message
    assert _snapshot(root) == before


def test_superseding_a_record_for_another_control_point_is_refused(tmp_path):
    """Accepted before review round 3, and every consequence of it was silent: the superseded
    record stopped answering control point 0, so `session close` reported it missing with no
    explanation; the read view named a record about control point 1 as its correction; and the
    fourth binding dimension counted evidence collected against an unrelated control point as
    bound, because the chain feeds `_cited_items`."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id, control_point_index=0)
    assert first.ok, first.to_json()
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        control_point_index=1,
        supersedes=first.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-invalid"]
    assert result.issues[0].location == "supersedes"
    assert _snapshot(root) == before


def test_superseding_a_record_of_another_trial_is_refused(tmp_path):
    """The pair is `(trial_ref, control_point_index)`: one attempt's outcome is not the other's,
    even at the same index of the same test case."""
    root = _open_session(tmp_path)
    first_trial = _start_trial(root)
    first = _record(root, trial_ref=first_trial)
    assert first.ok, first.to_json()
    result = trial_service.close_trial(
        root,
        trial_id=first_trial,
        final_state="the export completed",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert result.ok, result.to_json()
    second_trial = _start_trial(root)
    before = _snapshot(root)

    refused = _record(
        root,
        trial_ref=second_trial,
        supersedes=first.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in refused.issues] == ["checkpoint-invalid"]
    assert refused.issues[0].location == "supersedes"
    assert _snapshot(root) == before


def test_the_superseded_control_point_check_runs_before_anything_is_written(tmp_path):
    """Both refusals are ordered with the rest: nothing is written, and the trial's own
    `checkpoint_refs` back-reference has not grown either."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _record(root, trial_ref=trial_id)
    before_trial = trial_records.load_trial(_layout(root), trial_id)

    _record(root, trial_ref=trial_id)
    _record(
        root,
        trial_ref=trial_id,
        control_point_index=1,
        supersedes=first.data["checkpoint_record_id"],
    )

    assert trial_records.load_trial(_layout(root), trial_id) == before_trial
