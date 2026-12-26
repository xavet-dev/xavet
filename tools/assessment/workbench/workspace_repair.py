"""The repair of a workspace an interrupted operation left inconsistent (split from
`workspace.py`).

`workspace.validate_workspace` diagnoses and never writes; this module holds the other half:

- **:func:`repair_workspace` is the only writer**, and it is lock-protected, explicitly confirmed and
  itself audited. Its two fixes happen in an order that is not arbitrary: the missing-audit-entry
  catch-up comes **first**, through a *direct* :func:`audit.append_audit_event`, because routing it
  through :func:`commit.commit_workspace_change` would immediately trip that function's own
  `unaudited-prior-operation` precondition against the very inconsistency being repaired -- a
  bootstrapping deadlock. Only once the log is caught up does the concluding
  `workspace-repaired` commit become possible, and that commit is what applies `status: frozen` and
  records the repair itself. That is why repair never ends with a bare audit append.
- **A catch-up entry preserves the original operation's provenance verbatim** -- its `operation_id`,
  `actor`, `occurred_at` and `detail`, never the repair invoker's. :func:`audit.audit_event_for_
  operation` regenerates nothing, so a recovered history is byte-identical to an uninterrupted one.
  This is the whole reason `last_operation` carries `detail` at all.
- **A published-but-uncommitted freeze recovers from `frozen/freeze-record.json`.** `freeze_plan`
  (Task 15) persists its fully prepared `freeze_operation` *before* the atomic rename that publishes
  the bundle, so a crash in between leaves the original freeze actor, instant, id and detail on disk
  and repair reads them back rather than inventing new ones.

This module stands above `workspace` and `commit`, so both are imported normally. `lock`, `audit`
and `workspace` are imported as *modules* and called through their attributes
(`lock.acquire_workspace_lock(...)`, `audit._append_missing_entries(...)`,
`workspace._load_layout(...)`), never as `from ... import` bindings, for the reason `commit.py` and
`intake_service.py` already document: the tests that prove lock-before-load ordering patch those
attributes, and a direct binding would silently defeat them. `test_workspace_repair.py` asserts the
call style in source.
"""

from __future__ import annotations

from pathlib import Path
from typing import Union

from tools.assessment.workbench import audit, commit, lock, workspace
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError

#: The `operation_type` of the commit that concludes every completed repair.
REPAIR_OPERATION_TYPE = "workspace-repaired"


def _repair_operation(inspection: workspace._Inspection, actor: str) -> dict:
    """The record of the repair itself, or raise `operation-invalid` for an unusable `actor`."""
    # `recovered_operation_ids` is known in advance: it is exactly the operations
    # `workspace._inspect` diagnosed, and a repair that fails to append one of them returns without
    # ever committing this record.
    return commit.prepare_operation(
        operation_type=REPAIR_OPERATION_TYPE,
        actor=actor,
        detail={
            "repairs": list(inspection.repairs),
            "recovered_operation_ids": [
                operation["operation_id"] for operation in inspection.catch_up_operations
            ],
        },
    )


def _unconfirmed_repair_issue(repairs: tuple[str, ...]) -> Issue:
    """The refusal of a repair that has work to do and was not confirmed."""
    return Issue(
        code="confirmation-required",
        message=(
            "repairing a workspace rewrites its manifest and appends to its audit "
            f"log; run `{workspace.WorkspaceLayout.repair_command}` to apply " + ", ".join(repairs)
        ),
        location=workspace.WORKSPACE_MANIFEST_NAME,
    )


def repair_workspace(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Fix what :func:`workspace.validate_workspace` diagnosed -- the only sanctioned writer of that
    state.

    Lock-then-load, then, **in this order**:

    (a) **Catch up a missing audit entry**, by a *direct* :func:`audit.append_audit_event` reusing
        the original operation's `operation_id`/`operation_type`/`actor`/`occurred_at`/`detail`
        verbatim. Direct, not through :func:`commit.commit_workspace_change`, which would trip its
        own `unaudited-prior-operation` precondition against this exact inconsistency -- the
        bootstrapping deadlock this ordering exists to avoid (module docstring).
    (b) **Catch up a published-but-uncommitted freeze**, from `frozen/freeze-record.json`'s already
        schema-validated, already cross-checked `freeze_operation` -- again the original values,
        under the original assessor's name, never the repair invoker's.
    (c) **Always conclude with one ordinary `workspace-repaired` commit**, which now succeeds
        precisely because (a) cleared the precondition. That single commit both applies
        `status: frozen` (when the stale-status repair was needed) and records the repair itself, so
        no repair can end with a bare audit append whose own crash would be unrecoverable.
        Interrupted, it leaves the same ordinary unaudited state a second
        `repair_workspace` resolves.

    Refuses, changing nothing: `workspace-locked` / `workspace-lock-unreadable` (another writer),
    `audit-log-unreadable` / `audit-log-corrupt` (fail closed -- see
    :func:`workspace.validate_workspace`), `confirmation-required` (anything other than
    `confirmed is True`, with real work to do -- not merely a falsy value: an unparsed CLI string
    must never authorize a manifest rewrite). A workspace with nothing to repair is an idempotent
    no-op success, written or confirmed by nothing -- an operation with no consequences needs no
    confirmation.

    **The returned `Result` is only `ok` when nothing is left wrong.** `workspace._inspect` diagnoses
    more than it can fix -- `missing-tracked-object`, `workspace-path-escape`, `frozen-bundle-invalid`
    and `frozen-bundle-missing` have no repair -- so what comes back carries every issue that
    survived, re-derived by a second inspection *after* the concluding commit rather than assumed
    from the first. An assessor who runs `workspace repair --confirm`, sees exit 0 and stops is
    therefore left with a workspace that really is clean, and `validate_workspace` immediately
    afterwards agrees.
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is nothing to repair")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)
            inspection = workspace._inspect(root, layout)

            blocking = [
                issue for issue in inspection.issues if issue.code in audit.LOG_REFUSAL_CODES
            ]
            if blocking:
                return Result.failure(blocking)

            summary = {
                "workspace": workspace._workspace_descriptor(layout),
                "repairs": list(inspection.repairs),
                "recovered_operation_ids": [],
            }
            if not inspection.repairs:
                # Nothing to repair is not the same as nothing wrong: whatever `workspace._inspect`
                # found and cannot fix is carried out, so a caller is never told a broken workspace
                # is fine.
                return Result(data=summary, issues=inspection.issues)

            # Minted **before** any catch-up append, and this ordering is load-bearing. The catch-up
            # is a direct write to the audit log that can itself clear the very condition being
            # repaired; if the repair invoker's own identity were only validated later, inside
            # `commit_workspace_change`, an unusable `actor` would leave the log already mutated and
            # the concluding `workspace-repaired` commit refused as `operation-invalid` -- a
            # consequential action applied with no audited record of the action that applied it,
            # which is precisely the state the commit protocol exists to prevent. `prepare_operation`
            # raises `operation-invalid` on a bad actor, so minting here refuses the whole repair
            # having written nothing (the same reason `init_workspace` mints before it creates a
            # single directory).
            try:
                repair_operation = _repair_operation(inspection, actor)
            except WorkbenchError as exc:
                return Result.failure(exc.issue, data=summary)

            if confirmed is not True:
                return Result.failure(_unconfirmed_repair_issue(inspection.repairs), data=summary)

            recovered, stopped = audit._append_missing_entries(root, inspection.catch_up_operations)
            progress = {**summary, "recovered_operation_ids": recovered}
            if stopped is not None:
                return Result.failure(stopped, data=progress)

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                prepared_operation=repair_operation,
                updated_status=(
                    workspace.FROZEN_STATUS
                    if workspace.REPAIR_STALE_FROZEN_STATUS in inspection.repairs
                    else None
                ),
            )
            if not result.ok:
                return Result.failure(result.issues, data=progress)

            # Re-read, so the descriptor returned is the manifest now on disk rather than the
            # pre-repair one the diagnosis was taken from -- and re-inspect it, so what comes back
            # names whatever this repair could not fix instead of reporting success over it.
            repaired = workspace._load_layout(root)
            remaining = workspace._inspect(root, repaired)
            return Result(
                data={**progress, "workspace": workspace._workspace_descriptor(repaired)},
                issues=remaining.issues,
            )
    except WorkbenchError as exc:
        return exc.as_result()
