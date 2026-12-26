"""The `compare` package's map loader.

Task 1 committed the identity map's *schema* and stopped there. What a schema can say about a map it
now says, and two things it can never say are asserted here instead, because this module is their
only possible home:

* **Two facts bound to one candidate key.** No JSON Schema keyword compares one member's value
  against another's, so `{factA: /Sut/One, factB: /Sut/One}` validates -- Task 1's
  `test_two_facts_bound_to_one_candidate_key_is_schema_valid` proves it on purpose, so that nobody
  mistakes the schema for the thing that catches it. The reverse lookup a comparison needs is not a
  *function* under such a map: a candidate key would answer to two identities, and a finding would
  cite whichever the loader happened to build last. The loader refuses it, named.
* **A `canonical_id` the contract's manifest does not carry.** That is a cross-document question,
  and JSON Schema validates one document. It is deliberately **not** a refusal: an unbindable fact
  is an *assessability* condition an assessor must be told about, which Task 6 turns into an
  `unmapped-canonical-id` finding, so this module reports it as data rather than raising over it.

The split between the two is the whole shape of this module. A refusal says the map is unusable --
it was authored for another capability, or it is not a map at all -- and the comparison never starts.
A reported condition says the map is usable and *says something an assessor needs to read*, and the
comparison proceeds to say it. Collapsing either into the other would either hide a finding behind a
crash or let a broken input produce an artifact that looks like an assessment.

Everything here is reference-neutral: the capability being run arrives as an argument, the manifest
arrives as an already-loaded document, and no EPB identifier is spelled in the module. The EPB
manifest is read *by these tests* -- the loader is only meaningful against a contract that carries
the facts a map binds, and an invented manifest would let a real drift pass unnoticed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment.compare import identity
from tools.assessment.tests import _compare_doubles, _wheel_inventory

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "identity-map"
MANIFEST_PATH = _wheel_inventory.REPO_ROOT / "reference/epb/contract/fact-manifest.yaml"

#: The capability the EPB contract declares for this comparison, and the one every committed map
#: fixture is authored against.
CAPABILITY = "architecture-graph-diff"

#: Two real facts from the EPB manifest. Real rather than invented for the reason Task 1's suite
#: gives: a map is only meaningful against a contract that carries the fact, and an invented id
#: would let a narrowing of the grammar -- or of the manifest -- pass unnoticed.
A_FACT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbSwitchPos"
ANOTHER_FACT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbActrDiagRaw"

#: A grammatically well-formed `canonical_id` the EPB manifest deliberately does not carry.
AN_ABSENT_FACT = "architecture:arxml-graph-entity:port/authored/NoSuchPortAnywhere"


def _a_map(**overrides):
    """A minimal, schema-valid map document, with `overrides` applied.

    Built here rather than read from a fixture, for the reason Task 1's suite builds its own: every
    document below is either schema-valid-but-wrong -- which is exactly what this module refuses, and
    therefore must never be committed as a conformance fixture -- or a mutation proving a rule is not
    vacuous.
    """
    document = {
        "schema_version": "1",
        "reference_id": "epb",
        "reference_version": "1.0.0",
        "capability_id": CAPABILITY,
        "entries": {A_FACT: "/Sut/Pkg/EpbSwitchPos"},
    }
    document.update(overrides)
    return document


@pytest.fixture(scope="module")
def manifest():
    """The EPB contract's fact manifest, already loaded -- the shape the check takes.

    Loaded by the *test*, never by the module under test: `manifest_conformance.py` established that
    boundary for this repository, and a loader that opened a reference file itself would be holding
    knowledge of where a reference lives.
    """
    return yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))


def _valid_fixtures():
    return sorted((FIXTURE_DIR / "valid").glob("*.yaml"))


# --------------------------------------------------------------------------
# Loading: a map becomes a lookup in both directions.
# --------------------------------------------------------------------------


def test_a_map_loads_into_a_lookup_in_both_directions():
    """Both directions, because both are used and neither is derivable at the point of use.

    The expected side asks "what key should this fact's entity carry?" and the candidate side asks
    "which fact, if any, is this key?" -- the second is what makes an unmatched candidate entity
    *unexpected* rather than invisible. Scanning one direction to answer the other would be a linear
    search per entity over a map with one entry per selected fact.
    """
    loaded = identity.build_identity_map(
        _a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/Two"}),
        capability_id=CAPABILITY,
    )

    assert loaded.candidate_key_for(A_FACT) == "/Sut/Pkg/One"
    assert loaded.candidate_key_for(ANOTHER_FACT) == "/Sut/Pkg/Two"
    assert loaded.canonical_id_for("/Sut/Pkg/One") == A_FACT
    assert loaded.canonical_id_for("/Sut/Pkg/Two") == ANOTHER_FACT
    assert loaded.canonical_ids == (ANOTHER_FACT, A_FACT)
    assert loaded.candidate_keys == ("/Sut/Pkg/One", "/Sut/Pkg/Two")


def test_an_unbound_identity_answers_none_in_either_direction():
    """A partial map is legal (Task 1's `deliberately-partial.yaml` commits one), so "not bound" is
    an ordinary answer rather than an error. Reporting it is what the comparator exists for: an
    unbound fact is a missing entity and an unbound candidate key an unexpected one."""
    loaded = identity.build_identity_map(_a_map(), capability_id=CAPABILITY)

    assert loaded.candidate_key_for(ANOTHER_FACT) is None
    assert loaded.canonical_id_for("/Sut/Pkg/Unbound") is None


def test_a_map_binding_nothing_loads():
    """An empty map is a complete statement, and the schema admits one on purpose. A loader that
    refused it would replace one finding per selected fact with a crash."""
    loaded = identity.build_identity_map(_a_map(entries={}), capability_id=CAPABILITY)

    assert loaded.canonical_ids == ()
    assert loaded.candidate_keys == ()


def test_the_loaded_map_carries_the_contract_identity_it_was_authored_against():
    """`reference_id`/`reference_version` travel with the lookup rather than being dropped at the
    door: what a comparison compares against is a *frozen* reference, and the artifact it produces
    has to be able to say which one."""
    loaded = identity.build_identity_map(_a_map(), capability_id=CAPABILITY)

    assert loaded.reference_id == "epb"
    assert loaded.reference_version == "1.0.0"
    assert loaded.capability_id == CAPABILITY


def test_the_lookups_cannot_be_written_through():
    """A loaded map is an input, and an input a consumer can edit is an input two consumers can
    disagree about. Frozen the way `canonical.py`'s projections are."""
    loaded = identity.build_identity_map(_a_map(), capability_id=CAPABILITY)

    with pytest.raises(TypeError):
        loaded.entries[ANOTHER_FACT] = "/Sut/Pkg/Smuggled"


# --------------------------------------------------------------------------
# The refusals, each with its own named reason.
# --------------------------------------------------------------------------


def test_the_loader_refuses_a_map_authored_for_another_capability():
    """A contract may declare several oracle capabilities over different fact kinds, and a map is
    meaningful only for the one whose comparison consumes it. Running an
    `architecture-graph-diff` comparison against a map authored for another capability would compare
    identities nobody bound for it -- silently, and with a perfectly schema-valid input."""
    with pytest.raises(identity.IdentityMapError) as raised:
        identity.build_identity_map(
            _a_map(capability_id="requirements-trace-diff"), capability_id=CAPABILITY
        )

    assert raised.value.reason == identity.REASON_CAPABILITY_MISMATCH
    assert "requirements-trace-diff" in str(raised.value)
    assert CAPABILITY in str(raised.value)


def test_the_loader_refuses_two_facts_bound_to_one_candidate_key():
    """The invariant Task 1's schema cannot express in any shape, and this module's own.

    Under such a map the reverse lookup is not a function: one candidate key answers to two
    identities, so an unmatched candidate entity would be attributed to whichever binding the loader
    built last, and a finding would cite an identity the assessor never bound to it. The same
    treatment `entities`/`duplicate_entities` disjointness gets from the reader -- unrepresentable
    where a schema can manage it, asserted procedurally where it cannot.
    """
    with pytest.raises(identity.IdentityMapError) as raised:
        identity.build_identity_map(
            _a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/One"}),
            capability_id=CAPABILITY,
        )

    assert raised.value.reason == identity.REASON_CANDIDATE_KEY_BOUND_TWICE
    message = str(raised.value)
    assert "/Sut/Pkg/One" in message
    # Both facts, not just the one that arrived second: an assessor fixes this by choosing between
    # them, and a message naming one of the two hides half of the choice.
    assert A_FACT in message
    assert ANOTHER_FACT in message


def test_the_duplicate_candidate_key_refusal_does_not_depend_on_entry_order():
    """The order two colliding entries happen to be written in is not part of the condition, and a
    check keyed on "the one seen second" would report a different fact for the same map depending on
    how it was serialized."""
    forwards = _a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/One"})
    backwards = _a_map(entries={ANOTHER_FACT: "/Sut/Pkg/One", A_FACT: "/Sut/Pkg/One"})

    messages = []
    for document in (forwards, backwards):
        with pytest.raises(identity.IdentityMapError) as raised:
            identity.build_identity_map(document, capability_id=CAPABILITY)
        messages.append(str(raised.value))

    assert messages[0] == messages[1]


def test_the_loader_refuses_a_document_the_committed_schema_rejects():
    """Validated before anything is read out of it, and against the *committed* schema rather than
    against a shape restated here: a loader that trusted its input would turn a typo into an
    attribute error somewhere downstream, and one carrying its own idea of the shape would be a
    second spelling of a committed contract."""
    document = _a_map()
    del document["capability_id"]

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.build_identity_map(document, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_SCHEMA_INVALID
    assert "capability_id" in str(raised.value)


def test_a_schema_invalid_map_is_refused_before_its_capability_is_checked():
    """Order matters where both conditions hold: a document with no `capability_id` at all cannot be
    said to have been authored for the wrong capability, and reporting it that way would send an
    assessor looking for a value that is not there."""
    document = _a_map()
    del document["capability_id"]

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.build_identity_map(document, capability_id="something-else")

    assert raised.value.reason == identity.REASON_MAP_SCHEMA_INVALID


def test_the_loader_refuses_a_document_that_is_not_a_mapping():
    """A YAML file holding a list, a scalar or nothing at all is refused as what it is. The schema
    would refuse it too, but with `type` at the root -- a message about a keyword rather than about
    a file, for the one input an assessor is most likely to have mis-selected."""
    for document in ([], "entries", None, 3):
        with pytest.raises(identity.IdentityMapError) as raised:
            identity.build_identity_map(document, capability_id=CAPABILITY)
        assert raised.value.reason == identity.REASON_MAP_NOT_A_MAPPING


def test_every_refusal_reason_is_in_the_closed_set_and_every_member_is_reachable():
    """The closed-set-pinned-against-its-code pattern M3B-1b's defect vocabulary established.

    Both directions: a reason the class would accept but nothing raises is a member nobody can ever
    see, and a reason nothing declares is one a caller cannot switch on.
    """
    assert identity.IdentityMapError.REFUSAL_REASONS == identity.IDENTITY_MAP_REFUSAL_REASONS
    declared = {
        value
        for name, value in vars(identity).items()
        if name.startswith("REASON_") and isinstance(value, str)
    }
    assert declared == set(identity.IDENTITY_MAP_REFUSAL_REASONS)


def test_an_unknown_refusal_reason_cannot_be_carried():
    """Non-vacuity for the closed set: without the check, the set would be a comment."""
    with pytest.raises(ValueError):
        raise identity.IdentityMapError("map-smells-wrong", "invented on the spot")


# --------------------------------------------------------------------------
# Non-vacuity: the refusals are conditional, not unconditional.
# --------------------------------------------------------------------------


def test_a_map_that_violates_nothing_loads_cleanly():
    """The counterpart every refusal above needs. A loader that raised on everything would satisfy
    each of them and be useless, and this is the assertion that notices."""
    loaded = identity.build_identity_map(
        _a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/Two"}),
        capability_id=CAPABILITY,
    )

    assert len(loaded.entries) == 2


@pytest.mark.parametrize("path", _valid_fixtures(), ids=lambda path: path.stem)
def test_every_committed_valid_fixture_loads(path):
    """The fixtures Task 1 committed are inputs this loader must accept, not merely documents that
    validate. The two claims come apart exactly where this module adds a rule the schema has not
    got -- so a fixture that later grew a duplicate candidate key would fail *here*, where its
    schema suite would still pass it."""
    loaded = identity.read_identity_map(path, capability_id=CAPABILITY)

    assert loaded.capability_id == CAPABILITY
    assert len(loaded.entries) == len(loaded.candidate_keys)


# --------------------------------------------------------------------------
# Reading one from disk.
# --------------------------------------------------------------------------


def test_a_map_is_read_from_disk_through_the_same_checks(tmp_path):
    """`read_identity_map` is `build_identity_map` plus a file, deliberately: a second code path for
    the on-disk case is a second place a rule can be forgotten."""
    path = tmp_path / "map.yaml"
    path.write_text(
        yaml.safe_dump(_a_map(entries={A_FACT: "/Sut/Pkg/One", ANOTHER_FACT: "/Sut/Pkg/One"})),
        encoding="utf-8",
    )

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(path, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_CANDIDATE_KEY_BOUND_TWICE


def test_an_unreadable_map_is_refused_by_name(tmp_path):
    """Named by its own name and nothing more, exactly as `record.read_record` refuses one: an
    `OSError`'s text carries the absolute path it failed on, and this message travels into console
    output."""
    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(tmp_path / "absent.yaml", capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_UNREADABLE
    assert "absent.yaml" in str(raised.value)
    assert str(tmp_path) not in str(raised.value)


def test_a_map_that_is_not_yaml_is_refused(tmp_path):
    path = tmp_path / "map.yaml"
    path.write_text("entries: [unbalanced\n", encoding="utf-8")

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(path, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_NOT_YAML


def test_a_map_nested_past_the_recursion_limit_is_refused(tmp_path):
    """`RecursionError`, not a `YAMLError` -- and this reader's contract is `IdentityMapError` and
    nothing else. Not on the CLI path (`comparison._read_document` reads the map the verb is given),
    which is exactly why it needs its own driver: a public reader whose only proof of a refusal runs
    through another module's copy of it is a refusal nobody checked."""
    path = tmp_path / "map.yaml"
    path.write_text(_compare_doubles.NESTED_PAST_THE_RECURSION_LIMIT, encoding="utf-8")

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(path, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_NOT_YAML


def test_a_map_built_out_of_yaml_aliases_is_refused(tmp_path):
    """The bound the byte cap and the depth catch both miss.

    An alias bomb parses instantly -- PyYAML shares the aliased node -- into a DAG that `_validate`
    then walks as a tree, so a 540-byte map cost 4.08 s through this very reader and each added line
    multiplied that by ten. `reading._AliasFreeLoader` refuses the alias at the parse instead, which
    is why the reason is this reader's existing `not_yaml` one rather than a new term. Twelve levels
    here: if the refusal ever regresses, this does not fail, it never returns.
    """
    path = tmp_path / "map.yaml"
    path.write_text(_compare_doubles.ALIAS_FAN_OUT_BOMB, encoding="utf-8")

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(path, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_NOT_YAML


def test_reading_a_map_never_executes_its_content(tmp_path):
    """`yaml.safe_load`, like every other loader in this package: an identity map can arrive from
    the party being assessed alongside the export it describes (SUT-controlled content is never
    executed)."""
    path = tmp_path / "map.yaml"
    path.write_text("!!python/object/apply:os.system ['true']\n", encoding="utf-8")

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.read_identity_map(path, capability_id=CAPABILITY)

    assert raised.value.reason == identity.REASON_MAP_NOT_YAML


# --------------------------------------------------------------------------
# The map-side check: a `canonical_id` the manifest does not carry.
# --------------------------------------------------------------------------


def test_a_canonical_id_the_manifest_does_not_carry_is_named(manifest):
    """The `unmapped-canonical-id` condition, from the map joined with the manifest.

    Named rather than counted: a required fact that cannot be assessed is an *assessability*
    statement an assessor acts on, and "one entry is unknown" is not something anybody can act on.
    """
    loaded = identity.build_identity_map(
        _a_map(entries={A_FACT: "/Sut/Pkg/One", AN_ABSENT_FACT: "/Sut/Pkg/Two"}),
        capability_id=CAPABILITY,
    )

    assert identity.unmapped_canonical_ids(loaded, manifest) == (AN_ABSENT_FACT,)


def test_the_check_really_reads_the_manifest(manifest):
    """Non-vacuity, in the one form that matters here: the *same* map is clean against a manifest
    that carries the id and dirty against one that does not. A check that returned every entry, or
    none, would pass exactly one of these two assertions."""
    loaded = identity.build_identity_map(
        _a_map(entries={AN_ABSENT_FACT: "/Sut/Pkg/Two"}), capability_id=CAPABILITY
    )
    widened = {
        "reference_id": manifest["reference_id"],
        "version": manifest["version"],
        "facts": manifest["facts"] + [{"canonical_id": AN_ABSENT_FACT}],
    }

    assert identity.unmapped_canonical_ids(loaded, manifest) == (AN_ABSENT_FACT,)
    assert identity.unmapped_canonical_ids(loaded, widened) == ()


def test_a_map_whose_every_entry_is_a_real_fact_reports_nothing(manifest):
    """The silence half. Every committed `valid/` fixture binds only real EPB facts -- Task 1's
    suite asserts that of the documents, and this asserts it of the loader that consumes them."""
    for path in _valid_fixtures():
        loaded = identity.read_identity_map(path, capability_id=CAPABILITY)
        assert identity.unmapped_canonical_ids(loaded, manifest) == ()


def test_an_unmapped_canonical_id_is_reported_rather_than_refused(manifest):
    """The split this module is shaped around, pinned so a later change does not "tidy" it into one
    behaviour: the map still *loads*, because it is a usable map that says something wrong, and the
    comparison proceeds so that the assessor is told. Task 6 turns this into the one finding kind in
    the `assessability` category rather than the `artifact` one."""
    loaded = identity.build_identity_map(
        _a_map(entries={AN_ABSENT_FACT: "/Sut/Pkg/Two"}), capability_id=CAPABILITY
    )

    assert loaded.candidate_key_for(AN_ABSENT_FACT) == "/Sut/Pkg/Two"
    assert identity.unmapped_canonical_ids(loaded, manifest) == (AN_ABSENT_FACT,)


def test_several_unknown_ids_come_back_sorted(manifest):
    """Deterministic output from an unordered input, for the reason every artifact in this milestone
    is byte-stable: two runs over one map must produce one finding set, in one order."""
    absent_ids = [
        "architecture:arxml-graph-entity:port/authored/Zzz",
        "architecture:arxml-graph-entity:port/authored/Aaa",
        "architecture:arxml-graph-entity:port/authored/Mmm",
    ]
    loaded = identity.build_identity_map(
        _a_map(entries={fact: f"/Sut/Pkg/{index}" for index, fact in enumerate(absent_ids)}),
        capability_id=CAPABILITY,
    )

    assert identity.unmapped_canonical_ids(loaded, manifest) == tuple(sorted(absent_ids))


def test_the_check_refuses_a_manifest_that_is_not_one():
    """A caller handing over the wrong document gets a refusal rather than "every id is unknown" --
    which is what a missing `facts` key would silently produce, and which reads exactly like a real
    finding set."""
    loaded = identity.build_identity_map(_a_map(), capability_id=CAPABILITY)

    with pytest.raises(identity.IdentityMapError) as raised:
        identity.unmapped_canonical_ids(loaded, {"reference_id": "epb"})

    assert raised.value.reason == identity.REASON_MANIFEST_NOT_A_MANIFEST


# --------------------------------------------------------------------------
# Packaging.
# --------------------------------------------------------------------------


def test_the_loader_is_declared_in_the_delta_sets():
    """A module in the package and in neither set travels in no wheel; one in a set and not on disk
    makes the packaging guard assert about a file nobody ships. `test_packaging.py` states the third
    half of it -- that the built wheel's `compare/` members are *exactly* these."""
    assert "tools/assessment/compare/identity.py" in _wheel_inventory.REQUIRED_MODULES
    assert "tools/assessment/compare/identity.py" in _wheel_inventory.EXPECTED_COMPARE_MODULES
    assert (
        "tools/assessment/compare/__init__.py" in _wheel_inventory.EXPECTED_COMPARE_PACKAGE_MARKERS
    )
    assert "tools/assessment/compare/__init__.py" not in _wheel_inventory.EXPECTED_COMPARE_MODULES
