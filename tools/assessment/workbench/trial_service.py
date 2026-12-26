"""Application services over one trial-execution record (M3A-2a).

`session_service.py` governs a session's transition from `new` to `open`; this module governs what
an **open** session records. They are two modules rather than one because they own different
lifecycles, and a second lifecycle inside `session_service` would be two sets of invariants sharing
one file. Every public function here takes a `root`, returns a
:class:`~tools.assessment.workbench.errors.Result` and **does not raise**, exactly as its sibling
does, so the CLI handler above it makes one call and returns what it returned.

**The import direction is downward and acyclic.** This module imports `assessment_session` -- the
object-naming rules --, `session_declarations` -- the declaration readers --, `bound_plan` -- the
bound-plan reader --, `participant_register` -- the attribution resolver --, `trial_records` -- the
trial readers --, `session_commit`, which writes and commits, and `session_manifest`, which holds
the phase probes. It imports none of the session services: `session_close_checks` imports *this*
module, and so does `checkpoint_rules`, which `session_diagnostics` imports. Nor does it import
`evidence_service`, which stands above it. The repo has no service cycle (`plan_service ->
intake_service`, `scope_service -> intake_service`, never the reverse) and this is how it stays that
way.

**A trial is built by verbs, not handed over as a file.** No supported workflow requires
hand-editing a machine-readable artifact, and authoring a normalized record of this size by hand
would be exactly that -- so `trial-start`, `trial-action` and `trial-close` each write a new
content-addressed version of one document and repoint the manifest entry at it. That is the
participant register's own versioning, orphaning the previous version rather than deleting it,
because deleting it would remove content an earlier audit entry names.

**The role policy, and the only one this milestone states.** Every `performed_by` a trial record
carries must name a participant whose frozen register entry holds the `operator` role
(:data:`TRIAL_PERFORMER_ROLE`), refused as `role-not-held` with nothing written. It is checked here
by passing `required_role` to `participant_register.resolve_attribution` -- the one attribution
entry point -- rather than by a second resolver, and the resolution runs before any write for
exactly that reason. `resolve_attribution`'s own docstring carries the policy in full, including
what it deliberately does *not* cover: evidence collection and review are recorded and not refused.

How a trial is read back, and what a view reports of it, is in `trial_records`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    commit,
    lock,
    participant_register,
    session_commit,
    session_declarations,
    session_manifest,
    storage,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: The role every `performed_by` on a trial record must hold. One rule, against the one act
#: something other than a plan states: M3A's exit condition names an *operator* following the frozen
#: instructions, and `participant_role` defines `operator` as the one who "executes documented
#: instructions and test-sheet actions" -- which is what a trial records, verbatim.
TRIAL_PERFORMER_ROLE = "operator"


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`. Delegates so a session issue has one spelling."""
    return assessment_session._issue(code, message, location)


def _test_case_by_ref(layout: session_manifest.SessionLayout, test_case_ref: Any) -> dict:
    """The bound plan's test case with the id `test_case_ref`, shape-checked before it is indexed.

    Read through `bound_plan.read_bound_artifact`, so the answer comes from the **plan of
    record** -- verified against the digest this session was bound to -- rather than from the
    operator's memory or from a copy that could have drifted. That is the whole reason a session
    binds by content hash, and it is why `test-case-unknown` is a statement about the frozen plan
    rather than about a list somebody typed.

    **The shape is checked before anything is indexed** by
    `bound_plan.bound_test_cases`, which holds that guard for both of its callers and states
    the reason in full: the plan lives in a root this session never writes, root
    content is untrusted, and an `AttributeError` escaping this reader would cross `start_trial`'s
    `except WorkbenchError` and reach the CLI as exit 3 -- "a genuine programming bug" -- for a
    published bundle somebody edited. A plan whose shape cannot carry test cases is refused as
    `plan-binding-unreachable`, the code every other unusable bound artifact already gets; a plan
    that is fine and simply has no such test case is `test-case-unknown`, which is a different fact
    and this function's own to raise.
    """
    for test_case in bound_plan.bound_test_cases(
        layout, purpose="a trial could be attempted against"
    ):
        if test_case.get("id") == test_case_ref:
            return dict(test_case)

    raise WorkbenchError(
        code="test-case-unknown",
        message=(
            f"the bound plan of record carries no test case with the id {test_case_ref!r}. A "
            "trial is one attempt at one test case of the frozen plan this session is conducted "
            "against, so the id has to be one that plan names."
        ),
        location="test_case_ref",
    )


def _instructions_ref_of(test_case: Mapping[str, Any], test_case_ref: Any) -> str:
    """The `developer_instructions_ref` of one bound test case, shape-checked.

    Separate from :func:`_test_case_by_ref` only because the refusals say different things: there
    the plan has no such test case, here the test case exists and does not say which instructions
    its operator is to follow. `test-case.schema.json` requires the field, so a plan reaching this
    branch was not the one this repository's planner wrote -- which is precisely the case
    to assume, and to diagnose rather than crash on.
    """
    ref = test_case.get("developer_instructions_ref")
    if not isinstance(ref, str) or not ref:
        raise bound_plan._binding_unusable(
            f"the bound assessment_plan's test case {test_case_ref!r} carries a "
            f"developer_instructions_ref of {ref!r}, which names no declaration: a trial records "
            "the instruction set it was conducted under, and there is nothing here to record"
        )
    return ref


def _frozen_initial_state(
    declarations: Mapping[str, Any], instructions_ref: str, note: Optional[str]
) -> dict:
    """The `initial_state` a trial is attempted against: the declarations `session open` froze.

    Both lookups re-raise the **existing** `declaration-missing` rather than minting a code apiece,
    the baseline through `session_declarations.configuration_baseline_declaration`, which
    `evidence_service` asks the same question of.
    `session open --confirm` already refuses a session that declares no `configuration-baseline`, and
    one that declares no `developer-instructions` for a ref its bound plan's test cases name, as
    exactly that code (`session_service._declaration_completeness_issues`) -- so on an open session,
    which is the only state this verb runs in, neither branch is reachable by any supported command
    sequence. They are kept as the same fail-closed boundary every other service puts over its own
    commit point: a session whose declarations were removed out of band must refuse to record a
    trial claiming a frozen initial state it does not have, rather than write a record naming a
    declaration nobody made.
    """
    baseline = session_declarations.configuration_baseline_declaration(
        declarations,
        consequence="a trial started here could not say what it was conducted under",
    )

    instructions = declarations["developer-instructions"].get(instructions_ref)
    if instructions is None:
        raise WorkbenchError(
            code="declaration-missing",
            message=(
                "this session declares no developer-instructions for "
                f"{instructions_ref!r}, which is the instruction set the bound plan's test case "
                "names. An open session always has one per ref its test cases name -- `session "
                "open --confirm` refuses without them -- so this session's declarations have been "
                "changed outside the workbench."
            ),
            location="declarations",
        )

    initial_state = {
        "configuration_baseline_declaration": baseline["declaration_id"],
        "developer_instructions_declaration": instructions["declaration_id"],
        # Carried beside the declaration id, verbatim from the bound plan, so a reader of the trial
        # alone can tell which instructions were followed without loading every declaration.
        "developer_instructions_ref": instructions_ref,
    }
    if note is not None:
        initial_state["notes"] = note
    return initial_state


def _commit_trial(
    root: Path,
    layout: session_manifest.SessionLayout,
    *,
    trial: Mapping[str, Any],
    operation_type: str,
    actor: str,
    detail: Mapping[str, Any],
    refusal: str,
    data: Optional[Mapping[str, Any]] = None,
) -> Result:
    """Write `trial` into its own slot and commit it: how all three verbs of this module end.

    `detail` is what the audit entry says of this act; the content hash is added to it here, as its
    last key. `refusal` opens the message of a record that is not schema-valid, and `data` goes with
    that refusal only.

    Returns the refusal, or a success with `session`, `object`, `path` and `content_hash`, from
    which each verb builds what it reports. Called inside the caller's lock and its
    `except WorkbenchError`.
    """
    # Hashed before it is written, for the reason `add_participant` hashes before writing: a
    # document the canonical-JSON encoder cannot represent is refused with the rest of the
    # pre-write checks rather than part-way through them.
    content_hash = storage.content_digest(trial)

    # And the operation record is minted ahead of the validation and the write, so an
    # unusable `actor` is refused as `operation-invalid` rather than surfacing further down
    # as a *document* that is not schema-valid -- a true statement about a document nobody
    # asked about, and a confusing answer to "your actor is empty".
    operation = commit.prepare_operation(
        operation_type=operation_type,
        actor=actor,
        detail={**detail, "content_hash": content_hash},
    )

    validation = validate_tree(
        trial,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<trial execution record>",
    )
    if not validation.ok:
        return Result.failure(
            _issue("trial-invalid", refusal + validation.format_report(), location="trials"),
            data=data,
        )

    trial_object = assessment_session._trial_object_name(trial["trial_id"])
    result = session_commit.commit_documents(
        root,
        layout=layout,
        operation=operation,
        documents={trial_object: (assessment_session.TRIALS_CATEGORY, trial)},
    )
    if not result.ok:
        return result

    return Result.success(
        {
            "session": result.data["session"],
            "object": trial_object,
            "path": result.data["objects"][trial_object],
            "content_hash": content_hash,
        }
    )


def _new_trial(
    layout: session_manifest.SessionLayout,
    *,
    test_case_ref: str,
    performed_by: str,
    initial_state: Mapping[str, Any],
) -> dict:
    """The `in-progress` record of one attempt that starts now, under an id minted here."""
    return {
        "trial_id": assessment_session.TRIAL_ID_PREFIX + uuid.uuid4().hex,
        # The session this record belongs to, so a trial copied whole into another session
        # is refused on the read rather than resolving there (`trial-session-mismatch`).
        "session_id": layout.session_id,
        "test_case_ref": test_case_ref,
        "status": assessment_session.TRIAL_IN_PROGRESS_STATUS,
        "initial_state": dict(initial_state),
        "actions": [],
        "deviations": [],
        "evidence_refs": [],
        "checkpoint_refs": [],
        "performed_by": performed_by,
        "started_at": commit._now_utc_iso(),
    }


def _started_data(trial: Mapping[str, Any], committed: Mapping[str, Any]) -> dict:
    """What `trial-start` reports of the record it committed."""
    return {
        "session": committed["session"],
        "trial_id": trial["trial_id"],
        "test_case_ref": trial["test_case_ref"],
        "status": trial["status"],
        "initial_state": dict(trial["initial_state"]),
        "object": committed["object"],
        "path": committed["path"],
        "content_hash": committed["content_hash"],
        # The participant id the record carries, not the resolved entry: this is what a
        # later citation of the trial resolves, and a caller wanting the name reads the
        # register the id names.
        "performed_by": trial["performed_by"],
        # Always `None` here, and present all the same: a trial's review is recorded by
        # `trial-close --reviewed-by` and nowhere else, so the key that carries the
        # classification is the same key across `trial-start` and `trial-close` -- the
        # two verbs that resolve an attribution with a review -- rather than one that
        # appears only on the last of them. `trial-action` resolves no review and
        # carries no such key.
        "independence": None,
    }


def start_trial(
    root: Union[str, Path],
    *,
    test_case_ref: str,
    performed_by: str,
    actor: str,
    note: Optional[str] = None,
) -> Result:
    """Begin one operator attempt at one test case of the bound plan of record.

    Writes an `in-progress` trial-execution record and tracks it under a slot of its own, which
    `trial-action` and `trial-close` then write new content-addressed versions into. The record is
    **normalized**: `actions`, `deviations`, `evidence_refs` and `checkpoint_refs` are all written as
    empty arrays rather than omitted, so "nothing recorded yet" has one spelling and no reader ever
    has to tell an absent list from an empty one. `checkpoint_refs` included -- no verb in this
    milestone populates it, and a record that omitted it would still be the odd one out when M3A-2b
    does.

    **A re-attempt is a new trial, not an edit of the old one.** The deliverable is one record per
    *attempt*, so two trials naming the same `test_case_ref` is a normal state and is not refused;
    what tells them apart is `trial_id` and `started_at`.

    `performed_by` is a **participant id** resolved against the frozen register and held to the
    `operator` role; `actor` is who ran the command and is what the audit trail records. The two are
    different facts and cannot be one field -- `actor` exists on every verb in the tree, including
    those that run before any register exists, while `performed_by` is resolvable only once the
    session is open.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open` (the session is still
    `new` or `declaring`), `plan-binding-unreachable` for a bound plan whose shape cannot carry test
    cases, `test-case-unknown`, `declaration-missing` (the fail-closed boundary above),
    `participant-unknown`, `role-not-held`, `trial-invalid` for a record that is somehow not
    schema-valid, and whatever the commit protocol refuses with. Commits with the session's status
    unchanged: recording does not move a session's lifecycle, and `open` is where it already is.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(layout, "starting a trial")
            if not_open is not None:
                return Result.failure(not_open)

            # The plan of record answers *what* is being attempted, the declarations *against what*,
            # and the register *by whom* -- in that order, and all three before anything is written,
            # so every refusal below leaves the store untouched. The role check in particular is
            # what `resolve_attribution`'s `required_role` exists for, and it runs here rather than
            # after the document is built for exactly this reason.
            test_case = _test_case_by_ref(layout, test_case_ref)
            instructions_ref = _instructions_ref_of(test_case, test_case_ref)

            declarations = session_declarations.load_declarations(layout)
            initial_state = _frozen_initial_state(declarations, instructions_ref, note)

            register = participant_register.load_participant_register(layout)
            participant_register.resolve_attribution(
                register,
                performed_by=performed_by,
                required_role=TRIAL_PERFORMER_ROLE,
            )

            trial = _new_trial(
                layout,
                test_case_ref=test_case_ref,
                performed_by=performed_by,
                initial_state=initial_state,
            )
            result = _commit_trial(
                root,
                layout,
                trial=trial,
                operation_type=assessment_session.TRIAL_STARTED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "trial_id": trial["trial_id"],
                    "test_case_ref": test_case_ref,
                    "performed_by": performed_by,
                    "developer_instructions_ref": instructions_ref,
                },
                # Unreachable for any argument that cleared the checks above; kept as the same
                # fail-closed boundary every other service puts over its own commit point, so a
                # future field cannot reach disk unvalidated.
                refusal="refusing to record a trial that is not schema-valid: ",
            )
            if not result.ok:
                return result

            return Result.success(_started_data(trial, result.data))
    except WorkbenchError as exc:
        return exc.as_result()


def _closed_trial_issue(trial: Mapping[str, Any], verb: str) -> Optional[Issue]:
    """`trial-closed` when `trial` may not be written to any more, `None` otherwise.

    Closing is terminal for that trial -- which is what makes `trial-close` consequential enough to
    require `--confirm` -- so both writing verbs ask the same question in the same place rather
    than each spelling it. A re-attempt at the same test case is a new trial, never an edit of a
    closed one.

    **Amended 2026-09-04 (M3A-2b, Task 9).** "Terminal" means terminal for everything an *operator*
    records. There is exactly one carve-out, and it is not reachable through any verb this function
    guards: :func:`append_checkpoint_ref` appends a minted `chk-` id to `checkpoint_refs` when
    `session checkpoint` records a control-point outcome against this trial. That is a
    system-maintained back-reference rather than an operator edit -- it carries no operator input,
    the mutated document is re-validated before it is written, and both of its content hashes go
    into the audit `detail` -- and the alternative is a field frozen at Release 0.1 that no
    supported command sequence could ever populate.
    """
    if trial["status"] != assessment_session.TRIAL_CLOSED_STATUS:
        return None
    return _issue(
        "trial-closed",
        f"the trial {trial['trial_id']!r} was closed at {trial.get('closed_at')!r}, so {verb} is "
        "refused: closing is terminal for a trial, and a further attempt at the same test case is "
        "a new trial with its own id rather than an edit of this one. (Amended 2026-09-04, M3A-2b "
        "Task 9: the one write a closed trial still takes is the system-maintained `checkpoint_refs`"
        " back-reference `session checkpoint` appends, which records no operator input and is "
        "reachable through no verb this refusal guards.)",
        location="trial_id",
    )


def append_checkpoint_ref(
    layout: session_manifest.SessionLayout, trial_id: str, checkpoint_id: str
) -> dict:
    """The trial `trial_id`, with `checkpoint_id` appended to its `checkpoint_refs`.

    **The one write a `closed` trial takes**, and the reason is stated rather than apologized for:
    `checkpoint_refs` is *"the operator checkpoints whose outcomes this trial produced"*, and a
    checkpoint's `chk-` id is minted when the outcome is recorded -- which is routinely after the
    trial that produced it was closed. Maintaining the back-reference here is what keeps a field
    frozen at Release 0.1 from being permanently empty; refusing it would freeze an empty array into
    the contract and leave the trial's own record unable to say what it produced. It is a
    **system-maintained** reference and never an operator edit: no argument of `session checkpoint`
    reaches it, the value is one this service minted moments earlier, and
    :func:`_closed_trial_issue` -- which every operator-facing writing verb still asks -- is not
    consulted, because none of those verbs is what is running.

    Three disciplines hold that carve-out, and this function carries the first:

    1. **the mutated document is re-validated** against `trial-execution-record.schema.json` before
       it is returned, exactly as `close_trial` re-validates before it writes, so a reference of a
       shape the record cannot carry is `trial-invalid` and never reaches disk;
    2. **both content hashes go into the audit `detail`** -- the caller's, because it is the caller
       that mints the operation, the same way `participant-corrected` records the register's before
       and after;
    3. **the two texts that denied any closed-trial write carry dated amendments** naming this one
       carve-out -- :func:`_closed_trial_issue`'s message and the schema's own `checkpoint_refs`
       description -- because a rule the code has an exception to and the prose does not is a rule a
       reader cannot trust.

    **It writes nothing.** The document comes back for the caller to write inside the *same* commit
    that writes the checkpoint record, because a back-reference committed separately from the record
    it points at is a state where one of the two exists alone -- exactly what the one-commit protocol
    is for.

    Appending is idempotent by id: a reference already carried is not repeated, since one recorded
    outcome is one entry however many times a caller asks.

    Raises :class:`WorkbenchError`: `trial-unknown`, `trial-invalid` and `trial-session-mismatch` per
    :func:`trial_records.load_trial`, plus `trial-invalid` for a mutation the schema refuses.
    """
    trial = trial_records.load_trial(layout, trial_id)
    updated = dict(trial)
    # `dict.fromkeys` is this module's ordered-set spelling -- `_with_action` folds an action's
    # citations into the trial's `evidence_refs` the same way.
    updated["checkpoint_refs"] = list(
        dict.fromkeys(list(trial["checkpoint_refs"]) + [checkpoint_id])
    )

    validation = validate_tree(
        updated,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<trial execution record>",
    )
    if not validation.ok:
        raise WorkbenchError(
            code="trial-invalid",
            message=(
                f"refusing to record the checkpoint {checkpoint_id!r} against the trial "
                f"{trial_id!r}: the back-reference would leave the trial record not schema-valid: "
                + validation.format_report()
            ),
            location="checkpoint_refs",
        )
    return updated


def _check_evidence_refs(
    layout: session_manifest.SessionLayout, evidence_refs: tuple[str, ...]
) -> None:
    """Refuse any `evidence_refs` entry this session tracks no intake record for.

    Asked of the manifest rather than of `evidence_service`, and deliberately: this module must not
    import a sibling service -- `evidence_service` stands above this one in the import order -- and
    the question is about a **name**, namely whether this session tracks the slot the id would be
    recorded under, which `assessment_session` owns for both services.

    A trial citing an intake that does not exist would be a record whose "supporting evidence by
    stable reference" resolves to nothing, which is the one thing a stable reference is for.

    Asked through `session_manifest._tracks_evidence` rather than by composing the slot name and
    testing membership here: an intake's copied bytes are tracked beside its record under the same
    prefix, so the id `<intake_id>_bytes` composes the *bytes* slot's name exactly and a raw
    membership test would accept it. The record/bytes distinction lives in that predicate.

    Raises :class:`WorkbenchError` (`evidence-unknown`), naming every unknown id rather than only
    the first: an operator who mistyped two of four is better served by both than by two runs.
    """
    unknown = [ref for ref in evidence_refs if not session_manifest._tracks_evidence(layout, ref)]
    if unknown:
        raise WorkbenchError(
            code="evidence-unknown",
            message=(
                f"this session records no evidence intake with the id(s) {unknown!r}. Evidence is "
                "recorded by `session evidence-add`, which mints the id a trial cites it by; a "
                "trial may only cite an item this session actually holds"
            ),
            location="evidence_refs",
        )


def _independence_data(independence: Any) -> Optional[dict]:
    """One `review.IndependenceClassification` as a plain JSON object, or `None`.

    `Result.data` is JSON-serializable by construction -- it crosses M2Db's process boundary -- and
    a frozen dataclass is neither `json.dumps`-able nor transportable, so the classification is
    projected here rather than handed over. All four facts are carried, the three explicit flags
    beside the combined verdict, because M1 Decision #9's whole point is that no one of them
    substitutes for another and a reader given only `independent` could not tell which held.
    """
    if independence is None:
        return None
    return {
        "separate_reviewer": independence.separate_reviewer,
        "execution_independent": independence.execution_independent,
        "organizationally_independent": independence.organizationally_independent,
        "independent": independence.independent,
    }


def _with_action(
    trial: Mapping[str, Any],
    *,
    action: str,
    response: str,
    performed_by: str,
    evidence_refs: Sequence[str],
    note: Optional[str],
) -> dict:
    """A new version of `trial` with one action appended, whose citations the trial carries too."""
    entry = {
        "sequence": len(trial["actions"]) + 1,
        "action": action,
        "response": response,
        "performed_by": performed_by,
        "occurred_at": commit._now_utc_iso(),
        "evidence_refs": list(evidence_refs),
    }
    if note is not None:
        entry["notes"] = note

    updated = dict(trial)
    updated["actions"] = list(trial["actions"]) + [entry]
    # First-citation order, without repeats: `dict.fromkeys` is the ordered-set spelling,
    # and an item cited by two steps is one item this trial rests on, not two.
    updated["evidence_refs"] = list(
        dict.fromkeys(list(trial["evidence_refs"]) + list(evidence_refs))
    )
    return updated


def _action_data(trial: Mapping[str, Any], committed: Mapping[str, Any]) -> dict:
    """What `trial-action` reports: the last action of `trial`, the version it committed."""
    entry = trial["actions"][-1]
    return {
        "session": committed["session"],
        "trial_id": trial["trial_id"],
        "sequence": entry["sequence"],
        "action_count": len(trial["actions"]),
        # This step's own citations, not the trial's union: the caller asked what this
        # action records, and the whole trial is what `session show` reports.
        "evidence_refs": list(entry["evidence_refs"]),
        "object": committed["object"],
        "path": committed["path"],
        "content_hash": committed["content_hash"],
    }


def record_action(
    root: Union[str, Path],
    *,
    trial_id: str,
    action: str,
    response: str,
    performed_by: str,
    actor: str,
    evidence_refs: Sequence[str] = (),
    note: Optional[str] = None,
) -> Result:
    """Append one operator action, and the SUT's response to it, to an open trial.

    One commit per action, writing a new content-addressed version of the trial document into the
    slot `trial-start` opened and repointing the manifest entry at it. The previous version is
    orphaned rather than deleted, which is the participant register's own versioning rule and is
    kept for its reason: deleting it would remove content an earlier audit entry names.

    `sequence` is assigned here, as `len(actions) + 1`, so the array is **dense and 1-based** by
    construction. It is the service's to enforce and not the schema's, because a per-item constraint
    cannot see its siblings -- which the schema's own description says.

    **An action may name a different operator than the trial.** `docs/assessment-methodology.md`
    says the work may be split between several people and that the protocol records who performed
    every action, so `performed_by` here need not equal the record's own -- and it is held to the
    same `operator` role rule, resolved through `participant_register.resolve_attribution` before
    anything is written.

    `evidence_refs` are the `intake_id`s of evidence collected while performing this step. They land
    on the action *and* are folded into the trial's own `evidence_refs`, in first-citation order and
    without repeats, so the trial names every item cited from it in one place -- which is what makes
    that array reachable by a verb at all, rather than a frozen field only hand-editing could
    populate.

    **Citation is not binding, and this verb checks only citation.** `--evidence X` records that this
    trial cites `X`; `evidence-add --trial T` records that `X` was collected during `T`. They are
    independent facts, and a citation is deliberately *not* refused because the cited item's
    `binding.trial_ref` names another trial or none at all: an artifact collected during an earlier
    attempt is legitimately citable from a later step, and refusing it would make the citation
    unrecordable rather than the relationship clearer. Checking it would also mean reading the intake
    record, which is `evidence_service`'s -- and this module must not import a sibling service, for
    the reason the module docstring states. What is checked is what the manifest can answer:
    :func:`_check_evidence_refs` asks whether this session tracks an intake *record* under that id.
    The two read surfaces therefore mean different things, which CLI section 9.9 states in full:
    `session show`'s trial summary counts what a trial *cites*, `evidence-show --trial` filters on
    what was *bound*, and admissibility is always derived against the trial the binding names.

    No `--confirm`: appending is additive and correctable by appending, exactly like
    `add-participant` and `declare`, which take none either. What is consequential is `trial-close`,
    after which this verb refuses.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `trial-unknown`,
    `trial-invalid`, `trial-session-mismatch`, `trial-closed`, `evidence-unknown`,
    `participant-unknown`, `role-not-held`, and whatever the commit protocol refuses with. Commits
    with the session's status unchanged, for `start_trial`'s reason: recording does not move a
    session's lifecycle.
    """
    root = Path(root)
    evidence_refs = tuple(evidence_refs)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(layout, "recording a trial action")
            if not_open is not None:
                return Result.failure(not_open)

            # The same order `start_trial` established, over this verb's own three questions: what
            # is being appended to (the trial), what it cites (the evidence), and by whom (the
            # register) -- all three before the first write, so every refusal below leaves the
            # store untouched.
            trial = trial_records.load_trial(layout, trial_id)

            closed = _closed_trial_issue(trial, "recording an action")
            if closed is not None:
                return Result.failure(closed)

            _check_evidence_refs(layout, evidence_refs)

            register = participant_register.load_participant_register(layout)
            participant_register.resolve_attribution(
                register,
                performed_by=performed_by,
                required_role=TRIAL_PERFORMER_ROLE,
            )

            updated = _with_action(
                trial,
                action=action,
                response=response,
                performed_by=performed_by,
                evidence_refs=evidence_refs,
                note=note,
            )
            result = _commit_trial(
                root,
                layout,
                trial=updated,
                operation_type=assessment_session.TRIAL_ACTION_RECORDED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "trial_id": trial_id,
                    "sequence": updated["actions"][-1]["sequence"],
                    "performed_by": performed_by,
                    "evidence_refs": list(evidence_refs),
                },
                refusal=(
                    "refusing to record a trial action that would leave the record not "
                    "schema-valid: "
                ),
            )
            if not result.ok:
                return result

            return Result.success(_action_data(updated, result.data))
    except WorkbenchError as exc:
        return exc.as_result()


def _review_pair(
    reviewed_by: Optional[str], execution_independent: Optional[bool]
) -> Optional[dict]:
    """The `{reviewed_by, execution_independent}` pair, or `None` when no review was given.

    The pair is **required together and optional as a whole**, which is the shape M1's frozen
    `operator-checkpoint.schema.json` and `gate-observation.schema.json` both carry and which
    `participant_register.resolve_attribution` takes unchanged. Half of it is refused as
    `review-incomplete`: a named reviewer with no attested execution-independence claim is half an
    attestation, and an attested claim naming nobody attests nothing.

    Checked in the service rather than only at the parser, so the rule has one home and the same
    answer reaches a protocol caller that never sees `argparse`.

    Raises :class:`WorkbenchError` (`review-incomplete`).
    """
    if reviewed_by is None and execution_independent is None:
        return None
    if reviewed_by is None or execution_independent is None:
        given, missing = (
            ("execution_independent", "reviewed_by")
            if reviewed_by is None
            else ("reviewed_by", "execution_independent")
        )
        raise WorkbenchError(
            code="review-incomplete",
            message=(
                f"a trial's review carries {given} and no {missing}. The two are required together "
                "by operator-checkpoint.schema.json and gate-observation.schema.json, whose shape "
                "this record reuses: a named reviewer without an attested execution-independence "
                "claim is half an attestation, and an attested claim naming nobody attests nothing"
            ),
            location="review",
        )
    return {"reviewed_by": reviewed_by, "execution_independent": execution_independent}


def _review_independence(
    layout: session_manifest.SessionLayout,
    performed_by: str,
    review: Optional[Mapping[str, Any]],
) -> Optional[dict]:
    """Resolve who closes the trial, and classify `review`; `None` when there is no review.

    Raises :class:`WorkbenchError` for a register that cannot be read, a participant it does not
    carry, and a `performed_by` who does not hold the operator role.
    """
    register = participant_register.load_participant_register(layout)
    attribution = participant_register.resolve_attribution(
        register,
        performed_by=performed_by,
        review=review,
        required_role=TRIAL_PERFORMER_ROLE,
    )
    return _independence_data(attribution.independence)


def _close_summary(trial: Mapping[str, Any], deviations: Sequence[str]) -> dict:
    """The trial as it stands before it is closed, with what this call would add to it."""
    # The pre-transition summary every refusal from the confirmation on carries, and the one the
    # unconfirmed path returns beside `confirmation-required`. `status` and `action_count`
    # are the record as it stands; `deviation_count` is what *this call* would record,
    # because `trial-close` is the only verb that records a deviation at all and a count of
    # the record's own would be a constant zero rather than information.
    return {
        "trial_id": trial["trial_id"],
        "status": trial["status"],
        "action_count": len(trial["actions"]),
        "deviation_count": len(deviations),
    }


def _unconfirmed_close_issue() -> Issue:
    """The refusal of a close that nothing else stands against and that was not confirmed."""
    return _issue(
        "confirmation-required",
        "closing a trial is terminal for it: no further action can be recorded "
        "against it afterwards, and a further attempt at the same test case is a "
        "new trial. Re-run with --confirm to proceed.",
        location="trial_id",
    )


def _closed(
    trial: Mapping[str, Any],
    *,
    final_state: str,
    performed_by: str,
    deviations: Sequence[str],
    review: Optional[Mapping[str, Any]],
) -> dict:
    """A new version of `trial`, closed now on `final_state`, with its deviations and review."""
    closed_at = commit._now_utc_iso()
    updated = dict(trial)
    updated["status"] = assessment_session.TRIAL_CLOSED_STATUS
    updated["final_state"] = {"observed": final_state, "observed_at": closed_at}
    updated["closed_at"] = closed_at
    # No `sequence` on any entry: the schema's `deviations[].sequence` names the
    # `actions[].sequence` a deviation *applies to*, not the deviation's own position, and
    # `--deviation` takes text only. It is the one field this milestone declares and no verb
    # populates besides `checkpoint_refs`, and for the same reason -- see the schema's own
    # description and the plan's Task 8 decisions.
    updated["deviations"] = list(trial["deviations"]) + [
        {
            "description": description,
            "recorded_at": closed_at,
            "performed_by": performed_by,
        }
        for description in deviations
    ]
    if review is not None:
        updated["review"] = dict(review)
    return updated


def _closed_data(
    trial: Mapping[str, Any],
    committed: Mapping[str, Any],
    *,
    independence: Optional[dict],
) -> dict:
    """What `trial-close` reports of `trial`, the closed version it committed."""
    review = trial.get("review")
    return {
        "session": committed["session"],
        "trial_id": trial["trial_id"],
        "status": trial["status"],
        "final_state": dict(trial["final_state"]),
        "deviations": [dict(entry) for entry in trial["deviations"]],
        "action_count": len(trial["actions"]),
        # The pair as recorded, and the classification derived from it -- `None` for
        # both when no review was given, because the absence of a review is not a
        # review that failed and the report has to be able to tell those apart.
        "review": None if review is None else dict(review),
        "independence": independence,
        "object": committed["object"],
        "path": committed["path"],
        "content_hash": committed["content_hash"],
    }


def close_trial(
    root: Union[str, Path],
    *,
    trial_id: str,
    final_state: str,
    performed_by: str,
    actor: str,
    deviations: Sequence[str] = (),
    reviewed_by: Optional[str] = None,
    execution_independent: Optional[bool] = None,
    confirmed: bool,
) -> Result:
    """Close one trial on the observed final state, and record its review when there is one.

    **Terminal for that trial**: after it, `record_action` and a second `close_trial` alike refuse
    with `trial-closed`. That is what makes it consequential, and consequential actions require
    explicit confirmation -- so `confirmed` is keyword-only with no default, and without it this
    refuses with `confirmation-required`, **writes nothing**, and carries the pre-transition summary
    in `data`, exactly as `open_session` and `repair_session` do.

    The observed final state is an operator observation just as an action is, which is why the same
    `operator` role rule covers the participant who records it -- and why the deviations, recorded
    in the same breath, are attributed to them.

    **The review is recorded here and nowhere else.** `reviewed_by` and `execution_independent` are
    required together and optional as a whole (`review-incomplete` for half of them) and go through
    `participant_register.resolve_attribution` unchanged, so a self-review is *recorded as
    non-independent* rather than refused -- M1 Decision #9's branch, kept reachable. It lands on the
    record only here because the schema forbids `review` on a record that is not `closed`: a record
    still being appended to has not been reviewed.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `trial-unknown`,
    `trial-invalid`, `trial-session-mismatch`, `trial-closed`, `review-incomplete`,
    `participant-unknown`, `role-not-held`, `confirmation-required`, and whatever the commit
    protocol refuses with.
    """
    root = Path(root)
    deviations = tuple(deviations)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(layout, "closing a trial")
            if not_open is not None:
                return Result.failure(not_open)

            trial = trial_records.load_trial(layout, trial_id)

            closed = _closed_trial_issue(trial, "closing it again")
            if closed is not None:
                return Result.failure(closed)

            review = _review_pair(reviewed_by, execution_independent)

            independence = _review_independence(layout, performed_by, review)
            summary = _close_summary(trial, deviations)

            # Confirmation last, so "what is actually wrong" arrives ahead of "you forgot a flag" --
            # `open_session`'s stated ordering, kept.
            if confirmed is not True:
                return Result.failure(_unconfirmed_close_issue(), data=summary)

            updated = _closed(
                trial,
                final_state=final_state,
                performed_by=performed_by,
                deviations=deviations,
                review=review,
            )
            result = _commit_trial(
                root,
                layout,
                trial=updated,
                operation_type=assessment_session.TRIAL_CLOSED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "trial_id": trial_id,
                    "performed_by": performed_by,
                    "action_count": len(updated["actions"]),
                    "deviation_count": len(updated["deviations"]),
                    "reviewed_by": reviewed_by,
                },
                refusal="refusing to close a trial into a record that is not schema-valid: ",
                data=summary,
            )
            if not result.ok:
                return result

            return Result.success(_closed_data(updated, result.data, independence=independence))
    except WorkbenchError as exc:
        return exc.as_result()
