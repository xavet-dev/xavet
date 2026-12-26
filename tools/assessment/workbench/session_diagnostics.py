"""What the records of an assessment session say that cannot be so.

This module answers two questions:

- **What has the session recorded, and which documents could not be read?**
  :func:`_recorded_summaries` reads the trials and the evidence once, for the view and for the
  diagnosis.
- **Do the records that could be read agree?** :func:`_diagnose_records` names a reference that
  resolves to nothing, two current outcomes for one control point, an outcome whose evidence came
  into conflict or no longer supports it, one that the current comparison contradicts, and a plan
  binding that does not verify.

Everything here is a read and returns issues; nothing is refused or repaired. Whether the files the
manifest names are there at all is asked in `session_inspection`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Sequence

from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_rules,
    checkpoint_view_service,
    evidence_service,
    input_checkpoint_service,
    report_assembly,
    session_declarations,
    session_manifest,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError


def _recorded_summaries(
    layout: Any,
) -> tuple[list[dict], list[Issue], list[dict], list[Issue]]:
    """What an open session has recorded: its trial **documents**, its evidence summaries, and one
    issue per document that could not be read.

    The one place `session show` and `session validate` reach *down* into `trial_records` and
    `evidence_service`. The direction is the one M3A-2a Task 1 established and every existing pair
    in this package keeps (`plan_service -> intake_service`, `scope_service -> intake_service`):
    both import `assessment_session` and never this module, so this module is free to import them.

    **The trials are read once.** `evidence_service.evidence_summaries` takes the documents rather
    than reading them, and `trial_records.trial_summaries` takes them the same way here, because a
    view reports a damaged trial *once*: two readers each loading the trials would turn one broken
    document into two issues, and would report a session two reads apart.

    **Empty is not an error.** A session that has recorded nothing -- and a session M3A-1's code
    created, which has no `trials/` or `evidence/` directory at all -- has no tracked object in
    either category, so both lists are empty and no issue is raised. `session validate` reports a
    missing directory only when a tracked object claims to live in it, which is the existing
    `missing-tracked-object` condition.

    A trial or an intake that cannot be read is reported as an issue **beside** whatever could be,
    per document rather than per set, exactly as the declarations are.

    **The trials come back as documents, not as summaries.** `evidence_summaries` needs the
    documents -- it classifies each intake against the trial its binding names -- and only
    `get_session_view` reports the trial projection, so projecting here would have `validate_session`
    building every trial's summary, `_cited_evidence_refs`' de-duplication included, and discarding
    it. Each caller projects what it reports.

    **The trial read's own refusals come back separately** as well as inside `issues` (M3A-2b,
    Task 15): `session show`'s close readiness has to judge check 5 -- "no trial is `in-progress`"
    -- over the same one read, and a caller that had only the merged list could not tell a damaged
    *trial* from a damaged intake without re-reading them.
    """
    issues: list[Issue] = []
    try:
        trials, trial_failures = trial_records.load_trials_with_failures(layout)
    except WorkbenchError as exc:  # pragma: no cover - the reader collects per document
        # `get_evidence_view` keeps the same guard, worded there: the reader collects per document
        # and cannot currently propagate, but the verbs above this module promise to return a
        # `Result` and not to raise, and the three lines that keep that true are cheaper than the
        # exit-3 traceback a refusal added one layer down would produce.
        trials, trial_failures = [], [exc]
    trial_issues = [failure.issue for failure in trial_failures]
    issues.extend(trial_issues)

    evidence, intake_failures = evidence_service.evidence_summaries(layout, trials=trials)
    issues.extend(failure.issue for failure in intake_failures)
    return trials, trial_issues, evidence, issues


def _dangling_refs(
    layout: Any,
    refs: Sequence[str],
    tracks: Callable[[Any, str], bool],
) -> list[str]:
    """The entries of `refs` this session tracks no record for, in the order they were cited.

    Asked through `session_manifest`'s own `_tracks_*` predicate for each kind rather than by
    composing a slot name and testing membership, for `trial_service._check_evidence_refs`' stated
    reason: an intake's copied bytes are tracked beside its record under the same prefix, so a raw
    membership test would accept the *bytes* slot as the record. The record/kind distinction lives
    in those predicates and nowhere else.
    """
    return [ref for ref in refs if not tracks(layout, ref)]


def _trial_reference_issues(trial_view: Sequence[Mapping[str, Any]]) -> list[Issue]:
    """A trial's back-reference to a checkpoint this session does not track."""
    issues: list[Issue] = []
    for summary in trial_view:
        for ref in summary["unknown_checkpoint_refs"]:
            issues.append(
                assessment_session._issue(
                    "checkpoint-unknown",
                    f"the trial {summary['trial_id']!r} names the checkpoint record {ref!r} among "
                    "its checkpoint_refs, and this session tracks no such record. That "
                    "back-reference is maintained by `session checkpoint` itself, so an entry that "
                    "resolves to nothing means the session was changed outside the workbench",
                    location=f"trials.{summary['trial_id']}.checkpoint_refs",
                )
            )
    return issues


def _input_checkpoint_reference_issues(layout: Any, entry: Mapping[str, Any]) -> list[Issue]:
    """An inventory of another manifest than the bound one, and a fact's untracked evidence."""
    issues: list[Issue] = []
    record = entry["record"]
    recorded_hash = record["manifest_ref"]["content_hash"]
    bound_hash = (layout.plan_binding.get("content_hashes") or {}).get(
        input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
    )
    if recorded_hash != bound_hash:
        issues.append(
            assessment_session._issue(
                "plan-binding-drift",
                f"the input checkpoint {record['input_checkpoint_id']!r} is an inventory of "
                f"the {input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT} at "
                f"{recorded_hash!r}, but this session is bound to {bound_hash!r}: the "
                "checkpoint is manifest-backed -- what the frozen bundle selects is the whole "
                "of what it answers -- so an inventory of other bytes says nothing about the "
                "manifest of record",
                location="input_checkpoint.manifest_ref",
            )
        )
    for fact in record["facts"]:
        unknown = _dangling_refs(
            layout,
            fact.get("evidence_refs", ()),
            session_manifest._tracks_evidence,
        )
        if unknown:
            issues.append(
                assessment_session._issue(
                    "evidence-unknown",
                    f"the input checkpoint's fact {fact['canonical_id']!r} cites the evidence "
                    f"intake(s) {unknown!r}, and this session records none of them: the "
                    "methodology makes an evidence reference part of every recorded fact, "
                    "and a reference that resolves to nothing is not one",
                    location=(f"input_checkpoint.facts.{fact['canonical_id']}.evidence_refs"),
                )
            )
    return issues


def _checkpoint_reference_issues(
    layout: Any, *, trials: Sequence[Mapping[str, Any]], checkpoints: Sequence[Mapping[str, Any]]
) -> list[Issue]:
    """A checkpoint's untracked trial, or a control point the bound plan does not have."""
    issues: list[Issue] = []
    by_id = {trial["trial_id"]: trial for trial in trials}
    for summary in checkpoints:
        record_id = summary["checkpoint_record_id"]
        trial_ref = summary["trial_ref"]
        if not session_manifest._tracks_trial(layout, trial_ref):
            issues.append(
                assessment_session._issue(
                    "trial-unknown",
                    f"the checkpoint record {record_id!r} answers a control point of the trial "
                    f"{trial_ref!r}, and this session tracks no such trial: the outcome would be "
                    "attributed to an attempt nothing in this session records",
                    location=f"checkpoints.{record_id}.trial_ref",
                )
            )
            continue
        trial = by_id.get(trial_ref)
        if trial is None:
            # Tracked but unreadable -- already reported as a damaged trial by
            # :func:`_recorded_summaries`, the read `session show` and `session validate` share.
            # One damaged object, one issue.
            continue
        try:
            checkpoint_rules._control_point(layout, trial, summary["control_point_index"])
        except WorkbenchError as exc:
            issues.append(
                assessment_session._issue(
                    exc.issue.code,
                    exc.issue.message,
                    location=f"checkpoints.{record_id}.control_point_index",
                )
            )
    return issues


def _resolution_reference_issues(
    layout: Any, resolutions: Sequence[Mapping[str, Any]]
) -> list[Issue]:
    """A resolution's untracked checkpoint, and the untracked evidence of its conflict."""
    issues: list[Issue] = []
    for resolution in resolutions:
        resolution_id = resolution["resolution_id"]
        if not session_manifest._tracks_checkpoint(layout, resolution["checkpoint_ref"]):
            issues.append(
                assessment_session._issue(
                    "checkpoint-unknown",
                    f"the resolution {resolution_id!r} settles a conflict of the checkpoint "
                    f"record {resolution['checkpoint_ref']!r}, and this session tracks no such "
                    "record: the claim a resolution is about is that checkpoint's claim, so there "
                    "is nothing here for it to have resolved",
                    location=f"resolutions.{resolution_id}.checkpoint_ref",
                )
            )
        conflict = resolution["conflict"]
        unknown = _dangling_refs(
            layout,
            (conflict["first"], conflict["second"]),
            session_manifest._tracks_evidence,
        )
        if unknown:
            issues.append(
                assessment_session._issue(
                    "evidence-unknown",
                    f"the resolution {resolution_id!r} names the evidence intake(s) {unknown!r} as "
                    "half of the conflict it settles, and this session records none of them: a "
                    "resolved pair whose items cannot be read settles nothing a reader can check",
                    location=f"resolutions.{resolution_id}.conflict",
                )
            )
    return issues


def _gate_record_reference_issues(
    layout: Any, gate_records: Sequence[Mapping[str, Any]]
) -> list[Issue]:
    """A gate execution record's untracked checkpoints, and its untracked evidence."""
    issues: list[Issue] = []
    for record in gate_records:
        gate_record_id = record["gate_record_id"]
        unknown = _dangling_refs(
            layout, record["checkpoint_refs"], session_manifest._tracks_checkpoint
        )
        if unknown:
            issues.append(
                assessment_session._issue(
                    "checkpoint-unknown",
                    f"the gate execution record {gate_record_id!r} rests on the checkpoint "
                    f"record(s) {unknown!r}, and this session tracks none of them: a determination "
                    "resting on outcomes that cannot be read is not one a reader can re-check",
                    location=f"gate_records.{gate_record_id}.checkpoint_refs",
                )
            )
        unknown = _dangling_refs(
            layout,
            record["observation"]["evidence_refs"],
            session_manifest._tracks_evidence,
        )
        if unknown:
            issues.append(
                assessment_session._issue(
                    "evidence-unknown",
                    f"the gate execution record {gate_record_id!r} cites the evidence intake(s) "
                    f"{unknown!r}, and this session records none of them: a gate determination "
                    "must prove what scope was checked and on what basis, which a reference "
                    "resolving to nothing does not",
                    location=f"gate_records.{gate_record_id}.observation.evidence_refs",
                )
            )
    return issues


def _reference_issues(
    layout: Any,
    *,
    trials: Sequence[Mapping[str, Any]],
    trial_view: Sequence[Mapping[str, Any]],
    checkpoint_view: Mapping[str, Any],
) -> list[Issue]:
    """Every cross-record reference of M3A-2b's four record kinds that resolves to nothing.

    **A dangling reference is a diagnostic, never a raise.** Each of these was existence-checked at
    the point it was written -- `record_checkpoint` refuses an unknown `trial_ref`, `record_gate` an
    unknown `checkpoint_refs` entry, and so on -- so a reference that no longer resolves means the
    session was changed outside the workbench, which is exactly the condition this verb exists to
    name. Reporting it as a refusal instead would make the tool an assessor reaches for when
    something is wrong the one tool that stops working when something is.

    **What is asked here is what nothing else on a read resolves.**
    `checkpoint_view_service.get_checkpoint_view` has to *resolve* a checkpoint's `evidence_refs`,
    its `resolution_refs` and its whole `supersedes` chain in order to derive the conflict answer,
    so a dangling entry in any of those already arrives as `evidence-unknown` / `resolution-unknown`
    / `checkpoint-unknown` beside the record -- and asking again here would give an assessor two
    issues, and an issue count overstating the damage, for one condition. What that derivation never
    looks at is asked below: the checkpoint's own `trial_ref` and `control_point_index`, the
    resolution's citations, the gate record's citations, and the input checkpoint's per-fact
    evidence.

    A trial's `checkpoint_refs` back-reference is read **off the trial summary's own
    `unknown_checkpoint_refs`** (M3A-2b, Task 12) rather than re-derived: resolving that
    reference is already `trial_records._trial_summary`'s job, and a second implementation here
    would be one rule with two spellings.

    The **input checkpoint's `manifest_ref`** is checked against `plan_binding.content_hashes` for a
    different reason from the rest: it is not a reference to a record but to *bytes*, and an
    inventory of a manifest this session is no longer bound to is meaningless against the one it is
    bound to. That is `plan-binding-drift`, the code every other artifact whose bytes moved away
    from the binding already gets, rather than a fifth spelling of the same fact.
    """
    issues = _trial_reference_issues(trial_view)
    entry = checkpoint_view.get("input_checkpoint")
    if entry is not None:
        issues.extend(_input_checkpoint_reference_issues(layout, entry))
    issues.extend(
        _checkpoint_reference_issues(
            layout, trials=trials, checkpoints=checkpoint_view["checkpoints"]
        )
    )
    issues.extend(_resolution_reference_issues(layout, checkpoint_view["resolutions"]))
    issues.extend(_gate_record_reference_issues(layout, checkpoint_view["gate_records"]))
    return issues


def _duplicate_outcome_issues(
    checkpoint_view: Mapping[str, Any],
) -> list[Issue]:
    """One diagnostic per control point two **current** checkpoint records answer.

    The read-side counterpart of `checkpoint_rules._correction_issue`'s `checkpoint-exists`
    refusal, and the same code, because it is the same rule: **one control point of one trial, one
    current outcome**. The writer refuses the second record, so no supported command sequence
    reaches this -- exactly the standing this diagnostic has for `current_input_checkpoint`, which
    already reports two current inventories rather than picking one. A session somebody edited must
    be *diagnosed*, and two contradictory unsuperseded outcomes is the one state M3C cannot resolve
    for itself: nothing on either record says which governs.

    Superseded records are skipped, `_unrecorded_control_points`' rule -- history is not an answer,
    and a chain of corrections is exactly one current outcome however long it is.
    """
    standing: dict[tuple, list[str]] = {}
    for summary in checkpoint_view["checkpoints"]:
        if summary["superseded_by"] is not None:
            continue
        key = (summary["trial_ref"], summary["control_point_index"])
        standing.setdefault(key, []).append(summary["checkpoint_record_id"])
    return [
        assessment_session._issue(
            "checkpoint-exists",
            f"control point {index!r} of the trial {trial_ref!r} is answered by "
            f"{sorted(records)!r}, and nothing supersedes any of them. A control point has one "
            "current outcome -- a correction is recorded by `session checkpoint --supersedes`, "
            "which leaves the earlier record tracked and on disk as history -- so two standing "
            "records leave two contradictory outcomes and no rule saying which governs. "
            "`session checkpoint` refuses to write the second, so this session was edited outside "
            "the workbench.",
            location=f"checkpoints.{trial_ref}.{index}",
        )
        # Sorted on the keys themselves: `control_point_index` is an integer on every record the
        # readers hand over (the schema pins it, and `load_checkpoints` re-validates), so a `str()`
        # coercion would buy nothing and would order control point 10 ahead of control point 2.
        for (trial_ref, index), records in sorted(standing.items())
        if len(records) > 1
    ]


def _conflict_after_record_issues(
    checkpoint_view: Mapping[str, Any],
) -> list[Issue]:
    """One diagnostic per recorded checkpoint whose evidence base has come into conflict since.

    **A conflict that arrives after the record was made flags it, never invalidates it** (owner
    decision, 2026-08-24). Evidence keeps arriving after a checkpoint is recorded, and a later
    intake bound to the same trial can put the recorded base into conflict. The record **stands**
    -- no auto-invalidation and no edited bytes, for the supersession reason every correction in
    this repository follows -- and the assessor may supersede it citing a resolution; M3C sees the
    flag and must not roll a flagged checkpoint into a clean pass.

    The pairs are `checkpoint_view_service.get_checkpoint_view`'s own derivation, read rather than
    re-derived: the view already re-derives every recorded checkpoint's answer over the current
    evidence base -- `checkpoint_view_service._checkpoint_answers` states its composition -- through
    the one resolution-aware spelling the *writer* uses, and a second derivation here would be one
    rule with two spellings -- the exact failure that whole rule exists to prevent. Nothing is
    stored: the flag is computed on every read, from whatever is true then.

    **A superseded record is not diagnosed.**
    :func:`session_close_checks._unrecorded_control_points` already states the governing rule -- the
    superseded record is history, and history is not an answer -- and this reader follows it,
    because a flag no action can clear is not a diagnosis. The bytes are immutable and the flag is
    derived, so performing the correction below is the only thing an assessor *can* do about it; a
    flag that stayed pinned to the record they superseded would leave `session validate` permanently
    unclean with nothing left to do. The pairs stay on the per-record data `get_checkpoint_view`
    reports -- history about a record that is itself history. Only the diagnostic is suppressed.
    """
    issues: list[Issue] = []
    for summary in checkpoint_view["checkpoints"]:
        if summary["superseded_by"] is not None:
            continue
        pairs = summary["conflict_after_record"]
        if not pairs:
            continue
        record_id = summary["checkpoint_record_id"]
        # Named when this record already carries one, because the correction is about the same
        # state of the artifact and a step that says which digest to type is a step an assessor
        # can run. Without it, `evidence-resolve --basis subject-mismatch` against the new record
        # is refused `resolution-basis-unsupported` -- nothing on it says what the claim is about.
        subject = (
            f" (this record's is {summary['subject_artifact_digest']})"
            if summary["subject_artifact_digest"] is not None
            else ", which this record does not carry"
        )
        issues.append(
            assessment_session._issue(
                "conflict-after-record",
                f"the checkpoint record {record_id!r} was recorded "
                f"{summary['status']!r} over evidence that has since come into conflict: {pairs}. "
                "The record stands -- nothing invalidates a recorded outcome and no bytes are "
                "edited -- and the flag is derived on every read. Correcting it takes three "
                "records, in this order: (1) `session checkpoint --supersedes "
                f"{record_id}` citing **both** the evidence this record already cited and the item "
                "that arrived -- `Blocked`, because the pair now stands over those citations, and "
                "carrying `--subject-artifact-digest` naming the state of the artifact the claim "
                "is about" + subject + "; (2) `session evidence-resolve` against **that** new "
                "record, `--basis subject-mismatch` if one of the two items is about that state "
                "and `--basis unresolvable` (which pins step 3 "
                "to `Blocked`) if neither is; (3) `session checkpoint` once more, citing the "
                "resolution, superseding the `Blocked` one and repeating the **same** "
                "`--subject-artifact-digest` -- a `subject-mismatch` ruling was verified against "
                "that digest and binds no other (`resolution-subject-mismatch`). "
                "Resolving against this record instead is refused `conflict-not-unresolved`: the "
                "pair does not stand over what *it* cites, because it never cited the item that "
                "arrived",
                location=f"checkpoints.{record_id}",
            )
        )
    return issues


def _status_unsupported_issues(
    checkpoint_view: Mapping[str, Any],
) -> list[Issue]:
    """One diagnostic per **current** recorded outcome the evidence no longer supports.

    `record_checkpoint`'s own four status rules, re-applied to every standing record over the
    evidence base as it stands now -- and re-applied is the whole point. Every one of the six review
    rounds this milestone went through found another way for a caller to reach a recorded `Pass`
    that no read path would question, and each was the same shape of defect: the writer refused
    something the readers never re-asked. So the rules are one predicate
    (`checkpoint_rules._status_support_issues`), the writer refuses on it, and what this reader
    reports is the answer `checkpoint_view_service.get_checkpoint_view` already derived with it.
    Nothing is re-derived here, for `_conflict_after_record_issues`' stated reason: a second
    derivation would be one rule with two spellings, which is the failure the rule exists to
    prevent.

    What it catches that no earlier diagnostic could: `evidence-add --checkpoint <chk> --supersedes
    <governing-item>` is a legal later command, and a replacement that governs nothing leaves the
    `Pass` with `current_precedence.governing = None` and **no conflicting pair at all** -- so
    `conflict-after-record`, which reports pairs, had nothing to report and `validate` and `close`
    stayed clean over a pass resting on nothing. It also catches the same loss arriving by any other
    route: the governing item being superseded from the trial side, or -- with neither binding
    supplied -- by a plain session-level `evidence-add --supersedes` (review round 7; a superseding
    item is a statement about an item the record cites rather than an arrival for the control point,
    so `checkpoint_view_service._superseding_intakes` closes the current base over it), or a `Pass`
    whose governing item is about another state of the artifact than the record declares
    (`checkpoint-subject-mismatch`). Not by `correct-participant`: it is refused with `session-open`
    on any session that has been opened, so no supported command changes a collector's role once
    there is an outcome to unsupport.

    **Superseded records are not diagnosed**, `_unrecorded_control_points`' rule and
    `_conflict_after_record_issues`' too: history is not an answer, and a flag no action can clear
    is not a diagnosis.

    `checkpoint-conflict-unresolved` is **not** reported for a record already flagged
    `conflict-after-record`: those pairs are that flag's own subject, and it names them together
    with the three-record correction that clears them. One condition, one issue -- reporting both
    would give an assessor two issues and an issue count overstating the damage, which is
    `errors.unique_issues`' rule applied to two spellings of one fact rather than to two copies of
    one issue.
    """
    issues: list[Issue] = []
    for summary in checkpoint_view["checkpoints"]:
        if summary["superseded_by"] is not None:
            continue
        record_id = summary["checkpoint_record_id"]
        flagged = bool(summary["conflict_after_record"])
        for entry in summary["status_unsupported"]:
            if flagged and entry["code"] == "checkpoint-conflict-unresolved":
                continue
            issues.append(
                assessment_session._issue(
                    entry["code"],
                    f"the checkpoint record {record_id!r} is recorded "
                    f"{summary['status']!r}, and the evidence base as it stands no longer supports "
                    f"that: {entry['message']} The record stands -- nothing invalidates a recorded "
                    "outcome and no bytes are edited -- and the correction is a new record "
                    f"superseding it (`session checkpoint --supersedes {record_id}`).",
                    location=f"checkpoints.{record_id}",
                )
            )
    return issues


def _contradicted_issues(checkpoint_view: Mapping[str, Any]) -> list[Issue]:
    """One diagnostic per **current** `Pass` the trial's current comparison contradicts.

    The view's derivation, read rather than repeated, and superseded records left out: both for
    :func:`_conflict_after_record_issues`' reasons. Its own code, because the recording verb's says
    that a write was refused and this says that a record stands which should be corrected.
    """
    issues: list[Issue] = []
    for summary in checkpoint_view["checkpoints"]:
        if summary["superseded_by"] is not None:
            continue
        record_id = summary["checkpoint_record_id"]
        for entry in summary["contradicted_after_record"] or ():
            issues.append(
                assessment_session._issue(
                    "checkpoint-contradicted",
                    f"the checkpoint record {record_id!r} is recorded {summary['status']!r}, and "
                    f"{entry['message']} The record stands; the correction is a new one with the "
                    "status the comparison supports (`session checkpoint --supersedes "
                    f"{record_id}`).",
                    location=f"checkpoints.{record_id}",
                )
            )
    return issues


@dataclass(frozen=True)
class _RecordDiagnosis:
    """What reading every record and the plan binding found."""

    issues: tuple[Issue, ...]
    evidence: tuple[dict, ...]
    plan_binding: dict


def _already_reported_locations(layout: Any, tracked_objects: Mapping[str, Any]) -> set[str]:
    """Where the walk over the tracked objects has reported one that is not present."""
    # One damaged object, one issue. `_tracked_object_issues` has already walked every tracked name
    # and reported the ones that resolve to nothing (`missing-tracked-object`) or cannot be resolved
    # at all (`object-unreadable`, `unknown-object`); re-reading those same trial and intake
    # documents raises again at the same location, and reporting both would give an assessor two
    # issues -- and an issue count overstating the damage -- for one condition. What
    # `_recorded_summaries` adds that the walk cannot see is the *content* diagnoses
    # (`trial-invalid`, `evidence-session-mismatch`, `content-hash-mismatch`), and those are kept.
    already_reported = set()
    for name, entry in tracked_objects.items():
        if entry["status"] == "present":
            continue
        # Both spellings, because the two passes name the same object differently: the walk reports
        # at `objects.<slot>`, while a read that got as far as `storage` reports at the *file's*
        # name. Matching only one of them would leave the pair unmatched and the issue duplicated.
        already_reported.add(f"objects.{name}")
        already_reported.add(PurePosixPath(layout.objects[name]).name)
    return already_reported


def _diagnose_records(
    root: Path, layout: Any, tracked_objects: Mapping[str, Any]
) -> _RecordDiagnosis:
    """The half of :func:`session_view_service.validate_session` that reads what the tracked objects
    say.

    Its own function because :func:`session_inspection._inspect_session` asks it too, before it
    offers to adopt a report: `publish_report` refuses on these diagnoses. `tracked_objects` is
    :func:`session_inspection._tracked_object_issues`' walk, so an object it reported is not
    reported again.
    """
    trials, _, evidence, record_issues = _recorded_summaries(layout)
    # The four M3A-2b record kinds, read through the view that already derives what a diagnosis must
    # report about them. Its refusals -- a record whose bytes no longer hash to its slot, one that
    # is not schema-valid, one recorded in another session, a citation that resolves to nothing --
    # are diagnoses, and they join the ones above rather than replacing the data payload. The
    # trials are handed in rather than read again, `_recorded_summaries`' own rule: a view reports
    # a damaged trial once, and two readers each loading them would turn one broken document into
    # two issues and report a session two reads apart.
    checkpoint_result = checkpoint_view_service.get_checkpoint_view(
        root, trials=trials, layout=layout
    )
    checkpoint_view = checkpoint_result.data or {
        "input_checkpoint": None,
        "checkpoints": [],
        "resolutions": [],
        "gate_records": [],
    }
    record_issues.extend(checkpoint_result.issues)
    # The declarations are read for the names of their files alone. What is wrong with one of them is
    # `session show`'s and the report's to say.
    declared, _ = session_declarations._declarations_with_failures(layout)
    record_issues.extend(
        report_assembly._stored_bytes_issues(
            layout, evidence, report_assembly._declared_documents(declared)
        )
    )
    already_reported = _already_reported_locations(layout, tracked_objects)
    issues = [issue for issue in record_issues if issue.location not in already_reported]

    # What the reads above could not see: a reference that resolves to nothing, and a recorded
    # checkpoint whose evidence base has come into conflict since. The trials are projected here --
    # by the one caller that reads the projection -- so the back-reference diagnostic comes off the
    # summary that already resolves it rather than from a second walk.
    trial_view, _ = trial_records.trial_summaries(layout, trials=trials)
    issues.extend(
        _reference_issues(
            layout,
            trials=trials,
            trial_view=trial_view,
            checkpoint_view=checkpoint_view,
        )
    )
    issues.extend(_duplicate_outcome_issues(checkpoint_view))
    issues.extend(_conflict_after_record_issues(checkpoint_view))
    issues.extend(_status_unsupported_issues(checkpoint_view))
    issues.extend(_contradicted_issues(checkpoint_view))

    try:
        binding = bound_plan.verify_plan_binding(layout)
    except WorkbenchError as exc:  # pragma: no cover - verify_plan_binding collects its own
        # Kept although `verify_plan_binding` catches per artifact and cannot currently propagate:
        # the verbs above this module promise to return a `Result` and not to raise, and the three
        # lines that keep that true here are cheaper than the exit-3 traceback a future refusal
        # added one layer down would otherwise produce.
        binding = {"verified": False, "artifacts": {}}
        issues.append(exc.issue)
    issues.extend(bound_plan._unverified_issues(binding))

    return _RecordDiagnosis(issues=tuple(issues), evidence=tuple(evidence), plan_binding=binding)
