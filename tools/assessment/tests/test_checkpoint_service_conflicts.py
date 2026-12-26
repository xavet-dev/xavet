"""When `record_checkpoint` refuses a `Pass`: an unresolved conflict, a ruling that does not bind,
evidence about another state of the artifact; and the one predicate the writer and the read view
share."""

from __future__ import annotations

import inspect

import pytest

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._checkpoints import (
    DIGEST_A,
    DIGEST_B,
    _conflicting_pair,
    _document,
    _evidence,
    _record,
    _snapshot,
    _start_trial,
    _write_resolution,
)
from tools.assessment.tests._session_records import _open_session
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_rules,
    checkpoint_service,
    checkpoint_view_service,
)

# --------------------------------------------------------------------------
# The one rule that matters: a conflict is never passed by assertion
# --------------------------------------------------------------------------


def test_pass_is_refused_over_an_unresolved_conflict_and_names_the_pair(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-conflict-unresolved"]
    assert first in result.issues[0].message and second in result.issues[0].message
    assert result.data["unresolved"] == [[first, second]]
    assert _snapshot(root) == before


@pytest.mark.parametrize("status", ["Fail", "Blocked", "N/A"])
def test_every_other_status_is_recordable_over_the_same_conflict(tmp_path, status):
    # A conflict does not stop an assessor recording what they observed; it stops them recording a
    # pass.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)

    result = _record(
        root,
        trial_ref=trial_id,
        status=status,
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
    )

    assert result.ok, result.to_json()
    assert result.data["unresolved"] == [[first, second]]


def test_the_conflict_is_derived_over_the_cited_items_only(tmp_path):
    # `evidence-show`'s sweep walks every intake of every trial; the checkpoint judges only its
    # citations. Both hand their item set to the same pure function, which is why they agree.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, _second = _conflicting_pair(root, tmp_path)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first,),
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] == first


def test_pass_is_refused_when_no_cited_item_governs_the_claim(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    note = _evidence(root, tmp_path, trial_ref=trial_id)
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(note,),
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]
    assert _snapshot(root) == before


def test_pass_is_refused_when_the_checkpoint_cites_no_evidence_at_all(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id, status="Pass")

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]


@pytest.mark.parametrize("status", ["Fail", "Blocked", "N/A"])
def test_no_other_status_requires_a_governing_item(tmp_path, status):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)

    result = _record(root, trial_ref=trial_id, status=status)

    assert result.ok, result.to_json()
    assert result.data["governing"] is None


def test_a_covering_resolution_lets_the_re_record_reach_pass(tmp_path):
    # Both records name the state the claim is about, and the same one: a `subject-mismatch` ruling
    # is verified against **one** checkpoint's `subject_artifact_digest`, so a correction that named
    # another state -- or none -- would not be a record that ruling settles anything about
    # (`resolution-subject-mismatch`, review round 4).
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
    assert passed.data["unresolved"] == []
    assert passed.data["governing"] == first


# A cited resolution binds where the evidence binds -- to this record and its `supersedes` chain.
#
# The hole review round 3 found, and the one that mattered most: `record_checkpoint` loaded each
# cited resolution by id and by existence and never asked which checkpoint it was recorded against.
# A `subject-mismatch` basis is verified against **one** checkpoint's `subject_artifact_digest`, so
# a second checkpoint citing the same resolution inherited that verdict with the digests never
# re-checked -- a conflict passed by assertion with one extra record, which is the single thing this
# whole record kind exists to forbid.


def test_a_resolution_recorded_against_another_checkpoint_is_refused(tmp_path):
    """Reproduces the hole exactly: checkpoint A over control point 0 carries subject digest A, a
    verified `subject-mismatch` resolution rules against the second item, and checkpoint B over
    control point **1** -- whose claim is about a different state, digest B -- cites the same
    evidence plus that resolution and asks for `Pass`."""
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
        control_point_index=1,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        subject_artifact_digest=DIGEST_B,
    )

    assert [issue.code for issue in result.issues] == ["resolution-checkpoint-mismatch"]
    assert result.issues[0].location == "resolution_refs"
    assert resolution in result.issues[0].message
    assert _snapshot(root) == before


def test_a_resolution_against_a_link_of_the_supersedes_chain_is_accepted(tmp_path):
    """And the supported sequence still works, two corrections deep: the resolution was recorded
    against the record this one's chain reaches, which is the same control-point outcome under
    correction that the evidence binding already treats as one."""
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
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )
    middle = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert middle.ok, middle.to_json()

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        subject_artifact_digest=DIGEST_A,
        supersedes=middle.data["checkpoint_record_id"],
    )

    assert result.ok, result.to_json()
    assert result.data["unresolved"] == []
    assert result.data["governing"] == first


# ... and it binds to the state of the artifact the ruling was verified against.
#
# The half of the rule review round 3 left open, found by round 4: `_correction_issue` compares
# `(trial_ref, control_point_index)` and never `subject_artifact_digest`, so a correction was free
# to redeclare which state of the artifact its claim is about and still cite a ruling verified
# against the state it superseded -- the same transplant narrowed from "any checkpoint" to "any
# chain-mate", and reachable through supported commands with one extra `--supersedes`.


def test_a_correction_that_redeclares_its_subject_may_not_cite_the_ruling(tmp_path):
    """Verbatim the reproduction: `Blocked` about state A, a `subject-mismatch` resolution verified
    against A, then a correction of that same control point declaring its claim is about **B** and
    citing the ruling anyway. Accepted, it would `Pass` on the item that binds A while excluding the
    item that binds B -- the state the claim is actually about."""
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
        subject_artifact_digest=DIGEST_B,
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in result.issues] == ["resolution-subject-mismatch"]
    assert result.issues[0].location == "resolution_refs"
    # Both digests, so the assessor is told what the ruling was about and what this record says.
    assert DIGEST_A in result.issues[0].message
    assert DIGEST_B in result.issues[0].message
    assert _snapshot(root) == before


def test_a_correction_that_drops_its_subject_may_not_cite_the_ruling_either(tmp_path):
    """`subject_artifact_digest` is optional, so "no state named" is the cheaper way to reach the
    same transplant: a record that says nothing about which state its claim is about cannot be the
    record a ruling verified against one particular state settles."""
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
    )

    assert [issue.code for issue in result.issues] == ["resolution-subject-mismatch"]
    assert _snapshot(root) == before


def test_an_unresolvable_ruling_is_not_held_to_a_subject_digest(tmp_path):
    """The rule is about `subject-mismatch` only, and says so by what it lets through.

    An `unresolvable` resolution is verified against no digest -- it names no winner, and every
    record citing one is pinned to `Blocked` whatever it claims about -- so holding it to a subject
    the record it was made against happened to carry would refuse a correction that changes nothing
    a reader could be misled by.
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
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
    )

    result = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        subject_artifact_digest=DIGEST_B,
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert result.ok, result.to_json()


def test_the_read_view_ignores_a_ruling_transplanted_onto_another_subject(tmp_path):
    """The read filter is the write refusal's own predicate, on this half of the rule too: a
    hand-edited record that cites a ruling verified against another state still shows its conflict
    standing, rather than settled by a verdict nobody re-checked."""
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
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )
    correction = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_B,
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert correction.ok, correction.to_json()

    # Hand-edited past the refusal: the correction now cites a ruling about a different state.
    document = dict(_document(root, correction.data["object"]))
    document["resolution_refs"] = [resolution]
    _workbench_fixtures.retrack_as_recorded(root, correction.data["object"], document)

    view = checkpoint_view_service.get_checkpoint_view(root)

    summary = next(
        entry
        for entry in view.data["checkpoints"]
        if entry["checkpoint_record_id"] == correction.data["checkpoint_record_id"]
    )
    assert summary["resolution_refs"] == [resolution]
    assert summary["precedence"]["unresolved"] == [[first, second]]
    assert summary["precedence"]["governing"] is None


def test_the_read_view_ignores_a_resolution_the_writer_would_have_refused(tmp_path):
    """The writer refuses the citation; the view filters it, so the two answer alike.

    A record naming an unbound resolution can only be reached by editing the store by hand, and a
    view that showed such a record's conflicts as settled would report the very pass by assertion
    the writer refused -- one rule with two spellings, in the one place the divergence would be
    invisible."""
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
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )
    stranger = _record(
        root,
        trial_ref=trial_id,
        control_point_index=1,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_B,
    )
    assert stranger.ok, stranger.to_json()

    # Hand-edited into the state the verb refuses: the record now names a resolution recorded
    # against a checkpoint it neither is nor supersedes.
    document = dict(_document(root, stranger.data["object"]))
    document["resolution_refs"] = [resolution]
    _workbench_fixtures.retrack_as_recorded(root, stranger.data["object"], document)

    view = checkpoint_view_service.get_checkpoint_view(root)

    summary = next(
        entry
        for entry in view.data["checkpoints"]
        if entry["checkpoint_record_id"] == stranger.data["checkpoint_record_id"]
    )
    assert summary["resolution_refs"] == [resolution]
    assert summary["precedence"]["unresolved"] == [[first, second]]
    assert summary["precedence"]["governing"] is None


def test_a_resolution_of_another_claim_covers_nothing(tmp_path):
    # The citation is bound in every other dimension -- same chain, same subject digest -- so what
    # is being isolated here is the **claim type** and nothing else: precedence is claim-relative,
    # and a ruling about a `state` claim settles no `artifact-correctness` conflict.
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
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_STATE,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        governing=first,
    )

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        subject_artifact_digest=DIGEST_A,
        # The correction the plan prescribes: one control point has one current outcome, so the
        # re-record supersedes the `Blocked` one rather than standing beside it.
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-conflict-unresolved"]


@pytest.mark.parametrize("status", ["Pass", "Fail", "N/A"])
def test_a_checkpoint_citing_an_unresolvable_resolution_is_pinned_to_blocked(tmp_path, status):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    blocked = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
    )
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither the rules nor the recorded facts settle which export was assessed",
    )
    before = _snapshot(root)

    result = _record(
        root,
        trial_ref=trial_id,
        status=status,
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        supersedes=blocked.data["checkpoint_record_id"],
    )

    # `Pass` is refused by the conflict rule first -- an `unresolvable` resolution covers nothing,
    # so the pair still stands -- and every other non-`Blocked` status by the resolution rule.
    codes = [issue.code for issue in result.issues]
    assert codes == (
        ["checkpoint-conflict-unresolved"]
        if status == "Pass"
        else ["checkpoint-blocked-by-resolution"]
    )
    assert _snapshot(root) == before


def test_blocked_is_recordable_while_citing_an_unresolvable_resolution(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    blocked = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
    )
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither the rules nor the recorded facts settle which export was assessed",
    )

    result = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
        resolution_refs=(resolution,),
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert result.ok, result.to_json()
    assert result.data["resolution_refs"] == [resolution]


def test_an_unresolvable_resolution_pins_a_status_even_with_no_conflict_left(tmp_path):
    # `Fail` never reaches the conflict rule, so this is the code that actually fires -- and it is
    # about a *status*, not about a pair.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    first, second = _conflicting_pair(root, tmp_path)
    blocked = _record(
        root,
        trial_ref=trial_id,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(first, second),
    )
    resolution = _write_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=first,
        second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither the rules nor the recorded facts settle which export was assessed",
    )

    result = _record(
        root,
        trial_ref=trial_id,
        status="Fail",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(),
        resolution_refs=(resolution,),
        supersedes=blocked.data["checkpoint_record_id"],
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-blocked-by-resolution"]


# --------------------------------------------------------------------------
# Rule 4: a `Pass` is about the state of the artifact its evidence is about
#
# Added review round 6. `_governs` accepts any non-empty `artifact_digest` and nothing compared it
# with the record's own `subject_artifact_digest`, so independent evidence about state B carried a
# `Pass --subject-artifact-digest A` with `governing` set, `unresolved` empty and every read path
# clean. A single item cannot conflict with itself, so no pair rule could ever have caught it.
# --------------------------------------------------------------------------


def test_a_pass_may_not_rest_on_evidence_about_another_state_of_the_artifact(tmp_path):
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
        subject_artifact_digest=DIGEST_A,
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-subject-mismatch"]
    # Both digests are named, because what the assessor has to decide is which of the two the check
    # actually covered -- and the refusal reports the derivation it made rather than withholding it.
    assert DIGEST_A in result.issues[0].message
    assert DIGEST_B in result.issues[0].message
    assert result.issues[0].location == "subject_artifact_digest"
    assert result.data["governing"] == other_state
    assert _snapshot(root) == before


def test_a_pass_over_evidence_about_the_state_it_declares_is_recorded(tmp_path):
    # The other side of the same rule: the legitimate flow is untouched, which is what makes the
    # refusal above about the mismatch rather than about carrying a subject digest at all.
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    same_state = _evidence(
        root,
        tmp_path,
        name="tool-a",
        kind="report",
        source="independent-tool",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(same_state,),
        subject_artifact_digest=DIGEST_A,
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] == same_state


def test_a_record_that_declares_no_subject_rests_on_the_state_its_evidence_names(tmp_path):
    """`subject_artifact_digest` is optional, and a record carrying none asserts nothing about which
    state its claim is about -- so there is nothing for the governing item to contradict, and the
    item's own digest is the only subject either document names. Recorded as a deliberate boundary
    of rule 4 rather than left to be rediscovered: requiring the field of every `Pass` would be a
    new mandatory-field contract this milestone never stated."""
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

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(other_state,),
    )

    assert result.ok, result.to_json()
    assert "subject_artifact_digest" not in _document(
        root,
        assessment_session._checkpoint_object_name(result.data["checkpoint_record_id"]),
    )


def test_a_governing_item_that_binds_no_digest_does_not_trip_the_subject_rule(tmp_path):
    """`_conflicting_pairs`' rule, applied here: an absent digest is silence, not a third opinion.
    An independently observed state governs a `state` claim without naming any artifact digest, and
    a record that does name one is not contradicted by evidence that says nothing about it."""
    root = _open_session(tmp_path)
    trial_id = _start_trial(root)
    observation = _evidence(root, tmp_path, trial_ref=trial_id)

    result = _record(
        root,
        trial_ref=trial_id,
        status="Pass",
        claim_type=admissibility.CLAIM_STATE,
        evidence_refs=(observation,),
        subject_artifact_digest=DIGEST_A,
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] == observation


@pytest.mark.parametrize("status", ["Fail", "Blocked", "N/A"])
def test_only_a_pass_is_held_to_the_state_its_evidence_is_about(tmp_path, status):
    # The same rule as the other two evidence rules: a claim about another state does not stop an
    # assessor recording what they observed, it stops them recording a pass.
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

    result = _record(
        root,
        trial_ref=trial_id,
        status=status,
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        evidence_refs=(other_state,),
        subject_artifact_digest=DIGEST_A,
    )

    assert result.ok, result.to_json()


# --------------------------------------------------------------------------
# The one predicate: every reason a status is not supportable
# --------------------------------------------------------------------------


def _item(intake_id: str, *, source: str, digest=None, authority: str) -> object:
    """One `EvidenceItem` as `precedence` sees it, assembled directly.

    The predicate under test is pure and takes the derivation's own output, so the unit tests below
    hand it that output rather than driving a session to produce it: what they are about is which
    *reasons* come back and in what order, and a session would only add a second thing that could
    fail.
    """
    return admissibility.EvidenceItem(
        intake_id=intake_id,
        intake={"source": source, "binding": {"artifact_digest": digest}},
        admissibility=admissibility.Admissibility(admissible=True, authority=authority, reasons=()),
    )


def test_the_predicate_reports_every_reason_rather_than_the_first(tmp_path):
    """What makes one predicate usable by the writer *and* the read paths: a refusal names one
    thing to fix, but a read has to answer "what is wrong with this record", and an assessor
    correcting a `Pass` that trips three rules needs all three."""
    verdict = admissibility.Precedence(
        governing=None, corroborating=(), excluded=(), unresolved=(("evi-1", "evi-2"),)
    )

    issues = checkpoint_rules._status_support_issues(
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        verdict=verdict,
        items=(),
        resolutions=(
            {
                "resolution_id": "res-1",
                "basis": admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
            },
        ),
        subject_artifact_digest=DIGEST_A,
    )

    assert [issue.code for issue in issues] == [
        "checkpoint-conflict-unresolved",
        "checkpoint-blocked-by-resolution",
    ]


@pytest.mark.parametrize(
    "governing, unresolved, expected",
    [
        # Precedence never gives a governing item and a standing pair at once: what it would take
        # to see the first rule and the last in one answer.
        (
            "evi-1",
            (("evi-1", "evi-2"),),
            [
                "checkpoint-conflict-unresolved",
                "checkpoint-blocked-by-resolution",
                "checkpoint-subject-mismatch",
            ],
        ),
        (None, (), ["checkpoint-blocked-by-resolution", "checkpoint-ungoverned"]),
        ("evi-1", (), ["checkpoint-blocked-by-resolution", "checkpoint-subject-mismatch"]),
    ],
)
def test_the_reasons_come_in_the_order_of_the_rules(governing, unresolved, expected):
    issues = checkpoint_rules._status_support_issues(
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        verdict=admissibility.Precedence(
            governing=governing, corroborating=(), excluded=(), unresolved=unresolved
        ),
        items=(
            _item(
                "evi-1",
                source=admissibility.SOURCE_INDEPENDENT_TOOL,
                digest=DIGEST_B,
                authority=admissibility.AUTHORITY_DEMONSTRATED,
            ),
        ),
        resolutions=(
            {"resolution_id": "res-1", "basis": admissibility.RESOLUTION_BASIS_UNRESOLVABLE},
        ),
        subject_artifact_digest=DIGEST_A,
    )

    assert [issue.code for issue in issues] == expected


def test_nothing_governing_is_not_reported_a_second_time_as_the_conflict(tmp_path):
    """`precedence` withholds `governing` **because** the top candidates disagree, so
    `checkpoint-ungoverned` over a set with a standing pair is the same fact rule 1 already reports
    -- and reports usefully, by naming the pairs. Both rules are `Pass`-only, so nothing is lost."""
    ungoverned = admissibility.Precedence(
        governing=None, corroborating=(), excluded=(), unresolved=()
    )
    conflicted = admissibility.Precedence(
        governing=None, corroborating=(), excluded=(), unresolved=(("evi-1", "evi-2"),)
    )
    arguments = {
        "status": "Pass",
        "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        "items": (),
        "resolutions": (),
        "subject_artifact_digest": None,
    }

    assert [
        issue.code
        for issue in checkpoint_rules._status_support_issues(verdict=ungoverned, **arguments)
    ] == ["checkpoint-ungoverned"]
    assert [
        issue.code
        for issue in checkpoint_rules._status_support_issues(verdict=conflicted, **arguments)
    ] == ["checkpoint-conflict-unresolved"]


def test_the_writer_refuses_with_the_first_reason_the_predicate_reports(tmp_path):
    # `_status_refusal` is the writer's view of the same predicate: one issue, and the order is what
    # makes it the most useful one -- the pairs still standing are what would have to change first.
    verdict = admissibility.Precedence(
        governing=None, corroborating=(), excluded=(), unresolved=(("evi-1", "evi-2"),)
    )
    arguments = {
        "status": "Pass",
        "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        "verdict": verdict,
        "items": (),
        "resolutions": (),
        "subject_artifact_digest": None,
    }

    refusal = checkpoint_rules._status_refusal(**arguments)
    reasons = checkpoint_rules._status_support_issues(**arguments)

    assert refusal.code == reasons[0].code
    assert refusal.location == reasons[0].location
    # The preamble is the writer's and not the predicate's: the read paths are diagnosing a record
    # that already exists rather than refusing to write one.
    assert refusal.message == f"refusing to record 'Pass': {reasons[0].message}"


def test_a_supported_status_reports_no_reason_at_all(tmp_path):
    issues = checkpoint_rules._status_support_issues(
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        verdict=admissibility.Precedence(
            governing="evi-1", corroborating=(), excluded=(), unresolved=()
        ),
        items=(
            _item(
                "evi-1",
                source=admissibility.SOURCE_INDEPENDENT_TOOL,
                digest=DIGEST_A,
                authority=admissibility.AUTHORITY_DEMONSTRATED,
            ),
        ),
        resolutions=(),
        subject_artifact_digest=DIGEST_A,
    )

    assert issues == []


def test_the_writer_and_the_read_view_hold_a_pass_to_one_predicate():
    """The consolidation itself, pinned. Five review rounds each found another way for a caller to
    reach a recorded `Pass` no read path would question, and every one of them was the same defect:
    the writer refused something the readers never re-asked. Two call sites, one function."""
    writer = inspect.getsource(checkpoint_service.record_checkpoint)
    reader = inspect.getsource(checkpoint_view_service._checkpoint_answers)

    assert "_status_refusal" in writer
    assert "_status_support_issues" in reader
    # And the writer's spelling *is* the predicate rather than a second copy of the rules.
    assert "_status_support_issues" in inspect.getsource(checkpoint_rules._status_refusal)
