"""The verb that records what a session is conducted under.

:func:`declare` copies one document the SUT developer supplied into the session store and records it
as the session's configuration baseline or as one of its developer instructions. It is allowed only
until `session open` freezes the declarations; until then, declaring the same key again replaces the
earlier document.

It takes the session root, returns a :class:`~tools.assessment.workbench.errors.Result` and does not
raise. The readers of what it writes are in `session_declarations`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Union, cast

from tools.assessment.workbench import assessment_session, commit, lock, session_manifest, storage
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree


def _declaration_argument_issues(kind: Any, ref: Any) -> list[Issue]:
    """Everything wrong with the `kind`/`ref` pair, before any file is opened."""
    issues: list[Issue] = []
    kinds = assessment_session.declaration_kinds()
    if kind not in kinds:
        issues.append(
            assessment_session._issue(
                "declaration-kind-invalid",
                f"{kind!r} is not a declaration kind; expected one of {list(kinds)}",
                location="declarations",
            )
        )
        return issues

    if kind == assessment_session.KEYED_DECLARATION_KIND:
        if not isinstance(ref, str) or not ref:
            issues.append(
                assessment_session._issue(
                    "declaration-ref-invalid",
                    "a developer-instructions declaration must name the reference it answers "
                    "(--ref), because a session carries one instruction set per operation claim "
                    "and the reference is what tells them apart; a test case's "
                    "developer_instructions_ref is the value to give",
                    location="declarations",
                )
            )
    elif ref is not None:
        issues.append(
            assessment_session._issue(
                "declaration-ref-invalid",
                f"a {kind} declaration takes no --ref: there is exactly one per session, so there "
                "is nothing to key it on",
                location="declarations",
            )
        )
    return issues


def _read_declared_file(source: Path) -> bytes:
    """The bytes of the file being declared, or `declaration-file-unreadable`, raised."""
    # Read **once**, and the same bytes are both hashed and stored. Hashing the path here
    # and handing the path to `storage.write_file_object` later would be two reads of a
    # file this project does not own: a source edited between them would put a digest in
    # `declaration.hash` that names bytes the store does not hold, and nothing anywhere
    # compares the two -- `read_file_object` verifies an object against its own filename,
    # which the second read is what produced.
    try:
        return storage.read_source_bytes(source)
    except WorkbenchError as exc:
        if exc.issue.code == "object-unreadable":
            raise WorkbenchError(
                assessment_session._issue(
                    "declaration-file-unreadable",
                    f"cannot read the declared file {source}: {exc.issue.message}",
                    location="declarations",
                )
            ) from exc
        raise


def _declaration_document(
    layout: session_manifest.SessionLayout,
    *,
    kind: str,
    ref: Optional[str],
    source: Path,
    digest: str,
    bytes_object: str,
    actor: str,
) -> dict[str, Any]:
    """The declaration document: whose file this is, what it hashes to, and where its bytes go."""
    declaration = {
        "declaration_id": assessment_session.DECLARATION_ID_PREFIX + uuid.uuid4().hex,
        # The session this document belongs to, so a declaration copied whole into another
        # session is refused on the read rather than resolving there (`load_declarations`).
        "session_id": layout.session_id,
        "kind": kind,
        "locator": str(source),
        "hash": digest,
        "object": bytes_object,
        "declared_by": actor,
        "declared_at": commit._now_utc_iso(),
    }
    if kind == assessment_session.KEYED_DECLARATION_KIND:
        # Required for this kind; `_declaration_argument_issues` checked it.
        declaration["ref"] = cast(str, ref)
    return declaration


def _invalid_declaration_issue(declaration: Mapping[str, Any]) -> Optional[Issue]:
    """`declaration-invalid` when the assembled document is not schema-valid."""
    validation = validate_tree(
        declaration,
        assessment_session.SESSION_DECLARATION_SCHEMA_NAME,
        source_label="<session declaration>",
    )
    if validation.ok:
        return None
    # Unreachable for any argument that cleared the checks of `declare`; kept as the same
    # fail-closed boundary every other service puts over its own commit point, so a
    # future field cannot reach disk unvalidated.
    return assessment_session._issue(
        "declaration-invalid",
        "refusing to record a declaration that is not schema-valid: " + validation.format_report(),
        location="declarations",
    )


def _commit_declaration(
    root: Path,
    *,
    layout: session_manifest.SessionLayout,
    operation: Mapping[str, Any],
    document_object: str,
    declaration: Mapping[str, Any],
    payload: bytes,
    replaced: bool,
) -> Result:
    """Store the bytes and then the document, commit both, and report what was recorded.

    Not `session_commit.commit_documents`, which writes documents only: the bytes are stored first,
    so a document on disk never names bytes that were not written.
    """
    bytes_object = declaration["object"]
    stored = storage.write_bytes_object(
        root / assessment_session.DECLARATIONS_CATEGORY, bytes_object, payload
    )
    document_path = storage.write_content_addressed_object(
        root / assessment_session.DECLARATIONS_CATEGORY, document_object, declaration
    )

    result = commit.commit_workspace_change(
        root,
        layout=layout,
        prepared_operation=operation,
        updated_objects={document_object: document_path, bytes_object: stored},
        updated_status=assessment_session.DECLARING_STATUS,
    )
    if not result.ok:
        return result

    # Re-read from disk rather than reporting the in-memory assumption that produced the
    # manifest. Through the layout loader directly, not through `read_session`: `declare`
    # is already wrapped by `except WorkbenchError -> as_result()`, so wrapping the failure
    # in a `Result` here only to unwrap it again would be ceremony over a branch that
    # cannot be taken.
    descriptor = session_manifest.session_descriptor(session_manifest._load_layout(root))

    return Result.success(
        {
            "session": descriptor,
            "kind": declaration["kind"],
            "ref": declaration.get("ref"),
            "declaration_id": declaration["declaration_id"],
            "object": document_object,
            "path": result.data["objects"][document_object],
            "content_hash": storage.content_digest(declaration),
            "bytes_object": bytes_object,
            "bytes_path": result.data["objects"][bytes_object],
            "hash": declaration["hash"],
            "replaced": replaced,
        }
    )


def declare(
    root: Union[str, Path],
    *,
    kind: str,
    file: Union[str, Path],
    ref: Optional[str] = None,
    actor: str,
) -> Result:
    """Record one developer-supplied document the session is conducted under.

    Both kinds go through one verb because they are the same shape of thing -- a document the SUT
    developer supplied, whose bytes must be reproducible and whose provenance must be attributable --
    and two near-identical verbs would be two code paths to keep in agreement.

    The bytes are **copied into the session store**, content-addressed through Task 3's raw-bytes
    store, and `hash` is the digest of those bytes -- of the *same read* that was stored, since the
    source is read once here and both the recorded digest and the stored object come from it. A hash
    recorded beside a `locator` that points at a file on a machine the assessor does not control can
    only be asserted, never re-checked, and this project does not record assertions where it can
    record checks. The original filename survives in `locator`.

    **Declarations are replaced by key, not by kind.** A `configuration-baseline` has one slot per
    session. A `developer-instructions` declaration is keyed by its `ref`, so three instruction sets
    for three operation claims coexist, and re-declaring one of them supersedes only that one. A
    superseded document and its bytes are orphaned rather than deleted -- referenced by nothing and
    read by nothing, exactly as an interrupted write orphans an object -- because deleting them
    would remove content an earlier audit entry names.

    Refuses, writing nothing: `session-not-found`, `session-open`, `declaration-kind-invalid`,
    `declaration-ref-invalid`, `declaration-file-unreadable`, and whatever the commit protocol
    refuses with. Commits with status `declaring`.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    issues = _declaration_argument_issues(kind, ref)
    if issues:
        return Result.failure(issues)

    source = Path(file)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            opened = session_manifest._session_open_issue(layout, "recording a declaration")
            if opened is not None:
                return Result.failure(opened)

            document_object = assessment_session.declaration_object_name(kind, ref)
            bytes_object = assessment_session._bytes_object_name(document_object)
            replaced = document_object in layout.objects

            # The source is read *before* anything is written, so an unreadable file is refused
            # while the store is still untouched -- and so the declaration document, which records
            # that digest, can be built and validated before anything is written at all.
            payload = _read_declared_file(source)
            digest = storage.bytes_digest(payload)

            declaration = _declaration_document(
                layout,
                kind=kind,
                ref=ref,
                source=source,
                digest=digest,
                bytes_object=bytes_object,
                actor=actor,
            )

            # The operation record is minted here, ahead of both writes, so an unusable `actor` is
            # refused as `operation-invalid` rather than surfacing further down as a *document* that
            # is not schema-valid -- which is a true statement about a document nobody asked about
            # and a confusing answer to "your actor is empty".
            operation = commit.prepare_operation(
                operation_type=assessment_session.DECLARATION_RECORDED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "declaration_id": declaration["declaration_id"],
                    "kind": kind,
                    "ref": ref,
                    "hash": digest,
                    "replaced": replaced,
                },
            )

            invalid = _invalid_declaration_issue(declaration)
            if invalid is not None:
                return Result.failure(invalid)

            return _commit_declaration(
                root,
                layout=layout,
                operation=operation,
                document_object=document_object,
                declaration=declaration,
                payload=payload,
                replaced=replaced,
            )
    except WorkbenchError as exc:
        return exc.as_result()
