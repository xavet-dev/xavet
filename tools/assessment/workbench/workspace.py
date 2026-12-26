"""Workspace manifest model and lifecycle entry points for the assessor workbench.

This module owns *what a workspace is*: the manifest's format version, its closed set of lifecycle
statuses, :class:`WorkspaceLayout` -- the in-memory, read-only view of one loaded `workspace.yaml`
-- and the three operations that bring a workspace into existence and back into memory
(:func:`init_workspace`, :func:`open_workspace`, :func:`_load_layout`). Task 8 adds
`validate_workspace` on top of the same model. What a published `frozen/` bundle has to be is in
`frozen_bundle.py`, and the repair of what the diagnosis finds is in `workspace_repair.py`.

Two invariants live here rather than in `assessment-workspace.schema.json`, both deliberately:

- **`status`'s closed membership** (:data:`STATUS_VALUES`). The repo-wide schema-conventions
  meta-test forbids the JSON Schema `enum` keyword in every `schemas/*.json` document -- closed
  value sets belong in `catalog/vocabulary.yaml` -- and a workspace-lifecycle status has nothing to
  do with the frozen M1 assessment vocabulary, so it earns no vocabulary concept either. The schema
  types `status` as a plain string; this module is what makes it closed.
- **Which `workspace_version`s are loadable** (:data:`SUPPORTED_WORKSPACE_VERSIONS`). The schema
  pins the type; a manifest written by a *newer* workbench is structurally valid but semantically
  unreadable here, and must fail loudly instead of being half-understood.

:meth:`WorkspaceLayout.path_for` and :func:`_load_layout` are two of the workbench's three
documented `WorkbenchError`-raising primitives -- every public service function catches them at its
own boundary. `path_for` is the single choke point through which any tracked object's path is
obtained, so its escape guard is applied on *every* lookup rather than once at load time: workspace
content is untrusted, and an `objects` entry can escape three ways -- an absolute path, a `..`
traversal, or (the one no lexical check can see) a symlink whose target leaves the workspace. All
three are rejected the same way.

M3A-1 moved that guard onto :class:`layout.ManifestLayout`, which :class:`WorkspaceLayout` now
derives from. Nothing about a workspace changed: the same three escapes are refused under the same
codes, and `WorkspaceLayout.path_for` still resolves here. What changed is that M3A-1's assessment-session
root, governed by its own manifest, applies the *same* guard rather than a second copy of it that
could drift. The mixin declares no dataclass fields (the project targets Python 3.9, which has no
`@dataclass(kw_only=True)`), so this class's five fields stay exactly where they were, and
:meth:`WorkspaceLayout.to_manifest` is what tells the shared commit protocol how a `workspace.yaml`
-- as opposed to a `session.yaml` -- is assembled.

Task 8 adds the diagnose/repair pair, and the split between them is the design. This module holds the
first half:

- **:func:`validate_workspace` is strictly read-only.** It performs *zero* filesystem writes -- it
  does not even take the workspace lock, because acquiring one creates a file. Diagnosis must be
  safe to run against a workspace another process is writing, and must never be the thing that
  changes what it is reporting on.

Three properties of Task 7's lifecycle entry points that later tasks depend on:

- **`init_workspace` commits like everything else.** Its first `workspace.yaml` has no predecessor to
  precondition-check against, but it is still written by :func:`commit.commit_workspace_change` --
  same atomic temp-file+`os.replace` primitive, same five-field `last_operation`
  (`operation_type: "workspace-init"`), same audit entry appended immediately after -- so a workspace
  is auditable from its very first instant and its first commit is as recoverable as its hundredth.
  Passing a fresh in-memory :class:`WorkspaceLayout` with `last_operation=None` is exactly the
  no-prior-operation path `commit.py` documents and `test_commit.py` pins down; a hand-rolled first
  write would instead be the one direct audit append `commit.py` reserves for `repair_workspace`.
- **`frozen/` is never created here.** :data:`WORKSPACE_SUBDIRECTORIES` deliberately omits it: its
  *existence* is what marks a published frozen bundle, which is what lets `freeze_plan` (Task 15)
  publish with a single atomic rename into a path that provably did not exist.
- **`open_workspace` returns a plain JSON descriptor, never a `WorkspaceLayout`.** Every public
  `Result.data` is a plain tree, so the CLI's `--format json` and M2Db's stdio protocol can emit it
  unchanged.

`commit` is imported *inside* :func:`init_workspace`, not at module scope: it imports this module
(for `WORKSPACE_MANIFEST_NAME`, `WORKSPACE_SCHEMA_NAME` and `WORKSPACE_VERSION`), so a module-level
import here would close an import cycle. `audit`, `errors`, `frozen_bundle`, `layout` and `lock` do
not import this module and are imported normally. Schema validation goes through
`errors.validate_tree` rather than `schema.validate_data` directly -- the workbench-wide rule
`test_workbench_errors.py` enforces in source, so the validator's `RecursionError` has exactly one
translation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Union

import yaml

from tools.assessment import _filesystem, _yaml_loading
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench import audit, frozen_bundle, lock
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    json_tree_defect,
    validate_tree,
)
from tools.assessment.workbench.layout import ManifestLayout

#: The name of the manifest file inside a workspace root. Every read and every (atomic) write of a
#: workspace's state goes through this one file.
WORKSPACE_MANIFEST_NAME = "workspace.yaml"

#: The manifest format version this workbench writes.
WORKSPACE_VERSION = 1

#: The manifest format versions this workbench can read. Kept separate from
#: :data:`WORKSPACE_VERSION` so a future format bump can stay backward-compatible by widening this
#: set, without the "which version do we write?" answer becoming ambiguous.
SUPPORTED_WORKSPACE_VERSIONS = frozenset({WORKSPACE_VERSION})

#: Every valid `status` value, in lifecycle order: a freshly initialized workspace, profile
#: imported, reference material imported, validated, plan generated, plan reviewed, plan frozen.
#: This frozenset -- not the schema -- is what makes the set closed (see the module docstring).
STATUS_VALUES = frozenset(
    {
        "new",
        "intake-complete",
        "reference-complete",
        "validated",
        "plan-generated",
        "reviewed",
        "frozen",
    }
)

#: The schema every `workspace.yaml` -- and, through its `last_operation` subschema, every operation
#: record the commit protocol mints or accepts -- is validated against.
WORKSPACE_SCHEMA_NAME = "assessment-workspace"

#: The subdirectories :func:`init_workspace` creates, in lifecycle order: imported intake material,
#: imported reference material, generated artifacts, review records, the audit log. `frozen/` is
#: **deliberately absent** -- see the module docstring.
WORKSPACE_SUBDIRECTORIES = ("intake", "reference", "generated", "reviews", "audit")

#: The status a workspace carries once its plan is frozen.
FROZEN_STATUS = "frozen"

#: The status a freshly initialized workspace carries.
INITIAL_STATUS = "new"

#: The `operation_type` of the very first operation in every workspace's history.
INIT_OPERATION_TYPE = "workspace-init"

#: The two inconsistencies :func:`workspace_repair.repair_workspace` can fix, named so that
#: `validate_workspace`'s report, the repair's own audit `detail`, and the CLI all use one
#: vocabulary. The order of these two constants is the order the repairs are applied in -- see the
#: docstring of `workspace_repair`.
REPAIR_MISSING_AUDIT_ENTRY = "missing-audit-entry"
REPAIR_STALE_FROZEN_STATUS = "stale-frozen-status"

#: The manifest keys every workspace must carry. `last_operation` is schema-required too, but is
#: modelled as optional here: it is absent only in the instant before the very first
#: `init_workspace` commit writes one, a state no loaded workspace is ever in.
_REQUIRED_MANIFEST_KEYS = ("workspace_version", "status", "objects")


def _invalid(message: str, location: str = WORKSPACE_MANIFEST_NAME) -> WorkbenchError:
    """A `workspace-manifest-invalid` error: the manifest is not a shape this module can model."""
    return WorkbenchError(code="workspace-manifest-invalid", message=message, location=location)


@dataclass(frozen=True)
class WorkspaceLayout(ManifestLayout):
    """One loaded `workspace.yaml`, validated against this module's Python-side invariants.

    Immutable and read-only by construction: nothing here writes, and `objects` is copied out of
    the caller's mapping so a later mutation of the parsed manifest cannot retroactively change
    what a already-loaded layout resolves. Build one with :meth:`from_manifest` (which performs the
    validation); the constructor stays available for tests and for callers that already hold
    validated values.
    """

    #: Which manifest governs this root, which schema validates it, and its closed status set --
    #: the three facts the shared commit protocol needs and the only ones that differ between a
    #: workspace root and M3A-1's session root.
    manifest_name = WORKSPACE_MANIFEST_NAME
    schema_name = WORKSPACE_SCHEMA_NAME
    status_values = STATUS_VALUES

    root: Path
    workspace_version: int
    status: str
    objects: Mapping[str, str]
    last_operation: Optional[dict] = None

    @classmethod
    def from_manifest(cls, root: Any, manifest: Any) -> WorkspaceLayout:
        """Build a layout from a workspace root and an already-parsed manifest mapping.

        Raises :class:`WorkbenchError` -- never returns a partially understood layout -- for a
        non-mapping manifest, a missing required key, a `workspace_version` this workbench cannot
        read (`unsupported-workspace-version`), or a `status` outside :data:`STATUS_VALUES`
        (`unknown-workspace-status`).
        """
        if not isinstance(manifest, Mapping):
            raise _invalid(f"workspace manifest must be a mapping, got {type(manifest).__name__}")

        missing = [key for key in _REQUIRED_MANIFEST_KEYS if key not in manifest]
        if missing:
            raise _invalid("workspace manifest is missing required field(s): " + ", ".join(missing))

        version = manifest["workspace_version"]
        # `bool` is an `int` subclass; a `True` version is a malformed manifest, not version 1.
        if isinstance(version, bool) or not isinstance(version, int):
            raise _invalid(f"workspace_version must be an integer, got {type(version).__name__}")
        if version not in SUPPORTED_WORKSPACE_VERSIONS:
            raise WorkbenchError(
                code="unsupported-workspace-version",
                message=(
                    f"workspace_version {version} is not supported by this workbench "
                    f"(supported: {sorted(SUPPORTED_WORKSPACE_VERSIONS)})"
                ),
                location=WORKSPACE_MANIFEST_NAME,
            )

        status = manifest["status"]
        if not isinstance(status, str) or status not in STATUS_VALUES:
            raise WorkbenchError(
                code="unknown-workspace-status",
                message=(
                    f"workspace status {status!r} is not one of the known statuses "
                    f"({sorted(STATUS_VALUES)})"
                ),
                location=WORKSPACE_MANIFEST_NAME,
            )

        objects = manifest["objects"]
        if not isinstance(objects, Mapping):
            raise _invalid(f"workspace objects must be a mapping, got {type(objects).__name__}")
        # Every key must be a non-empty string: `objects` is read *by name* everywhere (composed
        # into a path by `path_for`, matched by prefix and suffix by the services above), and a YAML
        # manifest can carry a non-string key (`1: intake/x.json`) that this schema -- which
        # constrains the map's values -- accepts. The check itself is
        # `ManifestLayout.require_object_names`, called by both roots' loaders because both are read
        # by name the same way; the reasoning is written out there.
        cls.require_object_names(objects)

        last_operation = manifest.get("last_operation")
        if last_operation is not None and not isinstance(last_operation, Mapping):
            raise _invalid(f"last_operation must be a mapping, got {type(last_operation).__name__}")

        return cls(
            root=Path(root),
            workspace_version=version,
            status=status,
            objects=dict(objects),
            last_operation=None if last_operation is None else dict(last_operation),
        )

    def to_manifest(
        self,
        status: str,
        object_entries: Mapping[str, str],
        last_operation: Optional[Mapping[str, Any]],
    ) -> dict:
        """The complete `workspace.yaml` tree to write back -- the four keys
        `assessment-workspace.schema.json` requires, assembled from this layout.

        `workspace_version` is **this instance's loaded value**, never :data:`WORKSPACE_VERSION`:
        :data:`SUPPORTED_WORKSPACE_VERSIONS` is kept separate from it precisely so a later format
        bump can stay backward-compatible, and a commit that silently upgraded the manifest it
        rewrote would defeat that. `object_entries` is merged *over* the loaded `objects`, so a
        re-written object replaces its predecessor and every other tracked object survives. Nothing
        here mutates the layout.
        """
        return {
            "workspace_version": self.workspace_version,
            "status": status,
            "objects": {**dict(self.objects), **dict(object_entries)},
            "last_operation": None if last_operation is None else dict(last_operation),
        }


def _read_manifest(root: Path) -> Mapping[str, Any]:
    """`root/workspace.yaml` as the mapping it has to be, or raise :class:`WorkbenchError`."""
    path = root / WORKSPACE_MANIFEST_NAME

    try:
        # The errors below quote the manifest, so a link out of the root would show whatever file it
        # leads to.
        text = _filesystem.read_text(_filesystem.resolve_inside(root, path))
    except FileNotFoundError as exc:
        raise WorkbenchError(
            code="workspace-not-found",
            message=(
                f"{root} is not an assessment workspace: it has no {WORKSPACE_MANIFEST_NAME}. "
                "Run `xavet workspace init` to create one."
            ),
            location=WORKSPACE_MANIFEST_NAME,
        ) from exc
    except (OSError, UnicodeDecodeError, _filesystem.PathEscape) as exc:
        raise WorkbenchError(
            code="workspace-manifest-unreadable",
            message=f"cannot read the workspace manifest {path}: {exc}",
            location=WORKSPACE_MANIFEST_NAME,
        ) from exc

    try:
        manifest = _yaml_loading.safe_load(text)
    # `RecursionError` (not a `YAMLError`) is what input nested past the interpreter's recursion
    # limit raises; from here it is unparseable like any other malformed manifest, and catching it
    # is what keeps this function's contract -- `WorkbenchError` and nothing else -- true for
    # untrusted content.
    except (yaml.YAMLError, RecursionError) as exc:
        raise _invalid(f"workspace manifest {path} is not parseable YAML: {exc}") from exc

    if not isinstance(manifest, Mapping):
        raise _invalid(
            f"workspace manifest {path} must be a mapping, got {type(manifest).__name__}"
        )
    return manifest


def _refuse_unportable(manifest: Mapping[str, Any], path: Path) -> None:
    """Raise `workspace-manifest-invalid` for a manifest that is valid YAML and not plain JSON."""
    try:
        canonical_json_bytes(manifest)
    # Schema-valid is not the same as JSON. YAML is a **superset**: `!!binary` yields `bytes`, a
    # bare date yields `datetime.date`, and an anchor/alias pair yields a cycle -- none of which
    # JSON can represent, and none of which the schema rejects underneath `last_operation.detail`,
    # which is deliberately open (`additionalProperties: true`). Without this check
    # `open_workspace` answers `ok` and the resulting `Result.data` then fails to serialize, which
    # breaks the plan's "every `Result.data` is a plain JSON tree" contract at the one place that
    # matters most: it is the explicit groundwork for M2Db's stdio protocol, which serializes
    # exactly these payloads. Caught the same three ways `storage.content_digest` catches them --
    # `TypeError` for a value JSON has no form for, `ValueError` for a cycle, `RecursionError` for
    # a tree the encoder has no stack for -- and reported as the manifest problem it is.
    except (TypeError, ValueError, RecursionError) as exc:
        raise _invalid(
            f"workspace manifest {path} is not a plain JSON tree and cannot be reported or "
            f"transported: {exc}. YAML accepts values JSON does not (binary scalars, dates, "
            "anchors that form a cycle); a workspace manifest may use only what JSON can carry."
        ) from exc

    # ...and "it serialized" is not the same as "it is JSON" either. `json.dumps` runs with its own
    # defaults here: `allow_nan=True` turns YAML's `.nan`/`.inf` into the bare tokens
    # `NaN`/`Infinity`, which no strict JSON reader accepts, and non-string object keys (YAML's
    # unquoted integer keys) are silently stringified, so a consumer reads back something the
    # manifest never held. Both survive the schema for the same reason the cases above do --
    # `last_operation.detail` is open -- and both would leave `_load_layout` returning `ok` for a
    # manifest whose descriptor is *not* the plain JSON tree M2Db's stdio protocol is promised.
    # `json_tree_defect` is the strict answer; it is run *last* here, unlike at the workbench's
    # other boundaries, only so the two earlier messages keep naming the specific YAML-only value
    # that produced them. That inversion is safe here and nowhere else because of what runs first:
    # `yaml.safe_load` burns several Python frames per nesting level and so gives out below
    # `errors.MAX_NESTING_DEPTH`, which means every manifest
    # that reaches this line is one both of them already walked. Elsewhere -- `read_audit_log`,
    # `frozen_bundle._frozen_bundle_record`, `commit._operation_issues` -- the parser above is
    # `parse_json`, which admits trees up to that limit, so there the guard runs *first*: behind a
    # recursive stage it would be unreachable for exactly the trees that stage cannot walk.
    defect = json_tree_defect(manifest)
    if defect is not None:
        raise _invalid(
            f"workspace manifest {path} is not a plain JSON tree and cannot be reported or "
            f"transported: {defect}. A workspace manifest may use only what JSON itself can "
            "carry -- finite numbers and string-keyed objects."
        )


def _load_layout(root: Union[str, Path]) -> WorkspaceLayout:
    """Load `root/workspace.yaml` into a :class:`WorkspaceLayout`, or raise :class:`WorkbenchError`.

    Every workbench operation begins here (mutating ones *inside* their lock), so this is where a
    manifest stops being untrusted bytes and becomes a value the rest of the workbench may reason
    about. It raises rather than returning a `Result` -- one of the three documented raising
    primitives -- because a caller cannot proceed without a layout at all, and every public service
    function converts the error at its own boundary.

    The manifest is checked in widening-to-narrowing order, so each failure gets the most specific
    diagnosis available: readable (`workspace-not-found` / `workspace-manifest-unreadable`),
    parseable and a mapping, schema-valid (`workspace-manifest-invalid`), and finally valid against
    this module's own Python-side invariants -- an unloadable `workspace_version`
    (`unsupported-workspace-version`) or a `status` outside :data:`STATUS_VALUES`
    (`unknown-workspace-status`), neither of which the schema can express (see the module docstring).

    Note that this is *stricter* than :meth:`WorkspaceLayout.from_manifest`: the schema requires
    `last_operation`, so a manifest on disk without one is rejected here even though the dataclass
    models the field as optional. That optionality exists for exactly one caller --
    :func:`init_workspace`, whose in-memory layout precedes the first manifest -- and for no file
    this function will ever see.
    """
    root = Path(root)
    path = root / WORKSPACE_MANIFEST_NAME
    manifest = _read_manifest(root)

    # `validate_tree`, not `schema.validate_data`: `jsonschema` walks the instance recursively and
    # raises `RecursionError` -- a `RuntimeError`, which no `except` on this path catches -- for a
    # manifest nested past the depth it can reach. The shared helper reports that as the manifest
    # problem it is, which is what makes this function's contract ("`WorkbenchError` and nothing
    # else") true without any claim about how `yaml.safe_load`'s own limit compares to the
    # validator's on this interpreter and this dependency set (`errors` module docstring).
    validation = validate_tree(manifest, WORKSPACE_SCHEMA_NAME, source_label=str(path))
    if not validation.ok:
        raise _invalid(
            f"workspace manifest {path} is not schema-valid: " + validation.format_report()
        )

    _refuse_unportable(manifest, path)
    return WorkspaceLayout.from_manifest(root, manifest)


def _workspace_descriptor(layout: WorkspaceLayout) -> dict[str, Any]:
    """One loaded workspace as a plain JSON tree -- the shape every workspace-level `Result` carries.

    A dict, never the :class:`WorkspaceLayout` itself: `Result.data` is JSON-serializable by
    construction, and a dataclass carrying a `Path` is neither `json.dumps`-able nor transportable
    across M2Db's process boundary. `root` is stringified for the same reason.
    """
    return {
        "root": str(layout.root),
        "workspace_version": layout.workspace_version,
        "status": layout.status,
        "objects": dict(layout.objects),
        "last_operation": (None if layout.last_operation is None else dict(layout.last_operation)),
    }


def _initializable_issues(root: Path) -> list[Issue]:
    """Every reason `root` cannot become a new workspace (empty when it can).

    Best-effort by design, and the plan says so: no workspace-level lock can exist before the
    workspace itself does, so nothing here can be atomic with the creation that follows. For a
    single-assessor local tool that is an accepted limitation -- the check exists to stop an assessor
    from scattering a workspace over an unrelated directory, not to arbitrate between racing
    processes.

    The lock file is ignored when judging emptiness: it is transient runtime state, never a tracked
    object and never part of a workspace's content (`lock.py`), so a leftover one must not make an
    otherwise-empty directory permanently un-initializable.
    """
    try:
        root_exists = _filesystem.exists(root)
        is_directory = _filesystem.is_dir(root)
        initialized = _filesystem.exists(root / WORKSPACE_MANIFEST_NAME)
    except OSError as exc:
        # `exists` answers "no" for a missing path, not for every failure: a component too long for
        # the filesystem (`ENAMETOOLONG`) surfaces as an `OSError` here. That is an unusable root
        # the assessor typed, so it is reported like any other one rather than escaping as the
        # exit-3 programming bug it is not.
        return [
            Issue(
                code="workspace-root-invalid",
                message=f"cannot inspect {root} before initializing it: {exc}",
            )
        ]

    if not root_exists:
        return []

    if not is_directory:
        return [
            Issue(
                code="workspace-root-invalid",
                message=f"{root} exists and is not a directory, so it cannot become a workspace",
            )
        ]

    if initialized:
        return [
            Issue(
                code="workspace-already-initialized",
                message=(
                    f"{root} is already an assessment workspace (it has a "
                    f"{WORKSPACE_MANIFEST_NAME}); refusing to re-initialize it, which would "
                    "discard its history"
                ),
                location=WORKSPACE_MANIFEST_NAME,
            )
        ]

    try:
        entries = sorted(
            entry.name for entry in root.iterdir() if entry.name != lock.WORKSPACE_LOCK_NAME
        )
    except OSError as exc:
        return [
            Issue(
                code="workspace-root-invalid",
                message=f"cannot inspect {root} before initializing it: {exc}",
            )
        ]

    if entries:
        return [
            Issue(
                code="workspace-not-empty",
                message=(
                    f"{root} is not empty and is not an assessment workspace (it contains "
                    + ", ".join(repr(name) for name in entries[:5])
                    + (", ..." if len(entries) > 5 else "")
                    + "); initialize a workspace in an empty or new directory instead"
                ),
            )
        ]
    return []


def init_workspace(root: Union[str, Path], *, actor: str) -> Result:
    """Create a new, empty, already-audited workspace at `root` and return its descriptor.

    Creates the five lifecycle subdirectories (:data:`WORKSPACE_SUBDIRECTORIES`) -- **never**
    `frozen/` -- and then commits the first `workspace.yaml` through the ordinary commit protocol,
    so the workspace carries a `workspace-init` `last_operation` and a matching audit entry from its
    first instant. See the module docstring for why that is the same code path every later write
    uses rather than a special case.

    Refuses, writing nothing, if `root` already holds a workspace
    (`workspace-already-initialized`), is a non-empty directory that is not one
    (`workspace-not-empty`), or exists as something other than a directory
    (`workspace-root-invalid`). The operation record is minted *before* any directory is created, so
    an invalid `actor` (`operation-invalid`) also leaves the filesystem untouched.
    """
    # Deferred: `commit` imports this module (see the module docstring).
    from tools.assessment.workbench import commit

    root = Path(root)

    try:
        operation = commit.prepare_operation(
            operation_type=INIT_OPERATION_TYPE,
            actor=actor,
            detail={
                "workspace_version": WORKSPACE_VERSION,
                "created_directories": list(WORKSPACE_SUBDIRECTORIES),
            },
        )
    except WorkbenchError as exc:
        return exc.as_result()

    issues = _initializable_issues(root)
    if issues:
        return Result.failure(issues)

    try:
        for subdirectory in WORKSPACE_SUBDIRECTORIES:
            (root / subdirectory).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return Result.failure(
            Issue(
                code="workspace-unwritable",
                message=f"cannot create the workspace directories under {root}: {exc}",
            )
        )

    # A layout with no `last_operation`: the one state in which the commit protocol's
    # self-defending precondition has nothing to check, because no prior operation exists to be
    # unaudited (`commit.py`).
    layout = WorkspaceLayout(
        root=root,
        workspace_version=WORKSPACE_VERSION,
        status=INITIAL_STATUS,
        objects={},
        last_operation=None,
    )
    result = commit.commit_workspace_change(root, layout=layout, prepared_operation=operation)
    if not result.ok:
        return result

    # Re-read what was just written, so the descriptor returned is the manifest that is actually on
    # disk and loadable -- not the in-memory assumption that produced it.
    return open_workspace(root)


def open_workspace(root: Union[str, Path]) -> Result:
    """Load `root`'s workspace and return its descriptor as a plain JSON tree.

    A pure read: nothing is created, repaired or rewritten, and a workspace left inconsistent by an
    interrupted commit still opens (diagnosing that is `validate_workspace`'s job, Task 8). Every
    failure :func:`_load_layout` raises is converted here into a failed :class:`Result` --
    `workspace-not-found`, `workspace-manifest-unreadable`, `workspace-manifest-invalid`,
    `unsupported-workspace-version`, `unknown-workspace-status` -- because this is a public service
    boundary.
    """
    try:
        layout = _load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()
    return Result.success(_workspace_descriptor(layout))


def _tracked_object_issues(layout: WorkspaceLayout) -> list[Issue]:
    """Every `objects` entry that cannot be resolved, or resolves to nothing that exists.

    `path_for` is called rather than reimplemented, so the escape rules a *read* would be rejected
    by are exactly the rules reported here -- a manifest that only fails at read time is a manifest
    validation should have already named.
    """
    issues: list[Issue] = []
    for name in sorted(layout.objects):
        try:
            path = layout.path_for(name)
        except WorkbenchError as exc:
            issues.append(exc.issue)
            continue
        try:
            present = _filesystem.exists(path)
        # `exists` answers "no" for a missing path, not for every failure: an `objects` entry with a
        # component too long for the filesystem (`ENAMETOOLONG`)
        # surfaces as an `OSError` here, and `objects` is untrusted manifest content -- `path_for`
        # above resolves it without ever stat-ing it, so this is the first line that asks the
        # filesystem anything. Reported as the unreadable object it is, under the code `storage`
        # already gives an object it cannot read, rather than escaping the one tool an assessor
        # reaches for when something is wrong as exit 3, "a genuine programming bug".
        # `session_inspection._tracked_object_issues` carries the identical guard, for both roots.
        except OSError as exc:
            issues.append(
                Issue(
                    code="object-unreadable",
                    message=(
                        f"workspace.yaml tracks {name!r} at {layout.objects[name]!r}, and the "
                        f"filesystem cannot be asked whether anything is there: {exc}"
                    ),
                    location=f"objects.{name}",
                )
            )
            continue
        if not present:
            issues.append(
                Issue(
                    code="missing-tracked-object",
                    message=(
                        f"workspace.yaml tracks {name!r} at {layout.objects[name]!r}, but no such "
                        "file exists; the object was removed out of band or its write never "
                        "completed"
                    ),
                    location=f"objects.{name}",
                )
            )
    return issues


def missing_workspace_issue(root: Union[str, Path], *, purpose: str) -> Optional[Issue]:
    """The pre-lock "is this a workspace at all?" probe every mutating service runs, or `None`.

    Returns `None` when `root` holds a manifest and the caller may go on to take the lock; an
    :class:`Issue` when it does not, or when the question itself cannot be answered.

    A probe, not a load: it decides nothing about what will be written (:func:`_load_layout` inside
    the lock is what does that), and without it every wrong-directory invocation would report a
    confusing `workspace-lock-unwritable` from the lock file it could not create.

    `purpose` is the caller's own trailing clause ("so there is nothing to import into", "so there
    is no plan to freeze in it") -- the only part of this refusal that differs between the six
    services, which is why the rest of it is stated once here.

    **The probe itself lives here, not at the six call sites.** `_filesystem.exists` answers
    "no" for a missing path, not for every failure: a component too long for the filesystem
    (`ENAMETOOLONG`) or a directory that may not be searched (`EACCES`) surfaces as an `OSError`,
    and each of the six services would otherwise let that escape as the exit-3 programming bug it is
    not (the workspace path is untrusted input). One implementation of the guard is what keeps the
    seventh caller from repeating the omission -- the same reasoning :func:`_initializable_issues`
    states for `init_workspace`'s own probe, which is a different question (may this become a
    workspace?) and stays separate.
    """
    try:
        present = _filesystem.exists(Path(root) / WORKSPACE_MANIFEST_NAME)
    except OSError as exc:
        return Issue(
            code="workspace-root-invalid",
            message=f"cannot inspect {root} to see whether it is an assessment workspace: {exc}",
            location=WORKSPACE_MANIFEST_NAME,
        )

    if present:
        return None

    return Issue(
        code="workspace-not-found",
        message=(
            f"{root} is not an assessment workspace: it has no {WORKSPACE_MANIFEST_NAME}, {purpose}"
        ),
        location=WORKSPACE_MANIFEST_NAME,
    )


def _stale_frozen_status_issue(layout: WorkspaceLayout, record: Mapping[str, Any]) -> Issue:
    """The one diagnosis of a published-but-uncommitted freeze, worded once and used everywhere.

    `validate_workspace` reports it, `repair_workspace` acts on it, and every mutating service
    refuses on it -- one message, so an assessor who sees it in a refusal recognizes it in the
    validation report.
    """
    return Issue(
        code="stale-frozen-status",
        message=(
            f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ holds a complete, self-consistent frozen bundle "
            f"(freeze {record['freeze_id']!r}, frozen at {record['frozen_at']} by "
            f"{record['actor']!r}), but workspace.yaml still says status {layout.status!r}: the "
            "bundle was published and the commit that records it never completed. Run "
            f"`{layout.repair_command}` to finish it; until then every operation that would change this "
            "workspace is refused, because writing over it would destroy the provenance recovery "
            "depends on."
        ),
        location=WORKSPACE_MANIFEST_NAME,
    )


def published_bundle_issues(root: Union[str, Path], layout: WorkspaceLayout) -> list[Issue]:
    """Every reason a **not-yet-frozen** workspace must not be mutated, because it already published.

    The guard every mutating service applies immediately after its own `status == "frozen"` refusal,
    and the reason the two are separate checks: an interrupted freeze -- the bundle renamed into
    place, the commit never run -- leaves `status` at whatever it was *before* the freeze, so a
    status test alone leaves intake, build and review wide open on a workspace whose plan of record
    is already published. Refusing on the *bundle's existence* closes that, and `repair_workspace`
    is the one sanctioned way forward (it is named in every message this returns).

    Returns `frozen-bundle-invalid` for a `frozen/` that is not a complete, self-consistent bundle,
    `stale-frozen-status` for one that is, and `[]` when there is no `frozen/` at all. A workspace
    whose `status` already *is* `frozen` gets `[]` too: its callers refuse it under
    `workspace-frozen` before reaching here, and `freeze_plan`'s idempotent branch must be able to
    read the bundle rather than be refused by it.
    """
    if layout.status == FROZEN_STATUS:
        return []
    record, issues = frozen_bundle._frozen_bundle_record(Path(root))
    if issues:
        return issues
    if record is None:
        return []
    return [_stale_frozen_status_issue(layout, record)]


@dataclass(frozen=True)
class _Inspection:
    """One read-only pass over a workspace: what is wrong, and what a repair would do about it.

    Shared verbatim by :func:`validate_workspace` and :func:`workspace_repair.repair_workspace` --
    the repair acts on exactly the diagnosis the assessor was shown, rather than re-deriving it
    through a second code path that could disagree.
    """

    issues: tuple[Issue, ...]
    repairs: tuple[str, ...]
    catch_up_operations: tuple[dict, ...]
    frozen_record: Optional[dict]


def _unaudited_operation_issue(operation: Mapping[str, Any]) -> Issue:
    """The diagnosis of a `last_operation` the audit log has no entry for."""
    return Issue(
        code="unaudited-prior-operation",
        message=(
            f"workspace.yaml's last_operation ({operation.get('operation_id')!r}, type "
            f"{operation.get('operation_type')!r}) has no matching audit entry: an "
            "operation was interrupted between its manifest replace and its audit "
            f"append. Run `{WorkspaceLayout.repair_command}` to catch the audit trail up; until "
            "then every commit is refused."
        ),
        location=WORKSPACE_MANIFEST_NAME,
    )


def _missing_bundle_issue() -> Issue:
    """The diagnosis of a workspace that says it is frozen and has no `frozen/` directory."""
    # The mirror image of `stale-frozen-status`, and equally undiagnosable from the status
    # alone: the manifest claims a plan of record that is not on disk. Nothing can repair it --
    # there is no provenance to adopt and none to invent -- so it is reported and no repair is
    # offered. `plan_freeze_service._already_frozen_result` reports the same code for the same
    # state.
    return Issue(
        code="frozen-bundle-missing",
        message=(
            f"workspace.yaml says this workspace is frozen, but it has no "
            f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ directory at all: the published plan of record is "
            "gone. No repair can recover it -- a freeze's provenance lives in the bundle "
            "that is missing -- so this workspace's frozen state cannot be re-established."
        ),
        location=WORKSPACE_MANIFEST_NAME,
    )


def _inspect(root: Path, layout: WorkspaceLayout) -> _Inspection:
    """Diagnose `layout` against what is on disk. Reads only -- see the module docstring."""
    issues: list[Issue] = _tracked_object_issues(layout)
    repairs: list[str] = []
    catch_up: list[dict] = []

    log = audit.read_audit_log(root)
    audit_readable = log.ok
    logged_ids = {event.get("event_id") for event in (log.data or [])}
    if not audit_readable:
        # Fail closed, exactly as `commit.py`'s precondition does: an audit trail that cannot be
        # read cannot be shown to be missing an entry, and appending a catch-up against data nobody
        # could read risks double-recording an operation that is in fact already there. Every repair
        # is withheld below for the same reason. The *file* being unreadable and one *line* being
        # corrupt keep their distinct codes -- both fail closed, but they are different problems
        # with different remedies (`audit.log_refusal_issue`).
        issues.append(
            audit.log_refusal_issue(
                root,
                log,
                consequence=("this workspace cannot be diagnosed or repaired"),
            )
        )

    # Every operation id that either already is in the log or is about to be caught up. One id is
    # never appended twice: a catch-up whose event is already present would turn a recovered
    # history into a *different* history than an uninterrupted one, which is the one thing this
    # whole protocol exists to prevent.
    accounted_for = set(logged_ids)

    operation = layout.last_operation
    if audit_readable and operation is not None:
        operation_id = operation.get("operation_id")
        if not isinstance(operation_id, str) or operation_id not in accounted_for:
            issues.append(_unaudited_operation_issue(operation))
            repairs.append(REPAIR_MISSING_AUDIT_ENTRY)
            catch_up.append(dict(operation))
            accounted_for.add(operation_id)

    record, frozen_issues = frozen_bundle._frozen_bundle_record(root)
    issues.extend(frozen_issues)
    if record is None and not frozen_issues and layout.status == FROZEN_STATUS:
        issues.append(_missing_bundle_issue())
    if record is not None and layout.status != FROZEN_STATUS:
        issues.append(_stale_frozen_status_issue(layout, record))
        if audit_readable:
            repairs.append(REPAIR_STALE_FROZEN_STATUS)
            freeze_operation = record["freeze_operation"]
            if freeze_operation["operation_id"] not in accounted_for:
                catch_up.append(dict(freeze_operation))
                accounted_for.add(freeze_operation["operation_id"])

    return _Inspection(
        issues=tuple(issues),
        repairs=tuple(repairs),
        catch_up_operations=tuple(catch_up),
        frozen_record=record,
    )


def validate_workspace(root: Union[str, Path]) -> Result:
    """Diagnose `root`'s workspace. **Strictly read-only: zero filesystem writes, ever.**

    Reports -- and never, under any circumstance, fixes:

    - `missing-tracked-object` / `workspace-path-escape` -- an `objects` entry that resolves to
      nothing, or that would leave the workspace root.
    - `audit-log-unreadable` / `audit-log-corrupt` -- the audit trail itself cannot be read, or it
      reads but carries a corrupt line. Fail closed: no repair is offered while either holds,
      because nothing about the trail's *contents* can be asserted.
    - `unaudited-prior-operation` -- `last_operation` has no matching audit entry, the recoverable
      state a crash between the manifest replace and the audit append leaves behind.
    - `frozen-bundle-invalid` -- `frozen/` exists but is not a complete, self-consistent published
      bundle, so its provenance cannot be adopted.
    - `stale-frozen-status` -- `frozen/` *is* complete and self-consistent, but `status` has not
      caught up: the bundle was published and its commit never completed.
    - `frozen-bundle-missing` -- `status` says `frozen` but there is no `frozen/` at all. Reported,
      never repaired: a freeze's provenance lives in the bundle that is gone.

    `data` is a plain JSON tree carrying the workspace descriptor, whether a frozen bundle is
    present, `repairs_available` -- the exact repair names :func:`workspace_repair.repair_workspace`
    would apply -- and `lock_holder`, the record of whichever process currently holds the workspace
    lock (`None` when it is free). The last one is why `lock.lock_holder` exists: `repair_workspace`
    refuses a locked workspace under `workspace-locked`, and an assessor who has just been refused
    needs the diagnostic to be able to tell them *who* holds it. It is never an issue -- another
    process working is not a workspace problem -- and an unreadable lock file is reported as an
    unknown holder rather than raised, because a diagnosis of the *workspace* must not fail on the
    transient runtime file beside it.

    This function takes no lock. That is deliberate and load-bearing, not an omission: acquiring one
    *creates a file*, and a diagnosis that writes is a diagnosis that can change what it reports on.
    The transient lock file itself is never workspace content and is ignored everywhere it would
    otherwise count as one.
    """
    try:
        layout = _load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()

    inspection = _inspect(Path(root), layout)
    try:
        holder = lock.lock_holder(root)
    except WorkbenchError:
        holder = None
    data = {
        "workspace": _workspace_descriptor(layout),
        "frozen_bundle_present": inspection.frozen_record is not None,
        "repairs_available": list(inspection.repairs),
        "lock_holder": None if holder is None else dict(holder),
    }
    return Result(data=data, issues=inspection.issues)
