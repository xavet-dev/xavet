"""`resolution_service.record_resolution` -- the recorded conflict resolution.

`admissibility.precedence` has reported `unresolved` pairs since M3A-2a with no production caller,
and its own docstring named this milestone as what turns them into a record. This module is that
caller's test, and three properties carry it:

1. **The conflict is verified, never accepted.** The service re-derives the answer over the *cited
   checkpoint's* own evidence, through the one resolution-aware spelling
   `admissibility.precedence_with_resolutions`, and refuses `conflict-not-unresolved` unless the
   given pair is one the rules currently report as standing. An assessor may not resolve a conflict
   the rules never had, and may not resolve one the record they cite already settles.

2. **The basis is verified, never accepted.** `subject-mismatch` requires the cited checkpoint to
   carry a `subject_artifact_digest` and requires exactly one of the pair to bind it -- so the
   `governing` field records the outcome of a check rather than a preference. `unresolvable` forbids
   `governing` and requires a rationale, and pins every checkpoint citing it to `Blocked`, which is
   `record_checkpoint`'s rule and tested there.

3. **`claim_type` is copied from the checkpoint, never supplied.** The verb takes no such argument:
   a conflict is only ever unresolved *for a claim*, and a resolution that settled one for a claim
   its checkpoint never made would be a record about nothing.

Every session here is reached through `_workbench_fixtures`, never assembled by hand, and every
checkpoint through the real `record_checkpoint` verb -- so the conflicts these tests resolve are the
ones a supported command sequence actually produces.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import (
    ACTOR,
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
    lock,
    resolution_service,
    session_manifest,
    session_service,
    trial_service,
)
from tools.assessment.workbench.errors import WorkbenchError

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
TEST_CASE = "tc-1"

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
DIGEST_C = "sha256:" + "c" * 64

RATIONALE = "the two reports describe two different exports of the same model"


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _audit(root: Path) -> list[dict]:
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]


def _snapshot(root: Path) -> tuple:
    """What a refused resolution must not have moved: its own category and the checkpoint's.

    The second half matters as much as the first: a resolution is a *separate, later* record and
    never an edit of the checkpoint it cites, so a refusal -- and a success -- must leave the cited
    checkpoint's bytes exactly where they were.
    """
    return (
        _workbench_fixtures.session_snapshot(
            root, category=assessment_session.RESOLUTIONS_CATEGORY
        ),
        _workbench_fixtures.session_snapshot(
            root, category=assessment_session.CHECKPOINTS_CATEGORY
        ),
    )


def _evidence(
    root: Path,
    tmp_path: Path,
    *,
    name: str,
    kind: str = "report",
    source: str = "independent-tool",
    trial_ref=None,
    artifact_digest=None,
) -> str:
    supplied = Path(tmp_path) / "collected"
    supplied.mkdir(parents=True, exist_ok=True)
    path = supplied / f"{name}.txt"
    path.write_text(f"observed: {name}\n", encoding="utf-8")
    result = evidence_service.add_evidence(
        root,
        kind=kind,
        file=path,
        source=source,
        collected_by=OPERATOR,
        actor=ACTOR,
        trial_ref=trial_ref,
        artifact_digest=artifact_digest,
    )
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _evidence_against(root: Path, tmp_path: Path, name: str, checkpoint, digest: str) -> str:
    """One `independent-tool` report bound to a checkpoint **and** to an artifact digest.

    Written past `evidence_service.add_evidence`, which takes no `--checkpoint` until M3A-2b's
    Task 12 wired one: the field is set on the committed document, in its slot and its audit entry, so the reader
    under test still re-hashes and re-validates what it reads.
    """
    intake_id = _evidence(root, tmp_path, name=name, artifact_digest=digest)
    object_name = assessment_session._evidence_object_name(intake_id)
    document = dict(_document(root, object_name))
    binding = dict(document["binding"])
    binding["checkpoint_ref"] = checkpoint.data["checkpoint_record_id"]
    document["binding"] = binding
    _workbench_fixtures.retrack_as_recorded(root, object_name, document)
    return intake_id


def _conflicting_pair(root: Path, tmp_path: Path, *, second_digest: str = DIGEST_B):
    """Two equally authoritative `independent-tool` items binding **different** artifact digests --
    the one input `precedence` reports as `unresolved`."""
    return (
        _evidence(root, tmp_path, name="tool-a", artifact_digest=DIGEST_A),
        _evidence(root, tmp_path, name="tool-b", artifact_digest=second_digest),
    )


def _blocked_checkpoint(
    root: Path,
    tmp_path: Path,
    *,
    subject_artifact_digest=DIGEST_A,
    second_digest: str = DIGEST_B,
    claim_type: str = admissibility.CLAIM_ARTIFACT_CORRECTNESS,
):
    """A recorded `Blocked` checkpoint over a standing conflict, and the pair that made it standing.

    The state the plan's own sequence reaches before a resolution is recorded: `Pass` was refused
    over the pair, so the assessor recorded what they observed and now resolves it.
    """
    trial = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    first, second = _conflicting_pair(root, tmp_path, second_digest=second_digest)

    blocked = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status="Blocked",
        claim_type=claim_type,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        subject_artifact_digest=subject_artifact_digest,
    )
    assert blocked.ok, blocked.to_json()
    assert blocked.data["unresolved"] == [[first, second]]
    return blocked.data["checkpoint_record_id"], first, second, trial.data["trial_id"]


def _resolve(root: Path, **overrides):
    kwargs = {
        "basis": admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        "rationale": RATIONALE,
        "resolved_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return resolution_service.record_resolution(root, **kwargs)


# --------------------------------------------------------------------------
# A verified `subject-mismatch`
# --------------------------------------------------------------------------


def _writing_verb(tmp_path: Path):
    """A session holding a `Blocked` checkpoint over a standing conflict, and the call that would
    resolve it -- the one state in which `record_resolution` reaches its commit at all."""
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    return root, lambda: _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )


def test_a_subject_mismatch_resolution_is_recorded_against_a_standing_conflict(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.ok, result.to_json()
    assert result.data["resolution_id"].startswith(assessment_session.RESOLUTION_ID_PREFIX)
    assert result.data["checkpoint_ref"] == checkpoint_ref
    assert result.data["basis"] == admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH
    assert result.data["governing"] == first
    assert result.data["conflict"] == {"first": first, "second": second}


def test_the_conflict_is_derived_over_the_cited_checkpoints_whole_supersedes_chain(tmp_path):
    """A re-record must not put a genuine conflict out of reach of resolution.

    Evidence collected against a checkpoint binds to that checkpoint and to every id in its
    `supersedes` chain -- one control-point outcome under correction, not a parade of strangers --
    and `record_resolution` derives over the same set the writer did. Drop the chain and the two
    intakes bound to the superseded record become `checkpoint-mismatch`, so they are excluded from
    the claim, the pair stops standing, and the resolution is refused `conflict-not-unresolved`:
    the conflict would be permanently unresolvable the moment the checkpoint was re-recorded."""
    root = _open_session(tmp_path)
    trial = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    blocked = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        subject_artifact_digest=DIGEST_A,
    )
    assert blocked.ok, blocked.to_json()
    # Bound to the record that is about to be superseded -- which is how it goes: the id is minted
    # by the checkpoint, so evidence citing one is always collected after it was recorded.
    first = _evidence_against(root, tmp_path, "tool-a", blocked, DIGEST_A)
    second = _evidence_against(root, tmp_path, "tool-b", blocked, DIGEST_B)

    again = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_A,
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert again.ok, again.to_json()
    assert again.data["unresolved"] == [[first, second]]

    result = _resolve(
        root,
        checkpoint_ref=again.data["checkpoint_record_id"],
        conflict_first=first,
        conflict_second=second,
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] == first


def test_the_recorded_document_carries_the_whole_resolution(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    document = _document(root, result.data["object"])
    assert document == {
        "resolution_id": result.data["resolution_id"],
        "session_id": _layout(root).session_id,
        "checkpoint_ref": checkpoint_ref,
        "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        "conflict": {"first": first, "second": second},
        "basis": admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        "rationale": RATIONALE,
        "governing": first,
        "resolved_by": OPERATOR,
        "resolved_at": document["resolved_at"],
    }
    assert document["resolved_at"].endswith("Z")


def test_the_record_is_filed_under_the_slot_its_own_id_names(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    expected = assessment_session._resolution_object_name(result.data["resolution_id"])
    assert result.data["object"] == expected
    assert session_manifest._tracks_resolution(_layout(root), result.data["resolution_id"])
    assert checkpoint_records.load_resolution(
        _layout(root), result.data["resolution_id"]
    ) == _document(root, expected)


def test_the_governing_item_is_the_one_that_binds_the_checkpoints_subject(tmp_path):
    # Not the first named, and not the caller's preference: the one whose `binding.artifact_digest`
    # is the digest the checkpoint says its claim is about.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(
        root, tmp_path, subject_artifact_digest=DIGEST_B
    )

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] == second


def test_the_claim_type_is_copied_from_the_checkpoint(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(
        root, tmp_path, claim_type=admissibility.CLAIM_STATE
    )

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["claim_type"] == admissibility.CLAIM_STATE


def test_the_verb_takes_no_claim_type_argument(tmp_path):
    # Copied rather than accepted, so the two cannot drift into a resolution that settles a conflict
    # for a claim its checkpoint never made.
    parameters = inspect.signature(resolution_service.record_resolution).parameters
    assert "claim_type" not in parameters
    assert parameters["governing"].default is None
    assert parameters["governing"].kind is inspect.Parameter.KEYWORD_ONLY


def test_the_pair_is_recorded_in_precedences_own_reported_order(tmp_path):
    # Named the other way round by the caller; written the way the rules report it, because
    # `precedence_with_resolutions` matches a pair unordered and two spellings of one pair would be
    # two records of one conflict.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=second, conflict_second=first
    )

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["conflict"] == {
        "first": first,
        "second": second,
    }


def test_the_cited_checkpoint_is_not_touched(tmp_path):
    # A resolution is a separate, later record; the checkpoint is corrected by supersession, never
    # by an edit to bytes an audit entry already hashed.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    checkpoint_object = assessment_session._checkpoint_object_name(checkpoint_ref)
    before = _document(root, checkpoint_object)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.ok, result.to_json()
    assert _document(root, checkpoint_object) == before
    assert "resolution_refs" in before and before["resolution_refs"] == []


def test_the_audit_entry_names_the_conflict_and_the_basis(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    entry = _audit(root)[-1]
    assert entry["event_type"] == assessment_session.RESOLUTION_RECORDED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    assert entry["detail"]["resolution_id"] == result.data["resolution_id"]
    assert entry["detail"]["checkpoint_ref"] == checkpoint_ref
    assert entry["detail"]["claim_type"] == admissibility.CLAIM_ARTIFACT_CORRECTNESS
    assert entry["detail"]["basis"] == admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH
    assert entry["detail"]["conflict"] == [first, second]
    assert entry["detail"]["governing"] == first
    assert entry["detail"]["resolved_by"] == OPERATOR
    assert entry["detail"]["content_hash"] == result.data["content_hash"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "resolution_id",
        "checkpoint_ref",
        "claim_type",
        "conflict",
        "basis",
        "governing",
        "resolved_by",
        "content_hash",
    ]


def test_the_session_status_is_unchanged_by_a_resolution(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.data["session"]["status"] == assessment_session.OPEN_STATUS


def test_recording_takes_the_lock_before_it_loads_the_manifest(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert result.ok, result.to_json()
    assert order[:2] == ["lock", "load"]


# --------------------------------------------------------------------------
# `unresolvable`
# --------------------------------------------------------------------------


def test_an_unresolvable_resolution_is_recorded_with_no_governing_item(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither report says which export it read",
    )

    assert result.ok, result.to_json()
    assert result.data["governing"] is None
    document = _document(root, result.data["object"])
    assert "governing" not in document
    assert document["basis"] == admissibility.RESOLUTION_BASIS_UNRESOLVABLE


def test_an_unresolvable_resolution_needs_no_subject_digest_on_the_checkpoint(tmp_path):
    # The subject digest is what makes `subject-mismatch` checkable; `unresolvable` claims nothing
    # about which state of the artifact the claim was about, so it asks for nothing.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(
        root, tmp_path, subject_artifact_digest=None
    )

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither report says which export it read",
    )

    assert result.ok, result.to_json()


def test_an_unresolvable_resolution_that_names_a_governing_item_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither report says which export it read",
        governing=first,
    )

    assert [issue.code for issue in result.issues] == ["resolution-basis-unsupported"]
    assert _snapshot(root) == before


def test_an_unresolvable_resolution_still_leaves_the_pair_standing(tmp_path):
    # Task 7's rule, asserted from this end: `unresolvable` *confirms* the conflict, so a `Pass`
    # over the same pair is still refused for the conflict rather than only for the resolution.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, trial_ref = _blocked_checkpoint(root, tmp_path)
    resolution = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
        rationale="neither report says which export it read",
    )
    assert resolution.ok, resolution.to_json()

    result = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_ref,
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        resolution_refs=(resolution.data["resolution_id"],),
        supersedes=checkpoint_ref,
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-conflict-unresolved"]


# --------------------------------------------------------------------------
# The recorded resolution is what lets the re-record reach `Pass`
# --------------------------------------------------------------------------


def test_the_recorded_resolution_lets_the_re_record_reach_pass(tmp_path):
    """The plan's whole sequence, through the real verbs and nothing hand-written: record the
    checkpoint `Blocked`, record the resolution against it, re-record citing the resolution."""
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, trial_ref = _blocked_checkpoint(root, tmp_path)

    resolution = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )
    assert resolution.ok, resolution.to_json()

    passed = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_ref,
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        resolution_refs=(resolution.data["resolution_id"],),
        subject_artifact_digest=DIGEST_A,
        supersedes=checkpoint_ref,
    )

    assert passed.ok, passed.to_json()
    assert passed.data["unresolved"] == []
    assert passed.data["governing"] == first
    assert passed.data["excluded"] == [second]


def test_a_pair_the_cited_checkpoint_already_settles_is_refused(tmp_path):
    # The checkpoint's own `resolution_refs` are applied before the pairs are read off, which is the
    # one resolution-aware spelling every other caller uses. A pair the record already settles is
    # not a conflict that stands, and a second resolution of it would be a second answer to one
    # question.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, trial_ref = _blocked_checkpoint(root, tmp_path)
    resolution = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )
    assert resolution.ok, resolution.to_json()
    passed = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_ref,
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        resolution_refs=(resolution.data["resolution_id"],),
        subject_artifact_digest=DIGEST_A,
        supersedes=checkpoint_ref,
    )
    assert passed.ok, passed.to_json()
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=passed.data["checkpoint_record_id"],
        conflict_first=first,
        conflict_second=second,
    )

    assert [issue.code for issue in result.issues] == ["conflict-not-unresolved"]
    assert _snapshot(root) == before


# --------------------------------------------------------------------------
# The conflict is verified: `conflict-not-unresolved`
# --------------------------------------------------------------------------


def test_a_pair_the_rules_agree_on_is_refused(tmp_path):
    # Two items binding the *same* digest agree; agreement is corroboration, and there is nothing to
    # resolve.
    root = _open_session(tmp_path)
    trial = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    first = _evidence(root, tmp_path, name="tool-a", artifact_digest=DIGEST_A)
    second = _evidence(root, tmp_path, name="tool-b", artifact_digest=DIGEST_A)
    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_A,
    )
    assert recorded.ok, recorded.to_json()
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=recorded.data["checkpoint_record_id"],
        conflict_first=first,
        conflict_second=second,
    )

    assert [issue.code for issue in result.issues] == ["conflict-not-unresolved"]
    assert result.data["precedence"]["unresolved"] == []
    assert _snapshot(root) == before


def test_a_pair_naming_an_intake_this_session_does_not_track_is_refused(tmp_path):
    # No separate existence check is needed and none is made: an intake the session does not track
    # is in no pair the rules report, which is exactly what this code says.
    root = _open_session(tmp_path)
    checkpoint_ref, first, _second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second="evi-" + "0" * 32,
    )

    assert [issue.code for issue in result.issues] == ["conflict-not-unresolved"]
    assert _snapshot(root) == before


def test_a_pair_naming_an_intake_the_checkpoint_does_not_cite_is_refused(tmp_path):
    # The derivation is over the *cited* items, exactly as `record_checkpoint`'s is: an intake this
    # checkpoint never rested on is in no conflict this checkpoint has.
    root = _open_session(tmp_path)
    checkpoint_ref, first, _second, _trial = _blocked_checkpoint(root, tmp_path)
    uncited = _evidence(root, tmp_path, name="tool-c", artifact_digest=DIGEST_C)
    before = _snapshot(root)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=uncited
    )

    assert [issue.code for issue in result.issues] == ["conflict-not-unresolved"]
    assert _snapshot(root) == before


def test_the_refusal_names_what_the_rules_do_report(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second="evi-" + "0" * 32,
    )

    assert result.data["precedence"]["unresolved"] == [[first, second]]
    assert first in result.issues[0].message and second in result.issues[0].message


def test_a_degenerate_pair_of_one_intake_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, _second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=first
    )

    assert [issue.code for issue in result.issues] == ["conflict-not-unresolved"]
    assert _snapshot(root) == before


# --------------------------------------------------------------------------
# The basis is verified: `resolution-basis-unsupported`
# --------------------------------------------------------------------------


def test_a_subject_mismatch_against_a_checkpoint_with_no_subject_digest_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(
        root, tmp_path, subject_artifact_digest=None
    )
    before = _snapshot(root)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert [issue.code for issue in result.issues] == ["resolution-basis-unsupported"]
    assert "subject_artifact_digest" in result.issues[0].message
    assert _snapshot(root) == before


def test_a_subject_mismatch_no_item_of_the_pair_binds_is_refused(tmp_path):
    # The checkpoint's claim is about a state neither of the conflicting items measured, so neither
    # is the one it is about -- and nothing here lets the assessor nominate one anyway.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(
        root, tmp_path, subject_artifact_digest=DIGEST_C
    )
    before = _snapshot(root)

    result = _resolve(
        root, checkpoint_ref=checkpoint_ref, conflict_first=first, conflict_second=second
    )

    assert [issue.code for issue in result.issues] == ["resolution-basis-unsupported"]
    assert _snapshot(root) == before


def test_a_nominated_governing_item_the_digests_do_not_bear_out_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        governing=second,
    )

    assert [issue.code for issue in result.issues] == ["resolution-basis-unsupported"]
    assert _snapshot(root) == before


def test_a_nominated_governing_item_the_digests_do_bear_out_is_accepted(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        governing=first,
    )

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["governing"] == first


def test_the_both_bind_branch_refuses_rather_than_crashing():
    """`_conflicting_pairs` pairs only items whose `artifact_digest` values *differ*, so two items
    of one unresolved pair can never both bind one subject digest -- the branch is unreachable
    through the verb.

    It is still a guard rather than a comment, and the guard is a `WorkbenchError` rather than a
    bare `assert`: `python -O` strips an assertion entirely, so an assertion-only guard is one the
    deployed instrument does not have, and an `AssertionError` escaping the verb's own
    `except WorkbenchError` would reach the CLI as exit 3. Called directly here, with the impossible
    input constructed by hand, because that is the only way to reach it -- and asserting the
    *behaviour* rather than grepping the source for the word `assert`, which would pass for a guard
    that had been deleted and replaced by a comment."""
    intakes = {
        "evi-" + "1" * 32: {"binding": {"artifact_digest": DIGEST_A}},
        "evi-" + "2" * 32: {"binding": {"artifact_digest": DIGEST_A}},
    }
    with pytest.raises(WorkbenchError) as excinfo:
        resolution_service._subject_mismatch_governing(tuple(intakes), intakes, DIGEST_A)

    assert excinfo.value.issue.code == "resolution-basis-unsupported"
    assert "_conflicting_pairs" in excinfo.value.issue.message
    # The guard survives an optimized run, which is the whole reason it is not an `assert`.
    assert "assert " not in inspect.getsource(resolution_service._subject_mismatch_governing)


# --------------------------------------------------------------------------
# Everything else that refuses, and writes nothing
# --------------------------------------------------------------------------


def test_a_checkpoint_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref="chk-" + "0" * 32,
        conflict_first="evi-" + "1" * 32,
        conflict_second="evi-" + "2" * 32,
    )

    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    assert _snapshot(root) == before


def test_a_basis_outside_the_vocabulary_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis="superseded",
    )

    assert [issue.code for issue in result.issues] == ["resolution-invalid"]
    assert _snapshot(root) == before


@pytest.mark.parametrize("rationale", ["", "   "])
def test_a_resolution_with_no_rationale_is_refused(tmp_path, rationale):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        rationale=rationale,
    )

    assert [issue.code for issue in result.issues] == ["resolution-invalid"]
    assert _snapshot(root) == before


def test_a_resolver_the_register_does_not_carry_is_refused(tmp_path):
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    before = _snapshot(root)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        resolved_by="nobody",
    )

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    assert _snapshot(root) == before


@pytest.mark.parametrize("basis", sorted(admissibility.CONFLICT_RESOLUTION_BASES))
def test_the_earliest_broken_rule_is_the_one_refused_with(tmp_path, monkeypatch, basis):
    """Every rule broken at once, one more per step and from the last to the first. Nothing a step
    broke is repaired, so a refusal that is not the newest one means that two questions changed
    places. What is returned after the derivation carries the precedence under its own key; what is
    raised, and what is refused before it, carries nothing."""
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)
    unbound_ref, *unbound, _trial = _blocked_checkpoint(
        root, tmp_path, subject_artifact_digest=DIGEST_C
    )
    silent_ref, *silent, _trial = _blocked_checkpoint(root, tmp_path, subject_artifact_digest=None)
    # A checkpoint nothing can be derived over: one intake it cites is tracked and gone.
    torn_ref, torn, *_rest = _blocked_checkpoint(root, tmp_path)
    tracked = _workbench_fixtures.read_session_manifest(root)["objects"]
    (root / tracked[assessment_session._evidence_object_name(torn)]).unlink()
    # No argument reaches the final schema check, so the id the service mints is made a wrong one.
    monkeypatch.setattr(assessment_session, "RESOLUTION_ID_PREFIX", "odd-")

    def of(ref, pair):
        return {"checkpoint_ref": ref, "conflict_first": pair[0], "conflict_second": pair[1]}

    mismatch = basis == admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH
    unsupported = "resolution-basis-unsupported"
    steps = [
        ({}, "resolution-invalid", "schema-valid", True),
        ({"actor": ""}, "operation-invalid", "actor", False),
        ({"resolved_by": "nobody"}, "participant-unknown", "'nobody'", False),
        ({"rationale": " "}, "resolution-invalid", "no rationale", True),
        (
            {"governing": second},
            unsupported,
            "does not bind" if mismatch else "names no governing item",
            True,
        ),
    ]
    if mismatch:
        steps += [
            (of(unbound_ref, unbound), unsupported, "neither", True),
            (of(silent_ref, silent), unsupported, "carries no `subject_artifact_digest`", True),
        ]
    steps += [
        ({"conflict_second": "evi-" + "0" * 32}, "conflict-not-unresolved", "evi-000", True),
        ({"checkpoint_ref": torn_ref}, "object-unreadable", torn, False),
        ({"basis": "superseded"}, "resolution-invalid", "'superseded'", False),
        ({"checkpoint_ref": "chk-" + "0" * 32}, "checkpoint-unknown", "chk-000", False),
    ]
    arguments = {"basis": basis, **of(checkpoint_ref, (first, second))}
    standing = {checkpoint_ref: [first, second], unbound_ref: unbound, silent_ref: silent}
    before, audited = _snapshot(root), _audit(root)

    for broken, code, named, carries_the_precedence in steps:
        arguments.update(broken)
        result = _resolve(root, **arguments)

        assert [issue.code for issue in result.issues] == [code], (broken, result.to_json())
        assert named in result.issues[0].message, broken
        if carries_the_precedence:
            assert set(result.data) == {"precedence"}, broken
            assert set(result.data["precedence"]) == {
                "governing",
                "corroborating",
                "excluded",
                "unresolved",
            }
            assert result.data["precedence"]["unresolved"] == [
                list(standing[arguments["checkpoint_ref"]])
            ]
        else:
            assert not result.data, broken

    assert _snapshot(root) == before
    assert _audit(root) == audited


def test_the_both_bind_guard_reaches_the_caller_as_a_refusal_without_a_precedence(
    tmp_path, monkeypatch
):
    # Raised, not returned, so it carries no data. The rules cannot produce the state, so the
    # question the guard asks is given the answer it exists for.
    root, resolve = _writing_verb(tmp_path)
    before = _snapshot(root)
    real = resolution_service._subject_mismatch_governing

    def both_bind(pair, _intakes, subject):
        return real(pair, {ref: {"binding": {"artifact_digest": subject}} for ref in pair}, subject)

    monkeypatch.setattr(resolution_service, "_subject_mismatch_governing", both_bind)

    result = resolve()

    assert [issue.code for issue in result.issues] == ["resolution-basis-unsupported"]
    assert "_conflicting_pairs" in result.issues[0].message
    assert not result.data
    assert _snapshot(root) == before


def test_the_resolver_is_held_to_no_role(tmp_path):
    # Judging evidence is the assessor's act by definition; the role rule ("People and roles" in
    # `docs/assessor-workbench-cli.md`) requires a role of nobody who judges, and the register is
    # frozen, so a rule guessed here could never be relaxed.
    root = _open_session(tmp_path)
    checkpoint_ref, first, second, _trial = _blocked_checkpoint(root, tmp_path)

    result = _resolve(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        resolved_by=REVIEWER["id"],
    )

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["resolved_by"] == REVIEWER["id"]


def test_the_docstring_states_why_the_resolver_is_held_to_no_role():
    """The policy is stated where a reader would look for it, in the words that state it.

    Pinned on the sentence rather than on the presence of the word "no" -- which every English
    docstring contains -- because the point is that the *reason* is written down: nothing names a
    role for judging evidence, and the register is frozen, so a rule guessed here could never be
    relaxed."""
    # Compared word by word: from Python 3.13 on `__doc__` comes without the source's indentation.
    docstring = " ".join(resolution_service.record_resolution.__doc__.split())
    assert "held to **no** particular role" in docstring
    assert "frozen" in docstring
    # And the service really does resolve `resolved_by` without one: the reviewer above holds no
    # `operator` role and records resolutions, which is the behavioural half of the same statement.
    assert "operator" not in REVIEWER["roles"]


def test_a_missing_session_is_refused(tmp_path):
    result = _resolve(
        tmp_path / "nowhere",
        checkpoint_ref="chk-" + "0" * 32,
        conflict_first="evi-" + "1" * 32,
        conflict_second="evi-" + "2" * 32,
    )

    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_a_session_that_is_not_open_is_refused(tmp_path):
    workspace = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(workspace)
    root = tmp_path / "unopened"
    assert session_service.init_session(root, from_frozen=workspace, actor=ACTOR).ok

    result = _resolve(
        root,
        checkpoint_ref="chk-" + "0" * 32,
        conflict_first="evi-" + "1" * 32,
        conflict_second="evi-" + "2" * 32,
    )

    assert [issue.code for issue in result.issues] == ["session-not-open"]


def test_a_resolution_recorded_in_another_session_is_not_readable_here(tmp_path):
    # The reader's own guard, exercised through a record this verb actually minted rather than a
    # hand-written one: content addressing proves the bytes match the name they are filed under,
    # never that the record belongs to the session tracking it.
    root = _open_session(tmp_path)
    other = _open_session(tmp_path, session_name="other", workspace_name="other-workspace")
    other_ref, other_first, other_second, _trial = _blocked_checkpoint(other, tmp_path / "other")
    foreign = _resolve(
        other,
        checkpoint_ref=other_ref,
        conflict_first=other_first,
        conflict_second=other_second,
    )
    assert foreign.ok, foreign.to_json()
    _track(
        root,
        assessment_session.RESOLUTIONS_CATEGORY,
        foreign.data["object"],
        _document(other, foreign.data["object"]),
    )

    with pytest.raises(WorkbenchError) as excinfo:
        checkpoint_records.load_resolution(_layout(root), foreign.data["resolution_id"])

    assert excinfo.value.code == "resolution-session-mismatch"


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
