"""What a session has judged, read back with every derived value computed on the read (M3A-2b).

:func:`get_checkpoint_view` shows the input checkpoint with its consequences, every recorded
control-point outcome with its conflict answer, the resolutions and the gate determinations, and the
comparisons beside them. It writes nothing, returns a
:class:`~tools.assessment.workbench.errors.Result` and does not raise.

**The read view derives all of it again.** It computes every derived value **on the read**, through
the same functions the writers use. Two answers per checkpoint, because there are two honest
questions: what the record was recorded on, and what it would be recorded on *now*. The difference
between them is the `conflict-after-record` flag: evidence keeps arriving, a later intake can put a
recorded evidence base into conflict, and *a conflict that arrives after the record was made flags
it, never invalidates it*. The record stands, the assessor may supersede it, and M3C sees the flag
rather than a silently rewritten past.

The services that record what is shown here are below this module, and the session's view, diagnosis
and close and the report are above it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import admissibility
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_rules,
    evidence_service,
    input_checkpoint_service,
    participant_register,
    session_comparisons,
    session_manifest,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, unique_issues

# --------------------------------------------------------------------------
# The read view: what this session has judged, with every derived value computed on the read
# --------------------------------------------------------------------------


def _superseding_checkpoints(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Optional[str]]:
    """`{checkpoint_record_id: the id of the record that supersedes it, or None}`.

    `evidence_service._superseding_map`'s counterpart for this record kind, and derived for its
    reason: supersession is a statement one record makes about *another*, so the superseded record
    cannot carry it -- it was written before the correction existed, and nothing rewrites a
    committed record. The **first** superseding record in tracked-object order wins when two name
    the same target, which is arbitrary but stable, so two reads of an unchanged session agree.
    """
    superseded: dict[str, Optional[str]] = {
        record["checkpoint_record_id"]: None for record in records
    }
    for record in records:
        target = record.get("supersedes")
        if target in superseded and superseded[target] is None:
            superseded[target] = record["checkpoint_record_id"]
    return superseded


def _trial_bound_intakes(
    intakes: Sequence[Mapping[str, Any]],
) -> dict[str, list[str]]:
    """`{trial_id: every intake now bound to it}`, in tracked-object order.

    What "the **current** trial-bound evidence" means when a recorded checkpoint's conflict answer
    is re-derived: evidence keeps arriving after a checkpoint is recorded, and an intake bound to
    the trial the checkpoint answers a control point of is evidence about the same attempt. Items
    bound to no trial *and to no checkpoint* are not gathered here -- a session-level item is not
    something that *arrived for* this control point, and a checkpoint that rests on one cites it.
    An item bound to a checkpoint is gathered by :func:`_checkpoint_bound_intakes` instead, which
    states why the two maps exist rather than one. An item bound to nothing that *supersedes* one
    already in the base is a third thing again, and :func:`_superseding_intakes` states why it is
    not an arrival at all.
    """
    bound: dict[str, list[str]] = {}
    for intake in intakes:
        ref = intake["binding"].get("trial_ref")
        if isinstance(ref, str):
            bound.setdefault(ref, []).append(intake["intake_id"])
    return bound


def _checkpoint_bound_intakes(
    intakes: Sequence[Mapping[str, Any]],
) -> dict[str, list[str]]:
    """`{checkpoint_record_id: every intake now bound to it}`, in tracked-object order.

    The other half of "the **current** evidence" (added 2026-09-05, review round 4). `evidence-add
    --checkpoint <chk>` exists for exactly one flow -- the re-record-after-resolution sequence, where
    the item that arrived is collected *about a recorded control-point outcome* -- and `--trial` is
    not required alongside it. An intake bound to a checkpoint and to no trial was therefore invisible
    to :func:`_trial_bound_intakes`, so a caller could record a `Pass` and then add conflicting
    evidence naming that very checkpoint without `session validate` or `session close` seeing it: the
    flag stayed empty over the one binding the flag's own remedy flow was built to record.

    Two maps rather than one keyed union, because the two questions are different: a trial-bound item
    is evidence about the same *attempt* and is matched against the record's `trial_ref`, while a
    checkpoint-bound item is evidence about the same *outcome* and is matched against the record's id
    together with its whole `supersedes` chain -- the same accepted set the fourth binding dimension
    uses, so a re-record still sees what was collected against the id it supersedes.
    """
    bound: dict[str, list[str]] = {}
    for intake in intakes:
        ref = intake["binding"].get("checkpoint_ref")
        if isinstance(ref, str):
            bound.setdefault(ref, []).append(intake["intake_id"])
    return bound


def _superseding_intakes(
    intakes: Sequence[Mapping[str, Any]],
) -> dict[str, list[str]]:
    """`{superseded intake id: the intakes that supersede it}`, in tracked-object order.

    The third and last thing "the **current** evidence base" has to be closed over (added
    2026-09-05, review round 7), and it is closed over a *relation* rather than over one more
    binding -- which is what ends the pattern rounds 4, 5 and 6 each repeated one binding at a
    time. :func:`_trial_bound_intakes` and :func:`_checkpoint_bound_intakes` both gather by a
    **binding**, and `evidence_service.add_evidence` requires neither: `_check_supersedes` asks
    only that this session tracks the id, and `evidence-add --supersedes <item>` with no `--trial`
    and no `--checkpoint` is a supported command. Such an item is in neither map, so the base never
    grew, `precedence` -- which reads supersession off the *siblings in its own item set* -- never
    saw the successor, and the superseded item went on governing a `Pass` with no read path
    noticing.

    Why it is not the arrivals question the plan already decided (2026-08-24: "current trial-bound
    evidence is the trial's intakes, not the session's"): that decision is about **arrivals** --
    whether a session-level item is evidence that arrived *for* this control point, and it is not.
    A superseding item is not an arrival. It is a statement *about an item the record already
    cites*, and the rule the writer applied when it accepted the record assumed that statement is
    visible. Widening the base by a successor of something already in it therefore adds no new
    evidence for the control point; it only lets the base see that evidence it already holds has
    been replaced.
    """
    bound: dict[str, list[str]] = {}
    for intake in intakes:
        target = intake.get("supersedes")
        if isinstance(target, str):
            bound.setdefault(target, []).append(intake["intake_id"])
    return bound


def _derived_precedence(
    layout: session_manifest.SessionLayout,
    record: Mapping[str, Any],
    *,
    register: Mapping[str, Any],
    trials: Sequence[Mapping[str, Any]],
    resolutions: Sequence[Mapping[str, Any]],
    evidence_refs: Sequence[str],
    checkpoint_refs: Sequence[str],
) -> tuple[list, admissibility.Precedence]:
    """One recorded checkpoint's conflict answer, over the item set it is handed -- **and the items
    it was derived over**.

    **The one resolution-aware spelling**, reached exactly as
    :func:`checkpoint_service.record_checkpoint` reaches it: the same
    :func:`checkpoint_rules._cited_items` (every item classified against **this record's** trial,
    through `evidence_service._derive_admissibility`, with this record's id and its whole
    `supersedes` chain as the checkpoint binding dimension) handed to the same
    `admissibility.precedence_with_resolutions`. That is what makes the view and the writer unable to
    disagree -- a second implementation that "subtracted covered pairs" would be one rule with two
    spellings, which is the failure the whole conflict rule exists to prevent.

    The **item set** is the only thing that varies: the cited evidence answers *what this record was
    recorded on*, and the cited evidence together with the trial's current intakes answers *what it
    would be recorded on now*.

    The items are returned beside the answer because
    :func:`checkpoint_rules._status_support_issues` needs both -- the verdict names the item that
    governs, and the item is where the artifact digest that item is about is read from. Handing back
    the set the derivation actually ran over is what keeps that lookup from being a second read of
    the same intakes, which could resolve differently.
    """
    items = checkpoint_rules._cited_items(
        layout,
        evidence_refs=evidence_refs,
        register=register,
        trials=trials,
        trial_ref=record["trial_ref"],
        checkpoint_refs=checkpoint_refs,
    )
    return items, admissibility.precedence_with_resolutions(
        claim_type=record["claim_type"], items=items, resolutions=resolutions
    )


def _unverifiable_arrival(
    layout: session_manifest.SessionLayout, item: admissibility.EvidenceItem
) -> WorkbenchError:
    """Why nothing is derived over an arrived item whose stored bytes are not what it recorded."""
    issue = evidence_service._stored_file_issue(
        layout, item.intake["object"], item.intake["reference"]["hash"]
    )
    if issue is not None:
        return WorkbenchError(issue)
    return WorkbenchError(
        code="evidence-invalid",
        message=(
            f"the stored bytes of the evidence intake {item.intake_id!r} are not the ones its record "
            "names, so what it says about the recorded outcomes cannot be told"
        ),
        location=f"objects.{assessment_session._evidence_object_name(item.intake_id)}",
    )


def _current_refs(
    record: Mapping[str, Any],
    cited: Sequence[str],
    *,
    checkpoint_refs: Sequence[str],
    trial_bound: Mapping[str, Sequence[str]],
    checkpoint_bound: Mapping[str, Sequence[str]],
    superseding: Mapping[str, Sequence[str]],
) -> tuple[str, ...]:
    """The evidence base `record` has **now**: the `cited` items, what arrived for its trial or for
    one of `checkpoint_refs` since, and every successor of one of those.

    Equal to `cited` when nothing was added to it.
    """
    arriving = list(trial_bound.get(record["trial_ref"], ()))
    for ref in checkpoint_refs:
        arriving.extend(checkpoint_bound.get(ref, ()))
    # Then closed over supersession, to a fixed point: every successor of an item already in the
    # base joins it, and so does the successor of *that* -- `evidence-add --supersedes` allows
    # chains, and a base that followed only the first link would answer differently depending on
    # how many times an item had been corrected. Appended after the arrivals and never inserted, so
    # the cited refs stay first and `precedence`'s "first of the equally authoritative candidates
    # in the caller's order" picks the same item it always did.
    closed = list(checkpoint_records._cited(list(cited) + arriving))
    seen = set(closed)
    position = 0
    while position < len(closed):
        for successor in superseding.get(closed[position], ()):
            if successor not in seen:
                seen.add(successor)
                closed.append(successor)
        position += 1
    return tuple(closed)


def _refuse_unverifiable_arrival(
    layout: session_manifest.SessionLayout,
    items: Sequence[admissibility.EvidenceItem],
    *,
    cited: Sequence[str],
) -> None:
    """Raise over the first of `items` that is not `cited`, whose stored bytes cannot be verified,
    and that no verified item replaces."""
    # Uncited only: a cited item that is demoted leaves the record less supported, and an
    # arrival that is demoted takes its conflict with it. One that a verified item has since
    # replaced has none to take.
    damaged = {
        item.intake_id: item
        for item in items
        if admissibility.REASON_INTEGRITY_UNVERIFIED in item.admissibility.reasons
    }
    replaced = evidence_service._replaced_intakes(
        [item.intake for item in items],
        verified={item.intake_id for item in items} - set(damaged),
    )
    for intake_id, item in damaged.items():
        if intake_id not in cited and intake_id not in replaced:
            raise _unverifiable_arrival(layout, item)


def _checkpoint_answers(
    layout: session_manifest.SessionLayout,
    record: Mapping[str, Any],
    *,
    register: Mapping[str, Any],
    trials: Sequence[Mapping[str, Any]],
    trial_bound: Mapping[str, Sequence[str]],
    checkpoint_bound: Mapping[str, Sequence[str]],
    superseding: Mapping[str, Sequence[str]],
) -> tuple[dict, dict, list, list]:
    """The two answers one recorded checkpoint gets on this read, the pairs that arrived after, and
    every reason its recorded status is no longer supportable.

    The first is over exactly the evidence the record cites -- the answer `record_checkpoint`
    derived, re-derived rather than read back, because nothing about a conflict is stored.

    The second is over that evidence **together with** every intake now bound to the record's trial,
    every intake now bound to this record or to a checkpoint it supersedes (added 2026-09-05, review
    round 4: `evidence-add --checkpoint` does not require `--trial`, so an item named at the very
    outcome under correction was the one arrival this flag could not see), and -- to a fixed point --
    every intake that **supersedes** something already in that base (added 2026-09-05, review round
    7: `evidence-add --supersedes` requires neither binding, so a replacement for the very item a
    `Pass` rested on was in neither map; :func:`_superseding_intakes` states why closing over the
    relation rather than over a fourth binding is what ends that sequence of holes),
    and the difference between them is the `conflict-after-record` flag (owner decision,
    2026-08-24): *a conflict that arrives after the record was made flags it, never invalidates it*.
    The record stands -- no auto-invalidation and no edited bytes, for the supersession reason every
    correction in this workbench follows -- and the assessor may supersede it; M3C sees the flag and
    must not roll a flagged checkpoint into a clean pass. A pair that was **already** standing when
    the record was made is not reported: it arrived with the record, the record already says so, and
    flagging it would point an assessor at a document that already tells them.

    The cited refs come first in the item set, so the arriving evidence cannot change which item
    governs by reordering the input -- `precedence` picks the first of the equally authoritative
    candidates in the caller's order.

    The fourth answer is :func:`checkpoint_rules._status_support_issues` re-asked over the
    **current** base (added 2026-09-05, review round 6): every reason the status this record carries
    is not supportable by the evidence as it stands now. Over the current base rather than over the
    cited one, because that is where a later supported command shows up -- an `evidence-add
    --checkpoint <chk> --supersedes <governing-item>` whose replacement governs nothing excludes the
    item the `Pass` rested on, and the cited-only derivation cannot see it (precedence reads
    supersession off the *siblings in its own item set*, and the superseding item is not cited).
    Before this, the read paths asked only whether `unresolved` was non-empty, so a `Pass` left with
    `governing = None` and no pair to flag validated and closed clean.

    **Raises over an arrived item whose stored bytes cannot be verified.** Such an item is
    inadmissible, so it conflicts with nothing, and damaging the file would clear the conflict it
    raised. Superseding it with an item that can be verified is the way out, as it is for every item
    this workbench corrects.
    """
    chain = checkpoint_records._supersedes_chain(layout, record.get("supersedes"))
    checkpoint_refs = (record["checkpoint_record_id"],) + chain
    # The same binding the writer refuses on, applied here as a filter so the view and the writer
    # stay in step -- see `checkpoint_rules._bound_resolutions`.
    resolutions = checkpoint_rules._bound_resolutions(
        layout,
        record["resolution_refs"],
        checkpoint_refs=checkpoint_refs,
        subject_artifact_digest=record.get("subject_artifact_digest"),
    )

    cited = checkpoint_records._cited(record["evidence_refs"])
    cited_items, recorded = _derived_precedence(
        layout,
        record,
        register=register,
        trials=trials,
        resolutions=resolutions,
        evidence_refs=cited,
        checkpoint_refs=checkpoint_refs,
    )

    current_refs = _current_refs(
        record,
        cited,
        checkpoint_refs=checkpoint_refs,
        trial_bound=trial_bound,
        checkpoint_bound=checkpoint_bound,
        superseding=superseding,
    )
    if current_refs == cited:
        # Provably the same answer over the same items in the same order, so deriving it a second
        # time would only be a chance for the two to differ.
        current_items, current = cited_items, recorded
    else:
        current_items, current = _derived_precedence(
            layout,
            record,
            register=register,
            trials=trials,
            resolutions=resolutions,
            evidence_refs=current_refs,
            checkpoint_refs=checkpoint_refs,
        )
        _refuse_unverifiable_arrival(layout, current_items, cited=cited)

    stood = {frozenset(pair) for pair in recorded.unresolved}
    arrived = [list(pair) for pair in current.unresolved if frozenset(pair) not in stood]
    unsupported = [
        issue.to_json()
        for issue in checkpoint_rules._status_support_issues(
            status=record["checkpoint"]["status"],
            claim_type=record["claim_type"],
            verdict=current,
            items=current_items,
            resolutions=resolutions,
            subject_artifact_digest=record.get("subject_artifact_digest"),
        )
    ]
    return (
        checkpoint_rules._precedence_data(recorded),
        checkpoint_rules._precedence_data(current),
        arrived,
        unsupported,
    )


def _checkpoint_summary(
    record: Mapping[str, Any],
    *,
    superseded_by: Optional[str],
    recorded: Optional[dict],
    current: Optional[dict],
    conflict_after_record: Sequence[Any],
    status_unsupported: Sequence[Mapping[str, str]],
    contradicted_after_record: Optional[Sequence[Issue]],
) -> dict:
    """One recorded checkpoint as the read view reports it: the record, flattened, plus what was
    derived for it on this read.

    Flattened for `evidence_service._intake_summary`'s reason -- the embedded M1
    `operator-checkpoint`'s `status`, `performed_by` and `review` are facts about this record, and a
    reader having to reach through a wrapper to find the outcome would be two shapes for one record.

    `precedence` and `current_precedence` are `None`, and `conflict_after_record` and
    `status_unsupported` empty, when the derivation could not be made: the refusal that stopped it
    is reported as an issue **beside** the record, never instead of it, so a session with one
    damaged intake still shows the outcomes it recorded. An empty `status_unsupported` on a summary
    whose `precedence` is `None` therefore means *not derived*, not *supported* -- which is why
    `session close`'s check reports an underivable answer as a failure of its own rather than
    reading the empty list as a clean bill. `contradicted_after_record` says the same of itself: it
    is `None` when the comparisons could not be read.
    """
    checkpoint = record["checkpoint"]
    return {
        "checkpoint_record_id": record["checkpoint_record_id"],
        "trial_ref": record["trial_ref"],
        "control_point_index": record["control_point_index"],
        "control_point": record["control_point"],
        "claim_type": record["claim_type"],
        "status": checkpoint["status"],
        "performed_by": checkpoint["performed_by"],
        # Present and `None` on a record that carries none, so the key that says who reviewed the
        # execution is the same key on every record rather than one that appears only on some.
        "review": None if checkpoint.get("review") is None else dict(checkpoint["review"]),
        "note": checkpoint.get("notes"),
        "recorded_by": record["recorded_by"],
        "recorded_at": record["recorded_at"],
        "evidence_refs": list(record["evidence_refs"]),
        "resolution_refs": list(record["resolution_refs"]),
        "subject_artifact_digest": record.get("subject_artifact_digest"),
        "supersedes": record.get("supersedes"),
        # Derived here and stored nowhere, exactly as an intake's `superseded_by` is.
        "superseded_by": superseded_by,
        "precedence": recorded,
        "current_precedence": current,
        # The `conflict-after-record` flag, carried as the **pairs** rather than as a boolean: which
        # two items now disagree is what an assessor would act on, and `[]` is the flag not raised.
        "conflict_after_record": [list(pair) for pair in conflict_after_record],
        # Every reason `status` is not supportable over the evidence base as it stands now, as
        # `Issue` JSON -- the one predicate `record_checkpoint` refuses on, re-asked on this read.
        # Carried as the issues rather than as a boolean for the same reason the pairs are: what an
        # assessor acts on is *which* rule the record no longer satisfies, and `session validate`
        # and `session close` report these rather than re-deriving them, so the writer and the two
        # read surfaces cannot hold one record to three different standards.
        "status_unsupported": [dict(entry) for entry in status_unsupported],
        # Why the trial's current comparison contradicts this `Pass`, as `Issue` JSON under the code
        # the recording verb refuses with; `[]` on every outcome a comparison says nothing about.
        "contradicted_after_record": (
            None
            if contradicted_after_record is None
            else [issue.to_json() for issue in contradicted_after_record]
        ),
    }


@dataclass(frozen=True)
class _ViewRecords:
    """Every record this view shows or derives over, the trials apart, and the `issues` of reading
    them, in the order they were read.

    `intakes_readable` is false when an intake could not be read. `register` is empty when there is
    no checkpoint to derive an answer for, or when it could not be read. `comparisons` holds the
    summaries, and `current_comparisons` the current record of each trial, or `None` when a
    comparison could not be read.
    """

    inventory: Optional[dict]
    checkpoints: Sequence[dict]
    resolutions: Sequence[dict]
    gate_records: Sequence[dict]
    intakes: Sequence[dict]
    intakes_readable: bool
    register: Mapping[str, Any]
    comparisons: Sequence[dict]
    current_comparisons: Optional[Mapping[str, dict]]
    issues: Sequence[Issue]


def _read_view_records(layout: session_manifest.SessionLayout) -> _ViewRecords:
    """Read each kind of :class:`_ViewRecords` once."""
    issues: list[Issue] = []

    # `inventory`, not `input_checkpoint`: the latter is the name of the pure module that
    # `input_checkpoint_service` derives the consequences with (`input_checkpoint.consequences`).
    # That service calls the value `checkpoint`; `inventory` is what the record *is* and keeps the
    # two apart at a glance.
    inventory, inventory_issues = checkpoint_records.current_input_checkpoint_with_failures(layout)
    issues.extend(failure.issue for failure in inventory_issues)

    checkpoints, checkpoint_failures = checkpoint_records.load_checkpoints_with_failures(layout)
    issues.extend(failure.issue for failure in checkpoint_failures)
    resolutions, resolution_failures = checkpoint_records.load_resolutions_with_failures(layout)
    issues.extend(failure.issue for failure in resolution_failures)
    gate_records, gate_failures = checkpoint_records.load_gate_records_with_failures(layout)
    issues.extend(failure.issue for failure in gate_failures)

    intakes, intake_failures = evidence_service._intakes_with_failures(layout)
    issues.extend(failure.issue for failure in intake_failures)

    register: Mapping[str, Any] = {}
    if checkpoints:
        # Read only when there is a derivation to make, and reported rather than raised over:
        # `evidence_service._classified_intakes` states both rules. Without it every collector is
        # `collector-unregistered`, which is a fact about the session and not about each collector.
        try:
            register = participant_register.load_participant_register(layout)
        except WorkbenchError as exc:
            issues.append(exc.issue)

    comparisons, current_comparisons, comparison_issues = session_comparisons._comparison_view(
        layout
    )
    issues.extend(comparison_issues)

    return _ViewRecords(
        inventory=inventory,
        checkpoints=checkpoints,
        resolutions=resolutions,
        gate_records=gate_records,
        intakes=intakes,
        intakes_readable=not intake_failures,
        register=register,
        comparisons=comparisons,
        current_comparisons=current_comparisons,
        issues=issues,
    )


def _summaries(
    layout: session_manifest.SessionLayout,
    records: _ViewRecords,
    shown: Sequence[Mapping[str, Any]],
    *,
    trials: Sequence[Mapping[str, Any]],
) -> tuple[list[dict], list[Issue]]:
    """One summary for each of the `shown` checkpoints, and why any answer could not be derived."""
    superseded = _superseding_checkpoints(records.checkpoints)
    trial_bound = _trial_bound_intakes(records.intakes)
    checkpoint_bound = _checkpoint_bound_intakes(records.intakes)
    superseding = _superseding_intakes(records.intakes)
    issues: list[Issue] = []

    contradicted, contradiction_failures = checkpoint_rules._contradictions_after_record(
        layout, shown, current=records.current_comparisons
    )
    issues.extend(contradiction_failures)

    summaries: list[dict] = []
    for record in shown:
        arrived: list
        unsupported: list
        recorded, current, arrived, unsupported = None, None, [], []
        # Underived over any unreadable intake, whose refusal is among `records.issues` already.
        if records.intakes_readable:
            try:
                recorded, current, arrived, unsupported = _checkpoint_answers(
                    layout,
                    record,
                    register=records.register,
                    trials=trials,
                    trial_bound=trial_bound,
                    checkpoint_bound=checkpoint_bound,
                    superseding=superseding,
                )
            except WorkbenchError as exc:
                issues.append(exc.issue)
        summaries.append(
            _checkpoint_summary(
                record,
                superseded_by=superseded[record["checkpoint_record_id"]],
                recorded=recorded,
                current=current,
                conflict_after_record=arrived,
                status_unsupported=unsupported,
                contradicted_after_record=contradicted.get(record["checkpoint_record_id"], []),
            )
        )

    return summaries, issues


def _unknown_trial_issue(trial_ref: str) -> Issue:
    """The refusal of a filter that names no trial of this session."""
    return assessment_session._issue(
        "trial-unknown",
        f"this session tracks no trial with the id {trial_ref!r}, so there is no trial to "
        "show the checkpoints of. A trial is recorded by `session trial-start`, which mints "
        "the id every later verb and filter names it by",
        location="trial_id",
    )


def get_checkpoint_view(
    root: Union[str, Path],
    *,
    trial_ref: Optional[str] = None,
    trials: Optional[Sequence[Mapping[str, Any]]] = None,
    layout: Optional[session_manifest.SessionLayout] = None,
) -> Result:
    """What this session has judged: the input checkpoint, the control-point outcomes, the recorded
    resolutions, the gate determinations and the comparisons, each with what the rules say about it
    **now**.

    **A pure read.** Takes no lock and writes nothing -- not even the transient lock file -- exactly
    as `evidence_service.get_evidence_view` and `session_view_service.get_session_view` do, and for
    their reason: a view that mutated what it inspected could not be run against a session an
    operation is holding, and would be the one tool an assessor could not reach for when something
    is wrong.

    `data` is `{session, input_checkpoint, checkpoints, resolutions, gate_records, comparisons}`:

    * `input_checkpoint` is this session's current inventory (the one `icp-` record no other
      supersedes) under `record`, with `consequences` beside it -- `input_checkpoint.consequences`
      projected through the one helper `input-checkpoint-close` reports it with, **derived on this
      read and stored nowhere**, because a stored consequence is a second source of truth a later
      rule change silently contradicts.
    * `checkpoints` carries one summary per recorded control-point outcome, each with the conflict
      answer derived over exactly the evidence it cites (`precedence`), the same answer derived over
      the evidence bound to its trial **now** (`current_precedence`), the pairs that arrived
      after the record was made (`conflict_after_record`), and every reason the recorded status is
      not supportable over that current base (`status_unsupported` -- `record_checkpoint`'s own four
      rules, re-asked here through the one predicate it refuses on). All of them go through the one
      resolution-aware spelling the recording verb uses, so the view and `record_checkpoint` cannot
      disagree about what stands. `contradicted_after_record` is the fifth rule re-asked the same
      way, over the comparison that is current for the record's trial now.
    * `resolutions` and `gate_records` are the committed documents, reported whole. Neither carries
      a derived fact, so a projection would be a second shape to keep in agreement with the record.
    * `comparisons` carries one summary per comparison, superseded ones included
      (`session_comparisons._comparison_view`): each names its trial, and its `mapped` holds every
      finding with the criteria it bears on, the `unattributed` ones, and the mapper's `issues`,
      which when not empty mean that the mapping is incomplete.

    `trial_ref` narrows the comparisons and the checkpoints to one trial's, and with the latter the
    resolutions that cite those checkpoints -- a resolution is about one checkpoint's conflict and
    follows it. The input checkpoint and the gate determinations do not narrow: the
    first is about the manifest and the second is session-level, so filtering either by a trial would hide a record rather than focus
    it. An id this session tracks no trial for is `trial-unknown` rather than an empty view, for
    `get_evidence_view`'s reason: an assessor who mistyped an id and was shown nothing would read it
    as "this trial has no checkpoints".

    A record that cannot be read is reported as an issue **beside** the ones that could, per
    document rather than per set -- `trial_records.load_trials_with_failures`' treatment, applied to
    each of the five kinds -- and so is a conflict answer that cannot be derived, which leaves that
    one summary's derived keys `None` and every other summary intact. An **evidence intake** that
    cannot be read leaves every summary's `precedence` and `current_precedence` `None`: which trial it
    is bound to, and which item it supersedes, are written in the record nobody could read, and
    without it a conflicting or superseding item would simply be gone. The refusal of an unreadable
    comparison is reported whatever `trial_ref` is, for the same reason.

    `trials` hands in documents the caller has **already** read, exactly as
    `trial_records.trial_summaries` and `evidence_service.evidence_summaries` take theirs, and for
    their stated reason: `session_view_service.validate_session` reads every trial once and reports
    what the four record kinds here say about them (M3A-2b, Task 18), and a second read would report
    a session two reads apart -- and one damaged trial as two issues. The failures then belong to
    the caller's own read and none are collected here. `layout` hands in the manifest they were read
    from, so that a caller's answer is about one state and the audit log behind it is read once.
    """
    root = Path(root)

    if layout is None:
        missing = session_manifest._missing_session_issue(root)
        if missing is not None:
            return Result.failure(missing)

        try:
            layout = session_manifest._load_layout(root)
        except WorkbenchError as exc:
            return exc.as_result()

    if trial_ref is not None and not session_manifest._tracks_trial(layout, trial_ref):
        return Result.failure(_unknown_trial_issue(trial_ref))

    issues: list[Issue] = []

    if trials is None:
        try:
            trials, trial_failures = trial_records.load_trials_with_failures(layout)
        except WorkbenchError as exc:  # pragma: no cover - the reader collects per document
            # The guard every view in this package keeps, worded in `get_evidence_view`: the reader
            # collects per document and cannot currently propagate, but this module's contract is
            # that every public function returns a `Result` and does not raise.
            trials, trial_failures = [], [exc]
        issues.extend(failure.issue for failure in trial_failures)
    else:
        # Handed in by a caller that has already read them; the failures are that read's and none
        # are collected here. `trial_summaries` and `evidence_summaries` take their documents the
        # same way and for the same reason -- see this function's docstring.
        trials = list(trials)

    records = _read_view_records(layout)
    issues.extend(records.issues)

    shown = [
        record
        for record in records.checkpoints
        if trial_ref is None or record["trial_ref"] == trial_ref
    ]
    summaries, summary_issues = _summaries(layout, records, shown, trials=trials)
    issues.extend(summary_issues)

    shown_ids = {record["checkpoint_record_id"] for record in shown}
    return Result(
        data={
            "session": session_manifest.session_descriptor(layout),
            "input_checkpoint": (
                None
                if records.inventory is None
                else {
                    "record": records.inventory,
                    "consequences": input_checkpoint_service._consequences_data(records.inventory),
                }
            ),
            "checkpoints": summaries,
            "resolutions": [
                resolution
                for resolution in records.resolutions
                if trial_ref is None or resolution["checkpoint_ref"] in shown_ids
            ],
            "gate_records": list(records.gate_records),
            "comparisons": [
                comparison
                for comparison in records.comparisons
                if trial_ref is None or comparison["trial_ref"] == trial_ref
            ],
        },
        issues=tuple(unique_issues(issues)),
    )
