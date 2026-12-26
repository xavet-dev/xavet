"""The candidate ARXML reader on values: `xml:space`, nested entities, ports and the small rules."""

from __future__ import annotations

import json

import pytest

from tools.assessment.arxml import candidate, canonical, entities, loading
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_candidate import (
    AUTOSAR_NS,
    _duplicate_group,
    _package,
    _raw_of,
    _read_fixture,
)
from tools.assessment.tests._arxml_doubles import CANDIDATE_DIR

# --------------------------------------------------------------------------
# `xml:space`, end to end, on values that really do reach a record.
# --------------------------------------------------------------------------


def test_a_preserved_value_reaches_a_record_unnormalized_and_is_reported():
    """`VT` inside a `COMPU-CONST` is a `VERBATIM-STRING`, one of the three types R22-11 declares
    `xml:space` on -- so this is schema-valid AUTOSAR carrying a line break into `enum_literals`, a
    modelled field. Kept rather than reflowed, because a value a document asked to be left alone is
    not this reader's to tidy; reported, because a graph that carried it silently would contradict
    the normalization its own schema describes."""
    graph = _read_fixture("preserved-whitespace.arxml")
    record = graph["entities"]["compu_methods"]["/Preserving/SwitchStates"]

    assert record["enum_literals"] == [
        "Kept\n   across   two lines",
        "Told to normalize",
        "Left alone",
    ]
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_LINE_BREAK_IN_VALUE,
            "key": "/Preserving/SwitchStates",
            "field": "enum_literals",
            "raw": "Kept\n   across   two lines",
        }
    ]


@pytest.mark.parametrize(
    "declared,expected",
    [
        ('xml:space="preserve"', "two    words\nand a line"),
        ('xml:space="default"', "two words and a line"),
        ('xml:space="collapse"', "two words and a line"),
        ("", "two words and a line"),
    ],
)
def test_a_space_declaration_that_is_not_preserve_normalizes_whatever_it_says(
    declared, expected, tmp_path
):
    """The documented fallback, which XML does not permit and a candidate export may carry anyway:
    anything that is not `preserve` normalizes. Refusing the document over an unknown value would
    make this reader a second, weaker validator; guessing that it means `preserve` would leave the
    reader's answer depending on a word nobody defined."""
    document = _package(
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>T</SHORT-NAME>\n"
        f"      <CATEGORY {declared}>two    words\nand a line</CATEGORY>\n"
        "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
    )
    path = _arxml_doubles.document(tmp_path, "spaced.arxml", document)
    graph = candidate.read_candidate(path)

    assert graph["entities"]["data_types"]["/Pkg/T"]["category"] == expected


def test_a_preserving_ancestor_reaches_a_value_that_declares_nothing_itself(tmp_path):
    """`xml:space` is *inherited*, which is the whole reason the reader resolves it in one walk from
    the root rather than by looking at the element it is reading."""
    document = _package(
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>T</SHORT-NAME>\n"
        "      <CATEGORY>two    words</CATEGORY>\n"
        '      <SW-DATA-DEF-PROPS xml:space="default"/>\n'
        "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n",
        root=' xml:space="preserve"',
    )
    path = _arxml_doubles.document(tmp_path, "inherited.arxml", document)
    graph = candidate.read_candidate(path)

    assert graph["entities"]["data_types"]["/Pkg/T"]["category"] == "two    words"
    assert graph["entities"]["data_types"]["/Pkg/T"]["short_name"] == "T"


@pytest.mark.parametrize(
    "categories", [("Alpha", "Beta"), ("Beta", "Alpha")], ids=["ascending", "descending"]
)
def test_a_preserved_value_stated_twice_is_chosen_by_its_spelling_not_its_indentation(
    tmp_path, categories
):
    """The half of the "chosen by a rule of the reader's own" contract that only a preserving
    subtree can reach.

    Outside one, every spelling is normalized before it is compared, so ordering on the raw text and
    ordering on the normalized text are the same order. *Inside* one they are not -- the raw text
    carries the document's indentation -- and a `min` over raw text alone therefore let the document
    decide which of two contradictory `<CATEGORY>`s the record carries by indenting one of them.
    `entities.short_name_reading` had already closed exactly that on the identity side, by ordering
    on `(normalized, raw)`; this is the value side of the same rule, which is why the two now spell
    the ordering key the same way.

    Both orders, and the indentation deliberately contradicts the alphabet: `Beta` is the indented
    one, so a `min` over raw text picks it (a space sorts below `A`) while a `min` over normalized
    text picks `Alpha`. Whichever way round the document writes them, the record carries `Alpha`
    and reports the spelling it did not carry."""
    written = "".join(
        f"      <CATEGORY>{'   ' if text == 'Beta' else ''}{text}</CATEGORY>\n"
        for text in categories
    )
    path = _arxml_doubles.document(
        tmp_path,
        "preserved-values.arxml",
        _package(
            "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>Dt</SHORT-NAME>\n"
            + written
            + "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n",
            root=' xml:space="preserve"',
        ),
    )
    graph = candidate.read_candidate(path)

    assert graph["entities"]["data_types"]["/Pkg/Dt"]["category"] == "Alpha"
    assert _raw_of(graph, canonical.DEFECT_VALUE_DROPPED) == {"   Beta"}


def test_a_reference_that_names_nothing_reports_no_flattening_either(tmp_path):
    """The `reference_among` guard, stated over *every* departure rather than only over the escape.

    A blank `*-REF` names nothing: the record carries `null`, and an entry claiming a repair against
    it would be a false record in an assessment artifact -- which is why the key is computed first
    and the escape reported only if one came back. The flattening note used to be written before
    that guard, so `<UNIT-REF> <FOO/> </UNIT-REF>` produced a `mixed-content-flattened` against a
    `unit_key` the graph holds as `null`: the same false record, one field along, arrived at by the
    same reasoning the guard exists to apply.

    The flattening is still reported where the value *does* reach the graph, which the second half
    asserts: the same markup around a reference that names something is a decision the reader made
    and the entry says so."""

    def graph_for(name, reference):
        return candidate.read_candidate(
            _arxml_doubles.document(
                tmp_path,
                name,
                _package(
                    "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>Dt</SHORT-NAME>\n"
                    f"      <UNIT-REF>{reference}</UNIT-REF>\n"
                    "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
                ),
            )
        )

    names_nothing = graph_for("blank-unit.arxml", " <FOO/> ")
    names_something = graph_for("marked-up-unit.arxml", "/Pkg<FOO/>/Unit")

    assert names_nothing["entities"]["data_types"]["/Pkg/Dt"]["unit_key"] is None
    assert names_nothing["defects"] == []
    assert names_something["entities"]["data_types"]["/Pkg/Dt"]["unit_key"] == "/Pkg/Unit"
    assert names_something["defects"] == [
        {
            "defect": canonical.DEFECT_MIXED_CONTENT_FLATTENED,
            "key": "/Pkg/Dt",
            "field": "unit_key",
            "raw": "/Pkg/Unit",
        }
    ]


# --------------------------------------------------------------------------
# Nesting, port variants, and the references that are not endpoints.
# --------------------------------------------------------------------------


def test_a_nested_entitys_model_content_is_never_read_as_its_parents():
    """The stop `_within` makes at an entity, made observable. An `APPLICATION-RECORD-DATA-TYPE`'s
    record elements carry `SW-DATA-DEF-PROPS` of their own, so a search that crossed into one would
    read the *first child's* compu method as the parent's -- confidently, and wrongly."""
    graph = _read_fixture("nested-data-types.arxml")
    parent = graph["entities"]["data_types"]["/Types/Reading"]
    bare = graph["entities"]["data_types"]["/Types/Bare"]

    assert parent["compu_method_key"] == "/Types/Degrees"
    assert parent["unit_key"] == "/Types/Celsius"
    assert parent["category"] == "STRUCTURE"
    # `Bare` is the decisive half: it carries no `SW-DATA-DEF-PROPS` of its own while its record
    # element carries one, so a reader that descended answers `/Types/Kelvin` where the truth is
    # that this type states nothing. `Reading` alone would pass either way, because R22-11 sequences
    # a type's own props before its `ELEMENTS` and a document-order search finds the right one first.
    assert bare["compu_method_key"] is None
    assert bare["unit_key"] is None
    assert "/Types/Reading/Outer" in graph["unknown_entities"]
    assert "/Types/Reading/Inner" in graph["unknown_entities"]
    assert "/Types/Bare/Only" in graph["unknown_entities"]


def test_a_port_variant_the_reference_never_writes_is_still_read():
    """`PR-PORT-PROTOTYPE` and `PORT-PROTOTYPE-BLUEPRINT` occur in no document this project wrote
    before this fixture. A reader that knew only the reference's two spellings reads the first as a
    port with no interface, and the second as no port at all."""
    graph = _read_fixture("port-variants.arxml")
    duplex = graph["entities"]["ports"]["/Variants/Rig/Duplex"]
    blueprint = graph["entities"]["ports"]["/Variants/DuplexBlueprint"]

    assert duplex["direction"] == "PR"
    assert duplex["interface_key"] == "/Variants/Duplexed"
    assert blueprint["direction"] is None
    assert blueprint["interface_key"] == "/Variants/Duplexed"
    assert blueprint["owner_key"] == "/Variants"


def test_a_mapping_reference_is_not_read_as_a_connector_endpoint():
    """`SW-CONNECTOR` declares `MAPPING-REF` beside its ends, so "every `*-REF` child is an end"
    invents a third end this connector does not have."""
    connector = _read_fixture("port-variants.arxml")["entities"]["connectors"][
        "/Variants/Rig/Loopback"
    ]

    assert sorted(endpoint["role"] for endpoint in connector["endpoints"]) == [
        "PROVIDER-IREF",
        "REQUESTER-IREF",
    ]
    assert "/Variants/DuplexMapping" not in json.dumps(connector)


def test_the_nested_collections_of_a_record_are_sorted_rather_than_left_in_document_order(tmp_path):
    """`data_elements` and `endpoints` are sets, not sequences: a data element is identified by its
    `SHORT-NAME` within the aggregation and a connector's two ends are its two ends whichever a
    writer emitted first. Left in document order they would make the projection of a reordered
    document differ from the projection of the document it reorders, which is the one property this
    milestone exists to have. `enum_literals` is the deliberate counter-case."""
    original = (CANDIDATE_DIR / "port-variants.arxml").read_text(encoding="utf-8")

    def block(name):
        opening = f"              <{name}>"
        closing = f"              </{name}>\n"
        start = original.index(opening)
        return original[start : original.index(closing) + len(closing)]

    provider, requester = block("PROVIDER-IREF"), block("REQUESTER-IREF")
    swapped = original.replace(provider + requester, requester + provider)
    path = _arxml_doubles.document(tmp_path, "swapped-ends.arxml", swapped)

    assert swapped != original
    committed = CANDIDATE_DIR / "port-variants.arxml"
    assert canonical.projection_bytes(
        candidate.read_projection(path)
    ) == canonical.projection_bytes(candidate.read_projection(committed))


# --------------------------------------------------------------------------
# The small documented rules, each with a document that exercises it.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written,expected,reported",
    [
        ("true", True, None),
        ("false", False, None),
        ("1", True, None),
        ("0", False, None),
        ("TRUE", True, None),
        ("  false  ", False, None),
        ("yes", None, "yes"),
        ("2", None, "2"),
        ("", None, None),
        ("   ", None, None),
    ],
)
def test_an_autosar_boolean_is_read_in_both_spellings_guessed_at_in_neither_and_never_silent(
    written, expected, reported, tmp_path
):
    """XSD accepts `true`/`false` and `1`/`0`, so both are read. A word that is neither stays `None`
    rather than becoming a guess: inventing `false` for `yes` would state something the document does
    not, and this reader is not a second, weaker validator.

    That half was always right; the *report* beside it was missing. `<IS-SERVICE>yes</IS-SERVICE>`
    used to emit `is_service: null` with `defects` empty, which made a document that stated something
    byte-for-byte indistinguishable from one that stated nothing -- the same substitution
    `reference_among` and `value` exist to report, performed by a *type* rather than by a second
    sibling. It is `value-dropped` rather than a new kind, because that kind's claim is exactly what
    happened: the document wrote it here and the record does not carry it.

    A blank spelling reports nothing, for the reason a blank `SHORT-NAME` is not a dropped name:
    no word was written, so no word failed to be carried, and an entry claiming one would be a false
    record in an assessment artifact."""
    document = _package(
        "    <SENDER-RECEIVER-INTERFACE><SHORT-NAME>If</SHORT-NAME>\n"
        f"      <IS-SERVICE>{written}</IS-SERVICE>\n"
        "    </SENDER-RECEIVER-INTERFACE>\n"
    )
    path = _arxml_doubles.document(tmp_path, "boolean.arxml", document)
    graph = candidate.read_candidate(path)

    assert graph["entities"]["interfaces"]["/Pkg/If"]["is_service"] is expected
    assert graph["defects"] == (
        []
        if reported is None
        else [
            {
                "defect": canonical.DEFECT_VALUE_DROPPED,
                "key": "/Pkg/If",
                "field": "is_service",
                "raw": reported,
            }
        ]
    )


@pytest.mark.parametrize(
    "tag,direction,reported",
    [
        ("P-PORT-PROTOTYPE", "P", None),
        ("R-PORT-PROTOTYPE", "R", None),
        ("PR-PORT-PROTOTYPE", "PR", None),
        ("PORT-PROTOTYPE", None, None),
        ("PORT-PROTOTYPE-BLUEPRINT", None, None),
        ("XYZ-PORT-PROTOTYPE", None, "XYZ"),
    ],
)
def test_a_port_tag_stating_a_direction_the_record_cannot_hold_says_so(
    tag, direction, reported, tmp_path
):
    """The same loss as `_boolean`'s unrecognized word, said by a *tag* rather than by an element's
    text. A port's direction is read off its own tag, and the port record is the one record with no
    `kind` -- so `<XYZ-PORT-PROTOTYPE>` used to emit `direction: null`, exactly what a port that
    states no direction emits, with the prefix the document wrote surviving nowhere in the graph.

    A bare `PORT-PROTOTYPE` and a `PORT-PROTOTYPE-BLUEPRINT` report nothing, and that is not an
    exception: neither states a direction to begin with, so there is none the record failed to
    carry. R22-11 declares exactly three directed port prototypes, and those three round-trip."""
    document = _package(
        "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>C</SHORT-NAME><PORTS>\n"
        f"      <{tag}><SHORT-NAME>P</SHORT-NAME></{tag}>\n"
        "    </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
    )
    graph = candidate.read_candidate(_arxml_doubles.document(tmp_path, "port-tag.arxml", document))

    assert graph["entities"]["ports"]["/Pkg/C/P"]["direction"] == direction
    assert graph["defects"] == (
        []
        if reported is None
        else [
            {
                "defect": canonical.DEFECT_VALUE_DROPPED,
                "key": "/Pkg/C/P",
                "field": "direction",
                "raw": reported,
            }
        ]
    )


def test_an_unknown_entity_keeps_the_spelling_its_defect_normalizes_away(tmp_path):
    """Why an unknown record carries `short_name`, stated as the thing that was false without it.

    Two claims this reader makes rest on "a repaired identity always reaches a record, where
    `short_name` keeps the document's own spelling": the graph schema's definition of `defect.field`
    as *where in that entity's record it lives*, and the rule that `defect.raw` may be normalized
    because nothing is lost by it. An unknown record holding only `tag` made both false for every
    entity outside the eight modelled collections -- `field: "short_name"` named a field that record
    did not have, and two names differing only in padding, which normalize to one key and evict each
    other into `duplicate_entities`, left two occurrences with the very spelling that separated them
    destroyed."""
    document = _package(
        '    <UNIT><SHORT-NAME xml:space="preserve">  Pad  </SHORT-NAME></UNIT>\n'
        "    <UNIT><SHORT-NAME>Pad</SHORT-NAME></UNIT>\n"
        "    <UNIT><SHORT-NAME>A/B</SHORT-NAME></UNIT>\n"
    )
    graph = candidate.read_candidate(_arxml_doubles.document(tmp_path, "unknown.arxml", document))
    group = _duplicate_group(graph, "/Pkg/Pad")

    assert graph["unknown_entities"]["/Pkg/A%2FB"]["short_name"] == "A/B"
    assert [occurrence["record"]["short_name"] for occurrence in group["occurrences"]] == [
        "  Pad  ",
        "Pad",
    ]
    assert {entry["field"] for entry in graph["defects"] if entry["field"] == "short_name"} <= set(
        _record_fields(graph, "unknown")
    )


def _record_fields(graph, collection):
    """Every field name the records of one collection carry, provenance excluded."""
    records = (
        list(graph["unknown_entities"].values())
        if collection == "unknown"
        else list(graph["entities"][collection].values())
    )
    return {name for record in records for name in record if name not in ("path", "location")}


def test_a_well_formed_document_modelling_nothing_reads_into_an_empty_graph(
    tmp_path, graph_validator
):
    """The document that is *not* refused: its root is in a recognized namespace, so an empty graph
    here is the honest statement that this document models nothing -- which is exactly the answer
    `require_recognized_root` exists to keep distinguishable from "the reader could not tell"."""
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{AUTOSAR_NS}">\n'
        "  <AR-PACKAGES/>\n"
        "</AUTOSAR>\n"
    )
    path = _arxml_doubles.document(tmp_path, "models-nothing.arxml", document)
    graph = candidate.read_candidate(path)

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert graph["entities"] == {name: {} for name in entities.MODELLED_COLLECTIONS}
    assert graph["unknown_entities"] == {} and graph["duplicate_entities"] == []
    assert graph["unmodelled_nodes"]["count"] == 2
    assert graph["defects"] == []


def test_the_graph_entry_point_refuses_an_unrecognized_root_itself(tmp_path):
    """`graph_from_document` is public and takes a bare document, so a caller could otherwise reach
    a graph with zero entities around this package's own refusal -- and "zero entities" is
    indistinguishable from a document that genuinely models nothing."""
    path = _arxml_doubles.document(
        tmp_path, "foreign-root.arxml", _arxml_doubles.FOREIGN_ROOT_ARXML
    )
    document = loading.load_document(path)

    with pytest.raises(entities.CandidateLoadError) as refusal:
        candidate.graph_from_document(document)

    assert refusal.value.reason == entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED
