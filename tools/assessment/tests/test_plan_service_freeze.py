"""`freeze_plan`: the published bundle, its refusals, and a failure before or after the rename."""

from __future__ import annotations

import copy
import inspect
import json
import shutil
from pathlib import Path
from typing import Optional

import pytest

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._plan_workspace import (
    ACTOR,
    DETECTED_AT,
    _audit_lines,
    _codes,
    _freeze_record,
    _frozen_dir,
    _frozen_state,
    _manifest,
    _manifest_bytes,
    _record_path,
    _repoint_object_out_of_band,
    _stored,
    _tree_state,
)
from tools.assessment.workbench import (
    audit,
    commit,
    frozen_bundle,
    lock,
    plan_freeze_service,
    storage,
    workspace,
    workspace_repair,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError
from tools.assessment.workbench.intake_service import import_profile, import_reference_material
from tools.assessment.workbench.plan_service import (
    GENERATED_ARTIFACT_NAMES,
    REVIEW_RECORD_OBJECT_NAME,
    build_plan,
    get_plan_review_view,
    review_plan,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

# --------------------------------------------------------------------------
# freeze_plan: scaffolding
# --------------------------------------------------------------------------


def _staging_directories(root: Path) -> list[str]:
    """Any leftover freeze staging directory -- there must never be one after a completed call."""
    return sorted(
        entry.name
        for entry in root.iterdir()
        if entry.is_dir() and entry.name.startswith(plan_freeze_service._FROZEN_STAGING_PREFIX)
    )


def _set_status_out_of_band(root: Path, status: str) -> None:
    """Move `status` by a direct manifest write, bypassing the commit protocol entirely.

    Used only to construct states the service itself would never produce, so that a *single*
    refusal can be tested in isolation rather than masked by an earlier one.
    """
    manifest = _manifest(root)
    manifest["status"] = status
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)


# --------------------------------------------------------------------------
# freeze_plan: the successful publication
# --------------------------------------------------------------------------


def test_freeze_publishes_the_complete_bundle_and_commits_it(reviewed_raw):
    root = reviewed_raw()
    reviewed_hashes = storage.read_content_addressed_object(_record_path(root))["content_hashes"]

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["idempotent"] is False
    assert result.data["workspace"]["status"] == "frozen"
    assert _manifest(root)["status"] == "frozen"

    record = _freeze_record(root)
    assert record == result.data["freeze"]
    assert record["actor"] == ACTOR
    assert record["freeze_id"].startswith(plan_freeze_service.FREEZE_ID_PREFIX)
    assert record["content_hashes"] == reviewed_hashes
    assert set(record["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)


def test_the_published_bundle_holds_the_six_artifacts_and_its_own_record_and_nothing_else(
    reviewed_raw,
):
    root = reviewed_raw()

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    published = sorted(entry.name for entry in _frozen_dir(root).iterdir())
    assert len(published) == 7
    assert frozen_bundle.FREEZE_RECORD_NAME in published
    # The transient lock file is runtime state, never workspace content: it is held for the whole
    # freeze and must still not be published.
    assert lock.WORKSPACE_LOCK_NAME not in published

    record = _freeze_record(root)
    for name in GENERATED_ARTIFACT_NAMES:
        entry = record["content_hashes"][name]
        matches = [p for p in published if p.startswith(f"{name}-{entry[len('sha256:') :]}.")]
        assert matches == [f"{name}-{entry[len('sha256:') :]}.json"], name
        # The published copy is the generated one, verified against its own content address.
        assert storage.read_content_addressed_object(_frozen_dir(root) / matches[0]) == _stored(
            root, name
        )


def test_the_freeze_record_is_schema_valid_and_its_bindings_agree_with_the_embedded_operation(
    reviewed_raw,
):
    # The exact agreements Task 8's `repair_workspace` refuses to adopt a bundle without.
    root = reviewed_raw()

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    record = _freeze_record(root)
    assert schema.validate_data(
        record, frozen_bundle.FREEZE_RECORD_SCHEMA_NAME, source_label="<published>"
    ).ok

    operation = record["freeze_operation"]
    assert operation["operation_type"] == frozen_bundle.FREEZE_OPERATION_TYPE == "plan-frozen"
    assert operation["actor"] == record["actor"]
    assert operation["occurred_at"] == record["frozen_at"]
    assert operation["detail"]["profile_id"] == record["profile_id"]
    assert operation["detail"]["review_id"] == record["review_id"]
    assert operation["detail"]["freeze_id"] == record["freeze_id"]
    assert operation["detail"]["content_hashes"] == record["content_hashes"]
    # The pin for `frozen_bundle.py`'s restatement of that key set: `frozen_bundle` cannot import
    # `plan_freeze_service` (the import would close a cycle), so it restates which bindings a freeze
    # states twice, and `_freeze_record_disagreements` refuses to adopt a record where the two
    # statements differ. A binding added here without following it there would silently stop being
    # checked on recovery.
    assert set(operation["detail"]) == set(frozen_bundle.FREEZE_OPERATION_DETAIL_BINDINGS)
    for field in frozen_bundle.FREEZE_OPERATION_DETAIL_BINDINGS:
        assert operation["detail"][field] == record[field], field


def test_the_committed_operation_is_the_one_published_before_the_rename(reviewed_raw, monkeypatch):
    # Prepared once, embedded before publication, committed verbatim afterwards -- and the audit
    # entry is that same record renamed. One instant, one id, one actor, three places.
    root = reviewed_raw()
    prepared: list[dict] = []
    committed: list[dict] = []
    real_prepare = commit.prepare_operation
    real_commit = commit.commit_workspace_change

    def _prepare_spy(**kwargs):
        operation = real_prepare(**kwargs)
        prepared.append(dict(operation))
        return operation

    def _commit_spy(commit_root, **kwargs):
        committed.append(dict(kwargs))
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "prepare_operation", _prepare_spy)
    monkeypatch.setattr(commit, "commit_workspace_change", _commit_spy)

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    assert len(prepared) == 1, "the freeze operation must be minted exactly once"
    assert len(committed) == 1
    assert committed[0]["prepared_operation"] == prepared[0]
    assert committed[0]["updated_status"] == "frozen"
    assert committed[0].get("operation_type") is None

    assert _freeze_record(root)["freeze_operation"] == prepared[0]
    assert _manifest(root)["last_operation"] == prepared[0]
    assert json.loads(_audit_lines(root)[-1]) == {
        "event_id": prepared[0]["operation_id"],
        "event_type": "plan-frozen",
        "occurred_at": prepared[0]["occurred_at"],
        "actor": prepared[0]["actor"],
        "detail": prepared[0]["detail"],
    }


def test_one_atomic_rename_publishes_a_bundle_that_already_carries_its_freeze_record(
    reviewed_raw, monkeypatch
):
    # The round-4 finding, asserted at the only instant that can prove it: what the *staging*
    # directory holds when the single rename is about to run. A freeze record written after the
    # rename would leave a published bundle with no provenance at all, which is the one state
    # `repair_workspace` cannot recover from.
    root = reviewed_raw()
    staged: list[list[str]] = []
    staged_records: list[dict] = []
    frozen_existed: list[bool] = []
    real_rename = plan_freeze_service._rename_frozen_bundle

    def _rename_spy(staging, target):
        staged.append(sorted(entry.name for entry in Path(staging).iterdir()))
        staged_records.append(
            json.loads(
                (Path(staging) / frozen_bundle.FREEZE_RECORD_NAME).read_text(encoding="utf-8")
            )
        )
        frozen_existed.append(Path(target).exists())
        return real_rename(staging, target)

    monkeypatch.setattr(plan_freeze_service, "_rename_frozen_bundle", _rename_spy)

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    assert len(staged) == 1, "the bundle must be published by exactly one rename"
    assert len(staged[0]) == 7
    assert frozen_bundle.FREEZE_RECORD_NAME in staged[0]
    assert staged_records[0]["freeze_operation"]["operation_type"] == "plan-frozen"
    assert staged_records[0] == _freeze_record(root)
    # `init_workspace` never creates `frozen/`; that absence is what makes a single rename possible.
    assert frozen_existed == [False]
    assert _staging_directories(root) == []


def test_freeze_result_is_a_plain_json_tree(reviewed_raw):
    root = reviewed_raw()

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()
    for name in GENERATED_ARTIFACT_NAMES:
        entry = result.data["frozen_bundle"]["artifacts"][name]
        assert entry["object"] == name
        assert entry["path"].startswith(frozen_bundle.FROZEN_DIRECTORY_NAME + "/")
        assert (root / entry["path"]).exists()


def test_a_materialized_bundle_freezes_too(reviewed_materialized, materialized_profile):
    root = reviewed_materialized()

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert _freeze_record(root)["profile_id"] == materialized_profile["profile_id"]


# --------------------------------------------------------------------------
# freeze_plan: the state machine checks `status == "frozen"` FIRST
# --------------------------------------------------------------------------


def test_refreezing_an_unchanged_frozen_workspace_is_an_idempotent_success(
    reviewed_raw, monkeypatch
):
    root = reviewed_raw()
    first = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    assert first.ok, first.to_json()
    manifest_before = _manifest_bytes(root)
    frozen_before = _frozen_state(root)
    lines_before = len(_audit_lines(root))
    calls: list[dict] = []
    monkeypatch.setattr(
        commit, "commit_workspace_change", lambda *a, **k: calls.append(k) or Result.success({})
    )

    second = plan_freeze_service.freeze_plan(root, actor="assessor-2", confirmed=True)

    assert second.ok, second.to_json()
    assert second.data["idempotent"] is True
    # The same record, by the *original* assessor -- a re-freeze re-affirms, it does not re-record.
    assert second.data["freeze"] == first.data["freeze"]
    assert second.data["freeze"]["actor"] == ACTOR
    assert calls == [], "an idempotent re-freeze must not commit"
    assert len(_audit_lines(root)) == lines_before
    assert _manifest_bytes(root) == manifest_before
    assert _frozen_state(root) == frozen_before
    assert _staging_directories(root) == []


def test_the_frozen_branch_is_reached_before_the_confirmation_and_status_checks(reviewed_raw):
    # The round-2 finding, asserted directly. A frozen workspace's status is `frozen`, never
    # `reviewed`, and an unconfirmed call carries no confirmation -- so under any ordering that
    # tested `confirmed`/`status == "reviewed"` first, this call would answer
    # `confirmation-required` or `plan-not-reviewed` and the idempotent branch would be
    # unreachable. It answers neither.
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=False)

    assert result.ok, result.to_json()
    assert result.data["idempotent"] is True
    assert _codes(result) == []


def test_a_frozen_workspace_whose_content_drifted_is_an_explicit_conflict(reviewed_raw):
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    published = _freeze_record(root)
    # A different-but-self-consistent projection, tracked out of band: the workspace's current
    # content is no longer what was published, while `frozen/` still holds the real bundle.
    wrong = copy.deepcopy(_stored(root, "evidence_request"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "evidence_request", wrong)
    frozen_before = _frozen_state(root)
    manifest_before = _manifest_bytes(root)
    lines_before = len(_audit_lines(root))

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["freeze-conflict"]
    assert "evidence_request" in result.issues[0].message
    # It still describes the bundle it is in conflict with.
    assert result.data["freeze"] == published
    assert result.data["idempotent"] is False
    # And it changed nothing: the published bundle is the plan of record.
    assert _frozen_state(root) == frozen_before
    assert _manifest_bytes(root) == manifest_before
    assert len(_audit_lines(root)) == lines_before
    assert _staging_directories(root) == []


def test_a_frozen_workspace_with_no_published_bundle_is_reported_not_republished(reviewed_raw):
    root = reviewed_raw()
    _set_status_out_of_band(root, "frozen")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-missing"]
    assert not _frozen_dir(root).exists()


def test_a_frozen_workspace_whose_published_record_is_not_self_consistent_is_refused(reviewed_raw):
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    record = _freeze_record(root)
    record["freeze_operation"]["actor"] = "somebody-else"
    (_frozen_dir(root) / frozen_bundle.FREEZE_RECORD_NAME).write_text(
        json.dumps(record), encoding="utf-8"
    )

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]


def test_a_frozen_workspace_whose_generated_bundle_is_gone_is_a_conflict_not_plan_not_built(
    reviewed_raw,
):
    # The frozen branch is decided before the *current* bundle is read, not merely before
    # `confirmed`/`status == "reviewed"`. `_inspect_plan` raises `plan-not-built` for a workspace
    # tracking no generated objects, so inspecting first would answer a frozen workspace with a
    # not-yet-built diagnosis -- exactly the unreachable-branch defect the frozen-first ordering
    # exists to prevent, one step earlier than the ordering test that pins `_freeze_preconditions`.
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    frozen_before = _frozen_state(root)
    manifest = _manifest(root)
    for name in GENERATED_ARTIFACT_NAMES:
        manifest["objects"].pop(name)
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["freeze-conflict"]
    assert "plan-not-built" in result.issues[0].message
    # It still describes the published bundle it can no longer be compared with, and changed
    # nothing: `frozen/` is the plan of record.
    assert result.data["idempotent"] is False
    assert _frozen_state(root) == frozen_before


def test_a_frozen_workspace_whose_generated_bundle_was_tampered_with_is_a_conflict(reviewed_raw):
    # The same ordering, reached through the other raising diagnosis: an artifact edited in place
    # no longer hashes to its own filename, and `_inspect_plan` raises `content-hash-mismatch`.
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    frozen_before = _frozen_state(root)
    layout = workspace._load_layout(root)
    layout.path_for("operator_test_sheet").write_text('{"tampered": true}', encoding="utf-8")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["freeze-conflict"]
    assert "content-hash-mismatch" in result.issues[0].message
    assert _frozen_state(root) == frozen_before


# --------------------------------------------------------------------------
# freeze_plan: only then -- confirmed, reviewed, and still matching
# --------------------------------------------------------------------------


def test_an_unconfirmed_freeze_of_a_freezable_bundle_changes_nothing(reviewed_raw):
    root = reviewed_raw()
    tree_before = _tree_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=False)

    assert _codes(result) == ["confirmation-required"]
    assert "`xavet plan freeze --actor NAME --confirm`" in result.issues[0].message
    # It still shows what *would* be published.
    assert set(result.data["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)
    assert result.data["status"] == "reviewed"
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before
    assert _staging_directories(root) == []


@pytest.mark.parametrize("confirmed", ["yes", 1, [1], {"confirmed": True}])
def test_a_truthy_non_boolean_confirmation_does_not_freeze(reviewed_raw, confirmed):
    root = reviewed_raw()
    tree_before = _tree_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=confirmed)

    assert _codes(result) == ["confirmation-required"]
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before


def test_a_built_but_never_reviewed_bundle_cannot_be_frozen(built_raw):
    root = built_raw()
    tree_before = _tree_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["plan-not-reviewed"]
    assert "`xavet plan review --actor NAME --confirm`" in result.issues[0].message
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before


def test_the_bundles_own_problems_are_reported_before_the_missing_confirmation(built_raw):
    # A caller who did not confirm an unfreezable bundle is told what is wrong with it, not that
    # they forgot a flag -- the same ordering `review_plan` uses for its own refusals.
    root = built_raw()

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=False)

    assert _codes(result) == ["plan-not-reviewed"]


def test_the_refusals_of_a_freeze_come_in_one_fixed_order(reviewed_raw):
    # Everything is wrong at once, and is put right one thing at a time: each step shows that its
    # refusal stands in front of all the later ones. The call is never confirmed.
    root = reviewed_raw()
    good = _manifest(root)["objects"]
    review = storage.read_content_addressed_object(_record_path(root))
    log = audit.audit_log_path(root)
    logged = log.read_bytes()

    wrong = copy.deepcopy(_stored(root, "control_point_list"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "control_point_list", wrong)
    _workbench_fixtures.publish_frozen_bundle(root)
    log.write_bytes(b"".join(logged.splitlines(keepends=True)[:-1]))
    _set_status_out_of_band(root, "plan-generated")
    _track_out_of_band(root, REVIEW_RECORD_OBJECT_NAME, None)

    def refused(code):
        result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=False)
        assert _codes(result) == [code]
        # Each of them shows what would have been published.
        assert result.data is not None
        assert set(result.data["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)

    def track_review(record):
        path = storage.write_content_addressed_object(root / "reviews", "review-edited", record)
        _track_out_of_band(root, REVIEW_RECORD_OBJECT_NAME, str(path.relative_to(root)))

    refused("projection-mismatch")
    _track_out_of_band(root, "control_point_list", good["control_point_list"])
    refused("stale-frozen-status")
    shutil.rmtree(_frozen_dir(root))
    refused("unaudited-prior-operation")
    log.write_bytes(logged)
    refused("plan-not-reviewed")
    _set_status_out_of_band(root, "reviewed")
    refused("review-not-recorded")
    stale = {**review["content_hashes"], "assessment_plan": "sha256:" + "0" * 64}
    track_review({**review, "content_hashes": stale, "undeclared": True})
    refused("review-record-invalid")
    track_review({**review, "content_hashes": stale})
    refused("stale-review")
    _track_out_of_band(root, REVIEW_RECORD_OBJECT_NAME, good[REVIEW_RECORD_OBJECT_NAME])
    refused("confirmation-required")


def _track_out_of_band(root: Path, name: str, path: Optional[str]) -> None:
    """Track `name` at `path` by a direct manifest write; `None` stops tracking it."""
    manifest = _manifest(root)
    manifest["objects"].pop(name, None)
    if path is not None:
        manifest["objects"][name] = path
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)


def test_a_rebuild_after_a_review_is_refused_on_the_status_check(reviewed_materialized):
    # `build_plan` does not clear the `review_record` pointer (Task 14), so a rebuilt workspace
    # still tracks a review -- and is refused anyway, because the rebuild moved `status` back.
    root = reviewed_materialized()
    assert build_plan(root, actor=ACTOR, detected_at="2026-07-31T12:00:00Z").ok
    assert REVIEW_RECORD_OBJECT_NAME in _manifest(root)["objects"]

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["plan-not-reviewed"]
    assert not _frozen_dir(root).exists()


def test_a_review_of_different_content_is_refused_as_a_stale_review(reviewed_materialized):
    # The *second*, independent refusal of the same rebuilt workspace: with the status forced back
    # to `reviewed` out of band, the hash comparison against the recorded review still catches it.
    root = reviewed_materialized()
    reviewed = storage.read_content_addressed_object(_record_path(root))
    assert build_plan(root, actor=ACTOR, detected_at="2026-07-31T12:00:00Z").ok
    _set_status_out_of_band(root, "reviewed")
    assert storage.read_content_addressed_object(_record_path(root)) == reviewed
    tree_before = _tree_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["stale-review"]
    assert reviewed["review_id"] in result.issues[0].message
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before


def test_a_reviewed_workspace_that_tracks_no_review_record_is_refused(built_raw):
    root = built_raw()
    _set_status_out_of_band(root, "reviewed")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["review-not-recorded"]
    assert not _frozen_dir(root).exists()


def test_a_tampered_projection_blocks_the_freeze_before_anything_is_published(reviewed_raw):
    root = reviewed_raw()
    wrong = copy.deepcopy(_stored(root, "control_point_list"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "control_point_list", wrong)
    tree_before = _tree_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["projection-mismatch"]
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before


def test_an_edited_in_place_artifact_blocks_the_freeze(reviewed_raw):
    root = reviewed_raw()
    path = root / _manifest(root)["objects"]["reference_input_payload"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"] = []
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["content-hash-mismatch"]
    assert not _frozen_dir(root).exists()


def test_freeze_before_build_plan_has_run_reports_plan_not_built(raw_workspace):
    root = raw_workspace()

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["plan-not-built"]
    assert not _frozen_dir(root).exists()


def test_freeze_never_publishes_over_an_interrupted_earlier_freeze(reviewed_raw, monkeypatch):
    # Publishing over the state a crashed freeze left would destroy the very provenance
    # `repair_workspace` recovers from -- so it is refused, under validation's own issue code.
    root = reviewed_raw()
    monkeypatch.setattr(
        commit,
        "commit_workspace_change",
        lambda *a, **k: (_ for _ in ()).throw(_workbench_fixtures.SimulatedCrash("no commit")),
    )
    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    monkeypatch.undo()
    frozen_before = _frozen_state(root)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["stale-frozen-status"]
    assert _frozen_state(root) == frozen_before
    assert _staging_directories(root) == []


def _interrupted_freeze(root: Path, monkeypatch) -> None:
    """Leave `root` in the one state the whole freeze protocol is designed around: the bundle
    renamed into `frozen/`, the commit that records it never run.

    `status` is therefore still `reviewed`, which is exactly why no mutating service may decide on
    the status alone -- the workspace's plan of record is already published.
    """
    monkeypatch.setattr(
        commit,
        "commit_workspace_change",
        lambda *a, **k: (_ for _ in ()).throw(_workbench_fixtures.SimulatedCrash("no commit")),
    )
    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    monkeypatch.undo()
    assert _frozen_dir(root).is_dir()
    assert _manifest(root)["status"] == "reviewed"


def test_build_plan_refuses_a_workspace_whose_freeze_published_but_never_committed(
    reviewed_raw, monkeypatch
):
    # The status alone does not close the workspace: an interrupted freeze leaves `reviewed` behind
    # a published bundle, and rebuilding over it would move the workspace away from the content its
    # published plan of record was frozen from -- undetectably, since a later repair adopts the
    # freeze record's provenance verbatim.
    root = reviewed_raw()
    _interrupted_freeze(root, monkeypatch)
    tree_before = _tree_state(root)

    result = build_plan(root, actor=ACTOR, detected_at="2026-07-30T11:00:00Z")

    assert _codes(result) == ["stale-frozen-status"]
    assert "`xavet workspace repair --confirm`" in result.issues[0].message
    assert _tree_state(root) == tree_before


def test_review_plan_refuses_a_workspace_whose_freeze_published_but_never_committed(
    reviewed_raw, monkeypatch
):
    root = reviewed_raw()
    _interrupted_freeze(root, monkeypatch)
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["stale-frozen-status"]
    assert _tree_state(root) == tree_before


def test_a_workspace_left_by_an_interrupted_freeze_validates_repairs_and_then_still_agrees(
    reviewed_raw, monkeypatch
):
    # The whole recovery protocol end to end: every mutating service is refused, `repair_workspace`
    # is the way out, and what it adopts is the *published* bundle's own provenance -- so the plan
    # of record and the profile/reference material it is bound to cannot have moved in between.
    root = reviewed_raw()
    _interrupted_freeze(root, monkeypatch)
    published = _freeze_record(root)

    assert _codes(workspace.validate_workspace(root)) == ["stale-frozen-status"]
    repaired = workspace_repair.repair_workspace(root, actor=ACTOR, confirmed=True)

    assert repaired.ok, repaired.to_json()
    assert workspace.validate_workspace(root).ok
    assert _manifest(root)["status"] == "frozen"
    # And the freeze is now idempotent against the very record that was published.
    again = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    assert again.ok, again.to_json()
    assert again.data["idempotent"] is True
    assert again.data["freeze"] == published


# --------------------------------------------------------------------------
# freeze_plan: a failure before the rename publishes nothing at all
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        OSError("simulated publish failure"),
        # What `storage` raises for a full disk while the bundle is staged.
        WorkbenchError(code="object-unwritable", message="simulated publish failure"),
    ],
    ids=["OSError", "WorkbenchError"],
)
def test_a_failure_before_the_rename_leaves_no_frozen_directory(reviewed_raw, monkeypatch, failure):
    root = reviewed_raw()
    tree_before = _tree_state(root)

    def _fail(staging, target):
        assert Path(staging).exists(), "the bundle must have been fully staged first"
        raise failure

    monkeypatch.setattr(plan_freeze_service, "_rename_frozen_bundle", _fail)

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-publish-failed"]
    assert result.data is not None
    # Not a partial `frozen/`: none at all.
    assert not _frozen_dir(root).exists()
    assert _staging_directories(root) == []
    assert _tree_state(root) == tree_before
    assert _manifest(root)["status"] == "reviewed"


def test_an_invalid_freeze_record_is_refused_before_anything_is_published(
    reviewed_raw, monkeypatch
):
    root = reviewed_raw()
    tree_before = _tree_state(root)
    real = commit.prepare_operation
    monkeypatch.setattr(
        commit, "prepare_operation", lambda **kwargs: {**real(**kwargs), "undeclared": 1}
    )

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["freeze-record-invalid"]
    assert "undeclared" in result.issues[0].message
    assert result.data is not None
    assert result.data["status"] == "reviewed"
    assert not _frozen_dir(root).exists()
    assert _tree_state(root) == tree_before


def test_a_freeze_refused_at_its_commit_reports_the_bundle_it_published(reviewed_raw, monkeypatch):
    # The two late refusals carry different data: before the rename, what would have been
    # published; after it, what was.
    root = reviewed_raw()

    def _fail(staging, target):
        raise OSError("simulated publish failure")

    with monkeypatch.context() as patch:
        patch.setattr(plan_freeze_service, "_rename_frozen_bundle", _fail)
        unpublished = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    assert _codes(unpublished) == ["frozen-publish-failed"]
    assert unpublished.data is not None
    assert unpublished.data["status"] == "reviewed"
    assert set(unpublished.data["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)

    refusal = Issue(code="workspace-manifest-unwritable", message="no space left on device")
    monkeypatch.setattr(
        commit, "commit_workspace_change", lambda *args, **kwargs: Result.failure(refusal)
    )
    uncommitted = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(uncommitted) == ["workspace-manifest-unwritable"]
    assert uncommitted.data is not None
    assert uncommitted.data["freeze"] == _freeze_record(root)
    assert uncommitted.data["idempotent"] is False


def test_a_bundle_that_does_not_verify_after_its_rename_is_never_committed(
    reviewed_raw, monkeypatch
):
    root = reviewed_raw()
    real = plan_freeze_service._rename_frozen_bundle

    def _damage(staging, target):
        (path,) = Path(staging).glob("evidence_request-*")
        path.write_text("{}", encoding="utf-8")
        real(staging, target)

    monkeypatch.setattr(plan_freeze_service, "_rename_frozen_bundle", _damage)
    monkeypatch.setattr(
        commit,
        "commit_workspace_change",
        lambda *args, **kwargs: pytest.fail("committed a bundle that does not verify"),
    )

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # What is wrong with the bundle, not the text for a bundle that is not there.
    assert "did not complete" not in result.issues[0].message
    assert result.data is not None
    assert result.data["status"] == "reviewed"


def test_a_bundle_that_is_missing_after_its_rename_is_never_committed(reviewed_raw, monkeypatch):
    root = reviewed_raw()
    monkeypatch.setattr(plan_freeze_service, "_rename_frozen_bundle", lambda staging, target: None)
    monkeypatch.setattr(
        commit,
        "commit_workspace_change",
        lambda *args, **kwargs: pytest.fail("committed a bundle that is not there"),
    )

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    assert "did not complete" in result.issues[0].message
    assert _manifest(root)["status"] == "reviewed"


def test_a_hard_crash_before_the_rename_also_leaves_no_frozen_directory(reviewed_raw, monkeypatch):
    root = reviewed_raw()

    def _crash(staging, target):
        raise _workbench_fixtures.SimulatedCrash("simulated crash at the publish point")

    monkeypatch.setattr(plan_freeze_service, "_rename_frozen_bundle", _crash)

    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert not _frozen_dir(root).exists()
    assert _staging_directories(root) == []
    assert _manifest(root)["status"] == "reviewed"
    assert not lock.workspace_lock_path(root).exists()


# --------------------------------------------------------------------------
# freeze_plan: a failure after the rename is recoverable, with the original provenance
# --------------------------------------------------------------------------


def test_a_failure_after_the_rename_is_repaired_from_the_published_provenance(
    reviewed_raw, monkeypatch
):
    root = reviewed_raw()
    monkeypatch.setattr(
        commit,
        "commit_workspace_change",
        lambda *a, **k: (_ for _ in ()).throw(
            _workbench_fixtures.SimulatedCrash("crash between the rename and the commit")
        ),
    )
    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    monkeypatch.undo()

    # Published, but not yet committed -- exactly the state Task 8 exists to finish.
    published = _freeze_record(root)
    assert _manifest(root)["status"] == "reviewed"
    assert _codes(workspace.validate_workspace(root)) == ["stale-frozen-status"]

    repair = workspace_repair.repair_workspace(root, actor="assessor-2", confirmed=True)

    assert repair.ok, repair.to_json()
    assert _manifest(root)["status"] == "frozen"
    operation = published["freeze_operation"]
    assert repair.data["recovered_operation_ids"] == [operation["operation_id"]]

    events = [json.loads(line) for line in _audit_lines(root)]
    freeze_event = next(e for e in events if e["event_id"] == operation["operation_id"])
    # The *original* assessor, instant and detail -- never the repair invoker's.
    assert freeze_event["event_type"] == "plan-frozen"
    assert freeze_event["actor"] == ACTOR
    assert freeze_event["occurred_at"] == operation["occurred_at"]
    assert freeze_event["detail"] == operation["detail"]
    # And the catch-up append precedes the repair's own concluding commit.
    assert events[-1]["event_type"] == "workspace-repaired"
    assert events.index(freeze_event) == len(events) - 2

    assert workspace.validate_workspace(root).ok
    assert (
        plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).data["idempotent"]
        is True
    )


# --------------------------------------------------------------------------
# freeze_plan: after a freeze, everything else refuses
# --------------------------------------------------------------------------


def test_after_a_freeze_every_other_mutating_operation_refuses(
    reviewed_raw, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    tree_before = _tree_state(root)

    assert _codes(import_profile(root, raw_profile, actor=ACTOR)) == ["workspace-frozen"]
    assert _codes(
        import_reference_material(
            root,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            source_manifest_bytes=epb_manifest_bytes,
            source_docs=epb_source_docs,
            actor=ACTOR,
        )
    ) == ["workspace-frozen"]
    assert _codes(build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)) == ["workspace-frozen"]
    assert _codes(review_plan(root, actor=ACTOR, confirmed=True)) == ["workspace-frozen"]

    assert _tree_state(root) == tree_before
    # The read-only view still works: a frozen plan is still readable.
    assert get_plan_review_view(root).ok


# --------------------------------------------------------------------------
# freeze_plan: the workbench's own disciplines
# --------------------------------------------------------------------------


def test_freeze_plan_takes_a_root_and_never_a_caller_held_layout():
    parameters = inspect.signature(plan_freeze_service.freeze_plan).parameters

    assert list(parameters)[0] == "root"
    assert "layout" not in parameters
    assert parameters["actor"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["confirmed"].kind is inspect.Parameter.KEYWORD_ONLY


def test_freeze_plan_acquires_the_lock_before_loading_the_workspace(reviewed_raw, monkeypatch):
    root = reviewed_raw()
    # The worst case for a load-then-lock defect: the content hashes a freeze *publishes* would be
    # read from a manifest another process could replace before the lock was taken.
    order = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    assert order[:2] == ["lock", "load"]


def test_freeze_plan_releases_the_lock_it_took(reviewed_raw):
    root = reviewed_raw()

    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok

    assert not lock.workspace_lock_path(root).exists()


def test_freeze_plan_reports_a_missing_workspace_rather_than_a_lock_failure(tmp_path):
    result = plan_freeze_service.freeze_plan(tmp_path / "nowhere", actor=ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-not-found"]


def test_freeze_plan_refuses_a_workspace_another_process_holds_the_lock_on(reviewed_raw):
    root = reviewed_raw()
    lock.workspace_lock_path(root).write_text(
        json.dumps({"pid": 1, "hostname": "some-other-host", "acquired_at": DETECTED_AT}),
        encoding="utf-8",
    )

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-locked"]
    assert not _frozen_dir(root).exists()


def test_freeze_plan_is_refused_while_a_prior_operation_is_unaudited(built_raw, monkeypatch):
    # The commit protocol's self-defending precondition still applies to the terminal transition.
    # The interruption is injected into the *review* commit, so the workspace is left genuinely
    # freezable -- `reviewed`, matching, confirmed -- and the only thing wrong with it is the
    # unaudited operation the commit refuses to overwrite.
    root = built_raw()
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        review_plan(root, actor=ACTOR, confirmed=True)
    monkeypatch.undo()
    assert _manifest(root)["status"] == "reviewed"

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["unaudited-prior-operation"]
    # Nothing was published. The precondition is checked *before* the atomic rename, not only inside
    # the commit that follows it, because the rename is a one-way door: a freeze refused after it
    # leaves the workspace carrying an immutable, published plan of record its manifest does not
    # know about -- strictly worse than the state the refused command found.
    assert not _frozen_dir(root).exists()

    # And the workspace is left exactly as freezable as it was: catch the audit trail up, freeze.
    assert workspace_repair.repair_workspace(root, actor="assessor-2", confirmed=True).ok
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    assert _manifest(root)["status"] == "frozen"
    assert workspace.validate_workspace(root).ok


def test_freeze_plan_publishes_nothing_when_the_audit_log_is_corrupt(reviewed_raw):
    # The fail-closed half of the same precondition, and the one that actually cannot be recovered:
    # `repair_workspace` refuses a corrupt audit log too, so a freeze that published before checking
    # would strand the workspace with a plan of record no workbench operation can ever commit.
    root = reviewed_raw()
    log = audit.audit_log_path(root)
    log.write_text(log.read_text(encoding="utf-8") + "{not an audit event}\n", encoding="utf-8")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["audit-log-corrupt"]
    assert not _frozen_dir(root).exists()
    assert _manifest(root)["status"] == "reviewed"


def test_freeze_plan_refuses_a_published_bundle_whose_bytes_no_longer_verify(reviewed_raw):
    # A re-freeze re-affirms a bundle only if the bundle is still the bundle. Tampering with a
    # published artifact's bytes -- leaving the content-addressed filename, and therefore the whole
    # completeness scan, intact -- used to read as idempotent success.
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    record = _freeze_record(root)
    frozen = _frozen_dir(root)
    published = frozen / frozen_bundle.published_object_name(
        frozen, "assessment_plan", record["content_hashes"]["assessment_plan"]
    )
    published.write_text(json.dumps({"assessment_plan": "tampered"}), encoding="utf-8")

    result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["frozen-bundle-invalid"]
    # ...and `validate_workspace` names the same damage rather than reporting the workspace clean.
    assert _codes(workspace.validate_workspace(root)) == ["frozen-bundle-invalid"]


def test_published_artifact_entries_converts_an_unlistable_bundle(monkeypatch, tmp_path):
    # `frozen_bundle.published_object_name` raises `OSError` for a bundle it cannot list, and its
    # docstring says both callers convert that themselves -- this one did not, so a directory that
    # disappeared between the completeness scan and this report would escape `freeze_plan`'s
    # `except WorkbenchError` and surface as exit 3 rather than an ordinary refusal.
    def _unlistable(frozen_dir, name, digest):
        raise OSError("the bundle vanished")

    monkeypatch.setattr(frozen_bundle, "published_object_name", _unlistable)

    entries = plan_freeze_service._published_artifact_entries(
        tmp_path, {"content_hashes": {"assessment_plan": "sha256:" + "a" * 64}}
    )

    assert entries == {}


def test_freeze_plan_calls_its_collaborators_through_module_attributes():
    source = Path(plan_freeze_service.__file__).read_text(encoding="utf-8")

    for expected in (
        "commit.prepare_operation(",
        "frozen_bundle._frozen_bundle_record(",
        "storage.write_content_addressed_object(",
        "_rename_frozen_bundle(",
        "plan_service._inspect_plan(",
        # `plan_service.py` makes these calls too, and the source tests of `build_plan` and
        # `review_plan` read only that file.
        "lock.acquire_workspace_lock(",
        "workspace._load_layout(",
        "storage.read_content_addressed_object(",
        "commit.commit_workspace_change(",
    ):
        assert expected in source, expected
    for forbidden in (
        "import prepare_operation",
        "import _frozen_bundle_record",
        "import acquire_workspace_lock",
        "import _load_layout",
        "import read_content_addressed_object",
        "import write_content_addressed_object",
        "import commit_workspace_change",
        "import _inspect_plan",
    ):
        assert forbidden not in source, forbidden
