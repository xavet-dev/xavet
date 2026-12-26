"""`session close --confirm`, check 7: every current recorded outcome is still supportable.

The other nine checks, and what `closed` means, are in `test_session_close.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_outcomes import (
    ACTOR,
    OPERATOR,
    REF,
    _assert_unchanged,
    _attempted,
    _audit_lines,
    _closable,
    _close_trial,
    _last_operation,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_service,
    evidence_service,
    resolution_service,
    session_close_service,
    session_view_service,
)

# --------------------------------------------------------------------------
# Check 7: every current recorded outcome is still supportable -- no pass the evidence base no
# longer carries, and none resting on evidence that has since come into conflict
# --------------------------------------------------------------------------

#: Two artifact digests, so two cited items can be statements about two different states of the
#: artifact -- the one input `precedence` reports as an unresolved pair.
DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


def _tool_report(root: Path, tmp_path: Path, name: str, *, digest: str, **binding) -> str:
    """One `independent-tool` report bound as `binding` says, taken into the session."""
    supplied = Path(tmp_path) / "collected"
    supplied.mkdir(parents=True, exist_ok=True)
    path = supplied / name
    path.write_text(f"observed: {name}\n", encoding="utf-8")
    result = evidence_service.add_evidence(
        root,
        kind="report",
        file=path,
        source="independent-tool",
        collected_by=OPERATOR,
        actor=ACTOR,
        artifact_digest=digest,
        **binding,
    )
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _flagged(tmp_path: Path) -> tuple[Path, dict]:
    """A session that passes checks 1-6 and whose one `Pass` has come into conflict since.

    Everything check 6 asks for is answered -- both control points of the one attempt, the trial
    closed, the input checkpoint closed -- so a refusal here can only be check 7's, which is what
    makes the ordering claims below real rather than incidental.
    """
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial_id = _attempted(root)
    # Session-level rather than trial-bound, so the pair that arrives below stands over *this*
    # record alone: a trial-bound arrival would also put the other control point's record (which
    # cites nothing) into conflict, and two flagged records would blur what each assertion is about.
    first = _tool_report(root, tmp_path, "tool-a.txt", digest=DIGEST_A)
    passed = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_id,
        control_point_index=0,
        status="Pass",
        claim_type="artifact-correctness",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()
    for index in range(1, len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)):
        answered = checkpoint_service.record_checkpoint(
            root,
            trial_ref=trial_id,
            control_point_index=index,
            status="Fail",
            claim_type="state",
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
        assert answered.ok, answered.to_json()
    _close_trial(root, trial_id)

    # Bound to the recorded outcome and to no trial -- the binding `evidence-add --checkpoint`
    # records, and the one arrival the flag was blind to before review round 5.
    second = _tool_report(
        root,
        tmp_path,
        "tool-b.txt",
        digest=DIGEST_B,
        checkpoint_ref=passed.data["checkpoint_record_id"],
    )
    return root, {
        "trial": trial_id,
        "checkpoint": passed.data["checkpoint_record_id"],
        "first": first,
        "second": second,
    }


def test_close_refuses_while_a_conflict_that_arrived_after_a_record_still_stands(tmp_path):
    """Added review round 5. `session validate` reported the conflict and `close --confirm`
    closed the session anyway -- after which the correction that clears it is unrecordable for
    ever, because `closed` is terminal and every recording verb refuses it. The record is still not
    invalidated; what the check settles is what a *close* may do about the diagnosis."""
    root, ids = _flagged(tmp_path)
    diagnosed = session_view_service.validate_session(root)
    assert [issue.code for issue in diagnosed.issues] == ["conflict-after-record"]
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["conflict-after-record"]
    assert ids["first"] in result.issues[0].message
    assert ids["second"] in result.issues[0].message
    assert result.data["status"] == "open"
    _assert_unchanged(root, operation, lines)


def test_the_flag_refuses_the_close_and_still_edits_nothing(tmp_path):
    # The owner decision of 2026-08-24 is unchanged by the refusal: the record stands, byte for
    # byte, and nothing about the conflict is stored on it.
    root, ids = _flagged(tmp_path)

    session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    document = _workbench_fixtures.read_session_object(
        root, assessment_session._checkpoint_object_name(ids["checkpoint"])
    )
    assert document["checkpoint"]["status"] == "Pass"
    assert "conflict_after_record" not in document


def test_the_conflict_check_answers_before_the_confirmation_check(tmp_path):
    # Unconfirmed as well, so the ordering claim is exercised: check 7 must answer, not check 10.
    root, _ = _flagged(tmp_path)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert [issue.code for issue in result.issues] == ["conflict-after-record"]


def test_an_unanswered_control_point_answers_before_the_conflict_check(tmp_path):
    # And the other side of the ordering: check 6 is asked first, so a session broken in both ways
    # is told about the missing record rather than about the conflict.
    root, _ids = _flagged(tmp_path)
    second_attempt = _attempted(root)
    _close_trial(root, second_attempt)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-missing"]


def test_the_readiness_report_shows_the_conflict_check_outstanding(tmp_path):
    root, _ = _flagged(tmp_path)

    readiness = session_view_service.get_session_view(root).data["close_readiness"]

    check = next(entry for entry in readiness["checks"] if entry["check"] == 7)
    assert check["name"] == "outcomes-supportable"
    assert check["holds"] is False
    assert [issue["code"] for issue in check["issues"]] == ["conflict-after-record"]
    assert readiness["closable"] is False


def test_a_conflict_answer_that_cannot_be_derived_holds_the_close_too(tmp_path):
    """ "No conflict stands" over the records that happened to derive would be the pass by silence
    the rule exists to forbid, so a summary whose `precedence` came back `None` fails check 7 and
    the refusal that stopped the derivation is what it reports.

    Only then: a damaged document that broke no derivation stays `session validate`'s business, and
    does not become a new close refusal this milestone never stated.
    """
    root, ids = _flagged(tmp_path)
    manifest = _workbench_fixtures.read_session_manifest(root)
    # The item the record **cites**: `_cited_items` loads it to derive the answer at all, so the
    # derivation refuses rather than coming back clean.
    del manifest["objects"][assessment_session._evidence_object_name(ids["first"])]
    _workbench_fixtures.write_session_manifest(root, manifest)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    # The dropped record itself is named, from the audit log, and not only the citation of it.
    name = assessment_session._evidence_object_name(ids["first"])
    assert [(issue.code, issue.location) for issue in result.issues] == [
        ("evidence-invalid", f"objects.{name}")
    ]
    _assert_unchanged(root, operation, lines)


def _unsupported(tmp_path: Path, binding: str = "checkpoint") -> tuple[Path, dict]:
    """A session that passes checks 1-6 and whose one `Pass` no longer has a governing item.

    The supported sequence review round 6 found: the item the pass rested on is superseded by a
    later intake, and the replacement -- an operator note -- governs no `artifact-correctness`
    claim. No pair stands, so the conflict flag has nothing to report.

    `binding` picks which of the three supported spellings of that later `evidence-add` is used.
    All three must reach the same refusal, and until review round 7 only the first did: the current
    evidence base was gathered by *binding*, so a replacement bound to neither the checkpoint nor
    the trial -- which `evidence-add --supersedes` alone is, and which is a fully supported command
    -- was in neither map and the superseded item went on governing.
    """
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial_id = _attempted(root)
    governing = _tool_report(root, tmp_path, "tool-a.txt", digest=DIGEST_A)
    passed = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_id,
        control_point_index=0,
        status="Pass",
        claim_type="artifact-correctness",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(governing,),
        subject_artifact_digest=DIGEST_A,
    )
    assert passed.ok, passed.to_json()
    for index in range(1, len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)):
        answered = checkpoint_service.record_checkpoint(
            root,
            trial_ref=trial_id,
            control_point_index=index,
            status="Fail",
            claim_type="state",
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
        assert answered.ok, answered.to_json()
    _close_trial(root, trial_id)

    note = Path(tmp_path) / "collected" / "operator-note.txt"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("observed: an operator note\n", encoding="utf-8")
    replacement = evidence_service.add_evidence(
        root,
        kind="note",
        file=note,
        source="operator",
        collected_by=OPERATOR,
        actor=ACTOR,
        supersedes=governing,
        **{
            "checkpoint": {"checkpoint_ref": passed.data["checkpoint_record_id"]},
            "trial": {"trial_ref": trial_id},
            "session": {},
        }[binding],
    )
    assert replacement.ok, replacement.to_json()
    return root, {
        "trial": trial_id,
        "checkpoint": passed.data["checkpoint_record_id"],
        "governing": governing,
    }


@pytest.mark.parametrize("binding", ["checkpoint", "trial", "session"])
def test_close_refuses_while_a_recorded_pass_rests_on_nothing(tmp_path, binding):
    """Added review round 6, widened to all three bindings in round 7. Check 7 asked only whether a
    conflicting **pair** stood, so a `Pass` left with no governing item at all -- by a legal
    `evidence-add --checkpoint <chk> --supersedes <governing-item>` -- validated and closed clean.
    The check now asks the whole question the recording verb asks, through the one predicate that
    verb refuses on.

    And it asks it however the replacement was bound. `evidence-add --supersedes` requires neither
    `--trial` nor `--checkpoint`; round 4 taught the read view to gather trial-bound arrivals and
    round 6 checkpoint-bound ones, but a replacement bound to nothing was in neither map, so the
    plainest spelling of the correction was the one the readers could not see."""
    root, ids = _unsupported(tmp_path, binding)
    diagnosed = session_view_service.validate_session(root)
    assert [issue.code for issue in diagnosed.issues] == ["checkpoint-ungoverned"]
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]
    assert ids["checkpoint"] in result.issues[0].message
    assert result.data["status"] == "open"
    _assert_unchanged(root, operation, lines)


def test_the_readiness_report_shows_the_unsupported_outcome_outstanding(tmp_path):
    root, _ids = _unsupported(tmp_path)

    readiness = session_view_service.get_session_view(root).data["close_readiness"]

    check = next(entry for entry in readiness["checks"] if entry["check"] == 7)
    assert check["name"] == "outcomes-supportable"
    assert check["holds"] is False
    assert [issue["code"] for issue in check["issues"]] == ["checkpoint-ungoverned"]
    assert readiness["closable"] is False


def test_superseding_the_unsupported_record_lets_the_session_close(tmp_path):
    # A check and not a trap: the correction is the ordinary one, and it is recordable while the
    # session is open.
    root, ids = _unsupported(tmp_path)

    corrected = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Fail",
        claim_type="artifact-correctness",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        supersedes=ids["checkpoint"],
    )
    assert corrected.ok, corrected.to_json()

    assert session_view_service.validate_session(root).ok
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok


def test_performing_the_prescribed_correction_lets_the_session_close(tmp_path):
    """The refusal is a check and not a trap: the remedy is the three records
    `conflict-after-record`'s own message spells out, and all three are recordable while the
    session is open. Recorded here in full, ending in a close that succeeds."""
    root, ids = _flagged(tmp_path)

    blocked = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Blocked",
        claim_type="artifact-correctness",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"], ids["second"]),
        subject_artifact_digest=DIGEST_A,
        supersedes=ids["checkpoint"],
    )
    assert blocked.ok, blocked.to_json()
    resolved = resolution_service.record_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        conflict_first=ids["first"],
        conflict_second=ids["second"],
        basis="subject-mismatch",
        rationale="the two reports describe two different exports of the same model",
        resolved_by=OPERATOR,
        actor=ACTOR,
    )
    assert resolved.ok, resolved.to_json()
    corrected = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Pass",
        claim_type="artifact-correctness",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"], ids["second"]),
        resolution_refs=(resolved.data["resolution_id"],),
        subject_artifact_digest=DIGEST_A,
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert corrected.ok, corrected.to_json()

    assert session_view_service.validate_session(root).ok
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok
