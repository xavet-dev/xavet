"""Tests for `tools/assessment/catalog/reference-selection-rules.yaml`.

Structural-only: catalog header, per-entry shape (`rule_id` + `claim` + exactly one of
`seed_selectors`/`unsupported`), valid vocabulary enum values throughout, unique `rule_id`s and
`(layer, operation)` claims, and complete coverage of all 77 `(layer, operation)` pairs (7 `sut_layer`
members x 11 `operation` members, Decision #2). `unsupported` entries must carry a non-empty
`reason`. This module makes no selection-behavior assertions -- those are `reference_selector.py`'s
unit/integration tests (Tasks 2-5).
"""

from __future__ import annotations

import pytest

from tools.assessment import catalog_loader
from tools.assessment.tests._vocabulary_snapshot import (
    ALL_LAYER_OPERATION_PAIRS,
    VALID_OPERATIONS,
    VALID_SUT_LAYERS,
)

VALID_FACT_KINDS = {
    "requirement",
    "behavior-state",
    "behavior-transition",
    "behavior-policy",
    "contract",
    "trace-link",
    "component",
    "port",
    "interface",
    "data-type",
    "compu-method",
    "connector",
    "runnable",
    "timing-event",
    "symbol",
    "vector-stimulus",
    "vector-expectation",
    "arxml-graph-entity",
}


@pytest.fixture(scope="module")
def rules_catalog() -> dict:
    return catalog_loader.load_reference_selection_rules()


@pytest.fixture(scope="module")
def rules(rules_catalog: dict) -> list:
    return rules_catalog["rules"]


# --------------------------------------------------------------------------
# catalog header
# --------------------------------------------------------------------------


def test_reference_selection_rules_file_exists():
    assert catalog_loader.REFERENCE_SELECTION_RULES_PATH.is_file()


def test_reference_selection_rules_parses_as_yaml(rules_catalog: dict):
    assert isinstance(rules_catalog, dict)


def test_reference_selection_rules_has_catalog_header(rules_catalog: dict):
    assert "catalog" in rules_catalog
    catalog = rules_catalog["catalog"]
    assert catalog["id"] == "reference-selection-rules"
    assert isinstance(catalog["version"], str)
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


# --------------------------------------------------------------------------
# per-entry shape
# --------------------------------------------------------------------------


def test_every_rule_has_rule_id_and_claim(rules: list):
    for entry in rules:
        assert isinstance(entry.get("rule_id"), str) and entry["rule_id"]
        claim = entry.get("claim")
        assert isinstance(claim, dict)
        assert "layer" in claim
        assert "operation" in claim


def test_every_rule_has_exactly_one_of_seed_selectors_or_unsupported(rules: list):
    for entry in rules:
        has_seed_selectors = "seed_selectors" in entry
        has_unsupported = "unsupported" in entry
        assert has_seed_selectors != has_unsupported, (
            f"{entry['rule_id']}: must carry exactly one of seed_selectors/unsupported"
        )


def test_every_seed_selectors_entry_has_layers_and_fact_kinds(rules: list):
    for entry in rules:
        for selector in entry.get("seed_selectors", []):
            assert isinstance(selector.get("layers"), list) and selector["layers"]
            assert isinstance(selector.get("fact_kinds"), list) and selector["fact_kinds"]


def test_every_unsupported_entry_has_a_non_empty_reason(rules: list):
    for entry in rules:
        if "unsupported" in entry:
            reason = entry["unsupported"].get("reason")
            assert isinstance(reason, str) and reason.strip(), (
                f"{entry['rule_id']}: unsupported entry missing a non-empty reason"
            )


# --------------------------------------------------------------------------
# valid enum values throughout
# --------------------------------------------------------------------------


def test_every_claim_layer_and_operation_is_a_valid_enum_value(rules: list):
    for entry in rules:
        claim = entry["claim"]
        assert claim["layer"] in VALID_SUT_LAYERS, f"{entry['rule_id']}: invalid layer"
        assert claim["operation"] in VALID_OPERATIONS, f"{entry['rule_id']}: invalid operation"


def test_every_seed_selector_layer_and_fact_kind_is_a_valid_enum_value(rules: list):
    for entry in rules:
        for selector in entry.get("seed_selectors", []):
            for layer in selector["layers"]:
                assert layer in VALID_SUT_LAYERS, f"{entry['rule_id']}: invalid layer {layer!r}"
            for fact_kind in selector["fact_kinds"]:
                assert fact_kind in VALID_FACT_KINDS, (
                    f"{entry['rule_id']}: invalid fact_kind {fact_kind!r}"
                )


# --------------------------------------------------------------------------
# uniqueness
# --------------------------------------------------------------------------


def test_rule_ids_are_unique(rules: list):
    ids = [entry["rule_id"] for entry in rules]
    assert len(ids) == len(set(ids)), "duplicate rule_id in reference-selection-rules.yaml"


def test_layer_operation_claims_are_unique(rules: list):
    claims = [(entry["claim"]["layer"], entry["claim"]["operation"]) for entry in rules]
    assert len(claims) == len(set(claims)), "duplicate (layer, operation) claim"


# --------------------------------------------------------------------------
# completeness: all 77 (layer, operation) pairs present (Decision #2)
# --------------------------------------------------------------------------


def test_exactly_77_rules_present(rules: list):
    assert len(rules) == 77


def test_all_77_layer_operation_pairs_are_covered(rules: list):
    claims = {(entry["claim"]["layer"], entry["claim"]["operation"]) for entry in rules}
    assert claims == ALL_LAYER_OPERATION_PAIRS


def test_no_pair_is_implicitly_expanded_to_all_facts_of_the_layer(rules: list):
    # Decision #2: a supported claim's seed_selectors is always an explicit, non-empty
    # {layers, fact_kinds} list -- never an implicit "select everything" sentinel.
    for entry in rules:
        for selector in entry.get("seed_selectors", []):
            assert selector["fact_kinds"], f"{entry['rule_id']}: empty fact_kinds selector"


# --------------------------------------------------------------------------
# spot-checks against the plan's own worked examples (Technical Details)
# --------------------------------------------------------------------------


def test_architecture_create_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["architecture-create"]
    assert entry["claim"] == {"layer": "architecture", "operation": "create"}
    assert entry["seed_selectors"] == [
        {
            "layers": ["architecture"],
            "fact_kinds": ["component", "port", "interface", "data-type", "connector"],
        }
    ]


def test_implementation_generate_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["implementation-generate"]
    assert entry["claim"] == {"layer": "implementation", "operation": "generate"}
    assert entry["seed_selectors"] == [
        {
            "layers": ["requirements", "architecture", "behavior", "implementation"],
            "fact_kinds": ["requirement", "component", "contract", "behavior-state"],
        }
    ]


def test_traceability_build_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["traceability-build"]
    assert entry["claim"] == {"layer": "traceability", "operation": "build"}
    assert entry["unsupported"] == {
        "reason": "no reference fact kind corresponds to building the traceability layer"
    }


# --------------------------------------------------------------------------
# configuration layer: no fact kind exists for it in vocabulary.yaml v0.2.0 -- every operation
# must be unsupported.
# --------------------------------------------------------------------------


def test_every_configuration_claim_is_unsupported(rules: list):
    configuration_entries = [entry for entry in rules if entry["claim"]["layer"] == "configuration"]
    assert len(configuration_entries) == 11
    for entry in configuration_entries:
        assert "unsupported" in entry, f"{entry['rule_id']}: expected unsupported"
