"""What the commands of the harness answer on a reference without the derived subset.

Each runs as a real process on a copy of the reference from which the file is removed: one message with
the official address and the build command, exit code 1, no traceback, and nothing is changed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest
import yaml

from tools.harness import source_files
from tools.harness.tests._upstream_doubles import REFERENCE_PATH, REPO_ROOT

SUBSET = "arch/Epb_ConfigI.arxml"


@pytest.fixture
def reference(tmp_path):
    copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, copy)
    (copy / SUBSET).unlink(missing_ok=True)
    return copy


def _run(*arguments):
    return subprocess.run(
        [sys.executable, "-m", *map(str, arguments)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _content(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    "arguments",
    [
        ("tools.harness.validate",),
        ("tools.harness.suite", "--reference-path"),
        ("tools.harness.resolver",),
        ("tools.harness.expected",),
        ("tools.harness.epb_manifest_builder",),
    ],
    ids=lambda arguments: arguments[0].rsplit(".", 1)[1],
)
def test_a_command_that_needs_the_file_stops_with_one_message(reference, arguments):
    before = _content(reference)

    result = _run(*arguments, reference)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == source_files.missing_message(reference / SUBSET) + "\n"
    assert _content(reference) == before


@pytest.mark.parametrize("options", [(), ("--verify-upstream", "absent.zip")])
def test_the_checks_of_the_file_itself_fail_with_the_same_message(reference, options):
    result = _run("tools.harness.source", reference, *options)

    assert result.returncode == 1
    assert result.stdout == f"[FAIL] {source_files.missing_message(reference / SUBSET)}\n"
    assert result.stderr == ""


def test_a_folder_that_is_no_reference_and_a_present_file_are_left_to_the_command(
    reference, tmp_path
):
    source_files.require_derived_subset(tmp_path)

    (reference / SUBSET).write_bytes(b"whatever is there")
    source_files.require_derived_subset(reference)


def test_the_readme_names_the_official_archive_and_the_command():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert source_files.UPSTREAM_URL in readme
    assert source_files.BUILD_COMMAND.replace("<archive>", "") in readme
    for file in source_files.SOURCE_FILES:
        assert f"`{file.path}`" in readme


def test_ci_checks_the_reference_only_where_the_subset_is_present_and_downloads_nothing():
    text = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    steps = [step for job in yaml.safe_load(text)["jobs"].values() for step in job["steps"]]
    (step,) = [step for step in steps if "tools.harness.validate" in step.get("run", "")]

    assert step["if"] == f"hashFiles('{source_files.DERIVED_SUBSET.path}') != ''"
    assert "autosar.org" not in text
