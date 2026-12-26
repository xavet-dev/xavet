"""What a session needs before it can be closed.

:data:`CLOSE_CHECKS` names the ten checks in their order, and :func:`_close_checks` judges all of
them. Two callers ask: `session_close_service` refuses with the first check that does not hold, and
`session_view_service` reports all ten as the readiness of `session show`
(:func:`_close_readiness`). One producer for both is why the view cannot promise a close that is
then refused.

:func:`_gate_envelope` is no check. It says what the close makes final about the gates.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from tools.assessment import verdicts
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_view_service,
    commit,
    report_assembly,
    session_comparisons,
    session_diagnostics,
    session_manifest,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError, unique_issues


def _gate_envelope(layout: Any) -> dict:
    """What the gates force as the records stand, and what is still owed of them, for a close that
    permits it: no gate can be recorded afterwards, so what is outstanding stays in the report.

    The report's own derivation, over its own read. `value` is `None`, with the refusal as `issue`,
    when it cannot be read; that holds up neither the view nor the close.
    """
    try:
        bundle = report_assembly.assemble_bundle(layout)
    except WorkbenchError as exc:
        return {"value": None, "outstanding": [], "issue": exc.issue.to_json()}
    envelope = verdicts.derive(bundle.rules).envelope
    return {
        "value": envelope.value,
        "outstanding": [
            {"code": reason.code, "ref": reason.ref}
            for reason in envelope.reasons
            if reason.code
            in (verdicts.REASON_GATE_UNRECORDED, verdicts.REASON_GATE_SCOPE_UNCOVERED)
        ],
        "issue": None,
    }


def _gate_envelope_warning(envelope: Mapping[str, Any]) -> str:
    """:func:`_gate_envelope` as the sentence a confirmation is asked beside."""
    if envelope["value"] is None:
        issue = envelope["issue"]
        return f"The gate envelope could not be derived ({issue['code']}: {issue['message']})."
    stated = f"The gate envelope is {envelope['value']!r}"
    if not envelope["outstanding"]:
        return f"{stated}."
    owed = "; ".join(f"{entry['code']} ({entry['ref']})" for entry in envelope["outstanding"])
    return f"{stated}, and these gates can be recorded only before the close: {owed}."


def _trials_in_progress(trials: Sequence[Mapping[str, Any]]) -> list[str]:
    """Every trial this session has not closed, by id.

    One spelling, because two callers ask it: the pre-transition summary reports it and check 5 of
    the close refuses on it, and a summary that counted "still open" differently from the check
    that refuses would show an assessor a session it does not have.
    """
    return [
        trial["trial_id"]
        for trial in trials
        if trial.get("status") == assessment_session.TRIAL_IN_PROGRESS_STATUS
    ]


def _unrecorded_control_points(
    layout: Any,
    *,
    trials: Sequence[Mapping[str, Any]],
    checkpoints: Sequence[Mapping[str, Any]],
) -> tuple[list[list], list[Issue]]:
    """Every `(trial_id, test_case_ref, control_point_index)` an **attempt** leaves unanswered.

    "Attempted" means a trial exists for it. A session need not attempt every test case in the bound
    plan, and the plan does not decide how much of itself an operator got through; what it *does*
    decide is how many control points an attempted case has, and that number is read from the plan
    of record rather than from the operator -- which is the whole reason a session binds by content
    hash.

    **Owed per trial, not per test case** (review round 4). One control-point outcome is identified
    by `(trial_ref, control_point_index)` everywhere else in this repository -- it is what
    `checkpoint_rules._correction_issue` holds to one current record, what `--supersedes` may
    cross (`checkpoint-invalid` otherwise), and what the record shape itself is: one record per
    control point of one test case of **one trial**. Two trials naming the same `test_case_ref` are
    a normal state (`trial_service.start_trial` refuses nothing of the sort -- a re-attempt after a
    fix is the ordinary case), and they are two attempts with two outcomes, not one. Keyed on the
    test case instead, this check would count an earlier attempt's records as answering a later
    attempt that recorded **nothing at all**, and report a session complete while a whole attempt
    has no control-point outcome.

    A control point is answered by a checkpoint record **no other record supersedes**, because a
    correction takes effect by supersession here rather than by editing bytes an audit entry already
    hashed: the superseded record is history, and history is not an answer.

    The bound plan is read **defensively**, the `bound_test_cases` treatment: a test case a trial
    names that the plan no longer carries, or one whose `control_points` cannot be made out, comes
    back as an issue naming it rather than as a raise -- the bundle lives in a root this session
    never writes, and an exception escaping here would reach the CLI as exit 3 for a published
    bundle somebody edited. Both lists come back, so a session broken in one test case still reports
    the unanswered control points of the others. It is read **once per test case** however many
    trials name it, so one unresolvable case is one issue rather than one per attempt.

    Entries are returned as three-element lists, not tuples: they cross into `Result.data`, which is
    JSON-serializable by construction. The trial comes first because it is what the operator types
    (`session checkpoint --trial <id> --control-point <index>`), and the test-case ref travels with
    it because that is what a reader of the plan of record recognises.
    """
    # Asked of the module that derives it for the read view, as `evidence_service._superseding_map`
    # is asked for the intakes: "which records does another supersede" is one derivation, and a
    # second spelling here would be one rule in two places over the same documents.
    superseding = checkpoint_view_service._superseding_checkpoints(checkpoints)
    answered = {
        (record["trial_ref"], record["control_point_index"])
        for record in checkpoints
        if superseding[record["checkpoint_record_id"]] is None
    }

    unrecorded: list[list] = []
    issues: list[Issue] = []
    points_by_case: dict[str, Optional[int]] = {}
    for trial in trials:
        ref = trial["test_case_ref"]
        if ref not in points_by_case:
            try:
                test_case = trial_service._test_case_by_ref(layout, ref)
                points_by_case[ref] = len(bound_plan.bound_control_points(test_case))
            except WorkbenchError as exc:
                points_by_case[ref] = None
                issues.append(exc.issue)
        count = points_by_case[ref]
        if count is None:
            continue
        trial_id = trial["trial_id"]
        unrecorded.extend(
            [trial_id, ref, index] for index in range(count) if (trial_id, index) not in answered
        )
    return unrecorded, issues


def _uncompared_trials(
    layout: Any,
    *,
    trials: Sequence[Mapping[str, Any]],
    comparisons: Mapping[str, Mapping[str, Any]],
) -> tuple[list[list], list[Issue]]:
    """Every `[trial_id, test_case_ref]` whose export the oracle could check and did not.

    Owed per trial, as :func:`_unrecorded_control_points` owes outcomes and for its reason: a
    re-attempt exported another document. Only a **closed** trial owes one; check 5 refuses an open
    one. Which test cases are comparable is the rule `session compare` itself refuses on, so this
    never asks for a comparison that verb would not make. The plan is read once per test case.
    """
    uncompared: list[list] = []
    issues: list[Issue] = []
    owed_by_case: dict[str, bool] = {}
    for trial in trials:
        ref = trial["test_case_ref"]
        if trial["status"] != assessment_session.TRIAL_CLOSED_STATUS:
            continue
        if ref not in owed_by_case:
            try:
                test_case = trial_service._test_case_by_ref(layout, ref)
                owed_by_case[ref] = session_comparisons._comparison_refusal(test_case) is None
            except WorkbenchError as exc:
                owed_by_case[ref] = False
                issues.append(exc.issue)
        if owed_by_case[ref] and trial["trial_id"] not in comparisons:
            uncompared.append([trial["trial_id"], ref])
    return uncompared, issues


#: The ten checks :func:`session_close_service.close_session` runs, in the order it runs them --
#: index + 1 is the check number every docstring names it by; the CLI reference (section 6.8) lists
#: them by name, in this order. Each name says what must **hold**, not what refuses: `session-open`
#: is the condition, `session-not-open` is the issue code it fails with. Public because two callers
#: report over it -- the close itself and `session show`'s readiness -- and one listing is what
#: keeps them from drifting into two. Everything that derives a check number from it reads its
#: length; nothing restates the count.
#:
#: Check 7 was added 2026-09-05 (review round 5) and is check 7 rather than one
#: appended at the end, because `confirmed` is last by contract and the commit precondition is a
#: question about the *store* rather than about the assessment. See
#: :func:`session_close_service.close_session` for why a `conflict-after-record` flag refuses a
#: close although it does not invalidate the record it flags. It was named `conflicts-resolved`
#: until review round 6 widened it from "no pair stands" to the whole question a close has to ask
#: about a recorded outcome -- *is it still supportable?* -- of which a standing pair is one of four
#: reasons it might not be.
#:
#: M3C inserted check 9 on the same rule, ahead of `confirmed`.
CLOSE_CHECKS = (
    "already-closed",
    "session-open",
    "plan-binding-verified",
    "input-checkpoint-closed",
    "trials-closed",
    "control-points-recorded",
    "outcomes-supportable",
    "commit-precondition-met",
    "comparisons-recorded",
    "confirmed",
)


#: What a *read* passes for `confirmed`: nobody is attempting a close, so check 10 is not judged. A
#: sentinel rather than `None`, because `None` is a perfectly ordinary thing for a caller of
#: `close_session` to pass and it means **not confirmed** there -- only a literal `True` confirms,
#: which is M2Da's rule for every confirmation flag and one this must not quietly relax.
_UNATTEMPTED = object()


@dataclass(frozen=True)
class _CloseCheck:
    """One of :data:`CLOSE_CHECKS`, judged against a session.

    `holds` is `True` when the check does not refuse a close right now, `False` when it does -- and
    then `issues` is exactly what :func:`session_close_service.close_session` refuses with -- and
    `None` when this read did not judge it: the confirmation flag is the caller's and not the
    session's, and every check after the first is left unjudged on an already-closed session,
    because that is precisely what `close_session` does with them.
    """

    check: int
    name: str
    holds: Optional[bool]
    issues: tuple[Issue, ...]


def _close_check_data(entry: _CloseCheck) -> dict:
    """One check as a plain JSON object -- `Result.data` is JSON by construction."""
    return {
        "check": entry.check,
        "name": entry.name,
        "holds": entry.holds,
        "issues": [issue.to_json() for issue in entry.issues],
    }


@dataclass(frozen=True)
class _CloseInputs:
    """What :func:`_close_checks` judges: the records of one read of the session.

    Each category comes with the refusals its reader met. `checkpoint_view` is the data of
    `checkpoint_view_service.get_checkpoint_view`, or `None` when it has none, `comparisons` holds
    the current comparison of each trial, and `evidence_issues` is :func:`_evidence_base_issues`'
    answer. `gate_envelope` is :func:`_gate_envelope`'s; of the checks, only the confirmation looks
    at it.
    """

    input_checkpoint: Optional[Mapping[str, Any]]
    input_checkpoint_issues: Sequence[Issue]
    trials: Sequence[Mapping[str, Any]]
    trial_issues: Sequence[Issue]
    checkpoints: Sequence[Mapping[str, Any]]
    checkpoint_issues: Sequence[Issue]
    checkpoint_view: Optional[Mapping[str, Any]]
    checkpoint_view_issues: Sequence[Issue]
    comparisons: Mapping[str, Mapping[str, Any]]
    comparison_issues: Sequence[Issue]
    evidence_issues: Sequence[Issue]
    gate_envelope: Mapping[str, Any]


def _check_session_open(layout: Any, status: Optional[Issue]) -> list[Issue]:
    """Check 2: the session was open, by its operations as well as by its manifest.

    `status` is :func:`session_manifest._status_issue`'s answer for `layout`.
    """
    not_open = status or session_manifest._session_not_open_issue(layout, "closing the session")
    return [] if not_open is None else [not_open]


def _check_plan_binding(layout: Any) -> list[Issue]:
    """Check 3: one issue for each bound artifact that does not verify."""
    # The plan binding -- checks 4 and 6 both read the bundle behind it.
    try:
        verdict = bound_plan.verify_plan_binding(layout)
    except WorkbenchError as exc:  # pragma: no cover - verify_plan_binding collects its own
        return [exc.issue]
    return bound_plan._unverified_issues(verdict)


def _check_input_checkpoint(inputs: _CloseInputs) -> list[Issue]:
    """Check 4: the input checkpoint could be read, exists and is closed."""
    input_checkpoint = inputs.input_checkpoint
    if inputs.input_checkpoint_issues:
        return list(inputs.input_checkpoint_issues)
    if input_checkpoint is None:
        return [
            assessment_session._issue(
                "input-checkpoint-missing",
                "this session has no input checkpoint, so it cannot be closed: a session records "
                "whether the reference facts its trials assumed ever reached the SUT, and an "
                "assessment that never asked has not answered it. Run `xavet session "
                "input-checkpoint-start`.",
                location="input_checkpoint",
            )
        ]
    if input_checkpoint["status"] != assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS:
        return [
            assessment_session._issue(
                "input-checkpoint-in-progress",
                "this session's input checkpoint "
                f"({input_checkpoint['input_checkpoint_id']}) is still in-progress, so the session "
                "cannot be closed: the inventory is complete only when every fact the bound "
                "reference_input_manifest selects has been answered. Run `xavet session "
                "input-checkpoint-close`.",
                location="input_checkpoint",
            )
        ]
    return []


def _check_trials(inputs: _CloseInputs) -> list[Issue]:
    """Check 5: every trial could be read and none is in progress."""
    in_progress = _trials_in_progress(inputs.trials)
    if inputs.trial_issues:
        return list(inputs.trial_issues)
    if in_progress:
        return [
            assessment_session._issue(
                "trial-in-progress",
                f"these trials are still in-progress: {in_progress}. A session cannot be closed "
                "while an attempt is still open -- what the operator observed at the end of it is "
                "recorded by `xavet session trial-close --confirm`, and a trial that went nowhere "
                "is closed with its deviations rather than left.",
                location="trials",
            )
        ]
    return []


def _check_control_points(layout: Any, inputs: _CloseInputs) -> list[Issue]:
    """Check 6: the control points of every attempted test case are recorded."""
    # An unreadable **trial** stops this check as surely as an unreadable checkpoint does: this
    # check judges over `trials` -- which test cases were attempted, and therefore which control
    # points are owed an answer -- so a trial the read dropped is a test case this check cannot see,
    # and reporting "every control point is answered" over the ones that survived would be a
    # completeness claim made about a session nobody could read. `close_session` never reaches this
    # with a trial issue outstanding (check 5 refuses first); `session show`'s readiness report has
    # no such ordering and is where the wrong answer would otherwise be shown.
    if inputs.checkpoint_issues or inputs.trial_issues:
        return unique_issues(list(inputs.checkpoint_issues) + list(inputs.trial_issues))
    unrecorded, unreadable = _unrecorded_control_points(
        layout, trials=inputs.trials, checkpoints=inputs.checkpoints
    )
    if unreadable:
        return list(unreadable)
    if unrecorded:
        return [
            assessment_session._issue(
                "checkpoint-missing",
                "these control points of the attempts this session made have no checkpoint "
                f"record: {[list(entry) for entry in unrecorded]} "
                "(trial, test case, control point index). Each is recorded by `xavet session "
                "checkpoint`, and the bound plan of record is what decides how many control "
                "points an attempted test case has. A control-point outcome belongs to **one "
                "attempt**, so a second trial of a test case an earlier one answered owes its "
                "own record for every control point.",
                location="checkpoints",
            )
        ]
    return []


def _check_outcomes(inputs: _CloseInputs) -> list[Issue]:
    """Check 7: every current recorded outcome is still supportable, and the evidence is whole."""
    # No `Pass` the evidence base no longer carries, and none resting on evidence that has since
    # come into conflict.
    #
    # `session validate`'s own diagnostics, asked here through the functions that produce them, so
    # "this session has an outcome in question" has one spelling and the two surfaces cannot
    # disagree. Both come off `checkpoint_view_service.get_checkpoint_view`, which derives them
    # through the one predicate and the one resolution-aware precedence spelling `record_checkpoint`
    # itself uses -- a close that held a recorded `Pass` to less than the verb that wrote it is
    # precisely the gap review round 6 found, and it is closed by asking the same question rather
    # than by a second implementation of it here.
    #
    # An answer that could not be *derived* fails this check as surely as a conflict does, for
    # check 6's stated reason: reporting "no conflict stands" over the records that happened to
    # derive would be the pass by silence the whole rule exists to forbid. A summary whose
    # `precedence` is `None` is exactly that record, and the refusal that stopped it is among the
    # view's own issues -- which are reported here only then, so a damaged document that broke no
    # derivation stays `session validate`'s business rather than becoming a new close refusal. An
    # unreadable evidence intake breaks every one of them.
    checkpoint_view = inputs.checkpoint_view
    if checkpoint_view is None:
        supportable = list(inputs.checkpoint_view_issues)
    else:
        supportable = (
            session_diagnostics._conflict_after_record_issues(checkpoint_view)
            + session_diagnostics._status_unsupported_issues(checkpoint_view)
            + session_diagnostics._contradicted_issues(checkpoint_view)
        )
        underived = any(
            summary["superseded_by"] is None
            and (summary["precedence"] is None or summary["contradicted_after_record"] is None)
            for summary in checkpoint_view["checkpoints"]
        )
        if underived:
            supportable = unique_issues(list(inputs.checkpoint_view_issues) + supportable)
    # The evidence base itself, whether or not a current outcome rests on the item: the publication
    # refuses a damaged one, and superseding it is possible only until the close.
    return unique_issues([*supportable, *inputs.evidence_issues])


def _check_comparisons(layout: Any, inputs: _CloseInputs) -> list[Issue]:
    """Check 9: the oracle ran on every export it could decide."""
    # An unreadable trial stops this check as it stops check 6, and an unreadable comparison does
    # too: it may be the one that is missing.
    if inputs.trial_issues or inputs.comparison_issues:
        return unique_issues(list(inputs.trial_issues) + list(inputs.comparison_issues))
    uncompared, compared = _uncompared_trials(
        layout, trials=inputs.trials, comparisons=inputs.comparisons
    )
    if uncompared:
        compared.append(
            assessment_session._issue(
                "comparison-missing",
                "these closed trials have no comparison against the reference: "
                f"{uncompared} (trial, test case). The bound plan of record names "
                f"{assessment_session.COMPARISON_CAPABILITY_ID!r} for each, so what the trial "
                "exported is decided by that tool and not by the outcomes recorded about it. "
                "Run `xavet session compare` for each trial.",
                location="comparisons",
            )
        )
    compared.extend(session_comparisons._superseded_evidence_issues(layout, inputs.comparisons))
    return compared


def _check_confirmation(
    gate_envelope: Mapping[str, Any], confirmed: Any, accept_outstanding_gates: bool
) -> list[Issue]:
    """Check 10: the close is confirmed, and so is every gate it would leave outstanding."""
    if confirmed is not True:
        return [
            assessment_session._issue(
                "confirmation-required",
                "closing a session is terminal: no trial, evidence item, checkpoint, "
                "resolution or gate determination can be recorded against it afterwards, "
                "and it cannot be re-opened. "
                f"{_gate_envelope_warning(gate_envelope)} "
                "Re-run with --confirm to proceed.",
            )
        ]
    owed = gate_envelope["value"] is None or bool(gate_envelope["outstanding"])
    if owed and accept_outstanding_gates is not True:
        return [
            assessment_session._issue(
                "gates-outstanding",
                f"{_gate_envelope_warning(gate_envelope)} "
                "No gate can be recorded after the close, and the report will "
                "state these as outstanding. Record them, or re-run with --confirm "
                "--accept-outstanding-gates to close anyway.",
            )
        ]
    return []


def _close_checks(
    root: Path,
    layout: Any,
    inputs: _CloseInputs,
    *,
    confirmed: Any,
    accept_outstanding_gates: bool = False,
) -> tuple[_CloseCheck, ...]:
    """Every one of :data:`CLOSE_CHECKS`, judged, in the order
    :func:`session_close_service.close_session` runs them.

    **The one producer both callers use.** `close_session` refuses with the first entry that does
    not hold, and `get_session_view` reports the whole tuple -- so "what is outstanding" and "what
    would this refuse with" cannot be two different answers, which is the same one-rule-one-spelling
    argument the conflict answer rests on one layer down.

    Every check is judged **independently**, which is the difference between this and the control
    flow it describes: `close_session` stops at the first failure by design, so probing a session by
    refusing it answers one question per attempt, while a readiness report has to answer all ten
    at once. Independence is real rather than assumed -- each check collects its own issues from the
    documents it judges, and a check whose input could not be read reports that read's refusal
    rather than the next check's.

    Takes the documents its caller has already read (:class:`_CloseInputs`), like
    :func:`session_close_service._close_summary` and for its reason: `close_session` reads each
    category once inside its lock, and a second reader here would judge a session two reads apart
    from the one it is about to close.

    `confirmed` is :data:`_UNATTEMPTED` for a read -- nobody is attempting a close, so check 10 is
    not judged. Every other value is `close_session`'s own: only a literal `True` confirms. A
    confirmed close with gates still owed, or with an envelope that could not be derived, holds
    only with `accept_outstanding_gates` (`gates-outstanding` otherwise), so a close given at once
    cannot make unrecorded gates final without the assessor having been told of them.
    """
    entries: list[_CloseCheck] = []

    def _entry(number: int, issues: Sequence[Issue]) -> _CloseCheck:
        return _CloseCheck(
            check=number,
            name=CLOSE_CHECKS[number - 1],
            holds=not issues,
            issues=tuple(issues),
        )

    def _unjudged(number: int) -> _CloseCheck:
        return _CloseCheck(check=number, name=CLOSE_CHECKS[number - 1], holds=None, issues=())

    # 1. Already closed. It can only ever succeed *early* -- `close_session` returns an idempotent
    #    success here -- so it never refuses and always holds; whether it fired is the readiness
    #    report's `idempotent`, beside these entries rather than inside one.
    entries.append(_CloseCheck(check=1, name=CLOSE_CHECKS[0], holds=True, issues=()))
    status = session_manifest._status_issue(layout)
    if layout.status == assessment_session.CLOSED_STATUS and status is None:
        # And nothing after it is judged, because nothing after it runs: a report that answered
        # `session-not-open` about a session `close --confirm` closes successfully would be telling
        # an assessor something that is not true of the verb it describes.
        entries.extend(_unjudged(number) for number in range(2, len(CLOSE_CHECKS) + 1))
        return tuple(entries)

    entries.append(_entry(2, _check_session_open(layout, status)))
    entries.append(_entry(3, _check_plan_binding(layout)))
    entries.append(_entry(4, _check_input_checkpoint(inputs)))
    entries.append(_entry(5, _check_trials(inputs)))
    entries.append(_entry(6, _check_control_points(layout, inputs)))
    entries.append(_entry(7, _check_outcomes(inputs)))

    # 8. The commit precondition -- `commit`'s own function, called rather than restated.
    entries.append(_entry(8, commit._precondition_issues(root, layout)))

    entries.append(_entry(9, _check_comparisons(layout, inputs)))

    # 10. Confirmation, last, so an assessor who confirmed an unclosable session is told what is
    #    actually wrong with it rather than that they forgot a flag.
    if confirmed is _UNATTEMPTED:
        entries.append(_unjudged(10))
    else:
        confirmation = _check_confirmation(
            inputs.gate_envelope, confirmed, accept_outstanding_gates
        )
        entries.append(_entry(10, confirmation))
    return tuple(entries)


def _evidence_base_issues(
    layout: Any,
    evidence: Sequence[Mapping[str, Any]],
    failures: Sequence[Issue],
    declared: Mapping[str, Any],
) -> list[Issue]:
    """Check 7's question about the evidence base: what of it cannot be read, and nothing corrected.

    `failures` are the refusals met while reading `evidence`; the stored files are asked through the
    one answer the report and `validate` give.
    """
    return unique_issues(
        [
            *failures,
            *report_assembly._stored_bytes_issues(
                layout, evidence, report_assembly._declared_documents(declared)
            ),
        ]
    )


def _close_readiness(root: Path, layout: Any, inputs: _CloseInputs) -> dict:
    """Which of :func:`session_close_service.close_session`'s ten checks currently hold, as a plain
    JSON object.

    What `session show` reports so an assessor can see what is outstanding **without attempting the
    close**. It earns its keep over "run `close` without `--confirm` and read the error" twice over:
    a refusal stops at the first failing check by design, so probing by refusal answers one question
    per attempt, and an attempt is a command an assessor has to run against a session they already
    know is not ready.

    `closable` is true when no check a read can judge refuses -- so on a session it is true of,
    `close --confirm` succeeds. `idempotent` says the session is already closed, which is the one
    state where `close` succeeds having done nothing. `gate_envelope` is no check and does not
    change `closable`: it says what the close would make final (:func:`_gate_envelope`).

    Reported as **data and never as issues**: a session mid-recording is exactly what an open
    session looks like, and an outstanding close check is not a diagnosis of anything being wrong.
    """
    entries = _close_checks(root, layout, inputs, confirmed=_UNATTEMPTED)
    return {
        "closable": not any(entry.holds is False for entry in entries),
        "idempotent": layout.status == assessment_session.CLOSED_STATUS
        and session_manifest._status_issue(layout) is None,
        "gate_envelope": inputs.gate_envelope,
        "checks": [_close_check_data(entry) for entry in entries],
    }
