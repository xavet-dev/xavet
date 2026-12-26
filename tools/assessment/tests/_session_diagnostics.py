"""The sessions and the readers that the `test_session_diagnostics*.py` files share."""

from __future__ import annotations

from pathlib import Path

from tools.assessment.tests._session_records import ACTOR, _session
from tools.assessment.workbench import (
    declaration_service,
    participant_service,
    session_service,
)


def _participant(identifier: str = "op-1") -> dict:
    return {
        "id": identifier,
        "name": "Alex Operator",
        "organization": "Independent Assessors Ltd",
        "roles": ["operator"],
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": True,
            "relationship_to_sut": "none",
        },
    }


def _file(tmp_path: Path, name: str = "baseline.json") -> Path:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    path = incoming / name
    path.write_bytes(b'{"toolchain": "1.4.2"}')
    return path


def _declaring(tmp_path: Path) -> Path:
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path), actor=ACTOR
    )
    return root


def _open(tmp_path: Path) -> Path:
    root = _declaring(tmp_path)
    result = session_service.open_session(root, actor=ACTOR, confirmed=True)
    assert result.ok, result.to_json()
    return root


def _snapshot(root: Path) -> dict:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _codes_at(result, location: str) -> list[str]:
    """Every issue code reported at exactly `location`, in report order."""
    return [issue.code for issue in result.issues if issue.location == location]
