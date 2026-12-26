"""The manifest-backed input checkpoint's completeness rules, derived on every read (M3A-2b).

A **pure** module beside `admissibility.py`, `review.py` and `gates.py`: no I/O, no workbench import,
functions from recorded facts to answers. Nothing here is ever stored on an input-checkpoint record
-- `input-checkpoint-record.schema.json` deliberately has no property a derived consequence could be
written to, and `unevaluatedProperties: false` is what makes that unforgeable rather than merely
conventional. The reason is `admissibility.py`'s, verbatim: a stored consequence is a second source
of truth that a later rule change silently contradicts, and the facts a consequence is computed over
keep changing after the record is written (a fact is answered, a superseding checkpoint is recorded,
the methodology's own rule is refined). M3C re-derives from these functions rather than trusting a
field, exactly as `evidence-show` re-derives admissibility rather than reading one.

The four answer functions, and what each is for
(the fifth public one, `declared_tolerance_reasons`, has its own note below)
--------------------------------------------------------------------------------------------------

* :func:`seed_facts` -- the bound `reference_input_manifest` turned into the inventory the operator
  must answer. **This is what "manifest-backed" means**: the list is the frozen bundle's
  `selected_facts[]`, in the order the bundle carries it, not a list the operator assembled. The
  service reads that manifest through the plan binding -- so the bytes are re-hashed against
  `plan_binding.content_hashes` before anything is read, and a bundle edited out of band is
  `plan-binding-drift` rather than a silently different inventory -- and hands the parsed document
  here.
* :func:`unrecorded` -- the facts nobody has answered yet, which is the whole of what
  `input-checkpoint-close` refuses on (`input-checkpoint-incomplete`, naming every one).
* :func:`fact_issues` -- the per-fact rules of `docs/assessment-methodology.md`, one issue per
  sentence, over a single fact and the frozen manifest it must be honest against.
* :func:`consequences` -- the two statements the methodology derives from the observed states, and
  no third: "A missing fact is a transfer/preparation `Fail`; an uninspectable required fact without
  an independent standard export makes dependent tests `Blocked`." The qualifier is kept verbatim
  rather than paraphrased, and it is not a second condition this module could check: whether such an
  export exists is precisely what `uninspectable` records the absence of, per that state's own
  `x-values` gloss, so recording the state *is* the statement.

`declared_tolerance_reasons` is public for one reason: the service **populates**
`tolerance_reasons` from it and :func:`fact_issues` **checks** what the service wrote against it. One
rule, one spelling -- the alternative is a record that fails its own rule the moment it is read back.

Every selected fact is required, and no flag says so
--------------------------------------------------------------------------------------------------

The methodology speaks of "an uninspectable **required** fact", and there is no per-fact required
flag anywhere in `reference-input-manifest.schema.json`. None is invented here. The manifest is the
output of scope-driven selection -- it carries only the facts the frozen scope requires, which is
what `reference_selector` and `reference_input_builder` exist to establish -- so *selected* already
means *required*, and :func:`consequences` treats every selected fact that way. A flag added here
would be a second, weaker statement of a fact the bundle already settles.

It never raises for content
--------------------------------------------------------------------------------------------------

Every function runs inside a read path over untrusted root content, and an escaping
`KeyError` would reach the CLI as exit 3 -- the code reserved for a genuine programming bug -- for a
document somebody hand-edited. So a fact whose shape cannot be made out is *reported*, never raised
on, and every reason :func:`fact_issues` can produce is declared in :data:`FACT_ISSUES`. Nothing
reads that set at run time -- the service copies what it is handed into its refusal -- and it is not
there to be read: it is the declaration `test_input_checkpoint.py` holds this function's whole output
to, so a reason minted inline fails the build rather than reaching an operator as a slug no rule
table names.

The same rule read the other way is what makes the answers fail-closed. A fact carrying a `state`
outside M1's frozen four has not been *answered*: those four are the whole of what the methodology
says an operator can observe, so :func:`unrecorded` names such a fact and the close refuses, rather
than closing an inventory over a word nothing defines. And a fact with no readable `canonical_id` is
named positionally (:data:`UNREADABLE_FACT_LABEL`) rather than left out of the answer, because a
fact that cannot be named is a fact a close would otherwise pass over in silence.

The member set below is the Python-side spelling of M1's frozen `input_checkpoint_state`, which this
module cannot `$ref` since it reads no file. `test_input_checkpoint.py` holds it equal to
`catalog/vocabulary.yaml` on every run -- the tie `admissibility.py`'s three member sets already have.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Optional

#: M1's frozen `input_checkpoint_state`: what an operator can observe of one selected reference fact
#: in the SUT. The `x-values` gloss of each already states its consequence, which is what
#: :func:`consequences` derives rather than stores.
STATE_EXACT = "exact"
STATE_ACCEPTED_LOSSY = "accepted-lossy"
STATE_MISSING = "missing"
STATE_UNINSPECTABLE = "uninspectable"
INPUT_CHECKPOINT_STATES = frozenset(
    {STATE_EXACT, STATE_ACCEPTED_LOSSY, STATE_MISSING, STATE_UNINSPECTABLE}
)

#: The fields :func:`seed_facts` copies verbatim out of a `selected_facts[]` entry, in the order the
#: record carries them. `payload_ref` is deliberately not among them: it names an entry of the
#: reference-input *payload*, which is a fact about the published bundle rather than about what the
#: operator observed, and the record is not an index of the bundle.
SEEDED_FACT_FIELDS = ("canonical_id", "layer", "fact_kind", "content_digest")

#: How a fact with no readable `canonical_id` is named. A diagnostic label rather than a contract
#: field: it is positional, stable across two reads of one record, and derived from nothing an editor
#: controls. It exists because `input-checkpoint-incomplete` has to name *every* unanswered entry,
#: and an entry that cannot be named is one a close would otherwise pass over in silence.
UNREADABLE_FACT_LABEL = "facts[{index}]"

#: The two members of M1's frozen `test_status` this module can reach, and the only two the
#: methodology's sentences name: "A missing fact is a transfer/preparation `Fail`; an uninspectable
#: required fact without an independent standard export makes dependent tests `Blocked`." No fifth
#: term is invented for an axis M1 already has one for, and no *third* statement is derived: a
#: criterion verdict is M3C's and a checkpoint status is the assessor's.
PREPARATION_FAIL = "Fail"
DEPENDENT_TESTS_BLOCKED = "Blocked"

# --------------------------------------------------------------------------
# Issues.
#
# Named rather than free text, and declared as a closed set, for the reason every other closed set in
# this package is: a reader matches on them. The first three say the record cannot be read at all;
# the rest are the methodology's own sentences, one issue each.
# --------------------------------------------------------------------------

#: Unreadable: the rules cannot get far enough to apply.
REASON_FACT_NOT_A_MAPPING = "fact-not-a-mapping"
REASON_CANONICAL_ID_MISSING = "canonical-id-missing"
REASON_STATE_MISSING = "state-missing"
REASON_STATE_UNRECOGNIZED = "state-unrecognized"

#: The unconditional parts of the record, required for every state including `exact`.
REASON_INSPECTION_METHOD_MISSING = "inspection-method-missing"
REASON_SUT_IDENTITY_MISSING = "sut-identity-missing"
REASON_EVIDENCE_REFS_MISSING = "evidence-refs-missing"

#: `accepted-lossy` is "valid only when the loss and tolerance were declared before scope freeze",
#: which is a fact about the frozen manifest and therefore one the rules verify rather than accept.
REASON_TOLERANCE_CLAIM_MISSING = "tolerance-claim-missing"
REASON_TOLERANCE_CLAIM_MALFORMED = "tolerance-claim-malformed"
REASON_TOLERANCE_CLAIM_UNDECLARED = "tolerance-claim-undeclared"
REASON_TOLERANCE_CLAIM_UNEXPECTED = "tolerance-claim-unexpected"
REASON_TOLERANCE_REASONS_MISSING = "tolerance-reasons-missing"
REASON_TOLERANCE_REASONS_MISMATCH = "tolerance-reasons-mismatch"
REASON_TOLERANCE_REASONS_UNEXPECTED = "tolerance-reasons-unexpected"

#: Every issue :func:`fact_issues` can produce. An issue minted inline would be a value no reader
#: knows about -- see the module docstring.
FACT_ISSUES = frozenset(
    {
        REASON_FACT_NOT_A_MAPPING,
        REASON_CANONICAL_ID_MISSING,
        REASON_STATE_MISSING,
        REASON_STATE_UNRECOGNIZED,
        REASON_INSPECTION_METHOD_MISSING,
        REASON_SUT_IDENTITY_MISSING,
        REASON_EVIDENCE_REFS_MISSING,
        REASON_TOLERANCE_CLAIM_MISSING,
        REASON_TOLERANCE_CLAIM_MALFORMED,
        REASON_TOLERANCE_CLAIM_UNDECLARED,
        REASON_TOLERANCE_CLAIM_UNEXPECTED,
        REASON_TOLERANCE_REASONS_MISSING,
        REASON_TOLERANCE_REASONS_MISMATCH,
        REASON_TOLERANCE_REASONS_UNEXPECTED,
    }
)


def _text(value):
    """`value` if it is a non-empty string, else `None`.

    Every field this module reads is a non-empty string in the schema, so "absent", "null", "the
    empty string" and "a number somebody hand-edited in" are one condition with one answer.
    Deliberately the same spelling as `admissibility._text`, whitespace-stripping included (it does
    none): two pure modules that disagreed about what "present" means would be two rules.
    """
    if isinstance(value, str) and value:
        return value
    return None


def _entries(value):
    """`value` as a tuple when it is a list-like sequence, else the empty tuple.

    A bare string is a `Sequence` and is deliberately not one here: `evidence_refs: "evi-..."` is a
    malformed array, not an array of characters.
    """
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(value)
    return ()


def seed_facts(manifest) -> list[dict]:
    """The inventory one `reference_input_manifest` obliges the operator to answer.

    One entry per `selected_facts[]` entry, in manifest order, carrying that fact's `canonical_id`,
    `layer`, `fact_kind` and `content_digest` copied verbatim and **no observed state**: absence is
    what `input-checkpoint-close` reads as "unanswered", which is why a seeded entry must not carry a
    null or an "unknown" member instead.

    The entries are fresh dicts the caller owns, aliasing nothing in `manifest`, because the service
    fills them in place as `input-fact` runs and filling one must not edit the bound plan of record
    in memory.

    A manifest this function cannot read yields an empty inventory, and a `selected_facts[]` entry it
    cannot read yields an entry it cannot fill -- never a silently shorter list. That is fail-closed
    in both directions: the record's own `minItems: 1` refuses the first, and its `required` list
    refuses the second, where dropping an unreadable entry would quietly answer a manifest with fewer
    facts than it selects.
    """
    selected = manifest.get("selected_facts") if isinstance(manifest, Mapping) else None
    seeded: list[dict] = []
    for entry in _entries(selected):
        if not isinstance(entry, Mapping):
            seeded.append({})
            continue
        seeded.append({field: entry[field] for field in SEEDED_FACT_FIELDS if field in entry})
    return seeded


def _labelled_facts(checkpoint):
    """Every `facts[]` entry of an input-checkpoint record, paired with the name it is reported by.

    The name is the entry's `canonical_id` where that is readable and :data:`UNREADABLE_FACT_LABEL`
    where it is not, so no entry is ever unnameable -- see the module docstring.
    """
    facts = checkpoint.get("facts") if isinstance(checkpoint, Mapping) else None
    labelled = []
    for index, fact in enumerate(_entries(facts)):
        canonical_id = _text(fact.get("canonical_id")) if isinstance(fact, Mapping) else None
        if canonical_id is None:
            canonical_id = UNREADABLE_FACT_LABEL.format(index=index)
        labelled.append((canonical_id, fact))
    return labelled


def _observed_state(fact):
    """The state this fact records, or `None` when it records none the rules recognize.

    A value outside M1's frozen four is `None` here rather than "some other answer": those four are
    the whole of what the methodology says an operator can observe, so a fact carrying a fifth word
    has not been answered and the close must refuse it.
    """
    if not isinstance(fact, Mapping):
        return None
    state = _text(fact.get("state"))
    if state in INPUT_CHECKPOINT_STATES:
        return state
    return None


def unrecorded(checkpoint) -> tuple[str, ...]:
    """The facts of `checkpoint` no operator has answered, in record order.

    This is the whole of what `input-checkpoint-close` refuses on, and it is what makes the
    checkpoint a manifest-backed control rather than a checkbox: the operator cannot finish by
    answering the facts they remember, because the seeded inventory names the rest.
    """
    return tuple(
        label for label, fact in _labelled_facts(checkpoint) if _observed_state(fact) is None
    )


def declared_tolerance_reasons(manifest, *, layer: str, operation: str) -> tuple[str, ...]:
    """The `reason` of **every** `coverage_gaps[]` entry of `manifest` carrying this claim pair, in
    manifest order.

    Every one of them, not the first: several gaps may share one `{layer, operation}` pair -- M2's
    frozen `coverage_gap` shape is `{claim: {layer, operation}, reason}` and carries no finer key --
    and a record that kept only one would show a reader a precision the frozen contract cannot
    express. Finer granularity is a limitation of that frozen shape, and a pilot finding against
    M2/M4 rather than something this module invents a key to paper over.

    An empty result means the frozen bundle declares no such tolerance, which is what makes
    `accepted-lossy` verified rather than asserted: a tolerance the bundle does not carry is not a
    tolerance declared before scope freeze.
    """
    gaps = manifest.get("coverage_gaps") if isinstance(manifest, Mapping) else None
    reasons = []
    for gap in _entries(gaps):
        if not isinstance(gap, Mapping):
            continue
        claim = gap.get("claim")
        if not isinstance(claim, Mapping):
            continue
        if _text(claim.get("layer")) != layer or _text(claim.get("operation")) != operation:
            continue
        reason = _text(gap.get("reason"))
        if reason is not None:
            reasons.append(reason)
    return tuple(reasons)


def _tolerance_issues(fact, state, manifest) -> list[str]:
    """The `accepted-lossy` half of :func:`fact_issues`, split out so the state-conditional rule reads
    as one rule rather than as a branch inside a list of unconditional ones."""
    claim_present = "tolerance_claim" in fact
    reasons_present = "tolerance_reasons" in fact

    if state != STATE_ACCEPTED_LOSSY:
        # A tolerance recorded against an `exact` or a `missing` fact would be a claim about nothing.
        issues = []
        if claim_present:
            issues.append(REASON_TOLERANCE_CLAIM_UNEXPECTED)
        if reasons_present:
            issues.append(REASON_TOLERANCE_REASONS_UNEXPECTED)
        return issues

    if not claim_present:
        issues = [REASON_TOLERANCE_CLAIM_MISSING]
        if reasons_present:
            issues.append(REASON_TOLERANCE_REASONS_UNEXPECTED)
        return issues

    claim = fact.get("tolerance_claim")
    layer = _text(claim.get("layer")) if isinstance(claim, Mapping) else None
    operation = _text(claim.get("operation")) if isinstance(claim, Mapping) else None
    if layer is None or operation is None:
        # Malformed rather than undeclared: one says the record is unreadable, the other says the
        # frozen bundle disagrees with it, and they are different findings.
        return [REASON_TOLERANCE_CLAIM_MALFORMED]

    declared = declared_tolerance_reasons(manifest, layer=layer, operation=operation)
    if not declared:
        return [REASON_TOLERANCE_CLAIM_UNDECLARED]

    # One finding per fault: the reasons are checked only once the claim they belong to is usable, so
    # an unusable claim does not also produce a second issue saying nothing the first does not.
    recorded = _entries(fact.get("tolerance_reasons")) if reasons_present else ()
    if not recorded:
        return [REASON_TOLERANCE_REASONS_MISSING]
    if tuple(recorded) != declared:
        return [REASON_TOLERANCE_REASONS_MISMATCH]
    return []


def fact_issues(fact, *, manifest) -> tuple[str, ...]:
    """What is wrong with one recorded fact, judged against the frozen manifest it answers.

    `fact` is one `facts[]` entry of an input-checkpoint record -- either one the service is about to
    write or one it has read back -- and `manifest` the bound `reference_input_manifest`, needed for
    the one rule that is about the frozen bundle rather than about the entry: whether an
    `accepted-lossy` observation's tolerance was declared before scope freeze.

    Every issue this can produce is a member of :data:`FACT_ISSUES`, and they come back in the fixed
    order the checks run in, so two reads of one record produce byte-identical output and a refusal
    names every fault at once rather than making the operator re-run the verb per field.

    Three of the checks stop the rest, because the rules after them are conditioned on what they
    establish: a fact that is not a mapping has no fields, a fact with no `canonical_id` cannot be
    named in a refusal about it, and the per-state rules have no state to be conditioned on.

    An empty tuple is not a claim that the fact is *true* -- only that it is complete and internally
    honest. Whether the intakes it cites exist is the service's question (it holds the manifest this
    module cannot see), and whether they support the observation is `admissibility.py`'s.
    """
    if not isinstance(fact, Mapping):
        return (REASON_FACT_NOT_A_MAPPING,)
    if _text(fact.get("canonical_id")) is None:
        return (REASON_CANONICAL_ID_MISSING,)

    raw_state = _text(fact.get("state"))
    if raw_state is None:
        # The fact is unanswered. That is `unrecorded`'s question at the record grain and this is the
        # same answer at the fact grain -- reported once, rather than as a cascade of every
        # state-conditional rule it cannot yet satisfy.
        return (REASON_STATE_MISSING,)
    if raw_state not in INPUT_CHECKPOINT_STATES:
        return (REASON_STATE_UNRECOGNIZED,)

    issues = []

    # The methodology lists the inspection method unconditionally, `exact` included, because "we
    # looked and it was there" is not reproducible unless it says how it was looked at.
    if _text(fact.get("inspection_method")) is None:
        issues.append(REASON_INSPECTION_METHOD_MISSING)

    # The identity policy: exact names are required only where the test makes naming part of the
    # oracle, and otherwise the developer provides a one-to-one canonical-to-SUT mapping at the input
    # checkpoint. So a record may name the id, or name the rule that produces it, and must do one of
    # the two. **Both together is not a contradiction** -- a rule and the id it produced for this
    # fact are different facts -- which is what `input-checkpoint-record.schema.json`'s own
    # `mapping_rule` description already states, and why this is "at least one" rather than "exactly
    # one".
    if _text(fact.get("expected_sut_id")) is None and _text(fact.get("mapping_rule")) is None:
        issues.append(REASON_SUT_IDENTITY_MISSING)

    # An evidence reference is an unconditional part of the record too, `missing` included: that is
    # the state where the reference may reasonably be a note rather than an artifact, and a note is
    # still an intake. Nothing here restricts the *kind* -- "screenshots and developer assertions may
    # support procedural evidence but cannot prove machine-readable semantic completeness" is a
    # precedence statement, which `admissibility.py` already implements.
    if not [ref for ref in _entries(fact.get("evidence_refs")) if _text(ref) is not None]:
        issues.append(REASON_EVIDENCE_REFS_MISSING)

    issues.extend(_tolerance_issues(fact, raw_state, manifest))
    return tuple(issues)


@dataclass(frozen=True)
class Consequences:
    """What one input checkpoint's observed states mean, derived on every read and stored nowhere.

    The five id tuples **partition** the record: every `facts[]` entry appears in exactly one of
    them, in record order, so a reader can add them up and get the inventory back. An entry with no
    readable `canonical_id` appears under its positional label (:data:`UNREADABLE_FACT_LABEL`).

    * `exact`, `accepted_lossy`, `missing`, `uninspectable` -- the facts observed in each of M1's
      frozen states.
    * `unrecorded` -- the facts nobody answered, which is :func:`unrecorded`'s own answer rather than
      a second computation of it: the close's refusal and this view cannot be allowed to disagree
      about which facts were answered.

    The two statuses are the only statements `docs/assessment-methodology.md` derives from the
    states, kept as the M1 `test_status` members its own sentences use:

    * `preparation_status` -- `Fail` when any fact is `missing`, because "a missing fact is a
      transfer/preparation `Fail`".
    * `dependent_tests_status` -- `Blocked` when any fact is `uninspectable`, because "an
      uninspectable required fact without an independent standard export makes dependent tests
      `Blocked`". The qualifier is not a second condition this module could check: whether an
      independent standard export exists is precisely what `uninspectable` records the absence of,
      per that state's own `x-values` gloss, so recording the state *is* the statement.

    **`None` means "this module derives no statement", never `Pass`.** Deriving a pass would be a
    verdict, and this plan records observations without claiming semantic acceptance: a criterion
    verdict is M3C's and a checkpoint status is the assessor's. An unfinished inventory likewise
    derives nothing -- `input-checkpoint-close` refuses it, which is a stronger answer than a derived
    `Fail` over facts nobody looked at.
    """

    exact: tuple[str, ...]
    accepted_lossy: tuple[str, ...]
    missing: tuple[str, ...]
    uninspectable: tuple[str, ...]
    unrecorded: tuple[str, ...]
    preparation_status: Optional[str]
    dependent_tests_status: Optional[str]


def consequences(checkpoint) -> Consequences:
    """Derive :class:`Consequences` from one input-checkpoint record.

    Every selected fact is treated as required -- see the module docstring: the manifest carries only
    what the frozen scope requires, so *selected* already means *required* and no per-fact flag is
    invented to say it a second time.

    Never raises for content: a record whose shape cannot be made out derives nothing rather than
    crashing a read path.
    """
    grouped: dict[str, list[str]] = {state: [] for state in INPUT_CHECKPOINT_STATES}
    for label, fact in _labelled_facts(checkpoint):
        state = _observed_state(fact)
        if state is not None:
            grouped[state].append(label)

    missing = tuple(grouped[STATE_MISSING])
    uninspectable = tuple(grouped[STATE_UNINSPECTABLE])
    return Consequences(
        exact=tuple(grouped[STATE_EXACT]),
        accepted_lossy=tuple(grouped[STATE_ACCEPTED_LOSSY]),
        missing=missing,
        uninspectable=uninspectable,
        # `unrecorded`'s own answer, called rather than recomputed: this view and the close's
        # refusal must not be able to disagree about which facts were answered, and the docstring
        # above says so. A second walk here would be a second spelling of one rule -- the thing this
        # module exists to avoid -- and it would drift the first time either changed.
        unrecorded=unrecorded(checkpoint),
        preparation_status=PREPARATION_FAIL if missing else None,
        dependent_tests_status=DEPENDENT_TESTS_BLOCKED if uninspectable else None,
    )
