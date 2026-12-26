"""The difference between an expected projection and a candidate one.

A **pure function of two projections and a map**. It returns what differs and asserts nothing about
whether that is acceptable: no severity, no policy, no verdict. That split is M3B-1b's own applied
one level up -- producing a graph is not judging it, and computing a difference is not judging it
either -- and it is what lets the oracle be the single place a judgement is made, and the single
place a reviewer has to look for one.

**Why the translation exists, which is the whole of this module's difficulty.** The two sides hold
keys from two different identifier spaces. A candidate key like `/Sut/Pkg/EpbSwitchPos` and an
expected key like `/Epb_ConfigI_Authored/PortInterfaces/EpbSwitchPos` name the same entity and share
not one character, and *every* reference-bearing field holds such a key: `interface_key`,
`owner_key`, `compu_method_key`, `unit_key`, `runnable_key`, a component's `ports` list, a data
element's `type_key` and both keys of every connector endpoint. Compared raw, essentially every
matched record reports a mismatch. That is not merely noisy -- it is *disabling*: the roadmap's
"wrong binding" seeded defect **is** an `interface_key` difference, and a comparator that reports
one on all ninety-one entities cannot detect it. So both sides are translated into `canonical_id`
space before anything is compared, each through its own lookup: the expected side through the
expected-key index this module derives from the projection it is given, the candidate side through
the authored identity map.

**The unmapped value.** The map is not required to be total, so a reference whose target it does not
bind is *untranslatable* rather than absent, and the two must not be confused: `None` already means
"the document names no reference here", and a candidate that dropped a `*-REF` entirely would
otherwise be indistinguishable from one pointing at an entity outside the map. :data:`UNMAPPED` is
therefore a singleton of its own, equal to itself and to nothing else, and a field where exactly one
side is untranslatable is reported with its own reason -- the oracle's `unmapped-reference-target`
-- rather than as a binding mismatch, which would send an assessor to fix a binding that may well be
correct. Untranslatable on *both* sides is silence, and the reason is the one the `dangling-
reference` rule gives about `unknown_entities`: it is the **ordinary** case on a healthy document,
not an edge one. Every `unit_key` is untranslatable, because the reader models no `units` collection
and no manifest fact can name one; so is every reference into an entity the narrowing dropped. On
the EPB reference compared against itself, 72 of the 77 non-null reference-bearing values are
untranslatable on both sides. Reporting them would put 72 findings on a candidate that *is* the
reference and make a clean comparison impossible -- and saying two values differ when the map cannot
say whether they do would invent information it does not carry.

**Order.** Every collection the projection carries is sorted by the reader except one, so treating
their order as significant would invent a difference on most candidates -- and the translation makes
that worse rather than better, since two lists sorted in key space need not stay sorted in
`canonical_id` space. `enum_literals` is the exception, and it is not an oversight in the others:
`COMPU-SCALES` is a sequence, which literal comes first is part of what a texttable means, and a
comparator that sorted it would erase a real difference. The schema's own field description says so.

**What participates.** On the expected side, narrowing has already dropped everything the manifest
does not name, so what arrives is exactly the selected facts. On the candidate side the rule is the
opposite: `unknown_entities` participates as *unexpected* carrying `unknown` as its collection --
vendor content there is precisely what a per-test policy acts on -- **except where the entity is
accounted for by something matched** (M3C-0). An `unknown` key is accounted for when it is a
container of a matched key, content of a matched entity, or the target of a reference field of a
matched record **where the expected record of that match names, in the same field at the same
position, a target of the same last segment and the same element kind**, one candidate target to
each expected one, closed over ancestry -- :func:`accounted_unknown_keys` states the three rules and
the closure. The exclusion exists because the first rule alone made `forbid` unsatisfiable by any
document, the reference included: `AR-PACKAGE` containers, the data elements of a matched interface
and the units a matched data type names are what an ARXML *is*, not vendor content, and M2's
generation rules give every `normal` case `forbid` with no allow-list. The exclusion is over the
`unknown` collection only: every unmatched key in a modelled collection -- a vendor interface, an
extra port, a blueprint port -- is unexpected exactly as before, and so is an `unknown` entity a
matched record refers to **that the reference does not name at that position, wherever it sits**: a
`unit_key` is untranslatable on both sides by design and compared by nothing, so a reference is not
a check, and a target the candidate alone names would otherwise carry itself and every package above
it into the accounting on the candidate's own word. Accounted for by correspondence is not compared,
and that residual is accepted and named: a matched data type re-bound from `Rad` to `NoUnit`, where
the reference carries both and other matched data types name `NoUnit`, is reported by nothing --
units are not facts of the contract, so a unit reference is accounted for by correspondence but
compared by nothing; a limit of M3B-2a's fact scope, not of the accounting, and an M3B/M4 item.
What this gives up, and says so: a vendor `SHORT-NAME`-bearing element
*inside* a matched entity that the reader does not model is not reported as `unexpected-entity`;
it surfaces only where a compared field of the matched record carries it -- an interface's
`data_elements` does (a vendor `VARIABLE-DATA-PROTOTYPE` is a `field-mismatch` there), a
composition's component prototypes do not (`components` models `ports` only).
`duplicate_entities` participates in `unexpected` **only where the map binds the colliding key to
nothing**. A colliding key the map does bind is Task 5's `identity-collision` and reporting it here
as well would describe one condition twice; a colliding key the map binds to *nothing* has no
`canonical_id` for that finding to cite, so leaving it out here as well would leave it reported by
nothing at all -- and a candidate could then take any entity out of the comparison by declaring it a
second time.

Reference-neutral, and nothing here reads a file, a clock or a policy. Two runs over the same inputs
return the same value, which is the property a re-run of an assessment needs and which a timestamp
anywhere in this module would destroy.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, cast

from tools.assessment.arxml import entities as entities_module
from tools.assessment.compare import expected as expected_module
from tools.assessment.compare import identity as identity_module

#: The collection tag an unmodelled candidate entity carries into a difference. Taken from the
#: expected side's own constant rather than spelled again, so the two halves of the comparison
#: cannot come to disagree about the word -- it is the member M3B-1b's committed occurrence-tag set
#: already carries, and a second spelling of it here would be inventing a ninth collection.
UNKNOWN_COLLECTION = expected_module.UNKNOWN_COLLECTION

#: Every collection a difference can name, in the graph schema's own order with `unknown` last.
#: Built from the reader's list rather than restated, for the reason that list is stated once:
#: a fourth spelling of it is free to omit one, which is exactly how a whole collection escapes a
#: comparison.
COMPARED_COLLECTIONS = tuple(entities_module.MODELLED_COLLECTIONS) + (UNKNOWN_COLLECTION,)


class _Unmapped:
    """The distinguished value a reference-bearing field takes when its target is outside the map.

    A singleton with identity comparison, so "equal only to another unmapped value" is true by
    construction rather than by a rule someone has to remember to apply. Deliberately not a string:
    a sentinel spelled `"<unmapped>"` is a value a document could also carry, and deliberately not
    `None`, which already means "the document names no reference here".
    """

    __slots__ = ()

    _instance = None

    def __new__(cls) -> _Unmapped:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "<unmapped>"

    __str__ = __repr__

    def __reduce__(self):
        # So a copied or pickled difference still holds *the* unmapped value rather than a second
        # object that would compare unequal to it.
        return (_Unmapped, ())


#: The one unmapped value. Compared with `is` wherever the distinction matters, and with `==`
#: wherever a whole translated record is compared -- both work, because the class has neither a
#: custom `__eq__` nor a second instance.
UNMAPPED = _Unmapped()

#: How a field is compared, which is a property of what the field *holds* rather than of its name.
#: Stated as a closed set so that a field added to the graph schema without a kind here fails
#: `test_the_record_shape_table_matches_the_committed_schema` rather than being compared as a plain
#: value -- which, for a reference-bearing field, would report a mismatch on every candidate.
KIND_VALUE = "value"
KIND_KEY = "key"
KIND_KEY_LIST = "key-list"
KIND_RECORD_LIST = "record-list"
KIND_SEQUENCE = "sequence"

FIELD_KINDS = frozenset((KIND_VALUE, KIND_KEY, KIND_KEY_LIST, KIND_RECORD_LIST, KIND_SEQUENCE))

#: The kinds whose members the projection sorts, and whose order is therefore the writer's rather
#: than the model's. `KIND_SEQUENCE` is deliberately absent: `enum_literals` is the one collection
#: whose order is model content.
ORDER_INSENSITIVE_KINDS = frozenset((KIND_KEY_LIST, KIND_RECORD_LIST))

#: Why one field of a matched pair differs. Closed, and in XAVET's own vocabulary, exactly as
#: `identity.IDENTITY_MAP_REFUSAL_REASONS` is -- a reason absent from it is not one this module may
#: produce, and :class:`FieldDifference` refuses to carry one. The two are kept apart because the
#: oracle turns them into two different finding kinds and an assessor acts on them differently: a
#: binding mismatch is something to fix in the document, and an untranslatable target is something
#: to fix in the map.
REASON_VALUE_MISMATCH = "value-mismatch"
REASON_UNMAPPED_REFERENCE_TARGET = "unmapped-reference-target"

FIELD_DIFFERENCE_REASONS = frozenset((REASON_VALUE_MISMATCH, REASON_UNMAPPED_REFERENCE_TARGET))


@dataclass(frozen=True)
class FieldSpec:
    """One field of one record shape, and how it is compared.

    `key_fields` names the reference-bearing members of a `record-list`'s items -- a data element's
    `type_key`, an endpoint's `component_key` and `port_key` -- and is empty for every other kind.
    """

    name: str
    kind: str
    key_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in FIELD_KINDS:
            raise ValueError(f"unknown field kind: {self.kind!r}")


def _value(name: str) -> FieldSpec:
    return FieldSpec(name, KIND_VALUE)


def _key(name: str) -> FieldSpec:
    return FieldSpec(name, KIND_KEY)


#: Every record shape, field by field, in the committed graph schema's own order.
#:
#: Stated as data rather than discovered by a naming convention (`endswith("_key")` and friends),
#: because the convention is not the contract: `unit_key` holds a key and `runnable_key` holds a
#: key, but nothing stops a future field from holding one under another name, and a comparator that
#: guessed would guess wrong silently. `test_the_record_shape_table_matches_the_committed_schema`
#: derives the same table from the schema's own `$ref`s and asserts equality, so this cannot drift
#: from the model it describes.
#:
#: `unknown` is here for completeness rather than for use: narrowing drops every unmodelled entity
#: from the expected side, so an unknown-collection record is never one half of a matched pair. It
#: is stated anyway so that the table covers the collection set a difference can name, and so that
#: the drift guard has something to check when the unknown record's own shape changes.
RECORD_SHAPES: Mapping[str, tuple[FieldSpec, ...]] = {
    "components": (
        _value("short_name"),
        _value("kind"),
        FieldSpec("ports", KIND_KEY_LIST),
    ),
    "ports": (
        _value("short_name"),
        _value("direction"),
        _key("interface_key"),
        _key("owner_key"),
    ),
    "interfaces": (
        _value("short_name"),
        _value("kind"),
        _value("is_service"),
        FieldSpec("data_elements", KIND_RECORD_LIST, ("type_key",)),
    ),
    "data_types": (
        _value("short_name"),
        _value("category"),
        _key("compu_method_key"),
        _key("unit_key"),
    ),
    "compu_methods": (
        _value("short_name"),
        _value("category"),
        FieldSpec("enum_literals", KIND_SEQUENCE),
    ),
    "connectors": (
        _value("short_name"),
        _value("kind"),
        FieldSpec("endpoints", KIND_RECORD_LIST, ("component_key", "port_key")),
    ),
    "runnables": (
        _value("short_name"),
        _value("symbol"),
        _key("owner_key"),
    ),
    "events": (
        _value("short_name"),
        _value("kind"),
        _key("runnable_key"),
        _value("period"),
        _key("owner_key"),
    ),
    UNKNOWN_COLLECTION: (
        _value("short_name"),
        _value("tag"),
    ),
}


@dataclass(frozen=True)
class FieldDifference:
    """One field of a matched pair that does not agree, with both translated values beside it.

    Both values are carried rather than a message about them, because the oracle writes the message
    and the description an assessor reads has to be able to name what was expected and what was
    found. They are the **translated** values -- `canonical_id`s, `None`, or :data:`UNMAPPED` -- so
    that a finding cites the identity a criterion can reach rather than a key of one document.
    """

    field: str
    reason: str
    expected: Any
    candidate: Any

    def __post_init__(self) -> None:
        if self.reason not in FIELD_DIFFERENCE_REASONS:
            raise ValueError(f"unknown field-difference reason: {self.reason!r}")


@dataclass(frozen=True)
class MissingEntity:
    """A selected fact with no counterpart in the candidate.

    Carries the expected key beside the `canonical_id` rather than instead of it: the `canonical_id`
    is what a finding cites to reach a criterion, and the expected key is what points at the bytes
    the reference actually wrote.
    """

    canonical_id: str
    expected_key: str
    collection: str


@dataclass(frozen=True)
class UnexpectedEntity:
    """A candidate entity no selected fact names.

    No `canonical_id`, because there is none -- that is the whole condition. Whether it is
    acceptable is the per-test policy's business and therefore the oracle's, not this module's.
    """

    candidate_key: str
    collection: str


@dataclass(frozen=True)
class DifferingEntity:
    """A matched pair whose records disagree, named down to the field.

    Field-level rather than presence-only, because presence-only comparison was rejected once
    already in the plan `tools/harness/expected.py` implements: a candidate reproducing every name
    while inverting a port's direction must fail.
    """

    canonical_id: str
    collection: str
    expected_key: str
    candidate_key: str
    fields: tuple[FieldDifference, ...]


@dataclass(frozen=True)
class Difference:
    """What differs between one expected projection and one candidate projection.

    Deliberately **not** a committed schema. Nothing outside the oracle reads a difference: the CLI
    writes a comparison result, and that is the artifact that crosses a boundary. A committed `$id`
    here would buy an `$id`, a fixture directory, two inventory entries and a packaging obligation,
    in exchange for a second spelling of these three tuples. The boundary the plan actually needs --
    that a difference carries no judgement -- is enforced by the absence of a severity field, which
    a test asserts over every dataclass in this module, and by Task 9's source scan.
    """

    missing: tuple[MissingEntity, ...]
    unexpected: tuple[UnexpectedEntity, ...]
    differing: tuple[DifferingEntity, ...]

    @property
    def is_empty(self) -> bool:
        """True where the candidate holds what the contract selected, and nothing else.

        A derived view rather than a fourth field, and the one place "clean" is spelled: the oracle
        reads the three tuples individually and never asks this, so its consumers are the suites --
        which is exactly where a spelling that forgot one of the three tuples would stop being
        caught.
        """
        return not (self.missing or self.unexpected or self.differing)


def expected_key_index(expected: expected_module.ExpectedProjection) -> dict[str, str]:
    """The expected side's own key -> `canonical_id` lookup, derived from the projection.

    Derived rather than authored: the expected key is a property of the current reference file and
    moves whenever the reference is re-derived, so an authored copy of this binding would be a
    second thing to keep in step with the reference. The authored binding is the *candidate* one,
    and it lives in `identity.py`.

    Built in `canonical_id` order and first-wins, so that in the degenerate case of two facts
    joining to one reference entity the lookup is a function of the manifest rather than of
    iteration order. Task 3's join is what makes that case rare; determinism here is what makes it
    harmless.
    """
    index: dict[str, str] = {}
    for canonical_id in sorted(expected.entities):
        index.setdefault(expected.entities[canonical_id].expected_key, canonical_id)
    return index


def candidate_entity_index(candidate: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The candidate projection as one collection -> key -> record index.

    `unknown_entities` is folded in under :data:`UNKNOWN_COLLECTION`, because a comparison needs one
    word for "which collection is this in" and the projection keys unmodelled entities separately.
    `duplicate_entities` is **not** folded in here: a colliding key has no single record, so there
    is nothing for a matched pair to be made of. It is not thereby invisible --
    :func:`duplicate_group_collections` puts every colliding key the map does not bind into
    `unexpected`, because otherwise a candidate could remove any entity from the comparison by
    declaring it twice.
    """
    collections = candidate.get("entities") or {}
    index = {
        collection: dict(collections.get(collection) or {})
        for collection in entities_module.MODELLED_COLLECTIONS
    }
    index[UNKNOWN_COLLECTION] = dict(candidate.get("unknown_entities") or {})
    return index


def merge_duplicate_groups(
    candidate: Mapping[str, Any],
) -> dict[str, tuple[tuple[str, ...], int]]:
    """`duplicate_entities` as one key -> `(collection tags, occurrence count)` mapping.

    **The** walk of that block, in this package. `consistency.duplicate_declarations` and
    :func:`duplicate_group_collections` are both written on top of it, and `consistency.py` imports
    `diff.py` rather than the reverse, which is why the single enumerator lives here. A second walk
    is not a style complaint: the first one this package grew merged per key and the second kept a
    per-group `collections[key] = ...`, so for two groups naming one key the two answers disagreed
    and the surviving collection depended on the order the array happened to be built in.

    **Merged by key, not reported per group.** `duplicate_entities` is an array whose committed
    schema does not make its keys unique, so two groups naming one key are representable. Counts are
    summed and collection tags unioned, because the question a count answers is how many times the
    *document* declares the key, not how many times whoever built the mapping split the record of
    it. The result is a function of the mapping's content and not of its order -- the rule
    `expected.merge_projections` states for the other half of a comparison, and the rule that makes
    two runs over one document produce not merely equal answers but identical ones.

    Sorted by key, and each key's tags sorted, for the reason every output in this milestone is.

    A group whose `key` is not a string is skipped, as everywhere else in this package: the
    committed projection schema constrains it, so that is a guard against a hand-built mapping
    rather than a path a read document can take. The count is the occurrences actually carried --
    `duplicate_group`'s `minItems: 2` is what makes it at least two for anything a reader produced,
    and the arithmetic here does not assume it, so a hand-built mapping gets a description of what
    it holds rather than a crash.
    """
    counts: dict[str, int] = {}
    tags: dict[str, set] = {}
    for group in candidate.get("duplicate_entities") or ():
        if not isinstance(group, Mapping) or not isinstance(group.get("key"), str):
            continue
        key = group["key"]
        occurrences = [
            occurrence
            for occurrence in (group.get("occurrences") or ())
            if isinstance(occurrence, Mapping)
        ]
        counts[key] = counts.get(key, 0) + len(occurrences)
        tags.setdefault(key, set()).update(
            occurrence["collection"]
            for occurrence in occurrences
            if isinstance(occurrence.get("collection"), str)
        )
    return {key: (tuple(sorted(tags[key])), counts[key]) for key in sorted(counts)}


def duplicate_group_collections(candidate: Mapping[str, Any]) -> dict[str, str]:
    """Every colliding key the candidate declares, and the one collection its occurrences agree on.

    :data:`UNKNOWN_COLLECTION` where they do not agree -- one path declared once as a port and once
    as something the reader does not model has no single collection, and naming either of the two
    would be picking one declaration over the other, which is the very thing a collision means
    nobody can do. Read off :func:`merge_duplicate_groups`, so "the occurrences agree" is a question
    about every occurrence of the key in the document rather than about one group of them.

    This exists because the difference has to be able to see a colliding key at all. A key in
    `duplicate_entities` is in no collection map, so nothing in :func:`candidate_entity_index` can
    reach it; without this, declaring an entity **twice** would remove it from the comparison
    entirely, and two lines of XML in a document the assessed party writes would hide arbitrary
    content from the difference.
    """
    return {
        key: (tags[0] if len(tags) == 1 else UNKNOWN_COLLECTION)
        for key, (tags, _) in merge_duplicate_groups(candidate).items()
    }


def referenced_keys(
    record: Mapping[str, Any], collection: str
) -> tuple[tuple[str, Optional[int], Optional[str], str], ...]:
    """Every `(field, position, member field, target key)` this record actually holds, in the
    shape's own field order; the position is `None` for a `key` field and the index within the
    list for a `key-list` entry or a `record-list` member, and the member field is `None` outside
    a `record-list`.

    **The** walk of :data:`RECORD_SHAPES` for reference targets, in this package.
    `consistency._referenced_keys` formats it into field paths and :func:`accounted_unknown_keys`
    reads its targets, and both are written on top of it rather than beside it: two walks
    dispatching on the same three kinds would be two lists one step from the schema, and a kind
    handled in one and not the other would fail nothing -- an unscanned reference simply never
    produces a finding, and an unscanned target is simply never accounted for. The position is
    carried because the accounting's rule 3 is a correspondence between the two records of a
    match, and *which* entry of a list a reference sits in is part of what it corresponds to;
    `consistency` names the field and drops it.

    Driven by the table rather than by a naming convention: `endswith("_key")` would be right about
    eight fields today and wrong about `ports`, which holds keys under a name that does not say so.
    `None` is skipped, because the graph schema's `nullable_key` says `null` means the document
    names no reference here, never that one failed to resolve -- the entry keeps its index, so a
    skipped member shifts nothing after it.
    """
    found: list[tuple[str, Optional[int], Optional[str], str]] = []
    for spec in RECORD_SHAPES[collection]:
        value = record.get(spec.name)
        if spec.kind == KIND_KEY:
            if isinstance(value, str):
                found.append((spec.name, None, None, value))
        elif spec.kind == KIND_KEY_LIST:
            if isinstance(value, (list, tuple)):
                found.extend(
                    (spec.name, index, None, member)
                    for index, member in enumerate(value)
                    if isinstance(member, str)
                )
        elif spec.kind == KIND_RECORD_LIST:
            if isinstance(value, (list, tuple)):
                for index, member in enumerate(value):
                    if not isinstance(member, Mapping):
                        continue
                    for field in spec.key_fields:
                        target = member.get(field)
                        if isinstance(target, str):
                            found.append((spec.name, index, field, target))
    return tuple(found)


def accounted_unknown_keys(
    candidate_index: Mapping[str, Mapping[str, Any]],
    matched: Iterable[tuple[str, str, Mapping[str, Any]]],
    expected_tags: Mapping[str, str],
) -> frozenset[str]:
    """The `unknown`-collection keys that something matched accounts for, and so are not unexpected.

    The **accounted set** `A` starts as the matched candidate keys `M` -- the keys the identity map
    bound to an expected entity that the candidate holds, given as `(collection, candidate key,
    expected record)` triples -- and grows to a fixed point. An `unknown` key `k` is accounted for
    when it is in `A` at the fixed point, which admits it by any of three rules:

    1. `k` is a proper path-prefix of some `a` in `A` -- a container (an `AR-PACKAGE`), **including
       the container of a key admitted by rules 2 or 3**. That is what makes `/Epb_ConfigI/Units`
       accounted once its units are; without the closure the plan's review measured exactly that
       one key surviving on the calibrated reference.
    2. some `m` in `M` is a proper path-prefix of `k` -- content of a matched entity: a data
       element the reader records both inside its interface and as an `unknown` entity of its own,
       an internal behaviour, a component prototype of a matched composition.
    3. `k` is the value of a reference field of some matched candidate record -- a unit, a
       referenced unmodelled target -- **and the expected record of that match names, in the same
       field at the same position, a target whose last path segment is `k`'s and whose element
       tag is `k`'s**: the candidate refers to what the reference refers to there. The reference's
       tags are `expected_tags` (:attr:`expected.ExpectedProjection.unknown_tags`). And **one
       expected target corresponds to one candidate target** across every match: where the matched
       records spread it over several, none of them is admitted. The fields are
       :data:`RECORD_SHAPES`'s, walked by :func:`referenced_keys` over both records, and the matched *candidate* records
       are looked up in `candidate_index`, each matched key in **its own** collection, because a
       key may be spelled alike in two collections and the record rule 3 scans has to be the one
       the map actually bound; the expected record travels with the key, since only
       :func:`compute_difference` holds both halves of a match.

    Rule 3 is a correspondence, not a vouch. A reference is not a check: `unit_key` is
    untranslatable on both sides by design (the module docstring, *The unmapped value*) and
    :func:`compare_records` reports nothing for it, so a matched data type re-bound to a unit of
    the candidate's own invention differs in no compared field -- and if the reference alone
    admitted its target, rule 1 would then admit every package above it, and a vendor package
    would be carried on the candidate's own word with zero findings under any policy. Where that
    unit sits is no test of it: requiring the target's package to hold matched content, as the
    rule was first tightened, closed the escape for a top-level `/Vendor` only, because every key
    a candidate writes sits under one root and `/Epb_ConfigI/VendorUnits/Evil`, or an `Evil` put
    inside the candidate's own `Units` package, qualified through that root. What the expected
    record names is the one thing the candidate does not write. `/Epb_ConfigI/Units/Rad` qualifies
    because the reference's `Ag1` names `/Epb_ConfigI/Units/Rad` in its `unit_key` too; every
    `Evil` fails, wherever it sits, because nothing the reference names at that position ends in
    `Evil`. Last segments rather than whole keys, because the two sides are two identifier spaces
    (`/Ref/Units/Rad` against `/Sut/Pkg/Units/Rad`) and no map binds a unit; the same position
    rather than any position of the record, because a reference names one target and the
    reference's `data_elements[1]` naming a type is no reason to admit what the candidate's
    `data_elements[0]` names.

    The tag as well as the name, because a name is not a kind: a `unit_key` re-bound to a
    `BSW-MODULE-DESCRIPTION` the vendor called `Rad` ends in the reference's own segment, and by
    name alone it was admitted with every package above it. An expected target absent from
    `expected_tags` -- dangling in the reference, or an entity the reader models -- has no
    unmodelled kind for `k` to share, so it admits nothing. *Where* a target of the right name and
    kind sits stays no test of it: the layout of a candidate's packages is its exporter's choice.

    One to one, because nine matched data types name the reference's single `NoUnit`, and judged
    one reference at a time each could name a `NoUnit` of its own in a vendor package of its own,
    every one of them admitted. An exporter may put the unit anywhere, but it is one unit. Where
    the candidate names several, all are reported rather than all but one: nothing here says which
    is the reference's, and choosing by count or by spelling would be a guess stated as a finding.

    What the correspondence accepts, and says so: a matched record re-bound to a unit the
    reference carries and names *elsewhere* -- `Rad` to `NoUnit`, where other matched data types
    name `NoUnit` at their own `unit_key` -- is reported by nothing. `NoUnit` is accounted for
    through those records, the re-bound field corresponds to nothing and so admits nothing, and no
    compared field sees the change: units are not facts of the contract, so a unit reference is
    accounted for by correspondence but compared by nothing. That is a limit of M3B-2a's fact
    scope, not of the accounting, and an M3B/M4 item.

    Rules 2 and 3 read `M` only; rule 1 reads `A`. A prefix of a prefix of `a` is itself a prefix of
    `a`, so the fixed point is reached in one pass over the prefixes of everything rules 2 and 3
    admitted, and the closure terminates after at most the depth of the key tree by construction.

    What this refuses to admit is as deliberate as what it admits: an `unknown` key under an
    unmatched package has no `a` above it, no `m` below it and no reference to it the expected
    record echoes, so it stays unexpected -- a vendor package with its own content is exactly what
    a policy acts on. Nothing here reads a modelled collection's keys as candidates: the exclusion
    is over `unknown` only, and an unmatched interface, port or blueprint is reported as before.
    """
    unknown = candidate_index.get(UNKNOWN_COLLECTION) or {}
    matched = list(matched)
    matched_only: set[str] = {key for _, key, _ in matched}

    accounted: set[str] = set(matched_only)
    for key in unknown:
        if any(_is_proper_prefix(m, key) for m in matched_only):
            accounted.add(key)  # rule 2
    corresponding: dict[str, set[str]] = {}  # expected target -> the candidate targets it has
    for collection, key, expected_record in matched:
        record = (candidate_index.get(collection) or {}).get(key)
        if not isinstance(record, Mapping):
            continue
        named = {entry[:3]: entry[3] for entry in referenced_keys(expected_record, collection)}
        for field, position, member_field, target in referenced_keys(record, collection):
            if target not in unknown:
                continue
            expected_target = named.get((field, position, member_field))
            if _corresponds(expected_target, target) and (
                expected_tags.get(cast(str, expected_target)) == unknown[target]["tag"]
            ):
                corresponding.setdefault(cast(str, expected_target), set()).add(target)
    for targets in corresponding.values():
        if len(targets) == 1:
            accounted.update(targets)  # rule 3
    containers = {prefix for key in accounted for prefix in _proper_prefixes(key)}
    accounted.update(key for key in unknown if key in containers)  # rule 1, closed
    return frozenset(key for key in unknown if key in accounted)


def _corresponds(expected_target: Optional[str], target: str) -> bool:
    """True where the expected record names a target at this position and its last path segment
    is `target`'s: `/Ref/Units/Rad` corresponds to `/Sut/Pkg/Units/Rad`, `None` (the reference
    names nothing here) and `/Ref/Units/Rad` against `/Sut/Pkg/Units/Evil` do not."""
    return expected_target is not None and _last_segment(expected_target) == _last_segment(target)


def _last_segment(key: str) -> str:
    """The name a key ends in -- the one part of a reference the two identifier spaces share."""
    return key.rsplit("/", 1)[-1]


def _is_proper_prefix(prefix: str, key: str) -> bool:
    """True where `prefix` names an ancestor of `key` in path space: a segment boundary, never a
    character-level prefix, so `/Sut/Pkg` is above `/Sut/Pkg/Epb` and not above `/Sut/PkgOther`."""
    return key.startswith(prefix + "/")


def _proper_prefixes(key: str) -> set[str]:
    """Every non-empty `prefix` for which :func:`_is_proper_prefix` holds of `key` -- the same
    rule, enumerated, so the two cannot disagree about what an ancestor is on a key rooted or
    not: `/a/b/c` -> `/a`, `/a/b`; `a/b/c` -> `a`, `a/b`."""
    return {key[:index] for index, char in enumerate(key) if char == "/" and index > 0}


def translate_record(
    record: Mapping[str, Any],
    *,
    collection: str,
    resolve: Callable[[str], Optional[str]],
) -> dict[str, Any]:
    """`record` with every reference-bearing position translated into `canonical_id` space.

    `resolve` is the side's own lookup -- :func:`expected_key_index`'s `get` for the expected side,
    `IdentityMap.canonical_id_for` for the candidate side -- and it is a parameter rather than a
    branch on which side is being translated, because the two sides must be translated by *one*
    piece of code. A translation with a side-specific branch is a translation that can be wrong on
    one side only, which is the hardest kind of difference to see: it looks exactly like a defect in
    the document being assessed.

    A value that is not a key stays as it is. A key the lookup does not bind becomes
    :data:`UNMAPPED`. `None` stays `None`, because "the document names no reference here" is a fact
    about the model that a comparison must be able to see.
    """
    translated: dict[str, Any] = {}
    for spec in RECORD_SHAPES[collection]:
        translated[spec.name] = _translate_field(record.get(spec.name), spec, resolve)
    return translated


def compare_records(
    expected_record: Mapping[str, Any],
    candidate_record: Mapping[str, Any],
    *,
    collection: str,
    resolve_expected: Callable[[str], Optional[str]],
    resolve_candidate: Callable[[str], Optional[str]],
) -> tuple[FieldDifference, ...]:
    """The fields of one matched pair that do not agree, in the record shape's own field order.

    Both records are translated first and compared afterwards, never the reverse: comparing raw and
    translating only the fields that differed would report a mismatch and then explain it away,
    which is the same behaviour with a worse audit trail.

    Translated *by* :func:`translate_record`, on both sides, rather than by a second loop here. That
    function's own docstring is the argument for it -- the two sides must be translated by one piece
    of code, or a translation can be wrong on one side only, which looks exactly like a defect in
    the document being assessed -- and a second loop spelling the same walk was the way that
    guarantee could quietly stop holding.
    """
    translated_expected = translate_record(
        expected_record, collection=collection, resolve=resolve_expected
    )
    translated_candidate = translate_record(
        candidate_record, collection=collection, resolve=resolve_candidate
    )
    differences: list[FieldDifference] = []
    for spec in RECORD_SHAPES[collection]:
        left = translated_expected[spec.name]
        right = translated_candidate[spec.name]
        if spec.kind in ORDER_INSENSITIVE_KINDS:
            left = _ordered(left)
            right = _ordered(right)
        if left == right:
            continue
        differences.append(
            FieldDifference(
                field=spec.name,
                reason=_reason(left, right),
                expected=left,
                candidate=right,
            )
        )
    return tuple(differences)


def compute_difference(
    *,
    expected: expected_module.ExpectedProjection,
    candidate: Mapping[str, Any],
    identity_map: identity_module.IdentityMap,
) -> Difference:
    """What differs between the scope-selected expected projection and one candidate projection.

    A match is a pair of records **of one shape**: the map's binding is looked up inside the
    collection the expected entity belongs to, so a `canonical_id` bound to a key the candidate
    declares as some other kind of entity is reported as a missing fact *and* an unexpected entity
    rather than as a matched pair differing in every field. Both halves are true, each is separately
    actionable, and neither describes a port by listing the ways it is not an interface.

    An `unknown`-collection key that something matched accounts for -- a container, content of a
    matched entity, a referenced target the expected record of the match names too, closed over
    ancestry -- is not unexpected; :func:`accounted_unknown_keys` is the rule and the reason. Every
    unmatched key in a modelled collection is.

    Every tuple returned is sorted -- `missing` and `differing` by `canonical_id`, `unexpected` by
    `(collection, candidate key)` -- so that two runs over the same inputs produce not merely equal
    results but identical ones.
    """
    resolve_expected = expected_key_index(expected).get
    resolve_candidate = identity_map.canonical_id_for
    candidate_entities = candidate_entity_index(candidate)

    missing: list[MissingEntity] = []
    differing: list[DifferingEntity] = []
    # `(collection, candidate key, expected record)` triples: the accounting looks each matched
    # candidate record up in the collection the map bound it in and reads the expected record
    # beside it, since its rule 3 is a correspondence between the two halves of a match -- and this
    # is the one place that holds both. The bare-key view below is what the `unexpected` walk reads.
    matched: list[tuple[str, str, Mapping[str, Any]]] = []

    for canonical_id in sorted(expected.entities):
        entity = expected.entities[canonical_id]
        candidate_key = identity_map.candidate_key_for(canonical_id)
        record = None
        if candidate_key is not None:
            record = candidate_entities.get(entity.collection, {}).get(candidate_key)
        if record is None:
            missing.append(
                MissingEntity(
                    canonical_id=canonical_id,
                    expected_key=entity.expected_key,
                    collection=entity.collection,
                )
            )
            continue
        # A record was found, so the map bound a key.
        matched.append((entity.collection, cast(str, candidate_key), entity.record))
        fields = compare_records(
            entity.record,
            record,
            collection=entity.collection,
            resolve_expected=resolve_expected,
            resolve_candidate=resolve_candidate,
        )
        if fields:
            differing.append(
                DifferingEntity(
                    canonical_id=canonical_id,
                    collection=entity.collection,
                    expected_key=entity.expected_key,
                    candidate_key=cast(str, candidate_key),
                    fields=fields,
                )
            )

    matched_keys = {key for _, key, _ in matched}
    accounted = accounted_unknown_keys(candidate_entities, matched, expected.unknown_tags)
    unexpected: list[UnexpectedEntity] = [
        UnexpectedEntity(candidate_key=key, collection=collection)
        for collection in COMPARED_COLLECTIONS
        for key in sorted(candidate_entities.get(collection, {}))
        if key not in matched_keys and not (collection == UNKNOWN_COLLECTION and key in accounted)
    ]
    # A colliding key the map *binds* is `consistency.identity_collisions`' own finding and stays
    # out of here, which is what keeps one condition one finding. A colliding key the map binds to
    # nothing has no `canonical_id` for that finding to cite, so if it were left out here as well it
    # would be reported by nothing at all -- and declaring an entity twice would be a two-line way
    # of removing it from the comparison.
    unexpected.extend(
        UnexpectedEntity(candidate_key=key, collection=collection)
        for key, collection in duplicate_group_collections(candidate).items()
        if key not in matched_keys and identity_map.canonical_id_for(key) is None
    )
    unexpected.sort(
        key=lambda entry: (COMPARED_COLLECTIONS.index(entry.collection), entry.candidate_key)
    )
    return Difference(
        missing=tuple(missing), unexpected=tuple(unexpected), differing=tuple(differing)
    )


def _translate_field(value: Any, spec: FieldSpec, resolve: Callable[[str], Optional[str]]) -> Any:
    """One field's value, translated according to its kind.

    A value of the wrong shape is returned unchanged rather than coerced -- a `ports` field holding
    a string is not a key list, and reporting the difference is more honest than inventing a reading
    of it. The projection is schema-valid by the time it reaches here, so this is a guard rather
    than a path.
    """
    if spec.kind == KIND_KEY:
        return _translate_key(value, resolve)
    if spec.kind == KIND_KEY_LIST:
        if not isinstance(value, (list, tuple)):
            return value
        return tuple(_translate_key(member, resolve) for member in value)
    if spec.kind == KIND_RECORD_LIST:
        if not isinstance(value, (list, tuple)):
            return value
        return tuple(_translate_member(member, spec, resolve) for member in value)
    if spec.kind == KIND_SEQUENCE:
        if not isinstance(value, (list, tuple)):
            return value
        return tuple(value)
    return value


def _translate_key(value: Any, resolve: Callable[[str], Optional[str]]) -> Any:
    """A key in one document's space as the identity it names, or :data:`UNMAPPED`.

    `None` survives as `None`: the schema's `nullable_key` says `null` means the document names no
    reference, never that a reference failed to resolve, and a comparison has to be able to see that
    one side named one and the other did not.
    """
    if value is None or not isinstance(value, str):
        return value
    canonical_id = resolve(value)
    return UNMAPPED if canonical_id is None else canonical_id


def _translate_member(member: Any, spec: FieldSpec, resolve: Callable[[str], Optional[str]]) -> Any:
    """One member of a record list, with its own key fields translated and the rest left alone."""
    if not isinstance(member, Mapping):
        return member
    translated = dict(member)
    for field in spec.key_fields:
        if field in translated:
            translated[field] = _translate_key(translated[field], resolve)
    return translated


def _reason(left: Any, right: Any) -> str:
    """Why two translated values differ: a real disagreement, or an untranslatable target.

    One rule for scalars and collections alike. The *residual* -- what each side holds that the
    other does not -- is computed first, and the reason is `unmapped-reference-target` exactly where
    one side's residual involves an untranslatable target and the other's does not. For a scalar
    that reduces to "one of the two is :data:`UNMAPPED`", which is the plan's own wording; for a
    collection it says the same thing about the members that actually disagree, so a list whose
    disagreement is a genuinely different identity is still reported as a mismatch even if some
    other member of it happens to be unmapped.
    """
    left_only, right_only = _residual(left, right)
    if _involves_unmapped(left_only) != _involves_unmapped(right_only):
        return REASON_UNMAPPED_REFERENCE_TARGET
    return REASON_VALUE_MISMATCH


def _residual(left: Any, right: Any) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """What each side holds that the other does not, as multisets rather than as sets.

    Multisets because a member stated twice is a difference from a member stated once, and the
    graph schema's `key_list` is explicitly not `uniqueItems` -- a candidate naming one key twice is
    describing a defect, and collapsing the repeat would deny the comparator the evidence.
    """
    if not isinstance(left, tuple) or not isinstance(right, tuple):
        return (left,), (right,)
    return _subtract(left, right), _subtract(right, left)


def _subtract(members: tuple[Any, ...], other: tuple[Any, ...]) -> tuple[Any, ...]:
    """`members` with one occurrence removed for each matching occurrence in `other`."""
    available = Counter(_ordering_key(member) for member in other)
    residual: list[Any] = []
    for member in members:
        signature = _ordering_key(member)
        if available[signature]:
            available[signature] -= 1
        else:
            residual.append(member)
    return tuple(residual)


def _involves_unmapped(value: Any) -> bool:
    """Whether an untranslatable target appears anywhere inside `value`."""
    if value is UNMAPPED:
        return True
    if isinstance(value, Mapping):
        return any(_involves_unmapped(member) for member in value.values())
    if isinstance(value, (list, tuple)):
        return any(_involves_unmapped(member) for member in value)
    return False


def _ordered(value: Any) -> Any:
    """A collection whose order is the writer's, put into one order both sides will agree on.

    Sorted by :func:`_ordering_key` rather than by the members themselves, because a translated
    member can be a mapping or carry :data:`UNMAPPED`, and neither is comparable with `<`. Applied
    **after** translation on purpose: two lists sorted by the reader in key space need not still be
    sorted once each side's keys become identities, so sorting the raw records would leave exactly
    the order difference this exists to remove.
    """
    if not isinstance(value, tuple):
        return value
    return tuple(sorted(value, key=_ordering_key))


def _ordering_key(value: Any) -> Any:
    """A total, deterministic ordering over every value a translated record can hold.

    Type-ranked first, so values of different types order consistently instead of raising, and
    recursive, so a mapping orders by its own fields. Hashable throughout, which is what lets
    :func:`_subtract` count occurrences of members that are themselves mappings.
    """
    if value is None:
        return (0,)
    if value is UNMAPPED:
        return (1,)
    if isinstance(value, bool):
        return (2, value)
    if isinstance(value, str):
        return (3, value)
    if isinstance(value, (int, float)):
        return (4, value)
    if isinstance(value, (list, tuple)):
        return (5, tuple(_ordering_key(member) for member in value))
    if isinstance(value, Mapping):
        return (6, tuple((str(name), _ordering_key(value[name])) for name in sorted(value)))
    return (7, repr(value))
