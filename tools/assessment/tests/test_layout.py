"""`workbench/layout.py` unit tests.

M3A-1 introduces a second manifest-governed, content-addressed, audited root -- the assessment
session -- alongside M2Da's workspace. `ManifestLayout` is what the two share: the class attributes
that say *which* manifest governs a root (`manifest_name`, `schema_name`, `status_values`), the
tracked-object escape guard (`path_for`) that is mandatory on **every** lookup, and the
abstract `to_manifest` each concrete layout implements from its own fields.

Three properties this suite pins down, because Task 2 rebuilds the commit protocol on top of them:

1. **The escape guard is one implementation, applied identically to both roots.** All three real
   escape shapes are tested through a *stub* subclass rather than through `WorkspaceLayout`, so what
   is proven is the mixin's behaviour and not the workspace's -- and only the third of them (a
   symlink whose target leaves the root) survives pure string inspection.
2. **`to_manifest` writes back the version the manifest was loaded under**, never
   :data:`workspace.WORKSPACE_VERSION`. `SUPPORTED_WORKSPACE_VERSIONS` is deliberately separate from
   `WORKSPACE_VERSION` (`workspace.py`) so a later format bump can stay backward-compatible; a
   commit that silently upgraded the version it rewrote would defeat that, so the round-trip is
   asserted **byte-identically through `canonical_json_bytes`** with a version the constant does not
   name.
3. **`to_manifest` is abstract in effect, not merely by convention.** A session manifest carries
   `session_id` and `plan_binding`, which no shared four-key implementation could emit -- so a
   layout that does not state how its own manifest is assembled must not be constructible at all.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

import pytest

from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import workspace
from tools.assessment.workbench.errors import WorkbenchError
from tools.assessment.workbench.layout import ManifestLayout
from tools.assessment.workbench.workspace import (
    STATUS_VALUES,
    WORKSPACE_MANIFEST_NAME,
    WORKSPACE_SCHEMA_NAME,
    WORKSPACE_VERSION,
    WorkspaceLayout,
)


@dataclass(frozen=True)
class _StubLayout(ManifestLayout):
    """A minimal concrete layout: the mixin's own behaviour, with no workspace semantics attached."""

    manifest_name = "stub.yaml"
    schema_name = "assessment-workspace"
    status_values = frozenset({"new", "done"})

    root: Path
    objects: Mapping[str, str]

    def to_manifest(
        self,
        status: str,
        object_entries: Mapping[str, str],
        last_operation: Optional[Mapping],
    ) -> dict:
        return {
            "status": status,
            "objects": {**dict(self.objects), **dict(object_entries)},
            "last_operation": None if last_operation is None else dict(last_operation),
        }


def _stub(root: Path, objects: dict) -> _StubLayout:
    return _StubLayout(root=Path(root), objects=dict(objects))


# --------------------------------------------------------------------------
# `ManifestLayout.path_for`: one escape guard, both roots
# --------------------------------------------------------------------------


def test_path_for_resolves_a_well_formed_relative_path(tmp_path):
    resolved = _stub(tmp_path, {"register": "participants/register-abc.json"}).path_for("register")

    assert resolved == Path(os.path.realpath(tmp_path / "participants" / "register-abc.json"))
    assert resolved.is_absolute()


def test_path_for_rejects_an_unknown_object_name(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        _stub(tmp_path, {}).path_for("register")

    assert excinfo.value.code == "unknown-object"
    assert excinfo.value.location == "objects.register"


def test_path_for_rejects_an_absolute_path(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        _stub(tmp_path, {"leak": "/etc/passwd"}).path_for("leak")

    assert excinfo.value.code == "workspace-path-escape"
    assert excinfo.value.location == "objects.leak"


def test_path_for_rejects_a_parent_traversal(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        _stub(tmp_path, {"leak": "participants/../../outside.json"}).path_for("leak")

    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_rejects_a_symlink_whose_target_leaves_the_root(tmp_path):
    root = tmp_path / "root"
    (root / "participants").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "participants" / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(WorkbenchError) as excinfo:
        _stub(root, {"leak": "participants/escape/stolen.json"}).path_for("leak")

    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_rejects_a_symlink_that_leaves_the_root_behind_a_loop(tmp_path):
    root = tmp_path / "root"
    (root / "participants").mkdir(parents=True)
    (tmp_path / "secret.json").write_text("{}", encoding="utf-8")
    link = root / "participants" / "leak.json"
    _workbench_fixtures.link_through_a_loop(link, "../../secret.json")

    with pytest.raises(WorkbenchError) as excinfo:
        _stub(root, {"leak": "participants/leak.json"}).path_for("leak")

    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_rejects_a_symlink_that_cannot_be_read(tmp_path, unreadable_links):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "secret.json").write_text("{}", encoding="utf-8")
    (root / "unreadable.json").symlink_to("../secret.json")

    with pytest.raises(WorkbenchError) as excinfo:
        _stub(root, {"leak": "unreadable.json"}).path_for("leak")

    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_allows_a_symlink_that_stays_inside_the_root(tmp_path):
    root = tmp_path / "root"
    (root / "participants").mkdir(parents=True)
    (root / "declarations").mkdir()
    (root / "participants" / "alias").symlink_to(root / "declarations", target_is_directory=True)

    resolved = _stub(root, {"payload": "participants/alias/payload.json"}).path_for("payload")

    assert resolved == Path(os.path.realpath(root / "declarations" / "payload.json"))


@pytest.mark.parametrize("entry", ["", 7, None])
def test_path_for_rejects_a_non_string_or_empty_entry(tmp_path, entry):
    with pytest.raises(WorkbenchError) as excinfo:
        _stub(tmp_path, {"bad": entry}).path_for("bad")

    assert excinfo.value.code == "workspace-manifest-invalid"
    assert excinfo.value.location == "objects.bad"


def test_path_for_names_the_governing_manifest_rather_than_the_workspace(tmp_path):
    """The message is the only place the guard says *which* root refused, and both roots use it."""
    with pytest.raises(WorkbenchError) as excinfo:
        _stub(tmp_path, {"leak": "/etc/passwd"}).path_for("leak")

    assert "stub.yaml" in excinfo.value.issue.message


# --------------------------------------------------------------------------
# `WorkspaceLayout` re-based onto the mixin
# --------------------------------------------------------------------------


def test_workspace_layout_is_a_manifest_layout():
    assert issubclass(WorkspaceLayout, ManifestLayout)

    loaded = WorkspaceLayout(
        root=Path("/tmp"), workspace_version=WORKSPACE_VERSION, status="new", objects={}
    )
    assert isinstance(loaded, ManifestLayout)


def test_workspace_layout_declares_the_manifest_that_governs_it():
    assert WorkspaceLayout.manifest_name == WORKSPACE_MANIFEST_NAME
    assert WorkspaceLayout.schema_name == WORKSPACE_SCHEMA_NAME
    assert WorkspaceLayout.status_values == STATUS_VALUES


def test_workspace_layout_still_carries_exactly_its_five_fields():
    """The mixin declares no dataclass fields of its own -- Python 3.9 has no `kw_only`, and a base
    with fields would force every concrete layout's own fields to move."""
    import dataclasses

    assert [f.name for f in dataclasses.fields(WorkspaceLayout)] == [
        "root",
        "workspace_version",
        "status",
        "objects",
        "last_operation",
    ]


def test_workspace_layout_path_for_is_the_mixins():
    assert "path_for" not in WorkspaceLayout.__dict__
    assert WorkspaceLayout.path_for is ManifestLayout.path_for


def test_the_object_name_guard_is_one_implementation_both_roots_call():
    """Two copies of the same fail-closed check in a recovery-critical loader is exactly the shape
    `path_for` was moved here to avoid: neither root's module may carry its own."""
    from tools.assessment.workbench.session_manifest import SessionLayout

    for concrete in (WorkspaceLayout, SessionLayout):
        for name in ("require_object_names", "require_string_keys"):
            assert name not in concrete.__dict__
            assert getattr(concrete, name).__func__ is getattr(ManifestLayout, name).__func__


def test_the_string_key_guard_is_written_once_and_named_twice():
    """`objects` was the first manifest map to need "every key is a non-empty string" and is not the
    only one -- `plan_binding.content_hashes` needs the identical refusal. A second hand-written
    loop is the duplication `require_object_names` was moved here to avoid, so it is a naming of
    :meth:`ManifestLayout.require_string_keys` rather than a copy of it."""
    import inspect

    from tools.assessment.workbench import session_manifest

    source = inspect.getsource(ManifestLayout.require_object_names)
    assert "require_string_keys(" in source
    # ...and the session's second use is the same call, not a re-implementation.
    from_manifest = inspect.getsource(session_manifest.SessionLayout.from_manifest)
    assert "cls.require_string_keys(" in from_manifest


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_the_string_key_guard_names_the_map_that_refused(key):
    """One helper, two maps: the refusal has to say *which* one, or an assessor reading it cannot
    tell an object name from a bound artifact name."""
    from tools.assessment.workbench.session_manifest import SessionLayout

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.require_string_keys(
            {key: "sha256:x"}, "plan_binding.content_hashes", "naming a thing", "Because."
        )

    assert caught.value.issue.code == "workspace-manifest-invalid"
    assert caught.value.issue.location == SessionLayout.manifest_name
    assert "every session plan_binding.content_hashes key" in caught.value.issue.message


@pytest.mark.parametrize("key", [1, 1.5, None, ""])
def test_both_roots_refuse_a_non_string_object_name_the_same_way(tmp_path, key):
    """A manifest is YAML, so `1: intake/x.json` reaches a loader as an integer key -- and an object
    name is a string everywhere it is used. Both loaders refuse it under one code, each naming its
    own root."""
    from tools.assessment.workbench.session_manifest import SessionLayout

    for concrete, noun in ((WorkspaceLayout, "workspace"), (SessionLayout, "session")):
        with pytest.raises(WorkbenchError) as caught:
            concrete.require_object_names({key: "intake/x.json"})

        assert caught.value.issue.code == "workspace-manifest-invalid"
        assert caught.value.issue.location == concrete.manifest_name
        assert f"every {noun} objects key" in caught.value.issue.message


# --------------------------------------------------------------------------
# `to_manifest`
# --------------------------------------------------------------------------


def _loaded_manifest(version: int) -> dict:
    return {
        "workspace_version": version,
        "status": "plan-generated",
        "objects": {"profile": "intake/profile-abc.json"},
        "last_operation": {
            "operation_id": "op-0007",
            "operation_type": "plan-build",
            "actor": "assessor-1",
            "occurred_at": "2026-08-22T09:00:00Z",
            "detail": {"note": "generated"},
        },
    }


def test_to_manifest_round_trips_a_loaded_manifest_byte_identically(tmp_path):
    manifest = _loaded_manifest(WORKSPACE_VERSION)
    layout = WorkspaceLayout.from_manifest(tmp_path, manifest)

    rebuilt = layout.to_manifest(
        status=manifest["status"],
        object_entries={},
        last_operation=manifest["last_operation"],
    )

    assert canonical_json_bytes(rebuilt) == canonical_json_bytes(manifest)


def test_to_manifest_writes_back_the_loaded_version_not_the_constant(tmp_path):
    """`SUPPORTED_WORKSPACE_VERSIONS` is separate from `WORKSPACE_VERSION` precisely so a later
    format bump can stay backward-compatible: a commit must never silently upgrade a manifest.

    The layout is built through the constructor rather than `from_manifest`, which would refuse an
    unsupported version -- the point here is what a *loaded* value does on the way back out.
    """
    other_version = WORKSPACE_VERSION + 1
    assert other_version not in workspace.SUPPORTED_WORKSPACE_VERSIONS

    manifest = _loaded_manifest(other_version)
    layout = WorkspaceLayout(
        root=Path(tmp_path),
        workspace_version=other_version,
        status=manifest["status"],
        objects=manifest["objects"],
        last_operation=manifest["last_operation"],
    )

    rebuilt = layout.to_manifest(
        status=manifest["status"],
        object_entries={},
        last_operation=manifest["last_operation"],
    )

    assert rebuilt["workspace_version"] == other_version
    assert canonical_json_bytes(rebuilt) == canonical_json_bytes(manifest)


def test_to_manifest_merges_new_object_entries_over_the_loaded_ones(tmp_path):
    layout = WorkspaceLayout.from_manifest(tmp_path, _loaded_manifest(WORKSPACE_VERSION))

    rebuilt = layout.to_manifest(
        status="reviewed",
        object_entries={"profile": "intake/profile-def.json", "review": "reviews/rev-1.json"},
        last_operation={"operation_id": "op-0008"},
    )

    assert rebuilt["status"] == "reviewed"
    assert rebuilt["objects"] == {
        "profile": "intake/profile-def.json",
        "review": "reviews/rev-1.json",
    }
    assert rebuilt["last_operation"] == {"operation_id": "op-0008"}


def test_to_manifest_does_not_mutate_the_layout(tmp_path):
    layout = WorkspaceLayout.from_manifest(tmp_path, _loaded_manifest(WORKSPACE_VERSION))

    layout.to_manifest(
        status="reviewed",
        object_entries={"review": "reviews/rev-1.json"},
        last_operation={"operation_id": "op-0008"},
    )

    assert dict(layout.objects) == {"profile": "intake/profile-abc.json"}
    assert layout.status == "plan-generated"


# --------------------------------------------------------------------------
# Abstractness
# --------------------------------------------------------------------------


def test_a_layout_without_to_manifest_cannot_be_instantiated():
    @dataclass(frozen=True)
    class _Incomplete(ManifestLayout):
        manifest_name = "incomplete.yaml"
        schema_name = "assessment-workspace"
        status_values = frozenset({"new"})

        root: Path
        objects: Mapping[str, str]

    with pytest.raises(TypeError) as excinfo:
        _Incomplete(root=Path("/tmp"), objects={})

    assert "to_manifest" in str(excinfo.value)


def test_the_mixin_itself_cannot_be_instantiated():
    with pytest.raises(TypeError):
        ManifestLayout()


def test_a_layout_that_implements_to_manifest_can_be_instantiated(tmp_path):
    """Non-vacuity for the two refusals above: the guard rejects the incomplete subclass because it
    is incomplete, not because every subclass is unconstructible."""
    assert _stub(tmp_path, {}).to_manifest("new", {}, None) == {
        "status": "new",
        "objects": {},
        "last_operation": None,
    }


def test_the_mixin_declares_no_dataclass_fields():
    """A field on the mixin would have to come *before* every concrete layout's own fields, and
    Python 3.9 -- which `pyproject.toml` requires -- has no `@dataclass(kw_only=True)` to reorder
    them. A field-less mixin has no ordering problem at all."""
    import dataclasses

    assert not dataclasses.is_dataclass(ManifestLayout)
    assert not hasattr(ManifestLayout, "__dataclass_fields__")


# --------------------------------------------------------------------------
# What the mixin declares is what the shared protocol reads
# --------------------------------------------------------------------------


def test_the_mixin_declares_every_attribute_the_commit_protocol_reads():
    # `commit.commit_workspace_change` carries `layout.status` forward when a commit does not change
    # it, and `commit._precondition_issues` asks `layout.last_operation` whether it was audited. A
    # mixin declaring only `root` and `objects` would let a third layout satisfy the documented
    # contract and then `AttributeError` inside the recovery-critical path rather than at its
    # boundary.
    declared = ManifestLayout.__annotations__

    assert {"root", "objects", "status", "last_operation"} <= set(declared)


@pytest.mark.parametrize("expected_noun", ["workspace", "session"])
def test_every_layout_names_the_repair_verb_for_its_own_root(expected_noun):
    # The shared `unaudited-prior-operation` refusal *instructs the assessor*, so it has to name the
    # verb that applies to the root they are holding. The layout says which, exactly as it already
    # says which manifest and which statuses govern it -- and both roots are checked here, because
    # one default serving both is exactly the defect: it would be silently right for the workspace
    # and silently wrong for the session.
    from tools.assessment.workbench.session_manifest import SessionLayout

    layout_class = {
        "workspace": workspace.WorkspaceLayout,
        "session": SessionLayout,
    }[expected_noun]

    assert layout_class.root_noun == expected_noun
    assert layout_class.repair_command.startswith("xavet ")
    assert expected_noun in layout_class.repair_command


def test_the_precondition_refusal_names_the_repair_command_of_the_root_it_refused(tmp_path):
    from tools.assessment.workbench import commit, session_manifest

    unaudited = workspace.WorkspaceLayout(
        root=tmp_path,
        workspace_version=1,
        status="new",
        objects={},
        last_operation={
            "operation_id": "op-never-audited",
            "operation_type": "workspace-init",
            "actor": "assessor-1",
            "occurred_at": "2026-08-22T09:00:00Z",
            "detail": {},
        },
    )
    (tmp_path / "audit").mkdir(exist_ok=True)
    (tmp_path / "audit" / "audit-log.jsonl").write_text("", encoding="utf-8")

    issues = commit._precondition_issues(tmp_path, unaudited)

    assert [issue.code for issue in issues] == ["unaudited-prior-operation"]
    assert workspace.WorkspaceLayout.repair_command in issues[0].message
    assert session_manifest.SessionLayout.repair_command not in issues[0].message
