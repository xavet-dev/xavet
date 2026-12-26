"""Tests for `tools/assessment/schemas/sut-profile.schema.json` (Task 5).

Per the plan's Technical Details / Decision #1-3: use cases are first-class
(D0.4, including `prohibited_uses[]`), operation claims carry multiple named
paths, and `mandatory: true` requires `applicable: true` -- the one
contradiction cheap enough to express declaratively in the schema itself.
Every other absence/contradiction (empty `paths`, missing `use_case_refs`,
duplicate ids, dangling refs, ...) is deliberately *not* enforced here -- that
is `applicability.py`'s / `profile_invariants.py`'s job (Task 6), so a
mandatory operation whose only path is `optional-ai-assisted` must still pass
schema validation (it's a gate concern, not a schema concern).
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "sut-profile"


def _narrative(summary: str = "some narrative text") -> dict:
    return {"summary": summary}


def _minimal_valid_profile() -> dict:
    """One use case, one claimed layer/operation with a single
    `mandatory-no-llm` path, and a matching authority entry -- the smallest
    profile the schema should accept."""
    return {
        "profile_id": "profile-minimal",
        "sut_identity": {"name": "Example SUT"},
        "configuration_baseline": _narrative(),
        "system_boundary": _narrative(),
        "use_cases": [
            {
                "use_case_id": "uc-arch-edit",
                "title": "Edit architecture",
                "lifecycle_stage": "production",
                "users": ["architect"],
                "inputs": ["ARXML"],
                "outputs": ["ARXML"],
                "consequence_of_error": "Incorrect composition shipped downstream.",
                "target_asil": "QM",
                "prohibited_uses": [],
            }
        ],
        "authority_map": [
            {
                "use_case_ref": "uc-arch-edit",
                "layer": "architecture",
                "operation": "generate",
                "authority_level": "A3",
            }
        ],
        "ownership_map": _narrative(),
        "authoritative_sources": _narrative(),
        "ai_model_agent_boundary": _narrative(),
        "deterministic_validators": _narrative(),
        "failure_behavior_notes": _narrative(),
        "evidence_log_accessibility": _narrative(),
        "recovery_and_reproducibility": _narrative(),
        "identity_conventions": _narrative(),
        "licenses_and_dependencies": _narrative(),
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": True,
                        "mandatory": True,
                        "use_case_refs": ["uc-arch-edit"],
                        "instructions_ref": "docs/dev/generate-arxml.md",
                        "import_export_formats": ["ARXML"],
                        "unsupported_or_lossy_transformations": [],
                        "paths": [
                            {
                                "path_id": "cli-generate",
                                "path_class": "mandatory-no-llm",
                                "entrypoint": "arxml-gen --config ...",
                                "tool_ref": "arxml-gen v2.3",
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _validate(profile: dict):
    return schema.validate_data(profile, SCHEMA_NAME, source_label="<test profile>")


# --------------------------------------------------------------------------
# Minimal valid profile
# --------------------------------------------------------------------------


def test_minimal_valid_profile_passes():
    result = _validate(_minimal_valid_profile())
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# mandatory:true, applicable:false -- if/then contradiction, schema-level
# --------------------------------------------------------------------------


def test_mandatory_true_applicable_false_fails_schema_validation():
    profile = copy.deepcopy(_minimal_valid_profile())
    op = profile["layers"][0]["operations"][0]
    op["mandatory"] = True
    op["applicable"] = False
    result = _validate(profile)
    assert not result.ok, "mandatory:true + applicable:false must fail if/then"


def test_mandatory_true_applicable_true_passes():
    profile = copy.deepcopy(_minimal_valid_profile())
    op = profile["layers"][0]["operations"][0]
    op["mandatory"] = True
    op["applicable"] = True
    result = _validate(profile)
    assert result.ok, result.format_report()


def test_mandatory_false_applicable_false_passes():
    profile = copy.deepcopy(_minimal_valid_profile())
    op = profile["layers"][0]["operations"][0]
    op["mandatory"] = False
    op["applicable"] = False
    result = _validate(profile)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Mandatory operation, only an optional-ai-assisted path: schema still
# passes -- this is G0's territory (a gate concern), never a schema concern.
# --------------------------------------------------------------------------


def test_mandatory_operation_with_only_optional_ai_assisted_path_still_passes_schema():
    profile = copy.deepcopy(_minimal_valid_profile())
    op = profile["layers"][0]["operations"][0]
    op["mandatory"] = True
    op["applicable"] = True
    op["paths"] = [
        {
            "path_id": "chat-generate",
            "path_class": "optional-ai-assisted",
            "entrypoint": "chat: 'generate ARXML for ...'",
            "tool_ref": "assistant",
        }
    ]
    result = _validate(profile)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Structural requirements: use_cases / prohibited_uses
# --------------------------------------------------------------------------


def test_missing_use_cases_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    del profile["use_cases"]
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_empty_use_cases_array_fails_min_items():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["use_cases"] = []
    result = _validate(profile)
    assert not result.ok


def test_use_case_missing_prohibited_uses_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    del profile["use_cases"][0]["prohibited_uses"]
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_use_case_with_prohibited_uses_entries_passes():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["use_cases"][0]["prohibited_uses"] = [
        "Do not use to approve a release without independent review."
    ]
    result = _validate(profile)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Unknown vocabulary values fail (via $ref into vocabulary.yaml's enums)
# --------------------------------------------------------------------------


def test_unknown_sut_layer_value_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["layer"] = "not-a-real-layer"
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_path_class_value_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"][0]["path_class"] = "not-a-real-path-class"
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_asil_value_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["use_cases"][0]["target_asil"] = "Z"
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_operation_value_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["operation"] = "not-a-real-operation"
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_authority_level_value_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"][0]["authority_level"] = "A99"
    result = _validate(profile)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["bogus_extra_field"] = "nope"
    result = _validate(profile)
    assert not result.ok


def test_extra_property_on_operation_claim_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["bogus"] = "nope"
    result = _validate(profile)
    assert not result.ok


def test_extra_property_on_use_case_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["use_cases"][0]["bogus"] = "nope"
    result = _validate(profile)
    assert not result.ok


def test_extra_property_on_path_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"][0]["bogus"] = "nope"
    result = _validate(profile)
    assert not result.ok


def test_extra_property_on_authority_map_entry_fails():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"][0]["bogus"] = "nope"
    result = _validate(profile)
    assert not result.ok
