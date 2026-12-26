"""The session, the trial verbs with defaults and the checks `test_trial_service*.py` share."""

from __future__ import annotations

from pathlib import Path

import yaml

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    session_manifest,
    trial_service,
)

ACTOR = "assessor-1"

#: The one instruction ref every session here is opened with, and therefore the one test case the
#: fixture's generated plan carries: `make_open_session` names them `tc-1`, `tc-2`, ... in order.
INSTRUCTIONS_REF = "docs/dev/create-arxml.md"
TEST_CASE = "tc-1"

OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]


def _open_session(tmp_path: Path, *, participants=None) -> Path:
    return _workbench_fixtures.make_open_session(
        tmp_path,
        actor=ACTOR,
        instruction_refs=(INSTRUCTIONS_REF,),
        participants=participants,
    )


def _start(root: Path, **overrides):
    kwargs = {
        "test_case_ref": TEST_CASE,
        "performed_by": _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"],
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return trial_service.start_trial(root, **kwargs)


def _layout(root: Path) -> session_manifest.SessionLayout:
    return _workbench_fixtures.session_layout(root)


def _manifest(root: Path) -> dict:
    return _workbench_fixtures.read_session_manifest(root)


def _document(root: Path, object_name: str) -> dict:
    return _workbench_fixtures.read_session_object(root, object_name)


def _snapshot(root: Path) -> tuple:
    return _workbench_fixtures.session_snapshot(root, category=assessment_session.TRIALS_CATEGORY)


def _wrote_nothing(root: Path, before: tuple) -> None:
    """The whole of "this refusal wrote nothing" -- see `_workbench_fixtures.session_snapshot`."""
    assert _snapshot(root) == before


def _drop_declaration(root: Path, predicate) -> None:
    """Untrack every declaration object `predicate` accepts, leaving the file orphaned on disk.

    A hand-mutated manifest, and deliberately so: `session open --confirm` already refuses a session
    that declares no baseline or no instruction set for a ref its plan names, so on an *open*
    session neither branch of `_frozen_initial_state` is reachable by any supported command
    sequence. This is the only honest way to reach a fail-closed boundary, and it is labelled as
    such rather than dressed up as a workflow.
    """
    manifest = _manifest(root)
    manifest["objects"] = {
        name: value for name, value in manifest["objects"].items() if not predicate(name)
    }
    (root / assessment_session.SESSION_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )


def _action(root: Path, trial_id: str, **overrides):
    kwargs = {
        "trial_id": trial_id,
        "action": "open the project in the IDE",
        "response": "project loaded, 0 warnings",
        "performed_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    return trial_service.record_action(root, **kwargs)


def _close(root: Path, trial_id: str, **overrides):
    kwargs = {
        "trial_id": trial_id,
        "final_state": "project closed, workspace clean",
        "performed_by": OPERATOR,
        "actor": ACTOR,
        "confirmed": True,
    }
    kwargs.update(overrides)
    return trial_service.close_trial(root, **kwargs)


def _started(root: Path) -> str:
    result = _start(root)
    assert result.ok, result.to_json()
    return result.data["trial_id"]


def _write_manifest(root: Path, manifest: dict) -> None:
    (root / assessment_session.SESSION_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )


def _repoint(root: Path, object_name: str, path: Path) -> None:
    """Track `object_name` at `path`, by hand.

    Hand-editing the manifest is the point of every caller: each reaches a state no supported
    command sequence produces -- a record filed in another trial's slot, a status outside
    `TRIAL_STATUS_VALUES`, another session's trial -- precisely to prove the *read* refuses it. A
    document that reached disk by any route other than this workbench must not be readable, which is
    why these checks are on the read at all.
    """
    manifest = _manifest(root)
    manifest["objects"][object_name] = str(Path(path).relative_to(root))
    _write_manifest(root, manifest)
