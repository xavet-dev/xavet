"""Fixture-conformance tests for `scope_resolver.resolve_scope(...)`.

New module, split out the same way `test_sut_profile_fixtures.py` (Part A/Task 7) is split from
`test_applicability.py`: real-fixture conformance tests live next to each other, separate from
`test_scope_resolver.py`'s synthetic-profile unit tests (Tasks 3-4).

`tools/assessment/fixtures/expected-scope/*.yaml` are HAND-DERIVED oracles: each one was built by
tracing its corresponding real SUT Profile fixture's claimed layers/operations/mandatory-flags/
path-classes through `applicability-matrix.yaml`'s four `applies_to` shapes (Decision #2/#3) and
`gate_applicability`'s two-bucket mandatory/applicable split (Decision #4) *by hand* -- not by
running `resolve_scope(...)` and copying its output. The tests below are what confirms the two
independently-produced artifacts (hand-derived fixture vs. resolver output) actually agree; that
agreement is the point of this conformance suite, not a foregone conclusion.

`unknown-value.yaml` is excluded: it is deliberately schema-invalid (an `enum` violation -- see
`test_sut_profile_fixtures.py::test_unknown_value_fixture_fails_schema_validation_with_enum_error`)
and never reaches `resolve_scope` in the real pipeline, exactly the same exclusion Part A's
`expected-applicability` fixtures already apply.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment import scope_resolver

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_SCOPE_DIR = FIXTURES_DIR / "expected-scope"

#: The four schema-valid SUT Profile fixtures. `unknown-value.yaml` is deliberately excluded
#: (schema-invalid by design, per the module docstring).
SCHEMA_VALID_FIXTURE_NAMES = [
    "architecture-only",
    "g0-chat-only",
    "incomplete-profile",
    "requirements-through-code",
]


def _profile_path(name: str) -> Path:
    return SUT_PROFILES_DIR / f"{name}.yaml"


def _expected_scope_path(name: str) -> Path:
    return EXPECTED_SCOPE_DIR / f"{name}.yaml"


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_profile(name: str) -> dict:
    return _load_yaml(_profile_path(name))


def _load_expected_scope(name: str) -> dict:
    return _load_yaml(_expected_scope_path(name))


# --------------------------------------------------------------------------
# Field-for-field conformance: resolve_scope(real fixture) == hand-derived expected-scope/*.yaml
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCHEMA_VALID_FIXTURE_NAMES)
def test_expected_scope_fixture_exists(name):
    assert _expected_scope_path(name).exists(), (
        f"missing hand-derived expected-scope fixture for {name!r}"
    )


@pytest.mark.parametrize("name", SCHEMA_VALID_FIXTURE_NAMES)
def test_resolve_scope_matches_hand_derived_expected_scope_fixture(name):
    profile = _load_profile(name)
    expected = _load_expected_scope(name)
    result = scope_resolver.resolve_scope(profile)
    assert result == expected


# --------------------------------------------------------------------------
# Named assertions the plan calls out explicitly, re-stated against the committed fixtures (not
# just implied by the whole-dict equality check above).
# --------------------------------------------------------------------------


def test_g0_chat_only_expected_scope_includes_d2_5():
    # g0-chat-only.yaml's one operation is applicable:true with an optional-ai-assisted path --
    # the ai-assisted-path-present condition (D2.5) fires.
    expected = _load_expected_scope("g0-chat-only")
    assert "D2.5" in expected["applicable_criteria"]


@pytest.mark.parametrize(
    "name", ["architecture-only", "incomplete-profile", "requirements-through-code"]
)
def test_other_fixtures_expected_scope_excludes_d2_5(name):
    # All three fixtures' claimed paths are exclusively mandatory-no-llm -- D2.5 does not fire.
    expected = _load_expected_scope(name)
    assert "D2.5" not in expected["applicable_criteria"]


def test_incomplete_profile_expected_scope_has_no_mandatory_scoped_gates():
    # incomplete-profile.yaml's three operations are all applicable:true, mandatory:false -- the
    # mandatory-basis scope set (G0/G3) is empty, so neither gate gets a record.
    expected = _load_expected_scope("incomplete-profile")
    gate_ids = {gate["gate_id"] for gate in expected["applicable_gates"]}
    assert "G0" not in gate_ids
    assert "G3" not in gate_ids


def test_incomplete_profile_expected_scope_has_all_applicable_scoped_gates():
    expected = _load_expected_scope("incomplete-profile")
    gate_ids = {gate["gate_id"] for gate in expected["applicable_gates"]}
    assert gate_ids == {"G1", "G2", "G4", "G5"}
    for gate in expected["applicable_gates"]:
        assert gate["scope_basis"] == "applicable"
        assert gate["operations_in_scope"] != []


def test_unknown_value_fixture_has_no_expected_scope_fixture():
    # unknown-value.yaml is schema-invalid by design (see test_sut_profile_fixtures.py); it never
    # reaches resolve_scope in the real pipeline, so it deliberately has no expected-scope
    # counterpart.
    assert not _expected_scope_path("unknown-value").exists()
