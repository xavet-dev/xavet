"""Tests for the two M2b2 schemas: `reference-input-payload.schema.json` (the safe, format-frozen
content) and `reference-input-manifest.schema.json` (the provenance-binding index).

Per the plan's Technical Details: the payload carries `reference_id`,
`version`, and `entries[]` (`canonical_id`, `layer`, `fact_kind`, `nodes`,
`content_digest`); the manifest carries `reference_id`, `version`,
`scope_ref`, `selection_rules_ref`, `source_manifest_ref`, `rpc_ref`,
`payload_ref`, `selected_facts[]`, `payload_entries[]`, `coverage_gaps[]` --
and **no** `held_back_oracle_facts`/`blocking_issues` property (oracles never
enter either artifact; a non-empty `blocking_issues` halts the build before a
manifest is produced).

Both schemas validate SHAPE ONLY -- digest recomputation, the
`selected_facts <-> payload_entries` bijection, and provenance verification
are `reference_input_builder.py` invariants (Tasks 2-3), never schema-level.
"""

from __future__ import annotations

import copy

import pytest

from tools.assessment import schema

PAYLOAD_SCHEMA_NAME = "reference-input-payload"
MANIFEST_SCHEMA_NAME = "reference-input-manifest"

VALID_DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64
THIRD_DIGEST = "sha256:" + "c" * 64


# --------------------------------------------------------------------------
# reference-input-payload.schema.json
# --------------------------------------------------------------------------


def _minimal_valid_payload_entry() -> dict:
    return {
        "canonical_id": "architecture:port:P1",
        "layer": "architecture",
        "fact_kind": "port",
        "nodes": [{"name": "P1"}],
        "content_digest": VALID_DIGEST,
    }


def _minimal_valid_payload() -> dict:
    return {
        "reference_id": "widget",
        "version": "1.0.0",
        "entries": [_minimal_valid_payload_entry()],
    }


def _validate_payload(instance: dict):
    return schema.validate_data(instance, PAYLOAD_SCHEMA_NAME, source_label="<test payload>")


def test_minimal_valid_payload_passes():
    result = _validate_payload(_minimal_valid_payload())
    assert result.ok, result.format_report()


def test_payload_with_empty_entries_passes():
    payload = _minimal_valid_payload()
    payload["entries"] = []
    result = _validate_payload(payload)
    assert result.ok, result.format_report()


@pytest.mark.parametrize("field_name", ["reference_id", "version", "entries"])
def test_payload_rejects_missing_required_top_level_field(field_name):
    payload = _minimal_valid_payload()
    del payload[field_name]
    result = _validate_payload(payload)
    assert not result.ok


@pytest.mark.parametrize(
    "field_name", ["canonical_id", "layer", "fact_kind", "nodes", "content_digest"]
)
def test_payload_rejects_missing_required_entry_field(field_name):
    payload = _minimal_valid_payload()
    del payload["entries"][0][field_name]
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_extra_top_level_property():
    payload = _minimal_valid_payload()
    payload["bogus"] = "nope"
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_extra_entry_property():
    payload = _minimal_valid_payload()
    payload["entries"][0]["bogus"] = "nope"
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_empty_reference_id():
    payload = _minimal_valid_payload()
    payload["reference_id"] = ""
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_empty_nodes():
    payload = _minimal_valid_payload()
    payload["entries"][0]["nodes"] = []
    result = _validate_payload(payload)
    assert not result.ok


@pytest.mark.parametrize(
    "malformed_digest",
    ["md5:" + "a" * 32, "sha256:" + "g" * 64, "sha256:" + "a" * 63, "not-a-hash"],
)
def test_payload_rejects_malformed_content_digest(malformed_digest):
    payload = _minimal_valid_payload()
    payload["entries"][0]["content_digest"] = malformed_digest
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_unknown_layer_vocabulary_value():
    payload = _minimal_valid_payload()
    payload["entries"][0]["layer"] = "not-a-real-layer"
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_rejects_unknown_fact_kind_vocabulary_value():
    payload = _minimal_valid_payload()
    payload["entries"][0]["fact_kind"] = "not-a-real-fact-kind"
    result = _validate_payload(payload)
    assert not result.ok


def test_payload_accepts_every_real_sut_layer_and_fact_kind_via_vocabulary_ref():
    # The layer/fact_kind $refs resolve through the offline registry into the real vocabulary
    # enums -- a same-layer/fact_kind-agnostic sanity check that the $ref actually reaches
    # vocabulary.yaml rather than silently accepting anything.
    payload = _minimal_valid_payload()
    payload["entries"][0]["layer"] = "verification"
    payload["entries"][0]["fact_kind"] = "vector-stimulus"
    result = _validate_payload(payload)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# reference-input-manifest.schema.json
# --------------------------------------------------------------------------


def _minimal_valid_manifest() -> dict:
    return {
        "reference_id": "widget",
        "version": "1.0.0",
        "scope_ref": {
            "profile_id": "profile-1",
            "layers": ["architecture"],
            "per_layer_operations": {"architecture": ["create", "edit"]},
        },
        "selection_rules_ref": {
            "id": "reference-selection-rules",
            "version": "0.1.0",
            "content_hash": VALID_DIGEST,
        },
        "source_manifest_ref": {
            "path": "widget/contract/fact-manifest.yaml",
            "content_hash": OTHER_DIGEST,
        },
        "rpc_ref": {"reference_id": "widget", "version": "1.0.0"},
        "payload_ref": {"content_hash": THIRD_DIGEST},
        "selected_facts": [
            {
                "canonical_id": "architecture:port:P1",
                "layer": "architecture",
                "fact_kind": "port",
                "content_digest": VALID_DIGEST,
                "payload_ref": "architecture:port:P1",
            }
        ],
        "payload_entries": [
            {"canonical_id": "architecture:port:P1", "content_digest": VALID_DIGEST}
        ],
        "coverage_gaps": [
            {
                "claim": {"layer": "requirements", "operation": "create"},
                "reason": "unsupported claim",
            }
        ],
    }


def _validate_manifest(instance: dict):
    return schema.validate_data(instance, MANIFEST_SCHEMA_NAME, source_label="<test manifest>")


def test_minimal_valid_manifest_passes():
    result = _validate_manifest(_minimal_valid_manifest())
    assert result.ok, result.format_report()


@pytest.mark.parametrize("field_name", ["selected_facts", "payload_entries", "coverage_gaps"])
def test_manifest_with_empty_array_field_passes(field_name):
    manifest = _minimal_valid_manifest()
    manifest[field_name] = []
    result = _validate_manifest(manifest)
    assert result.ok, result.format_report()


@pytest.mark.parametrize(
    "field_name",
    [
        "reference_id",
        "version",
        "scope_ref",
        "selection_rules_ref",
        "source_manifest_ref",
        "rpc_ref",
        "payload_ref",
        "selected_facts",
        "payload_entries",
        "coverage_gaps",
    ],
)
def test_manifest_rejects_missing_required_top_level_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest[field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_top_level_property():
    manifest = _minimal_valid_manifest()
    manifest["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_held_back_oracle_facts_property():
    manifest = _minimal_valid_manifest()
    manifest["held_back_oracle_facts"] = []
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_blocking_issues_property():
    manifest = _minimal_valid_manifest()
    manifest["blocking_issues"] = []
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["profile_id", "layers", "per_layer_operations"])
def test_manifest_rejects_missing_required_scope_ref_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["scope_ref"][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_scope_ref_property():
    manifest = _minimal_valid_manifest()
    manifest["scope_ref"]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_unknown_layer_key_in_per_layer_operations():
    manifest = _minimal_valid_manifest()
    manifest["scope_ref"]["per_layer_operations"]["not-a-real-layer"] = ["create"]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_unknown_operation_in_per_layer_operations():
    manifest = _minimal_valid_manifest()
    manifest["scope_ref"]["per_layer_operations"]["architecture"] = ["not-a-real-operation"]
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["id", "version", "content_hash"])
def test_manifest_rejects_missing_required_selection_rules_ref_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["selection_rules_ref"][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["path", "content_hash"])
def test_manifest_rejects_missing_required_source_manifest_ref_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["source_manifest_ref"][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["reference_id", "version"])
def test_manifest_rejects_missing_required_rpc_ref_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["rpc_ref"][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_missing_payload_ref_content_hash():
    manifest = _minimal_valid_manifest()
    del manifest["payload_ref"]["content_hash"]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_payload_ref_property():
    manifest = _minimal_valid_manifest()
    manifest["payload_ref"]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize(
    "field_name", ["canonical_id", "layer", "fact_kind", "content_digest", "payload_ref"]
)
def test_manifest_rejects_missing_required_selected_fact_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["selected_facts"][0][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_selected_fact_property():
    manifest = _minimal_valid_manifest()
    manifest["selected_facts"][0]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["canonical_id", "content_digest"])
def test_manifest_rejects_missing_required_payload_entry_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["payload_entries"][0][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_payload_entry_property():
    manifest = _minimal_valid_manifest()
    manifest["payload_entries"][0]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize("field_name", ["claim", "reason"])
def test_manifest_rejects_missing_required_coverage_gap_field(field_name):
    manifest = _minimal_valid_manifest()
    del manifest["coverage_gaps"][0][field_name]
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_coverage_gap_property():
    manifest = _minimal_valid_manifest()
    manifest["coverage_gaps"][0]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_extra_claim_property():
    manifest = _minimal_valid_manifest()
    manifest["coverage_gaps"][0]["claim"]["bogus"] = "nope"
    result = _validate_manifest(manifest)
    assert not result.ok


@pytest.mark.parametrize(
    "malformed_hash",
    ["md5:" + "a" * 32, "sha256:" + "g" * 64, "sha256:" + "a" * 63, "not-a-hash"],
)
def test_manifest_rejects_malformed_content_hash_in_source_manifest_ref(malformed_hash):
    manifest = _minimal_valid_manifest()
    manifest["source_manifest_ref"]["content_hash"] = malformed_hash
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_unknown_layer_vocabulary_value_in_selected_fact():
    manifest = _minimal_valid_manifest()
    manifest["selected_facts"][0]["layer"] = "not-a-real-layer"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_unknown_fact_kind_vocabulary_value_in_selected_fact():
    manifest = _minimal_valid_manifest()
    manifest["selected_facts"][0]["fact_kind"] = "not-a-real-fact-kind"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_rejects_unknown_operation_vocabulary_value_in_claim():
    manifest = _minimal_valid_manifest()
    manifest["coverage_gaps"][0]["claim"]["operation"] = "not-a-real-operation"
    result = _validate_manifest(manifest)
    assert not result.ok


def test_manifest_accepts_every_real_sut_layer_via_vocabulary_ref():
    manifest = _minimal_valid_manifest()
    manifest["scope_ref"]["layers"] = ["verification"]
    manifest["selected_facts"][0]["layer"] = "verification"
    manifest["selected_facts"][0]["fact_kind"] = "vector-stimulus"
    result = _validate_manifest(manifest)
    assert result.ok, result.format_report()


def test_deepcopy_of_minimal_manifest_still_passes():
    # Sanity check the fixture builder produces an independently-mutable dict (used throughout
    # this module's negative tests via fresh `_minimal_valid_manifest()` calls).
    manifest = copy.deepcopy(_minimal_valid_manifest())
    result = _validate_manifest(manifest)
    assert result.ok, result.format_report()
