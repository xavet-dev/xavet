"""The session, the artifact and the intake with defaults that `test_evidence_intake*.py` share."""

from __future__ import annotations

from pathlib import Path

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    evidence_service,
    session_manifest,
    trial_service,
)

ACTOR = "assessor-1"

#: The one instruction ref every session here is opened with, and therefore the one test case the
#: fixture's generated plan carries.
INSTRUCTIONS_REF = "docs/dev/create-arxml.md"
TEST_CASE = "tc-1"

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]

ARTIFACT = b"<AUTOSAR><AR-PACKAGES/></AUTOSAR>\n"


def _open_session(tmp_path: Path, *, participants=None) -> Path:
    return _workbench_fixtures.make_open_session(
        tmp_path,
        actor=ACTOR,
        instruction_refs=(INSTRUCTIONS_REF,),
        participants=participants,
    )


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _manifest(root: Path) -> dict:
    return _workbench_fixtures.read_session_manifest(root)


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _snapshot(root: Path) -> tuple:
    return _workbench_fixtures.session_snapshot(root, category=assessment_session.EVIDENCE_CATEGORY)


def _wrote_nothing(root: Path, before: tuple) -> None:
    """The whole of "this refusal wrote nothing" -- see `_workbench_fixtures.session_snapshot`."""
    assert _snapshot(root) == before


def _write_manifest(root: Path, manifest: dict) -> None:
    _workbench_fixtures.write_session_manifest(root, manifest)


def _artifact(tmp_path: Path, name: str = "out.arxml", payload: bytes = ARTIFACT) -> Path:
    supplied = tmp_path / "collected"
    supplied.mkdir(parents=True, exist_ok=True)
    path = supplied / name
    path.write_bytes(payload)
    return path


def _add(root: Path, file: Path, **overrides):
    kwargs = {
        "kind": "exported-artifact",
        "file": file,
        "source": "independent-tool",
        "collected_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return evidence_service.add_evidence(root, **kwargs)


def _every_key(value) -> list[str]:
    """Every mapping key at every depth of `value`.

    A top-level scan is not the question being asked: a verdict written into `binding` or
    `reference` would be as much a second truth as one written beside them, and only a recursive
    walk sees it. The same shape `test_m3a2a_acceptance.py` uses for the same claim.
    """
    keys: list[str] = []
    if isinstance(value, dict):
        for key, nested in value.items():
            keys.append(key)
            keys.extend(_every_key(nested))
    elif isinstance(value, list):
        for nested in value:
            keys.extend(_every_key(nested))
    return keys


def _started(root: Path) -> str:
    result = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert result.ok, result.to_json()
    return result.data["trial_id"]
