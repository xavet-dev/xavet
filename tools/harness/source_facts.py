"""What the extractor reads from the upstream AUTOSAR package: the names and tables it works with,
and the facts it derives from the upstream files.

The reading half of :mod:`tools.harness.source`, whose docstring describes the whole extraction
algorithm. The facts go from here to :mod:`tools.harness.source_emit`, which writes them. This module
never imports ``source``: that one runs as ``__main__``, and importing it would load a second copy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET

UPSTREAM_ARCHIVE_FILENAME = "AUTOSAR_MOD_AISpecification.zip"
UPSTREAM_RELEASE = "AUTOSAR CP R22-11"

CHASSIS_FILE = "AUTOSAR_MOD_AISpecification_Collection_Chassis_Blueprint.arxml"
PORT_PROTO_FILE = "AUTOSAR_MOD_AISpecification_PortPrototypeBlueprint_Blueprint.arxml"
PORT_IF_FILE = "AUTOSAR_MOD_AISpecification_PortInterface_Blueprint.arxml"
APP_DT_FILE = "AUTOSAR_MOD_AISpecification_ApplicationDataType_Blueprint.arxml"
COMPU_FILE = "AUTOSAR_MOD_AISpecification_CompuMethod_Blueprint.arxml"
UNIT_FILE = "AUTOSAR_MOD_AISpecification_Unit_Standard.arxml"

REQUIRED_UPSTREAM_FILES = (
    CHASSIS_FILE,
    PORT_PROTO_FILE,
    PORT_IF_FILE,
    APP_DT_FILE,
    COMPU_FILE,
    UNIT_FILE,
)

AR_NS_URI = "http://autosar.org/schema/r4.0"
AR = f"{{{AR_NS_URI}}}"

#: The component every connector of interest must name; also the derived
#: component type emitted first.
EPB_COMPONENT = "Epb"

#: ``DEST`` of a composition reference -- and the element tag every derived
#: component type (``Epb``, its peers and the composition) is emitted as.
COMPOSITION_DEST = "COMPOSITION-SW-COMPONENT-TYPE"
_COMPONENT_TYPE_DESTS = (COMPOSITION_DEST, "ATOMIC-SW-COMPONENT-TYPE")
_CONNECTOR_DESTS = ("ASSEMBLY-SW-CONNECTOR", "DELEGATION-SW-CONNECTOR")
#: direction -> the ``P-``/``R-PORT-PROTOTYPE`` element tag, which is also the
#: ``DEST`` of every reference to such a port.
_PORT_TAG = {"P": "P-PORT-PROTOTYPE", "R": "R-PORT-PROTOTYPE"}
#: the inverse: a port tag/``DEST`` -> its direction.
_PORT_DIRECTION = {tag: direction for direction, tag in _PORT_TAG.items()}
_OPPOSITE_DIRECTION = {"P": "R", "R": "P"}

#: ``GID`` of the ``SDG`` every derived element's ``ADMIN-DATA`` carries.
DERIVATION_SDG_GID = "XAVET-DERIVATION"
#: ``GID`` of the ``SD`` in that SDG recording how a port's direction was derived.
DIRECTION_SOURCE_SD_GID = "direction-source"
#: direction-source of an ``Epb`` port at one end of an assembly connector
#: (rule 1 of the derivation table: provider end = P, requester end = R).
ASSEMBLY_DIRECTION_SOURCE = "assembly-connector"
#: direction-source of an ``Epb`` port wired only by a delegation connector
#: (rule 1: direction from ``_DECLARED_DIRECTION``).
DECLARED_DIRECTION_SOURCE = "delegation-declared"
#: direction-source of a peer port on the non-Epb end of an assembly
#: connector (rule 2: the opposite of the Epb port's).
PEER_DIRECTION_SOURCE = "assembly-connector-peer"
#: direction-source of a delegation connector's outer port on the
#: composition (rule 3: the same as the inner Epb port's).
OUTER_DIRECTION_SOURCE = "delegation-outer"

#: The direction of each ``Epb`` port wired only by a delegation connector. A
#: delegation connector links same-kind ports at two nesting levels, so it
#: does not by itself disambiguate P vs R; the direction is declared here
#: (corroborated by the companion interfaces doc) and, like every other
#: derived direction, cross-checked against the ``DEST`` of upstream's own
#: ``Epb/<port>`` ``ELEMENT-REF`` by ``_corroborate_directions``.
_DECLARED_DIRECTION = {
    "EpbActvn": "R",
    "EpbDrvrActvnIndcn": "P",
    "OperMod": "R",
}


# --------------------------------------------------------------------------
# Small XML helpers (namespace-tolerant: AUTOSAR files use a single default
# namespace, so we key off local tag names throughout).
# --------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(elem: ET.Element, local_tag: str) -> str | None:
    for child in elem:
        if _local(child.tag) == local_tag:
            return (child.text or "").strip()
    return None


def _iter_by_tag(root: ET.Element, local_tag: str):
    for elem in root.iter():
        if _local(elem.tag) == local_tag:
            yield elem


def _find_by_short_name(root: ET.Element, local_tag: str, short_name: str) -> ET.Element | None:
    for elem in _iter_by_tag(root, local_tag):
        if _child_text(elem, "SHORT-NAME") == short_name:
            return elem
    return None


def _parse(path: Path) -> ET.Element:
    return ET.parse(str(path)).getroot()


# --------------------------------------------------------------------------
# Connector-name parsing
# --------------------------------------------------------------------------


def _collection_refs(chassis_root: ET.Element, dests: tuple[str, ...]) -> set[str]:
    """The texts of every ``ELEMENT-REF`` in the Chassis collection whose
    ``DEST`` is one of ``dests``. Callers sort as they need: the connector-name
    dictionary longest-first (so ``Of<Component>`` boundaries match the longest
    component name), the composition candidates alphabetically."""
    refs: set[str] = set()
    for elem in _iter_by_tag(chassis_root, "ELEMENT-REF"):
        if elem.get("DEST") in dests:
            text = (elem.text or "").strip()
            if text:
                refs.add(text)
    return refs


def _choose_composition(composition_names: list[str], connector_refs: list[str]) -> str:
    """The upstream composition the EPB connectors belong to (rule 5 of the
    derivation table in PROVENANCE.md): the one composition whose short name
    prefixes every EPB connector reference (``<composition>/<connector>``)."""
    if not connector_refs:
        raise ValueError("no EPB connector references to choose a composition from")
    prefixing = [
        name
        for name in composition_names
        if all(ref.startswith(name + "/") for ref in connector_refs)
    ]
    if len(prefixing) != 1:
        raise ValueError(
            f"expected exactly one composition whose short name prefixes every EPB "
            f"connector reference, found {len(prefixing)} ({prefixing!r}) among "
            f"{len(composition_names)} composition references -- upstream structure changed?"
        )
    return prefixing[0]


def _epb_composition(chassis_root: ET.Element, connector_facts: list[ConnectorFact]) -> str:
    return _choose_composition(
        sorted(_collection_refs(chassis_root, (COMPOSITION_DEST,))),
        [fact.ref_name for fact in connector_facts],
    )


@dataclass(frozen=True)
class Endpoint:
    """One end of a connector: a port on a component, as the connector text
    names it (``<port>Of<component>``) and as the derived instance references
    address it (``CONTEXT-COMPONENT-REF`` the component's prototype,
    ``TARGET-*-PORT-REF`` the port on its type)."""

    component: str
    port: str


def _split_connector_name(name: str, component_names: list[str]) -> list[Endpoint]:
    """Split a connector reference name (e.g.
    ``EpbActrFltStOfEpbToEpbActrFltStOfSsm`` or
    ``EpbActvnToEpbActvnOfEpb``) into its endpoints, in left-to-right order,
    using the known component-name dictionary to disambiguate
    ``Of<Component>`` boundaries (component/port short names can themselves
    contain the substrings "Of"/"To", so a naive split is unreliable).

    Returns an empty list if the name cannot be confidently parsed.
    """
    if not component_names:
        return []
    alternation = "|".join(re.escape(c) for c in component_names)
    pattern = re.compile(r"Of(" + alternation + r")(?=To|$)")
    matches = list(pattern.finditer(name))
    if not matches:
        return []

    segments: list[Endpoint] = []
    prev_end = 0
    for m in matches:
        chunk = name[prev_end : m.start()]
        if prev_end > 0 and chunk.startswith("To"):
            chunk = chunk[2:]
        segments.append(Endpoint(m.group(1), chunk))
        prev_end = m.end()

    if len(matches) == 1:
        # Delegation connector: "<outerPort>To<innerPort>Of<component>".
        # By convention in this spec the inner port short name equals the
        # outer port short name, i.e. body == "<port>To<port>". Solve for
        # the repeated prefix mechanically rather than assuming it.
        comp, body = segments[0].component, segments[0].port
        n = len(body)
        for i in range(1, n - 1):
            if body[i : i + 2] == "To" and body[:i] == body[i + 2 :]:
                return [Endpoint(comp, body[:i])]
        # Could not confirm the repeated-prefix convention; report the raw
        # body as a single, low-confidence segment.
        return [Endpoint(comp, body)]

    return segments


@dataclass
class ConnectorFact:
    ref_name: str
    kind: str  # "ASSEMBLY" | "DELEGATION"
    endpoints: list[Endpoint]  # in connector-text order: provider then requester
    # for an assembly connector, the single inner end for a delegation connector


def _epb_connector_facts(chassis_root: ET.Element) -> list[ConnectorFact]:
    component_names = sorted(
        _collection_refs(chassis_root, _COMPONENT_TYPE_DESTS), key=len, reverse=True
    )
    facts: list[ConnectorFact] = []
    for elem in _iter_by_tag(chassis_root, "ELEMENT-REF"):
        dest = elem.get("DEST")
        if dest not in _CONNECTOR_DESTS:
            continue
        text = (elem.text or "").strip()
        if EPB_COMPONENT not in text:
            continue
        # Reference names look like "Chassis/<name>" -- keep only the name.
        ref_name = text.rsplit("/", 1)[-1]
        endpoints = _split_connector_name(ref_name, component_names)
        if not any(end.component == EPB_COMPONENT for end in endpoints):
            continue
        kind = "ASSEMBLY" if dest == "ASSEMBLY-SW-CONNECTOR" else "DELEGATION"
        facts.append(ConnectorFact(ref_name=text, kind=kind, endpoints=endpoints))
    return facts


# --------------------------------------------------------------------------
# Port discovery: connector evidence only
# --------------------------------------------------------------------------


@dataclass
class PortDiscovery:
    name: str
    direction: str  # "P" | "R"
    direction_source: str  # ASSEMBLY_DIRECTION_SOURCE | DECLARED_DIRECTION_SOURCE


def _discover_epb_ports(connector_facts: list[ConnectorFact]) -> dict[str, PortDiscovery]:
    discovered: dict[str, PortDiscovery] = {}

    # 1) Assembly-connector evidence gives an unambiguous P/R direction:
    #    the provider (source, "OfEpb...To...") side is P, the requester
    #    (target, "...To...OfEpb") side is R.
    #    A port named on opposite ends by two connectors has no single
    #    direction: refuse rather than let connector order decide.
    discovered_by: dict[str, str] = {}
    direction: Optional[str]
    for fact in connector_facts:
        if fact.kind != "ASSEMBLY" or len(fact.endpoints) != 2:
            continue
        provider, requester = fact.endpoints
        for end, direction in ((provider, "P"), (requester, "R")):
            if end.component != EPB_COMPONENT:
                continue
            port = end.port
            earlier = discovered.get(port)
            if earlier is not None and earlier.direction != direction:
                raise ValueError(
                    f"{EPB_COMPONENT} port {port!r} is named on opposite ends of two assembly "
                    f"connectors: {discovered_by[port]!r} makes it {earlier.direction}, "
                    f"{fact.ref_name!r} makes it {direction}; its direction is not derivable"
                )
            discovered[port] = PortDiscovery(port, direction, ASSEMBLY_DIRECTION_SOURCE)
            discovered_by[port] = fact.ref_name

    # 2) Delegation-connector evidence confirms the port is Epb-boundary
    #    wired; its direction comes from _DECLARED_DIRECTION (see there).
    for fact in connector_facts:
        if fact.kind != "DELEGATION":
            continue
        for end in fact.endpoints:
            if end.component == EPB_COMPONENT and end.port not in discovered:
                direction = _DECLARED_DIRECTION.get(end.port)
                if direction:
                    discovered[end.port] = PortDiscovery(
                        end.port, direction, DECLARED_DIRECTION_SOURCE
                    )

    # NOTE: every Epb-connected port discovered by upstream evidence is
    # reached via (1) assembly-connector or (2) delegation-connector
    # evidence above -- see PROVENANCE.md for the accounting of which
    # PORT-PROTOTYPE-BLUEPRINT entries named "Epb*"/"*ToEpb" exist upstream
    # but are *not* included here because no connector in the Chassis
    # collection actually wires them to Epb (e.g. unused blueprint variants
    # "EpbActrFltSts"/"EpbBtnCtrlSts").
    return discovered


# --------------------------------------------------------------------------
# Interface / type / compu-method resolution
# --------------------------------------------------------------------------


@dataclass
class PortFact:
    name: str
    direction: str
    direction_source: str
    long_name: str
    desc: str
    interface_name: str
    is_service: str
    data_element_name: str
    type_name: str
    type_category: str
    unit: str | None
    enum_literals: list[str] = field(default_factory=list)


def _first_text(elem: ET.Element, tag: str) -> str:
    """The text of the first ``tag`` anywhere below ``elem``, ``""`` without one."""
    for found in _iter_by_tag(elem, tag):
        return (found.text or "").strip()
    return ""


def _find_first(root: ET.Element, tags: tuple[str, ...], short_name: str) -> ET.Element | None:
    """The element ``short_name`` of the first kind in ``tags`` that has one:
    the order of ``tags`` decides, not the order in the file."""
    for tag in tags:
        elem = _find_by_short_name(root, tag, short_name)
        if elem is not None:
            return elem
    return None


def _data_element(interface: ET.Element) -> tuple[str, str]:
    """``(name, type name)`` of the first ``VARIABLE-DATA-PROTOTYPE`` of an
    interface; of several ``TYPE-TREF`` children in it the last one counts."""
    for de in _iter_by_tag(interface, "VARIABLE-DATA-PROTOTYPE"):
        type_name = ""
        for tref in de:
            if _local(tref.tag) == "TYPE-TREF":
                type_name = (tref.text or "").strip()
        return _child_text(de, "SHORT-NAME") or "", type_name
    return "", ""


def _enum_literals(compu_root: ET.Element, name: str | None) -> list[str]:
    """The literals of the ``TEXTTABLE`` compu method ``name``; none for a
    compu method of another category, an undefined one, or no name."""
    if not name:
        return []
    compu_elem = _find_by_short_name(compu_root, "COMPU-METHOD", name)
    if compu_elem is None or _child_text(compu_elem, "CATEGORY") != "TEXTTABLE":
        return []
    return [(vt.text or "").strip() for vt in _iter_by_tag(compu_elem, "VT")]


def _resolve_port(
    discovery: PortDiscovery,
    port_proto_root: ET.Element,
    port_if_root: ET.Element,
    app_dt_root: ET.Element,
    compu_root: ET.Element,
) -> PortFact:
    blueprint = _find_by_short_name(port_proto_root, "PORT-PROTOTYPE-BLUEPRINT", discovery.name)
    if blueprint is None:
        raise ValueError(f"upstream does not define PORT-PROTOTYPE-BLUEPRINT {discovery.name!r}")

    interface_ref = None
    for child in blueprint:
        if _local(child.tag) == "INTERFACE-REF":
            interface_ref = child
            break
    if interface_ref is None:
        raise ValueError(f"port blueprint {discovery.name!r} has no INTERFACE-REF")
    interface_name = (interface_ref.text or "").strip()

    interface_elem = _find_first(
        port_if_root, ("SENDER-RECEIVER-INTERFACE", "CLIENT-SERVER-INTERFACE"), interface_name
    )
    if interface_elem is None:
        raise ValueError(f"upstream does not define port interface {interface_name!r}")

    data_element_name, type_name = _data_element(interface_elem)

    type_elem = _find_first(
        app_dt_root,
        (
            "APPLICATION-PRIMITIVE-DATA-TYPE",
            "APPLICATION-ARRAY-DATA-TYPE",
            "APPLICATION-RECORD-DATA-TYPE",
        ),
        type_name,
    )
    if type_elem is None:
        raise ValueError(f"upstream does not define application data type {type_name!r}")

    compu_method_ref = None
    unit_ref = None
    for props in type_elem.iter():
        if _local(props.tag) == "COMPU-METHOD-REF":
            compu_method_ref = (props.text or "").strip()
        if _local(props.tag) == "UNIT-REF":
            unit_ref = (props.text or "").strip()

    return PortFact(
        name=discovery.name,
        direction=discovery.direction,
        direction_source=discovery.direction_source,
        long_name=_first_text(blueprint, "L-4"),
        desc=_first_text(blueprint, "L-2"),
        interface_name=interface_name,
        is_service=_child_text(interface_elem, "IS-SERVICE") or "false",
        data_element_name=data_element_name,
        type_name=type_name,
        type_category=_child_text(type_elem, "CATEGORY") or "",
        unit=unit_ref,
        enum_literals=_enum_literals(compu_root, compu_method_ref),
    )


@dataclass(frozen=True)
class UnitFact:
    """One ``UNIT`` of the derived ``Units`` package, reconstructed verbatim
    from ``UNIT_FILE`` (see the docstring of ``source``, "Calibration"). ``None``
    for a child upstream does not write; every child of ``UNIT`` is optional in
    R22-11, so an absent child is omitted rather than invented."""

    name: str
    display_name: str | None
    factor_si_to_unit: str | None


def _units_in_reference_order(port_facts: list[PortFact]) -> list[str]:
    """The distinct units the port facts reference, in the order they are
    first referenced -- the order of the ``ApplicationDataTypes`` package,
    which walks the port facts sorted by port name, as every verbatim package
    does. This order is what ``build_subset_tree`` requires of its ``units``."""
    ordered: list[str] = []
    for pf in sorted(port_facts, key=lambda p: p.name):
        if pf.unit and pf.unit not in ordered:
            ordered.append(pf.unit)
    return ordered


def _resolve_units(port_facts: list[PortFact], unit_root: ET.Element) -> list[UnitFact]:
    """The ``UnitFact`` of every unit the port facts reference, in
    first-reference order (:func:`_units_in_reference_order`). A referenced
    unit ``UNIT_FILE`` does not define is refused: absolutizing its
    ``UNIT-REF`` without carrying its target would write a confident absolute
    path to nothing."""
    units: list[UnitFact] = []
    for name in _units_in_reference_order(port_facts):
        unit_elem = _find_by_short_name(unit_root, "UNIT", name)
        if unit_elem is None:
            raise ValueError(
                f"a carried UNIT-REF names unit {name!r}, which {UNIT_FILE} does not define; "
                "the Units package cannot carry it"
            )
        units.append(
            UnitFact(
                name=name,
                display_name=_child_text(unit_elem, "DISPLAY-NAME"),
                factor_si_to_unit=_child_text(unit_elem, "FACTOR-SI-TO-UNIT"),
            )
        )
    return units


# --------------------------------------------------------------------------
# Derived facts: the connectors resolved once, then the derived ports
# (rules 1-3 of the derivation table in PROVENANCE.md)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ResolvedConnector:
    """One EPB connector with both ends resolved against the Epb port facts --
    the single pass in which the connector shapes the derivation rules do not
    cover are refused, so the emitters of ``source_emit`` can trust every
    record. The kind is discriminated by ``peer``: an assembly connector has one, a delegation
    connector has none."""

    ref_name: str
    epb_port: PortFact
    peer: Endpoint | None  # the non-Epb end of an assembly connector; None for
    # a delegation connector, whose other end is the composition's outer port
    # of the same name as epb_port

    @property
    def short_name(self) -> str:
        return self.ref_name.rsplit("/", 1)[-1]


def _assembly_ends(
    fact: ConnectorFact, ports_by_name: dict[str, PortFact]
) -> tuple[Endpoint, Endpoint]:
    """``(epb_end, peer_end)`` of an assembly connector, refusing the shapes
    the derivation rules do not cover."""
    if len(fact.endpoints) != 2:
        raise ValueError(
            f"assembly connector {fact.ref_name!r} has {len(fact.endpoints)} parsed "
            "endpoints, not 2"
        )
    first, second = fact.endpoints
    if first.component == second.component:
        raise ValueError(
            f"assembly connector {fact.ref_name!r} names the same component "
            f"{first.component!r} at both ends; the derivation rules cover only "
            "Epb-to-peer connectors"
        )
    if first.component == EPB_COMPONENT:
        epb_end, peer_end = first, second
    else:
        epb_end, peer_end = second, first
    if epb_end.component != EPB_COMPONENT:
        raise ValueError(f"assembly connector {fact.ref_name!r} has no {EPB_COMPONENT} end")
    if epb_end.port not in ports_by_name:
        raise ValueError(
            f"assembly connector {fact.ref_name!r} names {EPB_COMPONENT} port "
            f"{epb_end.port!r}, which the extractor did not resolve to a "
            "PORT-PROTOTYPE-BLUEPRINT"
        )
    return epb_end, peer_end


def _resolve_connectors(
    connector_facts: list[ConnectorFact], port_facts: list[PortFact], composition: str
) -> list[ResolvedConnector]:
    """Every EPB connector resolved, sorted by reference name. Refused: an
    assembly connector without exactly two ends, with both ends on one
    component, without an Epb end, naming an unresolved Epb port, whose Epb
    end position (first = provider, second = requester) contradicts the
    resolved Epb port's direction, or whose peer is the composition itself (a
    peer type of the composition's name would collide with the composition);
    a delegation connector without exactly one end or whose end is not a
    resolved Epb port."""
    ports_by_name = {pf.name: pf for pf in port_facts}
    resolved: list[ResolvedConnector] = []
    for fact in sorted(connector_facts, key=lambda f: f.ref_name):
        if fact.kind == "ASSEMBLY":
            epb_end, peer = _assembly_ends(fact, ports_by_name)
            epb_port = ports_by_name[epb_end.port]
            # The connector text's first endpoint is the provider, its second
            # the requester; the emitted PROVIDER-/REQUESTER-IREF is derived
            # from the resolved Epb port's direction, so the two must agree.
            epb_is_first = fact.endpoints[0].component == EPB_COMPONENT
            text_direction = "P" if epb_is_first else "R"
            if epb_port.direction != text_direction:
                raise ValueError(
                    f"assembly connector {fact.ref_name!r} names "
                    f"{EPB_COMPONENT}/{epb_port.name} at its "
                    f"{'provider' if epb_is_first else 'requester'} end, but the resolved "
                    f"port {EPB_COMPONENT}/{epb_port.name} is {epb_port.direction}; "
                    "the connector text contradicts the port's direction"
                )
            if peer.component == composition:
                raise ValueError(
                    f"assembly connector {fact.ref_name!r} names the composition "
                    f"{composition!r} as the peer of {EPB_COMPONENT}/{epb_port.name}; a peer "
                    "component type of the composition's own name is not derivable"
                )
            resolved.append(ResolvedConnector(fact.ref_name, epb_port, peer))
        else:
            if len(fact.endpoints) != 1:
                raise ValueError(
                    f"delegation connector {fact.ref_name!r} has {len(fact.endpoints)} parsed "
                    "endpoints, not 1"
                )
            (inner,) = fact.endpoints
            if inner.component != EPB_COMPONENT or inner.port not in ports_by_name:
                raise ValueError(
                    f"delegation connector {fact.ref_name!r} names "
                    f"{inner.component}/{inner.port}, which is not a resolved "
                    f"{EPB_COMPONENT} port"
                )
            resolved.append(ResolvedConnector(fact.ref_name, ports_by_name[inner.port], None))
    return resolved


@dataclass(frozen=True)
class DerivedPort:
    """One ``P-``/``R-PORT-PROTOTYPE`` of the derived ``SwComponentTypes``
    package: an ``Epb`` port (rule 1), a peer port on the non-Epb end of an
    assembly connector (rule 2: the connector text's name, the Epb port's
    interface -- an assembly connector joins one interface's P- and R-port, an
    AUTOSAR rule -- and the opposite direction) or a delegation connector's
    outer port on the composition (rule 3: the inner Epb port's name,
    interface and direction). Every direction is cross-checked against the
    ``DEST`` upstream's own ``<component>/<port>`` ``ELEMENT-REF`` carries by
    :func:`_corroborate_directions`."""

    component: str
    name: str
    direction: str
    interface: str
    direction_source: str
    derivation: str


_UPSTREAM_NAMES_ONLY = (
    "Upstream names it only as unstructured ELEMENT-REF text in the Chassis "
    "collection (BASE=SwComponentTypes_Example, a non-public package)"
)


def _derived_ports(
    port_facts: list[PortFact], resolved: list[ResolvedConnector], composition: str
) -> list[DerivedPort]:
    """The derived ports: ``Epb``'s, then one per distinct peer ``(component,
    port)``, then the composition's outer ports; each group sorted by name.
    Two connectors naming the same peer port must agree on its interface and
    direction."""
    derived = [
        DerivedPort(
            component=EPB_COMPONENT,
            name=pf.name,
            direction=pf.direction,
            interface=pf.interface_name,
            direction_source=pf.direction_source,
            derivation=(
                f"Derived port prototype of {EPB_COMPONENT}: {_UPSTREAM_NAMES_ONLY}; "
                f"the port's name, interface and direction are derived from the "
                f"PORT-PROTOTYPE-BLUEPRINT {pf.name!r} and from the connector text "
                f"that wires it to {EPB_COMPONENT} (direction-source in ADMIN-DATA)."
            ),
        )
        for pf in sorted(port_facts, key=lambda p: p.name)
    ]

    peers: dict[Endpoint, DerivedPort] = {}
    derived_by: dict[Endpoint, str] = {}
    for conn in resolved:
        if conn.peer is None:
            continue
        peer_comp, peer_port = conn.peer.component, conn.peer.port
        peer = DerivedPort(
            component=peer_comp,
            name=peer_port,
            direction=_OPPOSITE_DIRECTION[conn.epb_port.direction],
            interface=conn.epb_port.interface_name,
            direction_source=PEER_DIRECTION_SOURCE,
            derivation=(
                f"Derived peer port prototype of {peer_comp}: {_UPSTREAM_NAMES_ONLY}. "
                f"Its name is derived from the assembly-connector text, its interface "
                f"is the {EPB_COMPONENT} port's (an assembly connector joins one "
                f"interface's P- and R-port) and its direction is the opposite of "
                f"the {EPB_COMPONENT} port's. Its direction (the opposite of the "
                f"{EPB_COMPONENT} port's) is corroborated by the DEST of upstream's own "
                f"<component>/<port> ELEMENT-REF; only the interface is an inference."
            ),
        )
        earlier = peers.get(conn.peer)
        if earlier is not None and earlier != peer:
            raise ValueError(
                f"peer port {peer_comp}/{peer_port} is derived twice with different "
                f"interface/direction: {earlier.interface}/{earlier.direction} by connector "
                f"{derived_by[conn.peer]!r} vs {peer.interface}/{peer.direction} by connector "
                f"{conn.ref_name!r}"
            )
        peers.setdefault(conn.peer, peer)
        derived_by.setdefault(conn.peer, conn.ref_name)
    derived.extend(peers[key] for key in sorted(peers, key=lambda e: (e.component, e.port)))

    outer: dict[str, DerivedPort] = {}
    for conn in resolved:
        if conn.peer is not None:
            continue
        inner = conn.epb_port
        outer.setdefault(
            inner.name,
            DerivedPort(
                component=composition,
                name=inner.name,
                direction=inner.direction,
                interface=inner.interface_name,
                direction_source=OUTER_DIRECTION_SOURCE,
                derivation=(
                    f"Derived outer port of {composition}: {_UPSTREAM_NAMES_ONLY}. "
                    f"A delegation connector's outer port takes the inner "
                    f"{EPB_COMPONENT} port's name, interface and direction. Its direction "
                    f"(the same as the {EPB_COMPONENT} port's) is corroborated by the DEST of "
                    "upstream's own <component>/<port> ELEMENT-REF; only the interface is "
                    "an inference."
                ),
            ),
        )
    derived.extend(outer[name] for name in sorted(outer))
    return derived


def _upstream_port_directions(chassis_root: ET.Element) -> dict[str, str]:
    """``{"<component>/<port>": "P" | "R"}`` from every ``ELEMENT-REF`` in the
    Chassis collection whose ``DEST`` is ``P-PORT-PROTOTYPE`` or
    ``R-PORT-PROTOTYPE`` -- upstream's own statement of each named port's
    direction. A port the collection names with both DESTs is refused."""
    directions: dict[str, str] = {}
    for elem in _iter_by_tag(chassis_root, "ELEMENT-REF"):
        direction = _PORT_DIRECTION.get(elem.get("DEST") or "")
        if direction is None:
            continue
        text = (elem.text or "").strip()
        if not text:
            continue
        if directions.setdefault(text, direction) != direction:
            raise ValueError(
                f"the Chassis collection names port {text!r} with both a P-PORT-PROTOTYPE "
                "and an R-PORT-PROTOTYPE DEST"
            )
    return directions


def _corroborate_directions(
    derived: list[DerivedPort], upstream_directions: dict[str, str]
) -> None:
    """Refuse any derived port whose direction upstream does not state, or
    states differently, in the ``DEST`` of its ``<component>/<port>``
    ``ELEMENT-REF`` (see :func:`_upstream_port_directions`)."""
    for port in derived:
        key = f"{port.component}/{port.name}"
        stated = upstream_directions.get(key)
        if stated is None:
            raise ValueError(
                f"derived port {key} ({port.direction}, direction-source "
                f"{port.direction_source!r}) has no P-/R-PORT-PROTOTYPE ELEMENT-REF in the "
                "Chassis collection to corroborate its direction"
            )
        if stated != port.direction:
            raise ValueError(
                f"derived port {key} is {port.direction} by direction-source "
                f"{port.direction_source!r} but the Chassis collection's ELEMENT-REF carries "
                f"DEST={_PORT_TAG[stated]} -- the derivation disagrees with upstream"
            )
