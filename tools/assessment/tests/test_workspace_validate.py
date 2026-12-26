"""`validate_workspace`, the diagnosis half of the diagnose/repair split the plan's round-3/4/5
recovery design rests on.

**`validate_workspace` performs zero filesystem writes** -- asserted by comparing `workspace.yaml`
content *and* mtime before and after, and by checking no lock file is left behind. Reporting an
inconsistency must never be the thing that changes it.

The frozen bundle's path-escape guard and the content nested too deeply to walk are here too, with
what `repair_workspace` answers to the same workspace. The repair itself is in
`test_workspace_repair.py`.
"""

from __future__ import annotations

import copy
import errno
import json
import os
import socket
import sys
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.tests._workspaces import (
    ACTOR,
    REPAIR_ACTOR,
    _codes,
    _initialized,
    _manifest_bytes,
    _publish_frozen_bundle,
    _unaudited,
    _write_manifest,
)
from tools.assessment.workbench import audit, frozen_bundle, workspace
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH, WorkbenchError
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    _load_layout,
    open_workspace,
    validate_workspace,
)
from tools.assessment.workbench.workspace_repair import repair_workspace

# --------------------------------------------------------------------------
# validate_workspace: read-only diagnosis
# --------------------------------------------------------------------------


def test_validate_reports_nothing_for_a_healthy_workspace(tmp_path):
    root = _initialized(tmp_path)

    result = validate_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["repairs_available"] == []
    assert result.data["frozen_bundle_present"] is False
    assert result.data["workspace"] == open_workspace(root).data
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_validate_detects_an_unaudited_last_operation(tmp_path, monkeypatch):
    root, operation = _unaudited(tmp_path, monkeypatch)

    result = validate_workspace(root)

    assert _codes(result) == ["unaudited-prior-operation"]
    assert operation["operation_id"] in result.issues[0].message
    assert result.data["repairs_available"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]


def test_validate_detects_a_stale_status_after_a_published_freeze(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)

    result = validate_workspace(root)

    assert _codes(result) == ["stale-frozen-status"]
    assert record["freeze_id"] in result.issues[0].message
    assert result.data["frozen_bundle_present"] is True
    assert result.data["repairs_available"] == [workspace.REPAIR_STALE_FROZEN_STATUS]
    # Read-only: the status it reports as stale is still stale.
    assert result.data["workspace"]["status"] == "reviewed"


def test_validate_reports_nothing_for_a_correctly_frozen_workspace(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _publish_frozen_bundle(root)

    result = validate_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["frozen_bundle_present"] is True
    assert result.data["repairs_available"] == []


def test_validate_reports_both_inconsistencies_as_distinct_issues(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="reviewed", audited=False
    )
    _publish_frozen_bundle(root)

    result = validate_workspace(root)

    assert sorted(_codes(result)) == ["stale-frozen-status", "unaudited-prior-operation"]
    # Repair order, encoded in the report the repair acts on: audit catch-up first.
    assert result.data["repairs_available"] == [
        workspace.REPAIR_MISSING_AUDIT_ENTRY,
        workspace.REPAIR_STALE_FROZEN_STATUS,
    ]


def test_validate_reports_objects_then_the_audit_trail_then_the_frozen_bundle(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path,
        actor=ACTOR,
        status="reviewed",
        objects={"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"},
        audited=False,
    )
    _publish_frozen_bundle(root)

    assert _codes(validate_workspace(root)) == [
        "missing-tracked-object",
        "unaudited-prior-operation",
        "stale-frozen-status",
    ]


def test_validate_reports_a_tracked_object_that_is_not_on_disk(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}
    )

    result = validate_workspace(root)

    assert _codes(result) == ["missing-tracked-object"]
    assert result.issues[0].location == "objects.sut_profile"
    assert result.data["repairs_available"] == []


def test_validate_reports_a_tracked_object_the_filesystem_cannot_be_asked_about(tmp_path):
    # `path_for` resolves an `objects` entry without ever stat-ing it, so `validate`'s own existence
    # check is the first line to ask the filesystem anything -- and `Path.exists()` answers "no" for
    # a missing path but *raises* for one it cannot answer about at all. `objects` is untrusted
    # manifest content, so a hand-edited entry with a component longer than the
    # filesystem allows must come back as an issue and exit 1, never as the bare `OSError` the CLI
    # reports as exit 3 from the one tool an assessor reaches for when something is wrong.
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "intake/" + "n" * 300 + ".json"}
    )

    result = validate_workspace(root)

    assert _codes(result) == ["object-unreadable"]
    assert result.issues[0].location == "objects.sut_profile"


def test_validate_reports_a_tracked_object_that_escapes_the_workspace(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "../outside-" + "a" * 64 + ".json"}
    )

    result = validate_workspace(root)

    assert _codes(result) == ["workspace-path-escape"]


def test_validate_fails_closed_on_an_unreadable_audit_log_and_offers_no_repair(tmp_path):
    # Fail closed, exactly as the commit precondition does: a trail that cannot be read cannot be
    # shown to be missing an entry, and a catch-up append against it could double-record.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    audit.audit_log_path(root).write_bytes(b"\xff\xfe not utf-8 at all\n")

    result = validate_workspace(root)

    assert _codes(result) == ["audit-log-unreadable"]
    assert result.data["repairs_available"] == []


def test_validate_reports_a_corrupt_audit_line_under_its_own_code(tmp_path):
    # Also fail closed -- but a log that opened and parsed line by line is not an unreadable log,
    # and giving both states the same diagnosis told an assessor the wrong thing about their
    # workspace and pointed them at no way out.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    audit.audit_log_path(root).write_text("{not json at all\n", encoding="utf-8")

    result = validate_workspace(root)

    assert _codes(result) == ["audit-log-corrupt"]
    assert result.data["repairs_available"] == []


def test_validate_reports_a_frozen_status_with_no_published_bundle(tmp_path):
    # The mirror image of `stale-frozen-status`, and just as invisible from the status alone: the
    # manifest names a plan of record that is not on disk. No repair is offered -- a freeze's
    # provenance lives in the bundle that is gone -- but silence would be worse: every mutating
    # operation refuses this workspace as frozen while the diagnostic called it healthy.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-missing"]
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []


def test_validate_reports_who_holds_the_lock_without_taking_one(tmp_path):
    # `repair_workspace` refuses a locked workspace under `workspace-locked`; a refusal an assessor
    # can act on needs the diagnostic to name the holder. Reported as data, never as an issue --
    # another process working is not a workspace problem.
    root = _initialized(tmp_path)
    assert validate_workspace(root).data["lock_holder"] is None

    holder = {"pid": 4321, "hostname": "some-other-host", "acquired_at": "2026-07-28T09:00:00Z"}
    workspace_lock_path(root).write_text(json.dumps(holder), encoding="utf-8")

    result = validate_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["lock_holder"] == holder


def test_validate_reports_an_unreadable_lock_file_as_an_unknown_holder(tmp_path):
    # Whether the *workspace* is consistent must not depend on the transient runtime file beside
    # it: `lock_holder` fails closed by raising, and validation converts that into "unknown".
    root = _initialized(tmp_path)
    workspace_lock_path(root).write_text("{not a holder record", encoding="utf-8")

    result = validate_workspace(root)

    assert result.ok, result.to_json()
    assert result.data["lock_holder"] is None


#: `content_hashes` key sets a bundle may *not* be adopted under. `{}` is the one that matters most:
#: `freeze-record.schema.json` declares no `required`/`minProperties` (this repo's schemas carry no
#: closed sets), so an empty mapping is schema-valid -- and a completeness check that only asks
#: "is every key I name published?" answers *yes* for a `frozen/` that publishes nothing at all.
#: Adopting that would commit the terminal `frozen` status over a workspace with no plan of record.
_UNDER_COVERING_HASH_SETS = {
    "empty": {},
    "single-artifact": {
        "assessment_plan": "sha256:" + "a" * 64,
    },
    "unknown-artifact": {
        "not_a_generated_artifact": "sha256:" + "b" * 64,
    },
}


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"operation_overrides": {"actor": "somebody-else"}}, id="actor-disagrees"),
        pytest.param(
            {"operation_overrides": {"occurred_at": "2020-01-01T00:00:00Z"}}, id="instant-disagrees"
        ),
        pytest.param(
            {"operation_overrides": {"operation_type": "plan-reviewed"}}, id="wrong-operation-type"
        ),
        pytest.param({"omit_artifact": True}, id="artifact-not-published"),
        *[
            pytest.param({"content_hashes": hashes}, id=f"content-hashes-{name}")
            for name, hashes in _UNDER_COVERING_HASH_SETS.items()
        ],
    ],
)
def test_validate_refuses_to_adopt_a_frozen_bundle_that_is_not_self_consistent(tmp_path, kwargs):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root, **kwargs)

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # Never reported as a *stale status*: adopting it would commit invented provenance.
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []


#: Every way a freeze record's *embedded operation* can disagree with the record it is embedded in.
#: `freeze_plan` mints one `bindings` mapping and states it twice -- as the record's outer fields
#: and as `freeze_operation.detail` -- so on a healthy bundle the two agree by construction. The
#: schema cannot require the agreement (`detail` is deliberately open), and recovery commits that
#: `detail` verbatim into the audit trail, so a record where they differ would be adopted with
#: provenance that does not describe the bundle actually published.
_DETAIL_BINDING_TAMPERS = {
    "freeze-id-disagrees": ("freeze_id", "freeze-somebody-elses"),
    "profile-id-disagrees": ("profile_id", "a-different-sut-profile"),
    "review-id-disagrees": ("review_id", "review-99999999"),
    "content-hashes-disagree": ("content_hashes", {}),
    "freeze-id-absent": ("freeze_id", None),
    "content-hashes-absent": ("content_hashes", None),
}


def _tamper_freeze_detail(root: Path, field: str, value) -> None:
    """Rewrite the published record's `freeze_operation.detail` out of band (`None` deletes)."""
    path = root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    record = json.loads(path.read_text(encoding="utf-8"))
    if value is None:
        del record["freeze_operation"]["detail"][field]
    else:
        record["freeze_operation"]["detail"][field] = value
    path.write_text(json.dumps(record, sort_keys=True, indent=2), encoding="utf-8")


@pytest.mark.parametrize(
    ("field", "value"),
    list(_DETAIL_BINDING_TAMPERS.values()),
    ids=list(_DETAIL_BINDING_TAMPERS),
)
def test_validate_refuses_a_bundle_whose_operation_detail_restates_other_bindings(
    tmp_path, field, value
):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    _tamper_freeze_detail(root, field, value)

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert field in result.issues[0].message
    # Never reported as a merely *stale status*: there is no repair for invented provenance.
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []


@pytest.mark.parametrize(
    ("field", "value"),
    list(_DETAIL_BINDING_TAMPERS.values()),
    ids=list(_DETAIL_BINDING_TAMPERS),
)
def test_repair_never_adopts_a_bundle_whose_operation_detail_restates_other_bindings(
    tmp_path, field, value
):
    # The finding this pins: only `operation_type`/`actor`/`occurred_at` used to be cross-checked,
    # so a hand-built or tampered record was adopted and its `detail` appended to the audit trail
    # as the workspace's own account of what it froze.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    _tamper_freeze_detail(root, field, value)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert frozen_bundle.FREEZE_OPERATION_TYPE not in {
        event["event_type"] for event in _events(root)
    }
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"


def test_a_bundle_whose_operation_detail_agrees_is_still_adopted(tmp_path):
    # Non-vacuity for the four binding checks: the untampered fixture -- which states every binding
    # twice, exactly as `freeze_plan` does -- is still recovered, under the original freeze event.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert _workbench_fixtures.read_manifest(root)["status"] == "frozen"
    frozen_events = [
        event
        for event in _events(root)
        if event["event_type"] == frozen_bundle.FREEZE_OPERATION_TYPE
    ]
    assert len(frozen_events) == 1
    assert frozen_events[0]["detail"] == record["freeze_operation"]["detail"]


def test_the_problems_of_a_freeze_record_are_reported_in_one_fixed_order(tmp_path):
    # The report is one text an assessor reads, so the order of its parts is part of it: what the
    # operation says about itself, what its detail restates, which artifacts are named, and only
    # then what is published.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    hashes = dict(_publish_frozen_bundle(root)["content_hashes"])
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    tampered = frozen / frozen_bundle.published_object_name(
        frozen, "assessment_plan", hashes["assessment_plan"]
    )
    tampered.write_text(json.dumps({"assessment_plan": "tampered"}), encoding="utf-8")
    del hashes["evidence_request"]

    path = frozen / frozen_bundle.FREEZE_RECORD_NAME
    record = json.loads(path.read_text(encoding="utf-8"))
    record["content_hashes"] = hashes
    record["freeze_operation"]["operation_type"] = "plan-reviewed"
    record["freeze_operation"]["actor"] = "somebody-else"
    record["freeze_operation"]["occurred_at"] = "2020-01-01T00:00:00Z"
    record["freeze_operation"]["detail"].update(freeze_id="freeze-other", content_hashes=hashes)
    path.write_text(json.dumps(record), encoding="utf-8")

    (issue,) = validate_workspace(root).issues

    assert issue.code == "frozen-bundle-invalid"
    expected = [
        "freeze_operation.operation_type is 'plan-reviewed'",
        "freeze_operation.actor ('somebody-else') disagrees",
        "freeze_operation.occurred_at ('2020-01-01T00:00:00Z') disagrees",
        "freeze_operation.detail.freeze_id ('freeze-other') disagrees",
        "content_hashes does not cover the whole generated bundle",
        "the object published for 'assessment_plan'",
    ]
    # The last problem quotes `storage`, whose own text carries a semicolon.
    reported = issue.message.split("self-consistent frozen bundle: ", 1)[1]
    parts = reported.split("; ", len(expected) - 1)
    assert [text[: len(start)] for text, start in zip(parts, expected)] == expected
    assert issue.message.count("the object published for") == 1


def test_a_bundle_that_cannot_be_listed_ends_the_report_and_keeps_what_was_found(
    tmp_path, monkeypatch
):
    # Listing is asked once per artifact. The first failure is the answer for all six, and it does
    # not hide what the record got wrong by itself.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root, operation_overrides={"actor": "somebody-else"})

    def _unlistable(frozen_dir, name, digest):
        raise OSError("the bundle vanished")

    monkeypatch.setattr(frozen_bundle, "published_object_name", _unlistable)

    (issue,) = validate_workspace(root).issues

    assert issue.code == "frozen-bundle-invalid"
    assert issue.message.count("cannot be listed") == 1
    assert "freeze_operation.actor" in issue.message.partition("cannot be listed")[0]


def test_frozen_bundles_restated_generated_artifact_names_agree_with_plan_services():
    # `frozen_bundle.py` cannot import `plan_service` (that one imports `workspace`, which imports
    # `frozen_bundle`, so the import would close a cycle), so it restates the artifact-name set the
    # same way it restates `DIGEST_PREFIX`. This is the pin: a seventh generated artifact added to
    # `plan_service` without following it here would silently reopen the completeness hole -- a
    # published bundle covering six of seven would read as complete.
    from tools.assessment.workbench import plan_service

    assert frozen_bundle._FROZEN_ARTIFACT_NAMES == plan_service.GENERATED_ARTIFACT_NAMES
    # ...and the hand-built scaffolding publishes exactly that set, or every bundle it produces
    # would be `frozen-bundle-invalid`.
    assert _workbench_fixtures.FROZEN_BUNDLE_ARTIFACT_NAMES == plan_service.GENERATED_ARTIFACT_NAMES


def test_validate_refuses_to_adopt_a_bundle_whose_published_bytes_no_longer_verify(tmp_path):
    # A prefix scan proves a *file* is there; it proves nothing about its bytes, and the bytes are
    # the entire point of an immutable plan of record. The file keeps the content-addressed name
    # whose hash the record still agrees with -- only the content underneath it changed, which is
    # exactly what an out-of-band edit, a torn write or bit rot looks like from here.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    tampered = frozen / frozen_bundle.published_object_name(
        frozen, "assessment_plan", record["content_hashes"]["assessment_plan"]
    )
    tampered.write_text(json.dumps({"assessment_plan": "tampered"}), encoding="utf-8")

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # The diagnosis names the object and carries `storage`'s own hash-mismatch explanation.
    assert "does not verify" in result.issues[0].message
    assert "assessment_plan" in result.issues[0].message
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []


def test_repair_refuses_to_adopt_a_bundle_whose_published_bytes_no_longer_verify(tmp_path):
    # The adoption criterion and the diagnosis are the same function, so the repair cannot be
    # more permissive than the report the assessor was shown.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    tampered = frozen / frozen_bundle.published_object_name(
        frozen, "control_point_list", record["content_hashes"]["control_point_list"]
    )
    tampered.write_text(json.dumps({"control_point_list": "tampered"}), encoding="utf-8")

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"


# --------------------------------------------------------------------------
# The frozen bundle's path-escape guard
#
# `frozen/` was the one path in the workbench that resolved untrusted workspace content without the
# three-way escape guard `path_for`, `commit._relative_object_entries` and
# `cli.intake_commands._resolve_inside` all apply. `Path.is_dir` follows symlinks, so a `frozen/`
# (or a single published object inside it) pointing outside the workspace validated as a complete,
# self-consistent bundle and `repair_workspace` committed the terminal `frozen` status over a plan
# of record that lives somewhere else entirely -- while `validate_workspace` reported the workspace
# clean. The recomputed hash does not catch it: it is recomputed over whatever the link resolves to.
# --------------------------------------------------------------------------


def _bundle_outside(tmp_path: Path, name: str = "outside-bundle") -> Path:
    """A complete, self-consistent published bundle, sitting outside any workspace."""
    staged = _workbench_fixtures.make_bare_workspace(
        tmp_path / f"{name}-staging", actor=ACTOR, status="reviewed"
    )
    _publish_frozen_bundle(staged)
    outside = tmp_path / name
    (staged / frozen_bundle.FROZEN_DIRECTORY_NAME).rename(outside)
    return outside


def test_validate_refuses_a_frozen_directory_symlinked_out_of_the_workspace(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    outside = _bundle_outside(tmp_path)
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME).symlink_to(outside, target_is_directory=True)

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # Reported, never adopted: no stale status to repair, so no repair is offered either.
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []
    assert "leaves the workspace" in result.issues[0].message


def test_validate_reports_a_frozen_directory_it_cannot_ask_about(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME).symlink_to("a" * 300)

    assert _codes(validate_workspace(root)) == ["frozen-bundle-invalid"]


def test_repair_refuses_a_frozen_directory_symlinked_out_of_the_workspace(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    outside = _bundle_outside(tmp_path)
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME).symlink_to(outside, target_is_directory=True)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # The terminal status is *not* committed over a plan of record that lives outside the workspace.
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"


def _symlink_published_object_outside(root: Path, record: dict, name: str, target: Path) -> None:
    """Replace one published artifact with a symlink to `target`, keeping its published filename."""
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    published = frozen / frozen_bundle.published_object_name(
        frozen, name, record["content_hashes"][name]
    )
    published.rename(target)
    published.symlink_to(target)


def test_validate_refuses_a_published_artifact_symlinked_out_of_the_bundle(tmp_path):
    # The asymmetry this closes: the *same* escape through `workspace.yaml.objects` is
    # `workspace-path-escape`, while through `frozen/` it used to be a clean bill of health.
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    _symlink_published_object_outside(
        root, record, "assessment_plan", tmp_path / "outside-plan.json"
    )

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "assessment_plan" in result.issues[0].message
    assert "outside the published bundle" in result.issues[0].message
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []


def test_repair_refuses_a_published_artifact_symlinked_out_of_the_bundle(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    _symlink_published_object_outside(
        root, record, "control_point_list", tmp_path / "outside-control-points.json"
    )

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"


def test_validate_refuses_a_freeze_record_symlinked_out_of_the_bundle(tmp_path):
    # The provenance statement is part of the bundle too: a record read from outside it is a
    # provenance the workspace does not carry.
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    record_path = root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    outside = tmp_path / "outside-freeze-record.json"
    record_path.rename(outside)
    record_path.symlink_to(outside)

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "outside the published bundle" in result.issues[0].message
    assert result.data["repairs_available"] == []


@pytest.mark.parametrize("what", ["directory", "record", "artifact"])
def test_validate_refuses_a_frozen_path_whose_symlink_cannot_be_read(tmp_path, monkeypatch, what):
    # The kernel follows such a link on macOS, so everything it leads to verifies.
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    path = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    if what == "record":
        path = path / frozen_bundle.FREEZE_RECORD_NAME
    elif what == "artifact":
        digest = record["content_hashes"]["assessment_plan"]
        path = path / frozen_bundle.published_object_name(path, "assessment_plan", digest)
    path.rename(tmp_path / "outside")
    path.symlink_to(tmp_path / "outside")
    readlink = os.readlink

    def refuse(link, *args, **kwargs):
        if os.path.basename(os.fspath(link)) == path.name and os.path.islink(link):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(link))
        return readlink(link, *args, **kwargs)

    monkeypatch.setattr(os, "readlink", refuse)

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "cannot be read" in result.issues[0].message
    assert result.data["repairs_available"] == []


def test_validate_refuses_a_freeze_record_that_leaves_the_bundle_behind_a_loop(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    record_path = root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    record_path.rename(tmp_path / "outside-record.json")
    _workbench_fixtures.link_through_a_loop(record_path, str(tmp_path / "outside-record.json"))

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "outside the published bundle" in result.issues[0].message


@pytest.mark.parametrize(
    "token", ["NaN", "Infinity", "-Infinity"], ids=["nan", "infinity", "-infinity"]
)
def test_validate_refuses_a_freeze_record_that_is_not_a_plain_json_tree(tmp_path, token):
    # `freeze_operation.detail` is schema-open and `json.loads` accepts the bare `NaN`/`Infinity`
    # tokens no strict reader takes, so a hand-written record clears both the parse and the schema.
    # It must not be adopted: `plan_freeze_service._freeze_data` deep-copies this record into a
    # `Result.data`, and `repair_workspace` writes its `freeze_operation` into the manifest and the
    # audit log -- where the audit reader would afterwards declare the log corrupt, over a
    # workspace the repair itself broke.
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    record_path = root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["freeze_operation"]["detail"]["extra"] = f"@@{token}@@"
    record_path.write_text(
        json.dumps(record, indent=2).replace(f'"@@{token}@@"', token), encoding="utf-8"
    )
    # The record really does still parse and really does carry the non-strict value.
    assert json.loads(record_path.read_text(encoding="utf-8"))

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "not a plain JSON tree" in result.issues[0].message
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []
    assert json.dumps(result.to_json(), allow_nan=False)


def test_repair_never_adopts_a_freeze_record_that_is_not_a_plain_json_tree(tmp_path):
    # Fail closed, never adopted, no repair offered -- the shape the surrounding refusals use.
    root = _workbench_fixtures.make_bare_workspace(tmp_path / "ws", actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    record_path = root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["freeze_operation"]["detail"]["extra"] = "@@NaN@@"
    record_path.write_text(
        json.dumps(record, indent=2).replace('"@@NaN@@"', "NaN"), encoding="utf-8"
    )
    log_before = (root / audit.AUDIT_LOG_RELATIVE_PATH).read_bytes()

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"
    assert (root / audit.AUDIT_LOG_RELATIVE_PATH).read_bytes() == log_before
    assert json.dumps(result.to_json(), allow_nan=False)


def test_the_frozen_bundle_guard_matches_the_guard_tracked_objects_already_had(tmp_path):
    # One rule for "this content resolved out of the workspace", whichever door it came through.
    escaped = _workbench_fixtures.make_bare_workspace(
        tmp_path / "tracked", actor=ACTOR, status="reviewed"
    )
    manifest = _workbench_fixtures.read_manifest(escaped)
    (tmp_path / "elsewhere").mkdir()
    (escaped / "generated").rmdir()
    (escaped / "generated").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    manifest["objects"]["assessment_plan"] = "generated/assessment_plan.json"
    _write_manifest(escaped, manifest)

    assert _codes(validate_workspace(escaped)) == ["workspace-path-escape"]


# --------------------------------------------------------------------------
# Deeply nested content: unparseable, not an escaping `RecursionError`
# --------------------------------------------------------------------------


def test_a_manifest_nested_past_the_recursion_limit_is_a_workbench_error(tmp_path):
    # `yaml.safe_load` raises `RecursionError` -- not a `YAMLError` -- for input nested past the
    # interpreter's limit, so this used to escape every service boundary uncaught: the CLI would
    # report exit 3 ("a genuine programming bug") for untrusted workspace content.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    depth = sys.getrecursionlimit() * 3
    (root / WORKSPACE_MANIFEST_NAME).write_text("[" * depth + "]" * depth, encoding="utf-8")

    with pytest.raises(WorkbenchError) as raised:
        _load_layout(root)
    assert raised.value.issue.code == "workspace-manifest-invalid"
    assert _codes(validate_workspace(root)) == ["workspace-manifest-invalid"]


def test_a_published_object_nested_past_the_recursion_limit_is_reported_not_raised(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    record = _publish_frozen_bundle(root)
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    published = frozen / frozen_bundle.published_object_name(
        frozen, "evidence_request", record["content_hashes"]["evidence_request"]
    )
    depth = sys.getrecursionlimit() * 3
    published.write_text("[" * depth + "]" * depth, encoding="utf-8")

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert result.data["repairs_available"] == []
    assert _codes(repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)) == [
        "frozen-bundle-invalid"
    ]


def test_a_freeze_record_nested_past_the_recursion_limit_is_reported_not_raised(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root)
    depth = sys.getrecursionlimit() * 3
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME).write_text(
        "[" * depth + "]" * depth, encoding="utf-8"
    )

    assert _codes(validate_workspace(root)) == ["frozen-bundle-invalid"]


#: From what every stage accepts to past the nesting limit, as in `test_audit.py`.
_NESTING_SWEEP = range(MAX_NESTING_DEPTH - 20, MAX_NESTING_DEPTH + 10)

#: The deepest `detail` a record may hold: the record, the operation and the leaf are a level each.
_DEEPEST_DETAIL = MAX_NESTING_DEPTH - 3


def _write_freeze_record_with_deep_detail(root: Path, record: dict, depth: int, leaf: str) -> None:
    """Rewrite the published freeze record with a `freeze_operation.detail` nested `depth` deep.

    `record` is the *pristine* published record (re-reading the file would mean parsing back the
    deep one a previous call wrote). The deep part is spliced in as text, so building the fixture
    never recurses into `json.dumps` at a depth the encoder itself would refuse.
    """
    record = copy.deepcopy(record)
    record["freeze_operation"]["detail"] = "@@DEEP@@"
    deep = '{"c": ' * depth + leaf + "}" * depth
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME).write_text(
        json.dumps(record).replace('"@@DEEP@@"', deep), encoding="utf-8"
    )


def _validator_out_of_stack(*args, **kwargs):
    """`schema.validate_data` for a caller that left it too little stack to reach the bottom."""
    raise RecursionError("maximum recursion depth exceeded")


def test_the_freeze_record_json_tree_is_checked_before_the_schema_validator_recurses(
    tmp_path, monkeypatch
):
    # An ordering test, not a second copy of the guard above. The validator can run out of stack,
    # and a guard placed *after* it then never runs. As in `test_audit.py`, depth alone no longer
    # shows the order, so the validator gives out on every record of the sweep. Every one carries a
    # `NaN`, so with the guard running first there are only two possible answers: past the nesting
    # limit the parser refused the record, and up to it the guard named the `NaN`. "Nested too
    # deeply" is the *validator's* answer, reachable only if the guard has been moved back behind
    # it.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    pristine = _publish_frozen_bundle(root)
    messages = set()
    deepest_refused_as_non_json = None

    # Swept against the reader itself rather than `validate_workspace`, so 30 depths cost one
    # freeze-record read each instead of one whole workspace diagnosis each; the service-level
    # answer is asserted once below, at the deepest depth the sweep found.
    for depth in _NESTING_SWEEP:
        _write_freeze_record_with_deep_detail(root, pristine, depth, '{"n": NaN}')
        with monkeypatch.context() as patch:
            patch.setattr(schema, "validate_data", _validator_out_of_stack)
            record, issues = frozen_bundle._frozen_bundle_record(root)
        assert record is None, depth
        assert [issue.code for issue in issues] == ["frozen-bundle-invalid"], depth
        if depth > _DEEPEST_DETAIL:
            assert "not parseable JSON" in issues[0].message, depth
            messages.add("unparseable")
            continue
        assert "not a plain JSON tree" in issues[0].message, depth
        messages.add("refused-as-non-json")
        deepest_refused_as_non_json = depth

    # Both ends really were exercised.
    assert messages == {"unparseable", "refused-as-non-json"}

    # ...and the deepest record the guard did catch is refused by the service too, with the bundle
    # neither reported present nor offered as a repair.
    _write_freeze_record_with_deep_detail(root, pristine, deepest_refused_as_non_json, '{"n": NaN}')
    result = validate_workspace(root)
    assert _codes(result) == ["frozen-bundle-invalid"]
    assert result.data["frozen_bundle_present"] is False
    assert result.data["repairs_available"] == []
    assert json.dumps(result.to_json(), allow_nan=False)


def test_a_freeze_record_never_lets_a_recursion_error_escape_at_any_depth(tmp_path):
    # The companion to the ordering test above, with a *plain* deep record: up to the nesting
    # limit it is read, and refused for the `detail` this test replaced; past it it is not
    # parseable. Never raised across the service boundary, and at the same depth on every Python
    # version.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    pristine = _publish_frozen_bundle(root)

    for depth in _NESTING_SWEEP:
        _write_freeze_record_with_deep_detail(root, pristine, depth, '{"n": 1}')
        record, issues = frozen_bundle._frozen_bundle_record(root)
        assert record is None, depth
        assert [issue.code for issue in issues] == ["frozen-bundle-invalid"], depth
        unparseable = "not parseable JSON" in issues[0].message
        assert unparseable == (depth > _DEEPEST_DETAIL), depth


def test_an_audit_line_nested_past_the_recursion_limit_is_reported_not_raised(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    depth = sys.getrecursionlimit() * 3
    log = audit.audit_log_path(root)
    log.write_text(
        log.read_text(encoding="utf-8") + "[" * depth + "]" * depth + "\n", encoding="utf-8"
    )

    result = audit.read_audit_log(root)

    assert not result.ok
    assert _codes(result) == ["audit-entry-unparseable"]


@pytest.mark.parametrize(
    "hashes",
    list(_UNDER_COVERING_HASH_SETS.values()),
    ids=list(_UNDER_COVERING_HASH_SETS),
)
def test_repair_refuses_to_adopt_a_bundle_that_does_not_cover_the_whole_plan(tmp_path, hashes):
    # The finding this pins: a `frozen/` publishing nothing at all used to be adopted, committing
    # the *terminal* `frozen` status under a freeze record nobody wrote -- after which every
    # workbench operation refuses the workspace under `workspace-frozen` and `freeze_plan` can only
    # answer `freeze-conflict`. Unrecoverable, from an `exit 0` repair.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    _publish_frozen_bundle(root, content_hashes=hashes)

    result = repair_workspace(root, actor=REPAIR_ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert _workbench_fixtures.read_manifest(root)["status"] == "reviewed"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{not json", id="unparseable"),
        pytest.param('{"freeze_id": "f-1"}', id="schema-invalid"),
    ],
)
def test_validate_reports_an_unusable_freeze_record(tmp_path, text):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    frozen = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    frozen.mkdir()
    (frozen / frozen_bundle.FREEZE_RECORD_NAME).write_text(text, encoding="utf-8")

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]


def test_validate_reports_a_published_bundle_with_no_freeze_record(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    (root / frozen_bundle.FROZEN_DIRECTORY_NAME).mkdir()

    result = validate_workspace(root)

    assert _codes(result) == ["frozen-bundle-invalid"]


@pytest.mark.parametrize("status", ["reviewed", "frozen"])
def test_validate_writes_absolutely_nothing(tmp_path, status):
    # The plan's central Task 8 assertion: validation reports, never fixes. Content *and* mtime are
    # compared, because an idempotent rewrite would leave the content identical.
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status=status, audited=False
    )
    _publish_frozen_bundle(root)

    manifest_before = _manifest_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns
    log_before = _log_bytes(root)
    tree_before = sorted(str(p.relative_to(root)) for p in root.rglob("*"))

    validate_workspace(root)

    assert _manifest_bytes(root) == manifest_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before
    assert _log_bytes(root) == log_before
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*")) == tree_before
    # Not even a lock file: validation takes no lock, precisely so it stays write-free.
    assert not workspace_lock_path(root).exists()


def test_validate_ignores_a_lock_file_another_process_is_holding(tmp_path, monkeypatch):
    # `.workspace.lock` is transient runtime state, never workspace content: a diagnosis run while
    # another process holds the lock must report the same thing it would report otherwise, and must
    # neither wait for the lock nor treat it as an inconsistency.
    root, operation = _unaudited(tmp_path, monkeypatch)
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

    result = validate_workspace(root)

    assert _codes(result) == ["unaudited-prior-operation"]
    assert result.data["repairs_available"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert operation["operation_id"] in result.issues[0].message
    # The lock is left exactly as found -- validation neither takes nor releases one.
    assert workspace_lock_path(root).exists()


def test_validate_converts_a_load_failure_into_a_failed_result(tmp_path):
    result = validate_workspace(tmp_path / "nowhere")

    assert _codes(result) == ["workspace-not-found"]
