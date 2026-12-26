"""The assessment report of one session: assembled, rendered as a draft, and published once (M3C).

`verdicts.py` and `report.py` are pure. `report_assembly` is their edge towards the records, and this
module is the edge towards the files.

**Publication is the session's one irreversible act.** The lock is held from the first check to the
manifest commit, and everything that can refuse does so before anything is written. The bytes staged
are the bytes the record hashes; they are read back and checked as a bundle, and one `os.rename`
makes them visible. The operation is prepared before the rename and embedded in the record, as
`plan_freeze_service.freeze_plan` does it, so a bundle whose commit never happened still says who
published it.

**A damaged session is rendered and never published.** The draft states the damage and the
less favourable verdicts that follow from it. Publishing that would spend the one publication on a
report that says what could not be read, and a lost `Fail` would be signed off as `not-assessed`.

Imports run downward. No service imports this one, and it does not import `comparison_service`: the
mapped comparisons are in `session_comparisons`, and what `session_inspection` needs to know about a
`report/` is in `published_report` and `report_assembly`.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import _filesystem, report
from tools.assessment._atomic_write import atomic_write_bytes
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench import (
    assessment_session,
    commit,
    lock,
    published_report,
    report_assembly,
    session_manifest,
    session_view_service,
    storage,
)
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    validate_tree,
)

_STAGING_PREFIX = ".report-staging-"


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`. Delegates so a session issue has one spelling."""
    return assessment_session._issue(code, message, location)


# --------------------------------------------------------------------------
# The reads
# --------------------------------------------------------------------------


def _loaded(root: Path) -> session_manifest.SessionLayout:
    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        raise WorkbenchError(missing)
    return session_manifest._load_layout(root)


def _document_issues(document: Mapping[str, Any]) -> list[Issue]:
    return [Issue.from_json(entry) for entry in document["issues"]]


def get_verdicts_view(root: Union[str, Path]) -> Result:
    """The criterion table, the gates, the envelope and the procedural findings, derived now.

    A pure read, over a published session too: the published document is what was signed off, and this
    is what the records say. Every refusal met while reading is an issue beside the answers it
    limited.
    """
    try:
        layout = _loaded(Path(root))
        document = report_assembly._build_document(layout, status=report.STATUS_DRAFT)
    except WorkbenchError as exc:
        return exc.as_result()
    return Result(
        data={
            "session": session_manifest.session_descriptor(layout),
            **{
                key: document[key]
                for key in ("criteria", "gates", "envelope", "procedural_findings")
            },
        },
        issues=tuple(_document_issues(document)),
    )


def render_report(root: Union[str, Path], *, out: Optional[Union[str, Path]] = None) -> Result:
    """The session's report: `data` is `{document, markdown, status}`.

    A `draft`, in any session status and over any damage, until the session has published one. From
    then on it is the published document as its files hold it, and `report-invalid` or
    `report-record-invalid` when they no longer are what was published, or when the manifest no
    longer tracks the report the audit log says was: a fresh draft in its place would hide that.

    `out` writes `assessment-report.json` and `assessment-report.md` into a directory **outside** the
    session, and adds their paths as `files`. Takes no lock and writes nothing else.
    """
    root = Path(root)
    try:
        layout = _loaded(root)
        if assessment_session.REPORT_RECORD_OBJECT_NAME in layout.objects:
            document, files = _published_files(layout)
        else:
            lost = session_manifest._lost_publication(layout)
            if lost is not None:
                raise WorkbenchError(lost)
            document = report_assembly._build_document(layout, status=report.STATUS_DRAFT)
            files = report_assembly._report_files(document, report.render_markdown(document))
        data = {
            "document": document,
            "markdown": files[assessment_session.REPORT_MARKDOWN_NAME].decode("utf-8"),
            "status": document["status"],
        }
        if out is not None:
            data["files"] = _write_copies(root, out, files)
    except WorkbenchError as exc:
        return exc.as_result()
    return Result(data=data, issues=tuple(_document_issues(document)))


def _published_files(
    layout: session_manifest.SessionLayout,
) -> tuple[dict, dict[str, bytes]]:
    bundle = published_report._read_published_report(layout)
    return bundle.document, {
        assessment_session.REPORT_DOCUMENT_NAME: bundle.document_bytes,
        assessment_session.REPORT_MARKDOWN_NAME: bundle.markdown_bytes,
    }


def _output_refusal(message: str, location: Any) -> WorkbenchError:
    return WorkbenchError(
        code="report-output-refused",
        message=f"{message}. Nothing was written",
        location=str(location),
    )


def _within(directory: Path, root: Path) -> bool:
    """Whether `directory`, resolved and perhaps not made yet, is `root` or under it. By file
    identity, because one directory has several spellings on a case-insensitive filesystem."""
    for place in (directory, *directory.parents):
        try:
            if os.path.samefile(place, root):
                return True
        except FileNotFoundError:
            continue
    return False


def _write_copies(root: Path, out: Union[str, Path], files: Mapping[str, bytes]) -> dict[str, str]:
    """Write `files` into the directory `out`, made if absent, replacing earlier copies.

    Refuses (`report-output-refused`) a directory that is the session root or resolves into it, and
    a name already taken by anything but a regular file. A path with a symlink loop or with a link that
    cannot be read cannot be written to (`object-unwritable`). A link planted there is refused, and one
    planted after the check is replaced rather than followed: each file arrives by `os.replace`.
    """
    try:
        directory = _filesystem.resolve(out)
        if _within(directory, root):
            raise _output_refusal(
                f"{out} is inside the session {root}, which holds records and no drafts", out
            )
        for name in files:
            target = directory / name
            if _filesystem.is_symlink(target) or (
                _filesystem.exists(target) and not _filesystem.is_file(target)
            ):
                raise _output_refusal(f"{target} exists and is not a regular file", target)
        directory.mkdir(parents=True, exist_ok=True)
        if _filesystem.resolve(directory) != directory:
            raise _output_refusal(f"{out} was replaced while it was being checked", out)
        for name, payload in files.items():
            atomic_write_bytes(directory / name, payload)
    # `ValueError`: a path with a NUL in it.
    except (OSError, ValueError) as exc:
        raise WorkbenchError(
            code=storage.OBJECT_UNWRITABLE_CODE,
            message=f"cannot write the report into {out}: {exc}",
            location=str(out),
        ) from exc
    return {name: str(directory / name) for name in files}


# --------------------------------------------------------------------------
# Publication
# --------------------------------------------------------------------------


def _unpublishable(root: Path, layout: session_manifest.SessionLayout) -> list[Issue]:
    """Why this session's state admits no publication, before anything is read for one.

    The commit's own precondition is asked here as well, because after the rename it is too late.
    """
    if layout.status != assessment_session.CLOSED_STATUS:
        put_back = session_manifest._status_issue(layout)
        if put_back is not None:
            return [put_back]
        return [
            _issue(
                "report-session-not-closed",
                f"this session's status is {layout.status!r}, and only a closed session's report is "
                "published: until `session close --confirm`, its records can still change. "
                "`session report` without `--publish` renders a draft",
            )
        ]
    if assessment_session.REPORT_RECORD_OBJECT_NAME in layout.objects:
        return [
            _issue(
                "report-already-published",
                "this session has published its report, and a published report is immutable. The "
                "remedy for a wrong one is a new session against the same frozen plan",
                f"objects.{assessment_session.REPORT_RECORD_OBJECT_NAME}",
            )
        ]
    # `lexists`: a dangling link is in the way too.
    if os.path.lexists(root / assessment_session.REPORT_DIRECTORY_NAME):
        return [
            _issue(
                "report-publish-conflict",
                f"this session has a {assessment_session.REPORT_DIRECTORY_NAME}/ that "
                f"{layout.manifest_name} does not track: a publication was interrupted between its "
                "rename and its commit, or somebody else put it there. It is left as it is; run "
                f"`{layout.repair_command}`",
                assessment_session.REPORT_DIRECTORY_NAME,
            )
        ]
    # From the log, which a manifest put back to an earlier state leaves alone: the second entry would
    # make both publications unreadable.
    lost = session_manifest._lost_publication(layout)
    if lost is not None:
        return [_issue("report-already-published", lost.message, lost.location)]
    history = layout.history
    if history.phase != assessment_session.CLOSED_STATUS and history.refusal is None:
        return [
            _issue(
                "report-session-not-closed",
                f"{layout.manifest_name} says this session is closed, and no operation closed it: "
                "the session was changed outside the workbench",
            )
        ]
    return commit._precondition_issues(root, layout)


def _rename_report(staging: Path, target: Path) -> None:
    """The instant a report becomes visible. Its own function so that a test can fail it."""
    os.rename(staging, target)


def _publish_bundle(layout: session_manifest.SessionLayout, files: Mapping[str, bytes]) -> None:
    """Stage `files` inside the session root, check them as the bundle they will be, and make them
    visible with one rename. On any failure before that, the staging directory is removed and there
    is no `report/`."""
    staging: Optional[Path] = None
    try:
        staging = Path(tempfile.mkdtemp(dir=str(layout.root), prefix=_STAGING_PREFIX))
        for name, payload in files.items():
            atomic_write_bytes(staging / name, payload)
        published_report._read_report_bundle(layout, staging)
        _rename_report(staging, layout.root / assessment_session.REPORT_DIRECTORY_NAME)
    except BaseException as exc:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, OSError):
            raise WorkbenchError(
                code=storage.OBJECT_UNWRITABLE_CODE,
                message=f"cannot publish the report: {exc}. Nothing was published",
                location=assessment_session.REPORT_DIRECTORY_NAME,
            ) from exc
        raise


def publish_report(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Publish a closed session's report, once.

    Writes `report/` -- the document, its Markdown and the record that hashes both -- by one rename,
    then commits `report_record` to the manifest under the operation the record embeds. `data` is
    `{session, document, markdown, status, record, path}`.

    Refuses, **writing nothing**: `session-not-found`, `workspace-locked`,
    `report-session-not-closed`, `report-already-published`, `report-publish-conflict`, the commit
    protocol's audit refusals, `report-invalid`, every refusal met while reading the session and
    every diagnosis `session validate` makes of it, each under its own code, `operation-invalid`,
    `object-unwritable`, and, last, `confirmation-required`.

    A failure after the rename is the commit's own, and is returned with `data`, because the report
    is there: `session repair` finishes the publication from the record.
    """
    root = Path(root)
    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)
    try:
        with lock.acquire_workspace_lock(root):
            return _publish_locked(
                root, session_manifest._load_layout(root), actor=actor, confirmed=confirmed
            )
    except WorkbenchError as exc:
        return exc.as_result()


def _publish_locked(
    root: Path, layout: session_manifest.SessionLayout, *, actor: str, confirmed: bool
) -> Result:
    issues: Sequence[Issue] = _unpublishable(root, layout)
    if issues:
        return Result.failure(issues)

    document = report_assembly._build_document(layout, status=report.STATUS_PUBLISHED)
    # What the reads refused comes first: it is the cause of what `validate` then finds.
    issues = _document_issues(document) or session_view_service.validate_session(root).issues
    if issues:
        return Result.failure(issues)

    markdown = report.render_markdown(document)
    files = report_assembly._report_files(document, markdown)
    content_hashes = {name: storage.bytes_digest(payload) for name, payload in files.items()}
    report_id = assessment_session.REPORT_ID_PREFIX + uuid.uuid4().hex
    operation = commit.prepare_operation(
        operation_type=assessment_session.REPORT_PUBLISHED_OPERATION_TYPE,
        actor=actor,
        detail=report_assembly.publication_detail(
            report_id=report_id, content_hashes=content_hashes, basis=document["basis"]
        ),
    )
    record = {
        "report_id": report_id,
        "session_id": layout.session_id,
        "operation": operation,
        "published_by": operation["actor"],
        "published_at": operation["occurred_at"],
        "content_hashes": content_hashes,
        "basis": document["basis"],
    }
    validation = validate_tree(
        record, assessment_session.REPORT_RECORD_SCHEMA_NAME, source_label="<report record>"
    )
    if not validation.ok:
        return Result.failure(
            _issue(
                "report-record-invalid",
                "refusing to publish a report record that is not schema-valid: "
                + validation.format_report(),
                assessment_session.REPORT_RECORD_PATH,
            )
        )

    if confirmed is not True:
        return Result.failure(
            _issue(
                "confirmation-required",
                "publishing signs this report off: it is immutable, and the session cannot publish "
                "another. Read the draft first, then confirm",
            )
        )

    files[assessment_session.REPORT_RECORD_NAME] = canonical_json_bytes(record)
    _publish_bundle(layout, files)

    result = commit.commit_workspace_change(
        root,
        layout=layout,
        prepared_operation=operation,
        updated_objects={
            assessment_session.REPORT_RECORD_OBJECT_NAME: assessment_session.REPORT_RECORD_PATH
        },
    )
    # From the manifest the commit returns, not a fresh read: one that failed here would hide a
    # publication that cannot be taken back.
    committed = (
        layout
        if result.data is None
        else session_manifest.SessionLayout.from_manifest(root, result.data)
    )
    return Result(
        data={
            "session": session_manifest.session_descriptor(committed),
            "document": document,
            "markdown": markdown,
            "status": document["status"],
            "record": record,
            "path": assessment_session.REPORT_DIRECTORY_NAME,
        },
        issues=result.issues,
    )
