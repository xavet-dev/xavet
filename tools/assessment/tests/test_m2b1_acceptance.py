"""M2b1 acceptance suite.

Restates this plan's own deliverables list (Overview) as executable assertions, one section per
deliverable, mirroring `test_m2a_acceptance.py`'s shape: this module is deliberately specific to
what **M2b1** (the operation-aware reference-fact *selection engine*) commits to right now -- the
`reference-selection-rules.yaml` catalog (77-complete), `reference_selector.select_scoped_facts`'s
public surface and reference-neutrality, the reverse-oracle/hold-back/operation-awareness/
blocking-vs-benign properties across the four real EPB SUT-profile scopes, and the packaging
exact-inventory (M2b1's own historical 7-catalog/11-module contribution, checked as a subset of
the current, growing inventory -- see `M2B1_CATALOG_NAMES`/`M2B1_REQUIRED_MODULES` below) checks.

**M2b1-only.** This suite does *not* assert the full M2 roadmap exit condition
("M2 -- Scope and test-plan generator") -- M2 completes only after **M2b2** (the developer-facing,
schema'd reference-input package + manifest that consumes this plan's `SelectionResult`) and **M2c**
(test-plan/test-sheet generation), neither of which exists yet (see this plan's
Overview/Post-Completion).
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from tools.assessment import catalog_loader, reference_selector
from tools.assessment.tests import _epb_selection, _wheel_inventory
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import input_ids as _input_ids
from tools.assessment.tests._epb_selection import select as _select
from tools.assessment.tests._vocabulary_snapshot import ALL_LAYER_OPERATION_PAIRS
from tools.assessment.tests.test_m1_acceptance import M1_CATALOG_NAMES

# `epb_rpc`/`epb_manifest` fixtures come from `conftest.py` (shared with
# `test_reference_selector_epb.py`); the rest of the EPB-loading scaffolding -- including the
# shared `assert_*` bodies this module calls into for the properties it shares with
# `test_reference_selector_epb.py` -- comes from `_epb_selection.py` (deduplicated in code review --
# see that module's docstring). `ALL_LAYER_OPERATION_PAIRS` comes from `_vocabulary_snapshot.py`
# (deduplicated the same pass, shared with `test_reference_selection_rules.py`/
# `test_applicability_matrix.py`). `CATALOG_DIR` below is specific to this module's own catalog
# tests, not part of that shared scaffolding.

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
CATALOG_DIR = ASSESSMENT_DIR / "catalog"


# --------------------------------------------------------------------------
# "catalog exists, versioned, all 77 pairs present"
# --------------------------------------------------------------------------


def test_reference_selection_rules_catalog_exists_and_is_versioned():
    assert (CATALOG_DIR / "reference-selection-rules.yaml").exists()
    rules = catalog_loader.load_reference_selection_rules()
    assert rules["catalog"]["id"] == "reference-selection-rules"
    version_parts = rules["catalog"]["version"].split(".")
    assert len(version_parts) == 3
    assert all(part.isdigit() for part in version_parts)


def test_reference_selection_rules_covers_all_77_layer_operation_pairs_exactly_once():
    rules = catalog_loader.load_reference_selection_rules()
    claims = [(entry["claim"]["layer"], entry["claim"]["operation"]) for entry in rules["rules"]]
    assert len(claims) == len(set(claims)), "duplicate (layer, operation) claim"
    assert set(claims) == ALL_LAYER_OPERATION_PAIRS
    assert len(claims) == 77


# --------------------------------------------------------------------------
# "select_scoped_facts importable with the documented signature and reference-neutral (grep/AST
# guard: no tools.harness import, no hard-coded reference id)"
# --------------------------------------------------------------------------


def test_select_scoped_facts_importable_with_the_documented_signature():
    params = inspect.signature(reference_selector.select_scoped_facts).parameters
    assert list(params) == ["resolved_scope", "fact_manifest", "rpc", "rules"]
    assert params["resolved_scope"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params["fact_manifest"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params["rpc"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params["rules"].kind == inspect.Parameter.KEYWORD_ONLY
    assert params["rules"].default is None


def test_reference_selector_module_is_reference_neutral():
    # Behavioral/textual regression guard, same pattern as `test_m2a_acceptance
    # .py::test_gate_scope_basis_reads_from_catalog_not_a_hardcoded_module_level_set` (grep the
    # module source for the anti-pattern Decision #7/the plan's reference-neutrality discipline
    # explicitly rejects), applied here to `reference_selector.py`'s two forbidden patterns:
    # a `tools.harness` import, and a hard-coded reference id (this repo's only committed
    # reference is EPB, so "epb" appearing anywhere in the source -- case-insensitive, since it
    # could surface as an identifier, string literal, or comment -- would mean the module has
    # baked in reference-specific knowledge it must instead receive as a passed-in argument).
    source = Path(reference_selector.__file__).read_text(encoding="utf-8")

    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    assert not harness_import_pattern.search(source), (
        "found a `tools.harness` import in reference_selector.py -- the selector must stay "
        "reference-neutral, taking already-loaded plain dicts as arguments (same boundary as "
        "manifest_conformance.py)"
    )

    assert "epb" not in source.lower(), (
        "found a hard-coded 'epb'-shaped reference id in reference_selector.py -- the selector "
        "must accept fact_manifest/rpc as plain dicts and never know which reference it is "
        "given (Decision #2's rule catalog covers the whole vocabulary, not one reference's "
        "fixtures)"
    )


# Removed (code review): an AST-import-walk guard used to duplicate the `tools.harness`-import
# check above with no distinct failure mode -- M2a's own equivalent hardcoded-literal guard
# (`test_gate_scope_basis_reads_from_catalog_not_a_hardcoded_module_level_set`) uses only the
# textual regex form, which this module now matches.


# --------------------------------------------------------------------------
# "the reverse-oracle + hold-back + operation-awareness + blocking-vs-benign properties hold
# across the four EPB scopes"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_hold_back_invariant_holds_across_the_four_epb_scopes(name, epb_manifest, epb_rpc):
    _epb_selection.assert_hold_back_invariant(name, epb_manifest, epb_rpc)


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_reverse_selected_oracles_have_nonempty_dependencies_satisfied_by_the_input_set(
    name, epb_manifest, epb_rpc
):
    result = _select(name, epb_manifest, epb_rpc)
    input_ids = _input_ids(result)
    for fact in result["held_back_oracle_facts"]:
        dependencies = fact.get("dependencies") or []
        assert dependencies, (
            f"{fact['canonical_id']}: dependency-free oracle must never be held back"
        )
        assert all(dependency_id in input_ids for dependency_id in dependencies)


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_oracle_set_non_empty_where_the_claimed_layers_have_epb_oracles(
    name, epb_manifest, epb_rpc
):
    _epb_selection.assert_oracle_set_non_empty_where_claimed_layers_have_oracles(
        name, epb_manifest, epb_rpc
    )


def test_architecture_only_operation_awareness_differs_from_incomplete_profile(
    epb_manifest, epb_rpc
):
    # architecture-only (create+edit) vs. incomplete-profile (edit+generate+validate): both claim
    # the `architecture` layer but with different operations, so selection must genuinely differ
    # on the fact sets -- never merely on `selection_basis` (Decision #2 / the plan's Overview
    # problem (1)).
    _epb_selection.assert_architecture_only_differs_from_incomplete_profile(epb_manifest, epb_rpc)


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_every_held_back_oracle_has_at_least_one_comparing_capability(name, epb_manifest, epb_rpc):
    _epb_selection.assert_every_held_back_oracle_has_a_comparing_capability(
        name, epb_manifest, epb_rpc
    )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_zero_blocking_issues_on_the_well_formed_epb_reference(name, epb_manifest, epb_rpc):
    # Decision #7's fail-closed boundary: blocking_issues is what M2b2 refuses to build on. The
    # well-formed, committed EPB reference must produce none, for any of the four claimed scopes.
    _epb_selection.assert_zero_blocking_issues(name, epb_manifest, epb_rpc)


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_coverage_gaps_and_blocking_issues_are_the_two_distinct_populated_buckets(
    name, epb_manifest, epb_rpc
):
    # The two buckets never overlap in kind: coverage_gaps entries are unsupported-claim /
    # zero-match reasons (benign), blocking_issues entries are one of the three defined
    # issue_types (must-halt). Both are present as keys on every SelectionResult, regardless of
    # whether either is populated for a given scope.
    result = _select(name, epb_manifest, epb_rpc)
    assert isinstance(result["coverage_gaps"], list)
    assert isinstance(result["blocking_issues"], list)
    for gap in result["coverage_gaps"]:
        assert "reason" in gap
        assert "rule_id" in gap
    for issue in result["blocking_issues"]:
        assert issue["issue_type"] in {
            "input-oracle-dependency",
            "oracle-capability-missing",
            "dependency-free-oracle",
        }


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_selection_is_deterministic_across_two_runs(name, epb_manifest, epb_rpc):
    _epb_selection.assert_selection_is_deterministic_across_two_runs(name, epb_manifest, epb_rpc)


# --------------------------------------------------------------------------
# "packaging exact-inventory (7 catalogs) + required-module (11) checks pass"
# --------------------------------------------------------------------------


#: M2b1's historical "exactly eleven required modules" claim, frozen independently of
#: `_wheel_inventory.REQUIRED_MODULES` above -- that set keeps growing as later milestones (e.g.
#: M2b2's `reference_input_builder.py`) add their own modules, but M2b1 shipped exactly these
#: eleven, and that historical fact must stay checkable independent of whatever the current total
#: inventory happens to be (mirrors `M1_CATALOG_NAMES`/`M1_M1B_SCHEMA_NAMES` in
#: `test_m1_acceptance.py`).
M2B1_REQUIRED_MODULES = {
    "tools/assessment/resolver.py",
    "tools/assessment/schema.py",
    "tools/assessment/catalog_loader.py",
    "tools/assessment/catalog/render.py",
    "tools/assessment/applicability.py",
    "tools/assessment/profile_invariants.py",
    "tools/assessment/review.py",
    "tools/assessment/gates.py",
    "tools/assessment/manifest_conformance.py",
    "tools/assessment/scope_resolver.py",
    "tools/assessment/reference_selector.py",
}

#: M2b1's historical "exactly seven catalogs" claim, frozen the same way as
#: `M2B1_REQUIRED_MODULES` above -- `_wheel_inventory.EXPECTED_CATALOG_FILES` keeps growing as
#: later milestones (e.g. M2c1's `test-generation-rules.yaml`) add their own catalogs, but M2b1
#: shipped exactly these seven.
M2B1_CATALOG_NAMES = {
    "applicability-matrix.yaml",
    "applicability-rules.yaml",
    "criteria.yaml",
    "gates.yaml",
    "information-request.yaml",
    "reference-selection-rules.yaml",
    "vocabulary.yaml",
}


def test_packaging_inventory_literals_reflect_m2b1_additions():
    assert "reference-selection-rules.yaml" in _wheel_inventory.EXPECTED_CATALOG_FILES
    # M2b1's historical "exactly seven" claim checked as a subset of the current, growing
    # `EXPECTED_CATALOG_FILES` total -- not equality, since later milestones (e.g. M2c1's
    # test-generation-rules.yaml) legitimately add their own catalogs.
    assert M2B1_CATALOG_NAMES <= _wheel_inventory.EXPECTED_CATALOG_FILES
    assert len(M2B1_CATALOG_NAMES) == 7

    assert "tools/assessment/reference_selector.py" in _wheel_inventory.REQUIRED_MODULES
    # M2b1's historical "exactly eleven" claim checked as a subset of the current, growing
    # `REQUIRED_MODULES` total (Decision #7) -- not equality, since later milestones (e.g. M2b2's
    # reference_input_builder.py) legitimately add their own modules.
    assert M2B1_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(M2B1_REQUIRED_MODULES) == 11


def test_catalog_directory_matches_inventory_literals_on_disk():
    present_catalogs = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert present_catalogs == _wheel_inventory.EXPECTED_CATALOG_FILES
    # Growing-total tolerant, mirroring the module-count check above: M2b1's own historical claim
    # is "at least these seven catalogs are present."
    assert len(present_catalogs) >= 7


def test_m1_catalog_names_still_a_subset_of_present_catalogs():
    present = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert M1_CATALOG_NAMES <= present
    assert M1_CATALOG_NAMES != present


# --------------------------------------------------------------------------
# "no e2e suite applies" -- documented, not silently skipped. Same convention as
# test_m2a_acceptance.py::test_no_e2e_test_module_exists_for_m2a: this plan's Testing Strategy
# section states "No e2e/UI tests apply" explicitly, so this is the executable trace of that
# deliberate non-applicability.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2b1():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set()
