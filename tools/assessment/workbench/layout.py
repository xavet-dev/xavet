"""What every manifest-governed workbench root has in common.

M2Da built one recoverable, operation-tagged, self-defending commit protocol and bound it to
`workspace.yaml`. M3A-1 adds a **second** root governed the same way -- the assessment session,
which is nothing but mutation where a frozen workspace is terminal by design -- and the choice was
between two implementations of that protocol which must be kept in agreement, or one that is told
which manifest governs the root it is committing to. This module is the second answer.

:class:`ManifestLayout` is deliberately a **mixin with no dataclass fields of its own**. Three
things forced that shape:

- **The two manifests do not differ only in data.** A session manifest carries `session_id` and
  `plan_binding`; a shared four-key `to_manifest` could not emit either, so every session commit
  would have rebuilt the manifest *without* its plan binding and then been refused by the schema
  check that sits directly above the commit point. So `to_manifest` is abstract: each concrete
  layout assembles its own manifest from its own fields, and the shared code never guesses.
- **The version written back must be the instance's loaded one**, never a module constant.
  `workspace.py` keeps `SUPPORTED_WORKSPACE_VERSIONS` separate from `WORKSPACE_VERSION` precisely so
  a later format bump can stay backward-compatible; a commit that silently upgraded the manifest it
  rewrote would defeat that. Only the layout that loaded a manifest knows the value it was loaded
  under, which is another reason `to_manifest` lives on the instance.
- **The order of the fields.** A base class with fields puts them ahead of a subclass's own. A mixin
  with no fields has no ordering problem, and each concrete layout's fields stay exactly where a
  reader finds them today. When this was decided, Python 3.9 was supported and had no
  `@dataclass(kw_only=True)`, the obvious fix. Every supported version has it now, but the two
  reasons above do not depend on it.

What *is* shared is the part that must not be written twice: :meth:`ManifestLayout.path_for`, the
single choke point through which any tracked object's path is obtained. Root content is
untrusted, and an `objects` entry can escape three ways -- an absolute path, a `..` traversal, or
(the one no lexical check can see) a symlink whose target leaves the root. All three are rejected
here, for both roots, so a session cannot be defended less well than a workspace by omission.

**Abstractness without `abc`.** `to_manifest` is enforced in :meth:`ManifestLayout.__new__` rather
than through `abc.abstractmethod`: `test_m2da_acceptance_inventory.py` pins the workbench's import
surface to an explicit, reviewed set of roots, and a guard against scope creep is not worth relaxing
to express a two-line check. The effect is the one that matters -- a layout that does not state how
its own manifest is assembled cannot be constructed -- and `test_layout.py` asserts it in both
directions.

**Issue codes stay M2Da's.** A session is a workspace in M2Da's sense -- a manifest-governed,
content-addressed, audited root -- so the codes this guard raises are `unknown-object`,
`workspace-path-escape` and `workspace-manifest-invalid`, exactly as before. Minting a second
spelling per root would mean one condition answering to two codes depending on which module noticed
it. The *messages* name the governing manifest instead, which is the part that actually differs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Mapping, Optional

from tools.assessment import _filesystem
from tools.assessment.workbench.errors import WorkbenchError


class ManifestLayout:
    """The manifest-governed-root behaviour a `WorkspaceLayout` and a `SessionLayout` share.

    A concrete layout is a `@dataclass(frozen=True)` declaring its own fields (at minimum `root`,
    `objects`, `status` and `last_operation`, which this mixin and the shared commit protocol read)
    plus the class attributes below, and implementing :meth:`to_manifest`. This class contributes no
    fields and no `__init__`, so a subclass's field order is entirely its own.
    """

    #: The manifest file this root is governed by, relative to the root (e.g. `workspace.yaml`).
    #: Every read and every atomic write of the root's state goes through this one name, and it is
    #: what the shared guard's messages point a reader at.
    manifest_name: ClassVar[str] = ""

    #: The `schemas/` document that manifest is validated against, by bare name.
    schema_name: ClassVar[str] = ""

    #: The root's closed set of lifecycle statuses. Python-side, not schema-side: the repo-wide
    #: schema-conventions meta-test forbids `enum` in `schemas/*.json`, and a *lifecycle* status is
    #: a workbench concept rather than an assessment one, so it earns no `vocabulary.yaml` concept
    #: either.
    status_values: ClassVar[frozenset[str]] = frozenset()

    #: The command that finishes an interrupted commit against this root, named in the shared
    #: protocol's `unaudited-prior-operation` refusal. A message telling the assessor to run the
    #: *workspace's* repair against a session would send them to a verb that does not apply to the
    #: root they are holding -- the one thing a recovery instruction must never do -- so the
    #: governing layout says which verb it is, exactly as it already says which manifest and which
    #: statuses govern it.
    repair_command: ClassVar[str] = "xavet workspace repair --confirm"

    #: What this root is called in prose, for the same messages. `workspace` is the default because
    #: it is what M2Da's own refusals have always said.
    root_noun: ClassVar[str] = "workspace"

    #: Declared for the reader and for type checkers; contributed as real dataclass fields by each
    #: concrete layout, never by this class (see the module docstring). `status` and `last_operation`
    #: are here because the shared commit protocol reads both -- `commit_workspace_change` carries
    #: the current status forward when a commit does not change it, and `_precondition_issues` asks
    #: the current operation whether it was audited -- so a third layout satisfying only `root` and
    #: `objects` would fail inside the recovery-critical path rather than at its boundary.
    root: Path
    objects: Mapping[str, str]
    status: str
    last_operation: Optional[dict]

    def __new__(cls, *args: Any, **kwargs: Any) -> ManifestLayout:
        """Refuse to construct a layout that has not stated how its own manifest is assembled."""
        if cls.to_manifest is ManifestLayout.to_manifest:
            raise TypeError(
                f"{cls.__name__} does not implement to_manifest(); a ManifestLayout subclass must "
                "state how its own manifest is assembled -- the shared commit protocol cannot "
                "guess a manifest's keys"
            )
        return super().__new__(cls)

    def to_manifest(
        self,
        status: str,
        object_entries: Mapping[str, str],
        last_operation: Optional[Mapping[str, Any]],
    ) -> dict:
        """The complete manifest tree to write back: this layout's own keys, with `status`,
        `object_entries` (merged over the loaded `objects`) and `last_operation` applied.

        Abstract -- see :meth:`__new__`. Implementations must emit the **loaded** format version,
        never the module's write-time constant, and must not mutate the layout.
        """
        raise NotImplementedError(f"{type(self).__name__} must implement to_manifest()")

    def path_for(self, object_name: str) -> Path:
        """Resolve one tracked object's absolute path, or raise :class:`WorkbenchError`.

        Rejects an unknown object name (`unknown-object`), a malformed entry
        (`workspace-manifest-invalid`), and every path that would leave the root
        (`workspace-path-escape`) -- absolute, `..`-traversing, or resolving through a symlink whose
        target lies outside the root. The returned path is fully resolved (symlinks followed), so
        the value the caller opens is the value that was checked.

        Applied on *every* lookup rather than once at load time: root content is
        untrusted, and this is the one function through which a tracked path is obtained.
        """
        location = f"objects.{object_name}"
        manifest = self.manifest_name
        if object_name not in self.objects:
            raise WorkbenchError(
                code="unknown-object",
                message=f"{manifest} tracks no object named {object_name!r}",
                location=location,
            )

        relative = self.objects[object_name]
        if not isinstance(relative, str) or not relative:
            raise WorkbenchError(
                code="workspace-manifest-invalid",
                message=(
                    f"objects[{object_name!r}] must be a non-empty relative path string, "
                    f"got {relative!r}"
                ),
                location=location,
            )

        candidate = Path(relative)
        if candidate.is_absolute() or relative.startswith(("/", "\\")):
            raise WorkbenchError(
                code="workspace-path-escape",
                message=(
                    f"objects[{object_name!r}] is an absolute path ({relative!r}); {manifest} "
                    "object paths must be relative to the root it governs"
                ),
                location=location,
            )
        if ".." in candidate.parts:
            raise WorkbenchError(
                code="workspace-path-escape",
                message=(
                    f"objects[{object_name!r}] traverses out of the root {manifest} governs "
                    f"with '..' ({relative!r})"
                ),
                location=location,
            )

        # An object that is not written yet resolves too, while every existing symlink component
        # along the way is still followed and checked.
        try:
            return _filesystem.resolve_inside(self.root, self.root / candidate)
        except _filesystem.PathEscape as exc:
            raise WorkbenchError(
                code="workspace-path-escape",
                message=(
                    f"objects[{object_name!r}] {exc}, the root that {manifest} governs (a "
                    "symlinked path component leaves it)"
                ),
                location=location,
            ) from exc

    @classmethod
    def require_object_names(cls, objects: Mapping[Any, Any]) -> None:
        """Every `objects` key must be a non-empty `str`, or `workspace-manifest-invalid`.

        A manifest is YAML, and YAML keys are not necessarily strings: `1: declarations/x.json`
        parses to `{1: ...}`, which satisfies the manifest schemas (whose `objects` constrains its
        *values*) and satisfies `isinstance(objects, Mapping)` too. Nothing downstream survives that
        -- an object *name* is a string everywhere it is used: :meth:`path_for` composes it into a
        path, and `session_declarations` calls `name.endswith` on it while sorting the tracked
        objects, so `session show` and `session open` would raise `AttributeError` and reach the CLI
        as exit 3, "a genuine programming bug", for a manifest an assessor edited (root
        content is untrusted). `canonical_json_bytes` catches only the *mixed*-key case, where
        `json.dumps(sort_keys=True)` cannot order the keys; a manifest whose keys are uniformly
        non-strings passes it, and a root with an empty `objects` map needs only one added key.

        Here rather than in either root's module because **both** roots' loaders apply it and both
        are read by name the same way -- the reason `path_for` lives here. Each
        loader calls it on its own class, so the refusal names the manifest and the noun that
        actually govern the root being loaded.

        A thin naming of :meth:`require_string_keys`, which is the general form of the same guard:
        `objects` was the first map in a manifest to need it and is not the only one.
        """
        cls.require_string_keys(
            objects,
            "objects",
            "naming a tracked object",
            "An object name is composed into a path and looked up by name on every read, so a key "
            "that is not a string is not a name this workbench can resolve.",
        )

    @classmethod
    def require_string_keys(
        cls, mapping: Mapping[Any, Any], field: str, role: str, consequence: str
    ) -> None:
        """Every key of `mapping` must be a non-empty `str`, or `workspace-manifest-invalid`.

        The general form of :meth:`require_object_names`, extracted when a *second* manifest map --
        `plan_binding.content_hashes` on the session root -- turned out to need exactly the same
        refusal. A manifest is YAML, and YAML keys need not be strings: `1: sha256:...` parses to
        `{1: ...}`, which satisfies a schema constraining only the map's *values* and satisfies
        `isinstance(..., Mapping)` too. Downstream the key is treated as a string -- composed into a
        path, `sorted()` against string names, `.endswith()`-ed -- so without this the CLI exits 3,
        "a genuine programming bug", for a manifest an assessor edited (root content is
        untrusted).

        The loaders' `canonical_json_bytes`/`json_tree_defect` probes are not a substitute at the
        point where it matters: the first catches only the *mixed*-key case (`json.dumps
        (sort_keys=True)` cannot order those), and while the second does reject uniform non-string
        keys, it speaks about the manifest as a whole. This says which map and what the key was for,
        and -- being a `from_manifest` check -- holds for every layout built in memory, not only for
        those that came off disk through a loader.

        `field` names the map (`objects`, `plan_binding.content_hashes`), `role` completes "a
        non-empty string ..." and `consequence` says why a non-string key cannot be carried; the
        refusal names the manifest and the noun governing the root, from the calling class.
        """
        invalid = [key for key in mapping if not isinstance(key, str) or not key]
        if invalid:
            raise WorkbenchError(
                code="workspace-manifest-invalid",
                message=(
                    f"every {cls.root_noun} {field} key must be a non-empty string {role}; "
                    f"got {invalid!r}. {consequence}"
                ),
                location=cls.manifest_name,
            )
