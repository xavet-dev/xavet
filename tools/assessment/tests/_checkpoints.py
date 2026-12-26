"""The session, evidence, checkpoint and resolution helpers of `test_checkpoint_service*.py`."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import ACTOR, _track
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_service,
    evidence_service,
    gate_service,
    resolution_service,
    session_manifest,
    storage,
    trial_service,
)

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
TEST_CASE = "tc-1"

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _audit(root: Path) -> list[dict]:
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]


def _snapshot(root: Path) -> tuple:
    """What a refused recording must not have moved: both categories this verb writes into."""
    return (
        _workbench_fixtures.session_snapshot(
            root, category=assessment_session.CHECKPOINTS_CATEGORY
        ),
        _workbench_fixtures.session_snapshot(root, category=assessment_session.TRIALS_CATEGORY),
    )


def _start_trial(root: Path, *, test_case_ref: str = TEST_CASE) -> str:
    result = trial_service.start_trial(
        root, test_case_ref=test_case_ref, performed_by=OPERATOR, actor=ACTOR
    )
    assert result.ok, result.to_json()
    return result.data["trial_id"]


def _evidence(
    root: Path,
    tmp_path: Path,
    *,
    name: str = "note",
    kind: str = "note",
    source: str = "operator",
    trial_ref=None,
    artifact_digest=None,
    checkpoint_ref=None,
    supersedes=None,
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
        checkpoint_ref=checkpoint_ref,
        supersedes=supersedes,
    )
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _record(root: Path, *, trial_ref: str, **overrides):
    kwargs = {
        "trial_ref": trial_ref,
        "control_point_index": 0,
        "status": "Fail",
        "claim_type": admissibility.CLAIM_STATE,
        "performed_by": OPERATOR,
        "recorded_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return checkpoint_service.record_checkpoint(root, **kwargs)


def _write_resolution(
    root: Path,
    *,
    checkpoint_ref: str,
    claim_type: str,
    first: str,
    second: str,
    basis: str,
    governing=None,
    rationale: str = "the two reports describe two different exports of the model",
) -> str:
    resolution_id = assessment_session.RESOLUTION_ID_PREFIX + uuid.uuid4().hex
    document = {
        "resolution_id": resolution_id,
        "session_id": _layout(root).session_id,
        "checkpoint_ref": checkpoint_ref,
        "claim_type": claim_type,
        "conflict": {"first": first, "second": second},
        "basis": basis,
        "rationale": rationale,
        "resolved_by": OPERATOR,
        "resolved_at": "2026-09-04T09:30:00Z",
    }
    if governing is not None:
        document["governing"] = governing
    _track(
        root,
        assessment_session.RESOLUTIONS_CATEGORY,
        assessment_session._resolution_object_name(resolution_id),
        document,
    )
    # In the log too: a record no operation states is refused before anything reads it.
    operation = _workbench_fixtures.make_operation(
        actor=ACTOR,
        operation_type=assessment_session.RESOLUTION_RECORDED_OPERATION_TYPE,
        detail={
            "resolution_id": resolution_id,
            "content_hash": storage.content_digest(document),
        },
    )
    _workbench_fixtures.append_audit_line(root, _workbench_fixtures.audit_event_for(operation))
    return resolution_id


def _conflicting_pair(root: Path, tmp_path: Path) -> tuple[str, str]:
    """Two equally authoritative `independent-tool` items binding **different** artifact digests --
    the one input `precedence` reports as `unresolved`."""
    return (
        _evidence(
            root,
            tmp_path,
            name="tool-a",
            kind="report",
            source="independent-tool",
            artifact_digest=DIGEST_A,
        ),
        _evidence(
            root,
            tmp_path,
            name="tool-b",
            kind="report",
            source="independent-tool",
            artifact_digest=DIGEST_B,
        ),
    )


def _resolution_for(root: Path, *, checkpoint_ref: str, first: str, second: str, **overrides):
    kwargs = {
        "checkpoint_ref": checkpoint_ref,
        "conflict_first": first,
        "conflict_second": second,
        "basis": admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        "rationale": "the two reports describe two different exports of the same model",
        "resolved_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    result = resolution_service.record_resolution(root, **kwargs)
    assert result.ok, result.to_json()
    return result.data["resolution_id"]


def _gate_for(root: Path, tmp_path: Path, *, checkpoint_refs=(), gate_id: str = "G1"):
    result = gate_service.record_gate(
        root,
        gate_id=gate_id,
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1", "layer": "architecture", "operation": "export"}],
        reason="every mandatory operation has an operator-invocable path",
        evidence_refs=(_evidence(root, tmp_path, name=f"gate-{gate_id}"),),
        checkpoint_refs=checkpoint_refs,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return result.data["gate_record_id"]
