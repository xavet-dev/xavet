"""One read-only pass over a session root: what is out of order, and what `session repair` can fix.

:func:`_inspect_session` holds the tracked objects, the audit trail, the status, `comparisons/` and
`report/` against each other. `session validate` reports what it finds and `session repair` acts on
it, so a repair fixes the state the assessor was shown.

:data:`SESSION_REPAIR_KINDS` is the whole catalog of repairs. What the records say is asked in
`session_diagnostics`, which this module needs for one case: a `report/` that nothing tracks is
offered for adoption only when the records would have allowed its publication.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Optional, Sequence

from tools.assessment import _filesystem
from tools.assessment.workbench import (
    assessment_session,
    evidence_service,
    published_report,
    report_assembly,
    session_diagnostics,
    session_manifest,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError

#: The three repairs a session can need, in the order they are applied. The last is the session's
#: `stale-frozen-status` (M3C): `report/` is published by an atomic rename, so a publication can be
#: interrupted between that and its commit. The second (M3C review 3) is no interrupted commit: the
#: manifest was put back to an earlier status, by a restored backup or by hand, and the operations
#: say which one it had.
REPAIR_MISSING_AUDIT_ENTRY = "missing-audit-entry"
REPAIR_STALE_STATUS = "stale-status"
REPAIR_UNCOMMITTED_REPORT = "uncommitted-report"

#: The whole session repair catalog, so a test can assert its *cardinality* rather than one member's
#: spelling: a repair kind for a window that does not exist would be a contract asserting an
#: impossible state.
SESSION_REPAIR_KINDS = (
    REPAIR_MISSING_AUDIT_ENTRY,
    REPAIR_STALE_STATUS,
    REPAIR_UNCOMMITTED_REPORT,
)


@dataclass(frozen=True)
class _SessionInspection:
    """What one read-only pass over a session root found.

    Frozen, with tuple fields, exactly like its sibling `workspace._Inspection`: `validate_session`
    and `repair_session` share one instance, and the repair must act on precisely the diagnosis the
    assessor was shown rather than on a mutable object either of them could have added to.
    """

    tracked_objects: dict
    issues: tuple[Issue, ...]
    repairs: tuple[str, ...]
    catch_up_operations: tuple[dict, ...]
    #: :func:`session_diagnostics._diagnose_records`' answer, when this pass had to ask for it.
    diagnosis: Optional[session_diagnostics._RecordDiagnosis] = None


def _tracked_object_issues(layout: Any) -> tuple[dict, list[Issue]]:
    """Every `objects` entry that cannot be resolved, or resolves to nothing that exists.

    `path_for` is called rather than reimplemented, so the escape rules a *read* would be rejected
    by are exactly the rules reported here -- a manifest that only fails at read time is a manifest
    validation should already have named.

    A missing file that a verified item has corrected is in the report and is no issue, as a damaged
    one is none (`evidence_service._corrected_files`).
    """
    report: dict = {}
    issues: list[Issue] = []
    corrected: Optional[set[str]] = None
    for name in sorted(layout.objects):
        try:
            path = layout.path_for(name)
        except WorkbenchError as exc:
            report[name] = {"status": exc.issue.code, "path": None}
            issues.append(exc.issue)
            continue
        try:
            present = _filesystem.is_file(path)
        # The guard `workspace._tracked_object_issues` carries, worded there: `is_file`
        # answers "no" for a missing path but *raises* for one the filesystem cannot be asked about
        # at all (`ENAMETOOLONG`, `EACCES`), and `objects` is untrusted manifest
        # content. Neither `validate_session` nor `repair_session` wraps this inspection, so
        # without it a hand-edited manifest reaches the CLI as exit 3 from the two verbs an assessor
        # runs *because* something is wrong.
        except OSError as exc:
            report[name] = {"status": "object-unreadable", "path": str(path)}
            issues.append(
                assessment_session._issue(
                    "object-unreadable",
                    f"{layout.manifest_name} tracks {name!r} at {layout.objects[name]}, and the "
                    f"filesystem cannot be asked whether anything is there: {exc}",
                    location=f"objects.{name}",
                )
            )
            continue
        if not present:
            report[name] = {"status": "missing-tracked-object", "path": str(path)}
            remedy = ""
            if name.endswith(assessment_session._BYTES_OBJECT_SUFFIX):
                if corrected is None:
                    # Which trials exist decides nothing about a stored file.
                    evidence, _ = evidence_service.evidence_summaries(layout, trials=())
                    corrected = evidence_service._corrected_files(layout, evidence)
                if name in corrected:
                    continue
                remedy = f". {evidence_service._file_remedy(layout, name)}"
            issues.append(
                assessment_session._issue(
                    "missing-tracked-object",
                    f"{layout.manifest_name} tracks {name!r} at {layout.objects[name]}, but "
                    "nothing is "
                    f"there: the object it names has been removed or was never written{remedy}",
                    location=f"objects.{name}",
                )
            )
            continue
        report[name] = {"status": "present", "path": str(path)}
    return report, issues


def _untracked(name: str, entry: str) -> Issue:
    return assessment_session._issue(
        "untracked-object",
        f"{name}/{entry} is in this session and nothing tracks it: an interrupted command left it, "
        "somebody put it there, or the manifest entry for it was removed. What it says is in no "
        "answer this session gives. It is neither read nor deleted; once it is accounted for, move "
        "it out of the session",
        location=f"{name}/{entry}",
    )


def _untracked_comparison_issues(layout: Any) -> list[Issue]:
    """Every entry of `comparisons/` that no tracked object names. A superseded comparison stays
    tracked, so unlike a register's earlier version none is there by design."""
    category = assessment_session.COMPARISONS_CATEGORY
    tracked = {PurePosixPath(path) for path in layout.objects.values()}
    try:
        entries = published_report._directory_entries(layout, category)
    except WorkbenchError as exc:
        return [exc.issue]
    return [
        _untracked(category, entry)
        for entry in entries
        if PurePosixPath(category, entry) not in tracked
    ]


def _published_report_issues(layout: Any, tracked_objects: Mapping[str, Any]) -> list[Issue]:
    """What is wrong with the `report/` the manifest tracks."""
    issues: list[Issue] = []
    # An absent record is the walk's `missing-tracked-object`, and leaves nothing to check against.
    if tracked_objects[assessment_session.REPORT_RECORD_OBJECT_NAME]["status"] == "present":
        try:
            published_report._read_published_report(layout)
        except WorkbenchError as exc:
            issues.append(exc.issue)
    try:
        entries = published_report._unexpected_report_entries(layout)
    except WorkbenchError as exc:
        return [*issues, exc.issue]
    directory = assessment_session.REPORT_DIRECTORY_NAME
    return [*issues, *(_untracked(directory, entry) for entry in entries)]


def _untracked_report(
    layout: Any, events: Optional[Sequence[Mapping[str, Any]]], others: Sequence[Issue]
) -> tuple[Optional[dict], list[Issue]]:
    """`(the publish operation to adopt it under, or None, issues)` for a `report/` the manifest
    does not track.

    `events` is the audit log, `None` when it cannot be read. `others` is every other diagnosis of
    the session: a publication is refused over any of them, so an adoption is too, except over the
    interrupted operation that the same repair catches up first.
    """
    standing = [issue.code for issue in others if issue.code != "unaudited-prior-operation"]
    operation, cause = None, []
    if events is None or standing:
        reason = (
            f"It is not adopted while this session has other diagnoses ({sorted(set(standing))!r})"
        )
    else:
        try:
            operation = report_assembly.adoptable_publication(layout, events=events)
            reason = (
                "It is exactly what this session's records derive, published by "
                f"{operation['actor']!r} at {operation['occurred_at']}, and its commit never "
                f"completed. Run `{layout.repair_command}` to finish it"
            )
        except WorkbenchError as exc:
            cause = [exc.issue]
            reason = (
                "It is not a report this session's own publication left there, so it is not "
                "adopted, and it is left as it is. Once it is accounted for, move it out of the "
                "session and "
            )
            # Nothing publishes a second time, so "publish again" would be no way out.
            reason += (
                "put back the report that was published, which the audit log names, or assess in a "
                "new session against the same frozen plan"
                if layout.history.publications
                else "publish again"
            )
    conflict = assessment_session._issue(
        "report-publish-conflict",
        f"this session has a {assessment_session.REPORT_DIRECTORY_NAME}/ that "
        f"{layout.manifest_name} does not track. {reason}",
        location=assessment_session.REPORT_DIRECTORY_NAME,
    )
    return operation, [conflict, *cause]


def _inspect_session(root: Path, layout: Any) -> _SessionInspection:
    """One read-only pass: tracked objects, the audit trail, `comparisons/` and `report/`.

    A `.report-staging-*` or `.comparison-staging-*` directory that a killed process left in the
    root is not reported, as a workspace does not report a `.frozen-staging-*`: nothing reads it,
    nothing tracks it, and neither a publication nor an adoption looks at it.

    Pure. It opens files and takes no lock, so `validate_session` can be exactly what it claims --
    a diagnosis that cannot itself be the thing that changed what it reports.
    """
    tracked_objects, issues = _tracked_object_issues(layout)
    repairs: list = []
    catch_up: list = []
    diagnosis = None

    log = layout.history.log
    logged: set = set()
    if layout.history.refusal is not None:
        issues.append(layout.history.refusal.issue)
    else:
        logged = {event.get("event_id") for event in (log.data or [])}
        operation = layout.last_operation
        if operation is not None:
            operation_id = operation.get("operation_id")
            if not isinstance(operation_id, str) or operation_id not in logged:
                issues.append(
                    assessment_session._issue(
                        "unaudited-prior-operation",
                        f"{layout.manifest_name}'s last_operation ({operation_id!r}, type "
                        f"{operation.get('operation_type')!r}) has no matching audit entry: an "
                        "operation was interrupted between its manifest replace and its audit "
                        "append. "
                        + (
                            "Run `xavet session repair --confirm` to catch the audit trail up; "
                            "until then every commit is refused."
                            if layout.history.misplaced is None
                            else "It is not caught up while an operation stands out of order."
                        ),
                    )
                )
                if layout.history.misplaced is None:
                    repairs.append(REPAIR_MISSING_AUDIT_ENTRY)
                    catch_up.append(dict(operation))

    status = session_manifest._status_issue(layout)
    if status is not None:
        issues.append(status)
        if session_manifest._status_is_behind(layout):
            repairs.append(REPAIR_STALE_STATUS)

    # This read takes no lock. What nothing tracked when the manifest was loaded may be what another
    # command has committed since, and calling that interrupted would send the assessor to a repair.
    untracked = _untracked_comparison_issues(layout)
    if untracked and session_manifest._replaced_since(layout):
        untracked = [report_assembly._session_changed().issue]
    issues.extend(untracked)
    if assessment_session.REPORT_RECORD_OBJECT_NAME in layout.objects:
        issues.extend(_published_report_issues(layout, tracked_objects))
    # `lexists`, as `publish_report` asks it: a dangling link is in the way too.
    elif os.path.lexists(root / assessment_session.REPORT_DIRECTORY_NAME):
        diagnosis = session_diagnostics._diagnose_records(root, layout, tracked_objects)
        publication, found = _untracked_report(
            layout, log.data if log.ok else None, [*issues, *diagnosis.issues]
        )
        if session_manifest._replaced_since(layout):
            publication, found = None, [report_assembly._session_changed().issue]
        issues.extend(found)
        if publication is not None:
            repairs.append(REPAIR_UNCOMMITTED_REPORT)
            # Already logged when an earlier repair was itself interrupted: never appended twice.
            if publication["operation_id"] not in logged:
                catch_up.append(publication)
    else:
        lost = session_manifest._lost_publication(layout)
        if lost is not None:
            issues.append(lost)

    return _SessionInspection(
        tracked_objects=tracked_objects,
        issues=tuple(issues),
        repairs=tuple(repairs),
        catch_up_operations=tuple(catch_up),
        diagnosis=diagnosis,
    )
