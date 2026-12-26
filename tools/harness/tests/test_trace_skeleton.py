"""Tests for reference/epb/canonical/traceability.yaml + tools/harness/trace.py
(Task 7: traceability skeleton -- req <-> arch <-> behavior).

Covers:
* traceability.yaml validates against traceability.schema.json (structural,
  Task 3);
* every requirement (all 6, REQ-EPB-001..006) has >=1 traceability chain
  with >=1 architecture_element ref and >=1 behavior_element ref (positive,
  against the real, committed files);
* no dangling refs among the requirement/architecture/behavior layers that
  exist so far (positive, against the real, committed files);
* a seeded broken req<->arch link (architecture_element pointed at a
  nonexistent port/element name) is DETECTED as a dangling reference;
* a seeded broken req<->behavior link (behavior_element pointed at a
  nonexistent transition/state id) is DETECTED as a dangling reference;
* the skeleton-completeness check does NOT fail merely because
  impl_symbol/test_vector_id are still null placeholders -- that is Task
  11's job (full-chain completeness), not this skeleton check's.

Full traceability completeness (down to impl symbols and test vectors) is
validated by Task 11's extension of trace.py, not here.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.harness import arxml, schema, trace
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
TRACEABILITY_PATH = REFERENCE_PATH / "canonical" / "traceability.yaml"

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
def behavior_names() -> set[str]:
    return trace.load_behavior_element_ids(REFERENCE_PATH)


@pytest.fixture(scope="module")
def architecture_names() -> set[str]:
    built_file(DERIVED_SUBSET)
    return trace.load_architecture_element_names(REFERENCE_PATH)


# --------------------------------------------------------------------------
# Schema validation of the real, authored traceability.yaml
# --------------------------------------------------------------------------


def test_traceability_yaml_exists():
    assert TRACEABILITY_PATH.is_file(), f"missing {TRACEABILITY_PATH}"


def test_traceability_yaml_validates_against_schema():
    result = schema.validate_yaml_file(TRACEABILITY_PATH, "traceability", REFERENCE_PATH)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Real-id fixtures actually contain what we expect (sanity on the loaders
# themselves, not just the checks built on top of them)
# --------------------------------------------------------------------------


def test_requirement_ids_loader_returns_all_six_real_requirements(requirement_ids):
    assert requirement_ids == REQUIREMENT_IDS


def test_behavior_names_loader_includes_states_and_transitions(behavior_names):
    assert "Reld" in behavior_names
    assert "DurgApply" in behavior_names
    assert "manual_apply" in behavior_names
    assert "auto_apply" in behavior_names


def test_architecture_names_loader_includes_ports_component_and_runnable(architecture_names):
    # extracted ports
    assert "EpbActrMod" in architecture_names
    assert "VehHldSt" in architecture_names
    assert "OperMod" in architecture_names
    assert "EpbActvn" in architecture_names
    # authored ports
    assert "EpbSwitchPos" in architecture_names
    assert "EpbActrDiagRaw" in architecture_names
    # authored component + runnable
    assert "Epb" in architecture_names
    assert "Epb_Tick" in architecture_names
    # an invented name must NOT be present
    assert "NotARealPort" not in architecture_names


# --------------------------------------------------------------------------
# Skeleton completeness: every requirement has >=1 chain with >=1 arch ref
# and >=1 behavior ref -- positive test against the real, committed files
# --------------------------------------------------------------------------


def test_every_requirement_has_at_least_one_traceability_chain(traceability_doc, requirement_ids):
    by_requirement: dict[str, list[dict]] = {}
    for chain in traceability_doc["chains"]:
        by_requirement.setdefault(chain["requirement_id"], []).append(chain)
    for req_id in requirement_ids:
        assert req_id in by_requirement, f"{req_id}: no traceability chain at all"


def test_skeleton_completeness_check_passes_on_real_files(traceability_doc, requirement_ids):
    findings = trace.check_skeleton_completeness(traceability_doc, requirement_ids)
    assert findings == [], [str(f) for f in findings]


@needs_derived_subset
def test_real_files_analyze_cleanly():
    result = trace.analyze(reference_path=REFERENCE_PATH)
    assert result.ok, [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# No dangling refs among the real, committed layers
# --------------------------------------------------------------------------


def test_no_dangling_refs_in_real_traceability_yaml(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    findings = trace.check_dangling_refs(
        traceability_doc, requirement_ids, architecture_names, behavior_names
    )
    assert findings == [], [str(f) for f in findings]


@needs_derived_subset
def test_real_arxml_graph_loads_for_traceability_cross_check():
    # Sanity: the loader trace.py relies on actually parses the real,
    # committed ARXML pair without error (regression guard, independent of
    # the dangling-ref check above).
    graph = arxml.load_canonical_graph(
        REFERENCE_PATH / "arch" / "Epb_ConfigI.arxml",
        REFERENCE_PATH / "arch" / "Epb_ConfigI_authored.arxml",
    )
    names = trace.architecture_element_names(graph)
    assert "EpbActrMod" in names
    assert "Epb_Tick" in names


# --------------------------------------------------------------------------
# Seeded negative fixture: broken req <-> arch link is DETECTED
# --------------------------------------------------------------------------


def test_seeded_broken_req_arch_link_is_detected(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"][0]["architecture_element"] = "TotallyInventedPortName"
    findings = trace.check_dangling_refs(
        seeded, requirement_ids, architecture_names, behavior_names
    )
    assert any("TotallyInventedPortName" in str(f) for f in findings), [str(f) for f in findings]


def test_dangling_ref_check_still_passes_when_nothing_is_seeded(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    # Sanity: the seeded-fixture test above isn't a false-positive generator.
    findings = trace.check_dangling_refs(
        traceability_doc, requirement_ids, architecture_names, behavior_names
    )
    assert findings == []


# --------------------------------------------------------------------------
# Seeded negative fixture: broken req <-> behavior link is DETECTED
# --------------------------------------------------------------------------


def test_seeded_broken_req_behavior_link_is_detected(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"][0]["behavior_element"] = "nonexistent_transition_id"
    findings = trace.check_dangling_refs(
        seeded, requirement_ids, architecture_names, behavior_names
    )
    assert any("nonexistent_transition_id" in str(f) for f in findings), [str(f) for f in findings]


def test_seeded_dangling_policy_element_behavior_element_on_req_epb_005_is_detected(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    # The negative-test requirement is "(a) a dangling policy reference ... is correctly
    # rejected/flagged". The test above already exercises this code path (behavior_names is the
    # same unified set trace.load_behavior_element_ids returns, including
    # policy_elements ids), but its fixture/name is framed around a
    # nonexistent *transition* id, not a policy-element id -- so the
    # coverage claim isn't explicit or auditable from this module alone. This test makes it
    # explicit: it seeds one of REQ-EPB-005's real chains (all of which point `behavior_element` at
    # the `fault_freeze` policy_elements id) with a plausible typo of that same id, at the
    # traceability layer's own call site (`trace.check_dangling_refs`), distinct from
    # test_contracts.py's local `_cross_check` wiring even though both resolve against the same
    # `load_behavior_element_ids` set.
    seeded = copy.deepcopy(traceability_doc)
    target = next(c for c in seeded["chains"] if c["id"] == "TRC-EPB-005-fault-over-manual-apply")
    assert target["behavior_element"] == "fault_freeze", (
        "test assumption: this REQ-EPB-005 chain's real behavior_element is "
        "the fault_freeze policy_elements id"
    )
    target["behavior_element"] = "fault_freze"  # plausible typo, not a real id

    assert "fault_freze" not in behavior_names, (
        "sanity: the typo must not accidentally collide with a real id"
    )

    findings = trace.check_dangling_refs(
        seeded, requirement_ids, architecture_names, behavior_names
    )
    assert any(
        "TRC-EPB-005-fault-over-manual-apply" in str(f) and "fault_freze" in str(f)
        for f in findings
    ), [str(f) for f in findings]


def test_seeded_broken_requirement_id_is_detected(
    traceability_doc, requirement_ids, architecture_names, behavior_names
):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"][0]["requirement_id"] = "REQ-EPB-999"
    findings = trace.check_dangling_refs(
        seeded, requirement_ids, architecture_names, behavior_names
    )
    assert any("REQ-EPB-999" in str(f) for f in findings), [str(f) for f in findings]


# --------------------------------------------------------------------------
# Seeded negative fixture: a requirement with no chain at all is DETECTED
# --------------------------------------------------------------------------


def test_seeded_requirement_with_no_chains_is_detected(traceability_doc, requirement_ids):
    seeded = copy.deepcopy(traceability_doc)
    seeded["chains"] = [c for c in seeded["chains"] if c["requirement_id"] != "REQ-EPB-002"]
    findings = trace.check_skeleton_completeness(seeded, requirement_ids)
    assert any("REQ-EPB-002" in str(f) for f in findings), [str(f) for f in findings]


def test_seeded_requirement_missing_architecture_ref_is_detected(traceability_doc, requirement_ids):
    seeded = copy.deepcopy(traceability_doc)
    for chain in seeded["chains"]:
        if chain["requirement_id"] == "REQ-EPB-002":
            chain["architecture_element"] = None
    findings = trace.check_skeleton_completeness(seeded, requirement_ids)
    assert any("REQ-EPB-002" in str(f) and "architecture_element" in str(f) for f in findings), [
        str(f) for f in findings
    ]


def test_seeded_requirement_missing_behavior_ref_is_detected(traceability_doc, requirement_ids):
    seeded = copy.deepcopy(traceability_doc)
    for chain in seeded["chains"]:
        if chain["requirement_id"] == "REQ-EPB-002":
            chain["behavior_element"] = None
    findings = trace.check_skeleton_completeness(seeded, requirement_ids)
    assert any("REQ-EPB-002" in str(f) and "behavior_element" in str(f) for f in findings), [
        str(f) for f in findings
    ]


# --------------------------------------------------------------------------
# Placeholders: impl_symbol/test_vector_id being null must NOT fail the
# Task 7 skeleton-completeness check (that is Task 11's full-chain job)
# --------------------------------------------------------------------------


def test_all_real_chains_are_now_fully_resolved_post_task_11(traceability_doc):
    # Documents the v1-Task-11 state (this file's original v1-Task-7 version
    # of this test asserted the OPPOSITE -- every chain still a null
    # placeholder -- and said so explicitly: "If this ever goes false
    # without Task 11 having run, something drifted from the plan's task
    # boundary." Task 11 has now run (see traceability.yaml and
    # tools/harness/tests/test_trace_complete.py), so every chain is
    # expected to carry a real impl_symbol/test_vector_id and
    # status: complete.
    for chain in traceability_doc["chains"]:
        assert chain.get("impl_symbol"), chain["id"]
        assert chain.get("test_vector_id"), chain["id"]
        assert chain.get("status") == "complete", chain["id"]


def test_skeleton_completeness_ignores_null_impl_symbol_and_test_vector_id(
    traceability_doc, requirement_ids
):
    # Even an explicitly-constructed minimal chain set with every
    # impl_symbol/test_vector_id null/absent must pass the skeleton check,
    # as long as architecture_element/behavior_element are present.
    minimal = {
        "chains": [
            {
                "id": f"TRC-MIN-{i}",
                "requirement_id": req_id,
                "architecture_element": "EpbActrMod",
                "behavior_element": "Reld",
                "status": "placeholder",
                # impl_symbol / test_vector_id deliberately absent entirely
            }
            for i, req_id in enumerate(sorted(requirement_ids))
        ]
    }
    findings = trace.check_skeleton_completeness(minimal, requirement_ids)
    assert findings == [], [str(f) for f in findings]


def test_skeleton_completeness_does_not_inspect_impl_symbol_field_at_all(requirement_ids):
    # Sanity on the contract itself: passing a nonsense, clearly-unresolved
    # impl_symbol/test_vector_id must not be flagged by the skeleton check
    # (dangling-ref resolution for those two fields is explicitly deferred
    # to Task 11, which will use a different check function once
    # contracts.yaml/test_vectors.yaml exist).
    doc = {
        "chains": [
            {
                "id": "TRC-X",
                "requirement_id": next(iter(requirement_ids)),
                "architecture_element": "EpbActrMod",
                "behavior_element": "Reld",
                "impl_symbol": "totally_unresolved_symbol_that_does_not_exist_yet",
                "test_vector_id": "totally_unresolved_vector_id_that_does_not_exist_yet",
                "status": "placeholder",
            }
        ]
    }
    findings = trace.check_skeleton_completeness(doc, {next(iter(requirement_ids))})
    assert findings == []
