"""The verb that finishes an interrupted commit of a session, or undoes a status put back.

:func:`repair_session` applies the repairs `session_inspection` found, and no others: the catalog is
:data:`session_inspection.SESSION_REPAIR_KINDS`. It takes the session root, returns a
:class:`~tools.assessment.workbench.errors.Result` and does not raise.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence, Union

from tools.assessment.workbench import (
    assessment_session,
    audit,
    commit,
    lock,
    session_inspection,
    session_manifest,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError


def _repair_operation(inspection: session_inspection._SessionInspection, *, actor: str) -> dict:
    """The operation that concludes the repairs `inspection` offers; raises on an unusable actor."""
    return commit.prepare_operation(
        operation_type=assessment_session.REPAIR_OPERATION_TYPE,
        actor=actor,
        detail={
            "repairs": list(inspection.repairs),
            "recovered_operation_ids": [
                operation["operation_id"] for operation in inspection.catch_up_operations
            ],
        },
    )


def _unconfirmed_repair_issue(repairs: Sequence[str]) -> Issue:
    """The refusal of a repair that was not confirmed, naming what `--confirm` would apply."""
    return assessment_session._issue(
        "confirmation-required",
        "repairing a session rewrites its manifest and appends to its audit log; "
        "re-run with --confirm to apply " + ", ".join(repairs),
    )


def _adopted_objects(repairs: Sequence[str]) -> Optional[dict[str, str]]:
    """The manifest entry of an uncommitted report, when adopting it is among `repairs`."""
    if session_inspection.REPAIR_UNCOMMITTED_REPORT not in repairs:
        return None
    return {assessment_session.REPORT_RECORD_OBJECT_NAME: assessment_session.REPORT_RECORD_PATH}


def repair_session(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Finish an interrupted session commit, or undo a status put back, and nothing else.

    `missing-audit-entry` is the catch-up append of a `last_operation` whose audit entry never
    landed. `uncommitted-report` adopts a `report/` that was renamed into place and never committed:
    the same append, of the publish operation its record carries, and the manifest entry. It is
    offered only for what :func:`report_assembly.adoptable_publication` shows to be this session's
    own publication; any other `report/` is reported and left as it is. `stale-status` sets a status
    that fell behind the recorded operations to the one they reached, and never moves one back. No
    repair is offered over an operation made out of order (`operation-out-of-order`). A
    `report/` found beside it is offered by the next run. Every caught-up entry is written
    **from that operation verbatim**, so the assessor recorded as having performed it is the
    original one and never whoever ran the repair -- the repair's own act is the separate
    `session-repaired` commit that concludes it.

    Without `confirmed is True` it reports what it *would* do and writes nothing.

    The repair operation is minted **before** any catch-up append, and that ordering is
    load-bearing: the append is a direct write to the audit log that can itself clear the condition
    being repaired, so an unusable `actor` validated only at the concluding commit would leave the
    log already mutated with no audited record of the act that mutated it -- exactly the state the
    commit protocol exists to prevent. `workspace repair` mints early for the same reason.

    What comes back after a successful repair is a **second, fresh inspection**, not the pre-repair
    diagnosis: an assessor who sees exit 0 and stops must be left with a session that really is
    clean, and `session validate` immediately afterwards must agree.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)
            inspection = session_inspection._inspect_session(root, layout)

            blocking = [
                issue for issue in inspection.issues if issue.code in audit.LOG_REFUSAL_CODES
            ]
            if blocking:
                return Result.failure(blocking)

            summary = {
                "session": session_manifest.session_descriptor(layout),
                "repairs": list(inspection.repairs),
                "recovered_operation_ids": [],
            }
            if not inspection.repairs:
                # Nothing to repair is not the same as nothing wrong: whatever the inspection found
                # and cannot fix is carried out, so a caller is never told a broken session is fine.
                return Result(data=summary, issues=tuple(inspection.issues))

            try:
                repair_operation = _repair_operation(inspection, actor=actor)
            except WorkbenchError as exc:
                return Result.failure(exc.issue, data=summary)

            if confirmed is not True:
                return Result.failure(_unconfirmed_repair_issue(inspection.repairs), data=summary)

            recovered, stopped = audit._append_missing_entries(root, inspection.catch_up_operations)
            if stopped is not None:
                return Result.failure(
                    stopped, data={**summary, "recovered_operation_ids": recovered}
                )

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                prepared_operation=repair_operation,
                updated_objects=_adopted_objects(inspection.repairs),
                updated_status=(
                    layout.history.phase
                    if session_inspection.REPAIR_STALE_STATUS in inspection.repairs
                    else None
                ),
            )
            if not result.ok:
                return Result.failure(
                    result.issues, data={**summary, "recovered_operation_ids": recovered}
                )

            repaired = session_manifest._load_layout(root)
            remaining = session_inspection._inspect_session(root, repaired)
            return Result(
                data={
                    "session": session_manifest.session_descriptor(repaired),
                    "repairs": list(inspection.repairs),
                    "recovered_operation_ids": recovered,
                },
                issues=tuple(remaining.issues),
            )
    except WorkbenchError as exc:
        return exc.as_result()
