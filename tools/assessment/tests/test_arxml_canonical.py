"""Canonical keys, structural paths, whitespace and the semantic projection.

Six families of assertion, and each is written against the failure the obvious implementation
produces rather than against the success the right one does:

* **Identity.** A key is the `SHORT-NAME` chain and nothing else, so the wrapper elements between a
  package and its component contribute no segment and two entities named alike under different
  parents are two entities. The documents below are shaped so that a key built from the *element*
  chain, or from a name taken from a descendant, produces a visibly different answer.
* **Address.** A path carries a positional index at every level, so two identical siblings are
  distinguishable -- the property that lets a finding point at one of two entities colliding on one
  key. Asserted over the loader's own addressing, since a second numbering rule computed here would
  be free to disagree with the one every location in the document is recorded under.
* **Collision.** The three shapes a colliding key can take -- two differing occurrences in one
  collection, two occurrences in two collections, and a modelled occurrence beside an unrecognized
  one -- each asserted to put **none** of its occurrences in `entities` and all of them, complete,
  in `duplicate_entities`. The first fixture's occurrences deliberately *differ*: a test using two
  identical records would pass even if one of them were dropped.
* **The projection.** Every provenance field gone, the result validating against the committed
  projection schema, and projecting twice producing the same bytes as projecting once. Swept over
  every committed graph fixture rather than over one hand-built graph, so a field that survives the
  drop in a shape this suite forgot to author still fails.
* **The repair, and its escape scheme.** `key_segment` escapes `%` first, which is what makes the
  scheme injective -- asserted as the *property*, over every pair of awkward names, and not as a
  table of examples: a scheme escaping `%` last fails it on `("A/B", "A%2FB")` alone, and that pair
  is exactly the identity forgery the escape exists to prevent. `reference_key` escapes per segment
  and never on the separators, which are the document's own; `file_name` escapes what the graph's
  own `source.file_name` pattern excludes, so a document read from a file whose name POSIX permits
  and that pattern does not cannot make the reader print a graph its own committed schema rejects.
* **Equivalence** (task 5). One model written five ways, under `fixtures/arxml/equivalent/`: a
  baseline, three documents differing from it in exactly one of order, prefix and insignificant
  whitespace, and one control differing in the model itself. The three project to bytes identical to
  the baseline's while their *graphs* differ, which is the distinction the whole design rests on;
  the control projects differently, which is what stops the first claim from being satisfiable by a
  projection that describes nothing. That each pair really differs in one dimension alone is
  asserted mechanically over the fixture bytes rather than taken on trust, and equality throughout
  is decided on serialized bytes -- checked for blindness by changing every leaf and every key of a
  real projection in turn and requiring the bytes to notice.

The graphs assembled here are **schema-valid**: each is validated against the committed graph schema
in the same test that asserts about it, so the arithmetic and the shape are pinned together rather
than separately. Which collection a real element belongs to, and what its record holds, is task 4's:
the candidates below are hand-built for that reason, and their records are the ones task 1's
conformance fixtures already committed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tools.assessment.arxml import candidate, canonical, entities, loading
from tools.assessment.arxml.loading import Location
from tools.assessment.tests import _arxml_doubles, _wheel_inventory

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
GRAPH_SCHEMA = ASSESSMENT_DIR / "schemas" / "normalized-architecture-graph.schema.json"
PROJECTION_SCHEMA = ASSESSMENT_DIR / "schemas" / "normalized-architecture-projection.schema.json"
GRAPH_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "normalized-graph"
EQUIVALENT_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "equivalent"

AUTOSAR_NS = "http://autosar.org/schema/r4.0"

#: The document every other member of the equivalence set is a variation of.
BASELINE = "baseline.arxml"

#: The variations that are the *same model*: one differing from the baseline only in element order,
#: one only in namespace prefix, one only in insignificant whitespace. Their projections must be
#: byte-identical to the baseline's; their graphs must not be.
EQUIVALENT_VARIANTS = ("prefixed.arxml", "reordered.arxml", "respaced.arxml")

#: The control: a document differing from the baseline in the *model* -- one port renamed -- whose
#: projection must therefore differ. Without it, invariance is satisfiable by a projection that
#: describes nothing at all.
DIVERGENT_VARIANTS = ("renamed-port.arxml",)

#: The provenance a projection must not carry, at any depth: the two entity-level fields and the two
#: document-level blocks. Scanned for recursively rather than checked on the top level, because a
#: `path` that survived on a duplicate occurrence would be invisible to a shallower check.
PROVENANCE_NAMES = frozenset({"path", "location", "source", "unmodelled_nodes"})


# --------------------------------------------------------------------------
# Documents. Each one exists to break a specific wrong rule.
# --------------------------------------------------------------------------

#: Two packages holding a component of the same name, and a nested package. A key built from the
#: element chain would spell `AR-PACKAGES` and `ELEMENTS`; a key without the parent chain would give
#: both `Shared` components one identity.
NESTED_NAMES_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Left</SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Shared</SHORT-NAME>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>Out</SHORT-NAME>
            </P-PORT-PROTOTYPE>
          </PORTS>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
    <AR-PACKAGE>
      <SHORT-NAME>Right</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Inner</SHORT-NAME>
          <ELEMENTS>
            <APPLICATION-SW-COMPONENT-TYPE>
              <SHORT-NAME>Shared</SHORT-NAME>
            </APPLICATION-SW-COMPONENT-TYPE>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: Whitespace everywhere it can legally go, and `xml:space` in both of its values. `SD` is where
#: AUTOSAR R22-11 really declares the attribute; `SDG` is not, and carries it here on purpose --
#: `xml:space` is legal XML on any element, a candidate export is not guaranteed schema-valid (both
#: reference files are not), and a reader that honoured the attribute only where the schema declares
#: it would be a second, weaker validator.
WHITESPACE_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>  Sut
        Pkg  </SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Ctrl</SHORT-NAME>
          <CATEGORY>   APPLICATION
             TYPE  </CATEGORY>
          <ADMIN-DATA>
            <SDGS>
              <SDG>
                <SD xml:space="preserve">  keep   me  </SD>
                <SD>  collapse   me  </SD>
              </SDG>
              <SDG xml:space="preserve">
                <SD>  inherited   preserve  </SD>
                <SD xml:space="default">  overridden   back  </SD>
              </SDG>
            </SDGS>
          </ADMIN-DATA>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>Out</SHORT-NAME>
              <PROVIDED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">
                /Sut Pkg/Interfaces/Missing
              </PROVIDED-INTERFACE-TREF>
            </P-PORT-PROTOTYPE>
          </PORTS>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


# --------------------------------------------------------------------------
# Helpers.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def graph_validator():
    return _arxml_doubles.schema_validator(GRAPH_SCHEMA)


@pytest.fixture(scope="module")
def projection_validator():
    return _arxml_doubles.schema_validator(PROJECTION_SCHEMA)


def _classify_text(tmp_path: Path, text: str, name: str = "candidate.arxml"):
    """One document written from `text`, loaded, and classified: `(document, census)`.

    Named for what it does rather than `_read`, which in the two sibling suites means "read a
    committed fixture into a graph" and "run the `read` verb": one word for three operations is
    three chances to reach for the wrong one.
    """
    path = _arxml_doubles.document(tmp_path, name, text)
    document = entities.load_candidate_document(path)
    return document, entities.classify_document(document)


def _keys(tmp_path: Path, text: str):
    """`short name -> canonical key` for every entity of `text`, plus the census it came from."""
    _, census = _classify_text(tmp_path, text)
    keys = canonical.canonical_keys(census)
    return census, keys


def _candidate(key, collection, record, path, line):
    return canonical.EntityCandidate(
        key=key,
        collection=collection,
        record=record,
        path=path,
        location=Location(line=line, column=6),
    )


def _port_record(short_name, direction):
    return {
        "short_name": short_name,
        "direction": direction,
        "interface_key": "/Sut/Interfaces/EpbSwitchPos",
        "owner_key": "/Sut/Components/EpbController",
    }


def _graph(partitioned: canonical.PartitionedEntities):
    """`partitioned` closed into a whole graph, so the schema can be asked about it.

    `source` and `unmodelled_nodes` are stand-ins: this task computes neither, and both are dropped
    by the projection anyway. What the schema is being asked here is whether the *keyed* half --
    which this task does compute -- is the shape the graph declares.
    """
    return {
        "schema_version": "1",
        "source": {"file_name": "candidate.arxml", "content_hash": "0" * 64, "byte_size": 1},
        "entities": partitioned.entities,
        "unknown_entities": partitioned.unknown_entities,
        "duplicate_entities": partitioned.duplicate_entities,
        "unmodelled_nodes": {"count": 0, "tags": {}},
        "defects": [],
    }


def _provenance_names_in(value):
    """Every provenance field name reachable anywhere inside `value`, at any depth."""
    found = set()
    if isinstance(value, dict):
        for name, child in value.items():
            if name in PROVENANCE_NAMES:
                found.add(name)
            found |= _provenance_names_in(child)
    elif isinstance(value, list):
        for child in value:
            found |= _provenance_names_in(child)
    return found


# --------------------------------------------------------------------------
# The key: the SHORT-NAME chain, and only that.
# --------------------------------------------------------------------------


def test_a_key_is_the_short_name_chain_with_no_positional_index(tmp_path):
    census, keys = _keys(tmp_path, NESTED_NAMES_DOCUMENT)
    by_path = {item.path: keys[item.path] for item in census.entities}

    assert sorted(by_path.values()) == [
        "/Left",
        "/Left/Shared",
        "/Left/Shared/Out",
        "/Right",
        "/Right/Inner",
        "/Right/Inner/Shared",
    ]
    assert all("[" not in key and "]" not in key for key in by_path.values())


def test_the_wrapper_elements_between_two_entities_contribute_no_key_segment(tmp_path):
    """`AR-PACKAGES`, `ELEMENTS` and `PORTS` are structure, not identity. A key spelling them would
    name a path no AUTOSAR reference could ever match."""
    census, keys = _keys(tmp_path, NESTED_NAMES_DOCUMENT)
    port = next(item for item in census.entities if item.short_name == "Out")

    assert keys[port.path] == "/Left/Shared/Out"
    assert "PORTS" not in keys[port.path]
    assert "ELEMENTS" not in keys[port.path]


def test_two_entities_named_alike_under_different_parents_get_different_keys(tmp_path):
    census, keys = _keys(tmp_path, NESTED_NAMES_DOCUMENT)
    shared = [keys[item.path] for item in census.entities if item.short_name == "Shared"]

    assert shared == ["/Left/Shared", "/Right/Inner/Shared"]
    assert len(set(shared)) == 2


def test_a_key_is_built_from_the_normalized_short_name(tmp_path):
    """The whitespace rule and the identity rule are the same rule: a short name written across two
    indented lines names the same entity as one written on one."""
    census, keys = _keys(tmp_path, WHITESPACE_DOCUMENT)
    package = next(item for item in census.entities if item.path.count("/") == 3)

    assert keys[package.path] == "/Sut Pkg"
    assert keys[next(item for item in census.entities if item.short_name == "Out").path] == (
        "/Sut Pkg/Ctrl/Out"
    )


# --------------------------------------------------------------------------
# The path: an index at every level.
# --------------------------------------------------------------------------


def test_a_path_carries_a_positional_index_at_every_level(tmp_path):
    _, census = _classify_text(tmp_path, NESTED_NAMES_DOCUMENT)

    for item in census.elements:
        address = {"path": item.path, "location": canonical.location_block(item.location)}
        assert address["path"].startswith("/")
        assert all(
            segment.endswith("]") and "[" in segment
            for segment in address["path"].lstrip("/").split("/")
        )
        assert address["location"] == {
            "line": item.location.line,
            "column": item.location.column,
        }


def test_two_identical_siblings_get_different_paths(tmp_path):
    """The property a finding rests on: two entities colliding on one key are still two addresses."""
    _, census = _classify_text(tmp_path, NESTED_NAMES_DOCUMENT)
    packages = [
        item.path
        for item in census.elements
        if item.path.count("/") == 3 and "AR-PACKAGE[" in item.path
    ]

    assert packages == [
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]",
    ]
    assert len({item.path for item in census.elements}) == census.element_count


# --------------------------------------------------------------------------
# Collision: nothing is promoted, and nothing is lost.
# --------------------------------------------------------------------------


def test_a_unique_key_lands_in_its_own_collection(graph_validator):
    """The non-vacuity of every collision assertion below: without this, a partition that dropped
    every candidate on the floor would satisfy them all."""
    partitioned = canonical.partition_by_key(
        [
            _candidate(
                "/Sut/Components/EpbController/SwitchPos",
                "ports",
                _port_record("SwitchPos", "P"),
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/P-PORT-PROTOTYPE[1]",
                18,
            ),
            _candidate(
                "/Sut/Unknown",
                entities.UNKNOWN_COLLECTION,
                {"short_name": "Unknown", "tag": f"{AUTOSAR_NS}|DIAGNOSTIC-SERVICE-TABLE"},
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/DIAGNOSTIC-SERVICE-TABLE[1]",
                26,
            ),
        ]
    )

    assert _arxml_doubles.all_errors(graph_validator, _graph(partitioned)) == []
    assert partitioned.duplicate_entities == []
    assert list(partitioned.entities["ports"]) == ["/Sut/Components/EpbController/SwitchPos"]
    assert list(partitioned.unknown_entities) == ["/Sut/Unknown"]
    assert partitioned.entities["ports"]["/Sut/Components/EpbController/SwitchPos"]["path"]
    assert entities.accounted_entity_count(_graph(partitioned)) == 2


def test_a_colliding_key_puts_none_of_its_occurrences_in_entities(graph_validator):
    """Two occurrences that **differ** -- one P-port, one R-port -- so a partition that kept only one
    of them fails here. A fixture whose occurrences were identical would pass either way."""
    key = "/Sut/Components/EpbController/SwitchPos"
    partitioned = canonical.partition_by_key(
        [
            _candidate(
                key,
                "ports",
                _port_record("SwitchPos", "P"),
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/P-PORT-PROTOTYPE[1]",
                18,
            ),
            _candidate(
                key,
                "ports",
                _port_record("SwitchPos", "R"),
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/R-PORT-PROTOTYPE[1]",
                22,
            ),
        ]
    )
    graph = _graph(partitioned)

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert graph["entities"] == {name: {} for name in entities.MODELLED_COLLECTIONS}
    assert graph["unknown_entities"] == {}
    assert entities.check_disjointness(graph) == ()

    (group,) = graph["duplicate_entities"]
    assert group["key"] == key
    assert [occurrence["record"]["direction"] for occurrence in group["occurrences"]] == ["P", "R"]
    assert [occurrence["record"] for occurrence in group["occurrences"]] == [
        _port_record("SwitchPos", "P"),
        _port_record("SwitchPos", "R"),
    ]
    assert [occurrence["path"] for occurrence in group["occurrences"]] == [
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/P-PORT-PROTOTYPE[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/R-PORT-PROTOTYPE[1]",
    ]
    assert entities.duplicate_occurrence_count(graph) == 2
    assert entities.accounted_entity_count(_graph(partitioned)) == 2


def test_a_key_colliding_across_two_collections_keeps_each_shape(graph_validator):
    """A group-level `collection` tag could not describe this set without discarding whichever
    occurrence disagreed with it, and the schema's `oneOf` is discriminated on the tag -- so a record
    travelling under the wrong one fails validation rather than travelling quietly."""
    key = "/Sut/Shared/EpbSwitchPos"
    component = {"short_name": "EpbSwitchPos", "kind": "APPLICATION-SW-COMPONENT-TYPE", "ports": []}
    interface = {
        "short_name": "EpbSwitchPos",
        "kind": "SENDER-RECEIVER-INTERFACE",
        "is_service": None,
        "data_elements": [],
    }
    partitioned = canonical.partition_by_key(
        [
            _candidate(
                key,
                "components",
                component,
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/ELEMENTS[1]"
                "/APPLICATION-SW-COMPONENT-TYPE[1]",
                11,
            ),
            _candidate(
                key,
                "interfaces",
                interface,
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/ELEMENTS[1]/SENDER-RECEIVER-INTERFACE[1]",
                19,
            ),
        ]
    )
    graph = _graph(partitioned)
    (group,) = graph["duplicate_entities"]

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert graph["entities"]["components"] == {}
    assert graph["entities"]["interfaces"] == {}
    assert [occurrence["collection"] for occurrence in group["occurrences"]] == [
        "components",
        "interfaces",
    ]
    assert [occurrence["record"] for occurrence in group["occurrences"]] == [component, interface]


def test_a_modelled_occurrence_colliding_with_an_unknown_one_promotes_neither(graph_validator):
    """`unknown` is a member of the occurrence union for exactly this case. The unrecognized
    occurrence keeps its own record -- the name it was written under and its tag, and no modelled
    field beside them: dressing it up as a port to fit the other occurrence's shape would be this
    reader inventing a model it has just said it lacks."""
    key = "/Sut/Components/EpbController/Diagnostics"
    unknown_record = {"short_name": "Diagnostics", "tag": f"{AUTOSAR_NS}|DIAGNOSTIC-SERVICE-TABLE"}
    port_record = {
        "short_name": "Diagnostics",
        "direction": "P",
        "interface_key": None,
        "owner_key": "/Sut/Components/EpbController",
    }
    partitioned = canonical.partition_by_key(
        [
            _candidate(
                key,
                entities.UNKNOWN_COLLECTION,
                unknown_record,
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/DIAGNOSTIC-SERVICE-TABLE[1]",
                26,
            ),
            _candidate(
                key,
                "ports",
                port_record,
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/PORTS[1]/P-PORT-PROTOTYPE[1]",
                20,
            ),
        ]
    )
    graph = _graph(partitioned)
    (group,) = graph["duplicate_entities"]

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert graph["unknown_entities"] == {}
    assert graph["entities"]["ports"] == {}
    assert {occurrence["collection"] for occurrence in group["occurrences"]} == {
        "ports",
        entities.UNKNOWN_COLLECTION,
    }
    assert [occurrence["record"] for occurrence in group["occurrences"]] == [
        port_record,
        unknown_record,
    ]
    assert entities.check_disjointness(graph) == ()


def test_a_candidate_naming_no_known_collection_is_refused():
    """A ninth collection cannot exist here and be absent from the schema's occurrence union: the
    partition refuses it rather than emitting a graph nothing would validate."""
    with pytest.raises(ValueError):
        canonical.partition_by_key(
            [_candidate("/Sut/X", "gadgets", {"short_name": "X"}, "/AUTOSAR[1]", 2)]
        )


def test_occurrences_are_ordered_by_collection_and_record_not_by_document_position():
    """Position is provenance. Ordering by it would make the projection of a reordered document
    differ from the projection of the document it reorders."""
    key = "/Sut/Components/EpbController/SwitchPos"
    late = _candidate(key, "ports", _port_record("SwitchPos", "R"), "/AUTOSAR[1]/R[1]", 99)
    early = _candidate(key, "ports", _port_record("SwitchPos", "P"), "/AUTOSAR[1]/P[1]", 2)

    forwards = canonical.partition_by_key([early, late]).duplicate_entities
    backwards = canonical.partition_by_key([late, early]).duplicate_entities

    assert forwards == backwards
    assert [occurrence["record"]["direction"] for occurrence in forwards[0]["occurrences"]] == [
        "P",
        "R",
    ]


# --------------------------------------------------------------------------
# Whitespace, and the subtree a document asks to be left alone.
# --------------------------------------------------------------------------


def _child_text(reader, element, name):
    """The text of `element`'s first AUTOSAR-namespace child called `name`, for the tests below.

    Spelled here rather than on :class:`canonical.TextReader` because the reader itself no longer
    has a first-child helper: a record field holds one value, so `candidate._Reading.value` reads
    *every* matching child and reports the ones it did not carry, and a production helper that
    answered with the earlier one would be a second rule free to disagree with it.
    """
    for child in element:
        if loading.local_name(child.tag) == name and entities.in_autosar_namespace(child.tag):
            return reader.text(child)
    return None


def test_whitespace_in_a_text_value_is_stripped_and_collapsed(tmp_path):
    document, census = _classify_text(tmp_path, WHITESPACE_DOCUMENT)
    reader = canonical.TextReader(document.root)
    component = next(item for item in census.entities if item.short_name == "Ctrl")

    assert _child_text(reader, component.element, "CATEGORY") == "APPLICATION TYPE"
    assert _child_text(reader, component.element, "SHORT-NAME") == "Ctrl"
    assert _child_text(reader, component.element, "NOTHING-LIKE-THIS") is None
    assert canonical.normalize_text("  a \n\t b  ") == "a b"


def test_xml_space_preserve_suppresses_normalization_for_that_subtree(tmp_path):
    document, _ = _classify_text(tmp_path, WHITESPACE_DOCUMENT)
    reader = canonical.TextReader(document.root)
    values = [
        reader.text(element)
        for element in document.root.iter()
        if element.tag == f"{{{AUTOSAR_NS}}}SD"
    ]

    assert values == [
        "  keep   me  ",
        "collapse me",
        "  inherited   preserve  ",
        "overridden back",
    ]


def test_a_reference_becomes_the_key_it_names_whether_or_not_it_resolves(tmp_path):
    """A dangling reference is data: the port below names an interface this document never defines,
    and the key survives so M3B-2 can report exactly that."""
    document, census = _classify_text(tmp_path, WHITESPACE_DOCUMENT)
    reader = canonical.TextReader(document.root)
    port = next(item for item in census.entities if item.short_name == "Out")

    assert canonical.reference_key(
        _child_text(reader, port.element, "PROVIDED-INTERFACE-TREF")
    ) == ("/Sut Pkg/Interfaces/Missing")
    assert "/Sut Pkg/Interfaces/Missing" not in canonical.canonical_keys(census).values()
    assert canonical.reference_key(None) is None
    assert canonical.reference_key("   ") is None
    assert canonical.reference_key(" Sut/Interfaces/X ") == "/Sut/Interfaces/X"


# --------------------------------------------------------------------------
# The semantic projection.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_the_projection_of_every_committed_graph_drops_every_provenance_field(
    path, projection_validator
):
    graph = _arxml_doubles.load_json(path)
    projection = canonical.semantic_projection(graph)

    assert _arxml_doubles.all_errors(projection_validator, projection) == []
    assert _provenance_names_in(projection) == set()
    assert set(projection) == {
        "schema_version",
        "entities",
        "unknown_entities",
        "duplicate_entities",
        "defects",
    }


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_the_projection_keeps_every_key_and_every_occurrence(path):
    """Dropping provenance is not dropping model. A projection that threw away too much would
    satisfy the invariance task 5 asserts by describing nothing."""
    graph = _arxml_doubles.load_json(path)
    projection = canonical.semantic_projection(graph)

    for collection in entities.MODELLED_COLLECTIONS:
        assert set(projection["entities"][collection]) == set(graph["entities"][collection])
    assert set(projection["unknown_entities"]) == set(graph["unknown_entities"])
    assert [group["key"] for group in projection["duplicate_entities"]] == sorted(
        group["key"] for group in graph["duplicate_entities"]
    )
    assert [len(group["occurrences"]) for group in projection["duplicate_entities"]] == [
        len(group["occurrences"])
        for group in sorted(graph["duplicate_entities"], key=lambda group: group["key"])
    ]


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_the_projection_is_idempotent(path):
    """A projection is a graph missing exactly what this function removes, so projecting it again
    changes nothing -- which is what lets M3B-2 hold "the projection" as one value rather than as
    "the projection of whatever this came from"."""
    graph = _arxml_doubles.load_json(path)
    once = canonical.semantic_projection(graph)
    twice = canonical.semantic_projection(once)

    assert twice == once
    assert canonical.projection_bytes(twice) == canonical.projection_bytes(once)


def test_the_projection_of_a_partitioned_graph_validates_against_its_own_schema(
    projection_validator,
):
    """The path `candidate.graph_from_document` takes: partition, close into a graph, project."""
    key = "/Sut/Shared/EpbSwitchPos"
    partitioned = canonical.partition_by_key(
        [
            _candidate(
                key,
                "components",
                {"short_name": "EpbSwitchPos", "kind": "COMPOSITION", "ports": []},
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/ELEMENTS[1]"
                "/COMPOSITION-SW-COMPONENT-TYPE[1]",
                11,
            ),
            _candidate(
                key,
                "interfaces",
                {
                    "short_name": "EpbSwitchPos",
                    "kind": "SENDER-RECEIVER-INTERFACE",
                    "is_service": False,
                    "data_elements": [{"short_name": "Value", "type_key": "/Sut/Types/UInt8"}],
                },
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/ELEMENTS[1]/SENDER-RECEIVER-INTERFACE[1]",
                19,
            ),
            _candidate(
                "/Sut/Types/UInt8",
                "data_types",
                {
                    "short_name": "UInt8",
                    "category": "VALUE",
                    "compu_method_key": None,
                    "unit_key": None,
                },
                "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]/ELEMENTS[1]"
                "/APPLICATION-PRIMITIVE-DATA-TYPE[1]",
                31,
            ),
        ]
    )
    projection = canonical.semantic_projection(_graph(partitioned))

    assert _arxml_doubles.all_errors(projection_validator, projection) == []
    assert _provenance_names_in(projection) == set()
    assert list(projection["entities"]["data_types"]) == ["/Sut/Types/UInt8"]
    assert [group["key"] for group in projection["duplicate_entities"]] == [key]


def test_the_projection_is_serialized_in_a_canonical_order():
    """Serialization order is a property of this writer, not of the document: two graphs holding the
    same entities in a different order project to the same bytes."""

    def runnable(name):
        return {"short_name": name, "symbol": None, "owner_key": None}

    first = _candidate("/Sut/A", "runnables", runnable("A"), "/AUTOSAR[1]/A[1]", 3)
    second = _candidate("/Sut/B", "runnables", runnable("B"), "/AUTOSAR[1]/B[1]", 9)

    forwards = canonical.semantic_projection(_graph(canonical.partition_by_key([first, second])))
    backwards = canonical.semantic_projection(_graph(canonical.partition_by_key([second, first])))

    assert canonical.projection_bytes(forwards) == canonical.projection_bytes(backwards)
    assert list(forwards["entities"]["runnables"]) == ["/Sut/A", "/Sut/B"]


# --------------------------------------------------------------------------
# Equivalence: one model, five documents (task 5).
# --------------------------------------------------------------------------


def _without_comments(text: str) -> str:
    """`text` with every XML comment removed.

    Each fixture carries a header naming what it varies, and those headers differ in length -- so a
    comparison of the documents themselves has to drop them first. Nothing is lost by doing so: the
    loader builds no node for a comment, and no comment reaches a graph.
    """
    return re.sub(r"<!--.*?-->\n?", "", text, flags=re.DOTALL)


def _lines(text: str):
    return _without_comments(text).split("\n")


def _under_prefix(text: str, prefix: str = "ar") -> str:
    """`text` with the default AUTOSAR namespace re-declared under `prefix` and every element tag
    wearing it. The mechanical statement of "differs only in the prefix"."""
    text = text.replace(
        f'<AUTOSAR xmlns="{AUTOSAR_NS}">', f'<{prefix}:AUTOSAR xmlns:{prefix}="{AUTOSAR_NS}">'
    )
    return re.sub(r"(</?)([A-Z][A-Z0-9-]*)", rf"\1{prefix}:\2", text)


def _whitespace_collapsed(text: str) -> str:
    """`text` with every run of whitespace collapsed and none left touching a tag.

    Two documents equal under this are two documents differing only in whitespace that no XML
    consumer may attribute meaning to: indentation between elements, a line break inside a start
    tag, and padding around a value whose type collapses it.
    """
    text = re.sub(r"\s+", " ", _without_comments(text))
    text = re.sub(r">\s+", ">", text)
    return re.sub(r"\s+<", "<", text).strip()


def _addresses(graph):
    """`key -> (path, location)` for every entity of `graph`: the provenance the projection drops.

    Keyed by entity key rather than by position, so the map answers "did this entity move?" rather
    than "is this document laid out differently?" -- the first is what the graph promises to record
    and the projection promises to forget.
    """
    found = {}
    for collection in entities.MODELLED_COLLECTIONS:
        for key, record in graph["entities"][collection].items():
            found[key] = (record["path"], record["location"])
    for key, record in graph["unknown_entities"].items():
        found[key] = (record["path"], record["location"])
    return found


def _one_leaf_changed(value):
    """Every copy of `value` differing from it at exactly one leaf, or in exactly one key name.

    The non-vacuity of "equality is decided on bytes": a comparator is free to overlook a field and
    a serialization is not, so the claim is checked by changing each field in turn and asserting the
    bytes notice. Key names are varied beside values because an entity's *key* is the identity a
    comparison turns on, and a projection that serialized only its values would be invariant under
    a rename.
    """
    if isinstance(value, dict):
        for name, child in value.items():
            for changed in _one_leaf_changed(child):
                copy = dict(value)
                copy[name] = changed
                yield copy
            renamed = {f"{other}x" if other == name else other: value[other] for other in value}
            if len(renamed) == len(value):
                yield renamed
    elif isinstance(value, list):
        for index, child in enumerate(value):
            for changed in _one_leaf_changed(child):
                copy = list(value)
                copy[index] = changed
                yield copy
    elif isinstance(value, bool):
        yield not value
    elif isinstance(value, (int, float)):
        yield value + 1
    elif value is None:
        yield "something"
    else:
        yield f"{value}x"


def _document(name: str) -> str:
    return (EQUIVALENT_DIR / name).read_text(encoding="utf-8")


def test_the_equivalence_directory_holds_every_declared_document_and_nothing_else():
    """The directory *is* the inventory, and every document in it is classified: equivalent to the
    baseline, or deliberately not. A fixture that arrived unclassified would be swept by neither
    assertion below and would prove nothing while looking like coverage."""
    declared = {
        name.rsplit("/", 1)[1]
        for name in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if name.startswith("fixtures/arxml/equivalent/")
    }

    assert {path.name for path in EQUIVALENT_DIR.glob("*.arxml")} == declared
    assert declared == {BASELINE, *EQUIVALENT_VARIANTS, *DIVERGENT_VARIANTS}
    assert not set(EQUIVALENT_VARIANTS) & set(DIVERGENT_VARIANTS)


@pytest.mark.parametrize(
    "name", (BASELINE, *EQUIVALENT_VARIANTS, *DIVERGENT_VARIANTS), ids=lambda name: name
)
def test_every_equivalence_document_is_accounted_for_and_projects_cleanly(
    name, graph_validator, projection_validator
):
    """The counting identities, disjointness and the projection schema, over *these* five documents.

    Task 4's sweep is written against `fixtures/arxml/candidate/` and the two reference files, so
    the equivalence set -- five more committed documents this reader reads -- was covered only for
    what task 5 asked of it: that three of them project alike and one does not. That leaves this
    plan's own exit condition ("every `SHORT-NAME`-bearing element is accounted for") unasserted on
    a fifth of the ARXML in this tree, and leaves their *projections* validated against nothing.
    Both are properties of every document the reader reads, not of the directory a fixture lives in.
    """
    document = entities.load_candidate_document(EQUIVALENT_DIR / name)
    graph = candidate.graph_from_document(document)
    census = entities.classify_document(document)
    projection = canonical.semantic_projection(graph)

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_completeness(graph, census) == ()
    assert entities.check_tag_histogram(graph) == ()
    assert entities.check_disjointness(graph) == ()
    assert entities.accounted_entity_count(graph) == census.entity_count
    assert _arxml_doubles.all_errors(projection_validator, projection) == []
    assert _provenance_names_in(projection) == set()


def test_each_document_differs_from_the_baseline_in_exactly_its_own_dimension():
    """Asserted mechanically rather than trusted, because the invariance below is only as strong as
    the pairs it runs on: a "reordered" document that had also lost an element would make
    "reordering does not change the projection" a claim about a different pair of documents."""
    baseline = _document(BASELINE)

    for name in (*EQUIVALENT_VARIANTS, *DIVERGENT_VARIANTS):
        assert _document(name) != baseline, name

    # Prefix: these bytes *are* the baseline's, with the prefix applied to every tag.
    assert _without_comments(_document("prefixed.arxml")) == _under_prefix(
        _without_comments(baseline)
    )

    # Order: the same lines, in a different order. Whole subtrees moved between siblings at one
    # depth, so no line's indentation and no line's content changed.
    reordered = _lines(_document("reordered.arxml"))
    assert sorted(reordered) == sorted(_lines(baseline))
    assert reordered != _lines(baseline)

    # Whitespace: identical once whitespace is collapsed, and not before.
    assert _whitespace_collapsed(_document("respaced.arxml")) == _whitespace_collapsed(baseline)
    assert _without_comments(_document("respaced.arxml")) != _without_comments(baseline)

    # The control: exactly one line differs, and it is the port's own name.
    renamed = _lines(_document("renamed-port.arxml"))
    differing = [pair for pair in zip(_lines(baseline), renamed) if pair[0] != pair[1]]
    assert len(renamed) == len(_lines(baseline))
    assert [(was.strip(), now.strip()) for was, now in differing] == [
        ("<SHORT-NAME>ClampOut</SHORT-NAME>", "<SHORT-NAME>BrakeOut</SHORT-NAME>")
    ]


@pytest.mark.parametrize("name", EQUIVALENT_VARIANTS)
def test_a_document_differing_only_in_layout_projects_to_identical_bytes(name, graph_validator):
    """The exit condition of this plan, and the reason the projection exists at all.

    The second half of the assertion is as load-bearing as the first: the *graphs* differ, and must.
    `content_hash` describes bytes, `location` describes where in those bytes an entity was written,
    and a reader whose full graph were invariant here would be one that had stopped recording
    provenance. So invariance is asserted over the projection and non-invariance over the graph, in
    one test, rather than the first being asserted and the second assumed.
    """
    baseline_graph = candidate.read_candidate(EQUIVALENT_DIR / BASELINE)
    variant_graph = candidate.read_candidate(EQUIVALENT_DIR / name)

    assert _arxml_doubles.all_errors(graph_validator, baseline_graph) == []
    assert _arxml_doubles.all_errors(graph_validator, variant_graph) == []
    assert canonical.projection_bytes(
        canonical.semantic_projection(variant_graph)
    ) == canonical.projection_bytes(canonical.semantic_projection(baseline_graph))

    assert variant_graph != baseline_graph
    assert variant_graph["source"]["content_hash"] != baseline_graph["source"]["content_hash"]
    assert _addresses(variant_graph) != _addresses(baseline_graph)
    assert set(_addresses(variant_graph)) == set(_addresses(baseline_graph))


@pytest.mark.parametrize("name", EQUIVALENT_VARIANTS)
def test_the_reader_reaches_the_same_projection_from_the_file_as_from_the_graph(name):
    """`read_projection` is what the CLI's `--projection` will call and what the assertion above
    calls through `semantic_projection`. Two routes to one answer, pinned together so a later
    shortcut in either cannot make the invariance hold on one route only."""
    assert canonical.projection_bytes(
        candidate.read_projection(EQUIVALENT_DIR / name)
    ) == canonical.projection_bytes(candidate.read_projection(EQUIVALENT_DIR / BASELINE))


@pytest.mark.parametrize("name", DIVERGENT_VARIANTS)
def test_a_document_differing_in_the_model_projects_differently(name, graph_validator):
    """Without this, every assertion above is satisfiable by a projection that describes nothing:
    one dropping short names, ports or keys would be invariant under order, prefix and whitespace
    alike, and would be worthless. One port is renamed here and nothing else, so the difference the
    projection must show is exactly the entity that changed."""
    baseline_graph = candidate.read_candidate(EQUIVALENT_DIR / BASELINE)
    variant_graph = candidate.read_candidate(EQUIVALENT_DIR / name)

    assert _arxml_doubles.all_errors(graph_validator, variant_graph) == []
    assert canonical.projection_bytes(
        canonical.semantic_projection(variant_graph)
    ) != canonical.projection_bytes(canonical.semantic_projection(baseline_graph))

    baseline_ports = set(canonical.semantic_projection(baseline_graph)["entities"]["ports"])
    variant_ports = set(canonical.semantic_projection(variant_graph)["entities"]["ports"])

    assert baseline_ports - variant_ports == {"/Sut/Controller/ClampOut"}
    assert variant_ports - baseline_ports == {"/Sut/Controller/BrakeOut"}
    assert (
        variant_graph["entities"]["components"]["/Sut/Controller"]["ports"]
        != (baseline_graph["entities"]["components"]["/Sut/Controller"]["ports"])
    )


def test_projection_equality_is_decided_on_bytes_that_hide_nothing():
    """Every assertion above compares `projection_bytes`, never two mappings through a comparator
    of this project's own. The difference matters: a comparator is written by someone who decided
    which fields to look at, and a field nobody thought of is a field it silently agrees about.

    So the medium is checked for blindness directly -- every leaf of a real projection, and every
    key name in it, changed in turn, with the bytes required to notice each one.
    """
    projection = candidate.read_projection(EQUIVALENT_DIR / BASELINE)
    serialized = canonical.projection_bytes(projection)
    mutations = list(_one_leaf_changed(projection))

    assert isinstance(serialized, bytes)
    assert json.loads(serialized.decode("utf-8")) == projection
    assert len(mutations) > 50, "too few mutations for this sweep to mean anything"
    assert [
        mutated for mutated in mutations if canonical.projection_bytes(mutated) == serialized
    ] == []


def test_the_canonicalizer_publishes_no_comparator_for_a_caller_to_reach_for():
    """The other half of the same rule, and the M3B-2 boundary besides: comparing two projections is
    the comparator's job, and a helper here would be both a second opinion about equality and the
    first line of a milestone this plan does not open."""
    public = [name for name in dir(canonical) if not name.startswith("_")]
    offered = [
        name
        for name in public
        if any(word in name.lower() for word in ("compare", "equal", "diff"))
    ]

    assert len(public) > 10, "an empty public surface would make this scan vacuous"
    assert offered == []


# --------------------------------------------------------------------------
# Declared in the same commit that adds it.
# --------------------------------------------------------------------------


def test_canonical_is_declared_in_the_arxml_delta_sets():
    module = "tools/assessment/arxml/canonical.py"

    assert module in _wheel_inventory.EXPECTED_ARXML_MODULES
    assert module in _wheel_inventory.REQUIRED_MODULES


def test_the_canonicalizer_names_no_reference_document():
    """Identity is computed from the document in hand and from nothing else. The same source scan
    `entities.py` carries, for the same reason: a reader that knew a reference path could read one
    without being pointed at it.

    One clause of that scan is deliberately absent here and its absence is not an oversight:
    `test_arxml_entities.py` also refuses the word `reference` outright, which this module cannot
    be held to, because `reference_key`, `reference_segments` and `reference_is_repaired` are the
    names of the very functions that read a `*-REF`. `epb` and `.arxml` are the file-shaped halves
    of the rule and they are what is asserted here."""
    source = (ASSESSMENT_DIR / "arxml" / "canonical.py").read_text(encoding="utf-8")
    literals = _arxml_doubles.executable_string_literals(source)

    assert literals, "no executable string literal at all would make this scan vacuous"
    assert "reference/" not in source
    assert not [text for text in literals if ".arxml" in text]
    assert not [text for text in literals if "epb" in text.lower()]


# --------------------------------------------------------------------------
# The escape: injective, reversible, and applied to exactly what a key cannot hold.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "segment,expected",
    [
        ("Plain", "Plain"),
        ("A/B", "A%2FB"),
        ("Bracket[1]", "Bracket%5B1%5D"),
        ("Pct%2F", "Pct%252F"),
        ("a/b[c]d%e", "a%2Fb%5Bc%5Dd%25e"),
        ("", "%00"),
        ("%00", "%2500"),
    ],
)
def test_a_key_segment_escapes_exactly_what_a_key_cannot_hold(segment, expected):
    """`/` because it is the separator, `[` and `]` because a structural address may never be
    written where an identity is required, the empty segment because `/A//B` and `/A/B` would
    otherwise be two spellings of one key -- and `%` **first**, because that is what makes the whole
    scheme injective."""
    assert canonical.key_segment(segment) == expected


def test_the_escape_is_injective_over_every_pair_of_awkward_names():
    """The property, not an example of it: no two distinct short names may produce one key. A scheme
    that escaped `%` last fails this on `("A/B", "A%2FB")` alone, and that pair is exactly the
    identity forgery the escape exists to prevent."""
    names = [
        "A/B",
        "A%2FB",
        "A%252FB",
        "AB",
        "A[B]",
        "A%5BB%5D",
        "%00",
        "",
        " ",
        "%",
        "%25",
        "/",
        "//",
    ]
    escaped = [canonical.key_segment(canonical.normalize_text(name)) for name in names]
    normalized = [canonical.normalize_text(name) for name in names]
    distinct = dict(zip(normalized, escaped))

    assert len(set(distinct.values())) == len(distinct)
    assert all(not set(escape) & set("/[]") for escape in escaped)
    assert all(escape for escape in escaped)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("candidate.arxml", "candidate.arxml"),
        ("with space.arxml", "with space.arxml"),
        ("back\\slash.arxml", "back%5Cslash.arxml"),
        ("line\nbreak.arxml", "line%0Abreak.arxml"),
        ("carriage\rreturn.arxml", "carriage%0Dreturn.arxml"),
        ("already%5C.arxml", "already%255C.arxml"),
        ("", "%00"),
    ],
)
def test_a_file_name_escapes_exactly_what_that_field_cannot_hold(name, expected):
    """`source.file_name` excludes `\\` and a line break, and POSIX permits both in a basename -- so
    a document read from such a file would otherwise make this reader print a graph its own
    committed schema rejects, at exit 0, into an evidence bundle. `%` first, for the reason
    `key_segment` escapes it first: the scheme stays injective, so a file really named `already%5C`
    stays distinguishable from the repair of one named with a backslash. The empty result is spelled
    too, because the field is `minLength: 1`.

    Not reported in `defects`, and that is the point of testing it here rather than there: a defect
    is a departure from the *document's* bytes, and a name chosen on the operator's filesystem is
    not one of them."""
    assert canonical.file_name(name) == expected


def test_every_escaped_file_name_satisfies_the_schema_the_reader_writes_it_against(graph_validator):
    """The property the escape exists for, asserted against the committed schema rather than against
    a pattern restated here: whatever the basename was, what the graph carries is a value that
    schema accepts. A test comparing against a second copy of the pattern would pass a reader and a
    schema that had drifted apart together."""
    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "minimal-graph.json")

    for name in ("plain.arxml", "back\\slash.arxml", "line\nbreak.arxml", "", "100%.arxml"):
        graph["source"]["file_name"] = canonical.file_name(name)

        assert _arxml_doubles.all_errors(graph_validator, graph) == [], name


@pytest.mark.parametrize(
    "written,expected",
    [
        ("/A/B", "/A/B"),
        ("A/B", "/A/B"),
        ("  /A/B  ", "/A/B"),
        ("/A//B", "/A/%00/B"),
        ("/A/", "/A/%00"),
        ("/", "/%00"),
        ("/Pkg[1]/X", "/Pkg%5B1%5D/X"),
        ("/A/B\nC", "/A/B C"),
    ],
)
def test_a_reference_is_escaped_per_segment_and_never_on_its_separators(written, expected):
    """A `/` inside a reference really does end a segment -- it is the document's own separator, not
    a character to escape -- so a reference naming an entity whose short name carried a `/` cannot
    resolve to that entity's repaired key. That is the document's own ambiguity, preserved rather
    than guessed at, and reported as a dangling reference like any other."""
    assert canonical.reference_key(written) == expected


def test_a_reference_that_names_nothing_is_none_rather_than_a_key():
    assert canonical.reference_key(None) is None
    assert canonical.reference_key("   ") is None


def test_no_reference_can_be_rewritten_without_the_repair_predicate_saying_so():
    """The predicate is a *comparison*, and this is the sweep that keeps it one.

    An enumerated predicate reports the repair shapes its author listed, and this one listed the
    per-segment escapes: a reference written relative was anchored at the root -- `If` inside `/Pkg`
    became `/If`, which can name a different real entity -- and said nothing, while the strictly more
    cosmetic `/Pkg/If/` was reported. Every text below is swept twice, against the emitted key and
    against the predicate, so re-introducing a shape list would fail here rather than in review.

    Whitespace is the one exemption and is spelled as one: the comparison is against
    `normalize_text`, because normalization is a universal rule of this reader rather than a repair
    of this reference."""
    written = [
        "/A/B",
        "A/B",
        "B",
        "/A/",
        "/",
        "//A",
        "/A//B",
        "/A/B[1]",
        "/A/B%C",
        "  /A/B  ",
        "/A/B\nC",
        "\t/A/B",
        "A",
        "A/",
        "   ",
        "",
    ]

    for text in written:
        key = canonical.reference_key(text)
        rewritten = key is not None and key != canonical.normalize_text(text)

        assert canonical.reference_is_repaired(text) == rewritten, text
        # And the half that keeps the entries true: a reference naming nothing is never reported,
        # because the record carries `null` and an entry against it would be a false statement.
        assert key is not None or canonical.reference_is_repaired(text) is False, text


@pytest.mark.parametrize(
    "raw,key,repaired",
    [
        ("Plain", "/Pkg/Plain", False),
        ("A/B", "/Pkg/A%2FB", True),
        ("  Padded  ", "/Pkg/Padded", True),
        ("Two\nLines", "/Pkg/Two Lines", True),
        ("Deep", "/Pkg/Sub/Deep", False),
    ],
)
def test_a_short_name_repair_is_read_off_the_emitted_key_rather_than_recomputed(raw, key, repaired):
    """The identity half of the same comparison, and the reason it reads the *key*.

    A test that recomputed `key_segment(normalize_text(raw))` and compared it with `raw` would
    compare a derived value against the value it came from: any corruption upstream of both -- a
    capture that stopped at `element.text`, a name taken from the wrong `SHORT-NAME` child -- leaves
    the two equal, and the departure becomes unreportable by construction. Reading the last segment
    of the key that was actually emitted has no such blind spot. The last case pins that it is the
    entity's *own* segment that is compared, never the whole chain."""
    assert canonical.short_name_is_repaired(raw, key) is repaired


def test_a_projection_of_a_graph_with_no_version_is_refused_rather_than_invented():
    """The one field `semantic_projection` reads without a default. A projection labelled with a
    version its graph never claimed would be a lie about which schema describes it, where an absent
    collection is merely a graph with nothing in it -- and a bare `KeyError` would reach an operator
    as a traceback rather than as a sentence."""
    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "minimal-graph.json")
    del graph["schema_version"]

    with pytest.raises(ValueError) as refusal:
        canonical.semantic_projection(graph)

    assert "schema_version" in str(refusal.value)
