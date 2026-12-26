"""`assessment-workspace.schema.json` + `workbench/workspace.py` layout tests.

Two halves, deliberately kept in one module because they are two faces of the *same* contract:

1. **The schema half** -- `workspace.yaml`'s shape: `workspace_version`, `status`, `objects`,
   `last_operation` (the five-field operation record the recoverable commit protocol embeds), all
   closed (`unevaluatedProperties: false`) except `last_operation.detail`, which is deliberately
   open (`additionalProperties: true` *plus* `unevaluatedProperties: false` -- the combination the
   plan verified satisfies the repo's blanket closed-schema meta-test while still accepting
   arbitrary content).
2. **The Python half** -- what the schema deliberately does *not* express. Per the repo's
   schema-conventions meta-test (`test_schema_conventions.py::test_no_enum_keyword_outside_
   vocabulary`), no `schemas/*.json` document may declare a JSON Schema `enum`, and workspace
   *status* is a workspace-lifecycle concept with nothing to do with the frozen M1 assessment
   vocabulary, so it earns no `vocabulary.yaml` concept either. `status` is therefore a plain string
   in the schema, with its closed membership enforced by `workspace.STATUS_VALUES` and
   `WorkspaceLayout`. The same split applies to `workspace_version`: the schema pins the *type*,
   `WorkspaceLayout` pins the *supported value*.

`WorkspaceLayout.path_for` is one of the workbench's three documented `WorkbenchError`-raising
primitives. Its escape guard is tested against all three real escape shapes -- an absolute path, a
`..` traversal, and a symlink whose *target* leaves the workspace -- because only the third survives
pure string inspection, and workspace content is untrusted.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.workbench.errors import WorkbenchError
from tools.assessment.workbench.workspace import (
    STATUS_VALUES,
    WORKSPACE_VERSION,
    WorkspaceLayout,
)

SCHEMA_NAME = "assessment-workspace"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"


def _minimal_valid_workspace() -> dict:
    return {
        "workspace_version": 1,
        "status": "new",
        "objects": {},
        "last_operation": {
            "operation_id": "op-0001",
            "operation_type": "workspace-init",
            "actor": "assessor-1",
            "occurred_at": "2026-07-28T09:00:00Z",
            "detail": {},
        },
    }


def _validate(workspace: dict):
    return schema.validate_data(workspace, SCHEMA_NAME, source_label="<test workspace manifest>")


# --------------------------------------------------------------------------
# Schema identity and conventions
# --------------------------------------------------------------------------


def test_schema_id_uses_the_assessment_tag_namespace():
    document = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:assessment-workspace:v1"


def test_minimal_valid_workspace_manifest_passes():
    result = _validate(_minimal_valid_workspace())
    assert result.ok, result.format_report()


@pytest.mark.parametrize("field_name", ["workspace_version", "status", "objects", "last_operation"])
def test_missing_top_level_required_field_fails(field_name):
    workspace = copy.deepcopy(_minimal_valid_workspace())
    del workspace[field_name]
    result = _validate(workspace)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_unknown_top_level_property_fails():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["surprise"] = "not part of the contract"
    result = _validate(workspace)
    assert not result.ok, result.format_report()


def test_workspace_version_must_be_an_integer():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["workspace_version"] = "1"
    result = _validate(workspace)
    assert not result.ok, result.format_report()


# --------------------------------------------------------------------------
# `status`: a plain string in the schema, a closed set in Python
# --------------------------------------------------------------------------


def test_status_accepts_any_string_at_the_schema_level():
    # No `enum` may appear in any `schemas/*.json` document (repo-wide meta-test), so the schema
    # itself cannot -- and deliberately does not -- reject an out-of-set status. `WorkspaceLayout`
    # does; see `test_layout_rejects_unknown_status` below.
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["status"] = "not-a-real-status"
    result = _validate(workspace)
    assert result.ok, result.format_report()


def test_schema_declares_no_enum_anywhere():
    # Restated here (beyond the generic meta-test) because *this* schema is the one whose closed
    # value set is the reason the convention could have been broken.
    assert '"enum"' not in SCHEMA_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("status", sorted(STATUS_VALUES))
def test_every_status_value_is_schema_valid(status):
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["status"] = status
    result = _validate(workspace)
    assert result.ok, result.format_report()


def test_status_values_is_the_documented_closed_set():
    assert STATUS_VALUES == frozenset(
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


# --------------------------------------------------------------------------
# `last_operation`: the five-field operation record
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field_name", ["operation_id", "operation_type", "actor", "occurred_at", "detail"]
)
def test_missing_last_operation_field_fails(field_name):
    workspace = copy.deepcopy(_minimal_valid_workspace())
    del workspace["last_operation"][field_name]
    result = _validate(workspace)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_unknown_last_operation_property_fails():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["last_operation"]["extra"] = "nope"
    result = _validate(workspace)
    assert not result.ok, result.format_report()


def test_last_operation_occurred_at_must_be_a_date_time():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["last_operation"]["occurred_at"] = "yesterday"
    result = _validate(workspace)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_detail_accepts_arbitrary_properties():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["last_operation"]["detail"] = {
        "repairs": ["missing-audit-entry"],
        "recovered_operation_ids": ["op-0000"],
        "nested": {"any": ["shape", 1, True, None]},
    }
    result = _validate(workspace)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# `objects`
# --------------------------------------------------------------------------


def test_objects_accepts_arbitrary_names_mapped_to_relative_paths():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["objects"] = {
        "sut_profile": "intake/sut_profile-" + "a" * 64 + ".json",
        "assessment_plan": "generated/assessment_plan-" + "b" * 64 + ".json",
    }
    result = _validate(workspace)
    assert result.ok, result.format_report()


def test_objects_entry_must_be_a_non_empty_string():
    workspace = copy.deepcopy(_minimal_valid_workspace())
    workspace["objects"] = {"sut_profile": ""}
    result = _validate(workspace)
    assert not result.ok, result.format_report()


# --------------------------------------------------------------------------
# `WorkspaceLayout` construction: the Python-side invariants
# --------------------------------------------------------------------------


def test_layout_from_a_valid_manifest_exposes_its_fields(tmp_path):
    manifest = _minimal_valid_workspace()
    manifest["objects"] = {"sut_profile": "intake/sut_profile.json"}
    layout = WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert layout.root == tmp_path
    assert layout.workspace_version == WORKSPACE_VERSION
    assert layout.status == "new"
    assert layout.objects == {"sut_profile": "intake/sut_profile.json"}
    assert layout.last_operation == manifest["last_operation"]


def test_layout_tolerates_a_manifest_with_no_last_operation(tmp_path):
    # Schema-required from the very first `init_workspace` commit onward, so this state never
    # occurs in practice -- the layout still models it as `None` rather than inventing a record.
    manifest = _minimal_valid_workspace()
    del manifest["last_operation"]
    layout = WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert layout.last_operation is None


def test_layout_does_not_alias_the_callers_objects_mapping(tmp_path):
    manifest = _minimal_valid_workspace()
    manifest["objects"] = {"sut_profile": "intake/sut_profile.json"}
    layout = WorkspaceLayout.from_manifest(tmp_path, manifest)
    manifest["objects"]["sut_profile"] = "intake/tampered.json"
    assert layout.objects == {"sut_profile": "intake/sut_profile.json"}


def test_layout_rejects_unknown_status(tmp_path):
    manifest = _minimal_valid_workspace()
    manifest["status"] = "half-frozen"
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "unknown-workspace-status"


def test_layout_rejects_unknown_workspace_version(tmp_path):
    manifest = _minimal_valid_workspace()
    manifest["workspace_version"] = WORKSPACE_VERSION + 1
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "unsupported-workspace-version"


@pytest.mark.parametrize("field_name", ["workspace_version", "status", "objects"])
def test_layout_rejects_a_manifest_missing_a_required_field(tmp_path, field_name):
    manifest = _minimal_valid_workspace()
    del manifest[field_name]
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("manifest", [None, [], "workspace", 3])
def test_layout_rejects_a_non_mapping_manifest(tmp_path, manifest):
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "workspace-manifest-invalid"


def test_layout_rejects_a_non_mapping_objects_field(tmp_path):
    manifest = _minimal_valid_workspace()
    manifest["objects"] = ["intake/sut_profile.json"]
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_layout_rejects_an_objects_key_that_is_not_a_non_empty_string(tmp_path, key):
    # A manifest is YAML, and YAML keys need not be strings: `1: intake/x.json` parses to an integer
    # key that this schema -- which constrains the map's *values* -- accepts, and that
    # `isinstance(objects, Mapping)` accepts too. Every reader treats an object name as a string:
    # `path_for` composes a path from it, and the services match names by prefix and suffix. The
    # same guard is `assessment_session._require_object_names` on the session side, added with it,
    # so neither root is defended less well than the other by omission.
    manifest = _minimal_valid_workspace()
    manifest["objects"] = {key: "intake/sut_profile.json"}
    with pytest.raises(WorkbenchError) as excinfo:
        WorkspaceLayout.from_manifest(tmp_path, manifest)
    assert excinfo.value.code == "workspace-manifest-invalid"
    assert "objects" in excinfo.value.issue.message


# --------------------------------------------------------------------------
# `WorkspaceLayout.path_for`: the escape guard
# --------------------------------------------------------------------------


def _layout_with_objects(root: Path, objects: dict) -> WorkspaceLayout:
    manifest = _minimal_valid_workspace()
    manifest["objects"] = objects
    return WorkspaceLayout.from_manifest(root, manifest)


def test_path_for_resolves_a_well_formed_relative_path(tmp_path):
    layout = _layout_with_objects(
        tmp_path, {"assessment_plan": "generated/assessment_plan-abc.json"}
    )
    resolved = layout.path_for("assessment_plan")
    assert resolved == Path(os.path.realpath(tmp_path / "generated" / "assessment_plan-abc.json"))
    assert resolved.is_absolute()


def test_path_for_rejects_an_unknown_object_name(tmp_path):
    layout = _layout_with_objects(tmp_path, {})
    with pytest.raises(WorkbenchError) as excinfo:
        layout.path_for("assessment_plan")
    assert excinfo.value.code == "unknown-object"
    assert excinfo.value.location == "objects.assessment_plan"


def test_path_for_rejects_an_absolute_path(tmp_path):
    layout = _layout_with_objects(tmp_path, {"leak": "/etc/passwd"})
    with pytest.raises(WorkbenchError) as excinfo:
        layout.path_for("leak")
    assert excinfo.value.code == "workspace-path-escape"
    assert excinfo.value.location == "objects.leak"


def test_path_for_rejects_a_parent_traversal(tmp_path):
    layout = _layout_with_objects(tmp_path, {"leak": "generated/../../outside.json"})
    with pytest.raises(WorkbenchError) as excinfo:
        layout.path_for("leak")
    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_rejects_a_symlink_whose_target_leaves_the_workspace(tmp_path):
    root = tmp_path / "workspace"
    (root / "generated").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "generated" / "escape").symlink_to(outside, target_is_directory=True)

    layout = _layout_with_objects(root, {"leak": "generated/escape/stolen.json"})
    with pytest.raises(WorkbenchError) as excinfo:
        layout.path_for("leak")
    assert excinfo.value.code == "workspace-path-escape"


def test_path_for_allows_a_symlink_that_stays_inside_the_workspace(tmp_path):
    root = tmp_path / "workspace"
    (root / "generated").mkdir(parents=True)
    (root / "reference").mkdir()
    (root / "generated" / "alias").symlink_to(root / "reference", target_is_directory=True)

    layout = _layout_with_objects(root, {"payload": "generated/alias/payload.json"})
    assert layout.path_for("payload") == Path(os.path.realpath(root / "reference" / "payload.json"))


def test_path_for_rejects_a_non_string_or_empty_entry(tmp_path):
    layout = _layout_with_objects(tmp_path, {"empty": ""})
    with pytest.raises(WorkbenchError) as excinfo:
        layout.path_for("empty")
    assert excinfo.value.code == "workspace-manifest-invalid"
