"""Part-A acceptance suite (Task 13).

Restates Part A's own "Exit condition" section as executable assertions, one section per
exit-condition clause. This is deliberately **not** the roadmap's full M1 exit-condition suite --
that needs Part B's EPB manifest and is Part C's job, run once Parts A and B are both in place (see
the plan's Overview and the note at the end of this module).

Unlike `test_schema_conventions.py` (written to stay generic as Part B adds schemas),
this module is allowed to be Part-A-specific and exact: it names the seven schemas, five profile
fixtures, and four expected-applicability fixtures that exist *right now*, because that is exactly
what Part A's own exit condition asserts exists.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+; tomli is the pinned backport.
    import tomli as tomllib

from tools.assessment import applicability, catalog_loader, gates, profile_invariants, schema
from tools.assessment.catalog import render
from tools.assessment.tests._epb_selection import drafts_to_comparable as _drafts_to_comparable

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = ASSESSMENT_DIR / "schemas"
FIXTURES_DIR = ASSESSMENT_DIR / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_APPLICABILITY_DIR = FIXTURES_DIR / "expected-applicability"

SUT_PROFILE_SCHEMA_NAME = "sut-profile"

PART_A_SCHEMA_NAMES = {
    "evidence-reference.schema.json",
    "finding.schema.json",
    "gate-observation.schema.json",
    "operator-checkpoint.schema.json",
    "participant.schema.json",
    "sut-profile.schema.json",
    "test-case.schema.json",
}

COMPLETE_PROFILE_FIXTURES = ["architecture-only", "requirements-through-code", "g0-chat-only"]
ALL_PROFILE_FIXTURES = COMPLETE_PROFILE_FIXTURES + ["incomplete-profile", "unknown-value"]
EXPECTED_APPLICABILITY_FIXTURES = COMPLETE_PROFILE_FIXTURES + ["incomplete-profile"]


def _load_profile(name: str) -> dict:
    with (SUT_PROFILES_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_expected_applicability(name: str) -> list[dict]:
    with (EXPECTED_APPLICABILITY_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)["findings"]


# --------------------------------------------------------------------------
# "the five SUT-profile fixtures and four expected-applicability fixtures
# validate and match exactly"
# --------------------------------------------------------------------------


def test_exactly_five_sut_profile_fixtures_present():
    assert sorted(p.stem for p in SUT_PROFILES_DIR.glob("*.yaml")) == sorted(ALL_PROFILE_FIXTURES)


def test_exactly_four_expected_applicability_fixtures_present():
    assert sorted(p.stem for p in EXPECTED_APPLICABILITY_DIR.glob("*.yaml")) == sorted(
        EXPECTED_APPLICABILITY_FIXTURES
    )


@pytest.mark.parametrize(
    "name", ["architecture-only", "requirements-through-code", "g0-chat-only", "incomplete-profile"]
)
def test_schema_valid_fixture_validates(name):
    result = schema.validate_yaml_file(SUT_PROFILES_DIR / f"{name}.yaml", SUT_PROFILE_SCHEMA_NAME)
    assert result.ok, result.format_report()


def test_unknown_value_fixture_fails_schema_validation():
    result = schema.validate_yaml_file(
        SUT_PROFILES_DIR / "unknown-value.yaml", SUT_PROFILE_SCHEMA_NAME
    )
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues)


@pytest.mark.parametrize("name", EXPECTED_APPLICABILITY_FIXTURES)
def test_expected_applicability_fixture_matches_exactly(name):
    profile = _load_profile(name)
    drafts = applicability.find_missing_mandatory_fields(profile)
    expected = _load_expected_applicability(name)
    assert _drafts_to_comparable(drafts) == expected


def test_complete_fixtures_expect_zero_findings():
    for name in COMPLETE_PROFILE_FIXTURES:
        assert _load_expected_applicability(name) == []


def test_incomplete_profile_expects_exactly_three_findings():
    assert len(_load_expected_applicability("incomplete-profile")) == 3


# --------------------------------------------------------------------------
# "profile_invariants.py and applicability.py never double-report the same
# condition on any fixture"
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["architecture-only", "requirements-through-code", "g0-chat-only", "incomplete-profile"]
)
def test_invariants_and_applicability_never_both_flag_the_same_fixture_condition(name):
    profile = _load_profile(name)
    invariant_issues = profile_invariants.check_invariants(profile)
    applicability_drafts = applicability.find_missing_mandatory_fields(profile)

    # Every schema-valid Part-A fixture is invariant-clean by construction (contradictions are
    # never intentionally authored into a conformance fixture) -- so the only way the same
    # condition could ever be double-reported on these fixtures is if invariants raised *and*
    # applicability drafted for it. Asserting invariants == [] on every fixture makes the
    # no-double-reporting boundary trivially true here, and exercises the real boundary the plan
    # cares about: applicability's non-empty output (incomplete-profile) coexists with zero
    # invariant errors on the exact same profile.
    assert invariant_issues == [], [str(issue) for issue in invariant_issues]
    if name == "incomplete-profile":
        assert len(applicability_drafts) == 3
    else:
        assert applicability_drafts == []


# --------------------------------------------------------------------------
# "evaluate_g0_declared correctly rejects g0-chat-only.yaml and passes the
# two complete fixtures"
# --------------------------------------------------------------------------


def test_g0_declared_rejects_chat_only_fixture():
    decision = gates.evaluate_g0_declared(_load_profile("g0-chat-only"))
    assert decision.triggered is True
    assert decision.determination_basis == "declared"
    assert decision.primary_claim_effect == "reject"


@pytest.mark.parametrize("name", ["architecture-only", "requirements-through-code"])
def test_g0_declared_passes_complete_fixtures(name):
    decision = gates.evaluate_g0_declared(_load_profile(name))
    assert decision.triggered is False
    assert decision.determination_basis == "declared"


# --------------------------------------------------------------------------
# "both gate-observation.schema.json and operator-checkpoint.schema.json
# reject records missing performed_by"
# --------------------------------------------------------------------------


def test_gate_observation_schema_rejects_missing_performed_by():
    record = {
        "gate_id": "G1",
        "triggered": False,
        "determination_basis": "executed",
        "affected_scope": [{"use_case_id": "uc-1"}],
        "primary_claim_effect": "none",
        "reason": "checked",
        "evidence_refs": ["ev-1"],
        "timestamp": "2026-01-01T00:00:00Z",
    }
    result = schema.validate_data(record, "gate-observation")
    assert not result.ok
    assert any("performed_by" in issue.message for issue in result.issues)


def test_operator_checkpoint_schema_rejects_missing_performed_by():
    record = {
        "checkpoint_id": "cp-1",
        "test_case_ref": "tc-1",
        "status": "Pass",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    result = schema.validate_data(record, "operator-checkpoint")
    assert not result.ok
    assert any("performed_by" in issue.message for issue in result.issues)


# --------------------------------------------------------------------------
# "every catalog carries {id, version}"
# --------------------------------------------------------------------------


def test_every_catalog_carries_id_and_version():
    vocabulary = render.load_vocabulary()
    criteria = catalog_loader.load_criteria()
    applicability_rules = catalog_loader.load_applicability_rules()
    gates_catalog = catalog_loader.load_gates()

    for catalog_doc in (vocabulary, criteria, applicability_rules, gates_catalog):
        assert "catalog" in catalog_doc
        assert "id" in catalog_doc["catalog"]
        version_parts = catalog_doc["catalog"]["version"].split(".")
        assert len(version_parts) == 3
        assert all(part.isdigit() for part in version_parts)


# --------------------------------------------------------------------------
# "the schema-conventions meta-test passes over all seven Part-A schemas"
# --------------------------------------------------------------------------


def test_exactly_the_seven_part_a_schemas_exist():
    """All seven Part-A schemas are still present, unmodified in location/name.

    This was originally an exact-set equality check, written before Part B existed. Part B
    deliberately adds two more schemas to this same directory
    (`reference-fact-manifest.schema.json`, `reference-project-contract.
    schema.json`) -- anticipated by Part A's own plan text (Task 5: the
    schema-conventions meta-test "will cover Part B's new schema file
    unmodified") -- so this assertion is a subset check: Part A's seven
    schemas must all still exist, but the directory may legitimately contain
    more.
    """
    present = {p.name for p in SCHEMAS_DIR.glob("*.json")}
    assert PART_A_SCHEMA_NAMES <= present


# --------------------------------------------------------------------------
# "the combined test suite (tools/harness/tests + tools/assessment/tests) is
# green in CI on both supported Python versions"
# --------------------------------------------------------------------------
#
# Actually running the full combined suite and confirming both Python versions is Task 12's/this
# task's validation step (`python -m pytest tools/harness/tests tools/assessment/tests`, run on
# 3.9 and 3.14), not something this module re-executes as a subprocess -- doing so from inside the
# suite itself would be redundant (pytest is already mid-run) and could recurse. What *is* checked
# here is that both test directories are actually wired into the project's test configuration, so a
# plain `pytest` invocation with no arguments covers both -- the CI-observable half of this claim.


def test_pyproject_testpaths_cover_both_suites():
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        pyproject = tomllib.load(fh)
    testpaths = pyproject["tool"]["pytest"]["ini_options"]["testpaths"]
    assert "tools/harness/tests" in testpaths
    assert "tools/assessment/tests" in testpaths


def test_both_suite_directories_exist_and_are_nonempty():
    harness_tests = REPO_ROOT / "tools" / "harness" / "tests"
    assessment_tests = REPO_ROOT / "tools" / "assessment" / "tests"
    assert any(harness_tests.glob("test_*.py"))
    assert any(assessment_tests.glob("test_*.py"))


# --------------------------------------------------------------------------
# "no e2e/UI tests apply (schema/CLI-less definitional package)" and "no
# packaging/wheel test in this plan" -- the plan's Testing Strategy section
# states both explicitly, so neither is silently skipped. This test is the
# executable trace of that documented, deliberate non-applicability: Part A
# ships no e2e test module and no wheel-build/package-data-inventory test
# module anywhere under `tools/assessment/tests/`. Full packaging/wheel-
# inventory exactness was always Part C's job (once the project rename
# lands); Part C's Task 2 has since added exactly one such module,
# `test_packaging.py` -- so this guard now allows that one, named module
# rather than the whole "packaging"/"wheel" family, while still asserting
# Part A itself introduced none and no e2e/UI test module exists at all.
# --------------------------------------------------------------------------


def test_no_e2e_or_packaging_wheel_test_module_exists_in_part_a():
    assessment_tests = REPO_ROOT / "tools" / "assessment" / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_or_wheel_like = {
        name
        for name in names
        if name != "test_packaging.py" and ("e2e" in name or "wheel" in name or "packaging" in name)
    }
    assert e2e_or_wheel_like == set()
