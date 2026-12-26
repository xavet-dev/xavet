"""The G0-G5 execution records: one gate determination made in a session (M3A-2b).

**A gate's effect is looked up, never supplied.** :func:`record_gate` is the caller
`gates.evaluate_gate` and `gates.to_observation` have waited for since M1 -- until this milestone
neither had one anywhere in the repository. The caller states the observed factual basis (which
gate, whether it triggered, over what scope, and why); `catalog/gates.yaml` states the effect, and
there is no argument through which a caller could supply one. `G0` dispatches to
`gates.evaluate_g0_executed` and `G1`-`G5` to `gates.evaluate_gate`, which refuses `G0` by Decision
#5; `determination_basis` is `executed` on every record this module writes, asserted from what those
constructors emitted rather than accepted from anybody. A `GateEvaluationError` -- an empty reason, a
scope entry with no `use_case_id`, G4 triggered with no dependent test refs -- is translated into a
`gate-invalid` refusal carrying the raised message, because a caller error is a refusal and never a
traceback.

What the four checkpoint services share, the service contract and the import direction, is stated in
`checkpoint_service`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import gates
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    commit,
    lock,
    participant_register,
    session_commit,
    session_manifest,
    storage,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree


def gate_ids() -> tuple[str, ...]:
    """The closed set of gate identifiers G0-G5, read from `catalog/vocabulary.yaml`.

    `session gate-record`'s `--gate` choices. The *effect* of a gate is `catalog/gates.yaml`'s and
    is looked up by `gates.py` rather than offered here -- what this answers is only which gates
    exist, which is the vocabulary's question and the one `gate-observation.schema.json` `$ref`s.
    A function, lazy, for :func:`input_checkpoint_service.input_checkpoint_states`' reason.
    """
    return assessment_session._vocabulary_terms("gate_id")


def _gate_decision(
    *,
    gate_id: str,
    triggered: bool,
    affected_scope: Any,
    reason: str,
    dependent_test_refs: Any,
) -> gates.GateDecision:
    """The pure `GateDecision`, from the one constructor this `gate_id` has.

    `G0` goes to `gates.evaluate_g0_executed` and everything else to `gates.evaluate_gate`, which
    refuses `G0` by Decision #5 -- the declared/executed split for G0 is a stated decision whose
    visibility in the code is the point of it, so the dispatch is spelled out here rather than
    hidden behind one call. An unrecognized `gate_id` reaches `evaluate_gate` and is refused there,
    by the catalog, rather than by a membership test this module would have to keep in step with
    `gates.yaml`.

    **The two list arguments are shape-checked here, before `gates.py` walks them.** Everything
    else on this path treats its input as untrusted and answers with a refusal; these two were the
    exception -- `affected_scope` that is not iterable at all raises `TypeError` inside
    `_executed_decision`'s `enumerate`, and a `dependent_test_refs` entry that is not a string
    raises `AttributeError` on its `.strip()`, and neither is a `GateEvaluationError`, so both
    escape the translation below and reach the CLI as exit 3 -- "a genuine programming bug" -- for
    what is an ordinary caller mistake. The check is spelled here rather than in `gates.py` because
    `evaluate_gate` is M1's, and widening what it refuses would change a frozen function's answer
    for inputs it accepts today; this is the service boundary, which is where untrusted arguments
    are already refused. It is raised as a `GateEvaluationError` so the one translation below
    reports it, under the one code a rejected factual basis already has.

    Raises :class:`gates.GateEvaluationError`, which :func:`_gate_observation` translates.
    """
    if not isinstance(affected_scope, (list, tuple)) or any(
        not isinstance(entry, Mapping) for entry in affected_scope
    ):
        raise gates.GateEvaluationError(
            f"{gate_id}: affected_scope must be a list of scope entries, each an object carrying a "
            f"non-empty use_case_id, and this one is {affected_scope!r}"
        )
    if dependent_test_refs is not None and (
        not isinstance(dependent_test_refs, (list, tuple))
        or any(not isinstance(ref, str) for ref in dependent_test_refs)
    ):
        raise gates.GateEvaluationError(
            f"{gate_id}: dependent_test_refs must be a list of test-case references, and this one "
            f"is {dependent_test_refs!r}"
        )

    if gate_id == "G0":
        return gates.evaluate_g0_executed(
            triggered=triggered,
            affected_scope=affected_scope,
            reason=reason,
            dependent_test_refs=dependent_test_refs,
        )
    return gates.evaluate_gate(
        gate_id,
        triggered=triggered,
        affected_scope=affected_scope,
        reason=reason,
        dependent_test_refs=dependent_test_refs,
    )


def _gate_observation(
    *,
    gate_id: str,
    triggered: bool,
    affected_scope: Any,
    reason: str,
    dependent_test_refs: Any,
    evidence_refs: Sequence[str],
    performed_by: str,
    recorded_at: str,
    review: Optional[Mapping[str, Any]],
) -> Union[dict[str, Any], Issue]:
    """M1's frozen `gate-observation` of one determination, validated, or why there is none."""
    try:
        decision = _gate_decision(
            gate_id=gate_id,
            triggered=triggered,
            affected_scope=affected_scope,
            reason=reason,
            dependent_test_refs=dependent_test_refs,
        )
        observation = gates.to_observation(
            decision,
            performed_by=performed_by,
            timestamp=recorded_at,
            evidence_refs=list(evidence_refs),
            review=None if review is None else dict(review),
        )
    except gates.GateEvaluationError as exc:
        # Translated rather than propagated: `gates.py` states one factual-basis rule per
        # message, and a caller who stated an unusable basis is owed the sentence that says
        # which -- not a traceback, and not a code of this service's own invention.
        return assessment_session._issue(
            "gate-invalid",
            "refusing to record a gate determination the gate rules do not accept: " + str(exc),
            location="gate_id",
        )

    # Checked, never accepted. Both constructors above hard-code `executed`, and this
    # record kind is the G0-G5 *execution* records; a `declared` basis reaching here would
    # mean `gates.py` had changed under this service rather than that a caller asked for
    # one. Raised rather than `assert`ed for
    # `resolution_service._subject_mismatch_governing`'s reason: a bare assertion vanishes
    # under `python -O`, and the deployed instrument would then commit the record this guard
    # exists to stop.
    if observation["determination_basis"] != "executed":
        raise WorkbenchError(
            code="gate-invalid",
            message=(
                "gates.py produced a determination_basis of "
                f"{observation['determination_basis']!r}: the two executed-basis "
                "constructors are the only producers this service calls"
            ),
            location="gate_id",
        )

    embedded = validate_tree(
        observation,
        assessment_session.GATE_OBSERVATION_SCHEMA_NAME,
        source_label="<gate observation>",
    )
    if embedded.ok:
        return observation
    # Validated **before** it is wrapped, for `checkpoint_service._operator_checkpoint`'s
    # reason: a wrapper that validates cannot then hide an embedded frozen document that does not.
    # `gates.py` checks each scope entry for a non-empty `use_case_id`; the closed
    # membership of `layer` and `operation` is this schema's, through the vocabulary it
    # `$ref`s, and this is where a scope entry outside it is refused.
    return assessment_session._issue(
        "gate-record-invalid",
        "refusing to record a gate observation that is not valid against M1's "
        "frozen gate-observation.schema.json: " + embedded.format_report(),
        location="observation",
    )


def _recorded_data(
    record: Mapping[str, Any],
    *,
    independence: Optional[Any],
    content_hash: str,
    committed: Mapping[str, Any],
) -> dict[str, Any]:
    """What :func:`record_gate` reports of the `record` that `committed` tracks."""
    gate_object = assessment_session._gate_record_object_name(record["gate_record_id"])
    observation = record["observation"]
    review = observation.get("review")
    return {
        "session": committed["session"],
        "gate_record_id": record["gate_record_id"],
        "gate_id": observation["gate_id"],
        "triggered": observation["triggered"],
        # Reported beside the record so a caller need not re-read the document to see
        # what the catalog decided -- and never taken from the caller, which is why
        # every one of these is read back out of the emitted observation rather than
        # out of :func:`record_gate`'s arguments.
        "determination_basis": observation["determination_basis"],
        "primary_claim_effect": observation["primary_claim_effect"],
        "decision_state_cap": observation.get("decision_state_cap"),
        "dependent_tests": observation.get("dependent_tests"),
        "affected_scope": observation["affected_scope"],
        "reason": observation["reason"],
        "evidence_refs": list(observation["evidence_refs"]),
        "checkpoint_refs": list(record["checkpoint_refs"]),
        "performed_by": observation["performed_by"],
        "recorded_by": record["recorded_by"],
        "recorded_at": record["recorded_at"],
        # The pair as recorded and the classification derived from it -- `None` for both
        # when no review was given, because the absence of a review is not a review that
        # failed and the report has to be able to tell those apart.
        "review": None if review is None else dict(review),
        "independence": trial_service._independence_data(independence),
        "object": gate_object,
        "path": committed["objects"][gate_object],
        "content_hash": content_hash,
    }


def _commit_gate_record(
    root: Path,
    layout: session_manifest.SessionLayout,
    observation: Mapping[str, Any],
    *,
    checkpoint_refs: Sequence[str],
    recorded_by: str,
    recorded_at: str,
    independence: Optional[Any],
    actor: str,
) -> Result:
    """Write the record that carries `observation`, commit it, and report what was recorded.

    `independence` is the classification of the observation's review, `None` when none was given; it
    is reported and stored nowhere. Called inside the caller's lock and its `except WorkbenchError`.
    """
    gate_record_id = assessment_session.GATE_RECORD_ID_PREFIX + uuid.uuid4().hex
    record = {
        "gate_record_id": gate_record_id,
        # The session this record belongs to, so a record copied whole into another session
        # is refused on the read rather than resolving there.
        "session_id": layout.session_id,
        "observation": observation,
        "checkpoint_refs": list(checkpoint_refs),
        "recorded_by": recorded_by,
        "recorded_at": recorded_at,
    }

    content_hash = storage.content_digest(record)
    operation = commit.prepare_operation(
        operation_type=assessment_session.GATE_RECORDED_OPERATION_TYPE,
        actor=actor,
        detail={
            "gate_record_id": gate_record_id,
            "gate_id": observation["gate_id"],
            "triggered": observation["triggered"],
            "determination_basis": observation["determination_basis"],
            "primary_claim_effect": observation["primary_claim_effect"],
            "decision_state_cap": observation.get("decision_state_cap"),
            "evidence_refs": list(observation["evidence_refs"]),
            "checkpoint_refs": list(checkpoint_refs),
            "performed_by": observation["performed_by"],
            "recorded_by": recorded_by,
            "content_hash": content_hash,
        },
    )

    invalid = checkpoint_records._schema_refusal(
        "gate-record",
        record,
        "refusing to record a gate determination that is not schema-valid: ",
    )
    if invalid is not None:
        return Result.failure(invalid)

    result = session_commit.commit_documents(
        root,
        layout=layout,
        operation=operation,
        documents={
            assessment_session._gate_record_object_name(gate_record_id): (
                assessment_session.GATES_CATEGORY,
                record,
            )
        },
    )
    if not result.ok:
        return result

    return Result.success(
        _recorded_data(
            record, independence=independence, content_hash=content_hash, committed=result.data
        )
    )


def record_gate(
    root: Union[str, Path],
    *,
    gate_id: str,
    triggered: bool,
    affected_scope: Any,
    reason: str,
    evidence_refs: Sequence[str],
    performed_by: str,
    recorded_by: str,
    actor: str,
    checkpoint_refs: Sequence[str] = (),
    dependent_test_refs: Optional[Sequence[str]] = None,
    reviewed_by: Optional[str] = None,
    execution_independent: Optional[bool] = None,
) -> Result:
    """Record one G0-G5 gate determination made in this session.

    Writes one gate-execution record -- M1's frozen `gate-observation` carried whole under
    `observation`, exactly as `gates.to_observation` emits it, with the session bindings the frozen
    shape has nowhere to hold beside it. `gates.evaluate_gate` and `gates.to_observation` have
    existed since M1 with **no caller anywhere in the repository**; this is that caller, and
    `gates.evaluate_g0_executed` -- added by this milestone, because `evaluate_gate` refuses `G0` by
    Decision #5 and `evaluate_g0_declared` produces the `declared` basis from a SUT profile -- is
    what makes an *executed* G0 recordable at all.

    **The effect is looked up, never supplied.** The caller states the observed factual basis:
    which gate, whether it `triggered`, over what `affected_scope`, and the `reason` -- plus
    `dependent_test_refs` for the one gate (G4) whose triggered effect carries `dependent_tests`.
    `catalog/gates.yaml` states the `primary_claim_effect`, the `decision_state_cap` and
    `dependent_tests.status`, and no argument of this function could carry one, which is Decision
    #4 held at the one place a service could have broken it.

    **`determination_basis` is `executed` on every record this writes**, asserted rather than
    accepted: the record kind is *the G0-G5 execution records*, and the only producers called here
    hard-code it. The record schema does not re-pin it, deliberately -- a sibling `const` inside the
    wrap would restate a field of the frozen document -- so the assertion is this function's.

    **A caller error is a refusal, not a traceback.** Every `gates.GateEvaluationError` -- an empty
    `reason`, an empty `affected_scope`, a scope entry with no `use_case_id`, an unrecognized
    `gate_id`, G4 triggered with no or blank `dependent_test_refs`, and `to_observation`'s own
    requirement that `evidence_refs` be non-empty -- is translated into `gate-invalid` carrying the
    raised message. That last one is Decision #4 again: a passed gate must prove what scope was
    checked and on what basis, not only a rejected one.

    Every citation is existence-checked **before anything is written**: each `evidence_refs` entry
    names an intake this session tracks (`evidence-unknown`) and each `checkpoint_refs` entry a
    procedural checkpoint record it tracks (`checkpoint-unknown`). `checkpoint_refs` is required and
    possibly empty, because a determination resting on no recorded control-point outcome -- G0's
    no-LLM-path check, made against the SUT's operator-invocable surface rather than against any
    test case -- and one whose citations were forgotten are different facts, and only the first is
    writable. An `icp-` id names nothing here: the manifest-backed input checkpoint is an inventory
    of reference facts rather than an outcome a gate could rest on.

    `performed_by` is the participant who made the determination and `recorded_by` is who ran the
    recording act; both are resolved against the frozen register and **neither is held to a role**.
    `resolve_attribution` states the role policy in full at three rules, each of them an act some
    document other than the plan that added it names a role for; nothing states one for judging a
    gate, and a fourth rule invented here could never be relaxed against a register frozen at
    `open`. `actor` is who ran the command and is what the audit trail records.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `gate-invalid`,
    `evidence-unknown`, `checkpoint-unknown`, `checkpoint-invalid`, `checkpoint-session-mismatch`,
    `review-incomplete`, `participant-unknown`, `participant-register-invalid`,
    `gate-record-invalid`, and whatever the commit protocol refuses with. Commits with the session's
    status unchanged: recording does not move a session's lifecycle, and `open` is where it already
    is.

    No `--confirm`: a determination is correctable by recording another, exactly as an intake is by
    supersession, and the consequential act this session builds towards is `session close`.
    """
    root = Path(root)
    evidence_refs = checkpoint_records._cited(evidence_refs)
    checkpoint_refs = checkpoint_records._cited(checkpoint_refs)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "recording a gate determination"
            )
            if not_open is not None:
                return Result.failure(not_open)

            # `record_checkpoint`'s order over this verb's own questions: what it cites (the
            # evidence and the checkpoints), by whom (the register), and only then what was
            # determined -- all of it before the first write, so every refusal leaves the store
            # untouched.
            trial_service._check_evidence_refs(layout, evidence_refs)
            for ref in checkpoint_refs:
                checkpoint_records.load_checkpoint(layout, ref)

            review = trial_service._review_pair(reviewed_by, execution_independent)

            register = participant_register.load_participant_register(layout)
            attribution = participant_register.resolve_attribution(
                register, performed_by=performed_by, review=review
            )
            # The recorder is resolved too -- an unattributable recording act is not recordable --
            # and held to no role either, for the reason this function's docstring gives.
            participant_register.resolve_attribution(register, performed_by=recorded_by)

            recorded_at = commit._now_utc_iso()
            observation = _gate_observation(
                gate_id=gate_id,
                triggered=triggered,
                affected_scope=affected_scope,
                reason=reason,
                dependent_test_refs=dependent_test_refs,
                evidence_refs=evidence_refs,
                performed_by=performed_by,
                recorded_at=recorded_at,
                review=review,
            )
            if isinstance(observation, Issue):
                return Result.failure(observation)

            return _commit_gate_record(
                root,
                layout,
                observation,
                checkpoint_refs=checkpoint_refs,
                recorded_by=recorded_by,
                recorded_at=recorded_at,
                independence=attribution.independence,
                actor=actor,
            )
    except WorkbenchError as exc:
        return exc.as_result()
