"""Tests for `tools/assessment/catalog/test-generation-rules.yaml`.

Structural-only, mirroring `test_reference_selection_rules.py`'s shape: catalog header, per-entry
shape (`rule_id`/`operation`/`input_class` + exactly one of a supported body/`unsupported`), valid
vocabulary enum values throughout, unique `rule_id`s and `(operation, input_class)` pairs, and
**complete coverage of all 44 `(operation, input_class)` pairs** (11 `operation` members x 4
`input_class` members, R10) -- no missing/duplicate/orphan pair. Every supported row's
`operator_actions` must be non-empty and carry >=1 `{path_*}` placeholder (R7); `required_evidence`
must be non-empty and every entry a valid `evidence_kind`; `unexpected_entity_policy` must be an
explicitly assigned valid enum value (no silent default, per "Reference preparation and transfer
into the SUT" in `docs/assessment-methodology.md`); `identity_mapping_rule` and `outcome_check` must
be non-empty. Every `unsupported` row must carry a non-empty `reason`. This module makes no
planning-behavior assertions -- those are `assessment_planner.py`'s unit/integration tests
(Tasks 2-7).
"""

from __future__ import annotations

import pytest

from tools.assessment import catalog_loader
from tools.assessment.tests._vocabulary_snapshot import (
    ALL_OPERATION_INPUT_CLASS_PAIRS,
    VALID_INPUT_CLASSES,
    VALID_OPERATIONS,
)

VALID_EVIDENCE_KINDS = {
    "command-output",
    "log",
    "screenshot",
    "exported-artifact",
    "report",
    "hash-manifest",
    "note",
}

VALID_UNEXPECTED_ENTITY_POLICIES = {
    "forbid",
    "allow-listed",
    "report-only",
}


@pytest.fixture(scope="module")
def rules_catalog() -> dict:
    return catalog_loader.load_test_generation_rules()


@pytest.fixture(scope="module")
def rules(rules_catalog: dict) -> list:
    return rules_catalog["rules"]


@pytest.fixture(scope="module")
def supported_rules(rules: list) -> list:
    return [entry for entry in rules if "unsupported" not in entry]


@pytest.fixture(scope="module")
def unsupported_rules(rules: list) -> list:
    return [entry for entry in rules if "unsupported" in entry]


# --------------------------------------------------------------------------
# catalog header
# --------------------------------------------------------------------------


def test_test_generation_rules_file_exists():
    assert catalog_loader.TEST_GENERATION_RULES_PATH.is_file()


def test_test_generation_rules_parses_as_yaml(rules_catalog: dict):
    assert isinstance(rules_catalog, dict)


def test_test_generation_rules_has_catalog_header(rules_catalog: dict):
    assert "catalog" in rules_catalog
    catalog = rules_catalog["catalog"]
    assert catalog["id"] == "test-generation-rules"
    assert isinstance(catalog["version"], str)
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


# --------------------------------------------------------------------------
# per-entry shape
# --------------------------------------------------------------------------


def test_every_rule_has_rule_id_operation_and_input_class(rules: list):
    for entry in rules:
        assert isinstance(entry.get("rule_id"), str) and entry["rule_id"]
        assert isinstance(entry.get("operation"), str) and entry["operation"]
        assert isinstance(entry.get("input_class"), str) and entry["input_class"]


def test_every_rule_has_exactly_one_of_supported_body_or_unsupported(rules: list):
    supported_fields = {
        "operator_actions",
        "control_points",
        "required_evidence",
        "unexpected_entity_policy",
        "identity_mapping_rule",
        "outcome_check",
    }
    for entry in rules:
        has_any_supported_field = bool(supported_fields & entry.keys())
        has_unsupported = "unsupported" in entry
        assert has_any_supported_field != has_unsupported, (
            f"{entry['rule_id']}: must carry exactly one of a supported body/unsupported"
        )
        if has_any_supported_field:
            # A supported row carries every one of the fields, not a partial subset.
            missing = supported_fields - entry.keys()
            assert not missing, f"{entry['rule_id']}: supported row missing fields {missing}"


def test_every_unsupported_entry_has_a_non_empty_reason(unsupported_rules: list):
    for entry in unsupported_rules:
        reason = entry["unsupported"].get("reason")
        assert isinstance(reason, str) and reason.strip(), (
            f"{entry['rule_id']}: unsupported entry missing a non-empty reason"
        )


# --------------------------------------------------------------------------
# supported-row field validity
# --------------------------------------------------------------------------


def test_every_supported_operator_actions_is_non_empty_and_carries_a_path_placeholder(
    supported_rules: list,
):
    for entry in supported_rules:
        actions = entry["operator_actions"]
        assert isinstance(actions, list) and actions, f"{entry['rule_id']}: empty operator_actions"
        assert all(isinstance(a, str) and a for a in actions), (
            f"{entry['rule_id']}: operator_actions must be non-empty strings"
        )
        assert any("{path_" in a for a in actions), (
            f"{entry['rule_id']}: operator_actions template carries no {{path_*}} placeholder (R7)"
        )


def test_every_supported_control_points_is_non_empty(supported_rules: list):
    for entry in supported_rules:
        control_points = entry["control_points"]
        assert isinstance(control_points, list) and control_points, (
            f"{entry['rule_id']}: empty control_points"
        )
        assert all(isinstance(c, str) and c for c in control_points)


def test_every_supported_required_evidence_is_non_empty_and_valid(supported_rules: list):
    for entry in supported_rules:
        required_evidence = entry["required_evidence"]
        assert isinstance(required_evidence, list) and required_evidence, (
            f"{entry['rule_id']}: empty required_evidence"
        )
        for kind in required_evidence:
            assert kind in VALID_EVIDENCE_KINDS, (
                f"{entry['rule_id']}: invalid evidence_kind {kind!r}"
            )


def test_every_supported_unexpected_entity_policy_is_explicitly_a_valid_enum_value(
    supported_rules: list,
):
    for entry in supported_rules:
        policy = entry["unexpected_entity_policy"]
        assert policy in VALID_UNEXPECTED_ENTITY_POLICIES, (
            f"{entry['rule_id']}: invalid/missing unexpected_entity_policy {policy!r} -- the "
            "methodology gives no default, so every supported row must explicitly assign one"
        )


def test_every_supported_identity_mapping_rule_is_non_empty(supported_rules: list):
    for entry in supported_rules:
        rule = entry["identity_mapping_rule"]
        assert isinstance(rule, str) and rule.strip(), (
            f"{entry['rule_id']}: empty identity_mapping_rule"
        )


def test_every_supported_outcome_check_is_non_empty(supported_rules: list):
    for entry in supported_rules:
        outcome_check = entry["outcome_check"]
        assert isinstance(outcome_check, str) and outcome_check.strip(), (
            f"{entry['rule_id']}: empty outcome_check"
        )


# --------------------------------------------------------------------------
# valid enum values throughout
# --------------------------------------------------------------------------


def test_every_operation_and_input_class_is_a_valid_enum_value(rules: list):
    for entry in rules:
        assert entry["operation"] in VALID_OPERATIONS, f"{entry['rule_id']}: invalid operation"
        assert entry["input_class"] in VALID_INPUT_CLASSES, (
            f"{entry['rule_id']}: invalid input_class"
        )


# --------------------------------------------------------------------------
# uniqueness
# --------------------------------------------------------------------------


def test_rule_ids_are_unique(rules: list):
    ids = [entry["rule_id"] for entry in rules]
    assert len(ids) == len(set(ids)), "duplicate rule_id in test-generation-rules.yaml"


def test_operation_input_class_pairs_are_unique(rules: list):
    pairs = [(entry["operation"], entry["input_class"]) for entry in rules]
    assert len(pairs) == len(set(pairs)), "duplicate (operation, input_class) pair"


# --------------------------------------------------------------------------
# completeness: all 44 (operation, input_class) pairs present exactly once (R10)
# --------------------------------------------------------------------------


def test_exactly_44_rules_present(rules: list):
    assert len(rules) == 44


def test_all_44_operation_input_class_pairs_are_covered(rules: list):
    pairs = {(entry["operation"], entry["input_class"]) for entry in rules}
    assert pairs == ALL_OPERATION_INPUT_CLASS_PAIRS


# --------------------------------------------------------------------------
# no adversarial fabrication: every adversarial row is unsupported (plan's "no adversarial
# fabrication" property, and tools/harness/suite.py's own "deferred to v2" precedent)
# --------------------------------------------------------------------------


def test_every_adversarial_row_is_unsupported(rules: list):
    adversarial_entries = [entry for entry in rules if entry["input_class"] == "adversarial"]
    assert len(adversarial_entries) == 11
    for entry in adversarial_entries:
        assert "unsupported" in entry, f"{entry['rule_id']}: expected adversarial to be unsupported"


# --------------------------------------------------------------------------
# spot-check against the plan's own worked examples (Technical Details)
# --------------------------------------------------------------------------


def test_generate_normal_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["generate-normal"]
    assert entry["operation"] == "generate"
    assert entry["input_class"] == "normal"
    assert entry["unexpected_entity_policy"] == "forbid"
    assert entry["identity_mapping_rule"] == "canonical-with-developer-mapping"
    assert "semantically equivalent to the reference oracle" in entry["outcome_check"]


def test_edit_negative_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["edit-negative"]
    assert entry["operation"] == "edit"
    assert entry["input_class"] == "negative"
    assert entry["unexpected_entity_policy"] == "report-only"
    assert entry["required_evidence"] == ["command-output", "log"]


def test_recovery_mutation_matches_the_plans_worked_example(rules: list):
    by_id = {entry["rule_id"]: entry for entry in rules}
    entry = by_id["recovery-mutation"]
    assert entry["operation"] == "recovery"
    assert entry["input_class"] == "mutation"
    assert entry["unsupported"] == {
        "reason": "recovery yields no golden-reference differential test in M2c1 scope"
    }
