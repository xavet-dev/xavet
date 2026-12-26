"""The verbs that write a session's participant register.

Two verbs, both allowed only until `session open` freezes the register: :func:`add_participant`
appends an entry, and :func:`correct_participant` replaces the fields of one entry that
:data:`CORRECTABLE_PARTICIPANT_FIELDS` names. There is no removal and no rename, because every later
record attributes through the entry's `id`; the two docstrings state that position in full.

Each verb takes the session root, returns a :class:`~tools.assessment.workbench.errors.Result` and
does not raise. The register is read through `participant_register`, which is below this module
because the recording services resolve their attributions through it too.
"""

from __future__ import annotations

import copy
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment.workbench import (
    assessment_session,
    commit,
    lock,
    participant_register,
    session_commit,
    session_manifest,
    storage,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree


def _invalid_participant_issue(participant: Any) -> Optional[Issue]:
    """`participant-invalid` when the object to add is not a participant."""
    validation = validate_tree(participant, "participant", source_label="<participant to add>")
    if validation.ok:
        return None
    return assessment_session._issue(
        "participant-invalid",
        "refusing to register a participant that is not schema-valid against "
        "participant.schema.json: " + validation.format_report(),
        location="participants",
    )


def _register_to_extend(layout: session_manifest.SessionLayout) -> tuple[str, list]:
    """The identifier and the entries an addition extends: the tracked register's, or a fresh
    identifier and no entries. Raises for a register that cannot be read, and for one that was
    recorded and is no longer tracked."""
    if assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME in layout.objects:
        register = participant_register.load_participant_register(layout)
        return register["register_id"], list(register["participants"])
    for lost in session_manifest._lost_register(layout):
        raise lost
    return assessment_session.REGISTER_ID_PREFIX + uuid.uuid4().hex, []


def _duplicate_participant_issue(existing: list, participant_id: str) -> Optional[Issue]:
    """`participant-id-duplicate` when one of the `existing` entries already has this id."""
    if participant_register.participant_by_id({"participants": existing}, participant_id) is None:
        return None
    return assessment_session._issue(
        "participant-id-duplicate",
        f"the register already carries a participant with the id "
        f"{participant_id!r}; an attribution resolves through that id, so it "
        "must name exactly one person",
        location="participants",
    )


def _added_data(
    committed: Mapping[str, Any], register: Mapping[str, Any], content_hash: str
) -> dict:
    """What a recorded addition reports: the session, and the register version it wrote."""
    return {
        "session": committed["session"],
        "register_id": register["register_id"],
        "object": assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        "path": committed["objects"][assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME],
        "content_hash": content_hash,
        "participant_count": len(register["participants"]),
    }


def add_participant(root: Union[str, Path], *, participant: Any, actor: str) -> Result:
    """Add one participant to the session's register, minting a new version of it.

    `participant` is the **assembled** object -- `{id, name, organization, roles,
    declared_independence}` -- validated against M1's frozen `participant.schema.json` rather than
    against a shape restated here, so `declared_independence`'s two required fields
    (`organizationally_independent_of_sut_vendor`, `relationship_to_sut`) and the closed
    `participant_role` vocabulary have exactly one definition. The CLI assembles the object from its
    flags and validates nothing itself.

    The first addition mints a `register_id`; every later one **carries that identifier forward
    unchanged** and appends, so the register a record cites stays one register while its content --
    and therefore its content hash -- changes with each addition. Each version is a whole register,
    not a delta, so any object can be read and verified on its own.

    **Append-only, and that is now a position rather than the gap M3A-1 recorded.** M3A-2b states
    the contract this docstring said M3A-2 would state against the records that resolve through the
    register: :func:`correct_participant` corrects the *content* of one entry while the session is
    declaring -- name, organization, roles and declared independence, the four fields a typo can
    damage without changing who is meant -- and there is deliberately **no removal and no rename**,
    because the `id` is what every record attributes through. A mistyped *id* noticed before `open`
    is still remedied by discarding the session and initializing a new one against the same frozen
    plan, which is cheap at that point because nothing yet attributes to the register; M4 owns any
    change to that. See that function's docstring for the position in full.

    Refuses, writing nothing: `session-not-found`, `session-open` once the session has been opened,
    `participant-invalid` for an object that is not a participant, `participant-id-duplicate` for an
    id the register already carries, and whatever loading a corrupt register raises. Commits with
    status `declaring`.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            opened = session_manifest._session_open_issue(layout, "adding a participant")
            if opened is not None:
                return Result.failure(opened)

            invalid = _invalid_participant_issue(participant)
            if invalid is not None:
                return Result.failure(invalid)

            register_id, existing = _register_to_extend(layout)

            duplicate = _duplicate_participant_issue(existing, participant["id"])
            if duplicate is not None:
                return Result.failure(duplicate)

            updated = {
                "register_id": register_id,
                "session_id": layout.session_id,
                "declared_at": commit._now_utc_iso(),
                "participants": existing + [dict(participant)],
            }

            # Hashed before it is written, for the reason `intake_service` hashes before writing: a
            # document the canonical-JSON encoder cannot represent is refused with the rest of the
            # pre-write checks rather than part-way through them.
            content_hash = storage.content_digest(updated)

            # And the operation record is minted before it too, so an unusable `actor` is refused
            # (`operation-invalid`) while the store is still untouched. `init_session` already does
            # this; every value the detail names is known here, so it costs nothing.
            operation = commit.prepare_operation(
                operation_type=assessment_session.PARTICIPANT_ADDED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "register_id": register_id,
                    "participant_id": participant["id"],
                    "participant_count": len(updated["participants"]),
                    "content_hash": content_hash,
                },
            )

            result = session_commit.commit_documents(
                root,
                layout=layout,
                operation=operation,
                documents={
                    assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME: (
                        assessment_session.PARTICIPANTS_CATEGORY,
                        updated,
                    )
                },
                updated_status=assessment_session.DECLARING_STATUS,
            )
            if not result.ok:
                return result

            return Result.success(_added_data(result.data, updated, content_hash))
    except WorkbenchError as exc:
        return exc.as_result()


#: The `participants[]` fields :func:`correct_participant` may replace, and the whole of what a
#: correction is. The `id` is deliberately absent: it is the value every record attributes
#: *through*, so a verb that changed it would have to say what happens to the records naming the
#: old one -- see that function's docstring for the position in full.
CORRECTABLE_PARTICIPANT_FIELDS = ("name", "organization", "roles", "declared_independence")


def _supplied_corrections(
    name: Optional[str],
    organization: Optional[str],
    roles: Optional[Sequence[str]],
    declared_independence: Optional[Mapping[str, Any]],
) -> dict[str, Any]:
    """The fields the caller named, by field name, as plain JSON values of their own."""
    # Normalized before anything is compared or validated, because the signature takes a `Sequence`
    # and a `Mapping`: a caller that passes the tuple its own type hint invites must not be refused
    # for passing one, and neither a tuple nor a non-`dict` mapping is a plain JSON tree the
    # canonical encoder can address.
    if isinstance(roles, (list, tuple)):
        roles = list(roles)
    if isinstance(declared_independence, Mapping):
        declared_independence = dict(declared_independence)

    # Zipped against the constant rather than re-typing the four names, which is what the constant
    # exists for: a field named in the signature but absent from `CORRECTABLE_PARTICIPANT_FIELDS`
    # would never reach `changed` and would fall silently into `participant-correction-empty`. The
    # pairing is positional, which is what makes the one thing that must stay true -- same order in
    # both -- visible in one place.
    #
    # Deep-copied at the boundary, so the stored entry does not alias a mapping the caller still
    # holds -- the reason `_workbench_fixtures` deep-copies its shared participant before handing it
    # to `add_participant`.
    return {
        field: copy.deepcopy(value)
        for field, value in zip(
            CORRECTABLE_PARTICIPANT_FIELDS,
            (name, organization, roles, declared_independence),
        )
        if value is not None
    }


def _unknown_participant_issue(participant_id: str) -> Issue:
    """`participant-unknown`, for an id the register does not carry."""
    return assessment_session._issue(
        "participant-unknown",
        f"the register carries no participant with the id {participant_id!r}, so "
        "there is nothing here to correct; this verb corrects an entry's content "
        "and never its id",
        location="participants",
    )


def _corrected_entry(
    existing: Mapping[str, Any], supplied: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """The entry with the supplied fields replaced, and the names of those whose value changed."""
    corrected = dict(existing)
    corrected.update(supplied)
    changed = [
        field
        for field in CORRECTABLE_PARTICIPANT_FIELDS
        if field in supplied and corrected[field] != existing.get(field)
    ]
    return corrected, changed


def _correction_refusal(
    participant_id: str, corrected: Mapping[str, Any], changed: Sequence[str]
) -> Optional[Issue]:
    """Why this correction is not recorded: it changes nothing, or its entry is no participant."""
    if not changed:
        return assessment_session._issue(
            "participant-correction-empty",
            f"this correction of {participant_id!r} changes nothing: name at least one "
            f"of {list(CORRECTABLE_PARTICIPANT_FIELDS)} with a value the register does "
            "not already carry. A correction that corrects nothing would still move "
            "the register's content hash and enter the audit trail as if it had.",
            location="participants",
        )

    validation = validate_tree(
        corrected, "participant", source_label=f"<corrected participant {participant_id}>"
    )
    if not validation.ok:
        return assessment_session._issue(
            "participant-invalid",
            "refusing to record a correction that would leave the participant not "
            "schema-valid against participant.schema.json: " + validation.format_report(),
            location="participants",
        )
    return None


def _corrected_register(
    layout: session_manifest.SessionLayout,
    register: Mapping[str, Any],
    participant_id: str,
    corrected: Mapping[str, Any],
) -> dict[str, Any]:
    """The whole register again, with `corrected` in the place of the entry it corrects."""
    return {
        "register_id": register["register_id"],
        "session_id": layout.session_id,
        "declared_at": commit._now_utc_iso(),
        "participants": [
            corrected if entry["id"] == participant_id else entry
            for entry in register["participants"]
        ],
    }


def _correction_data(
    committed: Mapping[str, Any], register: Mapping[str, Any], detail: Mapping[str, Any]
) -> dict:
    """What a recorded correction reports. `detail` is the one its audit entry carries, so the two
    name the same fields and the same pair of hashes."""
    return {
        "session": committed["session"],
        "register_id": detail["register_id"],
        "participant_id": detail["participant_id"],
        "corrected_fields": list(detail["corrected_fields"]),
        "object": assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        "path": committed["objects"][assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME],
        "content_hash_before": detail["content_hash_before"],
        "content_hash": detail["content_hash_after"],
        "participant_count": len(register["participants"]),
    }


def correct_participant(
    root: Union[str, Path],
    *,
    participant_id: str,
    actor: str,
    name: Optional[str] = None,
    organization: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    declared_independence: Optional[Mapping[str, Any]] = None,
) -> Result:
    """Replace the *content* of one register entry while the session is still declaring.

    The gap M3A-1 recorded on :func:`add_participant` -- a known gap, not a decision that milestone
    defended -- closed as a **position**, now that the complete set of records attributing through
    the register exists. What a typo can damage without changing who is meant is name, organization,
    roles and declared independence (:data:`CORRECTABLE_PARTICIPANT_FIELDS`), and those four are
    what this corrects. Every other `participants[]` entry survives byte-identical, `register_id` is
    carried forward unchanged, and a new whole register is written under it exactly as an addition
    writes one -- so the register a record cites stays one register while its content, and therefore
    its content hash, moves. The register document's own `declared_at` is the one named exception:
    it is re-minted on every register write, an addition's included.

    **It does not rename an id.** The id is what every record attributes through, and a verb that
    changed it would have to say what happens to every record naming the old one -- a contract this
    milestone has no reason to invent.

    **It does not remove an entry: the register is append-only, as a position.** There is no
    `remove_participant`, and a mistyped *id* noticed before `open` is remedied by discarding the
    session and running `session init` again against the same frozen plan -- cheap at that point,
    because nothing yet attributes to the register. **M4 owns any change to this**; a pilot that
    finds it unworkable produces a finding, not a widening of this verb.

    **And it does not exist after `open`.** The register's frozen-ness is what every attribution
    rests on: correcting an entry once records cite the register would mean the register a record
    was attributed against is no longer the register on disk. An opened session is refused with
    `session-open` and a closed one with `session-closed` -- a closed session is more frozen than an
    open one, not less -- and the remedy is the same as above: a new session against the
    same frozen plan.

    `declared_by` is untouched by all of this, deliberately: `session-declaration.schema.json` says
    it "is not necessarily a registered participant", so nothing a declaration carries resolves
    through the register and no correction can orphan one.

    At least one named field must actually **change**. Restating what the register already carries
    would move its content hash and write an audit entry recording a correction that corrected
    nothing, in the one trail an assessor reconstructs the session from
    (`participant-correction-empty`).

    Refuses, writing nothing: `session-not-found`, `session-open`, `session-closed`,
    `register-not-recorded` for a session that has no register to look an id up in,
    `participant-unknown`, `participant-correction-empty`, `participant-invalid` for a correction
    that would leave the entry outside M1's frozen `participant.schema.json`, and whatever loading a
    corrupt register raises. Commits with status `declaring`, under
    :data:`assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE`, whose `detail` names both
    register content hashes.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    supplied = _supplied_corrections(name, organization, roles, declared_independence)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            # `session-open` for an opened session and `session-closed` for a closed one, from the
            # one helper both declaring-phase verbs already ask.
            opened = session_manifest._session_open_issue(layout, "correcting a participant")
            if opened is not None:
                return Result.failure(opened)

            register = participant_register.load_participant_register(layout)
            existing = participant_register.participant_by_id(register, participant_id)
            if existing is None:
                return Result.failure(_unknown_participant_issue(participant_id))

            corrected, changed = _corrected_entry(existing, supplied)
            refusal = _correction_refusal(participant_id, corrected, changed)
            if refusal is not None:
                return Result.failure(refusal)

            updated = _corrected_register(layout, register, participant_id, corrected)

            # Both hashes are taken before anything is written, for the reason `add_participant`
            # hashes before writing: a document the canonical-JSON encoder cannot represent is
            # refused with the rest of the pre-write checks rather than part-way through them. The
            # "before" hash is taken over the register **as read**, which content addressing has
            # already verified against its own filename -- so the audit entry names the version this
            # correction actually replaced rather than the one the manifest claims.
            detail = {
                "register_id": register["register_id"],
                "participant_id": participant_id,
                "corrected_fields": changed,
                "content_hash_before": storage.content_digest(register),
                "content_hash_after": storage.content_digest(updated),
            }
            operation = commit.prepare_operation(
                operation_type=assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE,
                actor=actor,
                detail=detail,
            )

            result = session_commit.commit_documents(
                root,
                layout=layout,
                operation=operation,
                documents={
                    assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME: (
                        assessment_session.PARTICIPANTS_CATEGORY,
                        updated,
                    )
                },
                updated_status=assessment_session.DECLARING_STATUS,
            )
            if not result.ok:
                return result

            return Result.success(_correction_data(result.data, updated, detail))
    except WorkbenchError as exc:
        return exc.as_result()
