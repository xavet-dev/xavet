"""The CI currency guard: a changed reference forces re-validation.

Task 7 produced a verdict on this project's own two reference ARXML files and committed it as
`reference/epb/arch/arxml-schema-validation.record.yaml`. That verdict cannot be *reproduced* in
CI -- it needs the licensed AUTOSAR R22-11 schema, which is never committed, and the matrix job this
guard runs in does not install the optional `xsd` extra either (a second job does, over this
project's own fixture schemas; neither has a licensed one). What CI can do is refuse to let the
verdict go stale: the record
carries each document's SHA-256, so comparing that digest against the file's current bytes needs
**neither** the schema nor the validator. The same trade `PROVENANCE.md` already makes for the
upstream release package -- the licensed bytes stay out, the digest goes in.

Note what this guard is *not* about. Both reference documents were recorded `invalid` by task 7,
the accepted, deliberately un-remediated state at the time; the remediation later
re-validated both as `valid`, and this guard did not change for it. Its subject is **staleness**,
not validity: it fires when a reference's bytes no longer match the bytes the recorded verdict was
reached about, whatever that verdict said. A guard that treated `invalid` as its failure condition
would have been a second, contradictory opinion about a decision task 7 already recorded -- and it
would have had to be disabled to let the remediation land, which is exactly why it was not written
that way.

Four families of assertion:

* **The record still describes these bytes.** `_currency_violations` is the whole guard, expressed
  as a pure predicate over a record and a base directory so the real assertion and the non-vacuity
  test below can drive the *same* code.
* **The predicate actually rejects something.** A synthetic reference tree with one file modified
  and one removed goes through that same predicate, and each is reported. Without this, a guard
  whose comparison silently succeeded -- a digest read from the wrong key, an exception swallowed --
  would be indistinguishable from one that works.
* **The guard runs where the verdict cannot be produced.** `xmlschema` is forced absent and every
  `XAVET_ARXML_SCHEMA_*` variable is cleared, because the machine this is written on is precisely
  the machine where both *are* available; an absence that merely happened to hold here would assert
  nothing about CI.
* **CI carries the guard, and carries no schema.** The Python matrix job runs it on both
  interpreter versions, and no workflow file names an `.xsd` path or sets a schema environment
  variable -- the licensing rule has to survive a well-meaning "just point CI at the schema" edit,
  which is exactly the edit that would put a licensed path into a public repository.
* **CI runs the suite both with the validator and without it.** Two jobs, and the assertion is
  two-sided: without the extra every test that drives a real validator is skipped, so the
  `valid`/`invalid` capability would go unexercised on every push; with the extra everywhere,
  `blocked` / `validator-unavailable` would stop being reachable at all. Neither job may absorb the
  other.
"""

from __future__ import annotations

import ast
import importlib
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

from tools.assessment.arxml import loading, record
from tools.assessment.tests._arxml_doubles import BlockXmlschema as _BlockXmlschema
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, document_parameters, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]

#: The committed verdict, beside the reference it describes. The file name comes from `record.py`,
#: which is the one definition this guard and the reference-verdict suite both quote.
RECORD_PATH = REPO_ROOT / "reference" / "epb" / "arch" / record.RECORD_FILE_NAME

#: The documents that the record names.
REFERENCE_KEYS = (
    "reference/epb/arch/Epb_ConfigI.arxml",
    "reference/epb/arch/Epb_ConfigI_authored.arxml",
)

#: The workflow directory, scanned whole: a second workflow file is exactly where a schema path
#: would appear next, and a guard that read only `ci.yml` would not see it.
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
CI_WORKFLOW_PATH = WORKFLOW_DIR / "ci.yml"

#: How CI invokes the guard, and therefore what the workflow must be found to name.
GUARD_TEST_PATH = "tools/assessment/tests/test_reference_validation_currency.py"

#: The interpreter versions the Python job runs. Pinned so that "both matrix versions" keeps
#: meaning both: dropping one from the matrix must not quietly halve the guard's coverage.
EXPECTED_PYTHON_VERSIONS = {"3.11", "3.14"}

#: The environment variables that configure a schema. None may appear in CI configuration.
SCHEMA_ENVIRONMENT_PREFIX = "XAVET_ARXML_SCHEMA"


# --------------------------------------------------------------------------
# The guard itself, as a predicate two tests can share.
# --------------------------------------------------------------------------


def _currency_violations(reference_record: Mapping[str, Any], base_dir: Path) -> list[str]:
    """One message per document whose bytes no longer match the digest recorded for it.

    A pure function of a record and a directory: no schema, no validator, no network, and nothing
    read but the documents the record already names. The message names re-validation as the fix,
    because the person who meets this failure is someone who edited a reference file and has no
    reason to know a verdict was ever recorded about it.
    """
    violations = []
    for key, document in sorted(reference_record["documents"].items()):
        recorded = document["document_digest"]
        target = Path(base_dir) / key
        if recorded is None:
            # A record may carry no digest for a document whose bytes could not be read at all --
            # the one case a digest is absent rather than fabricated. Comparing a hash against
            # `None` would report "the record pins None", which reads as a corrupt record rather
            # than as the honest gap it is, so it gets its own message and its own instruction.
            violations.append(
                f"{key} was recorded without a digest, because its bytes could not be read when "
                f"the verdict was reached. Re-run `xavet arxml validate` against the operator's "
                "licensed schema and commit the new record; nothing can be checked about a "
                "document that was never hashed."
            )
            continue
        try:
            current = loading.document_digest(target)
        except loading.LoadError:
            violations.append(
                f"{key} is recorded in {RECORD_PATH.name} but is missing or unreadable. "
                "Re-run `xavet arxml validate` against the operator's licensed schema and commit "
                "the new record."
            )
            continue
        if current != recorded:
            violations.append(
                f"{key} has changed since it was validated: the record pins {recorded}, the file "
                f"now hashes to {current}. Re-run `xavet arxml validate` against the operator's "
                "licensed schema and commit the new record; the recorded verdict does not describe "
                "the current file."
            )
    return violations


@pytest.fixture(scope="module")
def reference_record():
    """The committed record, read through the project's own reader, which validates it on the way
    in -- a record this suite accepted but `read_record` rejected would be a green test for an
    unusable artefact."""
    return record.read_record(RECORD_PATH)


@pytest.mark.parametrize("key", document_parameters(REFERENCE_KEYS))
def test_the_recorded_verdict_still_describes_the_current_reference_bytes(reference_record, key):
    """The guard. Green means the committed verdict is about the files that are on disk now."""
    documents = {key: reference_record["documents"][key]}
    assert _currency_violations({**reference_record, "documents": documents}, REPO_ROOT) == []


def test_the_guard_covers_every_document_the_record_names(reference_record):
    """The guard above runs once for each of these keys, so a third document added to a future run
    fails here until it is listed."""
    assert set(reference_record["documents"]) == set(REFERENCE_KEYS)


# --------------------------------------------------------------------------
# The predicate rejects something.
# --------------------------------------------------------------------------


@pytest.fixture()
def synthetic_reference_tree(tmp_path, reference_record):
    """A copy of every document the record names, under the same repo-relative keys.

    Copied rather than fabricated: the point of the non-vacuity test is that the *same* predicate
    that passes on the real tree fails on a modified one, and a fabricated tree that never passed
    in the first place would prove nothing about the failure.
    """
    built_file(DERIVED_SUBSET)
    for key in reference_record["documents"]:
        target = tmp_path / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / key, target)
    return tmp_path


def test_the_synthetic_tree_passes_before_it_is_disturbed(
    reference_record, synthetic_reference_tree
):
    """The control. Without it, the rejections below could be an artefact of the copy."""
    assert _currency_violations(reference_record, synthetic_reference_tree) == []


def test_a_modified_reference_is_rejected(reference_record, synthetic_reference_tree):
    """One byte appended to one document, and the guard names that document and the fix."""
    modified = "reference/epb/arch/Epb_ConfigI_authored.arxml"
    target = synthetic_reference_tree / modified
    target.write_bytes(target.read_bytes() + b"\n<!-- a change nobody re-validated -->\n")

    violations = _currency_violations(reference_record, synthetic_reference_tree)

    assert len(violations) == 1, violations
    assert modified in violations[0]
    assert "xavet arxml validate" in violations[0]
    assert reference_record["documents"][modified]["document_digest"] in violations[0]


def test_a_removed_reference_is_rejected(reference_record, synthetic_reference_tree):
    """A file the record names and the tree no longer holds is a staleness too, not a crash.

    The guard runs in CI, where an exception escaping the comparison would be reported as a broken
    test rather than as the missing reference it actually is.
    """
    removed = "reference/epb/arch/Epb_ConfigI.arxml"
    (synthetic_reference_tree / removed).unlink()

    violations = _currency_violations(reference_record, synthetic_reference_tree)

    assert len(violations) == 1, violations
    assert removed in violations[0]
    assert "xavet arxml validate" in violations[0]


def test_a_document_recorded_without_a_digest_is_reported_as_exactly_that(
    reference_record, synthetic_reference_tree
):
    """A null digest is schema-valid and means "these bytes could never be read".

    Nothing can be compared against it, so the guard has to say so rather than announce that the
    record pins `None` and the file hashes to something -- which reads as a corrupt record and
    sends whoever meets it looking for the wrong problem.
    """
    key = "reference/epb/arch/Epb_ConfigI.arxml"
    unhashed = {
        **reference_record,
        "documents": {
            **reference_record["documents"],
            key: {**reference_record["documents"][key], "document_digest": None},
        },
    }

    violations = _currency_violations(unhashed, synthetic_reference_tree)

    assert len(violations) == 1, violations
    assert key in violations[0]
    assert "without a digest" in violations[0]
    assert "None" not in violations[0]
    assert "xavet arxml validate" in violations[0]


def test_every_disturbed_document_is_reported_not_only_the_first(
    reference_record, synthetic_reference_tree
):
    """Both, in one run: fixing one staleness per CI run would be its own small defeat."""
    for key in reference_record["documents"]:
        target = synthetic_reference_tree / key
        target.write_bytes(target.read_bytes() + b"\n")

    violations = _currency_violations(reference_record, synthetic_reference_tree)

    assert len(violations) == len(reference_record["documents"])


# --------------------------------------------------------------------------
# The guard runs where the verdict cannot be produced.
# --------------------------------------------------------------------------


@needs_derived_subset
def test_the_guard_needs_no_schema_and_no_validator(monkeypatch):
    """Forced absence, not observed absence.

    CI installs neither the licensed schema nor the `xsd` extra, and this is the one property that
    makes the guard runnable there at all. It is asserted with `xmlschema` made unimportable and
    every schema variable cleared, because on the operator's machine -- the machine task 7 was run
    on -- both are present and a passive check would assert nothing.
    """
    for name in list(sys.modules):
        if name == "tools.assessment.arxml" or name.startswith("tools.assessment.arxml."):
            monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delitem(sys.modules, "xmlschema", raising=False)
    monkeypatch.setattr(sys, "meta_path", [_BlockXmlschema(), *sys.meta_path])
    for variable in [name for name in os.environ if name.startswith(SCHEMA_ENVIRONMENT_PREFIX)]:
        monkeypatch.delenv(variable, raising=False)

    reader = importlib.import_module("tools.assessment.arxml.record")
    hasher = importlib.import_module("tools.assessment.arxml.loading")
    reread = reader.read_record(RECORD_PATH)

    assert "xmlschema" not in sys.modules
    for key, document in sorted(reread["documents"].items()):
        assert document["document_digest"] == hasher.document_digest(REPO_ROOT / key)


def test_this_module_imports_no_validator():
    """The behavioural test above proves the guard *runs* without a validator; this one proves it
    never asks for one, so the absence cannot start depending on import order."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    assert "xmlschema" not in roots
    assert "xsd" not in roots


# --------------------------------------------------------------------------
# CI carries the guard, and carries no schema.
# --------------------------------------------------------------------------


def _workflow_documents() -> dict[str, dict]:
    """Every workflow file, parsed. Keyed by name so a failure names the file it is about."""
    return {
        path.name: yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted(WORKFLOW_DIR.glob("*.y*ml"))
    }


def _jobs_running(command_fragment: str, workflow: dict) -> dict[str, dict]:
    """The jobs of `workflow` at least one of whose steps runs `command_fragment`."""
    matched = {}
    for name, job in (workflow.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            if command_fragment in (step.get("run") or ""):
                matched[name] = job
                break
    return matched


def _python_matrix_versions(job: dict) -> set:
    """The interpreter versions `job`'s matrix runs, empty when it is not a Python matrix."""
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    return {str(version) for version in matrix.get("python-version") or []}


def _schema_licensing_violations(text: str) -> list[str]:
    """One message per line of CI configuration naming an `.xsd` or a schema environment variable.

    The licensing rule is a repository-wide one -- no AUTOSAR schema is ever committed, and no path
    to one is either -- and CI configuration is where it would erode first, because pointing CI at
    a schema is the obvious way to make the `blocked` path "work". It is also the one place where
    such a path becomes public the moment it is pushed.
    """
    violations = []
    for number, line in enumerate(text.splitlines(), start=1):
        if ".xsd" in line.lower():
            violations.append(f"line {number} names an .xsd path: {line.strip()}")
        if SCHEMA_ENVIRONMENT_PREFIX in line:
            violations.append(f"line {number} sets a schema environment variable: {line.strip()}")
    return violations


def test_the_python_job_runs_the_currency_guard_on_both_matrix_versions():
    """The guard is a CI step, not merely a test somebody could run.

    Named as its own step rather than left to the full suite: this failure has one fix and it is
    not "look at the test output" -- a step whose name says what went stale is what turns a red
    build into an action.
    """
    workflow = _workflow_documents()[CI_WORKFLOW_PATH.name]
    jobs = _jobs_running(GUARD_TEST_PATH, workflow)

    assert jobs, (
        f"no job in {CI_WORKFLOW_PATH.name} runs {GUARD_TEST_PATH}: a changed reference would not "
        "turn CI red, which is the entire point of committing the record"
    )
    for name, job in jobs.items():
        assert _python_matrix_versions(job) == EXPECTED_PYTHON_VERSIONS, name


def test_the_guard_step_needs_nothing_the_ci_runner_does_not_have():
    """The step's command installs nothing and points at nothing outside the repository."""
    workflow = _workflow_documents()[CI_WORKFLOW_PATH.name]
    commands = [
        step.get("run") or ""
        for job in (workflow.get("jobs") or {}).values()
        for step in job.get("steps") or []
        if GUARD_TEST_PATH in (step.get("run") or "")
    ]
    assert commands
    for command in commands:
        assert "pip install" not in command, command
        assert _schema_licensing_violations(command) == [], command


def test_no_ci_configuration_names_a_schema_path_or_variable():
    """The licensing rule, asserted against every workflow file rather than `ci.yml` alone."""
    offenders = {
        path.name: _schema_licensing_violations(path.read_text(encoding="utf-8"))
        for path in sorted(WORKFLOW_DIR.glob("*.y*ml"))
    }
    assert not any(offenders.values()), {
        name: messages for name, messages in offenders.items() if messages
    }


def test_the_licensing_scan_rejects_what_it_exists_to_catch():
    """Non-vacuity for the scan above: it passes today because CI is clean, and a scan that could
    not fail would go on passing after CI stopped being clean."""
    assert _schema_licensing_violations(
        "      - name: Validate\n"
        "        run: xavet arxml validate --schema-entry AUTOSAR_00051.xsd\n"
    )
    assert _schema_licensing_violations("    env:\n      XAVET_ARXML_SCHEMA_DIR: /opt/autosar\n")
    assert _schema_licensing_violations("        run: pytest  # /opt/schemas/R22-11/main.XSD\n")
    assert _schema_licensing_violations("      - run: python -m pytest\n") == []


# --------------------------------------------------------------------------
# CI exercises both environments: with the validator and without it.
# --------------------------------------------------------------------------

#: How CI installs the optional extra, spelled as the workflow must spell it. `.[xsd]` and not a
#: bare `xmlschema`: what has to be proven installable is the *extra this project declares*, so a
#: broken declaration fails the build rather than being bypassed by naming the library directly.
_EXTRA_INSTALL_FRAGMENT = ".[xsd]"

#: What every job that runs the suite runs.
_SUITE_COMMAND_FRAGMENT = "pytest tools/harness/tests tools/assessment/tests"


def _suite_jobs() -> dict:
    """Every job of `ci.yml` that runs the full Python suite."""
    return _jobs_running(_SUITE_COMMAND_FRAGMENT, _workflow_documents()[CI_WORKFLOW_PATH.name])


def _installs_the_extra(job: dict) -> bool:
    return any(
        _EXTRA_INSTALL_FRAGMENT in (step.get("run") or "") for step in job.get("steps") or []
    )


def test_ci_runs_the_suite_with_the_validator_installed_and_without_it():
    """Both halves of the milestone are exercised on every push, and neither hides the other.

    Without the extra, every test that drives a real validator is skipped by
    `pytest.importorskip("xmlschema")` -- so the whole `valid`/`invalid` capability, which is the
    centre of M3B-1a, would go unexercised in CI while the suite reported green. With the extra
    installed everywhere, `blocked` / `validator-unavailable` would stop being reachable at all, and
    that outcome is one this project promises to *produce* rather than skip.

    So the assertion is two-sided: at least one job runs the suite with the extra installed, at
    least one runs it without, and both cover the same interpreter matrix. Dropping either job, or
    "simplifying" the pair into one, fails here rather than silently halving what CI proves.
    """
    jobs = _suite_jobs()
    with_validator = {name: job for name, job in jobs.items() if _installs_the_extra(job)}
    without_validator = {name: job for name, job in jobs.items() if not _installs_the_extra(job)}

    assert with_validator, (
        "no CI job installs the xsd extra: every test that drives a real validator would be "
        "skipped on every push, which is where two of this milestone's defects hid"
    )
    assert without_validator, (
        "every CI job installs the xsd extra: blocked/validator-unavailable would no longer be "
        "exercised anywhere, and a silent skip is what the roadmap forbids"
    )
    for name, job in jobs.items():
        assert _python_matrix_versions(job) == EXPECTED_PYTHON_VERSIONS, name


def test_the_validator_job_needs_no_schema_and_no_licensed_path():
    """The extra is installed from the package index; the schema still is not, and never can be.

    The validator-backed tests drive this project's own committed fixture XSDs, so this job needs
    nothing licensed -- and the licensing scan above already refuses a workflow that names one. This
    states the other half: the job that *could* use a schema resolves none, so the reference verdict
    stays an operator-side act and CI's guard over it stays a digest comparison.
    """
    for name, job in _suite_jobs().items():
        if not _installs_the_extra(job):
            continue
        for step in job.get("steps") or []:
            assert _schema_licensing_violations(step.get("run") or "") == [], (name, step)
        assert SCHEMA_ENVIRONMENT_PREFIX not in str(job.get("env") or {}), name


def test_the_two_sided_ci_assertion_is_not_vacuous():
    """The predicate the test above turns on, driven over a job of each kind."""
    installing = {"steps": [{"run": "python -m pip install --editable '.[xsd]'"}]}
    plain = {"steps": [{"run": "python -m pip install --requirement requirements-dev.lock"}]}

    assert _installs_the_extra(installing)
    assert not _installs_the_extra(plain)
