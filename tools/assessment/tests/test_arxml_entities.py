"""Entity classification and the completeness invariant.

Four families of assertion, and the split is the point:

* **Classification**, driven by documents shaped to break the two rules a reader is tempted to
  write instead. A local-name rule gives a `<vendor:SHORT-NAME>` the power to name an AUTOSAR-looking
  parent and models a vendor `PORT-PROTOTYPE` as a port; a descendant search makes every wrapper an
  ancestor of a named element and therefore an entity. Both are here, and both are documents rather
  than unit calls, because the rule has to survive a real parse and a real namespace resolution.
* **The refusal**, because "a graph with zero entities" is what a foreign-namespace root produces if
  nobody refuses it, and that is indistinguishable from a document that genuinely models nothing.
* **The counting identities on the reference**, asserted against *both* files with their measured
  numbers -- 539/82/457 and 119/19/100. Asserting the extracted file's numbers against the authored
  one fails, which is exactly why both are pinned: one file could be satisfied by an invariant
  written at the wrong level, two files at different scales cannot be.
* **Non-vacuity**, for every predicate. A subset-plus-identity guard whose violation is unreachable
  in the fixtures it runs on is indistinguishable from a guard that does nothing, so each predicate
  is also driven with a synthetic graph that breaks it -- which is only possible because they are
  predicates returning violations rather than bare assertions.

The synthetic graphs below are **schema-valid**: each is validated against the committed graph
schema in the same test that counts it. Their keys are positional stand-ins (`/e1`, `/e2`, ...)
because canonical keys are task 3's, and what is under test here is the arithmetic -- but the shape
the arithmetic runs over is the real one, not a convenient approximation of it.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tools.assessment.arxml import entities, loading
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._arxml_doubles import (
    ASSESSMENT_DIR,
    REPO_ROOT,
    candidate_fixtures,
)
from tools.harness.tests._built_files import document_parameters

GRAPH_SCHEMA = ASSESSMENT_DIR / "schemas" / "normalized-architecture-graph.schema.json"
GRAPH_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "normalized-graph"

AUTOSAR_NS = "http://autosar.org/schema/r4.0"
VENDOR_NS = "http://example.invalid/vendor/1.0"

#: The measured shape of both reference documents, re-measured after the 2026-08 ARXML remediation
#: (before it: (539, 82, 457) and (119, 19, 100)) and again after the 2026-09-06 calibration
#: (between the two the derived file was (878, 117, 761)). The calibration added the `Units` package
#: to the derived file -- one `AR-PACKAGE` with its `SHORT-NAME` and `ELEMENTS`, and four `UNIT`s of
#: three children each: 19 elements, of which the package and the units are the 5 entities and the
#: other 14 are structural -- and changed the authored file's shape not at all, because its eight
#: rewritten references are text, not elements. Both are schema-valid against AUTOSAR R22-11
#: (`reference/epb/arch/arxml-schema-validation.record.yaml`), but they are used here as *shape*
#: fixtures and nothing else -- a reader that assumes nothing is exercised on a real document at its
#: real scale. A further change to either file will change these numbers, which is the point of
#: pinning them.
REFERENCE_SHAPES = {
    "reference/epb/arch/Epb_ConfigI.arxml": (897, 122, 775),
    "reference/epb/arch/Epb_ConfigI_authored.arxml": (122, 19, 103),
}


# --------------------------------------------------------------------------
# Documents, authored here rather than committed: each one exists to break a
# specific wrong rule, and the rule it breaks is its name.
# --------------------------------------------------------------------------

DEFAULT_PREFIX_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Sut</SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>EpbController</SHORT-NAME>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>PedalOut</SHORT-NAME>
            </P-PORT-PROTOTYPE>
          </PORTS>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: The same model, declared through a prefix. Byte-for-byte different, element-for-element identical
#: once the parser has resolved the names, which is what "prefix-insensitive" has to mean.
PREFIXED_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<ar:AUTOSAR xmlns:ar="{AUTOSAR_NS}">
  <ar:AR-PACKAGES>
    <ar:AR-PACKAGE>
      <ar:SHORT-NAME>Sut</ar:SHORT-NAME>
      <ar:ELEMENTS>
        <ar:APPLICATION-SW-COMPONENT-TYPE>
          <ar:SHORT-NAME>EpbController</ar:SHORT-NAME>
          <ar:PORTS>
            <ar:P-PORT-PROTOTYPE>
              <ar:SHORT-NAME>PedalOut</ar:SHORT-NAME>
            </ar:P-PORT-PROTOTYPE>
          </ar:PORTS>
        </ar:APPLICATION-SW-COMPONENT-TYPE>
      </ar:ELEMENTS>
    </ar:AR-PACKAGE>
  </ar:AR-PACKAGES>
</ar:AUTOSAR>
"""

#: A vendor extension block: an element in a foreign namespace carrying a `SHORT-NAME` of its own
#: namespace, and a second foreign element named exactly like an AUTOSAR one. A local-name rule
#: models both; the rule under test models neither, and loses neither.
FOREIGN_NAMESPACE_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}" xmlns:v="{VENDOR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Sut</SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>EpbController</SHORT-NAME>
          <PORTS>
            <P-PORT-PROTOTYPE>
              <SHORT-NAME>PedalOut</SHORT-NAME>
            </P-PORT-PROTOTYPE>
            <v:PORT-PROTOTYPE>
              <SHORT-NAME>VendorPort</SHORT-NAME>
            </v:PORT-PROTOTYPE>
          </PORTS>
          <v:VENDOR-EXTENSION>
            <v:SHORT-NAME>VendorBlock</v:SHORT-NAME>
          </v:VENDOR-EXTENSION>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: An empty and a whitespace-only `SHORT-NAME`, which are not names carried.
BLANK_SHORT_NAME_DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME></SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>   </SHORT-NAME>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""


@pytest.fixture(scope="module")
def graph_validator():
    return _arxml_doubles.schema_validator(GRAPH_SCHEMA)


def _classify(tmp_path: Path, text: str, name: str = "candidate.arxml") -> entities.DocumentCensus:
    path = _arxml_doubles.document(tmp_path, name, text)
    return entities.classify_document(entities.load_candidate_document(path))


def _named(census: entities.DocumentCensus, local: str):
    """Every classified element whose local name is `local`, whatever namespace it is in."""
    return [item for item in census.elements if item.tag.split("|", 1)[1] == local]


def _accounting_graph(census: entities.DocumentCensus, duplicated: int = 0):
    """A schema-valid graph that accounts for `census` in full, with the last `duplicated` entities
    folded into a single colliding key.

    Every entity lands in `unknown_entities`, because deciding which collection an entity belongs to
    is task 4's and computing its key is task 3's. Keys are positional stand-ins, and the test that
    uses this says so: what is under test here is the arithmetic of the identity, over the real shape
    rather than over a convenient approximation of it.
    """
    unknown = {}
    for index, item in enumerate(census.entities[: census.entity_count - duplicated], start=1):
        unknown[f"/e{index}"] = {
            "short_name": item.short_name or f"e{index}",
            "tag": item.tag,
            "path": item.path,
            "location": {"line": item.location.line, "column": item.location.column},
        }
    duplicates = []
    if duplicated:
        occurrences = [
            {
                "collection": entities.UNKNOWN_COLLECTION,
                "record": {"short_name": item.short_name or "collides", "tag": item.tag},
                "path": item.path,
                "location": {"line": item.location.line, "column": item.location.column},
            }
            for item in census.entities[census.entity_count - duplicated :]
        ]
        duplicates.append({"key": "/collides", "occurrences": occurrences})
    return {
        "schema_version": "1",
        "source": {"file_name": "candidate.arxml", "content_hash": "0" * 64, "byte_size": 1},
        "entities": {collection: {} for collection in entities.MODELLED_COLLECTIONS},
        "unknown_entities": unknown,
        "duplicate_entities": duplicates,
        "unmodelled_nodes": census.unmodelled_nodes(),
        "defects": [],
    }


def _documents_under_test():
    """Every ARXML this suite counts: the two reference files, plus every candidate fixture.

    The candidate half comes from `_arxml_doubles.candidate_fixtures`, which reads the *directory*
    rather than a list, so a fixture added later joins these assertions by existing rather than by
    being remembered. The reference files are named separately here because this suite pins their
    measured shape, which the shared sweep does not.
    """
    return [REPO_ROOT / name for name in REFERENCE_SHAPES] + candidate_fixtures()


# --------------------------------------------------------------------------
# An entity is an AUTOSAR-namespace element carrying its own SHORT-NAME.
# --------------------------------------------------------------------------


def test_an_element_carrying_its_own_short_name_is_an_entity(tmp_path):
    census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT)

    assert [item.short_name for item in census.entities] == ["Sut", "EpbController", "PedalOut"]
    assert [item.tag.split("|", 1)[1] for item in census.entities] == [
        "AR-PACKAGE",
        "APPLICATION-SW-COMPONENT-TYPE",
        "P-PORT-PROTOTYPE",
    ]


def test_an_element_without_a_short_name_is_a_structural_node(tmp_path):
    census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT)
    structural = {item.tag.split("|", 1)[1] for item in census.structural_nodes}

    assert structural == {"AUTOSAR", "AR-PACKAGES", "ELEMENTS", "PORTS", "SHORT-NAME"}
    assert all(item.short_name is None for item in census.structural_nodes)


def test_a_short_name_belonging_to_a_child_does_not_name_its_ancestors(tmp_path):
    """The boundary case a descendant search gets wrong. `AR-PACKAGES` and `ELEMENTS` are ancestors
    of three named elements each; neither carries a name of its own, and the completeness identity
    would still balance if both were promoted -- because both of its sides would be wrong together.
    """
    census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT)
    wrappers = _named(census, "AR-PACKAGES") + _named(census, "ELEMENTS") + _named(census, "PORTS")

    assert wrappers
    assert all(not item.is_entity for item in wrappers)
    assert not entities.is_entity(census.elements[0].element)  # the root, ancestor of all three


def test_a_blank_short_name_is_not_a_name_carried(tmp_path):
    """An empty or whitespace-only `SHORT-NAME` classifies as a structural node: the graph schema
    requires a non-empty `short_name` on every record, so the alternative is an element this reader
    can classify but not describe."""
    census = _classify(tmp_path, BLANK_SHORT_NAME_DOCUMENT)

    assert census.entities == ()
    assert census.entity_count + census.structural_count == census.element_count
    # Not a name *carried*, but a name the document *wrote*: an element that contributes no segment
    # is a level missing from every key beneath it, so the blank is recorded even though the element
    # it was written on is a structural node with no key to attribute it to.
    assert set(census.dropped_short_names.values()) == {("",), ("   ",)}


def test_a_short_name_is_captured_completely_and_the_smallest_non_blank_one_is_the_name(tmp_path):
    """The single capture point, on the three shapes that made an identity disappear.

    Mixed content: an `ElementTree` node splits `Twin<X/>Extra` across its own `text` and the child's
    `tail`, so a capture stopping at `text` reads `Twin` -- and reads it into the key *and* the
    record, which is a truncation no comparison of those two can detect. Captured completely, the
    name is what the document wrote.

    A blank name first: taking the first `SHORT-NAME` unconditionally made the element nameless, and
    a nameless element is a structural node whose real name reached nothing at all. A blank one is
    never eligible, so the element stays an entity, and the blank is reported as dropped rather than
    silently preferred.

    And *which* non-blank one is a function of the names, **never of their order**: the smallest
    spelling wins. The two swapped siblings at the end are what makes that an assertion rather than
    a claim -- `Alpha` and `Beta` written both ways round both name the element `Alpha`, where a
    first-wins rule would name one of them `Beta` and move every key beneath it. The graph schema
    and the reader's own docstrings both say "smallest"; this suite used to say "first", and passed
    only because its fixture's one non-blank name was also its smallest."""
    document = f"""<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="{AUTOSAR_NS}">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Pkg</SHORT-NAME>
      <ELEMENTS>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Twin<X/>Extra</SHORT-NAME>
        </APPLICATION-SW-COMPONENT-TYPE>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME></SHORT-NAME>
          <SHORT-NAME>Real</SHORT-NAME>
        </APPLICATION-SW-COMPONENT-TYPE>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Alpha</SHORT-NAME>
          <SHORT-NAME>Beta</SHORT-NAME>
        </APPLICATION-SW-COMPONENT-TYPE>
        <APPLICATION-SW-COMPONENT-TYPE>
          <SHORT-NAME>Beta</SHORT-NAME>
          <SHORT-NAME>Alpha</SHORT-NAME>
        </APPLICATION-SW-COMPONENT-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""
    census = _classify(tmp_path, document)
    names = [item.short_name for item in census.entities]

    assert names == ["Pkg", "TwinExtra", "Real", "Alpha", "Alpha"]
    assert sorted(census.dropped_short_names.values()) == [("",), ("Beta",), ("Beta",)]
    assert census.entity_count + census.structural_count == census.element_count


# --------------------------------------------------------------------------
# Prefix-insensitive, namespace-aware.
# --------------------------------------------------------------------------


def test_the_same_document_declared_through_a_prefix_classifies_identically(tmp_path):
    default_census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT, "default.arxml")
    prefixed_census = _classify(tmp_path, PREFIXED_DOCUMENT, "prefixed.arxml")

    assert [item.tag for item in default_census.elements] == [
        item.tag for item in prefixed_census.elements
    ]
    assert [item.short_name for item in default_census.entities] == [
        item.short_name for item in prefixed_census.entities
    ]
    assert dict(default_census.unmodelled_tags) == dict(prefixed_census.unmodelled_tags)


def test_a_foreign_namespace_short_name_does_not_make_its_parent_an_entity(tmp_path):
    """`<v:SHORT-NAME>` inside `<v:VENDOR-EXTENSION>`: a namespace-blind rule reads it as an AUTOSAR
    short name and hands a vendor node an AUTOSAR identity."""
    census = _classify(tmp_path, FOREIGN_NAMESPACE_DOCUMENT)
    extensions = _named(census, "VENDOR-EXTENSION")

    assert [item.tag for item in extensions] == [f"{VENDOR_NS}|VENDOR-EXTENSION"]
    assert not extensions[0].is_entity
    assert "VendorBlock" not in [item.short_name for item in census.entities]


def test_a_foreign_namespace_element_named_like_an_autosar_one_is_not_modelled(tmp_path):
    """A vendor `PORT-PROTOTYPE` carrying an *AUTOSAR* `SHORT-NAME` -- the sharpest form of the trap,
    since the name and the child are both exactly what a port has. Only entities can be modelled, so
    classifying it as a structural node is what keeps it from becoming a port."""
    census = _classify(tmp_path, FOREIGN_NAMESPACE_DOCUMENT)
    ports = {item.tag: item.is_entity for item in _named(census, "PORT-PROTOTYPE")}

    assert ports == {f"{VENDOR_NS}|PORT-PROTOTYPE": False}
    assert [item.tag for item in census.entities if item.short_name == "PedalOut"] == [
        f"{AUTOSAR_NS}|P-PORT-PROTOTYPE"
    ]
    assert "VendorPort" not in [item.short_name for item in census.entities]


def test_a_foreign_namespace_element_is_counted_under_its_own_namespace_key(tmp_path):
    """Recorded rather than discarded, and recorded *as foreign*: M3B-2's
    `forbid`/`allow-listed`/`report-only` policy needs to see that vendor content is there at all,
    and a bare local name in the histogram would make it indistinguishable from an AUTOSAR node."""
    census = _classify(tmp_path, FOREIGN_NAMESPACE_DOCUMENT)
    tags = census.unmodelled_tags

    assert tags[f"{VENDOR_NS}|VENDOR-EXTENSION"] == 1
    assert tags[f"{VENDOR_NS}|PORT-PROTOTYPE"] == 1
    assert tags[f"{VENDOR_NS}|SHORT-NAME"] == 1
    assert f"{AUTOSAR_NS}|PORT-PROTOTYPE" not in tags


# --------------------------------------------------------------------------
# A root in an unrecognized namespace is refused, not read.
# --------------------------------------------------------------------------


def test_a_root_outside_the_recognized_namespaces_is_refused(tmp_path):
    path = _arxml_doubles.document(
        tmp_path, "foreign-root.arxml", _arxml_doubles.FOREIGN_ROOT_ARXML
    )

    with pytest.raises(entities.CandidateLoadError) as raised:
        entities.load_candidate_document(path)

    assert raised.value.reason == entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED
    assert raised.value.path == "/AUTOSAR[1]"
    assert raised.value.location is not None


def test_the_refusal_is_a_load_refusal_with_a_reason_of_its_own():
    """A `LoadError`, so every caller that already handles a refusal handles this one -- and a reason
    M3B-1a never had, since the root element name is exactly right and only its namespace is wrong.
    """
    assert issubclass(entities.CandidateLoadError, loading.LoadError)
    assert entities.CANDIDATE_REFUSAL_REASONS.isdisjoint(loading.LOAD_REFUSAL_REASONS)
    assert entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED != loading.REASON_UNEXPECTED_ROOT_ELEMENT
    assert entities.CANDIDATE_REFUSAL_REASONS == {entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED}


def test_a_foreign_root_is_refused_rather_than_read_as_a_document_modelling_nothing(tmp_path):
    """The non-vacuity of the refusal: without it this document reads perfectly well and produces a
    census with no entities at all, which no assessor could distinguish from a document that
    genuinely models nothing."""
    path = _arxml_doubles.document(
        tmp_path, "foreign-root.arxml", _arxml_doubles.FOREIGN_ROOT_ARXML
    )
    census = entities.classify_document(loading.load_document(path))

    assert census.entities == ()
    assert census.element_count == 4


# --------------------------------------------------------------------------
# The counting identities.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", document_parameters(sorted(REFERENCE_SHAPES)))
def test_the_reference_files_have_their_measured_shape(name):
    """Both files, at their own scale. The authored file is the one where the invariant has to be
    stated at the right level to survive: 19 of its 122 elements carry a `SHORT-NAME`, so a rule
    written over all elements collides them en masse on a known-good document."""
    expected_elements, expected_entities, expected_structural = REFERENCE_SHAPES[name]
    census = entities.classify_document(entities.load_candidate_document(REPO_ROOT / name))

    assert census.element_count == expected_elements
    assert census.entity_count == expected_entities
    assert census.structural_count == expected_structural
    assert census.entity_count + census.structural_count == census.element_count


@pytest.mark.parametrize(
    "path", document_parameters(_documents_under_test()), ids=lambda path: path.name
)
def test_both_counting_identities_hold_on_every_document_under_test(path, graph_validator):
    """The identity, over a graph that accounts for the document in full -- and over the real graph
    shape, which the schema is asked to confirm in the same test.

    On its own this is close to tautological: the graph is built *from* the census it is then checked
    against, so what it really pins is that `_accounting_graph`'s shape and the predicates agree. It
    earns its keep beside `test_arxml_candidate.py`'s sweep, which runs the same predicates over the
    graph the **reader** built, and beside the non-vacuity tests below, which drive each identity to
    a violation through this same code.
    """
    census = entities.classify_document(entities.load_candidate_document(path))
    graph = _accounting_graph(census)

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_completeness(graph, census) == ()
    assert entities.check_tag_histogram(graph) == ()
    assert entities.accounted_entity_count(graph) == census.entity_count
    assert graph["unmodelled_nodes"]["count"] == census.element_count - census.entity_count


@pytest.mark.parametrize(
    "path", document_parameters(_documents_under_test()), ids=lambda path: path.name
)
def test_the_tag_histogram_is_namespace_qualified_and_sums_to_the_unmodelled_count(path):
    census = entities.classify_document(entities.load_candidate_document(path))
    block = census.unmodelled_nodes()

    assert block["tags"]
    for tag, count in block["tags"].items():
        namespace, local = tag.split("|", 1)
        assert local and "|" not in local
        # A URN is as good a namespace URI as an http one, and a vendor may declare either; what
        # the tag guarantees is that its separator appears exactly once, which is why a URI carrying
        # a literal one is escaped rather than emitted.
        assert namespace == "" or ":" in namespace
        assert count >= 1
    assert sum(block["tags"].values()) == block["count"] == census.structural_count


def test_a_duplicate_group_accounts_for_every_occurrence_rather_than_all_but_one(
    tmp_path, graph_validator
):
    """The `len(occurrences)` term, pinned. A colliding key puts **none** of its occurrences in
    `entities`, so all of them are counted -- the `- 1` an earlier shape needed is exactly what hid
    the record that shape was dropping."""
    census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT)
    graph = _accounting_graph(census, duplicated=2)
    group = graph["duplicate_entities"][0]

    assert len(group["occurrences"]) == 2
    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.duplicate_occurrence_count(graph) == 2
    assert entities.accounted_entity_count(graph) == len(graph["unknown_entities"]) + 2
    assert entities.check_completeness(graph, census) == ()

    all_three = _accounting_graph(census, duplicated=census.entity_count)
    assert entities.accounted_entity_count(all_three) == census.entity_count
    assert all_three["entities"] == {name: {} for name in entities.MODELLED_COLLECTIONS}


def test_the_completeness_predicate_reports_a_dropped_entity(tmp_path):
    """Non-vacuity: an identity that cannot be broken is indistinguishable from one nobody checks."""
    census = _classify(tmp_path, DEFAULT_PREFIX_DOCUMENT)
    graph = _accounting_graph(census)
    dropped = copy.deepcopy(graph)
    del dropped["unknown_entities"]["/e1"]

    assert entities.check_completeness(dropped, census) != ()

    miscounted = copy.deepcopy(graph)
    miscounted["unmodelled_nodes"]["count"] += 1
    assert entities.check_completeness(miscounted, census) != ()

    retagged = copy.deepcopy(graph)
    retagged["unmodelled_nodes"]["tags"] = {"|PORTS": graph["unmodelled_nodes"]["count"]}
    assert entities.check_completeness(retagged, census) != ()


def test_the_tag_histogram_predicate_reports_a_sum_that_does_not_add_up(tmp_path):
    census = _classify(tmp_path, FOREIGN_NAMESPACE_DOCUMENT)
    graph = _accounting_graph(census)
    graph["unmodelled_nodes"]["tags"][f"{VENDOR_NS}|VENDOR-EXTENSION"] += 1

    assert entities.check_tag_histogram(graph) != ()

    unqualified = _accounting_graph(census)
    unqualified["unmodelled_nodes"]["tags"] = {
        "PORTS": unqualified["unmodelled_nodes"]["count"],
    }
    assert entities.check_tag_histogram(unqualified) != ()


def test_the_tag_histogram_predicate_rejects_a_count_that_is_not_positive(tmp_path):
    """A tag counted zero times describes nothing, and the schema's `minimum: 1` does not reach the
    documented use of this predicate: a graph read back from an evidence bundle is checked by these
    predicates, not by a validator. A `{tag: 0}` entry that also left the sum right would otherwise
    pass every check this module makes."""
    census = _classify(tmp_path, FOREIGN_NAMESPACE_DOCUMENT)
    graph = _accounting_graph(census)
    tags = graph["unmodelled_nodes"]["tags"]
    borrowed = next(iter(tags))
    tags[f"{VENDOR_NS}|NEVER-SEEN"] = 0

    assert sum(tags.values()) == graph["unmodelled_nodes"]["count"]
    assert entities.check_tag_histogram(graph) != ()

    negative = _accounting_graph(census)
    negative["unmodelled_nodes"]["tags"][borrowed] = -1
    negative["unmodelled_nodes"]["count"] = sum(negative["unmodelled_nodes"]["tags"].values())
    assert entities.check_tag_histogram(negative) != ()


# --------------------------------------------------------------------------
# Disjointness: the invariant JSON Schema cannot state.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"),
    ids=lambda path: path.stem,
)
def test_disjointness_holds_for_every_committed_graph_fixture(path):
    """Every `valid/` fixture of task 1, which the schema itself cannot make this claim about: no
    keyword compares key sets across subtrees, so a fixture with a key in both places validates."""
    graph = _arxml_doubles.load_json(path)

    assert entities.check_disjointness(graph) == ()
    assert entities.check_tag_histogram(graph) + entities.check_disjointness(graph) == ()


def test_the_disjointness_predicate_rejects_a_key_in_both_places(graph_validator):
    """Non-vacuity, and the reason this invariant lives here at all: the violating graph is
    *schema-valid*, so nothing but this predicate stands between it and a comparator that would
    silently compare against whichever occurrence the reader happened to see first."""
    graph = _arxml_doubles.graph_with_a_promoted_occurrence()

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_disjointness(graph) != ()
    assert entities.check_tag_histogram(graph) + entities.check_disjointness(graph) != ()


def test_the_disjointness_predicate_rejects_one_key_in_two_collections(graph_validator):
    """Each of the three below hand-builds the record it plants, and each therefore validates the
    mutated graph first, for the reason the test above states and for a second one it does not: a
    hand-built record that no longer matches the committed schema is a test asserting against a shape
    the product cannot emit. The unknown record was exactly that -- it kept the one-field `{tag}`
    shape after `unknown_fields` had grown `short_name` and made it required -- and nothing failed,
    because these three were the mutation tests that did not validate."""
    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "every-entity-kind.json")
    key, component = next(iter(graph["entities"]["components"].items()))
    graph["entities"]["interfaces"][key] = {
        "short_name": component["short_name"],
        "kind": None,
        "is_service": None,
        "data_elements": [],
        "path": component["path"],
        "location": component["location"],
    }

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_disjointness(graph) != ()


def test_the_disjointness_predicate_rejects_a_key_in_two_duplicate_groups(graph_validator):
    graph = _arxml_doubles.load_json(
        GRAPH_FIXTURE_DIR / "valid" / "duplicate-differing-occurrences-in-one-collection.json"
    )
    graph["duplicate_entities"].append(copy.deepcopy(graph["duplicate_entities"][0]))

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_disjointness(graph) != ()


def test_the_disjointness_predicate_rejects_an_unknown_key_that_is_also_modelled(graph_validator):
    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "every-entity-kind.json")
    key, component = next(iter(graph["entities"]["components"].items()))
    graph["unknown_entities"][key] = {
        "short_name": component["short_name"],
        "tag": f"{AUTOSAR_NS}|SOMETHING-ELSE",
        "path": component["path"],
        "location": component["location"],
    }

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert entities.check_disjointness(graph) != ()


# --------------------------------------------------------------------------
# Declared in the same commit that adds it.
# --------------------------------------------------------------------------


def test_entities_is_declared_in_the_arxml_delta_sets():
    module = "tools/assessment/arxml/entities.py"

    assert module in _wheel_inventory.EXPECTED_ARXML_MODULES
    assert module in _wheel_inventory.REQUIRED_MODULES


def test_the_classifier_names_no_reference_document():
    """The reader assumes nothing about the tool that produced its input, and that begins here: this
    module is pointed at a path by its caller and knows no other."""
    source = (ASSESSMENT_DIR / "arxml" / "entities.py").read_text(encoding="utf-8")
    literals = _arxml_doubles.executable_string_literals(source)

    assert literals, "no executable string literal at all would make this scan vacuous"
    assert "reference/" not in source
    assert not [text for text in literals if ".arxml" in text]
    assert not [text for text in literals if "epb" in text.lower() or "reference" in text.lower()]
