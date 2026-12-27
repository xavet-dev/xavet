"""What the commands of the harness answer on a reference without the derived subset, and on a path
that is no reference at all.

Each runs as a real process, for the first on a copy of the reference from which the file is removed:
one message, exit code 1, no traceback, and nothing is changed. For the missing file the message has
the official address and the build command.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest
import yaml

from tools.harness import source_files, vectors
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


each_command = pytest.mark.parametrize(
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


def _path_that_is_no_reference(folder, kind):
    """A folder with something else in it, a file, or a path where nothing is."""
    path = folder / kind
    if kind == "folder":
        (path / "arch").mkdir(parents=True)
        (path / "arch" / "notes.txt").write_text("not a reference\n", encoding="utf-8")
    elif kind == "file":
        path.write_text("not a reference\n", encoding="utf-8")
    return path


@each_command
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


@each_command
@pytest.mark.parametrize("kind", ["folder", "file", "nothing"])
def test_a_command_refuses_a_path_that_is_no_reference(tmp_path, arguments, kind):
    path = _path_that_is_no_reference(tmp_path, kind)
    before = _content(tmp_path)

    result = _run(*arguments, path)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == (
        f"{path} is not a reference: neither PROVENANCE.md nor {SUBSET} was found in it\n"
    )
    assert _content(tmp_path) == before


@pytest.mark.parametrize("kind", ["folder", "nothing"])
def test_the_vectors_refuse_a_path_without_a_candidate(tmp_path, kind):
    path = _path_that_is_no_reference(tmp_path, kind)

    result = _run("tools.harness.vectors", path)

    missing = path / "epb.c" if kind == "folder" else path
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"candidate .c file not found: {missing}\n"


def test_the_vectors_refuse_a_folder_instead_of_the_file_of_vectors(tmp_path):
    result = _run("tools.harness.vectors", vectors.DEFAULT_SRC_DIR, tmp_path)

    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"test vectors file not found: {tmp_path}\n"


def test_a_bug_in_the_vectors_is_not_taken_for_a_refusal(monkeypatch):
    def broken(*_arguments, **_options):
        raise RuntimeError("a bug")

    monkeypatch.setattr(vectors, "run_vectors", broken)

    with pytest.raises(RuntimeError, match="a bug"):
        vectors._cli([])


def test_a_present_file_is_left_to_the_command(reference):
    (reference / SUBSET).write_bytes(b"whatever is there")
    source_files.require_derived_subset(reference)

    (reference / "PROVENANCE.md").unlink()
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
