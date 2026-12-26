"""Running one `xavet` command line in-process, and the doubles and workspaces around it, shared by
the command-group tests: `test_cli_intake.py`, `test_cli_plan.py`, `test_cli_scope.py` and
`test_cli_workspace.py`, which has a `_run` and a `_json_run` of its own.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools.assessment.workbench import workspace
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result

ACTOR = "assessor@example.test"


def _stdout(capsys) -> str:
    return capsys.readouterr().out


def _run(argv, capsys) -> tuple[int, str]:
    """Run one `xavet` command line and return `(exit_code, stdout)`."""
    code = cli_main.main(list(argv))
    return code, _stdout(capsys)


def _json_run(argv, capsys) -> tuple[int, dict]:
    """Run one command line with `--format json` and return `(exit_code, parsed payload)`."""
    code, out = _run(list(argv) + ["--format", "json"], capsys)
    return code, json.loads(out)


def _usage_run(argv, capsys) -> int:
    """Run a command line expected to be rejected by `argparse`, draining its usage output."""
    code = cli_main.main(list(argv))
    capsys.readouterr()
    return code


def _initialized(tmp_path: Path, name: str = "ws") -> Path:
    """A real, healthy workspace, created through the service rather than the CLI."""
    root = tmp_path / name
    result = workspace.init_workspace(root, actor=ACTOR)
    assert result.ok, result.to_json()
    return root


class _ServiceSpy:
    """Records every call and returns a canned `Result` in place of the real service function."""

    def __init__(self, result: Result):
        self.result = result
        self.calls: list[tuple[tuple, dict]] = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result
