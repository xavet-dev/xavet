"""Evidence admissibility and claim-relative precedence, derived on every read (M3A-2a).

A **pure** module beside `review.py` and `gates.py`: no I/O, no workbench import, functions from
recorded facts to verdicts. Nothing here is ever stored on an intake record --
`evidence-intake-record.schema.json` deliberately has no property a verdict could be written to, and
`unevaluatedProperties: false` is what makes that unforgeable rather than merely conventional.
Storing one would create a second truth: the facts a verdict is computed over keep changing after
intake (a trial closes, a superseding record lands, a second item arrives with a different digest for
the same artifact), and a stored verdict would then name a conclusion nothing recomputes and nothing
compares. Section 6.1 already settled this shape of question for the plan bundle -- *review
re-derives; it does not merely hash* -- and every read in this codebase re-validates and re-hashes
rather than trusting the last write.

`classify_admissibility` sees **one** intake. Anything that depends on a sibling -- supersession, a
second item for the same artifact digest, a conflict -- belongs to `precedence`, which takes the set.

**`integrity_verified` and `collector_registered` are passed in rather than computed.** The first
needs the stored object's bytes and the second the frozen participant register, and neither is
reachable from a module with no I/O and no import of the service layer. The *service* computes them
(through `storage.read_file_object`, which never returns unverified bytes, and
`load_participant_register`) and hands them over. A pure module whose rule table needs facts its
signature cannot see is not pure; it is a module about to grow an import.

**`authority` is M1's frozen `evidence_strength`** -- `Demonstrated` / `Documented` / `Asserted` --
and no fourth term is invented for it. `catalog/vocabulary.yaml` glosses that set as how supporting
evidence was obtained, which is exactly the axis an item's authority measures, and the repo-wide rule
is that a closed set lives in the vocabulary and is never spelled a second time with different
members. The gloss of `Demonstrated` ("the assessor independently executed/observed it") is
criterion-scoped prose; **applied per item it means *independently obtained***, and the mapping it
produces is:

* `Demonstrated` -- `source` is `independent-tool` or `operator`, integrity is verified, and the item
  is bound to a trial and to that trial's declared configuration baseline (and, where the record
  carries a completeness qualifier at all, that qualifier is `complete`).
* `Documented` -- integrity is verified, but the item is unbound, or its completeness is `partial` /
  `unknown`, or its collector is not a registered participant, or its `source` is `supplied`: nobody
  established who produced it.
* `Asserted` -- `source` is `sut`, whatever else holds ("a SUT message or generated report is
  corroborating evidence only"), and likewise anything inadmissible: there is no fourth value meaning
  "none", and `Asserted` is already the weakest of the three.

The member sets below are the Python-side spelling of three vocabulary terms the module cannot
`$ref`, since it reads no file. `test_admissibility.py` and `test_admissibility_precedence.py` hold
them equal to `catalog/vocabulary.yaml` on every run -- the tie `assessment_session.STATUS_VALUES`
has to its own schema.

**It never raises for content.** It runs inside a read path over untrusted root content,
and an escaping `KeyError` would reach the CLI as exit 3 -- the code reserved for a genuine
programming bug -- for a document somebody hand-edited. An item the rules cannot make sense of is
inadmissible *with a named reason*, and every reason it can produce is declared in
`ADMISSIBILITY_REASONS`. Nothing reads that set at run time -- `evidence-show` copies
`verdict.reasons` verbatim into what it reports -- and it is not there to be read: it is the
declaration `test_admissibility.py` holds this function's whole output to, so a reason minted inline
fails the build rather than reaching an assessor as a slug no rule table names.

`precedence`, the second half
--------------------------------------------------------------------------------------------------

`precedence(claim_type=..., items=...)` answers, for one claim, **which item governs it, which
merely corroborate, which are not evidence for it at all, and which conflicts the rules refuse to
settle**. Its input is the set `classify_admissibility` saw one at a time, each paired with the
verdict already derived for it, because supersession, a rival digest and a conflict are all facts
about a *sibling* and none of them is visible from one record.

The roadmap's precedence paragraph is the whole specification, transcribed here as three rows --
each naming what *governs* the claim, with everything else admissible and not bound elsewhere left
corroborating. The rows are transcribed with the roadmap's "bound to the trial" read as rule 2 states
it below -- *not bound to a different* trial -- since an item naming no trial is not excluded:

* `artifact-correctness` is governed by an independently checked artifact: `source:
  independent-tool`, bound to the artifact digest, and not bound to a different trial. A generated
  `report` from the SUT, and a SUT message, corroborate only.
* `state` is governed by an independently observed state: `source: operator` or `independent-tool`,
  not bound to a different trial. A SUT-produced statement about its own state corroborates only.
* `operation-executed` is governed by a completeness-qualified execution log: `kind: log` with
  `completeness: complete`. A `partial` or `unknown` log, and a SUT message asserting the operation
  ran, corroborate only.

Three rules hold across all three rows, and each is the roadmap's own sentence:

1. **Precedence is claim-relative, not a universal ranking.** There is no global ordering of evidence
   kinds, which is why `claim_type` is an argument and not a detail: the same two items govern
   different claims.
2. **Binding is a precondition, not a tiebreak.** An item bound to a *different* trial or
   configuration is not *weaker* for the claim -- it is not evidence for that claim at all, and it is
   `excluded` rather than ranked below the others. This is the other half of the seam
   `classify_admissibility` leaves open: the three `BINDING_FAILURE_REASONS` demote an item there and
   never make it inadmissible, precisely because exclusion from a claim is expressed here. An item
   bound to **no** trial is a different case and is not excluded -- see
   :data:`BINDING_FAILURE_REASONS` -- because `binding.trial_ref` is optional for session-level gate
   evidence, and excluding it would make the trial-less group empty by construction.
3. **An unresolved conflict is recorded, never resolved by assertion.** When the strongest candidates
   disagree, `governing` is `None` and the disagreeing pairs are named in `unresolved`.

The disagreement is *read off the record* rather than guessed at: two candidates conflict when both
bind an `artifact_digest` and the two digests differ, which is to say they are statements about two
different states of the artifact and no roadmap rule picks between them. Candidates that agree on
everything recorded are not in conflict -- reporting them as one would block a claim nothing
disputes -- so the **first of them in the caller's input order** governs and the rest corroborate it.

That order is not a recency rule and nothing here reads a timestamp. `precedence`'s production
caller hands the items over in tracked-object order (`evidence-` + the minted `intake_id`), which is
arbitrary but *stable*: two reads of an unchanged session name the same governing item, which is
what a derived-on-every-read verdict has to guarantee. It is deliberately not `recorded_at`, for the
reason `load_intakes` and `load_trials` refuse to sort by one -- a timestamp read out of untrusted
content is not an ordering key a reader may rely on -- and a governing item chosen by a field a
hand-edited record controls would be worse than one chosen arbitrarily and stably.

**What conflict detection can and cannot see.** `binding.artifact_digest` is the only fact an intake
records *about the state of the world the claim is about*; everything else on the record is
provenance. So an unresolved conflict is reachable only between two candidates that both bind a
digest, whatever the claim type -- and since a digest is chiefly recorded for `artifact-correctness`,
two contradicting `state` observations or two contradicting execution logs that record no digest are
reported as agreement rather than as a conflict. That is a limit of what M3A-2a *records*, not a
rule about what conflicts: the claim itself has no record here, because a claim is bound to a
checkpoint and checkpoints are M3A-2b. M3A-2b, which turns every `unresolved` into a `Blocked`
checkpoint, must not assume the absence of one means the candidates agreed about anything but their
digests.

**`precedence`'s one production caller in this plan is `evidence-show`** (Task 11), which runs it per
`(trial_ref, claim_type)` group and reports every `unresolved` result as that view's `conflicts`,
beside each item's derived admissibility. That is what makes the roadmap's "conflict-resolution
rules" deliverable visible rather than merely unit-tested. What is deferred is the **record** of an
assessor resolving one: a resolution's claim cannot be bound to anything before checkpoints exist, so
`evidence-resolve` and the recorded resolution are **M3A-2b's**, against a claim that exists. This
plan ships the rules; nothing here decides anything, it shows what the rules say.

Unlike everything else in this module, an unrecognized `claim_type` **raises**. It is a closed
vocabulary term supplied by the caller rather than content read out of an untrusted root -- the
distinction `gates._gate_by_id_or_raise` already draws for an unknown gate id -- and its one
production caller iterates the vocabulary's own members.

What M3A-2b added (Task 7)
--------------------------------------------------------------------------------------------------

Two additions, both additive, and each closing a seam M3A-2a recorded rather than invented.

**The fourth binding dimension.** The roadmap names four binding dimensions -- *"the same trial,
configuration, checkpoint, and artifact digest"* -- and M3A-2a implemented three, because a `chk-`
id is minted by a checkpoint record that did not exist until then. `classify_admissibility`
gains an optional `checkpoint_ref` keyword; passing it consults the dimension, omitting it (the
default, and every M3A-2a caller) leaves the answer byte-identical. `REASON_CHECKPOINT_MISMATCH`
joins `BINDING_FAILURE_REASONS` -- an item collected against a different control-point outcome is not
weaker for this claim, it is not evidence for it -- while `REASON_UNBOUND_TO_CHECKPOINT` does not,
for the reason `REASON_UNBOUND_TO_TRIAL` gives and for a sharper one of its own: naming no checkpoint
is the *common* case, since evidence collected before the record was minted cannot cite it.

**`precedence_with_resolutions`, the one resolution-aware spelling.** `precedence` says what the
rules say; this says what the rules say once the session's recorded resolutions are applied. The
writer (`record_checkpoint`, refusing a `Pass` over a pair that still stands) and the readers
(`get_checkpoint_view`, `session validate`) all call the one function, so a recorded checkpoint and
the view of it cannot disagree about which conflicts remain open.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional, cast

#: `evidence_source`, the fact claim-relative precedence turns on.
SOURCE_SUT = "sut"
SOURCE_OPERATOR = "operator"
SOURCE_INDEPENDENT_TOOL = "independent-tool"
SOURCE_SUPPLIED = "supplied"
EVIDENCE_SOURCES = frozenset(
    {SOURCE_SUT, SOURCE_OPERATOR, SOURCE_INDEPENDENT_TOOL, SOURCE_SUPPLIED}
)

#: The two sources whose production is independent of the system under test.
INDEPENDENT_SOURCES = frozenset({SOURCE_OPERATOR, SOURCE_INDEPENDENT_TOOL})

#: `evidence_completeness`. Three-valued rather than boolean because "known to have gaps" and
#: "nobody established whether it has gaps" are different facts, and only the second is recoverable
#: by asking.
COMPLETENESS_COMPLETE = "complete"
COMPLETENESS_PARTIAL = "partial"
COMPLETENESS_UNKNOWN = "unknown"
EVIDENCE_COMPLETENESS_VALUES = frozenset(
    {COMPLETENESS_COMPLETE, COMPLETENESS_PARTIAL, COMPLETENESS_UNKNOWN}
)

#: The one `evidence_kind` whose completeness qualifier the schema *requires*, because the roadmap's
#: rule is specifically that a completeness-qualified execution log governs whether an operation ran.
LOG_KIND = "log"

#: M1's frozen `evidence_strength`, strongest first.
AUTHORITY_DEMONSTRATED = "Demonstrated"
AUTHORITY_DOCUMENTED = "Documented"
AUTHORITY_ASSERTED = "Asserted"
AUTHORITY_VALUES = (AUTHORITY_DEMONSTRATED, AUTHORITY_DOCUMENTED, AUTHORITY_ASSERTED)

#: `claim_type`: what an item is offered as evidence *of*. Precedence is relative to one of these
#: rather than a universal ranking across unlike evidence, which is why it is `precedence`'s first
#: argument and not a detail of the items.
CLAIM_ARTIFACT_CORRECTNESS = "artifact-correctness"
CLAIM_STATE = "state"
CLAIM_OPERATION_EXECUTED = "operation-executed"
CLAIM_TYPES = frozenset({CLAIM_ARTIFACT_CORRECTNESS, CLAIM_STATE, CLAIM_OPERATION_EXECUTED})

# --------------------------------------------------------------------------
# Reasons.
#
# Named rather than free text, and declared as a closed set, for the reason every other closed set in
# this package is: a reader matches on them. The fail-closed ones make an item inadmissible; the
# demoting ones cap its authority at `Documented`; the last two only explain which authority row was
# taken.
# --------------------------------------------------------------------------

#: Fail-closed: the item may not be relied on at all.
REASON_INTAKE_NOT_A_MAPPING = "intake-not-a-mapping"
REASON_SESSION_ID_MISSING = "session-id-missing"
REASON_SESSION_MISMATCH = "session-mismatch"
REASON_REFERENCE_MISSING = "reference-missing"
REASON_EVIDENCE_KIND_MISSING = "evidence-kind-missing"
REASON_SOURCE_MISSING = "source-missing"
REASON_SOURCE_UNRECOGNIZED = "source-unrecognized"
REASON_BINDING_MISSING = "binding-missing"
REASON_CONFIGURATION_BASELINE_MISSING = "configuration-baseline-missing"
REASON_LOG_COMPLETENESS_MISSING = "log-completeness-missing"
REASON_COMPLETENESS_UNRECOGNIZED = "completeness-unrecognized"
REASON_INTEGRITY_UNVERIFIED = "integrity-unverified"

#: Demoting: the item is recorded with what it is, and what it is falls short of `Demonstrated`.
REASON_COMPLETENESS_PARTIAL = "completeness-partial"
REASON_COMPLETENESS_UNKNOWN = "completeness-unknown"
REASON_COLLECTOR_UNRECORDED = "collector-unrecorded"
REASON_COLLECTOR_UNREGISTERED = "collector-unregistered"
REASON_UNBOUND_TO_TRIAL = "unbound-to-trial"
REASON_TRIAL_UNRESOLVED = "trial-unresolved"
REASON_TRIAL_MISMATCH = "trial-mismatch"
REASON_CONFIGURATION_BASELINE_MISMATCH = "configuration-baseline-mismatch"

#: The fourth binding dimension (M3A-2b Task 7). Consulted only when the caller supplies a
#: `checkpoint_ref`, so every M3A-2a caller's answer is unchanged. Neither reason caps `authority`:
#: `unbound-to-checkpoint` is the *common* case -- a `chk-` id is minted at record time and evidence
#: collected before the record existed cannot cite one -- so demoting on it would put `Demonstrated`
#: out of reach of the whole path the parameter exists for; and `checkpoint-mismatch` excludes the
#: item from the claim outright (:data:`BINDING_FAILURE_REASONS`), so ranking it below the others as
#: well would be the binding-as-tiebreak the roadmap's second cross-cutting rule forbids.
REASON_UNBOUND_TO_CHECKPOINT = "unbound-to-checkpoint"
REASON_CHECKPOINT_MISMATCH = "checkpoint-mismatch"

#: Explanatory: which authority row was taken, and why.
REASON_SOURCE_IS_SUT = "source-is-sut"
REASON_SOURCE_IS_SUPPLIED = "source-is-supplied"
REASON_INDEPENDENTLY_OBTAINED = "independently-obtained"

#: Every reason `classify_admissibility` can produce. A reason minted inline would be a value no
#: reader knows about.
ADMISSIBILITY_REASONS = frozenset(
    {
        REASON_INTAKE_NOT_A_MAPPING,
        REASON_SESSION_ID_MISSING,
        REASON_SESSION_MISMATCH,
        REASON_REFERENCE_MISSING,
        REASON_EVIDENCE_KIND_MISSING,
        REASON_SOURCE_MISSING,
        REASON_SOURCE_UNRECOGNIZED,
        REASON_BINDING_MISSING,
        REASON_CONFIGURATION_BASELINE_MISSING,
        REASON_LOG_COMPLETENESS_MISSING,
        REASON_COMPLETENESS_UNRECOGNIZED,
        REASON_INTEGRITY_UNVERIFIED,
        REASON_COMPLETENESS_PARTIAL,
        REASON_COMPLETENESS_UNKNOWN,
        REASON_COLLECTOR_UNRECORDED,
        REASON_COLLECTOR_UNREGISTERED,
        REASON_UNBOUND_TO_TRIAL,
        REASON_TRIAL_UNRESOLVED,
        REASON_TRIAL_MISMATCH,
        REASON_CONFIGURATION_BASELINE_MISMATCH,
        REASON_UNBOUND_TO_CHECKPOINT,
        REASON_CHECKPOINT_MISMATCH,
        REASON_SOURCE_IS_SUT,
        REASON_SOURCE_IS_SUPPLIED,
        REASON_INDEPENDENTLY_OBTAINED,
    }
)

#: The four reasons that report a **binding** failure. `classify_admissibility` demotes an item for
#: each of them and leaves it admissible; `precedence` excludes it from the claim. That split is the
#: roadmap's second cross-cutting rule -- binding is a precondition, not a tiebreak -- and the two
#: functions have to agree on which reasons carry it, so the set is named once rather than spelled on
#: both sides.
#:
#: :data:`REASON_UNBOUND_TO_TRIAL` is deliberately **not** a member, though it is demoting like the
#: three that are. An item that names no trial is not bound to a *different* one: `binding.trial_ref`
#: is optional precisely because session-level gate evidence is not per-trial -- M3A-2b's G0-G5
#: observations require non-empty `evidence_refs` and belong to no trial -- and `evidence-show`'s
#: caller groups such items into their own `trial_ref: None` group. Excluding them would make that
#: group empty by construction: every trial-less item would be excluded from every claim under every
#: claim type, no trial-less item could ever govern or conflict, and the roadmap's third
#: cross-cutting rule would be unreachable for the whole class. Naming *no* trial is a weaker binding
#: (it caps authority at `Documented`, since `Demonstrated` requires the trial and its baseline), not
#: a binding to something else.
#:
#: :data:`REASON_UNBOUND_TO_CHECKPOINT` is not a member either, for that reason and for a sharper one
#: of its own: it is the **common** case rather than the exception. A `chk-` id is minted by
#: `record_checkpoint` and evidence collected before that record existed cannot cite one, so
#: excluding an item that names no checkpoint would leave every first record of every control point
#: resting on nothing at all.
BINDING_FAILURE_REASONS = frozenset(
    {
        REASON_TRIAL_UNRESOLVED,
        REASON_TRIAL_MISMATCH,
        REASON_CONFIGURATION_BASELINE_MISMATCH,
        REASON_CHECKPOINT_MISMATCH,
    }
)

#: M1's `conflict_resolution_basis`, the Python-side spelling of the vocabulary term
#: `precedence_with_resolutions` reads off a resolution record. Only `subject-mismatch` *covers* a
#: pair: it says the two items describe two different states of the artifact and the checkpoint's
#: claim is about one of them, which the service verified against the checkpoint's own
#: `subject_artifact_digest` before writing the record. `unresolvable` says neither the rules nor the
#: recorded facts settle it -- it confirms the conflict rather than covering it -- and what it
#: additionally does is pin every checkpoint citing it to `Blocked`, which is a rule about a status
#: and belongs to `checkpoint_rules`, not here.
RESOLUTION_BASIS_SUBJECT_MISMATCH = "subject-mismatch"
RESOLUTION_BASIS_UNRESOLVABLE = "unresolvable"
CONFLICT_RESOLUTION_BASES = frozenset(
    {RESOLUTION_BASIS_SUBJECT_MISMATCH, RESOLUTION_BASIS_UNRESOLVABLE}
)


@dataclass(frozen=True)
class Admissibility:
    """One evidence item's derived admissibility.

    `admissible` says whether the item may be relied on **at all**; `authority` says how strongly, on
    M1's frozen `evidence_strength` scale. Neither is a verdict about a checkpoint or a criterion --
    `Pass`/`Fail`/`Blocked` belongs to M3A-2b's checkpoint and the criterion verdict to M3C.

    `reasons` is an ordered tuple of members of `ADMISSIBILITY_REASONS`, in the fixed order the
    checks run in, so two reads of one session produce byte-identical output.
    """

    admissible: bool
    authority: str
    reasons: tuple[str, ...]


def _text(value):
    """`value` if it is a non-empty string, else `None`.

    Every field this module reads is a non-empty string in both schemas, so "absent", "null",
    "the empty string" and "a number somebody hand-edited in" are one condition with one answer --
    which is what keeps the caller from having to type-check before asking.
    """
    if isinstance(value, str) and value:
        return value
    return None


def _accepted_checkpoint_refs(checkpoint_ref) -> frozenset:
    """The `chk-` ids an item may name and still count as bound, from what the caller handed over.

    One id or any iterable of them, because `record_checkpoint` passes the record's own id **and its
    whole `supersedes` chain**: a checkpoint re-recorded after a resolution carries a new id, and the
    evidence collected against the superseded one is the same evidence for the same control-point
    outcome. Anything unreadable normalizes to the empty set, which matches nothing -- the argument
    is the caller's rather than content, but a `TypeError` escaping here would still reach the CLI
    as exit 3, which is the one thing this module promises never to do.
    """
    candidates: tuple[Any, ...]
    if isinstance(checkpoint_ref, str):
        candidates = (checkpoint_ref,)
    else:
        try:
            candidates = tuple(checkpoint_ref)
        except TypeError:
            candidates = ()
    return frozenset(ref for ref in candidates if _text(ref) is not None)


def classify_admissibility(
    intake,
    *,
    trial,
    session_id: str,
    integrity_verified: bool,
    collector_registered: bool,
    checkpoint_ref=None,
) -> Admissibility:
    """Derive one intake record's admissibility from the recorded facts.

    `intake` is an `evidence-intake-record` document, `trial` the `trial-execution-record` its
    `binding.trial_ref` names (or `None` when it names none, or none this session tracks),
    `session_id` the session doing the reading, `integrity_verified` whether the stored bytes still
    hash to the digest they are filed under, and `collector_registered` whether
    `reference.collected_by` names a participant in the frozen register.

    `checkpoint_ref` completes the roadmap's **four binding dimensions** -- "the same trial,
    configuration, checkpoint, and artifact digest" -- of which M3A-2a could implement only three,
    because a `chk-` id is minted by a record that did not exist until M3A-2b. It is one id or an
    iterable of them (the deriving checkpoint's own id together with its `supersedes` chain, so a
    re-record does not exclude the superseded id's evidence), and it is **optional**: `None` means
    the dimension is not consulted at all, which is what keeps every M3A-2a caller's answer
    byte-identical. An empty collection is a different input -- the dimension *is* consulted and
    nothing matches -- because a caller that thought it had a chain and did not should be refused
    rather than waved through.

    An item that names **no** checkpoint is recorded as `unbound-to-checkpoint` and neither excluded
    nor demoted, for the reason `REASON_UNBOUND_TO_TRIAL` already gives and for a sharper one: a
    `chk-` id cannot be cited by evidence collected before the record that mints it, so naming none
    is the normal case rather than a defect. An item bound to a *different* checkpoint is
    `checkpoint-mismatch`, which `precedence` excludes from the claim -- not weaker for it, not
    evidence for it.

    Never raises for content: every input is treated as untrusted, and an item the rules cannot make
    sense of comes back `admissible=False` with a named reason.
    """
    if not isinstance(intake, Mapping):
        return Admissibility(
            admissible=False,
            authority=AUTHORITY_ASSERTED,
            reasons=(REASON_INTAKE_NOT_A_MAPPING,),
        )

    reasons = []
    fatal = False

    # Session membership. Content addressing proves only that bytes match the name they are filed
    # under, so another session's intake -- a valid document of the wrong session -- would verify
    # perfectly when copied in. The service compares them on every read; a verdict derived from a
    # foreign record would be derived from the wrong facts.
    recorded_session = _text(intake.get("session_id"))
    if recorded_session is None:
        reasons.append(REASON_SESSION_ID_MISSING)
        fatal = True
    elif recorded_session != session_id:
        reasons.append(REASON_SESSION_MISMATCH)
        fatal = True

    # M1's frozen reference, and the kind that selects the completeness rule.
    reference = intake.get("reference")
    kind = None
    if not isinstance(reference, Mapping):
        reference = None
        reasons.append(REASON_REFERENCE_MISSING)
        fatal = True
    else:
        kind = _text(reference.get("kind"))
        if kind is None:
            reasons.append(REASON_EVIDENCE_KIND_MISSING)
            fatal = True

    # Provenance: how independent of the system under test this item's production was.
    source = _text(intake.get("source"))
    if source is None:
        reasons.append(REASON_SOURCE_MISSING)
        fatal = True
    elif source not in EVIDENCE_SOURCES:
        reasons.append(REASON_SOURCE_UNRECOGNIZED)
        fatal = True

    # Binding. Only the configuration baseline is required of every item; `trial_ref` is optional,
    # because gate evidence is session-level rather than per-trial.
    binding = intake.get("binding")
    baseline = None
    trial_ref = None
    binding_missing = not isinstance(binding, Mapping)
    if binding_missing:
        reasons.append(REASON_BINDING_MISSING)
        fatal = True
    else:
        baseline = _text(cast(Mapping, binding).get("configuration_baseline_declaration"))
        if baseline is None:
            reasons.append(REASON_CONFIGURATION_BASELINE_MISSING)
            fatal = True
        trial_ref = _text(cast(Mapping, binding).get("trial_ref"))

    # Completeness. Required of a `log` and optional of every other kind -- the schema's conditional
    # has deliberately no `else`, so a non-`log` item may legitimately carry one, and when it does it
    # is read exactly as a log's is. What it never means is that an unqualified non-log is short of
    # anything.
    incomplete = False
    completeness = intake.get("completeness")
    if completeness is None:
        if kind == LOG_KIND:
            reasons.append(REASON_LOG_COMPLETENESS_MISSING)
            fatal = True
    else:
        value = _text(completeness)
        if value is None or value not in EVIDENCE_COMPLETENESS_VALUES:
            reasons.append(REASON_COMPLETENESS_UNRECOGNIZED)
            fatal = True
        elif value == COMPLETENESS_PARTIAL:
            reasons.append(REASON_COMPLETENESS_PARTIAL)
            incomplete = True
        elif value == COMPLETENESS_UNKNOWN:
            reasons.append(REASON_COMPLETENESS_UNKNOWN)
            incomplete = True

    # Integrity: the one fact the service computes by re-hashing the stored bytes. If they are not
    # the bytes the record names, nothing else about the item can be relied on.
    if not integrity_verified:
        reasons.append(REASON_INTEGRITY_UNVERIFIED)
        fatal = True

    # Who is answerable for the artifact. Recorded and demoted, never refused: anyone may hand one
    # over, including the SUT developer, and refusing that would make the weakest evidence class
    # unrecordable rather than weak.
    unattributable = False
    if reference is None:
        # The whole reference is already reported as missing, and the collector is a field *of* it:
        # a second reason for one absent object would read as two defects. The baseline comparison
        # below is guarded the same way, and for the same reason.
        pass
    else:
        collected_by = _text(reference.get("collected_by"))
        if collected_by is None:
            reasons.append(REASON_COLLECTOR_UNRECORDED)
            unattributable = True
        elif not collector_registered:
            reasons.append(REASON_COLLECTOR_UNREGISTERED)
            unattributable = True

    # Binding to a trial, and through it to the configuration the trial ran against. A failure here
    # is not a malformed record: it is an item that is evidence within something else, which
    # `precedence` turns into an exclusion from the claim rather than a rank below the others.
    # `unbound-to-trial` is the exception and is not in `BINDING_FAILURE_REASONS`: naming no trial
    # is not naming a different one, and gate evidence is session-level by design.
    bound_to_trial = False
    bound_to_baseline = False
    if binding_missing:
        # One defect, one reason: a record with no `binding` object at all does not also *name no
        # trial* -- it has nowhere to name one -- and `binding-missing` already says so.
        pass
    elif trial_ref is None:
        reasons.append(REASON_UNBOUND_TO_TRIAL)
    elif not isinstance(trial, Mapping):
        reasons.append(REASON_TRIAL_UNRESOLVED)
    elif _text(trial.get("trial_id")) != trial_ref:
        reasons.append(REASON_TRIAL_MISMATCH)
    else:
        bound_to_trial = True
        initial_state = trial.get("initial_state")
        trial_baseline = (
            _text(initial_state.get("configuration_baseline_declaration"))
            if isinstance(initial_state, Mapping)
            else None
        )
        if baseline is None:
            # Already reported as missing; there is nothing to compare, and a second reason for one
            # defect would read as two.
            pass
        elif trial_baseline == baseline:
            bound_to_baseline = True
        else:
            reasons.append(REASON_CONFIGURATION_BASELINE_MISMATCH)

    # Binding to a checkpoint -- the fourth dimension, and the one M3A-2a had nothing to bind to.
    # Consulted only when the caller supplies it, and skipped entirely when the record carries no
    # `binding` object: one defect, one reason, exactly as the trial block above is skipped.
    if checkpoint_ref is not None and not binding_missing:
        accepted = _accepted_checkpoint_refs(checkpoint_ref)
        recorded_checkpoint = _text(cast(Mapping, binding).get("checkpoint_ref"))
        if recorded_checkpoint is None:
            reasons.append(REASON_UNBOUND_TO_CHECKPOINT)
        elif recorded_checkpoint not in accepted:
            reasons.append(REASON_CHECKPOINT_MISMATCH)

    if source == SOURCE_SUT:
        reasons.append(REASON_SOURCE_IS_SUT)
        authority = AUTHORITY_ASSERTED
    elif fatal:
        authority = AUTHORITY_ASSERTED
    elif source == SOURCE_SUPPLIED:
        reasons.append(REASON_SOURCE_IS_SUPPLIED)
        authority = AUTHORITY_DOCUMENTED
    elif bound_to_trial and bound_to_baseline and not incomplete and not unattributable:
        reasons.append(REASON_INDEPENDENTLY_OBTAINED)
        authority = AUTHORITY_DEMONSTRATED
    else:
        authority = AUTHORITY_DOCUMENTED

    return Admissibility(
        admissible=not fatal,
        authority=authority,
        reasons=tuple(reasons),
    )


# --------------------------------------------------------------------------
# Claim-relative precedence (Task 6).
#
# `classify_admissibility` sees one item; everything that depends on a sibling lives below. The
# roadmap's precedence paragraph is the whole specification and the three predicates are a
# transcription of its three rows -- nothing here invents an ordering it does not state.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceItem:
    """One intake as `precedence` sees it.

    `intake_id` is the id the session tracks the record under, carried beside the document rather
    than read out of it so a hand-edited record can still be *named* in the answer;
    `admissibility` is the verdict `classify_admissibility` already derived for it, passed in for the
    reason that function takes `integrity_verified` and `collector_registered` -- the facts underneath
    it need the stored bytes and the frozen register, and this module has neither.
    """

    intake_id: str
    intake: Mapping
    admissibility: Admissibility


@dataclass(frozen=True)
class Precedence:
    """What the rules say about one claim, over one set of items.

    * `governing` -- the one item the claim rests on, or `None` when nothing qualifies and when the
      strongest candidates disagree.
    * `corroborating` -- items that support the claim without being able to override it: the
      "corroborating only" column of every row, plus candidates a stronger one outranks.
    * `excluded` -- items that are not evidence for this claim at all: inadmissible, superseded, or
      bound to a *different* trial or configuration. An item bound to **no** trial is not excluded --
      see :data:`BINDING_FAILURE_REASONS` -- it is considered for the claim like any other.
    * `unresolved` -- the pairs of equally authoritative candidates that disagree, named by
      `intake_id`. A non-empty `unresolved` is a conflict recorded rather than settled by assertion,
      and it is what `evidence-show` reports as its `conflicts`.

    An item named in `unresolved` appears in **none** of the other three, so the input set is
    `{governing} | corroborating | excluded | the ids in unresolved` and not the union of the first
    three. That is the shape rule 3 needs: an item the rules decline to choose between has not been
    ranked, so calling it corroborating would report a decision nothing made, and calling it
    excluded would report it as not evidence for the claim at all. M3A-2b turns exactly those items
    into a `Blocked` checkpoint, which is why they are reported as their own outcome.

    Every tuple keeps the order the items were handed over in, so two reads of one session produce
    byte-identical output.
    """

    governing: Optional[str]
    corroborating: tuple[str, ...]
    excluded: tuple[str, ...]
    unresolved: tuple[tuple[str, str], ...]


def _artifact_digest(intake):
    """The digest of the SUT artifact an item's claim is *about* -- a different thing from
    `reference.hash`, which is the digest of the evidence file itself."""
    if not isinstance(intake, Mapping):
        return None
    binding = intake.get("binding")
    if not isinstance(binding, Mapping):
        return None
    return _text(binding.get("artifact_digest"))


def _governs(claim_type: str, intake) -> bool:
    """Whether one item is of the shape that *governs* `claim_type`, per the row of the roadmap's
    table that names it. Binding to a trial is not re-checked here: the row is consulted for every
    item rule 2 did not exclude, and that **includes a trial-less one**, because only a binding to a
    *different* trial or configuration excludes -- naming no trial does not (see
    :data:`BINDING_FAILURE_REASONS`). So a trial-less item does reach this point and may qualify;
    what cannot reach it is an item bound elsewhere.

    Read defensively, like everything else over an untrusted document: an item whose shape cannot be
    made out simply does not qualify.
    """
    if not isinstance(intake, Mapping):
        return False
    source = _text(intake.get("source"))
    if claim_type == CLAIM_ARTIFACT_CORRECTNESS:
        # "An independently checked artifact -- `independent-tool`, bound to the trial and to the
        # artifact digest." Only the digest half is tested here; the trial half is rule 2's, and it
        # bars an item bound to a *different* trial, not a trial-less one. An independent check that
        # does not say which artifact state it checked cannot govern a claim about that artifact.
        return source == SOURCE_INDEPENDENT_TOOL and _artifact_digest(intake) is not None
    if claim_type == CLAIM_STATE:
        # "An independently observed state -- `operator` or `independent-tool`, bound to the trial."
        # The source is the whole of the row's test here: as above, the trial half is rule 2's, and a
        # trial-less observation is considered rather than excluded.
        return source in INDEPENDENT_SOURCES
    # "A completeness-qualified execution log." The qualifier is the whole of the rule, and the
    # source is deliberately not part of it: the roadmap's corroborating-only column for this row
    # names a SUT *message*, not a SUT log, and logs are usually the tool's own. A SUT-produced log
    # is `Asserted` and therefore loses to any independently obtained one that is also complete.
    reference = intake.get("reference")
    kind = _text(reference.get("kind")) if isinstance(reference, Mapping) else None
    return kind == LOG_KIND and _text(intake.get("completeness")) == COMPLETENESS_COMPLETE


def _authority_rank(authority) -> int:
    """Position on M1's frozen `evidence_strength` scale, strongest first. A value outside the scale
    ranks below all three rather than raising -- this runs over the same untrusted content the rest
    of the module does."""
    try:
        return AUTHORITY_VALUES.index(authority)
    except ValueError:
        return len(AUTHORITY_VALUES)


def _conflicting_pairs(candidates):
    """The pairs of equally authoritative candidates that **disagree**, in input order.

    The disagreement is read off the record rather than guessed at: two items that bind different
    `artifact_digest` values are statements about two different states of the artifact, and no rule
    in the roadmap picks between them. An absent digest is silence, not a third opinion, so it
    contradicts nobody.
    """
    pairs = []
    for index, first in enumerate(candidates):
        first_digest = _artifact_digest(first.intake)
        if first_digest is None:
            continue
        for second in candidates[index + 1 :]:
            second_digest = _artifact_digest(second.intake)
            if second_digest is not None and second_digest != first_digest:
                pairs.append((first.intake_id, second.intake_id))
    return tuple(pairs)


def _covering_loser(claim_type: str, pair, resolutions):
    """The item of `pair` a verified `subject-mismatch` resolution ruled *against*, or `None` when no
    resolution covers the pair.

    Read defensively, like every other document this module sees. Four things must hold, and each is
    a fact the service verified before it wrote the record -- what is checked here is only that the
    record says so:

    * the basis is `subject-mismatch`. `unresolvable` covers nothing: it *confirms* the conflict, and
      what it does to a checkpoint's status is `checkpoint-blocked-by-resolution`'s rule.
    * the claim is this claim. Precedence is claim-relative and so is its resolution -- the same two
      items conflict for one claim and agree for another.
    * the pair is this pair, **whichever way round it was named**. A conflict between two items is
      one conflict; the order `precedence` reports comes from the caller's item order, and a
      checkpoint judges a subset of what `evidence-show` walks, so an order-sensitive match could
      leave one conflict settled for one caller and standing for the other -- the divergence this
      function exists to make impossible.
    * `governing` names one of the two. A resolution that dropped the pair without naming what
      survived it would have removed a conflict and left nothing to rest the claim on.
    """
    first, second = pair
    for document in resolutions:
        if not isinstance(document, Mapping):
            continue
        if _text(document.get("basis")) != RESOLUTION_BASIS_SUBJECT_MISMATCH:
            continue
        if _text(document.get("claim_type")) != claim_type:
            continue
        conflict = document.get("conflict")
        if not isinstance(conflict, Mapping):
            continue
        if {_text(conflict.get("first")), _text(conflict.get("second"))} != {first, second}:
            continue
        governing = _text(document.get("governing"))
        if governing == first:
            return second
        if governing == second:
            return first
    return None


def _precedence(claim_type: str, items, resolutions) -> Precedence:
    """The one implementation both public spellings delegate to.

    `resolutions` is empty for `precedence` and the cited resolution documents for
    `precedence_with_resolutions`, which is the whole difference between them. One body, so the
    writer that refuses a `Pass` and the views that render what still stands cannot answer
    differently.
    """
    if claim_type not in CLAIM_TYPES:
        raise ValueError(
            "unknown claim type: {!r} (expected one of: {})".format(
                claim_type, ", ".join(sorted(CLAIM_TYPES))
            )
        )

    entries = tuple(items)

    # Supersession is a fact about a sibling: an item is superseded when another item in this set
    # names it. Chains are allowed by `evidence-add --supersedes`, and following them needs nothing
    # more than this, since every earlier link is named by its own successor. Nothing is deleted --
    # an earlier audit entry names it -- so exclusion is how a correction takes effect.
    superseded = set()
    for entry in entries:
        if isinstance(entry.intake, Mapping):
            target = _text(entry.intake.get("supersedes"))
            if target is not None:
                superseded.add(target)

    # Positions rather than entries, so an item a resolution rules against can join the exclusions
    # **in its own input position**: every tuple keeps the caller's order, and that is the guarantee
    # two reads of one unchanged session rest on.
    excluded = set()
    considered = []
    for index, entry in enumerate(entries):
        verdict = entry.admissibility
        if not verdict.admissible:
            # An item that may not be relied on at all cannot be the item a claim rests on.
            excluded.add(index)
        elif entry.intake_id in superseded:
            excluded.add(index)
        elif BINDING_FAILURE_REASONS.intersection(verdict.reasons):
            # Rule 2: not weaker for the claim -- not evidence for it.
            excluded.add(index)
        else:
            considered.append(index)

    candidates = [
        entries[index] for index in considered if _governs(claim_type, entries[index].intake)
    ]

    governing = None
    unresolved: tuple[tuple[str, str], ...] = ()
    ruled_against: frozenset[str] = frozenset()
    if candidates:
        strongest = min(_authority_rank(entry.admissibility.authority) for entry in candidates)
        top = [
            entry
            for entry in candidates
            if _authority_rank(entry.admissibility.authority) == strongest
        ]
        unresolved = _conflicting_pairs(top)
        if unresolved and resolutions:
            # A recorded resolution removes the pair it covers and names which of the two the claim
            # was about; the other is a statement about a different state of the artifact, which is
            # the definition of not being evidence for this claim.
            standing = []
            losers = set()
            for pair in unresolved:
                loser = _covering_loser(claim_type, pair, resolutions)
                if loser is None:
                    standing.append(pair)
                else:
                    losers.add(loser)
            unresolved = tuple(standing)
            ruled_against = frozenset(losers)
        if not unresolved:
            # Candidates that agree on everything recorded corroborate one another rather than
            # conflict, so the first of them **in the caller's input order** governs and the rest
            # support it. Not the earliest recorded: nothing here reads a timestamp, and the
            # production caller's order is tracked-object order -- arbitrary but stable, so two
            # reads of an unchanged session agree. Reporting agreement as a conflict would block a
            # claim nothing disputes.
            #
            # `eligible` is `top` itself whenever no resolution was applied, so this is the M3A-2a
            # answer unchanged. It is empty only when resolutions between them rule against every
            # candidate, and then nothing governs -- picking one anyway would be the pass by
            # assertion the whole resolution record exists to forbid.
            eligible = [entry for entry in top if entry.intake_id not in ruled_against]
            if eligible:
                governing = eligible[0].intake_id

    conflicting = {intake_id for pair in unresolved for intake_id in pair}
    # A pair that still stands wins: an item named in an open conflict is reported there and nowhere
    # else, so the four groups stay a partition of the input.
    ruled_against = ruled_against - conflicting
    excluded.update(index for index in considered if entries[index].intake_id in ruled_against)

    return Precedence(
        governing=governing,
        corroborating=tuple(
            entries[index].intake_id
            for index in considered
            if index not in excluded
            and entries[index].intake_id != governing
            and entries[index].intake_id not in conflicting
        ),
        excluded=tuple(entries[index].intake_id for index in sorted(excluded)),
        unresolved=unresolved,
    )


def precedence(*, claim_type: str, items) -> Precedence:
    """Answer which of `items` governs a claim of `claim_type`, and which conflicts remain open.

    `items` is any iterable of `EvidenceItem`, each carrying an intake document and the
    `Admissibility` already derived for it; the caller has grouped them, typically per trial. The
    answer is claim-relative by construction: the same set produces different governing items under
    different claim types, because the roadmap states no global ordering of evidence kinds.

    Nothing an assessor recorded is consulted here: this is what the **rules** say, over the facts
    the intakes carry and nothing else. `precedence_with_resolutions` is the same answer with the
    session's recorded resolutions applied.

    Raises `ValueError` for a `claim_type` outside `CLAIM_TYPES` -- a caller argument, not content.
    Content never raises: an item whose document cannot be made out simply does not qualify.
    """
    return _precedence(claim_type, items, ())


def precedence_with_resolutions(*, claim_type: str, items, resolutions) -> Precedence:
    """`precedence`'s answer with the session's recorded conflict resolutions applied.

    `resolutions` is any iterable of `evidence-resolution-record` documents -- the ones a checkpoint
    cites. A verified `subject-mismatch` resolution removes the pair it covers from `unresolved` and
    excludes the item it ruled against, so a claim whose conflicts have all been resolved has a
    governing item again and may be recorded `Pass`. An `unresolvable` resolution covers nothing: it
    confirms the conflict, and what it does to a checkpoint's status is `checkpoint_rules`' rule.

    **This is the one resolution-aware spelling.** `record_checkpoint` (the writer, refusing a `Pass`
    over a pair that still stands) and `get_checkpoint_view` / `session validate` (the readers,
    rendering what still stands and flagging a conflict that arrived after the record was made) all
    call this function, so the recording verb and the view of what it recorded cannot disagree about
    what the rules say. Two callers each subtracting covered pairs for themselves would be one rule
    with two spellings.

    Raises `ValueError` for a `claim_type` outside `CLAIM_TYPES`, exactly as `precedence` does: a
    second entry point that answered where the first raised would be a way round the guard.
    """
    return _precedence(claim_type, items, tuple(resolutions))
