"""What a recorded control-point outcome may say, over the evidence and the resolutions it cites.

This module answers four questions, and writes nothing:

- **What does the outcome rest on?** :func:`_control_point` resolves the control point from the
  bound plan, and :func:`_cited_items` derives the admissibility of each cited intake at this read.
- **Which rulings does it carry?** A resolution binds only within the `supersedes` chain it was
  recorded in, and a `subject-mismatch` one only while the record is about the state of the artifact
  the ruling was verified against: :func:`_resolution_binds`.
- **Does it answer a control point that is already answered?** :func:`_correction_issue`.
- **Is its status supportable?** :func:`_status_support_issues` for the cited evidence, and
  :func:`_comparison_contradiction` for the trial's current comparison.

**A conflict is never passed by assertion.** `Pass` is refused while any conflicting pair stands
(`checkpoint-conflict-unresolved`), refused again with no governing item (`checkpoint-ungoverned`)
or with one about another state of the artifact (`checkpoint-subject-mismatch`), and any status but
`Blocked` is refused while an `unresolvable` resolution is cited
(`checkpoint-blocked-by-resolution`).

**One predicate, two callers.** The writer asks :func:`_status_support_issues` through
:func:`_status_refusal`, and the read view asks it again over the evidence as it stands now, so a
recorded `Pass` is not held to less on a read than it was when it was written.

The conflict itself is derived by the pure `admissibility.precedence_with_resolutions`, which the
callers ask and whose verdict they hand in. The records are read through `checkpoint_records`.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence, cast

from tools.assessment import admissibility, catalog_loader, finding_mapping
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_records,
    evidence_service,
    session_manifest,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError

#: The two members of M1's frozen `test_status` this module has rules about. Spelled here rather than
#: derived, because they are the two words the *rules* turn on -- `Pass` is what a conflict refuses
#: and `Blocked` is what an `unresolvable` resolution pins to -- while the closed membership of the
#: whole set stays `operator-checkpoint.schema.json`'s, checked by validating the embedded document
#: against it rather than by a second Python-side set here.
CHECKPOINT_PASS_STATUS = "Pass"
CHECKPOINT_BLOCKED_STATUS = "Blocked"


def _checkpoint_subjects(
    layout: session_manifest.SessionLayout, checkpoint_refs: Sequence[str]
) -> dict[str, Optional[str]]:
    """`checkpoint_ref` -> the `subject_artifact_digest` that record carries, or `None`.

    The digest a `subject-mismatch` resolution recorded against a checkpoint was **verified
    against**, looked up per checkpoint rather than stored on the resolution: `record_resolution`
    reads it off the checkpoint it names and writes only the winner it derived, so the checkpoint is
    where the question "which state of the artifact was that ruling about?" is answered.

    Read through :func:`checkpoint_records.load_checkpoint`, the same all-or-nothing reads
    :func:`checkpoint_records._supersedes_chain` makes over the same ids -- a damaged link is
    `checkpoint-invalid` here as it is there, rather than a silently absent digest that would let a
    transplanted resolution through.
    """
    return {
        ref: checkpoint_records.load_checkpoint(layout, ref).get("subject_artifact_digest")
        for ref in checkpoint_refs
    }


def _resolution_binds(
    document: Mapping[str, Any],
    *,
    subjects: Mapping[str, Optional[str]],
    subject_artifact_digest: Optional[str],
) -> bool:
    """Whether one resolution record binds a checkpoint whose chain is `subjects` and whose claim is
    about `subject_artifact_digest`. The single predicate the writer refuses on and the read views
    filter with -- see :func:`_bound_resolutions`."""
    checkpoint_ref = document.get("checkpoint_ref")
    if checkpoint_ref not in subjects:
        return False
    if document.get("basis") != admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH:
        return True
    verified = subjects[cast(str, checkpoint_ref)]  # a key of `subjects`
    return verified is not None and verified == subject_artifact_digest


def _bound_resolutions(
    layout: session_manifest.SessionLayout,
    resolution_refs: Sequence[str],
    *,
    checkpoint_refs: Sequence[str],
    subject_artifact_digest: Optional[str],
) -> list[dict]:
    """The cited resolutions that were recorded **against this control-point outcome, about this
    state of the artifact**.

    A resolution is not a free-floating ruling. `record_resolution` verifies a `subject-mismatch`
    basis against *the checkpoint it names* -- exactly one of the conflicting pair must bind that
    record's own `subject_artifact_digest` -- so the ruling is a statement about the state of the
    artifact **that** checkpoint's claim was about. Read out of a resolution cited by some other
    checkpoint, the same record would carry its verdict onto a claim about a different state,
    without the digest ever being re-checked: a conflict passed by assertion with one extra record,
    which is the one thing this milestone exists to forbid.

    So a resolution binds where the evidence binds -- to this record and to its whole `supersedes`
    chain, the same "one control-point outcome under correction" set
    :func:`checkpoint_records._supersedes_chain` describes (`resolution-checkpoint-mismatch`).

    **The chain is not enough on its own** (review round 4). Nothing makes the members of a chain
    claim about the same artifact state: `_correction_issue` compares `(trial_ref,
    control_point_index)` and never the subject digest, so a correction was free to declare a
    *different* `subject_artifact_digest` -- or none -- and still cite a ruling verified against the
    one it superseded. That is the same transplant narrowed from "any checkpoint" to "any
    chain-mate", reachable through supported commands with one extra `--supersedes`, so a
    `subject-mismatch` resolution binds only while **this record's own subject digest is the digest
    the ruling was verified against** (`resolution-subject-mismatch`). An `unresolvable` resolution
    is verified against no digest and is unaffected: it names no winner, and every record citing one
    is pinned to `Blocked` regardless.

    `record_checkpoint` **refuses** a citation this predicate rejects; the read views filter with
    this function instead, because a record that named one is a hand-edited record and a view must
    still show the outcomes the session did record.

    Raises :class:`WorkbenchError` per :func:`checkpoint_records.load_resolution` and
    :func:`_checkpoint_subjects` -- the reads are the same ones the writer made.
    """
    subjects = _checkpoint_subjects(layout, checkpoint_refs)
    documents = [checkpoint_records.load_resolution(layout, ref) for ref in resolution_refs]
    return [
        document
        for document in documents
        if _resolution_binds(
            document, subjects=subjects, subject_artifact_digest=subject_artifact_digest
        )
    ]


def _correction_issue(
    layout: session_manifest.SessionLayout,
    *,
    trial_ref: str,
    control_point_index: int,
    supersedes: Optional[str],
) -> Optional[Issue]:
    """Refuse a checkpoint that would leave a control point answered twice, or corrected by a
    record about something else.

    Two questions, one rule: **one control point of one trial, one current outcome.** The unit is
    `(trial_ref, control_point_index)` and not the test case, because two trials naming one test
    case is what a re-attempt after a fix *is* -- `trial_service.start_trial` refuses nothing of the
    sort -- and they are two attempts with two outcomes. The whole supersession model this
    repository records corrections under rests on this unit: `_unrecorded_control_points` owes a
    record per `(trial, control point)` and treats a superseded one as no longer answering,
    `get_checkpoint_view` reports `superseded_by` as *this* outcome's correction, and M3C reads one
    verdict per control point of one attempt. Neither of the two ways of breaking it is detectable
    later:

    * a `supersedes` naming a record for a **different** `(trial_ref, control_point_index)` erases
      that control point's answer (it becomes superseded, so nothing answers it) and reports this
      record as its correction. The operator learns of it at `session close`, as an unexplained
      `checkpoint-missing` about a control point they did record. Refused `checkpoint-invalid`,
      the code the write side already gives a `supersedes` it cannot use.
    * a second record for a control point a **current** record already answers -- whether by
      omitting `supersedes` or by naming an already-superseded link -- leaves two contradictory
      outcomes with no rule saying which governs. Refused `checkpoint-exists` **naming the current
      record**, exactly as `start_input_checkpoint` refuses a second input checkpoint and for its
      reason: this is not a missing record, it is the existence of a different current one.

    Read all-or-nothing through :func:`checkpoint_records.load_checkpoints`, because the caller is a
    **writer**: a record this reader silently dropped would be a control point that looked
    unanswered, and the second answer would be written. `session validate` states the same rule on
    the read side (`session_diagnostics._duplicate_outcome_issues`), for the session somebody edited
    past this.
    """
    if supersedes is not None:
        earlier = checkpoint_records.load_checkpoint(layout, supersedes)
        if (earlier["trial_ref"], earlier["control_point_index"]) != (
            trial_ref,
            control_point_index,
        ):
            return assessment_session._issue(
                "checkpoint-invalid",
                f"the checkpoint {supersedes!r} answers control point "
                f"{earlier['control_point_index']!r} of the trial {earlier['trial_ref']!r}, and "
                f"this record answers control point {control_point_index!r} of "
                f"{trial_ref!r}. `--supersedes` names the earlier record **for the same control "
                "point**: a correction is one control-point outcome under correction, and "
                "superseding another one would erase its answer -- nothing would answer it, and "
                "`session close` would report it missing without saying why.",
                location="supersedes",
            )

    records = checkpoint_records.load_checkpoints(layout)
    superseded = {
        record["supersedes"] for record in records if record.get("supersedes") is not None
    }
    standing = [
        record["checkpoint_record_id"]
        for record in records
        if record["checkpoint_record_id"] not in superseded
        and record["checkpoint_record_id"] != supersedes
        and record["trial_ref"] == trial_ref
        and record["control_point_index"] == control_point_index
    ]
    if standing:
        return assessment_session._issue(
            "checkpoint-exists",
            f"control point {control_point_index!r} of the trial {trial_ref!r} is already "
            f"answered by {standing!r}, which nothing supersedes. A control point has one current "
            "outcome: a correction is recorded by `session checkpoint --supersedes "
            f"{standing[0]}`, which leaves the earlier record tracked and on disk as history. "
            "Recording a second current answer would leave two contradictory outcomes and no rule "
            "saying which governs"
            + (
                f" -- and {supersedes!r} is not the current one, so superseding it would leave "
                "two records nothing supersedes."
                if supersedes is not None
                else "."
            ),
            location="control_point_index",
        )
    return None


def _control_point(
    layout: session_manifest.SessionLayout, trial: Mapping[str, Any], index: Any
) -> str:
    """The text of control point `index` of the test case this trial is an attempt at.

    Resolved through the **bound plan** -- `trial_ref` -> `test_case_ref` -> that test case's
    `control_points[index]` -- so which control points exist is the frozen plan's answer rather than
    the operator's, exactly as which test cases exist already is.

    The array is shape-checked before it is indexed by `bound_plan.bound_control_points`,
    which holds that guard for both of its callers -- this one and
    `session_close_service.close_session`'s completeness check -- and states the reason in full: the
    plan lives in a root this session never writes, that content is untrusted, and a
    `TypeError` escaping here would reach the CLI as exit 3 -- "a genuine programming bug" -- for a
    published bundle somebody edited. An unusable `control_points` is `plan-binding-unreachable`,
    the code every other unusable bound artifact already gets.

    An index **outside** a perfectly readable array is a different fact and gets its own code:
    `control-point-unknown`. A test case declaring an *empty* `control_points` reaches that same
    refusal rather than the binding one -- an empty array is readable, and every index is simply
    outside it -- which also says the true thing, that this plan gives the operator nothing at this
    test case to check.

    Raises :class:`WorkbenchError` (`plan-binding-unreachable`, `control-point-unknown`).
    """
    test_case_ref = trial["test_case_ref"]
    test_case = trial_service._test_case_by_ref(layout, test_case_ref)
    points = bound_plan.bound_control_points(test_case)

    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(points):
        raise WorkbenchError(
            code="control-point-unknown",
            message=(
                f"the bound plan's test case {test_case_ref!r} declares {len(points)} control "
                f"point(s), so {index!r} addresses none of them. A checkpoint answers one control "
                "point of the frozen plan, identified by its index -- 0 is the first -- and the "
                "plan of record is what decides how many there are"
            ),
            location="control_point_index",
        )
    return points[index]


def _cited_items(
    layout: session_manifest.SessionLayout,
    *,
    evidence_refs: Sequence[str],
    register: Mapping[str, Any],
    trials: Sequence[Mapping[str, Any]],
    trial_ref: Optional[str],
    checkpoint_refs: Sequence[str],
) -> list:
    """The cited intakes, each with the admissibility derived for it **at this read**.

    Three things this function is careful about, and each is a rule stated elsewhere:

    * **only the cited items.** `evidence-show`'s sweep walks every intake of every trial; a
      checkpoint judges exactly what it cites. The two agree because both hand their item set to the
      *same* pure function -- one rule, two callers, one spelling -- with different sets.
    * **every item is classified against the checkpoint's own trial** (`trial_ref`), never against
      whichever trial the item itself names. A checkpoint answers one control point of **one
      attempt**, and its `Pass` may rest only on evidence collected within that attempt or outside
      every attempt. `classify_admissibility` compares its `trial` argument with the item's
      `binding.trial_ref`, and it does so *after* short-circuiting on a `trial_ref` of `None`
      (`admissibility.py`'s `elif trial_ref is None` branch) -- so genuinely session-level evidence
      (gate evidence, artifacts handed over outside any trial) is `unbound-to-trial`, which is not a
      `BINDING_FAILURE_REASONS` member and therefore still takes part, while an item bound to a
      *different* trial is `trial-mismatch` and `precedence` excludes it from the claim. Handing
      each item its own trial instead -- the shape M3A-2b's plan mandated in review finding I2, and
      amended there on 2026-09-05 -- let evidence collected in trial A govern a `Pass` recorded for
      trial B, because the item resolved cleanly against the trial it named.
    * **the derivation is `evidence_service._derive_admissibility`'s**, never re-implemented here:
      integrity verification and collector registration are its computations and stay its.

    `trials` is the session's trial documents, and `trial_ref` selects the checkpoint's own out of
    them; a `trial_ref` naming nothing readable leaves `trial` as `None`, which is `trial-unresolved`
    for every item that names a trial and again excludes rather than admits.

    `checkpoint_refs` is the deriving record's own id together with its whole `supersedes` chain --
    what makes the fourth binding dimension answerable at all, and what keeps a re-record from
    excluding the evidence collected against the id it supersedes.
    """
    by_id = {
        trial["trial_id"]: trial
        for trial in trials
        if isinstance(trial, Mapping) and isinstance(trial.get("trial_id"), str)
    }
    trial = by_id.get(trial_ref)
    items = []
    for ref in evidence_refs:
        intake = evidence_service._load_intake(layout, ref)
        items.append(
            admissibility.EvidenceItem(
                intake_id=ref,
                intake=intake,
                admissibility=evidence_service._derive_admissibility(
                    layout,
                    intake,
                    trial=trial,
                    register=register,
                    checkpoint_ref=checkpoint_refs,
                ),
            )
        )
    return items


def _precedence_data(verdict: admissibility.Precedence) -> dict:
    """One `Precedence` as a plain JSON object.

    Projected rather than handed over, exactly as `trial_service._independence_data` and
    :func:`input_checkpoint_service._consequences_data` project theirs: `Result.data` is
    JSON-serializable by construction because it crosses M2Db's process boundary, and a frozen
    dataclass carrying tuples of tuples is neither `json.dumps`-able nor transportable. All four
    groups are carried, because the pairs an assessor must resolve are exactly what a caller cannot
    re-derive from the other three.
    """
    return {
        "governing": verdict.governing,
        "corroborating": list(verdict.corroborating),
        "excluded": list(verdict.excluded),
        "unresolved": [list(pair) for pair in verdict.unresolved],
    }


def _resolution_binding_refusal(
    layout: session_manifest.SessionLayout,
    *,
    chain: Sequence[str],
    resolution_refs: Sequence[str],
    resolutions: Sequence[Mapping[str, Any]],
    subject_artifact_digest: Optional[str],
) -> Optional[Issue]:
    """The fourth binding dimension applied to a record's cited resolutions, or `None`.

    `_status_refusal`'s shape, for the two rules `_bound_resolutions` states and the read views
    filter with -- one function so the writer's refusal and the view's filter cannot become two
    readings of one rule:

    1. **which outcome** the ruling is about. A resolution names one checkpoint, and it binds where
       the evidence binds: to this record and to its whole `supersedes` chain
       (`resolution-checkpoint-mismatch`). Citing one recorded against any other checkpoint would
       carry its verdict onto a claim about a different state with the digests never re-checked.
    2. **which state of the artifact** it is about. A `subject-mismatch` ruling was verified against
       one checkpoint's `subject_artifact_digest`, and a record claiming about different bytes -- or
       about none -- may not cite it (`resolution-subject-mismatch`). The chain does not settle this:
       `_correction_issue` compares `(trial_ref, control_point_index)` and never the subject digest.

    The chain's subject digests are read once, here: both rules ask questions of them, and this
    record's own digest is the one being written rather than one on disk -- nothing can have been
    recorded against an id that does not exist yet, so the chain is the whole accepted set.
    """
    subjects = _checkpoint_subjects(layout, chain)
    # `not in subjects`, not `not in chain`: `subjects` is keyed by exactly the chain's elements,
    # and `_resolution_binds` asks the membership question that way. One set, written twice, is the
    # failure this module keeps naming.
    unbound = [
        ref
        for ref, document in zip(resolution_refs, resolutions)
        if document.get("checkpoint_ref") not in subjects
    ]
    if unbound:
        return assessment_session._issue(
            "resolution-checkpoint-mismatch",
            f"the resolution(s) {unbound!r} were recorded against a checkpoint this "
            "record neither is nor supersedes"
            + (
                f" (this record's chain is {list(chain)!r})."
                if chain
                else " (this record supersedes nothing)."
            )
            + " A `subject-mismatch` resolution is verified against **one** "
            "checkpoint's `subject_artifact_digest` -- exactly one of the conflicting "
            "pair must bind the state that checkpoint's claim is about -- so citing it "
            "from another checkpoint would carry that verdict onto a claim about a "
            "different state with the digests never re-checked, which is the pass by "
            "assertion the record exists to forbid. Record the resolution against the "
            "checkpoint being corrected, then re-record citing it with `--supersedes`.",
            location="resolution_refs",
        )

    transplanted = [
        ref
        for ref, document in zip(resolution_refs, resolutions)
        if not _resolution_binds(
            document,
            subjects=subjects,
            subject_artifact_digest=subject_artifact_digest,
        )
    ]
    if not transplanted:
        return None
    verified = sorted(
        {
            # A key of `subjects`: `unbound` is empty here.
            subjects.get(cast(str, document.get("checkpoint_ref")))
            for ref, document in zip(resolution_refs, resolutions)
            if ref in transplanted
        },
        key=lambda digest: "" if digest is None else digest,
    )
    return assessment_session._issue(
        "resolution-subject-mismatch",
        f"the resolution(s) {transplanted!r} were verified against the artifact "
        f"digest(s) {verified!r}, and this record says its claim is about "
        f"{subject_artifact_digest!r}. A `subject-mismatch` resolution records "
        "which of two conflicting items is the one the claim is about, and that "
        "was settled against **one** checkpoint's `subject_artifact_digest` -- so "
        "citing it from a record about a different state of the artifact (or from "
        "one that names no state at all) would carry the verdict across without "
        "the digests ever being re-checked, which is the pass by assertion this "
        "record exists to forbid. Superseding the checkpoint the resolution was "
        "recorded against does not change that: a chain is one control point under "
        "correction, not a promise that every link claims about the same bytes. "
        "Record the correction with `--subject-artifact-digest "
        f"{verified[0]}`, or resolve the conflict again against a checkpoint "
        "that does say what this claim is about.",
        location="resolution_refs",
    )


def _governing_digest(
    verdict: admissibility.Precedence,
    items: Sequence[admissibility.EvidenceItem],
) -> Optional[str]:
    """The artifact digest the item that governs `verdict` binds, or `None` when it binds none (or
    when nothing governs).

    Read through `admissibility._artifact_digest`, the accessor `_governs` and `_conflicting_pairs`
    already make this comparison with, rather than re-spelled here: the question "which state of the
    artifact is this item about?" is answered in one place, and a second reader that stripped
    whitespace differently or reached through a different key would let the same two documents count
    as agreeing for one rule and disagreeing for another -- the two-spellings failure every rule in
    this module is arranged to prevent.
    """
    if verdict.governing is None:
        return None
    for item in items:
        if item.intake_id == verdict.governing:
            return admissibility._artifact_digest(item.intake)
    return None


def _unresolved_conflict_issue(
    *, status: str, claim_type: str, verdict: admissibility.Precedence
) -> Optional[Issue]:
    """Rule 1 of :func:`_status_support_issues`: a `Pass` over a pair that still stands."""
    if status != CHECKPOINT_PASS_STATUS or not verdict.unresolved:
        return None
    return assessment_session._issue(
        "checkpoint-conflict-unresolved",
        "the cited evidence carries "
        f"{len(verdict.unresolved)} unresolved conflict(s) for the claim {claim_type!r} -- "
        f"{[list(pair) for pair in verdict.unresolved]!r}. Each pair is two equally "
        "authoritative admissible items binding different artifact digests, which no rule "
        "in the roadmap picks between. Record the outcome as `Blocked`, resolve the "
        "conflict with `session evidence-resolve`, and re-record citing the resolution: an "
        "unresolved conflict is recorded explicitly and never passed by assertion.",
        location="status",
    )


def _unresolvable_resolution_issue(
    *, status: str, resolutions: Sequence[Mapping[str, Any]]
) -> Optional[Issue]:
    """Rule 2 of :func:`_status_support_issues`: any status but `Blocked` that cites an
    `unresolvable` resolution."""
    unresolvable = [
        document["resolution_id"]
        for document in resolutions
        if document.get("basis") == admissibility.RESOLUTION_BASIS_UNRESOLVABLE
    ]
    if not unresolvable or status == CHECKPOINT_BLOCKED_STATUS:
        return None
    return assessment_session._issue(
        "checkpoint-blocked-by-resolution",
        "this checkpoint cites the resolution(s) "
        f"{unresolvable!r}, whose basis is "
        f"{admissibility.RESOLUTION_BASIS_UNRESOLVABLE!r} -- an assessor's record that "
        "neither the rules nor the recorded facts settle the conflict. A checkpoint "
        f"resting on that may only be recorded {CHECKPOINT_BLOCKED_STATUS!r}, which is "
        'what "unresolved conflicts ... can leave the dependent checkpoint Blocked" means '
        "mechanically.",
        location="status",
    )


def _ungoverned_issue(
    *, status: str, claim_type: str, verdict: admissibility.Precedence
) -> Optional[Issue]:
    """Rule 3 of :func:`_status_support_issues`: a `Pass` with no governing item, unless rule 1
    reports the pair that withholds it."""
    if status != CHECKPOINT_PASS_STATUS or verdict.unresolved or verdict.governing is not None:
        return None
    return assessment_session._issue(
        "checkpoint-ungoverned",
        "none of the cited evidence governs a claim of "
        f"{claim_type!r}. `tools/assessment/admissibility.py`'s precedence rules name, per "
        "claim type, the shape of item that can carry it -- an independently checked "
        "artifact bound to a digest, an independently observed state, a "
        "completeness-qualified execution log -- and among what this checkpoint cites "
        "there is no admissible item of that shape. A pass no admissible evidence governs "
        "is a pass by assertion with extra steps; `Fail`, `Blocked` and `N/A` carry no "
        "such requirement.",
        location="evidence_refs",
    )


def _subject_mismatch_issue(
    *,
    status: str,
    verdict: admissibility.Precedence,
    items: Sequence[admissibility.EvidenceItem],
    subject_artifact_digest: Optional[str],
) -> Optional[Issue]:
    """Rule 4 of :func:`_status_support_issues`: a `Pass` whose governing item is about another
    state of the artifact than the record declares."""
    governing_digest = _governing_digest(verdict, items)
    if (
        status != CHECKPOINT_PASS_STATUS
        or subject_artifact_digest is None
        or governing_digest is None
        or governing_digest == subject_artifact_digest
    ):
        return None
    return assessment_session._issue(
        "checkpoint-subject-mismatch",
        f"the item that governs this claim ({verdict.governing!r}) is evidence about the "
        f"artifact digest {governing_digest!r}, and this record says its claim is about "
        f"{subject_artifact_digest!r}. `--subject-artifact-digest` names the state of the "
        "artifact the outcome is about, and an item bound to a different digest is a "
        "statement about different bytes: resting a pass on it would carry a check of one "
        "artifact onto a claim about another, with nothing in the session ever comparing "
        "the two -- the pass by assertion this record exists to forbid. Cite evidence "
        f"bound to {subject_artifact_digest!r}, or record the outcome with "
        f"`--subject-artifact-digest {governing_digest}` if that is the state that was "
        "actually checked.",
        location="subject_artifact_digest",
    )


def _status_support_issues(
    *,
    status: str,
    claim_type: str,
    verdict: admissibility.Precedence,
    items: Sequence[admissibility.EvidenceItem],
    resolutions: Sequence[Mapping[str, Any]],
    subject_artifact_digest: Optional[str],
) -> list[Issue]:
    """**Every** reason this status is not supportable over this evidence base, in rule order --
    empty when it is.

    **The one predicate that answers "is this recorded outcome still legitimate?"**, and the reason
    it is one function rather than a rule per call site. `record_checkpoint` refuses on it (through
    :func:`_status_refusal`, which takes the first reason because a refusal names one thing to fix);
    :func:`checkpoint_view_service._checkpoint_answers` re-applies it on every read over the
    evidence base **as it stands now**, and `session validate` and `session close` diagnose from
    what it reports. The pattern it ends is the one five review rounds each found a new instance of:
    the writer held a `Pass` to more than the readers did, so a later supported command could take
    away what the `Pass` rested on and no read path noticed. A rule stated in one place cannot be
    re-implemented in three.

    The rules, in the order the plan states them and with each saying a different true thing:

    1. `Pass` over a pair that still stands is `checkpoint-conflict-unresolved`, **naming the
       pairs**. The pairs come from `precedence_with_resolutions`, so a covering `subject-mismatch`
       resolution has already removed the ones it settles; what is left is what nothing settles.
    2. Any status but `Blocked` while an `unresolvable` resolution is cited is
       `checkpoint-blocked-by-resolution`. This one is about a **status**, not about a pair, which is
       why it is a separate rule and why it reaches `Fail` and `N/A`, where no conflict rule ever
       runs. It fires whatever the resolution's own claim type: an assessor who recorded that
       *nothing* settles a conflict has recorded exactly the thing the roadmap says leaves the
       dependent checkpoint `Blocked`, and reading past that on a claim-type technicality would be
       this instrument asserting a conflict away.
    3. `Pass` with no governing item is `checkpoint-ungoverned`. A pass no admissible cited evidence
       governs is a pass by assertion with extra steps. Not reported while rule 1 stands: precedence
       withholds `governing` **because** the top candidates disagree, so "nothing governs" there is
       the same fact rule 1 already reports and reports usefully, by naming the pairs. Nothing is
       lost -- both rules are `Pass`-only, so a `Pass` with a standing pair is always reported.
    4. `Pass` whose governing item is about **another state of the artifact** than the one this
       record declares is `checkpoint-subject-mismatch` (added 2026-09-05, review round 6). The
       fourth binding dimension was enforced for *resolutions* (`resolution-subject-mismatch`) and
       for nothing else: `_governs` accepts any non-empty `artifact_digest`, so independent evidence
       about digest B could carry a `Pass --subject-artifact-digest A` with `governing` set,
       `unresolved` empty and every read path clean. A single item cannot conflict with itself, so
       no pair rule could ever have caught it.

       The comparison is made for **every** claim type rather than for `artifact-correctness` alone:
       what it tests is not the claim's shape but whether the evidence the outcome rests on is about
       the bytes the record says it is about, and a `state` observation bound to a digest is as much
       a statement about that state as a validator report is. A governing item that binds **no**
       digest does not trip it, `_conflicting_pairs`' rule exactly: an absent digest is silence, not
       a third opinion, and the roadmap requires a bound digest only of the item that governs
       `artifact-correctness`.

       A record that declares **no** `subject_artifact_digest` does not trip it either, and that is
       deliberate rather than an omission: the field is optional, a record carrying none asserts
       nothing about which state its claim is about, and there is therefore nothing for the
       governing item to contradict -- the item's own digest is then the only subject either
       document names. Requiring the field of every `Pass` would be a new mandatory-field contract
       nothing in this milestone states; see the plan's "What the sixth review changed".

    A `Pass` that trips several is reported as several, because a *read* answers "what is wrong with
    this record" and the assessor fixing it needs all of them; the writer refuses with the first, and
    the order is what makes that the most useful one -- the pairs still standing tell an assessor
    what would have to change before anything else does.

    Pure, and every argument is derived rather than accepted: `verdict` is
    `admissibility.precedence_with_resolutions`' answer over `items`, and `resolutions` are the
    **bound** cited resolutions (:func:`_bound_resolutions`). Messages open at the fact rather than
    at "refusing", because the writer and the read paths preface them differently -- one is refusing
    a write and the other is diagnosing a record that already exists.
    """
    answers = (
        _unresolved_conflict_issue(status=status, claim_type=claim_type, verdict=verdict),
        _unresolvable_resolution_issue(status=status, resolutions=resolutions),
        _ungoverned_issue(status=status, claim_type=claim_type, verdict=verdict),
        _subject_mismatch_issue(
            status=status,
            verdict=verdict,
            items=items,
            subject_artifact_digest=subject_artifact_digest,
        ),
    )
    return [issue for issue in answers if issue is not None]


def _status_refusal(
    *,
    status: str,
    claim_type: str,
    verdict: admissibility.Precedence,
    items: Sequence[admissibility.EvidenceItem],
    resolutions: Sequence[Mapping[str, Any]],
    subject_artifact_digest: Optional[str],
) -> Optional[Issue]:
    """The one refusal this record's status is not entitled to, or `None`.

    The **writer's** view of :func:`_status_support_issues`: a refusal names one thing to fix, and
    the predicate's order is what makes it the most useful one -- a `Pass` citing an `unresolvable`
    resolution is told about the pairs still standing rather than about the resolution, because the
    pairs are what would have to change first.

    The preamble is added here rather than carried in the predicate, because the read paths preface
    the same fact differently: this one is refusing to write a record, and they are diagnosing one
    that already exists.
    """
    issues = _status_support_issues(
        status=status,
        claim_type=claim_type,
        verdict=verdict,
        items=items,
        resolutions=resolutions,
        subject_artifact_digest=subject_artifact_digest,
    )
    if not issues:
        return None
    first = issues[0]
    return assessment_session._issue(
        first.code,
        f"refusing to record {status!r}: {first.message}",
        location=first.location,
    )


#: How many findings a contradiction names before it only counts the rest. The export decides how
#: many there are, and :func:`checkpoint_view_service.get_checkpoint_view` lists every one.
_NAMED_FINDINGS = 5


def _passes_the_artifact(status: str, claim_type: str) -> bool:
    """Is this the one outcome a comparison can contradict: a `Pass` that the artifact is correct?"""
    return (
        status == CHECKPOINT_PASS_STATUS and claim_type == admissibility.CLAIM_ARTIFACT_CORRECTNESS
    )


def _comparison_contradiction(
    comparison: Mapping[str, Any],
    *,
    test_case: Mapping[str, Any],
    mapping: Mapping[str, Any],
) -> Optional[Issue]:
    """Why the artifact of a trial whose current comparison is `comparison` cannot be passed, or
    `None`.

    A machine-checkable finding is decided by the tool, so one that counts against the artifact for
    any criterion of the test case outranks whatever the checkpoint cites. A `blocked`
    `validation-not-clean` does not count: no validator ran.

    **A mapping that is incomplete contradicts too.** A finding nobody could read or attribute shows
    up in `issues` and in no selection, so its absence from the selection is not a clean export.
    """
    mapped = finding_mapping.map_result(comparison["result"], test_case=test_case, mapping=mapping)
    against = list(mapped.against_artifact)
    if not against and not mapped.issues:
        return None
    reasons = []
    if against:
        more = len(against) - _NAMED_FINDINGS
        reasons.append(
            f"it holds {len(against)} finding(s) against the artifact: {against[:_NAMED_FINDINGS]!r}"
            + (f" and {more} more" if more > 0 else "")
        )
    if mapped.issues:
        codes = sorted({issue.code for issue in mapped.issues})
        reasons.append(
            f"{len(mapped.issues)} thing(s) in it could not be read ({codes!r}), so it does not "
            "show a clean artifact"
        )
    return assessment_session._issue(
        "checkpoint-contradicts-comparison",
        f"the trial's current comparison {comparison['comparison_id']!r} does not support a "
        f"{CHECKPOINT_PASS_STATUS!r} for {admissibility.CLAIM_ARTIFACT_CORRECTNESS!r}: "
        + "; ".join(reasons)
        + ". What a deterministic tool decides is not overridden by a recorded outcome.",
        location="status",
    )


def _contradictions_after_record(
    layout: session_manifest.SessionLayout,
    records: Sequence[Mapping[str, Any]],
    *,
    current: Optional[Mapping[str, Mapping[str, Any]]],
) -> tuple[dict[str, Optional[list[Issue]]], list[Issue]]:
    """`{checkpoint_record_id: what contradicts it now}` for every record that passes an artifact,
    and the refusals that stopped an answer.

    `current` is each trial's current comparison, `None` when one could not be read. That leaves every
    answer `None`, *not derived*, as distinct from `[]`: which trial an unreadable comparison belongs
    to is written in the record nobody could read.
    """
    passes = [
        record
        for record in records
        if _passes_the_artifact(record["checkpoint"]["status"], record["claim_type"])
    ]
    answers: dict[str, Optional[list[Issue]]] = {
        record["checkpoint_record_id"]: None for record in passes
    }
    if not passes or current is None:
        return answers, []

    mapping = catalog_loader.load_finding_mapping() if current else {}
    failures: list[Issue] = []
    for record in passes:
        comparison = current.get(record["trial_ref"])
        contradiction = None
        if comparison is not None:
            try:
                test_case = trial_service._test_case_by_ref(
                    layout, record["checkpoint"]["test_case_ref"]
                )
            except WorkbenchError as exc:
                failures.append(exc.issue)
                continue
            contradiction = _comparison_contradiction(
                comparison, test_case=test_case, mapping=mapping
            )
        answers[record["checkpoint_record_id"]] = [] if contradiction is None else [contradiction]
    return answers, failures
