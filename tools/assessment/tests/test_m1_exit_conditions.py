"""M1 exit-condition suite.

Restates the roadmap's M1 **Exit condition** paragraph, verbatim, as executable assertions -- and
*only* that paragraph. Information Request coverage and packaging are M1 **deliverables**, not
exit-condition text; those are asserted separately by Task 4's acceptance suite
(`test_m1_acceptance.py`), per design decision 3 of the plan. This module stays line-auditable
against the roadmap prose:

    "architecture-only and requirements-through-code fixture profiles validate against the same
    schema; an EPB fixture validates against the Reference Project Contract; every profile and
    reference field resolves to the frozen vocabulary; expected applicability decisions and
    missing-information outcomes are captured as conformance fixtures. No full scope or test plan
    is generated in M1."

One test section below per clause, in the order the roadmap states them. The trailing sentence,
"No full scope or test plan is generated in M1", is a negative scoping statement verified by
construction -- M1 ships no scope/test-plan generator module anywhere in this repository -- rather
than by a runtime assertion here; Task 4's acceptance suite notes this explicitly in a code comment.

Verification-only: every assertion below composes calls into Part A's `schema.py`/`applicability.py`
and Part B's `manifest_conformance.py`. No new production logic is added by this module.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest
import yaml

from tools.assessment import applicability, manifest_conformance, schema
from tools.assessment.catalog import render
from tools.assessment.tests._epb_selection import drafts_to_comparable as _drafts_to_comparable

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ASSESSMENT_DIR / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_APPLICABILITY_DIR = FIXTURES_DIR / "expected-applicability"

REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
CONTRACT_DIR = REFERENCE_PATH / "contract"
RPC_PATH = CONTRACT_DIR / "reference-project-contract.yaml"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"

SUT_PROFILE_SCHEMA_NAME = "sut-profile"
RPC_SCHEMA_NAME = "reference-project-contract"
MANIFEST_SCHEMA_NAME = "reference-fact-manifest"

#: The four schema-valid SUT profile fixtures (Part A) -- `unknown-value.yaml` is deliberately
#: excluded everywhere in this module: it exists specifically to carry a value *not* in
#: `vocabulary.yaml` and is expected to fail schema validation (see
#: `tools/assessment/fixtures/sut-profiles/unknown-value.yaml`'s own header comment), so it is not
#: one of the fixtures the roadmap's "resolves to the frozen vocabulary" clause is about.
SCHEMA_VALID_PROFILE_FIXTURES = [
    "architecture-only",
    "requirements-through-code",
    "g0-chat-only",
    "incomplete-profile",
]
#: Every fixture with a paired `expected-applicability/*.yaml` file (Part A).
EXPECTED_APPLICABILITY_FIXTURES = SCHEMA_VALID_PROFILE_FIXTURES

VOCAB_ID_PREFIX = "tag:tarandevich.org,2026:xavet:assessment:vocabulary"


def _load_profile(name: str) -> dict[str, Any]:
    with (SUT_PROFILES_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_expected_applicability(name: str) -> list[dict[str, Any]]:
    with (EXPECTED_APPLICABILITY_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)["findings"]


def _iter_vocab_backed_values(
    schema_doc: dict[str, Any], node: dict[str, Any], data: Any
) -> Iterator[tuple[str, Any]]:
    """Walk `node` (a subschema of `schema_doc`) in lockstep with `data` (the matching instance
    fragment), yielding `(vocabulary_def_name, actual_value)` for every leaf whose schema resolves
    (through local `#/$defs/...` refs and array `items`) to a `$ref` into `vocabulary.yaml`.

    Mirrors `_schema_walk.iter_schema_leaves` (shared by `test_information_request_coverage.py` and
    `test_m1_acceptance.py`), but paired with real instance data instead of enumerating schema shape
    alone -- this is the independent "resolves to the frozen vocabulary" check the roadmap's exit
    condition names.
    """
    if "$ref" in node:
        ref = node["$ref"]
        if ref.startswith(VOCAB_ID_PREFIX):
            if data is not None:
                yield (ref.split("/")[-1], data)
            return
        if ref.startswith("#/$defs/"):
            resolved = schema_doc["$defs"][ref.split("/")[-1]]
            yield from _iter_vocab_backed_values(schema_doc, resolved, data)
            return
        return
    if node.get("type") == "object" and "properties" in node:
        if not isinstance(data, dict):
            return
        for prop, subschema in node["properties"].items():
            if prop in data:
                yield from _iter_vocab_backed_values(schema_doc, subschema, data[prop])
        return
    if node.get("type") == "array" and "items" in node:
        if not isinstance(data, list):
            return
        for item in data:
            yield from _iter_vocab_backed_values(schema_doc, node["items"], item)
        return
    return


def _collect_vocab_values(schema_doc: dict[str, Any], data: Any) -> list[tuple[str, Any]]:
    return list(_iter_vocab_backed_values(schema_doc, schema_doc, data))


@pytest.fixture(scope="module")
def vocabulary() -> dict[str, Any]:
    return render.load_vocabulary()


@pytest.fixture(scope="module")
def sut_profile_schema() -> dict[str, Any]:
    return schema.load_schema(SUT_PROFILE_SCHEMA_NAME)


@pytest.fixture(scope="module")
def rpc_schema() -> dict[str, Any]:
    return schema.load_schema(RPC_SCHEMA_NAME)


@pytest.fixture(scope="module")
def manifest_schema() -> dict[str, Any]:
    return schema.load_schema(MANIFEST_SCHEMA_NAME)


@pytest.fixture(scope="module")
def epb_rpc() -> dict[str, Any]:
    with RPC_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def epb_manifest_bytes() -> bytes:
    return MANIFEST_PATH.read_bytes()


@pytest.fixture(scope="module")
def epb_manifest(epb_manifest_bytes: bytes) -> dict[str, Any]:
    return yaml.safe_load(epb_manifest_bytes)


# --------------------------------------------------------------------------
# clause 1: "architecture-only and requirements-through-code fixture profiles
# validate against the same schema"
# --------------------------------------------------------------------------


def test_architecture_only_fixture_validates_against_sut_profile_schema():
    result = schema.validate_yaml_file(
        SUT_PROFILES_DIR / "architecture-only.yaml", SUT_PROFILE_SCHEMA_NAME
    )
    assert result.ok, result.format_report()


def test_requirements_through_code_fixture_validates_against_sut_profile_schema():
    result = schema.validate_yaml_file(
        SUT_PROFILES_DIR / "requirements-through-code.yaml", SUT_PROFILE_SCHEMA_NAME
    )
    assert result.ok, result.format_report()


def test_both_fixtures_validate_against_the_same_schema_object():
    # "the same schema" -- both calls above name the identical schema, not two differently-named
    # schemas that happen to be equivalent; asserted directly here rather than only implied by the
    # two tests above sharing a literal.
    architecture_result = schema.validate_yaml_file(
        SUT_PROFILES_DIR / "architecture-only.yaml", SUT_PROFILE_SCHEMA_NAME
    )
    requirements_result = schema.validate_yaml_file(
        SUT_PROFILES_DIR / "requirements-through-code.yaml", SUT_PROFILE_SCHEMA_NAME
    )
    assert architecture_result.schema_name == requirements_result.schema_name


# --------------------------------------------------------------------------
# clause 2: "an EPB fixture validates against the Reference Project Contract"
# --------------------------------------------------------------------------


def test_epb_rpc_instance_validates_against_reference_project_contract_schema(epb_rpc):
    result = schema.validate_data(epb_rpc, RPC_SCHEMA_NAME, source_label=str(RPC_PATH))
    assert result.ok, result.format_report()


def test_epb_manifest_conformance_check_passes_against_the_rpc(
    epb_rpc, epb_manifest, epb_manifest_bytes
):
    # The RPC "validating" against the EPB fixture is not just shape-valid on its own -- it must
    # also actually be conformant with the manifest it references (identity, content-hash,
    # coverage, cross-reference resolution, canonical-id grammar/uniqueness).
    issues = manifest_conformance.check(epb_rpc, epb_manifest, epb_manifest_bytes)
    assert issues == [], [str(issue) for issue in issues]


# --------------------------------------------------------------------------
# clause 3: "every profile and reference field resolves to the frozen
# vocabulary" (no orphan enum values)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCHEMA_VALID_PROFILE_FIXTURES)
def test_every_vocabulary_backed_profile_field_resolves(name, sut_profile_schema, vocabulary):
    profile = _load_profile(name)
    pairs = _collect_vocab_values(sut_profile_schema, profile)
    assert pairs, f"{name}: walk found no vocabulary-backed field -- the walk itself is suspect"
    for def_name, value in pairs:
        assert value in vocabulary["$defs"][def_name]["enum"], (
            f"{name}: value {value!r} for vocabulary concept {def_name!r} is not a member of "
            f"vocabulary.yaml's enum"
        )


def test_every_vocabulary_backed_epb_rpc_field_resolves(epb_rpc, rpc_schema, vocabulary):
    pairs = _collect_vocab_values(rpc_schema, epb_rpc)
    assert pairs, "walk found no vocabulary-backed field in the EPB RPC -- the walk is suspect"
    for def_name, value in pairs:
        assert value in vocabulary["$defs"][def_name]["enum"], (
            f"EPB RPC: value {value!r} for vocabulary concept {def_name!r} is not a member of "
            f"vocabulary.yaml's enum"
        )


def test_every_vocabulary_backed_epb_manifest_field_resolves(
    epb_manifest, manifest_schema, vocabulary
):
    pairs = _collect_vocab_values(manifest_schema, epb_manifest)
    assert pairs, "walk found no vocabulary-backed field in the EPB manifest -- the walk is suspect"
    for def_name, value in pairs:
        assert value in vocabulary["$defs"][def_name]["enum"], (
            f"EPB manifest: value {value!r} for vocabulary concept {def_name!r} is not a member of "
            f"vocabulary.yaml's enum"
        )


# --------------------------------------------------------------------------
# clause 4: "expected applicability decisions and missing-information
# outcomes are captured as conformance fixtures"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", EXPECTED_APPLICABILITY_FIXTURES)
def test_expected_applicability_fixture_matches_applicability_output_exactly(name):
    profile = _load_profile(name)
    drafts = applicability.find_missing_mandatory_fields(profile)
    expected = _load_expected_applicability(name)
    assert _drafts_to_comparable(drafts) == expected
