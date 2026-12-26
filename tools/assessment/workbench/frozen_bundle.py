"""What a published `frozen/` bundle is, and whether the one on disk can be trusted (split from
`workspace.py`).

This module holds the names a freeze publishes under and the one reader of `frozen/freeze-record.json`,
:func:`_frozen_bundle_record`: it returns a record only for a bundle that is present, inside the
workspace, schema-valid, complete and self-consistent, and one issue for anything in between. The
diagnosis, the repair, the freeze itself and the session that binds to a frozen plan all ask it, so
they cannot disagree about what counts as a plan of record. It only reads; nothing here writes.

It stands at the bottom of the workbench's import order, above `errors` and `layout` alone.
`workspace` and `plan_freeze_service` import it, and `commit` and `plan_service` import `workspace`,
so what belongs to a module above is restated here and pinned by a test
(:data:`FREEZE_OPERATION_DETAIL_BINDINGS`, :data:`_DIGEST_PREFIX`, :data:`_FROZEN_ARTIFACT_NAMES`).
`storage` is imported *inside* the one function that needs it, not at module scope.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional

from tools.assessment import _filesystem
from tools.assessment.workbench.errors import (
    Issue,
    WorkbenchError,
    json_tree_defect,
    parse_json,
    validate_tree,
)

#: The directory `freeze_plan` (Task 15) publishes with one atomic rename. Named here so nothing
#: else creates it by accident, and so `validate_workspace`/`repair_workspace` (Task 8) and the
#: freeze itself agree on the one path whose existence means "this workspace has a frozen bundle".
FROZEN_DIRECTORY_NAME = "frozen"

#: The self-describing provenance record inside a published `frozen/` bundle. Not content-addressed
#: (its own hash cannot be part of a document that describes itself), so it is the one tracked file
#: in a workspace read directly rather than through `storage.read_content_addressed_object`; the
#: objects it *names* are content-addressed, and their hashes are what make the bundle verifiable.
FREEZE_RECORD_NAME = "freeze-record.json"

#: The schema :data:`FREEZE_RECORD_NAME` is validated against before any of its values are trusted.
FREEZE_RECORD_SCHEMA_NAME = "freeze-record"

#: The `operation_type` a freeze commits under. Enforced here rather than as a schema `enum`, for
#: the same reason `status` is (see the docstring of `workspace`).
FREEZE_OPERATION_TYPE = "plan-frozen"

#: Every binding a freeze record states **twice**: once as an outer field, once inside its embedded
#: `freeze_operation.detail`. `plan_freeze_service.freeze_plan` mints one `bindings` mapping and
#: uses it for both, so on a healthy record the two agree by construction;
#: :func:`_freeze_record_disagreements` is what refuses to adopt one where they do not, since a
#: recovering repair commits that `detail` verbatim into the audit trail. Restated here rather than
#: imported because `plan_freeze_service` imports this module (the same restate-and-pin convention
#: :data:`_FROZEN_ARTIFACT_NAMES` and `storage`'s digest prefix follow); pinned by a test in
#: `test_plan_service_freeze.py` against what `freeze_plan` actually mints.
FREEZE_OPERATION_DETAIL_BINDINGS = ("freeze_id", "profile_id", "review_id", "content_hashes")

#: `storage.DIGEST_PREFIX`, restated rather than imported: this module stands below `storage` and has
#: no module-level import of it, and the one function that needs it (:func:`published_object_name`)
#: is called per published artifact, where a deferred import per call would be the more expensive of
#: the two duplications. `test_storage.py` asserts the two agree.
_DIGEST_PREFIX = "sha256:"

#: `plan_service.GENERATED_ARTIFACT_NAMES`, restated rather than imported: `plan_service` imports
#: `workspace`, which imports this module, so there is no import to make.
#: `test_workspace_validate.py` asserts the two tuples are equal, so a seventh generated artifact
#: cannot be added to `plan_service` without this set following it.
#:
#: This is what makes :func:`_freeze_record_disagreements`'s completeness check the check
#: `freeze-record.schema.json`'s description says it is ("that `content_hashes`' keys are exactly
#: `plan_service.GENERATED_ARTIFACT_NAMES` ... checked before publication **and again on
#: recovery**"). Without it, "complete" would mean only "every key the record happens to name is
#: published" -- satisfied by a record naming nothing at all, i.e. by a `frozen/` publishing no
#: artifacts, which `repair_workspace` would then adopt and commit as the terminal, unrecoverable
#: `frozen` status under provenance nobody can check (workspace content is untrusted).
_FROZEN_ARTIFACT_NAMES = (
    "assessment_plan",
    "reference_input_manifest",
    "reference_input_payload",
    "operator_test_sheet",
    "control_point_list",
    "evidence_request",
)


def published_object_name(frozen_dir: Path, name: str, digest: str) -> Optional[str]:
    """The filename `name` is published under inside `frozen_dir`, or `None` if it is not there.

    A published object is content-addressed exactly like every other tracked object, so it is found
    by scanning for the `<name>-<hash>.` prefix its own recorded digest implies rather than by
    re-deriving a whole filename (which would have to guess an extension). **One** rule for "which
    published file is this artifact": :func:`_freeze_record_disagreements` uses it to decide a bundle
    is complete and `plan_freeze_service._published_artifact_entries` uses it to report where each
    artifact landed, so the two cannot disagree.

    Raises `OSError` if the bundle cannot be listed; both callers convert that themselves.
    """
    prefix = f"{name}-{digest[len(_DIGEST_PREFIX) :]}."
    return next(
        (entry.name for entry in sorted(frozen_dir.iterdir()) if entry.name.startswith(prefix)),
        None,
    )


def _provenance_problems(record: Mapping[str, Any]) -> list[str]:
    """Where the record's embedded `freeze_operation` disagrees with the record around it."""
    operation = record["freeze_operation"]
    problems: list[str] = []

    if operation["operation_type"] != FREEZE_OPERATION_TYPE:
        problems.append(
            f"freeze_operation.operation_type is {operation['operation_type']!r}, not "
            f"{FREEZE_OPERATION_TYPE!r}"
        )
    if operation["actor"] != record["actor"]:
        problems.append(
            f"freeze_operation.actor ({operation['actor']!r}) disagrees with the record's actor "
            f"({record['actor']!r})"
        )
    if operation["occurred_at"] != record["frozen_at"]:
        problems.append(
            f"freeze_operation.occurred_at ({operation['occurred_at']!r}) disagrees with "
            f"frozen_at ({record['frozen_at']!r})"
        )

    detail = operation["detail"]
    for field in FREEZE_OPERATION_DETAIL_BINDINGS:
        if field not in detail:
            problems.append(
                f"freeze_operation.detail states no {field!r}, so the operation the audit trail "
                f"would record does not carry the binding the record publishes "
                f"({record[field]!r})"
            )
        elif detail[field] != record[field]:
            problems.append(
                f"freeze_operation.detail.{field} ({detail[field]!r}) disagrees with the record's "
                f"{field} ({record[field]!r})"
            )
    return problems


def _coverage_problems(record: Mapping[str, Any]) -> list[str]:
    """Where `content_hashes` names less or more than :data:`_FROZEN_ARTIFACT_NAMES`."""
    problems: list[str] = []
    named = set(record["content_hashes"])
    expected = set(_FROZEN_ARTIFACT_NAMES)
    if named != expected:
        omitted = sorted(expected - named)
        unknown = sorted(named - expected)
        if omitted:
            problems.append(
                "content_hashes does not cover the whole generated bundle: it names no hash for "
                + ", ".join(repr(name) for name in omitted)
            )
        if unknown:
            problems.append(
                "content_hashes names artifacts that are not part of a generated bundle: "
                + ", ".join(repr(name) for name in unknown)
            )
    return problems


def _publication_problems(frozen_dir: Path, record: Mapping[str, Any]) -> list[str]:
    """Every named artifact that is not published, not inside the bundle, or not what its name says.

    A bundle that cannot be listed ends the list with the reason: no further artifact can be looked
    for.
    """
    # Deferred: this module stands below `storage` (see the module docstring). Per *bundle*, not per
    # artifact, and only on the path that actually reads a published bundle.
    from tools.assessment.workbench import storage

    problems: list[str] = []

    for name, digest in sorted(record["content_hashes"].items()):
        try:
            published = published_object_name(frozen_dir, name, digest)
        except OSError as exc:
            problems.append(f"the published bundle cannot be listed: {exc}")
            return problems
        if published is None:
            problems.append(
                f"content_hashes names {name!r} ({digest}), but no matching object is published "
                f"in {FROZEN_DIRECTORY_NAME}/"
            )
            continue
        try:
            _filesystem.resolve_inside(frozen_dir, frozen_dir / published)
        except _filesystem.PathEscape as exc:
            problems.append(
                f"the object published for {name!r} ({published!r}) is outside the published "
                f"bundle: it {exc} (a symlinked path component leaves it)"
            )
            continue
        try:
            storage.read_content_addressed_object(frozen_dir / published)
        except WorkbenchError as exc:
            problems.append(
                f"the object published for {name!r} ({published!r}) does not verify: "
                + exc.issue.message
            )
    return problems


def _freeze_record_disagreements(frozen_dir: Path, record: Mapping[str, Any]) -> list[str]:
    """Every way `record` fails to describe a complete, self-consistent published bundle.

    Two families of check, neither expressible in the schema itself (see
    `freeze-record.schema.json`'s own description):

    - **Self-consistency.** `freeze_operation` repeats the record's outer `actor`/`frozen_at` and
      must carry `operation_type: "plan-frozen"`, and its `detail` repeats the record's outer
      `freeze_id`/`profile_id`/`review_id`/`content_hashes` -- every binding `freeze_plan` mints
      once and states twice (`plan_freeze_service.freeze_plan`: one `bindings` mapping becomes both
      the operation's `detail` and the record's outer fields). A recovering repair commits that
      operation verbatim, `detail` included, so its `detail` is what the audit trail will say this
      workspace froze; a record whose two statements disagree would be adopted with provenance that
      does not describe the bundle actually published. The schema cannot say this -- `detail` is
      deliberately open (`additionalProperties: true`) -- so it is said here, next to the two
      provenance fields checked for the same reason.
    - **Completeness.** Four statements, none of which implies the others, and a bundle has to
      satisfy all four before it is adopted:

      1. `content_hashes` names *exactly* :data:`_FROZEN_ARTIFACT_NAMES`. The schema cannot say this
         (no `enum`/`required` list, by repo rule), so `{}` is schema-valid -- and without this
         check a `frozen/` publishing nothing at all would read as "every artifact it claims to
         contain is present", which is true and useless.
      2. Every named artifact is actually published, at the content-addressed filename its own
         recorded hash implies. A bundle missing one is a half-finished publish.
      3. Every published file **is really inside the bundle** -- not a symlink whose target lives
         somewhere else. A hash proves what the bytes *are*; it says
         nothing about where they live, and it is recomputed over whatever the link resolves to
         now, so containment is a separate statement that has to be made separately. An artifact
         adopted from outside `frozen/` would leave the immutable plan of record neither inside the
         workspace nor carried with a copy of it.
      4. Every published file **still hashes to the name it is published under**, checked by
         reading it back through `storage.read_content_addressed_object` rather than by trusting
         the filename. A prefix scan proves a file exists; it proves nothing about its bytes, and
         the bytes are the whole point of an immutable plan of record (workspace content
         is untrusted, on recovery as much as anywhere else).
    """
    return [
        *_provenance_problems(record),
        *_coverage_problems(record),
        *_publication_problems(frozen_dir, record),
    ]


def _bundle_escape(root: Path, frozen_dir: Path, path: Path) -> Optional[str]:
    """How `frozen_dir`, or the freeze record at `path`, leaves the workspace, else `None`."""
    expected = Path(_filesystem.realpath(root)) / FROZEN_DIRECTORY_NAME
    try:
        frozen_real = _filesystem.resolve_inside(root, frozen_dir)
        elsewhere = "" if frozen_real == expected else f"resolves to {frozen_real}"
    except _filesystem.PathEscape as exc:
        elsewhere = str(exc)
    if elsewhere:
        return (
            f"{frozen_dir} {elsewhere}, and it has to be {expected} itself (a symlinked path "
            "component leaves the workspace); a plan of record that does not live in this "
            "workspace is never adopted as one"
        )
    try:
        _filesystem.resolve_inside(frozen_dir, path)
    except _filesystem.PathEscape as exc:
        return (
            f"the freeze record {path} is outside the published bundle: it {exc} (a symlinked path "
            "component leaves it)"
        )
    return None


def _parsed_record(frozen_dir: Path, path: Path) -> tuple[Any, Optional[str]]:
    """The schema-valid freeze record at `path`, or `None` and what is wrong with it."""
    try:
        raw = _filesystem.read_text(path)
    except FileNotFoundError:
        return None, (
            f"{frozen_dir} exists but carries no {FREEZE_RECORD_NAME}, so this workspace has a "
            "published frozen bundle whose provenance cannot be established"
        )
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"cannot read the freeze record {path}: {exc}"

    try:
        record = parse_json(raw)
    # `RecursionError` for the same reason `workspace._read_manifest` catches it: past the nesting
    # limit `parse_json` raises that rather than a `ValueError`, and an unparseable freeze record is
    # a `frozen-bundle-invalid` report, never an exception crossing the service boundary.
    except (ValueError, RecursionError) as exc:
        return None, f"the freeze record {path} is not parseable JSON: {exc}"

    # Parseable is not the same as *plain JSON*, for the reason `workspace._refuse_unportable`
    # gives: `json.loads` accepts the bare `NaN`/`Infinity` tokens no strict reader takes, and
    # `freeze_operation.detail` is deliberately open, so no schema keyword rejects them. This record
    # is not merely reported -- `plan_freeze_service._freeze_data` deep-copies it into a
    # `Result.data`, and `repair_workspace` adopts its `freeze_operation` verbatim into the manifest
    # and the audit log, where the audit reader would later mark the log corrupt. Fail closed here
    # instead: a bundle whose provenance cannot be transported is a bundle whose provenance cannot
    # be established. (Non-string keys cannot arrive this way -- `json.loads` only ever produces
    # string keys.)
    #
    # The check runs **before** the schema validation below, not after it: `jsonschema` walks the
    # instance recursively, so for a record it cannot reach the bottom of, a guard placed after it
    # could not speak. `json_tree_defect` is iterative and returns cleanly at any depth (`errors`
    # module docstring), which is what makes it safe to run first.
    defect = json_tree_defect(record)
    if defect is not None:
        return None, (
            f"the freeze record {path} is not a plain JSON tree and cannot be reported, "
            f"transported or adopted as provenance: {defect}"
        )

    # The guard above answers "can JSON *represent* this record?", not "can a recursive validator
    # *reach* the bottom of it?" -- a record of plain nested objects that `parse_json` accepted can
    # still exhaust the stack inside `iter_errors`. `validate_tree` owns that translation for every
    # boundary at once (`errors` module docstring), so an unvalidatable record is reported here as
    # provenance that cannot be established rather than raised across the service boundary.
    validation = validate_tree(record, FREEZE_RECORD_SCHEMA_NAME, source_label=str(path))
    if not validation.ok:
        return None, (
            f"the freeze record {path} is not schema-valid: " + validation.format_report()
        )
    return record, None


def _frozen_bundle_record(root: Path) -> tuple[Optional[dict], list[Issue]]:
    """Load `frozen/freeze-record.json`, or explain why this workspace has no usable one.

    Returns `(record, [])` only for a bundle that is present, parseable, schema-valid, complete and
    self-consistent -- the one state from which a stale `status` may be repaired without inventing
    provenance. A workspace with no `frozen/` at all is `(None, [])`: not frozen is not a problem.
    Anything in between is `(None, [issue])`, reported but never adopted.

    **Containment is checked before anything is read.** `frozen/` has to be a real directory at
    `<root>/frozen`, and the freeze record a real file inside it -- not a symlink to a bundle
    somewhere else. `_filesystem.is_dir` follows symlinks, so without this a `frozen/` pointing
    outside the workspace would validate as a complete bundle and `repair_workspace` would commit
    the terminal `frozen` status over a plan of record that neither lives in the workspace nor
    travels with a copy of it. An absolute path and a `..` cannot arise here, so the symlink is the
    only one of the three escapes that is checked (:func:`_filesystem.resolve_inside`, as for every
    tracked object). `freeze_plan`'s own publish is unaffected: `os.rename` does not follow its final
    component, so the directory it puts there is always a real one -- this guard is a
    recovery/adoption check.
    """
    frozen_dir = root / FROZEN_DIRECTORY_NAME
    path = frozen_dir / FREEZE_RECORD_NAME
    location = f"{FROZEN_DIRECTORY_NAME}/{FREEZE_RECORD_NAME}"

    def _invalid_bundle(message: str) -> tuple[None, list[Issue]]:
        return None, [Issue(code="frozen-bundle-invalid", message=message, location=location)]

    try:
        if not _filesystem.is_dir(frozen_dir):
            return None, []
    except OSError as exc:
        return _invalid_bundle(f"cannot inspect {frozen_dir}: {exc}")

    escape = _bundle_escape(root, frozen_dir, path)
    if escape is not None:
        return _invalid_bundle(escape)

    record, defect = _parsed_record(frozen_dir, path)
    if defect is not None:
        return _invalid_bundle(defect)

    problems = _freeze_record_disagreements(frozen_dir, record)
    if problems:
        return _invalid_bundle(
            f"the freeze record {path} does not describe a complete, self-consistent frozen "
            "bundle: " + "; ".join(problems)
        )
    return record, []
