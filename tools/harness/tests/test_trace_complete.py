"""Tests for full-chain traceability completeness.

Task 7 authored the req <-> arch <-> behavior traceability skeleton with
``impl_symbol``/``test_vector_id`` left as unresolved placeholders (``null``,
status ``"placeholder"``/``"partial"``) because contracts.yaml (Task 8) and
test_vectors.yaml (Task 10) did not exist yet. Both now exist, and Task 11
resolved every chain in traceability.yaml to a real ``impl_symbol``/
``test_vector_id`` pair with ``status: complete``.

Covers:
* positive: every requirement (all 6, REQ-EPB-001..006) now traces
  req -> arch -> behavior -> impl_symbol -> test_vector with NO dangling
  refs anywhere (including the two new links), run against the real,
  now-fully-resolved traceability.yaml;
* negative fixture: blanking/misdirecting a requirement's only covering
  vector reference is DETECTED by the new full-chain completeness check,
  which reports exactly which requirement lacks coverage.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.harness import trace
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
TRACEABILITY_PATH = REFERENCE_PATH / "canonical" / "traceability.yaml"
CONTRACTS_PATH = REFERENCE_PATH / "canonical" / "contracts.yaml"

REQUIREMENT_IDS = {
    "REQ-EPB-001",
    "REQ-EPB-002",
    "REQ-EPB-003",
    "REQ-EPB-004",
    "REQ-EPB-005",
    "REQ-EPB-006",
}


def _load_traceability() -> dict:
    with TRACEABILITY_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def traceability_doc() -> dict:
    return _load_traceability()


@pytest.fixture(scope="module")
def requirement_ids() -> set[str]:
    return trace.load_requirement_ids(REFERENCE_PATH)


@pytest.fixture(scope="module")
def architecture_names() -> set[str]:
    built_file(DERIVED_SUBSET)
    return trace.load_architecture_element_names(REFERENCE_PATH)


@pytest.fixture(scope="module")
def behavior_names() -> set[str]:
    return trace.load_behavior_element_ids(REFERENCE_PATH)


@pytest.fixture(scope="module")
def contract_symbols() -> set[str]:
    return trace.load_contract_symbols(REFERENCE_PATH)


@pytest.fixture(scope="module")
def vector_requirement_map() -> dict[str, str]:
    return trace.load_vector_requirement_map(REFERENCE_PATH)


# --------------------------------------------------------------------------
# Sanity on the new loaders themselves
# --------------------------------------------------------------------------


def test_contract_symbols_loader_returns_the_known_v1_symbols(contract_symbols):
    assert contract_symbols == {"Epb_Init", "Epb_Tick"}


def test_vector_requirement_map_loader_covers_all_real_vectors(vector_requirement_map):
    assert "vec_manual_apply_request" in vector_requirement_map
    assert vector_requirement_map["vec_manual_apply_request"] == "REQ-EPB-001"
    assert "vec_release_transient_duration" in vector_requirement_map
    assert vector_requirement_map["vec_release_transient_duration"] == "REQ-EPB-003"


# --------------------------------------------------------------------------
# Positive: no chain is left as an unresolved placeholder anymore
# --------------------------------------------------------------------------


def test_no_traceability_chain_still_has_null_impl_symbol_or_test_vector_id(
    traceability_doc,
):
    for chain in traceability_doc["chains"]:
        assert chain.get("impl_symbol"), f"{chain['id']}: impl_symbol still null/empty"
        assert chain.get("test_vector_id"), f"{chain['id']}: test_vector_id still null/empty"
        assert chain.get("status") == "complete", f"{chain['id']}: status is not 'complete'"


# --------------------------------------------------------------------------
# Positive: every requirement traces req -> arch -> behavior -> impl_symbol
# -> test_vector with no dangling refs anywhere, against the real files
# --------------------------------------------------------------------------


def test_full_chain_dangling_ref_check_passes_on_real_files(
    traceability_doc,
    requirement_ids,
    architecture_names,
    behavior_names,
    contract_symbols,
    vector_requirement_map,
):
    findings = trace.check_dangling_refs(
        traceability_doc,
        requirement_ids,
        architecture_names,
        behavior_names,
        contract_symbols=contract_symbols,
        vector_ids=set(vector_requirement_map),
    )
    assert findings == [], [str(f) for f in findings]


def test_full_chain_completeness_check_passes_on_real_files(
    traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
):
    findings = trace.check_full_chain_completeness(
        traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
    )
    assert findings == [], [str(f) for f in findings]


def test_every_requirement_has_a_fully_resolved_covering_chain(
    traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
):
    """Explicit, requirement-by-requirement version of the check above: for
    each of the 6 real requirements, find >=1 chain with a resolved
    impl_symbol (in contracts.yaml) and a test_vector_id whose OWN
    requirement_id matches (cross-consistency)."""
    by_requirement: dict[str, list[dict]] = {}
    for chain in traceability_doc["chains"]:
        by_requirement.setdefault(chain["requirement_id"], []).append(chain)

    for req_id in sorted(requirement_ids):
        entries = by_requirement.get(req_id, [])
        assert entries, f"{req_id}: no traceability chain at all"

        covered = any(
            chain.get("impl_symbol") in contract_symbols
            and chain.get("test_vector_id") in vector_requirement_map
            and vector_requirement_map.get(chain.get("test_vector_id")) == req_id
            for chain in entries
        )
        assert covered, (
            f"{req_id}: no chain has a resolved impl_symbol + cross-consistent test_vector_id"
        )


@needs_derived_subset
def test_analyze_reports_ok_on_the_real_fully_resolved_traceability_yaml():
    result = trace.analyze(reference_path=REFERENCE_PATH)
    assert result.ok, [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Negative fixture: a requirement lacking a covering vector is DETECTED
# --------------------------------------------------------------------------


def test_seeded_blanked_test_vector_id_is_detected_as_lacking_coverage(
    traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
):
    """Blank REQ-EPB-002's only covering test_vector_id (its only chain,
    TRC-EPB-002) -- the full-chain completeness check must flag REQ-EPB-002
    as lacking a covering vector, and must not falsely flag any other
    requirement."""
    seeded = copy.deepcopy(traceability_doc)
    for chain in seeded["chains"]:
        if chain["requirement_id"] == "REQ-EPB-002":
            chain["test_vector_id"] = None
            chain["status"] = "partial"

    findings = trace.check_full_chain_completeness(
        seeded, requirement_ids, contract_symbols, vector_requirement_map
    )
    flagged = {req for f in findings for req in requirement_ids if req in f.message}
    assert "REQ-EPB-002" in flagged, [str(f) for f in findings]
    assert flagged == {"REQ-EPB-002"}, (
        f"expected exactly REQ-EPB-002 to be flagged, got {sorted(flagged)}: "
        f"{[str(f) for f in findings]}"
    )


@needs_derived_subset
def test_seeded_test_vector_id_pointed_at_a_different_requirements_vector_is_detected(
    traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
):
    """Point REQ-EPB-002's only chain (TRC-EPB-002) at a vector that
    genuinely exists in test_vectors.yaml but covers a DIFFERENT requirement
    (REQ-EPB-001's vec_manual_apply_request) -- this must still be flagged
    as REQ-EPB-002 lacking a *covering* vector, proving the check is
    cross-consistency (does the vector's own requirement_id match), not
    mere existence of the referenced vector id."""
    seeded = copy.deepcopy(traceability_doc)
    for chain in seeded["chains"]:
        if chain["requirement_id"] == "REQ-EPB-002":
            chain["test_vector_id"] = "vec_manual_apply_request"

    # Sanity: this vector id genuinely exists (existence-only dangling-ref
    # check must NOT complain), it just covers the wrong requirement.
    dangling = trace.check_dangling_refs(
        seeded,
        requirement_ids,
        trace.load_architecture_element_names(REFERENCE_PATH),
        trace.load_behavior_element_ids(REFERENCE_PATH),
        contract_symbols=contract_symbols,
        vector_ids=set(vector_requirement_map),
    )
    assert dangling == [], [str(f) for f in dangling]

    findings = trace.check_full_chain_completeness(
        seeded, requirement_ids, contract_symbols, vector_requirement_map
    )
    flagged = {req for f in findings for req in requirement_ids if req in f.message}
    assert flagged == {"REQ-EPB-002"}, (
        f"expected exactly REQ-EPB-002 to be flagged as lacking a covering "
        f"vector, got {sorted(flagged)}: {[str(f) for f in findings]}"
    )


def test_full_chain_completeness_check_still_passes_when_nothing_is_seeded(
    traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
):
    # Sanity: the seeded-fixture tests above aren't false-positive generators.
    findings = trace.check_full_chain_completeness(
        traceability_doc, requirement_ids, contract_symbols, vector_requirement_map
    )
    assert findings == []


# --------------------------------------------------------------------------
# Existence-level dangling-ref checks for impl_symbol / test_vector_id
# --------------------------------------------------------------------------


def test_seeded_unknown_impl_symbol_is_detected_as_dangling_ref(
    traceability_doc,
    requirement_ids,
    architecture_names,
    behavior_names,
    contract_symbols,
    vector_requirement_map,
):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"][0]["impl_symbol"] = "TotallyInventedSymbolName"
    findings = trace.check_dangling_refs(
        seeded,
        requirement_ids,
        architecture_names,
        behavior_names,
        contract_symbols=contract_symbols,
        vector_ids=set(vector_requirement_map),
    )
    assert any("TotallyInventedSymbolName" in str(f) for f in findings), [str(f) for f in findings]


def test_seeded_unknown_test_vector_id_is_detected_as_dangling_ref(
    traceability_doc,
    requirement_ids,
    architecture_names,
    behavior_names,
    contract_symbols,
    vector_requirement_map,
):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"][0]["test_vector_id"] = "vec_totally_invented"
    findings = trace.check_dangling_refs(
        seeded,
        requirement_ids,
        architecture_names,
        behavior_names,
        contract_symbols=contract_symbols,
        vector_ids=set(vector_requirement_map),
    )
    assert any("vec_totally_invented" in str(f) for f in findings), [str(f) for f in findings]
