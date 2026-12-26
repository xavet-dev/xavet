"""The procedural checkpoint: what one control point of one trial came to (M3A-2b).

`session_service.py` takes a session from `new` to `open`; `trial_service.py` records what an open
session's operator *did*; `evidence_service.py` records what the session **holds**; the four
checkpoint services record what any of it **means for the assessment**, one record kind each:
`input_checkpoint_service`, this module, `resolution_service` and `gate_service`. Every public
function of theirs keeps the package's service contract unchanged: it takes a `root`, returns a
:class:`~tools.assessment.workbench.errors.Result` and **does not raise**, so the CLI handler above
it makes one call and returns what it returned. The vocabulary accessors, which build the parser's
choices, are the exception: they take nothing and return a closed set.

**A conflict is never passed by assertion** (Task 9). :func:`record_checkpoint` *derives* the
conflict answer over exactly the intakes it cites, for its one `claim_type`, through
`admissibility.precedence_with_resolutions` -- the one resolution-aware spelling the read views also
call, so the recording verb and the view of what it recorded cannot disagree about what stands.
Nothing about a conflict is supplied by the caller. Which status that answer supports is the rule of
:func:`checkpoint_rules._status_support_issues`. A correction is a **new** record carrying
`supersedes` and citing the resolution, never an edit: the whole chain is one control-point outcome
under correction, and evidence bound to any `chk-` id in it binds to the record being written.

**The import direction is downward and acyclic.** The four services read the records through
`checkpoint_records`, and this one and `resolution_service` judge them through `checkpoint_rules`.
They do not import each other, nor `checkpoint_view_service`, which shows what all four recorded.
They import none of the session services either, because `session_view_service`,
`session_diagnostics` and `session_close_service` must stay free to import what is here, so that
`session show`, `session validate` and `session close` can report and judge the checkpoints a
session holds. Note the direction the naming helpers run: `_checkpoint_object_name` and
`_tracks_checkpoint` live at the bottom of the stack in `assessment_session` and `session_manifest`,
beside the trial's and the intake's, which is what lets `evidence_service` existence-check a
`checkpoint_ref` without importing this module.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import (
    admissibility,
    catalog_loader,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_rules,
    commit,
    lock,
    participant_register,
    session_commit,
    session_comparisons,
    session_manifest,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    validate_tree,
)

#: The role a **procedural** checkpoint's `checkpoint.performed_by` must hold. The same member
#: `trial_service` holds a trial to and `input_checkpoint_service` an input checkpoint, and the same
#: rule rather than a third one: recording what one control point of one test case did is an operator
#: observation exactly as an action and an observed final state are, which is the act
#: `participant_role` defines `operator` by. The record's own `recorded_by` is held to **no**
#: role -- see `participant_register.resolve_attribution`, which states one rule per act something
#: other than a plan names a role for, and none for who ran the recording act.
CHECKPOINT_PERFORMER_ROLE = trial_service.TRIAL_PERFORMER_ROLE


def checkpoint_statuses() -> tuple[str, ...]:
    """The closed set of recorded control-point outcomes, read from `catalog/vocabulary.yaml`.

    M1's frozen `test_status`, which `operator-checkpoint.schema.json` `$ref`s for the `status` this
    module embeds -- so `session checkpoint`'s `--status` choices come from the catalog and never
    from a tuple written out beside it. :data:`checkpoint_rules.CHECKPOINT_PASS_STATUS` and
    :data:`checkpoint_rules.CHECKPOINT_BLOCKED_STATUS` are *not* a second spelling of this set: they
    are the two members that module has **rules** about, and a test holds both inside what this
    offers.

    A function, lazy, for :func:`input_checkpoint_service.input_checkpoint_states`' reason.
    """
    return assessment_session._vocabulary_terms("test_status")


def claim_types() -> tuple[str, ...]:
    """The closed set of claim types, read from `catalog/vocabulary.yaml`.

    What a checkpoint's cited evidence is offered as evidence *of*, and the first argument of
    `admissibility.precedence` -- precedence is claim-relative, so there is no ranking without one.
    `checkpoint-record.schema.json` `$ref`s the same term, and `session checkpoint`'s `--claim-type`
    choices come from here. A function, lazy, for
    :func:`input_checkpoint_service.input_checkpoint_states`' reason.
    """
    return assessment_session._vocabulary_terms("claim_type")


def _operator_checkpoint(
    *,
    checkpoint_id: str,
    test_case_ref: str,
    status: str,
    performed_by: str,
    timestamp: str,
    evidence_refs: Sequence[str],
    review: Optional[Mapping[str, Any]],
    note: Optional[str],
) -> dict:
    """M1's frozen `operator-checkpoint`, assembled whole.

    Assembled and validated **before** it is wrapped -- the separation `gates.to_observation` keeps,
    and the reason for it here: a wrapper that validated while the document inside it did not would
    be a record whose frozen half nobody checked. `checkpoint_id` is the wrapper's own minted id,
    because one recorded act has one identifier and two would mean a later citation naming whichever
    half was nearest. `evidence_refs` is written into this half as well as into the wrapper's
    authoritative one, so a consumer of the embedded frozen shape alone is not lied to.
    """
    checkpoint: dict[str, Any] = {
        "checkpoint_id": checkpoint_id,
        "test_case_ref": test_case_ref,
        "status": status,
        "performed_by": performed_by,
        "timestamp": timestamp,
        "evidence_refs": list(evidence_refs),
    }
    if review is not None:
        checkpoint["review"] = dict(review)
    if note is not None:
        checkpoint["notes"] = note
    return checkpoint


@dataclass(frozen=True)
class _CheckpointClaim:
    """What the caller of :func:`record_checkpoint` states, every citation list de-duplicated.

    The fields are that verb's own arguments. `actor` is not one of them: it is about the command
    that was run, and only the audit trail records it.
    """

    trial_ref: str
    control_point_index: int
    status: str
    claim_type: str
    performed_by: str
    recorded_by: str
    evidence_refs: tuple[str, ...]
    resolution_refs: tuple[str, ...]
    subject_artifact_digest: Optional[str]
    reviewed_by: Optional[str]
    execution_independent: Optional[bool]
    supersedes: Optional[str]
    note: Optional[str]


@dataclass(frozen=True)
class _PreparedCheckpoint:
    """What a claim came to before any rule about its status was asked.

    `checkpoint` is the embedded frozen document, already validated; `items` and `verdict` are the
    cited evidence and the precedence derived over it. `independence` is `None` when no review was
    given.
    """

    trial: Mapping[str, Any]
    control_point: str
    record_id: str
    recorded_at: str
    checkpoint: Mapping[str, Any]
    independence: Optional[Any]
    resolutions: Sequence[Mapping[str, Any]]
    items: Sequence[admissibility.EvidenceItem]
    verdict: admissibility.Precedence


def _claim_refusal(claim: _CheckpointClaim) -> Optional[Issue]:
    """Why the claim type or the subject digest is not one at all, else `None`."""
    if claim.claim_type not in admissibility.CLAIM_TYPES:
        # Checked here rather than left to the schema boundary below, because `precedence`
        # raises `ValueError` for a claim type outside the vocabulary -- a caller argument,
        # by its own account -- and that would cross this verb's `except WorkbenchError` and
        # reach the CLI as exit 3 for what is an ordinary mistyped flag.
        return assessment_session._issue(
            "checkpoint-invalid",
            f"{claim.claim_type!r} is not one of the claim types evidence precedence is "
            f"defined over ({sorted(admissibility.CLAIM_TYPES)!r}). A checkpoint states "
            "one claim type, because precedence is claim-relative and there is no "
            "ordering of unlike evidence without one.",
            location="claim_type",
        )

    # And the second caller argument later rules read as a fact rather than as text. Both
    # shape checks stand here, together and ahead of every question about what this session
    # holds, because that is the order the refusals have to come in to mean anything: a
    # `claim_type` outside the vocabulary and a `subject_artifact_digest` that is not a
    # digest are mistakes in what was typed, and no ruling about the session's records can
    # be made about either.
    return checkpoint_records._subject_digest_refusal(claim.subject_artifact_digest)


def _citations(
    layout: session_manifest.SessionLayout, claim: _CheckpointClaim
) -> Union[tuple[tuple[str, ...], list[dict]], Issue]:
    """The `supersedes` chain and the cited resolutions, or why the claim may not cite what it does.

    A record this session does not track, or cannot read, is raised by the reader that owns it.
    """
    chain = checkpoint_records._supersedes_chain(layout, claim.supersedes)
    correction = checkpoint_rules._correction_issue(
        layout,
        trial_ref=claim.trial_ref,
        control_point_index=claim.control_point_index,
        supersedes=claim.supersedes,
    )
    if correction is not None:
        return correction

    trial_service._check_evidence_refs(layout, claim.evidence_refs)
    resolutions = [checkpoint_records.load_resolution(layout, ref) for ref in claim.resolution_refs]
    # The two resolution-binding rules, asked through one helper for
    # `checkpoint_rules._status_refusal`'s reason: this verb's refusals are named functions
    # returning `Optional[Issue]`, so a rule the read views also apply is stated once and read
    # once.
    binding = checkpoint_rules._resolution_binding_refusal(
        layout,
        chain=chain,
        resolution_refs=claim.resolution_refs,
        resolutions=resolutions,
        subject_artifact_digest=claim.subject_artifact_digest,
    )
    if binding is not None:
        return binding
    return chain, resolutions


def _embedded_refusal(checkpoint: Mapping[str, Any]) -> Optional[Issue]:
    """Why `checkpoint` is not a document of M1's frozen `operator-checkpoint` schema, else `None`."""
    embedded = validate_tree(
        checkpoint,
        assessment_session.OPERATOR_CHECKPOINT_SCHEMA_NAME,
        source_label="<operator checkpoint>",
    )
    if embedded.ok:
        return None
    # Validated **before** it is wrapped: a wrapper that validates cannot then hide an
    # embedded document that does not, and this is where a `status` outside M1's frozen
    # `test_status` is refused -- by the frozen document's own schema, not by a second
    # membership test here.
    return assessment_session._issue(
        "checkpoint-invalid",
        "refusing to record an operator checkpoint that is not valid against M1's "
        "frozen operator-checkpoint.schema.json: " + embedded.format_report(),
        location="checkpoint",
    )


def _prepared_checkpoint(
    layout: session_manifest.SessionLayout, claim: _CheckpointClaim
) -> Union[_PreparedCheckpoint, Issue]:
    """Everything :func:`record_checkpoint` asks before the rules about a status, and its answers.

    Returns the first refusal as an issue, or raises it where the function that owns the question
    raises. Neither carries a precedence: none is derived until every one of these is answered.
    """
    # `record_action`'s order over this verb's own questions: what is being answered (the
    # trial and the control point the bound plan declares), what it replaces (the superseded
    # record and its chain), what it cites (the evidence and the resolutions), and by whom
    # (the register) -- all of it before the first write, so every refusal leaves the store
    # untouched.
    trial = trial_records.load_trial(layout, claim.trial_ref)
    control_point = checkpoint_rules._control_point(layout, trial, claim.control_point_index)

    malformed = _claim_refusal(claim)
    if malformed is not None:
        return malformed

    citations = _citations(layout, claim)
    if isinstance(citations, Issue):
        return citations
    chain, resolutions = citations

    review = trial_service._review_pair(claim.reviewed_by, claim.execution_independent)

    register = participant_register.load_participant_register(layout)
    attribution = participant_register.resolve_attribution(
        register,
        performed_by=claim.performed_by,
        review=review,
        required_role=CHECKPOINT_PERFORMER_ROLE,
    )
    # The recorder is resolved too -- an unattributable recording act is not recordable --
    # but held to no role: see `resolve_attribution`'s policy, which states one rule per act
    # something other than a plan names a role for, and none for this one.
    participant_register.resolve_attribution(register, performed_by=claim.recorded_by)

    record_id = assessment_session.CHECKPOINT_ID_PREFIX + uuid.uuid4().hex
    recorded_at = commit._now_utc_iso()

    checkpoint = _operator_checkpoint(
        checkpoint_id=record_id,
        test_case_ref=trial["test_case_ref"],
        status=claim.status,
        performed_by=claim.performed_by,
        timestamp=recorded_at,
        evidence_refs=claim.evidence_refs,
        review=review,
        note=claim.note,
    )
    embedded = _embedded_refusal(checkpoint)
    if embedded is not None:
        return embedded

    # Derived over exactly the cited items, for this one claim, with this record's own id
    # and its whole supersedes chain as the checkpoint binding dimension.
    items = checkpoint_rules._cited_items(
        layout,
        evidence_refs=claim.evidence_refs,
        register=register,
        trials=trial_records.load_trials(layout),
        trial_ref=claim.trial_ref,
        checkpoint_refs=(record_id,) + chain,
    )
    verdict = admissibility.precedence_with_resolutions(
        claim_type=claim.claim_type, items=items, resolutions=resolutions
    )
    return _PreparedCheckpoint(
        trial=trial,
        control_point=control_point,
        record_id=record_id,
        recorded_at=recorded_at,
        checkpoint=checkpoint,
        independence=attribution.independence,
        resolutions=resolutions,
        items=items,
        verdict=verdict,
    )


def _contradiction_refusal(
    layout: session_manifest.SessionLayout, trial: Mapping[str, Any], claim: _CheckpointClaim
) -> Optional[Issue]:
    """Why the trial's current comparison does not let this claim pass the artifact, else `None`."""
    if not checkpoint_rules._passes_the_artifact(claim.status, claim.claim_type):
        return None
    comparison = session_comparisons.current_comparisons(layout).get(claim.trial_ref)
    if comparison is None:
        return None
    contradiction = checkpoint_rules._comparison_contradiction(
        comparison,
        test_case=trial_service._test_case_by_ref(layout, trial["test_case_ref"]),
        mapping=catalog_loader.load_finding_mapping(),
    )
    if contradiction is None:
        return None
    return assessment_session._issue(
        contradiction.code,
        f"refusing to record {claim.status!r}: {contradiction.message}",
        location=contradiction.location,
    )


def _checkpoint_record(
    layout: session_manifest.SessionLayout, claim: _CheckpointClaim, prepared: _PreparedCheckpoint
) -> dict[str, Any]:
    """The record as it is stored: the frozen document and the session bindings beside it."""
    record: dict[str, Any] = {
        "checkpoint_record_id": prepared.record_id,
        # The session this record belongs to, so a record copied whole into another session
        # is refused on the read rather than resolving there.
        "session_id": layout.session_id,
        "checkpoint": prepared.checkpoint,
        "trial_ref": claim.trial_ref,
        "control_point_index": claim.control_point_index,
        "control_point": prepared.control_point,
        "claim_type": claim.claim_type,
        "evidence_refs": list(claim.evidence_refs),
        "resolution_refs": list(claim.resolution_refs),
        "recorded_by": claim.recorded_by,
        "recorded_at": prepared.recorded_at,
    }
    if claim.subject_artifact_digest is not None:
        record["subject_artifact_digest"] = claim.subject_artifact_digest
    if claim.supersedes is not None:
        record["supersedes"] = claim.supersedes
    return record


def _operation_detail(
    claim: _CheckpointClaim,
    *,
    record: Mapping[str, Any],
    trial: Mapping[str, Any],
    updated_trial: Mapping[str, Any],
) -> dict[str, Any]:
    """What the audit entry says: the claim, and the hashes of both documents the commit writes."""
    return {
        "checkpoint_record_id": record["checkpoint_record_id"],
        "trial_ref": claim.trial_ref,
        "control_point_index": claim.control_point_index,
        "status": claim.status,
        "claim_type": claim.claim_type,
        "performed_by": claim.performed_by,
        "recorded_by": claim.recorded_by,
        "evidence_refs": list(claim.evidence_refs),
        "resolution_refs": list(claim.resolution_refs),
        "supersedes": claim.supersedes,
        "trial_content_hash_before": storage.content_digest(trial),
        "trial_content_hash_after": storage.content_digest(updated_trial),
        "content_hash": storage.content_digest(record),
    }


def _recorded_data(
    claim: _CheckpointClaim,
    prepared: _PreparedCheckpoint,
    *,
    derived: Mapping[str, Any],
    detail: Mapping[str, Any],
    committed: Mapping[str, Any],
) -> dict[str, Any]:
    """What :func:`record_checkpoint` reports of the record that `committed` tracks."""
    checkpoint_object = assessment_session._checkpoint_object_name(prepared.record_id)
    review = prepared.checkpoint.get("review")
    return {
        "session": committed["session"],
        "checkpoint_record_id": prepared.record_id,
        "trial_ref": claim.trial_ref,
        "control_point_index": claim.control_point_index,
        "control_point": prepared.control_point,
        "status": claim.status,
        "claim_type": claim.claim_type,
        "performed_by": claim.performed_by,
        "recorded_by": claim.recorded_by,
        "evidence_refs": list(claim.evidence_refs),
        "resolution_refs": list(claim.resolution_refs),
        "supersedes": claim.supersedes,
        # The pair as recorded and the classification derived from it -- `None` for both
        # when no review was given, because the absence of a review is not a review that
        # failed and the report has to be able to tell those apart.
        "review": None if review is None else dict(review),
        "independence": trial_service._independence_data(prepared.independence),
        # The derived answer, reported and **stored nowhere**: the next read derives it
        # again, from whatever is true then.
        **derived,
        "object": checkpoint_object,
        "path": committed["objects"][checkpoint_object],
        "content_hash": detail["content_hash"],
        "trial_content_hash": detail["trial_content_hash_after"],
    }


def _commit_checkpoint(
    root: Path,
    layout: session_manifest.SessionLayout,
    claim: _CheckpointClaim,
    prepared: _PreparedCheckpoint,
    *,
    derived: Mapping[str, Any],
    actor: str,
) -> Result:
    """Write the record and the trial that names it, in one commit, and report what was recorded.

    `derived` is the precedence of `prepared` as plain data: what a success reports, and what a
    record that is not schema-valid is refused with. Called inside the caller's lock and its
    `except WorkbenchError`.
    """
    record = _checkpoint_record(layout, claim, prepared)

    # The trial's back-reference, maintained by the service and written in **this** commit:
    # a back-reference committed separately from the record it points at is a state where
    # one of the two exists alone. `append_checkpoint_ref` re-validates the mutated trial
    # before handing it back, and both of its content hashes go into the audit `detail`
    # below -- the three disciplines that hold the one carve-out writing a `closed` trial.
    updated_trial = trial_service.append_checkpoint_ref(layout, claim.trial_ref, prepared.record_id)

    detail = _operation_detail(
        claim, record=record, trial=prepared.trial, updated_trial=updated_trial
    )
    operation = commit.prepare_operation(
        operation_type=assessment_session.CHECKPOINT_RECORDED_OPERATION_TYPE,
        actor=actor,
        detail=detail,
    )

    invalid = checkpoint_records._schema_refusal(
        "checkpoint",
        record,
        "refusing to record a checkpoint that is not schema-valid: ",
    )
    if invalid is not None:
        return Result.failure(invalid, data=derived)

    result = session_commit.commit_documents(
        root,
        layout=layout,
        operation=operation,
        documents={
            assessment_session._checkpoint_object_name(prepared.record_id): (
                assessment_session.CHECKPOINTS_CATEGORY,
                record,
            ),
            assessment_session._trial_object_name(claim.trial_ref): (
                assessment_session.TRIALS_CATEGORY,
                updated_trial,
            ),
        },
    )
    if not result.ok:
        return result

    return Result.success(
        _recorded_data(claim, prepared, derived=derived, detail=detail, committed=result.data)
    )


def record_checkpoint(
    root: Union[str, Path],
    *,
    trial_ref: str,
    control_point_index: int,
    status: str,
    claim_type: str,
    performed_by: str,
    recorded_by: str,
    actor: str,
    evidence_refs: Sequence[str] = (),
    resolution_refs: Sequence[str] = (),
    subject_artifact_digest: Optional[str] = None,
    reviewed_by: Optional[str] = None,
    execution_independent: Optional[bool] = None,
    supersedes: Optional[str] = None,
    note: Optional[str] = None,
) -> Result:
    """Record what one control point of one test case of one trial actually did.

    Writes one checkpoint record -- M1's frozen `operator-checkpoint` carried whole under
    `checkpoint`, with the session bindings the frozen shape has nowhere to hold beside it -- and, in
    the **same commit**, appends the minted `chk-` id to the cited trial's `checkpoint_refs`. One
    test case yields one record per control point rather than one per case, because a control point
    is what a procedure exists to exercise; the control point is identified by its **index** into the
    bound test case's `control_points`, and its text is copied into the record verbatim so the record
    is readable without resolving the plan binding.

    **The conflict answer is derived, never accepted.** Over exactly the *cited* intakes, for this
    record's one `claim_type`, through `admissibility.precedence_with_resolutions` -- the one
    resolution-aware spelling the read views also call, so the recording verb and the view of what it
    recorded cannot disagree about what stands. Each item is classified with **this checkpoint's**
    trial rather than with whichever trial the item itself names (`checkpoint_rules._cited_items`,
    corrected 2026-09-05 in review round 5), and through `evidence_service._derive_admissibility`
    rather than a second implementation. Nothing about a conflict comes from the caller. Four rules
    follow, and they are the whole of the roadmap's *"unresolved conflicts are recorded explicitly
    and can leave the dependent checkpoint `Blocked`, never passed by assertion"*:

    1. **`Pass` is refused while any pair stands** (`checkpoint-conflict-unresolved`), and the
       refusal names the pairs. A covering `subject-mismatch` resolution -- cited by
       `resolution_refs` -- removes its pair and names the winner, which is what lets the re-record
       reach `Pass`; an `unresolvable` one covers nothing, because it confirms the conflict rather
       than settling it.
    2. **`Pass` further requires a governing item** (`checkpoint-ungoverned`): among the cited
       admissible evidence, `precedence` must yield one entry that governs this claim type. A pass no
       admissible evidence governs is a pass by assertion with extra steps.
    3. **A checkpoint citing an `unresolvable` resolution may only be `Blocked`**
       (`checkpoint-blocked-by-resolution`). That rule is about a *status* and applies to `Fail` and
       `N/A` too, where no conflict rule ever runs.
    4. **`Pass` may not rest on evidence about another state of the artifact**
       (`checkpoint-subject-mismatch`): when this record declares a `subject_artifact_digest` and
       the governing item binds a *different* one, the pass would carry a check of one artifact onto
       a claim about another. A single item cannot conflict with itself, so rule 1 could never
       catch it. The declared digest is held to the record schema's own `sha256:` shape *before*
       any of this (`checkpoint-invalid` at `subject_artifact_digest`,
       :func:`checkpoint_records._subject_digest_refusal`): a value that is not a digest is not a
       claim about other bytes, and reporting it as one would name the wrong thing to fix.

    And a fifth, about the trial rather than the cited evidence (M3C): **a `Pass` for
    `artifact-correctness` is refused while the trial's current comparison holds a finding against
    the artifact** (`checkpoint-contradicts-comparison`), cited or not. A `Pass` recorded before the
    comparison stands and is flagged on the read (`contradicted_after_record`).

    `Fail`, `Blocked` and `N/A` carry none of rules 1, 2 and 4: a conflict, an evidence gap or a
    claim about another state does not stop an assessor recording what they observed, it stops them
    recording a pass.

    **The same four rules are re-applied on every read** -- one predicate,
    :func:`checkpoint_rules._status_support_issues`, which this verb refuses on and
    `get_checkpoint_view` re-asks over the evidence base as it stands then, so `session validate`
    and `session close` cannot hold a recorded `Pass` to less than this verb did.

    **A correction is a new record.** `supersedes` names the earlier record for the same control
    point -- typically the `Blocked` one made before a conflict was resolved -- and both stay tracked
    and on disk, because an earlier audit entry names the bytes of the one superseded. The whole
    chain is treated as **one** control-point outcome under correction: evidence bound to any `chk-`
    id in it binds to this record, so a re-record does not exclude the evidence collected against the
    id it supersedes.

    **One control point, one current outcome**, and that is enforced rather than assumed
    (:func:`checkpoint_rules._correction_issue`): `supersedes` must name a record for *this* trial
    and control point (`checkpoint-invalid`), and a control point a current record already answers
    may only be re-answered by superseding that record (`checkpoint-exists`, naming it). Both are
    the same rule from two sides -- a superseded record no longer answers, so a `supersedes`
    pointing anywhere else silently erases one answer or leaves two standing.

    **A cited resolution binds where the evidence binds.** `resolution_refs` may name only
    resolutions recorded against this record's own `supersedes` chain
    (`resolution-checkpoint-mismatch`): a `subject-mismatch` ruling is verified against **one**
    checkpoint's `subject_artifact_digest`, and citing it from a checkpoint whose claim is about a
    different state would transplant that verification onto a record nothing re-checked. See
    :func:`checkpoint_rules._bound_resolutions`.

    `performed_by` is the **operator** who performed the check, resolved against the frozen register
    and held to the `operator` role (recording a control-point outcome is an operator observation
    exactly as an action and an observed final state are). `recorded_by` is who is answerable for the
    recording act and is resolved with **no** role requirement -- nothing states one, and the
    register is frozen, so a rule guessed here could never be relaxed. `actor` is who ran the command
    and is what the audit trail records. Three facts, three fields.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `trial-unknown`,
    `trial-invalid`, `trial-session-mismatch`, `plan-binding-unreachable`, `plan-binding-drift`,
    `control-point-unknown`, `checkpoint-unknown` (an untracked `supersedes`), `checkpoint-invalid`,
    `checkpoint-session-mismatch`, `checkpoint-exists`, `evidence-unknown`, `evidence-invalid`,
    `evidence-session-mismatch`, `resolution-unknown`, `resolution-invalid`,
    `resolution-session-mismatch`, `resolution-checkpoint-mismatch`, `resolution-subject-mismatch`,
    `review-incomplete`,
    `participant-unknown`, `role-not-held`,
    `checkpoint-conflict-unresolved`, `checkpoint-ungoverned`, `checkpoint-blocked-by-resolution`,
    `checkpoint-subject-mismatch`, `checkpoint-contradicts-comparison`, `comparison-record-invalid`,
    `comparison-session-mismatch`,
    and whatever the commit protocol refuses with. Commits with the session's status unchanged:
    recording does not move a session's lifecycle, and `open` is where it already is.

    No `--confirm`: a recorded outcome is correctable by supersession, exactly as an intake is, and
    the consequential act this session builds towards is `session close`.
    """
    root = Path(root)
    claim = _CheckpointClaim(
        trial_ref=trial_ref,
        control_point_index=control_point_index,
        status=status,
        claim_type=claim_type,
        performed_by=performed_by,
        recorded_by=recorded_by,
        evidence_refs=checkpoint_records._cited(evidence_refs),
        resolution_refs=checkpoint_records._cited(resolution_refs),
        subject_artifact_digest=subject_artifact_digest,
        reviewed_by=reviewed_by,
        execution_independent=execution_independent,
        supersedes=supersedes,
        note=note,
    )

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(layout, "recording a checkpoint")
            if not_open is not None:
                return Result.failure(not_open)

            prepared = _prepared_checkpoint(layout, claim)
            if isinstance(prepared, Issue):
                return Result.failure(prepared)
            derived = checkpoint_rules._precedence_data(prepared.verdict)

            refusal = checkpoint_rules._status_refusal(
                status=status,
                claim_type=claim_type,
                verdict=prepared.verdict,
                items=prepared.items,
                resolutions=prepared.resolutions,
                subject_artifact_digest=subject_artifact_digest,
            )
            if refusal is None:
                refusal = _contradiction_refusal(layout, prepared.trial, claim)
            if refusal is not None:
                return Result.failure(refusal, data=derived)

            return _commit_checkpoint(root, layout, claim, prepared, derived=derived, actor=actor)
    except WorkbenchError as exc:
        return exc.as_result()
