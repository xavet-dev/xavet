"""Reading trials back (M3A-2a): `load_trial`, `load_trials` and the summaries made from them.

One property carries this file: **the readers re-check on every read**. A trial is re-validated
against its schema and against `TRIAL_STATUS_VALUES`, checked to be filed under the slot its own id
names, and checked to belong to this session -- every time, not only on the write that produced the
object, because a record that reached disk by any other route must not be readable. The tests for
that reach their states by hand-editing the manifest, which is labelled where it happens: no
supported command sequence produces another session's trial in this session's slot, and proving the
*read* refuses it is the whole point.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import REVIEWER
from tools.assessment.tests._trials import (
    ACTOR,
    INSTRUCTIONS_REF,
    OPERATOR,
    TEST_CASE,
    _action,
    _close,
    _document,
    _layout,
    _manifest,
    _open_session,
    _repoint,
    _snapshot,
    _started,
    _write_manifest,
    _wrote_nothing,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    lock,
    storage,
    trial_records,
)
from tools.assessment.workbench.errors import WorkbenchError, validate_tree


def _replace_trial_document(root: Path, object_name: str, document: dict) -> Path:
    """Publish `document` into `object_name`'s slot content-addressed, and repoint the manifest.

    Content-addressed rather than written over the existing file, deliberately: an out-of-band edit
    in place is `content-hash-mismatch` and that is a *different* refusal, already covered. What
    these tests are about is a document that hashes to its own name perfectly well and is
    nonetheless not this session's trial.
    """
    path = storage.write_content_addressed_object(
        root / assessment_session.TRIALS_CATEGORY, object_name, document
    )
    _repoint(root, object_name, path)
    return path


# --------------------------------------------------------------------------
# `load_trial` / `load_trials` -- re-validated and session-checked on every read
# --------------------------------------------------------------------------


def test_load_trial_returns_the_record_and_load_trials_returns_every_one(tmp_path):
    root = _open_session(tmp_path)
    first = _started(root)
    second = _started(root)
    _action(root, first)

    layout = _layout(root)
    assert trial_records.load_trial(layout, first)["trial_id"] == first
    assert len(trial_records.load_trial(layout, first)["actions"]) == 1

    trials = trial_records.load_trials(layout)
    assert [trial["trial_id"] for trial in trials] == sorted({first, second})
    # Ordered by tracked-object name, which is `trial-` + the id: arbitrary but *stable*, so two
    # reads of an unchanged session report the same sequence.
    assert [trial["trial_id"] for trial in trial_records.load_trials(layout)] == [
        trial["trial_id"] for trial in trials
    ]


def test_load_trials_over_a_session_that_has_recorded_none_is_empty(tmp_path):
    root = _open_session(tmp_path)

    assert trial_records.load_trials(_layout(root)) == []


def test_load_trial_refuses_a_trial_this_session_does_not_track(tmp_path):
    root = _open_session(tmp_path)

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trial(_layout(root), assessment_session.TRIAL_ID_PREFIX + "d" * 32)

    assert excinfo.value.issue.code == "trial-unknown"


def test_a_document_that_is_not_a_trial_record_is_refused_on_every_read(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    object_name = assessment_session._trial_object_name(trial_id)
    _replace_trial_document(root, object_name, {"trial_id": trial_id})

    for read in (
        lambda: trial_records.load_trial(_layout(root), trial_id),
        lambda: trial_records.load_trials(_layout(root)),
    ):
        with pytest.raises(WorkbenchError) as excinfo:
            read()
        assert excinfo.value.issue.code == "trial-invalid"

    # And the writing verbs refuse through the same reader rather than through a second check.
    assert [issue.code for issue in _action(root, trial_id).issues] == ["trial-invalid"]
    assert [issue.code for issue in _close(root, trial_id).issues] == ["trial-invalid"]


def test_a_status_outside_the_closed_membership_is_refused_on_every_read(tmp_path):
    # The schema carries `status` as a plain string -- no `schemas/*.json` document in this repo may
    # declare an `enum` -- so the membership is a Python-side invariant, enforced on the read and
    # not only on the write that produced the object.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    object_name = assessment_session._trial_object_name(trial_id)
    document = _document(root, object_name)
    document["status"] = "abandoned"
    _replace_trial_document(root, object_name, document)

    # Schema-valid, and still refused: this is exactly the gap the Python-side check closes.
    assert validate_tree(
        document,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<hand-made>",
    ).ok

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trial(_layout(root), trial_id)
    assert excinfo.value.issue.code == "trial-invalid"
    assert "abandoned" in excinfo.value.issue.message


def test_a_sparse_action_sequence_is_refused_on_every_read(tmp_path):
    # Density is the service's rule, not the schema's -- a per-item constraint cannot see its
    # siblings -- and a rule enforced only on the write that produced the object is one a
    # hand-edited record escapes. A trial edited to `[1, 5]` would otherwise read clean and the
    # next action would be appended as `3`, producing the very array the rule forbids.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _action(root, trial_id)
    _action(root, trial_id)
    object_name = assessment_session._trial_object_name(trial_id)
    document = _document(root, object_name)
    document["actions"][1]["sequence"] = 5
    _replace_trial_document(root, object_name, document)

    # Schema-valid, and still refused: this is exactly the gap the Python-side check closes.
    assert validate_tree(
        document,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<hand-made>",
    ).ok

    for read in (
        lambda: trial_records.load_trial(_layout(root), trial_id),
        lambda: trial_records.load_trials(_layout(root)),
    ):
        with pytest.raises(WorkbenchError) as excinfo:
            read()
        assert excinfo.value.issue.code == "trial-invalid"
        assert "[1, 5]" in excinfo.value.issue.message

    # And the writing verbs refuse through the same reader, so the next action is never appended
    # into the gap.
    assert [issue.code for issue in _action(root, trial_id).issues] == ["trial-invalid"]
    assert [issue.code for issue in _close(root, trial_id).issues] == ["trial-invalid"]


def test_a_record_filed_in_another_trials_slot_is_refused(tmp_path):
    root = _open_session(tmp_path)
    first = _started(root)
    second = _started(root)
    document = _document(root, assessment_session._trial_object_name(second))
    _replace_trial_document(root, assessment_session._trial_object_name(first), document)

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trial(_layout(root), first)

    assert excinfo.value.issue.code == "trial-invalid"
    assert second in excinfo.value.issue.message


def test_another_sessions_trial_is_refused_on_every_read(tmp_path):
    # Content addressing cannot check this by construction: another session's trial hashes to its
    # own name perfectly well, because it *is* a valid trial -- of the wrong session.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    object_name = assessment_session._trial_object_name(trial_id)
    document = _document(root, object_name)
    document["session_id"] = "ses-" + "e" * 32
    _replace_trial_document(root, object_name, document)

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trial(_layout(root), trial_id)
    assert excinfo.value.issue.code == "trial-session-mismatch"

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trials(_layout(root))
    assert excinfo.value.issue.code == "trial-session-mismatch"

    assert [issue.code for issue in _action(root, trial_id).issues] == ["trial-session-mismatch"]


def test_a_trial_edited_out_of_band_is_diagnosed_rather_than_crashing(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _layout(root).path_for(assessment_session._trial_object_name(trial_id)).write_text(
        "{}", encoding="utf-8"
    )

    with pytest.raises(WorkbenchError) as excinfo:
        trial_records.load_trial(_layout(root), trial_id)

    assert excinfo.value.issue.code == "content-hash-mismatch"
    assert [issue.code for issue in _action(root, trial_id).issues] == ["content-hash-mismatch"]


# --------------------------------------------------------------------------
# The read views (Task 11): summaries, and one broken record among the good ones
# --------------------------------------------------------------------------


def test_a_trial_summary_carries_the_facts_a_view_reports_and_not_the_document(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    assert _action(root, trial_id).ok
    assert _action(root, trial_id, action="export ARXML", response="written").ok
    assert _close(root, trial_id, deviations=("step 4 skipped: menu item absent",)).ok

    summaries, failures = trial_records.trial_summaries(_layout(root))

    assert failures == []
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["trial_id"] == trial_id
    assert summary["test_case_ref"] == TEST_CASE
    assert summary["status"] == assessment_session.TRIAL_CLOSED_STATUS
    assert summary["performed_by"] == OPERATOR
    assert summary["action_count"] == 2
    assert summary["deviation_count"] == 1
    assert summary["evidence_count"] == 0
    assert summary["evidence_refs"] == []
    assert summary["review"] is None
    assert summary["closed_at"]
    # A summary and not the record: the actions and the deviations themselves stay in the document,
    # because a view that inlined them would bury a real session's twelve trials under their
    # contents.
    assert "actions" not in summary
    assert "deviations" not in summary
    assert "initial_state" not in summary


def test_a_trial_still_in_progress_summarizes_with_a_null_closing_time(tmp_path):
    root = _open_session(tmp_path)
    _started(root)

    summaries, failures = trial_records.trial_summaries(_layout(root))

    assert failures == []
    assert summaries[0]["status"] == assessment_session.TRIAL_IN_PROGRESS_STATUS
    # Present and `None`, so the key that carries a closing time is the same key on every trial.
    assert summaries[0]["closed_at"] is None
    assert summaries[0]["review"] is None


def test_a_recorded_review_reaches_the_summary_as_recorded(tmp_path):
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    assert _close(root, trial_id, reviewed_by=REVIEWER["id"], execution_independent=True).ok

    summaries, _ = trial_records.trial_summaries(_layout(root))

    assert summaries[0]["review"] == {
        "reviewed_by": REVIEWER["id"],
        "execution_independent": True,
    }


def test_the_evidence_count_is_the_distinct_items_the_trial_cites(tmp_path):
    # Cited from an action *and* from the record as a whole is one item of evidence, not two: a
    # count that said otherwise would overstate what the trial rests on. The ids are laid out so
    # that first-citation order is the **reverse** of sorted order, which is what holds the
    # documented contract rather than a de-duplication that happens to sort.
    trial = {
        "evidence_refs": ["evi-" + "c" * 32, "evi-" + "b" * 32],
        "actions": [
            {"evidence_refs": ["evi-" + "b" * 32, "evi-" + "a" * 32]},
            {"evidence_refs": []},
        ],
    }

    assert trial_records._cited_evidence_refs(trial) == [
        "evi-" + "c" * 32,
        "evi-" + "b" * 32,
        "evi-" + "a" * 32,
    ]
    root = _open_session(tmp_path)
    assert (
        trial_records._trial_summary(
            dict(
                trial,
                trial_id="tri-" + "1" * 32,
                test_case_ref=TEST_CASE,
                status=assessment_session.TRIAL_IN_PROGRESS_STATUS,
                performed_by=OPERATOR,
                started_at="2026-08-23T00:00:00Z",
                deviations=[],
                checkpoint_refs=[],
            ),
            layout=_layout(root),
        )["evidence_count"]
        == 3
    )


def test_a_trial_whose_stored_object_is_missing_is_reported_rather_than_raising(tmp_path):
    # One broken record must not make the whole session unreadable. `load_trials` is the
    # all-or-nothing spelling and still raises; the collecting one a *view* reads through reports
    # the failure beside the trials that survived.
    root = _open_session(tmp_path)
    first = _started(root)
    second = _started(root)
    missing = min(
        (first, second),
        key=lambda trial_id: assessment_session._trial_object_name(trial_id),
    )
    survivor = second if missing == first else first
    _layout(root).path_for(assessment_session._trial_object_name(missing)).unlink()

    with pytest.raises(WorkbenchError):
        trial_records.load_trials(_layout(root))

    trials, failures = trial_records.load_trials_with_failures(_layout(root))
    assert [trial["trial_id"] for trial in trials] == [survivor]
    # `object-unreadable`, from `storage.read_content_addressed_object`: the manifest still names
    # the slot, so this is not `missing-tracked-object`, which only `session validate`'s own walk
    # over the tracked names mints.
    assert [failure.issue.code for failure in failures] == ["object-unreadable"]

    summaries, summary_failures = trial_records.trial_summaries(_layout(root))
    assert [summary["trial_id"] for summary in summaries] == [survivor]
    assert [failure.issue.code for failure in summary_failures] == [failures[0].issue.code]


def test_a_trial_edited_out_of_band_is_one_failure_beside_the_intact_trials(tmp_path):
    root = _open_session(tmp_path)
    first = _started(root)
    second = _started(root)
    broken = min(
        (first, second),
        key=lambda trial_id: assessment_session._trial_object_name(trial_id),
    )
    intact = second if broken == first else first
    _layout(root).path_for(assessment_session._trial_object_name(broken)).write_text(
        "{}", encoding="utf-8"
    )

    summaries, failures = trial_records.trial_summaries(_layout(root))

    assert [summary["trial_id"] for summary in summaries] == [intact]
    assert [failure.issue.code for failure in failures] == ["content-hash-mismatch"]


def test_the_trial_views_take_no_lock_and_write_nothing(tmp_path, monkeypatch):
    # The rule of `session validate`, for its reason: a view that mutated what it inspected
    # could not be run against a session an operation is holding.
    root = _open_session(tmp_path)
    _started(root)
    before = _snapshot(root)

    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    with lock.acquire_workspace_lock(root):
        summaries, failures = trial_records.trial_summaries(_layout(root))

    assert len(summaries) == 1
    assert failures == []
    _wrote_nothing(root, before)
    # The acquisition itself, not the lock *file*: `lock.py` removes the file on release, so
    # `not workspace_lock_path(root).exists()` is satisfied by every verb in the package and would
    # not catch a view that started locking. The one entry recorded is this test's own `with`.
    assert taken == [str(root)]


def test_a_session_that_has_recorded_nothing_summarizes_to_an_empty_set(tmp_path):
    root = _open_session(tmp_path)

    assert trial_records.trial_summaries(_layout(root)) == ([], [])


# --------------------------------------------------------------------------
# The checkpoint back-reference resolves on the read path (M3A-2b, Task 12)
# --------------------------------------------------------------------------


def test_a_trial_summary_carries_its_checkpoint_back_reference(tmp_path):
    # M3A-2a wrote `checkpoint_refs` as an empty array no verb could populate. Task 9's
    # `append_checkpoint_ref` populates it, and the read views report it beside the evidence
    # citations for the same reason those are reported: a summary is what an assessor reads to
    # decide which record to look at.
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    layout = _layout(root)
    recorded = checkpoint_records.load_checkpoints(layout)
    assert len(recorded) == 1

    summaries, failures = trial_records.trial_summaries(layout)

    assert failures == []
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["checkpoint_refs"] == [recorded[0]["checkpoint_record_id"]]
    assert summary["checkpoint_count"] == 1
    # Resolved, and every entry resolved: the diagnostic key is present and empty rather than
    # absent, so the key that carries a dangling reference is the same key on every trial.
    assert summary["unknown_checkpoint_refs"] == []


def test_a_trial_that_cites_no_checkpoint_summarizes_with_the_same_three_keys(tmp_path):
    root = _open_session(tmp_path)
    _started(root)

    summaries, failures = trial_records.trial_summaries(_layout(root))

    assert failures == []
    assert summaries[0]["checkpoint_refs"] == []
    assert summaries[0]["checkpoint_count"] == 0
    assert summaries[0]["unknown_checkpoint_refs"] == []


def test_a_dangling_checkpoint_ref_is_a_diagnostic_and_not_a_raise(tmp_path):
    # A view over a damaged session must still report what survived -- `load_trials_with_failures`'
    # rule, applied to a *reference* rather than to a document. The reference is checked against the
    # manifest through `session_manifest._tracks_checkpoint`, so a checkpoint object dropped out
    # of the manifest out of band leaves a trial whose back-reference resolves to nothing, and the
    # honest report of that is a named entry rather than an unreadable session.
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    checkpoint_id = checkpoint_records.load_checkpoints(_layout(root))[0]["checkpoint_record_id"]
    manifest = _manifest(root)
    del manifest["objects"][assessment_session._checkpoint_object_name(checkpoint_id)]
    _write_manifest(root, manifest)

    summaries, failures = trial_records.trial_summaries(_layout(root))

    assert failures == []
    assert summaries[0]["checkpoint_refs"] == [checkpoint_id]
    assert summaries[0]["unknown_checkpoint_refs"] == [checkpoint_id]


def test_every_unknown_checkpoint_ref_is_named_and_not_only_the_first(tmp_path):
    # `_check_evidence_refs`' rule on the write path, applied here on the read path: an assessor
    # looking at two dangling references is better served by both than by two reads.
    first = "chk-" + "a" * 32
    second = "chk-" + "b" * 32
    root = _open_session(tmp_path)
    trial_id = _started(root)
    layout = _layout(root)
    trial = trial_records.load_trial(layout, trial_id)

    assert trial_records._trial_summary(
        dict(trial, checkpoint_refs=[first, second]), layout=layout
    )["unknown_checkpoint_refs"] == [first, second]
