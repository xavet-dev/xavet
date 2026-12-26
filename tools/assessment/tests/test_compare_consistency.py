"""Candidate-side consistency -- the conditions no expected side can show.

Everything in Task 4 is a statement about *two* documents. These are statements about **one**. A
`*_key` naming a key nothing in the document defines is a defect whether or not a reference project
exists, whether or not the map binds anything, and whether or not the entity holding it matched: the
graph schema's `nullable_key` says so in as many words -- "a `*-REF` is resolved to the key it names
whether or not that key exists -- a dangling reference is data, and exactly the kind of defect M3B-2
exists to report". M3B-1b's reader therefore emits such a key deliberately rather than refusing it,
and this module is the thing that was supposed to notice.

Reading it off the *difference* instead would be wrong in a way that is easy to miss and hard to
undo. A dangling reference in the candidate translates to the unmapped value on the candidate side,
and whether that surfaces at all then depends on what the **expected** side happens to hold in the
same field -- so the roadmap's "invalid reference" seeded defect would be reported as an
`unmapped-reference-target` against a matched pair, silently dropped where both sides are unmapped,
and invisible entirely where the entity holding it matched nothing. Hence the signature the first
test below leans on: :func:`consistency.reference_issues` takes the candidate projection and
**nothing else**. There is no expected side for it to be influenced by.

Three rules here are decisions rather than mechanics, and each has a test whose only job is to keep
it from being quietly reversed:

* **A key resolving only into `duplicate_entities` is `ambiguous-reference`, never
  `dangling-reference`.** The document *does* declare it; what it does not do is say which of the
  two declarations was meant. Calling that dangling would send an assessor looking for a missing
  element that is right there in the file, twice.
* **`identity-collision` is a condition of the document, not of the map.** It comes from the
  candidate joined with the map -- a bound `canonical_id` whose candidate key landed in
  `duplicate_entities` -- and it is the roadmap's "identity mismatch" seeded defect. Task 1 made the
  malformed-*map* version unrepresentable and Task 2's loader refuses the other half, so a collision
  reaching here is always the document's.
* **A collision suppresses the missing-entity report for the same `canonical_id`.** The collided key
  is by construction absent from `entities`, so the difference necessarily also calls the fact
  missing. Emitting both would describe one condition twice and would break Task 8's "and no others"
  assertion, which is the assertion that makes the seeded fixtures worth having.
"""

from __future__ import annotations

import inspect

import pytest

from tools.assessment.compare import consistency, diff
from tools.assessment.tests import _compare_doubles, _wheel_inventory

REPO_ROOT = _wheel_inventory.REPO_ROOT
CAPABILITY = "architecture-graph-diff"

#: The same small world Task 4's suite compares, and literally the same one: the `canonical_id`s,
#: the collection each belongs in, the empty collection skeleton and the model are
#: `_compare_doubles`'. Two suites had spelled all four, and a model maintained twice is a model
#: that drifts by one field.
COMPONENT = _compare_doubles.COMPONENT
PORT = _compare_doubles.PORT
OTHER_PORT = _compare_doubles.OTHER_PORT
INTERFACE = _compare_doubles.INTERFACE
DATA_TYPE = _compare_doubles.DATA_TYPE
COMPU_METHOD = _compare_doubles.COMPU_METHOD
CONNECTOR = _compare_doubles.CONNECTOR
RUNNABLE = _compare_doubles.RUNNABLE
EVENT = _compare_doubles.EVENT

COLLECTIONS = _compare_doubles.COLLECTION_OF
EMPTY_COLLECTIONS = _compare_doubles.EMPTY_COLLECTIONS

#: Every modelled entity's candidate key. `CANDIDATE_KEYS`, which is what the other three comparison
#: suites call theirs -- it was `KEYS` here alone, and one name for one thing is the whole argument
#: of the module it now shares its model with. This world has no second interface: the two ports
#: point at the one there is, which `graph_records` reads off the key space it is handed.
CANDIDATE_KEYS = {
    COMPONENT: "/Sut/Pkg/Epb",
    PORT: "/Sut/Pkg/Epb/EpbSwitchPos",
    OTHER_PORT: "/Sut/Pkg/Epb/EpbActrDiagRaw",
    INTERFACE: "/Sut/Pkg/If/EpbSwitchPosIf",
    DATA_TYPE: "/Sut/Pkg/Types/EpbSwitchPosSt",
    COMPU_METHOD: "/Sut/Pkg/Cm/EpbSwitchPosSt",
    CONNECTOR: "/Sut/Pkg/Comp/EpbSwitchPosConn",
    RUNNABLE: "/Sut/Pkg/Epb/Bhv/EpbMain",
    EVENT: "/Sut/Pkg/Epb/Bhv/EpbMainTimer",
}

#: The expected key space, so the suppression tests can build a real difference. It shares no
#: segment with the candidate space, exactly as Task 4's does -- a comparison that passed because
#: the two spaces happened to coincide would prove nothing about either.
EXPECTED_KEYS = {canonical_id: f"/Ref{key}" for canonical_id, key in CANDIDATE_KEYS.items()}

#: A `UNIT-REF` target. The reader models no `units` collection, so a resolved unit key names an
#: entity in `unknown_entities` -- which is the ordinary shape of a perfectly healthy reference into
#: content the reader does not interpret, and the reason `unknown_entities` counts as *defined*.
UNIT_KEY = "/Sut/Pkg/Units/Percent"

#: A key no collection of the fixture below declares. Shaped like a real key on purpose: a dangling
#: reference is *well-formed*, which is what makes it data rather than a parse error.
ABSENT_KEY = "/Sut/Pkg/If/NoSuchInterface"

#: Every reference-bearing position, as `(collection, field path)`. Derived nowhere: this is the
#: **expectation** against which the module's own derivation from `diff.RECORD_SHAPES` is checked,
#: so it is written out by hand deliberately and exactly once, here rather than in the module.
POSITIONS = (
    ("components", "ports"),
    ("ports", "interface_key"),
    ("ports", "owner_key"),
    ("interfaces", "data_elements[].type_key"),
    ("data_types", "compu_method_key"),
    ("data_types", "unit_key"),
    ("connectors", "endpoints[].component_key"),
    ("connectors", "endpoints[].port_key"),
    ("runnables", "owner_key"),
    ("events", "runnable_key"),
    ("events", "owner_key"),
)

#: Which entity of the fixture world holds each position, so a test can point one of them at a key
#: the document does not define without knowing the fixture's shape.
HOLDERS = {
    ("components", "ports"): COMPONENT,
    ("ports", "interface_key"): PORT,
    ("ports", "owner_key"): PORT,
    ("interfaces", "data_elements[].type_key"): INTERFACE,
    ("data_types", "compu_method_key"): DATA_TYPE,
    ("data_types", "unit_key"): DATA_TYPE,
    ("connectors", "endpoints[].component_key"): CONNECTOR,
    ("connectors", "endpoints[].port_key"): CONNECTOR,
    ("runnables", "owner_key"): RUNNABLE,
    ("events", "runnable_key"): EVENT,
    ("events", "owner_key"): EVENT,
}


# --------------------------------------------------------------------------
# Builders. The model is written once, parameterized by the key space it is
# written in, so "one model in two identifier spaces" is a property of the
# fixture rather than a hand-maintained coincidence.
# --------------------------------------------------------------------------


def _records(keys=None):
    """One internally consistent model: every reference in it resolves.

    This world's `unit_key` is a real one -- the `UNIT-REF` target in `unknown_entities` -- because
    the rule this suite exists to pin is that a reference into an entity the reader does not model
    still *resolves*, and a `None` there would exercise nothing. Two enum literals rather than three
    for the same reason Task 4's has three: the count is content, and neither suite should be able
    to change the other's by editing its own.
    """
    return _compare_doubles.graph_records(
        CANDIDATE_KEYS if keys is None else keys,
        unit_key=UNIT_KEY,
        enum_literals=("Released", "Applied"),
    )


def _unknown_entity(short_name):
    return {
        "short_name": short_name,
        "tag": "{http://autosar.org/schema/r4.0}UNIT",
        "path": "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/ELEMENTS[1]/UNIT[1]",
        "location": {"line": 12, "column": 4},
    }


def _candidate(records=None, unknown=None, duplicates=(), drop=()):
    """A candidate projection in the committed shape.

    `drop` removes an entity from `entities` **without** touching the references that name it, which
    is exactly how a real dangling reference arises: the reference survives its target.
    """
    records = _records() if records is None else records
    collections = {name: {} for name in EMPTY_COLLECTIONS}
    for canonical_id, record in records.items():
        if canonical_id in drop:
            continue
        collections[COLLECTIONS[canonical_id]][CANDIDATE_KEYS[canonical_id]] = record
    unknown_entities = {UNIT_KEY: _unknown_entity("Percent")}
    unknown_entities.update(unknown or {})
    return {
        "schema_version": "1",
        "entities": collections,
        "unknown_entities": unknown_entities,
        "duplicate_entities": list(duplicates),
        "defects": [],
    }


def _point_at(records, position, target):
    """`records` with the entity holding `position` pointed at `target`.

    One writer for all eleven positions rather than one per kind: the point of the parameterized
    suite below is that no position is exercised by a different piece of code than the others, since
    a position exercised by nothing is precisely the failure mode being defended against.
    """
    collection, path = position
    canonical_id = HOLDERS[position]
    record = dict(records[canonical_id])
    if "[]." in path:
        name, field = path.split("[].", 1)
        members = [dict(member) for member in record[name]]
        members[0][field] = target
        record[name] = members
    else:
        spec = next(one for one in diff.RECORD_SHAPES[collection] if one.name == path)
        if spec.kind == diff.KIND_KEY_LIST:
            record[path] = [target] + list(record[path][1:])
        else:
            record[path] = target
    return {**records, canonical_id: record}


def _identity_map(bindings=None):
    return _compare_doubles.identity_map(
        CANDIDATE_KEYS if bindings is None else bindings, capability_id=CAPABILITY
    )


def _duplicate_group(key, collection, record):
    """A colliding key with two occurrences, which is the minimum `duplicate_group` admits.

    `_compare_doubles.duplicate_group` under this suite's own three positional arguments. The
    sibling suite's builder had an incompatible signature for the same fixture -- keyword
    `collections` and `occurrences`, no record and no provenance -- so the two could not be read
    against each other; there is one builder now and this is its shape here.
    """
    return _compare_doubles.duplicate_group(
        key, collections=(collection,), record=record, with_provenance=True
    )


def _expected_projection(records=None):
    """The expected side, needed only by the two suppression tests -- a difference has to exist
    before anything can be suppressed from it."""
    return _compare_doubles.expected_projection(
        _records(EXPECTED_KEYS) if records is None else records,
        expected_keys=EXPECTED_KEYS,
        capability_id=CAPABILITY,
    )


def _reasons(issues):
    return {(issue.field, issue.target_key, issue.reason) for issue in issues}


# --------------------------------------------------------------------------
# The candidate alone.
# --------------------------------------------------------------------------


def test_a_dangling_reference_is_detected_from_the_candidate_projection_alone():
    """No expected side, no map -- and the signature is what says so.

    :func:`consistency.reference_issues` takes one argument. That is a stronger statement than a test
    passing `None` for a second one, because it makes "this check consulted the expected side"
    unwritable rather than merely untrue today.
    """
    records = _point_at(_records(), ("ports", "interface_key"), ABSENT_KEY)
    issues = consistency.reference_issues(_candidate(records=records))

    assert len(issues) == 1
    issue = issues[0]
    assert issue.reason == consistency.REASON_DANGLING_REFERENCE
    assert issue.candidate_key == CANDIDATE_KEYS[PORT]
    assert issue.collection == "ports"
    assert issue.field == "interface_key"
    assert issue.target_key == ABSENT_KEY


def test_a_reference_surviving_its_target_is_dangling():
    """The way one actually arises: the entity is deleted and the `*-REF` naming it is not.

    Deliberately *not* written by pointing a field at an invented key -- a check could pass that and
    still miss the real case, where the dangling key is one the document itself once defined.
    """
    issues = consistency.reference_issues(_candidate(drop=(COMPU_METHOD,)))
    assert _reasons(issues) == {
        ("compu_method_key", CANDIDATE_KEYS[COMPU_METHOD], consistency.REASON_DANGLING_REFERENCE)
    }


@pytest.mark.parametrize("position", POSITIONS, ids=lambda position: f"{position[0]}.{position[1]}")
def test_every_reference_bearing_position_reports_a_dangling_target(position):
    """One case per position the record shapes declare, `component_fields.ports` included.

    The graph schema's own description of `ports` says a consumer "checks both places, and finding
    the key in neither is itself a defect worth reporting" -- so a check covering the scalar and
    record-list positions and skipping the key list would leave a defect the schema names out loud
    unreported. This is the checkbox the plan's own field list originally missed.
    """
    collection, path = position
    records = _point_at(_records(), position, ABSENT_KEY)
    issues = consistency.reference_issues(_candidate(records=records))

    assert _reasons(issues) == {(path, ABSENT_KEY, consistency.REASON_DANGLING_REFERENCE)}
    assert issues[0].collection == collection
    assert issues[0].candidate_key == CANDIDATE_KEYS[HOLDERS[position]]


def test_the_covered_positions_are_exactly_those_the_record_shapes_declare():
    """The coverage list is *derived* from `diff.RECORD_SHAPES`, and this is what pins the
    derivation.

    Task 4's `test_the_record_shape_table_matches_the_committed_schema` already ties that table to
    the committed graph schema, so a reference-bearing field added to the model reaches this check
    without anyone editing a list -- which is the whole reason the module carries none. The eleven
    pairs are written out **here**, in the test, because an expectation that derives itself the same
    way the implementation does asserts nothing.
    """
    derived = tuple(
        (collection, path)
        for collection in diff.RECORD_SHAPES
        for path in consistency.REFERENCE_POSITIONS[collection]
    )
    assert derived == POSITIONS


def test_a_field_holding_no_reference_is_not_scanned():
    """Non-vacuity for the derivation: a value field pointed at a nonexistent key says nothing.

    `enum_literals` is the sharpest case -- a list of strings in a record whose sibling fields are
    keys -- so a scanner keying off "list of strings" rather than off the record shape would report
    every texttable literal in the document as a dangling reference.
    """
    records = dict(_records())
    records[COMPU_METHOD] = dict(records[COMPU_METHOD], enum_literals=[ABSENT_KEY, "Applied"])
    assert consistency.reference_issues(_candidate(records=records)) == ()


def test_a_key_naming_an_unknown_entity_is_not_dangling():
    """`unknown_entities` is still the document declaring something at that key.

    The reader records what it cannot model rather than discarding it, so a reference into it names
    an element that genuinely exists -- which is the ordinary fate of every `UNIT-REF`, since there
    is no `units` collection. Whether the two sides can be compared as identities is the difference's
    business, and it is emphatically not this check's.
    """
    unknown = {ABSENT_KEY: _unknown_entity("NoSuchInterface")}
    records = _point_at(_records(), ("ports", "interface_key"), ABSENT_KEY)
    assert consistency.reference_issues(_candidate(records=records, unknown=unknown)) == ()


def test_a_null_reference_is_not_a_dangling_one():
    """`null` means the document names no reference here, never that one failed to resolve.

    The graph schema's `nullable_key` says exactly that, and confusing the two would fire a finding
    against every optional binding a candidate legitimately leaves unbound -- of which this fixture's
    own interface carries one.
    """
    records = dict(_records())
    records[PORT] = dict(records[PORT], interface_key=None)
    assert consistency.reference_issues(_candidate(records=records)) == ()


def test_one_key_named_twice_is_reported_once():
    """A repeated dangling key is one condition, not two.

    The graph schema's `key_list` is deliberately not `uniqueItems`, so a candidate naming one key
    twice is admissible input; saying "this key does not exist" once per occurrence would describe
    one thing twice and inflate the count Task 8's "and no others" fixtures depend on.
    """
    records = dict(_records())
    records[COMPONENT] = dict(records[COMPONENT], ports=[ABSENT_KEY, ABSENT_KEY])
    issues = consistency.reference_issues(_candidate(records=records))
    assert len(issues) == 1
    assert issues[0].target_key == ABSENT_KEY


# --------------------------------------------------------------------------
# Declared, but uncomparable.
# --------------------------------------------------------------------------


def test_a_key_resolving_only_into_duplicate_entities_is_ambiguous_not_dangling():
    """The distinction the plan settled: the key *is* declared, just not usably.

    Reported as `ambiguous-reference` because "dangling" would send an assessor hunting for an
    element that is in the file twice. Both halves are asserted -- the reason it is, and the reason
    it is not -- since a module emitting one reason for everything would satisfy only one of them.
    """
    duplicates = [_duplicate_group(CANDIDATE_KEYS[INTERFACE], "interfaces", _records()[INTERFACE])]
    issues = consistency.reference_issues(_candidate(duplicates=duplicates, drop=(INTERFACE,)))

    assert issues
    assert {issue.reason for issue in issues} == {consistency.REASON_AMBIGUOUS_REFERENCE}
    assert {issue.target_key for issue in issues} == {CANDIDATE_KEYS[INTERFACE]}
    assert {issue.field for issue in issues} == {"interface_key"}


def test_a_port_key_landing_in_duplicate_entities_is_ambiguous():
    """The `ports` key list gets the same rule every scalar reference gets.

    The graph schema anticipates this case in `component_fields.ports` -- "it may instead name a
    `duplicate_entities` group" -- and calls only the neither-place case a defect. It is still
    reported here, at the weaker reason: the component declares a port whose identity cannot be
    compared, and an oracle saying nothing would be claiming the port list had been checked.
    """
    duplicates = [_duplicate_group(CANDIDATE_KEYS[OTHER_PORT], "ports", _records()[OTHER_PORT])]
    issues = consistency.reference_issues(_candidate(duplicates=duplicates, drop=(OTHER_PORT,)))
    assert (
        "ports",
        CANDIDATE_KEYS[OTHER_PORT],
        consistency.REASON_AMBIGUOUS_REFERENCE,
    ) in _reasons(issues)


def test_a_reference_issue_refuses_a_reason_outside_the_closed_set():
    """The classification *is* the closed set, exactly as `diff.FieldDifference` treats its own."""
    with pytest.raises(ValueError):
        consistency.ReferenceIssue(
            candidate_key="/Sut/A",
            collection="ports",
            field="interface_key",
            target_key="/Sut/B",
            reason="broken",
        )
    assert consistency.REFERENCE_ISSUE_REASONS == frozenset(
        (consistency.REASON_DANGLING_REFERENCE, consistency.REASON_AMBIGUOUS_REFERENCE)
    )


def test_occurrence_records_inside_duplicate_entities_are_not_scanned():
    """A colliding key names two records, so a finding citing it could not say which one holds the
    reference -- and the collision is the more specific statement about that entity in any case.
    Pinned because scanning them is the obvious-looking extension that would double-report."""
    broken = dict(_records()[OTHER_PORT], interface_key=ABSENT_KEY)
    duplicates = [_duplicate_group(CANDIDATE_KEYS[OTHER_PORT], "ports", broken)]
    issues = consistency.reference_issues(_candidate(duplicates=duplicates, drop=(OTHER_PORT,)))
    assert ABSENT_KEY not in {issue.target_key for issue in issues}


# --------------------------------------------------------------------------
# The candidate joined with the map.
# --------------------------------------------------------------------------


def test_identity_collision_comes_from_the_candidate_and_the_map():
    """The roadmap's "identity mismatch" seeded defect, and a condition of the **document**.

    Task 1 made the malformed-map version unrepresentable by keying `entries` on `canonical_id`, and
    Task 2's loader refuses two facts bound to one candidate key, so nothing reaching here is the
    map's fault: this is a fact whose key the candidate document declared twice.
    """
    duplicates = [_duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT])]
    collisions = consistency.identity_collisions(
        _candidate(duplicates=duplicates, drop=(PORT,)), _identity_map()
    )

    assert len(collisions) == 1
    collision = collisions[0]
    assert collision.canonical_id == PORT
    assert collision.candidate_key == CANDIDATE_KEYS[PORT]
    assert collision.collections == ("ports",)
    assert collision.occurrence_count == 2


def test_a_mapped_key_present_in_entities_is_not_a_collision():
    """Non-vacuity: the ordinary candidate, whose every bound key resolves once, is silent."""
    assert consistency.identity_collisions(_candidate(), _identity_map()) == ()


def test_a_collided_key_the_map_does_not_bind_is_not_an_identity_collision():
    """`identity-collision` is about a fact the contract selected.

    A key the map binds to nothing collided too, and that is a defect of the document -- but it is
    not the *identity* condition, because no `canonical_id` was made unreachable by it. Reporting it
    here would produce a finding with no identity to cite, which `finding.schema.json` has nowhere
    to put. It is reported by `duplicate_declarations` below, which needs no identity, and
    additionally filed under `unexpected` by the difference -- the second of those is waived by an
    allow-list naming the key, which is why the first had to exist.
    """
    duplicates = [_duplicate_group("/Sut/Pkg/Vendor/Thing", "ports", _records()[PORT])]
    assert consistency.identity_collisions(_candidate(duplicates=duplicates), _identity_map()) == ()


def test_collisions_are_sorted_and_two_calls_agree():
    """Two facts collide; the answer is in `canonical_id` order and does not depend on the run."""
    duplicates = [
        _duplicate_group(CANDIDATE_KEYS[RUNNABLE], "runnables", _records()[RUNNABLE]),
        _duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT]),
    ]
    candidate = _candidate(duplicates=duplicates, drop=(PORT, RUNNABLE))
    first = consistency.identity_collisions(candidate, _identity_map())
    second = consistency.identity_collisions(candidate, _identity_map())

    assert [entry.canonical_id for entry in first] == sorted((PORT, RUNNABLE))
    assert first == second


# --------------------------------------------------------------------------
# Duplicated keys, said about the key alone.
# --------------------------------------------------------------------------


def test_every_duplicated_key_is_reported_whether_or_not_the_map_binds_it():
    """The condition that needs no identity, and the reason it exists.

    Two duplicated keys: one the map binds, one it does not. `identity_collisions` can speak about
    only the first -- a finding about the second would have no `canonical_id` to cite -- so before
    this function existed the second was covered solely by the difference's `unexpected` entry,
    which an assessor's allow-list waives.
    """
    duplicates = [
        _duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT]),
        _duplicate_group("/Sut/Pkg/Vendor/Thing", "ports", _records()[PORT]),
    ]
    candidate = _candidate(duplicates=duplicates, drop=(PORT,))

    declared = consistency.duplicate_declarations(candidate)

    assert [entry.candidate_key for entry in declared] == sorted(
        (CANDIDATE_KEYS[PORT], "/Sut/Pkg/Vendor/Thing")
    )
    assert all(entry.occurrence_count == 2 for entry in declared)
    assert [entry.collections for entry in declared] == [("ports",), ("ports",)]


def test_duplicate_declarations_takes_one_argument_and_no_map():
    """A signature that could accept a map is one under which somebody eventually consults one.

    The same claim `reference_issues` makes about the expected side, and made the same way: from
    the signature, so that narrowing this function is a change somebody has to write rather than a
    default somebody can pass.
    """
    parameters = list(inspect.signature(consistency.duplicate_declarations).parameters)

    assert parameters == ["candidate"]


def test_one_key_split_across_two_groups_is_one_declaration():
    """`duplicate_entities` is an array and its schema does not make the keys unique.

    Two groups naming one key are therefore representable, and reporting each would state one
    condition twice -- the same reason `reference_issues` deduplicates. The counts sum and the
    collections union, because the question is how many times the *document* declares the key.
    """
    duplicates = [
        _duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT]),
        _duplicate_group(CANDIDATE_KEYS[PORT], "components", _records()[PORT]),
    ]

    declared = consistency.duplicate_declarations(_candidate(duplicates=duplicates, drop=(PORT,)))

    assert len(declared) == 1
    assert declared[0].occurrence_count == 4
    assert declared[0].collections == ("components", "ports")


def test_a_collision_quotes_the_same_count_and_collections_as_the_declaration():
    """The two statements about one duplicated key are built from one enumeration.

    They were two walks of `duplicate_entities` and could have come to disagree about how many
    occurrences there were, which is precisely the drift `_reference_positions` exists to prevent
    one layer down.
    """
    duplicates = [_duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT])]
    candidate = _candidate(duplicates=duplicates, drop=(PORT,))

    (declaration,) = consistency.duplicate_declarations(candidate)
    (collision,) = consistency.identity_collisions(candidate, _identity_map())

    assert collision.candidate_key == declaration.candidate_key
    assert collision.occurrence_count == declaration.occurrence_count
    assert collision.collections == declaration.collections


def test_ambiguous_keys_are_exactly_the_duplicated_ones():
    """One answer to "which keys are duplicated", read by both of this module's consumers."""
    duplicates = [
        _duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT]),
        _duplicate_group("/Sut/Pkg/Vendor/Thing", "ports", _records()[PORT]),
    ]
    candidate = _candidate(duplicates=duplicates, drop=(PORT,))

    assert consistency.ambiguous_keys(candidate) == frozenset(
        entry.candidate_key for entry in consistency.duplicate_declarations(candidate)
    )


def test_a_candidate_with_no_duplicates_declares_none():
    """Non-vacuity, in both spellings the projection admits: the block absent, and the block empty."""
    assert consistency.duplicate_declarations(_candidate()) == ()
    assert consistency.duplicate_declarations({"entities": {}}) == ()
    assert consistency.duplicate_declarations({"duplicate_entities": None}) == ()


# --------------------------------------------------------------------------
# The suppression.
# --------------------------------------------------------------------------


def test_a_collided_canonical_id_is_suppressed_from_the_missing_entities():
    """One condition, reported once.

    The reader puts **none** of a colliding key's occurrences in `entities`, so the difference
    necessarily also calls the fact missing. Emitting both `identity-collision` and
    `missing-required-entity` would describe one condition twice and would break Task 8's "and no
    others" assertion, which is the assertion that makes the seeded fixtures worth having. The
    collision is the more specific statement and wins.
    """
    duplicates = [_duplicate_group(CANDIDATE_KEYS[PORT], "ports", _records()[PORT])]
    candidate = _candidate(duplicates=duplicates, drop=(PORT, RUNNABLE))
    identity_map = _identity_map()
    difference = diff.compute_difference(
        expected=_expected_projection(), candidate=candidate, identity_map=identity_map
    )
    checked = consistency.check_candidate(candidate, identity_map=identity_map)

    # The difference on its own reports both facts missing, which is what makes the suppression
    # necessary rather than cosmetic.
    assert {entry.canonical_id for entry in difference.missing} == {PORT, RUNNABLE}
    assert {entry.canonical_id for entry in checked.collisions} == {PORT}

    suppressed = consistency.suppress_collided_missing(difference, checked)
    assert {entry.canonical_id for entry in suppressed.missing} == {RUNNABLE}
    # Nothing else about the difference moves: suppression removes one report, not one entity.
    assert suppressed.unexpected == difference.unexpected
    assert suppressed.differing == difference.differing


def test_suppression_leaves_a_difference_with_no_collisions_untouched():
    """Non-vacuity, and identity in the ordinary case: with nothing collided, nothing is removed."""
    candidate = _candidate(drop=(RUNNABLE,))
    identity_map = _identity_map()
    difference = diff.compute_difference(
        expected=_expected_projection(), candidate=candidate, identity_map=identity_map
    )
    checked = consistency.check_candidate(candidate, identity_map=identity_map)

    assert checked.collisions == ()
    assert difference.missing
    assert consistency.suppress_collided_missing(difference, checked) == difference


# --------------------------------------------------------------------------
# The whole check, and the silence a clean candidate earns.
# --------------------------------------------------------------------------


def test_a_candidate_whose_every_reference_resolves_is_silent():
    """The non-vacuity test the plan asks for, in both directions.

    A check that fires on everything is as useless as one that fires on nothing, and this module's
    input makes the first failure mode easy: every modelled record here carries at least one key, so
    a scanner with an off-by-one idea of what "defined" means reports the entire document. The
    mutation below proves the silence is earned rather than structural.
    """
    checked = consistency.check_candidate(_candidate(), identity_map=_identity_map())
    assert checked.references == ()
    assert checked.collisions == ()
    assert checked.is_empty

    # Mutation: one reference pointed away from everything the document defines.
    records = _point_at(_records(), ("events", "runnable_key"), ABSENT_KEY)
    assert not consistency.check_candidate(
        _candidate(records=records), identity_map=_identity_map()
    ).is_empty


def test_the_check_reads_the_candidate_alone_when_no_map_is_supplied():
    """The reference half of the check needs no map, and says so by working without one.

    `identity-collision` is the only condition here that consults a map, so a candidate checked
    without one still reports every dangling and ambiguous reference -- which is what makes this
    module usable before an identity map has been authored at all.
    """
    records = _point_at(_records(), ("ports", "interface_key"), ABSENT_KEY)
    checked = consistency.check_candidate(_candidate(records=records))
    assert len(checked.references) == 1
    assert checked.collisions == ()


def test_two_calls_over_the_same_candidate_return_identical_results():
    """Determinism, whole-value. Every tuple is compared including its order, so a check that
    iterated a set somewhere and got away with it once fails here."""
    records = _point_at(_records(), ("components", "ports"), ABSENT_KEY)
    duplicates = [_duplicate_group(CANDIDATE_KEYS[EVENT], "events", _records()[EVENT])]
    candidate = _candidate(records=records, duplicates=duplicates, drop=(EVENT,))
    first = consistency.check_candidate(candidate, identity_map=_identity_map())
    second = consistency.check_candidate(candidate, identity_map=_identity_map())
    assert first == second
    assert repr(first) == repr(second)


def test_issues_are_sorted_by_collection_then_holder_then_field_then_target():
    """One order, stated once, so two runs produce not merely equal finding sets but identical
    ones -- the property the CLI's byte-stability rests on."""
    records = _records()
    for position in (
        ("events", "runnable_key"),
        ("components", "ports"),
        ("ports", "owner_key"),
    ):
        records = _point_at(records, position, ABSENT_KEY)
    issues = consistency.reference_issues(_candidate(records=records))

    signatures = [
        (issue.collection, issue.candidate_key, issue.field, issue.target_key) for issue in issues
    ]
    assert signatures == sorted(signatures)
    assert len(signatures) == 3


# --------------------------------------------------------------------------
# Boundary discipline: this module judges nothing either -- asserted over the
# whole package in `test_compare_package.py`, and no longer here. The copy that
# stood here claimed in its own docstring to be "a source scan over imports,
# exactly as Task 4's is" and was not: Task 4's had a second half, an AST *call*
# scan banning `open`, `print` and this package's file-reading entry points, and
# `open` and `print` are builtins no import scan can see. The no-judgement guard
# beside it had drifted to a forbidden set five names smaller than its sibling's,
# and detected dataclasses differently. `oracle.py` had neither guard at all.
# --------------------------------------------------------------------------


def test_the_module_is_declared_in_the_compare_delta_sets():
    """A module reaches the wheel only by being declared in a delta set in the same commit -- an
    unregistered file is absent from every wheel however present it is in the source tree."""
    assert "tools/assessment/compare/consistency.py" in _wheel_inventory.EXPECTED_COMPARE_MODULES
    assert "tools/assessment/compare/consistency.py" in _wheel_inventory.REQUIRED_MODULES
