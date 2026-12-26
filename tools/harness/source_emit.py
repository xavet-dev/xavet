"""What the extractor writes: the derived subset as an element tree (:func:`build_subset_tree`).

The writing half of :mod:`tools.harness.source`, whose docstring describes the derived packages and
the rules they follow. The facts come from :mod:`tools.harness.source_facts`. This module never
imports ``source``: that one runs as ``__main__``, and importing it would load a second copy.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

from tools.harness.source_facts import (
    _PORT_TAG,
    _UPSTREAM_NAMES_ONLY,
    AR,
    AR_NS_URI,
    COMPOSITION_DEST,
    DERIVATION_SDG_GID,
    DIRECTION_SOURCE_SD_GID,
    EPB_COMPONENT,
    UNIT_FILE,
    UPSTREAM_ARCHIVE_FILENAME,
    UPSTREAM_RELEASE,
    ConnectorFact,
    DerivedPort,
    Endpoint,
    PortFact,
    ResolvedConnector,
    UnitFact,
    _corroborate_directions,
    _derived_ports,
    _resolve_connectors,
)

# --------------------------------------------------------------------------
# Serialization of the derived subset
# --------------------------------------------------------------------------


def _indent(elem: ET.Element, level: int = 0) -> None:
    pad = "\n" + "  " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = pad + "  "
        for child in elem[:-1]:
            _indent(child, level + 1)
            if not child.tail or not child.tail.strip():
                child.tail = pad + "  "
        _indent(elem[-1], level + 1)
        if not elem[-1].tail or not elem[-1].tail.strip():
            elem[-1].tail = pad
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = pad


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrib: str) -> ET.Element:
    e = ET.SubElement(parent, tag, attrib)
    if text is not None:
        e.text = text
    return e


def _derivation_sdg(parent: ET.Element, **sd: str) -> ET.Element:
    """Write ``ADMIN-DATA/SDGS/SDG[@GID=XAVET-DERIVATION]`` under ``parent``.

    R22-11's ``ADMIN-DATA`` admits no ``DESC``; ``SDGS`` (special data groups)
    is the schema's own extension point, so the project's derivation notes go
    there. One ``SD[@GID=<key>]`` is written per keyword, in call order. An
    existing ``ADMIN-DATA``/``SDGS`` on ``parent`` is reused so repeated calls
    add a second ``SDG`` rather than a second (schema-invalid) ``ADMIN-DATA``.
    Returns the new ``SDG``.
    """
    admin = parent.find(AR + "ADMIN-DATA")
    if admin is None:
        admin = _sub(parent, AR + "ADMIN-DATA")
    sdgs = admin.find(AR + "SDGS")
    if sdgs is None:
        sdgs = _sub(admin, AR + "SDGS")
    sdg = _sub(sdgs, AR + "SDG", GID=DERIVATION_SDG_GID)
    for gid, text in sd.items():
        _sub(sdg, AR + "SD", text, GID=gid)
    return sdg


PROVENANCE_NOTE = (
    "DERIVED SUBSET -- extracted and filtered from the public "
    f"{UPSTREAM_RELEASE} {UPSTREAM_ARCHIVE_FILENAME} for the EPB "
    "stand-alone Config I golden reference. Not a copy of any single "
    "upstream file; see reference/epb/PROVENANCE.md for the exact "
    "extraction method, source checksums, and licensing note. "
    "Elements below whose tags match upstream AUTOSAR element names "
    "(PORT-PROTOTYPE-BLUEPRINT, SENDER-RECEIVER-INTERFACE, "
    "APPLICATION-PRIMITIVE-DATA-TYPE, COMPU-METHOD, UNIT) are reconstructed "
    "verbatim from the corresponding upstream element. Calibration of "
    '2026-09-06 (reference/epb/PROVENANCE.md, "Calibration (2026-09-06)"): '
    "every reference below is an absolute AUTOSAR path with no BASE "
    "attribute, because this document declares no REFERENCE-BASES and an "
    "undeclared base resolves nothing; and the Units package carries, from "
    f"upstream's {UNIT_FILE}, exactly the units the UNIT-REFs below name, in "
    "first-reference order, each with its SHORT-NAME, DISPLAY-NAME and "
    "FACTOR-SI-TO-UNIT verbatim and with upstream's LONG-NAME, DESC and "
    "PHYSICAL-DIMENSION-REF (into a package not carried) dropped. The "
    "SwComponentTypes package is a project derivation, not an upstream "
    "AUTOSAR element: upstream names the Epb, Ssm and Susp component "
    "types and their connectors only via unstructured ELEMENT-REF text "
    "in the Chassis collection, pointing into a non-public example "
    "package. The component types, port prototypes, composition and "
    "connectors there are derived mechanically from that text and from "
    "the referenced PORT-PROTOTYPE-BLUEPRINTs by the rules recorded in "
    "reference/epb/PROVENANCE.md; every derived element carries a DESC "
    "saying so, and every derived port prototype carries its "
    "direction-source in an SDG of this same GID."
)


# AUTOSAR paths of the derived package. Every reference the derived subset
# carries is an absolute path with no BASE attribute, so a reader needs no
# REFERENCE-BASE to resolve it. Until the calibration of 2026-09-06 this
# sentence was true of the SwComponentTypes package only: the five
# verbatim-package emitters wrote bare short names under a BASE the document
# never declared (docstring of ``source``, "Calibration").
TOP_PACKAGE = "Epb_ConfigI"
SW_COMPONENT_TYPES_PACKAGE = "SwComponentTypes"
PORT_INTERFACES_PACKAGE = "PortInterfaces"
APPLICATION_DATA_TYPES_PACKAGE = "ApplicationDataTypes"
COMPU_METHODS_PACKAGE = "CompuMethods"
UNITS_PACKAGE = "Units"
_INTERFACE_TREF_TAG = {"P": "PROVIDED-INTERFACE-TREF", "R": "REQUIRED-INTERFACE-TREF"}
_TARGET_PORT_REF_TAG = {"P": "TARGET-P-PORT-REF", "R": "TARGET-R-PORT-REF"}
_PORT_IN_COMPOSITION_IREF_TAG = {
    "P": "P-PORT-IN-COMPOSITION-INSTANCE-REF",
    "R": "R-PORT-IN-COMPOSITION-INSTANCE-REF",
}


def _component_type_path(component: str) -> str:
    return f"/{TOP_PACKAGE}/{SW_COMPONENT_TYPES_PACKAGE}/{component}"


def _port_path(component: str, port: str) -> str:
    return f"{_component_type_path(component)}/{port}"


def _interface_path(interface: str) -> str:
    return f"/{TOP_PACKAGE}/{PORT_INTERFACES_PACKAGE}/{interface}"


def _data_type_path(type_name: str) -> str:
    return f"/{TOP_PACKAGE}/{APPLICATION_DATA_TYPES_PACKAGE}/{type_name}"


def _compu_method_path(compu_method: str) -> str:
    return f"/{TOP_PACKAGE}/{COMPU_METHODS_PACKAGE}/{compu_method}"


def _unit_path(unit: str) -> str:
    return f"/{TOP_PACKAGE}/{UNITS_PACKAGE}/{unit}"


def _desc(parent: ET.Element, text: str) -> None:
    d = _sub(parent, AR + "DESC")
    _sub(d, AR + "L-2", text, L="EN")


def _emit_port_prototype(ports: ET.Element, derived: DerivedPort) -> ET.Element:
    """One ``P-``/``R-PORT-PROTOTYPE`` in R22-11 child order: ``SHORT-NAME``,
    ``DESC``, ``ADMIN-DATA`` (the direction-source SDG), then the
    ``*-INTERFACE-TREF``."""
    port = _sub(ports, AR + _PORT_TAG[derived.direction])
    _sub(port, AR + "SHORT-NAME", derived.name)
    _desc(port, derived.derivation)
    _derivation_sdg(port, **{DIRECTION_SOURCE_SD_GID: derived.direction_source})
    _sub(
        port,
        AR + _INTERFACE_TREF_TAG[derived.direction],
        _interface_path(derived.interface),
        DEST="SENDER-RECEIVER-INTERFACE",
    )
    return port


def _emit_component_types(elements: ET.Element, derived: list[DerivedPort]) -> None:
    """``Epb`` and each peer component as a ``COMPOSITION-SW-COMPONENT-TYPE``
    carrying only ``PORTS`` (rule 4: that is the DEST upstream's own
    ELEMENT-REFs give them; a composition may carry ports directly and its
    COMPONENTS/CONNECTORS may be omitted, so nothing beyond what upstream
    states is invented). ``Epb`` first, then the peers sorted by name."""
    components: dict[str, list[DerivedPort]] = {EPB_COMPONENT: []}
    for port in derived:
        components.setdefault(port.component, []).append(port)
    for component in [EPB_COMPONENT] + sorted(c for c in components if c != EPB_COMPONENT):
        ctype = _sub(elements, AR + COMPOSITION_DEST)
        _sub(ctype, AR + "SHORT-NAME", component)
        _desc(
            ctype,
            f"Derived component type: {_UPSTREAM_NAMES_ONLY}, with "
            f"DEST={COMPOSITION_DEST}, which is why it is emitted as that kind. "
            "Its port prototypes are derived from the connector text that names "
            "them; no inner components or connectors are stated because upstream "
            "states none.",
        )
        ports = _sub(ctype, AR + "PORTS")
        for port in sorted(components[component], key=lambda p: p.name):
            _emit_port_prototype(ports, port)


def _emit_port_in_composition_iref(
    iref: ET.Element, composition: str, end: Endpoint, direction: str
) -> None:
    """``CONTEXT-COMPONENT-REF`` (the prototype in the composition) then
    ``TARGET-P-/R-PORT-REF`` (the port on the prototype's type)."""
    _sub(
        iref,
        AR + "CONTEXT-COMPONENT-REF",
        _port_path(composition, end.component),
        DEST="SW-COMPONENT-PROTOTYPE",
    )
    _sub(
        iref,
        AR + _TARGET_PORT_REF_TAG[direction],
        _port_path(end.component, end.port),
        DEST=_PORT_TAG[direction],
    )


def _emit_prototypes(comp: ET.Element, composition: str, resolved: list[ResolvedConnector]) -> None:
    """``COMPONENTS`` of the composition, the prototypes sorted by name;
    nothing when there is no connector."""
    component_names: set[str] = set()
    for conn in resolved:
        component_names.add(EPB_COMPONENT)
        if conn.peer is not None:
            component_names.add(conn.peer.component)
    if component_names:
        components = _sub(comp, AR + "COMPONENTS")
        for name in sorted(component_names):
            proto = _sub(components, AR + "SW-COMPONENT-PROTOTYPE")
            _sub(proto, AR + "SHORT-NAME", name)
            _desc(
                proto,
                f"Derived prototype of {name} in {composition}: {_UPSTREAM_NAMES_ONLY}; "
                "the prototype exists because the connector text names this component.",
            )
            _sub(proto, AR + "TYPE-TREF", _component_type_path(name), DEST=COMPOSITION_DEST)


def _emit_connector(connectors: ET.Element, composition: str, conn: ResolvedConnector) -> None:
    """One ``ASSEMBLY-SW-CONNECTOR`` or, without a peer, one ``DELEGATION-SW-CONNECTOR``."""
    derivation = (
        "Derived connector: Upstream represents it only as an unstructured "
        f"ELEMENT-REF name ({conn.ref_name!r}, BASE=SwComponentTypes_Example, "
        "a non-public package). The instance references below are derived "
        "mechanically from that name text; no other connector attributes are "
        "available from the public AI specification."
    )
    epb_end = Endpoint(EPB_COMPONENT, conn.epb_port.name)
    direction = conn.epb_port.direction
    if conn.peer is not None:
        if direction == "P":
            provider, requester = epb_end, conn.peer
        else:
            provider, requester = conn.peer, epb_end
        elem = _sub(connectors, AR + "ASSEMBLY-SW-CONNECTOR")
        _sub(elem, AR + "SHORT-NAME", conn.short_name)
        _desc(elem, derivation)
        _emit_port_in_composition_iref(_sub(elem, AR + "PROVIDER-IREF"), composition, provider, "P")
        _emit_port_in_composition_iref(
            _sub(elem, AR + "REQUESTER-IREF"), composition, requester, "R"
        )
    else:
        elem = _sub(connectors, AR + "DELEGATION-SW-CONNECTOR")
        _sub(elem, AR + "SHORT-NAME", conn.short_name)
        _desc(elem, derivation)
        inner_iref = _sub(elem, AR + "INNER-PORT-IREF")
        _emit_port_in_composition_iref(
            _sub(inner_iref, AR + _PORT_IN_COMPOSITION_IREF_TAG[direction]),
            composition,
            epb_end,
            direction,
        )
        _sub(
            elem,
            AR + "OUTER-PORT-REF",
            _port_path(composition, conn.epb_port.name),
            DEST=_PORT_TAG[direction],
        )


def _emit_composition(
    elements: ET.Element,
    composition: str,
    outer_ports: list[DerivedPort],
    resolved: list[ResolvedConnector],
) -> None:
    """The composition (rule 5) in R22-11 child order: ``SHORT-NAME``,
    ``DESC``, ``PORTS`` (the delegation connectors' outer ports, rule 3),
    ``COMPONENTS`` (one ``SW-COMPONENT-PROTOTYPE`` per component the
    connectors name), ``CONNECTORS`` (``ASSEMBLY-``/``DELEGATION-SW-CONNECTOR``
    with absolute instance references). Empty ``PORTS``/``COMPONENTS``/
    ``CONNECTORS`` are omitted rather than written empty."""
    comp = _sub(elements, AR + COMPOSITION_DEST)
    _sub(comp, AR + "SHORT-NAME", composition)
    _desc(
        comp,
        f"Derived composition: {_UPSTREAM_NAMES_ONLY}, as the one composition "
        f"whose short name prefixes every {EPB_COMPONENT} connector reference "
        f"({composition!r}/<connector>). Its prototypes and connectors are "
        "derived from that connector text; its own ports are the delegation "
        "connectors' outer ports.",
    )

    # -- PORTS: one outer port per delegation connector (rule 3) ------------
    if outer_ports:
        ports = _sub(comp, AR + "PORTS")
        for port in sorted(outer_ports, key=lambda p: p.name):
            _emit_port_prototype(ports, port)

    # -- COMPONENTS: one prototype per component the connectors name ---------
    _emit_prototypes(comp, composition, resolved)

    # -- CONNECTORS ------------------------------------------------------------
    if resolved:
        connectors = _sub(comp, AR + "CONNECTORS")
        for conn in resolved:
            _emit_connector(connectors, composition, conn)


def _open_package(sub_packages: ET.Element, name: str) -> ET.Element:
    """Append the package ``name`` and return its ``ELEMENTS``, still empty."""
    pkg = _sub(sub_packages, AR + "AR-PACKAGE")
    _sub(pkg, AR + "SHORT-NAME", name)
    return _sub(pkg, AR + "ELEMENTS")


def _emit_blueprints(sub_packages: ET.Element, port_facts: list[PortFact]) -> None:
    # -- PortPrototypeBlueprints --------------------------------------
    elements = _open_package(sub_packages, "PortPrototypeBlueprints")
    for pf in sorted(port_facts, key=lambda p: p.name):
        bp = _sub(elements, AR + "PORT-PROTOTYPE-BLUEPRINT")
        _sub(bp, AR + "SHORT-NAME", pf.name)
        if pf.long_name:
            ln = _sub(bp, AR + "LONG-NAME")
            _sub(ln, AR + "L-4", pf.long_name, L="EN")
        if pf.desc:
            d = _sub(bp, AR + "DESC")
            _sub(d, AR + "L-2", pf.desc, L="EN")
        _sub(
            bp,
            AR + "INTERFACE-REF",
            _interface_path(pf.interface_name),
            DEST="SENDER-RECEIVER-INTERFACE",
        )


def _emit_interfaces(sub_packages: ET.Element, port_facts: list[PortFact]) -> None:
    """One interface per name, from the first port by name that has it."""
    # -- PortInterfaces -------------------------------------------------
    elements = _open_package(sub_packages, PORT_INTERFACES_PACKAGE)
    seen_if: set[str] = set()
    for pf in sorted(port_facts, key=lambda p: p.name):
        if pf.interface_name in seen_if:
            continue
        seen_if.add(pf.interface_name)
        sr = _sub(elements, AR + "SENDER-RECEIVER-INTERFACE")
        _sub(sr, AR + "SHORT-NAME", pf.interface_name)
        _sub(sr, AR + "IS-SERVICE", pf.is_service)
        des = _sub(sr, AR + "DATA-ELEMENTS")
        vdp = _sub(des, AR + "VARIABLE-DATA-PROTOTYPE")
        _sub(vdp, AR + "SHORT-NAME", pf.data_element_name)
        _sub(
            vdp,
            AR + "TYPE-TREF",
            _data_type_path(pf.type_name),
            DEST="APPLICATION-PRIMITIVE-DATA-TYPE",
        )


def _emit_data_types(sub_packages: ET.Element, port_facts: list[PortFact]) -> None:
    """One data type per name, from the first port by name that has it."""
    # -- ApplicationDataTypes -------------------------------------------
    elements = _open_package(sub_packages, APPLICATION_DATA_TYPES_PACKAGE)
    seen_type: set[str] = set()
    for pf in sorted(port_facts, key=lambda p: p.name):
        if pf.type_name in seen_type:
            continue
        seen_type.add(pf.type_name)
        dt = _sub(elements, AR + "APPLICATION-PRIMITIVE-DATA-TYPE")
        _sub(dt, AR + "SHORT-NAME", pf.type_name)
        _sub(dt, AR + "CATEGORY", pf.type_category)
        props = _sub(dt, AR + "SW-DATA-DEF-PROPS")
        variants = _sub(props, AR + "SW-DATA-DEF-PROPS-VARIANTS")
        cond = _sub(variants, AR + "SW-DATA-DEF-PROPS-CONDITIONAL")
        _sub(cond, AR + "COMPU-METHOD-REF", _compu_method_path(pf.type_name), DEST="COMPU-METHOD")
        if pf.unit:
            _sub(cond, AR + "UNIT-REF", _unit_path(pf.unit), DEST="UNIT")


def _emit_compu_methods(sub_packages: ET.Element, port_facts: list[PortFact]) -> None:
    """One compu method per data type, under the name of the type."""
    # -- CompuMethods -----------------------------------------------------
    elements = _open_package(sub_packages, COMPU_METHODS_PACKAGE)
    seen_compu: set[str] = set()
    for pf in sorted(port_facts, key=lambda p: p.name):
        if pf.type_name in seen_compu:
            continue
        seen_compu.add(pf.type_name)
        cm = _sub(elements, AR + "COMPU-METHOD")
        _sub(cm, AR + "SHORT-NAME", pf.type_name)
        # R22-11 child order: the IDENTIFIABLE children (DESC, CATEGORY)
        # first, then COMPU-METHOD's own (UNIT-REF, COMPU-INTERNAL-TO-PHYS);
        # COMPU-SCALES is admitted only inside COMPU-INTERNAL-TO-PHYS.
        if pf.enum_literals:
            _sub(cm, AR + "CATEGORY", "TEXTTABLE")
            internal_to_phys = _sub(cm, AR + "COMPU-INTERNAL-TO-PHYS")
            scales = _sub(internal_to_phys, AR + "COMPU-SCALES")
            for literal in pf.enum_literals:
                scale = _sub(scales, AR + "COMPU-SCALE")
                const = _sub(scale, AR + "COMPU-CONST")
                _sub(const, AR + "VT", literal)
        else:
            note = _sub(cm, AR + "DESC")
            _sub(
                note,
                AR + "L-2",
                "continuous/measured quantity -- full physical scaling "
                "coefficients omitted from the Config-I subset (not needed "
                "for v1 enum-based oracles)",
                L="EN",
            )
            _sub(cm, AR + "CATEGORY", pf.type_category or "LINEAR")
            if pf.unit:
                _sub(cm, AR + "UNIT-REF", _unit_path(pf.unit), DEST="UNIT")


def _emit_units(sub_packages: ET.Element, units: list[UnitFact]) -> None:
    # -- Units (verbatim from UNIT_FILE; docstring of ``source``, "Calibration") --
    # R22-11 child order of UNIT: SHORT-NAME, then DISPLAY-NAME,
    # FACTOR-SI-TO-UNIT (OFFSET-SI-TO-UNIT and PHYSICAL-DIMENSION-REF are not
    # carried). No package when no fact references a unit: nothing would
    # resolve into it.
    if not units:
        return
    elements = _open_package(sub_packages, UNITS_PACKAGE)
    for unit in units:
        unit_elem = _sub(elements, AR + "UNIT")
        _sub(unit_elem, AR + "SHORT-NAME", unit.name)
        if unit.display_name is not None:
            _sub(unit_elem, AR + "DISPLAY-NAME", unit.display_name)
        if unit.factor_si_to_unit is not None:
            _sub(unit_elem, AR + "FACTOR-SI-TO-UNIT", unit.factor_si_to_unit)


def _emit_component_package(
    sub_packages: ET.Element,
    port_facts: list[PortFact],
    connector_facts: list[ConnectorFact],
    composition: str,
    upstream_directions: dict[str, str],
) -> None:
    """The component types, then the composition. The connectors are resolved
    and the directions corroborated here, so their refusals come from here."""
    # -- SwComponentTypes (derived; see the provenance note above) --------
    elements = _open_package(sub_packages, "SwComponentTypes")
    resolved = _resolve_connectors(connector_facts, port_facts, composition)
    derived = _derived_ports(port_facts, resolved, composition)
    _corroborate_directions(derived, upstream_directions)
    _emit_component_types(elements, [p for p in derived if p.component != composition])
    _emit_composition(
        elements, composition, [p for p in derived if p.component == composition], resolved
    )


def build_subset_tree(
    port_facts: list[PortFact],
    connector_facts: list[ConnectorFact],
    composition: str,
    upstream_directions: dict[str, str],
    units: list[UnitFact],
) -> ET.Element:
    """The derived subset as an element tree. ``upstream_directions`` is
    :func:`source_facts._upstream_port_directions` of the Chassis collection,
    against which every derived port's direction is checked before anything is emitted.
    ``units`` is :func:`source_facts._resolve_units` of the port facts -- exactly the units
    their ``UNIT-REF``s name, in first-reference order, which is what makes
    every ``UNIT-REF`` of the subset resolve; an empty list emits no ``Units``
    package at all, since an empty package is a shape the reference never
    has."""
    ET.register_namespace("", AR_NS_URI)
    root = ET.Element(AR + "AUTOSAR")

    _derivation_sdg(root, provenance=PROVENANCE_NOTE)

    packages = _sub(root, AR + "AR-PACKAGES")
    top = _sub(packages, AR + "AR-PACKAGE")
    _sub(top, AR + "SHORT-NAME", TOP_PACKAGE)

    sub_packages = _sub(top, AR + "AR-PACKAGES")

    _emit_blueprints(sub_packages, port_facts)
    _emit_interfaces(sub_packages, port_facts)
    _emit_data_types(sub_packages, port_facts)
    _emit_compu_methods(sub_packages, port_facts)
    # Placed after the packages that reference it and before the derived
    # package, so the verbatim packages read in reference-chain order:
    # blueprint -> interface -> data type -> compu method -> unit.
    _emit_units(sub_packages, units)
    _emit_component_package(
        sub_packages, port_facts, connector_facts, composition, upstream_directions
    )

    _indent(root)
    return root
