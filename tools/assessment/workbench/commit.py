"""The recoverable, operation-tagged, self-defending commit protocol.

Every externally visible mutating workbench operation -- profile intake, reference intake, plan
generation, review, freeze, repair -- finishes with exactly one call to
:func:`commit_workspace_change`. That is what turns the roadmap's "all consequential assessor
actions enter the audit trail" requirement into an invariant a later commit can *check*, rather than
a convention each service is trusted to follow.

One commit is four ordered steps, and the order is the design:

1. **Refuse if the workspace's current `last_operation` is not already audited.** A crash between
   step 3 and step 4 leaves a manifest carrying an operation the log never recorded. Overwriting
   that `last_operation` with a new one would erase the only evidence the gap ever existed --
   converting a detectable inconsistency into an undetectable one -- so a commit refuses instead
   and points at `repair_workspace` (Task 8), which is the only sanctioned way out. The refusal is
   emitted before anything is written, so a refused attempt leaves both files byte-identical.
2. **Fail closed, with a distinct code, if the log cannot be trusted.**
   `"audit-log-unreadable"`/`"audit-log-corrupt"` and `"unaudited-prior-operation"` are never
   conflated: the first two mean "this workspace's history cannot be inspected", the third means "it
   can, and this operation is missing from it". Offering repair for the first two would invite a
   catch-up append against data nobody could read -- which may double-record an entry that is in
   fact already there. The two fail-closed codes are themselves kept apart, because a log file that
   cannot be opened and a log carrying one corrupt line are different problems with different
   remedies (`audit.log_refusal_issue`).
3. **Replace the root's manifest atomically. This is the commit point.** Everything before it is
   preparation a crash discards; after it, the workspace already carries the new state.
4. **Append the audit entry, reusing the very same record.** :func:`audit.audit_event_for_operation`
   is a pure field rename, so nothing is minted twice and the entry can be compared to
   `last_operation` field for field.

Two consequences worth stating, because later tasks depend on them:

- **The audit append is called through the `audit` module attribute** (`audit.append_audit_event`),
  never a `from ... import` binding. `tests/_workbench_fixtures.inject_crash_after_manifest_replace`
  simulates a crash by patching that attribute; a direct binding would silently defeat it and make
  every crash test in `test_commit.py` vacuous. `test_commit.py` asserts the call style in source.
- **A caller may supply an already-prepared operation** (`prepared_operation`). `freeze_plan`
  (Task 15) mints its record, embeds it in `freeze-record.json`, publishes `frozen/` with an atomic
  rename, and only then commits -- so the record persisted before publication and the record
  committed afterwards must be the same five values. This module uses a supplied record verbatim:
  it validates it, copies it, and regenerates nothing.

Failure reporting follows the plan's boundary rule. :func:`commit_workspace_change` returns a
:class:`~tools.assessment.workbench.errors.Result` and does not raise for any anticipated failure,
including one that happens *after* the commit point: an audit append that fails with a
:class:`~tools.assessment.workbench.errors.WorkbenchError` is reported as issues **plus** the new
manifest as `data`, because both facts -- the workspace changed, and the entry is missing -- are
what the caller and `repair_workspace` need. :func:`prepare_operation` raises instead: it sits below
the service boundary and is called with programmatic arguments only.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Union, cast

from tools.assessment import _filesystem
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench import audit, storage
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    json_tree_defect,
    validate_tree,
)
from tools.assessment.workbench.layout import ManifestLayout
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    WORKSPACE_SCHEMA_NAME,
    WORKSPACE_VERSION,
)

#: Prefix of every minted operation id. The id itself is a UUID4 hex: operation ids need to be
#: unique, never ordered or parsed, and nothing anywhere derives meaning from one (the same
#: discipline M2c2 established for `variant_ref`/`path_ref`).
OPERATION_ID_PREFIX = "op-"

#: The five fields an operation record carries, in the order the manifest and the schema document
#: them.
OPERATION_FIELDS = ("operation_id", "operation_type", "actor", "occurred_at", "detail")

#: The characters an operation record may not contain, by name. An operation record is the one tree
#: in the workbench that has to survive **two** serializations of two different kinds and come back
#: identical from both: `storage.atomic_replace_manifest` writes it into the root's manifest, and
#: `audit.append_audit_event` writes the matching event into a JSON-Lines log. These three characters
#: are ordinary text to JSON and line terminators to almost everything else, and they break both
#: sides differently: in the log they cut one event into two unparseable fragments unless escaped
#: (`audit` module docstring), and in the manifest `yaml.safe_dump` emits U+0085 raw where
#: `yaml.safe_load` then **folds it to a space** -- so the manifest and the audit trail come to
#: record two different actors for one operation, silently, and the commit precondition that exists
#: to prove an operation was audited compares two values that no longer match.
#:
#: They are refused here rather than normalised. `cli/main.ACTOR_HELP` promises `--actor` is
#: "recorded verbatim in the workspace's audit trail", and an audit trail that quietly rewrites the
#: assessor it names is worth less than one that declines to record a name it cannot carry
#: faithfully. Refusing is also the only answer that is the same on both sides: a normalisation would
#: have to be applied identically by every future writer of a `last_operation`, whereas an operation
#: record that never contains them cannot diverge at all. None of the three is a character any name,
#: identifier or path *needs*; they arrive as artifacts of text pasted from a PDF or web page
#: (U+2028/U+2029) or converted from Windows-1252 (U+0085).
_FORBIDDEN_OPERATION_CHARACTERS = (
    ("\u2028", "U+2028 LINE SEPARATOR"),
    ("\u2029", "U+2029 PARAGRAPH SEPARATOR"),
    ("\u0085", "U+0085 NEXT LINE"),
)


def _issue(code: str, message: str, location: str = WORKSPACE_MANIFEST_NAME) -> Issue:
    return Issue(code=code, message=message, location=location)


def _manifest_location(layout: Any) -> str:
    """The `Issue.location` for a problem with the root's *own* manifest.

    The governing layout names it -- `workspace.yaml` for an M2Da workspace, `session.yaml` for an
    M3A-1 session -- so an issue points a reader at the file that actually carries the state. The
    fallback covers the one failure that is *about* the layout not being a layout at all, where
    there is no `manifest_name` to read and the workspace's is the only honest guess.
    """
    return getattr(layout, "manifest_name", None) or WORKSPACE_MANIFEST_NAME


def _operation_issues(operation: Any) -> list[Issue]:
    """Every reason `operation` is not a usable five-field operation record (empty when it is).

    The record has no standalone schema of its own: it is the `last_operation` subschema of
    `assessment-workspace.schema.json`, so it is validated *in situ*, inside a probe manifest, and
    the messages the validator produces name the real field paths (`last_operation.detail`, ...).

    **The probe is a workspace manifest even when the root being committed to is a session**, and
    that is a deliberate coupling rather than an oversight: `prepare_operation` mints a record
    before any layout is in hand -- a caller may prepare one, crash, and commit it later -- so there
    is no governing layout here to ask for a `schema_name`. What makes it sound is that the two
    manifests' `operation_record` subschemas impose the *same* constraints, differing only in their
    prose descriptions. That is not a coincidence to rely on silently: it is asserted by
    `test_session_schema.py::
    test_the_session_and_workspace_operation_record_subschemas_impose_the_same_constraints`, which
    fails the moment a divergence would make this validation miss something on the session side.

    Plain-JSON-ness is checked here too, deliberately, and through `errors.json_tree_defect` rather
    than a bare "does it serialize?": `detail` is free-form and reaches this module from services
    that assemble it themselves. A value the canonical-JSON encoder cannot represent (a `Path`, a
    dataclass) would otherwise surface at the audit append -- that is, *after* the commit point --
    turning a caller's serialization bug into an unaudited workspace. And the encoder is not a
    sufficient gate on its own: `json.dumps` defaults to `allow_nan=True` and silently stringifies
    non-string keys, so a `detail` carrying `NaN` or an integer key would serialize "successfully"
    into `workspace.yaml` and into the audit log, and come back out of this function's own
    `Result.data`. This is the family's one **write**-side boundary (`errors` module docstring):
    keeping a non-strict tree out at the source is what stops the read-side guards from having to
    catch it on the way back out, by which point the audit reader calls the log corrupt.

    The last check is the same argument one level down: representable in JSON is not the same as
    *recoverable from both files this record is written into*. See
    :func:`_forbidden_character_issues`.
    """
    if not isinstance(operation, Mapping):
        return [
            _issue(
                "operation-invalid",
                f"operation record must be a mapping, got {type(operation).__name__}",
                location="last_operation",
            )
        ]

    # Run **before** the schema validation below, not after it. `jsonschema` walks the instance
    # recursively, so for a `detail` nested deeper than it can walk, a guard placed after that call
    # never runs for exactly the trees it exists to refuse. `json_tree_defect` is iterative and
    # returns cleanly at any depth (`errors` module docstring), which is what makes it safe to put
    # first; the cost is only that a record which is *both* non-JSON and schema-invalid now names
    # the non-JSON value rather than the missing field, which is the more specific diagnosis anyway.
    defect = json_tree_defect(dict(operation))
    if defect is not None:
        return [
            _issue(
                "operation-invalid",
                f"operation record is not a plain JSON tree and cannot be recorded: {defect}",
                location="last_operation",
            )
        ]

    probe = {
        "workspace_version": WORKSPACE_VERSION,
        "status": "new",
        "objects": {},
        "last_operation": dict(operation),
    }
    # The guard above answers "can JSON *represent* this?", not "can a recursive validator *reach*
    # the bottom of it?" -- a tree of plain dicts nested past the validator's limit clears the guard
    # and then exhausts the stack inside `iter_errors`. `validate_tree` owns that translation for the
    # whole workbench (`errors` module docstring), so depth is refused as the property of the record
    # it is rather than crossing the commit boundary as the one exception nothing translates (the
    # same reasoning `storage.content_digest` applies to the encoder).
    validation = validate_tree(
        probe, WORKSPACE_SCHEMA_NAME, source_label="<workbench operation record>"
    )
    if not validation.ok:
        return [
            _issue(
                "operation-invalid",
                "operation record is not a valid five-field operation: "
                + validation.format_report(),
                location="last_operation",
            )
        ]

    # `json_tree_defect` above is the strict answer and is iterative, so it returns cleanly at any
    # depth; this stays because the *encoder* is what can run out of stack, as
    # `storage.content_digest` documents. Without it, such an operation record would commit its
    # manifest and then raise `RecursionError` out of the audit append, past the commit point.
    try:
        encoded = canonical_json_bytes(dict(operation))
    except (TypeError, ValueError, RecursionError) as exc:
        return [
            _issue(
                "operation-invalid",
                f"operation record is not a plain JSON tree and cannot be recorded: {exc}",
                location="last_operation",
            )
        ]
    return _forbidden_character_issues(operation, encoded)


def _forbidden_character_issues(operation: Mapping[str, Any], encoded: bytes) -> list[Issue]:
    """Refuse an operation record carrying a character the manifest and the log cannot both keep.

    See :data:`_FORBIDDEN_OPERATION_CHARACTERS` for what those are and why refusing beats
    normalising. Scoped to the operation record on purpose, and not folded into
    `errors.json_tree_defect`: that guard answers "can JSON represent this?" and runs on **read**
    boundaries too, where these characters round-trip perfectly well (a content-addressed object or
    a lock file carries them unharmed). This is the narrower question of what can survive the two
    serializations *this one record* is written through, so it belongs at the one write-side
    boundary every `last_operation` and every audit line passes.

    The scan runs over the canonical encoding rather than a fresh walk of the tree: JSON's
    structural characters are all ASCII and a UTF-8 multi-byte sequence contains no ASCII byte, so
    a match in the encoding is a match inside string content -- a key or a value, at any depth,
    including a `detail` key -- and one `bytes.__contains__` per character replaces re-walking a
    tree `json_tree_defect` has already walked. The per-field pass that names the offender runs only
    on the failing path.
    """
    found = [
        (character, name)
        for character, name in _FORBIDDEN_OPERATION_CHARACTERS
        if character.encode("utf-8") in encoded
    ]
    if not found:
        return []

    fields = [
        field
        for field in operation
        if any(
            character.encode("utf-8") in canonical_json_bytes(operation[field])
            for character, _ in found
        )
    ]
    return [
        _issue(
            "operation-invalid",
            "operation record carries "
            + ", ".join(name for _, name in found)
            + " in "
            + (", ".join(sorted(fields)) if fields else "one of its fields")
            + "; that character is a line terminator to the root manifest's YAML and to "
            "every line-oriented reader of the audit log, so the manifest and the trail could not "
            "be relied on to record the same operation. Remove it from the value (an assessor's "
            "text is recorded verbatim and is never rewritten on their behalf) and retry.",
            location="last_operation",
        )
    ]


def _now_utc_iso() -> str:
    """The current instant as an RFC 3339 UTC timestamp (`...Z`), the form every record uses."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def prepare_operation(
    *, operation_type: str, actor: str, detail: Mapping[str, Any]
) -> dict[str, Any]:
    """Mint one schema-valid five-field operation record.

    The id is fresh and the timestamp is captured **once**, here -- so a caller that prepares a
    record, persists it, and commits it later (freeze, Task 15) commits the same instant it
    published, not a second one taken at commit time.

    Raises :class:`WorkbenchError` (`operation-invalid`) rather than returning a `Result`: this
    primitive sits below the service boundary, and every argument it takes is programmatic. `detail`
    is copied, so a later mutation of the caller's mapping cannot change a record already minted.
    """
    invalid = [
        f"{label} must be a non-empty string, got {value!r}"
        for label, value in (("operation_type", operation_type), ("actor", actor))
        if not isinstance(value, str) or not value
    ]
    if not isinstance(detail, Mapping):
        invalid.append(f"detail must be a mapping, got {type(detail).__name__}")
    if invalid:
        raise WorkbenchError(
            code="operation-invalid",
            message="cannot prepare an operation record: " + "; ".join(invalid),
            location="last_operation",
        )

    operation = {
        "operation_id": OPERATION_ID_PREFIX + uuid.uuid4().hex,
        "operation_type": operation_type,
        "actor": actor,
        "occurred_at": _now_utc_iso(),
        "detail": dict(detail),
    }
    issues = _operation_issues(operation)
    if issues:
        raise WorkbenchError(issues[0])
    return operation


def _argument_issues(
    root: Path,
    layout: Any,
    operation_type: Optional[str],
    actor: Optional[str],
    detail: Optional[Mapping[str, Any]],
    prepared_operation: Optional[Mapping[str, Any]],
    updated_status: Optional[str],
) -> list[Issue]:
    """Everything wrong with the *call itself*, before any workspace state is consulted."""
    issues: list[Issue] = []

    if not isinstance(layout, ManifestLayout):
        issues.append(
            _issue(
                "commit-arguments-invalid",
                f"layout must be a ManifestLayout, got {type(layout).__name__}",
                location=_manifest_location(layout),
            )
        )
    elif _filesystem.realpath(layout.root) != _filesystem.realpath(root):
        # Lock-then-load discipline: the layout a mutating service hands over was loaded from the
        # root it locked. A mismatch would write one workspace's state into another's manifest.
        issues.append(
            _issue(
                "commit-arguments-invalid",
                f"layout was loaded from {layout.root}, which is not the workspace being "
                f"committed ({root})",
            )
        )

    described = [
        label
        for label, value in (
            ("operation_type", operation_type),
            ("actor", actor),
            ("detail", detail),
        )
        if value is not None
    ]
    if prepared_operation is not None and described:
        issues.append(
            _issue(
                "commit-arguments-invalid",
                "pass either a prepared_operation or operation_type/actor/detail, not both "
                f"(also supplied: {', '.join(described)})",
            )
        )
    elif prepared_operation is None and len(described) != 3:
        issues.append(
            _issue(
                "commit-arguments-invalid",
                "a commit requires either a prepared_operation or all of operation_type, actor "
                f"and detail (supplied: {', '.join(described) or 'none'})",
            )
        )

    # Only a real layout has a status set to judge `updated_status` against. Asking a non-layout
    # would report a second, misleading `unknown-workspace-status` about a status that may be
    # perfectly valid, on top of the `commit-arguments-invalid` already raised for the same call.
    if isinstance(layout, ManifestLayout) and updated_status is not None:
        known_statuses = layout.status_values
        if updated_status not in known_statuses:
            issues.append(
                _issue(
                    "unknown-workspace-status",
                    f"updated_status {updated_status!r} is not one of the statuses "
                    f"{_manifest_location(layout)} governs ({sorted(known_statuses)})",
                    location=_manifest_location(layout),
                )
            )
    return issues


def _relative_object_entries(
    root: Path, updated_objects: Mapping[str, Union[str, Path]]
) -> tuple[dict[str, str], list[Issue]]:
    """Normalize `name -> path` updates into workspace-relative POSIX strings.

    Services hand over the absolute paths `storage.write_content_addressed_object` returned (that
    function guarantees absolute, precisely so this rebase cannot be fed a path relative to the
    *process's* directory and mistake it for a root-relative one); the manifest records relative
    ones, so a workspace stays movable. A path given relative is taken as already root-relative --
    the manifest's own spelling -- and kept as it stands.

    Either way the entry that lands in the manifest is relative to `root` and to nothing else, which
    is the invariant `WorkspaceLayout.path_for` reads it back under. Anything that would leave the
    workspace root -- an absolute path elsewhere, a `..` traversal, a symlinked component pointing
    outside -- is refused here rather than persisted for `WorkspaceLayout.path_for` to reject on
    every later read.
    """
    entries: dict[str, str] = {}
    issues: list[Issue] = []
    root_real = Path(_filesystem.realpath(root))

    for name, value in updated_objects.items():
        location = f"objects.{name}"
        if not isinstance(name, str) or not name:
            issues.append(
                _issue(
                    "invalid-object-name",
                    f"object name must be a non-empty string, got {name!r}",
                    location="objects",
                )
            )
            continue
        if not isinstance(value, (str, Path)) or not str(value):
            issues.append(
                _issue(
                    "invalid-object-name",
                    f"objects[{name!r}] must be a path, got {value!r}",
                    location=location,
                )
            )
            continue

        candidate = Path(value)
        if candidate.is_absolute() or str(value).startswith(("/", "\\")):
            try:
                relative = _filesystem.resolve_inside(root, candidate).relative_to(root_real)
            except _filesystem.PathEscape as exc:
                issues.append(
                    _issue(
                        "workspace-path-escape",
                        f"objects[{name!r}] {exc}, the root being committed",
                        location=location,
                    )
                )
                continue
        else:
            relative = candidate
            if ".." in relative.parts:
                issues.append(
                    _issue(
                        "workspace-path-escape",
                        f"objects[{name!r}] traverses out of the root being committed with '..' "
                        f"({str(value)!r})",
                        location=location,
                    )
                )
                continue
            try:
                _filesystem.resolve_inside(root, root_real / relative)
            except _filesystem.PathEscape as exc:
                issues.append(
                    _issue(
                        "workspace-path-escape",
                        f"objects[{name!r}] {exc}, the root being committed -- a symlinked path "
                        "component leaves it",
                        location=location,
                    )
                )
                continue
        entries[name] = relative.as_posix()

    return entries, issues


def _precondition_issues(root: Path, layout: ManifestLayout) -> list[Issue]:
    """The self-defending check: is the workspace's *current* operation already audited?

    Returns issues (and the caller writes nothing) in exactly two families, kept distinct on
    purpose: the log cannot be trusted (`audit-log-unreadable` for a file that cannot be read at
    all, `audit-log-corrupt` for one that reads but carries a corrupt line -- both fail closed and
    neither is repairable, see :func:`audit.log_refusal_issue`), or it can and does not contain the
    current operation (`unaudited-prior-operation`, repairable by `repair_workspace`). A workspace
    with no `last_operation` at all -- only `init_workspace`'s very first commit, before any
    operation exists -- has nothing to check.

    Also called *ahead* of its own commit by `plan_freeze_service._freeze_preconditions`, the one
    operation with an irreversible step -- the atomic publish of `frozen/` -- standing between its
    checks and its commit. It has to learn that the commit would be refused *before* it publishes,
    or a refused freeze leaves behind an immutable plan of record the manifest does not know about.
    That is an early read-only probe, not a replacement: this function still runs inside
    :func:`commit_workspace_change`, so nothing commits past it either way.
    """
    if layout.last_operation is None:
        return []

    log = audit.read_audit_log(root)
    if not log.ok:
        return [audit.log_refusal_issue(root, log, consequence="refusing to commit")]

    operation_id = layout.last_operation.get("operation_id")
    logged = {event.get("event_id") for event in (log.data or [])}
    if not isinstance(operation_id, str) or operation_id not in logged:
        return [
            _issue(
                "unaudited-prior-operation",
                f"refusing to commit: this {layout.root_noun}'s current last_operation "
                f"({operation_id!r}, type "
                f"{layout.last_operation.get('operation_type')!r}) has no matching audit entry, "
                "which means an earlier operation was interrupted between its manifest replace and "
                f"its audit append. Run `{layout.repair_command}` to catch the audit trail up "
                "first; committing now would overwrite the only record that the gap exists.",
                location=_manifest_location(layout),
            )
        ]
    return []


def commit_workspace_change(
    root: Union[str, Path],
    *,
    layout: ManifestLayout,
    operation_type: Optional[str] = None,
    actor: Optional[str] = None,
    detail: Optional[Mapping[str, Any]] = None,
    prepared_operation: Optional[Mapping[str, Any]] = None,
    updated_objects: Optional[Mapping[str, Union[str, Path]]] = None,
    updated_status: Optional[str] = None,
) -> Result:
    """Commit one change to a manifest-governed root: the manifest replace, then its audit entry.

    **Any :class:`~tools.assessment.workbench.layout.ManifestLayout`-governed root**, not only an
    M2Da workspace: M3A-1 adds the assessment session, governed the same way, and this is the one
    commit protocol both use. Everything the layout is asked for is asked *of the layout* -- its
    `manifest_name` for the file to replace, its `schema_name` for the validation directly above the
    commit point, its `status_values` for `updated_status`, and its own `to_manifest` for the tree,
    because the two roots do not differ only in data (a session manifest carries `session_id` and
    `plan_binding` that no shared builder could emit).

    The function keeps the name `commit_workspace_change` deliberately. It appears on ~100 lines
    across the package and its tests, and renaming it in the same change that generalized it would
    have buried a behavioural refactor of the recovery-critical path in a large mechanical diff.
    What it commits is still a workspace in M2Da's sense of the word -- a manifest-governed,
    content-addressed, audited root. For the same reason the `workspace-*` issue codes it and
    :mod:`~tools.assessment.workbench.storage` raise (`workspace-manifest-invalid`,
    `workspace-path-escape`, `unknown-workspace-status`, `workspace-manifest-unwritable`) are
    **shared by every such root**: one condition answering to two codes depending on which root
    noticed it would be worse than a code whose name predates the second root. Each issue's
    `location` names the manifest that actually governs.

    `layout` is the root's current state, loaded by the caller *inside* its lock. Supply either
    `operation_type`/`actor`/`detail` (this function mints the record) or `prepared_operation` (it
    uses that record verbatim) -- exactly one of the two forms. `updated_objects` maps tracked-object
    names to the paths `storage.write_content_addressed_object` returned; `updated_status` moves the
    workspace's lifecycle status. Both are merged over the current manifest, so an unlisted object
    or an omitted status is carried forward unchanged.

    Returns a successful :class:`Result` whose `data` is the new manifest (a plain JSON tree). Every
    anticipated failure is reported as issues instead:

    - `commit-arguments-invalid` / `unknown-workspace-status` / `invalid-object-name` /
      `workspace-path-escape` / `operation-invalid` -- the call itself; nothing is written.
    - `audit-log-unreadable` / `audit-log-corrupt` / `unaudited-prior-operation` -- the
      self-defending precondition;
      nothing is written (see :func:`_precondition_issues`).
    - `workspace-manifest-invalid` -- the *assembled* manifest would not be schema-valid; nothing is
      written.
    - `audit-log-unwritable` -- the manifest replace already succeeded and the audit append did not.
      The issue is returned **together with** the new manifest as `data`, because the workspace did
      change; the workspace is now in the same recoverable, unaudited state a crash would have left,
      and `repair_workspace` resolves it.
    """
    root = Path(root)

    issues = _argument_issues(
        root, layout, operation_type, actor, detail, prepared_operation, updated_status
    )
    if issues:
        return Result.failure(issues)

    if prepared_operation is not None:
        issues = _operation_issues(prepared_operation)
        if issues:
            return Result.failure(issues)

    issues = _precondition_issues(root, layout)
    if issues:
        return Result.failure(issues)

    object_entries, issues = _relative_object_entries(root, updated_objects or {})
    if issues:
        return Result.failure(issues)

    if prepared_operation is not None:
        operation = {key: prepared_operation[key] for key in OPERATION_FIELDS}
        operation["detail"] = dict(operation["detail"])
    else:
        try:
            # `_argument_issues` refused a call without all three.
            operation = prepare_operation(
                operation_type=cast(str, operation_type),
                actor=cast(str, actor),
                detail=cast(Mapping[str, Any], detail),
            )
        except WorkbenchError as exc:
            return exc.as_result()

    # The layout assembles its own manifest: the two roots do not differ only in data (a session
    # carries `session_id` and `plan_binding` a shared four-key builder could not emit), and the
    # version written back must be the one the layout was *loaded* under, never a module constant.
    manifest = layout.to_manifest(updated_status or layout.status, object_entries, operation)
    # `validate_tree`: this manifest embeds `last_operation` one level deeper than the probe
    # `_operation_issues` validated, so a record that cleared the validator there can exhaust it
    # here -- and this call sits directly above the commit point.
    validation = validate_tree(
        manifest, layout.schema_name, source_label=f"<new manifest for {root}>"
    )
    if not validation.ok:
        return Result.failure(
            _issue(
                "workspace-manifest-invalid",
                "refusing to commit a manifest that is not schema-valid: "
                + validation.format_report(),
                location=layout.manifest_name,
            )
        )

    try:
        storage.atomic_replace_manifest(root, layout.manifest_name, manifest)
    except WorkbenchError as exc:
        return exc.as_result()

    # The commit point is behind us. `audit.append_audit_event` is resolved through the module
    # attribute on purpose -- see the module docstring.
    try:
        audit.append_audit_event(root, audit.audit_event_for_operation(operation))
    except WorkbenchError as exc:
        return Result.failure(exc.issue, data=manifest)

    return Result.success(manifest)
