"""Tests for tools.harness.expected: the expected-output oracle -- normalized typed graph + expected
symbol set + expected traceability chains -- and its three semantic comparison functions.

Covers:
* positive/derivability: the committed `reference/epb/expected/*.yaml`
  files are exactly what re-deriving from the real, current
  arxml.py/contracts.yaml/traceability.yaml sources produces (no
  hand-authored drift between the two);
* clean/matching fixture: the real graph/symbols/traceability compared
  against themselves report ZERO findings (no false-positive noise);
* seeded negative fixtures, each proven FLAGGED:
    - wrong port DIRECTION (P/R flipped)
    - wrong interface BINDING (port rebound to a different interface)
    - wrong enum MAPPING (a compu-method's literal set altered)
    - an unexpected EXTRA entity (a port not in the expected set)
    - a broken/absent trace-LINK (a chain's impl_symbol/test_vector_id
      corrupted, and a chain removed outright)
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tools.harness import arxml, expected
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"


# --------------------------------------------------------------------------
# Fixtures: the real, committed sources and their derived projections
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real_graph():
    built_file(DERIVED_SUBSET)
    return expected.load_arxml_graph(REFERENCE_PATH)


@pytest.fixture(scope="module")
def real_contracts_doc():
    return expected.load_contracts_doc(REFERENCE_PATH)


@pytest.fixture(scope="module")
def real_traceability_doc():
    return expected.load_traceability_doc(REFERENCE_PATH)


@pytest.fixture(scope="module")
def committed_graph_doc():
    return expected.load_expected_graph_doc(REFERENCE_PATH)


@pytest.fixture(scope="module")
def committed_symbols_doc():
    return expected.load_expected_symbols_doc(REFERENCE_PATH)


@pytest.fixture(scope="module")
def committed_traceability_doc():
    return expected.load_expected_traceability_doc(REFERENCE_PATH)


# --------------------------------------------------------------------------
# Positive: derivability -- re-deriving from the real sources matches what
# is committed in reference/epb/expected/*.yaml (no hand-typed drift).
# --------------------------------------------------------------------------


def test_expected_graph_files_exist():
    assert (REFERENCE_PATH / "expected" / "expected_arxml_graph.yaml").is_file()
    assert (REFERENCE_PATH / "expected" / "expected_symbols.yaml").is_file()
    assert (REFERENCE_PATH / "expected" / "expected_traceability.yaml").is_file()


def test_committed_expected_graph_matches_derivation_from_arxml(real_graph, committed_graph_doc):
    assert expected.derive_expected_graph_doc(real_graph) == committed_graph_doc


def test_committed_expected_symbols_match_derivation_from_contracts(
    real_contracts_doc, committed_symbols_doc
):
    assert expected.derive_expected_symbols_doc(real_contracts_doc) == committed_symbols_doc


def test_committed_expected_traceability_matches_derivation_from_traceability(
    real_traceability_doc, committed_traceability_doc
):
    assert (
        expected.derive_expected_traceability_doc(real_traceability_doc)
        == committed_traceability_doc
    )


def test_expected_symbols_are_exactly_epb_init_and_epb_tick(committed_symbols_doc):
    symbols = {row["symbol"] for row in committed_symbols_doc["symbols"]}
    assert symbols == {"Epb_Init", "Epb_Tick"}


def test_expected_traceability_has_all_18_complete_chains(committed_traceability_doc):
    # See traceability.yaml's "Resolution 2/5 + Correction 2" header note: behavior.yaml now
    # declares a named `fault_freeze` policy element, and every REQ-EPB-005 chain --
    # including the output-only TRC-EPB-005-output chain that previously
    # carried a self-contradictory `behavior_element: null` alongside
    # `status: complete` -- points `behavior_element` at it. No chain is
    # allowed a null/missing behavior_element anymore.
    #
    # Grew from 17 to 18 chains in a post-trust-gate code-review fix: a
    # dedicated TRC-EPB-006-release chain (manual_release, vec_activation_
    # gating_blocks_manual_release) was added alongside TRC-EPB-006 (manual_
    # apply) and TRC-EPB-006-auto (now re-pointed at its own dedicated
    # vec_activation_gating_blocks_auto_apply vector instead of reusing the
    # manual_apply one) -- see test_vectors.py's REQ-EPB-006 coverage tests.
    assert len(committed_traceability_doc["chains"]) == 18
    for chain in committed_traceability_doc["chains"]:
        assert chain["impl_symbol"]
        assert chain["test_vector_id"]
        assert chain["architecture_element"]
        assert chain["behavior_element"]


# --------------------------------------------------------------------------
# Clean/matching fixtures: comparing the real thing against itself must
# report ZERO findings -- proving the comparators aren't false-positive
# noise generators before any seeded-defect test is trusted.
# --------------------------------------------------------------------------


def test_compare_graph_of_real_graph_against_itself_is_clean(real_graph):
    result = expected.compare_graph(real_graph, reference_path=REFERENCE_PATH)
    assert result.findings == [], [str(f) for f in result.findings]
    assert result.ok


def test_compare_symbols_of_real_symbols_against_itself_is_clean(committed_symbols_doc):
    candidate = {row["symbol"]: row["signature"] for row in committed_symbols_doc["symbols"]}
    result = expected.compare_symbols(candidate, reference_path=REFERENCE_PATH)
    assert result.findings == []
    assert result.ok


def test_compare_traceability_of_real_chains_against_itself_is_clean(
    real_traceability_doc,
):
    candidate_chains = expected.derive_expected_traceability_doc(real_traceability_doc)["chains"]
    result = expected.compare_traceability(candidate_chains, reference_path=REFERENCE_PATH)
    assert result.findings == []
    assert result.ok


# --------------------------------------------------------------------------
# Seeded negative fixture: wrong port DIRECTION
# --------------------------------------------------------------------------


def test_seeded_wrong_port_direction_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    port = candidate.port("EpbActrMod", owner="Epb")
    assert port.direction == "P"
    port.direction = "R"  # flip P -> R; name/interface untouched

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(
        f.kind == "wrong-port-direction" and "EpbActrMod" in f.message for f in result.errors
    ), [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Seeded negative fixture: wrong interface BINDING
# --------------------------------------------------------------------------


def test_seeded_wrong_interface_binding_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    port = candidate.port("EpbActrMod", owner="Epb")
    assert port.interface_name == "EpbActrMod1"
    port.interface_name = "EpbActrFltSt1"  # rebind to a real but wrong interface

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(
        f.kind == "wrong-port-interface" and "EpbActrMod" in f.message for f in result.errors
    ), [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Seeded negative fixture: wrong ENUM mapping
# --------------------------------------------------------------------------


def test_seeded_wrong_enum_mapping_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    cm = next(c for c in candidate.compu_methods if c.name == "BrkActrMod1")
    assert cm.enum_literals == ["Reld", "DurgRels", "DurgApply", "Appld", "BrkgCtrlDyn"]
    cm.enum_literals = ["Reld", "DurgRels", "DurgApply", "Appld"]  # drop BrkgCtrlDyn

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(
        f.kind == "wrong-enum-enum-literals" and "BrkActrMod1" in f.message for f in result.errors
    ), [str(f) for f in result.findings]


def test_seeded_renamed_enum_literal_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    cm = next(c for c in candidate.compu_methods if c.name == "VehHldSt1")
    cm.enum_literals = ["NoVehHld", "VehHldByEsc", "VehHldByTotallyRenamed"]

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(
        f.kind == "wrong-enum-enum-literals" and "VehHldSt1" in f.message for f in result.errors
    ), [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Seeded negative fixture: unexpected EXTRA entity
# --------------------------------------------------------------------------


def test_seeded_extra_port_is_flagged_but_does_not_alone_fail_ok(real_graph):
    from tools.harness.arxml import Port

    candidate = copy.deepcopy(real_graph)
    candidate.ports.append(
        Port(
            name="ExtraNotInExpected",
            provenance="authored",
            kind="R-PORT-PROTOTYPE",
            direction="R",
            direction_source=None,
            interface_name="SomeMadeUpInterface",
            owner_component="Epb",
        )
    )

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert any(
        f.kind == "extra-port" and "ExtraNotInExpected" in f.message for f in result.warnings
    ), [str(f) for f in result.findings]
    # Extra entities are flagged (never silently ignored) but, per this
    # module's extra-entity policy, are warning-severity: an otherwise
    # perfectly matching graph plus one harmless addition is not treated the
    # same as a wrong direction/binding/enum -- it must not silently vanish,
    # but it also must not be conflated with a genuine defect.
    assert result.ok, [str(f) for f in result.errors]


@needs_derived_subset
def test_seeded_extra_component_is_flagged():
    from tools.harness.arxml import Component

    real_graph_copy = expected.load_arxml_graph(REFERENCE_PATH)
    candidate = copy.deepcopy(real_graph_copy)
    candidate.components.append(
        Component(name="TotallyExtraComponent", provenance="authored", note="", ports=[])
    )

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert any(
        f.kind == "extra-component" and "TotallyExtraComponent" in f.message
        for f in result.warnings
    ), [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Missing-entity / wrong-connector-endpoints fixtures (rounding out the
# graph comparator's coverage beyond the plan's required minimum)
# --------------------------------------------------------------------------


def test_seeded_missing_port_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    candidate.ports = [p for p in candidate.ports if p.name != "VehHldSt"]

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(f.kind == "missing-port" and "VehHldSt" in f.message for f in result.errors), [
        str(f) for f in result.findings
    ]


def test_seeded_wrong_connector_endpoint_is_flagged(real_graph):
    candidate = copy.deepcopy(real_graph)
    connector = next(
        c for c in candidate.connectors if c.name == "EpbActrModOfEpbToEpbActrModOfSsm"
    )
    assert connector.endpoints == [("Epb", "EpbActrMod"), ("Ssm", "EpbActrMod")]
    connector.endpoints = [("Epb", "EpbActrMod"), ("Ssm", "EpbActrFltSt")]

    result = expected.compare_graph(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(
        f.kind == "wrong-connector-endpoints" and "EpbActrModOfEpbToEpbActrModOfSsm" in f.message
        for f in result.errors
    ), [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Symbol-set comparator: missing / extra / signature-mismatch
# --------------------------------------------------------------------------


def test_missing_symbol_is_flagged(committed_symbols_doc):
    candidate = {row["symbol"]: row["signature"] for row in committed_symbols_doc["symbols"]}
    del candidate["Epb_Init"]

    result = expected.compare_symbols(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(f.kind == "missing-symbol" and "Epb_Init" in f.message for f in result.errors)


def test_extra_symbol_is_flagged_as_warning(committed_symbols_doc):
    candidate = {row["symbol"]: row["signature"] for row in committed_symbols_doc["symbols"]}
    candidate["Epb_TotallyExtraHelper"] = "void Epb_TotallyExtraHelper(void)"

    result = expected.compare_symbols(candidate, reference_path=REFERENCE_PATH)
    assert any(
        f.kind == "extra-symbol" and "Epb_TotallyExtraHelper" in f.message for f in result.warnings
    )
    assert result.ok  # an extra symbol alone does not fail the oracle


def test_signature_mismatch_is_flagged(committed_symbols_doc):
    candidate = {row["symbol"]: row["signature"] for row in committed_symbols_doc["symbols"]}
    candidate["Epb_Tick"] = "void Epb_Tick(void)"  # wrong signature

    result = expected.compare_symbols(candidate, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(f.kind == "signature-mismatch" and "Epb_Tick" in f.message for f in result.errors)


# --------------------------------------------------------------------------
# Seeded negative fixture: broken/absent trace-LINK
# --------------------------------------------------------------------------


def test_seeded_corrupted_trace_link_is_flagged(real_traceability_doc):
    candidate_chains = copy.deepcopy(
        expected.derive_expected_traceability_doc(real_traceability_doc)["chains"]
    )
    chain = next(c for c in candidate_chains if c["id"] == "TRC-EPB-001")
    chain["test_vector_id"] = "vec_totally_wrong_vector"

    result = expected.compare_traceability(candidate_chains, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(f.kind == "broken-link" and "TRC-EPB-001" in f.message for f in result.errors), [
        str(f) for f in result.findings
    ]


def test_seeded_removed_trace_chain_is_flagged(real_traceability_doc):
    candidate_chains = copy.deepcopy(
        expected.derive_expected_traceability_doc(real_traceability_doc)["chains"]
    )
    candidate_chains = [c for c in candidate_chains if c["id"] != "TRC-EPB-002"]

    result = expected.compare_traceability(candidate_chains, reference_path=REFERENCE_PATH)
    assert not result.ok
    assert any(f.kind == "missing-chain" and "TRC-EPB-002" in f.message for f in result.errors), [
        str(f) for f in result.findings
    ]


def test_seeded_extra_trace_chain_is_flagged_as_warning(real_traceability_doc):
    candidate_chains = copy.deepcopy(
        expected.derive_expected_traceability_doc(real_traceability_doc)["chains"]
    )
    candidate_chains.append(
        {
            "id": "TRC-EPB-TOTALLY-EXTRA",
            "requirement_id": "REQ-EPB-001",
            "architecture_element": "EpbSwitchRaw",
            "behavior_element": "manual_apply",
            "impl_symbol": "Epb_Tick",
            "test_vector_id": "vec_manual_apply_request",
        }
    )

    result = expected.compare_traceability(candidate_chains, reference_path=REFERENCE_PATH)
    assert any(
        f.kind == "extra-chain" and "TRC-EPB-TOTALLY-EXTRA" in f.message for f in result.warnings
    )
    assert result.ok  # an extra chain alone does not fail the oracle


def test_comparators_still_clean_when_nothing_is_seeded(
    real_graph, committed_symbols_doc, real_traceability_doc
):
    # Sanity: none of the seeded-fixture tests above are false-positive
    # generators -- re-run all three comparators clean once more.
    graph_result = expected.compare_graph(real_graph, reference_path=REFERENCE_PATH)
    assert graph_result.findings == []

    symbols_candidate = {
        row["symbol"]: row["signature"] for row in committed_symbols_doc["symbols"]
    }
    symbols_result = expected.compare_symbols(symbols_candidate, reference_path=REFERENCE_PATH)
    assert symbols_result.findings == []

    trace_candidate = expected.derive_expected_traceability_doc(real_traceability_doc)["chains"]
    trace_result = expected.compare_traceability(trace_candidate, reference_path=REFERENCE_PATH)
    assert trace_result.findings == []


# --------------------------------------------------------------------------
# Ports are keyed by (owner_component, name), not by name alone
# --------------------------------------------------------------------------


def _port_row(name, owner, direction, interface="If", provenance="authored"):
    return {
        "name": name,
        "provenance": provenance,
        "kind": "P-PORT-PROTOTYPE" if direction == "P" else "R-PORT-PROTOTYPE",
        "direction": direction,
        "interface": interface,
        "owner_component": owner,
    }


def _ports_doc(*rows):
    return {"ports": list(rows)}


def test_same_named_ports_under_two_owners_compare_clean_against_themselves():
    doc = _ports_doc(_port_row("Out", "Left", "P"), _port_row("Out", "Right", "R"))
    assert expected.compare_graph_docs(doc, copy.deepcopy(doc)) == []


def test_flipping_one_of_two_same_named_ports_reports_one_difference_naming_its_owner():
    expected_doc = _ports_doc(_port_row("Out", "Left", "P"), _port_row("Out", "Right", "R"))
    actual_doc = _ports_doc(_port_row("Out", "Left", "P"), _port_row("Out", "Right", "P"))

    findings = expected.compare_graph_docs(expected_doc, actual_doc)

    assert len(findings) == 1, [str(f) for f in findings]
    (finding,) = findings
    assert finding.kind == "wrong-port-direction"
    assert finding.severity == expected.ERROR
    assert "Right" in finding.message and "Out" in finding.message
    assert "Left" not in finding.message


def test_same_named_port_under_a_different_owner_is_missing_and_extra_not_matched():
    expected_doc = _ports_doc(_port_row("Out", "Left", "P"))
    actual_doc = _ports_doc(_port_row("Out", "Right", "P"))

    kinds = sorted(f.kind for f in expected.compare_graph_docs(expected_doc, actual_doc))
    assert kinds == ["extra-port", "missing-port"]


def test_two_ownerless_same_named_rows_are_a_collision_not_collapsed():
    doc = _ports_doc(_port_row("Out", None, "P"), _port_row("Out", None, "R"))

    findings = expected.compare_graph_docs(doc, copy.deepcopy(doc))

    assert findings, "two ownerless rows of one name must not silently collapse"
    assert all(f.kind == "duplicate-port" and f.severity == expected.ERROR for f in findings), [
        str(f) for f in findings
    ]
    assert any("expected" in f.message and "Out" in f.message for f in findings)
    assert any("candidate" in f.message and "Out" in f.message for f in findings)


def test_a_duplicate_key_on_the_candidate_side_alone_is_a_collision():
    expected_doc = _ports_doc(_port_row("Out", None, "P"))
    actual_doc = _ports_doc(_port_row("Out", None, "P"), _port_row("Out", None, "R"))

    findings = expected.compare_graph_docs(expected_doc, actual_doc)

    assert [f.kind for f in findings] == ["duplicate-port"], [str(f) for f in findings]
    assert "candidate" in findings[0].message


def test_a_duplicate_key_on_the_expected_side_alone_is_a_collision():
    expected_doc = _ports_doc(_port_row("Out", None, "P"), _port_row("Out", None, "R"))
    actual_doc = _ports_doc(_port_row("Out", None, "P"))

    findings = expected.compare_graph_docs(expected_doc, actual_doc)

    assert [f.kind for f in findings] == ["duplicate-port"], [str(f) for f in findings]
    assert "expected" in findings[0].message


def _runnable_row(name, owner, symbol="main"):
    return {"name": name, "provenance": "authored", "symbol": symbol, "owner_component": owner}


def _event_row(name, owner, runnable_ref="/A/Main", period="0.01"):
    return {
        "name": name,
        "provenance": "authored",
        "kind": "TIMING-EVENT",
        "runnable_ref": runnable_ref,
        "period": period,
        "owner_component": owner,
    }


def test_same_named_runnables_and_events_under_two_owners_are_two_keys_not_a_collision():
    doc = {
        "runnables": [_runnable_row("Main", "Left"), _runnable_row("Main", "Right", symbol="r")],
        "events": [_event_row("Tick", "Left"), _event_row("Tick", "Right", period="0.02")],
    }
    assert expected.compare_graph_docs(doc, copy.deepcopy(doc)) == []

    flipped = copy.deepcopy(doc)
    flipped["runnables"][1]["symbol"] = "other"
    flipped["events"][1]["period"] = "0.05"
    kinds = sorted(f.kind for f in expected.compare_graph_docs(doc, flipped))
    assert kinds == ["wrong-event-period", "wrong-runnable-symbol"]
    messages = [f.message for f in expected.compare_graph_docs(doc, flipped)]
    assert all("Right" in message and "Left" not in message for message in messages)


def test_a_runnable_under_a_different_owner_is_missing_and_extra_not_a_wrong_owner():
    expected_doc = {"runnables": [_runnable_row("Main", "Left")]}
    actual_doc = {"runnables": [_runnable_row("Main", "Right")]}

    kinds = sorted(f.kind for f in expected.compare_graph_docs(expected_doc, actual_doc))
    assert kinds == ["extra-runnable", "missing-runnable"]


def test_port_projection_row_order_is_by_name_then_owner(real_graph):
    # Positional selectors in the fact manifest address projection rows, so
    # the owner-qualified comparison key must not reorder the projection:
    # rows sort by name, and same-named rows (an Epb port and its Ssm/Susp
    # peer or Chassis outer port) by owner within the name.
    doc = expected.derive_expected_graph_doc(real_graph)
    keys = [(row["name"], row["owner_component"]) for row in doc["ports"]]
    assert keys == sorted(keys)
    assert all(row["owner_component"] for row in doc["ports"])  # no ownerless blueprint rows
    owners = {row["owner_component"] for row in doc["ports"]}
    assert owners == {"Epb", "EpbCtrl", "Ssm", "Susp", "Chassis"}
    assert len(keys) == len(set(keys))  # (owner, name) is a key, not a collision
    assert len({name for name, _owner in keys}) < len(keys)  # same-named rows do exist


def test_same_named_owned_rows_project_in_a_deterministic_order():
    """Two `Out`s under `Left` and `Right`: the projection's row order must not depend on the
    parse order, because positional manifest selectors (`/ports/<i>`) address the rows. The
    tie-break is the owner; an ownerless blueprint sorts before any owned row of its name."""

    def port(owner, provenance):
        return arxml.Port(
            name="Out",
            provenance=provenance,
            kind="P-PORT-PROTOTYPE",
            direction="P",
            direction_source=None,
            interface_name="If",
            owner_component=owner,
        )

    def runnable(owner, symbol):
        return arxml.Runnable(
            name="Main",
            symbol=symbol,
            owner_component=owner,
            provenance="authored",
        )

    def event(owner, runnable_ref):
        return arxml.Event(
            name="Tick",
            kind="TIMING-EVENT",
            runnable_ref=runnable_ref,
            period="0.01",
            owner_component=owner,
            provenance="authored",
        )

    left, right = port("Left", "authored"), port("Right", "authored")
    blueprint = port(None, "extracted")
    run_left, run_right = runnable("Left", "l"), runnable("Right", "r")
    ev_left, ev_right = event("Left", "/L/Main"), event("Right", "/R/Main")

    forward = arxml.CanonicalGraph(
        ports=[left, right, blueprint], runnables=[run_left, run_right], events=[ev_left, ev_right]
    )
    reversed_graph = arxml.CanonicalGraph(
        ports=[blueprint, right, left], runnables=[run_right, run_left], events=[ev_right, ev_left]
    )

    forward_doc = expected.derive_expected_graph_doc(forward)
    assert forward_doc == expected.derive_expected_graph_doc(reversed_graph)
    assert [(r["name"], r["owner_component"]) for r in forward_doc["ports"]] == [
        ("Out", None),
        ("Out", "Left"),
        ("Out", "Right"),
    ]
    assert [r["owner_component"] for r in forward_doc["runnables"]] == ["Left", "Right"]
    assert [r["owner_component"] for r in forward_doc["events"]] == ["Left", "Right"]
