"""The candidate ARXML reader's repair contract, first part: repaired keys and misplaced references.

The repair contract is the milestone's central claim. Every departure this reader has to make from
the document's own bytes is reported in `defects`, and **only** departures are -- a defect against a
value the graph does not hold is a false record in an assessment artifact. The references here are
nested where they do not belong, so that a reader could take one for a field it is not.

`test_arxml_candidate_names.py` holds the second part: names, duplicates, blanks, and what a defect
names.
"""

from __future__ import annotations

import ast
from xml.etree.ElementTree import Element

import pytest

from tools.assessment.arxml import candidate, canonical, entities
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_candidate import (
    AUTOSAR_NS,
    _every_key_field,
    _package,
    _raw_of,
    _read_fixture,
    _reader_module,
)

# --------------------------------------------------------------------------
# The repair: a key that cannot lie, a defect that cannot be hidden.
# --------------------------------------------------------------------------


def test_a_short_name_carrying_a_separator_cannot_forge_another_entitys_identity():
    """The reason the repair exists at all. `<SHORT-NAME>A/B</SHORT-NAME>` under `Pkg` and an entity
    `B` under a package `A` are two different things the document says, and an unrepaired reader
    calls both of them `/Pkg/A/B` -- so a candidate document, which the assessed party writes, would
    decide what another entity is called, and one of the two would be evicted out of `entities` into
    `duplicate_entities` where no comparison can reach it."""
    graph = _read_fixture("repaired-identifiers.arxml")
    components = graph["entities"]["components"]

    assert "/Pkg/A%2FB" in components
    assert "/Pkg/A" in components
    assert "/Pkg/A/B" in graph["entities"]["ports"]
    assert graph["duplicate_entities"] == []
    assert components["/Pkg/A%2FB"]["short_name"] == "A/B"


def test_the_escape_is_injective_so_a_repaired_key_cannot_collide_with_a_real_one():
    """`%` is escaped first, which is the whole of it: a scheme that escaped it last would spell the
    repair of `Pct/` and the document's own `Pct%2F` the same way, which is the same forgery by a
    different route."""
    components = _read_fixture("repaired-identifiers.arxml")["entities"]["components"]

    assert "/Pkg/Pct%2F" in components and components["/Pkg/Pct%2F"]["short_name"] == "Pct/"
    assert "/Pkg/Pct%252F" in components and components["/Pkg/Pct%252F"]["short_name"] == "Pct%2F"
    assert "/Pkg/Bracket%5B1%5D" in components


def test_every_repair_is_recorded_as_a_defect_rather_than_smoothed_away():
    """A repair nobody can see is the smoothing-away that makes an assessment worthless. Each entry
    names what was repaired, the key it now belongs to, the field it was read from and the
    document's own value -- and carries no address, which is what lets it survive the projection."""
    graph = _read_fixture("repaired-identifiers.arxml")

    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_REFERENCE_ESCAPED,
            "key": "/Pkg/A/Malformed",
            "field": "interface_key",
            "raw": "/Pkg[1]//If/",
        },
        {
            "defect": canonical.DEFECT_SHORT_NAME_ESCAPED,
            "key": "/Pkg/A%2FB",
            "field": "short_name",
            "raw": "A/B",
        },
        {
            "defect": canonical.DEFECT_SHORT_NAME_ESCAPED,
            "key": "/Pkg/Bracket%5B1%5D",
            "field": "short_name",
            "raw": "Bracket[1]",
        },
        {
            "defect": canonical.DEFECT_SHORT_NAME_ESCAPED,
            "key": "/Pkg/Pct%252F",
            "field": "short_name",
            "raw": "Pct%2F",
        },
        {
            "defect": canonical.DEFECT_SHORT_NAME_ESCAPED,
            "key": "/Pkg/Pct%2F",
            "field": "short_name",
            "raw": "Pct/",
        },
    ]
    assert not [entry for entry in graph["defects"] if set(entry) & {"path", "location"}]


def test_a_connector_endpoints_repaired_port_key_is_reported_like_every_other_reference(tmp_path):
    """A hole a *route* opens rather than a rule. Both keys of an endpoint are repaired the same way,
    and a `port_key` spelled through `canonical.reference_key` directly would be repaired with
    nothing in `defects` to say so -- so a candidate document could hide a malformed reference from
    every downstream report simply by writing it in a connector endpoint rather than in a port.
    `defects` is the only channel by which a repair survives into the projection M3B-2 compares."""
    document = _package(
        "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
        "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Assembly</SHORT-NAME>\n"
        "        <PROVIDER-IREF>\n"
        "          <CONTEXT-COMPONENT-REF>/Pkg//Ctx</CONTEXT-COMPONENT-REF>\n"
        "          <TARGET-P-PORT-REF>/Pkg//Tgt</TARGET-P-PORT-REF>\n"
        "        </PROVIDER-IREF>\n"
        "      </ASSEMBLY-SW-CONNECTOR>\n"
        "      <DELEGATION-SW-CONNECTOR><SHORT-NAME>Delegation</SHORT-NAME>\n"
        "        <OUTER-PORT-REF>/Pkg[9]/Outer</OUTER-PORT-REF>\n"
        "      </DELEGATION-SW-CONNECTOR>\n"
        "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
    )
    path = _arxml_doubles.document(tmp_path, "endpoints.arxml", document)
    graph = candidate.read_candidate(path)
    connectors = graph["entities"]["connectors"]

    assert connectors["/Pkg/Comp/Assembly"]["endpoints"] == [
        {"role": "PROVIDER-IREF", "component_key": "/Pkg/%00/Ctx", "port_key": "/Pkg/%00/Tgt"}
    ]
    assert connectors["/Pkg/Comp/Delegation"]["endpoints"] == [
        {"role": "OUTER-PORT-REF", "component_key": None, "port_key": "/Pkg%5B9%5D/Outer"}
    ]
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_REFERENCE_ESCAPED,
            "key": "/Pkg/Comp/Assembly",
            "field": "component_key",
            "raw": "/Pkg//Ctx",
        },
        {
            "defect": canonical.DEFECT_REFERENCE_ESCAPED,
            "key": "/Pkg/Comp/Assembly",
            "field": "port_key",
            "raw": "/Pkg//Tgt",
        },
        {
            "defect": canonical.DEFECT_REFERENCE_ESCAPED,
            "key": "/Pkg/Comp/Delegation",
            "field": "port_key",
            "raw": "/Pkg[9]/Outer",
        },
    ]


def _nested_endpoint_document(outer, inner):
    """One delegation connector whose `OUTER-PORT-REF` carries `outer` text and a nested `inner`."""
    return _package(
        "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
        "      <DELEGATION-SW-CONNECTOR><SHORT-NAME>Del</SHORT-NAME>\n"
        f"        <OUTER-PORT-REF>{outer}{inner}</OUTER-PORT-REF>\n"
        "      </DELEGATION-SW-CONNECTOR>\n"
        "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
    )


def test_a_reference_nested_inside_the_element_carrying_a_field_cannot_substitute_it_in_silence(
    tmp_path,
):
    """The eviction class one level in from where every earlier round looked: not in a name, not in
    the ancestor chain, but **inside the reference element itself**.

    `_endpoint` used to read a port in two *stages* -- every nested `TARGET-*-REF` first, and the
    endpoint element's own text only if that returned `None` -- and a stage that runs first is a
    stage the document can aim. `<OUTER-PORT-REF>/Pkg/Real<TARGET-P-PORT-REF>/Pkg/Decoy</TARGET-P-
    PORT-REF></OUTER-PORT-REF>` emitted `port_key: "/Pkg/Decoy"` with `defects` empty: the nested
    decoy answered first, so what the document wrote on the outer element was never a candidate and
    its loss was never a departure anything recorded.

    Both spellings are now pooled into one `reference_among` call, which is the rule the rest of the
    reader already uses: smallest emitted key out, every spelling the record does not carry recorded.
    The flattening entry beside it is the second half of the fact -- the outer element's complete
    character content is `/Pkg/Real/Pkg/Decoy`, assembled out of markup -- and it is what makes the
    substitution visible even where the two spellings resolve to one key."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "nested-endpoint.arxml",
            _nested_endpoint_document(
                "/Pkg/Real", "<TARGET-P-PORT-REF>/Pkg/Decoy</TARGET-P-PORT-REF>"
            ),
        )
    )

    assert graph["entities"]["connectors"]["/Pkg/Comp/Del"]["endpoints"] == [
        {"role": "OUTER-PORT-REF", "component_key": None, "port_key": "/Pkg/Decoy"}
    ]
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_MIXED_CONTENT_FLATTENED,
            "key": "/Pkg/Comp/Del",
            "field": "port_key",
            "raw": "/Pkg/Real/Pkg/Decoy",
        },
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/Comp/Del",
            "field": "port_key",
            "raw": "/Pkg/Real/Pkg/Decoy",
        },
    ]


def test_an_endpoint_written_the_way_autosar_declares_it_reports_nothing(tmp_path):
    """The other half of "every repair, and only repairs". Pooling the endpoint element beside its
    nested targets may not invent a departure for a document that wrote one spelling: a delegation's
    plain `OUTER-PORT-REF` contributes exactly itself, and an assembly's `PROVIDER-IREF` -- a
    composite in R22-11 rather than a reference -- contributes only its `TARGET-*-REF` child."""
    document = _package(
        "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
        "      <DELEGATION-SW-CONNECTOR><SHORT-NAME>Del</SHORT-NAME>\n"
        "        <OUTER-PORT-REF>/Pkg/Outer</OUTER-PORT-REF>\n"
        "      </DELEGATION-SW-CONNECTOR>\n"
        "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Asm</SHORT-NAME>\n"
        "        <PROVIDER-IREF><CONTEXT-COMPONENT-REF>/Pkg/C</CONTEXT-COMPONENT-REF>\n"
        "          <TARGET-P-PORT-REF>/Pkg/C/P</TARGET-P-PORT-REF></PROVIDER-IREF>\n"
        "      </ASSEMBLY-SW-CONNECTOR>\n"
        "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
    )
    graph = candidate.read_candidate(
        _arxml_doubles.document(tmp_path, "plain-endpoints.arxml", document)
    )
    connectors = graph["entities"]["connectors"]

    assert connectors["/Pkg/Comp/Del"]["endpoints"] == [
        {"role": "OUTER-PORT-REF", "component_key": None, "port_key": "/Pkg/Outer"}
    ]
    assert connectors["/Pkg/Comp/Asm"]["endpoints"] == [
        {"role": "PROVIDER-IREF", "component_key": "/Pkg/C", "port_key": "/Pkg/C/P"}
    ]
    assert graph["defects"] == []


def test_a_nested_reference_that_names_nothing_drops_nothing(tmp_path):
    """A nested `*-REF` whose text is blank names nothing, so the record keeps what the outer element
    wrote and no `value-dropped` claims a spelling the graph never had. The *flattening* is still
    reported, because the document did write markup inside a value this reader read as one string --
    which is the same split `reference_among` draws everywhere else: the fate of the value decides
    whether a departure is reportable."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "blank-nested-endpoint.arxml",
            _nested_endpoint_document("/Pkg/Real", "<TARGET-P-PORT-REF>   </TARGET-P-PORT-REF>"),
        )
    )

    assert graph["entities"]["connectors"]["/Pkg/Comp/Del"]["endpoints"] == [
        {"role": "OUTER-PORT-REF", "component_key": None, "port_key": "/Pkg/Real"}
    ]
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_MIXED_CONTENT_FLATTENED,
            "key": "/Pkg/Comp/Del",
            "field": "port_key",
            "raw": "/Pkg/Real",
        }
    ]


def test_a_blank_reference_records_no_escape_because_none_was_performed(tmp_path):
    """The other half of "every repair is reported": nothing else may be. A whitespace-only `*-REF`
    names nothing, so the record carries `null` -- and an entry claiming an escape of `""` against a
    field holding `null` would be a false statement in an artifact whose whole worth is that every
    line of it is true. It would also travel: the loop over the four interface spellings would
    record it and read on, so the entry could end up attached to a port whose interface came from a
    different element entirely."""
    document = _package(
        "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>C</SHORT-NAME><PORTS>\n"
        "      <P-PORT-PROTOTYPE><SHORT-NAME>P</SHORT-NAME>\n"
        '        <PROVIDED-INTERFACE-TREF DEST="X">   </PROVIDED-INTERFACE-TREF>\n'
        "      </P-PORT-PROTOTYPE>\n"
        "    </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
    )
    path = _arxml_doubles.document(tmp_path, "blank-reference.arxml", document)
    graph = candidate.read_candidate(path)

    assert graph["entities"]["ports"]["/Pkg/C/P"]["interface_key"] is None
    assert graph["defects"] == []
    assert canonical.reference_is_repaired("   ") is False


def _smuggling_data_type(wrapper):
    """A data type whose `UNIT-REF` is written inside a `wrapper` element rather than where R22-11
    declares it."""
    return _package(
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>DT</SHORT-NAME>\n"
        f"      <{wrapper}><UNIT-REF>/Pkg/Decoy</UNIT-REF></{wrapper}>\n"
        "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
    )


@pytest.mark.parametrize("wrapper", sorted(candidate.VALUE_ELEMENTS))
def test_a_reference_written_inside_a_value_element_is_not_read_as_model_content(tmp_path, wrapper):
    """The **substitution** class, which is the other direction from every eviction above and which
    reporting cannot reach.

    An eviction is the document writing two things where the record holds one: the reader was reading
    that place anyway, so pooling the spellings makes the loss reportable. A substitution is the
    document writing one thing in a place the reader reaches and AUTOSAR does not put one --
    `<VARIABLE-DATA-PROTOTYPE><SHORT-NAME>DE</SHORT-NAME><CATEGORY><TYPE-TREF>/Pkg/T</TYPE-TREF></
    CATEGORY>` emitted `type_key: "/Pkg/T"` with `defects` empty -- and *nothing could have reported
    it*, because a data element's record reads no `CATEGORY`: there was no capture to hang a
    flattening off and no losing spelling to drop. The round that found the residual argued the
    wrapper's own flattening always made it visible; this shape is the counterexample.

    So the fix is the boundary rather than the bookkeeping, and it is the rule `SHORT-NAME` has
    always had, stated for every value element instead of only the identity one: a value's content is
    a value. R22-11 is what says this costs a legitimate document nothing -- three of the five are
    `xsd:simpleContent` in every declaration, so a valid one has no element children to lose, and the
    two that are not lose nothing either: `IS-SERVICE`'s variation point admits only formula elements
    and `MULTIDIMENSIONAL-TIME`, the complex spelling of `PERIOD`, only `CSE-CODE` and
    `CSE-CODE-FACTOR` -- none of them a reference or a value this reader reads.

    Silence is still not the answer: the smuggled element is not *read*, and it stays visible in
    `unmodelled_nodes` as the unmodelled node it is."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path, f"smuggled-into-{wrapper.lower()}.arxml", _smuggling_data_type(wrapper)
        )
    )

    assert graph["entities"]["data_types"]["/Pkg/DT"]["unit_key"] is None
    assert "/Pkg/Decoy" not in _every_key_field(graph)
    assert graph["unmodelled_nodes"]["tags"][f"{AUTOSAR_NS}|UNIT-REF"] == 1


#: One shape per reference this reader reads, each with the spelling AUTOSAR declares written where
#: it belongs *and* a decoy of the same name smuggled into a value element beside it. The pair is
#: what makes each case an assertion about the boundary rather than about a null: the record must
#: carry the real key, and the decoy must reach no field at all.
SMUGGLED_REFERENCES = {
    "type_key": (
        "    <SENDER-RECEIVER-INTERFACE><SHORT-NAME>IF</SHORT-NAME><DATA-ELEMENTS>\n"
        "      <VARIABLE-DATA-PROTOTYPE><SHORT-NAME>DE</SHORT-NAME>\n"
        "        <TYPE-TREF>/Pkg/Real</TYPE-TREF>\n"
        "        <CATEGORY><TYPE-TREF>/Pkg/Decoy</TYPE-TREF></CATEGORY>\n"
        "      </VARIABLE-DATA-PROTOTYPE>\n"
        "    </DATA-ELEMENTS></SENDER-RECEIVER-INTERFACE>\n"
    ),
    "compu_method_key": (
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>DT</SHORT-NAME>\n"
        "      <CATEGORY>V<COMPU-METHOD-REF>/Pkg/Decoy</COMPU-METHOD-REF></CATEGORY>\n"
        "      <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>\n"
        "        <COMPU-METHOD-REF>/Pkg/Real</COMPU-METHOD-REF>\n"
        "      </SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
        "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
    ),
    "unit_key": (
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>DT</SHORT-NAME>\n"
        "      <CATEGORY>V<UNIT-REF>/Pkg/Decoy</UNIT-REF></CATEGORY>\n"
        "      <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS><SW-DATA-DEF-PROPS-CONDITIONAL>\n"
        "        <UNIT-REF>/Pkg/Real</UNIT-REF>\n"
        "      </SW-DATA-DEF-PROPS-CONDITIONAL></SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
        "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
    ),
    "runnable_key": (
        "    <TIMING-EVENT><SHORT-NAME>E</SHORT-NAME>\n"
        "      <START-ON-EVENT-REF>/Pkg/Real</START-ON-EVENT-REF>\n"
        "      <PERIOD>0.01<START-ON-EVENT-REF>/Pkg/Decoy</START-ON-EVENT-REF></PERIOD>\n"
        "    </TIMING-EVENT>\n"
    ),
    "interface_key": (
        "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>C</SHORT-NAME><PORTS>\n"
        "      <P-PORT-PROTOTYPE><SHORT-NAME>P</SHORT-NAME>\n"
        "        <PROVIDED-INTERFACE-TREF>/Pkg/Real</PROVIDED-INTERFACE-TREF>\n"
        "        <CATEGORY><REQUIRED-INTERFACE-TREF>/Pkg/Decoy</REQUIRED-INTERFACE-TREF></CATEGORY>\n"
        "      </P-PORT-PROTOTYPE>\n"
        "    </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
    ),
    "port_key": (
        "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
        "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Asm</SHORT-NAME>\n"
        "        <PROVIDER-IREF><TARGET-P-PORT-REF>/Pkg/Real</TARGET-P-PORT-REF>\n"
        "          <CATEGORY><TARGET-R-PORT-REF>/Pkg/Decoy</TARGET-R-PORT-REF></CATEGORY>\n"
        "        </PROVIDER-IREF>\n"
        "      </ASSEMBLY-SW-CONNECTOR>\n"
        "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
    ),
    "component_key": (
        "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
        "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Asm</SHORT-NAME>\n"
        "        <PROVIDER-IREF><CONTEXT-COMPONENT-REF>/Pkg/Real</CONTEXT-COMPONENT-REF>\n"
        "          <CATEGORY><CONTEXT-COMPONENT-REF>/Pkg/Decoy</CONTEXT-COMPONENT-REF></CATEGORY>\n"
        "        </PROVIDER-IREF>\n"
        "      </ASSEMBLY-SW-CONNECTOR>\n"
        "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
    ),
}


@pytest.mark.parametrize("field", sorted(SMUGGLED_REFERENCES))
def test_no_reference_this_reader_reads_can_be_smuggled_in_through_a_value(tmp_path, field):
    """The boundary as a *class*, over every reference field of the graph rather than over the one
    element the reviewer wrote the reproduction with.

    Each document writes the reference where R22-11 declares it -- through the
    `SW-DATA-DEF-PROPS-VARIANTS/SW-DATA-DEF-PROPS-CONDITIONAL` wrappers for the data-type pair, on
    the endpoint for the connector pair -- and a decoy of the same element name inside a value
    element beside it. The record must carry the real key, so the stop cannot have cost a legitimate
    read; and the decoy must appear in **no** key field of the graph, so it cannot have been pooled
    into some other record either."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path, f"smuggled-{field}.arxml", _package(SMUGGLED_REFERENCES[field])
        )
    )
    carried = _every_key_field(graph)

    assert "/Pkg/Real" in carried
    assert "/Pkg/Decoy" not in carried


#: Every element name the reader reads a *key* out of, as the wrapper a decoy is smuggled inside.
#: The endpoint families are represented by one spelling each, since `_endpoint` matches them by
#: shape and `entities.reads_a_value` answers for the shape rather than for the name.
REFERENCE_WRAPPERS = sorted(entities.REFERENCE_ELEMENTS) + [
    "TARGET-P-PORT-REF",
    "TARGET-R-PORT-REF",
    "OUTER-PORT-REF",
    "PROVIDED-OUTER-PORT-REF",
]


def _smuggled_into_a_reference(wrapper):
    """A decoy reference hidden inside `wrapper`, in a host whose record does **not** read `wrapper`
    itself.

    Two hosts rather than one, because a wrapper the host already reads is a different question: its
    own complete character content is captured and the flattening is reported, which is bookkeeping
    the reader has had since the mixed-content round. What is under test here is the wrapper the
    record reads *nothing* from -- the substitution shape, where no capture exists to report against.
    So a port hosts every wrapper but the four interface references, and an interface's data element,
    which reads only `TYPE-TREF`, hosts those four.
    """
    if wrapper in candidate.PORT_INTERFACE_REFERENCES:
        return (
            "    <SENDER-RECEIVER-INTERFACE><SHORT-NAME>IF</SHORT-NAME><DATA-ELEMENTS>\n"
            "      <VARIABLE-DATA-PROTOTYPE><SHORT-NAME>DE</SHORT-NAME>\n"
            "        <TYPE-TREF>/Pkg/Real</TYPE-TREF>\n"
            f"        <{wrapper}><TYPE-TREF>/Pkg/Decoy</TYPE-TREF></{wrapper}>\n"
            "      </VARIABLE-DATA-PROTOTYPE>\n"
            "    </DATA-ELEMENTS></SENDER-RECEIVER-INTERFACE>\n"
        )
    return (
        "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>C</SHORT-NAME><PORTS>\n"
        "      <P-PORT-PROTOTYPE><SHORT-NAME>P</SHORT-NAME>\n"
        "        <PROVIDED-INTERFACE-TREF>/Pkg/Real</PROVIDED-INTERFACE-TREF>\n"
        f"        <{wrapper}><REQUIRED-INTERFACE-TREF>/Pkg/Decoy</REQUIRED-INTERFACE-TREF></{wrapper}>\n"
        "      </P-PORT-PROTOTYPE>\n"
        "    </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
    )


@pytest.mark.parametrize("wrapper", REFERENCE_WRAPPERS)
def test_a_reference_written_inside_a_reference_is_not_read_as_model_content(tmp_path, wrapper):
    """Route eight's second half: the value elements were stopped at and the *references* were not,
    although a `*-REF`'s content is a value by this reader's own definition -- `reference_among`
    captures it whole and `canonical.reference_key` turns it into a key.

    `<COMPU-METHOD-REF DEST="COMPU-METHOD"><TYPE-TREF>/Pkg/Smuggled</TYPE-TREF></COMPU-METHOD-REF>`
    emitted `type_key: "/Pkg/Smuggled"` with `defects` empty -- the same substitution class the value
    elements closed, with only the wrapper's name changed. R22-11 types every name under test as
    `xsd:simpleContent`, so a legitimate document has no element child inside one to lose, which is
    why the real key must still be carried in every case here."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            f"smuggled-into-{wrapper.lower()}.arxml",
            _package(_smuggled_into_a_reference(wrapper)),
        )
    )
    carried = _every_key_field(graph)

    assert "/Pkg/Real" in carried
    assert "/Pkg/Decoy" not in carried


@pytest.mark.parametrize("wrapper", sorted(entities.VALUE_ELEMENTS) + REFERENCE_WRAPPERS)
def test_an_entity_written_inside_a_value_is_not_minted_by_the_census(tmp_path, wrapper):
    """The half of the boundary `candidate._within` could not close on its own, and the half the
    commit that introduced `VALUE_ELEMENTS` left open.

    `_within` refusing to *read* inside a value says nothing about whether the census *mints* one
    there, and `entities.classify_document` blocked descendants for `SHORT-NAME` alone. So a
    `<P-PORT-PROTOTYPE>` written inside a `<SYMBOL>` was still classified as a full entity, still got
    a canonical key from the ancestor chain and still got a record -- and beside a real port of the
    same name it *evicted* it, leaving both occurrences in `duplicate_entities`, `entities.ports`
    empty and `defects` empty. One rule, in `entities.py`, applied by both readers, is what closes
    it.

    Silence is still not the answer, and the biconditional is what says so: the phantom's own
    `SHORT-NAME` becomes a `short-name-dropped` entry with a `null` key, so a name the document wrote
    and this graph does not carry stays reported."""
    port = (
        "<P-PORT-PROTOTYPE><SHORT-NAME>Out</SHORT-NAME>"
        "<PROVIDED-INTERFACE-TREF>/Pkg/Real</PROVIDED-INTERFACE-TREF>"
        "</P-PORT-PROTOTYPE>"
    )
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            f"phantom-in-{wrapper.lower()}.arxml",
            _package(
                "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME>\n"
                f"      <{wrapper}>{port}</{wrapper}>\n"
                f"      <PORTS>{port}</PORTS>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert list(graph["entities"]["ports"]) == ["/Pkg/Comp/Out"]
    assert graph["entities"]["components"]["/Pkg/Comp"]["ports"] == ["/Pkg/Comp/Out"]
    assert graph["duplicate_entities"] == []
    assert "Out" in _raw_of(graph, canonical.DEFECT_SHORT_NAME_DROPPED)
    assert graph["unmodelled_nodes"]["tags"][f"{AUTOSAR_NS}|P-PORT-PROTOTYPE"] == 1


@pytest.mark.parametrize("nested", ["TARGET-R-PORT-REF", "CONTEXT-COMPONENT-REF"])
def test_a_reference_nested_inside_an_endpoint_reference_reaches_no_field(tmp_path, nested):
    """The shape the reference boundary *changes* for an endpoint, stated so the change is pinned
    rather than assumed.

    Route 7's pooling reaches a `TARGET-*-REF` written beside the endpoint element; it may not reach
    one written *inside* another reference, because a reference's content is a value. So the inner
    spelling contributes no candidate of its own -- and it does not vanish either: the outer
    element's complete character content is what the reader read, so the port key is the flattened
    `/Pkg/Real/Pkg/Decoy` and `mixed-content-flattened` says the reader had to assemble it out of
    markup. Before the boundary covered the references, a nested `CONTEXT-COMPONENT-REF` was read as
    the endpoint's *component* -- a second field, substituted, with nothing in `defects` about it."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            f"nested-{nested.lower()}.arxml",
            _package(
                "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
                "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Asm</SHORT-NAME>\n"
                "        <PROVIDER-IREF><TARGET-P-PORT-REF>/Pkg/Real"
                f"<{nested}>/Pkg/Decoy</{nested}></TARGET-P-PORT-REF></PROVIDER-IREF>\n"
                "      </ASSEMBLY-SW-CONNECTOR>\n"
                "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert graph["entities"]["connectors"]["/Pkg/Comp/Asm"]["endpoints"] == [
        {"role": "PROVIDER-IREF", "component_key": None, "port_key": "/Pkg/Real/Pkg/Decoy"}
    ]
    assert _raw_of(graph, canonical.DEFECT_MIXED_CONTENT_FLATTENED) == {"/Pkg/Real/Pkg/Decoy"}


def test_an_instance_reference_is_not_mistaken_for_a_reference_and_still_reads_both_ends(tmp_path):
    """The other direction: an instance reference is a genuine composite, and any boundary that
    stopped at one would delete both keys of every instance-reference endpoint in every document.
    A `-REF` suffix test would not have reached it -- `"PROVIDER-IREF".endswith("-REF")` is `False`
    -- so what this pins is the obligation itself, whatever the boundary is spelled as."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "plain-iref.arxml",
            _package(
                "    <COMPOSITION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME><CONNECTORS>\n"
                "      <ASSEMBLY-SW-CONNECTOR><SHORT-NAME>Asm</SHORT-NAME>\n"
                "        <PROVIDER-IREF><CONTEXT-COMPONENT-REF>/Pkg/C</CONTEXT-COMPONENT-REF>\n"
                "          <TARGET-P-PORT-REF>/Pkg/P</TARGET-P-PORT-REF></PROVIDER-IREF>\n"
                "      </ASSEMBLY-SW-CONNECTOR>\n"
                "    </CONNECTORS></COMPOSITION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert graph["entities"]["connectors"]["/Pkg/Comp/Asm"]["endpoints"] == [
        {"role": "PROVIDER-IREF", "component_key": "/Pkg/C", "port_key": "/Pkg/P"}
    ]
    assert graph["defects"] == []


def _read_argument(node):
    """The element name a reading call's second argument names, or `None` when it is neither a
    literal nor one of the module's own constants.

    A module-level constant is resolved rather than skipped: `_endpoint` spells its component
    reference `ENDPOINT_COMPONENT_REFERENCE`, and a scan that saw only literals would report the
    boundary complete while that one read sat outside it -- which is the exact failure mode this
    whole scan exists to catch.
    """
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return getattr(candidate, node.id, None)
    return None


def _names_read_by(*methods):
    """Every element name this module's source passes to one of `methods` as its second argument."""
    return {
        _read_argument(node.args[1])
        for node in ast.walk(_reader_module())
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in methods
        and len(node.args) > 1
    } - {None}


def test_the_walk_stops_at_exactly_the_elements_this_reader_reads_a_value_from():
    """`entities.VALUE_ELEMENTS` is one half of the boundary `_within` stops at, and its
    justification is that this reader reads a *value* out of each of them. A sixth value read added
    without joining the set would reopen the substitution route for that element alone, silently --
    so the set is checked against the module's own source rather than against a list restated here.

    Two methods and no more is what makes the scan possible: `_Reading.value` reads the single-valued
    fields and `_Reading.texts` the one sequence-valued one, and the `VT` loop that used to be
    written inline in `_compu_method_record` was a third reading site that this scan could not see.
    """
    assert _names_read_by("value", "texts") == set(entities.VALUE_ELEMENTS)
    assert entities.SHORT_NAME_TAG not in entities.VALUE_ELEMENTS
    assert candidate.VALUE_ELEMENTS is entities.VALUE_ELEMENTS


def test_the_walk_stops_at_exactly_the_elements_this_reader_reads_a_key_from():
    """The other half, and the one that was missing: a `*-REF`'s complete character content is a
    *value* by this reader's own definition -- `canonical.reference_key` turns it into a key -- so
    the elements a key is read from are elements a value is read from, and the boundary has to cover
    them. It did not, and `<COMPU-METHOD-REF><TYPE-TREF>/Pkg/Smuggled</TYPE-TREF></COMPU-METHOD-REF>`
    substituted a data element's type with `defects` empty.

    Scanned the same way as the value half, from two sources rather than one: `_Reading.reference` is
    called with the name, while `_Reading.reference_among` is handed nodes, so its fixed-name caller
    contributes `PORT_INTERFACE_REFERENCES` and its two shape-matched callers are pinned by the test
    below rather than by a name.
    """
    read_from = _names_read_by("reference") | set(candidate.PORT_INTERFACE_REFERENCES)

    assert read_from == set(entities.REFERENCE_ELEMENTS)
    assert entities.SHORT_NAME_TAG not in entities.REFERENCE_ELEMENTS
    assert candidate.REFERENCE_ELEMENTS is entities.REFERENCE_ELEMENTS


def test_the_endpoint_families_the_reader_matches_are_the_families_the_walk_stops_at():
    """`_endpoint` matches its two port spellings by *shape* -- a `TARGET-*-REF` nested inside an
    instance reference, and the endpoint element itself when it ends `-PORT-REF` -- so the boundary
    cannot pin them by name. It pins the constants instead: the reading rule and the stopping rule
    read the same three strings out of `entities.py`, which is what stops them drifting apart.

    And `-IREF` is the shape that must *not* stop the walk: an instance reference is a genuine
    composite, and stopping at one would delete the very `TARGET-*-REF` and `CONTEXT-COMPONENT-REF`
    children `_endpoint` reads. A `-REF` suffix never reaches one, since an `*-IREF` ends in the four
    characters `IREF` rather than `-REF`, so the negative half of the loop below is what keeps the
    two shape families from ever growing a spelling that does.
    """
    assert candidate.ENDPOINT_PORT_PREFIX is entities.ENDPOINT_PORT_PREFIX
    assert entities.PORT_REFERENCE_SUFFIX.endswith(entities.REFERENCE_SUFFIX)

    stops = lambda name: entities.reads_a_value(Element(f"{{{AUTOSAR_NS}}}{name}"))  # noqa: E731
    for name in sorted(entities.VALUE_ELEMENTS | entities.REFERENCE_ELEMENTS):
        assert stops(name), name
    for name in ("TARGET-P-PORT-REF", "TARGET-R-PORT-REF", "TARGET-DATA-ELEMENT-REF"):
        assert stops(name), name
    for name in ("OUTER-PORT-REF", "PROVIDED-OUTER-PORT-REF", "REQUIRED-OUTER-PORT-REF"):
        assert stops(name), name
    for name in ("PROVIDER-IREF", "INNER-PORT-IREF", "PORTS", "ELEMENTS", "SW-DATA-DEF-PROPS"):
        assert not stops(name), name
    assert not stops(entities.SHORT_NAME_TAG)
