"""The manifest-backed input checkpoint: started, answered fact by fact, and closed (M3A-2b).

**The manifest decides what must be answered.** :func:`start_input_checkpoint` reads
`reference_input_manifest` through `bound_plan.read_bound_artifact` -- so the bytes are re-hashed
against `plan_binding.content_hashes` before anything is read, and a bundle edited out of band is
`plan-binding-drift` rather than a silently different inventory -- and seeds one `facts[]` entry per
`selected_facts[]` entry through :func:`input_checkpoint.seed_facts`. :func:`record_input_fact`
fills one entry; :func:`close_input_checkpoint` refuses while any entry is unfilled and names every
one. That is what makes this a *manifest-backed control rather than a generic checkbox*: the
operator cannot finish by answering the facts they remember, and cannot answer a fact the manifest
does not select.

**The rules are the pure module's, and they are applied once.**
`tools/assessment/input_checkpoint.py` owns what a complete fact looks like
(:func:`~tools.assessment.input_checkpoint.fact_issues`), which facts are still unanswered
(:func:`~tools.assessment.input_checkpoint.unrecorded`) and what the observed states mean
(:func:`~tools.assessment.input_checkpoint.consequences`). This module *writes* what that module
checks -- `tolerance_reasons` in particular is populated from
:func:`~tools.assessment.input_checkpoint.declared_tolerance_reasons`, the same function
`fact_issues` verifies it against -- because a record that failed its own rule the moment it was read
back would be one rule with two spellings.

**No derived consequence is stored.** Nothing this module writes carries one, and
`input-checkpoint-record.schema.json` is `unevaluatedProperties: false` with no property one could be
written to. The consequences a close *reports* are recomputed from the committed record, exactly as
`evidence_service` recomputes admissibility rather than reading it.

What the four checkpoint services share, the service contract and the import direction, is stated in
`checkpoint_service`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import input_checkpoint
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_records,
    commit,
    lock,
    participant_register,
    session_commit,
    session_manifest,
    storage,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError

#: The role every participant an input-checkpoint record names must hold -- the `performed_by` who
#: starts it and the `recorded_by` of every fact alike. The same member `trial_service` holds a trial
#: to, and deliberately the same rule rather than a second one: `docs/assessment-methodology.md`'s
#: seven-step flow, step 4, says *"the operator ... records the input checkpoint"*, which is the same
#: act `participant_role` defines `operator` by. Checked by passing `required_role` to
#: `participant_register.resolve_attribution` -- the one attribution entry point, whose docstring
#: carries the policy in full -- rather than by a second resolver.
INPUT_CHECKPOINT_PERFORMER_ROLE = trial_service.TRIAL_PERFORMER_ROLE

#: The generated artifact an input checkpoint is seeded from. One of
#: `plan_service.GENERATED_ARTIFACT_NAMES` and therefore hashed into `session.yaml`'s
#: `plan_binding.content_hashes` at `session init`; named by a literal here rather than imported,
#: exactly as `bound_plan.bound_test_cases` names `assessment_plan`, because a session
#: service that imported a *workspace* service to learn a string would be an upward import for
#: nothing.
REFERENCE_INPUT_MANIFEST_ARTIFACT = "reference_input_manifest"

#: The issues of :data:`input_checkpoint.FACT_ISSUES` that are about the declared-before-freeze
#: tolerance an `accepted-lossy` observation rests on, and therefore report as
#: `input-fact-tolerance-invalid`. Everything else in that set is `input-fact-invalid`. Derived from
#: the pure module's own names rather than restated, so a reason added there cannot silently fall out
#: of both codes; the completeness of the split is asserted by a test.
_TOLERANCE_FACT_ISSUES = frozenset(
    {
        input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING,
        input_checkpoint.REASON_TOLERANCE_CLAIM_MALFORMED,
        input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED,
        input_checkpoint.REASON_TOLERANCE_CLAIM_UNEXPECTED,
        input_checkpoint.REASON_TOLERANCE_REASONS_MISSING,
        input_checkpoint.REASON_TOLERANCE_REASONS_MISMATCH,
        input_checkpoint.REASON_TOLERANCE_REASONS_UNEXPECTED,
    }
)


def input_checkpoint_states() -> tuple[str, ...]:
    """The closed set of observed input-checkpoint states, read from `catalog/vocabulary.yaml`.

    `session input-fact`'s `--state` choices, and `evidence_service.evidence_kinds`' sibling in
    every respect that matters: derived rather than restated, because the repo-wide rule is that a
    closed set lives in the vocabulary and is `$ref`ed -- here by
    `input-checkpoint-record.schema.json`'s `facts[].state` -- never spelled a second time; and a
    *function*, lazy, because `cli/main.py` imports this module unconditionally and a module-scope
    read would parse the vocabulary on every `xavet` invocation, `--help` included, with a corrupt
    one raising during import where `main()`'s exit-3 guard cannot see it.

    `input_checkpoint.INPUT_CHECKPOINT_STATES` is the *pure* module's Python-side spelling of the
    same four members, held equal to the catalog by a test of its own: that one is what the rules
    are written against, this one is what the parser offers, and the two cannot drift because
    neither is a literal anybody typed twice.
    """
    return assessment_session._vocabulary_terms("input_checkpoint_state")


def _bound_reference_input_manifest(layout: session_manifest.SessionLayout) -> dict:
    """The bound bundle's `reference_input_manifest`, verified and shape-checked.

    Read through `bound_plan.read_bound_artifact`, so the answer comes from the **plan of
    record** -- its bytes re-hashed against the digest this session was bound to -- rather than from
    a copy that could have drifted: a bundle edited after the freeze is `plan-binding-drift`, and one
    that is gone or no longer publishes this artifact is `plan-binding-unreachable`.

    The shape is checked here for `bound_plan.bound_test_cases`' stated reason: the plan
    lives in a root this session never writes, root content is untrusted, and an
    `AttributeError` escaping this reader would cross the verb's `except WorkbenchError` and reach
    the CLI as exit 3 -- "a genuine programming bug" -- for a published bundle somebody edited.

    A manifest that selects **no** facts is refused too, and as the same `plan-binding-unreachable`:
    an input checkpoint over an empty inventory is a record `input-checkpoint-record.schema.json`'s
    own `minItems: 1` refuses, and a reader who found one could not tell it from a truncated file.
    """
    manifest = bound_plan.read_bound_artifact(layout, REFERENCE_INPUT_MANIFEST_ARTIFACT)
    if not isinstance(manifest, Mapping):
        raise bound_plan._binding_issue(
            "plan-binding-unreachable",
            f"the bound {REFERENCE_INPUT_MANIFEST_ARTIFACT} is a {type(manifest).__name__}, not a "
            "JSON object, so the reference facts an input checkpoint must answer cannot be read "
            "from it",
            REFERENCE_INPUT_MANIFEST_ARTIFACT,
        )

    selected = manifest.get("selected_facts")
    if not isinstance(selected, list) or not selected:
        raise bound_plan._binding_issue(
            "plan-binding-unreachable",
            f"the bound {REFERENCE_INPUT_MANIFEST_ARTIFACT} carries selected_facts of "
            f"{type(selected).__name__} with no usable entries, so there is nothing for an input "
            "checkpoint to be an inventory of. The input checkpoint is manifest-backed: what the "
            "frozen bundle selects is the whole of what the operator must answer",
            REFERENCE_INPUT_MANIFEST_ARTIFACT,
        )

    reference_id = manifest.get("reference_id")
    if not isinstance(reference_id, str) or not reference_id:
        raise bound_plan._binding_issue(
            "plan-binding-unreachable",
            f"the bound {REFERENCE_INPUT_MANIFEST_ARTIFACT} carries a reference_id of "
            f"{reference_id!r}, which names no reference-input package: the checkpoint records "
            "which package its inventory answers, and there is nothing here to record",
            REFERENCE_INPUT_MANIFEST_ARTIFACT,
        )
    return dict(manifest)


def _manifest_ref(layout: session_manifest.SessionLayout, manifest: Mapping[str, Any]) -> dict:
    """The `manifest_ref` an input-checkpoint record carries: which bytes this inventory answers.

    The content hash is copied verbatim from `plan_binding.content_hashes` rather than recomputed,
    so the record names the digest the binding was *verified against* rather than a second one
    computed later from the same read.
    """
    return {
        "artifact": REFERENCE_INPUT_MANIFEST_ARTIFACT,
        "content_hash": layout.plan_binding["content_hashes"][REFERENCE_INPUT_MANIFEST_ARTIFACT],
        "reference_id": manifest["reference_id"],
    }


def _current_or_refuse(layout: session_manifest.SessionLayout, verb: str) -> dict:
    """The current input checkpoint, or `input-checkpoint-missing` naming what would create one."""
    checkpoint = checkpoint_records.current_input_checkpoint(layout)
    if checkpoint is None:
        raise WorkbenchError(
            code="input-checkpoint-missing",
            message=(
                f"this session has no input checkpoint, so {verb} is refused. The inventory is "
                "seeded from the bound reference_input_manifest by `session input-checkpoint-start`, "
                "which is what makes it a manifest-backed control rather than a list assembled by "
                "hand"
            ),
            location="input_checkpoint",
        )
    return checkpoint


def _closed_checkpoint_issue(checkpoint: Mapping[str, Any], verb: str) -> Optional[Issue]:
    """`input-checkpoint-closed` when `checkpoint` may not be written to any more, else `None`.

    Closing is terminal for that record -- the same rule `trial_service._closed_trial_issue` applies
    to a trial, and asked in one place for its reason: a re-run of the inventory is a **new** record
    carrying `supersedes`, never a reopening of this one, because an earlier audit entry names the
    bytes this record already committed.
    """
    if checkpoint["status"] != assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS:
        return None
    return assessment_session._issue(
        "input-checkpoint-closed",
        f"the input checkpoint {checkpoint['input_checkpoint_id']!r} was closed at "
        f"{checkpoint.get('closed_at')!r}, so {verb} is refused: closing is terminal for a "
        "checkpoint, and a re-run of the inventory is a new checkpoint carrying `supersedes` rather "
        "than an edit of this one.",
        location="input_checkpoint",
    )


def _consequences_data(checkpoint: Mapping[str, Any]) -> dict:
    """:class:`input_checkpoint.Consequences` as a plain JSON object.

    `Result.data` is JSON-serializable by construction -- it crosses M2Db's process boundary -- and a
    frozen dataclass is neither `json.dumps`-able nor transportable, so the derivation is projected
    here rather than handed over, exactly as `trial_service._independence_data` projects one
    classification. All seven facts are carried: the five id groups partition the inventory, and the
    two statements are the only ones `docs/assessment-methodology.md` derives from the observed
    states. **Derived on every read and stored nowhere** -- see the module docstring.
    """
    derived = input_checkpoint.consequences(checkpoint)
    return {
        "exact": list(derived.exact),
        "accepted_lossy": list(derived.accepted_lossy),
        "missing": list(derived.missing),
        "uninspectable": list(derived.uninspectable),
        "unrecorded": list(derived.unrecorded),
        "preparation_status": derived.preparation_status,
        "dependent_tests_status": derived.dependent_tests_status,
    }


def _commit_input_checkpoint(
    root: Path,
    layout: session_manifest.SessionLayout,
    *,
    record: Mapping[str, Any],
    operation_type: str,
    actor: str,
    detail: Mapping[str, Any],
    refusal: str,
) -> Result:
    """Write `record` into its own slot and commit it: how all three verbs of this module end.

    `detail` is what the audit entry says of this act; the content hash is added to it here, as its
    last key. `refusal` opens the message of a record that is not schema-valid.

    Returns the refusal, or a success with `session`, `object`, `path` and `content_hash`, from which
    each verb builds what it reports. Called inside the caller's lock and its `except WorkbenchError`.
    """
    # Hashed before it is written, then the operation minted, then validated, then written --
    # `trial_service._commit_trial`'s ordering, kept for its reasons: a document the canonical-JSON
    # encoder cannot represent is refused with the rest of the pre-write checks, and an unusable
    # `actor` is `operation-invalid` rather than surfacing as a document that is not schema-valid.
    content_hash = storage.content_digest(record)

    operation = commit.prepare_operation(
        operation_type=operation_type,
        actor=actor,
        detail={**detail, "content_hash": content_hash},
    )

    invalid = checkpoint_records._schema_refusal("input-checkpoint", record, refusal)
    if invalid is not None:
        return Result.failure(invalid)

    checkpoint_object = assessment_session._input_checkpoint_object_name(
        record["input_checkpoint_id"]
    )
    result = session_commit.commit_documents(
        root,
        layout=layout,
        operation=operation,
        documents={checkpoint_object: (assessment_session.CHECKPOINTS_CATEGORY, record)},
    )
    if not result.ok:
        return result

    return Result.success(
        {
            "session": result.data["session"],
            "object": checkpoint_object,
            "path": result.data["objects"][checkpoint_object],
            "content_hash": content_hash,
        }
    )


def _start_refusal(
    layout: session_manifest.SessionLayout, supersedes: Optional[str]
) -> Optional[Issue]:
    """Why a new record may not be started beside, or in place of, the current one, else `None`."""
    current = checkpoint_records.current_input_checkpoint(layout)
    if supersedes is not None:
        if not session_manifest._tracks_input_checkpoint(layout, supersedes):
            return assessment_session._issue(
                "input-checkpoint-missing",
                f"this session tracks no input checkpoint with the id {supersedes!r}. "
                "A re-run supersedes the record `session input-checkpoint-start` "
                "already minted an id for.",
                location="supersedes",
            )
        if current is None or current["input_checkpoint_id"] != supersedes:
            return assessment_session._issue(
                "input-checkpoint-exists",
                f"this session's current input checkpoint is "
                f"{None if current is None else current['input_checkpoint_id']!r}, not "
                f"{supersedes!r}: a re-run supersedes the record that is current, "
                "because superseding any other would leave two records nothing "
                "supersedes and no single answer to what this session's inventory is.",
                location="supersedes",
            )
    elif current is not None:
        return assessment_session._issue(
            "input-checkpoint-exists",
            f"this session already has the input checkpoint "
            f"{current['input_checkpoint_id']!r} (status "
            f"{current['status']!r}). There is one input checkpoint per session -- it "
            "is about the reference-input manifest rather than about any trial -- so a "
            "re-run of the inventory is `--supersedes "
            f"{current['input_checkpoint_id']}` rather than a second record beside it.",
            location="input_checkpoint",
        )
    return None


def _seeded_checkpoint(
    layout: session_manifest.SessionLayout,
    manifest: Mapping[str, Any],
    *,
    performed_by: str,
    supersedes: Optional[str],
) -> dict[str, Any]:
    """A new in-progress record over `manifest`'s inventory, with an id of its own and no answers."""
    checkpoint: dict[str, Any] = {
        "input_checkpoint_id": assessment_session.INPUT_CHECKPOINT_ID_PREFIX + uuid.uuid4().hex,
        # The session this record belongs to, so a checkpoint copied whole into another
        # session is refused on the read rather than resolving there.
        "session_id": layout.session_id,
        "manifest_ref": _manifest_ref(layout, manifest),
        "status": assessment_session.INPUT_CHECKPOINT_IN_PROGRESS_STATUS,
        "facts": input_checkpoint.seed_facts(manifest),
        "performed_by": performed_by,
        "recorded_at": commit._now_utc_iso(),
    }
    if supersedes is not None:
        checkpoint["supersedes"] = supersedes
    return checkpoint


def start_input_checkpoint(
    root: Union[str, Path],
    *,
    performed_by: str,
    actor: str,
    supersedes: Optional[str] = None,
) -> Result:
    """Seed this session's manifest-backed input checkpoint from the bound reference-input manifest.

    Writes an `in-progress` input-checkpoint record carrying one `facts[]` entry per
    `selected_facts[]` entry of the bound `reference_input_manifest` -- each with that fact's
    `canonical_id`, `layer`, `fact_kind` and `content_digest` copied verbatim and **no observed
    state** -- and tracks it under a slot of its own, which `input-fact` and `input-checkpoint-close`
    then write new content-addressed versions into. Absence of `state` is what "unanswered" means, so
    a seeded entry carries no null and no "unknown" member.

    **The manifest is read through the plan binding**, so its bytes are re-hashed against
    `plan_binding.content_hashes` before anything is seeded and a bundle edited after the freeze is
    `plan-binding-drift` rather than a silently different inventory.

    `supersedes` re-runs the inventory: a **new** record with its own id, seeded afresh, which becomes
    the session's current input checkpoint immediately. Both records stay tracked and on disk --
    nothing here is ever deleted, and an earlier audit entry names the bytes of the one superseded.
    It must name the record that is *current*: superseding an already-superseded one would leave two
    records nothing supersedes, and "the session's current input checkpoint" would stop having one
    answer.

    `performed_by` is a **participant id** resolved against the frozen register and held to the
    `operator` role (`docs/assessment-methodology.md` step 4: *"the operator ... records the input
    checkpoint"*); `actor` is who ran the command and is what the audit trail records. The two are
    different facts and cannot be one field, exactly as on every trial verb.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`,
    `plan-binding-unreachable` (a bundle that is gone, unreadable, or selects no facts at all),
    `plan-binding-drift`, `input-checkpoint-exists` (a current checkpoint and no `--supersedes`, or a
    `--supersedes` naming a record that is not the current one), `input-checkpoint-missing` (a
    `--supersedes` this session tracks no record for), `input-checkpoint-invalid`,
    `input-checkpoint-session-mismatch`, `participant-unknown`, `role-not-held`, and whatever the
    commit protocol refuses with. Commits with the session's status unchanged: recording does not
    move a session's lifecycle, and `open` is where it already is.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "starting the input checkpoint"
            )
            if not_open is not None:
                return Result.failure(not_open)

            # `start_trial`'s order over this verb's own questions: what is being inventoried (the
            # bound manifest), what it replaces (the current record), and by whom (the register) --
            # all three before anything is written, so every refusal below leaves the store
            # untouched.
            manifest = _bound_reference_input_manifest(layout)

            refusal = _start_refusal(layout, supersedes)
            if refusal is not None:
                return Result.failure(refusal)

            register = participant_register.load_participant_register(layout)
            participant_register.resolve_attribution(
                register,
                performed_by=performed_by,
                required_role=INPUT_CHECKPOINT_PERFORMER_ROLE,
            )

            checkpoint = _seeded_checkpoint(
                layout, manifest, performed_by=performed_by, supersedes=supersedes
            )
            committed = _commit_input_checkpoint(
                root,
                layout,
                record=checkpoint,
                operation_type=assessment_session.INPUT_CHECKPOINT_STARTED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "input_checkpoint_id": checkpoint["input_checkpoint_id"],
                    "performed_by": performed_by,
                    "manifest_content_hash": checkpoint["manifest_ref"]["content_hash"],
                    "fact_count": len(checkpoint["facts"]),
                    "supersedes": supersedes,
                },
                refusal="refusing to seed an input checkpoint that is not schema-valid: ",
            )
            if not committed.ok:
                return committed

            return Result.success(
                {
                    "session": committed.data["session"],
                    "input_checkpoint_id": checkpoint["input_checkpoint_id"],
                    "status": checkpoint["status"],
                    "manifest_ref": dict(checkpoint["manifest_ref"]),
                    "fact_count": len(checkpoint["facts"]),
                    # What is still to answer, from the same function `input-checkpoint-close`
                    # refuses on: a caller is told what remains rather than having to derive it.
                    "unrecorded": list(input_checkpoint.unrecorded(checkpoint)),
                    "performed_by": performed_by,
                    "supersedes": supersedes,
                    "object": committed.data["object"],
                    "path": committed.data["path"],
                    "content_hash": committed.data["content_hash"],
                }
            )
    except WorkbenchError as exc:
        return exc.as_result()


def _fact_index(checkpoint: Mapping[str, Any], canonical_id: str) -> int:
    """Where `canonical_id` sits in this checkpoint's inventory, or `input-fact-unknown`.

    Judged against the **record**, which is the frozen manifest's `selected_facts[]` copied verbatim
    at seeding time -- so "a fact the manifest does not select" and "a fact this inventory does not
    carry" are the same question, asked of the document the answer is written into. That is what
    makes the checkpoint a control: the operator cannot answer a fact the frozen bundle never
    selected.
    """
    for index, fact in enumerate(checkpoint["facts"]):
        if fact.get("canonical_id") == canonical_id:
            return index
    raise WorkbenchError(
        code="input-fact-unknown",
        message=(
            f"the input checkpoint {checkpoint['input_checkpoint_id']!r} carries no reference fact "
            f"with the canonical id {canonical_id!r}. Its inventory is the bound "
            f"{REFERENCE_INPUT_MANIFEST_ARTIFACT}'s selected_facts, seeded at "
            "`input-checkpoint-start`: what the frozen bundle selects is the whole of what may be "
            "answered"
        ),
        location="canonical_id",
    )


def _tolerance_fields(
    tolerance_claim: Optional[Mapping[str, Any]], manifest: Mapping[str, Any]
) -> dict:
    """The `tolerance_claim`/`tolerance_reasons` pair one recorded fact carries, or `{}`.

    **`tolerance_reasons` is populated from
    :func:`input_checkpoint.declared_tolerance_reasons`** -- the same function
    :func:`input_checkpoint.fact_issues` checks the written value against. One rule, one spelling:
    a service that walked `coverage_gaps[]` itself would write a record that fails its own rule the
    moment it is read back. **Every** matching gap's reason is copied, in manifest order, because
    several gaps may share one claim pair and M2's frozen `coverage_gap` shape carries no finer key.

    A claim naming a pair the frozen manifest does not declare yields no reasons and therefore no
    `tolerance_reasons` key, which `fact_issues` reports as `tolerance-claim-undeclared`: this
    function shapes the record, and the refusal stays the pure module's.

    The pair is rebuilt from `layer`/`operation` rather than copied whole, so a caller's extra keys
    cannot reach a document `tolerance_claim`'s `unevaluatedProperties: false` would then refuse --
    and a *missing* half stays missing, which is what makes a malformed claim reportable as malformed
    rather than as something else.
    """
    if tolerance_claim is None:
        return {}
    if not isinstance(tolerance_claim, Mapping):
        return {"tolerance_claim": tolerance_claim}

    claim = {key: tolerance_claim[key] for key in ("layer", "operation") if key in tolerance_claim}
    fields: dict = {"tolerance_claim": claim}
    layer = claim.get("layer")
    operation = claim.get("operation")
    if isinstance(layer, str) and layer and isinstance(operation, str) and operation:
        reasons = input_checkpoint.declared_tolerance_reasons(
            manifest, layer=layer, operation=operation
        )
        if reasons:
            fields["tolerance_reasons"] = list(reasons)
    return fields


def _fact_refusal(canonical_id: str, issues: Sequence[str]) -> Issue:
    """The one refusal a fact's rule violations produce, naming every one of them.

    Two codes over one rule table: `input-fact-tolerance-invalid` when *every* issue is about the
    declared-before-freeze tolerance, `input-fact-invalid` otherwise. The split is by issue rather
    than by field so an operator who mistyped two things is told both at once rather than made to
    re-run the verb per field -- and the codes stay the ones the plan's table names.

    `issues` must be non-empty, and the guard says so rather than leaving it to the subset test:
    the empty set is a subset of every set, so a call with nothing to report would come back as
    `input-fact-tolerance-invalid` -- a refusal naming a fault about a fault nobody found. The one
    caller guards on `if issues:` today; this makes the requirement the function's own.
    """
    issues = tuple(issues)
    if not issues:
        raise WorkbenchError(
            code="input-fact-invalid",
            message=(
                f"refusing to build a refusal for the reference fact {canonical_id!r} with no rule "
                "violations to name. A refusal names what is wrong; one that names nothing is a "
                "record of nothing"
            ),
            location="input_fact",
        )

    code = (
        "input-fact-tolerance-invalid"
        if set(issues) <= _TOLERANCE_FACT_ISSUES
        else "input-fact-invalid"
    )
    return assessment_session._issue(
        code,
        f"refusing to record the reference fact {canonical_id!r}: {list(issues)!r}. The rules are "
        "`tools/assessment/input_checkpoint.py`'s, applied to what would be written -- so a record "
        "this session commits is one it can read back without contradicting itself.",
        location="input_fact",
    )


def _answered_fact(
    seeded: Mapping[str, Any],
    manifest: Mapping[str, Any],
    *,
    state: str,
    inspection_method: str,
    evidence_refs: Sequence[str],
    recorded_by: str,
    expected_sut_id: Optional[str],
    mapping_rule: Optional[str],
    tolerance_claim: Optional[Mapping[str, Any]],
    note: Optional[str],
) -> dict[str, Any]:
    """The entry that replaces `seeded`: what the manifest selected, and this answer to it.

    An optional field the answer does not give is absent, never null. Whether the answer is complete
    is :func:`input_checkpoint.fact_issues`' question, asked of what this returns.
    """
    recorded_at = commit._now_utc_iso()
    # Rebuilt from the seeded fields rather than merged into the entry as it stands: a re-record
    # replaces the answer, and a field of a superseded answer surviving it would be a record nobody
    # wrote.
    fact = {
        field: seeded[field] for field in input_checkpoint.SEEDED_FACT_FIELDS if field in seeded
    }
    fact["state"] = state
    if expected_sut_id is not None:
        fact["expected_sut_id"] = expected_sut_id
    if mapping_rule is not None:
        fact["mapping_rule"] = mapping_rule
    fact["inspection_method"] = inspection_method
    fact.update(_tolerance_fields(tolerance_claim, manifest))
    fact["evidence_refs"] = list(evidence_refs)
    fact["recorded_by"] = recorded_by
    fact["recorded_at"] = recorded_at
    if note is not None:
        fact["notes"] = note
    return fact


def _answer_refusal(
    layout: session_manifest.SessionLayout, manifest: Mapping[str, Any], fact: Mapping[str, Any]
) -> Optional[Issue]:
    """Why `fact` may not be recorded, else `None`: is it complete, what does it cite, and by whom.

    An incomplete answer is returned as one refusal naming every fault. An intake this session does
    not track, and a recorder the register does not support, are raised by the functions that own
    those two questions.
    """
    issues = input_checkpoint.fact_issues(fact, manifest=manifest)
    if issues:
        return _fact_refusal(fact["canonical_id"], issues)

    # Asked of the session manifest through `session_manifest._tracks_evidence`, and through
    # `trial_service`'s own spelling of the question: a fact citing an intake that does not exist
    # would be a record whose "supporting evidence by stable reference" resolves to nothing, and two
    # services refusing that with two messages would be one rule with two spellings.
    trial_service._check_evidence_refs(layout, fact["evidence_refs"])

    register = participant_register.load_participant_register(layout)
    participant_register.resolve_attribution(
        register,
        performed_by=fact["recorded_by"],
        required_role=INPUT_CHECKPOINT_PERFORMER_ROLE,
    )
    return None


def _with_fact(
    checkpoint: Mapping[str, Any], index: int, fact: Mapping[str, Any]
) -> dict[str, Any]:
    """A copy of `checkpoint` whose entry at `index` is `fact`."""
    facts = list(checkpoint["facts"])
    facts[index] = fact
    return {**checkpoint, "facts": facts}


def _fact_detail(checkpoint: Mapping[str, Any], fact: Mapping[str, Any]) -> dict[str, Any]:
    """What the audit entry of one recorded fact says, the content hash aside."""
    return {
        "input_checkpoint_id": checkpoint["input_checkpoint_id"],
        "canonical_id": fact["canonical_id"],
        "state": fact["state"],
        "recorded_by": fact["recorded_by"],
        "evidence_refs": list(fact["evidence_refs"]),
    }


def _recorded_fact_data(
    committed: Mapping[str, Any], checkpoint: Mapping[str, Any], fact: Mapping[str, Any]
) -> dict[str, Any]:
    """What :func:`record_input_fact` reports, over the `checkpoint` as it was committed."""
    return {
        "session": committed["session"],
        "input_checkpoint_id": checkpoint["input_checkpoint_id"],
        "canonical_id": fact["canonical_id"],
        "state": fact["state"],
        # The entry as recorded, so a caller sees the `tolerance_reasons` the service
        # copied out of the frozen bundle rather than only what it supplied.
        "fact": dict(fact),
        "unrecorded": list(input_checkpoint.unrecorded(checkpoint)),
        "object": committed["object"],
        "path": committed["path"],
        "content_hash": committed["content_hash"],
    }


def record_input_fact(
    root: Union[str, Path],
    *,
    canonical_id: str,
    state: str,
    inspection_method: str,
    evidence_refs: Sequence[str],
    recorded_by: str,
    actor: str,
    expected_sut_id: Optional[str] = None,
    mapping_rule: Optional[str] = None,
    tolerance_claim: Optional[Mapping[str, Any]] = None,
    note: Optional[str] = None,
) -> Result:
    """Record what the operator observed of one selected reference fact in the SUT.

    One commit per fact, writing a new content-addressed version of the checkpoint document into the
    slot `input-checkpoint-start` opened and repointing the manifest entry at it. The previous
    version is orphaned rather than deleted, which is the participant register's own versioning rule
    and is kept for its reason: deleting it would remove content an earlier audit entry names.

    Acts on the session's **current** input checkpoint -- see
    :func:`checkpoint_records.current_input_checkpoint` -- so it takes no id: there is one input
    checkpoint per session, and a re-run is a new record that becomes current the moment it is
    committed.

    `state` is one of M1's frozen `input_checkpoint_state` members, and what each requires is
    :func:`input_checkpoint.fact_issues`' table rather than this function's: an `inspection_method`
    and at least one evidence reference for *every* state including `exact`, an `expected_sut_id` or
    a `mapping_rule` (at least one -- a rule and the id it produced are different facts, and
    recording both is not a contradiction), and for `accepted-lossy` a `tolerance_claim` naming the
    `{layer, operation}` pair of a `coverage_gaps[]` entry the **frozen** manifest actually carries.
    Every matching gap's `reason` is copied into `tolerance_reasons` verbatim.

    **A fact may be recorded again while the checkpoint is in progress**, which replaces the answer
    rather than merging with it -- a `tolerance_claim` from a superseded answer does not survive a
    re-record as `exact`. Nothing is lost: the previous version of the document stays on disk and
    both acts are in the audit trail. After the close, `input-checkpoint-closed` refuses.

    `recorded_by` is the participant who made *this* observation, resolved against the frozen
    register and held to the `operator` role -- per fact rather than per checkpoint, so an inventory
    carried across a shift change stays attributable to whoever actually looked.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`,
    `input-checkpoint-missing`, `input-checkpoint-closed`, `input-checkpoint-invalid`,
    `input-checkpoint-session-mismatch`, `plan-binding-unreachable`, `plan-binding-drift`,
    `input-fact-unknown`, `input-fact-invalid`, `input-fact-tolerance-invalid`, `evidence-unknown`,
    `participant-unknown`, `role-not-held`, and whatever the commit protocol refuses with.
    """
    root = Path(root)
    # De-duplicated for `checkpoint_records._cited`'s stated reason, exactly as every citation list
    # of the checkpoint services is: an item named twice is one item this fact rests on, not two.
    evidence_refs = checkpoint_records._cited(evidence_refs)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "recording an input-checkpoint fact"
            )
            if not_open is not None:
                return Result.failure(not_open)

            # `record_action`'s order over this verb's questions: what is being answered (the
            # checkpoint and the frozen manifest it is an inventory of), whether the answer is
            # complete (the pure rules), what it cites (the evidence), and by whom (the register) --
            # all of it before the first write.
            checkpoint = _current_or_refuse(layout, "recording an input-checkpoint fact")

            closed = _closed_checkpoint_issue(checkpoint, "recording a fact")
            if closed is not None:
                return Result.failure(closed)

            manifest = _bound_reference_input_manifest(layout)
            index = _fact_index(checkpoint, canonical_id)
            fact = _answered_fact(
                checkpoint["facts"][index],
                manifest,
                state=state,
                inspection_method=inspection_method,
                evidence_refs=evidence_refs,
                recorded_by=recorded_by,
                expected_sut_id=expected_sut_id,
                mapping_rule=mapping_rule,
                tolerance_claim=tolerance_claim,
                note=note,
            )
            refusal = _answer_refusal(layout, manifest, fact)
            if refusal is not None:
                return Result.failure(refusal)

            updated = _with_fact(checkpoint, index, fact)
            committed = _commit_input_checkpoint(
                root,
                layout,
                record=updated,
                operation_type=assessment_session.INPUT_FACT_RECORDED_OPERATION_TYPE,
                actor=actor,
                detail=_fact_detail(updated, fact),
                refusal=(
                    "refusing to record a fact that would leave the input checkpoint not "
                    "schema-valid: "
                ),
            )
            if not committed.ok:
                return committed

            return Result.success(_recorded_fact_data(committed.data, updated, fact))
    except WorkbenchError as exc:
        return exc.as_result()


def _incomplete_refusal(checkpoint: Mapping[str, Any]) -> Optional[Result]:
    """`input-checkpoint-incomplete` naming every unanswered fact, else `None`.

    A `Result` rather than an `Issue`, because this refusal carries data: what is still to answer.
    """
    unrecorded = input_checkpoint.unrecorded(checkpoint)
    if not unrecorded:
        return None
    return Result.failure(
        assessment_session._issue(
            "input-checkpoint-incomplete",
            f"the input checkpoint {checkpoint['input_checkpoint_id']!r} still has "
            f"{len(unrecorded)} unanswered reference fact(s): {list(unrecorded)!r}. The "
            "inventory is the frozen reference_input_manifest's, so the checkpoint "
            "closes when every fact it selects has been observed -- not when the "
            "operator has answered the ones they remember.",
            location="input_checkpoint",
        ),
        data={
            "input_checkpoint_id": checkpoint["input_checkpoint_id"],
            "status": checkpoint["status"],
            "fact_count": len(checkpoint["facts"]),
            "unrecorded": list(unrecorded),
        },
    )


def close_input_checkpoint(root: Union[str, Path], *, actor: str) -> Result:
    """Close this session's input checkpoint, once every selected fact has been answered.

    **Terminal for that record**: after it, `input-fact` and a second close alike refuse with
    `input-checkpoint-closed`, and a re-run of the inventory is a new record carrying `supersedes`.

    **It refuses while any seeded fact is unrecorded** (`input-checkpoint-incomplete`) and names
    every one, which is the whole of what makes this a manifest-backed control: the operator cannot
    finish by answering the facts they remember. "Unrecorded" is
    :func:`input_checkpoint.unrecorded`'s answer, which counts a fact carrying a `state` outside M1's
    frozen four as unanswered -- those four are the whole of what the methodology says an operator
    can observe, and closing an inventory over a word nothing defines would be a close in name only.

    No `--confirm`: what the close changes is one record's own lifecycle, exactly as `trial-close`
    does -- but unlike a trial, an input checkpoint is re-runnable by superseding it, so nothing here
    becomes unrecordable. The consequential act this session builds towards is `session close`, which
    requires this one to have happened.

    Reports the derived :func:`input_checkpoint.consequences` of the finished inventory -- what is
    `missing` (a transfer/preparation `Fail`) and what is `uninspectable` (dependent tests
    `Blocked`) -- recomputed from the committed record and **stored nowhere**.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`,
    `input-checkpoint-missing`, `input-checkpoint-closed`, `input-checkpoint-incomplete`,
    `input-checkpoint-invalid`, `input-checkpoint-session-mismatch`, and whatever the commit protocol
    refuses with.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "closing the input checkpoint"
            )
            if not_open is not None:
                return Result.failure(not_open)

            checkpoint = _current_or_refuse(layout, "closing the input checkpoint")

            closed = _closed_checkpoint_issue(checkpoint, "closing it again")
            if closed is not None:
                return Result.failure(closed)

            incomplete = _incomplete_refusal(checkpoint)
            if incomplete is not None:
                return incomplete

            closed_at = commit._now_utc_iso()
            updated = dict(checkpoint)
            updated["status"] = assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS
            updated["closed_at"] = closed_at

            committed = _commit_input_checkpoint(
                root,
                layout,
                record=updated,
                operation_type=assessment_session.INPUT_CHECKPOINT_CLOSED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "input_checkpoint_id": updated["input_checkpoint_id"],
                    "fact_count": len(updated["facts"]),
                    "closed_at": closed_at,
                },
                refusal=(
                    "refusing to close an input checkpoint into a record that is not schema-valid: "
                ),
            )
            if not committed.ok:
                return committed

            return Result.success(
                {
                    "session": committed.data["session"],
                    "input_checkpoint_id": updated["input_checkpoint_id"],
                    "status": updated["status"],
                    "closed_at": closed_at,
                    "fact_count": len(updated["facts"]),
                    "consequences": _consequences_data(updated),
                    "object": committed.data["object"],
                    "path": committed.data["path"],
                    "content_hash": committed.data["content_hash"],
                }
            )
    except WorkbenchError as exc:
        return exc.as_result()
