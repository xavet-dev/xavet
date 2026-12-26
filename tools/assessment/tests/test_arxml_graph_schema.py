"""The normalized architecture graph and its semantic projection.

Two committed schemas and their conformance fixtures, and nothing else: no reader, no candidate
document, no comparison. What this module asserts is that the *interface* between M3B-1b and M3B-2
says what it means.

* **Keyed objects, not arrays.** JSON Schema can express `uniqueItems` but cannot express "sorted by
  field". An array-shaped graph would need its sortedness enforced outside the schema, and an
  "unsorted collection" fixture could not be `invalid` *for the schema*. Keyed, membership is
  unordered, key uniqueness is structural, and serialization order becomes a property of the writer.
* **Three identifiers, three jobs, constrained by shape.** `key` is canonical identity and carries no
  positional index; `path` is a structural address and carries one at every level; `location` is
  where a human looks. None of the three is constrained by a list of names, because a candidate
  export names elements this project has never seen -- so the fixtures that pin them are a key
  wearing an index and a path missing one, not a key spelled wrong.
* **A duplicate loses nothing.** A colliding key puts none of its occurrences in `entities` and all
  of them in `duplicate_entities`, each a complete record tagged with its own `collection`. The
  `valid/` fixtures drive occurrences that *differ* within one collection (a P-port and an R-port),
  occurrences in two *different* collections (a component and an interface), and one tagged
  `unknown` -- a fixture whose occurrences were identical would pass even if one were dropped.
* **The projection forbids provenance rather than merely omitting it.** `unevaluatedProperties:
  false` over field sets that never declare `path`, `location` or `source` is what makes a projection
  carrying one *fail*; the procedural test below strips the graph's provenance field by field and
  puts each one back to prove the refusal is not incidental to some other rule.
* **A defect is model, not provenance.** `defects` records where the reader could not carry the
  document's own bytes into the graph unchanged -- an escaped short name, an escaped reference, an
  escaped namespace URI, a line break kept alive by `xml:space="preserve"`. It is the one piece of
  the reader's bookkeeping that **survives into the projection**, because a comparison is what
  reports such a defect, and it therefore carries no `path` and no `location`: the `invalid/`
  fixture that gives one an address is rejected for exactly that, and the one that invents a fifth
  defect kind is rejected by the `oneOf`-of-`const` that keeps the vocabulary closed.
* **Disjointness is deliberately absent.** No `invalid/` fixture claims that a key in both `entities`
  and `duplicate_entities` is rejected here, because JSON Schema compares no key sets across
  subtrees: such a document is schema-*valid*, as `test_a_key_in_both_places_is_schema_valid` proves
  by validating one. That invariant is the reader's, and it is asserted procedurally in task 2 --
  the same treatment sortedness gets in M3B-1a's record.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tools.assessment.arxml import canonical
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._arxml_doubles import GRAPH_FIXTURE_DIR, PROJECTION_FIXTURE_DIR

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = ASSESSMENT_DIR / "schemas"
GRAPH_SCHEMA_NAME = "normalized-architecture-graph.schema.json"
PROJECTION_SCHEMA_NAME = "normalized-architecture-projection.schema.json"

#: Which fixture directory exercises which schema. Stated once here and reused by every
#: parametrization below, so a third schema cannot arrive without an entry.
FIXTURE_DIRECTORIES = {
    GRAPH_SCHEMA_NAME: GRAPH_FIXTURE_DIR,
    PROJECTION_SCHEMA_NAME: PROJECTION_FIXTURE_DIR,
}

#: The provenance fields, by the shape they live in. This is the list the projection must refuse and
#: the graph must require, written once so the two claims cannot drift apart.
GRAPH_ONLY_TOP_LEVEL_KEYS = ("source", "unmodelled_nodes")
PROVENANCE_ENTITY_KEYS = ("path", "location")

#: Every `invalid/` graph fixture with **every** error it is supposed to provoke, and no other, in
#: `_arxml_doubles.error_signature`'s reading: the keyword, the instance location, and the last four
#: steps of the schema location, with `oneOf`/`anyOf` branch indices collapsed to `*`. The reasoning
#: is `test_arxml_schema_validation.py`'s table's in full -- a keyword plus a message substring names
#: no rule, and pinning the whole set is what notices a fixture that later becomes invalid for a
#: second, accidental reason.
#:
#: Several entries carry a companion `unevaluatedProperties` error, and it is not noise to be tuned
#: away: a failed `properties` keyword produces no annotation, so the very field that failed is also
#: unevaluated. That is inherent to closing an object over a `$ref`ed field set, which is what lets
#: the graph and the projection share one declaration of each record instead of two that could drift.
INVALID_GRAPH_ERRORS = {
    "absolute-source-file-name": {
        ("pattern", "$.source.file_name", ("source", "properties", "file_name", "pattern")),
    },
    "duplicate-with-one-occurrence": {
        (
            "minItems",
            "$.duplicate_entities[0].occurrences",
            ("items", "properties", "occurrences", "minItems"),
        ),
    },
    "entity-without-a-location": {
        (
            "required",
            "$.entities.components['/Sut/Components/EpbController']",
            ("additionalProperties", "allOf", "0", "required"),
        ),
        (
            "unevaluatedProperties",
            "$.entities.components['/Sut/Components/EpbController']",
            ("properties", "components", "additionalProperties", "unevaluatedProperties"),
        ),
    },
    "key-carrying-a-positional-index": {
        (
            "pattern",
            "$.entities.components",
            ("properties", "components", "propertyNames", "pattern"),
        ),
    },
    "missing-schema-version": {
        ("required", "$", ("required",)),
    },
    "occurrence-record-contradicting-its-collection": {
        (
            "const",
            "$.duplicate_entities[0].occurrences[1].collection",
            ("*", "properties", "collection", "const"),
        ),
        (
            "oneOf",
            "$.duplicate_entities[0].occurrences[1]",
            ("properties", "occurrences", "items", "oneOf"),
        ),
        (
            "required",
            "$.duplicate_entities[0].occurrences[1].record",
            ("*", "properties", "record", "required"),
        ),
        (
            "unevaluatedProperties",
            "$.duplicate_entities[0].occurrences[1]",
            ("properties", "occurrences", "items", "unevaluatedProperties"),
        ),
        (
            "unevaluatedProperties",
            "$.duplicate_entities[0].occurrences[1].record",
            ("*", "properties", "record", "unevaluatedProperties"),
        ),
    },
    "defect-of-an-unrecognized-kind": {
        ("const", "$.defects[0].defect", ("defect", "oneOf", "*", "const")),
        ("oneOf", "$.defects[0].defect", ("items", "properties", "defect", "oneOf")),
    },
    "defect-carrying-an-address": {
        (
            "unevaluatedProperties",
            "$.defects[0]",
            ("properties", "defects", "items", "unevaluatedProperties"),
        ),
    },
    "path-without-a-positional-index": {
        (
            "pattern",
            "$.entities.components['/Sut/Components/EpbController'].path",
            ("0", "properties", "path", "pattern"),
        ),
        (
            "unevaluatedProperties",
            "$.entities.components['/Sut/Components/EpbController']",
            ("properties", "components", "additionalProperties", "unevaluatedProperties"),
        ),
    },
}

#: The same table for the projection. Every entry is an `unevaluatedProperties` rejection, which is
#: the point: the projection does not merely omit provenance, it refuses it, and it refuses it at
#: three different levels -- the document, an entity record, and a duplicate occurrence.
INVALID_PROJECTION_ERRORS = {
    "entity-carrying-a-path": {
        (
            "unevaluatedProperties",
            "$.entities.components['/Sut/Components/EpbController']",
            ("properties", "components", "additionalProperties", "unevaluatedProperties"),
        ),
    },
    "occurrence-carrying-a-location": {
        (
            "unevaluatedProperties",
            "$.duplicate_entities[0].occurrences[0]",
            ("properties", "occurrences", "items", "unevaluatedProperties"),
        ),
    },
    "projection-carrying-source": {
        ("unevaluatedProperties", "$", ("unevaluatedProperties",)),
    },
    "projection-carrying-unmodelled-nodes": {
        ("unevaluatedProperties", "$", ("unevaluatedProperties",)),
    },
}

INVALID_ERRORS = {
    GRAPH_SCHEMA_NAME: INVALID_GRAPH_ERRORS,
    PROJECTION_SCHEMA_NAME: INVALID_PROJECTION_ERRORS,
}


def _cases(kind: str) -> list[tuple[str, Path]]:
    return [
        (schema_name, path)
        for schema_name, directory in sorted(FIXTURE_DIRECTORIES.items())
        for path in _arxml_doubles.json_fixtures(directory, kind)
    ]


def _case_id(case: tuple[str, Path]) -> str:
    schema_name, path = case
    return f"{schema_name.split('.')[0]}-{path.stem}"


@pytest.fixture(scope="module")
def validators():
    """Both committed schemas, resolved through the package's own offline registry.

    The registry rather than a bare validator: the projection `$ref`s every record shape out of the
    graph by absolute `tag:` URI, and the graph `$ref`s `structural_path`, `location` and `sha256`
    out of M3B-1a's `arxml-schema-validation`. A suite that resolved those some other way would be
    asserting about a schema nobody validates against.
    """
    return {
        name: _arxml_doubles.schema_validator(SCHEMAS_DIR / name) for name in FIXTURE_DIRECTORIES
    }


@pytest.fixture(scope="module")
def graph_validator(validators):
    return validators[GRAPH_SCHEMA_NAME]


@pytest.fixture(scope="module")
def projection_validator(validators):
    return validators[PROJECTION_SCHEMA_NAME]


# --------------------------------------------------------------------------
# The conformance fixtures.
# --------------------------------------------------------------------------


def test_each_schema_carries_at_least_one_valid_and_one_invalid_fixture():
    """A schema that shipped unexercised is the failure mode this repository's fixture convention
    exists to prevent, and it is asserted over the *declared* schema inventory rather than over the
    directories this module happens to name -- so a schema added later cannot ship without
    fixtures and without a test noticing."""
    assert set(FIXTURE_DIRECTORIES) <= _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    for schema_name, directory in sorted(FIXTURE_DIRECTORIES.items()):
        assert _arxml_doubles.json_fixtures(directory, "valid"), schema_name
        assert _arxml_doubles.json_fixtures(directory, "invalid"), schema_name


@pytest.mark.parametrize("case", _cases("valid"), ids=_case_id)
def test_every_valid_fixture_validates_against_its_committed_schema(case, validators):
    schema_name, path = case
    errors = _arxml_doubles.all_errors(validators[schema_name], _arxml_doubles.load_json(path))
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize("case", _cases("invalid"), ids=_case_id)
def test_every_invalid_fixture_fails_exactly_where_its_name_claims(case, validators):
    schema_name, path = case
    errors = _arxml_doubles.all_errors(validators[schema_name], _arxml_doubles.load_json(path))
    assert errors, f"{path.name} is supposed to be rejected, and validated cleanly"
    signatures = {_arxml_doubles.error_signature(error) for error in errors}
    assert signatures == INVALID_ERRORS[schema_name][path.stem], (
        f"{path.name} does not fail exactly where its name claims: {sorted(signatures)}"
    )


def test_the_expectation_tables_cover_every_invalid_fixture():
    """Non-vacuity for the tables above: a fixture added without an expectation would otherwise be
    silently unasserted, and the parametrization would raise a `KeyError` no reader could act on."""
    for schema_name, directory in sorted(FIXTURE_DIRECTORIES.items()):
        on_disk = {path.stem for path in _arxml_doubles.json_fixtures(directory, "invalid")}
        assert on_disk == set(INVALID_ERRORS[schema_name]), schema_name


# --------------------------------------------------------------------------
# The two documents are two documents.
# --------------------------------------------------------------------------


def test_a_graph_fails_against_the_projection_schema(projection_validator):
    """Every `valid/` graph is driven, not one: a graph shape that happened to lack a distinguishing
    key would otherwise slip through, and the two schemas must reject each other's documents in both
    directions or either could be used for the other by mistake."""
    for path in _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"):
        errors = _arxml_doubles.all_errors(projection_validator, _arxml_doubles.load_json(path))
        assert "unevaluatedProperties" in {error.validator for error in errors}, path.name
        assert "$" in {error.json_path for error in errors}, path.name


def test_a_projection_fails_against_the_graph_schema(graph_validator):
    """The converse. A projection carries no `source` and no `unmodelled_nodes`, and the graph
    requires both -- so the rejection is a `required` one at the root rather than an accident of
    which fields the fixture happened to populate."""
    for path in _arxml_doubles.json_fixtures(PROJECTION_FIXTURE_DIR, "valid"):
        errors = _arxml_doubles.all_errors(graph_validator, _arxml_doubles.load_json(path))
        assert "required" in {error.validator for error in errors}, path.name


# --------------------------------------------------------------------------
# The projection forbids provenance, field by field.
# --------------------------------------------------------------------------


def _semantic_projection(graph: dict) -> dict:
    """The projection of a graph, computed here by dropping provenance and nothing else.

    An independent re-implementation, deliberately: what the assertions below prove is that the two
    committed **schemas** describe one model minus exactly the provenance fields, and computing the
    projection with the same function that produces it would make that a claim about one function
    rather than about the pair of schemas. It began as a stand-in written before
    `canonical.semantic_projection` existed; now that it does, the two are pinned against each other
    over every valid fixture (`test_the_readers_projection_agrees_with_this_modules_own`), so an
    independent reading cannot quietly become a divergent one.
    """
    projection = {
        key: copy.deepcopy(value)
        for key, value in graph.items()
        if key not in GRAPH_ONLY_TOP_LEVEL_KEYS
    }
    records = [
        record for collection in projection["entities"].values() for record in collection.values()
    ]
    records.extend(projection["unknown_entities"].values())
    records.extend(
        occurrence
        for group in projection["duplicate_entities"]
        for occurrence in group["occurrences"]
    )
    for record in records:
        for field in PROVENANCE_ENTITY_KEYS:
            record.pop(field, None)
    return projection


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_every_valid_graph_projects_onto_a_valid_projection(path, projection_validator):
    """The pair really is one model described twice: dropping the provenance fields from any graph
    this schema accepts yields a document the projection schema accepts, with no other edit."""
    errors = _arxml_doubles.all_errors(
        projection_validator, _semantic_projection(_arxml_doubles.load_json(path))
    )
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_the_readers_projection_agrees_with_this_modules_own(path):
    """The loop the two independent readings close.

    This module drops provenance by hand so that the claim above is about the two schemas rather
    than about one function. That is only worth anything while the two agree about what a projection
    *is*, and nothing compared them: `canonical.semantic_projection` also sorts, also orders
    duplicate occurrences by `(collection, canonical record)`, and also carries `defects` through --
    any of which this module could drift away from without a single assertion noticing, leaving the
    schema pair pinned to a shape the reader does not emit.

    Compared as parsed documents rather than as bytes, because that is the claim: the same model.
    The reader's ordering is asserted where it belongs, in its own suite.
    """
    graph = _arxml_doubles.load_json(path)

    assert canonical.semantic_projection(graph) == _semantic_projection(graph)


def test_putting_back_any_single_provenance_field_makes_the_projection_fail(projection_validator):
    """The non-vacuity proof for the claim above, one field at a time.

    A projection is not "a graph with fewer keys that happens to validate"; each provenance field is
    refused *individually*, so a future edit that reopened one of the three levels -- the document,
    an entity record, a duplicate occurrence -- fails here rather than shipping a projection that
    quietly carried the bytes it exists to be free of.
    """
    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "every-entity-kind.json")
    duplicates = _arxml_doubles.load_json(
        GRAPH_FIXTURE_DIR / "valid" / "duplicate-differing-occurrences-in-one-collection.json"
    )
    projection = _semantic_projection(graph)
    duplicate_projection = _semantic_projection(duplicates)

    reintroductions = {}
    for field in GRAPH_ONLY_TOP_LEVEL_KEYS:
        candidate = copy.deepcopy(projection)
        candidate[field] = copy.deepcopy(graph[field])
        reintroductions[f"$.{field}"] = candidate
    for field in PROVENANCE_ENTITY_KEYS:
        entity = copy.deepcopy(projection)
        (component_key,) = entity["entities"]["components"]
        entity["entities"]["components"][component_key][field] = graph["entities"]["components"][
            component_key
        ][field]
        reintroductions[f"$.entities.components.{field}"] = entity

        unknown = copy.deepcopy(projection)
        (unknown_key,) = unknown["unknown_entities"]
        unknown["unknown_entities"][unknown_key][field] = graph["unknown_entities"][unknown_key][
            field
        ]
        reintroductions[f"$.unknown_entities.{field}"] = unknown

        occurrence = copy.deepcopy(duplicate_projection)
        occurrence["duplicate_entities"][0]["occurrences"][0][field] = duplicates[
            "duplicate_entities"
        ][0]["occurrences"][0][field]
        reintroductions[f"$.duplicate_entities.{field}"] = occurrence

    for label, document in sorted(reintroductions.items()):
        errors = _arxml_doubles.all_errors(projection_validator, document)
        assert "unevaluatedProperties" in {error.validator for error in errors}, (
            f"the projection schema accepted a document carrying {label}"
        )


# --------------------------------------------------------------------------
# What the schemas deliberately do not claim.
# --------------------------------------------------------------------------


def test_no_key_in_both_places_negative_fixture_exists():
    """A deliberate absence, pinned so a later reader does not "fix" it.

    The reader must never put one key in both `entities` and `duplicate_entities` -- but JSON Schema
    compares no key sets across subtrees, so an `invalid/` fixture claiming that rejection would be
    asserting something the schema never claimed. Disjointness is procedural, in task 2, beside the
    completeness identity it belongs with.
    """
    stems = {path.stem for path in _arxml_doubles.json_fixtures(GRAPH_FIXTURE_DIR, "invalid")}

    assert not [stem for stem in stems if "both" in stem or "disjoint" in stem]


def test_a_key_in_both_places_is_schema_valid(graph_validator):
    """The reason the absence above is right rather than an oversight: such a document really does
    validate, so the invariant has nowhere to live but the reader's own suite."""
    graph = _arxml_doubles.graph_with_a_promoted_occurrence()

    assert _arxml_doubles.all_errors(graph_validator, graph) == []


def test_no_unsorted_collection_negative_fixture_exists():
    """The same reasoning M3B-1a's record applied to its `documents` map, restated for the shape it
    drove: a collection is a keyed object, so "unsorted" is not a property the schema can have an
    opinion about, and key uniqueness is structural rather than a `uniqueItems` an array shape would
    have needed."""
    for directory in FIXTURE_DIRECTORIES.values():
        stems = {path.stem for path in _arxml_doubles.json_fixtures(directory, "invalid")}
        assert not [stem for stem in stems if "unsorted" in stem or "duplicate-key" in stem]

    graph = _arxml_doubles.load_json(GRAPH_FIXTURE_DIR / "valid" / "every-entity-kind.json")
    assert isinstance(graph["entities"]["components"], dict)


# --------------------------------------------------------------------------
# One vocabulary, stated twice, pinned here.
# --------------------------------------------------------------------------


def _schema_defect_kinds(schema_name: str) -> set[str]:
    """The `defect_kind` `const`s the committed schema admits."""
    schema = _arxml_doubles.load_json(SCHEMAS_DIR / schema_name)
    return {branch["const"] for branch in schema["$defs"]["defect_kind"]["oneOf"]}


def test_the_schemas_defect_vocabulary_is_exactly_the_readers_own():
    """The closed set is written in two places -- `canonical.DEFECT_KINDS` and this schema's
    `$defs.defect_kind` -- and this is what holds them to being one set.

    Not tidiness. The vocabulary is edited by hand in both files, and a kind added to only one of
    them fails in the direction that hurts: a reader emitting a kind the schema does not admit produces a graph its own committed
    schema rejects, which is the failure `defects` exists to prevent, and a kind the schema admits
    and the reader never emits is a promise to M3B-2 that nothing keeps. M3B-1a pinned its
    `arxml_violation_kind` against `catalog/vocabulary.yaml` for the same reason; this is that
    treatment for the reader's own, which has no catalog because these name shapes of the *reader's
    repair* rather than assessment-facing terms.

    This module reads no document and runs no reader; importing the vocabulary constant is not
    reading one, and restating the seven strings here instead would be a third copy to drift.
    """
    assert set(canonical.DEFECT_KINDS) == _schema_defect_kinds(GRAPH_SCHEMA_NAME)
    assert len(canonical.DEFECT_KINDS) == len(set(canonical.DEFECT_KINDS))
    # The projection carries the graph's `defects` block unchanged -- that is what makes a departure
    # visible to the only comparison that can report it -- and it says so by `$ref`ing the graph's
    # declaration rather than by restating it, so there are two copies of this vocabulary in the
    # tree and not three.
    projection = _arxml_doubles.load_json(SCHEMAS_DIR / PROJECTION_SCHEMA_NAME)
    assert "defect_kind" not in projection["$defs"]
    assert projection["properties"]["defects"]["$ref"].endswith("#/$defs/defects")


@pytest.mark.parametrize(
    "directory", sorted(FIXTURE_DIRECTORIES.values()), ids=lambda path: path.name
)
def test_the_every_kind_fixture_really_holds_every_kind(directory):
    """`defects-of-every-kind.json` is named for a claim, and a name is not an assertion.

    Without this, a kind could join `DEFECT_KINDS` and the schema together and still reach no
    conformance fixture at all -- which two of the seven did: no committed ARXML fixture emits
    either, and the tests that reach `value-dropped` assert a literal `defects` list rather than
    validating a graph against the schema, so nothing would have noticed. A new kind now has to
    acquire a schema entry *and* a fixture that exercises it in the same commit.
    """
    fixture = _arxml_doubles.load_json(directory / "valid" / "defects-of-every-kind.json")

    assert {entry["defect"] for entry in fixture["defects"]} == set(canonical.DEFECT_KINDS)


# --------------------------------------------------------------------------
# Declared in the same commit that adds them.
# --------------------------------------------------------------------------


def test_the_schemas_and_their_fixtures_are_declared_in_the_arxml_delta_sets():
    """The plan's "staged expectations, not deferred ones", and declared in the *arxml* deltas rather
    than added to the assessment inventories six milestone acceptance suites assert counts against.
    """
    for schema_name in FIXTURE_DIRECTORIES:
        assert schema_name in _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        assert schema_name not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    for directory in FIXTURE_DIRECTORIES.values():
        declared = sorted(directory.rglob("*.json"))
        assert declared
        for path in declared:
            relative = path.relative_to(ASSESSMENT_DIR).as_posix()
            assert relative in _wheel_inventory.EXPECTED_ARXML_FIXTURES
            assert relative not in _wheel_inventory.EXPECTED_FIXTURE_FILES
