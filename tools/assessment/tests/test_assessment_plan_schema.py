"""Tests for `tools/assessment/schemas/assessment-plan.schema.json` (M2c2 Task 2).

The one normative, frozen external artifact contract. Top-level `required`: `scope_ref`,
`reference_ref`, `reference_input_ref`, `planning_basis`, `test_cases`, `assessability_findings`,
`coverage_gaps`. No plan-level timestamp field. `test_cases[]` layers a stricter local shape onto
`test-case.schema.json` requiring `variant_ref`/`path_ref`; `assessability_findings[]` are
`finding.schema.json`-shaped; `coverage_gaps[]` is a `oneOf` over the five documented gap kinds
using `variant_ref`/`path_ref` naming (never `variant_id`/`path_id`).

This schema validates SHAPE ONLY -- the manifest/payload binding and semantic cross-document
integrity checks are `assessment_package_builder.py` invariants (later tasks), never schema-level.
"""

from __future__ import annotations

import copy

import pytest

from tools.assessment import schema

SCHEMA_NAME = "assessment-plan"

VALID_DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64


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
        "variant_ref": "var-normal-1",
        "path_ref": "cli-generate",
    }


def _minimal_valid_finding() -> dict:
    return {
        "id": "finding-1",
        "finding_category": "assessability",
        "finding_status": "open",
        "affected_scope": [{"layer": "architecture", "operation": "generate"}],
        "source_refs": [{"ref_kind": "applicability-rule", "ref": "rule-1"}],
        "description": "Missing mandatory profile data for this claim.",
        "detected_by": "assessment_package_builder",
        "detected_at": "2026-07-27T00:00:00Z",
    }


def _minimal_valid_coverage_gap() -> dict:
    return {
        "kind": "no-reference-facts",
        "detail": "No reference facts of any kind selected for this claim.",
        "layer": "architecture",
        "operation": "generate",
    }


def _minimal_valid_plan() -> dict:
    return {
        "scope_ref": {
            "profile_id": "profile-1",
            "layers": ["architecture"],
            "per_layer_operations": {"architecture": ["generate"]},
        },
        "reference_ref": {"reference_id": "widget", "version": "1.0.0"},
        "reference_input_ref": {
            "manifest_content_hash": VALID_DIGEST,
            "payload_content_hash": OTHER_DIGEST,
        },
        "planning_basis": {
            "layers_in_scope": ["architecture"],
            "per_layer_operations": {"architecture": ["generate"]},
            "generation_rules": {
                "id": "test-generation-rules",
                "version": "0.1.0",
                "content_hash": VALID_DIGEST,
            },
            "applicability_matrix": {
                "id": "applicability-matrix",
                "version": "0.1.0",
                "content_hash": OTHER_DIGEST,
            },
        },
        "test_cases": [_minimal_valid_test_case()],
        "assessability_findings": [_minimal_valid_finding()],
        "coverage_gaps": [_minimal_valid_coverage_gap()],
    }


def _validate(plan: dict):
    return schema.validate_data(plan, SCHEMA_NAME, source_label="<test assessment-plan>")


# --------------------------------------------------------------------------
# Minimal + full-featured instance round-trips
# --------------------------------------------------------------------------


def test_minimal_valid_plan_passes():
    result = _validate(_minimal_valid_plan())
    assert result.ok, result.format_report()


def test_plan_with_empty_test_cases_findings_and_gaps_passes():
    plan = _minimal_valid_plan()
    plan["test_cases"] = []
    plan["assessability_findings"] = []
    plan["coverage_gaps"] = []
    result = _validate(plan)
    assert result.ok, result.format_report()


def test_full_featured_plan_with_multiple_gap_kinds_passes():
    plan = copy.deepcopy(_minimal_valid_plan())
    plan["coverage_gaps"] = [
        {
            "kind": "no-reference-facts",
            "detail": "No reference facts of any kind selected.",
            "layer": "architecture",
            "operation": "generate",
        },
        {
            "kind": "unlinkable-variant",
            "detail": "Variant could not be linked to any invocable path.",
            "variant_ref": "var-edge-2",
            "input_class": "negative",
        },
        {
            "kind": "unsupported-input-class",
            "detail": "Input class not supported for this manifest/RPC combination.",
            "variant_ref": "var-invalid-3",
            "input_class": "adversarial",
        },
        {
            "kind": "unsupported-operation-class",
            "detail": "Operation class not supported for this claim.",
            "layer": "requirements",
            "operation": "validate",
            "use_case_ref": "uc-req-validate",
            "variant_ref": "var-normal-4",
            "input_class": "normal",
            "path_ref": "cli-validate",
        },
        {
            "kind": "no-deterministic-check",
            "detail": "No deterministic check available for this claim.",
            "layer": "requirements",
            "operation": "validate",
            "use_case_ref": "uc-req-validate",
            "variant_ref": "var-normal-5",
            "input_class": "normal",
            "path_ref": "cli-validate-2",
        },
    ]
    result = _validate(plan)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Top-level required fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field_name",
    [
        "scope_ref",
        "reference_ref",
        "reference_input_ref",
        "planning_basis",
        "test_cases",
        "assessability_findings",
        "coverage_gaps",
    ],
)
def test_plan_rejects_missing_required_top_level_field(field_name):
    plan = _minimal_valid_plan()
    del plan[field_name]
    result = _validate(plan)
    assert not result.ok


def test_plan_rejects_extra_top_level_property():
    plan = _minimal_valid_plan()
    plan["bogus"] = "nope"
    result = _validate(plan)
    assert not result.ok


# --------------------------------------------------------------------------
# test_cases[]: requires variant_ref/path_ref (stricter than the base
# test-case.schema.json, which treats both as optional)
# --------------------------------------------------------------------------


def test_test_case_entry_missing_variant_ref_is_rejected():
    plan = _minimal_valid_plan()
    del plan["test_cases"][0]["variant_ref"]
    result = _validate(plan)
    assert not result.ok


def test_test_case_entry_missing_path_ref_is_rejected():
    plan = _minimal_valid_plan()
    del plan["test_cases"][0]["path_ref"]
    result = _validate(plan)
    assert not result.ok


def test_test_case_entry_missing_base_required_field_is_rejected():
    plan = _minimal_valid_plan()
    del plan["test_cases"][0]["use_case_ref"]
    result = _validate(plan)
    assert not result.ok


def test_test_case_entry_with_extra_property_is_rejected():
    plan = _minimal_valid_plan()
    plan["test_cases"][0]["bogus"] = "nope"
    result = _validate(plan)
    assert not result.ok


# --------------------------------------------------------------------------
# assessability_findings[]: finding.schema.json's required set
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field_name",
    [
        "id",
        "finding_category",
        "finding_status",
        "affected_scope",
        "source_refs",
        "description",
        "detected_by",
        "detected_at",
    ],
)
def test_assessability_finding_entry_missing_required_field_is_rejected(field_name):
    plan = _minimal_valid_plan()
    del plan["assessability_findings"][0][field_name]
    result = _validate(plan)
    assert not result.ok


# --------------------------------------------------------------------------
# coverage_gaps[]: oneOf over the five documented kinds, each with its own
# exact required-field set; a mismatched combination is rejected.
# --------------------------------------------------------------------------


def test_coverage_gap_no_reference_facts_missing_layer_is_rejected():
    plan = _minimal_valid_plan()
    del plan["coverage_gaps"][0]["layer"]
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_unlinkable_variant_requires_variant_ref_and_input_class():
    plan = _minimal_valid_plan()
    plan["coverage_gaps"] = [
        {
            "kind": "unlinkable-variant",
            "detail": "Variant could not be linked.",
            "variant_ref": "var-1",
            "input_class": "negative",
        }
    ]
    result = _validate(plan)
    assert result.ok, result.format_report()

    del plan["coverage_gaps"][0]["variant_ref"]
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_unsupported_operation_class_requires_all_eight_fields():
    plan = _minimal_valid_plan()
    plan["coverage_gaps"] = [
        {
            "kind": "unsupported-operation-class",
            "detail": "Not supported.",
            "layer": "requirements",
            "operation": "validate",
            "use_case_ref": "uc-req-validate",
            "variant_ref": "var-1",
            "input_class": "normal",
            "path_ref": "cli-validate",
        }
    ]
    result = _validate(plan)
    assert result.ok, result.format_report()

    del plan["coverage_gaps"][0]["path_ref"]
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_no_deterministic_check_requires_all_eight_fields():
    plan = _minimal_valid_plan()
    plan["coverage_gaps"] = [
        {
            "kind": "no-deterministic-check",
            "detail": "No check available.",
            "layer": "requirements",
            "operation": "validate",
            "use_case_ref": "uc-req-validate",
            "variant_ref": "var-1",
            "input_class": "normal",
            "path_ref": "cli-validate",
        }
    ]
    result = _validate(plan)
    assert result.ok, result.format_report()

    del plan["coverage_gaps"][0]["use_case_ref"]
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_mismatched_kind_and_shape_combination_is_rejected():
    """A `kind: no-reference-facts` gap carrying `unlinkable-variant`'s shape (variant_ref/
    input_class instead of layer/operation) matches no branch of the oneOf."""
    plan = _minimal_valid_plan()
    plan["coverage_gaps"] = [
        {
            "kind": "no-reference-facts",
            "detail": "Wrong shape for this kind.",
            "variant_ref": "var-1",
            "input_class": "negative",
        }
    ]
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_unknown_kind_is_rejected():
    plan = _minimal_valid_plan()
    plan["coverage_gaps"][0]["kind"] = "not-a-real-kind"
    result = _validate(plan)
    assert not result.ok


def test_coverage_gap_variant_id_naming_is_rejected():
    """External naming is variant_ref/path_ref, never variant_id/path_id."""
    plan = _minimal_valid_plan()
    plan["coverage_gaps"] = [
        {
            "kind": "unlinkable-variant",
            "detail": "Variant could not be linked.",
            "variant_id": "var-1",
            "input_class": "negative",
        }
    ]
    result = _validate(plan)
    assert not result.ok


# --------------------------------------------------------------------------
# reference_input_ref: required, sha256:<64 hex>-patterned hashes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field_name", ["manifest_content_hash", "payload_content_hash"])
def test_reference_input_ref_missing_field_is_rejected(field_name):
    plan = _minimal_valid_plan()
    del plan["reference_input_ref"][field_name]
    result = _validate(plan)
    assert not result.ok


@pytest.mark.parametrize(
    "malformed_hash",
    ["md5:" + "a" * 32, "sha256:" + "g" * 64, "sha256:" + "a" * 63, "not-a-hash"],
)
def test_reference_input_ref_rejects_malformed_hash(malformed_hash):
    plan = _minimal_valid_plan()
    plan["reference_input_ref"]["manifest_content_hash"] = malformed_hash
    result = _validate(plan)
    assert not result.ok


# --------------------------------------------------------------------------
# No plan-root wall-clock/timestamp field (byte-stability guard, scoped to
# the plan root only -- assessability_findings[].detected_at is unaffected).
# --------------------------------------------------------------------------


def test_plan_root_schema_declares_no_date_time_formatted_property():
    plan_schema = schema.load_schema(SCHEMA_NAME)
    for prop_name, prop_schema in plan_schema.get("properties", {}).items():
        assert prop_schema.get("format") != "date-time", (
            f"plan-root property {prop_name!r} must not be a wall-clock/timestamp field"
        )


def test_plan_root_rejects_generated_at_property():
    plan = _minimal_valid_plan()
    plan["generated_at"] = "2026-07-27T00:00:00Z"
    result = _validate(plan)
    assert not result.ok


def test_assessability_finding_detected_at_is_unaffected_by_plan_root_guard():
    """The plan-root byte-stability guard does not forbid `detected_at` inside each
    `assessability_findings[]` entry -- it is a caller-frozen attribution value, not a wall-clock
    read, and `finding.schema.json` already requires it."""
    plan = _minimal_valid_plan()
    result = _validate(plan)
    assert result.ok, result.format_report()
    assert "detected_at" in plan["assessability_findings"][0]


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false throughout
# --------------------------------------------------------------------------


def test_scope_ref_rejects_extra_property():
    plan = _minimal_valid_plan()
    plan["scope_ref"]["bogus"] = "nope"
    result = _validate(plan)
    assert not result.ok


def test_planning_basis_rejects_extra_property():
    plan = _minimal_valid_plan()
    plan["planning_basis"]["bogus"] = "nope"
    result = _validate(plan)
    assert not result.ok


def test_reference_ref_rejects_extra_property():
    plan = _minimal_valid_plan()
    plan["reference_ref"]["bogus"] = "nope"
    result = _validate(plan)
    assert not result.ok


def test_deepcopy_of_minimal_plan_still_passes():
    plan = copy.deepcopy(_minimal_valid_plan())
    result = _validate(plan)
    assert result.ok, result.format_report()
