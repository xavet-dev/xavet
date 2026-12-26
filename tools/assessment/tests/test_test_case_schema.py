"""Tests for `tools/assessment/schemas/test-case.schema.json` (Task 9).

Per the plan's Technical Details: a test case carries id/title, `use_case_ref`,
`input_class`, scope `{layer, operation}` matching an operation claim,
`criteria`/`gates` refs, preconditions, selected reference facts (opaque
strings here), developer-instruction ref, operator actions, control points,
expected results, deterministic checks, identity-mapping rule,
`unexpected_entity_policy`, and required evidence -- and deliberately no
verdict fields (verdicts live on `operator-checkpoint`/`gate-observation`
records, Task 10).

IMPORTANT SCOPE NOTE (carried from the plan's Task 9 checkbox): `gates` refs
are validated in Part A ONLY as `gate_id`-enum-shaped strings (`G0`..`G5`).
`gates.yaml` does not exist until Task 11 -- later in the task order than
this schema -- so existence of a `gates` ref against `gates.yaml` is NOT
checked here, in the schema, or in any test in this module. Do not read any
assertion below as covering gate-ref existence; only `criteria` refs get a
code-level existence check, against `criteria.yaml`, which already exists
(Task 2).
"""

from __future__ import annotations

import copy

from tools.assessment import catalog_loader, schema

SCHEMA_NAME = "test-case"


def _minimal_valid_test_case() -> dict:
    return {
        "id": "tc-arch-generate-normal-1",
        "title": "Generate ARXML from a normal reference project",
        "use_case_ref": "uc-arch-edit",
        "input_class": "normal",
        "scope": {"layer": "architecture", "operation": "generate"},
        "criteria": ["D1.4"],
        "developer_instructions_ref": "docs/dev/generate-arxml.md",
        "operator_actions": ["Run the documented CLI generate command."],
        "control_points": ["Compare generated ARXML against the golden reference."],
        "expected_results": ["Generated ARXML is semantically equivalent to the reference."],
        "deterministic_checks": ["arxml-typed-graph-diff"],
        "identity_mapping_rule": "Exact reference identifiers required.",
        "unexpected_entity_policy": "forbid",
        "required_evidence": ["command-output", "exported-artifact"],
    }


def _validate(test_case: dict):
    return schema.validate_data(test_case, SCHEMA_NAME, source_label="<test test-case>")


# --------------------------------------------------------------------------
# Minimal valid test case
# --------------------------------------------------------------------------


def test_minimal_valid_test_case_passes():
    result = _validate(_minimal_valid_test_case())
    assert result.ok, result.format_report()


def test_valid_test_case_with_gates_asil_and_authority_context_passes():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["gates"] = ["G0", "G4"]
    test_case["preconditions"] = ["Clean checkout of the reference project."]
    test_case["reference_facts"] = ["REQ-EPB-001"]
    test_case["asil_context"] = "QM"
    test_case["authority_context"] = "A3"
    result = _validate(test_case)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required: use_case_ref, input_class, scope {layer, operation}
# --------------------------------------------------------------------------


def test_missing_use_case_ref_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["use_case_ref"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_input_class_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["input_class"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_scope_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["scope"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_scope_missing_layer_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["scope"]["layer"]
    result = _validate(test_case)
    assert not result.ok


def test_scope_missing_operation_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["scope"]["operation"]
    result = _validate(test_case)
    assert not result.ok


# --------------------------------------------------------------------------
# Unknown vocabulary values fail (via $ref into vocabulary.yaml's enums)
# --------------------------------------------------------------------------


def test_unknown_unexpected_entity_policy_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["unexpected_entity_policy"] = "not-a-real-policy"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_input_class_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["input_class"] = "not-a-real-class"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_scope_layer_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["scope"]["layer"] = "not-a-real-layer"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_scope_operation_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["scope"]["operation"] = "not-a-real-operation"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_required_evidence_kind_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["required_evidence"] = ["not-a-real-kind"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_gate_id_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["gates"] = ["G99"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_asil_context_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["asil_context"] = "Z"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_authority_context_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["authority_context"] = "A99"
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Missing required evidence fails
# --------------------------------------------------------------------------


def test_missing_required_evidence_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["required_evidence"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_empty_required_evidence_array_fails_min_items():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["required_evidence"] = []
    result = _validate(test_case)
    assert not result.ok


# --------------------------------------------------------------------------
# criteria: non-empty strings, existence checked in code (not by schema)
# --------------------------------------------------------------------------


def test_missing_criteria_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    del test_case["criteria"]
    result = _validate(test_case)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_empty_criteria_array_fails_min_items():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["criteria"] = []
    result = _validate(test_case)
    assert not result.ok


def test_nonexistent_criterion_id_passes_schema_but_fails_code_level_check():
    """The schema only checks `criteria` entries are non-empty strings; a
    criterion id that does not exist in `criteria.yaml` is NOT a schema
    error -- it is caught by `catalog_loader.unknown_criterion_refs`, a
    code-level check, per the plan's Task 9 note."""
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["criteria"] = ["NOT-A-REAL-CRITERION-ID"]
    result = _validate(test_case)
    assert result.ok, result.format_report()

    unknown = catalog_loader.unknown_criterion_refs(test_case["criteria"])
    assert unknown == ["NOT-A-REAL-CRITERION-ID"]


def test_real_criterion_ids_pass_code_level_check():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["criteria"] = ["D1.4", "DQ-10"]
    result = _validate(test_case)
    assert result.ok, result.format_report()

    unknown = catalog_loader.unknown_criterion_refs(test_case["criteria"])
    assert unknown == []


# --------------------------------------------------------------------------
# gates: gate_id-enum-shaped strings only -- existence against gates.yaml is
# explicitly OUT OF SCOPE for Part A (gates.yaml lands in Task 11). This test
# documents that a "gate id" that is enum-shaped but does not (yet) name a
# real gate entry cannot even be constructed, since gate_id's enum is exactly
# {G0..G5} and gates.yaml (Task 11) is expected to define exactly those six --
# so there is nothing to existence-check here in Part A.
# --------------------------------------------------------------------------


def test_all_valid_gate_ids_pass():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["gates"] = ["G0", "G1", "G2", "G3", "G4", "G5"]
    result = _validate(test_case)
    assert result.ok, result.format_report()


def test_empty_gates_array_passes():
    """`gates` is optional and, when present, may be empty -- not every test
    case is a dependent test for a gate decision."""
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["gates"] = []
    result = _validate(test_case)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# No verdict fields: a stray verdict-shaped field is rejected as unknown,
# same as any other extra property (unevaluatedProperties: false) -- this
# schema simply never declares one.
# --------------------------------------------------------------------------


def test_verdict_field_is_rejected_as_unknown_property():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["verdict"] = "Pass"
    result = _validate(test_case)
    assert not result.ok


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["bogus"] = "nope"
    result = _validate(test_case)
    assert not result.ok


def test_extra_property_on_scope_fails():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["scope"]["bogus"] = "nope"
    result = _validate(test_case)
    assert not result.ok


# --------------------------------------------------------------------------
# variant_ref/path_ref (M2c2 Decision #2): optional non-empty strings, the external renaming of
# assessment_planner.py's internal variant_id/path_id fields. Every existing test-case fixture
# still validates unchanged (they simply omit these two optional properties).
# --------------------------------------------------------------------------


def test_variant_ref_and_path_ref_accepted_as_optional_non_empty_strings():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["variant_ref"] = "var-normal-1"
    test_case["path_ref"] = "cli-generate"
    result = _validate(test_case)
    assert result.ok, result.format_report()


def test_minimal_test_case_without_variant_ref_or_path_ref_still_validates():
    """Every existing test-case fixture/instance (which never sets these two new optional
    properties) must still validate unchanged."""
    result = _validate(_minimal_valid_test_case())
    assert result.ok, result.format_report()


def test_empty_variant_ref_fails_min_length():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["variant_ref"] = ""
    result = _validate(test_case)
    assert not result.ok


def test_empty_path_ref_fails_min_length():
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["path_ref"] = ""
    result = _validate(test_case)
    assert not result.ok


def test_unrelated_new_property_is_still_rejected():
    """variant_ref/path_ref are the only two new properties added -- an unrelated new property
    name is still rejected by unevaluatedProperties: false."""
    test_case = copy.deepcopy(_minimal_valid_test_case())
    test_case["variant_ref"] = "var-normal-1"
    test_case["path_ref"] = "cli-generate"
    test_case["totally_unrelated_property"] = "nope"
    result = _validate(test_case)
    assert not result.ok
