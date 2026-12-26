"""Tests for tools.harness.source and its two halves over doubles of the upstream files: the
connectors and directions the derivation refuses, one port through the files (``_resolve_port``),
``extract_subset`` end to end, and one mode of the command line:

* --regenerate --out, the write mode, over a synthetic archive: it writes
  what ``extract_subset`` returns, reports the digest, writes nothing on a
  failure, and what it wrote is what --verify-upstream then reproduces.

``test_source.py`` covers the other two modes and the shape of the derived subset. These tests do
not need the real upstream archive either.
"""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from tools.harness import source, source_emit, source_facts
from tools.harness.source_facts import Endpoint
from tools.harness.tests._upstream_doubles import (
    _AR,
    _EPB_REFS,
    COMPOSITION,
    REFERENCE_PATH,
    _assembly,
    _assert_absolute_references_only,
    _chassis_collection,
    _component_types,
    _compu_methods,
    _delegation,
    _direction_source,
    _double_connectors,
    _double_directions,
    _double_facts,
    _ports,
    _subset_double,
    _unit_fact,
    _units,
)


def _double_units() -> list[source_facts.UnitFact]:
    """The one unit the double's facts reference (``Nm``, via ``Tq1``)."""
    return [_unit_fact("Nm")]


# --------------------------------------------------------------------------
# The connector shapes the derivation rules do not cover are refused in the
# one resolution pass (_resolve_connectors), never guessed at emission
# --------------------------------------------------------------------------


def test_an_assembly_connector_with_other_than_two_parsed_endpoints_is_refused():
    three_ended = source_facts.ConnectorFact(
        ref_name="Chassis/Odd",
        kind="ASSEMBLY",
        endpoints=[Endpoint("Epb", "EpbActrMod"), Endpoint("Ssm", "X"), Endpoint("Susp", "Y")],
    )
    with pytest.raises(ValueError, match=r"has 3 parsed endpoints, not 2"):
        _subset_double(connectors=_double_connectors() + [three_ended])


def test_an_assembly_connector_without_an_epb_end_is_refused():
    with pytest.raises(ValueError, match="has no Epb end"):
        _subset_double(
            connectors=_double_connectors()
            + [_assembly(Endpoint("Ssm", "EpbActrMod"), Endpoint("Susp", "EpbActrMod"))]
        )


def test_an_assembly_connector_whose_peer_is_the_composition_is_refused():
    # A peer type named like the composition would be emitted twice: as a
    # COMPOSITION-SW-COMPONENT-TYPE Chassis beside the composition Chassis,
    # and as a prototype Chassis inside Chassis.
    with pytest.raises(ValueError, match="names the composition 'Chassis' as the peer"):
        _subset_double(
            connectors=_double_connectors()
            + [_assembly(Endpoint("Epb", "EpbActrMod"), Endpoint("Chassis", "EpbActrMod"))]
        )


def test_a_delegation_connector_with_other_than_one_parsed_endpoint_is_refused():
    two_ended = source_facts.ConnectorFact(
        ref_name="Chassis/Odd",
        kind="DELEGATION",
        endpoints=[Endpoint("Epb", "EpbActvn"), Endpoint("Ssm", "EpbActvn")],
    )
    with pytest.raises(ValueError, match=r"has 2 parsed endpoints, not 1"):
        _subset_double(connectors=_double_connectors() + [two_ended])


def test_an_epb_port_rediscovered_with_the_opposite_direction_is_refused_naming_both_connectors():
    # Two assembly connectors name EpbActrMod on opposite ends: a silent
    # overwrite would leave the port's direction to connector order.
    connectors = [
        _assembly(Endpoint("Epb", "EpbActrMod"), Endpoint("Ssm", "EpbActrMod")),
        _assembly(Endpoint("Susp", "EpbActrMod"), Endpoint("Epb", "EpbActrMod")),
    ]
    with pytest.raises(ValueError) as excinfo:
        source_facts._discover_epb_ports(connectors)
    message = str(excinfo.value)
    assert "EpbActrMod" in message
    assert "Chassis/EpbActrModOfEpbToEpbActrModOfSsm" in message
    assert "Chassis/EpbActrModOfSuspToEpbActrModOfEpb" in message


def test_an_assembly_connector_whose_epb_end_position_contradicts_the_resolved_direction_is_refused():
    # EpbActrMod is a resolved P-port, but this connector text puts it at the
    # requester (second) end: the emitted PROVIDER-/REQUESTER-IREF would be
    # derived from the port's direction and contradict the connector's own text.
    contradicting = _assembly(Endpoint("Susp", "EpbActrMod"), Endpoint("Epb", "EpbActrMod"))
    with pytest.raises(
        ValueError, match=r"EpbActrModOfSuspToEpbActrModOfEpb.*requester.*Epb/EpbActrMod.*P"
    ):
        _subset_double(connectors=_double_connectors() + [contradicting])


def test_a_delegation_connector_naming_a_port_that_is_not_a_resolved_epb_port_is_refused():
    with pytest.raises(ValueError, match="Ssm/EpbActvn, which is not a resolved Epb port"):
        _subset_double(connectors=_double_connectors() + [_delegation("EpbActvn", "Ssm")])
    with pytest.raises(ValueError, match="Epb/EpbUnknown, which is not a resolved Epb port"):
        _subset_double(connectors=_double_connectors() + [_delegation("EpbUnknown", "Epb")])


# --------------------------------------------------------------------------
# Every derived direction is cross-checked against the DEST upstream's own
# <component>/<port> ELEMENT-REFs carry in the Chassis collection
# --------------------------------------------------------------------------


def test_upstream_port_directions_reads_every_port_dest_and_refuses_a_port_named_with_both():
    chassis = _chassis_collection(["Chassis"], _EPB_REFS, port_refs=_double_directions())
    assert source_facts._upstream_port_directions(chassis) == _double_directions()

    both = dict(_double_directions())
    both["Ssm/EpbActrMod"] = "P"
    twice = _chassis_collection(["Chassis"], _EPB_REFS, port_refs=_double_directions())
    refs = next(twice.iter(f"{_AR}ELEMENT-REFS"))
    extra = ET.SubElement(
        refs, f"{_AR}ELEMENT-REF", DEST="P-PORT-PROTOTYPE", BASE="SwComponentTypes_Example"
    )
    extra.text = "Ssm/EpbActrMod"
    with pytest.raises(ValueError, match="both a P-PORT-PROTOTYPE and an R-PORT-PROTOTYPE"):
        source_facts._upstream_port_directions(twice)


def test_a_derived_direction_that_agrees_with_every_upstream_dest_is_emitted_unchanged():
    checked = source_emit.build_subset_tree(
        _double_facts(), _double_connectors(), COMPOSITION, _double_directions(), _double_units()
    )
    assert ET.tostring(checked, encoding="unicode") == ET.tostring(
        _subset_double(), encoding="unicode"
    )


def test_a_derived_direction_upstream_states_differently_is_refused_naming_the_port():
    for key, source_name in (
        ("Epb/EpbActrMod", source_facts.ASSEMBLY_DIRECTION_SOURCE),
        ("Epb/EpbActvn", source_facts.DECLARED_DIRECTION_SOURCE),
        ("Ssm/EpbActrMod", source_facts.PEER_DIRECTION_SOURCE),
        ("Chassis/EpbActvn", source_facts.OUTER_DIRECTION_SOURCE),
    ):
        disagreeing = dict(_double_directions())
        disagreeing[key] = "R" if disagreeing[key] == "P" else "P"
        with pytest.raises(ValueError) as excinfo:
            _subset_double(directions=disagreeing)
        message = str(excinfo.value)
        assert key in message and source_name in message and "disagrees with upstream" in message


def test_a_derived_port_upstream_does_not_name_is_refused_naming_the_port():
    absent = dict(_double_directions())
    del absent["Susp/EpbActrTq"]
    with pytest.raises(
        ValueError, match=r"Susp/EpbActrTq .*has no P-/R-PORT-PROTOTYPE ELEMENT-REF"
    ):
        _subset_double(directions=absent)


# --------------------------------------------------------------------------
# _resolve_port: one port through the four upstream files. Which of several
# matching elements counts differs from element to element, and the real
# archive does not show it.
# --------------------------------------------------------------------------


_BLUEPRINT = (
    "<PORT-PROTOTYPE-BLUEPRINT><SHORT-NAME>EpbX</SHORT-NAME>"
    "<INTERFACE-REF>If1</INTERFACE-REF></PORT-PROTOTYPE-BLUEPRINT>"
)

_INTERFACE = (
    "<SENDER-RECEIVER-INTERFACE><SHORT-NAME>If1</SHORT-NAME><DATA-ELEMENTS>"
    "<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>De1</SHORT-NAME><TYPE-TREF>T1</TYPE-TREF>"
    "</VARIABLE-DATA-PROTOTYPE></DATA-ELEMENTS></SENDER-RECEIVER-INTERFACE>"
)

_DATA_TYPE = (
    "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>T1</SHORT-NAME></APPLICATION-PRIMITIVE-DATA-TYPE>"
)


def _resolved(
    blueprint: str = _BLUEPRINT,
    interface: str = _INTERFACE,
    data_type: str = _DATA_TYPE,
    compu: str = "",
) -> source_facts.PortFact:
    """The port ``EpbX`` resolved over the given elements of each file."""
    roots = [
        ET.fromstring(f'<AUTOSAR xmlns="{source_facts.AR_NS_URI}">{xml}</AUTOSAR>')
        for xml in (blueprint, interface, data_type, compu)
    ]
    discovery = source_facts.PortDiscovery("EpbX", "P", source_facts.ASSEMBLY_DIRECTION_SOURCE)
    return source_facts._resolve_port(discovery, *roots)


def test_a_port_whose_optional_elements_are_absent_resolves_with_empty_values():
    assert _resolved() == source_facts.PortFact(
        name="EpbX",
        direction="P",
        direction_source="assembly-connector",
        long_name="",
        desc="",
        interface_name="If1",
        is_service="false",
        data_element_name="De1",
        type_name="T1",
        type_category="",
        unit=None,
        enum_literals=[],
    )


def test_a_port_blueprint_without_an_interface_ref_is_refused_by_name():
    bare = "<PORT-PROTOTYPE-BLUEPRINT><SHORT-NAME>EpbX</SHORT-NAME>{}</PORT-PROTOTYPE-BLUEPRINT>"
    nested = "<ADMIN-DATA><INTERFACE-REF>If1</INTERFACE-REF></ADMIN-DATA>"
    for inner in ("", nested):  # only a direct child counts
        with pytest.raises(ValueError) as excinfo:
            _resolved(blueprint=bare.format(inner))
        assert str(excinfo.value) == "port blueprint 'EpbX' has no INTERFACE-REF"


def test_each_upstream_element_a_port_needs_is_refused_by_name_in_the_order_of_the_chain():
    files = {"blueprint": "", "interface": "", "data_type": ""}
    for present, message in (
        ("blueprint", "upstream does not define PORT-PROTOTYPE-BLUEPRINT 'EpbX'"),
        ("interface", "upstream does not define port interface 'If1'"),
        ("data_type", "upstream does not define application data type 'T1'"),
    ):
        with pytest.raises(ValueError) as excinfo:
            _resolved(**files)
        assert str(excinfo.value) == message
        del files[present]
    assert _resolved(**files).type_name == "T1"


def test_the_first_long_name_the_first_desc_and_the_first_interface_ref_of_a_blueprint_count():
    blueprint = (
        "<PORT-PROTOTYPE-BLUEPRINT><SHORT-NAME>EpbX</SHORT-NAME>"
        "<LONG-NAME><L-4> {} </L-4><L-4>second long</L-4></LONG-NAME>"
        "<DESC><L-2> {} </L-2><L-2>second desc</L-2></DESC>"
        "<INTERFACE-REF> If1 </INTERFACE-REF><INTERFACE-REF>If2</INTERFACE-REF>"
        "</PORT-PROTOTYPE-BLUEPRINT>"
    )
    fact = _resolved(blueprint=blueprint.format("first long", "first desc"))
    assert (fact.long_name, fact.desc, fact.interface_name) == ("first long", "first desc", "If1")
    # The first one counts also when it is empty.
    fact = _resolved(blueprint=blueprint.format("", ""))
    assert (fact.long_name, fact.desc) == ("", "")


def test_the_last_type_tref_of_the_first_variable_data_prototype_counts():
    interface = (
        "<SENDER-RECEIVER-INTERFACE><SHORT-NAME>If1</SHORT-NAME><DATA-ELEMENTS>"
        "<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>De1</SHORT-NAME>"
        "<TYPE-TREF>T0</TYPE-TREF><TYPE-TREF> T1 </TYPE-TREF>"
        "<INIT-VALUE><TYPE-TREF>T2</TYPE-TREF></INIT-VALUE></VARIABLE-DATA-PROTOTYPE>"
        "<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>De2</SHORT-NAME>"
        "<TYPE-TREF>T2</TYPE-TREF></VARIABLE-DATA-PROTOTYPE>"
        "</DATA-ELEMENTS></SENDER-RECEIVER-INTERFACE>"
    )
    every_type = "".join(_DATA_TYPE.replace("T1", name) for name in ("T0", "T1", "T2"))
    fact = _resolved(interface=interface, data_type=every_type)
    assert (fact.data_element_name, fact.type_name) == ("De1", "T1")


def test_the_last_unit_ref_and_the_last_compu_method_ref_of_a_data_type_count():
    data_type = (
        "<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>T1</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
        "<PROPS><COMPU-METHOD-REF>C1</COMPU-METHOD-REF><UNIT-REF>U1</UNIT-REF></PROPS>"
        "<PROPS><UNIT-REF>{unit}</UNIT-REF><COMPU-METHOD-REF>{compu}</COMPU-METHOD-REF></PROPS>"
        "</APPLICATION-PRIMITIVE-DATA-TYPE>"
    )
    compu = "".join(
        f"<COMPU-METHOD><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>{category}</CATEGORY>"
        f"<SCALES><VT> {name}a </VT><VT>{name}b</VT></SCALES></COMPU-METHOD>"
        for name, category in (("C1", "TEXTTABLE"), ("C2", "TEXTTABLE"), ("C3", "LINEAR"))
    )
    for last_compu, literals in (("C2", ["C2a", "C2b"]), ("C3", []), ("C4", []), ("", [])):
        fact = _resolved(data_type=data_type.format(unit=" U2 ", compu=last_compu), compu=compu)
        assert (fact.unit, fact.enum_literals) == ("U2", literals), last_compu
    # An empty last reference counts too; it does not fall back to the first.
    assert _resolved(data_type=data_type.format(unit="", compu="C2"), compu=compu).unit == ""


def test_the_kind_of_interface_and_of_data_type_counts_before_the_order_in_the_file():
    sender_receiver = _INTERFACE.replace("De1", "FromSr")
    client_server = _INTERFACE.replace("SENDER-RECEIVER", "CLIENT-SERVER").replace("De1", "FromCs")
    assert _resolved(interface=client_server + sender_receiver).data_element_name == "FromSr"
    assert _resolved(interface=client_server).data_element_name == "FromCs"

    def data_type(kind: str) -> str:
        return (
            f"<APPLICATION-{kind}-DATA-TYPE><SHORT-NAME>T1</SHORT-NAME>"
            f"<CATEGORY>{kind}</CATEGORY></APPLICATION-{kind}-DATA-TYPE>"
        )

    in_file = ["RECORD", "ARRAY", "PRIMITIVE"]
    while in_file:
        fact = _resolved(data_type="".join(data_type(kind) for kind in in_file))
        assert fact.type_category == in_file.pop()


# --------------------------------------------------------------------------
# extract_subset end to end over the five upstream files, as minimal doubles
# --------------------------------------------------------------------------


def _write_upstream_double(
    upstream_dir: Path,
    directions: dict[str, str],
    units: tuple[str, ...] = ("Nm", "Sec"),
    without_display_name: tuple[str, ...] = (),
) -> None:
    """The six AI-Specification files the extractor reads, reduced to the
    elements it consults, wiring Epb/EpbActrMod (P) to Ssm and delegating
    Epb/EpbActvn (R) to the Chassis composition. The unit file defines
    ``units`` in upstream's own shape (LONG-NAME, DESC, DISPLAY-NAME,
    FACTOR-SI-TO-UNIT, a BASE-relative PHYSICAL-DIMENSION-REF, in a package
    named as upstream names it), the ones in ``without_display_name`` with no
    DISPLAY-NAME; only ``Nm`` is referenced."""
    ns = 'xmlns="http://autosar.org/schema/r4.0"'

    def unit(name: str) -> str:
        display = (
            "" if name in without_display_name else f"<DISPLAY-NAME>{name.lower()}</DISPLAY-NAME>"
        )
        return (
            f"<UNIT><SHORT-NAME>{name}</SHORT-NAME>"
            f'<LONG-NAME><L-4 L="EN">{name} long</L-4></LONG-NAME><DESC><L-2 L="EN">{name} desc</L-2></DESC>'
            f"{display}<FACTOR-SI-TO-UNIT>1.0</FACTOR-SI-TO-UNIT>"
            '<PHYSICAL-DIMENSION-REF BASE="PhysicalDimensions" DEST="PHYSICAL-DIMENSION">Dim</PHYSICAL-DIMENSION-REF>'
            "</UNIT>"
        )

    (upstream_dir / source_facts.UNIT_FILE).write_text(
        f"<AUTOSAR {ns}><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Units_obsolete</SHORT-NAME><ELEMENTS>"
        + "".join(unit(name) for name in units)
        + "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )
    chassis = _chassis_collection(
        ["Chassis", "Epb", "Ssm"],
        ["Chassis/EpbActrModOfEpbToEpbActrModOfSsm"],
        port_refs=directions,
        delegation_refs=["Chassis/EpbActvnToEpbActvnOfEpb"],
    )
    (upstream_dir / source_facts.CHASSIS_FILE).write_text(
        ET.tostring(chassis, encoding="unicode"), encoding="utf-8"
    )

    def blueprint(name: str, interface: str) -> str:
        return (
            f"<PORT-PROTOTYPE-BLUEPRINT><SHORT-NAME>{name}</SHORT-NAME>"
            f'<LONG-NAME><L-4 L="EN">{name} long</L-4></LONG-NAME><DESC><L-2 L="EN">{name} desc</L-2></DESC>'
            f'<INTERFACE-REF BASE="PortInterfaces" DEST="SENDER-RECEIVER-INTERFACE">{interface}</INTERFACE-REF>'
            "</PORT-PROTOTYPE-BLUEPRINT>"
        )

    (upstream_dir / source_facts.PORT_PROTO_FILE).write_text(
        f"<AUTOSAR {ns}><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>PortPrototypeBlueprints</SHORT-NAME><ELEMENTS>"
        + blueprint("EpbActrMod", "EpbActrMod1")
        + blueprint("EpbActvn", "EpbActvn1")
        + "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )

    def interface(name: str, type_name: str) -> str:
        return (
            f"<SENDER-RECEIVER-INTERFACE><SHORT-NAME>{name}</SHORT-NAME><IS-SERVICE>false</IS-SERVICE>"
            f"<DATA-ELEMENTS><VARIABLE-DATA-PROTOTYPE><SHORT-NAME>{name[:-1]}</SHORT-NAME>"
            f'<TYPE-TREF BASE="ApplicationDataTypes" DEST="APPLICATION-PRIMITIVE-DATA-TYPE">{type_name}</TYPE-TREF>'
            "</VARIABLE-DATA-PROTOTYPE></DATA-ELEMENTS></SENDER-RECEIVER-INTERFACE>"
        )

    (upstream_dir / source_facts.PORT_IF_FILE).write_text(
        f"<AUTOSAR {ns}><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>PortInterfaces</SHORT-NAME><ELEMENTS>"
        + interface("EpbActrMod1", "BrkActrMod1")
        + interface("EpbActvn1", "Tq1")
        + "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )

    def data_type(name: str, unit: str | None) -> str:
        unit_ref = f'<UNIT-REF BASE="Units" DEST="UNIT">{unit}</UNIT-REF>' if unit else ""
        return (
            f"<APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>{name}</SHORT-NAME><CATEGORY>VALUE</CATEGORY>"
            "<SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>"
            f'<COMPU-METHOD-REF BASE="CompuMethods" DEST="COMPU-METHOD">{name}</COMPU-METHOD-REF>{unit_ref}'
            "</SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>"
            "</APPLICATION-PRIMITIVE-DATA-TYPE>"
        )

    (upstream_dir / source_facts.APP_DT_FILE).write_text(
        f"<AUTOSAR {ns}><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>ApplicationDataTypes</SHORT-NAME><ELEMENTS>"
        + data_type("BrkActrMod1", None)
        + data_type("Tq1", "Nm")
        + "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )

    (upstream_dir / source_facts.COMPU_FILE).write_text(
        f"<AUTOSAR {ns}><AR-PACKAGES><AR-PACKAGE><SHORT-NAME>CompuMethods</SHORT-NAME><ELEMENTS>"
        "<COMPU-METHOD><SHORT-NAME>BrkActrMod1</SHORT-NAME><CATEGORY>TEXTTABLE</CATEGORY>"
        "<COMPU-INTERNAL-TO-PHYS><COMPU-SCALES>"
        "<COMPU-SCALE><COMPU-CONST><VT>NoReq</VT></COMPU-CONST></COMPU-SCALE>"
        "<COMPU-SCALE><COMPU-CONST><VT>Apply</VT></COMPU-CONST></COMPU-SCALE>"
        "</COMPU-SCALES></COMPU-INTERNAL-TO-PHYS></COMPU-METHOD>"
        "<COMPU-METHOD><SHORT-NAME>Tq1</SHORT-NAME><CATEGORY>LINEAR</CATEGORY></COMPU-METHOD>"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )


_UPSTREAM_DOUBLE_DIRECTIONS = {
    "Epb/EpbActrMod": "P",
    "Ssm/EpbActrMod": "R",
    "Epb/EpbActvn": "R",
    "Chassis/EpbActvn": "R",
}


def test_a_unit_without_a_display_name_is_read_from_upstream_and_emitted_with_two_children(
    tmp_path,
):
    """The "absent child omitted" branch through ``extract_subset`` reading
    upstream-shaped XML, not only through ``build_subset_tree`` over a
    hand-built ``UnitFact``: a referenced unit upstream defines with no
    DISPLAY-NAME is carried as SHORT-NAME and FACTOR-SI-TO-UNIT and nothing
    invented between them."""
    _write_upstream_double(tmp_path, _UPSTREAM_DOUBLE_DIRECTIONS, without_display_name=("Nm",))
    root = ET.fromstring(source.extract_subset(tmp_path))
    (nm,) = _units(root)
    assert [(source_facts._local(c.tag), c.text) for c in nm] == [
        ("SHORT-NAME", "Nm"),
        ("FACTOR-SI-TO-UNIT", "1.0"),
    ]


def test_extract_subset_over_the_upstream_doubles_is_parseable_derived_and_byte_stable(tmp_path):
    _write_upstream_double(tmp_path, _UPSTREAM_DOUBLE_DIRECTIONS)
    text = source.extract_subset(tmp_path)
    again = source.extract_subset(tmp_path)
    assert text == again
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n') and text.endswith("\n")

    root = ET.fromstring(text)
    # Calibration: absolute references throughout, and a Units package holding
    # exactly the referenced unit (Sec is defined upstream, referenced by
    # nothing, and not carried) with its children verbatim and the
    # documentation and the physical-dimension reference dropped.
    _assert_absolute_references_only(root)
    (nm,) = _units(root)
    assert [(source_facts._local(c.tag), c.text) for c in nm] == [
        ("SHORT-NAME", "Nm"),
        ("DISPLAY-NAME", "nm"),
        ("FACTOR-SI-TO-UNIT", "1.0"),
    ]
    assert not any(source_facts._local(e.tag) == "PHYSICAL-DIMENSION-REF" for e in root.iter())
    note = root.find(f"{_AR}ADMIN-DATA/{_AR}SDGS/{_AR}SDG/{_AR}SD[@GID='provenance']")
    assert "no BASE" in note.text and source_facts.UNIT_FILE in note.text
    types = _component_types(root)
    assert set(types) == {"Epb", "Ssm", "Chassis"}
    epb = _ports(types["Epb"])
    assert {name: source_facts._local(port.tag) for name, port in epb.items()} == {
        "EpbActrMod": "P-PORT-PROTOTYPE",
        "EpbActvn": "R-PORT-PROTOTYPE",
    }
    assert _direction_source(epb["EpbActrMod"]) == "assembly-connector"
    assert _direction_source(epb["EpbActvn"]) == "delegation-declared"
    assert {name: source_facts._local(port.tag) for name, port in _ports(types["Ssm"]).items()} == {
        "EpbActrMod": "R-PORT-PROTOTYPE"
    }
    assert {
        name: source_facts._local(port.tag) for name, port in _ports(types["Chassis"]).items()
    } == {"EpbActvn": "R-PORT-PROTOTYPE"}
    connectors = {
        c.findtext(f"{_AR}SHORT-NAME"): source_facts._local(c.tag)
        for c in types["Chassis"].find(f"{_AR}CONNECTORS")
    }
    assert connectors == {
        "EpbActrModOfEpbToEpbActrModOfSsm": "ASSEMBLY-SW-CONNECTOR",
        "EpbActvnToEpbActvnOfEpb": "DELEGATION-SW-CONNECTOR",
    }
    # The verbatim packages came through the same run.
    assert set(_compu_methods(root)) == {"BrkActrMod1", "Tq1"}


def test_extract_subset_refuses_an_upstream_double_whose_port_dest_disagrees_with_the_derivation(
    tmp_path,
):
    for key in ("Epb/EpbActrMod", "Ssm/EpbActrMod", "Epb/EpbActvn", "Chassis/EpbActvn"):
        upstream_dir = tmp_path / key.replace("/", "_")
        upstream_dir.mkdir()
        disagreeing = dict(_UPSTREAM_DOUBLE_DIRECTIONS)
        disagreeing[key] = "R" if disagreeing[key] == "P" else "P"
        _write_upstream_double(upstream_dir, disagreeing)
        with pytest.raises(ValueError, match=f"{key} .*disagrees with upstream"):
            source.extract_subset(upstream_dir)


def test_extract_subset_refuses_a_referenced_unit_the_unit_file_does_not_define(tmp_path):
    _write_upstream_double(tmp_path, _UPSTREAM_DOUBLE_DIRECTIONS, units=("Sec",))
    with pytest.raises(ValueError, match=f"'Nm'.*{source_facts.UNIT_FILE}"):
        source.extract_subset(tmp_path)


def test_extract_subset_requires_the_unit_file(tmp_path):
    _write_upstream_double(tmp_path, _UPSTREAM_DOUBLE_DIRECTIONS)
    (tmp_path / source_facts.UNIT_FILE).unlink()
    with pytest.raises(FileNotFoundError, match=source_facts.UNIT_FILE):
        source.extract_subset(tmp_path)


# --------------------------------------------------------------------------
# --regenerate --out: the write mode, over an archive of the doubles
# --------------------------------------------------------------------------


def _upstream_archive(tmp_path: Path, **double_kwargs) -> tuple[Path, Path]:
    """``(archive, upstream_dir)``: the doubles written to a directory and
    zipped flat, the way upstream's archive lays its members out."""
    upstream_dir = tmp_path / "upstream"
    upstream_dir.mkdir()
    _write_upstream_double(upstream_dir, _UPSTREAM_DOUBLE_DIRECTIONS, **double_kwargs)
    archive = tmp_path / "AUTOSAR_MOD_AISpecification.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for member in sorted(upstream_dir.iterdir()):
            zf.write(member, member.name)
    return archive, upstream_dir


def _pin_archive(monkeypatch, archive: Path) -> str:
    """Point ``UPSTREAM_ZIP_SHA256`` at the doubles archive: ``regenerate``
    refuses any archive whose digest is not the pinned upstream's, and the
    doubles are not the upstream."""
    digest = source.sha256_file(archive)
    monkeypatch.setattr(source, "UPSTREAM_ZIP_SHA256", digest)
    return digest


def test_regenerate_writes_what_extract_subset_returns_and_reports_the_digests(
    tmp_path, capsys, monkeypatch
):
    archive, upstream_dir = _upstream_archive(tmp_path)
    archive_digest = _pin_archive(monkeypatch, archive)
    expected = source.extract_subset(upstream_dir)
    out = tmp_path / "out" / "Epb_ConfigI.arxml"
    out.parent.mkdir()

    result = source.regenerate(archive, out)
    assert result.ok, result.message
    assert out.read_bytes() == expected.encode("utf-8")
    assert source.sha256_text(expected) in result.message
    assert archive_digest in result.message

    # Overwrite: the old bytes are replaced, not appended to or kept.
    out.write_bytes(b"stale bytes from an earlier extractor\n")
    result = source.regenerate(archive, out)
    assert result.ok, result.message
    assert out.read_bytes() == expected.encode("utf-8")

    # The CLI spelling of the same, and its report.
    cli_out = tmp_path / "cli.arxml"
    assert source._cli(["--regenerate", str(archive), "--out", str(cli_out)]) == 0
    assert cli_out.read_bytes() == expected.encode("utf-8")
    printed = capsys.readouterr().out
    assert printed.startswith("[PASS] regenerated ") and source.sha256_text(expected) in printed

    # What --regenerate wrote is what --verify-upstream reproduces from the
    # same archive: the write and verify modes read the upstream one way.
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)
    shutil.copyfile(out, ref_copy / source.DERIVED_SUBSET_RELATIVE_PATH)
    verified = source.verify_upstream(archive, ref_copy)
    assert verified.ok, verified.message
    assert source._cli([str(ref_copy), "--verify-upstream", str(archive)]) == 0


def test_regenerate_writes_nothing_when_the_archive_or_the_extraction_fails(tmp_path, monkeypatch):
    out = tmp_path / "never.arxml"

    result = source.regenerate(tmp_path / "absent.zip", out)
    assert not result.ok and "not found" in result.message

    # An archive that is not the pinned upstream is refused before it is opened,
    # naming both digests: --regenerate replaces the TRUSTED file, and any zip
    # holding six files with the right basenames would otherwise be accepted.
    (tmp_path / "doubles").mkdir()
    archive, _ = _upstream_archive(tmp_path / "doubles")
    result = source.regenerate(archive, out)
    assert not result.ok
    assert "refusing to regenerate" in result.message
    assert source.sha256_file(archive) in result.message
    assert source.UPSTREAM_ZIP_SHA256 in result.message
    assert source_facts.UPSTREAM_ARCHIVE_FILENAME in result.message

    not_a_zip = tmp_path / "not.zip"
    not_a_zip.write_bytes(b"nope")
    _pin_archive(monkeypatch, not_a_zip)
    result = source.regenerate(not_a_zip, out)
    assert not result.ok and "not a valid zip" in result.message

    incomplete = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(incomplete, "w") as zf:
        zf.writestr(source_facts.CHASSIS_FILE, "<x/>")
        zf.writestr("other/" + source_facts.CHASSIS_FILE, "<x/>")  # a second member of one basename
    _pin_archive(monkeypatch, incomplete)
    result = source.regenerate(incomplete, out)
    assert not result.ok and "does not contain the expected" in result.message
    assert f"1/{len(source_facts.REQUIRED_UPSTREAM_FILES)}" in result.message
    assert source_facts.UNIT_FILE in result.message
    assert source_facts.CHASSIS_FILE not in result.message.split("missing", 1)[1]

    # An output directory that does not exist is a refusal, not a traceback.
    _pin_archive(monkeypatch, archive)
    result = source.regenerate(archive, tmp_path / "no-such-dir" / "x.arxml")
    assert not result.ok and "output directory does not exist" in result.message
    assert not (tmp_path / "no-such-dir").exists()
    assert not out.exists()

    # Every member present, but the referenced unit undefined: the refusal is
    # reported and nothing is written.
    archive, _ = _upstream_archive(tmp_path, units=("Sec",))
    _pin_archive(monkeypatch, archive)
    result = source.regenerate(archive, out)
    assert not result.ok and "extraction failed" in result.message and "'Nm'" in result.message

    assert not out.exists()


def test_cli_regenerate_and_out_go_together_and_exclude_verify_upstream(tmp_path, monkeypatch):
    archive, _ = _upstream_archive(tmp_path)
    _pin_archive(monkeypatch, archive)
    for argv in (
        ["--out", str(tmp_path / "x.arxml")],
        ["--regenerate", str(archive)],
        [
            "--regenerate",
            str(archive),
            "--out",
            str(tmp_path / "x.arxml"),
            "--verify-upstream",
            str(archive),
        ],
    ):
        with pytest.raises(SystemExit) as excinfo:
            source._cli(argv)
        assert excinfo.value.code == 2, argv
    assert not (tmp_path / "x.arxml").exists()
