"""Tests for the Task 7 SUT-profile conformance fixtures.

`tools/assessment/fixtures/sut-profiles/*.yaml` are the five conformance fixtures the plan
requires: three complete profiles (`architecture-only`, `requirements-through-code`,
`g0-chat-only`) that validate, pass invariants, and produce zero assessability findings; one
structurally invalid profile (`unknown-value`) that fails schema validation with an `enum` error;
and one profile (`incomplete-profile`) that is schema-valid and invariant-clean but exercises all
three of `applicability.py`'s missing-information shapes at once.

`tools/assessment/fixtures/expected-applicability/*.yaml` record the exact expected
`applicability.find_missing_mandatory_fields(...)` output for the four fixtures for which that
call is meaningful (`unknown-value.yaml` never gets there -- it fails schema validation first).

These tests also re-confirm, on real fixture data rather than synthetic profiles, the plan's
no-double-reporting boundary: `profile_invariants.check_invariants` and
`applicability.find_missing_mandatory_fields` must never both flag the same condition.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment import applicability, profile_invariants, schema
from tools.assessment.tests._epb_selection import drafts_to_comparable as _drafts_to_comparable

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_APPLICABILITY_DIR = FIXTURES_DIR / "expected-applicability"

SUT_PROFILE_SCHEMA_NAME = "sut-profile"

COMPLETE_FIXTURE_NAMES = [
    "architecture-only",
    "requirements-through-code",
    "g0-chat-only",
]


def _profile_path(name: str) -> Path:
    return SUT_PROFILES_DIR / f"{name}.yaml"


def _expected_path(name: str) -> Path:
    return EXPECTED_APPLICABILITY_DIR / f"{name}.yaml"


def _load_profile(name: str) -> dict:
    with _profile_path(name).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_expected_applicability(name: str) -> list[dict]:
    with _expected_path(name).open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data["findings"]


# --------------------------------------------------------------------------
# The three complete fixtures: validate, pass invariants, zero findings,
# matching their (empty) expected-applicability fixtures.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", COMPLETE_FIXTURE_NAMES)
def test_complete_fixture_validates_against_sut_profile_schema(name):
    result = schema.validate_yaml_file(_profile_path(name), SUT_PROFILE_SCHEMA_NAME)
    assert result.ok, result.format_report()


@pytest.mark.parametrize("name", COMPLETE_FIXTURE_NAMES)
def test_complete_fixture_passes_invariants(name):
    profile = _load_profile(name)
    issues = profile_invariants.check_invariants(profile)
    assert issues == [], [str(issue) for issue in issues]


@pytest.mark.parametrize("name", COMPLETE_FIXTURE_NAMES)
def test_complete_fixture_matches_empty_expected_applicability(name):
    profile = _load_profile(name)
    drafts = applicability.find_missing_mandatory_fields(profile)
    expected = _load_expected_applicability(name)
    assert expected == []
    assert _drafts_to_comparable(drafts) == expected


# --------------------------------------------------------------------------
# unknown-value.yaml: fails schema validation with an `enum` error.
# --------------------------------------------------------------------------


def test_unknown_value_fixture_fails_schema_validation_with_enum_error():
    result = schema.validate_yaml_file(_profile_path("unknown-value"), SUT_PROFILE_SCHEMA_NAME)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# incomplete-profile.yaml: schema-valid and invariant-clean, but exercises all
# three missing-information shapes; matches its non-empty expected fixture
# exactly.
# --------------------------------------------------------------------------


def test_incomplete_profile_validates_against_sut_profile_schema():
    result = schema.validate_yaml_file(_profile_path("incomplete-profile"), SUT_PROFILE_SCHEMA_NAME)
    assert result.ok, result.format_report()


def test_incomplete_profile_passes_invariants():
    profile = _load_profile("incomplete-profile")
    issues = profile_invariants.check_invariants(profile)
    assert issues == [], [str(issue) for issue in issues]


def test_incomplete_profile_matches_expected_applicability_exactly():
    profile = _load_profile("incomplete-profile")
    drafts = applicability.find_missing_mandatory_fields(profile)
    expected = _load_expected_applicability("incomplete-profile")
    assert expected == [
        {
            "rule_id": "empty-paths",
            "affected_scope": {"layer": "architecture", "operation": "generate"},
        },
        {
            "rule_id": "missing-use-case-refs",
            "affected_scope": {"layer": "architecture", "operation": "edit"},
        },
        {
            "rule_id": "missing-authority-entry",
            "affected_scope": {
                "use_case_id": "uc-incomplete",
                "layer": "architecture",
                "operation": "validate",
            },
        },
    ]
    assert _drafts_to_comparable(drafts) == expected


def test_incomplete_profile_conditions_never_double_reported_by_invariants():
    """The same profile that produces three applicability drafts must produce zero invariant
    errors -- each of the three missing-information shapes has exactly one owner."""
    profile = _load_profile("incomplete-profile")
    invariant_issues = profile_invariants.check_invariants(profile)
    applicability_drafts = applicability.find_missing_mandatory_fields(profile)
    assert invariant_issues == []
    assert len(applicability_drafts) == 3
