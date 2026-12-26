"""Tests for reference/epb/canonical/contracts.yaml (Task 8: .c/.h symbol
contracts).

Covers:
* contracts.yaml validates against contracts.schema.json (structural, Task 3);
* every contract's `behavior_ref` resolves to a real state or transition id
  in behavior.yaml (positive, against the real, committed files);
* every contract's `port_ref` resolves to a real port short-name in the
  canonical ARXML graph (extracted + authored, tools/harness/arxml.py);
* every contract's `symbol` is one of the real, known v1 C symbols -- the
  authored Epb_Tick runnable's SYMBOL (Epb_ConfigI_authored.arxml) or the
  one additional helper Epb_Init -- never an invented name;
* at least one contract's symbol matches the authored runnable's SYMBOL
  (the runnable-to-C-symbol link the D1 coverage matrix requires);
* negative fixtures: a contract with neither behavior_ref nor port_ref is
  REJECTED by contracts.schema.json's `anyOf` (schema-level rejection); a
  schema-valid contract whose behavior_ref/port_ref/symbol does not
  actually exist anywhere is REJECTED by this module's local cross-check
  function, `_cross_check` (semantic rejection -- deliberately NOT a schema
  concern, consistent with contracts.schema.json's own docstring, which
  defers existence-checking to "Task 8's cross-check step").

This mirrors the structure of tools/harness/trace.py's dangling-ref check
(test_trace_skeleton.py) but is kept local to this test module: Task 8's
file list only calls for contracts.yaml + test_contracts.py, no new harness
module. The cross-check helper below is intentionally small and reuses the
same id-loading helpers trace.py already exposes.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest
import yaml

from tools.harness import arxml, resolver, schema, trace
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
CONTRACTS_PATH = REFERENCE_PATH / "canonical" / "contracts.yaml"
EXTRACTED_ARXML = REFERENCE_PATH / "arch" / "Epb_ConfigI.arxml"
AUTHORED_ARXML = REFERENCE_PATH / "arch" / "Epb_ConfigI_authored.arxml"

_SYMBOL_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _load_contracts_doc() -> dict:
    with CONTRACTS_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def contracts_doc() -> dict:
    return _load_contracts_doc()


@pytest.fixture(scope="module")
def behavior_ids() -> set[str]:
    return trace.load_behavior_element_ids(REFERENCE_PATH)


@pytest.fixture(scope="module")
def canonical_graph():
    built_file(DERIVED_SUBSET)
    return arxml.load_canonical_graph(EXTRACTED_ARXML, AUTHORED_ARXML)


@pytest.fixture(scope="module")
def port_names(canonical_graph) -> set[str]:
    return {p.name for p in canonical_graph.ports}


@pytest.fixture(scope="module")
def known_symbols(canonical_graph) -> set[str]:
    """The only C symbols a v1 contract may legitimately name: every
    authored runnable's SYMBOL (the runnable-to-C-symbol link), plus the one
    additional init helper the plan explicitly allows."""
    symbols = {r.symbol for r in canonical_graph.runnables if r.symbol}
    symbols.add("Epb_Init")
    return symbols


# --------------------------------------------------------------------------
# Local cross-check function (the "Task 8 cross-check step" the schema's own
# description defers to -- see contracts.schema.json's top-level
# "description" field).
# --------------------------------------------------------------------------


def _cross_check(
    contracts_doc: dict,
    behavior_ids: set[str],
    port_names: set[str],
    known_symbols: set[str],
) -> list[str]:
    """Semantic checks contracts.schema.json deliberately does NOT perform:
    does `symbol` name a real, known v1 C symbol; does `behavior_ref`
    resolve to a real behavior.yaml state/transition id; does `port_ref`
    resolve to a real port short-name in the canonical ARXML graph. Returns
    one human-readable finding string per problem (empty list == clean)."""
    findings: list[str] = []
    for contract in contracts_doc.get("contracts") or []:
        label = contract.get("id") or contract.get("symbol") or "<unnamed contract>"

        symbol = contract.get("symbol")
        if not symbol or not _SYMBOL_PATTERN.match(symbol) or symbol not in known_symbols:
            findings.append(f"{label}: symbol {symbol!r} is not a known v1 C symbol")

        behavior_ref = contract.get("behavior_ref")
        if behavior_ref is not None and behavior_ref not in behavior_ids:
            findings.append(
                f"{label}: behavior_ref {behavior_ref!r} does not exist in "
                f"behavior.yaml (no state or transition id with that name)"
            )

        port_ref = contract.get("port_ref")
        if port_ref is not None and port_ref not in port_names:
            findings.append(
                f"{label}: port_ref {port_ref!r} does not exist in the "
                f"canonical ARXML graph (no port with that short name)"
            )

    return findings


# --------------------------------------------------------------------------
# Schema validation of the real, authored contracts.yaml
# --------------------------------------------------------------------------


def test_contracts_yaml_exists():
    assert CONTRACTS_PATH.is_file(), f"missing {CONTRACTS_PATH}"


def test_contracts_yaml_validates_against_schema():
    result = schema.validate_yaml_file(CONTRACTS_PATH, "contracts", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_contracts_yaml_has_at_least_one_contract(contracts_doc):
    assert len(contracts_doc["contracts"]) >= 1


# --------------------------------------------------------------------------
# Every contract names a symbol, a signature, and pre/postconditions
# --------------------------------------------------------------------------


def test_every_contract_has_symbol_signature_and_postconditions(contracts_doc):
    for contract in contracts_doc["contracts"]:
        assert contract.get("symbol"), contract
        assert contract.get("signature"), contract
        assert isinstance(contract.get("postconditions"), list) and contract["postconditions"], (
            contract
        )


def test_every_contract_declares_behavior_ref_or_port_ref(contracts_doc):
    for contract in contracts_doc["contracts"]:
        assert contract.get("behavior_ref") or contract.get("port_ref"), (
            f"{contract.get('id')}: neither behavior_ref nor port_ref set"
        )


# --------------------------------------------------------------------------
# Real-id fixtures actually contain what we expect
# --------------------------------------------------------------------------


def test_behavior_ids_loader_includes_expected_states_and_transitions(behavior_ids):
    assert "Reld" in behavior_ids
    assert "manual_apply" in behavior_ids
    assert "auto_apply" in behavior_ids
    assert "apply_transient_complete" in behavior_ids
    assert "manual_release" in behavior_ids
    assert "release_transient_complete" in behavior_ids
    # policy_elements ids (e.g. fault_freeze) are valid behavior-ref targets wherever a state or
    # transition id would be valid.
    assert "fault_freeze" in behavior_ids
    # The pre-remediation fault_from_* transition family (fail-LOCKED policy) is retired --
    # behavior.yaml no longer declares any `fault`-category transition or
    # fault_from_* id (fault is now a cross-cutting inhibitor expressed via
    # a required "EpbActrDiagRaw == Nominal" guard clause, not its own edge).
    assert "fault_from_reld" not in behavior_ids


def test_port_names_loader_includes_expected_ports(port_names):
    # extracted ports
    assert "EpbActrMod" in port_names
    assert "EpbActrFltSt" in port_names
    assert "EpbBtnCtrlSt" in port_names
    assert "EpbDrvrActvnIndcn" in port_names
    assert "EpbActvn" in port_names
    # authored ports (Resolution 1: EpbSwitchRaw renamed to EpbSwitchPos --
    # decoded logical position of a 3-position spring-return rocker switch)
    assert "EpbSwitchPos" in port_names
    assert "EpbSwitchRaw" not in port_names
    assert "EpbActrDiagRaw" in port_names
    # an invented name must NOT be present
    assert "NotARealPort" not in port_names


def test_known_symbols_include_the_authored_runnable_symbol(known_symbols):
    assert "Epb_Tick" in known_symbols
    assert "Epb_Init" in known_symbols
    assert "NotARealSymbol" not in known_symbols


# --------------------------------------------------------------------------
# behavior_ref / port_ref resolve to real ids -- positive, against the
# real, committed contracts.yaml
# --------------------------------------------------------------------------


def test_every_behavior_ref_resolves_to_a_real_behavior_id(contracts_doc, behavior_ids):
    for contract in contracts_doc["contracts"]:
        ref = contract.get("behavior_ref")
        if ref is not None:
            assert ref in behavior_ids, f"{contract.get('id')}: behavior_ref {ref!r} unresolved"


def test_every_port_ref_resolves_to_a_real_port_name(contracts_doc, port_names):
    for contract in contracts_doc["contracts"]:
        ref = contract.get("port_ref")
        if ref is not None:
            assert ref in port_names, f"{contract.get('id')}: port_ref {ref!r} unresolved"


def test_every_port_ref_resolves_to_an_epb_port_even_where_a_peer_owns_the_name(
    contracts_doc, canonical_graph
):
    # The remediated reference wires every extracted Epb port to a
    # same-named peer port on Ssm/Susp or to the composition's outer port,
    # so a bare-name lookup of e.g. EpbActrFltSt is ambiguous. contracts.yaml
    # names EPB ports only -- the extracted Epb's and the authored EpbCtrl's --
    # and resolver.enum_literals_for_port scopes its lookup to those two
    # components -- the Ssm R-port of the same name must never be the one
    # answered.
    port_refs = {c["port_ref"] for c in contracts_doc["contracts"] if c.get("port_ref")}
    shared = {ref for ref in port_refs if canonical_graph.port(ref, owner="Ssm") is not None}
    assert "EpbActrFltSt" in shared
    for ref in shared:
        with pytest.raises(ValueError):
            canonical_graph.port(ref)
    for ref in port_refs:
        owned = [
            canonical_graph.port(ref, owner=owner)
            for owner in resolver.EPB_PORT_OWNERS
            if canonical_graph.port(ref, owner=owner) is not None
        ]
        assert len(owned) == 1, ref
        assert owned[0].owner_component in ("Epb", "EpbCtrl"), ref
    # Non-vacuous: contracts.yaml names ports of both EPB components.
    assert canonical_graph.port("EpbSwitchPos", owner="EpbCtrl") is not None
    assert "EpbSwitchPos" in port_refs or "EpbActrDiagRaw" in port_refs

    # Epb's EpbActrFltSt is the P-port, Ssm's the R-port; the default
    # (Epb-scoped) resolution yields the literal set of the Epb port's
    # interface type -- the same one an explicit owner="Epb" yields -- and
    # never raises on the shared name.
    epb_port = canonical_graph.port("EpbActrFltSt", owner="Epb")
    assert epb_port.direction == "P"
    assert canonical_graph.port("EpbActrFltSt", owner="Ssm").direction == "R"
    interface = next(i for i in canonical_graph.interfaces if i.name == epb_port.interface_name)
    data_type = next(d for d in canonical_graph.data_types if d.name == interface.type_name)
    expected = canonical_graph.enum_literals(data_type.compu_method)
    assert expected, "EpbActrFltSt is enum-typed"
    assert resolver.enum_literals_for_port(canonical_graph, "EpbActrFltSt") == expected
    assert resolver.enum_literals_for_port(canonical_graph, "EpbActrFltSt", owner="Epb") == expected
    with pytest.raises(ValueError):
        resolver.enum_literals_for_port(canonical_graph, "EpbActrFltSt", owner=None)


def test_the_default_lookup_reaches_the_authored_component_and_refuses_a_name_two_owners_share(
    canonical_graph,
):
    # Since the rename of 2026-12-19 the authored ports belong to EpbCtrl, not to a second `Epb`:
    # the default owners reach them, and the authored port's enum is the rocker's three positions.
    assert resolver.EPB_PORT_OWNERS == ("Epb", "EpbCtrl")
    assert resolver.enum_literals_for_port(canonical_graph, "EpbSwitchPos") == [
        "Neutral",
        "ApplyPull",
        "ReleasePush",
    ]
    assert resolver.enum_literals_for_port(canonical_graph, "EpbSwitchPos", owner="Epb") is None
    # A name two of the given owners both carry is refused, never answered by the first owner.
    with pytest.raises(ValueError, match="ambiguous"):
        resolver.enum_literals_for_port(canonical_graph, "EpbActrFltSt", owner=("Epb", "Ssm"))
    assert resolver.enum_literals_for_port(canonical_graph, "NoSuchPort") is None


def test_epb_tick_fault_handling_uses_behavior_ref_fault_freeze(contracts_doc, behavior_ids):
    # `epb_tick_fault_handling` previously used `port_ref: EpbActrDiagRaw`
    # (freeze had no state/transition id of its own to name); behavior.yaml
    # now declares `policy_elements: [{id: fault_freeze, ...}]`, so this
    # contract points a `behavior_ref` at that named policy element instead.
    contract = next(
        c for c in contracts_doc["contracts"] if c.get("id") == "epb_tick_fault_handling"
    )
    assert contract.get("behavior_ref") == "fault_freeze", contract
    assert contract.get("port_ref") is None, (
        "epb_tick_fault_handling should no longer use port_ref -- "
        "fault_freeze (a policy_elements id) replaces it"
    )
    assert "fault_freeze" in behavior_ids, (
        "fault_freeze (behavior.yaml policy_elements id) must resolve via "
        "the same behavior-id set states/transitions ids resolve against"
    )
    assert contract["behavior_ref"] in behavior_ids, (
        f"epb_tick_fault_handling: behavior_ref {contract['behavior_ref']!r} unresolved"
    )


def test_at_least_one_contract_symbol_matches_the_authored_runnable_symbol(
    contracts_doc, canonical_graph
):
    runnable_symbols = {r.symbol for r in canonical_graph.runnables if r.symbol}
    assert runnable_symbols, "expected at least one authored runnable with a SYMBOL"
    contract_symbols = {c.get("symbol") for c in contracts_doc["contracts"]}
    assert runnable_symbols & contract_symbols, (
        "no contract's symbol matches the authored Epb_Tick runnable's SYMBOL -- "
        "the runnable-to-C-symbol link is missing"
    )


def test_real_contracts_yaml_cross_checks_cleanly(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    findings = _cross_check(contracts_doc, behavior_ids, port_names, known_symbols)
    assert findings == [], findings


# --------------------------------------------------------------------------
# Negative fixture 1 (schema-level): a contract with neither behavior_ref
# nor port_ref fails contracts.schema.json's `anyOf` requirement.
# --------------------------------------------------------------------------


def test_contract_missing_both_behavior_ref_and_port_ref_is_rejected_by_schema(
    contracts_doc,
):
    seeded = copy.deepcopy(contracts_doc)
    bad = seeded["contracts"][0]
    bad.pop("behavior_ref", None)
    bad.pop("port_ref", None)
    result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert not result.ok, "expected schema rejection for a contract with no behavior_ref/port_ref"


def test_contract_missing_required_fields_is_rejected_by_schema(contracts_doc):
    seeded = copy.deepcopy(contracts_doc)
    del seeded["contracts"][0]["signature"]
    result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert not result.ok, "expected schema rejection for a contract missing `signature`"


# --------------------------------------------------------------------------
# Negative fixture 2 (cross-check-level): schema-valid contracts whose
# symbol/behavior_ref/port_ref do not actually exist are REJECTED by
# `_cross_check`, even though they pass schema validation cleanly (the
# schema only checks shape, not existence -- see contracts.schema.json's
# own docstring).
# --------------------------------------------------------------------------


def test_seeded_unknown_symbol_passes_schema_but_is_rejected_by_cross_check(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    seeded = copy.deepcopy(contracts_doc)
    seeded["contracts"][0]["symbol"] = "TotallyInventedSymbolName"

    schema_result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert schema_result.ok, (
        "seeded fixture should still be schema-valid (shape unchanged) -- "
        f"got: {schema_result.format_report()}"
    )

    findings = _cross_check(seeded, behavior_ids, port_names, known_symbols)
    assert any("TotallyInventedSymbolName" in f for f in findings), findings


def test_seeded_unknown_behavior_ref_passes_schema_but_is_rejected_by_cross_check(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    seeded = copy.deepcopy(contracts_doc)
    target = next(c for c in seeded["contracts"] if c.get("behavior_ref"))
    target["behavior_ref"] = "nonexistent_transition_id"

    schema_result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert schema_result.ok, schema_result.format_report()

    findings = _cross_check(seeded, behavior_ids, port_names, known_symbols)
    assert any("nonexistent_transition_id" in f for f in findings), findings


def test_seeded_unknown_port_ref_passes_schema_but_is_rejected_by_cross_check(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    seeded = copy.deepcopy(contracts_doc)
    target = next(c for c in seeded["contracts"] if c.get("port_ref"))
    target["port_ref"] = "NotARealPortName"

    schema_result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert schema_result.ok, schema_result.format_report()

    findings = _cross_check(seeded, behavior_ids, port_names, known_symbols)
    assert any("NotARealPortName" in f for f in findings), findings


def test_cross_check_still_passes_when_nothing_is_seeded(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    # Sanity: the seeded-fixture tests above aren't false-positive generators.
    findings = _cross_check(contracts_doc, behavior_ids, port_names, known_symbols)
    assert findings == []


# --------------------------------------------------------------------------
# Negative fixture 3 (cross-check-level, policy-element-specific): a
# `behavior_ref` pointing at a nonexistent *policy-element-shaped* id (a
# plausible typo of the real `fault_freeze` policy_elements id, not merely a
# nonexistent transition id) is REJECTED by `_cross_check`.
#
# The negative-test requirement is "(a) a dangling policy reference ... is correctly
# rejected/flagged". `test_seeded_unknown_behavior_ref_passes_schema_but_is_rejected_by_cross_check`
# above already exercises this same code path (behavior_ids is one unified
# set including policy_elements ids, per trace.load_behavior_element_ids),
# but that fixture's name/framing is specifically about a nonexistent
# "transition" id and does not make the policy-element coverage claim
# explicit or auditable. This test closes that clarity gap by seeding
# specifically on `epb_tick_fault_handling` (the contract whose real
# `behavior_ref` is `fault_freeze`, a policy_elements id) with a
# policy-element-shaped typo.
# --------------------------------------------------------------------------


def test_seeded_dangling_policy_element_behavior_ref_is_rejected_by_cross_check(
    contracts_doc, behavior_ids, port_names, known_symbols
):
    seeded = copy.deepcopy(contracts_doc)
    target = next(c for c in seeded["contracts"] if c.get("id") == "epb_tick_fault_handling")
    assert target["behavior_ref"] == "fault_freeze", (
        "test assumption: epb_tick_fault_handling's real behavior_ref is the "
        "fault_freeze policy_elements id"
    )
    target["behavior_ref"] = "fault_freze"  # plausible typo, not a real id

    schema_result = schema.validate_data(seeded, "contracts", REFERENCE_PATH, source_label="seeded")
    assert schema_result.ok, (
        "seeded fixture should still be schema-valid (shape unchanged) -- "
        f"got: {schema_result.format_report()}"
    )
    assert "fault_freze" not in behavior_ids, (
        "sanity: the typo must not accidentally collide with a real id"
    )

    findings = _cross_check(seeded, behavior_ids, port_names, known_symbols)
    assert any("fault_freze" in f for f in findings), findings
