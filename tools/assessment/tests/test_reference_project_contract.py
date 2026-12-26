"""Tests for `tools/assessment/schemas/reference-project-contract.schema.json`,
the EPB v1 RPC instance, and `manifest_conformance.check` (Task 4).

Per the plan's Technical Details / design decision 7: an RPC references a
single reference-fact manifest (`fact_manifest_ref: {path, content_hash}`)
and declares `supported_layers`, `supported_input_classes`, and
`oracle_capabilities[]: {capability_id, description, compares_fact_kinds}`.
`manifest_conformance.check(contract, manifest, manifest_bytes)` is generic
(dict-in, no EPB knowledge, no file I/O of its own) -- this module is the one
place that actually loads the real committed EPB RPC/manifest files and feeds
them in, both for the "passes for the real pair" case and, via deliberately
mutated copies, for each of the seven distinct violation types the plan
requires be individually detectable.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest
import yaml

from tools.assessment import manifest_conformance, schema

REPO_ROOT = Path(__file__).resolve().parents[3]
RPC_SCHEMA_NAME = "reference-project-contract"
RPC_PATH = REPO_ROOT / "reference" / "epb" / "contract" / "reference-project-contract.yaml"
MANIFEST_PATH = REPO_ROOT / "reference" / "epb" / "contract" / "fact-manifest.yaml"

VALID_DIGEST = "sha256:" + "a" * 64


# --------------------------------------------------------------------------
# Fixtures: the real, committed EPB RPC instance and fact manifest
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def epb_contract() -> dict:
    with RPC_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def epb_manifest_bytes() -> bytes:
    return MANIFEST_PATH.read_bytes()


@pytest.fixture(scope="module")
def epb_manifest(epb_manifest_bytes: bytes) -> dict:
    return yaml.safe_load(epb_manifest_bytes)


# --------------------------------------------------------------------------
# Minimal synthetic contract/manifest pair, for the violation-injection tests
# below -- kept independent of the real EPB files so each test isolates
# exactly one violation at a time.
# --------------------------------------------------------------------------


def _minimal_fact(
    canonical_id: str, *, layer: str, fact_kind: str, fact_role: str, **extra
) -> dict:
    fact = {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": fact_role,
        "source": {"path": "some/source.yaml", "selectors": ["/x/0"]},
        "content_digest": VALID_DIGEST,
        "selectable": fact_role == "input",
    }
    fact.update(extra)
    return fact


def _minimal_manifest() -> dict:
    return {
        "reference_id": "widget",
        "version": "1.0.0",
        "facts": [
            _minimal_fact(
                "requirements:requirement:REQ-1",
                layer="requirements",
                fact_kind="requirement",
                fact_role="input",
            ),
            _minimal_fact(
                "requirements:trace-link:REQ-1/expected",
                layer="requirements",
                fact_kind="trace-link",
                fact_role="expected-output",
                dependencies=["requirements:requirement:REQ-1"],
            ),
        ],
        "suite_variants": [
            {
                "variant_id": "normal-1",
                "input_class": "normal",
                "source": {"path": "suite/normal/manifest.yaml", "selectors": ["/variants/0"]},
                "transformation": "identity",
                "expected_outcome": "semantic-equivalence",
                "related_facts": ["requirements:requirement:REQ-1"],
            }
        ],
    }


def _minimal_manifest_bytes(manifest: dict) -> bytes:
    return yaml.safe_dump(manifest).encode("utf-8")


def _minimal_contract(manifest: dict, manifest_bytes: bytes) -> dict:
    return {
        "reference_id": manifest["reference_id"],
        "version": manifest["version"],
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [
            {
                "capability_id": "trace-link-diff",
                "description": "Compares trace links.",
                "compares_fact_kinds": ["trace-link"],
            }
        ],
        "fact_manifest_ref": {
            "path": "widget/contract/fact-manifest.yaml",
            "content_hash": "sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
        },
    }


@pytest.fixture()
def minimal_pair():
    manifest = _minimal_manifest()
    manifest_bytes = _minimal_manifest_bytes(manifest)
    contract = _minimal_contract(manifest, manifest_bytes)
    return contract, manifest, manifest_bytes


# --------------------------------------------------------------------------
# The minimal synthetic pair is itself conformant (sanity check that the
# fixture is a valid conformant baseline before mutating it below).
# --------------------------------------------------------------------------


def test_minimal_pair_is_conformant(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert issues == [], [str(issue) for issue in issues]


# --------------------------------------------------------------------------
# RPC schema: the EPB v1 instance validates
# --------------------------------------------------------------------------


def test_epb_rpc_instance_validates_against_schema(epb_contract):
    result = schema.validate_data(epb_contract, RPC_SCHEMA_NAME, source_label=str(RPC_PATH))
    assert result.ok, result.format_report()


def test_epb_rpc_instance_validates_via_validate_yaml_file():
    result = schema.validate_yaml_file(RPC_PATH, RPC_SCHEMA_NAME)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# RPC schema: malformed-shape rejections (Task 2's reference-fact-manifest
# schema has ~30 such tests; the RPC schema had none before this test).
# --------------------------------------------------------------------------


def _minimal_valid_rpc() -> dict:
    return {
        "reference_id": "widget",
        "version": "1.0.0",
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [
            {
                "capability_id": "trace-link-diff",
                "description": "Compares trace links.",
                "compares_fact_kinds": ["trace-link"],
            }
        ],
        "fact_manifest_ref": {
            "path": "widget/contract/fact-manifest.yaml",
            "content_hash": VALID_DIGEST,
        },
    }


def test_rpc_schema_accepts_a_minimal_valid_instance():
    result = schema.validate_data(_minimal_valid_rpc(), RPC_SCHEMA_NAME, source_label="<test>")
    assert result.ok, result.format_report()


@pytest.mark.parametrize(
    "field_name",
    [
        "reference_id",
        "version",
        "supported_layers",
        "supported_input_classes",
        "oracle_capabilities",
        "fact_manifest_ref",
    ],
)
def test_rpc_schema_rejects_missing_required_top_level_field(field_name):
    rpc = _minimal_valid_rpc()
    del rpc[field_name]
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_extra_top_level_property():
    rpc = _minimal_valid_rpc()
    rpc["bogus"] = "nope"
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_extra_property_in_oracle_capability():
    rpc = _minimal_valid_rpc()
    rpc["oracle_capabilities"][0]["bogus"] = "nope"
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_extra_property_in_fact_manifest_ref():
    rpc = _minimal_valid_rpc()
    rpc["fact_manifest_ref"]["bogus"] = "nope"
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


@pytest.mark.parametrize(
    "malformed_hash",
    ["md5:" + "a" * 32, "sha256:" + "g" * 64, "sha256:" + "a" * 63, "not-a-hash"],
)
def test_rpc_schema_rejects_malformed_content_hash(malformed_hash):
    rpc = _minimal_valid_rpc()
    rpc["fact_manifest_ref"]["content_hash"] = malformed_hash
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


@pytest.mark.parametrize("field_name", ["supported_layers", "supported_input_classes"])
def test_rpc_schema_rejects_empty_required_array(field_name):
    rpc = _minimal_valid_rpc()
    rpc[field_name] = []
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_empty_compares_fact_kinds():
    rpc = _minimal_valid_rpc()
    rpc["oracle_capabilities"][0]["compares_fact_kinds"] = []
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_unknown_layer_vocabulary_value():
    rpc = _minimal_valid_rpc()
    rpc["supported_layers"] = ["not-a-real-layer"]
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_unknown_input_class_vocabulary_value():
    rpc = _minimal_valid_rpc()
    rpc["supported_input_classes"] = ["not-a-real-input-class"]
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


def test_rpc_schema_rejects_unknown_fact_kind_vocabulary_value():
    rpc = _minimal_valid_rpc()
    rpc["oracle_capabilities"][0]["compares_fact_kinds"] = ["not-a-real-fact-kind"]
    result = schema.validate_data(rpc, RPC_SCHEMA_NAME, source_label="<test>")
    assert not result.ok


# --------------------------------------------------------------------------
# manifest_conformance.check passes for the real, committed EPB pair
# --------------------------------------------------------------------------


def test_conformance_check_passes_for_epb_pair(epb_contract, epb_manifest, epb_manifest_bytes):
    issues = manifest_conformance.check(epb_contract, epb_manifest, epb_manifest_bytes)
    assert issues == [], [str(issue) for issue in issues]


# --------------------------------------------------------------------------
# Seven distinct violation types, each injected into the minimal synthetic
# pair and independently detected.
# --------------------------------------------------------------------------


def test_reference_id_mismatch_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["reference_id"] = "not-widget"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "reference-identity-mismatch" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_version_mismatch_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["version"] = "9.9.9"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "reference-identity-mismatch" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_stale_content_hash_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["fact_manifest_ref"]["content_hash"] = VALID_DIGEST
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "stale-content-hash" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_fact_layer_not_supported_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["supported_layers"] = ["architecture"]  # drops "requirements"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "layer-not-supported" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_variant_input_class_not_supported_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["supported_input_classes"] = ["mutation"]  # drops "normal"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "input-class-not-supported" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_dangling_dependency_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    manifest["facts"][1]["dependencies"] = ["requirements:requirement:NOPE"]
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "dangling-reference" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_dangling_related_facts_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    manifest["suite_variants"][0]["related_facts"] = ["requirements:requirement:NOPE"]
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "dangling-reference" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_oracle_capability_missing_for_expected_output_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    contract["oracle_capabilities"] = [
        {
            "capability_id": "unrelated",
            "description": "Covers something else entirely.",
            "compares_fact_kinds": ["symbol"],
        }
    ]
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "oracle-capability-missing" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_canonical_id_grammar_violation_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    manifest["facts"][0]["canonical_id"] = "requirements:requirement:has:extra:colons"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "canonical-id-grammar-violation" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_canonical_id_identity_mismatch_detected(minimal_pair):
    # Shape-valid canonical_id (matches the grammar) whose own <layer>:<fact_kind>
    # prefix lies about the fact's actual layer/fact_kind fields.
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    manifest["facts"][0]["canonical_id"] = "architecture:port:REQ-1"
    assert manifest["facts"][0]["layer"] == "requirements"
    assert manifest["facts"][0]["fact_kind"] == "requirement"
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "canonical-id-identity-mismatch" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_duplicate_canonical_id_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    manifest["facts"][1]["canonical_id"] = manifest["facts"][0]["canonical_id"]
    manifest["facts"][1]["layer"] = manifest["facts"][0]["layer"]
    manifest["facts"][1]["fact_kind"] = manifest["facts"][0]["fact_kind"]
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "duplicate-canonical-id" for issue in issues), [
        str(issue) for issue in issues
    ]


def test_duplicate_variant_id_detected(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    manifest = copy.deepcopy(manifest)
    duplicate_variant = copy.deepcopy(manifest["suite_variants"][0])
    manifest["suite_variants"].append(duplicate_variant)
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    assert any(issue.validator == "duplicate-variant-id" for issue in issues), [
        str(issue) for issue in issues
    ]


# --------------------------------------------------------------------------
# check() never raises for any conformance violation -- it always returns a
# list, even for a document combining several distinct violations at once.
# --------------------------------------------------------------------------


def test_check_never_raises_and_accumulates_multiple_violations(minimal_pair):
    contract, manifest, manifest_bytes = minimal_pair
    contract = copy.deepcopy(contract)
    manifest = copy.deepcopy(manifest)
    contract["reference_id"] = "not-widget"
    contract["supported_layers"] = []
    manifest["facts"][1]["dependencies"] = ["nope"]
    issues = manifest_conformance.check(contract, manifest, manifest_bytes)
    validators = {issue.validator for issue in issues}
    assert "reference-identity-mismatch" in validators
    assert "layer-not-supported" in validators
    assert "dangling-reference" in validators
