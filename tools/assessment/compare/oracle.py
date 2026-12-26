"""The judgement.

Everything before this module states a fact and asserts nothing about whether it is acceptable.
`expected.py` derives what the contract selected, `diff.py` says what two projections disagree
about, `consistency.py` says what one document says about itself. This module reads all of that
*plus the per-test policy* and produces findings -- and that is the only place in this milestone
where a policy is consulted at all.

**Five inputs, not one.** Stating the oracle's sources as "the difference and a couple of others"
was a plan-review finding, so they are enumerated here and each is a separate parameter of
:func:`produce_findings`:

===========================================  ==================================================
input                                        kinds it alone can produce
===========================================  ==================================================
the difference                               `missing-required-entity`, `unexpected-entity`,
                                             `field-mismatch`, `unmapped-reference-target`
the candidate projection alone               `dangling-reference`, `ambiguous-reference`,
                                             `duplicate-declaration`, `candidate-repair`
the candidate joined with the identity map   `identity-collision`
the map joined with the fact manifest        `unmapped-canonical-id`
the schema-validation record                 `validation-not-clean`
===========================================  ==================================================

They are separate parameters rather than one bundle because the plan's Task 9 has to *demonstrate*
that they are independent, by producing each kind with the other four empty. A single `inputs`
object would have made that demonstration unwritable.

**The kind set is closed, and closed in three places that are held to being one.**
:data:`FINDING_KINDS` is this module's declaration; `catalog/vocabulary.yaml`'s
`architecture_finding_kind` is the normative source an assessor reads and the one the committed
`architecture-comparison-result` schema `$ref`s; and what the oracle *actually emits* is a third
thing entirely. `test_compare_oracle.py` asserts all three are equal in both directions -- a member
nothing emits is a promise nothing keeps, and an emission with no member is a term reaching a report
that nobody agreed to. The second of those two is also unrepresentable: :class:`KindedFindingDraft`
refuses a kind outside :data:`FINDING_KINDS`, exactly as `diff.FieldDifference` refuses a reason
outside its own set. Three of the eleven kinds are not spelled here at all but *aliased* from the
producer's own reason constant, so those cannot drift by construction.

**One kind no policy can reach, and it is the eleventh.** :data:`KIND_DUPLICATE_DECLARATION` is
emitted for every *key* the candidate projection's `duplicate_entities` reports more than once --
one finding per key, not per group, since the committed schema does not make those groups' keys
unique -- whatever the policy says and whatever the identity map binds. It exists because the two
statements that used to cover a duplicated key were both contingent: `identity-collision` needs the
map to bind that key, and the `unexpected-entity` the difference files for an *unbound* duplicated
key is waived by an `allow-listed` policy naming it -- so a duplicate of an allow-listed key
produced no finding at all.
An assessor's allow-list says an entity is *permitted*; it does not say that declaring it twice is,
and a duplicated declaration makes the graph unreliable about that key however welcome the entity
itself is. The guarantee is structural rather than remembered: :func:`_duplicate_declarations` reads
the candidate projection and takes the policy only for the `test_case_id` every finding cites, so
there is no branch in which a policy could suppress it.

**Nothing here is attributed.** :func:`produce_findings` returns `applicability.FindingDraft`s: no
`id`, no `detected_by`, no `detected_at`. A timestamp taken inside a comparison would make one
comparison produce different bytes on every run, destroying the property `xavet arxml read` already
holds and a re-run of an assessment needs. The CLI stamps them (Task 7) through
`applicability.to_finding`, which was verified to copy a draft's fields verbatim and impose no shape
of its own. `applicability.finding_draft_key` is deliberately **not** reused for the ids: it indexes
`source_refs` for an `applicability-rule` ref kind and `affected_scope[0]["operation"]`, and a
comparison finding carries neither, so calling it on this shape raises.

**Three places `finding.schema.json` is tighter than it looks**, obeyed here rather than amended:
`$defs.scope_entry` admits only `use_case_id`/`layer`/`operation` and is closed, so `affected_scope`
is `[{"layer": "architecture"}]`; `ref_kind` draws on a closed five-value vocabulary of which
`test-case` is the only member a comparison legitimately cites, and `source_refs` is required with
`minItems: 1`, which is where the `test_case_id` requirement comes from; and the `canonical_id` has
no schema-admitted home, so it leads the `description` in a stable form -- `"<identity>: <what>"`,
one rule for every kind.

**The suppression happens here**, before `difference.missing` becomes anything. A collided key puts
none of its occurrences in `entities`, so the difference *always* also reports the fact missing;
:func:`consistency.suppress_collided_missing` is applied first so that one condition produces one
finding. Doing it in the caller would have left the rule optional.

Reference-neutral and deterministic: no clock, no filesystem, no reference knowledge. Kinds are
emitted in :data:`FINDING_KINDS` order -- asserted against the emitted sequence itself, not against
`emitted_kinds`, which re-sorts into that order and would therefore hold for any order at all -- and
within a kind, in the order of an input every producer in this package already sorts. So two runs
over the same inputs produce not merely equal results but identical ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

from tools.assessment import applicability
from tools.assessment.arxml import canonical as canonical_module
from tools.assessment.compare import consistency as consistency_module
from tools.assessment.compare import diff as diff_module

#: The layer every comparison finding is scoped to. `finding.schema.json`'s `scope_entry` admits
#: only `use_case_id`/`layer`/`operation` and closes the object, so this is the whole of what a
#: comparison can say about scope -- the `canonical_id` it is really about goes in the description.
ARCHITECTURE_LAYER = "architecture"

#: The one `source_ref_kind` a comparison may cite. The vocabulary's five members are
#: `applicability-rule`/`profile-pointer` for pre-test assessability findings and
#: `test-case`/`operator-checkpoint`/`gate-observation` for findings arising during execution; a
#: comparison is run *as* a test case, and citing anything else would be a citation in form only.
SOURCE_REF_KIND = "test-case"

#: `finding_category`'s members, as this module uses them. `artifact` for everything the candidate
#: document is or is not, `assessability` for the one condition that is about what can be concluded
#: rather than about the artifact.
CATEGORY_ARTIFACT = "artifact"
CATEGORY_ASSESSABILITY = "assessability"

# --------------------------------------------------------------------------
# The closed kind set.
# --------------------------------------------------------------------------

KIND_MISSING_REQUIRED_ENTITY = "missing-required-entity"
KIND_UNEXPECTED_ENTITY = "unexpected-entity"
KIND_FIELD_MISMATCH = "field-mismatch"

#: Aliased from `diff`'s own reason rather than spelled again. The difference already names this
#: condition, in a closed set of its own, and one string cannot drift from itself.
KIND_UNMAPPED_REFERENCE_TARGET = diff_module.REASON_UNMAPPED_REFERENCE_TARGET

#: Aliased from `consistency`'s reasons, for the same reason. Those two members map one-to-one onto
#: two kinds precisely because an assessor does two different things about them.
KIND_DANGLING_REFERENCE = consistency_module.REASON_DANGLING_REFERENCE
KIND_AMBIGUOUS_REFERENCE = consistency_module.REASON_AMBIGUOUS_REFERENCE

#: The candidate document declares one key more than once. Named for the *act* rather than for a
#: consequence, which is what separates it from the two kinds either side of it:
#: `ambiguous-reference` is about some other entity's field pointing into such a key, and
#: `identity-collision` is about a mapped `canonical_id` the duplication made unreachable -- a
#: sentence that cannot be written about a key the map binds to nothing, which is precisely the case
#: that went unreported. This one is about the key itself, and it is stated whether the map binds it
#: or not.
KIND_DUPLICATE_DECLARATION = "duplicate-declaration"

KIND_IDENTITY_COLLISION = "identity-collision"
KIND_UNMAPPED_CANONICAL_ID = "unmapped-canonical-id"
KIND_CANDIDATE_REPAIR = "candidate-repair"
KIND_VALIDATION_NOT_CLEAN = "validation-not-clean"

#: Every kind this oracle may emit, in emission order. The order is part of the contract: a result
#: document's `results` is written in it, and byte-identical output across two runs is an exit
#: condition of this plan. It runs roughly input by input -- the difference first, then the
#: candidate alone, then the two joins, then the record -- because that is the order an assessor
#: reads them in: what is wrong with the model, then what is wrong inside the document, then what is
#: wrong with the bookkeeping around it. Roughly, and not a grouping: `candidate-repair` is produced
#: by the candidate projection alone and is emitted tenth, after the two joins, because it is
#: bookkeeping about the *reading* rather than about the model. Moving it would change what bytes
#: every comparison produces, and this order is what the committed fixture records were taken
#: against.
#:
#: `duplicate-declaration` sits between `ambiguous-reference` and `identity-collision` for that same
#: reading reason: it is the plain statement the kind below it refines, so an assessor reads "this
#: key is declared twice" and then "and so this selected fact cannot be reached". Inserting it there
#: rather than appending it moved the bytes of the committed comparison-result fixtures, which was
#: weighed and accepted -- the order is what a reader needs, not what a fixture prefers.
FINDING_KINDS: tuple[str, ...] = (
    KIND_MISSING_REQUIRED_ENTITY,
    KIND_UNEXPECTED_ENTITY,
    KIND_FIELD_MISMATCH,
    KIND_UNMAPPED_REFERENCE_TARGET,
    KIND_DANGLING_REFERENCE,
    KIND_AMBIGUOUS_REFERENCE,
    KIND_DUPLICATE_DECLARATION,
    KIND_IDENTITY_COLLISION,
    KIND_UNMAPPED_CANONICAL_ID,
    KIND_CANDIDATE_REPAIR,
    KIND_VALIDATION_NOT_CLEAN,
)

#: Each kind's `finding_category`, as the plan's own table assigns them. A mapping rather than a
#: branch inside each producer, so "which category does this kind carry" is one lookup a test can
#: read -- and so a kind added without a category fails at import rather than at emission.
FINDING_CATEGORIES: Mapping[str, str] = {
    KIND_MISSING_REQUIRED_ENTITY: CATEGORY_ARTIFACT,
    KIND_UNEXPECTED_ENTITY: CATEGORY_ARTIFACT,
    KIND_FIELD_MISMATCH: CATEGORY_ARTIFACT,
    KIND_UNMAPPED_REFERENCE_TARGET: CATEGORY_ARTIFACT,
    KIND_DANGLING_REFERENCE: CATEGORY_ARTIFACT,
    KIND_AMBIGUOUS_REFERENCE: CATEGORY_ARTIFACT,
    KIND_DUPLICATE_DECLARATION: CATEGORY_ARTIFACT,
    KIND_IDENTITY_COLLISION: CATEGORY_ARTIFACT,
    # The one that is not about the artifact. Nothing is wrong with the candidate; what is wrong is
    # that a fact the comparison would have to reach is not in the contract, so it cannot be
    # assessed at all.
    KIND_UNMAPPED_CANONICAL_ID: CATEGORY_ASSESSABILITY,
    KIND_CANDIDATE_REPAIR: CATEGORY_ARTIFACT,
    KIND_VALIDATION_NOT_CLEAN: CATEGORY_ARTIFACT,
}

#: Which reference-issue reason becomes which kind. Derived from the aliases above rather than
#: written as a second table: `consistency` already closes that vocabulary, and a mapping that
#: could name a reason it does not carry is a mapping that will eventually be missing one.
REFERENCE_ISSUE_KINDS: Mapping[str, str] = {
    consistency_module.REASON_DANGLING_REFERENCE: KIND_DANGLING_REFERENCE,
    consistency_module.REASON_AMBIGUOUS_REFERENCE: KIND_AMBIGUOUS_REFERENCE,
}

#: Which field-difference reason becomes which kind, for the same reason.
FIELD_DIFFERENCE_KINDS: Mapping[str, str] = {
    diff_module.REASON_VALUE_MISMATCH: KIND_FIELD_MISMATCH,
    diff_module.REASON_UNMAPPED_REFERENCE_TARGET: KIND_UNMAPPED_REFERENCE_TARGET,
}

# --------------------------------------------------------------------------
# The policy.
# --------------------------------------------------------------------------

POLICY_FORBID = "forbid"
POLICY_ALLOW_LISTED = "allow-listed"
POLICY_REPORT_ONLY = "report-only"

#: The catalog's `unexpected_entity_policy`, as this module's own closed set. Restated rather than
#: read from the catalog at import time for the reason `applicability.py`'s rule ids are: this
#: module has no import-time dependency on `catalog_loader`, and `test_compare_oracle.py`
#: cross-checks these three against `vocabulary.yaml` -- which is what makes the restatement a
#: *checked* copy rather than a second source.
UNEXPECTED_ENTITY_POLICIES = frozenset((POLICY_FORBID, POLICY_ALLOW_LISTED, POLICY_REPORT_ONLY))

#: The outcome a schema-validation record reports for a document that needs no finding. The other
#: two members -- `invalid` and `blocked` -- are exactly the ones `validation-not-clean` exists for,
#: and this module deliberately does not restate them: the record is validated against its own
#: committed schema before it reaches here, so that vocabulary is already closed upstream, and a
#: second copy here would let a fourth outcome pass unnoticed in one of the two places.
VALIDATION_OUTCOME_CLEAN = "valid"


@dataclass(frozen=True)
class ComparisonPolicy:
    """The per-test policy one comparison is run under.

    Three things arrive together because they arrive from one input file, and because they are the
    same decision seen from three sides: which test case this comparison *is* (which is what
    `source_refs` cites, and the reason a `test_case_id` is required at all rather than optional),
    what to do about an entity the expected projection does not name, and -- for the one policy that
    needs it -- which such entities were agreed in advance.

    `allow_list` is meaningful only under `allow-listed` and is deliberately not rejected under the
    other two: an operator narrowing a policy from `allow-listed` to `forbid` for one run should get
    the stricter behaviour, not a refusal about a field that has stopped mattering.
    """

    test_case_id: str
    unexpected_entity_policy: str = POLICY_FORBID
    allow_list: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.test_case_id:
            raise ValueError(
                "a comparison policy names the test case its findings cite; "
                "`finding.schema.json` requires at least one source_ref"
            )
        if self.unexpected_entity_policy not in UNEXPECTED_ENTITY_POLICIES:
            raise ValueError(f"unknown unexpected_entity_policy: {self.unexpected_entity_policy!r}")
        object.__setattr__(self, "allow_list", tuple(self.allow_list))

    def allows(self, candidate_key: str) -> bool:
        """Whether an unexpected entity at `candidate_key` goes unreported under this policy.

        Only `allow-listed` ever answers `True`, and only for a key it names. `forbid` and
        `report-only` both emit -- what separates them is what the finding *says*, not whether it
        exists, since `finding.schema.json` carries no severity field for them to differ in.
        """
        return (
            self.unexpected_entity_policy == POLICY_ALLOW_LISTED
            and candidate_key in self.allow_list
        )


@dataclass(frozen=True)
class ValidationOutcome:
    """What the schema-validation record says about the one document being compared.

    A small value rather than the record itself, so that the oracle's fifth input can be driven on
    its own -- which is what Task 9's independence demonstration needs -- and so that this module
    never learns the record's shape. :meth:`from_record_entry` is the one place that reading
    happens, and it reads a document entry that has already been validated against the record's own
    committed schema, which is what closes the `outcome` and `reason` vocabularies upstream.
    """

    document_key: str
    outcome: str
    reason: Optional[str] = None
    violation_count: int = 0

    @property
    def is_clean(self) -> bool:
        """True only for `valid`. `blocked` is not clean: it means nothing may be concluded, which
        is precisely what an assessor has to be told rather than left to infer from silence."""
        return self.outcome == VALIDATION_OUTCOME_CLEAN

    @classmethod
    def from_record_entry(cls, document_key: str, entry: Mapping[str, Any]) -> ValidationOutcome:
        """One `arxml-schema-validation-record` `documents` member, as this input.

        `violations` is counted rather than carried: a violation's own text is deliberately absent
        from that schema -- a validator reports one by quoting the licensed schema -- so there is
        nothing to quote here, and how many there were is what a description can honestly say.
        """
        violations = entry.get("violations")
        return cls(
            document_key=document_key,
            outcome=entry["outcome"],
            reason=entry.get("reason"),
            violation_count=len(violations) if isinstance(violations, list) else 0,
        )


@dataclass(frozen=True)
class KindedFindingDraft:
    """One unattributed finding and the kind of condition it records.

    The kind travels beside the draft rather than inside it because `finding.schema.json` is closed
    and this plan consumes that contract rather than amending it -- the committed result schema
    pairs them the same way. The `__post_init__` guard is the half of the closed-set claim a test
    cannot make: an emission with no catalog member is not merely caught, it is unconstructible.
    """

    kind: str
    draft: applicability.FindingDraft

    def __post_init__(self) -> None:
        if self.kind not in FINDING_KINDS:
            raise ValueError(f"unknown architecture finding kind: {self.kind!r}")


def produce_findings(
    *,
    difference: diff_module.Difference,
    consistency: consistency_module.CandidateConsistency,
    candidate: Mapping[str, Any],
    unmapped_canonical_ids: Sequence[str] = (),
    validation: Optional[ValidationOutcome] = None,
    policy: ComparisonPolicy,
) -> tuple[KindedFindingDraft, ...]:
    """Every finding the five inputs support, unattributed, in :data:`FINDING_KINDS` order.

    The collision suppression is applied here rather than by the caller: a mapped key that landed in
    `duplicate_entities` is by construction absent from `entities`, so the difference necessarily
    also reports it missing, and emitting both would describe one condition twice and break Task 8's
    "and no others" assertion. Applying it at the one point where `missing` becomes a finding is
    what makes the rule non-optional.

    `validation` is `Optional` because four of the five inputs must be drivable without the fifth
    for the independence demonstration to be writable. The CLI always supplies one: `compare`
    refuses outright when a digest-matched record is absent, because a comparison whose input
    provenance is unknown would produce an artifact that looks like an assessment and is not.
    """
    difference = consistency_module.suppress_collided_missing(difference, consistency)

    drafts: list[KindedFindingDraft] = []
    drafts.extend(_missing_entities(difference, policy))
    drafts.extend(_unexpected_entities(difference, policy))
    drafts.extend(_field_differences(difference, policy, KIND_FIELD_MISMATCH))
    drafts.extend(_field_differences(difference, policy, KIND_UNMAPPED_REFERENCE_TARGET))
    drafts.extend(_reference_issues(consistency, policy, KIND_DANGLING_REFERENCE))
    drafts.extend(_reference_issues(consistency, policy, KIND_AMBIGUOUS_REFERENCE))
    drafts.extend(_duplicate_declarations(candidate, policy))
    drafts.extend(_identity_collisions(consistency, policy))
    drafts.extend(_unmapped_canonical_ids(unmapped_canonical_ids, policy))
    drafts.extend(_candidate_repairs(candidate, policy))
    drafts.extend(_validation_not_clean(validation, policy))
    return tuple(drafts)


def kinds_in_order(kinds: Iterable[str]) -> tuple[str, ...]:
    """Which of :data:`FINDING_KINDS` appear in `kinds`, in that order, each at most once.

    The one spelling of "which kinds did this comparison produce". It takes bare kind strings rather
    than drafts so that the same function answers the question on both sides of the stamp: the
    oracle asks it of unattributed drafts and `comparison.ComparisonRun.kinds` asks it of the
    stamped `{kind, finding}` entries, and the second used to be a second set comprehension in
    production -- which is exactly the "two chances for one of them to be looser" this helper exists
    to prevent.
    """
    present = set(kinds)
    return tuple(kind for kind in FINDING_KINDS if kind in present)


def emitted_kinds(drafts: Sequence[KindedFindingDraft]) -> tuple[str, ...]:
    """The kinds present in `drafts`, in :data:`FINDING_KINDS` order.

    **No production caller, deliberately kept.** It had one until `kinds_in_order` was extracted for
    `comparison.ComparisonRun.kinds`, which asks the same question of stamped `{kind, finding}`
    entries rather than of drafts. This is the draft-shaped name, and the suite asks it a dozen
    times: deleting it would put `draft.kind for draft in drafts` at each of those call sites, which
    is the comprehension the extraction removed from production for being a second, looser spelling.
    A public helper on a module a suite drives directly is part of that module's surface.
    """
    return kinds_in_order(draft.kind for draft in drafts)


# --------------------------------------------------------------------------
# One producer per kind. Each reads exactly one of the five inputs, which is
# what makes the independence claim demonstrable rather than merely asserted.
# --------------------------------------------------------------------------


def _missing_entities(
    difference: diff_module.Difference, policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    return [
        _kinded(
            KIND_MISSING_REQUIRED_ENTITY,
            policy,
            f"{entry.canonical_id}: the contract selects this {entry.collection} entity and the "
            f"candidate has no counterpart for it (expected key {entry.expected_key}).",
        )
        for entry in difference.missing
    ]


def _unexpected_entities(
    difference: diff_module.Difference, policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    """The one kind whose presence depends on the policy.

    `forbid` and `report-only` both emit and the description says which was in force, because
    `finding.schema.json` carries no severity field for them to differ in and this plan does not
    amend it -- the policy in force is what an assessor needs to read the finding, and the
    description is the only schema-admitted home for it, exactly as it is for the `canonical_id`.
    """
    return [
        _kinded(
            KIND_UNEXPECTED_ENTITY,
            policy,
            f"{entry.candidate_key}: the candidate declares this {entry.collection} entity and no "
            f"selected fact names it (unexpected_entity_policy: "
            f"{policy.unexpected_entity_policy}).",
        )
        for entry in difference.unexpected
        if not policy.allows(entry.candidate_key)
    ]


def _field_differences(
    difference: diff_module.Difference, policy: ComparisonPolicy, kind: str
) -> list[KindedFindingDraft]:
    """One finding per differing *field*, not per differing entity.

    Named down to the field is the plan's own wording, and one finding per field is what makes it
    true of the artifact rather than only of the difference: an entity disagreeing in three fields
    is three things to fix, and Task 8's fixtures count findings.
    """
    drafts: list[KindedFindingDraft] = []
    for entry in difference.differing:
        for difference_field in entry.fields:
            if FIELD_DIFFERENCE_KINDS[difference_field.reason] != kind:
                continue
            drafts.append(_kinded(kind, policy, _field_description(entry, difference_field)))
    return drafts


def _field_description(
    entry: diff_module.DifferingEntity, difference_field: diff_module.FieldDifference
) -> str:
    what = (
        "differs"
        if difference_field.reason == diff_module.REASON_VALUE_MISMATCH
        else (
            "names a target outside the identity map on one side only, so the two cannot be "
            "compared as identities"
        )
    )
    return (
        f"{entry.canonical_id}: field `{difference_field.field}` of this {entry.collection} "
        f"entity {what} -- expected {_render(difference_field.expected)}, "
        f"candidate {_render(difference_field.candidate)}."
    )


def _reference_issues(
    consistency: consistency_module.CandidateConsistency,
    policy: ComparisonPolicy,
    kind: str,
) -> list[KindedFindingDraft]:
    what = (
        "which the candidate document defines nowhere"
        if kind == KIND_DANGLING_REFERENCE
        else "which the candidate document declares more than once"
    )
    return [
        _kinded(
            kind,
            policy,
            f"{issue.candidate_key}: field `{issue.field}` of this {issue.collection} entity "
            f"names {issue.target_key!r}, {what}.",
        )
        for issue in consistency.references
        if REFERENCE_ISSUE_KINDS[issue.reason] == kind
    ]


def _duplicate_declarations(
    candidate: Mapping[str, Any], policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    """One finding per duplicated **key** in the candidate projection's `duplicate_entities`. Every
    such key, and one finding for each however many groups report it: the merge is
    :func:`consistency_module.duplicate_declarations`', and it is there because `duplicate_entities`
    is an array whose committed schema does not make its keys unique -- two groups naming one key
    would otherwise state one condition twice. A reader never produces those (`partition_by_key`
    groups by key), so this is a property of the module rather than of any input.

    The producer with no condition in it, and that is the whole design. It reads the candidate
    projection -- not the difference, not the map join -- and it consults `policy` for nothing but
    the `test_case_id` every finding has to cite, so "no policy suppresses this" is a property of
    the code rather than a rule someone has to keep remembering. Compare `_unexpected_entities`,
    which filters on `policy.allows`, and `_identity_collisions`, which sees only keys the map
    binds: those two are the contingent statements between which a duplicate under an allow-listed
    key used to fall through.

    Emitted for a bound key as well as an unbound one. Restricting it to the unbound case would put
    the identity map back in charge of whether the plainest fact about the document gets said, which
    is the same shape of hole one input further along -- and the finding it would defer to,
    `identity-collision`, says a different thing: which selected *fact* became unreachable, not that
    the document says one key twice. Both are emitted, neither suppresses the other, and the count
    of these equals the number of distinct duplicated keys in the projection for every input.
    """
    return [
        _kinded(
            KIND_DUPLICATE_DECLARATION,
            policy,
            f"{entry.candidate_key}: the candidate document declares this key "
            f"{entry.occurrence_count} times, in "
            f"{', '.join(entry.collections) or 'no tagged collection'}, so the document is not "
            f"reliable about it -- reported whatever the identity map binds and whatever the "
            f"unexpected_entity_policy allows.",
        )
        for entry in consistency_module.duplicate_declarations(candidate)
    ]


def _identity_collisions(
    consistency: consistency_module.CandidateConsistency, policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    return [
        _kinded(
            KIND_IDENTITY_COLLISION,
            policy,
            f"{entry.canonical_id}: the candidate key {entry.candidate_key!r} bound to this fact "
            f"is declared {entry.occurrence_count} times, in "
            f"{', '.join(entry.collections) or 'no tagged collection'}, so the identity cannot be "
            f"reached.",
        )
        for entry in consistency.collisions
    ]


def _unmapped_canonical_ids(
    canonical_ids: Sequence[str], policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    return [
        _kinded(
            KIND_UNMAPPED_CANONICAL_ID,
            policy,
            f"{canonical_id}: the identity map binds this id and the reference-fact manifest does "
            f"not carry it, so the fact cannot be assessed.",
        )
        for canonical_id in canonical_ids
    ]


def _candidate_repairs(
    candidate: Mapping[str, Any], policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    """One finding per entry in the candidate projection's `defects` block. **Every** entry.

    Including one naming an entity that matched perfectly: the reader had to depart from the
    document's own bytes to read it, and whether the repaired entity then happened to compare equal
    says nothing about whether the departure mattered. That block survives from the graph into the
    projection for exactly this reason, and the reader deduplicates it, so this does not multiply.

    A `key` of `null` is an entry read from a structural node, which has no identity of its own; the
    description leads with the collection-less placeholder rather than omitting the leading form,
    so that one rule holds for every kind.
    """
    entries = candidate.get("defects") or []
    drafts: list[KindedFindingDraft] = []
    for entry in canonical_module.sorted_defects(entries):
        key = entry.get("key")
        drafts.append(
            _kinded(
                KIND_CANDIDATE_REPAIR,
                policy,
                f"{key if key else '<structural node>'}: the reader repaired the candidate "
                f"document to read it -- {entry.get('defect')} at field "
                f"`{entry.get('field')}`, raw {entry.get('raw')!r}.",
            )
        )
    return drafts


def _validation_not_clean(
    validation: Optional[ValidationOutcome], policy: ComparisonPolicy
) -> list[KindedFindingDraft]:
    """A finding, never a refusal.

    `blocked` is a *produced* outcome that is never a silent skip, and the default
    install and CI carry no licensed schema -- so `blocked` is the ordinary path here, and refusing
    it would make this milestone's own fixtures unrunnable. What `compare` refuses is a record that
    is absent or does not describe these bytes, which is a different condition entirely: that one is
    about whether the comparison's provenance is known.
    """
    if validation is None or validation.is_clean:
        return []
    detail = (
        f"reason: {validation.reason}"
        if validation.reason
        else f"violations: {validation.violation_count}"
    )
    return [
        _kinded(
            KIND_VALIDATION_NOT_CLEAN,
            policy,
            f"{validation.document_key}: the schema-validation record reports outcome "
            f"{validation.outcome!r} ({detail}), so the document's validity is not established.",
        )
    ]


# --------------------------------------------------------------------------
# Shared shape.
# --------------------------------------------------------------------------


def _kinded(kind: str, policy: ComparisonPolicy, description: str) -> KindedFindingDraft:
    """One draft in the shape every comparison finding takes.

    One builder rather than eleven, so that the three places `finding.schema.json` is tighter than
    it looks -- the closed `scope_entry`, the closed `ref_kind` and the required `source_refs` --
    are obeyed once. Eleven call sites each assembling their own dict is eleven chances for one of
    them to put an `operation` in a scope entry that admits none, or to cite a ref kind a comparison
    has no business citing.
    """
    return KindedFindingDraft(
        kind=kind,
        draft=applicability.FindingDraft(
            finding_category=FINDING_CATEGORIES[kind],
            affected_scope=[{"layer": ARCHITECTURE_LAYER}],
            description=description,
            source_refs=[{"ref_kind": SOURCE_REF_KIND, "ref": policy.test_case_id}],
        ),
    )


def _render(value: Any) -> str:
    """One translated value, as a description says it.

    `repr` for everything, including `diff.UNMAPPED` -- whose own `__repr__` already spells it
    `<unmapped>`, so the sentinel needs no branch here and cannot acquire a second spelling that
    drifts from the one `diff.py` owns. `repr` rather than `str` for the rest, because it is what
    keeps `'2'` and `2` distinguishable in a description an assessor reads and what makes a trailing
    space in a value visible instead of invisible.
    """
    return repr(value)
