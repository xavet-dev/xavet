"""The workspaces, whole and interrupted, and the readers that `test_workspace*.py` share.

`_initialized` also serves the tests of the plan, intake and scope services, whose `ACTOR` is the
same.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import audit, commit
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    _load_layout,
    init_workspace,
)

ACTOR = "assessor-1"
REPAIR_ACTOR = "assessor-2"


def _codes(result: Result) -> list[str]:
    return [issue.code for issue in result.issues]


def _manifest_bytes(root: Path) -> bytes:
    path = root / WORKSPACE_MANIFEST_NAME
    return path.read_bytes() if path.exists() else b""


def _write_manifest(root: Path, manifest) -> None:
    """Write a manifest *without* the commit protocol -- the out-of-band edit these tests need."""
    root.mkdir(parents=True, exist_ok=True)
    (root / WORKSPACE_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )


def _initialized(tmp_path: Path, name: str = "ws") -> Path:
    root = tmp_path / name
    result = init_workspace(root, actor=ACTOR)
    assert result.ok, result.to_json()
    return root


#: The hand-published bundle these tests recover from lives in the shared scaffolding, because the
#: refusals every mutating service owes this state are asserted in `test_intake_service.py` too.
_publish_frozen_bundle = _workbench_fixtures.publish_frozen_bundle

#: Captured at import, before any test can patch it: restoring the real appender is how a test
#: returns to a working workspace after injecting a crash.
_real_append = audit.append_audit_event


def _unaudited(tmp_path: Path, monkeypatch, name: str = "ws") -> tuple[Path, dict]:
    """A workspace whose `last_operation` a crash left unaudited, plus that operation.

    Produced by really crashing a real commit -- the same
    `_workbench_fixtures.inject_crash_after_manifest_replace` Task 5 uses -- rather than by editing
    a manifest, so what is repaired is exactly what an interruption leaves behind.
    """
    root = _initialized(tmp_path, name=name)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        commit.commit_workspace_change(
            root,
            layout=_load_layout(root),
            operation_type="profile-imported",
            actor=ACTOR,
            detail={"profile_id": "sut-profile-under-test"},
        )
    monkeypatch.setattr(audit, "append_audit_event", _real_append)

    operation = _workbench_fixtures.read_manifest(root)["last_operation"]
    assert operation["operation_type"] == "profile-imported"
    return root, operation
