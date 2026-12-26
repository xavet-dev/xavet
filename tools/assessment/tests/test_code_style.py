"""The style guard: the suite fails when the code breaks the rules in `pyproject.toml`.

A missing or wrong tool fails the test and never skips it. Another version of ruff or mypy can
report different findings on the same code, so the installed versions must be the pinned ones.
"""

from __future__ import annotations

import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
LOCK_FILE = REPO_ROOT / "requirements-dev.lock"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _locked_version(package: str) -> str:
    prefix = f"{package}=="
    lines = LOCK_FILE.read_text(encoding="utf-8").splitlines()
    versions = [line[len(prefix) :].strip() for line in lines if line.startswith(prefix)]
    assert len(versions) == 1, f"{LOCK_FILE.name} must pin {package} exactly once: {versions}"
    return versions[0]


def _installed_version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "not installed"


@pytest.mark.parametrize("package", ["ruff", "mypy"])
def test_the_installed_tool_is_the_pinned_version(package):
    installed, locked = _installed_version(package), _locked_version(package)

    assert installed == locked, (
        f"{package}: installed version is {installed}, {LOCK_FILE.name} pins {locked}. Install it "
        f"with: python -m pip install --requirement {LOCK_FILE.name}"
    )


def _run(*command) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(part) for part in command],
        cwd=REPO_ROOT,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def _run_ruff(*arguments) -> subprocess.CompletedProcess:
    return _run(sys.executable, "-m", "ruff", *arguments)


def test_ruff_sees_exactly_the_tracked_python_files():
    """With a wrong `include` pattern ruff would pass because it checks nothing."""
    ruff = _run_ruff("check", "--show-files", ".")
    git = _run("git", "ls-files", "-z", "*.py")
    assert ruff.returncode == 0, ruff.stdout + ruff.stderr
    assert git.returncode == 0, git.stderr

    seen = {Path(line).relative_to(REPO_ROOT).as_posix() for line in ruff.stdout.splitlines()}
    tracked = {name for name in git.stdout.split("\0") if name}

    assert tracked, "git lists no Python files"
    assert seen == tracked, (
        f"only ruff sees: {sorted(seen - tracked)}; only git tracks: {sorted(tracked - seen)}"
    )


def test_the_code_is_formatted():
    result = _run_ruff("format", "--check", ".")

    assert result.returncode == 0, (
        f"{result.stdout}{result.stderr}\nRepair it with: python -m ruff format ."
    )


def test_a_badly_formatted_file_is_rejected(tmp_path):
    # The file itself, not its directory: `include` covers only `tools/`, so ruff would find
    # nothing in the directory and pass.
    planted = tmp_path / "planted.py"
    planted.write_text("value = {'a':1}\n", encoding="utf-8")

    result = _run_ruff("format", "--check", "--config", "pyproject.toml", planted)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 file would be reformatted" in result.stdout


def test_the_code_passes_the_lint_rules():
    result = _run_ruff("check", ".")

    assert result.returncode == 0, result.stdout + result.stderr


def test_an_unused_import_is_rejected(tmp_path):
    planted = tmp_path / "planted.py"
    planted.write_text("import os\n", encoding="utf-8")

    result = _run_ruff("check", "--config", "pyproject.toml", planted)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "F401" in result.stdout


def _run_mypy(cache_dir, *arguments) -> subprocess.CompletedProcess:
    # A cache of its own: the answer must not depend on an earlier run, and the run must leave
    # nothing in the repository.
    return _run(sys.executable, "-m", "mypy", "--cache-dir", cache_dir, *arguments)


def test_the_production_code_passes_the_type_check(tmp_path):
    result = _run_mypy(tmp_path / "cache")

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_wrong_return_type_is_rejected(tmp_path):
    planted = tmp_path / "planted.py"
    planted.write_text('def answer() -> int:\n    return "text"\n', encoding="utf-8")

    result = _run_mypy(tmp_path / "cache", "--config-file", "pyproject.toml", planted)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "[return-value]" in result.stdout


def test_the_documents_do_not_say_that_the_workflow_runs():
    """The file runs nothing by itself: a host without GitHub Actions only stores it."""
    documents = [
        (REPO_ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "CONTRIBUTING.md")
    ]
    paragraphs = [text for document in documents for text in document.split("\n\n")]
    (paragraph,) = [text for text in paragraphs if CI_WORKFLOW_PATH.name in text]

    assert "GitHub Actions" in paragraph
    assert not re.search(r"\b(runs?|every push)\b", paragraph)


def test_ci_checks_the_style_before_the_full_suite():
    """A step of its own in the `test` job, so a style failure shows before the long run."""
    workflow = yaml.safe_load(CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    commands = [step.get("run") or "" for step in workflow["jobs"]["test"]["steps"]]
    style_command = f"pytest {Path(__file__).relative_to(REPO_ROOT).as_posix()}"
    suite_command = "pytest tools/harness/tests tools/assessment/tests"
    style = [index for index, command in enumerate(commands) if style_command in command]
    suite = [index for index, command in enumerate(commands) if suite_command in command]

    assert len(style) == 1, f"the test job must run `{style_command}` in one step: {commands}"
    assert len(suite) == 1, f"the test job must run `{suite_command}` in one step: {commands}"
    assert style[0] < suite[0], f"the style check must come before the full suite: {commands}"
