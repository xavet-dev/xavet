"""What one candidate document says about itself.

`diff.py` answers a question about **two** documents. This module answers questions about **one**,
and that is the whole reason it exists as a module rather than as three more branches of the
difference.

Consider the roadmap's "invalid reference" seeded defect: an `interface_key` naming a key nothing in
the document defines. M3B-1b emits such a key on purpose -- the graph schema's `nullable_key` says
"a `*-REF` is resolved to the key it names whether or not that key exists -- a dangling reference is
data, and exactly the kind of defect M3B-2 exists to report" -- so by the time a projection reaches
a comparison, the defect is sitting in a record waiting to be noticed. Now try to notice it *through
the difference*. The candidate's untranslatable key becomes :data:`diff.UNMAPPED`, and whether that
ever surfaces depends entirely on what the **expected** side happens to hold in the same field: it
is reported as an `unmapped-reference-target` against a matched pair, dropped in silence where the
expected side is untranslatable too, and never seen at all where the entity holding it matched
nothing. A property of one document would have become contingent on another. So the check reads the
candidate projection alone, and :func:`reference_issues` takes exactly one argument -- which makes
"this consulted the expected side" unwritable rather than merely untrue today.

Four conditions live here, and the distinctions between them are the substance:

* **`dangling-reference`** -- a key the document defines *nowhere*: not in `entities`, not in
  `unknown_entities`. An entity the reader could not model is still an entity the document declares,
  so a reference into `unknown_entities` resolves; that is the ordinary fate of every `UNIT-REF`,
  since the reader models no `units` collection, and treating it as dangling would fire a finding on
  a healthy document.
* **`ambiguous-reference`** -- a key that resolves *only* into `duplicate_entities`. The document
  declares it; what it fails to do is say which of the two declarations was meant. Calling that
  dangling would be a misnomer with a cost: it would send an assessor hunting for an element that is
  in the file twice. It is still reported, because an identity that cannot be resolved is one that
  cannot be compared, and an oracle saying nothing would be claiming the reference had been checked.
* **`duplicate-declaration`** -- the plainest of the four, and the one added last: the candidate
  document declares one key more than once. It is stated about the *key*, needs neither the map nor
  the expected side nor a policy, and :func:`duplicate_declarations` therefore takes one argument
  and returns one entry per duplicated key, unconditionally -- per key rather than per group,
  because `duplicate_entities` is an array whose committed schema does not make its keys unique.
  That unconditionality is the point. The two statements below it are both contingent --
  `identity-collision` needs the map to bind the key, and the difference's `unexpected` entry for
  such a key is waived by an allow-list naming it -- so before this condition existed, a duplicate
  whose key the assessor's policy allow-listed was reported by nothing at all. An allow-list says
  an entity is *permitted*; it does not say that
  declaring it *twice* is, and a duplicated declaration makes the graph unreliable about that key
  whether or not the entity itself is welcome.
* **`identity-collision`** -- the one condition that needs the map: a bound `canonical_id` whose
  candidate key landed in `duplicate_entities` rather than in `entities`. This is the roadmap's
  "identity mismatch" seeded defect, and it is a condition of the **document**. The map cannot cause
  it: Task 1 made two candidate keys for one fact unrepresentable by keying `entries` on
  `canonical_id`, and Task 2's loader refuses the converse. It is the *consequence* of a
  `duplicate-declaration`, not a restatement of it -- which fact the contract selected became
  unreachable -- so both are emitted for a bound key and neither suppresses the other.

And one rule about how those interact with the difference. **A collision suppresses the missing
report for the same `canonical_id`** (:func:`suppress_collided_missing`). A colliding key puts *none*
of its occurrences in `entities`, so a fact bound to one is by construction absent from the place the
difference looks -- meaning the difference *always* also calls it missing. Emitting both describes
one condition twice, misdirects the reader toward "the entity is not there" when it is there twice,
and inflates the finding count that Task 8's "and no others" fixtures are counted against. The
collision is the more specific statement and wins.

Which positions hold references is not restated here. It is derived from `diff.RECORD_SHAPES`, whose
own drift guard derives the same table from the committed graph schema's `$ref`s -- so a field that
gains a key without gaining coverage fails a test rather than going unchecked. A second hand-written
list is exactly what that guard exists to prevent, and this module was the second list's most likely
home: the plan's own field list for this task omitted `component_fields.ports` until Task 4 put it
back.

Reference-neutral, and pure in the same sense `diff.py` is: no clock, no filesystem, no policy. What
a condition is *worth* is the oracle's judgement, and nothing here carries a severity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, cast

from tools.assessment.compare import diff as diff_module
from tools.assessment.compare import identity as identity_module

#: Why a reference cannot be followed. Closed, and in XAVET's own vocabulary exactly as
#: `diff.FIELD_DIFFERENCE_REASONS` and `identity.IDENTITY_MAP_REFUSAL_REASONS` are: a reason absent
#: from it is not one this module may produce, and :class:`ReferenceIssue` refuses to carry one. The
#: two members map one-to-one onto two finding kinds because an assessor does two different things
#: about them -- one is a missing element to add, the other a duplicated element to disambiguate.
REASON_DANGLING_REFERENCE = "dangling-reference"
REASON_AMBIGUOUS_REFERENCE = "ambiguous-reference"

REFERENCE_ISSUE_REASONS = frozenset((REASON_DANGLING_REFERENCE, REASON_AMBIGUOUS_REFERENCE))

#: How a record-list member's reference is named in a finding: `endpoints[].port_key`, never
#: `endpoints[0].port_key`. Positional on purpose it is not -- the graph schema's `key` excludes `[`
#: and `]` precisely so a structural address cannot be written where an identity is expected, and
#: these lists are sorted by the writer, so an index would name a different member the moment the
#: document was reordered. The member is identified by the target key beside the field instead.
MEMBER_FIELD_TEMPLATE = "{name}[].{field}"


def _referenced_keys(record: Mapping[str, Any], collection: str) -> tuple[tuple[str, str], ...]:
    """Every `(field path, target key)` this record actually holds, in the shape's own field order.

    A formatting of `diff.referenced_keys` -- **the** walk of `diff.RECORD_SHAPES` for reference
    targets, shared with the difference's own accounting of `unknown` entities -- rather than a
    second walk of the same table. Driven by the table rather than by a naming convention:
    `endswith("_key")` would be right about eight fields today and wrong about `ports`, which holds
    keys under a name that does not say so, and wrong again about any future field that follows it
    -- and being wrong here is silent, since an unscanned reference simply never produces a finding.

    `None` is skipped there: the graph schema's `nullable_key` says `null` means the document names
    no reference here, never that one failed to resolve, and reporting it would fire on every
    optional binding a candidate legitimately leaves unbound. A `record-list` member's field is
    addressed by :data:`MEMBER_FIELD_TEMPLATE`; the position the walk carries for the accounting's
    correspondence is dropped, since the template names the field and not the entry.
    """
    return tuple(
        (
            field
            if member_field is None
            else MEMBER_FIELD_TEMPLATE.format(name=field, field=member_field),
            target,
        )
        for field, _, member_field, target in diff_module.referenced_keys(record, collection)
    )


#: The value a probe record puts in every reference-bearing position. Any string does; it is never
#: looked up, only walked past.
_PROBE_KEY = "/probe"


def _probe_record(collection: str) -> dict[str, Any]:
    """A record of `collection`'s shape carrying a key in **every** position that can hold one."""
    record: dict[str, Any] = {}
    for spec in diff_module.RECORD_SHAPES[collection]:
        if spec.kind == diff_module.KIND_KEY:
            record[spec.name] = _PROBE_KEY
        elif spec.kind == diff_module.KIND_KEY_LIST:
            record[spec.name] = [_PROBE_KEY]
        elif spec.kind == diff_module.KIND_RECORD_LIST:
            record[spec.name] = [dict.fromkeys(spec.key_fields, _PROBE_KEY)]
    return record


def _reference_positions() -> dict[str, tuple[str, ...]]:
    """Every position holding a key, per collection, derived from `diff.RECORD_SHAPES`.

    Derived rather than listed. `diff.RECORD_SHAPES` is itself checked against the committed graph
    schema's own `$ref`s, so a field that gains a key reaches this check without anyone editing
    anything -- and a hand-written list here would be free to omit one silently, which is precisely
    how `component_fields.ports` went missing from the plan's own field list for this task.

    Derived by running :func:`_referenced_keys` -- *the* scanner, the one the check itself uses --
    over a record carrying a key in every position, rather than by a second walk of the same table.
    Two walks dispatching on the same three kinds and formatting the same template would be two
    lists again, one step further from the schema: a kind handled in one and not in the other would
    fail nothing. Here the published coverage list is the scanner's own output, so it cannot claim a
    position the scanner does not visit, or omit one it does.
    """
    return {
        collection: tuple(
            field for field, _ in _referenced_keys(_probe_record(collection), collection)
        )
        for collection in diff_module.RECORD_SHAPES
    }


#: The derived coverage list, as data a test can read. Public because it *is* the claim this module
#: makes about its own completeness, and a claim nobody can inspect is a claim nobody can check.
REFERENCE_POSITIONS: Mapping[str, tuple[str, ...]] = _reference_positions()


@dataclass(frozen=True)
class ReferenceIssue:
    """One reference in one candidate entity that cannot be followed to a single entity.

    Carries the entity that *holds* the reference as well as the target, because both halves are
    needed to act: the target says what could not be resolved and the holder says where to go and
    fix it. No severity -- what this is worth is the oracle's judgement, not this module's.
    """

    candidate_key: str
    collection: str
    field: str
    target_key: str
    reason: str

    def __post_init__(self) -> None:
        if self.reason not in REFERENCE_ISSUE_REASONS:
            raise ValueError(f"unknown reference-issue reason: {self.reason!r}")


@dataclass(frozen=True)
class DuplicateDeclaration:
    """One key the candidate document declares more than once, said about the key alone.

    No `canonical_id`, because the condition does not need one: a key the map binds to nothing is
    duplicated in exactly the same sense as one it binds, and requiring an identity here would make
    the plainest statement in this module contingent on the map -- which is how a duplicate under an
    allow-listed key came to be reported by nothing at all.

    `collections` and `occurrence_count` carry what an assessor's next question asks: declared twice
    *as what*, and how many times. `collections` is every collection its occurrences were tagged
    with, sorted and deduplicated, so a key written once as a port and once as something the reader
    does not model reads as the two-kind collision it is rather than as a count of two.
    """

    candidate_key: str
    collections: tuple[str, ...]
    occurrence_count: int


@dataclass(frozen=True)
class IdentityCollision:
    """A fact whose candidate key the document declared more than once.

    `collections` and `occurrence_count` travel with the identity because an assessor's next question
    is always "declared twice as what?" -- and a key can collide *across* collections, one path
    written once as a port and once as something the reader does not model, which is a sharper thing
    to be told than that the count was two.
    """

    canonical_id: str
    candidate_key: str
    collections: tuple[str, ...]
    occurrence_count: int


@dataclass(frozen=True)
class CandidateConsistency:
    """Everything one candidate document says about itself, in one value.

    Two tuples rather than one, because the two halves have different inputs -- the references need
    the candidate alone, the collisions need the candidate and the map -- and the oracle has to be
    able to demonstrate that its five inputs are genuinely independent. Merging them would make one
    of those five unprovable.
    """

    references: tuple[ReferenceIssue, ...]
    collisions: tuple[IdentityCollision, ...]

    @property
    def is_empty(self) -> bool:
        """True where every reference resolves to exactly one entity and no bound fact collided."""
        return not (self.references or self.collisions)

    @property
    def collided_canonical_ids(self) -> frozenset:
        """The identities a collision made unreachable, for :func:`suppress_collided_missing`.

        A derived view rather than a fourth field: the suppression needs a set and the finding needs
        the records, and two spellings of one fact are two chances for them to disagree about it.
        """
        return frozenset(entry.canonical_id for entry in self.collisions)


def defined_keys(candidate: Mapping[str, Any]) -> frozenset:
    """Every key the candidate document declares an entity at, resolvably.

    `unknown_entities` counts. The reader records what it cannot model rather than discarding it, so
    a reference into that map names an element that genuinely exists in the file -- whether the two
    can then be compared as *identities* is the difference's question, and answering it here would
    report a healthy document's every `UNIT-REF` as dangling.

    `duplicate_entities` deliberately does not count: see :func:`ambiguous_keys`.
    """
    keys: set[str] = set()
    for members in (candidate.get("entities") or {}).values():
        keys.update(members or {})
    keys.update(candidate.get("unknown_entities") or {})
    return frozenset(keys)


def duplicate_declarations(candidate: Mapping[str, Any]) -> tuple[DuplicateDeclaration, ...]:
    """Every key the candidate document declares more than once. **One argument, and no filter.**

    *The* enumerator of `duplicate_entities` in this module: :func:`ambiguous_keys` and
    :func:`identity_collisions` are both written on top of it rather than walking that block a
    second and third time, so the count and the collection tags a finding quotes cannot come to
    disagree between the statement about the key and the statement about the fact bound to it.

    And it does not walk that block either. The merge is `diff.merge_duplicate_groups`, which is the
    package's **one** reader of `duplicate_entities`, because `diff.compute_difference` needs the
    same answer to file an unbound colliding key under `unexpected` -- and when the two were spelled
    separately they disagreed, the difference reporting whichever collection the last group in the
    array happened to name.

    Every duplicated key, unconditionally -- no map, no policy, no expected side. A signature that
    admitted one of those is a signature under which somebody eventually narrows this, and narrowing
    it is exactly the defect this function was added to close.

    **One entry per key, not one per group**, because `duplicate_entities` is an array whose
    committed schema does not make the keys unique -- so two groups naming one key are
    representable, and emitting a finding for each would state one condition twice, which is the
    same reason :func:`reference_issues` deduplicates. Summing and unioning them is the merge's
    business; see it for why the result is a function of the mapping's content and not of its order.
    """
    return tuple(
        DuplicateDeclaration(
            candidate_key=key,
            collections=collections,
            occurrence_count=count,
        )
        for key, (collections, count) in diff_module.merge_duplicate_groups(candidate).items()
    )


def ambiguous_keys(candidate: Mapping[str, Any]) -> frozenset:
    """Every key the candidate declares more than once, and therefore usably not at all.

    Separate from :func:`defined_keys` rather than folded into it, because the two answer different
    questions and a comparison needs both: the element is *there* (so the reference is not dangling)
    and its identity is *unusable* (so the reference cannot be followed).

    Derived from :func:`duplicate_declarations` rather than from a second walk of the same block, so
    that "which keys are ambiguous" and "which keys are duplicated" are one answer and not two.
    """
    return frozenset(entry.candidate_key for entry in duplicate_declarations(candidate))


def reference_issues(candidate: Mapping[str, Any]) -> tuple[ReferenceIssue, ...]:
    """Every reference in `candidate` that cannot be followed to exactly one entity.

    **One argument, and that is the design.** No expected side, no map, no policy: a dangling
    reference is a property of this document and of nothing else, and a signature that could accept
    a second document is a signature under which somebody will eventually consult one.

    Scans `entities` only. An occurrence inside `duplicate_entities` holds references too, and they
    are left alone: its holder key names two records, so a finding citing it could not say which of
    them holds the reference, and the collision is in any case the more specific thing to say about
    that entity. `unknown_entities` holds no references at all -- the unknown record carries a
    `short_name` and a tag, deliberately nothing the reader would have had to interpret.

    Deduplicated: a key named twice in one list is one condition stated twice, and the graph schema's
    `key_list` is not `uniqueItems` precisely so such a document can be represented. Sorted by
    `(collection, holder, field, target)`, so two runs produce not merely equal results but identical
    ones.
    """
    defined = defined_keys(candidate)
    ambiguous = ambiguous_keys(candidate)

    seen: set[tuple[str, str, str, str]] = set()
    issues: list[ReferenceIssue] = []
    collections = candidate.get("entities") or {}
    for collection in sorted(collections):
        if collection not in diff_module.RECORD_SHAPES:
            # A collection the record shapes do not describe cannot be scanned for references
            # without guessing at its fields, and guessing is what the shape table exists to stop.
            continue
        members = collections[collection] or {}
        for candidate_key in sorted(members):
            record = members[candidate_key]
            if not isinstance(record, Mapping):
                continue
            for field, target in _referenced_keys(record, collection):
                if target in defined:
                    continue
                reason = (
                    REASON_AMBIGUOUS_REFERENCE if target in ambiguous else REASON_DANGLING_REFERENCE
                )
                signature = (collection, candidate_key, field, target)
                if signature in seen:
                    continue
                seen.add(signature)
                issues.append(
                    ReferenceIssue(
                        candidate_key=candidate_key,
                        collection=collection,
                        field=field,
                        target_key=target,
                        reason=reason,
                    )
                )
    issues.sort(
        key=lambda issue: (
            issue.collection,
            issue.candidate_key,
            issue.field,
            issue.target_key,
        )
    )
    return tuple(issues)


def identity_collisions(
    candidate: Mapping[str, Any], identity_map: identity_module.IdentityMap
) -> tuple[IdentityCollision, ...]:
    """Every bound `canonical_id` whose candidate key the document declared more than once.

    The only check here that reads the map, and it reads it in the `canonical_id` -> key direction:
    the condition is "a fact the contract selected cannot be reached", so it is enumerated over the
    facts the map binds rather than over the keys that collided. A key that collided and that the map
    binds to nothing is a real defect of the document and *not* this one -- no identity was made
    unreachable by it, so a finding about it would have no `canonical_id` to cite. It is not thereby
    unreported, and it is no longer reported only contingently:
    :func:`duplicate_declarations` states the duplication about **every** such key, bound or
    unbound, and `diff.compute_difference` additionally files the unbound ones under `unexpected`.

    Both statements are made for a bound key, and neither suppresses the other: this one names the
    fact that became unreachable, that one names the key the document says twice, and an assessor
    acts on them in different places.

    Built on :func:`duplicate_declarations` rather than on a second walk of `duplicate_entities`, so
    the occurrence count and collection tags quoted here are the same values quoted there.

    Sorted by `canonical_id`, for the reason every output in this milestone is sorted.
    """
    groups = {entry.candidate_key: entry for entry in duplicate_declarations(candidate)}
    collisions: list[IdentityCollision] = []
    for canonical_id in identity_map.canonical_ids:
        candidate_key = cast(str, identity_map.candidate_key_for(canonical_id))
        group = groups.get(candidate_key)
        if group is None:
            continue
        collisions.append(
            IdentityCollision(
                canonical_id=canonical_id,
                candidate_key=candidate_key,
                collections=group.collections,
                occurrence_count=group.occurrence_count,
            )
        )
    return tuple(collisions)


def check_candidate(
    candidate: Mapping[str, Any],
    *,
    identity_map: Optional[identity_module.IdentityMap] = None,
) -> CandidateConsistency:
    """Everything `candidate` says about itself, with the map consulted only where one is needed.

    The map is optional because only one of the two halves needs it, and saying so in the signature
    is what keeps that true: a candidate checked without a map still reports every dangling and
    ambiguous reference, which is what makes this usable before an identity map has been authored at
    all. It is not a shortcut for the oracle, which always has one.
    """
    return CandidateConsistency(
        references=reference_issues(candidate),
        collisions=(() if identity_map is None else identity_collisions(candidate, identity_map)),
    )


def suppress_collided_missing(
    difference: diff_module.Difference, consistency: CandidateConsistency
) -> diff_module.Difference:
    """`difference` with every missing entity whose `canonical_id` collided removed.

    A colliding key puts **none** of its occurrences in `entities`, so a fact bound to one is by
    construction absent from the map of entities the difference looks in -- which means the
    difference *always* also reports it missing. Two findings would then describe one condition, and
    the less specific of the two would be actively misleading: "the candidate has no counterpart" is
    false, the counterpart is there twice.

    A function of the difference and the consistency rather than a rule inside either, so that the
    difference stays a pure function of two projections and a map, the consistency check stays a
    statement about one document, and the composition of the two is one small thing a test can point
    at. `missing` alone is touched: the collided key is in `duplicate_entities`, which the difference
    never reads, so nothing in `unexpected` or `differing` refers to it.
    """
    collided = consistency.collided_canonical_ids
    if not collided:
        return difference
    return diff_module.Difference(
        missing=tuple(entry for entry in difference.missing if entry.canonical_id not in collided),
        unexpected=difference.unexpected,
        differing=difference.differing,
    )
