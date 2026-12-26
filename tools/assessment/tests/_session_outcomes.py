"""Trials of the real EPB plan with their control points answered, for every module that needs one.

Also the sessions and trials that the `test_session_close*.py` files share.

`ACTOR` is the one `test_session_close*.py` record under. `_report_session.py` has another, so the
two are separate modules.
"""

from __future__ import annotations

from pathlib import Path

from tools.assessment.tests import _epb_session, _workbench_fixtures
from tools.assessment.workbench import (
    checkpoint_service,
    checkpoint_view_service,
    evidence_service,
    storage,
    trial_service,
)

ACTOR = "assessor-1"
OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
REF = "docs/dev/create-arxml.md"


def _answered_trial(root: Path, case: dict) -> str:
    """One closed trial of `case` with every control point answered."""
    trial_id = _epb_session.start_trial(root, case["id"])
    _epb_session.close_trial(root, trial_id)
    for index in range(len(case["control_points"])):
        recorded = _outcome(root, trial_id, control_point_index=index)
        assert recorded.ok, recorded.to_json()
    return trial_id


def _outcome(root: Path, trial_id: str, **overrides):
    return checkpoint_service.record_checkpoint(
        root,
        **{
            "trial_ref": trial_id,
            "control_point_index": 0,
            "status": "Fail",
            "claim_type": "artifact-correctness",
            "performed_by": OPERATOR,
            "recorded_by": OPERATOR,
            "actor": ACTOR,
            **overrides,
        },
    )


def _passed(root: Path, tmp_path: Path, trial_id: str, document: bytes) -> str:
    """Control point 0 re-recorded `Pass` on an independent report about `document`."""
    report = tmp_path / "validator.txt"
    report.write_text("no violations\n", encoding="utf-8")
    intake = evidence_service.add_evidence(
        root,
        kind="report",
        file=report,
        source="independent-tool",
        collected_by=OPERATOR,
        actor=ACTOR,
        trial_ref=trial_id,
        artifact_digest=storage.bytes_digest(document),
    )
    assert intake.ok, intake.to_json()
    (earlier,) = [
        summary["checkpoint_record_id"]
        for summary in checkpoint_view_service.get_checkpoint_view(root, trial_ref=trial_id).data[
            "checkpoints"
        ]
        if summary["control_point_index"] == 0
    ]
    passed = _outcome(
        root,
        trial_id,
        status="Pass",
        evidence_refs=(intake.data["intake_id"],),
        supersedes=earlier,
    )
    assert passed.ok, passed.to_json()
    return passed.data["checkpoint_record_id"]


def _audit_lines(root: Path) -> list:
    return _workbench_fixtures.read_audit_log_lines(root)


def _last_operation(root: Path) -> dict:
    return _workbench_fixtures.read_session_manifest(root)["last_operation"]


def _assert_unchanged(root: Path, operation: dict, lines: list) -> None:
    """A refusal writes nothing: no commit, and no audit entry."""
    assert _last_operation(root) == operation
    assert _audit_lines(root) == lines


def _closable(tmp_path: Path, **kwargs) -> Path:
    """An open session whose input checkpoint is closed and which has attempted nothing.

    The simplest session that closes: with no trial, check 6 is vacuous, which is the whole point of
    "attempted" -- a session need not attempt every test case in the plan.
    """
    return _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, **kwargs
    )


def _attempted(root: Path, *, test_case_ref: str = "tc-1") -> str:
    """One trial against `test_case_ref`, left `in-progress`."""
    trial = trial_service.start_trial(
        root, test_case_ref=test_case_ref, performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    return trial.data["trial_id"]


def _close_trial(root: Path, trial_id: str) -> None:
    result = trial_service.close_trial(
        root,
        trial_id=trial_id,
        final_state="the SUT was left as found",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert result.ok, result.to_json()
