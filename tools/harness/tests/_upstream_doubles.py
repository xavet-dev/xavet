"""Doubles of upstream's facts, connectors and Chassis collection, and readers of the subset derived
from them, that `test_source*.py` share."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from tools.harness import source_emit, source_facts
from tools.harness.source_facts import Endpoint

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
_AR = source_facts.AR


def _port_fact(
    name: str,
    type_name: str,
    enum_literals: list[str] | None = None,
    direction: str = "P",
    direction_source: str = source_facts.ASSEMBLY_DIRECTION_SOURCE,
    interface_name: str | None = None,
    unit: str = "Nm",
) -> source_facts.PortFact:
    return source_facts.PortFact(
        name=name,
        direction=direction,
        direction_source=direction_source,
        long_name=f"{name} long name",
        desc=f"{name} desc",
        interface_name=interface_name or f"{name}1",
        is_service="false",
        data_element_name=name,
        type_name=type_name,
        type_category="VALUE",
        unit=None if enum_literals else unit,
        enum_literals=list(enum_literals or []),
    )


def _unit_fact(name: str, display_name: str | None = None) -> source_facts.UnitFact:
    return source_facts.UnitFact(name, name if display_name is None else display_name, "1.0")


def _assembly(provider: Endpoint, requester: Endpoint) -> source_facts.ConnectorFact:
    return source_facts.ConnectorFact(
        ref_name=(
            f"Chassis/{provider.port}Of{provider.component}"
            f"To{requester.port}Of{requester.component}"
        ),
        kind="ASSEMBLY",
        endpoints=[provider, requester],
    )


def _delegation(port: str, comp: str) -> source_facts.ConnectorFact:
    return source_facts.ConnectorFact(
        ref_name=f"Chassis/{port}To{port}Of{comp}",
        kind="DELEGATION",
        endpoints=[Endpoint(comp, port)],
    )


COMPOSITION = "Chassis"


def _double_facts() -> list[source_facts.PortFact]:
    return [
        _port_fact("EpbActrMod", "BrkActrMod1", ["NoReq", "Apply", "Release"]),
        _port_fact("EpbActrTq", "Tq1", direction="R"),
        _port_fact(
            "EpbActvn",
            "Tq1",
            direction="R",
            direction_source=source_facts.DECLARED_DIRECTION_SOURCE,
        ),
    ]


def _double_connectors() -> list[source_facts.ConnectorFact]:
    # Two assembly connectors (Epb provides one, requires the other) and one
    # delegation connector, spelled the way upstream's Chassis collection
    # spells them: "Chassis/<name>".
    return [
        _assembly(Endpoint("Epb", "EpbActrMod"), Endpoint("Ssm", "EpbActrMod")),
        _assembly(Endpoint("Susp", "EpbActrTq"), Endpoint("Epb", "EpbActrTq")),
        _delegation("EpbActvn", "Epb"),
    ]


def _double_directions() -> dict[str, str]:
    """What the Chassis collection states for the double's derived ports: the
    Epb ports, the peer ports (opposite) and the outer port (same)."""
    return {
        "Epb/EpbActrMod": "P",
        "Epb/EpbActrTq": "R",
        "Epb/EpbActvn": "R",
        "Ssm/EpbActrMod": "R",
        "Susp/EpbActrTq": "P",
        "Chassis/EpbActvn": "R",
    }


def _subset_double(
    facts: list[source_facts.PortFact] | None = None,
    connectors: list[source_facts.ConnectorFact] | None = None,
    directions: dict[str, str] | None = None,
    units: list[source_facts.UnitFact] | None = None,
) -> ET.Element:
    facts = facts if facts is not None else _double_facts()
    return source_emit.build_subset_tree(
        facts,
        connectors if connectors is not None else _double_connectors(),
        COMPOSITION,
        directions if directions is not None else _double_directions(),
        units
        if units is not None
        else [_unit_fact(u) for u in source_facts._units_in_reference_order(facts)],
    )


def _compu_methods(root: ET.Element) -> dict[str, ET.Element]:
    out = {}
    for pkg in root.iter(f"{_AR}AR-PACKAGE"):
        if pkg.findtext(f"{_AR}SHORT-NAME") == "CompuMethods":
            for cm in pkg.iter(f"{_AR}COMPU-METHOD"):
                out[cm.findtext(f"{_AR}SHORT-NAME")] = cm
    return out


def _autosar_paths(root: ET.Element) -> dict[str, ET.Element]:
    """Every element with a SHORT-NAME, keyed by its absolute AUTOSAR path."""
    out: dict[str, ET.Element] = {}

    def walk(elem: ET.Element, prefix: str) -> None:
        for child in elem:
            name = child.findtext(f"{_AR}SHORT-NAME")
            if name is not None:
                path = f"{prefix}/{name}"
                assert path not in out, f"duplicate AUTOSAR path {path}"
                out[path] = child
                walk(child, path)
            else:
                walk(child, prefix)

    walk(root, "")
    return out


def _package(root: ET.Element, short_name: str) -> ET.Element:
    for pkg in root.iter(f"{_AR}AR-PACKAGE"):
        if pkg.findtext(f"{_AR}SHORT-NAME") == short_name:
            return pkg
    raise AssertionError(f"no AR-PACKAGE {short_name!r}")


def _component_types(root: ET.Element) -> dict[str, ET.Element]:
    elements = _package(root, "SwComponentTypes").find(f"{_AR}ELEMENTS")
    assert elements is not None
    return {e.findtext(f"{_AR}SHORT-NAME"): e for e in elements}


def _ports(component: ET.Element) -> dict[str, ET.Element]:
    ports = component.find(f"{_AR}PORTS")
    return {} if ports is None else {p.findtext(f"{_AR}SHORT-NAME"): p for p in ports}


def _direction_source(port: ET.Element) -> str | None:
    for sd in port.iterfind(f"{_AR}ADMIN-DATA/{_AR}SDGS/{_AR}SDG[@GID='XAVET-DERIVATION']/{_AR}SD"):
        if sd.get("GID") == "direction-source":
            return sd.text
    return None


def _assert_resolves(paths: dict[str, ET.Element], ref: ET.Element) -> ET.Element:
    ref_tag = source_facts._local(ref.tag)
    assert ref.text in paths, f"{ref_tag} {ref.text!r} does not resolve in the document"
    target = paths[ref.text]
    target_tag = source_facts._local(target.tag)
    assert ref.get("DEST") == target_tag, (ref.text, ref.get("DEST"), target_tag)
    return target


def _references(root: ET.Element) -> list[ET.Element]:
    """Every ``*-REF`` / ``*-TREF`` leaf of the document, in document order
    (a ``*-INSTANCE-REF`` is a container of references, not one)."""
    return [
        e
        for e in root.iter()
        if source_facts._local(e.tag).endswith(("-REF", "-TREF")) and len(e) == 0
    ]


def _assert_absolute_references_only(root: ET.Element) -> None:
    """The calibration's shape (module docstring of ``source``, "Calibration"):
    no element carries a ``BASE`` attribute, every reference text is an
    absolute AUTOSAR path, and every one resolves inside the document to an
    element of its ``DEST`` -- which is what the ``Units`` package is for."""
    with_base = [(source_facts._local(e.tag), e.text) for e in root.iter() if "BASE" in e.attrib]
    assert with_base == [], with_base
    refs = _references(root)
    assert refs, "a subset with no references at all is not the derived subset"
    relative = [
        (source_facts._local(e.tag), e.text) for e in refs if not (e.text or "").startswith("/")
    ]
    assert relative == [], relative
    paths = _autosar_paths(root)
    for ref in refs:
        _assert_resolves(paths, ref)


def _units(root: ET.Element) -> list[ET.Element]:
    """The ``UNIT`` elements of the ``Units`` package, in document order."""
    elements = _package(root, "Units").find(f"{_AR}ELEMENTS")
    assert elements is not None
    assert all(source_facts._local(u.tag) == "UNIT" for u in elements)
    return list(elements)


def _chassis_collection(
    composition_names: list[str],
    connector_refs: list[str],
    port_refs: dict[str, str] | None = None,
    delegation_refs: list[str] | None = None,
    atomic_names: list[str] | None = None,
) -> ET.Element:
    """A Chassis collection double: composition (and atomic component type)
    refs, assembly (and delegation) connector refs, and ``<component>/<port>``
    refs whose DEST states each port's direction (``port_refs`` maps the ref
    text to P/R)."""

    def ref(dest: str, text: str) -> str:
        return f'<ELEMENT-REF DEST="{dest}" BASE="SwComponentTypes_Example">{text}</ELEMENT-REF>'

    refs = "".join(
        [ref("COMPOSITION-SW-COMPONENT-TYPE", n) for n in composition_names]
        + [ref("ATOMIC-SW-COMPONENT-TYPE", n) for n in atomic_names or []]
        + [ref("ASSEMBLY-SW-CONNECTOR", r) for r in connector_refs]
        + [ref("DELEGATION-SW-CONNECTOR", r) for r in delegation_refs or []]
        + [ref(f"{d}-PORT-PROTOTYPE", text) for text, d in (port_refs or {}).items()]
    )
    return ET.fromstring(
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0"><AR-PACKAGES><AR-PACKAGE>'
        "<SHORT-NAME>Collections_Blueprint</SHORT-NAME><ELEMENTS><COLLECTION>"
        f"<SHORT-NAME>Chassis</SHORT-NAME><ELEMENT-REFS>{refs}</ELEMENT-REFS>"
        "</COLLECTION></ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>"
    )


_EPB_REFS = ["Chassis/EpbActrModOfEpbToEpbActrModOfSsm", "Chassis/EpbActrTqOfSuspToEpbActrTqOfEpb"]
