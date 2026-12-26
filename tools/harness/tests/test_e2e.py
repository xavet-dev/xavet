"""End-to-end tests for the Task 15 single entrypoint
(`python -m tools.harness.validate <reference_path>`, backed by
`tools.harness.validate.run_full`/`FullValidationResult`).

Covers:

* the finalized entrypoint, run BOTH in-process (`run_full()` directly) and
  as a real subprocess (`python -m tools.harness.validate reference/epb`),
  against the real, committed `reference/epb` tree: all 9 normal
  self-validation checks pass AND every suite variant across all three
  manifests (normal/negative/mutation, Task 14's 6 declared variants) has
  its declared oracle met -- `.ok`/exit code is True/0. The subprocess case
  is the one that matters most: "exits non-zero on failure" is a
  process-level contract other tools (CI, an assessor) rely on, not just an
  in-process Python API.
* a deliberately broken copy -- a temporary copy of `reference/epb` with one
  seeded defect applied via `tools.harness.suite.apply_transformation`'s
  `text_replace` primitive (Task 14's own transformation mechanism, reused
  here rather than re-implemented from scratch) -- run through the CLI as a
  real subprocess: the process must exit NON-ZERO. The corruption is a
  custom one-off (a required `id:` key typo'd in `requirements.yaml`),
  deliberately NOT one of the six manifest-declared negative/mutation
  variants: `run_full()` re-derives ALL THREE suite manifests' variants
  using whatever path it is given as their `reference_path`, so seeding one
  of those variants' own declared find/replace text onto the argument tree
  would make the suite classification stage try (and fail, with an
  unrelated `SuiteError`) to re-locate text that its own prior application
  already removed. Picking an independent corruption in a file no manifest
  transformation touches avoids that collision and keeps the assertion
  focused on the actual contract under test: a real self-validation defect
  causes a non-zero exit.

The subprocess invocations set `cwd=REPO_ROOT` (never touching `PYTHONPATH`)
so that `-m tools.harness.validate` resolves the `tools` package from the
repository root, consistent with how a real CI/assessor invocation would run
it and with the plan's documented entrypoint command.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.harness import suite, validate
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: The 9 self-validation check categories + the 3 suite classes Task 15's
#: combined entrypoint must cover.
EXPECTED_CHECK_NAMES = {
    "schema",
    "source",
    "arxml",
    "behavior",
    "trace",
    "contracts",
    "vectors",
    "expected",
    "resolver",
}
EXPECTED_SUITE_CLASSES = ("normal", "negative", "mutation")


# --------------------------------------------------------------------------
# In-process: run_full() directly on the real, committed reference tree
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real_result() -> validate.FullValidationResult:
    """One `run_full()` of the committed tree for the tests below, which only read it."""
    built_file(DERIVED_SUBSET)
    return validate.run_full(str(REFERENCE_PATH))


def test_run_full_on_real_reference_is_ok(real_result):
    assert real_result.ok is True


def test_run_full_runs_all_nine_normal_checks_with_none_failing(real_result):
    check_names = {c.name for c in real_result.normal_result.checks}
    assert check_names == EXPECTED_CHECK_NAMES

    failing = [c for c in real_result.normal_result.checks if not c.passed]
    assert not failing, "\n".join(f"{c.name}: {c.details}" for c in failing)


def test_run_full_classifies_all_three_suite_classes_as_ok(real_result):
    classes_seen = {s.suite_class for s in real_result.suite_results}
    assert classes_seen == set(EXPECTED_SUITE_CLASSES)

    mismatched = [s for s in real_result.suite_results if not s.ok]
    assert not mismatched, "\n".join(s.format_report() for s in mismatched)


def test_run_full_format_report_mentions_overall_pass(real_result):
    report = real_result.format_report()
    assert "OVERALL: PASS" in report


# --------------------------------------------------------------------------
# Real subprocess: the actual `python -m tools.harness.validate` contract.
# "Exits non-zero on failure" is a process-level guarantee -- exercised here
# as a real subprocess, not just via the in-process API above.
# --------------------------------------------------------------------------


@needs_derived_subset
def test_cli_subprocess_on_real_reference_exits_zero():
    result = subprocess.run(
        [sys.executable, "-m", "tools.harness.validate", str(REFERENCE_PATH)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, (
        f"expected the real, committed reference/epb tree to validate cleanly "
        f"(exit 0); got exit={result.returncode}\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    assert "OVERALL: PASS" in result.stdout
    # Sanity: both halves of the combined report are present, not just one.
    assert "self-validation" in result.stdout
    assert "suite classification" in result.stdout


@needs_derived_subset
def test_cli_subprocess_on_real_reference_relative_path_exits_zero():
    # The plan's canonical entrypoint command uses the relative path
    # "reference/epb" (relative to the repo root) -- confirm that exact
    # invocation, not just an absolute path, works end to end.
    result = subprocess.run(
        [sys.executable, "-m", "tools.harness.validate", "reference/epb"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"canonical entrypoint command failed: exit={result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


# --------------------------------------------------------------------------
# Deliberately broken copy: a seeded, one-off defect applied via Task 14's
# own `apply_transformation`/`text_replace` mechanism -- the CLI must exit
# NON-ZERO. Deliberately NOT one of the six official suite-manifest
# variants; see the module docstring for why.
# --------------------------------------------------------------------------

#: A required requirement `id:` key, typo'd so requirements.schema.json's
#: required-property check rejects the entry -- this fails the "schema"
#: self-validation check directly. `canonical/requirements.yaml` is not the
#: `target_file` of any of the six declared suite-manifest variants, so
#: seeding this defect never collides with run_full()'s own re-materialization
#: of those variants over the (now-broken) argument tree.
_SEEDED_DEFECT_TRANSFORMATION = {
    "kind": "text_replace",
    "target_file": "canonical/requirements.yaml",
    "find": "- id: REQ-EPB-001",
    "replace": "- id_typo: REQ-EPB-001",
}


def _materialize_seeded_defect(tmp_path: Path) -> Path:
    """Copy the real, committed ``reference/epb`` tree into a fresh temp
    directory and apply ``_SEEDED_DEFECT_TRANSFORMATION`` on top of it, via
    the same `tools.harness.suite.apply_transformation` primitive Task 14's
    manifest-declared variants use. Never touches the committed tree itself
    -- only ever a `shutil.copytree` destination."""
    dest = tmp_path / "epb_broken"
    shutil.copytree(REFERENCE_PATH, dest)
    suite.apply_transformation(dest, _SEEDED_DEFECT_TRANSFORMATION)
    return dest


@needs_derived_subset
def test_cli_subprocess_on_seeded_defect_exits_nonzero(tmp_path):
    broken_path = _materialize_seeded_defect(tmp_path)

    result = subprocess.run(
        [sys.executable, "-m", "tools.harness.validate", str(broken_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0, (
        f"expected a non-zero exit for a reference tree with a seeded defect; "
        f"got exit={result.returncode}\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    assert "OVERALL: FAIL" in result.stdout
    assert "[FAIL]" in result.stdout


@needs_derived_subset
def test_cli_subprocess_on_seeded_defect_does_not_modify_committed_tree(tmp_path):
    # Belt-and-suspenders: confirm the seeded-defect materialization (and the
    # subprocess run against it) never touched the real, committed
    # reference/epb tree -- only ever a temp copy.
    before = validate.main(str(REFERENCE_PATH))
    _materialize_seeded_defect(tmp_path)
    after = validate.main(str(REFERENCE_PATH))
    assert before.ok is True
    assert after.ok is True


def test_run_full_in_process_also_flags_the_seeded_defect(tmp_path):
    # Same seeded defect, exercised via the in-process API (not just the
    # subprocess), to localize a failure to run_full()/FullValidationResult
    # itself rather than only the CLI's argv/exit-code plumbing.
    broken_path = _materialize_seeded_defect(tmp_path)
    result = validate.run_full(str(broken_path))
    assert result.ok is False

    schema_check = next(c for c in result.normal_result.checks if c.name == "schema")
    assert not schema_check.passed
