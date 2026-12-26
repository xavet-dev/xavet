"""Tests for tools.harness.arxml (Task 4: canonical architecture loader).

Covers:
* both ARXML files (extracted + authored) parse without error;
* the extracted file's graph holds the remediated derived subset: the 14
  Epb ports (5 provided + 9 required) as P-/R-PORT-PROTOTYPEs owned by the
  Epb component type, the Ssm/Susp peer ports, the Chassis composition
  with its three outer ports, and the 11 assembly + 3 delegation
  connectors whose endpoints resolve through the standard instance
  references (PROVENANCE.md, "Remediation"); the upstream
  PORT-PROTOTYPE-BLUEPRINTs are not projected as ports;
* a connector reference that resolves to no prototype or port is refused
  with a ValueError naming it, never dropped;
* the authored file's graph holds the runnable, the timing event, and the
  EpbSwitchPos port (decoded position of a 3-position spring-return rocker
  switch, {Neutral, ApplyPull, ReleasePush}), and everything sourced from it
  is tagged "authored" while everything from the extracted file is tagged
  "extracted";
* enum-literal extraction for BrkActrMod1 (provided port, always present)
  and BrkReqTyp1 (SsmReqTypToEpb, one of the 9 corroborated required ports
  -- survived Task 2's corroboration); and an explicit check that VehMtnSt1
  is *not* present in the extracted subset, because VehMtnSt has zero
  connector evidence tying it to Epb (excluded as ESC-coupled / dynamic-
  apply, per PROVENANCE.md's scope-correction note) -- this is asserted
  rather than assumed.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tools.harness import arxml
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTRACTED_PATH = REPO_ROOT / "reference" / "epb" / "arch" / "Epb_ConfigI.arxml"
AUTHORED_PATH = REPO_ROOT / "reference" / "epb" / "arch" / "Epb_ConfigI_authored.arxml"

# The 14-port Config-I subset actually produced by Task 2 (5 provided + 9
# required) -- see reference/epb/PROVENANCE.md, "Scope correction vs. the
# earlier manual research doc".
EXTRACTED_PROVIDED_PORTS = {
    "EpbActrFltSt",
    "EpbActrMod",
    "EpbActrTq",
    "EpbBtnCtrlSt",
    "EpbDrvrActvnIndcn",
}
EXTRACTED_REQUIRED_PORTS = {
    "EpbActvn",
    "SsmReqTypToEpb",
    "SsmStToEpb",
    "VehBrkTqReqToEpb",
    "VehBrkTqGrdtReqToEpb",
    "OperMod",
    "VehHldSt",
    "PrkgBrkAppldIndcn",
    "BodyPitchAgAbsltEstimd",
}
EXTRACTED_PORTS = EXTRACTED_PROVIDED_PORTS | EXTRACTED_REQUIRED_PORTS

# The derived SwComponentTypes package (PROVENANCE.md, "Remediation"):
# upstream's DEST for Epb/Ssm/Susp is COMPOSITION-SW-COMPONENT-TYPE, and
# Chassis is the composition whose short name prefixes every connector ref.
EXTRACTED_COMPONENT_KIND = "COMPOSITION-SW-COMPONENT-TYPE"
COMPOSITION = "Chassis"
COMPOSITION_OUTER_PORTS = {"EpbActvn", "EpbDrvrActvnIndcn", "OperMod"}


# --------------------------------------------------------------------------
# Both files parse
# --------------------------------------------------------------------------


@needs_derived_subset
def test_both_arxml_files_parse_without_error():
    ET.parse(str(EXTRACTED_PATH))
    ET.parse(str(AUTHORED_PATH))


def test_default_paths_are_cwd_independent(monkeypatch, tmp_path):
    # DEFAULT_EXTRACTED_PATH / DEFAULT_AUTHORED_PATH must be anchored via
    # REPO_ROOT (like every sibling harness module), not bare CWD-relative
    # strings -- otherwise load_canonical_graph()'s defaults would silently
    # misresolve when invoked from outside the repo root.
    monkeypatch.chdir(tmp_path)
    assert arxml.DEFAULT_EXTRACTED_PATH.is_absolute()
    assert arxml.DEFAULT_AUTHORED_PATH.is_absolute()
    assert arxml.DEFAULT_EXTRACTED_PATH == EXTRACTED_PATH
    assert arxml.DEFAULT_AUTHORED_PATH == AUTHORED_PATH
    assert arxml.DEFAULT_AUTHORED_PATH.exists()


@needs_derived_subset
def test_the_default_extracted_document_exists():
    assert arxml.DEFAULT_EXTRACTED_PATH.exists()


@needs_derived_subset
def test_load_canonical_graph_succeeds():
    graph = arxml.load_canonical_graph(EXTRACTED_PATH, AUTHORED_PATH)
    assert isinstance(graph, arxml.CanonicalGraph)


# --------------------------------------------------------------------------
# Extracted subset content (Task 2's real result, not the older 24-port
# assumption)
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def graph() -> arxml.CanonicalGraph:
    built_file(DERIVED_SUBSET)
    return arxml.load_canonical_graph(EXTRACTED_PATH, AUTHORED_PATH)


def test_extracted_epb_owns_exactly_the_14_corroborated_ports(graph):
    epb_ports = {
        p.name for p in graph.ports if p.provenance == "extracted" and p.owner_component == "Epb"
    }
    assert epb_ports == EXTRACTED_PORTS
    assert len(epb_ports) == 14
    assert graph.component("Epb", provenance="extracted").ports == sorted(EXTRACTED_PORTS)


def test_extracted_provided_ports_are_p_port_prototypes_of_epb(graph):
    for name in EXTRACTED_PROVIDED_PORTS:
        port = graph.port(name, owner="Epb")
        assert port is not None, name
        assert port.provenance == "extracted"
        assert port.kind == "P-PORT-PROTOTYPE"
        assert port.direction == "P"
        assert port.owner_component == "Epb"


def test_extracted_required_ports_are_r_port_prototypes_of_epb(graph):
    for name in EXTRACTED_REQUIRED_PORTS:
        port = graph.port(name, owner="Epb")
        assert port is not None, name
        assert port.provenance == "extracted"
        assert port.kind == "R-PORT-PROTOTYPE"
        assert port.direction == "R"
        assert port.owner_component == "Epb"


def test_extracted_port_direction_source_is_read_back_from_the_derivation_sdg(graph):
    # ADMIN-DATA/SDGS/SDG[GID=XAVET-DERIVATION]/SD[GID=direction-source] --
    # the place the schema provides for what EPB-DIRECTION SOURCE="..."
    # used to carry (PROVENANCE.md, "Remediation").
    by_owner: dict[str, set[str]] = {}
    for port in graph.ports:
        if port.provenance == "extracted":
            by_owner.setdefault(port.owner_component, set()).add(port.direction_source)
    assert by_owner["Epb"] == {"assembly-connector", "delegation-declared"}
    assert by_owner["Ssm"] == {"assembly-connector-peer"}
    assert by_owner["Susp"] == {"assembly-connector-peer"}
    assert by_owner[COMPOSITION] == {"delegation-outer"}
    # The four values are exactly the ones the extractor defines (the reader
    # imports them rather than spelling its own).
    assert set().union(*by_owner.values()) == set(arxml.EXTRACTED_DIRECTION_SOURCES)
    assert arxml.AUTHORED_DIRECTION_SOURCE not in arxml.EXTRACTED_DIRECTION_SOURCES
    # The three delegated Epb ports are exactly the composition's outer ports.
    delegated = {
        p.name
        for p in graph.ports
        if p.owner_component == "Epb" and p.direction_source == "delegation-declared"
    }
    assert delegated == COMPOSITION_OUTER_PORTS


def test_blueprints_are_not_projected_as_ports(graph):
    # The 14 upstream PORT-PROTOTYPE-BLUEPRINTs stay in the file (the
    # reference is a subset of upstream) but are ports of no component and
    # were only ever a carrier for the direction annotation.
    assert all(p.kind in ("P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE") for p in graph.ports)
    assert all(p.owner_component for p in graph.ports)
    assert all(p.direction in ("P", "R") for p in graph.ports)


def test_extracted_graph_has_interfaces_types_connectors(graph):
    extracted_interfaces = [i for i in graph.interfaces if i.provenance == "extracted"]
    extracted_types = [t for t in graph.data_types if t.provenance == "extracted"]
    extracted_connectors = [c for c in graph.connectors if c.provenance == "extracted"]
    assert len(extracted_interfaces) == 14  # one interface per Epb port in this subset
    assert len(extracted_types) >= 1
    assert len(extracted_connectors) == 14  # one connector per Epb port in this subset
    assert sum(c.kind == "ASSEMBLY-SW-CONNECTOR" for c in extracted_connectors) == 11
    assert sum(c.kind == "DELEGATION-SW-CONNECTOR" for c in extracted_connectors) == 3

    # Every extracted connector references "Epb" as one endpoint.
    for c in extracted_connectors:
        assert any(comp == "Epb" for comp, _port in c.endpoints)

    # Every extracted port's interface is one the extracted file defines.
    interface_names = {i.name for i in extracted_interfaces}
    for port in graph.ports:
        if port.provenance == "extracted":
            assert port.interface_name in interface_names, port


def test_every_connector_endpoint_resolves_to_an_existing_component_port(graph):
    ports_by_component = {
        c.name: set(c.ports) for c in graph.components if c.provenance == "extracted"
    }
    for connector in graph.connectors:
        assert connector.provenance == "extracted"
        assert len(connector.endpoints) == 2, connector
        for component, port in connector.endpoints:
            assert port in ports_by_component[component], (connector.name, component, port)
            assert graph.port(port, owner=component).provenance == "extracted"
        if connector.kind == "ASSEMBLY-SW-CONNECTOR":
            # Provider first, requester second: a P-port of one prototype
            # to an R-port of another.
            (prov_comp, prov_port), (req_comp, req_port) = connector.endpoints
            assert prov_comp != req_comp
            assert graph.port(prov_port, owner=prov_comp).direction == "P"
            assert graph.port(req_port, owner=req_comp).direction == "R"
            assert COMPOSITION not in (prov_comp, req_comp)
        else:
            # One inner endpoint plus the composition's own port as the outer.
            (inner_comp, inner_port), (outer_comp, outer_port) = connector.endpoints
            assert inner_comp == "Epb"
            assert outer_comp == COMPOSITION
            assert outer_port == inner_port
            assert outer_port in COMPOSITION_OUTER_PORTS


def test_extracted_components_are_the_derived_types_and_the_composition(graph):
    extracted_components = {c.name: c for c in graph.components if c.provenance == "extracted"}
    assert set(extracted_components) == {"Epb", "Ssm", "Susp", COMPOSITION}
    for c in extracted_components.values():
        assert c.kind == EXTRACTED_COMPONENT_KIND
        assert c.ports, c.name  # every derived type states its ports
        assert c.note.startswith("Derived "), c.note  # the DESC says it is derived
    assert set(extracted_components[COMPOSITION].ports) == COMPOSITION_OUTER_PORTS
    assert len(extracted_components["Ssm"].ports) == 10
    assert extracted_components["Susp"].ports == ["BodyPitchAgAbsltEstimd"]


def test_data_types_carry_the_actual_parsed_tag_as_kind(graph):
    # `kind` must reflect the real parsed element tag, not an assumed constant -- this is what
    # lets tools/harness/epb_manifest_builder.py derive the ARXML entity locator from the actual
    # data instead of hardcoding it.
    dt = next(t for t in graph.data_types if t.name == "BrkActrMod1")
    assert dt.kind == "APPLICATION-PRIMITIVE-DATA-TYPE"
    for data_type in graph.data_types:
        assert data_type.kind in (
            "APPLICATION-PRIMITIVE-DATA-TYPE",
            "APPLICATION-ARRAY-DATA-TYPE",
            "APPLICATION-RECORD-DATA-TYPE",
        )


# --------------------------------------------------------------------------
# Authored content: runnable, event, EpbSwitchPos, all tagged "authored"
# --------------------------------------------------------------------------


def test_authored_component_carries_the_actual_parsed_tag_as_kind(graph):
    epb = next(c for c in graph.components if c.provenance == "authored" and c.name == "EpbCtrl")
    # R22-11 declares ATOMIC-SW-COMPONENT-TYPE abstract; the authored
    # component is the concrete APPLICATION-SW-COMPONENT-TYPE.
    assert epb.kind == "APPLICATION-SW-COMPONENT-TYPE"


def test_authored_graph_has_the_tick_runnable_linked_to_a_c_symbol(graph):
    authored_runnables = [r for r in graph.runnables if r.provenance == "authored"]
    assert len(authored_runnables) == 1
    runnable = authored_runnables[0]
    assert runnable.name == "Epb_Tick"
    assert runnable.symbol == "Epb_Tick"
    assert runnable.owner_component == "EpbCtrl"


def test_authored_graph_has_a_timing_event_triggering_the_runnable(graph):
    authored_events = [e for e in graph.events if e.provenance == "authored"]
    assert len(authored_events) == 1
    event = authored_events[0]
    assert event.kind == "TIMING-EVENT"
    assert event.runnable_ref is not None
    assert event.runnable_ref.endswith("/Epb_Tick")
    assert event.period is not None


def test_authored_graph_has_epb_switch_pos_as_a_required_port(graph):
    port = graph.port("EpbSwitchPos")
    assert port is not None
    assert port.provenance == "authored"
    assert port.kind == "R-PORT-PROTOTYPE"
    assert port.direction == "R"
    assert port.owner_component == "EpbCtrl"


def test_epb_switch_pos_is_distinct_from_the_extracted_output_ports(graph):
    # The plan is explicit that EpbSwitchPos (decoded switch-position input)
    # must never be confused with EpbBtnCtrlSt / EpbDrvrActvnIndcn
    # (interpreted outputs).
    switch_pos = graph.port("EpbSwitchPos")
    btn_ctrl_st = graph.port("EpbBtnCtrlSt", owner="Epb")
    drvr_actvn_indcn = graph.port("EpbDrvrActvnIndcn", owner="Epb")
    assert switch_pos.name not in (btn_ctrl_st.name, drvr_actvn_indcn.name)
    assert switch_pos.provenance == "authored"
    assert btn_ctrl_st.provenance == "extracted" and btn_ctrl_st.direction == "P"
    assert drvr_actvn_indcn.provenance == "extracted" and drvr_actvn_indcn.direction == "P"
    assert switch_pos.direction == "R"


def test_epb_switch_pos1_enum_literals_are_the_three_position_rocker_set(graph):
    # The switch is a 3-position spring-return rocker, already decoded to a logical
    # position -- not a 2-position level-checked button.
    literals = graph.enum_literals("EpbSwitchPosSt1")
    assert literals == ["Neutral", "ApplyPull", "ReleasePush"]


def test_authored_component_definition_is_tagged_authored(graph):
    authored_epb = graph.component("EpbCtrl", provenance="authored")
    assert authored_epb is not None
    assert authored_epb.provenance == "authored"
    assert "EpbSwitchPos" in authored_epb.ports
    assert authored_epb.kind == "APPLICATION-SW-COMPONENT-TYPE"
    # The extracted, derived "Epb" (at /Epb_ConfigI/SwComponentTypes/Epb)
    # coexists as a separate, extracted-tagged entry -- the two are not
    # merged, since upstream and our authored addition are genuinely
    # different sources of truth about the same real-world component, and
    # the authored file does not restate the extracted ports. Since the
    # rename of 2026-12-19 the authored one is named EpbCtrl, so the two no
    # longer share a name (PROVENANCE.md, "Rename (2026-12-19)").
    extracted_epb = graph.component("Epb", provenance="extracted")
    assert extracted_epb is not None
    assert extracted_epb.provenance == "extracted"
    assert extracted_epb.kind == EXTRACTED_COMPONENT_KIND
    assert not set(authored_epb.ports) & set(extracted_epb.ports)


@needs_derived_subset
def test_no_component_type_name_is_shared_by_two_packages():
    # Rename of 2026-12-19 (PROVENANCE.md): the authored atomic component was
    # once named "Epb" like the extracted composition. AUTOSAR allows it across
    # packages, but some tools keep all component types in one package and
    # cannot import two with the same name. Read the files, not the loader's
    # graph, so a clash is caught whatever the loader does with it.
    ns = {"ar": "http://autosar.org/schema/r4.0"}
    component_tags = (
        "APPLICATION-SW-COMPONENT-TYPE",
        "COMPOSITION-SW-COMPONENT-TYPE",
        "SENSOR-ACTUATOR-SW-COMPONENT-TYPE",
        "SERVICE-SW-COMPONENT-TYPE",
        "COMPLEX-DEVICE-DRIVER-SW-COMPONENT-TYPE",
        "ECU-ABSTRACTION-SW-COMPONENT-TYPE",
        "NV-BLOCK-SW-COMPONENT-TYPE",
        "PARAMETER-SW-COMPONENT-TYPE",
    )
    names: list[str] = []
    for path in (EXTRACTED_PATH, AUTHORED_PATH):
        root = ET.parse(str(path)).getroot()
        for tag in component_tags:
            for element in root.iter(f"{{{ns['ar']}}}{tag}"):
                names.append(element.findtext("ar:SHORT-NAME", namespaces=ns))
    # Non-vacuous: both files contribute component types.
    assert "EpbCtrl" in names and COMPOSITION in names
    duplicates = sorted({name for name in names if names.count(name) > 1})
    assert duplicates == [], f"component-type names used twice: {duplicates}"


def test_every_authored_element_carries_an_authored_provenance_marker():
    root = ET.parse(str(AUTHORED_PATH)).getroot()
    ns = {"ar": "http://autosar.org/schema/r4.0"}
    # File-level marker. R22-11's ADMIN-DATA admits no DESC, so the marker
    # lives in the schema's own extension point, ADMIN-DATA/SDGS/SDG/SD.
    assert root.find("ar:ADMIN-DATA/ar:DESC", ns) is None
    top_sd = root.find(
        "ar:ADMIN-DATA/ar:SDGS/ar:SDG[@GID='XAVET-DERIVATION']/ar:SD[@GID='provenance']", ns
    )
    assert top_sd is not None
    assert "AUTHORED" in (top_sd.text or "")

    # Every named element with its own DESC must repeat the marker.
    named_tags = (
        "SENDER-RECEIVER-INTERFACE",
        "APPLICATION-PRIMITIVE-DATA-TYPE",
        "COMPU-METHOD",
        "APPLICATION-SW-COMPONENT-TYPE",
        "R-PORT-PROTOTYPE",
        "SWC-INTERNAL-BEHAVIOR",
        "TIMING-EVENT",
        "RUNNABLE-ENTITY",
    )
    visited: set[str] = set()
    for elem in root.iter():
        local = elem.tag.rsplit("}", 1)[-1]
        if local not in named_tags:
            continue
        visited.add(local)
        desc = elem.find("ar:DESC/ar:L-2", ns)
        assert desc is not None, f"{local} is missing a DESC provenance marker"
        assert "AUTHORED" in (desc.text or ""), f"{local} DESC does not say AUTHORED"
    # Every tag in named_tags must actually have been visited -- a renamed
    # element would otherwise silently drop out of the loop.
    assert visited == set(named_tags), set(named_tags) - visited


# --------------------------------------------------------------------------
# Enum-literal extraction
# --------------------------------------------------------------------------


def test_brk_actr_mod1_enum_literals_present_on_provided_actuator_mode_port(graph):
    # BrkActrMod1 backs EpbActrMod, a PROVIDED port -- unaffected by the
    # required-port corroboration corrections, so it must be present.
    literals = graph.enum_literals("BrkActrMod1")
    assert literals == ["Reld", "DurgRels", "DurgApply", "Appld", "BrkgCtrlDyn"]

    port = graph.port("EpbActrMod", owner="Epb")
    assert port is not None
    assert port.direction == "P"
    dt = next(t for t in graph.data_types if t.name == "BrkActrMod1")
    assert dt.compu_method == "BrkActrMod1"


def test_brk_req_typ1_enum_literals_present_because_ssm_req_typ_survived(graph):
    # SsmReqTypToEpb (backed by BrkReqTyp1) is one of the 9 required ports
    # that *did* survive Task 2's connector-based corroboration -- it is
    # NOT excluded as ESC-coupled, so its enum literals must be present.
    assert "SsmReqTypToEpb" in EXTRACTED_REQUIRED_PORTS
    literals = graph.enum_literals("BrkReqTyp1")
    assert literals == ["NoReq", "CmdToEpbSet", "SpclMod"]


def test_veh_mtn_st1_is_not_present_in_the_extracted_subset(graph):
    # VehMtnSt (and its type VehMtnSt1) has zero structural connector
    # evidence tying it to Epb in the downloaded ARXML package -- it is
    # wired only to the CrsCtrlAndAcc/ESC-coupled component family and is
    # explicitly excluded from v1 scope (PROVENANCE.md, "Scope correction").
    # This is a documented absence, not an oversight: assert it explicitly
    # rather than assuming a fact that is not true of the current file.
    assert graph.enum_literals("VehMtnSt1") is None
    assert graph.port("VehMtnSt") is None
    names = {p.name for p in graph.ports}
    assert "VehMtnSt" not in names


# --------------------------------------------------------------------------
# CanonicalGraph.port(name, owner=None): owner-qualified lookup
# --------------------------------------------------------------------------


def _port(name, owner, direction):
    return arxml.Port(
        name=name,
        provenance="authored",
        kind="P-PORT-PROTOTYPE" if direction == "P" else "R-PORT-PROTOTYPE",
        direction=direction,
        direction_source=None,
        interface_name="If",
        owner_component=owner,
    )


@pytest.fixture
def two_owner_graph():
    return arxml.CanonicalGraph(
        ports=[_port("Out", "Left", "P"), _port("Out", "Right", "R"), _port("In", "Left", "R")]
    )


def test_bare_name_lookup_matching_two_owners_raises_naming_both(two_owner_graph):
    with pytest.raises(ValueError) as excinfo:
        two_owner_graph.port("Out")
    message = str(excinfo.value)
    assert "Out" in message
    assert "Left" in message and "Right" in message


def test_owner_qualified_lookup_returns_the_right_port(two_owner_graph):
    port = two_owner_graph.port("Out", owner="Right")
    assert port is not None
    assert port.owner_component == "Right"
    assert port.direction == "R"
    assert two_owner_graph.port("Out", owner="Left").direction == "P"


def test_owner_qualified_lookup_with_no_match_is_none(two_owner_graph):
    assert two_owner_graph.port("Out", owner="Middle") is None
    assert two_owner_graph.port("In", owner="Right") is None
    assert two_owner_graph.port("Nope") is None


def test_owner_qualified_lookup_matching_two_ports_of_one_owner_raises():
    """One component stating one port name twice is ambiguous even with the
    owner given; a first-match answer would be as silently wrong as the
    bare-name case."""
    graph = arxml.CanonicalGraph(ports=[_port("Out", "Left", "P"), _port("Out", "Left", "R")])
    with pytest.raises(ValueError) as excinfo:
        graph.port("Out", owner="Left")
    assert "Out" in str(excinfo.value) and "Left" in str(excinfo.value)


def test_bare_name_lookup_matching_one_port_still_returns_it(two_owner_graph):
    port = two_owner_graph.port("In")
    assert port is not None and port.owner_component == "Left"


def test_bare_name_lookup_of_a_peer_connected_epb_port_is_ambiguous(graph):
    # EpbActrFltSt is a P-port of Epb and the R-port of its peer Ssm: two
    # entities with two owner-qualified ids. The bare name names both.
    with pytest.raises(ValueError) as excinfo:
        graph.port("EpbActrFltSt")
    assert "Epb" in str(excinfo.value) and "Ssm" in str(excinfo.value)
    assert graph.port("EpbActrFltSt", owner="Epb").direction == "P"
    assert graph.port("EpbActrFltSt", owner="Ssm").direction == "R"


def test_the_ambiguous_bare_names_are_exactly_the_14_extracted_epb_ports(graph):
    # Every Epb port is wired to a peer (assembly) or to the composition's
    # outer port (delegation) of the same name; every other name -- the
    # authored ports -- is owned once. resolver.py scopes its lookups to
    # the Epb component for this reason.
    ambiguous: set[str] = set()
    for name in {p.name for p in graph.ports}:
        try:
            assert graph.port(name) is not None
        except ValueError:
            ambiguous.add(name)
    assert ambiguous == EXTRACTED_PORTS
    for name in EXTRACTED_PORTS:
        assert graph.port(name, owner="Epb").provenance == "extracted"


# --------------------------------------------------------------------------
# Connector references that do not resolve are refused, not dropped
# --------------------------------------------------------------------------


_ARXML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Pkg</SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>A</SHORT-NAME>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>Out</SHORT-NAME>
              <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</PROVIDED-INTERFACE-TREF>
            </P-PORT-PROTOTYPE>
          </PORTS>
        </APPLICATION-SW-COMPONENT-TYPE>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>B</SHORT-NAME>
          <PORTS>
            <R-PORT-PROTOTYPE>
              <SHORT-NAME>In</SHORT-NAME>
              <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</REQUIRED-INTERFACE-TREF>
            </R-PORT-PROTOTYPE>
          </PORTS>
        </APPLICATION-SW-COMPONENT-TYPE>
        <COMPOSITION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Top</SHORT-NAME>
          <PORTS>
            <R-PORT-PROTOTYPE>
              <SHORT-NAME>In</SHORT-NAME>
              <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</REQUIRED-INTERFACE-TREF>
            </R-PORT-PROTOTYPE>
          </PORTS>
          <COMPONENTS>
            <SW-COMPONENT-PROTOTYPE>
              <SHORT-NAME>a</SHORT-NAME>
              <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Pkg/A</TYPE-TREF>
            </SW-COMPONENT-PROTOTYPE>
            <SW-COMPONENT-PROTOTYPE>
              <SHORT-NAME>b</SHORT-NAME>
              <TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Pkg/B</TYPE-TREF>
            </SW-COMPONENT-PROTOTYPE>
          </COMPONENTS>
          <CONNECTORS>
            <ASSEMBLY-SW-CONNECTOR>
              <SHORT-NAME>AToB</SHORT-NAME>
              <PROVIDER-IREF>
                <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">{provider_context}</CONTEXT-COMPONENT-REF>
                <TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">{provider_port}</TARGET-P-PORT-REF>
              </PROVIDER-IREF>
              <REQUESTER-IREF>
                <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/b</CONTEXT-COMPONENT-REF>
                <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/B/In</TARGET-R-PORT-REF>
              </REQUESTER-IREF>
            </ASSEMBLY-SW-CONNECTOR>
            <DELEGATION-SW-CONNECTOR>
              <SHORT-NAME>InToB</SHORT-NAME>
              <INNER-PORT-IREF>
                <R-PORT-IN-COMPOSITION-INSTANCE-REF>
                  <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/b</CONTEXT-COMPONENT-REF>
                  <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/B/In</TARGET-R-PORT-REF>
                </R-PORT-IN-COMPOSITION-INSTANCE-REF>
              </INNER-PORT-IREF>
              <OUTER-PORT-REF DEST="R-PORT-PROTOTYPE">{outer_port}</OUTER-PORT-REF>
            </DELEGATION-SW-CONNECTOR>
          </CONNECTORS>
        </COMPOSITION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

_EMPTY_AUTHORED = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0"><AR-PACKAGES/></AUTOSAR>
"""


def _load_composition(
    tmp_path,
    provider_context="/Pkg/Top/a",
    provider_port="/Pkg/A/Out",
    outer_port="/Pkg/Top/In",
):
    extracted = tmp_path / "extracted.arxml"
    authored = tmp_path / "authored.arxml"
    extracted.write_text(
        _ARXML_TEMPLATE.format(
            provider_context=provider_context,
            provider_port=provider_port,
            outer_port=outer_port,
        ),
        encoding="utf-8",
    )
    authored.write_text(_EMPTY_AUTHORED, encoding="utf-8")
    return arxml.load_canonical_graph(extracted, authored)


def test_a_well_formed_composition_resolves_prototypes_to_types(tmp_path):
    graph = _load_composition(tmp_path)
    assert [c.name for c in graph.components] == ["A", "B", "Top"]
    assert {(c.name, tuple(c.endpoints)) for c in graph.connectors} == {
        ("AToB", (("A", "Out"), ("B", "In"))),
        ("InToB", (("B", "In"), ("Top", "In"))),
    }


def test_a_context_component_ref_naming_no_prototype_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_composition(tmp_path, provider_context="/Pkg/Top/nobody")
    message = str(excinfo.value)
    assert "/Pkg/Top/nobody" in message and "CONTEXT-COMPONENT-REF" in message
    assert "AToB" in message


def test_a_target_port_ref_naming_no_port_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_composition(tmp_path, provider_port="/Pkg/A/Missing")
    message = str(excinfo.value)
    assert "/Pkg/A/Missing" in message and "TARGET-P-PORT-REF" in message
    assert "AToB" in message


def test_a_target_port_ref_into_another_type_is_refused(tmp_path):
    # The port exists, but on B, not on the prototype's type A.
    with pytest.raises(ValueError) as excinfo:
        _load_composition(tmp_path, provider_port="/Pkg/B/In")
    assert "/Pkg/B/In" in str(excinfo.value)


def test_an_outer_port_ref_naming_no_composition_port_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_composition(tmp_path, outer_port="/Pkg/Top/Missing")
    message = str(excinfo.value)
    assert "/Pkg/Top/Missing" in message and "OUTER-PORT-REF" in message
    assert "InToB" in message


def _load_edited(tmp_path, replacements, authored=_EMPTY_AUTHORED):
    """The well-formed template with each ``(old, new)`` applied exactly once,
    beside ``authored``; a typo in a replacement fails here, not downstream."""
    text = _ARXML_TEMPLATE.format(
        provider_context="/Pkg/Top/a", provider_port="/Pkg/A/Out", outer_port="/Pkg/Top/In"
    )
    for old, new in replacements:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    extracted = tmp_path / "extracted.arxml"
    extracted.write_text(text, encoding="utf-8")
    authored_path = tmp_path / "authored.arxml"
    authored_path.write_text(authored, encoding="utf-8")
    return arxml.load_canonical_graph(extracted, authored_path)


def test_a_target_port_ref_whose_tag_disagrees_with_the_ports_kind_is_refused(tmp_path):
    # The requester end spelled as TARGET-R-PORT-REF but pointing at A's P-port.
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    '<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/b</CONTEXT-COMPONENT-REF>\n'
                    '                <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/B/In</TARGET-R-PORT-REF>\n'
                    "              </REQUESTER-IREF>",
                    '<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/a</CONTEXT-COMPONENT-REF>\n'
                    '                <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/A/Out</TARGET-R-PORT-REF>\n'
                    "              </REQUESTER-IREF>",
                )
            ],
        )
    message = str(excinfo.value)
    assert "AToB" in message and "/Pkg/A/Out" in message
    assert "names a P-PORT-PROTOTYPE" in message and "TARGET-P-PORT-REF" in message


def test_a_target_port_ref_whose_dest_disagrees_with_the_ports_kind_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    '<TARGET-P-PORT-REF DEST="P-PORT-PROTOTYPE">{provider_port}'.replace(
                        "{provider_port}", "/Pkg/A/Out"
                    ),
                    '<TARGET-P-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/A/Out',
                )
            ],
        )
    message = str(excinfo.value)
    assert (
        "AToB" in message
        and "DEST='R-PORT-PROTOTYPE'" in message
        and "names a P-PORT-PROTOTYPE" in message
    )


def test_a_delegation_whose_outer_port_kind_differs_from_the_inner_ports_is_refused(tmp_path):
    # The composition's own In becomes a P-port; the inner B/In stays an R-port.
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    "<R-PORT-PROTOTYPE>\n              <SHORT-NAME>In</SHORT-NAME>\n"
                    '              <REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</REQUIRED-INTERFACE-TREF>\n'
                    "            </R-PORT-PROTOTYPE>\n          </PORTS>\n          <COMPONENTS>",
                    "<P-PORT-PROTOTYPE>\n              <SHORT-NAME>In</SHORT-NAME>\n"
                    '              <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</PROVIDED-INTERFACE-TREF>\n'
                    "            </P-PORT-PROTOTYPE>\n          </PORTS>\n          <COMPONENTS>",
                ),
                (
                    '<OUTER-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/Top/In</OUTER-PORT-REF>',
                    '<OUTER-PORT-REF DEST="P-PORT-PROTOTYPE">/Pkg/Top/In</OUTER-PORT-REF>',
                ),
            ],
        )
    message = str(excinfo.value)
    assert "InToB" in message and "same-kind" in message
    assert "is a P-PORT-PROTOTYPE" in message and "is a R-PORT-PROTOTYPE" in message


def test_an_outer_port_ref_whose_dest_disagrees_with_the_ports_kind_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    '<OUTER-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/Top/In</OUTER-PORT-REF>',
                    '<OUTER-PORT-REF DEST="P-PORT-PROTOTYPE">/Pkg/Top/In</OUTER-PORT-REF>',
                )
            ],
        )
    assert "InToB" in str(excinfo.value) and "DEST='P-PORT-PROTOTYPE'" in str(excinfo.value)


def test_a_port_with_neither_interface_tref_is_refused_naming_its_path(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    '<PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Pkg/If</PROVIDED-INTERFACE-TREF>\n'
                    "            </P-PORT-PROTOTYPE>",
                    "</P-PORT-PROTOTYPE>",
                )
            ],
        )
    message = str(excinfo.value)
    assert "A/Out" in message and "PROVIDED-INTERFACE-TREF" in message


def test_a_type_tref_naming_no_component_type_is_refused(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        _load_edited(
            tmp_path,
            [
                (
                    '<TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Pkg/A</TYPE-TREF>',
                    '<TYPE-TREF DEST="APPLICATION-SW-COMPONENT-TYPE">/Pkg/Nobody</TYPE-TREF>',
                )
            ],
        )
    message = str(excinfo.value)
    assert "/Pkg/Top/a" in message and "/Pkg/Nobody" in message and "TYPE-TREF" in message


def test_an_assembly_connector_missing_an_iref_is_refused(tmp_path):
    with pytest.raises(ValueError, match="AToB: missing PROVIDER-IREF"):
        _load_edited(
            tmp_path,
            [
                ("<PROVIDER-IREF>", "<PROVIDER-IREF-MISSPELT>"),
                ("</PROVIDER-IREF>", "</PROVIDER-IREF-MISSPELT>"),
            ],
        )


def test_a_delegation_connector_missing_its_inner_instance_ref_or_outer_port_ref_is_refused(
    tmp_path,
):
    with pytest.raises(
        ValueError, match="InToB: missing INNER-PORT-IREF instance reference or OUTER-PORT-REF"
    ):
        _load_edited(
            tmp_path,
            [
                (
                    '<R-PORT-IN-COMPOSITION-INSTANCE-REF>\n                  <CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/b</CONTEXT-COMPONENT-REF>\n'
                    '                  <TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/B/In</TARGET-R-PORT-REF>\n'
                    "                </R-PORT-IN-COMPOSITION-INSTANCE-REF>\n",
                    "",
                )
            ],
        )
    with pytest.raises(
        ValueError, match="InToB: missing INNER-PORT-IREF instance reference or OUTER-PORT-REF"
    ):
        _load_edited(
            tmp_path,
            [('<OUTER-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/Top/In</OUTER-PORT-REF>\n', "")],
        )


def test_an_instance_ref_lacking_its_context_or_target_is_refused(tmp_path):
    with pytest.raises(
        ValueError, match="AToB: instance reference lacks a CONTEXT-COMPONENT-REF or a TARGET-"
    ):
        _load_edited(
            tmp_path,
            [
                (
                    '<CONTEXT-COMPONENT-REF DEST="SW-COMPONENT-PROTOTYPE">/Pkg/Top/a</CONTEXT-COMPONENT-REF>\n',
                    "",
                )
            ],
        )
    with pytest.raises(
        ValueError, match="AToB: instance reference lacks a CONTEXT-COMPONENT-REF or a TARGET-"
    ):
        _load_edited(
            tmp_path,
            [
                (
                    '<TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">/Pkg/B/In</TARGET-R-PORT-REF>\n              </REQUESTER-IREF>',
                    "</REQUESTER-IREF>",
                )
            ],
        )


def test_the_same_owner_and_port_name_in_both_files_is_refused(tmp_path):
    # An authored A owning Out beside the extracted A owning Out: an
    # owner-qualified lookup (the resolver's `owner=Epb`) could no longer
    # tell them apart.
    authored = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0"><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Authored</SHORT-NAME>
<ELEMENTS><APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>A</SHORT-NAME><PORTS>
<R-PORT-PROTOTYPE><SHORT-NAME>Out</SHORT-NAME>
<REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Authored/If</REQUIRED-INTERFACE-TREF></R-PORT-PROTOTYPE>
<R-PORT-PROTOTYPE><SHORT-NAME>Other</SHORT-NAME>
<REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">/Authored/If</REQUIRED-INTERFACE-TREF></R-PORT-PROTOTYPE>
</PORTS></APPLICATION-SW-COMPONENT-TYPE></ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>
"""
    with pytest.raises(ValueError) as excinfo:
        _load_edited(tmp_path, [], authored=authored)
    message = str(excinfo.value)
    assert "A/Out" in message and "more than once" in message and "A/Other" not in message
    # The same authored component with a disjoint port name loads.
    graph = _load_edited(
        tmp_path,
        [],
        authored=authored.replace("<SHORT-NAME>Out</SHORT-NAME>", "<SHORT-NAME>Out2</SHORT-NAME>"),
    )
    assert graph.port("Out", owner="A").provenance == "extracted"
    assert graph.port("Out2", owner="A").provenance == "authored"


def test_direction_source_defaults_to_none_for_an_extracted_port_without_the_sdg_and_to_the_authored_value(
    tmp_path, graph
):
    # The template's ports carry no derivation SDG: extracted -> None.
    template_graph = _load_edited(tmp_path, [])
    assert {p.direction_source for p in template_graph.ports} == {None}
    # The committed authored EpbSwitchPos carries none either: authored -> the reader's default.
    assert arxml.AUTHORED_DIRECTION_SOURCE == "authored-component-port"
    switch = graph.port("EpbSwitchPos", owner="EpbCtrl")
    assert switch.provenance == "authored"
    assert switch.direction_source == arxml.AUTHORED_DIRECTION_SOURCE
    assert {p.direction_source for p in graph.ports if p.provenance == "authored"} == {
        arxml.AUTHORED_DIRECTION_SOURCE
    }


# --------------------------------------------------------------------------
# References read to their last segment, absolute or bare (M3C-0, Task 1)
# --------------------------------------------------------------------------

# One interface whose data element is typed, one data type naming a
# compu-method and a unit, and the compu-method itself: the three reference
# fields the graph keeps beyond the port interface TREFs. ``{type_ref}``,
# ``{compu_ref}`` and ``{unit_ref}`` take either spelling.
_TYPED_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Pkg</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>PortInterfaces</SHORT-NAME>
          <ELEMENTS>
            <SENDER-RECEIVER-INTERFACE>
              <SHORT-NAME>If</SHORT-NAME>
              <IS-SERVICE>false</IS-SERVICE>
              <DATA-ELEMENTS>
                <VARIABLE-DATA-PROTOTYPE>
                  <SHORT-NAME>Sig</SHORT-NAME>
                  <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">{type_ref}</TYPE-TREF>
                </VARIABLE-DATA-PROTOTYPE>
              </DATA-ELEMENTS>
            </SENDER-RECEIVER-INTERFACE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>ApplicationDataTypes</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-PRIMITIVE-DATA-TYPE>
              <SHORT-NAME>Ty</SHORT-NAME>
              <CATEGORY>VALUE</CATEGORY>
              <SW-DATA-DEF-PROPS>
                <SW-DATA-DEF-PROPS-VARIANTS>
                  <SW-DATA-DEF-PROPS-CONDITIONAL>
                    <COMPU-METHOD-REF DEST="COMPU-METHOD">{compu_ref}</COMPU-METHOD-REF>
                    <UNIT-REF DEST="UNIT">{unit_ref}</UNIT-REF>
                  </SW-DATA-DEF-PROPS-CONDITIONAL>
                </SW-DATA-DEF-PROPS-VARIANTS>
              </SW-DATA-DEF-PROPS>
            </APPLICATION-PRIMITIVE-DATA-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
        <AR-PACKAGE>
          <SHORT-NAME>CompuMethods</SHORT-NAME>
          <ELEMENTS>
            <COMPU-METHOD>
              <SHORT-NAME>Cm</SHORT-NAME>
              <CATEGORY>TEXTTABLE</CATEGORY>
              <COMPU-INTERNAL-TO-PHYS>
                <COMPU-SCALES>
                  <COMPU-SCALE>
                    <COMPU-CONST><VT>Off</VT></COMPU-CONST>
                  </COMPU-SCALE>
                  <COMPU-SCALE>
                    <COMPU-CONST><VT>On</VT></COMPU-CONST>
                  </COMPU-SCALE>
                </COMPU-SCALES>
              </COMPU-INTERNAL-TO-PHYS>
            </COMPU-METHOD>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

_ABSOLUTE_SPELLING = {
    "type_ref": "/Pkg/ApplicationDataTypes/Ty",
    "compu_ref": "/Pkg/CompuMethods/Cm",
    "unit_ref": "/Pkg/Units/NoUnit",
}
_BARE_SPELLING = {"type_ref": "Ty", "compu_ref": "Cm", "unit_ref": "NoUnit"}


def _load_typed(tmp_path, spelling):
    extracted = tmp_path / f"typed-{len(list(tmp_path.iterdir()))}.arxml"
    extracted.write_text(_TYPED_TEMPLATE.format(**spelling), encoding="utf-8")
    authored = tmp_path / "authored.arxml"
    authored.write_text(_EMPTY_AUTHORED, encoding="utf-8")
    return arxml.load_canonical_graph(extracted, authored)


def _reference_fields(graph):
    """The three reference-valued fields, as the graph stores them."""
    return (
        [(i.name, i.type_name) for i in graph.interfaces],
        [(d.name, d.compu_method, d.unit) for d in graph.data_types],
    )


def test_an_absolute_and_a_bare_reference_spelling_read_to_the_same_graph(tmp_path):
    # ``resolver`` joins interface -> data type -> compu-method by name, so
    # the reader must keep the short name whichever way a document spells the
    # reference; both spellings collapse to the same three fields.
    absolute = _load_typed(tmp_path, _ABSOLUTE_SPELLING)
    bare = _load_typed(tmp_path, _BARE_SPELLING)
    assert (
        _reference_fields(absolute)
        == _reference_fields(bare)
        == (
            [("If", "Ty")],
            [("Ty", "Cm", "NoUnit")],
        )
    )
    assert absolute == bare


@pytest.mark.parametrize("spelling", [_ABSOLUTE_SPELLING, _BARE_SPELLING], ids=["absolute", "bare"])
def test_the_name_join_reaches_the_enum_literals_under_either_spelling(tmp_path, spelling):
    graph = _load_typed(tmp_path, spelling)
    (data_type,) = graph.data_types
    assert graph.enum_literals(data_type.compu_method) == ["Off", "On"]
    (interface,) = graph.interfaces
    assert next(d for d in graph.data_types if d.name == interface.type_name) is data_type


def test_each_reference_field_is_normalized_on_its_own(tmp_path):
    # Mixed spellings within one document read the same as pure ones.
    mixed = dict(_ABSOLUTE_SPELLING, compu_ref="Cm")
    assert _reference_fields(_load_typed(tmp_path, mixed)) == (
        [("If", "Ty")],
        [("Ty", "Cm", "NoUnit")],
    )


# The committed reference's three reference fields, snapshotted before the
# reader normalized them (the values were bare short names then, so the
# snapshot is what an unchanged reading must still produce). This is the
# plan's central invariant on the reader's side: absolutizing the documents
# later must not move a single one of these values.
REFERENCE_INTERFACE_TYPES = {
    "BodyPitchAg1": "Ag1",
    "BrkReqTyp1": "BrkReqTyp1",
    "EpbActrDiagRaw1": "EpbActrDiagRawSt1",
    "EpbActrFltSt1": "DevErrSt2",
    "EpbActrMod1": "BrkActrMod1",
    "EpbActrTq1": "Tq4",
    "EpbActvn1": "DevSt4",
    "EpbBtnCtrlSt1": "EpbBtnCtrlSt1",
    "EpbDrvrActvnIndcn1": "DevSt4",
    "EpbSwitchPos1": "EpbSwitchPosSt1",
    "OperModSt1": "OperModSt1",
    "PrkgBrkAppldIndcn1": "DevSt4",
    "SsmSt1": "DevErrSt2",
    "VehBrkTqGrdtReq1": "TqGrdt1",
    "VehBrkTqReq1": "Tq4",
    "VehHldSt1": "VehHldSt1",
}
REFERENCE_DATA_TYPE_REFS = {
    "Ag1": ("Ag1", "Rad"),
    "BrkActrMod1": ("BrkActrMod1", "NoUnit"),
    "BrkReqTyp1": ("BrkReqTyp1", "NoUnit"),
    "DevErrSt2": ("DevErrSt2", "NoUnit"),
    "DevSt4": ("DevSt4", "NoUnit"),
    "EpbActrDiagRawSt1": ("EpbActrDiagRawSt1", "NoUnit"),
    "EpbBtnCtrlSt1": ("EpbBtnCtrlSt1", "NoUnit"),
    "EpbSwitchPosSt1": ("EpbSwitchPosSt1", "NoUnit"),
    "OperModSt1": ("OperModSt1", "NoUnit"),
    "Tq4": ("Tq4", "NwtMtr"),
    "TqGrdt1": ("TqGrdt1", "NwtMtrPerSec"),
    "VehHldSt1": ("VehHldSt1", "NoUnit"),
}


def test_the_committed_reference_reads_to_the_snapshotted_reference_fields(graph):
    assert {i.name: i.type_name for i in graph.interfaces} == REFERENCE_INTERFACE_TYPES
    assert {d.name: (d.compu_method, d.unit) for d in graph.data_types} == REFERENCE_DATA_TYPE_REFS
    # Every stored value is a short name, never a path, whatever the documents spell.
    stored = [i.type_name for i in graph.interfaces] + [
        v for d in graph.data_types for v in (d.compu_method, d.unit)
    ]
    assert all("/" not in v for v in stored)
