"""The two verbs that read a session and write nothing: `session show` and `session validate`.

:func:`get_session_view` shows what the session holds and how far it is from a close.
:func:`validate_session` says what is wrong with it and which repairs are available. Neither takes
the lock. Each takes the session root, returns a
:class:`~tools.assessment.workbench.errors.Result` and does not raise, and what could not be read is
an issue beside what could.

This module puts the answers together. They come from `session_inspection`, `session_diagnostics`,
`session_close_checks` and the readers below them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_view_service,
    lock,
    participant_register,
    published_report,
    session_close_checks,
    session_comparisons,
    session_declarations,
    session_diagnostics,
    session_inspection,
    session_manifest,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, unique_issues


def _register_or_issue(layout: Any) -> tuple[Optional[dict], Optional[Issue]]:
    """The participant register, or why it cannot be read. Neither when none was ever recorded."""
    try:
        return participant_register.load_participant_register(layout), None
    except WorkbenchError as exc:
        return None, None if exc.code == "register-not-recorded" else exc.issue


def _report_state(layout: Any) -> tuple[bool, Optional[Issue]]:
    """Whether the manifest tracks a published report, and what is wrong with its files."""
    published = assessment_session.REPORT_RECORD_OBJECT_NAME in layout.objects
    if published:
        try:
            published_report._read_published_report(layout)
        except WorkbenchError as exc:
            return published, exc.issue
    return published, None


@dataclass(frozen=True)
class _ViewRecords:
    """The input checkpoint, checkpoints, resolutions, gate records and comparisons of one read,
    each kind with what could not be read of it.

    `checkpoint_view` is `checkpoint_view_service.get_checkpoint_view`'s answer over the same read.
    `compared` holds every comparison record and `comparisons` the current one of each trial.
    """

    input_checkpoint: Optional[dict]
    input_checkpoint_issues: Sequence[Issue]
    checkpoints: Sequence[dict]
    checkpoint_issues: Sequence[Issue]
    resolutions: Sequence[dict]
    resolution_issues: Sequence[Issue]
    gate_records: Sequence[dict]
    gate_issues: Sequence[Issue]
    checkpoint_view: Result
    compared: Sequence[dict]
    comparisons: Mapping[str, dict]
    comparison_issues: Sequence[Issue]


def _read_view_records(
    root: Path, layout: Any, trials: Sequence[Mapping[str, Any]]
) -> _ViewRecords:
    """Read each kind of :class:`_ViewRecords` once, over the `trials` already read."""
    # The three M3A-2b record categories, read defensively for the reason every read here is: a
    # damaged record is one issue beside the ones that loaded, never instead of them. `checkpoint-
    # show` is where each is *shown*; what this view reports is how many there are and what the
    # close still waits on.
    input_checkpoint, inventory_failures = (
        checkpoint_records.current_input_checkpoint_with_failures(layout)
    )
    checkpoints, checkpoint_failures = checkpoint_records.load_checkpoints_with_failures(layout)
    resolutions, resolution_failures = checkpoint_records.load_resolutions_with_failures(layout)
    gate_records, gate_failures = checkpoint_records.load_gate_records_with_failures(layout)
    # Check 7's input for the readiness report below. Its own issues are **not** added to this
    # view's -- a close check is `data` and never a diagnosis here, which is the rule
    # `_close_readiness` states -- and `session validate` is the surface that reports them as
    # issues.
    checkpoint_view = checkpoint_view_service.get_checkpoint_view(
        root, trials=trials, layout=layout
    )
    # Check 9's, on the same terms, but what is wrong with a comparison is this view's issue as well.
    compared, comparisons, comparison_failures = (
        session_comparisons._comparison_records_with_failures(layout)
    )
    return _ViewRecords(
        input_checkpoint=input_checkpoint,
        input_checkpoint_issues=[failure.issue for failure in inventory_failures],
        checkpoints=checkpoints,
        checkpoint_issues=[failure.issue for failure in checkpoint_failures],
        resolutions=resolutions,
        resolution_issues=[failure.issue for failure in resolution_failures],
        gate_records=gate_records,
        gate_issues=[failure.issue for failure in gate_failures],
        checkpoint_view=checkpoint_view,
        compared=compared,
        comparisons=comparisons,
        comparison_issues=[failure.issue for failure in comparison_failures],
    )


def _view_close_inputs(
    layout: Any,
    records: _ViewRecords,
    *,
    trials: Sequence[dict],
    trial_issues: Sequence[Issue],
    evidence: Sequence[dict],
    intake_issues: Sequence[Issue],
    declarations: Mapping[str, Any],
) -> session_close_checks._CloseInputs:
    """What this view read, as the close checks take it, with the two answers only they need."""
    return session_close_checks._CloseInputs(
        input_checkpoint=records.input_checkpoint,
        input_checkpoint_issues=records.input_checkpoint_issues,
        trials=trials,
        trial_issues=trial_issues,
        checkpoints=records.checkpoints,
        checkpoint_issues=records.checkpoint_issues,
        checkpoint_view=records.checkpoint_view.data,
        checkpoint_view_issues=records.checkpoint_view.issues,
        comparisons=records.comparisons,
        comparison_issues=records.comparison_issues,
        evidence_issues=session_close_checks._evidence_base_issues(
            layout, evidence, intake_issues, declarations
        ),
        gate_envelope=session_close_checks._gate_envelope(layout),
    )


def _counts(
    records: _ViewRecords, *, trials: Sequence[dict], evidence: Sequence[dict], published: bool
) -> dict:
    """The `counts` block of `session show`."""
    # How much of each kind this session holds. Counts rather than the records themselves:
    # `checkpoint-show` is the read surface over those, and a second listing here would be two
    # shapes to keep in agreement. Every count is over what could be **read**, so a session
    # with a damaged record reports one fewer and says why in the issues beside it.
    return {
        "trials": len(trials),
        "evidence": len(evidence),
        "checkpoints": len(records.checkpoints),
        "resolutions": len(records.resolutions),
        "gate_records": len(records.gate_records),
        "comparisons": len(records.compared),
        # Whether the manifest tracks a publication, so `True` over a damaged one too: it is
        # still the session's one publication, and the issue says what is wrong with it.
        "report": published,
    }


def get_session_view(root: Union[str, Path]) -> Result:
    """The session, its participant register and its declarations, as a plain JSON tree.

    **A pure read.** Takes no lock and writes nothing -- not even the transient lock file -- so it is
    safe against a session another operation is writing, and can never be the thing that changes what
    it reports.

    A register or declaration that cannot be read is reported as an issue beside whatever *could* be
    read, rather than replacing the whole view with one failure: an assessor looking at a damaged
    session needs to see the parts that survived. That holds **per declaration document**, not
    merely per block -- one instruction set edited out of band is one issue, and the baseline and
    the other instruction sets are still reported -- which is why the declarations are read through
    `_declarations_with_failures` rather than through the all-or-nothing `load_declarations`.

    `trials` and `evidence` carry what an **open** session has recorded: one summary per trial
    (id, test case, status, attribution, review, and the action, deviation and evidence counts) and
    one per evidence intake, each with its admissibility **derived at this read** and stored
    nowhere. Both are empty lists on a session that has recorded nothing rather than an error, and
    a document that cannot be read is one issue beside the ones that could -- `_recorded_summaries`
    states both rules. There is deliberately no `trial-show`: this is the one read surface over the
    trial records, and a second at another granularity would be two shapes to keep in agreement.

    `counts` and `close_readiness` are M3A-2b's additions (Task 15). The first says how many records
    of each kind this session holds, and under `report` whether one is published -- counts
    rather than the records, because `checkpoint_view_service.get_checkpoint_view` is the read
    surface over those and a second listing here would be two shapes to keep in agreement. The second says which of `close_session`'s ten
    checks currently hold, judged by that verb's **own** producer
    (:func:`session_close_checks._close_checks`), so an assessor can see everything that is
    outstanding at once rather than one failing check per attempted close -- and cannot be shown a
    readiness the close then disagrees with. It is `data` and never issues: a session mid-recording
    is exactly what an open session looks like.
    """
    root = Path(root)

    try:
        layout = session_manifest._load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()

    participants, register_issue = _register_or_issue(layout)
    issues: list[Issue] = [] if register_issue is None else [register_issue]

    declarations, failures = session_declarations._declarations_with_failures(layout)
    issues.extend(failure.issue for failure in failures)

    trials, trial_issues, evidence, record_issues = session_diagnostics._recorded_summaries(layout)
    # One damaged object, one issue -- `validate_session`'s rule, applied to the one document both
    # halves of this view read. `evidence_service._classified_intakes` reports the same refusal
    # beside the items it had to demote to `collector-unregistered`, and this view has already
    # reported it above as the reason `participants` is `None`; showing it twice would give an
    # assessor two issues, and an issue count overstating the damage, for one condition.
    issues.extend(issue for issue in record_issues if issue != register_issue)
    # Projected here, by the one caller that reports it. The failures are the read's, already
    # collected above, so `trial_summaries` is handed the documents and returns none of its own.
    trial_view, _ = trial_records.trial_summaries(layout, trials=trials)

    records = _read_view_records(root, layout, trials)
    published, report_issue = _report_state(layout)
    issues.extend(
        issue
        for issue in (
            report_issue,
            session_manifest._status_issue(layout),
            session_manifest._lost_publication(layout),
        )
        if issue is not None
    )
    issues.extend(records.input_checkpoint_issues)
    issues.extend(records.checkpoint_issues)
    issues.extend(records.resolution_issues)
    issues.extend(records.gate_issues)
    issues.extend(records.comparison_issues)

    data = {
        "session": session_manifest.session_descriptor(layout),
        "participants": participants,
        "declarations": declarations,
        # Empty lists on a session that has recorded nothing, and on one M3A-1's code created
        # before either category existed: "this session holds no trials" is a fact, and `null`
        # there would make an assessor ask whether the view failed to look. `participants` is
        # `None` for the opposite reason -- there either is a register object or there is not.
        "trials": trial_view,
        "evidence": evidence,
        "counts": _counts(records, trials=trial_view, evidence=evidence, published=published),
        # Which of `close_session`'s ten checks currently hold, judged by that verb's own
        # producer -- so an assessor sees everything outstanding at once, without an attempt in the
        # audit trail, and sees exactly what the attempt would refuse with.
        "close_readiness": session_close_checks._close_readiness(
            root,
            layout,
            _view_close_inputs(
                layout,
                records,
                trials=trials,
                trial_issues=trial_issues,
                evidence=evidence,
                intake_issues=record_issues[len(trial_issues) :],
                declarations=declarations,
            ),
        ),
    }
    # One damaged object, one issue: every kind's read reports a log that cannot be read.
    return Result(data=data, issues=tuple(unique_issues(issues)))


def validate_session(root: Union[str, Path]) -> Result:
    """Diagnose a session root. **Never writes** -- no lock, no repair, not even a lock file.

    The session's counterpart of `workspace validate`, and read-only for the same reason: a
    diagnosis that mutated what it inspected could not be run against a session an operation is
    holding, and would be the one tool an assessor could not reach for when something is wrong.

    Reports:

    - `tracked_objects` -- every `objects` entry resolved through the one escape-guarded lookup,
      so a deleted object or one repointed outside the root is *diagnosed* rather than discovered
      later as a read failure;
    - `plan_binding_verified` -- Task 6's verdicts: one per bound artifact, never short-circuited.
      That is the six a plan of record consists of, plus any further name the binding itself
      carries -- `verify_plan_binding` asks about the union, so an extra `content_hashes` entry is
      reported rather than ignored;
    - `evidence_admissible` -- one **derived** admissibility verdict per evidence intake, keyed by
      `intake_id`, and never short-circuited: one artifact wrong and the whole set wrong are
      different facts, and the difference is exactly what an assessor came here to see. Nothing is
      stored; the next run derives them again from whatever is true then;
    - `repairs_available` -- what `session repair --confirm` would fix;
    - `lock_holder` -- who holds the write lock, if anyone.

    Issues it finds are returned beside that data, never instead of it. That includes a trial or an
    intake document that cannot be read: `trial-invalid`, `evidence-session-mismatch` and the rest
    of that family are diagnoses, and the verb an assessor runs *because* something is wrong is
    where a diagnosis belongs.

    **M3A-2b's four record kinds are diagnosed on the same terms** (Task 18). The input checkpoint,
    the procedural checkpoints, the recorded resolutions and the gate execution records are read
    through `checkpoint_view_service.get_checkpoint_view`, so each is content-address verified,
    re-validated against its own schema and checked to belong to this session, and each kind's own
    refusal code says which document to go and look at. On top of that:

    * a **dangling reference** is a diagnostic and never a raise -- see
      :func:`session_diagnostics._reference_issues` for which reference each pass answers and why;
    * an input checkpoint whose `manifest_ref.content_hash` is no longer the one the plan binding
      carries is `plan-binding-drift`: the inventory is an inventory of *specific bytes*, and one
      taken against another manifest says nothing about the manifest of record;
    * every recorded checkpoint's conflict answer is **re-derived over the current evidence base**
      (`checkpoint_view_service._checkpoint_answers` states its composition), through the same
      `admissibility.precedence_with_resolutions` the recording verb used, and a pair that has
      arisen since is reported as `conflict-after-record`. The record stands: no auto-invalidation,
      no edited bytes, nothing stored (owner decision, 2026-08-24);
    * every recorded **status** is re-judged by the same predicate `record_checkpoint` refuses on,
      over that current base, and each rule it no longer satisfies is reported under that rule's own
      code -- see :func:`session_diagnostics._status_unsupported_issues` for the supported command
      sequences that take a `Pass`'s support away without ever producing a conflicting pair;
    * a recorded `Pass` the trial's current comparison contradicts is `checkpoint-contradicted`,
      the same diagnosis check 7 of the close refuses on;
    * a control point of one trial that **two current records answer** is `checkpoint-exists` --
      the read-side counterpart of the refusal that keeps it from happening, and the treatment
      `current_input_checkpoint` already gives two current inventories. See
      :func:`session_diagnostics._duplicate_outcome_issues`.

    None of these has a repair.

    **`comparisons/` and `report/` are diagnosed too** (M3C): a comparison that cannot be read or
    cites what is not here; a published report whose files are no longer what its record hashes
    (`report-record-invalid`, `report-invalid`); anything in either directory that nothing tracks
    (`untracked-object`); and a `report/` without a manifest entry (`report-publish-conflict`),
    which is an `uncommitted-report` to repair when it is this session's own. `session-changed`
    stands in for either when another command replaced the manifest during this read.

    So are the stored files of the evidence and of the declarations, by the rule the publication
    applies, and a status that is not the one the operations reached (`workspace-manifest-invalid`),
    which is a `stale-status` to repair when it is behind. An operation made in a status that does
    not accept it is `operation-out-of-order`, and a current comparison one of whose intakes was
    superseded without it `comparison-evidence-superseded`.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        layout = session_manifest._load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()

    inspection = session_inspection._inspect_session(root, layout)
    issues = list(inspection.issues)

    diagnosis = inspection.diagnosis or session_diagnostics._diagnose_records(
        root, layout, inspection.tracked_objects
    )
    issues.extend(diagnosis.issues)

    try:
        holder = lock.lock_holder(root)
    except WorkbenchError:
        # `workspace-lock-unreadable`, **swallowed** -- reported as an unknown holder and not as an
        # issue -- which is exactly what `validate_workspace` does with it, and for the reason
        # `lock.lock_holder`'s own docstring gives: whether a root is consistent must not depend on
        # the transient runtime file beside it. The lock file is never session content; it is
        # excluded from the emptiness check at `session init` and ignored everywhere else it would
        # otherwise count as one, so letting it decide this verb's verdict would make a session
        # "inconsistent" on the strength of a file that is not part of it -- and the two roots would
        # answer one condition with two exit codes. Letting it propagate instead would break this
        # module's no-raise contract *and* degrade the diagnosis to a single issue carrying no
        # `tracked_objects`, no `plan_binding_verified` and no `repairs_available` -- the whole
        # answer an assessor came for, withheld because a lock file could not be parsed.
        holder = None

    return Result(
        data={
            "session": session_manifest.session_descriptor(layout),
            "tracked_objects": inspection.tracked_objects,
            "plan_binding_verified": diagnosis.plan_binding,
            # One entry per intake, in tracked-object order, whatever any other intake's verdict
            # is -- `plan_binding_verified`'s "one verdict per bound artifact, never
            # short-circuited", applied to the evidence and for its reason.
            "evidence_admissible": {
                item["intake_id"]: item["admissibility"] for item in diagnosis.evidence
            },
            "repairs_available": list(inspection.repairs),
            "lock_holder": None if holder is None else dict(holder),
        },
        # One damaged object, one issue -- the rule this verb states, applied to the *exact repeat*
        # its two passes can now produce: the trial and intake documents are read once here and
        # again by the checkpoint view (which classifies the evidence a checkpoint cites), so one
        # damaged record would otherwise arrive twice, in the very verb whose issue count an
        # assessor reads as how much is wrong. `errors.unique_issues` is that rule already written
        # down, beside the `Issue` type it is a property of; a second copy of it here would be the
        # same mistake one layer up.
        issues=tuple(unique_issues(issues)),
    )
