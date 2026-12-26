"""Tests for `tools/assessment/schemas/reference-fact-manifest.schema.json` (Task 2).

Per the plan's Technical Details: a reference-fact manifest carries
`reference_id`, `version`, `facts[]` (`canonical_id`, `layer`, `fact_kind`,
`fact_role`, `source: {path, selectors: [...]}`, `content_digest`,
`dependencies`, `selectable`, `tags`), and `suite_variants[]` (`variant_id`,
`input_class`, `source: {path, selectors: [...]}`, `transformation`,
`expected_outcome`, `related_facts`).

This schema validates **shape only** -- uniqueness, dependency/related-fact
resolution, strict RFC 6901 selector resolution, digest correctness, sort
order, and canonical-id grammar are builder/conformance checks (Tasks 3-4),
not schema-level. `fact_role`, `fact_kind`, and `variant_expected_outcome`
are Task 1's vocabulary additions -- this schema `$ref`s into them, so an
unknown value must fail via the vocabulary's `enum`, never a locally
restated `enum` (per the schema-conventions meta-test).
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "reference-fact-manifest"

VALID_DIGEST = "sha256:" + "a" * 64


def _minimal_valid_fact() -> dict:
    return {
        "canonical_id": "requirements:requirement:REQ-EPB-001",
        "layer": "requirements",
        "fact_kind": "requirement",
        "fact_role": "input",
        "source": {
            "path": "reference/epb/canonical/requirements.yaml",
            "selectors": ["/requirements/0"],
        },
        "content_digest": VALID_DIGEST,
        "selectable": True,
    }


def _minimal_valid_suite_variant() -> dict:
    return {
        "variant_id": "normal-1",
        "input_class": "normal",
        "source": {
            "path": "reference/epb/suite/normal/manifest.yaml",
            "selectors": ["/variants/0"],
        },
        "transformation": "none",
        "expected_outcome": "semantic-equivalence",
        "related_facts": ["requirements:requirement:REQ-EPB-001"],
    }


def _minimal_valid_manifest() -> dict:
    return {
        "reference_id": "epb",
        "version": "1.0.0",
        "facts": [_minimal_valid_fact()],
        "suite_variants": [_minimal_valid_suite_variant()],
    }


def _validate(manifest: dict):
    return schema.validate_data(manifest, SCHEMA_NAME, source_label="<test fact manifest>")


# --------------------------------------------------------------------------
# Minimal valid manifest
# --------------------------------------------------------------------------


def test_minimal_valid_manifest_passes():
    result = _validate(_minimal_valid_manifest())
    assert result.ok, result.format_report()


def test_valid_manifest_with_optional_fact_fields_passes():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["dependencies"] = []
    manifest["facts"][0]["tags"] = ["reqs"]
    result = _validate(manifest)
    assert result.ok, result.format_report()


def test_valid_expected_output_fact_with_dependencies_passes():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"].append(
        {
            "canonical_id": "requirements:trace-link:REQ-EPB-001->arch:comp",
            "layer": "requirements",
            "fact_kind": "trace-link",
            "fact_role": "expected-output",
            "source": {
                "path": "reference/epb/expected/expected_traceability.yaml",
                "selectors": ["/links/0"],
            },
            "content_digest": VALID_DIGEST,
            "dependencies": ["requirements:requirement:REQ-EPB-001"],
            "selectable": False,
        }
    )
    result = _validate(manifest)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required top-level fields
# --------------------------------------------------------------------------


def test_missing_reference_id_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["reference_id"]
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_version_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["version"]
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_facts_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"]
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_suite_variants_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"]
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_empty_facts_and_suite_variants_arrays_pass():
    """The schema does not require at least one fact/variant -- exact
    per-collection counts are the builder's/coverage tests' job (Task 3),
    not a schema-level minItems constraint."""
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"] = []
    manifest["suite_variants"] = []
    result = _validate(manifest)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# facts[]: required fields
# --------------------------------------------------------------------------


def test_fact_missing_canonical_id_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["canonical_id"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_layer_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["layer"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_fact_kind_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["fact_kind"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_fact_role_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["fact_role"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_source_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["source"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_content_digest_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["content_digest"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_missing_selectable_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["selectable"]
    result = _validate(manifest)
    assert not result.ok


# --------------------------------------------------------------------------
# facts[].source: path + non-empty selectors (RFC 6901 pointers or ARXML
# entity locators -- opaque non-empty strings at the schema level either way)
# --------------------------------------------------------------------------


def test_fact_source_missing_selectors_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["source"]["selectors"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_source_empty_selectors_fails_min_items():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["source"]["selectors"] = []
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


def test_fact_source_missing_path_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["facts"][0]["source"]["path"]
    result = _validate(manifest)
    assert not result.ok


def test_fact_source_extra_property_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["source"]["bogus"] = "nope"
    result = _validate(manifest)
    assert not result.ok


# --------------------------------------------------------------------------
# Unknown vocabulary values fail (via $ref into Task 1's new vocabulary
# entries) -- proves the schema correctly $refs fact_role/fact_kind/
# variant_expected_outcome rather than restating an enum locally
# --------------------------------------------------------------------------


def test_fact_unknown_fact_role_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["fact_role"] = "not-a-real-role"
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_fact_unknown_fact_kind_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["fact_kind"] = "not-a-real-kind"
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_fact_unknown_layer_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["layer"] = "not-a-real-layer"
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_suite_variant_unknown_expected_outcome_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["suite_variants"][0]["expected_outcome"] = "not-a-real-outcome"
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_suite_variant_unknown_input_class_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["suite_variants"][0]["input_class"] = "not-a-real-class"
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# content_digest: must match ^sha256:[0-9a-f]{64}$
# --------------------------------------------------------------------------


def test_fact_malformed_content_digest_wrong_prefix_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["content_digest"] = "md5:" + "a" * 32
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_fact_malformed_content_digest_too_short_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["content_digest"] = "sha256:" + "a" * 10
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_fact_malformed_content_digest_uppercase_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["content_digest"] = "sha256:" + "A" * 64
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# suite_variants[]: required fields
# --------------------------------------------------------------------------


def test_suite_variant_missing_variant_id_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["variant_id"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_missing_input_class_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["input_class"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_missing_source_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["source"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_missing_transformation_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["transformation"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_missing_expected_outcome_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["expected_outcome"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_missing_related_facts_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    del manifest["suite_variants"][0]["related_facts"]
    result = _validate(manifest)
    assert not result.ok


def test_suite_variant_empty_related_facts_passes():
    """`related_facts` may be empty at the schema level -- "every entry
    resolves" (design decision 5) is vacuously true for zero entries and is
    a builder/conformance check anyway, never a schema-level minItems."""
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["suite_variants"][0]["related_facts"] = []
    result = _validate(manifest)
    assert result.ok, result.format_report()


def test_suite_variant_source_empty_selectors_fails_min_items():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["suite_variants"][0]["source"]["selectors"] = []
    result = _validate(manifest)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# No SUT-native-identity-mapping field: the methodology's hard constraint
# (Context section) -- such a field is rejected the same as any other extra
# property, since this schema simply never declares one.
# --------------------------------------------------------------------------


def test_sut_native_identity_mapping_field_is_rejected_as_unknown_property():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["sut_native_id"] = "Whatever::The::Sut::Calls::It"
    result = _validate(manifest)
    assert not result.ok


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false, everywhere
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["bogus"] = "nope"
    result = _validate(manifest)
    assert not result.ok


def test_extra_property_on_fact_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["facts"][0]["bogus"] = "nope"
    result = _validate(manifest)
    assert not result.ok


def test_extra_property_on_suite_variant_fails():
    manifest = copy.deepcopy(_minimal_valid_manifest())
    manifest["suite_variants"][0]["bogus"] = "nope"
    result = _validate(manifest)
    assert not result.ok
