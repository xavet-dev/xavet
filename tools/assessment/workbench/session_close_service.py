"""The verb that ends an assessment session.

:func:`close_session` takes the lock, reads every record category once, refuses with the first of
the checks in `session_close_checks` that does not hold, and commits the status `closed`. A refusal
carries the summary that :func:`_close_summary` builds on the one `session open` shows.

It takes the session root, returns a :class:`~tools.assessment.workbench.errors.Result` and does not
raise. There is no verb that opens a closed session again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union, cast

from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_view_service,
    commit,
    evidence_service,
    lock,
    session_close_checks,
    session_comparisons,
    session_declarations,
    session_manifest,
    session_service,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError


def _close_summary(
    layout: Any,
    *,
    gate_envelope: Mapping[str, Any],
    declarations: Optional[dict],
    input_checkpoint: Optional[Mapping[str, Any]],
    trials: Sequence[Mapping[str, Any]],
    checkpoints: Sequence[Mapping[str, Any]],
) -> dict:
    """What an assessor needs to see beside a refusal to close, on top of the declaring phase's.

    :func:`session_service._pre_transition_summary` extended rather than replaced, so one refusal
    shape serves both terminal transitions and a reader does not have to learn a second one. Four of
    the extra keys are exactly the recording-phase facts checks 4-6 judge: which input checkpoint
    there is and what its status is, how many trials there are and which of them are still
    `in-progress`, and how many control-point outcomes have been recorded. The fifth,
    `gate_envelope`, is judged by no check (:func:`session_close_checks._gate_envelope`).

    A **pure projection** of documents its caller already read, unlike its base, and deliberately:
    `close_session` reads each category once, inside its lock, and a summary that re-read them would
    report a session two reads apart from the one it just judged.
    """
    summary = session_service._pre_transition_summary(layout, declarations)
    summary["input_checkpoint"] = (
        None
        if input_checkpoint is None
        else {
            "input_checkpoint_id": input_checkpoint["input_checkpoint_id"],
            "status": input_checkpoint["status"],
        }
    )
    summary["trial_count"] = len(trials)
    summary["trials_in_progress"] = session_close_checks._trials_in_progress(trials)
    summary["checkpoint_count"] = len(checkpoints)
    summary["gate_envelope"] = gate_envelope
    return summary


def _read_close_inputs(
    root: Path, layout: Any
) -> tuple[session_close_checks._CloseInputs, Optional[dict]]:
    """What the checks judge, each category read once, and beside it the declarations for
    :func:`_close_summary`: `None` when they could not be read.

    Not shared with `session_view_service.get_session_view`, which collects every unreadable
    checkpoint where this stops at the first.
    """
    # Read once, here. Each read holds its failure rather than raising it: a document that
    # cannot be read is the refusal of the check that judges it, not the summary's problem,
    # and the summary is built *for* the failure path.
    declared, undeclared = session_declarations._declarations_with_failures(layout)
    declarations: Optional[dict] = None if undeclared else declared
    input_checkpoint, inventory_failures = (
        checkpoint_records.current_input_checkpoint_with_failures(layout)
    )
    input_checkpoint_read_issues = [failure.issue for failure in inventory_failures]
    trials, trial_failures = trial_records.load_trials_with_failures(layout)
    try:
        checkpoints = checkpoint_records.load_checkpoints(layout)
        checkpoint_read_issues: list[Issue] = []
    except WorkbenchError as exc:
        checkpoints, checkpoint_read_issues = [], [exc.issue]
    # Check 7's input, read here with everything else and handed to `_close_checks` rather
    # than read inside it: a second reader would judge a session two reads apart from the
    # one this verb is about to close. The trials go in so the view collects none of its own
    # -- they are this read's, exactly as `validate_session` hands them over.
    checkpoint_view_result = checkpoint_view_service.get_checkpoint_view(
        root, trials=trials, layout=layout
    )
    _, comparisons, comparison_failures = session_comparisons._comparison_records_with_failures(
        layout
    )
    comparison_issues = [failure.issue for failure in comparison_failures]
    evidence, intake_failures = evidence_service.evidence_summaries(layout, trials=trials)
    evidence_issues = session_close_checks._evidence_base_issues(
        layout, evidence, [failure.issue for failure in intake_failures], declared
    )

    inputs = session_close_checks._CloseInputs(
        input_checkpoint=input_checkpoint,
        input_checkpoint_issues=input_checkpoint_read_issues,
        trials=trials,
        trial_issues=[failure.issue for failure in trial_failures],
        checkpoints=checkpoints,
        checkpoint_issues=checkpoint_read_issues,
        checkpoint_view=checkpoint_view_result.data,
        checkpoint_view_issues=checkpoint_view_result.issues,
        comparisons=comparisons,
        comparison_issues=comparison_issues,
        evidence_issues=evidence_issues,
        gate_envelope=session_close_checks._gate_envelope(layout),
    )
    return inputs, declarations


def _commit_close(
    root: Path, layout: Any, inputs: session_close_checks._CloseInputs, *, actor: str
) -> Result:
    """Commit the status `closed` with what the session holds, and report it as it is on disk."""
    result = commit.commit_workspace_change(
        root,
        layout=layout,
        operation_type=assessment_session.SESSION_CLOSED_OPERATION_TYPE,
        actor=actor,
        detail={
            # Check 4 refused a session without one.
            "input_checkpoint_id": cast(dict, inputs.input_checkpoint)["input_checkpoint_id"],
            "trial_count": len(inputs.trials),
            "checkpoint_count": len(inputs.checkpoints),
            "freeze_id": layout.plan_binding["freeze_id"],
        },
        updated_status=assessment_session.CLOSED_STATUS,
    )
    if not result.ok:
        return result

    # Re-read from disk rather than reporting the in-memory assumption that produced the
    # manifest -- `open_session`'s stated reason, kept.
    descriptor = session_manifest.session_descriptor(session_manifest._load_layout(root))

    return Result.success(
        {
            "session": descriptor,
            "closed": True,
            "idempotent": False,
        }
    )


def close_session(
    root: Union[str, Path],
    *,
    actor: str,
    confirmed: bool,
    accept_outstanding_gates: bool = False,
) -> Result:
    """Record that this session's assessment is complete, and make it terminal.

    The session's last transition, and the counterpart of :func:`session_service.open_session` at
    the other end of the recording phase. It is judged **against the bound plan**, never against a
    feeling: what has to be complete is the manifest-backed input checkpoint, the trials, and the
    control points of the test cases a trial was actually attempted for. Its checks run in this
    order, refusing and writing nothing on the first failure -- `open_session`'s ordering, for its
    reason:

    1. **`status == "closed"` first** -- idempotent success, `"idempotent": true`, no second commit
       and no second audit entry, so a script that closes twice does not fail. Ahead of the
       confirmation check as well: a session already closed has nothing left to confirm.
    2. `status != "open"` -> `session-not-open`. A `new` or `declaring` session has recorded nothing.
    3. the **plan binding verifies** -- checks 4 and 6 both read the bound bundle, and a session
       cannot be judged complete against a plan of record it cannot prove it is still bound to.
    4. an **input checkpoint exists and is `closed`** (`input-checkpoint-missing` /
       `input-checkpoint-in-progress`, named for the status it reports).
    5. **no trial is `in-progress`** (`trial-in-progress`, naming each -- the same spelling rule).
    6. **every control point of every attempt has a checkpoint record** (`checkpoint-missing`,
       naming each `(trial_id, test_case_ref, control_point_index)` -- a control-point outcome
       belongs to one trial, so a re-attempt owes its own records).
    7. **every current recorded outcome is still supportable by the evidence base**: none rests on
       evidence that has since come into conflict (`conflict-after-record`, naming the pairs and the
       correction that clears them -- added 2026-09-05, review round 5), and every recorded status
       still satisfies the four rules `record_checkpoint` wrote it under
       (`checkpoint-ungoverned`, `checkpoint-conflict-unresolved`,
       `checkpoint-blocked-by-resolution`, `checkpoint-subject-mismatch` -- added 2026-09-05, review
       round 6, through the one predicate that verb refuses on: a close that held a recorded `Pass`
       to less than the verb that wrote it is a pass by assertion reached one supported command at
       a time). Nor does the trial's current comparison contradict a `Pass` recorded before it
       (`checkpoint-contradicted`, M3C). And **no evidence is damaged or missing** unless a verified
       item supersedes it (:func:`session_close_checks._evidence_base_issues`, M3C), cited or not:
       the publication refuses over it, and no item can be superseded once the session is closed.
    8. the **commit precondition** -- `commit`'s own function, called rather than restated, so "is
       this session mid-recovery" has one spelling. Asked here only so the refusal arrives with the
       summary and ahead of the confirmation check.
    9. **every closed trial of a comparable test case has a comparison** (`comparison-missing`,
       naming each; M3C), and none rests on an intake that was superseded without it
       (`comparison-evidence-superseded`). Trials of any other test case owe none.
    10. **`--confirm` last**, so an assessor who confirmed an unclosable session is told what is
       actually wrong with it rather than that they forgot a flag.

    **Why check 7 refuses although the flag it reads does not invalidate anything.** *A conflict
    that arrives after the record was made flags it, never invalidates it* is the owner decision of
    2026-08-24 and is unchanged: the record stands, no bytes are edited, and `session validate`
    reports the flag as a diagnosis. What changes here is what a *close* may do about it, and the
    argument is `closed`'s own terminality: closing is the one act that takes the remedy away.
    `session validate` says the session has an open conflict, and the correction for it -- the three
    records `conflict-after-record`'s message spells out -- is only recordable while the session is
    open. A close that stepped over the diagnosis would produce the one deliverable this instrument
    must not produce: a `Pass` whose own evidence base is in dispute, flagged for M3C, and no longer
    correctable by anybody. The refusal is always escapable, which is what makes it a check rather
    than a trap: at worst the assessor records the conflict `unresolvable`, which pins the
    superseding record to `Blocked` and is an honest outcome rather than a blocked close.

    **An unanswered gate refuses only an unacknowledged close.** The summary and the
    `confirmation-required` message state the gate envelope and the gates still owed, because no gate
    can be recorded after the close. A `--confirm` given while gates are owed, or while the envelope
    cannot be derived, refuses with `gates-outstanding` unless `accept_outstanding_gates` is also
    given, so the warning is seen before the close and not discovered in the report.

    Every refusal carries the pre-transition summary in `data` (:func:`_close_summary`) and writes
    nothing. The three record categories are read **once**, before check 2, and every check and the
    summary share those documents: two readers over one session would report it two reads apart.
    The envelope is the exception: the report's own read, under the same lock, and no check's input.

    Checks 2-10 are judged by :func:`session_close_checks._close_checks`, the one producer `session
    show`'s close readiness reports over -- this verb refuses with the first entry that does not
    hold, and the report shows all of them, so "what is outstanding" and "what would this refuse
    with" cannot become two answers.

    `closed` is terminal. There is deliberately **no re-opening**: the remedy for a session closed in
    error is a new session against the same frozen plan, the same answer a mistakenly frozen
    workspace gets. Every recording verb refuses a closed session with `session-closed`; every read
    surface keeps working.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            # 1. Already closed. One that no operation closed is check 2's refusal.
            if (
                layout.status == assessment_session.CLOSED_STATUS
                and session_manifest._status_issue(layout) is None
            ):
                return Result.success(
                    {
                        "session": session_manifest.session_descriptor(layout),
                        "closed": True,
                        "idempotent": True,
                    }
                )

            inputs, declarations = _read_close_inputs(root, layout)
            summary = _close_summary(
                layout,
                gate_envelope=inputs.gate_envelope,
                declarations=declarations,
                input_checkpoint=inputs.input_checkpoint,
                trials=inputs.trials,
                checkpoints=inputs.checkpoints,
            )

            # Checks 2-10, judged by the one producer `session show`'s readiness report also uses,
            # in the order stated above. This verb refuses with the **first** entry that does not
            # hold -- the ordering is the tuple's, and the two can therefore not disagree about
            # what a session's outstanding work is.
            for entry in session_close_checks._close_checks(
                root,
                layout,
                inputs,
                confirmed=confirmed,
                accept_outstanding_gates=accept_outstanding_gates,
            ):
                if entry.holds is False:
                    return Result.failure(list(entry.issues), data=summary)

            return _commit_close(root, layout, inputs, actor=actor)
    except WorkbenchError as exc:
        return exc.as_result()
