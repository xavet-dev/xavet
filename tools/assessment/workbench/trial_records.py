"""The trial-execution records of an assessment session, read back (split from
`trial_service.py`).

`trial_service` writes a trial; this module reads it, for that service and for every other module
that needs a trial. Each function takes a loaded layout and writes nothing. It stands below all the
services and imports none of them, so `evidence_service` and the session's views can import it.

**A view reports what survived.** :func:`load_trials_with_failures` and the :func:`trial_summaries`
built on it exist because `session show` -- and `evidence_service`'s view -- promise an assessor the
parts of a damaged session that could still be read, which is
`session_declarations._declarations_with_failures`' reason exactly: one broken record must not make
the whole session unreadable. There is deliberately no `trial-show` verb; `session show` carries
every trial, and a second read surface at another granularity would be two shapes to keep in
agreement.

**Nothing is trusted because the last write produced it.** :func:`load_trial` and
:func:`load_trials` are the only way a trial is read here, and they re-hash the object, re-validate
it against its schema, re-check `status` against
:data:`assessment_session.TRIAL_STATUS_VALUES` -- the closed membership the schema deliberately
cannot express, since no `schemas/*.json` document in this repo may declare an `enum` -- re-check
that `actions[].sequence` is still dense and 1-based, which no per-item schema constraint can see,
and re-check the record's `session_id` against the session that tracks it. On *every* read, exactly
as `load_participant_register` and `_read_declaration_document` do, and for their stated reason: a
record that reached disk by any route other than this workbench must be diagnosed rather than read.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from tools.assessment.workbench import assessment_session, session_manifest, storage
from tools.assessment.workbench.errors import WorkbenchError, validate_tree


def _read_trial_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked trial document, read content-addressed **and re-validated**, or a refusal.

    Read and checked exactly as :func:`participant_register.load_participant_register` and
    :func:`session_declarations._read_declaration_document` are, and for the reason they state:
    content addressing proves only that the bytes match the name they are filed under, so nothing
    here is trusted because the last write produced it. Root content is untrusted, and
    a `KeyError` or an `AttributeError` escaping this reader would reach the CLI as exit 3 -- "a
    genuine programming bug" -- for a file an assessor edited.

    Seven checks, in order:

    1. `storage.read_content_addressed_object` re-hashes the file against its own name, so an
       out-of-band edit is `content-hash-mismatch` rather than a trial quietly read as edited;
    2. the schema (`trial-invalid`), so a document that is not a trial record is refused before
       anything indexes `actions` or `status`;
    3. that `status` is a member of :data:`assessment_session.TRIAL_STATUS_VALUES`
       (`trial-invalid` again). The schema deliberately carries `status` as a plain string -- no
       `schemas/*.json` document in this repo may declare an `enum` -- so this is where the closed
       membership is enforced, and it is enforced on **every read** rather than only on the write
       that produced the object, because a record that reached disk by any other route must not be
       readable;
    4. that the document is filed under the slot its own `trial_id` names (`trial-invalid`), for
       the reason `_read_declaration_document` makes the same check: a record moved into another
       trial's slot would supersede a trial it is not;
    5. that `actions[].sequence` is dense and 1-based (`trial-invalid`). The schema carries
       `sequence` as a per-item `minimum: 1` because a per-item constraint cannot see its siblings,
       so density is the service's -- and a rule enforced only on the write that produced the
       object is a rule a hand-edited record escapes: a trial edited to `[1, 5]` would read clean
       and the next `trial-action` would append `3`, silently producing the non-dense array the
       schema's own description says this service maintains;
    6. that it belongs to this session (`trial-session-mismatch`), which content addressing cannot
       check by construction -- another session's trial hashes to its own name perfectly well,
       because it *is* a valid trial, of the wrong session;
    7. that it is the version the last operation to write it states (`trial-invalid`):
       `session_manifest._check_recorded`.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.TRIAL_RECORD_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="trial-invalid",
            message=(
                f"the trial-execution record {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    if document["status"] not in assessment_session.TRIAL_STATUS_VALUES:
        raise WorkbenchError(
            code="trial-invalid",
            message=(
                f"the trial-execution record {path} carries the status "
                f"{document['status']!r}, which is not one of "
                f"{sorted(assessment_session.TRIAL_STATUS_VALUES)!r}. The schema carries `status` "
                "as a plain string because no schema in this repository may declare an `enum`, so "
                "the closed membership is checked here -- on every read, not only on the write "
                "that produced the object"
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._trial_object_name(document["trial_id"])
    if expected != name:
        raise WorkbenchError(
            code="trial-invalid",
            message=(
                f"the trial-execution record {path} is tracked as {name!r}, but the trial "
                f"{document['trial_id']!r} is recorded under {expected!r}: a record filed in "
                "another trial's slot would supersede a trial it is not"
            ),
            location=f"objects.{name}",
        )

    sequences = [action["sequence"] for action in document["actions"]]
    if sequences != list(range(1, len(sequences) + 1)):
        raise WorkbenchError(
            code="trial-invalid",
            message=(
                f"the trial-execution record {path} carries the action sequence {sequences!r}, "
                f"which is not the dense 1-based {list(range(1, len(sequences) + 1))!r}. A "
                "per-item constraint cannot see its siblings, so the schema carries `sequence` as "
                "a bare `minimum: 1` and density is checked here -- on every read, not only on the "
                "write that produced the object, because the next action would otherwise be "
                "appended at a position this record already skips"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="trial-session-mismatch",
            message=(
                f"the trial-execution record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a trial that hashes to "
                "its own name is still another session's record, and this session would report an "
                "attempt nobody made in it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="trial-invalid")
    return document


def load_trial(layout: session_manifest.SessionLayout, trial_id: str) -> dict:
    """One trial-execution record of this session, by its `trial_id`.

    The single reader every trial verb and every trial view resolves through, so "what does this
    session say about this trial" has one answer. Takes a loaded layout rather than a root, like
    :func:`participant_register.load_participant_register` and `intake_service.load_profile`: its
    callers already hold one, loaded inside the lock they took, and a reader that re-loaded would be
    reading a session its caller has not locked.

    Raises :class:`WorkbenchError`: `trial-unknown` when this session tracks no such trial,
    `trial-invalid` and `trial-session-mismatch` per :func:`_read_trial_document`, plus whatever
    `path_for`/`storage` raise for an object that cannot be resolved or no longer hashes to its
    name.
    """
    if not session_manifest._tracks_trial(layout, trial_id):
        raise WorkbenchError(
            code="trial-unknown",
            message=(
                f"this session tracks no trial with the id {trial_id!r}. A trial is recorded by "
                "`session trial-start`, which mints the id every later verb names it by"
            ),
            location="trial_id",
        )
    return _read_trial_document(layout, assessment_session._trial_object_name(trial_id))


def load_trials_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every trial that could be read, and one refusal per trial that could not, a trial the session
    recorded and no longer tracks included.

    The collecting spelling underneath :func:`load_trials`, and the exact counterpart of
    `session_declarations._declarations_with_failures`, which exists for the reason that function
    states: a read **view** promises an assessor the parts of a damaged session that survived, so a
    session with three trials, one of whose objects was deleted out of band, has two intact trials
    to show and reporting the one failure *instead of* all three would hide them.

    Failures come back in tracked-object order, each naming the document it is about, and each one
    is whatever :func:`_read_trial_document` raised -- `trial-invalid`, `trial-session-mismatch`,
    `content-hash-mismatch`, `object-unreadable` (the slot the manifest still names, whose file is
    gone or unreadable) and `unknown-object` -- so the caller never has to guess which trial a
    refusal refers to, or invent a code for it. Not `missing-tracked-object`: that code is minted
    only by `session_inspection._tracked_object_issues`, which walks the tracked names rather than
    reading a document.
    """
    trials: list[dict] = []
    failures: list[WorkbenchError] = []
    for name in sorted(layout.objects):
        if not assessment_session._is_trial_object_name(name):
            continue
        try:
            trials.append(_read_trial_document(layout, name))
        except WorkbenchError as exc:
            failures.append(exc)
    failures.extend(
        session_manifest._lost_records(
            layout, assessment_session._is_trial_object_name, code="trial-invalid"
        )
    )
    return trials, failures


def load_trials(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every trial-execution record this session tracks, in tracked-object order.

    Each one read through :func:`_read_trial_document`, so the set is re-validated and
    session-checked exactly as one trial is: a reader over many documents that trusted them because
    it read them in bulk would be a second, weaker rule for the same content.

    Ordered by tracked-object name, which is `trial-` + the minted id -- an arbitrary but *stable*
    order, so two reads of an unchanged session report the same sequence. Trials carry `started_at`
    and a caller wanting chronology sorts by it; this reader does not impose one, because a
    timestamp read out of untrusted content is not an ordering key a reader may rely on.

    The **all-or-nothing** spelling, `load_declarations`' relation to
    `_declarations_with_failures` exactly. **Nothing in this milestone calls it**: every production
    path here reports a view, and a view goes through :func:`load_trials_with_failures` so a damaged
    session still shows the trials that survived. This is the surface a *resolver* takes -- M3A-2b's
    checkpoint reader, which resolves what a checkpoint is recorded against and for which a set
    silently omitting the one trial it needed would be worse than a refusal -- and it is declared
    and pinned by name now, in the milestone that mints the records.

    Raises :class:`WorkbenchError` on the first document it cannot read, naming that document.
    """
    trials, failures = load_trials_with_failures(layout)
    if failures:
        raise failures[0]
    return trials


def _cited_evidence_refs(trial: Mapping[str, Any]) -> list[str]:
    """Every `intake_id` one trial cites, trial-level and per action, de-duplicated in first-cited
    order.

    De-duplicated because an item cited from an action *and* from the record as a whole is one item
    of evidence and not two, and a count that said otherwise would overstate what the trial rests
    on. Order is the order the citations were recorded in, so two reads of an unchanged trial report
    the same sequence.
    """
    seen: list[str] = []
    for ref in list(trial["evidence_refs"]) + [
        ref for action in trial["actions"] for ref in action["evidence_refs"]
    ]:
        if ref not in seen:
            seen.append(ref)
    return seen


def _unknown_checkpoint_refs(
    layout: session_manifest.SessionLayout, trial: Mapping[str, Any]
) -> list[str]:
    """Every `checkpoint_refs` entry this session tracks no procedural checkpoint record for.

    A **diagnostic, never a raise** (M3A-2b, Task 12). `checkpoint_refs` is a system-maintained
    back-reference written in the same commit as the checkpoint it names, so an entry that resolves
    to nothing means the session was damaged out of band -- and a read view over a damaged session
    must still report what survived, which is `load_trials_with_failures`' rule applied to a
    *reference* rather than to a document. An assessor whose one tool refused to show them a session
    because something was wrong with it would have nothing left to look at.

    Asked of the manifest through `session_manifest._tracks_checkpoint`, for
    :func:`trial_service._check_evidence_refs`' layering reason: this module must not import
    `checkpoint_service`, the question is about a **name**, and `assessment_session` owns that name
    for both services. Names every unknown entry rather than only the first, again as that function
    does.
    """
    return [
        ref
        for ref in trial["checkpoint_refs"]
        if not session_manifest._tracks_checkpoint(layout, ref)
    ]


def _trial_summary(trial: Mapping[str, Any], *, layout: session_manifest.SessionLayout) -> dict:
    """One trial-execution record as the read views report it.

    Projected rather than handed over whole, for the reason `session show` reports a declaration by
    its facts rather than by its document: a summary is what an assessor reads to decide which
    record to look at, and a view that inlined every action and deviation would bury the twelve
    trials of a real session under their own contents.

    `review` is carried **as recorded** and no independence classification is derived beside it.
    Deriving one needs the frozen register and `resolve_attribution`, which refuses a reviewer the
    register does not hold -- and a read-only view that refused because a participant was removed
    out of band would be the one tool an assessor could not reach for when something is wrong. The
    classification is recorded by `trial-close`, which had the register in hand.

    `layout` is taken because the checkpoint back-reference is **resolved** here rather than
    reported raw: every `checkpoint_refs` entry is checked against the session's tracked objects and
    the ones that resolve to nothing are named in `unknown_checkpoint_refs`, a diagnostic beside the
    facts rather than a refusal -- see :func:`_unknown_checkpoint_refs`. Evidence citations get no
    such treatment here and deliberately: an intake is cited by operator argument and refused at
    the point of citation (`trial_service._check_evidence_refs`), while `checkpoint_refs` is
    system-maintained and a dangling entry there is damage rather than a mistyped id.
    """
    cited = _cited_evidence_refs(trial)
    return {
        "trial_id": trial["trial_id"],
        "test_case_ref": trial["test_case_ref"],
        "status": trial["status"],
        "performed_by": trial["performed_by"],
        "started_at": trial["started_at"],
        # Present and `None` on a trial still in progress, so the key that carries a closing time is
        # the same key on every trial rather than one that appears only on some of them.
        "closed_at": trial.get("closed_at"),
        "action_count": len(trial["actions"]),
        "deviation_count": len(trial["deviations"]),
        "evidence_count": len(cited),
        "evidence_refs": cited,
        # The back-reference `checkpoint_service.record_checkpoint` maintains, reported beside the
        # evidence citations and resolved: `unknown_checkpoint_refs` is present and empty on a
        # healthy trial, so the key that carries a dangling reference is the same key on every one
        # of them rather than one that appears only when something is wrong.
        "checkpoint_count": len(trial["checkpoint_refs"]),
        "checkpoint_refs": list(trial["checkpoint_refs"]),
        "unknown_checkpoint_refs": _unknown_checkpoint_refs(layout, trial),
        "review": None if trial.get("review") is None else dict(trial["review"]),
    }


def trial_summaries(
    layout: session_manifest.SessionLayout,
    *,
    trials: Optional[Sequence[Mapping[str, Any]]] = None,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every trial this session holds, summarized, beside one refusal per trial that could not be
    read.

    What `session show` reports its trials through, and what `session validate` reads the trial
    half of its evidence verdicts over. It returns the failures rather than raising for
    :func:`load_trials_with_failures`' stated reason: one broken record must not make the whole
    session unreadable.

    `trials` hands in documents the caller has **already** read, exactly as
    `evidence_service.evidence_summaries` takes them, and for that function's stated reason: a
    caller that needs both the summaries and the documents -- `session show` needs the documents to
    classify the evidence bound to them -- would otherwise read every trial twice and report one
    damaged document as two issues. The failures then belong to the caller's own read and none are
    returned here; `layout` is still taken so the call reads the same on both paths, and since
    M3A-2b's Task 12 it is *used* on both -- :func:`_trial_summary` resolves each trial's
    `checkpoint_refs` against the tracked objects, which is a manifest question and needs the
    layout even when the documents were handed in.
    """
    if trials is None:
        trials, failures = load_trials_with_failures(layout)
    else:
        failures = []
    return [_trial_summary(trial, layout=layout) for trial in trials], failures
