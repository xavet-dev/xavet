"""The architecture identity map -- schema and conformance fixtures.

One committed schema and its fixtures, and nothing else: no loader, no manifest cross-check, no
comparison. Task 2 owns those. What this module asserts is that the *authored* half of the
comparator's identity story says what it means.

* **The map anchors on `canonical_id`.** Three identifier spaces meet in a comparison and only the
  fact manifest's is a property of the contract rather than of a file that gets re-read. So the
  authored binding is `canonical_id` -> candidate key, and the expected-key side is derived. A
  fixture carrying an authored `expected_key` is refused, because a hand-written copy of a
  derivation is stale the moment the reference is re-read.
* **Ambiguity is unrepresentable where a schema can make it so, and asserted where it cannot.**
  `entries` is keyed by `canonical_id`, so two bindings for one fact cannot be written down at all
  -- the same treatment `arxml-schema-validation-record`'s `documents` map gets, and for the same
  reason: `uniqueItems` compares whole items, so `{id, keyA}` and `{id, keyB}` are "unique" by its
  definition. The converse -- two facts bound to **one** candidate key -- is not expressible in JSON
  Schema in any shape, since no keyword compares one member's value against another's, and
  `test_two_facts_bound_to_one_candidate_key_is_schema_valid` proves it by validating one. That
  invariant belongs to the loader, exactly as `entities`/`duplicate_entities` disjointness belongs
  to the reader.
* **A partial map is legal.** Incompleteness is what the comparator *reports* -- an unbound fact is
  a missing entity, an unbound candidate entity an unexpected one -- so a schema demanding totality
  would turn a finding into a refusal, and would make the one input an assessor authors by hand
  impossible to author incrementally. Two fixtures pin it: a deliberately partial map, and an empty
  one.
* **A candidate key is the reader's key, not a restatement of it.** The schema `$ref`s
  `normalized-architecture-graph`'s own `key`, and the test below proves the reference is live by
  driving the graph schema's own rejections through this one -- a positional index, an empty
  segment, a trailing line break. A second spelling of an identity shape would be free to drift
  while both remained committed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _arxml_doubles, _wheel_inventory

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_NAME = "architecture-identity-map.schema.json"
SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / SCHEMA_NAME
GRAPH_SCHEMA_NAME = "normalized-architecture-graph.schema.json"
GRAPH_SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / GRAPH_SCHEMA_NAME
FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "identity-map"
VALID_FIXTURE_DIR = FIXTURE_DIR / "valid"
INVALID_FIXTURE_DIR = FIXTURE_DIR / "invalid"

#: A real fact from the EPB contract's manifest, used wherever a test needs one it did not author.
#: Real rather than invented because a map is only meaningful against a contract that carries the
#: fact, and because an invented id would let a narrowing of the grammar pass unnoticed.
A_FACT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbSwitchPos"
ANOTHER_FACT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbActrDiagRaw"

#: Every `invalid/` fixture with **every** error it is supposed to provoke, and no other, in
#: `_arxml_doubles.error_signature`'s reading: the keyword, the instance location, and the last four
#: steps of the schema location. Same shape as M3B-1a's and M3B-1b's tables and for the same two
#: reasons -- a keyword plus a message substring names no *rule*, and pinning the whole set is what
#: notices a fixture that later becomes invalid for a second, accidental reason.
INVALID_FIXTURE_ERRORS = {
    "candidate-key-carrying-a-positional-index": {
        (
            "pattern",
            f"$.entries['{A_FACT}']",
            ("properties", "entries", "additionalProperties", "pattern"),
        ),
    },
    "empty-reference-version": {
        ("minLength", "$.reference_version", ("properties", "reference_version", "minLength")),
    },
    "entry-key-that-is-not-a-canonical-id": {
        ("pattern", "$.entries", ("properties", "entries", "propertyNames", "pattern")),
    },
    "missing-capability-id": {
        ("required", "$", ("required",)),
    },
    "unknown-schema-version": {
        ("const", "$.schema_version", ("properties", "schema_version", "const")),
    },
    "unknown-top-level-key": {
        ("unevaluatedProperties", "$", ("unevaluatedProperties",)),
    },
}


def _yaml_fixtures(kind: str) -> list[Path]:
    """Every committed fixture of one kind, sorted. The *directory* is the inventory rather than a
    list, for the reason `_arxml_doubles.json_fixtures` reads one: a fixture added later joins every
    sweep written against this by existing."""
    return sorted((FIXTURE_DIR / kind).glob("*.yaml"))


def _load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _a_map(**overrides):
    """A minimal, schema-valid map, with `overrides` applied. Built here rather than read from a
    fixture: every test below that uses it is asserting about a document that must **not** be
    committed, because it is either schema-valid-but-wrong (the loader's business) or a mutation
    proving a committed rule is not vacuous."""
    document = {
        "schema_version": "1",
        "reference_id": "epb",
        "reference_version": "1.0.0",
        "capability_id": "architecture-graph-diff",
        "entries": {A_FACT: "/Sut/Pkg/EpbSwitchPos"},
    }
    document.update(overrides)
    return document


@pytest.fixture(scope="module")
def validator():
    """The committed schema, resolved through the package's own offline registry.

    The registry rather than a bare validator: `candidate_key` `$ref`s
    `normalized-architecture-graph` by absolute `tag:` URI, and `resolver.build_registry()` is the
    same fail-closed, network-free registry `schema.py` validates with in production. A suite that
    resolved that reference some other way would be asserting about a schema nobody validates
    against.
    """
    return _arxml_doubles.schema_validator(SCHEMA_PATH)


@pytest.fixture(scope="module")
def graph_validator():
    return _arxml_doubles.schema_validator(GRAPH_SCHEMA_PATH)


# --------------------------------------------------------------------------
# The conformance fixtures.
# --------------------------------------------------------------------------


def test_the_schema_carries_at_least_one_valid_and_one_invalid_fixture():
    """A schema that shipped unexercised is the failure this repository's fixture convention exists
    to prevent."""
    assert _yaml_fixtures("valid")
    assert _yaml_fixtures("invalid")


@pytest.mark.parametrize("path", _yaml_fixtures("valid"), ids=lambda path: path.stem)
def test_every_valid_fixture_validates_against_the_committed_schema(path, validator):
    errors = _arxml_doubles.all_errors(validator, _load(path))
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize("path", _yaml_fixtures("invalid"), ids=lambda path: path.stem)
def test_every_invalid_fixture_fails_exactly_where_its_name_claims(path, validator):
    errors = _arxml_doubles.all_errors(validator, _load(path))
    assert errors, f"{path.name} is supposed to be rejected, and validated cleanly"
    signatures = {_arxml_doubles.error_signature(error) for error in errors}
    assert signatures == INVALID_FIXTURE_ERRORS[path.stem], (
        f"{path.name} does not fail exactly where its name claims: {sorted(signatures)}"
    )


def test_the_expectation_table_covers_every_invalid_fixture():
    """Non-vacuity for the table above: a fixture added without an expectation would otherwise be
    silently unasserted, and the parametrization would raise a `KeyError` no reader could act on."""
    assert {path.stem for path in _yaml_fixtures("invalid")} == set(INVALID_FIXTURE_ERRORS)


def test_every_valid_fixture_binds_a_fact_the_epb_manifest_actually_carries():
    """The fixtures are illustrative on the *candidate* side and real on the reference side.

    A map whose `canonical_id`s named nothing would still validate -- the schema constrains their
    grammar, not their existence, and deliberately so -- but it would be a fixture that could never
    be run, and task 2's manifest cross-check would have nothing honest to be tested against.
    """
    manifest = yaml.safe_load(
        (_wheel_inventory.REPO_ROOT / "reference/epb/contract/fact-manifest.yaml").read_text(
            encoding="utf-8"
        )
    )
    declared = {fact["canonical_id"] for fact in manifest["facts"]}
    for path in _yaml_fixtures("valid"):
        unknown = sorted(set(_load(path)["entries"]) - declared)
        assert unknown == [], f"{path.name} binds ids the EPB manifest does not carry: {unknown}"


def test_the_every_collection_fixture_covers_every_entity_collection():
    """Non-vacuity for the fixture whose whole job is breadth: a schema narrowed to ports by
    accident would validate a fixture that only ever bound ports."""
    graph = json.loads(GRAPH_SCHEMA_PATH.read_text(encoding="utf-8"))
    collections = set(graph["$defs"]["entities"]["required"])
    #: The manifest's `local_key` collection token is not the projection's collection name -- the
    #: join between the two is task 3's, and lives with the reference rather than here. This test
    #: needs only that all eight are present, so it compares counts of *distinct tokens*.
    tokens = {
        entry.split(":", 2)[2].split("/", 1)[0]
        for entry in _load(VALID_FIXTURE_DIR / "every-collection.yaml")["entries"]
    }
    assert len(tokens) == len(collections) == 8


# --------------------------------------------------------------------------
# A candidate key is the reader's key, referenced rather than restated.
# --------------------------------------------------------------------------


def test_the_candidate_key_refs_the_graph_schemas_own_key():
    """Pinned as a literal `$ref`, because the two rules being *one* rule is the whole claim.

    A schema that restated the pattern would pass every behavioural test below on the day it was
    written and drift the first time the reader's escaping changed.
    """
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["$defs"]["candidate_key"] == {
        "description": schema["$defs"]["candidate_key"]["description"],
        "$ref": "tag:tarandevich.org,2026:xavet:assessment:normalized-architecture-graph:v1"
        "#/$defs/key",
    }
    assert "pattern" not in schema["$defs"]["candidate_key"]


@pytest.mark.parametrize(
    "candidate_key",
    [
        "/Sut/Pkg[1]/EpbSwitchPos",  # a structural address, not an identity
        "/Sut/Pkg//EpbSwitchPos",  # an empty segment: two spellings of one key
        "Sut/Pkg/EpbSwitchPos",  # not rooted
        "/Sut/Pkg/EpbSwitchPos\n",  # `$` matches before a trailing newline in Python's `re`
        "",
    ],
)
def test_the_key_rule_is_the_graph_schemas_rule_in_both_directions(
    candidate_key, validator, graph_validator
):
    """Every value this schema refuses as a candidate key is refused by the graph schema as an
    entity key, and for the same keyword -- which is what makes the `$ref` above load-bearing rather
    than decorative. Driven through *both* validators so that a divergence in either direction
    fails: a map accepting a key no reader can emit binds nothing, and a map refusing one a reader
    does emit is unusable."""
    from_map = _arxml_doubles.all_errors(validator, _a_map(entries={A_FACT: candidate_key}))
    from_graph = _arxml_doubles.all_errors(
        graph_validator, {"entities": {"components": {candidate_key: {}}}}
    )
    assert {error.validator for error in from_map} == {"pattern"}
    assert "pattern" in {error.validator for error in from_graph}


# --------------------------------------------------------------------------
# What is deliberately *not* asserted, and where it went instead.
# --------------------------------------------------------------------------


def test_two_bindings_for_one_fact_are_unrepresentable():
    """The reason `entries` is keyed rather than an array of items, pinned so a later reader does
    not "fix" it into one.

    A YAML document that states one `canonical_id` twice does not load into two bindings that a
    schema could then reject -- it loads into one, last wins. That is not a gap: it is the ambiguity
    being *unrepresentable*, which is strictly stronger than being rejected, and it is why no
    `invalid/duplicate-canonical-id` fixture exists here. Under the array shape this document
    deliberately does not use, the same two lines would load into two items and `uniqueItems` would
    call them unique, because it compares whole items and these differ.
    """
    document = yaml.safe_load(
        f"schema_version: '1'\n"
        f"reference_id: epb\n"
        f"reference_version: 1.0.0\n"
        f"capability_id: architecture-graph-diff\n"
        f"entries:\n"
        f"  {A_FACT}: /Sut/Pkg/First\n"
        f"  {A_FACT}: /Sut/Pkg/Second\n"
    )

    assert document["entries"] == {A_FACT: "/Sut/Pkg/Second"}


def test_two_facts_bound_to_one_candidate_key_is_schema_valid(validator):
    """The converse ambiguity, and the proof that it is the *loader's* to catch.

    No JSON Schema keyword compares one member's value against another's, so this cannot be
    expressed in any shape of this document -- and asserting it here would be asserting something
    the schema never claimed. Task 2's loader refuses it; this test exists so that the day it does,
    nobody mistakes the schema for the thing that caught it. Same treatment
    `entities`/`duplicate_entities` disjointness gets in `normalized-architecture-graph`.
    """
    document = _a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/One"})

    assert _arxml_doubles.all_errors(validator, document) == []


def test_a_map_binding_nothing_validates(validator):
    """An empty map is a complete statement, not a broken one.

    Unlike a validation record naming no document -- which establishes nothing, and carries a floor
    for exactly that reason -- a map with no entries says that no selected fact is bound, and the
    comparator turns that into one missing-entity finding per fact. Refusing it here would replace a
    report an assessor can read with a crash they cannot.
    """
    assert _arxml_doubles.all_errors(validator, _a_map(entries={})) == []


def test_the_schema_does_not_narrow_canonical_ids_to_this_milestones_fact_kind(validator):
    """`canonical_id` is constrained by grammar, never by which capability happens to exist today.

    Which fact kinds a map may bind follows from its `capability_id` and the contract that declares
    it. A schema that hard-coded `architecture:arxml-graph-entity:` would be this repository's
    knowledge of one capability written into a document meant to outlive it -- and would have to be
    amended, with its `$id` moved, the first time a second oracle capability authored a map.
    """
    document = _a_map(
        capability_id="behavior-trace-diff",
        entries={"behavior:symbol:function/authored/Epb_Tick": "/Sut/Pkg/Epb_Tick"},
    )

    assert _arxml_doubles.all_errors(validator, document) == []


# --------------------------------------------------------------------------
# Declared in the same commit that adds it.
# --------------------------------------------------------------------------


def test_the_schema_and_its_fixtures_are_declared_in_the_arxml_delta_sets():
    """Declared in the *arxml* deltas rather than added to the assessment inventories several
    milestone acceptance suites assert exact counts against -- `EXPECTED_SCHEMA_FILES` is a claim
    pinned at sixteen, and a seventeenth member there would fail six suites that have nothing to do
    with this milestone."""
    assert SCHEMA_NAME in _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    assert SCHEMA_NAME not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    for path in sorted(FIXTURE_DIR.rglob("*.yaml")):
        relative = path.relative_to(ASSESSMENT_DIR).as_posix()
        assert relative in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        assert relative not in _wheel_inventory.EXPECTED_FIXTURE_FILES


def test_the_declared_fixture_set_names_no_file_that_is_not_there():
    """The other direction of the same claim: a fixture renamed without its declaration moving
    leaves a set member pointing at nothing, which a subset assertion cannot see."""
    declared = {
        path
        for path in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if path.startswith("fixtures/identity-map/")
    }
    on_disk = {
        path.relative_to(ASSESSMENT_DIR).as_posix() for path in sorted(FIXTURE_DIR.rglob("*.yaml"))
    }
    assert declared == on_disk
