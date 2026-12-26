"""`tools/assessment/workbench/intake_service.py` unit tests.

`import_profile` is the first *service* -- the first composition of lock, layout, content-addressed
storage and the commit protocol into one assessor-invoked operation -- so this module pins down the
composition itself, not only its outcome:

1. **Lock, then load, inside the lock.** Asserted twice over, because "a lock is taken somewhere" is
   not the property the plan requires: a spy records the *order* of the two calls and asserts the
   lock file exists at the instant the layout is loaded, and a signature test asserts the public
   entry point takes a `root`, never a caller-held `WorkspaceLayout` -- there is no parameter
   through which a layout loaded outside the lock could ever be passed in.
2. **Validation precedes every write.** A schema-invalid profile leaves the workspace
   byte-for-byte untouched -- manifest bytes *and* mtime, audit-log bytes, and the `intake/`
   directory listing, so a refused import cannot even leave an orphaned object behind.
3. **One write, one commit, never hand-rolled.** A spy proves exactly one
   `commit_workspace_change` call carries the import, and the resulting `last_operation` and audit
   entry are compared field for field -- the manifest-replace-then-audit-append sequence is the
   commit protocol's, not this service's.
4. **A pure read stays pure.** `get_profile_view` writes nothing (mtime-compared), takes no lock
   (asserted while another holder's lock file is in place), and reports an absent profile as an
   explicit issue rather than an exception.

The tamper tests are the ones that distinguish this module's schema checks from `storage.py`'s hash
check: a *self-consistent* object -- correct content, correctly hash-named -- is written and
`workspace.yaml` is repointed at it out of band, so the storage layer's integrity check passes and
only the schema check can catch it. Each check catches exactly what the other cannot.

`import_reference_material` (Task 10) and its reader are in `test_intake_service_reference.py`.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._intake import (
    ACTOR,
    OTHER_ACTOR,
    _codes,
    _import_reference,
    _listing,
    _manifest,
    _manifest_bytes,
    _ready_workspace,
)
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.tests._workspaces import _initialized as _workspace
from tools.assessment.workbench import (
    audit,
    commit,
    frozen_bundle,
    intake_service,
    storage,
    workspace,
)
from tools.assessment.workbench.intake_service import (
    PROFILE_OBJECT_NAME,
    get_profile_view,
    import_profile,
)
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME


@pytest.fixture(scope="module")
def other_profile() -> dict:
    return _epb_selection.load_profile("architecture-only")


def _set_status_out_of_band(root: Path, status: str) -> None:
    """Move `status` by a direct manifest write, bypassing the commit protocol entirely -- used only
    to construct states the service itself would never produce."""
    manifest = _manifest(root)
    manifest["status"] = status
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)


# --------------------------------------------------------------------------
# lock-then-load ordering
# --------------------------------------------------------------------------


def test_import_profile_takes_a_root_and_never_a_caller_held_layout():
    # The ordering rule is enforced by the signature itself: with no layout parameter, a caller
    # cannot hand over one loaded outside the lock.
    parameters = list(inspect.signature(import_profile).parameters.values())

    assert parameters[0].name == "root"
    assert "layout" not in inspect.signature(import_profile).parameters
    assert "layout" not in inspect.signature(get_profile_view).parameters


def test_import_acquires_the_lock_before_loading_the_workspace(tmp_path, monkeypatch, profile):
    root = _workspace(tmp_path)
    # Not merely "a lock was taken at some point": the shared spy records the lock on `__enter__`
    # and asserts the lock file exists at the instant the manifest is read, which is the property
    # that makes the read-modify-commit cycle sound.
    calls = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)

    result = import_profile(root, profile, actor=ACTOR)

    assert result.ok, result.to_json()
    assert calls[0] == "lock"
    assert calls[1] == "load"


def test_import_calls_the_lock_and_the_loader_through_module_attributes():
    # The ordering test above patches `lock.acquire_workspace_lock` and `workspace._load_layout` on
    # their module objects; a `from ... import` binding here would silently defeat that patch and
    # make the assertion vacuous (the rule `commit.py` states for `audit.append_audit_event`).
    source = Path(intake_service.__file__).read_text(encoding="utf-8")

    assert "lock.acquire_workspace_lock(" in source
    assert "workspace._load_layout(" in source
    assert "import acquire_workspace_lock" not in source
    assert "import _load_layout" not in source


def test_import_refuses_a_workspace_another_process_holds_the_lock_on(tmp_path, profile):
    root = _workspace(tmp_path)
    workspace_lock_path(root).write_text(
        json.dumps(
            {"pid": 1, "hostname": "some-other-host", "acquired_at": "2026-07-28T09:00:00Z"}
        ),
        encoding="utf-8",
    )
    before = _manifest_bytes(root)

    result = import_profile(root, profile, actor=ACTOR)

    assert _codes(result) == ["workspace-locked"]
    assert _manifest_bytes(root) == before
    # Nothing was written either: the lock is taken before anything else happens.
    assert list((root / "intake").iterdir()) == []


def test_import_releases_the_lock_it_took(tmp_path, profile):
    root = _workspace(tmp_path)

    assert import_profile(root, profile, actor=ACTOR).ok
    assert not workspace_lock_path(root).exists()


def test_import_reports_a_missing_workspace_rather_than_a_lock_failure(tmp_path, profile):
    result = import_profile(tmp_path / "nowhere", profile, actor=ACTOR)

    assert _codes(result) == ["workspace-not-found"]
    assert not (tmp_path / "nowhere").exists()


# --------------------------------------------------------------------------
# the successful import
# --------------------------------------------------------------------------


def test_import_writes_the_profile_content_addressed_under_intake(tmp_path, profile):
    root = _workspace(tmp_path)

    result = import_profile(root, profile, actor=ACTOR)

    assert result.ok, result.to_json()
    relative = _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    expected_hex = storage.content_hash_hex(profile)
    assert relative == f"intake/{PROFILE_OBJECT_NAME}-{expected_hex}.json"
    # The one read every consumer performs: content verified against its own filename.
    assert storage.read_content_addressed_object(root / relative) == profile
    assert result.data["path"] == relative
    assert result.data["content_hash"] == "sha256:" + expected_hex
    assert result.data["profile_id"] == profile["profile_id"]


def test_import_moves_the_workspace_to_intake_complete(tmp_path, profile):
    root = _workspace(tmp_path)

    result = import_profile(root, profile, actor=ACTOR)

    assert _manifest(root)["status"] == "intake-complete"
    assert result.data["workspace"]["status"] == "intake-complete"


def test_import_commits_through_the_shared_commit_protocol(tmp_path, monkeypatch, profile):
    root = _workspace(tmp_path)
    commits = []
    real_commit = commit.commit_workspace_change

    def _spy(commit_root, **kwargs):
        commits.append(kwargs)
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)
    result = import_profile(root, profile, actor=ACTOR)

    assert result.ok, result.to_json()
    assert len(commits) == 1, "the manifest replace + audit append must never be hand-rolled"
    assert commits[0]["operation_type"] == intake_service.PROFILE_IMPORT_OPERATION_TYPE
    assert commits[0]["actor"] == ACTOR
    assert commits[0]["updated_status"] == "intake-complete"
    assert set(commits[0]["updated_objects"]) == {PROFILE_OBJECT_NAME}


def test_import_records_an_audit_entry_matching_last_operation(tmp_path, profile):
    root = _workspace(tmp_path)

    assert import_profile(root, profile, actor=OTHER_ACTOR).ok

    operation = _manifest(root)["last_operation"]
    assert operation["operation_type"] == "profile-imported"
    assert operation["actor"] == OTHER_ACTOR
    assert operation["detail"] == {
        "object": PROFILE_OBJECT_NAME,
        "profile_id": profile["profile_id"],
        "content_hash": "sha256:" + storage.content_hash_hex(profile),
    }
    # Field for field, not merely "an entry exists": the audit event is a rename of this record.
    assert _events(root)[-1] == audit.audit_event_for_operation(operation)


def test_import_result_is_a_plain_json_tree(tmp_path, profile):
    root = _workspace(tmp_path)

    result = import_profile(root, profile, actor=ACTOR)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_reimporting_the_same_profile_reuses_its_path_and_still_audits(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    first_relative = _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    first_events = len(_events(root))

    assert import_profile(root, profile, actor=OTHER_ACTOR).ok

    # Identical content is the same content-addressed path (the write is a no-op)...
    assert _manifest(root)["objects"][PROFILE_OBJECT_NAME] == first_relative
    assert len(list((root / "intake").iterdir())) == 1
    # ...but the import is a consequential assessor action, so it is still audited.
    assert len(_events(root)) == first_events + 1
    assert _events(root)[-1]["actor"] == OTHER_ACTOR


def test_importing_a_different_profile_replaces_the_tracked_object(
    tmp_path, profile, other_profile
):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    first_relative = _manifest(root)["objects"][PROFILE_OBJECT_NAME]

    assert import_profile(root, other_profile, actor=ACTOR).ok

    second_relative = _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    assert second_relative != first_relative
    # The superseded object is left in place: something (a review record, a frozen bundle) may still
    # reference it by hash, and content-addressed writes never overwrite (`storage.py`).
    assert (root / first_relative).exists()
    assert get_profile_view(root).data["profile_id"] == other_profile["profile_id"]


# --------------------------------------------------------------------------
# a workspace named by a relative path
# --------------------------------------------------------------------------


@pytest.mark.parametrize("root_spec", ["ws", "./ws", "../ws"])
def test_an_import_into_a_relatively_named_workspace_records_a_root_relative_entry(
    tmp_path, monkeypatch, profile, root_spec
):
    """A relative `root` other than `.` used to corrupt the manifest while reporting success.

    `storage.write_content_addressed_object` returned `<root>/intake/<object>.json`, which is
    relative to the *process's* directory when `root` is; `commit` stored it verbatim, and every
    later read joined it against the root a second time -- so a `-w ./my-assessment` invocation left
    a workspace that no read could open and no repair could fix. `../ws` failed the other way,
    refusing every write with `workspace-path-escape`. Services are called directly here, not
    through the CLI, because that is how M2Db will call them.
    """
    working = tmp_path / "cwd"
    working.mkdir()
    monkeypatch.chdir(working)
    root = Path(root_spec)
    assert workspace.init_workspace(root, actor=ACTOR).ok

    result = import_profile(root, profile, actor=ACTOR)

    assert result.ok, result.to_json()
    relative = f"intake/{PROFILE_OBJECT_NAME}-{storage.content_hash_hex(profile)}.json"
    assert _manifest(root)["objects"][PROFILE_OBJECT_NAME] == relative
    assert result.data["path"] == relative
    # The entry resolves against the root exactly once, from the relative root and from the
    # absolute one alike -- the "a workspace stays movable" property the relative entry exists for.
    assert (root / relative).is_file()
    assert get_profile_view(root).data["profile"] == profile
    assert get_profile_view(root.resolve()).data["profile"] == profile
    assert workspace.validate_workspace(root).ok, workspace.validate_workspace(root).to_json()


# --------------------------------------------------------------------------
# refusals that must leave the workspace untouched
# --------------------------------------------------------------------------


def test_a_schema_invalid_profile_leaves_the_workspace_byte_for_byte_untouched(tmp_path):
    root = _workspace(tmp_path)
    manifest_before = _manifest_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns
    log_before = _log_bytes(root)
    listing_before = _listing(root)

    result = import_profile(root, {"profile_id": "missing-everything-else"}, actor=ACTOR)

    assert _codes(result) == ["profile-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before
    assert _log_bytes(root) == log_before
    # No orphaned content-addressed object either: validation happens before the write, not after.
    assert _listing(root) == listing_before


def test_a_non_mapping_profile_is_refused_as_invalid(tmp_path):
    root = _workspace(tmp_path)
    listing_before = _listing(root)

    result = import_profile(root, ["not", "a", "profile"], actor=ACTOR)

    assert _codes(result) == ["profile-invalid"]
    assert _listing(root) == listing_before


def test_import_refuses_a_frozen_workspace(tmp_path, profile):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    manifest_before = _manifest_bytes(root)
    listing_before = _listing(root)

    result = import_profile(root, profile, actor=ACTOR)

    assert _codes(result) == ["workspace-frozen"]
    assert _manifest_bytes(root) == manifest_before
    assert _listing(root) == listing_before


def test_import_refuses_a_workspace_whose_freeze_published_but_never_committed(tmp_path, profile):
    # The status alone does not close a workspace. An interrupted freeze -- the bundle renamed into
    # `frozen/`, the commit that records it never run -- leaves the status at whatever it was
    # before, so a status-only guard leaves intake wide open on a workspace whose plan of record is
    # already published. Importing another profile here would rebind that plan to a profile it was
    # never assessed against, and a later `repair_workspace` would adopt the freeze record's
    # provenance without ever noticing.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _workbench_fixtures.publish_frozen_bundle(root)
    manifest_before = _manifest_bytes(root)
    listing_before = _listing(root)

    result = import_profile(root, profile, actor=ACTOR)

    assert _codes(result) == ["stale-frozen-status"]
    assert "`xavet workspace repair --confirm`" in result.issues[0].message
    assert _manifest_bytes(root) == manifest_before
    assert _listing(root) == listing_before


def test_import_reports_an_unwritable_workspace_as_an_issue_rather_than_raising(tmp_path, profile):
    # The service boundary's whole contract: "Result, never raise". A read-only `intake/` is an
    # ordinary operating condition -- a workspace on a read-only mount, a full disk -- and it has to
    # arrive as an issue the CLI can turn into exit 1, not as an `OSError` escaping into the
    # top-level guard's exit 3 ("a genuine programming bug, not expected in correct operation").
    root = _workspace(tmp_path)
    intake = root / "intake"
    original = intake.stat().st_mode
    intake.chmod(0o500)
    try:
        result = import_profile(root, profile, actor=ACTOR)
    finally:
        intake.chmod(original)

    assert _codes(result) == [storage.OBJECT_UNWRITABLE_CODE]
    # Nothing was committed, and the lock the refused import took is released.
    assert _manifest(root)["objects"] == {}
    assert not workspace_lock_path(root).exists()


def test_import_refuses_a_workspace_carrying_an_unusable_published_bundle(tmp_path, profile):
    # A `frozen/` that is not a complete, self-consistent bundle is refused too, under validation's
    # own code: whatever it is, it is not a directory this workspace may be written around.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME).mkdir()
    listing_before = _listing(root)

    result = import_profile(root, profile, actor=ACTOR)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _listing(root) == listing_before


def test_import_reference_refuses_a_workspace_whose_freeze_published_but_never_committed(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)
    _set_status_out_of_band(root, "reviewed")
    _workbench_fixtures.publish_frozen_bundle(root)
    listing_before = _listing(root)

    result = _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    )

    assert _codes(result) == ["stale-frozen-status"]
    assert _listing(root) == listing_before


def test_import_is_refused_while_a_prior_operation_is_unaudited(tmp_path, profile):
    # The commit protocol's self-defending precondition, surfaced through this service: the write
    # already happened (harmlessly orphaned), but the manifest is not touched.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    manifest_before = _manifest_bytes(root)

    result = import_profile(root, profile, actor=ACTOR)

    assert _codes(result) == ["unaudited-prior-operation"]
    assert _manifest_bytes(root) == manifest_before
    assert PROFILE_OBJECT_NAME not in _manifest(root)["objects"]


# --------------------------------------------------------------------------
# get_profile_view: a pure read
# --------------------------------------------------------------------------


def test_get_profile_view_returns_the_imported_profile(tmp_path, profile):
    root = _workspace(tmp_path)
    imported = import_profile(root, profile, actor=ACTOR)

    result = get_profile_view(root)

    assert result.ok, result.to_json()
    assert result.data["profile"] == profile
    assert result.data["profile_id"] == profile["profile_id"]
    assert result.data["object"] == PROFILE_OBJECT_NAME
    assert result.data["path"] == imported.data["path"]
    assert result.data["content_hash"] == imported.data["content_hash"]
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_get_profile_view_reads_through_the_verified_content_addressed_reader(
    tmp_path, monkeypatch, profile
):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    reads: list[Path] = []
    real_read = storage.read_content_addressed_object

    def _spy(path):
        reads.append(Path(path))
        return real_read(path)

    monkeypatch.setattr(storage, "read_content_addressed_object", _spy)
    result = get_profile_view(root)

    assert result.ok, result.to_json()
    assert [path.name for path in reads] == [
        Path(_manifest(root)["objects"][PROFILE_OBJECT_NAME]).name
    ]


def test_get_profile_view_reports_a_not_yet_imported_profile_as_an_issue(tmp_path):
    root = _workspace(tmp_path)

    result = get_profile_view(root)

    # An ordinary lifecycle state, reported -- never a raised exception.
    assert _codes(result) == ["profile-not-imported"]
    assert result.data is None


def test_get_profile_view_writes_nothing_and_takes_no_lock(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    manifest_before = _manifest_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns
    listing_before = _listing(root)
    # Another process holds the lock: a pure read must not care.
    workspace_lock_path(root).write_text(
        json.dumps(
            {"pid": 1, "hostname": "some-other-host", "acquired_at": "2026-07-28T09:00:00Z"}
        ),
        encoding="utf-8",
    )

    assert get_profile_view(root).ok

    workspace_lock_path(root).unlink()
    assert _manifest_bytes(root) == manifest_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before
    assert _listing(root) == listing_before


def test_get_profile_view_reports_a_missing_workspace(tmp_path):
    result = get_profile_view(tmp_path / "nowhere")

    assert _codes(result) == ["workspace-not-found"]


def test_get_profile_view_rejects_a_corrupted_profile_object(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    tracked = root / _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    # Edited in place, without renaming: the file no longer hashes to what its own name claims.
    tracked.write_text(json.dumps({"profile_id": "tampered"}), encoding="utf-8")

    result = get_profile_view(root)

    assert _codes(result) == ["content-hash-mismatch"]


def test_get_profile_view_rejects_a_self_consistent_object_that_is_not_a_profile(tmp_path, profile):
    # The construction that separates this module's schema check from `storage.py`'s hash check:
    # the substituted object is written under its *own* correct hash, so the storage layer's
    # integrity check passes -- only the profile-schema check can catch it.
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    substitute = storage.write_content_addressed_object(
        root / "intake", PROFILE_OBJECT_NAME, {"profile_id": "not-really-a-profile"}
    )
    assert storage.read_content_addressed_object(substitute) == {
        "profile_id": "not-really-a-profile"
    }
    manifest = _manifest(root)
    # An out-of-band edit: `workspace.yaml` repointed without going through the commit protocol.
    manifest["objects"][PROFILE_OBJECT_NAME] = str(substitute.relative_to(root))
    (root / WORKSPACE_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )

    result = get_profile_view(root)

    assert _codes(result) == ["profile-invalid"]


def test_load_profile_is_the_shared_reader_later_services_use(tmp_path, profile):
    # Task 11's `scope_service` and Task 12's `plan_service` resolve the profile through this one
    # function, so the guarantees a profile arrives with are stated once rather than per caller.
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok

    assert intake_service.load_profile(workspace._load_layout(root)) == profile
