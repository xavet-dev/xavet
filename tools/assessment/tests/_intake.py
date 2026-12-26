"""The profile, the workspaces and the readers that `test_intake_service*.py` share."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._workspaces import _initialized as _workspace
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.intake_service import (
    import_profile,
    import_reference_material,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

ACTOR = "assessor-1"
OTHER_ACTOR = "assessor-2"


@pytest.fixture(scope="module")
def profile() -> dict:
    """A real, committed SUT-profile fixture -- the whole contract, not a hand-trimmed stand-in."""
    return _epb_selection.load_profile("g0-chat-only")


def _codes(result: Result) -> list[str]:
    return [issue.code for issue in result.issues]


def _manifest(root: Path) -> dict:
    return _workbench_fixtures.read_manifest(root)


def _manifest_bytes(root: Path) -> bytes:
    return (root / WORKSPACE_MANIFEST_NAME).read_bytes()


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _ready_workspace(tmp_path: Path, profile: dict, name: str = "ws") -> Path:
    """A workspace with a profile already imported -- reference material's precondition."""
    root = _workspace(tmp_path, name)
    assert import_profile(root, profile, actor=ACTOR).ok
    return root


def _import_reference(root: Path, epb_manifest, epb_rpc, epb_manifest_bytes, **kwargs) -> Result:
    kwargs.setdefault("actor", ACTOR)
    return import_reference_material(
        root,
        fact_manifest=kwargs.pop("fact_manifest", epb_manifest),
        rpc=kwargs.pop("rpc", epb_rpc),
        source_manifest_bytes=kwargs.pop("source_manifest_bytes", epb_manifest_bytes),
        **kwargs,
    )
