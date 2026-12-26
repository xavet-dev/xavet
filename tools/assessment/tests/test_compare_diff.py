"""The pure difference between an expected projection and a candidate one.

The condition this suite exists to prevent is an oracle that fires on **everything**. The two sides
of a comparison hold keys from two different identifier spaces -- a candidate key like
`/Sut/Pkg/EpbSwitchPos` and an expected key like `/Epb_ConfigI_Authored/PortInterfaces/EpbSwitchPos`
-- and every reference-bearing field holds one. Compared raw, essentially every matched record
reports a mismatch, which is useless twice over: an assessor cannot read a finding set that names
every entity in the document, and the roadmap's "wrong binding" seeded defect becomes undetectable,
because that defect *is* an `interface_key` difference and it would be hiding among seventy-two
others. So both sides are translated into `canonical_id` space before anything is compared, and the
tests below drive that translation through every field the record shapes declare rather than through
one representative.

Two rules here look like details and are not:

* **`enum_literals` is the one order-sensitive collection.** `COMPU-SCALES` is a sequence and which
  literal comes first is part of what a texttable means, so a comparator that sorted it would erase
  a real difference. Every other collection is sorted by the projection, so a comparator treating
  *their* order as significant would invent one. Both halves are asserted, because either alone is
  satisfiable by a comparator that is simply wrong in the other direction.
* **`unknown_entities` participates as `unexpected`, and `duplicate_entities` does not.** Vendor
  content in `unknown_entities` is precisely what a per-test policy acts on, and `unknown` is
  already a member of M3B-1b's committed occurrence-tag set. A key present only in
  `duplicate_entities` is a *declared* entity whose identity collided -- Task 5's
  `identity-collision`, a condition of the document rather than an entity the candidate added.

The `Difference` is deliberately an internal frozen dataclass rather than a committed schema:
nothing outside the oracle reads one. The boundary is enforced by the dataclass carrying no severity
field and by this module reading no clock, no filesystem and no policy -- both asserted in
`test_compare_package.py` over `compare/*.py` by glob, along with Task 9's source scan. They were
per-module tests here first; two copies of each is how the forbidden sets drifted apart and how
`oracle.py` ended up covered by neither.
"""

from __future__ import annotations

import json

import pytest

from tools.assessment.compare import diff
from tools.assessment.tests import _compare_doubles, _wheel_inventory

REPO_ROOT = _wheel_inventory.REPO_ROOT
GRAPH_SCHEMA_PATH = REPO_ROOT / "tools/assessment/schemas/normalized-architecture-graph.schema.json"

#: The capability the EPB contract declares for this comparison. Spelled here only because a map
#: carries one; nothing in `diff.py` knows the word.
CAPABILITY = "architecture-graph-diff"

#: One small world, in all three identifier spaces at once. The `canonical_id`s, the collection each
#: belongs in, the empty collection skeleton and the model itself are `_compare_doubles`', shared
#: with Task 5's suite: the two had spelled the same constants and the same records, and a model
#: maintained twice is a model that drifts by one field. What is *this* suite's is the pair of key
#: spaces below -- an expected space rooted at `/Ref` and a candidate space rooted at `/Sut`,
#: sharing not one segment, so a comparator comparing keys raw cannot accidentally pass.
COMPONENT = _compare_doubles.COMPONENT
PORT = _compare_doubles.PORT
OTHER_PORT = _compare_doubles.OTHER_PORT
INTERFACE = _compare_doubles.INTERFACE
OTHER_INTERFACE = _compare_doubles.OTHER_INTERFACE
DATA_TYPE = _compare_doubles.DATA_TYPE
COMPU_METHOD = _compare_doubles.COMPU_METHOD
CONNECTOR = _compare_doubles.CONNECTOR
RUNNABLE = _compare_doubles.RUNNABLE
EVENT = _compare_doubles.EVENT

COLLECTIONS = _compare_doubles.COLLECTION_OF
EMPTY_COLLECTIONS = _compare_doubles.EMPTY_COLLECTIONS

EXPECTED_KEYS = {
    COMPONENT: "/Ref/Components/Epb",
    PORT: "/Ref/Components/Epb/EpbSwitchPos",
    OTHER_PORT: "/Ref/Components/Epb/EpbActrDiagRaw",
    INTERFACE: "/Ref/PortInterfaces/EpbSwitchPosIf",
    OTHER_INTERFACE: "/Ref/PortInterfaces/EpbActrDiagRawIf",
    DATA_TYPE: "/Ref/DataTypes/EpbSwitchPosSt",
    COMPU_METHOD: "/Ref/CompuMethods/EpbSwitchPosSt",
    CONNECTOR: "/Ref/Composition/EpbSwitchPosConn",
    RUNNABLE: "/Ref/Components/Epb/Behavior/EpbMain",
    EVENT: "/Ref/Components/Epb/Behavior/EpbMainTimer",
}

CANDIDATE_KEYS = {
    COMPONENT: "/Sut/Pkg/Epb",
    PORT: "/Sut/Pkg/Epb/EpbSwitchPos",
    OTHER_PORT: "/Sut/Pkg/Epb/EpbActrDiagRaw",
    INTERFACE: "/Sut/Pkg/If/EpbSwitchPosIf",
    OTHER_INTERFACE: "/Sut/Pkg/If/EpbActrDiagRawIf",
    DATA_TYPE: "/Sut/Pkg/Types/EpbSwitchPosSt",
    COMPU_METHOD: "/Sut/Pkg/Cm/EpbSwitchPosSt",
    CONNECTOR: "/Sut/Pkg/Comp/EpbSwitchPosConn",
    RUNNABLE: "/Sut/Pkg/Epb/Bhv/EpbMain",
    EVENT: "/Sut/Pkg/Epb/Bhv/EpbMainTimer",
}


# --------------------------------------------------------------------------
# Builders. The model is `_compare_doubles.graph_records`, written once and
# parameterized by the key space it is being written in, so that "one model in
# two identifier spaces" is a property of the fixture rather than a
# hand-maintained coincidence.
# --------------------------------------------------------------------------


def _records(keys):
    """This suite's world: every entity the model has, and no `unit_key`.

    `unit_key` stays `None` because there are no `unknown_entities` here -- a unit key would be a
    reference into an entity this fixture does not declare, which is Task 5's subject and not this
    one's.
    """
    return _compare_doubles.graph_records(keys)


def _expected_projection(records=None, defects=(), unknown_tags=None):
    """An :class:`expected.ExpectedProjection` over `records`, keyed by `canonical_id`."""
    return _compare_doubles.expected_projection(
        _records(EXPECTED_KEYS) if records is None else records,
        expected_keys=EXPECTED_KEYS,
        capability_id=CAPABILITY,
        defects=defects,
        unknown_tags=unknown_tags,
    )


def _candidate_projection(records=None, extra=None, unknown=None, duplicates=(), defects=()):
    """A candidate projection in the committed shape, over the same model in candidate space.

    `extra` adds entities no fact names, keyed by collection -- the shape of a vendor addition, and
    the reason it is a parameter rather than an entry in `records` is that `records` is keyed by
    `canonical_id` and an unexpected entity has none.
    """
    records = _records(CANDIDATE_KEYS) if records is None else records
    collections = {name: {} for name in EMPTY_COLLECTIONS}
    for canonical_id, record in records.items():
        collections[COLLECTIONS[canonical_id]][CANDIDATE_KEYS[canonical_id]] = record
    for collection, members in (extra or {}).items():
        collections[collection].update(members)
    return {
        "schema_version": "1",
        "entities": collections,
        "unknown_entities": dict(unknown or {}),
        "duplicate_entities": list(duplicates),
        "defects": list(defects),
    }


def _identity_map(bindings=None):
    """The authored `canonical_id` -> candidate-key binding, as Task 2's loader produces it."""
    return _compare_doubles.identity_map(
        CANDIDATE_KEYS if bindings is None else bindings, capability_id=CAPABILITY
    )


def _difference(expected=None, candidate=None, identity_map=None):
    return diff.compute_difference(
        expected=_expected_projection() if expected is None else expected,
        candidate=_candidate_projection() if candidate is None else candidate,
        identity_map=_identity_map() if identity_map is None else identity_map,
    )


def _fields_of(difference, canonical_id):
    """The field differences reported for one matched pair, by field name."""
    for entry in difference.differing:
        if entry.canonical_id == canonical_id:
            return {field.field: field for field in entry.fields}
    return {}


# --------------------------------------------------------------------------
# `diff` is a pure function, and its value carries no judgement.
# --------------------------------------------------------------------------


def test_two_calls_over_the_same_inputs_return_identical_results():
    """Purity, stated the way a caller experiences it.

    Not merely equal -- the whole value is compared, including the order of every tuple in it -- so
    a comparator that iterated a set somewhere and got away with it on one run fails here.
    """
    first = _difference()
    second = _difference()
    assert first == second
    assert repr(first) == repr(second)


# `diff.py`'s purity and its freedom from judgement are asserted over the whole package in
# `test_compare_package.py`, by glob rather than per module. They were written here first, per
# module, and the copy Task 5 made for `consistency.py` dropped the AST *call* half -- the half that
# can see `open` and `print`, which are builtins no import scan reaches -- while `oracle.py` was
# covered by neither. The judgement guard drifted the same way, into two forbidden sets of two
# different sizes. One scan over `compare/*.py` covers a module the day it lands.

# --------------------------------------------------------------------------
# Key translation -- the reason a matched pair does not always differ.
# --------------------------------------------------------------------------


def test_a_pair_differing_only_by_identifier_space_reports_no_difference():
    """The whole point of the translation, over the whole model at once.

    Every record in this suite's world carries at least one reference, the two key spaces share not
    one segment, and the result is empty. A comparator comparing keys raw fails this on nine
    entities out of ten.
    """
    difference = _difference()
    assert difference.missing == ()
    assert difference.unexpected == ()
    assert difference.differing == ()
    assert difference.is_empty


@pytest.mark.parametrize(
    "canonical_id,field",
    [
        (COMPONENT, "ports"),
        (PORT, "interface_key"),
        (PORT, "owner_key"),
        (INTERFACE, "data_elements"),
        (DATA_TYPE, "compu_method_key"),
        (CONNECTOR, "endpoints"),
        (RUNNABLE, "owner_key"),
        (EVENT, "runnable_key"),
        (EVENT, "owner_key"),
    ],
)
def test_every_reference_bearing_field_is_translated_on_both_sides(canonical_id, field):
    """Field by field, rather than through one representative.

    Each side's translated field is asserted to hold `canonical_id`s and **no key of either space**,
    and the two are asserted equal. A field the table forgets is a field the comparator reports a
    mismatch on for every candidate ever compared -- which is why the table itself is checked
    against the committed schema further down rather than only against this list.
    """
    expected_side = diff.translate_record(
        _records(EXPECTED_KEYS)[canonical_id],
        collection=COLLECTIONS[canonical_id],
        resolve=diff.expected_key_index(_expected_projection()).get,
    )
    candidate_side = diff.translate_record(
        _records(CANDIDATE_KEYS)[canonical_id],
        collection=COLLECTIONS[canonical_id],
        resolve=_identity_map().canonical_id_for,
    )
    assert expected_side[field] == candidate_side[field]

    rendered = json.dumps(expected_side[field], default=str)
    for key in tuple(EXPECTED_KEYS.values()) + tuple(CANDIDATE_KEYS.values()):
        assert key not in rendered
    assert "architecture:arxml-graph-entity:" in rendered


def test_the_unmapped_value_compares_equal_only_to_another_unmapped_value():
    """The distinguished value's own contract, asserted before anything relies on it."""
    assert diff.UNMAPPED == diff.UNMAPPED
    assert diff.UNMAPPED is not None
    for other in (None, "", "unmapped", "<unmapped>", 0, False, ()):
        assert diff.UNMAPPED != other
        assert other != diff.UNMAPPED


def test_a_field_whose_target_is_outside_the_map_translates_to_the_unmapped_value():
    """A reference naming an entity the map does not bind is *untranslatable*, not absent.

    `None` would have been the obvious sentinel and is the one value that must not be used: `None`
    already means "the document names no reference here", and collapsing the two would make a
    candidate that dropped a `*-REF` entirely indistinguishable from one whose target is simply
    outside the map.
    """
    record = dict(_records(CANDIDATE_KEYS)[PORT], interface_key="/Sut/Pkg/If/NotInTheMap")
    translated = diff.translate_record(
        record, collection="ports", resolve=_identity_map().canonical_id_for
    )
    assert translated["interface_key"] is diff.UNMAPPED
    assert translated["owner_key"] == COMPONENT
    assert translated["direction"] == "required"


def test_two_unmapped_targets_compare_equal_and_report_nothing():
    """Unmapped on both sides is silence, because the two cannot be compared *as identities* and
    reporting a difference would invent information the map does not carry."""
    expected_records = dict(_records(EXPECTED_KEYS))
    expected_records[PORT] = dict(expected_records[PORT], interface_key="/Ref/Outside/Whatever")
    candidate_records = dict(_records(CANDIDATE_KEYS))
    candidate_records[PORT] = dict(candidate_records[PORT], interface_key="/Sut/Elsewhere/Other")

    difference = _difference(
        expected=_expected_projection(records=expected_records),
        candidate=_candidate_projection(records=candidate_records),
    )
    assert difference.differing == ()


def test_a_one_sided_unmapped_target_is_reported_as_unmapped_reference_target():
    """The condition the plan names, and the one it must not be confused with.

    The expected side binds the target and the candidate side does not, so the two cannot be
    compared as identities -- a *different* statement from "the candidate is bound to the wrong
    interface", and the oracle turns it into a different finding kind. Reporting it as a binding
    mismatch would send an assessor to fix a binding that may well be correct.
    """
    candidate_records = dict(_records(CANDIDATE_KEYS))
    candidate_records[PORT] = dict(candidate_records[PORT], interface_key="/Sut/Pkg/If/NotInTheMap")
    difference = _difference(candidate=_candidate_projection(records=candidate_records))

    fields = _fields_of(difference, PORT)
    assert set(fields) == {"interface_key"}
    assert fields["interface_key"].reason == diff.REASON_UNMAPPED_REFERENCE_TARGET
    assert fields["interface_key"].expected == INTERFACE
    assert fields["interface_key"].candidate is diff.UNMAPPED


def test_a_one_sided_unmapped_target_inside_a_collection_is_reported_the_same_way():
    """The rule is one rule, not one for scalars and another for collections.

    A key list and a list of endpoint records both hold references, and an untranslatable member of
    either is the same condition as an untranslatable scalar: the disagreement cannot be attributed
    to identity, so it is not reported as a binding mismatch.
    """
    bindings = {
        canonical_id: key
        for canonical_id, key in CANDIDATE_KEYS.items()
        if canonical_id != OTHER_PORT
    }
    difference = _difference(identity_map=_identity_map(bindings))

    component_fields = _fields_of(difference, COMPONENT)
    assert set(component_fields) == {"ports"}
    assert component_fields["ports"].reason == diff.REASON_UNMAPPED_REFERENCE_TARGET
    assert diff.UNMAPPED in component_fields["ports"].candidate

    connector_fields = _fields_of(difference, CONNECTOR)
    assert set(connector_fields) == {"endpoints"}
    assert connector_fields["endpoints"].reason == diff.REASON_UNMAPPED_REFERENCE_TARGET


def test_a_wrong_binding_is_a_value_mismatch_rather_than_an_unmapped_target():
    """The roadmap's "wrong binding" seeded defect: both targets are mapped, and they are not the
    same identity. This is the case the translation exists to keep visible."""
    candidate_records = dict(_records(CANDIDATE_KEYS))
    candidate_records[PORT] = dict(
        candidate_records[PORT], interface_key=CANDIDATE_KEYS[OTHER_INTERFACE]
    )
    difference = _difference(candidate=_candidate_projection(records=candidate_records))

    fields = _fields_of(difference, PORT)
    assert set(fields) == {"interface_key"}
    assert fields["interface_key"].reason == diff.REASON_VALUE_MISMATCH
    assert fields["interface_key"].expected == INTERFACE
    assert fields["interface_key"].candidate == OTHER_INTERFACE


def test_a_field_difference_refuses_a_reason_outside_the_closed_set():
    """The reasons are a closed set in this project's own vocabulary, and the value refuses to carry
    one that is not in it -- the same treatment `IdentityMapError` gives a refusal reason."""
    with pytest.raises(ValueError):
        diff.FieldDifference(
            field="interface_key", reason="looks-wrong", expected=None, candidate=None
        )
    assert diff.FIELD_DIFFERENCE_REASONS == frozenset(
        {diff.REASON_VALUE_MISMATCH, diff.REASON_UNMAPPED_REFERENCE_TARGET}
    )


# --------------------------------------------------------------------------
# The three classes of difference.
# --------------------------------------------------------------------------


def test_an_expected_entity_the_map_does_not_bind_is_missing():
    """An unbound fact is missing, and the entity the candidate still declares is unexpected.

    Both statements are true at once and each is separately actionable, which is why neither is
    suppressed here: the contract selected a fact nothing binds, *and* the document carries an
    entity no fact names.
    """
    bindings = {
        canonical_id: key
        for canonical_id, key in CANDIDATE_KEYS.items()
        if canonical_id != OTHER_PORT
    }
    difference = _difference(identity_map=_identity_map(bindings))

    assert [entry.canonical_id for entry in difference.missing] == [OTHER_PORT]
    entry = difference.missing[0]
    assert entry.expected_key == EXPECTED_KEYS[OTHER_PORT]
    assert entry.collection == "ports"
    assert [item.candidate_key for item in difference.unexpected] == [CANDIDATE_KEYS[OTHER_PORT]]


def test_a_mapped_entity_absent_from_the_candidate_is_missing():
    """The ordinary "missing port" case: the map binds the fact, and the document declares no entity
    at the key it binds."""
    records = {
        canonical_id: record
        for canonical_id, record in _records(CANDIDATE_KEYS).items()
        if canonical_id != OTHER_PORT
    }
    difference = _difference(candidate=_candidate_projection(records=records))

    assert [entry.canonical_id for entry in difference.missing] == [OTHER_PORT]
    assert difference.unexpected == ()
    # The component still *lists* the port's key and the map still binds it, so nothing else moves.
    assert difference.differing == ()


def test_a_candidate_entity_no_fact_names_is_unexpected():
    difference = _difference(
        candidate=_candidate_projection(
            extra={
                "ports": {
                    "/Sut/Pkg/Epb/VendorPort": {
                        "short_name": "VendorPort",
                        "direction": "provided",
                        "interface_key": None,
                        "owner_key": CANDIDATE_KEYS[COMPONENT],
                    }
                }
            }
        )
    )

    assert difference.missing == ()
    assert difference.differing == ()
    assert [(entry.collection, entry.candidate_key) for entry in difference.unexpected] == [
        ("ports", "/Sut/Pkg/Epb/VendorPort")
    ]


def test_a_matched_pair_differing_in_one_field_is_named_down_to_the_field():
    """Presence-only comparison was rejected once already, in the plan `tools/harness/expected.py`
    implements: a candidate reproducing every name but inverting a port's direction must fail, and
    the report has to say *which* field."""
    candidate_records = dict(_records(CANDIDATE_KEYS))
    candidate_records[PORT] = dict(candidate_records[PORT], direction="provided")
    difference = _difference(candidate=_candidate_projection(records=candidate_records))

    assert difference.missing == ()
    assert difference.unexpected == ()
    assert len(difference.differing) == 1
    entry = difference.differing[0]
    assert entry.canonical_id == PORT
    assert entry.collection == "ports"
    assert entry.expected_key == EXPECTED_KEYS[PORT]
    assert entry.candidate_key == CANDIDATE_KEYS[PORT]
    assert [field.field for field in entry.fields] == ["direction"]
    assert entry.fields[0].expected == "required"
    assert entry.fields[0].candidate == "provided"
    assert entry.fields[0].reason == diff.REASON_VALUE_MISMATCH


def test_a_mapped_key_landing_in_another_collection_is_missing_and_unexpected():
    """A match is a pair of records *of one shape*.

    Comparing a port record against an interface record field by field would report a difference on
    every field and describe none of them usefully. So the lookup is collection-scoped, and the two
    halves of the condition are each reported plainly: the fact has no counterpart of its kind, and
    the candidate declares an entity no fact names.
    """
    records = {
        canonical_id: record
        for canonical_id, record in _records(CANDIDATE_KEYS).items()
        if canonical_id != OTHER_PORT
    }
    difference = _difference(
        candidate=_candidate_projection(
            records=records,
            extra={
                "interfaces": {
                    CANDIDATE_KEYS[OTHER_PORT]: {
                        "short_name": "EpbActrDiagRaw",
                        "kind": "sender-receiver",
                        "is_service": None,
                        "data_elements": [],
                    }
                }
            },
        )
    )

    assert [entry.canonical_id for entry in difference.missing] == [OTHER_PORT]
    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("interfaces", CANDIDATE_KEYS[OTHER_PORT])
    ]
    assert difference.differing == ()


# --------------------------------------------------------------------------
# `unknown_entities` participates; `duplicate_entities` does not.
# --------------------------------------------------------------------------


def test_unknown_entities_participate_as_unexpected_carrying_the_unknown_collection():
    """Vendor content in `unknown_entities` is precisely what a per-test policy acts on, and
    `unknown` is already a member of M3B-1b's committed occurrence-tag set -- so no new word is
    invented for it here."""
    difference = _difference(
        candidate=_candidate_projection(
            unknown={
                "/Sut/Pkg/VendorBlob": {
                    "short_name": "VendorBlob",
                    "tag": "http://vendor.example|VENDOR-THING",
                }
            }
        )
    )

    assert difference.missing == ()
    assert difference.differing == ()
    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("unknown", "/Sut/Pkg/VendorBlob")
    ]
    assert difference.unexpected[0].collection == diff.UNKNOWN_COLLECTION


def test_a_key_present_only_in_duplicate_entities_is_not_unexpected():
    """The identity-collision condition Task 5 owns, kept out of the difference.

    A colliding key is a *declared* entity whose identity is unusable, not an entity the candidate
    added. Reporting it as unexpected would describe one condition twice and would make Task 8's
    "and no others" assertion unsatisfiable for the seeded identity-mismatch fixture.
    """
    records = {
        canonical_id: record
        for canonical_id, record in _records(CANDIDATE_KEYS).items()
        if canonical_id != OTHER_PORT
    }
    occurrence = {
        "collection": "ports",
        "record": {
            "short_name": "EpbActrDiagRaw",
            "direction": "provided",
            "interface_key": None,
            "owner_key": CANDIDATE_KEYS[COMPONENT],
        },
    }
    difference = _difference(
        candidate=_candidate_projection(
            records=records,
            duplicates=[
                {
                    "key": CANDIDATE_KEYS[OTHER_PORT],
                    "occurrences": [
                        occurrence,
                        dict(occurrence, record=dict(occurrence["record"], direction="required")),
                    ],
                }
            ],
        )
    )

    assert difference.unexpected == ()
    assert difference.differing == ()
    # It *is* missing -- the mapped key is by construction absent from `entities` -- and Task 5's
    # `identity-collision` is what suppresses that at the oracle, not here.
    assert [entry.canonical_id for entry in difference.missing] == [OTHER_PORT]


def test_a_colliding_key_the_map_does_not_bind_is_unexpected():
    """The other half of the rule above, and the attack it closes.

    A colliding key the map *binds* is `identity-collision` and stays out of the difference. A
    colliding key the map binds to **nothing** has no `canonical_id` for that finding to cite, so if
    it were left out here as well it would be reported by nothing at all: not unexpected-entity, not
    identity-collision, not dangling or ambiguous reference (nothing has to point at it) and not a
    reader `defect` (the reader records none for a duplicate group). Declaring an entity twice --
    two lines of XML in a document the assessed party writes -- would then remove it from the
    comparison entirely.
    """
    vendor = "/Sut/Pkg/If/Vendor"
    occurrence = {
        "collection": "interfaces",
        "record": {
            "short_name": "Vendor",
            "kind": "sender-receiver",
            "is_service": False,
            "data_elements": [],
        },
    }
    difference = _difference(
        candidate=_candidate_projection(
            duplicates=[
                {
                    "key": vendor,
                    "occurrences": [
                        occurrence,
                        dict(occurrence, record=dict(occurrence["record"], is_service=True)),
                    ],
                }
            ]
        )
    )

    assert difference.missing == ()
    assert difference.differing == ()
    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("interfaces", vendor)
    ]

    # Non-vacuity, and the discrimination that matters: declaring the very same entity **once**
    # produces the same one finding. Duplicating it changes nothing about what is reported.
    once = _difference(
        candidate=_candidate_projection(extra={"interfaces": {vendor: occurrence["record"]}})
    )
    assert [(e.collection, e.candidate_key) for e in once.unexpected] == [("interfaces", vendor)]


def test_a_colliding_key_whose_occurrences_disagree_carries_the_unknown_collection():
    """One path declared once as a port and once as something the reader does not model has no
    single collection, and naming either would be choosing one declaration over the other -- which
    is the one thing a collision means nobody can do."""
    vendor = "/Sut/Pkg/Ambiguous"
    difference = _difference(
        candidate=_candidate_projection(
            duplicates=[
                {
                    "key": vendor,
                    "occurrences": [
                        {"collection": "ports", "record": {"short_name": "Ambiguous"}},
                        {"collection": "unknown", "record": {"short_name": "Ambiguous"}},
                    ],
                }
            ]
        )
    )

    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        (diff.UNKNOWN_COLLECTION, vendor)
    ]


def test_unexpected_entities_stay_sorted_once_duplicate_groups_join_them():
    """Two runs over one candidate must produce identical bytes, so the combined tuple is sorted as
    one rather than appended to.

    The `unknown` entity is a package under which nothing is matched -- `/Sut/Pkg`, the container
    of every matched key, would be accounted for and would leave the `unknown` slot of this
    ordering empty.
    """
    difference = _difference(
        candidate=_candidate_projection(
            extra={"interfaces": {"/Sut/Pkg/If/Zulu": {"short_name": "Zulu"}}},
            unknown={"/Sut/Vendor": {"short_name": "Vendor", "tag": "AR-PACKAGE"}},
            duplicates=[
                {
                    "key": "/Sut/Pkg/If/Alpha",
                    "occurrences": [
                        {"collection": "interfaces", "record": {"short_name": "Alpha"}},
                        {"collection": "interfaces", "record": {"short_name": "Alpha"}},
                    ],
                }
            ],
        )
    )

    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("interfaces", "/Sut/Pkg/If/Alpha"),
        ("interfaces", "/Sut/Pkg/If/Zulu"),
        ("unknown", "/Sut/Vendor"),
    ]


def test_a_duplicated_container_of_matched_keys_is_still_unexpected():
    """The accounting excuses an `unknown` *entity* that is a container of matched keys; it does
    not excuse a **duplicate group** on the same key. `/Sut/Pkg` declared twice is reported here
    although every matched key sits beneath it, and deliberately: a document that declares a
    container twice is reporting a defect of its own, not vendor content, and the map binds the
    key to nothing, so nothing else would name it. The single-declaration twin beside it shows
    the two paths are told apart by the duplication alone."""
    duplicate = {
        "key": CONTAINER,
        "occurrences": [
            {"collection": "unknown", "record": {"short_name": "Pkg", "tag": "AR-PACKAGE"}},
            {"collection": "unknown", "record": {"short_name": "Pkg", "tag": "AR-PACKAGE"}},
        ],
    }
    duplicated = _difference(candidate=_candidate_projection(duplicates=[duplicate]))
    declared_once = _difference(candidate=_candidate_projection(unknown=_unknown(CONTAINER)))

    assert [(e.collection, e.candidate_key) for e in duplicated.unexpected] == [
        ("unknown", CONTAINER)
    ]
    assert declared_once.unexpected == ()


def test_a_matched_pair_differing_in_two_fields_names_both_of_them():
    """One finding per differing **field**, not per differing entity -- the counting basis Task 8's
    expectation tables rest on, and the half no test pinned.

    A port both wrongly bound and wrongly directed is two things to fix. A comparator recording only
    the first differing field would report one, the assessor would fix it, re-run and find the next
    -- and every mutation of `compare_records` that stopped after the first field passed the whole
    suite.
    """
    records = _records(CANDIDATE_KEYS)
    records[PORT] = dict(
        records[PORT], direction="provided", interface_key=CANDIDATE_KEYS[OTHER_INTERFACE]
    )
    difference = _difference(candidate=_candidate_projection(records=records))

    assert [entry.canonical_id for entry in difference.differing] == [PORT]
    entry = difference.differing[0]
    assert [field.field for field in entry.fields] == ["direction", "interface_key"]
    assert [field.reason for field in entry.fields] == [
        diff.REASON_VALUE_MISMATCH,
        diff.REASON_VALUE_MISMATCH,
    ]
    # In the record shape's own field order, not in the order the values were edited.
    assert [spec.name for spec in diff.RECORD_SHAPES["ports"]][1:3] == [
        "direction",
        "interface_key",
    ]


# --------------------------------------------------------------------------
# Order: one collection is a sequence, and every other is not.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "canonical_id,field",
    [(COMPONENT, "ports"), (INTERFACE, "data_elements"), (CONNECTOR, "endpoints")],
)
def test_reordering_an_unordered_collection_produces_no_difference(canonical_id, field):
    """The projection sorts these, so their order is a property of the writer rather than of the
    model -- and a comparator treating it as significant invents a difference on every candidate
    whose members happen to sort differently once translated, which is most of them."""
    records = dict(_records(CANDIDATE_KEYS))
    reordered = list(reversed(records[canonical_id][field]))
    assert reordered != records[canonical_id][field], "the fixture must be reorderable"
    records[canonical_id] = dict(records[canonical_id], **{field: reordered})

    difference = _difference(candidate=_candidate_projection(records=records))
    assert difference.differing == ()

    # Non-vacuity: the same field *changed* rather than reordered is reported.
    shortened = reordered[:-1]
    records[canonical_id] = dict(records[canonical_id], **{field: shortened})
    difference = _difference(candidate=_candidate_projection(records=records))
    assert [f.field for f in difference.differing[0].fields] == [field]


def test_reordering_enum_literals_produces_a_difference():
    """`COMPU-SCALES` is a sequence and which literal comes first is part of what a texttable means.
    A comparator that sorted this would lose a real difference, and the schema field's own
    description says exactly that."""
    records = dict(_records(CANDIDATE_KEYS))
    literals = list(reversed(records[COMPU_METHOD]["enum_literals"]))
    records[COMPU_METHOD] = dict(records[COMPU_METHOD], enum_literals=literals)

    difference = _difference(candidate=_candidate_projection(records=records))

    fields = _fields_of(difference, COMPU_METHOD)
    assert set(fields) == {"enum_literals"}
    assert fields["enum_literals"].expected == ("Released", "Applied", "Error")
    assert fields["enum_literals"].candidate == ("Error", "Applied", "Released")
    assert fields["enum_literals"].reason == diff.REASON_VALUE_MISMATCH


# --------------------------------------------------------------------------
# The record-shape table, checked against the committed schema.
# --------------------------------------------------------------------------


def _schema_collections(schema, defs):
    """Every collection the graph schema declares, mapped to the `$defs` name holding its fields.

    Derived from the schema's own `entities` object rather than hand-listed, because a hand-listed
    map covers a new *field* and not a new *collection*: a ninth modelled collection would simply be
    absent from both sides of the equality below and the drift guard would pass, while
    `consistency.reference_issues` silently skipped it and `diff.compare_records` raised `KeyError`
    on it. The chain the schema states is `entities.properties.<collection>` ->
    `additionalProperties.$ref` -> `<name>_entity` -> its own `$ref` -> `<name>_fields`, and
    `unknown` is reached the same way through the top-level `unknown_entities`.
    """

    def fields_of(entity_ref):
        return defs[entity_ref.rsplit("/", 1)[-1]]["$ref"].rsplit("/", 1)[-1]

    collections = {
        name: fields_of(member["additionalProperties"]["$ref"])
        for name, member in defs["entities"]["properties"].items()
    }
    collections[diff.UNKNOWN_COLLECTION] = fields_of(
        schema["properties"]["unknown_entities"]["additionalProperties"]["$ref"]
    )
    return collections


def test_the_derived_collection_set_is_the_readers_own():
    """The derivation above must find every collection the reader models, and exactly those -- so a
    ninth one is inside the drift guard the day it lands rather than the day somebody remembers."""
    schema = json.loads(GRAPH_SCHEMA_PATH.read_text(encoding="utf-8"))
    collections = _schema_collections(schema, schema["$defs"])

    assert set(collections) == set(diff.COMPARED_COLLECTIONS)
    assert collections["data_types"] == "data_type_fields"
    assert collections[diff.UNKNOWN_COLLECTION] == "unknown_fields"


def _schema_shapes():
    """Every record's fields and their kinds, **derived from the committed graph schema**.

    Derived rather than restated: the table in `diff.py` is the one place a reference-bearing field
    can go unnoticed, and a hand-written expectation here would be a second copy of exactly the
    thing that could be wrong. The classification reads each field's own `$ref` -- a key, a key
    list, a list of records carrying keys, or a plain value -- which is the schema's own statement
    of what the field holds.
    """
    schema = json.loads(GRAPH_SCHEMA_PATH.read_text(encoding="utf-8"))
    defs = schema["$defs"]
    collections = _schema_collections(schema, defs)

    def _member_key_fields(member_def):
        return tuple(
            name
            for name, member in defs[member_def]["properties"].items()
            if member.get("$ref", "").rsplit("/", 1)[-1] in {"key", "nullable_key"}
        )

    shapes = {}
    for collection, definition in collections.items():
        specs = []
        for name, field in defs[definition]["properties"].items():
            ref = field.get("$ref", "").rsplit("/", 1)[-1]
            if ref in {"key", "nullable_key"}:
                specs.append((name, diff.KIND_KEY, ()))
            elif ref == "key_list":
                specs.append((name, diff.KIND_KEY_LIST, ()))
            elif field.get("type") == "array":
                item = field["items"].get("$ref", "").rsplit("/", 1)[-1]
                if item in {"text", "nullable_text"}:
                    specs.append((name, diff.KIND_SEQUENCE, ()))
                else:
                    specs.append((name, diff.KIND_RECORD_LIST, _member_key_fields(item)))
            else:
                specs.append((name, diff.KIND_VALUE, ()))
        shapes[collection] = tuple(specs)
    return shapes


def test_the_record_shape_table_matches_the_committed_schema():
    """The drift guard. A field added to a record shape, or a plain field turned into a reference,
    fails here rather than becoming a mismatch reported against every candidate ever compared."""
    derived = _schema_shapes()
    assert set(diff.RECORD_SHAPES) == set(derived)
    for collection, specs in derived.items():
        assert (
            tuple(
                (spec.name, spec.kind, spec.key_fields) for spec in diff.RECORD_SHAPES[collection]
            )
            == specs
        ), collection


def test_the_derived_shapes_are_not_vacuous():
    """The derivation above must actually find references, or the drift guard proves nothing."""
    derived = _schema_shapes()
    assert ("interface_key", diff.KIND_KEY, ()) in derived["ports"]
    assert ("ports", diff.KIND_KEY_LIST, ()) in derived["components"]
    assert ("endpoints", diff.KIND_RECORD_LIST, ("component_key", "port_key")) in derived[
        "connectors"
    ]
    assert ("enum_literals", diff.KIND_SEQUENCE, ()) in derived["compu_methods"]


def test_every_declared_field_kind_is_actually_used():
    """Non-vacuity for the table: a kind nothing uses is a branch nothing exercises."""
    used = {spec.kind for specs in diff.RECORD_SHAPES.values() for spec in specs}
    assert used == diff.FIELD_KINDS


def test_the_compared_collections_are_the_projections_own_plus_unknown():
    """`unknown` is the ninth member and it is not a ninth entity map -- the projection keys
    unmodelled entities separately, and the comparison needs one word for "which collection is this
    in"."""
    projection = _candidate_projection()
    assert set(diff.COMPARED_COLLECTIONS) == set(projection["entities"]) | {diff.UNKNOWN_COLLECTION}
    assert diff.COMPARED_COLLECTIONS[-1] == diff.UNKNOWN_COLLECTION


# --------------------------------------------------------------------------
# What an `unknown` entity is accounted for by (M3C-0). The exclusion is over
# the `unknown` collection only; a modelled collection's extras are unexpected
# exactly as above.
# --------------------------------------------------------------------------

#: The `unknown` entities a candidate declares around this suite's matched world, each named for
#: the rule that accounts for it -- or for the reason nothing does.
CONTAINER = "/Sut/Pkg"  # rule 1: a proper prefix of every matched key
ROOT_CONTAINER = "/Sut"  # rule 1, one level up: a prefix of a prefix is a prefix
DATA_ELEMENT = CANDIDATE_KEYS[INTERFACE] + "/Pos"  # rule 2: content of the matched interface
BEHAVIOUR = CANDIDATE_KEYS[COMPONENT] + "/Bhv"  # rule 2: content of the matched component
UNIT = "/Sut/Pkg/Units/Rad"  # rule 3: the matched data type's `unit_key`, which the expected
# data type names too (:data:`EXPECTED_UNIT`, the same last segment in the other key space)
UNIT_PACKAGE = "/Sut/Pkg/Units"  # the closure: a container of a rule-3 target only
VENDOR_PACKAGE = "/Vendor"  # stays: under no matched key, above none, referenced by none
VENDOR_CONTENT = "/Vendor/Blob"  # stays: an unknown under an unmatched package
UNIT_ALIKE = "/Sut/Pkg/Units/RadAlike"  # stays: a sibling of a referenced unit is not referenced
VENDOR_UNIT_PACKAGE = "/Vendor/Units"  # stays: a container of a target nothing admits
VENDOR_UNIT = "/Vendor/Units/Evil"  # stays: referenced by the matched data type, named by the
# expected data type nowhere -- the review's escape (the reference alone admitted it, and rule 1
# then admitted its package and `/Vendor` above it), in its top-level shape
NESTED_VENDOR_UNIT_PACKAGE = "/Sut/Pkg/VendorUnits"  # stays: under the matched root, which is
NESTED_VENDOR_UNIT = "/Sut/Pkg/VendorUnits/Evil"  # accounted for and admits nothing beneath it
FOREIGN_UNIT = "/Sut/Pkg/Units/Evil"  # stays: inside the reference's own units package, named
# by the expected record nowhere -- the shape the first tightening (a container clause) let through

#: What the expected data type names as its `unit_key`: the same last segment as :data:`UNIT`, in
#: the expected key space, so that rule 3's correspondence holds for the one unit and no other.
EXPECTED_UNIT = "/Ref/Units/Rad"


def _expected_records(unit=EXPECTED_UNIT):
    """The expected world's records, its data type naming `unit`."""
    return _compare_doubles.graph_records(EXPECTED_KEYS, unit_key=unit)


def _matched(expected_records=None):
    """Every matched pair of this suite's world, as the `(collection, candidate key, expected
    record)` triples :func:`diff.compute_difference` hands the accounting -- the expected side
    naming :data:`EXPECTED_UNIT` unless given, so that rule 3 has a correspondence to find."""
    records = _expected_records() if expected_records is None else expected_records
    return tuple(
        (COLLECTIONS[canonical_id], key, records[canonical_id])
        for canonical_id, key in CANDIDATE_KEYS.items()
    )


MATCHED = _matched()


#: The one tag this suite's unmodelled entities carry on both sides unless a test is about kinds.
TAG = "AR-PACKAGE"

#: The tag of every unmodelled target an expected record here names, as the expected projection
#: carries them.
EXPECTED_TAGS = dict.fromkeys(
    (
        EXPECTED_UNIT,
        "/Ref/Units/NoUnit",
        "/Ref/DataTypes/VendorType",
        "/Ref/Composition/Other/In",
        "/Ref/Components/Epb/Extra",
    ),
    TAG,
)


def _accounted(index, matched, expected_tags=None):
    return diff.accounted_unknown_keys(
        index, matched, EXPECTED_TAGS if expected_tags is None else expected_tags
    )


def _unknown(*keys, tag=TAG):
    return {key: {"short_name": key.rsplit("/", 1)[-1], "tag": tag} for key in keys}


def _candidate_with_unit(unknown, unit=UNIT):
    """The candidate world with its data type naming `unit` (:data:`UNIT` by default) as its
    `unit_key`, so that rule 3 has a reference to follow, over the `unknown` entities given."""
    records = _compare_doubles.graph_records(CANDIDATE_KEYS, unit_key=unit)
    return _candidate_projection(records=records, unknown=unknown)


def _expected_with_unit():
    """The expected world naming a unit of its own, so that against :func:`_candidate_with_unit`
    the `unit_key` is untranslatable on both sides and silent -- the ordinary case, as the module
    docstring says of every `unit_key` -- rather than `None` against an unmapped target."""
    return _expected_projection(_expected_records(), unknown_tags=EXPECTED_TAGS)


@pytest.mark.parametrize(
    ("unknown", "accounted"),
    [
        pytest.param((CONTAINER,), {CONTAINER}, id="rule-1-container-of-a-matched-key"),
        pytest.param(
            (ROOT_CONTAINER, CONTAINER),
            {ROOT_CONTAINER, CONTAINER},
            id="rule-1-every-ancestor-of-a-matched-key",
        ),
        pytest.param(
            (DATA_ELEMENT, BEHAVIOUR),
            {DATA_ELEMENT, BEHAVIOUR},
            id="rule-2-content-of-a-matched-entity",
        ),
        pytest.param((UNIT,), {UNIT}, id="rule-3-target-of-a-matched-record-reference"),
        pytest.param(
            (UNIT_PACKAGE, UNIT),
            {UNIT_PACKAGE, UNIT},
            id="closure-container-of-a-rule-3-target",
        ),
        pytest.param((VENDOR_PACKAGE, VENDOR_CONTENT), set(), id="stays-unmatched-package"),
        pytest.param((UNIT_ALIKE, UNIT), {UNIT}, id="stays-sibling-of-a-referenced-unit"),
    ],
)
def test_accounted_unknown_keys_admits_by_exactly_the_three_rules_and_the_closure(
    unknown, accounted
):
    """Each rule of the accounting on its own, and the closure that joins them.

    The closure row is the `/Epb_ConfigI/Units` case the plan's review measured: a package whose
    only content is a unit that a matched data type references is a container of a key admitted
    by rule 3, and without rule 1 reading the accounted set rather than the matched keys it was the
    one entity left unexpected on the calibrated reference.
    """
    index = diff.candidate_entity_index(_candidate_with_unit(_unknown(*unknown)))

    assert _accounted(index, MATCHED) == frozenset(accounted)


@pytest.mark.parametrize(
    ("candidate_unit", "expected_unit", "unknown", "accounted"),
    [
        pytest.param(
            UNIT,
            EXPECTED_UNIT,
            (UNIT_PACKAGE, UNIT),
            {UNIT_PACKAGE, UNIT},
            id="correspondence-holds-across-the-two-key-spaces",
        ),
        pytest.param(
            VENDOR_UNIT,
            EXPECTED_UNIT,
            (VENDOR_PACKAGE, VENDOR_UNIT_PACKAGE, VENDOR_UNIT),
            set(),
            id="stays-top-level-vendor-package",
        ),
        pytest.param(
            NESTED_VENDOR_UNIT,
            EXPECTED_UNIT,
            (CONTAINER, NESTED_VENDOR_UNIT_PACKAGE, NESTED_VENDOR_UNIT),
            {CONTAINER},
            id="stays-vendor-package-nested-under-the-matched-root",
        ),
        pytest.param(
            FOREIGN_UNIT,
            EXPECTED_UNIT,
            (UNIT_PACKAGE, FOREIGN_UNIT),
            set(),
            id="stays-foreign-unit-inside-the-units-package",
        ),
        pytest.param(
            UNIT,
            None,
            (UNIT_PACKAGE, UNIT),
            set(),
            id="stays-where-the-reference-names-no-unit",
        ),
        pytest.param(
            UNIT,
            "/Ref/Units/NoUnit",
            (UNIT_PACKAGE, UNIT),
            set(),
            id="stays-where-the-last-segments-differ",
        ),
    ],
)
def test_rule_3_admits_a_target_only_by_correspondence_with_the_expected_record(
    candidate_unit, expected_unit, unknown, accounted
):
    """Rule 3 is a correspondence, not a vouch, on the escape the code review found twice.

    The matched data type names `candidate_unit` as its `unit_key`; `unit_key` is untranslatable
    on both sides and compared by nothing, so as first written the reference alone admitted the
    unit, and rule 1 admitted its packages above it -- a vendor package with zero findings under
    any policy. The first tightening required a container of the target to hold matched content,
    which closed the top-level `/Vendor` shape only: `/Sut/Pkg/VendorUnits/Evil` sits under the
    matched root, and `/Sut/Pkg/Units/Evil` sits inside the units package itself, and both
    qualified through `/Sut/Pkg`. Now the target is admitted only where the expected record names,
    in the same field, a target of the same last segment: `/Sut/Pkg/Units/Rad` against
    `/Ref/Units/Rad` holds, and its package follows through the closure; every `Evil` stays with
    its package wherever it sits, and so does `Rad` where the reference names no unit (the seeded
    family's shape) or a unit of another name. The nested row keeps `/Sut/Pkg` accounted -- rule 1,
    from the matched keys -- and shows that an accounted root admits nothing beneath it."""
    index = diff.candidate_entity_index(
        _candidate_with_unit(_unknown(*unknown), unit=candidate_unit)
    )
    matched = _matched(_expected_records(unit=expected_unit))

    assert _accounted(index, matched) == frozenset(accounted)


@pytest.mark.parametrize(
    ("unit", "unknown", "unexpected"),
    [
        pytest.param(
            VENDOR_UNIT,
            (VENDOR_PACKAGE, VENDOR_UNIT_PACKAGE, VENDOR_UNIT),
            (VENDOR_PACKAGE, VENDOR_UNIT_PACKAGE, VENDOR_UNIT),
            id="top-level-vendor-package",
        ),
        pytest.param(
            NESTED_VENDOR_UNIT,
            (CONTAINER, NESTED_VENDOR_UNIT_PACKAGE, NESTED_VENDOR_UNIT),
            (NESTED_VENDOR_UNIT_PACKAGE, NESTED_VENDOR_UNIT),
            id="vendor-package-nested-under-the-matched-root",
        ),
        pytest.param(
            FOREIGN_UNIT,
            (CONTAINER, UNIT_PACKAGE, FOREIGN_UNIT),
            (UNIT_PACKAGE, FOREIGN_UNIT),
            id="foreign-unit-inside-the-units-package",
        ),
    ],
)
def test_a_candidate_cannot_vouch_for_a_vendor_unit_through_an_uncompared_reference(
    unit, unknown, unexpected
):
    """The escape through :func:`diff.compute_difference`, in the exact shapes the reviews drove:
    expected `unit_key: /Ref/Units/Rad`, candidate `unit_key` a unit of the candidate's own, both
    untranslatable, so `differing` is empty **by design** -- and the unit and its package are
    reported as unexpected rather than accounted for through that silence, whether the package
    is top-level, nested under the matched root, or the reference's own units package."""
    difference = _difference(
        expected=_expected_with_unit(),
        candidate=_candidate_with_unit(_unknown(*unknown), unit=unit),
    )

    assert difference.missing == ()
    assert difference.differing == ()
    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("unknown", key) for key in unexpected
    ]


@pytest.mark.parametrize(
    ("expected_tags", "accounted"),
    [
        pytest.param({EXPECTED_UNIT: "UNIT"}, {UNIT_PACKAGE, UNIT}, id="same-kind"),
        pytest.param({EXPECTED_UNIT: "SYSTEM"}, set(), id="stays-another-kind"),
        pytest.param({}, set(), id="stays-where-the-reference-carries-no-such-unmodelled-target"),
    ],
)
def test_rule_3_requires_the_target_to_be_of_the_expected_targets_kind(expected_tags, accounted):
    """The name corresponds in every row, so the kind is what decides. An expected target with no
    tag -- dangling, or modelled -- establishes no kind, and a correspondence that cannot be
    established admits nothing."""
    unknown = {**_unknown(UNIT_PACKAGE), **_unknown(UNIT, tag="UNIT")}
    index = diff.candidate_entity_index(_candidate_with_unit(unknown))

    assert _accounted(index, MATCHED, expected_tags) == accounted


def test_rule_3_admits_no_target_where_one_expected_target_is_spread_over_several():
    """One expected unit named by two matched data types is one unit. Both candidates naming one
    `Rad` is a correspondence, wherever it sits; each naming a `Rad` of its own is not, and neither
    copy -- nor the package above it -- is admitted, whichever the records are read in."""
    copy = "/Vendor/Units/Rad"

    def data_type(unit):
        return {"short_name": "T", "category": "VALUE", "compu_method_key": None, "unit_key": unit}

    keys = ("/Sut/Pkg/Types/A", "/Sut/Pkg/Types/B")
    matched = [("data_types", key, data_type(EXPECTED_UNIT)) for key in keys]

    def accounted(units, matched):
        return _accounted(
            {
                "data_types": {key: data_type(unit) for key, unit in zip(keys, units)},
                "unknown": _unknown(UNIT_PACKAGE, UNIT, VENDOR_UNIT_PACKAGE, copy),
            },
            matched,
        )

    assert accounted((UNIT, UNIT), matched) == {UNIT_PACKAGE, UNIT}
    assert accounted((copy, copy), matched) == {VENDOR_PACKAGE + "/Units", copy}
    assert accounted((UNIT, copy), matched) == set()
    assert accounted((UNIT, copy), matched[::-1]) == set()


def test_a_rebinding_among_units_the_reference_carries_is_accepted_and_reported_by_nothing():
    """The residual the correspondence accepts, stated so it is not mistaken for coverage.

    Two matched data types; the reference names `Rad` in `A` and `NoUnit` in `B`; the candidate
    re-binds `A` to `NoUnit` and carries no `Rad`. `NoUnit` is accounted for through `B`, whose
    reference corresponds; `A`'s re-bound field corresponds to nothing and admits nothing, but
    there is nothing left for it to admit -- and `unit_key` is compared by nothing, so the change
    is reported by nothing. Units are not facts of the contract: a unit reference is accounted for
    by correspondence but not compared. A limit of M3B-2a's fact scope, not of the accounting;
    an M3B/M4 item, named as such in `diff.py` and the calibration's plan."""
    no_unit = "/Sut/Pkg/Units/NoUnit"

    def data_type(name, unit):
        return {"short_name": name, "category": "VALUE", "compu_method_key": None, "unit_key": unit}

    index = {
        "data_types": {
            "/Sut/Pkg/Types/A": data_type("A", no_unit),
            "/Sut/Pkg/Types/B": data_type("B", no_unit),
        },
        "unknown": _unknown(UNIT_PACKAGE, no_unit),
    }
    matched = [
        ("data_types", "/Sut/Pkg/Types/A", data_type("A", EXPECTED_UNIT)),
        ("data_types", "/Sut/Pkg/Types/B", data_type("B", "/Ref/Units/NoUnit")),
    ]

    assert _accounted(index, matched) == {UNIT_PACKAGE, no_unit}


#: Rule 3 through every kind of reference-bearing field, not only a `KIND_KEY` one: each row
#: names a matched record, the field edit that makes it refer to a target, and the target in each
#: key space -- the same last segment on both sides, so the correspondence holds.
def _refer_from_data_element(records, target):
    records[INTERFACE]["data_elements"].append({"short_name": "Vnd", "type_key": target})


def _refer_from_endpoint(records, target):
    records[CONNECTOR]["endpoints"][0]["port_key"] = target


def _refer_from_ports(records, target):
    records[COMPONENT]["ports"].append(target)


@pytest.mark.parametrize(
    ("refer", "expected_target", "target"),
    [
        pytest.param(
            _refer_from_data_element,
            "/Ref/DataTypes/VendorType",
            "/Sut/Pkg/Types/VendorType",
            id="record-list-member-field-data_elements.type_key",
        ),
        pytest.param(
            _refer_from_endpoint,
            "/Ref/Composition/Other/In",
            "/Sut/Pkg/Comp/Other/In",
            id="record-list-member-field-endpoints.port_key",
        ),
        pytest.param(
            _refer_from_ports,
            "/Ref/Components/Epb/Extra",
            "/Sut/Pkg/Comp/Epb/Extra",
            id="key-list-components.ports",
        ),
    ],
)
def test_rule_3_follows_record_list_member_fields_and_key_lists(refer, expected_target, target):
    """A reference held inside a `record-list` member (`data_elements[].type_key`,
    `endpoints[].port_key`) or a `key-list` (`components.ports`) accounts for its target exactly as
    a `KIND_KEY` field does, because :func:`diff.referenced_keys` walks all three kinds on both
    records and rule 3 reads that walk. The unreferenced sibling in the same package stays, so the
    row is about the reference and not about the package."""
    expected = _expected_records()
    refer(expected, expected_target)
    records = _compare_doubles.graph_records(CANDIDATE_KEYS)
    refer(records, target)
    sibling = target + "Alike"
    index = diff.candidate_entity_index(
        _candidate_projection(records=records, unknown=_unknown(target, sibling))
    )

    assert _accounted(index, _matched(expected)) == {target}


def test_rule_3_corresponds_by_position_within_a_record_list():
    """The same field at the same position, not anywhere in the record: the candidate interface's
    third data element names `VendorType`, and it is accounted for when the expected interface's
    third data element names a `VendorType` too, not when its first does. A reference names one
    target, and the reference naming a type in one entry is no reason to admit what the candidate
    names in another."""
    target = "/Sut/Pkg/Types/VendorType"
    records = _compare_doubles.graph_records(CANDIDATE_KEYS)
    _refer_from_data_element(records, target)
    index = diff.candidate_entity_index(
        _candidate_projection(records=records, unknown=_unknown(target))
    )
    same_position = _expected_records()
    _refer_from_data_element(same_position, "/Ref/DataTypes/VendorType")
    other_position = _expected_records()
    other_position[INTERFACE]["data_elements"].insert(
        0, {"short_name": "Vnd", "type_key": "/Ref/DataTypes/VendorType"}
    )

    assert _accounted(index, _matched(same_position)) == {target}
    assert _accounted(index, _matched(other_position)) == frozenset()


def test_referenced_keys_walks_every_reference_bearing_field_in_shape_order():
    """The one walk of `RECORD_SHAPES` for reference targets, directly: `(field, position, member
    field, target)` in the shape's own field order, `None` skipped with its index kept, the
    position `None` for a `key` field and the member field `None` outside a `record-list`, and a
    record with no reference-bearing field yielding nothing."""
    records = _compare_doubles.graph_records(CANDIDATE_KEYS, unit_key=UNIT)
    component, port, interface, data_type = (
        CANDIDATE_KEYS[COMPONENT],
        CANDIDATE_KEYS[PORT],
        CANDIDATE_KEYS[INTERFACE],
        CANDIDATE_KEYS[DATA_TYPE],
    )

    assert diff.referenced_keys(records[COMPONENT], "components") == (
        ("ports", 0, None, port),
        ("ports", 1, None, CANDIDATE_KEYS[OTHER_PORT]),
    )
    assert diff.referenced_keys(records[PORT], "ports") == (
        ("interface_key", None, None, interface),
        ("owner_key", None, None, component),
    )
    assert diff.referenced_keys(records[INTERFACE], "interfaces") == (
        ("data_elements", 0, "type_key", data_type),  # `Raw`'s `None` at 1 is skipped
    )
    records[INTERFACE]["data_elements"].reverse()
    assert diff.referenced_keys(records[INTERFACE], "interfaces") == (
        ("data_elements", 1, "type_key", data_type),  # and skipping `Raw` at 0 shifts nothing
    )
    assert diff.referenced_keys(records[DATA_TYPE], "data_types") == (
        ("compu_method_key", None, None, CANDIDATE_KEYS[COMPU_METHOD]),
        ("unit_key", None, None, UNIT),
    )
    assert diff.referenced_keys(records[CONNECTOR], "connectors") == (
        ("endpoints", 0, "component_key", component),
        ("endpoints", 0, "port_key", CANDIDATE_KEYS[OTHER_PORT]),
        ("endpoints", 1, "component_key", component),
        ("endpoints", 1, "port_key", port),
    )
    assert diff.referenced_keys(records[COMPU_METHOD], "compu_methods") == ()
    assert diff.referenced_keys({"short_name": "x", "tag": "AR-PACKAGE"}, "unknown") == ()


def test_an_unknown_key_spelled_as_a_matched_key_is_accounted_for():
    """The edge where `unknown` and a modelled collection carry one spelling: the accounted set is
    seeded from the matched keys themselves, so the `unknown` twin of a matched interface is
    accounted for by construction. A reader that filed one element under two collections would
    otherwise report the entity it matched."""
    key = CANDIDATE_KEYS[INTERFACE]
    index = diff.candidate_entity_index(_candidate_projection(unknown=_unknown(key)))

    assert _accounted(index, MATCHED) == {key}


def test_the_closure_reads_the_accounted_set_and_not_only_the_matched_keys():
    """Rule 1 over `M` alone admits the unit's package by nothing: no matched key lies beneath it.
    Rule 1 over `A` admits it through the unit rule 3 admitted. The two are told apart by a world
    where the unit is *not* referenced, so rule 3 admits nothing and the package must stay."""
    unknown = _unknown(UNIT_PACKAGE, UNIT)
    referenced = diff.candidate_entity_index(_candidate_with_unit(unknown))
    unreferenced = diff.candidate_entity_index(_candidate_projection(unknown=unknown))

    assert _accounted(referenced, MATCHED) == {UNIT_PACKAGE, UNIT}
    assert _accounted(unreferenced, MATCHED) == frozenset()


def test_a_matched_key_is_looked_up_in_its_own_collection_for_rule_3():
    """A key spelled alike in two collections: the record rule 3 scans is the one in the collection
    the map bound, and a same-spelled record elsewhere with a reference of its own accounts for
    nothing. Otherwise an unmatched entity could vouch for a vendor target."""
    key = CANDIDATE_KEYS[DATA_TYPE]
    index = diff.candidate_entity_index(_candidate_projection(unknown=_unknown(UNIT)))
    index["ports"][key] = {
        "short_name": "x",
        "direction": None,
        "interface_key": UNIT,
        "owner_key": None,
    }
    # The expected record of each match names a `Rad` in the field the candidate record would be
    # scanned on, so the correspondence is not what tells the two apart.
    expected_data_type = _expected_records()[DATA_TYPE]
    expected_port = {
        "short_name": "x",
        "direction": None,
        "interface_key": EXPECTED_UNIT,
        "owner_key": None,
    }

    assert _accounted(index, [("data_types", key, expected_data_type)]) == set()
    assert _accounted(index, [("ports", key, expected_port)]) == {UNIT}


def test_rule_1_is_over_path_segments_and_not_characters():
    """`/Sut/Pk` is not above `/Sut/Pkg/Epb`: a package whose name merely starts a matched key's
    segment is accounted for by nothing."""
    index = diff.candidate_entity_index(_candidate_projection(unknown=_unknown("/Sut/Pk")))

    assert _accounted(index, MATCHED) == frozenset()


def test_an_accounted_unknown_entity_is_not_unexpected_and_an_unaccounted_one_is():
    """The exclusion, through :func:`diff.compute_difference`: the containers, the content and the
    referenced unit of a matched world are not unexpected, and a vendor package beside them is --
    together with everything it holds."""
    difference = _difference(
        expected=_expected_with_unit(),
        candidate=_candidate_with_unit(
            _unknown(
                ROOT_CONTAINER,
                CONTAINER,
                DATA_ELEMENT,
                BEHAVIOUR,
                UNIT_PACKAGE,
                UNIT,
                VENDOR_PACKAGE,
                VENDOR_CONTENT,
            )
        ),
    )

    assert difference.missing == ()
    assert difference.differing == ()
    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("unknown", VENDOR_PACKAGE),
        ("unknown", VENDOR_CONTENT),
    ]


def test_the_exclusion_is_over_the_unknown_collection_only():
    """A modelled collection's extras are unexpected exactly as before, however they sit in the key
    tree: a vendor port under the matched component, and a blueprint port -- a
    `PORT-PROTOTYPE-BLUEPRINT` the reader models as a port with no owner -- under a package that is
    itself accounted for. Being *content* of a matched entity accounts for an `unknown` key, never
    for one the reader modelled and the contract did not select."""
    difference = _difference(
        candidate=_candidate_projection(
            extra={
                "ports": {
                    CANDIDATE_KEYS[COMPONENT] + "/VendorPort": {
                        "short_name": "VendorPort",
                        "direction": "provided",
                        "interface_key": None,
                        "owner_key": CANDIDATE_KEYS[COMPONENT],
                    },
                    "/Sut/Pkg/Blueprints/EpbSwitchPos": {
                        "short_name": "EpbSwitchPos",
                        "direction": "required",
                        "interface_key": CANDIDATE_KEYS[INTERFACE],
                        "owner_key": None,
                    },
                }
            },
            unknown=_unknown(CONTAINER, "/Sut/Pkg/Blueprints"),
        )
    )

    assert [(e.collection, e.candidate_key) for e in difference.unexpected] == [
        ("ports", "/Sut/Pkg/Blueprints/EpbSwitchPos"),
        ("ports", CANDIDATE_KEYS[COMPONENT] + "/VendorPort"),
        ("unknown", "/Sut/Pkg/Blueprints"),
    ]


def test_nothing_is_accounted_for_when_nothing_matched():
    """A candidate in which no fact matched accounts for nothing: every `unknown` entity is
    unexpected, as every modelled one is missing. The rule cannot make an empty map lenient."""
    difference = _difference(
        candidate=_candidate_with_unit(_unknown(CONTAINER, DATA_ELEMENT, UNIT)),
        identity_map=_identity_map({}),
    )

    assert {e.candidate_key for e in difference.unexpected if e.collection == "unknown"} == {
        CONTAINER,
        DATA_ELEMENT,
        UNIT,
    }


# --------------------------------------------------------------------------
# The empty difference, which is what a clean comparison looks like.
# --------------------------------------------------------------------------


def test_a_candidate_matching_everything_produces_an_empty_difference():
    """An oracle that fires on everything is as useless as one that fires on nothing, and this is
    the half of that claim the difference can make on its own."""
    difference = _difference()
    assert difference == diff.Difference(missing=(), unexpected=(), differing=())
    assert difference.is_empty

    # Non-vacuity: the same comparison with one field changed is not empty.
    records = dict(_records(CANDIDATE_KEYS))
    records[RUNNABLE] = dict(records[RUNNABLE], symbol="Epb_Main_v2")
    assert not _difference(candidate=_candidate_projection(records=records)).is_empty
