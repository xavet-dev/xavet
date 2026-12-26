"""`init_workspace` / `open_workspace` / `_load_layout` unit tests.

These three functions are where a workspace begins and where every later operation re-enters it, so
four properties are pinned down here and relied on by every remaining service task:

1. **A new workspace is auditable from its first instant.** `init_workspace` does not hand-write its
   first manifest: it commits one, through the same protocol every later write uses, so the manifest
   carries a `workspace-init` `last_operation` and the audit log carries its matching entry -- and
   the *next* commit therefore passes the self-defending precondition rather than tripping over an
   unaudited first operation.
2. **`frozen/` is not created.** Its absence is load-bearing, not incidental: `freeze_plan` (Task 15)
   publishes a complete bundle with one atomic rename into that path, which is only atomic if the
   path did not already exist.
3. **The first manifest write is the same atomic primitive as every other one** -- asserted by
   spying on `os.replace`, not by trusting the call chain.
4. **`open_workspace` returns a plain JSON tree**, never the `WorkspaceLayout` object -- asserted by
   a `json.dumps` round trip, since that descriptor is what the CLI's `--format json` and M2Db's
   stdio protocol will emit verbatim.

`_load_layout` is tested directly (despite the underscore) because it is one of the workbench's
three documented `WorkbenchError`-*raising* primitives: its contract is the exception it raises, and
every remaining service task calls it inside its own lock and converts that exception at its own
boundary. A test that only went through `open_workspace` would pin down the conversion, not the
contract.

Task 8 splits diagnosis from repair, and so do its tests: `validate_workspace` is in
`test_workspace_validate.py`, `repair_workspace` in `test_workspace_repair.py`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.tests._workspaces import (
    ACTOR,
    _codes,
    _initialized,
    _manifest_bytes,
    _write_manifest,
)
from tools.assessment.workbench import audit, commit, frozen_bundle, workspace
from tools.assessment.workbench.errors import WorkbenchError
from tools.assessment.workbench.lock import WORKSPACE_LOCK_NAME
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    WORKSPACE_VERSION,
    WorkspaceLayout,
    _load_layout,
    init_workspace,
    open_workspace,
    validate_workspace,
)

# --------------------------------------------------------------------------
# init_workspace: the directory layout
# --------------------------------------------------------------------------


def test_init_creates_the_five_lifecycle_subdirectories(tmp_path):
    root = _initialized(tmp_path)

    for subdirectory in ("intake", "reference", "generated", "reviews", "audit"):
        assert (root / subdirectory).is_dir(), subdirectory


def test_init_does_not_create_frozen(tmp_path):
    # Load-bearing: `freeze_plan` (Task 15) publishes `frozen/` with one atomic rename, which is
    # only atomic into a path that does not already exist.
    root = _initialized(tmp_path)

    assert not (root / frozen_bundle.FROZEN_DIRECTORY_NAME).exists()
    assert frozen_bundle.FROZEN_DIRECTORY_NAME not in workspace.WORKSPACE_SUBDIRECTORIES


def test_init_creates_a_root_that_does_not_exist_yet(tmp_path):
    root = tmp_path / "nested" / "deeper" / "ws"

    result = init_workspace(root, actor=ACTOR)

    assert result.ok, result.to_json()
    assert (root / WORKSPACE_MANIFEST_NAME).is_file()


def test_the_subdirectory_list_matches_the_shared_test_scaffolding(tmp_path):
    # `_workbench_fixtures.make_bare_workspace` hand-builds the same layout for Tasks 3-5's tests
    # (it predates this function). If the two ever disagree, those tests stop standing in for a real
    # workspace -- so they are asserted equal rather than kept in sync by hand.
    assert tuple(_workbench_fixtures.WORKSPACE_SUBDIRECTORIES) == tuple(
        workspace.WORKSPACE_SUBDIRECTORIES
    )
    root = _initialized(tmp_path)
    bare = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, name="bare")
    assert sorted(entry.name for entry in root.iterdir() if entry.is_dir()) == sorted(
        entry.name for entry in bare.iterdir() if entry.is_dir()
    )


# --------------------------------------------------------------------------
# init_workspace: the first commit
# --------------------------------------------------------------------------


def test_init_writes_a_schema_valid_manifest_carrying_an_init_operation(tmp_path):
    root = _initialized(tmp_path)

    manifest = _workbench_fixtures.read_manifest(root)
    assert schema.validate_data(
        manifest, "assessment-workspace", source_label="<initialized workspace>"
    ).ok
    assert manifest["workspace_version"] == WORKSPACE_VERSION
    assert manifest["status"] == workspace.INITIAL_STATUS == "new"
    assert manifest["objects"] == {}
    operation = manifest["last_operation"]
    assert operation["operation_type"] == workspace.INIT_OPERATION_TYPE == "workspace-init"
    assert operation["actor"] == ACTOR
    assert operation["detail"] == {
        "workspace_version": WORKSPACE_VERSION,
        "created_directories": list(workspace.WORKSPACE_SUBDIRECTORIES),
    }


def test_init_appends_one_audit_entry_matching_its_operation_field_for_field(tmp_path):
    root = _initialized(tmp_path)

    operation = _workbench_fixtures.read_manifest(root)["last_operation"]
    events = _events(root)
    assert len(events) == 1
    # A pure rename of the manifest's record, not a second description of the same event.
    assert events[0] == audit.audit_event_for_operation(operation)
    assert schema.validate_data(events[0], "audit-event", source_label="<init event>").ok


def test_init_writes_the_first_manifest_through_os_replace_from_a_same_directory_temp_file(
    tmp_path, monkeypatch
):
    # "Written through the same temp-file+`os.replace` primitive as every later write" -- asserted
    # directly, because a hand-rolled first write would be indistinguishable from this one by its
    # result alone.
    calls = []
    real_replace = os.replace

    def _spy(src, dst, *args, **kwargs):
        calls.append((Path(src), Path(dst)))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _spy)
    root = _initialized(tmp_path)

    assert len(calls) == 1
    source, destination = calls[0]
    assert destination == root / WORKSPACE_MANIFEST_NAME
    assert source.parent == destination.parent


def test_init_commits_through_the_shared_commit_protocol(tmp_path, monkeypatch):
    # Not a hand-rolled first write: the same `commit_workspace_change` every other mutating
    # operation ends with, which is what makes the audit append (and its failure modes) identical.
    seen = []
    real_commit = commit.commit_workspace_change

    def _spy(root, **kwargs):
        seen.append(kwargs)
        return real_commit(root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)
    _initialized(tmp_path)

    assert len(seen) == 1
    assert seen[0]["layout"].last_operation is None
    assert seen[0]["prepared_operation"]["operation_type"] == "workspace-init"


def test_a_normal_commit_immediately_after_init_is_not_refused(tmp_path):
    # The whole point of committing the first manifest rather than writing it: the next commit's
    # self-defending precondition finds the init operation already audited.
    root = _initialized(tmp_path)

    result = commit.commit_workspace_change(
        root,
        layout=_load_layout(root),
        operation_type="profile-imported",
        actor=ACTOR,
        detail={},
    )

    assert result.ok, result.to_json()
    assert [event["event_type"] for event in _events(root)] == [
        "workspace-init",
        "profile-imported",
    ]


def test_two_workspaces_get_distinct_operation_ids(tmp_path):
    first = _initialized(tmp_path, name="a")
    second = _initialized(tmp_path, name="b")

    assert (
        _workbench_fixtures.read_manifest(first)["last_operation"]["operation_id"]
        != _workbench_fixtures.read_manifest(second)["last_operation"]["operation_id"]
    )


def test_init_returns_the_same_json_safe_descriptor_open_workspace_does(tmp_path):
    root = tmp_path / "ws"

    result = init_workspace(root, actor=ACTOR)

    assert result.ok, result.to_json()
    assert result.data == open_workspace(root).data
    assert json.loads(json.dumps(result.data)) == result.data


# --------------------------------------------------------------------------
# init_workspace: refusals
# --------------------------------------------------------------------------


def test_init_refuses_a_non_empty_non_workspace_directory(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.txt").write_text("someone else's directory", encoding="utf-8")

    result = init_workspace(root, actor=ACTOR)

    assert _codes(result) == ["workspace-not-empty"]
    # Nothing created: not the manifest, not the subdirectories, not the audit log.
    assert sorted(entry.name for entry in root.iterdir()) == ["notes.txt"]


def test_init_ignores_a_leftover_lock_file_when_judging_emptiness(tmp_path):
    # The lock file is transient runtime state, never workspace content (`lock.py`), so a stale one
    # must not make an otherwise-empty directory permanently un-initializable.
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_LOCK_NAME).write_text("{}", encoding="utf-8")

    result = init_workspace(root, actor=ACTOR)

    assert result.ok, result.to_json()
    assert (root / WORKSPACE_MANIFEST_NAME).is_file()


def test_init_refuses_an_already_initialized_workspace_without_touching_it(tmp_path):
    root = _initialized(tmp_path)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = init_workspace(root, actor="assessor-2")

    assert _codes(result) == ["workspace-already-initialized"]
    # Byte-identical: re-initializing would discard the workspace's entire history.
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


def test_init_refuses_a_root_that_exists_and_is_not_a_directory(tmp_path):
    root = tmp_path / "ws"
    root.write_text("a file, not a workspace", encoding="utf-8")

    result = init_workspace(root, actor=ACTOR)

    assert _codes(result) == ["workspace-root-invalid"]
    assert root.read_text(encoding="utf-8") == "a file, not a workspace"


def test_init_refuses_a_root_the_filesystem_cannot_even_be_asked_about(tmp_path):
    # `exists` answers "no" for a *missing* path, not for every failure: a component longer than the
    # filesystem allows raises `ENAMETOOLONG` out of the `stat` behind it. A root the assessor typed
    # is untrusted input, so it has to come back as an issue and exit 1 -- not as the
    # bare `OSError` that the CLI would report as exit 3, "a genuine programming bug".
    root = tmp_path / ("n" * 300)

    result = init_workspace(root, actor=ACTOR)

    assert _codes(result) == ["workspace-root-invalid"]


@pytest.mark.parametrize("actor", ["", None, 7])
def test_init_refuses_an_invalid_actor_before_creating_anything(tmp_path, actor):
    # The operation is minted before any directory is created, so a doomed call leaves no
    # half-built workspace behind for the next attempt to trip over as "not empty".
    root = tmp_path / "ws"

    result = init_workspace(root, actor=actor)

    assert _codes(result) == ["operation-invalid"]
    assert not root.exists()


def test_a_crash_during_the_first_commit_leaves_the_recoverable_unaudited_state(
    tmp_path, monkeypatch
):
    root = tmp_path / "ws"
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)

    # The injected failure is a bare exception (a crash, by construction), so it propagates -- what
    # this asserts is the state it leaves: a manifest whose operation the log never recorded, which
    # is precisely the recoverable state `validate_workspace`/`repair_workspace` (Task 8) handle.
    with pytest.raises(crash):
        init_workspace(root, actor=ACTOR)

    operation = _workbench_fixtures.read_manifest(root)["last_operation"]
    assert operation["operation_type"] == "workspace-init"
    assert _events(root) == []


# --------------------------------------------------------------------------
# open_workspace
# --------------------------------------------------------------------------


def test_open_returns_a_plain_json_descriptor_never_the_layout_object(tmp_path):
    root = _initialized(tmp_path)

    result = open_workspace(root)

    assert result.ok, result.to_json()
    assert not isinstance(result.data, WorkspaceLayout)
    assert isinstance(result.data, dict)
    assert set(result.data) == {
        "root",
        "workspace_version",
        "status",
        "objects",
        "last_operation",
    }
    assert result.data["root"] == str(root)
    assert result.data["status"] == "new"
    assert result.data["objects"] == {}
    assert (
        result.data["last_operation"] == (_workbench_fixtures.read_manifest(root)["last_operation"])
    )
    # The descriptor is what `--format json` emits verbatim, so it must survive a JSON round trip.
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_open_reports_tracked_objects_as_relative_paths(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}
    )

    result = open_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["objects"] == {"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}


def test_open_mutates_nothing(tmp_path):
    root = _initialized(tmp_path)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns
    entries_before = sorted(entry.name for entry in root.iterdir())

    assert open_workspace(root).ok

    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before
    assert sorted(entry.name for entry in root.iterdir()) == entries_before


def test_open_reports_a_missing_workspace_as_an_issue_rather_than_raising(tmp_path):
    result = open_workspace(tmp_path / "nowhere")

    assert _codes(result) == ["workspace-not-found"]
    assert "`xavet workspace init`" in result.issues[0].message


def test_open_converts_every_load_failure_into_a_failed_result(tmp_path):
    root = tmp_path / "ws"
    _write_manifest(root, {"workspace_version": WORKSPACE_VERSION, "status": "new"})

    result = open_workspace(root)

    assert not result.ok
    assert _codes(result) == ["workspace-manifest-invalid"]
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_open_still_opens_a_workspace_with_an_unaudited_operation(tmp_path, monkeypatch):
    # Opening is a pure read: diagnosing an interrupted commit is `validate_workspace`'s job
    # (Task 8), and a workspace that cannot be opened cannot be diagnosed at all.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)

    result = open_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["last_operation"]["operation_id"] not in {
        event["event_id"] for event in _events(root)
    }


# --------------------------------------------------------------------------
# _load_layout
# --------------------------------------------------------------------------


def test_load_layout_returns_a_usable_layout(tmp_path):
    relative = "intake/sut_profile-" + "a" * 64 + ".json"
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="intake-complete", objects={"sut_profile": relative}
    )

    layout = _load_layout(root)

    assert isinstance(layout, WorkspaceLayout)
    assert layout.root == root
    assert layout.workspace_version == WORKSPACE_VERSION
    assert layout.status == "intake-complete"
    assert layout.objects == {"sut_profile": relative}
    assert layout.last_operation["operation_type"] == "workspace-init"
    assert layout.path_for("sut_profile") == Path(os.path.realpath(root / relative))


def test_load_layout_raises_when_there_is_no_workspace(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(tmp_path / "nowhere")

    assert excinfo.value.code == "workspace-not-found"
    assert excinfo.value.location == WORKSPACE_MANIFEST_NAME


def test_load_layout_raises_on_a_manifest_that_is_not_utf8(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_MANIFEST_NAME).write_bytes(b"\xff\xfe not utf-8 at all\n")

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "workspace-manifest-unreadable"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("workspace_version: [unclosed\n", id="unparseable-yaml"),
        pytest.param("- not\n- a mapping\n", id="not-a-mapping"),
        pytest.param("", id="empty-file"),
    ],
)
def test_load_layout_raises_on_a_malformed_manifest(tmp_path, text):
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_MANIFEST_NAME).write_text(text, encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "workspace-manifest-invalid"


@pytest.mark.parametrize(
    "manifest",
    [
        pytest.param(
            {"status": "new", "objects": {}, "last_operation": None}, id="missing-version"
        ),
        pytest.param(
            {"workspace_version": WORKSPACE_VERSION, "status": "new", "objects": {}},
            id="missing-last-operation",
        ),
        pytest.param(
            {
                "workspace_version": WORKSPACE_VERSION,
                "status": "new",
                "objects": {},
                "last_operation": {"operation_id": "op-1"},
                "surprise": True,
            },
            id="unknown-key-and-partial-operation",
        ),
    ],
)
def test_load_layout_raises_on_a_schema_invalid_manifest(tmp_path, manifest):
    # Stricter than `WorkspaceLayout.from_manifest`, deliberately: `last_operation` is optional in
    # the dataclass only for `init_workspace`'s in-memory layout, never for a manifest on disk.
    root = tmp_path / "ws"
    _write_manifest(root, manifest)

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "workspace-manifest-invalid"


#: A manifest is loaded with `yaml.safe_load`, and YAML is a **superset** of JSON: each of these
#: parses to a value JSON cannot carry, and each survives `assessment-workspace.schema.json`
#: because `last_operation.detail` is deliberately open (`additionalProperties: true`). Without an
#: explicit check they load `ok` and the `Result.data` they produce is then not a plain JSON tree --
#: breaking the plan's "every `Result.data` is a plain JSON tree" contract, which is the explicit
#: groundwork for M2Db's stdio protocol.
#:
#: The first three fail `json.dumps` outright. The last three are the subtler half, and the reason
#: "does it serialize?" is the wrong question: `json.dumps` runs with `allow_nan=True` by default
#: and writes the bare tokens `NaN`/`Infinity` (not JSON -- a strict parser on the M2Db side
#: rejects them), and it silently *stringifies* non-string object keys, so what a consumer reads
#: back is not what the manifest held. Both serialize "successfully" and are still not JSON.
_MANIFEST_HEAD = """workspace_version: 1
status: new
objects: {}
last_operation:
  operation_id: op-1
  operation_type: workspace-init
  actor: assessor-1
  occurred_at: '2026-01-01T00:00:00.000000Z'
"""

_YAML_ONLY_MANIFESTS = {
    "binary-scalar": _MANIFEST_HEAD + "  detail:\n    blob: !!binary AQ==\n",
    "date-scalar": _MANIFEST_HEAD + "  detail:\n    captured_on: 2026-01-01\n",
    "cyclic-alias": _MANIFEST_HEAD + "  detail: &loop\n    self: *loop\n",
    "not-a-number": _MANIFEST_HEAD + "  detail:\n    n: .nan\n",
    "infinity": _MANIFEST_HEAD + "  detail:\n    n: .inf\n",
    "numeric-keys": _MANIFEST_HEAD + "  detail:\n    1: first\n    2: second\n",
}


@pytest.mark.parametrize("name", sorted(_YAML_ONLY_MANIFESTS))
def test_load_layout_raises_on_a_manifest_that_is_not_a_plain_json_tree(tmp_path, name):
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_MANIFEST_NAME).write_text(_YAML_ONLY_MANIFESTS[name], encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("name", sorted(_YAML_ONLY_MANIFESTS))
def test_open_workspace_never_returns_a_descriptor_that_cannot_be_serialized(tmp_path, name):
    # The property that matters to every caller: a successful `Result` is always renderable. Before
    # the serializability check these returned `ok=True` and then crashed in `json.dumps` -- inside
    # the CLI's `--format json` renderer, and (M2Db) inside the stdio protocol's own encoder.
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_MANIFEST_NAME).write_text(_YAML_ONLY_MANIFESTS[name], encoding="utf-8")

    result = open_workspace(root)

    assert _codes(result) == ["workspace-manifest-invalid"]
    # `allow_nan=False` is what makes this assertion say "is JSON" rather than "Python's encoder
    # produced *something*": with the default it also passes for a payload carrying `NaN`, which is
    # precisely the wire value M2Db's far side would refuse.
    assert json.dumps(result.to_json(), allow_nan=False)


@pytest.mark.parametrize("name", sorted(_YAML_ONLY_MANIFESTS))
def test_validate_workspace_reports_a_manifest_that_is_not_a_plain_json_tree(tmp_path, name):
    root = tmp_path / "ws"
    root.mkdir()
    (root / WORKSPACE_MANIFEST_NAME).write_text(_YAML_ONLY_MANIFESTS[name], encoding="utf-8")

    result = validate_workspace(root)

    assert _codes(result) == ["workspace-manifest-invalid"]
    assert json.dumps(result.to_json(), allow_nan=False)


def test_a_manifest_wrong_both_ways_is_reported_as_schema_invalid(tmp_path):
    # One code for both, so only the text tells an assessor which to fix first.
    root = tmp_path / "ws"
    root.mkdir()
    text = _YAML_ONLY_MANIFESTS["date-scalar"] + "unexpected_key: 1\n"
    (root / WORKSPACE_MANIFEST_NAME).write_text(text, encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert "is not schema-valid" in excinfo.value.issue.message


def test_load_layout_accepts_the_manifests_the_workbench_itself_writes(tmp_path):
    # Non-vacuity for the serializability check: everything a real commit puts in a manifest --
    # nested `detail` mappings, lists, integers, booleans, `null` -- still loads.
    root = _initialized(tmp_path)
    manifest = _workbench_fixtures.read_manifest(root)
    manifest["last_operation"]["detail"] = {
        "nested": {"list": [1, 2, 3], "flag": True, "nothing": None},
        "text": "unicode: äöü",
    }
    _write_manifest(root, manifest)

    layout = _load_layout(root)

    assert layout.last_operation["detail"]["nested"]["list"] == [1, 2, 3]
    assert json.dumps(open_workspace(root).to_json())


def test_load_layout_raises_on_a_status_outside_the_python_side_invariant(tmp_path):
    # The schema types `status` as a plain string (no `enum` is permitted in this repo's schemas),
    # so this closedness is enforced here or nowhere.
    root = _initialized(tmp_path)
    manifest = _workbench_fixtures.read_manifest(root)
    manifest["status"] = "almost-frozen"
    _write_manifest(root, manifest)

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "unknown-workspace-status"


def test_load_layout_raises_on_a_manifest_written_by_a_newer_workbench(tmp_path):
    root = _initialized(tmp_path)
    manifest = _workbench_fixtures.read_manifest(root)
    manifest["workspace_version"] = WORKSPACE_VERSION + 1
    _write_manifest(root, manifest)

    with pytest.raises(WorkbenchError) as excinfo:
        _load_layout(root)

    assert excinfo.value.code == "unsupported-workspace-version"


def test_load_layout_accepts_a_string_root(tmp_path):
    root = _initialized(tmp_path)

    layout = _load_layout(str(root))

    assert layout.root == root
