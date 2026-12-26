"""M2a acceptance suite.

Restates this plan's own deliverables list (Overview) as executable assertions, one section per
deliverable, mirroring `test_m1a_acceptance.py`'s shape: this module is deliberately specific to
what Part A of M2 (M2a) commits to right now -- the `applicability-matrix.yaml` catalog (both
sections), its rendered Markdown view and drift test, `scope_resolver.py`'s public/internal
surface, and the four `expected-scope/*.yaml` conformance fixtures.

This suite verifies **M2a's own deliverables only**. It does *not* assert the full M2 roadmap exit
condition ("M2 -- Scope and test-plan generator") -- that needs Part B (reference fact selection +
reference-input manifest) and Part C (test-plan/test-sheet generation), neither of which exists yet
(see this plan's Overview/Post-Completion).
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
import yaml

from tools.assessment import catalog_loader, scope_resolver
from tools.assessment.catalog import render
from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests.test_m1_acceptance import M1_CATALOG_NAMES

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG_DIR = ASSESSMENT_DIR / "catalog"
FIXTURES_DIR = ASSESSMENT_DIR / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_SCOPE_DIR = FIXTURES_DIR / "expected-scope"
DOCS_DIR = REPO_ROOT / "docs"

APPLICABILITY_MATRIX_MD = DOCS_DIR / "assessment-applicability-matrix.md"

EXPECTED_SCOPE_FIXTURE_NAMES = [
    "architecture-only",
    "g0-chat-only",
    "incomplete-profile",
    "requirements-through-code",
]

MANDATORY_SCOPED_GATES = {"G0", "G3"}
APPLICABLE_SCOPED_GATES = {"G1", "G2", "G4", "G5"}


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_profile(name: str) -> dict:
    return _load_yaml(SUT_PROFILES_DIR / f"{name}.yaml")


def _load_expected_scope(name: str) -> dict:
    return _load_yaml(EXPECTED_SCOPE_DIR / f"{name}.yaml")


# --------------------------------------------------------------------------
# "applicability-matrix.yaml exists, versioned, and criterion_applicability covers all 39
# criteria.yaml ids exactly once, using all four documented applies_to shapes at least once each"
# --------------------------------------------------------------------------


def test_applicability_matrix_catalog_exists_and_is_versioned():
    assert (CATALOG_DIR / "applicability-matrix.yaml").exists()
    matrix = catalog_loader.load_applicability_matrix()
    assert matrix["catalog"]["id"] == "applicability-matrix"
    version_parts = matrix["catalog"]["version"].split(".")
    assert len(version_parts) == 3
    assert all(part.isdigit() for part in version_parts)


def test_criterion_applicability_covers_all_39_criteria_ids_exactly_once():
    matrix = catalog_loader.load_applicability_matrix()
    criteria = catalog_loader.load_criteria()

    criteria_ids = {entry["id"] for entry in criteria["criteria"]}
    assert len(criteria_ids) == 39

    matrix_ids = [entry["criterion_id"] for entry in matrix["criterion_applicability"]]
    assert len(matrix_ids) == len(set(matrix_ids)), "duplicate criterion_id in matrix"
    assert set(matrix_ids) == criteria_ids


def test_criterion_applicability_uses_all_four_applies_to_shapes_at_least_once():
    matrix = catalog_loader.load_applicability_matrix()

    shapes_seen = set()
    for entry in matrix["criterion_applicability"]:
        applies_to = entry["applies_to"]
        if applies_to == "global":
            shapes_seen.add("global")
        elif isinstance(applies_to, dict) and "condition" in applies_to:
            shapes_seen.add("condition")
        elif isinstance(applies_to, dict) and "operations" in applies_to:
            shapes_seen.add("layers+operations")
        elif isinstance(applies_to, dict) and "layers" in applies_to:
            shapes_seen.add("layers")
        else:
            raise AssertionError(f"unrecognized applies_to shape: {applies_to!r}")

    assert shapes_seen == {"global", "layers", "layers+operations", "condition"}


# --------------------------------------------------------------------------
# "gate_applicability covers all six gates.yaml gate ids exactly once, matching Decision #4's
# G0/G3-vs-G1/G2/G4/G5 split exactly"
# --------------------------------------------------------------------------


def test_gate_applicability_covers_all_six_gate_ids_exactly_once_matching_decision_4():
    matrix = catalog_loader.load_applicability_matrix()
    gates_catalog = catalog_loader.load_gates()

    gate_ids = {gate["id"] for gate in gates_catalog["gates"]}
    assert len(gate_ids) == 6

    matrix_entries = matrix["gate_applicability"]
    matrix_gate_ids = [entry["gate_id"] for entry in matrix_entries]
    assert len(matrix_gate_ids) == len(set(matrix_gate_ids)), "duplicate gate_id in matrix"
    assert set(matrix_gate_ids) == gate_ids

    scope_basis_by_gate = {entry["gate_id"]: entry["scope_basis"] for entry in matrix_entries}
    for gate_id in MANDATORY_SCOPED_GATES:
        assert scope_basis_by_gate[gate_id] == "mandatory"
    for gate_id in APPLICABLE_SCOPED_GATES:
        assert scope_basis_by_gate[gate_id] == "applicable"
    assert set(scope_basis_by_gate.values()) == {"mandatory", "applicable"}


# --------------------------------------------------------------------------
# "the rendered Markdown drift test passes"
# --------------------------------------------------------------------------


def test_rendered_applicability_matrix_markdown_matches_committed_doc():
    matrix = catalog_loader.load_applicability_matrix()
    rendered = render.render_applicability_matrix_markdown(matrix)
    committed = APPLICABILITY_MATRIX_MD.read_text(encoding="utf-8")
    assert rendered == committed


# --------------------------------------------------------------------------
# "scope_resolver.claimed_layers/resolve_scope/_has_ai_assisted_path/_operations_in_scope/
# _gate_scope_basis are importable with the documented signatures, and _gate_scope_basis is
# confirmed to read from the catalog (not from any hardcoded module-level gate-id set)"
# --------------------------------------------------------------------------


def test_scope_resolver_public_and_internal_surface_is_importable_with_documented_signatures():
    assert set(inspect.signature(scope_resolver.claimed_layers).parameters) == {"profile"}

    has_ai_assisted_path_params = inspect.signature(scope_resolver._has_ai_assisted_path).parameters
    assert set(has_ai_assisted_path_params) == {"profile"}

    operations_in_scope_params = inspect.signature(scope_resolver._operations_in_scope).parameters
    assert set(operations_in_scope_params) == {"profile", "mandatory_only"}
    assert operations_in_scope_params["mandatory_only"].kind == inspect.Parameter.KEYWORD_ONLY

    gate_scope_basis_params = inspect.signature(scope_resolver._gate_scope_basis).parameters
    assert list(gate_scope_basis_params) == ["gate_id", "matrix"]

    resolve_scope_params = inspect.signature(scope_resolver.resolve_scope).parameters
    assert list(resolve_scope_params)[0] == "profile"
    assert set(resolve_scope_params) == {"profile", "matrix", "gates_catalog"}
    assert resolve_scope_params["matrix"].kind == inspect.Parameter.KEYWORD_ONLY
    assert resolve_scope_params["gates_catalog"].kind == inspect.Parameter.KEYWORD_ONLY


def test_gate_scope_basis_reads_from_catalog_not_a_hardcoded_module_level_set():
    # Behavioral check: _gate_scope_basis must reflect whatever the *passed-in* matrix says, not a
    # value baked into scope_resolver.py -- proven by feeding it an inverted synthetic matrix and
    # observing the inversion.
    inverted_matrix = {
        "gate_applicability": [
            {"gate_id": "G0", "scope_basis": "applicable"},
            {"gate_id": "G3", "scope_basis": "applicable"},
            {"gate_id": "G1", "scope_basis": "mandatory"},
        ]
    }
    assert scope_resolver._gate_scope_basis("G0", inverted_matrix) == "applicable"
    assert scope_resolver._gate_scope_basis("G3", inverted_matrix) == "applicable"
    assert scope_resolver._gate_scope_basis("G1", inverted_matrix) == "mandatory"

    # Regression guard: grep the module source for the absence of a hardcoded G0/G3-shaped
    # gate-id-set literal (the first-draft anti-pattern Decision #4 explicitly rejects).
    source = Path(scope_resolver.__file__).read_text(encoding="utf-8")
    hardcoded_set_pattern = re.compile(r"""\{\s*["']G0["']\s*,\s*["']G3["']\s*\}""")
    assert not hardcoded_set_pattern.search(source), (
        "found a hardcoded {'G0', 'G3'}-shaped literal in scope_resolver.py -- scope_basis must "
        "be read from the loaded applicability-matrix.yaml catalog, not hardcoded (Decision #4)"
    )


# --------------------------------------------------------------------------
# "all four expected-scope/*.yaml fixtures exist and pass conformance"
# --------------------------------------------------------------------------


def test_exactly_four_expected_scope_fixtures_present():
    assert sorted(p.stem for p in EXPECTED_SCOPE_DIR.glob("*.yaml")) == sorted(
        EXPECTED_SCOPE_FIXTURE_NAMES
    )


@pytest.mark.parametrize("name", EXPECTED_SCOPE_FIXTURE_NAMES)
def test_expected_scope_fixture_matches_resolver_output(name):
    profile = _load_profile(name)
    expected = _load_expected_scope(name)
    assert scope_resolver.resolve_scope(profile) == expected


def test_unknown_value_fixture_has_no_expected_scope_counterpart():
    # unknown-value.yaml is schema-invalid by design (same exclusion Part A's
    # expected-applicability fixtures already apply) -- it never reaches resolve_scope in the real
    # pipeline, so it deliberately has no expected-scope fixture.
    assert not (EXPECTED_SCOPE_DIR / "unknown-value.yaml").exists()


# --------------------------------------------------------------------------
# "the full packaging exact-inventory (6 catalogs, 13 fixtures) and required-module presence
# checks both pass"
# --------------------------------------------------------------------------


def test_packaging_inventory_literals_reflect_m2a_additions():
    # >= 6, not == 6: M2a's own historical claim is "at least the four Parts A/B catalogs plus
    # information-request.yaml plus applicability-matrix.yaml are present" -- a growing-total
    # tolerant check, same pattern as `M1_CATALOG_NAMES`'s subset check below, since later
    # milestones (e.g. M2b1's `reference-selection-rules.yaml`) legitimately add more catalogs to
    # this same shared `_wheel_inventory.EXPECTED_CATALOG_FILES` set.
    assert len(_wheel_inventory.EXPECTED_CATALOG_FILES) >= 6
    assert "applicability-matrix.yaml" in _wheel_inventory.EXPECTED_CATALOG_FILES

    # >= 13, not == 13, for the same reason as the catalogs check above: M2a's own historical
    # claim is "at least its own thirteen fixtures are present" -- later milestones (e.g. M2b2's
    # eight `fixtures/reference-input/` payload+manifest fixtures) legitimately add more fixtures
    # to this same shared `_wheel_inventory.EXPECTED_FIXTURE_FILES` set.
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) >= 13
    for name in EXPECTED_SCOPE_FIXTURE_NAMES:
        assert f"fixtures/expected-scope/{name}.yaml" in _wheel_inventory.EXPECTED_FIXTURE_FILES

    assert "tools/assessment/scope_resolver.py" in _wheel_inventory.REQUIRED_MODULES


def test_catalog_and_fixture_directories_match_inventory_literals_on_disk():
    present_catalogs = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert present_catalogs == _wheel_inventory.EXPECTED_CATALOG_FILES

    present_fixtures = {
        f"fixtures/{p.relative_to(FIXTURES_DIR).as_posix()}" for p in FIXTURES_DIR.rglob("*.yaml")
    }
    # "The current inventory literal, plus exactly the declared arxml delta" (M3B-1a task 5, the
    # first task to add a *YAML* fixture under this shared directory -- tasks 2-4 added `.arxml`,
    # `.xsd` and `.json` ones, which this `*.yaml` scan never saw). Exact equality against the union
    # stays, so an undeclared fixture still fails here; what changed is only that the arxml fixtures
    # are declared beside `EXPECTED_FIXTURE_FILES` rather than inside it, because that literal's
    # count of twenty-five is a claim several milestone suites assert against.
    assert present_fixtures == (
        _wheel_inventory.EXPECTED_FIXTURE_FILES
        | _wheel_inventory.expected_arxml_fixtures_matching(".yaml")
    )
    assert _wheel_inventory.EXPECTED_FIXTURE_FILES <= present_fixtures


# --------------------------------------------------------------------------
# "test_m1_acceptance.py's M1-catalog subset check (Decision #7) still passes"
# --------------------------------------------------------------------------


def test_m1_catalog_names_still_a_subset_of_present_catalogs():
    present = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert M1_CATALOG_NAMES <= present
    # M2a added a sixth catalog on top of M1's frozen five -- the subset must be strict, not
    # accidentally exact, or M1_CATALOG_NAMES would no longer be testing what Decision #7 intends.
    assert M1_CATALOG_NAMES != present


# --------------------------------------------------------------------------
# "no e2e suite applies" -- documented, not silently skipped. Same convention as
# test_m1a_acceptance.py::test_no_e2e_or_packaging_wheel_test_module_exists_in_part_a: this plan's
# Testing Strategy section states "No e2e/UI tests apply (library/catalog code, no CLI or UI
# surface yet)" explicitly, so this is the executable trace of that deliberate non-applicability.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2a():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set()
