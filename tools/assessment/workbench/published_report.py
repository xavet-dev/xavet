"""The published report of an assessment session, read back from its `report/` directory (M3C).

This module answers two questions:

- **Do the three files agree?** :func:`_read_report_bundle` reads the record, the document and the
  Markdown, and refuses unless they are one report of this session. It does not ask whether the
  manifest tracks them, so that a publication can check its staging directory before the rename.
- **Is it the report this session published?** :func:`_read_published_report` also holds the record
  against the publication in the audit log and the manifest.

:func:`_unexpected_report_entries` names what else lies in the directory. `report_service` writes
the bundle; the readers are below it because `session_inspection`, `session_view_service` and
`report_assembly` need them too.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from tools.assessment import _filesystem
from tools.assessment.workbench import assessment_session, audit, session_manifest, storage
from tools.assessment.workbench.errors import WorkbenchError, parse_json, validate_tree


@dataclass(frozen=True)
class _ReportBundle:
    """One `report/` bundle whose parts were shown to agree. The `*_bytes` are the files as they
    stand, which is what the record's digests are over."""

    record: dict
    record_bytes: bytes
    document: dict
    document_bytes: bytes
    markdown_bytes: bytes


def _bundle_refusal(code: str, message: str, name: str) -> WorkbenchError:
    """A refusal (`code`) located at the bundle's file `name`."""
    return WorkbenchError(
        code=code,
        message=message,
        location=f"{assessment_session.REPORT_DIRECTORY_NAME}/{name}",
    )


def _read_bundle_file(directory: Path, name: str, code: str) -> bytes:
    """One file of the bundle in `directory`, refused (`code`) unless it is a regular file."""
    path = directory / name
    try:
        if (
            _filesystem.is_symlink(directory)
            or _filesystem.is_symlink(path)
            or not _filesystem.is_file(path)
        ):
            raise _bundle_refusal(code, f"the published report has no regular file {name}", name)
        return _filesystem.read_bytes(path)
    except OSError as exc:
        raise _bundle_refusal(code, f"cannot read {path}: {exc}", name) from exc


def _parse_bundle_document(payload: bytes, name: str, code: str, schema_name: str) -> dict:
    """One JSON file of the bundle, refused (`code`) unless it parses and is schema-valid."""
    try:
        tree = parse_json(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _bundle_refusal(code, f"{name} is not parseable JSON: {exc}", name) from exc
    validation = validate_tree(tree, schema_name, source_label=f"<{name}>")
    if not validation.ok:
        raise _bundle_refusal(
            code, f"{name} is not schema-valid: " + validation.format_report(), name
        )
    return tree


def _check_record_operation(record: dict) -> None:
    """Refuse a report record that disagrees with the publish operation it embeds.

    Both are in the one file. Whether the session committed that operation is
    :func:`_read_published_report`'s question.
    """
    operation = record["operation"]
    stated = (
        assessment_session.REPORT_PUBLISHED_OPERATION_TYPE,
        record["published_by"],
        record["published_at"],
        record["report_id"],
        record["content_hashes"],
    )
    embedded = (
        operation["operation_type"],
        operation["actor"],
        operation["occurred_at"],
        operation["detail"].get("report_id"),
        operation["detail"].get("content_hashes"),
    )
    if stated != embedded:
        raise _bundle_refusal(
            "report-record-invalid",
            "the report record and the publish operation it embeds disagree about who published "
            "what, or when",
            assessment_session.REPORT_RECORD_NAME,
        )


def _read_report_bundle(
    layout: session_manifest.SessionLayout, directory: Optional[Path] = None
) -> _ReportBundle:
    """The report bundle in `directory` (the session's `report/` unless given), or a refusal.

    Whether the manifest tracks it is not asked: the publication checks its staging directory with
    this before the rename, and a bundle whose commit never happened is read the same way.

    `report-record-invalid`: the record is missing, is not schema-valid, is another session's, or
    disagrees with the operation it embeds. `report-invalid`: a file is missing or is not the one the
    record hashes, or the document is not schema-valid, not `published`, or not about what the record
    says. A link is refused wherever a file or the directory is expected.
    """
    directory = (
        layout.root / assessment_session.REPORT_DIRECTORY_NAME if directory is None else directory
    )

    record_code, report_code = "report-record-invalid", "report-invalid"
    record_bytes = _read_bundle_file(directory, assessment_session.REPORT_RECORD_NAME, record_code)
    record = _parse_bundle_document(
        record_bytes,
        assessment_session.REPORT_RECORD_NAME,
        record_code,
        assessment_session.REPORT_RECORD_SCHEMA_NAME,
    )
    if record["session_id"] != layout.session_id:
        raise _bundle_refusal(
            record_code,
            f"the report record is about the session {record['session_id']!r}, not "
            f"{layout.session_id!r}",
            assessment_session.REPORT_RECORD_NAME,
        )
    _check_record_operation(record)

    payloads = {
        name: _read_bundle_file(directory, name, report_code)
        for name in (
            assessment_session.REPORT_DOCUMENT_NAME,
            assessment_session.REPORT_MARKDOWN_NAME,
        )
    }
    for name, payload in payloads.items():
        actual, expected = storage.bytes_digest(payload), record["content_hashes"][name]
        if actual != expected:
            raise _bundle_refusal(
                report_code,
                f"{name} hashes to {actual}, and the report record says {expected}: these are not "
                "the bytes that were published",
                name,
            )
    document = _parse_bundle_document(
        payloads[assessment_session.REPORT_DOCUMENT_NAME],
        assessment_session.REPORT_DOCUMENT_NAME,
        report_code,
        assessment_session.REPORT_SCHEMA_NAME,
    )
    if (
        document["status"] != assessment_session.REPORT_PUBLISHED_STATUS
        or document["session"]["session_id"] != layout.session_id
        or document["basis"] != record["basis"]
    ):
        raise _bundle_refusal(
            report_code,
            "the document is not the published report of this session that its record describes",
            assessment_session.REPORT_DOCUMENT_NAME,
        )
    return _ReportBundle(
        record=record,
        record_bytes=record_bytes,
        document=document,
        document_bytes=payloads[assessment_session.REPORT_DOCUMENT_NAME],
        markdown_bytes=payloads[assessment_session.REPORT_MARKDOWN_NAME],
    )


def _read_published_report(layout: session_manifest.SessionLayout) -> _ReportBundle:
    """The bundle the manifest tracks, or :func:`_read_report_bundle`'s refusal.

    `report-record-invalid` also for a record tracked anywhere but where a publication files it, and
    for one whose operation is not the publication this session committed. The manifest tracks the
    record by a fixed path and states no digest, so without that the three files would only have to
    agree with each other. The operation holds both files' digests, and it is in the audit log, as
    the last operation, or in both: a repair after it replaces the last operation, and a crash
    before its audit entry leaves only that. Every one found must be the record's own.
    """
    tracked = layout.objects[assessment_session.REPORT_RECORD_OBJECT_NAME]
    if tracked != assessment_session.REPORT_RECORD_PATH:
        raise WorkbenchError(
            code="report-record-invalid",
            message=(
                f"{layout.manifest_name} tracks the report record at {tracked!r}, and a "
                f"publication files it at {assessment_session.REPORT_RECORD_PATH!r}"
            ),
            location=f"objects.{assessment_session.REPORT_RECORD_OBJECT_NAME}",
        )
    bundle = _read_report_bundle(layout)
    committed = layout.history.publications
    recorded = audit.audit_event_for_operation(bundle.record["operation"])
    if not committed or any(event != recorded for event in committed):
        raise WorkbenchError(
            code="report-record-invalid",
            message=(
                f"the report record embeds the publish operation {recorded['event_id']!r}, and "
                + (
                    "this session committed another publication, or that one with another content"
                    if committed
                    else "neither the audit log nor the manifest holds a publication"
                )
                + ": the report is not the one that was published"
            ),
            location=assessment_session.REPORT_RECORD_PATH,
        )
    return bundle


def _directory_entries(layout: session_manifest.SessionLayout, name: str) -> list[str]:
    """Every name in the session's directory `name`, sorted; none when there is no such directory.
    Raises `object-unreadable` when it cannot be listed, and `workspace-path-escape` when a link
    leads out of the session: what is there is not the session's to name."""
    try:
        return sorted(os.listdir(_filesystem.resolve_inside(layout.root, layout.root / name)))
    except _filesystem.PathEscape as exc:
        raise WorkbenchError(
            code="workspace-path-escape", message=f"{name}/ {exc}", location=name
        ) from exc
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise WorkbenchError(
            code="object-unreadable", message=f"cannot list {name}/: {exc}", location=name
        ) from exc


def _unexpected_report_entries(layout: session_manifest.SessionLayout) -> list[str]:
    """What `report/` holds beside the three files a publication writes."""
    written = {
        assessment_session.REPORT_DOCUMENT_NAME,
        assessment_session.REPORT_MARKDOWN_NAME,
        assessment_session.REPORT_RECORD_NAME,
    }
    return [
        name
        for name in _directory_entries(layout, assessment_session.REPORT_DIRECTORY_NAME)
        if name not in written
    ]


def _strings(value: Any) -> tuple[str, ...]:
    """The strings of a list in a bound test case. Anything else in it can only fail to satisfy a
    rule of `session_comparisons._comparison_refusal`.
    """
    if not isinstance(value, list):
        return ()
    return tuple(entry for entry in value if isinstance(entry, str))
