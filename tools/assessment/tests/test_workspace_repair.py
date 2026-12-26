"""`repair_workspace`, the repair half of the diagnose/repair split the plan's round-3/4/5 recovery
design rests on. The diagnosis is in `test_workspace_validate.py`.

1. **`repair_workspace` fixes in a documented order**, and the order is not cosmetic: the
   missing-audit-entry catch-up is a *direct* append precisely so the concluding commit can pass the
   precondition that the catch-up cleared. A test spies on `commit_workspace_change` to prove only
   one commit happens -- routing the catch-up through a second one would deadlock on
   `unaudited-prior-operation`.
2. **Recovered entries carry the original operation's provenance verbatim**, never the repair
   invoker's -- asserted field for field, and by byte-comparing against
   `audit.audit_event_for_operation` of the original record.
3. **A crash during the repair's own commit is itself recoverable**, so repair introduces no state
   that needs a different tool to get out of.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.tests._workspaces import (
    ACTOR,
    REPAIR_ACTOR,
    _codes,
    _initialized,
    _manifest_bytes,
    _publish_frozen_bundle,
    _real_append,
    _unaudited,
    _write_manifest,
)
from tools.assessment.workbench import audit, commit, workspace, workspace_repair
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    _load_layout,
    open_workspace,
    validate_workspace,
)
from tools.assessment.workbench.workspace_repair import repair_workspace

FREEZE_ACTOR = _workbench_fixtures.FREEZE_ACTOR
FREEZE_INSTANT = _workbench_fixtures.FREEZE_INSTANT


# --------------------------------------------------------------------------
# repair_workspace: refusals and the idempotent no-op
# --------------------------------------------------------------------------


def test_repair_is_an_idempotent_no_op_on_a_healthy_workspace(tmp_path):
    root = _initialized(tmp_path)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["repairs"] == []
    assert result.data["recovered_operation_ids"] == []
    # A repair with nothing to repair writes nothing -- not even a `workspace-repaired` entry.
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


def test_repair_without_confirmation_changes_nothing(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=False)

    assert _codes(result) == ["confirmation-required"]
    assert "`xavet workspace repair --confirm`" in result.issues[0].message
    # The refusal still says what *would* happen, so a CLI can show it before asking.
    assert result.data["repairs"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before


@pytest.mark.parametrize("actor", ["", None, 7])
def test_repair_refuses_an_unusable_actor_before_appending_anything(tmp_path, monkeypatch, actor):
    # The repair operation is minted *before* the catch-up append, for the same reason
    # `init_workspace` mints before it creates a directory. The catch-up is a direct write that can
    # clear the very condition being repaired: if the invoker's identity were only validated later,
    # inside `commit_workspace_change`, this call would leave the audit log already caught up and
    # the concluding `workspace-repaired` commit refused as `operation-invalid` -- a repair applied
    # with no audited record of the repair, exactly the state the commit protocol exists to prevent.
    root, operation = _unaudited(tmp_path, monkeypatch)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = repair_workspace(root, actor=actor, confirmed=True)

    assert _codes(result) == ["operation-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    # Still exactly as repairable as it was: nothing was consumed by the refused attempt.
    assert _codes(validate_workspace(root)) == ["unaudited-prior-operation"]
    assert repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True).ok
    assert operation["operation_id"] in {event["event_id"] for event in _events(root)}


def test_repair_refuses_an_unusable_actor_before_it_asks_for_confirmation(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)

    result = repair_workspace(root, actor="", confirmed=False)

    assert _codes(result) == ["operation-invalid"]
    # What the repair would have done is reported with this refusal as with the next one.
    assert result.data == {
        "workspace": open_workspace(root).data,
        "repairs": [workspace.REPAIR_MISSING_AUDIT_ENTRY],
        "recovered_operation_ids": [],
    }


def test_repair_refuses_when_the_audit_log_file_cannot_be_read(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    audit.audit_log_path(root).write_bytes(b"\xff\xfe not utf-8 at all\n")
    log_before = _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["audit-log-unreadable"]
    assert _log_bytes(root) == log_before


def test_repair_refuses_a_corrupt_audit_line_under_its_own_code_and_names_the_way_out(tmp_path):
    # Fail closed either way (a catch-up append against a history that cannot be trusted may
    # double-record), but *not* under the same diagnosis: the file read perfectly well, and telling
    # an assessor it is unreadable points them at nothing. The message must name the log and the
    # only remedy there is, because `repair_workspace` -- the documented way out -- refuses here too.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    audit.audit_log_path(root).write_text("{not json at all\n", encoding="utf-8")
    log_before = _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["audit-log-corrupt"]
    assert audit.AUDIT_LOG_RELATIVE_PATH in result.issues[0].message
    assert "out of band" in result.issues[0].message
    assert _log_bytes(root) == log_before


def test_repair_acquires_the_lock_before_loading_the_workspace(tmp_path, monkeypatch):
    # `repair_workspace` is the only sanctioned way out of a commit-refused workspace and the one
    # operation that rewrites a manifest during recovery, so its lock-then-load discipline is
    # pinned down by the same spy the five other mutating services use -- one that asserts the lock
    # is *held* while the manifest is read, not merely taken at some point beforehand.
    root, _ = _unaudited(tmp_path, monkeypatch)
    order = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)

    assert repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True).ok

    assert order[:2] == ["lock", "load"]


def test_repair_calls_the_lock_and_the_loader_through_module_attributes():
    # The ordering test above patches `lock.acquire_workspace_lock` on the module object; a
    # `from ... import acquire_workspace_lock` binding here would silently defeat that patch and
    # make the assertion vacuous -- the same source-level guard `test_intake_service.py` and
    # `test_plan_service.py` already apply to their own modules.
    source = Path(workspace_repair.__file__).read_text(encoding="utf-8")

    assert "lock.acquire_workspace_lock(" in source
    assert "import acquire_workspace_lock" not in source
    # The same spy patches `_load_layout` on `workspace`, which is another module than the repair's.
    assert "workspace._load_layout(" in source
    assert "import _load_layout" not in source


def _imported_by(source: str) -> set[str]:
    return {name for name, _ in _workbench_fixtures.workbench_imports(source)}


@pytest.mark.parametrize(
    "module, above",
    [
        ("frozen_bundle", "workspace"),
        ("workspace", "workspace_repair"),
        ("plan_service", "plan_freeze_service"),
    ],
)
def test_the_parts_of_the_workspace_import_only_downwards(module, above):
    # `frozen_bundle` < `workspace` < `workspace_repair`, and `plan_service` <
    # `plan_freeze_service`. Python resolves a cycle as a half-initialized module, which fails far
    # from the import that caused it.
    source = Path(workspace.__file__).with_name(f"{module}.py").read_text(encoding="utf-8")

    assert above not in _imported_by(source)
    # Non-vacuous: every spelling of the forbidden import is found.
    for planted in (
        f"from tools.assessment.workbench import {above}",
        f"import tools.assessment.workbench.{above}",
        f"from tools.assessment.workbench.{above} import name",
        f"from . import {above}",
        f"def late():\n    from tools.assessment.workbench import {above}",
    ):
        assert above in _imported_by(f"{source}\n{planted}\n"), planted


@pytest.mark.parametrize("confirmed", ["no", "yes", 1, [], object()])
def test_repair_refuses_a_confirmation_that_is_not_exactly_true(tmp_path, monkeypatch, confirmed):
    # Not merely truthy, and not merely falsy-means-no: M2Db's stdio protocol hands over
    # JSON-decoded values, and this is the operation that rewrites the manifest and appends to the
    # audit log. `review_plan` and `freeze_plan` each have the identical test.
    root, _ = _unaudited(tmp_path, monkeypatch)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=confirmed)

    assert _codes(result) == ["confirmation-required"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


def test_repair_refuses_a_workspace_that_is_already_locked(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)
    workspace_lock_path(root).write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "hostname": socket.gethostname(),
                "acquired_at": "2026-07-28T09:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    log_before = _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-locked"]
    assert _log_bytes(root) == log_before


def test_repair_reports_a_missing_workspace_rather_than_a_lock_failure(tmp_path):
    result = repair_workspace(tmp_path / "nowhere", actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-not-found"]
    assert not (tmp_path / "nowhere").exists()


def test_repair_reports_a_root_the_filesystem_cannot_even_be_asked_about(tmp_path):
    # The same `Path.exists()` gap `init_workspace` already guards: a component longer than the
    # filesystem allows raises `ENAMETOOLONG` rather than answering "no". The workspace path is
    # untrusted input the assessor typed, so it comes back as an issue and exit 1 --
    # never as the bare `OSError` the CLI would report as exit 3, "a genuine programming bug".
    result = repair_workspace(tmp_path / ("n" * 300), actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-root-invalid"]


def test_missing_workspace_issue_answers_the_pre_lock_probe_for_every_service(tmp_path):
    # One implementation of the probe, six callers. Tested directly because that is what stops a
    # seventh mutating service from repeating the omission this helper was widened to close.
    root = _initialized(tmp_path)

    assert workspace.missing_workspace_issue(root, purpose="so nothing happens") is None

    absent = workspace.missing_workspace_issue(tmp_path / "nowhere", purpose="so nothing happens")
    assert absent is not None and absent.code == "workspace-not-found"
    assert "so nothing happens" in absent.message

    unaskable = workspace.missing_workspace_issue(
        tmp_path / ("n" * 300), purpose="so nothing happens"
    )
    assert unaskable is not None and unaskable.code == "workspace-root-invalid"


def test_repair_releases_the_lock_it_took(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)

    assert repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True).ok
    assert not workspace_lock_path(root).exists()


# --------------------------------------------------------------------------
# repair_workspace: the missing-audit-entry catch-up
# --------------------------------------------------------------------------


def test_repair_catches_the_audit_log_up_preserving_the_original_provenance(tmp_path, monkeypatch):
    root, original = _unaudited(tmp_path, monkeypatch)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["repairs"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert result.data["recovered_operation_ids"] == [original["operation_id"]]

    events = _events(root)
    assert [event["event_type"] for event in events] == [
        "workspace-init",
        "profile-imported",
        "workspace-repaired",
    ]
    catch_up = events[1]
    # Byte-identical to what the interrupted commit would itself have written: the original id,
    # actor, instant and detail, never the repair invoker's.
    assert catch_up == audit.audit_event_for_operation(original)
    assert catch_up["actor"] == ACTOR != REPAIR_ACTOR
    assert catch_up["occurred_at"] == original["occurred_at"]
    assert catch_up["detail"] == {"profile_id": "sut-profile-under-test"}


def test_repair_records_itself_under_the_repair_invokers_own_identity(tmp_path, monkeypatch):
    root, original = _unaudited(tmp_path, monkeypatch)

    repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    manifest = _workbench_fixtures.read_manifest(root)
    operation = manifest["last_operation"]
    assert (
        operation["operation_type"]
        == workspace_repair.REPAIR_OPERATION_TYPE
        == "workspace-repaired"
    )
    assert operation["actor"] == REPAIR_ACTOR
    assert operation["detail"] == {
        "repairs": [workspace.REPAIR_MISSING_AUDIT_ENTRY],
        "recovered_operation_ids": [original["operation_id"]],
    }
    # The repair commit is an ordinary one: manifest and audit entry agree field for field.
    assert _events(root)[-1] == audit.audit_event_for_operation(operation)


def test_repair_uses_one_direct_append_and_exactly_one_commit(tmp_path, monkeypatch):
    # The bootstrapping point: the catch-up cannot go through `commit_workspace_change`, which
    # would trip its own `unaudited-prior-operation` precondition against the very inconsistency
    # being repaired. Exactly one commit call proves the catch-up was a direct append.
    root, _ = _unaudited(tmp_path, monkeypatch)
    commits = []
    real_commit = commit.commit_workspace_change

    def _spy(commit_root, **kwargs):
        commits.append(kwargs)
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)
    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert len(commits) == 1
    # The record is minted before the catch-up append (so an unusable actor refuses the whole
    # repair having written nothing) and handed over verbatim, exactly as `init_workspace` and
    # `freeze_plan` hand theirs over.
    assert (
        commits[0]["prepared_operation"]["operation_type"] == workspace_repair.REPAIR_OPERATION_TYPE
    )
    assert commits[0]["prepared_operation"]["actor"] == REPAIR_ACTOR
    assert commits[0]["updated_status"] is None


def test_repair_leaves_the_status_alone_when_only_the_audit_trail_was_behind(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)

    repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _workbench_fixtures.read_manifest(root)["status"] == "new"


# --------------------------------------------------------------------------
# repair_workspace: the published-before-committed freeze
# --------------------------------------------------------------------------


def test_repair_adopts_a_published_freeze_from_its_own_freeze_record(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["repairs"] == [workspace.REPAIR_STALE_FROZEN_STATUS]
    assert result.data["recovered_operation_ids"] == [record["freeze_operation"]["operation_id"]]
    assert result.data["workspace"]["status"] == "frozen"
    assert _workbench_fixtures.read_manifest(root)["status"] == "frozen"

    events = _events(root)
    assert [event["event_type"] for event in events] == [
        "workspace-init",
        "plan-frozen",
        "workspace-repaired",
    ]
    # The freeze is recorded under the *freezing* assessor and the instant it was published, read
    # back from the record persisted before the rename -- never reconstructed.
    assert events[1] == audit.audit_event_for_operation(record["freeze_operation"])
    assert events[1]["actor"] == FREEZE_ACTOR
    assert events[1]["occurred_at"] == FREEZE_INSTANT
    assert events[-1]["actor"] == REPAIR_ACTOR


def test_repair_does_not_re_append_a_freeze_event_that_is_already_logged(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    _workbench_fixtures.append_audit_line(
        root, audit.audit_event_for_operation(record["freeze_operation"])
    )

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["recovered_operation_ids"] == []
    assert [event["event_type"] for event in _events(root)] == [
        "workspace-init",
        "plan-frozen",
        "workspace-repaired",
    ]
    assert _workbench_fixtures.read_manifest(root)["status"] == "frozen"


def test_repair_never_appends_the_same_operation_id_twice(tmp_path):
    # Defensive: the two catch-up sources are independent, so nothing structurally stops them from
    # naming the same operation. One id must still produce one event -- a recovered history that
    # double-records is a *different* history than the uninterrupted one it is meant to reproduce.
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="reviewed", audited=False
    )
    stranded = _workbench_fixtures.read_manifest(root)["last_operation"]
    _publish_frozen_bundle(root, operation_id=stranded["operation_id"])

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["recovered_operation_ids"] == [stranded["operation_id"]]
    event_ids = [event["event_id"] for event in _events(root)]
    assert len(event_ids) == len(set(event_ids))
    assert event_ids.count(stranded["operation_id"]) == 1
    assert _workbench_fixtures.read_manifest(root)["status"] == "frozen"


def test_repair_refuses_to_adopt_a_frozen_bundle_that_is_not_self_consistent(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root, operation_overrides={"actor": "somebody-else"})
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    # Not repairable, not silently repaired -- and not reported as success either. A repair that
    # returned `ok` here would tell an assessor who ran `workspace repair --confirm`, saw exit 0
    # and stopped that their workspace was fine, while `validate` immediately afterwards disagreed.
    assert _codes(result) == ["frozen-bundle-invalid"]
    assert result.data["repairs"] == []
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert _codes(validate_workspace(root)) == ["frozen-bundle-invalid"]


def test_repair_reports_every_issue_it_could_not_repair(tmp_path):
    # `_inspect` diagnoses more than it can fix. A tracked object that is not on disk has no repair,
    # so the repair's own `Result` must carry it out -- exit 1, not exit 0 over a broken workspace.
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}
    )

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["missing-tracked-object"]
    assert result.data["repairs"] == []
    assert _codes(validate_workspace(root)) == ["missing-tracked-object"]


def test_repair_applies_what_it_can_and_still_reports_what_it_cannot(tmp_path, monkeypatch):
    # The mixed state, which is where a bare `Result.success` was most misleading: the audit
    # catch-up really does happen, and the unrepairable half is still reported, so `repair` and a
    # following `validate` never disagree about whether the workspace is clean.
    root, operation = _unaudited(tmp_path, monkeypatch)
    manifest = _workbench_fixtures.read_manifest(root)
    manifest["objects"] = {"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}
    _write_manifest(root, manifest)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["missing-tracked-object"]
    assert result.data["repairs"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert result.data["recovered_operation_ids"] == [operation["operation_id"]]
    # The half it *could* fix is fixed: the stranded operation is in the log exactly once.
    event_ids = [event["event_id"] for event in _events(root)]
    assert event_ids.count(operation["operation_id"]) == 1
    assert _codes(validate_workspace(root)) == ["missing-tracked-object"]


# --------------------------------------------------------------------------
# repair_workspace: both at once, and recovery of the repair itself
# --------------------------------------------------------------------------


def test_repair_fixes_both_inconsistencies_in_the_documented_order(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="reviewed", audited=False
    )
    stranded = _workbench_fixtures.read_manifest(root)["last_operation"]
    record = _publish_frozen_bundle(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["repairs"] == [
        workspace.REPAIR_MISSING_AUDIT_ENTRY,
        workspace.REPAIR_STALE_FROZEN_STATUS,
    ]
    assert result.data["recovered_operation_ids"] == [
        stranded["operation_id"],
        record["freeze_operation"]["operation_id"],
    ]
    # Missing-audit-entry first, freeze second, the repair's own entry always last.
    assert _events(root) == [
        audit.audit_event_for_operation(stranded),
        audit.audit_event_for_operation(record["freeze_operation"]),
        audit.audit_event_for_operation(_workbench_fixtures.read_manifest(root)["last_operation"]),
    ]
    assert _workbench_fixtures.read_manifest(root)["status"] == "frozen"


def test_a_repair_whose_second_catch_up_fails_reports_only_the_first_as_recovered(
    tmp_path, monkeypatch
):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="reviewed", audited=False
    )
    stranded = _workbench_fixtures.read_manifest(root)["last_operation"]
    record = _publish_frozen_bundle(root)
    manifest_before = _manifest_bytes(root)
    attempted = []

    def _full_on_the_second(target, event):
        attempted.append(event["event_id"])
        if len(attempted) == 2:
            raise WorkbenchError(code="audit-log-unwritable", message="no space left on device")
        return _real_append(target, event)

    monkeypatch.setattr(audit, "append_audit_event", _full_on_the_second)
    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)
    monkeypatch.setattr(audit, "append_audit_event", _real_append)

    freeze_id = record["freeze_operation"]["operation_id"]
    assert attempted == [stranded["operation_id"], freeze_id]
    assert _codes(result) == ["audit-log-unwritable"]
    assert result.data["recovered_operation_ids"] == [stranded["operation_id"]]
    assert result.data["repairs"] == [
        workspace.REPAIR_MISSING_AUDIT_ENTRY,
        workspace.REPAIR_STALE_FROZEN_STATUS,
    ]
    # The concluding commit did not run, and the log holds exactly what was reported.
    assert _manifest_bytes(root) == manifest_before
    assert [event["event_id"] for event in _events(root)] == [stranded["operation_id"]]

    # What is left is an ordinary repairable state.
    second = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)
    assert second.ok, second.to_json()
    assert second.data["recovered_operation_ids"] == [freeze_id]


def test_a_repair_whose_commit_is_refused_still_reports_what_it_recovered(tmp_path, monkeypatch):
    root, operation = _unaudited(tmp_path, monkeypatch)
    refused = Issue(code="workspace-manifest-unwritable", message="no space left on device")
    monkeypatch.setattr(
        commit, "commit_workspace_change", lambda *args, **kwargs: Result.failure(refused)
    )

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-manifest-unwritable"]
    assert result.data["recovered_operation_ids"] == [operation["operation_id"]]


def test_a_repaired_workspace_validates_clean_and_accepts_a_normal_commit(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="reviewed", audited=False
    )
    _publish_frozen_bundle(root)

    assert repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True).ok
    assert validate_workspace(root).ok

    # The point of the whole protocol: the workspace is writable again.
    result = commit.commit_workspace_change(
        root, layout=_load_layout(root), operation_type="plan-frozen", actor=ACTOR, detail={}
    )
    assert result.ok, result.to_json()


def test_a_crash_during_the_repair_commit_is_detected_and_finished_by_a_second_repair(
    tmp_path, monkeypatch
):
    root, original = _unaudited(tmp_path, monkeypatch)

    # The repair's own concluding commit is an ordinary commit, so it fails the ordinary way -- and
    # leaves the ordinary recoverable state, not a new one needing a different tool. The crash is
    # aimed at the *second* append (the commit's), letting the catch-up (the first) through, which
    # is the only way to reach the state this test is about.
    appended = []

    def _crash_on_the_commits_own_append(target, event):
        appended.append(event)
        if len(appended) == 1:
            return _real_append(target, event)
        raise _workbench_fixtures.SimulatedCrash("simulated crash during the repair's own commit")

    monkeypatch.setattr(audit, "append_audit_event", _crash_on_the_commits_own_append)
    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)
    monkeypatch.setattr(audit, "append_audit_event", _real_append)

    interrupted = _workbench_fixtures.read_manifest(root)["last_operation"]
    assert interrupted["operation_type"] == workspace_repair.REPAIR_OPERATION_TYPE
    assert _codes(validate_workspace(root)) == ["unaudited-prior-operation"]

    second = repair_workspace(root, actor="assessor-3", confirmed=True)

    assert second.ok, second.to_json()
    assert second.data["recovered_operation_ids"] == [interrupted["operation_id"]]
    assert validate_workspace(root).ok
    assert [event["event_type"] for event in _events(root)] == [
        "workspace-init",
        "profile-imported",
        "workspace-repaired",
        "workspace-repaired",
    ]
    # The first repair's catch-up survived the crash: the interrupted commit happened *after* it.
    assert _events(root)[1] == audit.audit_event_for_operation(original)


def test_repair_results_are_json_safe(tmp_path, monkeypatch):
    root, _ = _unaudited(tmp_path, monkeypatch)

    refused = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=False)
    applied = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    for result in (refused, applied):
        assert json.loads(json.dumps(result.to_json())) == result.to_json()
