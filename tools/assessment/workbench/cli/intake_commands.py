"""`xavet intake` -- bring the SUT profile and the reference material into a workspace.

Three verbs, three service calls:

- `import-profile` -> :func:`intake_service.import_profile`
- `import-reference` -> :func:`intake_service.import_reference_material`
- `show` -> :func:`intake_service.get_profile_view`

Intake is the one group whose inputs are *files the assessor names*, so unlike
`workspace_commands.py` it does have work of its own: reading and parsing those files, and -- for
`--source-docs-dir` -- deciding which of them it is allowed to open at all. Everything past that
point is the service's. Four properties are load-bearing, and each fixes something a review round
found:

1. **`--fact-manifest` is read exactly once, and its bytes *are* its parsed content.**
   :func:`_read_fact_manifest` performs one `read_bytes()` and hands the same `bytes` object to
   `source_manifest_bytes` and `yaml.safe_load` to `fact_manifest`. This is why there is
   deliberately **no `--source-manifest` flag**: two flags would let an assessor verify one document
   and import another, which is exactly the verified-bytes-versus-used-dict seam
   `manifest_conformance.check` exists to close (it hashes the manifest's raw bytes rather than
   re-deriving a hash from the parsed dict, precisely so a dict that has drifted from its bytes is
   detectable -- a split pair of flags would hand it two documents that agree by construction and
   prove nothing).
2. **The two intake modes are mutually exclusive in `argparse` itself.** `--source-docs-dir` (raw)
   and `--reference-manifest` (materialized) sit in one required mutually-exclusive group, so
   supplying both -- or neither -- is an ordinary usage error (exit 2) before a single file is
   opened. What `argparse` cannot express is "`--reference-manifest` and `--reference-payload` go
   together": those combinations are passed to the service **verbatim**, which refuses them as an
   explicit `reference-mode-invalid` issue. Passing them on rather than quietly dropping half the
   input is the point -- an assessor who typed `--reference-payload` must never have it ignored.
3. **`--source-docs-dir`'s `index.json` is path-escape-checked and cross-validated against nothing.**
   The two halves of that sentence pull in opposite directions and both are deliberate:

   - The escape check is a real security boundary. The material an assessor points at is
     untrusted, and an index entry can leave its directory three ways -- an absolute path, a
     `..` traversal, or a symlink whose target lies outside -- so all three are rejected, with the
     same guard :meth:`WorkspaceLayout.path_for` uses for the third, **before** any document is
     read and long before anything is imported.
   - There is **no cross-validation of the index against `fact_manifest`**. `source_docs` is a
     fixed, whole-reference, *profile-independent* set of input documents (verified against the real
     reference scaffolding: it excludes the `expected/*.yaml` documents and both ARXML paths), so
     which subset a *particular* profile needs is not computable at intake time. An insufficient set
     is a real error that surfaces where it can actually be computed -- as a build-time failure
     `build_plan` catches. A check here would reject correct imports and prove nothing about
     incorrect ones.
4. **There is no `--arxml-resolver` flag, in either mode.** Resolving ARXML selectors needs a
   callable, and accepting one on a command line would mean dynamically importing caller-specified
   code -- which is never allowed. Materialized mode is what makes the flag unnecessary
   rather than merely unavailable: an already-built reference-input package carries the resolved
   facts, so an ARXML-dependent, architecture-scope profile is fully reachable through this CLI.

Failures reading or parsing a named file are ordinary issues (`input-file-unreadable`,
`input-file-invalid`, `source-docs-index-invalid`, `source-docs-path-escape` -- exit 1), not usage
errors: the command line was well-formed, the filesystem simply did not hold what it named. They are
raised as `WorkbenchError` by the loaders below and converted at each handler's own boundary, the
same shape the service layer uses, so a caller sees one uniform `Result` whichever layer diagnosed
the problem.

Per the Task 16 convention, `intake_service` is called through the **module attribute**, never
through names imported from it, so a test spy on `intake_service.import_profile` is actually the
function this module calls.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping

import yaml

from tools.assessment import _filesystem, _yaml_loading
from tools.assessment.workbench import intake_service
from tools.assessment.workbench.errors import Result, WorkbenchError

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar

#: The file `--source-docs-dir` must contain: a JSON object mapping each document's **source path**
#: (the `source.path` value the fact manifest uses, e.g. `"canonical/behavior.yaml"`) to the file
#: holding it, relative to that directory. A mapping rather than a bare listing because the two are
#: genuinely independent: the key must match the fact manifest exactly, while the file may sit
#: wherever the assessor assembled it.
SOURCE_DOCS_INDEX_NAME = "index.json"

# --------------------------------------------------------------------------
# reading what the command line named
# --------------------------------------------------------------------------


def _read_bytes(
    path: Path, label: str, *, read: Callable[[Path], bytes] = _filesystem.read_named_bytes
) -> bytes:
    """Read `path`'s raw bytes, or raise `input-file-unreadable`.

    What the command line names may be a pipe. What a `--source-docs-dir` holds may not, and is read
    with `_filesystem.read_bytes`.
    """
    try:
        return read(path)
    except OSError as exc:
        raise WorkbenchError(
            code="input-file-unreadable",
            message=f"cannot read {label} {str(path)!r}: {exc.strerror or exc}",
            location=label,
        ) from exc


def _parse(raw: bytes, path: Path, label: str) -> Any:
    """Parse `raw` as YAML (a superset of JSON), or raise `input-file-invalid`."""
    try:
        return _yaml_loading.safe_load(raw)
    # `RecursionError` (not a `YAMLError`) is what input nested past the interpreter's recursion
    # limit raises, and every file this reaches is one the assessor merely *named* -- untrusted like
    # any other workspace content, and reachable at a depth nobody has to craft. From
    # here it is invalid input like any other, the same translation `workspace._load_layout` makes.
    except (yaml.YAMLError, RecursionError) as exc:
        raise WorkbenchError(
            code="input-file-invalid",
            message=f"{label} {str(path)!r} is not valid YAML or JSON: {exc}",
            location=label,
        ) from exc


def _load_document(path: Path, label: str) -> Any:
    """Read and parse one named input document."""
    return _parse(_read_bytes(path, label), path, label)


def _load_held_document(path: Path, label: str) -> Any:
    """Read and parse one document that a `--source-docs-dir` holds."""
    return _parse(_read_bytes(path, label, read=_filesystem.read_bytes), path, label)


def _read_fact_manifest(path: Path) -> tuple[bytes, Any]:
    """Read the fact manifest **once**, returning its raw bytes and the document those bytes parse
    to (module docstring, point 1). One read is what makes the two provably the same document."""
    raw = _read_bytes(path, "--fact-manifest")
    return raw, _parse(raw, path, "--fact-manifest")


def _index_invalid(message: str) -> WorkbenchError:
    return WorkbenchError(
        code="source-docs-index-invalid", message=message, location=SOURCE_DOCS_INDEX_NAME
    )


def _resolve_inside(directory: Path, entry: str, location: str) -> Path:
    """Resolve one index entry, or `index.json` itself, against `directory`, or raise
    `source-docs-path-escape`.

    The same three-way guard :meth:`WorkspaceLayout.path_for` applies to workspace objects, for the
    same reason (this content is untrusted): an absolute path, a `..` traversal, and --
    the one no lexical check can see -- a path resolving through a symlink whose target lies outside
    the directory. A missing file resolves too, so the diagnosis is the escape itself, not a
    confusing "no such file".
    """
    candidate = Path(entry)
    if candidate.is_absolute() or entry.startswith(("/", "\\")):
        raise WorkbenchError(
            code="source-docs-path-escape",
            message=(
                f"{location} is an absolute path ({entry!r}); source-document index entries must "
                "be relative to the --source-docs-dir directory"
            ),
            location=location,
        )
    if ".." in candidate.parts:
        raise WorkbenchError(
            code="source-docs-path-escape",
            message=f"{location} traverses out of --source-docs-dir with '..' ({entry!r})",
            location=location,
        )

    try:
        return _filesystem.resolve_inside(directory, directory / candidate)
    except _filesystem.PathEscape as exc:
        raise WorkbenchError(
            code="source-docs-path-escape",
            message=(
                f"{location} {exc}, the --source-docs-dir (a symlinked path component leaves the "
                "directory)"
            ),
            location=location,
        ) from exc
    except OSError as exc:
        # A relative directory after the working directory itself was deleted.
        raise WorkbenchError(
            code="input-file-unreadable",
            message=f"cannot tell where {location} is: {exc.strerror or exc}",
            location=location,
        ) from exc


def _load_source_docs(directory: Path) -> dict[str, Any]:
    """Load raw mode's `source path -> document` mapping from `directory`'s `index.json`.

    The index and every entry are path-escape-checked (:func:`_resolve_inside`) and every document is
    read; the set as a whole is checked against nothing (module docstring, point 3).
    """
    index_path = directory / SOURCE_DOCS_INDEX_NAME
    label = f"--source-docs-dir/{SOURCE_DOCS_INDEX_NAME}"
    index = _load_held_document(_resolve_inside(directory, SOURCE_DOCS_INDEX_NAME, label), label)
    if not isinstance(index, Mapping):
        raise _index_invalid(
            f"{index_path} must hold a JSON object mapping each document's source path to the "
            f"file holding it, got {type(index).__name__}"
        )

    # Every entry is checked before *any* document is read, so a directory containing one escaping
    # entry never has the rest of its contents pulled into memory on the way to the refusal.
    resolved: list[tuple[str, str, Path]] = []
    for source_path, entry in index.items():
        location = f"{SOURCE_DOCS_INDEX_NAME}[{source_path!r}]"
        if not isinstance(source_path, str) or not source_path:
            raise _index_invalid(
                f"{index_path} keys must be non-empty source-path strings, got {source_path!r}"
            )
        if not isinstance(entry, str) or not entry:
            raise _index_invalid(
                f"{location} must be a non-empty path relative to --source-docs-dir, got {entry!r}"
            )
        resolved.append((source_path, location, _resolve_inside(directory, entry, location)))

    return {
        source_path: _load_held_document(path, location) for source_path, location, path in resolved
    }


# --------------------------------------------------------------------------
# registration
# --------------------------------------------------------------------------


def register(registrar: CommandRegistrar) -> None:
    """Add the three `intake` verbs to the command tree (Task 16's registration convention)."""
    _register_import_profile(registrar)
    _register_import_reference(registrar)
    _register_show(registrar)


def _register_import_profile(registrar: CommandRegistrar) -> None:
    profile_parser = registrar.add(
        "import-profile",
        help_text="Import a SUT profile as the workspace's profile of record.",
        description=(
            "Import a SUT profile (YAML or JSON) as the workspace's profile of record. The profile "
            "is validated against sut-profile.schema.json and stored content-addressed; importing "
            "another profile later returns the workspace to the point in its lifecycle from which "
            "scope, plan and review are re-derived."
        ),
        handler=_import_profile,
    )
    profile_parser.add_argument(
        "--profile",
        type=Path,
        metavar="PATH",
        required=True,
        help="the SUT profile document to import (YAML or JSON)",
    )
    registrar.add_actor(profile_parser)


def _register_import_reference(registrar: CommandRegistrar) -> None:
    reference_parser = registrar.add(
        "import-reference",
        help_text="Import the reference material a plan will be built against (two modes).",
        description=(
            "Import the reference material a plan will be built against, in exactly one of two "
            "modes: raw (--source-docs-dir), which hands over the reference's own source documents, "
            "or materialized (--reference-manifest with --reference-payload), which hands over an "
            "already-built reference-input package. Materialized mode is how a profile whose facts "
            "need ARXML resolution is imported: the package already carries the resolved facts, so "
            "no resolver implementation is ever loaded. Both modes check the reference project "
            "contract against the fact manifest's own bytes before anything is written."
        ),
        handler=_import_reference,
    )
    reference_parser.add_argument(
        "--fact-manifest",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the reference's fact manifest. Read once: its raw bytes are what the reference "
            "project contract's declared content hash is checked against, and the same bytes are "
            "what is parsed and imported"
        ),
    )
    reference_parser.add_argument(
        "--rpc",
        type=Path,
        metavar="PATH",
        required=True,
        help="the reference project contract to check the fact manifest against",
    )

    mode_group = reference_parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--source-docs-dir",
        type=Path,
        metavar="DIR",
        help=(
            f"raw mode: a directory holding an {SOURCE_DOCS_INDEX_NAME} that maps each document's "
            "source path to the file holding it, relative to that directory. Entries that leave "
            "the directory are refused"
        ),
    )
    mode_group.add_argument(
        "--reference-manifest",
        type=Path,
        metavar="PATH",
        help="materialized mode: an already-built reference-input manifest (needs --reference-payload)",
    )
    reference_parser.add_argument(
        "--reference-payload",
        type=Path,
        metavar="PATH",
        help="materialized mode: the reference-input payload matching --reference-manifest",
    )
    registrar.add_actor(reference_parser)


def _register_show(registrar: CommandRegistrar) -> None:
    registrar.add(
        "show",
        help_text="Show the SUT profile the workspace has imported.",
        handler=_show,
    )


# --------------------------------------------------------------------------
# handlers
# --------------------------------------------------------------------------


def _import_profile(args: argparse.Namespace) -> Result:
    try:
        profile = _load_document(args.profile, "--profile")
    except WorkbenchError as exc:
        return exc.as_result()
    return intake_service.import_profile(args.workspace, profile, actor=args.actor)


def _import_reference(args: argparse.Namespace) -> Result:
    """Read every named input, then make the one service call.

    The mode keyword arguments are built from what was actually supplied and nothing else -- so a
    combination `argparse`'s mutually-exclusive group cannot catch (a half-supplied materialized
    pair, or a stray `--reference-payload` beside `--source-docs-dir`) reaches the service exactly
    as typed and is refused there, rather than being silently completed or dropped here.
    """
    try:
        source_manifest_bytes, fact_manifest = _read_fact_manifest(args.fact_manifest)
        rpc = _load_document(args.rpc, "--rpc")

        mode_arguments: dict[str, Any] = {}
        if args.source_docs_dir is not None:
            mode_arguments["source_docs"] = _load_source_docs(args.source_docs_dir)
        if args.reference_manifest is not None:
            mode_arguments["materialized_manifest"] = _load_document(
                args.reference_manifest, "--reference-manifest"
            )
        if args.reference_payload is not None:
            mode_arguments["materialized_payload"] = _load_document(
                args.reference_payload, "--reference-payload"
            )
    except WorkbenchError as exc:
        return exc.as_result()

    return intake_service.import_reference_material(
        args.workspace,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=source_manifest_bytes,
        actor=args.actor,
        **mode_arguments,
    )


def _show(args: argparse.Namespace) -> Result:
    return intake_service.get_profile_view(args.workspace)
