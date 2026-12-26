"""What an assessment session declares it was conducted under.

This module answers one question: **which configuration baseline and which developer instructions
were declared in this session**. :func:`load_declarations` returns all of them or refuses, for a
caller that decides something by the set. :func:`_declarations_with_failures` returns what could be
read with one refusal per document that could not, for a view of a damaged session.
:func:`configuration_baseline_declaration` is the one baseline that trials and intakes are bound to.

Every document is checked again on each read: its schema, its slot, its session, and the operation
that recorded it. What a declared file *says* is not read here.

`declaration_service` writes the declarations. The readers are below it because `trial_service` and
`evidence_service` need them too, and neither may import a service that governs the session itself.
"""

from __future__ import annotations

from typing import Any, Mapping

from tools.assessment.workbench import assessment_session, session_manifest, storage
from tools.assessment.workbench.errors import WorkbenchError, validate_tree


def _is_declaration_document_name(name: str) -> bool:
    """Is `name` the slot of a declaration *document* (rather than of its bytes, or of anything
    else this session tracks)?

    Derived from :func:`assessment_session.declaration_object_name`, never from a second list of
    literals: a third declaration kind added to the vocabulary would otherwise be accepted by
    `declare`, written to disk, and then be invisible to `load_declarations`, `session show` and the
    open-completeness check -- silently, and only for the kind nobody had thought to add here.
    """
    if name.endswith(assessment_session._BYTES_OBJECT_SUFFIX):
        return False
    if name.startswith(assessment_session._KEYED_DECLARATION_OBJECT_PREFIX):
        return True
    return name in {
        assessment_session.declaration_object_name(kind, None)
        for kind in assessment_session.declaration_kinds()
        if kind != assessment_session.KEYED_DECLARATION_KIND
    }


def _empty_declarations() -> dict:
    """The shape :func:`load_declarations` returns before anything is read into it: one slot per
    unkeyed kind, and a `ref`-keyed map for the keyed one."""
    return {
        kind: ({} if kind == assessment_session.KEYED_DECLARATION_KIND else None)
        for kind in assessment_session.declaration_kinds()
    }


def _read_declaration_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked declaration document, read content-addressed **and validated**, or a refusal.

    Read and validated exactly as `load_participant_register` validates on every read, and for the
    same reason: content addressing proves only that the bytes match the name they are filed under,
    so an `objects` entry repointed at a hash-valid document of some other shape would otherwise be
    read as a declaration and then indexed by fields it does not have. Root content is
    untrusted, and a `KeyError` or an `AttributeError` escaping this reader would reach the CLI as
    exit 3 -- "a genuine programming bug" -- for a file an assessor edited.

    Four checks, in order: the schema (`declaration-invalid`); that the document is filed under the
    slot its own `kind`/`ref` name (`declaration-invalid` again -- a document moved into another
    declaration's slot would supersede a declaration it is not); that it belongs to this session
    (`declaration-session-mismatch`, the declaration's counterpart of `register-session-mismatch`); and
    that it is the one its operation states (:func:`_check_declared`).

    The *bytes* are not read here: this answers what was declared, not what the document says.

    One document at a time, so :func:`_declarations_with_failures` can hold a refusal against the
    document it is about instead of against the whole set.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.SESSION_DECLARATION_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="declaration-invalid",
            message=(
                f"the declaration document {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session.declaration_object_name(document["kind"], document.get("ref"))
    if expected != name:
        raise WorkbenchError(
            code="declaration-invalid",
            message=(
                f"the declaration document {path} is tracked as {name!r}, but a "
                f"{document['kind']} declaration of {document.get('ref')!r} is recorded under "
                f"{expected!r}: a document filed in another declaration's slot would supersede "
                "a declaration it is not"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="declaration-session-mismatch",
            message=(
                f"the declaration document {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a declaration that "
                "hashes to its own name is still another session's document, and this session "
                "would be reported as conducted under a baseline nobody declared for it"
            ),
            location=f"objects.{name}",
        )
    _check_declared(layout, name, document)
    return document


def _check_declared(
    layout: session_manifest.SessionLayout, name: str, document: Mapping[str, Any]
) -> None:
    """Refuse (`declaration-invalid`) a declaration that contradicts the operation that recorded it.

    That operation states no digest of the document, only its id, its actor and the digest of the
    declared file. So an edit of `locator` or `declared_at` alone is not told from here.
    """
    if layout.history.refusal is not None:
        return
    event = layout.history.declared.get(name)
    stated = event and (
        event["detail"].get("declaration_id"),
        event["detail"].get("hash"),
        event["actor"],
    )
    if stated != (document["declaration_id"], document["hash"], document["declared_by"]):
        raise session_manifest._unrecorded(
            name, code="declaration-invalid", stated=event is not None
        )


def _declarations_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[dict, list[WorkbenchError]]:
    """Every declaration that could be read, and one refusal per document that could not.

    The collecting spelling underneath :func:`load_declarations`. It exists because
    :func:`session_view_service.get_session_view` promises an assessor the parts of a damaged
    session that survived: a session with a baseline and three instruction sets, one of which was
    edited out of band, has three intact declarations to show, and reporting the one failure
    *instead of* all four would hide them. Failures come back in tracked-object order, each naming
    the document it is about -- `objects.<name>` for the checks made here, the object's own file
    name for a storage-level address or hash failure -- so the caller never has to guess which
    document a refusal refers to.
    """
    declarations = _empty_declarations()
    failures: list[WorkbenchError] = []
    for name in sorted(layout.objects):
        if not _is_declaration_document_name(name):
            continue
        try:
            document = _read_declaration_document(layout, name)
        except WorkbenchError as exc:
            failures.append(exc)
            continue

        if document["kind"] == assessment_session.KEYED_DECLARATION_KIND:
            declarations[document["kind"]][document["ref"]] = document
        else:
            declarations[document["kind"]] = document
    failures.extend(
        session_manifest._lost_records(
            layout, _is_declaration_document_name, code="declaration-invalid"
        )
    )
    return declarations, failures


def load_declarations(layout: session_manifest.SessionLayout) -> dict:
    """Every declaration this session tracks, grouped the way the two kinds actually differ.

    Returns `{"configuration-baseline": {...} | None, "developer-instructions": {ref: {...}}}` --
    one slot for the baseline, a map keyed by `ref` for the instruction sets. The shape says the
    asymmetry out loud rather than leaving a caller to discover that one list can hold several
    entries with the same `kind`.

    The **all-or-nothing** spelling: a single unreadable document raises, because a caller deciding
    whether this session may be opened -- or what it was conducted under -- must not be handed a set
    that silently omits one. `get_session_view` is the one caller that wants the other answer, and
    it goes through :func:`_declarations_with_failures` instead. What each document is checked for
    is written out in :func:`_read_declaration_document`; the refusal raised here is the first of
    them in tracked-object order.
    """
    declarations, failures = _declarations_with_failures(layout)
    if failures:
        raise failures[0]
    return declarations


def configuration_baseline_declaration(
    declarations: Mapping[str, Any], *, consequence: str
) -> Mapping[str, Any]:
    """This session's one `configuration-baseline` declaration, or `declaration-missing`.

    Held here rather than in either service because both need it and neither owns it:
    `trial_service._frozen_initial_state` binds a trial to the baseline it was conducted under, and
    `evidence_service` binds every intake to the same one. Written twice it was the same
    four-sentence refusal in two places, differing only in the clause naming what the caller could
    not then do -- which `consequence` supplies, so the sentence says what is actually lost while
    the condition and the code have one spelling.

    Re-raises the **existing** `declaration-missing` rather than minting a code: `session open
    --confirm` already refuses a session that declares no `configuration-baseline` as exactly that
    code, so on an open session -- the only state either caller runs in -- this branch is
    unreachable by any supported command sequence. It is kept as the same fail-closed boundary every
    service puts over its own commit point: a session whose declarations were removed out of band
    must refuse to record a configuration binding it does not have.

    Raises :class:`WorkbenchError` (`declaration-missing`).
    """
    baseline = declarations["configuration-baseline"]
    if baseline is None:
        raise WorkbenchError(
            code="declaration-missing",
            message=(
                f"this session declares no configuration-baseline, so {consequence}. An open "
                "session always has one -- `session open --confirm` refuses without it -- so this "
                "session's declarations have been changed outside the workbench."
            ),
            location="declarations",
        )
    return baseline
