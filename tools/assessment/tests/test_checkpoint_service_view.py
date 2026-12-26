"""`get_checkpoint_view`: what it derives on each read, and the defensive readers it is built on."""

from __future__ import annotations

import copy
import inspect
import json
import uuid
from pathlib import Path

import pytest

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._checkpoints import (
    DIGEST_A,
    DIGEST_B,
    OPERATOR,
    _conflicting_pair,
    _document,
    _evidence,
    _gate_for,
    _layout,
    _record,
    _resolution_for,
    _snapshot,
    _start_trial,
)
from tools.assessment.tests._session_records import ACTOR, INSTRUCTIONS_REF, _open_session, _track
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_view_service,
    input_checkpoint_service,
    session_close_service,
    trial_records,
)
from tools.assessment.workbench.errors import WorkbenchError

# --------------------------------------------------------------------------
# `get_checkpoint_view` -- every derived value computed on the read, and none stored
# (Task 15)
# --------------------------------------------------------------------------


def _blocked_over_a_conflict(root: Path, tmp_path: Path):
    """A `Blocked` checkpoint over a standing pair, and the pair -- the plan's own sequence."""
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
    assert blocked.data["unresolved"] == [[first, second]]
    return blocked, trial_id, first, second


def test_the_view_of_a_session_that_has_recorded_nothing_is_empty_rather_than_an_error(tmp_path):
    # "This session holds no checkpoints" is a fact. A refusal there would make an assessor ask
    # whether the view failed to look, which is `get_session_view`'s stated rule for its own lists.
    root = _open_session(tmp_path)

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert result.ok, result.to_json()
    assert result.data["input_checkpoint"] is None
    assert result.data["checkpoints"] == []
    assert result.data["resolutions"] == []
    assert result.data["gate_records"] == []
    assert result.data["session"]["session_id"] == _layout(root).session_id


def test_the_view_reports_the_input_checkpoint_with_its_derived_consequences(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(INSTRUCTIONS_REF,)
    )
    record = checkpoint_records.current_input_checkpoint(_layout(root))

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert result.ok, result.to_json()
    shown = result.data["input_checkpoint"]
    assert shown["record"] == record
    # Reached through the one projection of `input_checkpoint.consequences`, never a second one.
    assert shown["consequences"] == input_checkpoint_service._consequences_data(record)
    assert shown["consequences"]["exact"] == [
        fact[0] for fact in _workbench_fixtures.FIXTURE_REFERENCE_FACTS
    ]


def test_the_input_checkpoints_consequences_are_stored_nowhere(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(INSTRUCTIONS_REF,)
    )
    result = checkpoint_view_service.get_checkpoint_view(root)

    record = result.data["input_checkpoint"]["record"]
    assert "consequences" not in record
    name = assessment_session._input_checkpoint_object_name(record["input_checkpoint_id"])
    assert "consequences" not in _document(root, name)


def test_one_checkpoint_summary_carries_the_recorded_facts_and_the_derived_answer(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)
    recorded = _record(
        root, trial_ref=trial_id, status="Fail", evidence_refs=(intake,), note="observed"
    )
    assert recorded.ok, recorded.to_json()

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert result.ok, result.to_json()
    (summary,) = result.data["checkpoints"]
    assert summary["checkpoint_record_id"] == recorded.data["checkpoint_record_id"]
    assert summary["trial_ref"] == trial_id
    assert summary["control_point_index"] == 0
    assert summary["control_point"] == _workbench_fixtures.FIXTURE_CONTROL_POINTS[0]
    assert summary["claim_type"] == admissibility.CLAIM_STATE
    assert summary["status"] == "Fail"
    assert summary["performed_by"] == OPERATOR
    assert summary["recorded_by"] == OPERATOR
    assert summary["evidence_refs"] == [intake]
    assert summary["resolution_refs"] == []
    assert summary["subject_artifact_digest"] is None
    assert summary["supersedes"] is None
    assert summary["superseded_by"] is None
    assert summary["review"] is None
    assert summary["conflict_after_record"] == []
    assert summary["status_unsupported"] == []
    assert set(summary["precedence"]) == {
        "governing",
        "corroborating",
        "excluded",
        "unresolved",
    }


def test_the_view_and_record_checkpoint_cannot_disagree_about_an_uncovered_pair(tmp_path):
    """Both reach the answer through `precedence_with_resolutions`, so a pair that stands for the
    writer stands for the reader."""
    root = _open_session(tmp_path)
    blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)

    result = checkpoint_view_service.get_checkpoint_view(root)

    (summary,) = result.data["checkpoints"]
    assert summary["precedence"] == {
        "governing": blocked.data["governing"],
        "corroborating": blocked.data["corroborating"],
        "excluded": blocked.data["excluded"],
        "unresolved": blocked.data["unresolved"],
    }
    assert summary["precedence"]["unresolved"] == [[first, second]]


def test_the_view_and_record_checkpoint_cannot_disagree_about_a_covered_pair(tmp_path):
    root = _open_session(tmp_path)
    blocked, trial_id, first, second = _blocked_over_a_conflict(root, tmp_path)
    resolution = _resolution_for(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        first=first,
        second=second,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        subject_artifact_digest=DIGEST_A,
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert passed.ok, passed.to_json()

    result = checkpoint_view_service.get_checkpoint_view(root)

    by_id = {item["checkpoint_record_id"]: item for item in result.data["checkpoints"]}
    covered = by_id[passed.data["checkpoint_record_id"]]
    assert covered["precedence"]["unresolved"] == []
    assert covered["precedence"]["governing"] == passed.data["governing"] == first
    assert covered["precedence"]["excluded"] == passed.data["excluded"] == [second]
    assert covered["conflict_after_record"] == []
    # The superseded record is still shown, still `Blocked`, and now says what replaced it.
    superseded = by_id[blocked.data["checkpoint_record_id"]]
    assert superseded["status"] == "Blocked"
    assert superseded["superseded_by"] == passed.data["checkpoint_record_id"]


def test_a_conflict_that_arrives_after_the_record_flags_it(tmp_path):
    """Evidence keeps arriving. A later intake bound to the same trial can put the recorded
    evidence base into conflict, and the read says so -- derived on every read, stored nowhere."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )
    assert passed.ok, passed.to_json()
    assert passed.data["unresolved"] == []

    second = _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_B,
    )

    result = checkpoint_view_service.get_checkpoint_view(root)

    (summary,) = result.data["checkpoints"]
    # The record stands: no auto-invalidation, no edited bytes, and the answer it was recorded on
    # is still reported as what it was.
    assert summary["status"] == "Pass"
    assert summary["precedence"]["unresolved"] == []
    assert summary["precedence"]["governing"] == first
    # And the flag, derived over the evidence bound now.
    assert summary["conflict_after_record"] == [[first, second]]
    assert summary["current_precedence"]["unresolved"] == [[first, second]]


def test_evidence_added_against_the_record_itself_is_seen_as_arriving_after(tmp_path):
    """`evidence-add --checkpoint` with no `--trial` was the one arrival the flag could not see
    (review round 5).

    The flag was derived over the cited items plus the intakes bound to the record's **trial**, and
    nothing else. But `--checkpoint` does not require `--trial`, and it exists for exactly this
    flow: evidence collected *about an already-recorded outcome*, for the re-record that supersedes
    it. So a caller could record a `Pass`, then add conflicting evidence naming that very
    checkpoint, and `checkpoint-show`, `session validate` and `session close` all stayed clean --
    the flag's own feeder flag fed nothing.
    """
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    # Both items session-level, so the two are equally authoritative and `precedence` has a pair to
    # report: the item that arrives here is bound to the *checkpoint* and to no trial, which is
    # exactly the binding `--checkpoint` records and exactly what was invisible.
    first = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )
    assert passed.ok, passed.to_json()
    checkpoint_ref = passed.data["checkpoint_record_id"]

    second = _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_B,
        checkpoint_ref=checkpoint_ref,
    )

    result = checkpoint_view_service.get_checkpoint_view(root)

    (summary,) = result.data["checkpoints"]
    assert summary["status"] == "Pass"
    assert summary["conflict_after_record"] == [[first, second]]


def test_evidence_added_against_a_superseded_link_is_seen_by_the_record_that_supersedes_it(
    tmp_path,
):
    # The accepted set is this record's id **together with its whole `supersedes` chain**, the same
    # set the fourth binding dimension uses: a re-record must not stop seeing what was collected
    # against the id it corrects.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_A,
    )
    original = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )
    assert original.ok, original.to_json()
    second = _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_B,
        checkpoint_ref=original.data["checkpoint_record_id"],
    )
    corrected = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
        supersedes=original.data["checkpoint_record_id"],
    )
    assert corrected.ok, corrected.to_json()

    result = checkpoint_view_service.get_checkpoint_view(root)

    current = next(
        summary
        for summary in result.data["checkpoints"]
        if summary["checkpoint_record_id"] == corrected.data["checkpoint_record_id"]
    )
    assert current["conflict_after_record"] == [[first, second]]


def test_an_intake_bound_to_another_checkpoint_is_not_an_arrival_here(tmp_path):
    # Bound to a checkpoint this record neither is nor supersedes: it is evidence about another
    # outcome, and gathering it here would flag a record nothing was collected against.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    elsewhere = _record(root, trial_ref=trial_id, control_point_index=1, status="Fail")
    first = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )
    assert passed.ok, passed.to_json()
    _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_B,
        checkpoint_ref=elsewhere.data["checkpoint_record_id"],
    )

    result = checkpoint_view_service.get_checkpoint_view(root)

    summary = next(
        entry
        for entry in result.data["checkpoints"]
        if entry["checkpoint_record_id"] == passed.data["checkpoint_record_id"]
    )
    assert summary["conflict_after_record"] == []


def test_a_conflict_that_arrives_after_the_record_changes_no_stored_byte(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )
    document = _document(root, passed.data["object"])

    _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_B,
    )
    result = checkpoint_view_service.get_checkpoint_view(root)

    assert _document(root, passed.data["object"]) == document
    assert "conflict_after_record" not in document
    assert "current_precedence" not in document
    assert result.data["checkpoints"][0]["conflict_after_record"] != []


def test_a_pair_that_already_stood_when_the_record_was_made_is_not_reported_as_arriving_after(
    tmp_path,
):
    # The flag says *a conflict arrived after this record was made*. A `Blocked` checkpoint recorded
    # over a pair that was already standing has nothing new to report, and flagging it would tell an
    # assessor to look at a record that already says what it says.
    root = _open_session(tmp_path)
    _blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)

    result = checkpoint_view_service.get_checkpoint_view(root)

    (summary,) = result.data["checkpoints"]
    assert summary["precedence"]["unresolved"] == [[first, second]]
    assert summary["conflict_after_record"] == []


def test_a_pass_whose_governing_item_is_superseded_is_reported_as_unsupported(tmp_path):
    """Review round 6, the supported sequence no read path could see. `evidence-add --checkpoint
    <chk> --supersedes <governing-item>` is legal, and a replacement that governs nothing excludes
    the item the `Pass` rested on -- leaving `current_precedence.governing` at `None` and **no
    conflicting pair at all**, so `conflict-after-record` had nothing to report and the record read
    clean everywhere."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    governing = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()
    record_id = passed.data["checkpoint_record_id"]

    # An operator note governs no `artifact-correctness` claim, and it is bound to the very outcome
    # it takes the support away from.
    _evidence(
        root,
        tmp_path,
        name="operator-note",
        checkpoint_ref=record_id,
        supersedes=governing,
    )

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]
    # The record still says `Pass` and the answer it was recorded on is unchanged: nothing is
    # invalidated and no byte is edited.
    assert summary["status"] == "Pass"
    assert summary["precedence"]["governing"] == governing
    assert summary["current_precedence"]["governing"] is None
    assert summary["current_precedence"]["unresolved"] == []
    assert summary["conflict_after_record"] == []
    # What the read now says: the rule the writer refuses on, re-asked over the base as it stands.
    assert [entry["code"] for entry in summary["status_unsupported"]] == ["checkpoint-ungoverned"]


@pytest.mark.parametrize("binding", ["checkpoint", "trial", "session"])
def test_a_superseding_item_is_seen_however_it_is_bound(tmp_path, binding):
    """Review round 7. The current base was closed over two *bindings* -- `binding.trial_ref`
    (round 4) and `binding.checkpoint_ref` (round 6) -- and `evidence-add --supersedes` requires
    neither: `evidence_service._check_supersedes` asks only that this session tracks the id. A
    replacement bound to nothing was therefore in neither map, so `arriving` stayed empty, the
    current base was byte-for-byte the cited one, and `admissibility.precedence` -- which reads
    supersession off the siblings *in its own item set* -- never saw the successor. The superseded
    item went on governing a `Pass`, `validate` stayed clean and `close --confirm` succeeded, while
    `evidence-show` reported the very same item as `superseded_by: <the replacement>`. Two read
    surfaces of one session disagreeing about whether the item a `Pass` rests on has been replaced.

    Closed over the **relation** and not over a third binding, which is what ends the one-binding-
    at-a-time sequence rounds 4, 5 and 6 each repeated: a superseding item is not an *arrival* for
    this control point (the plan's 2026-08-24 arrivals decision is untouched), it is a statement
    about an item the record already cites.
    """
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    governing = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()
    record_id = passed.data["checkpoint_record_id"]

    _evidence(
        root,
        tmp_path,
        name="operator-note",
        supersedes=governing,
        **{
            "checkpoint": {"checkpoint_ref": record_id},
            "trial": {"trial_ref": trial_id},
            "session": {},
        }[binding],
    )

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]
    assert summary["status"] == "Pass"
    # The record and the answer it was made on are untouched, as ever.
    assert summary["precedence"]["governing"] == governing
    assert summary["current_precedence"]["governing"] is None
    assert [entry["code"] for entry in summary["status_unsupported"]] == ["checkpoint-ungoverned"]


def test_a_chain_of_session_level_replacements_is_followed_to_its_end(tmp_path):
    """The base is closed to a **fixed point**, not by one link. `evidence-add --supersedes` allows
    chains, so a base that followed only the successor of a cited item would answer differently
    depending on how many times the evidence had been corrected -- and correcting a correction is
    the ordinary case, not an exotic one."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    governing = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()

    # A replacement that would still govern, then a replacement for *that* which would not. Only
    # the second link takes the support away, so only a walk that follows both reports it.
    second = _evidence(
        root,
        tmp_path,
        name="tool-b",
        kind="report",
        source="independent-tool",
        artifact_digest=DIGEST_A,
        supersedes=governing,
    )
    _evidence(root, tmp_path, name="operator-note", supersedes=second)

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]

    assert summary["current_precedence"]["governing"] is None
    assert [entry["code"] for entry in summary["status_unsupported"]] == ["checkpoint-ungoverned"]


@pytest.mark.parametrize(
    "bound, superseding, expected",
    [
        pytest.param({}, {}, ("evi-9", "evi-1"), id="nothing-was-added"),
        pytest.param(
            {"trial_bound": {"tri-1": ["evi-1"], "tri-2": ["evi-5"]}},
            {"evi-5": ["evi-6"]},
            ("evi-9", "evi-1"),
            id="nothing-new-was-added",
        ),
        pytest.param(
            {},
            {"evi-1": ["evi-2"], "evi-2": ["evi-3"]},
            ("evi-9", "evi-1", "evi-2", "evi-3"),
            id="a-chain-of-two-corrections",
        ),
        # No verb writes one: an intake names only an item that is tracked already.
        pytest.param(
            {}, {"evi-1": ["evi-2"], "evi-2": ["evi-1"]}, ("evi-9", "evi-1", "evi-2"), id="a-cycle"
        ),
        pytest.param(
            {
                "trial_bound": {"tri-1": ["evi-1", "evi-4"]},
                "checkpoint_bound": {"chk-1": ["evi-0"], "chk-2": ["evi-3"], "chk-3": ["evi-5"]},
            },
            {"evi-9": ["evi-2"], "evi-3": ["evi-6"]},
            ("evi-9", "evi-1", "evi-4", "evi-3", "evi-0", "evi-2", "evi-6"),
            id="the-cited-then-the-arrivals-then-the-successors",
        ),
    ],
)
def test_the_current_base_is_the_cited_items_and_what_was_added_to_them(
    bound, superseding, expected
):
    cited = ("evi-9", "evi-1")

    current = checkpoint_view_service._current_refs(
        {"trial_ref": "tri-1"},
        cited,
        checkpoint_refs=("chk-2", "chk-1"),
        **{"trial_bound": {}, "checkpoint_bound": {}, **bound},
        superseding=superseding,
    )

    assert current == expected


def test_the_current_base_is_closed_over_supersession_and_not_over_a_third_binding(tmp_path):
    """The shape of the round-7 fix, pinned. Two maps key on a `binding.*` field; the third keys on
    the `supersedes` relation, which is what makes it the *last* one needed."""
    bound = checkpoint_view_service._superseding_intakes(
        [
            {"intake_id": "evi-2", "supersedes": "evi-1", "binding": {}},
            {"intake_id": "evi-3", "supersedes": "evi-1", "binding": {}},
            {"intake_id": "evi-4", "binding": {"trial_ref": "tri-1"}},
        ]
    )

    # Tracked-object order, and every successor of one target, so two corrections of one item both
    # join the base rather than the reader picking one.
    assert bound == {"evi-1": ["evi-2", "evi-3"]}
    # No binding field is read at all -- that is the point -- unlike its two siblings, which is
    # what the two spellings side by side say.
    source = inspect.getsource(checkpoint_view_service._superseding_intakes)
    assert 'intake["binding"]' not in source
    assert 'intake.get("supersedes")' in source
    for sibling in (
        checkpoint_view_service._trial_bound_intakes,
        checkpoint_view_service._checkpoint_bound_intakes,
    ):
        assert 'intake["binding"]' in inspect.getsource(sibling)


def test_a_pass_the_current_base_still_carries_reports_no_reason(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    governing = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]

    assert summary["status_unsupported"] == []


def test_the_unsupported_reasons_are_derived_and_stored_nowhere(tmp_path):
    # Every derived fact in this view is computed on the read: a stored one is a second source of
    # truth a later rule change silently contradicts.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    governing = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    document = _document(root, passed.data["object"])
    _evidence(
        root,
        tmp_path,
        name="operator-note",
        checkpoint_ref=passed.data["checkpoint_record_id"],
        supersedes=governing,
    )

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]

    assert summary["status_unsupported"] != []
    assert _document(root, passed.data["object"]) == document
    assert "status_unsupported" not in document


def test_a_summary_whose_answer_could_not_be_derived_reports_no_reason(tmp_path):
    # `None` precedence means *not derived*, and an empty reason list beside it must not be read as
    # a clean bill -- which is why `session close` refuses on the underived answer separately.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)
    passed = _record(root, trial_ref=trial_id, status="Fail", evidence_refs=(intake,))
    manifest = _workbench_fixtures.read_session_manifest(root)
    del manifest["objects"][assessment_session._evidence_object_name(intake)]
    _workbench_fixtures.write_session_manifest(root, manifest)

    (summary,) = checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]

    assert summary["precedence"] is None
    assert summary["status_unsupported"] == []
    assert passed.ok


def test_the_view_reports_the_resolutions_and_the_gate_records_whole(tmp_path):
    root = _open_session(tmp_path)
    blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)
    checkpoint_ref = blocked.data["checkpoint_record_id"]
    resolution = _resolution_for(root, checkpoint_ref=checkpoint_ref, first=first, second=second)
    gate = _gate_for(root, tmp_path, checkpoint_refs=(checkpoint_ref,))

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert [item["resolution_id"] for item in result.data["resolutions"]] == [resolution]
    assert result.data["resolutions"][0] == _document(
        root, assessment_session._resolution_object_name(resolution)
    )
    assert [item["gate_record_id"] for item in result.data["gate_records"]] == [gate]
    assert result.data["gate_records"][0] == _document(
        root, assessment_session._gate_record_object_name(gate)
    )
    # Neither kind carries a derived fact, so a projection here would be a second shape to keep in
    # agreement with the record itself.
    assert result.data["gate_records"][0]["observation"]["determination_basis"] == "executed"


def test_every_summary_is_reported_in_tracked_object_order(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    ids = []
    for index in range(len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)):
        recorded = _record(root, trial_ref=trial_id, control_point_index=index)
        assert recorded.ok, recorded.to_json()
        ids.append(recorded.data["checkpoint_record_id"])

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert [item["checkpoint_record_id"] for item in result.data["checkpoints"]] == sorted(ids)


def test_two_reads_of_an_unchanged_session_are_byte_identical(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(INSTRUCTIONS_REF,)
    )
    blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)
    _resolution_for(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        first=first,
        second=second,
    )
    _gate_for(root, tmp_path)

    first_read = checkpoint_view_service.get_checkpoint_view(root)
    second_read = checkpoint_view_service.get_checkpoint_view(root)

    assert json.dumps(first_read.to_json()) == json.dumps(second_read.to_json())


def test_the_view_writes_nothing_and_takes_no_lock(tmp_path):
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    before = _snapshot(root)
    manifest = _workbench_fixtures.read_session_manifest(root)

    checkpoint_view_service.get_checkpoint_view(root)

    assert _snapshot(root) == before
    assert _workbench_fixtures.read_session_manifest(root) == manifest
    assert not (root / "workspace.lock").exists()


@pytest.mark.parametrize("kind", ["checkpoints", "resolutions", "gate_records"])
def test_a_damaged_record_is_reported_beside_the_ones_that_loaded(tmp_path, kind):
    root = _open_session(tmp_path)
    blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)
    checkpoint_ref = blocked.data["checkpoint_record_id"]
    resolutions = [
        _resolution_for(root, checkpoint_ref=checkpoint_ref, first=first, second=second),
        _resolution_for(
            root,
            checkpoint_ref=checkpoint_ref,
            first=first,
            second=second,
            basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
            rationale="neither the rules nor the recorded facts settle it",
            governing=None,
        ),
    ]
    gates = [
        _gate_for(root, tmp_path, gate_id="G1"),
        _gate_for(root, tmp_path, gate_id="G2"),
    ]
    other = _record(root, trial_ref=_start_trial(root), control_point_index=1).data[
        "checkpoint_record_id"
    ]
    names = {
        "checkpoints": [
            assessment_session._checkpoint_object_name(i) for i in (other, checkpoint_ref)
        ],
        "resolutions": [assessment_session._resolution_object_name(i) for i in resolutions],
        "gate_records": [assessment_session._gate_record_object_name(i) for i in gates],
    }[kind]
    layout = _layout(root)
    layout.path_for(names[0]).write_text("{}", encoding="utf-8")

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    assert len(result.data[kind]) == 1
    # The kinds that were not damaged are still whole.
    for other_kind in ("checkpoints", "resolutions", "gate_records"):
        if other_kind != kind:
            assert len(result.data[other_kind]) == 2


def test_a_checkpoint_whose_answer_cannot_be_derived_is_reported_beside_the_record(tmp_path):
    # A cited intake edited out of band: the record is still readable and is still shown, and the
    # refusal that stopped the derivation is an issue beside it rather than instead of it.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    intake = _evidence(root, tmp_path, trial_ref=trial_id)
    recorded = _record(root, trial_ref=trial_id, evidence_refs=(intake,))
    assert recorded.ok, recorded.to_json()
    layout = _layout(root)
    layout.path_for(assessment_session._evidence_object_name(intake)).write_text(
        "{}", encoding="utf-8"
    )

    result = checkpoint_view_service.get_checkpoint_view(root)

    # One damaged object, one issue: the sweep over the intakes and the per-record derivation both
    # meet the same document, and reporting it twice would overstate the damage.
    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    (summary,) = result.data["checkpoints"]
    assert summary["checkpoint_record_id"] == recorded.data["checkpoint_record_id"]
    assert summary["precedence"] is None
    assert summary["current_precedence"] is None
    assert summary["conflict_after_record"] == []


def test_two_current_input_checkpoints_are_reported_and_the_rest_of_the_view_survives(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )
    record = checkpoint_records.current_input_checkpoint(_layout(root))
    twin = copy.deepcopy(record)
    twin["input_checkpoint_id"] = assessment_session.INPUT_CHECKPOINT_ID_PREFIX + uuid.uuid4().hex
    _track(
        root,
        assessment_session.CHECKPOINTS_CATEGORY,
        assessment_session._input_checkpoint_object_name(twin["input_checkpoint_id"]),
        twin,
    )

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-invalid"]
    assert result.data["input_checkpoint"] is None
    assert result.data["checkpoints"] == []


def test_the_trial_filter_narrows_the_checkpoints_and_the_resolutions_that_cite_them(tmp_path):
    root = _open_session(tmp_path)
    blocked, trial_id, first, second = _blocked_over_a_conflict(root, tmp_path)
    resolution = _resolution_for(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        first=first,
        second=second,
    )
    other_trial = _start_trial(root)
    other = _record(root, trial_ref=other_trial, control_point_index=1)
    assert other.ok, other.to_json()
    gate = _gate_for(root, tmp_path)

    shown = checkpoint_view_service.get_checkpoint_view(root, trial_ref=other_trial)

    assert shown.ok, shown.to_json()
    assert [item["checkpoint_record_id"] for item in shown.data["checkpoints"]] == [
        other.data["checkpoint_record_id"]
    ]
    # A resolution is about one checkpoint's conflict, so it follows the checkpoint it cites.
    assert shown.data["resolutions"] == []
    # The input checkpoint is about the manifest and a gate determination is session-level, so
    # neither narrows to a trial.
    assert [item["gate_record_id"] for item in shown.data["gate_records"]] == [gate]

    whole = checkpoint_view_service.get_checkpoint_view(root, trial_ref=trial_id)
    assert [item["resolution_id"] for item in whole.data["resolutions"]] == [resolution]


def test_an_unknown_trial_is_refused_rather_than_shown_as_an_empty_view(tmp_path):
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )

    result = checkpoint_view_service.get_checkpoint_view(root, trial_ref="tri-" + "0" * 32)

    assert [issue.code for issue in result.issues] == ["trial-unknown"]


def test_a_root_that_is_not_a_session_is_refused_by_the_view(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = checkpoint_view_service.get_checkpoint_view(tmp_path / "elsewhere")

    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_a_closed_session_still_shows_its_checkpoints(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(INSTRUCTIONS_REF,)
    )
    closed = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert closed.ok, closed.to_json()

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "closed"
    assert result.data["input_checkpoint"] is not None


def test_the_view_reaches_its_answer_through_the_one_resolution_aware_spelling():
    # The view and the writer must not be able to disagree, which is only true if they call the
    # same function over the same shape of item set.
    source = inspect.getsource(checkpoint_view_service._derived_precedence)
    assert "precedence_with_resolutions" in source
    assert "_cited_items" in source
    assert "classify_admissibility" not in source
    view = inspect.getsource(checkpoint_view_service.get_checkpoint_view)
    assert "_consequences_data" in view


def test_the_view_takes_the_trials_a_caller_has_already_read(tmp_path, monkeypatch):
    """`session validate` reads every trial once and then reports what these four record kinds say
    about them (M3A-2b, Task 18), so the documents are handed in rather than read a second time --
    `trial_summaries` and `evidence_summaries` take theirs the same way and for the same reason: a
    second read would report a session two reads apart, and one damaged trial as two issues.
    """
    root = _open_session(tmp_path)
    _blocked_over_a_conflict(root, tmp_path)
    layout = _layout(root)
    trials, failures = trial_records.load_trials_with_failures(layout)
    assert not failures

    read = checkpoint_view_service.get_checkpoint_view(root)

    def refuse(_layout):
        raise AssertionError("the trials were read a second time")

    monkeypatch.setattr(trial_records, "load_trials_with_failures", refuse)
    handed = checkpoint_view_service.get_checkpoint_view(root, trials=trials)

    assert handed.ok, handed.to_json()
    assert handed.data == read.data
    assert handed.issues == read.issues


# --------------------------------------------------------------------------
# The defensive readers the view is built on
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reader, strict",
    [
        ("load_checkpoints_with_failures", "load_checkpoints"),
        ("load_gate_records_with_failures", "load_gate_records"),
    ],
)
def test_the_defensive_reader_and_its_all_or_nothing_sibling_read_the_same_documents(
    tmp_path, reader, strict
):
    root = _open_session(tmp_path)
    _blocked_over_a_conflict(root, tmp_path)
    _gate_for(root, tmp_path)
    layout = _layout(root)

    records, failures = getattr(checkpoint_records, reader)(layout)

    assert failures == []
    assert records == getattr(checkpoint_records, strict)(layout)


def test_the_defensive_reader_collects_one_refusal_per_unreadable_record(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    ids = [
        _record(root, trial_ref=trial_id, control_point_index=index).data["checkpoint_record_id"]
        for index in range(len(_workbench_fixtures.FIXTURE_CONTROL_POINTS))
    ]
    layout = _layout(root)
    layout.path_for(assessment_session._checkpoint_object_name(ids[0])).write_text(
        "{}", encoding="utf-8"
    )

    records, failures = checkpoint_records.load_checkpoints_with_failures(layout)

    assert [record["checkpoint_record_id"] for record in records] == [
        entry for entry in sorted(ids) if entry != ids[0]
    ]
    assert [failure.issue.code for failure in failures] == ["content-hash-mismatch"]
    with pytest.raises(WorkbenchError):
        checkpoint_records.load_checkpoints(layout)


def test_the_resolution_reader_is_defensive_and_blind_to_every_other_record_kind(tmp_path):
    root = _open_session(tmp_path)
    blocked, _trial, first, second = _blocked_over_a_conflict(root, tmp_path)
    resolution = _resolution_for(
        root, checkpoint_ref=blocked.data["checkpoint_record_id"], first=first, second=second
    )
    _gate_for(root, tmp_path)

    records, failures = checkpoint_records.load_resolutions_with_failures(_layout(root))

    assert failures == []
    assert [record["resolution_id"] for record in records] == [resolution]
