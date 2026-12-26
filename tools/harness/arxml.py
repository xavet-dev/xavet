"""Canonical architecture loader (Task 4).

Lifts **both** ARXML files that make up the v1 EPB canonical architecture
into a single in-memory, typed graph:

* ``reference/epb/arch/Epb_ConfigI.arxml`` -- **extracted** (Task 2):
  mechanically derived from the public AUTOSAR CP R22-11
  ``AUTOSAR_MOD_AISpecification``. Contains the upstream port blueprints,
  interfaces, application data types and compu-methods (enum literals)
  verbatim, plus a derived ``SwComponentTypes`` package: the ``Epb``,
  ``Ssm`` and ``Susp`` component types with their ``P-/R-PORT-PROTOTYPE``s,
  and the ``Chassis`` composition whose ``ASSEMBLY-``/``DELEGATION-SW-
  CONNECTOR``s wire them. It defines no runnables and no events -- see
  ``reference/epb/PROVENANCE.md`` ("Remediation" and "Runnables/events
  probe").
* ``reference/epb/arch/Epb_ConfigI_authored.arxml`` -- **authored**
  (Task 4): the v1-only additions the public spec does not define --
  the ``Epb`` internal-behavior modeling (one periodic runnable + timing
  event, linked to a C symbol), the decoded switch-position input port
  ``EpbSwitchPos``, and the raw actuator-diagnostic input port
  ``EpbActrDiagRaw``.

Both files are read by the same code path: ``*-SW-COMPONENT-TYPE`` ->
``PORTS`` -> ``P-/R-PORT-PROTOTYPE`` (direction from the tag, the
``direction_source`` from ``ADMIN-DATA/SDGS/SDG[GID=XAVET-DERIVATION]/SD
[GID=direction-source]`` when present), ``COMPOSITION-SW-COMPONENT-TYPE``
-> ``COMPONENTS``/``CONNECTORS`` (endpoints resolved through the instance
references' ``CONTEXT-COMPONENT-REF`` -> prototype -> ``TYPE-TREF`` ->
type), and ``INTERNAL-BEHAVIORS``. The upstream
``PORT-PROTOTYPE-BLUEPRINT``s are not ports of any component and are not
projected. A dangling connector reference, a ``TARGET-*-PORT-REF`` or
``OUTER-PORT-REF`` whose tag or ``DEST`` disagrees with the port's kind, or
a delegation joining a P-port to an R-port is a ``ValueError`` naming the
reference, never a silently accepted endpoint.

Every element in the resulting :class:`CanonicalGraph` carries a
``provenance`` field of exactly ``"extracted"`` or ``"authored"`` depending
on which file it was read from. Nothing here re-derives or second-guesses
the extraction algorithm in :mod:`tools.harness.source` -- this module only
*parses structure*, it does not re-run Task 2's discovery/corroboration
logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.harness.source_facts import (
    ASSEMBLY_DIRECTION_SOURCE,
    DECLARED_DIRECTION_SOURCE,
    DERIVATION_SDG_GID,
    DIRECTION_SOURCE_SD_GID,
    OUTER_DIRECTION_SOURCE,
    PEER_DIRECTION_SOURCE,
    _child_text,
    _iter_by_tag,
    _local,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EXTRACTED_PATH = REPO_ROOT / "reference" / "epb" / "arch" / "Epb_ConfigI.arxml"
DEFAULT_AUTHORED_PATH = REPO_ROOT / "reference" / "epb" / "arch" / "Epb_ConfigI_authored.arxml"

EXTRACTED = "extracted"
AUTHORED = "authored"

_PORT_KIND_TAGS = ("P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE")
_INTERFACE_KIND_TAGS = ("SENDER-RECEIVER-INTERFACE", "CLIENT-SERVER-INTERFACE")
_DATA_TYPE_KIND_TAGS = (
    "APPLICATION-PRIMITIVE-DATA-TYPE",
    "APPLICATION-ARRAY-DATA-TYPE",
    "APPLICATION-RECORD-DATA-TYPE",
)
_CONNECTOR_KIND_TAGS = ("ASSEMBLY-SW-CONNECTOR", "DELEGATION-SW-CONNECTOR")
_COMPONENT_KIND_TAGS = (
    "APPLICATION-SW-COMPONENT-TYPE",
    "ATOMIC-SW-COMPONENT-TYPE",
    "COMPOSITION-SW-COMPONENT-TYPE",
)
_TARGET_REF_TAG = {"P-PORT-PROTOTYPE": "TARGET-P-PORT-REF", "R-PORT-PROTOTYPE": "TARGET-R-PORT-REF"}
#: The four values the extractor writes (:mod:`tools.harness.source`), in
#: the order of its derivation rules; read back verbatim from the SDG.
EXTRACTED_DIRECTION_SOURCES = (
    ASSEMBLY_DIRECTION_SOURCE,
    DECLARED_DIRECTION_SOURCE,
    PEER_DIRECTION_SOURCE,
    OUTER_DIRECTION_SOURCE,
)
AUTHORED_DIRECTION_SOURCE = "authored-component-port"


# --------------------------------------------------------------------------
# Typed graph
# --------------------------------------------------------------------------


@dataclass
class Port:
    name: str
    provenance: str
    kind: str  # P-PORT-PROTOTYPE | R-PORT-PROTOTYPE (the parsed tag)
    direction: str  # "P" | "R" (from the tag)
    direction_source: str | None  # the SDG's direction-source SD (one of
    # EXTRACTED_DIRECTION_SOURCES), or AUTHORED_DIRECTION_SOURCE for an authored port
    # without one; None when neither applies
    interface_name: str  # the interface's SHORT-NAME (last segment of the TREF)
    owner_component: str | None = None  # the owning *-SW-COMPONENT-TYPE's SHORT-NAME;
    # always set by the loader, optional only so a test may construct an ownerless port


@dataclass
class Interface:
    name: str
    kind: str
    is_service: str
    data_element_name: str
    type_name: str
    provenance: str


@dataclass
class DataType:
    name: str
    category: str
    compu_method: str | None
    unit: str | None
    provenance: str
    kind: str | None = None  # APPLICATION-PRIMITIVE-DATA-TYPE | APPLICATION-ARRAY-DATA-TYPE |
    # APPLICATION-RECORD-DATA-TYPE -- the actual parsed tag, see _DATA_TYPE_KIND_TAGS; always set
    # by `_parse_file` (unlike `Component.kind`, no `DataType` construction site ever omits it)


@dataclass
class CompuMethod:
    name: str
    category: str
    enum_literals: list[str]
    provenance: str


@dataclass
class Connector:
    name: str
    kind: str
    endpoints: list[tuple[str, str]]  # (component, port)
    provenance: str


@dataclass
class Component:
    name: str
    provenance: str
    note: str = ""
    ports: list[str] = field(default_factory=list)
    kind: str | None = None  # APPLICATION-/ATOMIC-/COMPOSITION-SW-COMPONENT-TYPE, the
    # actual parsed tag (see _COMPONENT_KIND_TAGS); always set by the loader, optional only so
    # a test may construct a kind-less component


@dataclass
class Runnable:
    name: str
    symbol: str | None
    owner_component: str
    provenance: str


@dataclass
class Event:
    name: str
    kind: str
    runnable_ref: str | None
    period: str | None
    owner_component: str
    provenance: str


@dataclass
class CanonicalGraph:
    components: list[Component] = field(default_factory=list)
    ports: list[Port] = field(default_factory=list)
    interfaces: list[Interface] = field(default_factory=list)
    data_types: list[DataType] = field(default_factory=list)
    compu_methods: list[CompuMethod] = field(default_factory=list)
    connectors: list[Connector] = field(default_factory=list)
    runnables: list[Runnable] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    def enum_literals(self, compu_method_name: str) -> list[str] | None:
        """Return the enum (TEXTTABLE) literals for a named compu-method, or
        ``None`` if no compu-method with that name was loaded."""
        for cm in self.compu_methods:
            if cm.name == compu_method_name:
                return cm.enum_literals
        return None

    def port(self, name: str, owner: str | None = None) -> Port | None:
        """Look a port up by ``name``, optionally qualified by its owning
        component.

        A ``SHORT-NAME`` is unique only within its parent, so two components
        may each own a port of one name. With ``owner`` given, the match is
        exact on ``(owner_component, name)``. A bare-name lookup returns the
        one matching port, ``None`` for no match, and raises ``ValueError``
        naming every candidate when more than one port carries the name --
        a first-match answer would be silently wrong."""
        matches = [
            p
            for p in self.ports
            if p.name == name and (owner is None or p.owner_component == owner)
        ]
        if len(matches) > 1:
            owners = ", ".join(str(p.owner_component) for p in matches)
            raise ValueError(
                f"port name {name!r} is ambiguous: {len(matches)} ports carry it "
                f"(owners: {owners}); qualify the lookup with owner="
            )
        return matches[0] if matches else None

    def component(self, name: str, provenance: str | None = None) -> Component | None:
        for c in self.components:
            if c.name == name and (provenance is None or c.provenance == provenance):
                return c
        return None


# --------------------------------------------------------------------------
# Small local helpers (element text / attribute lookup)
# --------------------------------------------------------------------------


def _ref_text(elem: ET.Element) -> str:
    return (elem.text or "").strip()


def _first_child(elem: ET.Element, local_tag: str) -> ET.Element | None:
    for child in elem:
        if _local(child.tag) == local_tag:
            return child
    return None


def _desc_text(elem: ET.Element) -> str:
    desc = _first_child(elem, "DESC")
    if desc is None:
        return ""
    l2 = _first_child(desc, "L-2")
    return (l2.text or "").strip() if l2 is not None else ""


# --------------------------------------------------------------------------
# Parsing: one code path for both files
# --------------------------------------------------------------------------


def _last_segment(ref: str) -> str:
    """The short name a reference names: the text after its last ``/``.

    Every reference the graph keeps -- a port's interface ``*-TREF``, a
    data element's ``TYPE-TREF``, a data type's ``COMPU-METHOD-REF`` and
    ``UNIT-REF``, the connector irefs -- is reduced to this before it is
    stored, because :mod:`tools.harness.resolver` joins interfaces to data
    types and data types to compu-methods **by name**, and the same model
    must read alike whether a document spells a reference absolute
    (``/Epb_ConfigI/ApplicationDataTypes/Ag1``, the calibrated shape) or
    bare (``Ag1`` under an undeclared ``BASE``, the shape the derived
    subset carried before 2026-09-06). Normalizing here is what lets the
    reference documents be absolutized without moving the expected graph,
    the fact manifest or anything pinned to their digests. A bare spelling is its own last segment,
    so today's bytes read unchanged."""
    return ref.rstrip("/").rsplit("/", 1)[-1]


def _direction_source_sd(elem: ET.Element) -> str | None:
    """The text of ``ADMIN-DATA/SDGS/SDG[GID=XAVET-DERIVATION]/SD[GID=direction-source]``
    directly under ``elem``, or ``None`` when the element carries none."""
    admin = _first_child(elem, "ADMIN-DATA")
    if admin is None:
        return None
    sdgs = _first_child(admin, "SDGS")
    if sdgs is None:
        return None
    for sdg in sdgs:
        if _local(sdg.tag) != "SDG" or sdg.get("GID") != DERIVATION_SDG_GID:
            continue
        for sd in sdg:
            if _local(sd.tag) == "SD" and sd.get("GID") == DIRECTION_SOURCE_SD_GID:
                return _ref_text(sd)
    return None


def _element_paths(root: ET.Element) -> dict[int, str]:
    """Map ``id(elem)`` -> absolute AUTOSAR path for every element that has
    a ``SHORT-NAME`` child (packages, component types, prototypes, ports,
    connectors...). The file's references are absolute paths of this form."""
    paths: dict[int, str] = {}

    def walk(elem: ET.Element, prefix: str) -> None:
        for child in elem:
            short_name = _child_text(child, "SHORT-NAME")
            if short_name:
                path = f"{prefix}/{short_name}"
                paths[id(child)] = path
                walk(child, path)
            else:
                walk(child, prefix)

    walk(root, "")
    return paths


def _parse_ports(
    component_elem: ET.Element,
    provenance: str,
    direction_source_default: str | None,
) -> list[Port]:
    """The ``P-/R-PORT-PROTOTYPE``s under ``component_elem``'s ``PORTS``,
    owned by that component. ``direction_source`` is read back from the
    derivation SDG when the port carries one, else ``direction_source_default``."""
    owner = _child_text(component_elem, "SHORT-NAME") or ""
    ports: list[Port] = []
    ports_elem = _first_child(component_elem, "PORTS")
    if ports_elem is None:
        return ports
    for port_elem in ports_elem:
        port_tag = _local(port_elem.tag)
        if port_tag not in _PORT_KIND_TAGS:
            continue
        name = _child_text(port_elem, "SHORT-NAME") or ""
        iface_ref = _first_child(port_elem, "PROVIDED-INTERFACE-TREF")
        if iface_ref is None:
            iface_ref = _first_child(port_elem, "REQUIRED-INTERFACE-TREF")
        if iface_ref is None:
            raise ValueError(
                f"port {owner}/{name} ({port_tag}) has neither a PROVIDED-INTERFACE-TREF "
                "nor a REQUIRED-INTERFACE-TREF"
            )
        interface_name = _last_segment(_ref_text(iface_ref))
        direction_source = _direction_source_sd(port_elem)
        ports.append(
            Port(
                name=name,
                provenance=provenance,
                kind=port_tag,
                direction="P" if port_tag == "P-PORT-PROTOTYPE" else "R",
                direction_source=(
                    direction_source if direction_source is not None else direction_source_default
                ),
                interface_name=interface_name,
                owner_component=owner,
            )
        )
    return ports


@dataclass(frozen=True)
class _ResolvedEnd:
    """One resolved connector end: the port on a component type, with the
    ``P-``/``R-PORT-PROTOTYPE`` kind the type declares it as."""

    component: str
    port: str
    kind: str

    @property
    def endpoint(self) -> tuple[str, str]:
        return (self.component, self.port)


def _port_of_type(
    connector_path: str,
    what: str,
    port_path: str,
    type_path: str,
    ports_by_type: dict[str, dict[str, str]],
) -> _ResolvedEnd:
    """``port_path`` resolved as a port of the component type ``type_path``
    (``<type path>/<port>``), with the kind that type declares for it.
    Raises ``ValueError`` naming ``what`` (the reference's tag) when the
    path does not name a port of that type."""
    port_name = _last_segment(port_path)
    if port_path.rsplit("/", 1)[0] != type_path or port_name not in ports_by_type[type_path]:
        raise ValueError(
            f"connector {connector_path}: {what} {port_path!r} names no port "
            f"of component type {type_path!r}"
        )
    return _ResolvedEnd(_last_segment(type_path), port_name, ports_by_type[type_path][port_name])


def _resolve_endpoint(
    iref: ET.Element,
    connector_path: str,
    prototypes: dict[str, str],
    ports_by_type: dict[str, dict[str, str]],
) -> _ResolvedEnd:
    """The end one ``CONTEXT-COMPONENT-REF`` + ``TARGET-*-PORT-REF`` pair
    names: the prototype resolves to its type through ``TYPE-TREF``, the port
    must be one of that type's ports, and the reference's own tag
    (``TARGET-P-PORT-REF``/``TARGET-R-PORT-REF``) and ``DEST`` must agree
    with the port's kind. Raises ``ValueError`` naming the reference that
    does not resolve or disagrees."""
    context = _first_child(iref, "CONTEXT-COMPONENT-REF")
    target = next((c for c in iref if _local(c.tag).startswith("TARGET-")), None)
    if context is None or target is None:
        raise ValueError(
            f"connector {connector_path}: instance reference lacks a "
            f"CONTEXT-COMPONENT-REF or a TARGET-*-PORT-REF"
        )
    prototype_path = _ref_text(context)
    type_path = prototypes.get(prototype_path)
    if type_path is None:
        raise ValueError(
            f"connector {connector_path}: CONTEXT-COMPONENT-REF {prototype_path!r} "
            f"names no SW-COMPONENT-PROTOTYPE of the composition"
        )
    port_path = _ref_text(target)
    end = _port_of_type(connector_path, _local(target.tag), port_path, type_path, ports_by_type)
    expected_tag = _TARGET_REF_TAG[end.kind]
    if _local(target.tag) != expected_tag or target.get("DEST") != end.kind:
        raise ValueError(
            f"connector {connector_path}: {_local(target.tag)} DEST={target.get('DEST')!r} "
            f"{port_path!r} names a {end.kind}, which takes {expected_tag} DEST={end.kind!r}"
        )
    return end


def _parse_connectors(
    composition_elem: ET.Element,
    composition_path: str,
    provenance: str,
    paths: dict[int, str],
    ports_by_type: dict[str, dict[str, str]],
) -> list[Connector]:
    """The ``ASSEMBLY-``/``DELEGATION-SW-CONNECTOR``s of one composition.

    An assembly connector's endpoints are ``[provider, requester]``; a
    delegation connector's are ``[inner, outer]``, where the outer end is
    the composition's own port recorded as ``(<composition name>, port)``
    so every connector has two ``(component, port)`` endpoints. A
    delegation's outer port must be of the inner port's kind, and the
    ``OUTER-PORT-REF``'s ``DEST`` must say so."""
    prototypes: dict[str, str] = {}
    components_elem = _first_child(composition_elem, "COMPONENTS")
    if components_elem is not None:
        for proto in components_elem:
            if _local(proto.tag) != "SW-COMPONENT-PROTOTYPE":
                continue
            type_ref = _first_child(proto, "TYPE-TREF")
            type_path = _ref_text(type_ref) if type_ref is not None else ""
            if type_path not in ports_by_type:
                raise ValueError(
                    f"composition {composition_path}: SW-COMPONENT-PROTOTYPE "
                    f"{paths[id(proto)]!r} has TYPE-TREF {type_path!r} naming no component type"
                )
            prototypes[paths[id(proto)]] = type_path

    connectors: list[Connector] = []
    connectors_elem = _first_child(composition_elem, "CONNECTORS")
    if connectors_elem is None:
        return connectors
    for conn in connectors_elem:
        tag = _local(conn.tag)
        if tag not in _CONNECTOR_KIND_TAGS:
            continue
        conn_path = paths[id(conn)]
        name = _child_text(conn, "SHORT-NAME") or ""
        if tag == "ASSEMBLY-SW-CONNECTOR":
            endpoints = []
            for iref_tag in ("PROVIDER-IREF", "REQUESTER-IREF"):
                iref = _first_child(conn, iref_tag)
                if iref is None:
                    raise ValueError(f"connector {conn_path}: missing {iref_tag}")
                endpoints.append(
                    _resolve_endpoint(iref, conn_path, prototypes, ports_by_type).endpoint
                )
        else:
            inner = _first_child(conn, "INNER-PORT-IREF")
            instance_ref = next(iter(inner), None) if inner is not None else None
            outer = _first_child(conn, "OUTER-PORT-REF")
            if instance_ref is None or outer is None:
                raise ValueError(
                    f"connector {conn_path}: missing INNER-PORT-IREF instance reference "
                    f"or OUTER-PORT-REF"
                )
            outer_path = _ref_text(outer)
            outer_end = _port_of_type(
                conn_path, "OUTER-PORT-REF", outer_path, composition_path, ports_by_type
            )
            inner_end = _resolve_endpoint(instance_ref, conn_path, prototypes, ports_by_type)
            if outer_end.kind != inner_end.kind or outer.get("DEST") != outer_end.kind:
                raise ValueError(
                    f"connector {conn_path}: OUTER-PORT-REF DEST={outer.get('DEST')!r} "
                    f"{outer_path!r} is a {outer_end.kind}, but the inner port "
                    f"{inner_end.component}/{inner_end.port} is a {inner_end.kind}; "
                    "a delegation joins same-kind ports"
                )
            endpoints = [inner_end.endpoint, outer_end.endpoint]
        connectors.append(
            Connector(name=name, kind=tag, endpoints=endpoints, provenance=provenance)
        )
    return connectors


def _parse_internal_behaviors(
    comp_elem: ET.Element, comp_name: str, provenance: str, graph: CanonicalGraph
) -> None:
    # R22-11 names the container INTERNAL-BEHAVIORS (plural).
    internal_behavior = _first_child(comp_elem, "INTERNAL-BEHAVIORS")
    if internal_behavior is None:
        return
    swc_ib = _first_child(internal_behavior, "SWC-INTERNAL-BEHAVIOR")
    if swc_ib is None:
        return

    runnables_elem = _first_child(swc_ib, "RUNNABLES")
    if runnables_elem is not None:
        for r_elem in runnables_elem:
            if _local(r_elem.tag) != "RUNNABLE-ENTITY":
                continue
            graph.runnables.append(
                Runnable(
                    name=_child_text(r_elem, "SHORT-NAME") or "",
                    symbol=_child_text(r_elem, "SYMBOL"),
                    owner_component=comp_name,
                    provenance=provenance,
                )
            )

    events_elem = _first_child(swc_ib, "EVENTS")
    if events_elem is not None:
        for e_elem in events_elem:
            e_tag = _local(e_elem.tag)
            if not e_tag.endswith("-EVENT"):
                continue
            start_on = _first_child(e_elem, "START-ON-EVENT-REF")
            graph.events.append(
                Event(
                    name=_child_text(e_elem, "SHORT-NAME") or "",
                    kind=e_tag,
                    runnable_ref=_ref_text(start_on) if start_on is not None else None,
                    period=_child_text(e_elem, "PERIOD"),
                    owner_component=comp_name,
                    provenance=provenance,
                )
            )


def _parse_file(root: ET.Element, graph: CanonicalGraph, provenance: str) -> None:
    """Read one ARXML file's interfaces, data types, compu-methods and
    component types (with ports, internal behaviors and connectors) into
    ``graph``, tagging everything ``provenance``.

    Every reference kept on an element (``TYPE-TREF``, ``COMPU-METHOD-REF``,
    ``UNIT-REF``, the port interface ``*-TREF``s) is stored as its last
    path segment -- see :func:`_last_segment` for why."""
    # Interfaces.
    for tag in _INTERFACE_KIND_TAGS:
        for elem in _iter_by_tag(root, tag):
            name = _child_text(elem, "SHORT-NAME") or ""
            is_service = _child_text(elem, "IS-SERVICE") or "false"
            data_element_name = ""
            type_name = ""
            for de in elem.iter():
                if _local(de.tag) == "VARIABLE-DATA-PROTOTYPE":
                    data_element_name = _child_text(de, "SHORT-NAME") or ""
                    for tref in de:
                        if _local(tref.tag) == "TYPE-TREF":
                            type_name = _last_segment(_ref_text(tref))
                    break
            graph.interfaces.append(
                Interface(
                    name=name,
                    kind=tag,
                    is_service=is_service,
                    data_element_name=data_element_name,
                    type_name=type_name,
                    provenance=provenance,
                )
            )

    # Application data types.
    for tag in _DATA_TYPE_KIND_TAGS:
        for elem in _iter_by_tag(root, tag):
            name = _child_text(elem, "SHORT-NAME") or ""
            category = _child_text(elem, "CATEGORY") or ""
            compu_method = None
            unit = None
            for props in elem.iter():
                if _local(props.tag) == "COMPU-METHOD-REF":
                    compu_method = _last_segment(_ref_text(props))
                if _local(props.tag) == "UNIT-REF":
                    unit = _last_segment(_ref_text(props))
            graph.data_types.append(
                DataType(
                    name=name,
                    category=category,
                    compu_method=compu_method,
                    unit=unit,
                    provenance=provenance,
                    kind=tag,
                )
            )

    # Compu-methods (enum literals live here, CATEGORY == TEXTTABLE).
    for elem in _iter_by_tag(root, "COMPU-METHOD"):
        name = _child_text(elem, "SHORT-NAME") or ""
        category = _child_text(elem, "CATEGORY") or ""
        literals = [(vt.text or "").strip() for vt in elem.iter() if _local(vt.tag) == "VT"]
        graph.compu_methods.append(
            CompuMethod(name=name, category=category, enum_literals=literals, provenance=provenance)
        )

    # Component types: ports and internal behaviors first, then (for the
    # compositions) the connectors, which resolve against every type's ports.
    paths = _element_paths(root)
    direction_source_default = AUTHORED_DIRECTION_SOURCE if provenance == AUTHORED else None
    ports_by_type: dict[str, dict[str, str]] = {}
    compositions: list[tuple[ET.Element, str]] = []
    for tag in _COMPONENT_KIND_TAGS:
        for comp_elem in _iter_by_tag(root, tag):
            comp_name = _child_text(comp_elem, "SHORT-NAME") or ""
            comp_path = paths[id(comp_elem)]
            ports = _parse_ports(comp_elem, provenance, direction_source_default)
            graph.ports.extend(ports)
            ports_by_type[comp_path] = {p.name: p.kind for p in ports}
            graph.components.append(
                Component(
                    name=comp_name,
                    provenance=provenance,
                    note=_desc_text(comp_elem),
                    ports=[p.name for p in ports],
                    kind=tag,
                )
            )
            _parse_internal_behaviors(comp_elem, comp_name, provenance, graph)
            if tag == "COMPOSITION-SW-COMPONENT-TYPE":
                compositions.append((comp_elem, comp_path))

    for comp_elem, comp_path in compositions:
        graph.connectors.extend(
            _parse_connectors(comp_elem, comp_path, provenance, paths, ports_by_type)
        )


# --------------------------------------------------------------------------
# Public entrypoint
# --------------------------------------------------------------------------


def load_canonical_graph(
    extracted_path: str | Path = DEFAULT_EXTRACTED_PATH,
    authored_path: str | Path = DEFAULT_AUTHORED_PATH,
) -> CanonicalGraph:
    """Parse both the extracted and authored ARXML files into one combined,
    provenance-tagged :class:`CanonicalGraph`.

    Raises ``xml.etree.ElementTree.ParseError`` if either file is not
    well-formed XML, ``FileNotFoundError`` if either path is missing, and
    ``ValueError`` if a connector reference does not resolve to an existing
    prototype, component type or port, or if the two files both own a port
    of one ``(component, name)`` -- the extracted and the authored ``Epb``
    share a short name, and an owner-qualified lookup
    (:meth:`CanonicalGraph.port` with ``owner=``) is unambiguous only while
    their port names stay disjoint.
    """
    extracted_root = ET.parse(str(extracted_path)).getroot()
    authored_root = ET.parse(str(authored_path)).getroot()

    graph = CanonicalGraph()
    _parse_file(extracted_root, graph, EXTRACTED)
    _parse_file(authored_root, graph, AUTHORED)

    provenances_by_port: dict[tuple[str | None, str], list[str]] = {}
    for port in graph.ports:
        provenances_by_port.setdefault((port.owner_component, port.name), []).append(
            port.provenance
        )
    clashes = sorted(key for key, seen in provenances_by_port.items() if len(seen) > 1)
    if clashes:
        listed = ", ".join(f"{owner}/{name}" for owner, name in clashes)
        raise ValueError(
            f"port(s) declared more than once for a component of one short name: {listed}; "
            "no two port declarations (within one file or across the extracted and authored "
            "files) may share one (component, name), or owner-qualified lookups become ambiguous"
        )
    return graph
