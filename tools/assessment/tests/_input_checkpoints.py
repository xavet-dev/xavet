"""The session, evidence and input checkpoint helpers of `test_input_checkpoint_service*.py`."""

from __future__ import annotations

import json
from pathlib import Path

from tools.assessment import input_checkpoint
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import ACTOR
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_records,
    evidence_service,
    input_checkpoint_service,
    session_manifest,
)

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]

#: The claim pair the fixture bundle declares **twice**, with two different reasons -- the whole of
#: why `tolerance_reasons` is an array rather than one string.
SHARED_GAP_CLAIM = {"layer": "architecture", "operation": "export"}


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _bound_manifest(root: Path) -> dict:
    return bound_plan.read_bound_artifact(
        _layout(root), input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
    )


def _canonical_ids(root: Path) -> list[str]:
    return [fact["canonical_id"] for fact in _bound_manifest(root)["selected_facts"]]


def _start(root: Path, **overrides):
    kwargs = {"performed_by": OPERATOR, "actor": ACTOR}
    kwargs.update(overrides)
    return input_checkpoint_service.start_input_checkpoint(root, **kwargs)


def _evidence(root: Path, tmp_path: Path, name: str = "inspection.txt") -> str:
    """One committed evidence intake of `root`, and its minted `intake_id`.

    A real intake through the real verb rather than a hand-made `evi-` id: the fact's
    `evidence_refs` are existence-checked against what the session actually tracks.
    """
    supplied = tmp_path / "collected"
    supplied.mkdir(parents=True, exist_ok=True)
    path = supplied / name
    path.write_text(f"observed {name}\n", encoding="utf-8")
    result = evidence_service.add_evidence(
        root,
        kind="note",
        file=path,
        source="operator",
        collected_by=OPERATOR,
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _record(root: Path, canonical_id: str, **overrides):
    kwargs = {
        "canonical_id": canonical_id,
        "state": input_checkpoint.STATE_EXACT,
        "expected_sut_id": "/SUT/" + canonical_id,
        "inspection_method": "read back through the SUT's model browser",
        "recorded_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return input_checkpoint_service.record_input_fact(root, **kwargs)


def _current(root: Path) -> dict:
    return checkpoint_records.current_input_checkpoint(_layout(root))


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _snapshot(root: Path) -> tuple:
    return _workbench_fixtures.session_snapshot(
        root, category=assessment_session.CHECKPOINTS_CATEGORY
    )


def _wrote_nothing(root: Path, before: tuple) -> None:
    """The whole of "this refusal wrote nothing" -- see `_workbench_fixtures.session_snapshot`."""
    assert _snapshot(root) == before


def _audit(root: Path) -> list[dict]:
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]
