"""The recorded resolution of one evidence conflict (M3A-2b).

**A resolution is verified rather than accepted.** :func:`record_resolution` records what an
assessor states about one conflicting pair, and *checks* it: the pair must be one
`precedence_with_resolutions` still reports as standing over the cited checkpoint's own evidence
(`conflict-not-unresolved`), and a `subject-mismatch` basis must be borne out by the digests on the
record -- the checkpoint's `subject_artifact_digest` bound by exactly one of the pair, which is what
`governing` then names (`resolution-basis-unsupported`). The other basis, `unresolvable`, settles
nothing on purpose: it covers no pair and pins every checkpoint citing it to `Blocked`. There is no
third basis, because a basis the service could only take on trust would be the assertion G2 exists
to forbid one layer up. The record is a **separate, later** one: nothing here edits the checkpoint it
cites, exactly as nothing edits an intake a correction supersedes.

What the four checkpoint services share, the service contract and the import direction, is stated in
`checkpoint_service`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import admissibility
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_rules,
    commit,
    lock,
    participant_register,
    session_commit,
    session_manifest,
    storage,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError


def resolution_bases() -> tuple[str, ...]:
    """The closed set of conflict-resolution bases, read from `catalog/vocabulary.yaml`.

    The two things an assessor may honestly say about a pair of equally authoritative admissible
    intakes binding different `artifact_digest` values, and what `session evidence-resolve`'s
    `--basis` offers. `evidence-resolution-record.schema.json` `$ref`s the same term and
    `admissibility.CONFLICT_RESOLUTION_BASES` is the pure module's Python-side spelling of it, held
    equal to the catalog by a test of its own -- so the parser's set and the coverage rules' set
    cannot drift. A function, lazy, for :func:`input_checkpoint_service.input_checkpoint_states`'
    reason.
    """
    return assessment_session._vocabulary_terms("conflict_resolution_basis")


# --------------------------------------------------------------------------
# The recorded conflict resolution: what an assessor may state, and what is verified
# --------------------------------------------------------------------------


def _standing_pair(
    verdict: admissibility.Precedence, first: str, second: str
) -> Optional[tuple[str, str]]:
    """The pair `verdict` reports as unresolved that is `{first, second}`, **in its own reported
    order**, or `None` when the rules report no such pair.

    Matched unordered and written back ordered, which are two halves of one rule.
    `admissibility._covering_loser` compares a recorded pair unordered -- a conflict between two
    items is one conflict, and an order-sensitive match could leave it settled for one caller and
    standing for another -- so a record that kept the caller's order would be a second spelling of
    the same pair. The order `precedence` reports comes from the item order the derivation ran over,
    which is the checkpoint's own citation order: arbitrary but stable, so two reads of an unchanged
    session agree.
    """
    named = {first, second}
    for pair in verdict.unresolved:
        if set(pair) == named:
            return pair
    return None


def _subject_mismatch_governing(
    pair: Sequence[str], intakes: Mapping[str, Any], subject: str
) -> Optional[str]:
    """The one item of `pair` that binds the checkpoint's `subject` digest, or `None` when neither
    does.

    **This is what makes `subject-mismatch` a fact the service checks rather than a preference it
    takes on trust.** The basis says the two items are statements about two different states of the
    artifact and the checkpoint's claim is about one of them; the checkpoint carries which state
    that is, so the question has an answer on the record.

    The both-bind case is guarded rather than answered, because it is unreachable:
    `admissibility._conflicting_pairs` pairs only candidates whose `artifact_digest` values
    *differ*, so two items of one unresolved pair can never both bind one digest. The guard says
    that where a reader would otherwise ask, and a test pretending to reach it would be asserting
    against a state the rules cannot produce.

    Spelled as a raise rather than as a bare `assert`, deliberately: this is a service path, and
    `python -O` strips an `assert` entirely -- a guard that exists only in unoptimized runs is a
    guard the deployed instrument does not have. `WorkbenchError` also keeps it inside the verb's
    own `except WorkbenchError`, so the impossible state is reported as a refusal naming the
    condition rather than escaping to the CLI's exit 3.
    """
    binding = [ref for ref in pair if admissibility._artifact_digest(intakes.get(ref)) == subject]
    if not binding:
        return None
    if len(binding) != 1:
        raise WorkbenchError(
            code="resolution-basis-unsupported",
            message=(
                "both items of an unresolved pair bind the subject digest, which "
                "admissibility._conflicting_pairs cannot produce: it pairs only candidates whose "
                "artifact_digest values differ"
            ),
            location="basis",
        )
    return binding[0]


def _basis_refusal(basis: str) -> Optional[Issue]:
    """Why `basis` is not one a conflict may be resolved on, else `None`."""
    if basis in admissibility.CONFLICT_RESOLUTION_BASES:
        return None
    # Checked here rather than only at the schema boundary below, because everything
    # after it branches on it: an unknown basis would otherwise fall past the
    # verification a known one gets and be refused for the wrong reason.
    return assessment_session._issue(
        "resolution-invalid",
        f"{basis!r} is not one of the two bases a conflict may be resolved on "
        f"({sorted(admissibility.CONFLICT_RESOLUTION_BASES)!r}). The set is closed "
        "in `catalog/vocabulary.yaml` at two: there is no `superseded` basis, "
        "because supersession is already `evidence-add --supersedes` and the rules "
        "report no conflict over a superseded item; and there is no free-text "
        "basis, because an instrument whose own operator may assert a conflict "
        "away fails the standard it applies to the SUT.",
        location="basis",
    )


def _checkpoint_precedence(
    layout: session_manifest.SessionLayout, checkpoint_ref: str, checkpoint: Mapping[str, Any]
) -> tuple[dict, list, admissibility.Precedence]:
    """What the rules say today over the evidence `checkpoint` cites, for the claim it makes.

    Returns the participant register the derivation read, the cited items and the verdict over them,
    with the resolutions that checkpoint already cites applied. A record that cannot be read is
    raised by the reader that owns it.
    """
    cited = checkpoint_records._cited(checkpoint["evidence_refs"])
    checkpoint_refs = (checkpoint_ref,) + checkpoint_records._supersedes_chain(
        layout, checkpoint.get("supersedes")
    )
    cited_resolutions = checkpoint_rules._bound_resolutions(
        layout,
        checkpoint_records._cited(checkpoint["resolution_refs"]),
        checkpoint_refs=checkpoint_refs,
        subject_artifact_digest=checkpoint.get("subject_artifact_digest"),
    )
    register = participant_register.load_participant_register(layout)
    items = checkpoint_rules._cited_items(
        layout,
        evidence_refs=cited,
        register=register,
        trials=trial_records.load_trials(layout),
        trial_ref=checkpoint["trial_ref"],
        checkpoint_refs=checkpoint_refs,
    )
    verdict = admissibility.precedence_with_resolutions(
        claim_type=checkpoint["claim_type"], items=items, resolutions=cited_resolutions
    )
    return register, items, verdict


def _not_standing_issue(
    verdict: admissibility.Precedence,
    checkpoint_ref: str,
    checkpoint: Mapping[str, Any],
    named: tuple[str, str],
) -> Issue:
    """The refusal of a pair the caller `named` and :func:`_standing_pair` does not find."""
    return assessment_session._issue(
        "conflict-not-unresolved",
        f"the rules report no standing conflict between {named[0]!r} and "
        f"{named[1]!r} for a claim of {checkpoint['claim_type']!r} on the checkpoint "
        f"{checkpoint_ref!r}. What they do report as unresolved is "
        f"{[list(standing) for standing in verdict.unresolved]!r}. A conflict is "
        "two equally authoritative admissible items **of that checkpoint's own "
        "citations** binding different artifact digests -- so an intake it never "
        "cited, one this session does not track, a pair the rules find in "
        "agreement, and a pair a resolution this checkpoint already cites has "
        "settled are all of them nothing to resolve.",
        location="conflict",
    )


def _governing_for_basis(
    basis: str,
    governing: Optional[str],
    checkpoint_ref: str,
    checkpoint: Mapping[str, Any],
    *,
    pair: Sequence[str],
    items: Sequence[admissibility.EvidenceItem],
) -> Union[str, Issue, None]:
    """The governing item the record may name for `basis`, or why the basis is not borne out.

    `governing` is the caller's nomination. For `subject-mismatch` the answer is the item the digests
    name, whether or not it was nominated; for `unresolvable` it is `None`, because there is none.
    """
    if basis == admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH:
        subject = checkpoint.get("subject_artifact_digest")
        if subject is None:
            return assessment_session._issue(
                "resolution-basis-unsupported",
                f"the checkpoint {checkpoint_ref!r} carries no "
                "`subject_artifact_digest`, so nothing on the record says which state "
                "of the artifact its claim is about -- and a `subject-mismatch` "
                "resolution is exactly the statement that the claim is about one of "
                "the two states the conflicting items describe. Re-record the "
                "checkpoint naming the subject digest, or resolve the conflict as "
                f"{admissibility.RESOLUTION_BASIS_UNRESOLVABLE!r}.",
                location="basis",
            )
        intakes = {item.intake_id: item.intake for item in items}
        verified = _subject_mismatch_governing(pair, intakes, subject)
        if verified is None:
            return assessment_session._issue(
                "resolution-basis-unsupported",
                f"neither {pair[0]!r} nor {pair[1]!r} binds the artifact digest "
                f"{subject!r} that the checkpoint {checkpoint_ref!r} says its claim is "
                "about, so neither of them is the item the claim is about and this "
                "conflict is not a subject mismatch. The two digests on the record are "
                "what settles this, never a nomination.",
                location="basis",
            )
        if governing is not None and governing != verified:
            return assessment_session._issue(
                "resolution-basis-unsupported",
                f"{governing!r} does not bind the artifact digest {subject!r} that the "
                f"checkpoint {checkpoint_ref!r} says its claim is about; {verified!r} "
                "does. The governing item is derived from the digests on the record, "
                "so a nomination the record does not bear out is refused rather than "
                "written: a resolution that took the assessor's preference on trust "
                "would be the pass by assertion this whole record exists to forbid.",
                location="governing",
            )
        return verified
    if governing is not None:
        return assessment_session._issue(
            "resolution-basis-unsupported",
            f"an {admissibility.RESOLUTION_BASIS_UNRESOLVABLE!r} resolution names no "
            f"governing item, and this one names {governing!r}. That is what makes it "
            "unresolvable: it records that neither the rules nor the recorded facts "
            "settle the conflict, so naming the winner of it would contradict the "
            "record in the same breath. Every checkpoint citing it is pinned to "
            f"{checkpoint_rules.CHECKPOINT_BLOCKED_STATUS!r} for that reason.",
            location="governing",
        )
    return None


def _rationale_refusal(rationale: str) -> Optional[Issue]:
    """Why `rationale` gives a reviewer nothing to read, else `None`."""
    if isinstance(rationale, str) and rationale.strip():
        return None
    # The schema's `minLength: 1` refuses the empty string; a rationale of nothing but
    # whitespace is the same record with a space in it, and one code answers both.
    return assessment_session._issue(
        "resolution-invalid",
        "refusing to record a resolution with no rationale. It is required for "
        "both bases and is what makes the resolution reviewable: an "
        f"{admissibility.RESOLUTION_BASIS_UNRESOLVABLE!r} record with none says "
        "only that somebody gave up, and a "
        f"{admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH!r} record with none "
        "leaves a reader of the two digests unable to tell which state of the "
        "artifact the claim was about.",
        location="rationale",
    )


def _recorded_data(
    record: Mapping[str, Any],
    *,
    derived: Mapping[str, Any],
    content_hash: str,
    committed: Mapping[str, Any],
) -> dict[str, Any]:
    """What :func:`record_resolution` reports of the `record` that `committed` tracks."""
    resolution_object = assessment_session._resolution_object_name(record["resolution_id"])
    return {
        "session": committed["session"],
        "resolution_id": record["resolution_id"],
        "checkpoint_ref": record["checkpoint_ref"],
        "claim_type": record["claim_type"],
        "conflict": dict(record["conflict"]),
        "basis": record["basis"],
        "governing": record.get("governing"),
        "resolved_by": record["resolved_by"],
        "resolved_at": record["resolved_at"],
        # The answer as it stood **before** this record: what the assessor resolved,
        # reported and stored nowhere. The next read derives it again, with this
        # resolution among the ones applied.
        #
        # Carried under a key of its own rather than spread flat as
        # `record_checkpoint` spreads it, and the reason is `governing`: this record
        # has a field of that name meaning *the one of the pair the claim is about*,
        # while `Precedence.governing` means *the item that governs the claim*. Two
        # different questions, and one key cannot answer both -- so the derivation
        # keeps its four names together under `precedence`, where nothing shadows the
        # record's own field and a reader can see which answer they are reading.
        "precedence": derived,
        "object": resolution_object,
        "path": committed["objects"][resolution_object],
        "content_hash": content_hash,
    }


def _commit_resolution(
    root: Path,
    layout: session_manifest.SessionLayout,
    *,
    checkpoint_ref: str,
    claim_type: str,
    pair: Sequence[str],
    basis: str,
    governing: Optional[str],
    rationale: str,
    resolved_by: str,
    derived: Mapping[str, Any],
    actor: str,
) -> Result:
    """Write the record of a verified resolution, commit it, and report what was recorded.

    `derived` is the precedence the resolution was verified against, as plain data: what a success
    reports, and what a record that is not schema-valid is refused with. Called inside the caller's
    lock and its `except WorkbenchError`.
    """
    resolution_id = assessment_session.RESOLUTION_ID_PREFIX + uuid.uuid4().hex
    record: dict[str, Any] = {
        "resolution_id": resolution_id,
        # The session this record belongs to, so a record copied whole into another session
        # is refused on the read rather than resolving there.
        "session_id": layout.session_id,
        "checkpoint_ref": checkpoint_ref,
        "claim_type": claim_type,
        "conflict": {"first": pair[0], "second": pair[1]},
        "basis": basis,
        "rationale": rationale,
        "resolved_by": resolved_by,
        "resolved_at": commit._now_utc_iso(),
    }
    if governing is not None:
        record["governing"] = governing

    content_hash = storage.content_digest(record)
    operation = commit.prepare_operation(
        operation_type=assessment_session.RESOLUTION_RECORDED_OPERATION_TYPE,
        actor=actor,
        detail={
            "resolution_id": resolution_id,
            "checkpoint_ref": checkpoint_ref,
            "claim_type": claim_type,
            "conflict": [pair[0], pair[1]],
            "basis": basis,
            "governing": governing,
            "resolved_by": resolved_by,
            "content_hash": content_hash,
        },
    )

    invalid = checkpoint_records._schema_refusal(
        "resolution",
        record,
        "refusing to record a resolution that is not schema-valid: ",
    )
    if invalid is not None:
        return Result.failure(invalid, data={"precedence": derived})

    result = session_commit.commit_documents(
        root,
        layout=layout,
        operation=operation,
        documents={
            assessment_session._resolution_object_name(resolution_id): (
                assessment_session.RESOLUTIONS_CATEGORY,
                record,
            )
        },
    )
    if not result.ok:
        return result

    return Result.success(
        _recorded_data(record, derived=derived, content_hash=content_hash, committed=result.data)
    )


def record_resolution(
    root: Union[str, Path],
    *,
    checkpoint_ref: str,
    conflict_first: str,
    conflict_second: str,
    basis: str,
    rationale: str,
    resolved_by: str,
    actor: str,
    governing: Optional[str] = None,
) -> Result:
    """Record an assessor's resolution of one evidence conflict, against the checkpoint it is for.

    `admissibility.precedence` has reported `unresolved` pairs since M3A-2a with no production
    caller, and its own docstring named this milestone as what turns them into a record. This is
    that caller. **A resolution is a separate, later record**: nothing here edits the checkpoint it
    cites -- a correction takes effect by supersession, so the sequence is record the checkpoint
    `Blocked`, record the resolution against it, then record a **new** checkpoint carrying
    `supersedes` and `resolution_refs`, which may now reach `Pass`.

    **The conflict is verified, not accepted.** The answer is re-derived over the *cited
    checkpoint's* own evidence -- each item classified against that checkpoint's trial, through
    `evidence_service._derive_admissibility`, with the checkpoint's id and its whole `supersedes`
    chain as the binding dimension -- and handed to `admissibility.precedence_with_resolutions`
    together with the resolutions that checkpoint already cites. Unless the named pair is one that
    function reports as **still standing**, this refuses `conflict-not-unresolved` and names what
    the rules do report. An assessor may not resolve a conflict the rules never had, and may not
    resolve one the record they cite already settles. The pair is matched **whichever way round it
    was named** and written back in `precedence`'s own reported order, because a conflict between
    two items is one conflict and two spellings of it would be two records of one question. No
    separate existence check is made on the two intakes: an intake this session does not track, or
    one this checkpoint never cited, is in no pair the rules report -- which is exactly what
    `conflict-not-unresolved` says.

    **The basis is verified too, and there are exactly two.**

    * `subject-mismatch` requires the cited checkpoint to carry a `subject_artifact_digest` and
      requires **exactly one** of the pair to bind it (`resolution-basis-unsupported` otherwise).
      `governing` is that one, derived here rather than taken from the caller: a `governing`
      argument the digests do not bear out is refused rather than recorded, so the field records the
      outcome of a check and never a preference.
    * `unresolvable` records that neither the rules nor the recorded facts settle it. It forbids
      `governing` -- there is none, which is what makes it unresolvable -- covers no pair (so the
      conflict still stands on every later read), and **pins every checkpoint citing it to
      `Blocked`**, which is `record_checkpoint`'s `checkpoint-blocked-by-resolution`.

    There is deliberately no third basis. `superseded` would restate what `evidence-add
    --supersedes` already does, and a free-text "the assessor decided" is the assertion G2 exists to
    forbid one layer up -- an instrument whose own operator may assert a conflict away fails the
    standard it applies to the SUT.

    `claim_type` is **copied from the cited checkpoint** and is not a parameter: a conflict is only
    ever unresolved *for a claim*, and a resolution that settled one for a claim its checkpoint
    never made would be a record about nothing. `rationale` is required for both bases and never
    blank -- an `unresolvable` record with none says only that someone gave up, and a
    `subject-mismatch` record with none leaves a reader of the two digests unable to tell which
    state the claim was about.

    `resolved_by` is resolved against the frozen participant register and held to **no** particular
    role. One rule is stated -- the `operator` an SUT operation is attributed to -- and no
    matrix is invented beside it; judging evidence is the assessor's act by definition, and the
    register is frozen at `open`, so a role requirement guessed here could never be relaxed
    afterwards. `actor` is who ran the command, and is what the audit trail records.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `checkpoint-unknown`,
    `checkpoint-invalid`, `checkpoint-session-mismatch`, `resolution-unknown`, `resolution-invalid`,
    `resolution-session-mismatch`, `evidence-invalid`, `evidence-session-mismatch`,
    `conflict-not-unresolved`, `resolution-basis-unsupported`, `participant-unknown`, and whatever
    the commit protocol refuses with. Commits with the session's status unchanged.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "recording an evidence-conflict resolution"
            )
            if not_open is not None:
                return Result.failure(not_open)

            checkpoint = checkpoint_records.load_checkpoint(layout, checkpoint_ref)

            unknown = _basis_refusal(basis)
            if unknown is not None:
                return Result.failure(unknown)

            # Copied, never accepted: precedence is claim-relative, and a resolution whose claim
            # type could differ from its checkpoint's would settle a conflict nobody had.
            claim_type = checkpoint["claim_type"]

            register, items, verdict = _checkpoint_precedence(layout, checkpoint_ref, checkpoint)
            derived = checkpoint_rules._precedence_data(verdict)

            pair = _standing_pair(verdict, conflict_first, conflict_second)
            if pair is None:
                not_standing = _not_standing_issue(
                    verdict, checkpoint_ref, checkpoint, (conflict_first, conflict_second)
                )
                return Result.failure(not_standing, data={"precedence": derived})

            verified = _governing_for_basis(
                basis, governing, checkpoint_ref, checkpoint, pair=pair, items=items
            )
            if isinstance(verified, Issue):
                return Result.failure(verified, data={"precedence": derived})

            unexplained = _rationale_refusal(rationale)
            if unexplained is not None:
                return Result.failure(unexplained, data={"precedence": derived})

            # Resolved with no role requirement -- see this function's docstring, and the policy in
            # `resolve_attribution`, which states one rule per act something other than a plan names
            # a role for and none for judging evidence.
            participant_register.resolve_attribution(register, performed_by=resolved_by)

            return _commit_resolution(
                root,
                layout,
                checkpoint_ref=checkpoint_ref,
                claim_type=claim_type,
                pair=pair,
                basis=basis,
                governing=verified,
                rationale=rationale,
                resolved_by=resolved_by,
                derived=derived,
                actor=actor,
            )
    except WorkbenchError as exc:
        return exc.as_result()
