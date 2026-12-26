"""`session show`, `session validate` and `session repair --confirm`.

The session root inherits the exact crash window `workspace repair` exists for -- a manifest
replaced, the audit append not yet done -- because it commits through the same protocol. Shipping a
root with that window and no recovery would have left a state M2Da explicitly handles and M3A
silently does not, so these three verbs are not optional polish.

Two properties are asserted rather than assumed:

1. **`validate` never writes.** Not the manifest, not a repair, not even the transient lock file.
   A diagnosis that mutated what it inspected could not be run against a session another operation
   is holding, and would be the one tool an assessor could not reach for when something is wrong.
   The test compares the whole tree byte for byte.

2. **A repair records the original actor, not the repairer.** The catch-up entry is written from the
   interrupted `last_operation` verbatim; the repairer's own act is the separate `session-repaired`
   commit that concludes it. Recording the repairer as the performer would put a false attribution
   in the audit trail at exactly the point it is being relied on.

The rest of the group has its own files:

- `test_session_diagnostics_records.py`: what both read verbs say over the records of an open
  session;
- `test_session_diagnostics_report.py`: `comparisons/`, `report/` and the repair that adopts a
  report.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_diagnostics import (
    _declaring,
    _file,
    _open,
    _participant,
    _snapshot,
)
from tools.assessment.tests._session_records import ACTOR, _session
from tools.assessment.workbench import (
    assessment_session,
    declaration_service,
    evidence_service,
    lock,
    participant_service,
    session_inspection,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    trial_service,
)

# --------------------------------------------------------------------------
# get_session_view
# --------------------------------------------------------------------------


def test_show_on_a_new_session(tmp_path):
    root = _session(tmp_path)

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "new"
    assert result.data["participants"] is None
    assert result.data["declarations"] == {
        "configuration-baseline": None,
        "developer-instructions": {},
    }


def test_show_on_a_declaring_session(tmp_path):
    root = _declaring(tmp_path)

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "declaring"
    assert [p["id"] for p in result.data["participants"]["participants"]] == ["op-1"]
    assert result.data["declarations"]["configuration-baseline"] is not None


def test_show_on_an_open_session(tmp_path):
    root = _open(tmp_path)

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "open"


def test_show_creates_nothing(tmp_path):
    root = _declaring(tmp_path)
    before = _snapshot(root)

    session_view_service.get_session_view(root)

    assert _snapshot(root) == before
    assert not (root / lock.WORKSPACE_LOCK_NAME).exists()


def test_show_reports_a_damaged_register_beside_what_survived(tmp_path):
    # An assessor looking at a damaged session needs the parts that are still readable, not one
    # failure in place of the whole view.
    root = _declaring(tmp_path)
    layout = session_manifest._load_layout(root)
    layout.path_for("participant_register").write_text("{}", encoding="utf-8")

    result = session_view_service.get_session_view(root)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    assert result.data["session"]["status"] == "declaring"
    assert result.data["declarations"]["configuration-baseline"] is not None


def test_show_reports_one_damaged_declaration_beside_the_declarations_that_survived(tmp_path):
    # The register half of "beside whatever could be read" is the easy half: the session descriptor
    # comes from the manifest, so it survives whatever happened to a document. This is the other
    # half, and it is per *document*: a session with a baseline and two instruction sets, one of
    # which was edited out of band, still has three intact declarations to show, and reporting the
    # one failure in place of all four would hide exactly the parts an assessor came to look at.
    root = _declaring(tmp_path)
    for ref in ("docs/dev/r1.md", "docs/dev/r2.md"):
        result = declaration_service.declare(
            root,
            kind="developer-instructions",
            ref=ref,
            file=_file(tmp_path, Path(ref).name),
            actor=ACTOR,
        )
        assert result.ok, result.to_json()
    damaged = assessment_session.declaration_object_name("developer-instructions", "docs/dev/r1.md")
    layout = session_manifest._load_layout(root)
    layout.path_for(damaged).write_text("{}", encoding="utf-8")

    result = session_view_service.get_session_view(root)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    # The refusal names the damaged document itself -- the storage layer locates a hash mismatch by
    # the object's own file name -- so the issue is readable as being about that one declaration.
    assert result.issues[0].location.startswith(damaged)
    assert result.data["participants"] is not None
    assert result.data["declarations"]["configuration-baseline"] is not None
    assert list(result.data["declarations"]["developer-instructions"]) == ["docs/dev/r2.md"]


def test_show_reports_a_root_that_is_not_a_session(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = session_view_service.get_session_view(tmp_path / "elsewhere")

    assert [issue.code for issue in result.issues] == ["session-not-found"]


# --------------------------------------------------------------------------
# validate_session -- and the promise that it writes nothing
# --------------------------------------------------------------------------


def test_validate_leaves_the_session_byte_identical(tmp_path):
    root = _declaring(tmp_path)
    before = _snapshot(root)

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert _snapshot(root) == before
    assert not (root / lock.WORKSPACE_LOCK_NAME).exists()


def test_validate_reports_a_clean_session(tmp_path):
    root = _declaring(tmp_path)

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert result.data["repairs_available"] == []
    assert result.data["lock_holder"] is None
    assert result.data["plan_binding_verified"]["verified"] is True
    assert {entry["status"] for entry in result.data["tracked_objects"].values()} == {"present"}


def test_validate_reports_one_verdict_per_bound_artifact_not_six(tmp_path):
    # `plan_binding_verified` carries one verdict per *bound* artifact -- the six a plan of record
    # consists of, unioned with whatever `content_hashes` itself names. A manifest edited to bind a
    # seventh gets a seventh verdict, because a name nobody can resolve must not be able to hide
    # behind the six that are always checked.
    import yaml

    root = _declaring(tmp_path)
    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["plan_binding"]["content_hashes"]["a_seventh_artifact"] = "sha256:" + "0" * 64
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")

    result = session_view_service.validate_session(root)

    artifacts = result.data["plan_binding_verified"]["artifacts"]
    assert set(artifacts) == set(manifest["plan_binding"]["content_hashes"])
    assert len(artifacts) == 7
    assert artifacts["a_seventh_artifact"]["status"] == "plan-binding-unreachable"
    assert result.data["plan_binding_verified"]["verified"] is False


def test_every_read_verb_refuses_a_manifest_whose_object_names_are_not_strings(tmp_path):
    # The symptom the layout guard removes, at the boundary where it mattered: a manifest is YAML,
    # and `1: declarations/x.json` parses to an integer key that the values-only schema and the
    # `Mapping` check both accepted. `session_declarations` matches object names by prefix and
    # suffix (`name.endswith`), so `session show` and `session open` raised `AttributeError` -- exit
    # 3, the code reserved for a genuine programming bug -- while `session validate` reported the
    # session merely damaged. All three now give one refusal.
    import yaml

    root = _declaring(tmp_path)
    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"] = {1: "declarations/x.json"}
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")

    for result in (
        session_view_service.get_session_view(root),
        session_view_service.validate_session(root),
        session_service.open_session(root, actor=ACTOR, confirmed=True),
    ):
        assert not result.ok
        assert [issue.code for issue in result.issues] == ["workspace-manifest-invalid"]


def test_validate_diagnoses_a_deleted_tracked_object(tmp_path):
    root = _declaring(tmp_path)
    layout = session_manifest._load_layout(root)
    layout.path_for("participant_register").unlink()

    result = session_view_service.validate_session(root)

    assert not result.ok
    assert "missing-tracked-object" in [issue.code for issue in result.issues]
    assert result.data["tracked_objects"]["participant_register"]["status"] == (
        "missing-tracked-object"
    )


def test_validate_diagnoses_an_object_repointed_outside_the_root(tmp_path):
    # The escape shape no lexical check can see: a symlinked component whose target leaves the root.
    # `path_for` is called rather than reimplemented, so what validate rejects is exactly what a read
    # would reject.
    root = _declaring(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "register.json").write_text("{}", encoding="utf-8")
    (root / "participants" / "linked").symlink_to(outside)

    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    import yaml

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"]["participant_register"] = "participants/linked/register.json"
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

    result = session_view_service.validate_session(root)

    assert not result.ok
    assert "workspace-path-escape" in [issue.code for issue in result.issues]


def test_validate_reports_plan_binding_drift(tmp_path):
    root = _declaring(tmp_path)
    published = next(
        p
        for p in (tmp_path / "workspace" / "frozen").iterdir()
        if p.name.startswith("assessment_plan-")
    )
    published.write_text('{"tampered": true}', encoding="utf-8")

    result = session_view_service.validate_session(root)

    assert not result.ok
    assert "plan-binding-drift" in [issue.code for issue in result.issues]
    assert result.data["plan_binding_verified"]["verified"] is False


def test_validate_reports_a_root_that_is_not_a_session(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = session_view_service.validate_session(tmp_path / "elsewhere")

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


# --------------------------------------------------------------------------
# Recovery: the crash window the session inherits
# --------------------------------------------------------------------------


def test_an_interrupted_commit_is_detected_and_repaired(tmp_path, monkeypatch):
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()

    # The manifest moved; its audit entry never landed.
    diagnosis = session_view_service.validate_session(root)
    assert not diagnosis.ok
    assert [issue.code for issue in diagnosis.issues] == ["unaudited-prior-operation"]
    assert diagnosis.data["repairs_available"] == ["missing-audit-entry"]

    interrupted = session_manifest._load_layout(root).last_operation

    repaired = session_repair_service.repair_session(
        root, actor="assessor-repairer", confirmed=True
    )
    assert repaired.ok, repaired.to_json()
    assert repaired.data["recovered_operation_ids"] == [interrupted["operation_id"]]

    # The catch-up entry is the interrupted operation verbatim -- the original actor, not the
    # repairer -- and the repairer's own act is the separate concluding commit.
    events = [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]
    caught_up = next(e for e in events if e["event_id"] == interrupted["operation_id"])
    assert caught_up["actor"] == interrupted["actor"] == ACTOR
    assert caught_up["event_type"] == interrupted["operation_type"]
    assert caught_up["occurred_at"] == interrupted["occurred_at"]
    assert events[-1]["event_type"] == "session-repaired"
    assert events[-1]["actor"] == "assessor-repairer"

    # And a second validate agrees the session is clean.
    assert session_view_service.validate_session(root).ok


def test_repair_without_confirm_reports_what_it_would_do_and_writes_nothing(tmp_path, monkeypatch):
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()
    before = _snapshot(root)

    result = session_repair_service.repair_session(root, actor=ACTOR, confirmed=False)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["confirmation-required"]
    assert result.data["repairs"] == ["missing-audit-entry"]
    assert _snapshot(root) == before


@pytest.mark.parametrize("confirmed", [False, "true", 1, None])
def test_only_a_real_true_confirms_a_repair(tmp_path, monkeypatch, confirmed):
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()

    result = session_repair_service.repair_session(root, actor=ACTOR, confirmed=confirmed)

    assert [issue.code for issue in result.issues] == ["confirmation-required"]


def test_repairing_a_clean_session_reports_nothing_to_do(tmp_path):
    root = _declaring(tmp_path)

    result = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["repairs"] == []
    assert result.data["recovered_operation_ids"] == []


def test_an_unusable_actor_is_refused_before_the_catch_up_append(tmp_path, monkeypatch):
    # The append is a direct write that can itself clear the condition being repaired, so an actor
    # validated only at the concluding commit would leave the log mutated with no audited record of
    # the act that mutated it.
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()
    before = _snapshot(root)

    result = session_repair_service.repair_session(root, actor="", confirmed=True)

    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    assert _snapshot(root) == before


def test_repair_reports_a_root_that_is_not_a_session(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = session_repair_service.repair_session(
        tmp_path / "elsewhere", actor=ACTOR, confirmed=True
    )

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_the_session_repair_catalog_has_exactly_three_kinds():
    # One per window: between a manifest replace and its audit append, and (M3C) between a report's
    # rename and its commit. And one for a status behind the operations, which a restored backup of
    # the manifest leaves (M3C review 3). Declaring a repair kind that can never fire would be a
    # contract asserting an impossible state.
    #
    # Asserted over the whole catalog, in order: comparing one member's spelling would stay green
    # through the addition of another kind.
    assert session_inspection.SESSION_REPAIR_KINDS == (
        "missing-audit-entry",
        "stale-status",
        "uncommitted-report",
    )
    assert session_inspection.SESSION_REPAIR_KINDS == (
        session_inspection.REPAIR_MISSING_AUDIT_ENTRY,
        session_inspection.REPAIR_STALE_STATUS,
        session_inspection.REPAIR_UNCOMMITTED_REPORT,
    )


def test_every_repair_a_diagnosis_offers_comes_from_that_catalog(tmp_path, monkeypatch):
    # Non-vacuity for the cardinality above: the constant is what `repairs_available` is drawn from,
    # not a list living beside it.
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()

    offered = session_view_service.validate_session(root).data["repairs_available"]

    assert offered
    assert set(offered) <= set(session_inspection.SESSION_REPAIR_KINDS)


# --------------------------------------------------------------------------
# The lock file: transient runtime state, never part of the diagnosis
# --------------------------------------------------------------------------


def test_validate_reports_the_holder_of_a_held_lock(tmp_path):
    # And this is what `validate` taking no lock of its own is *for*: a diagnosis has to be runnable
    # against a session another operation is currently writing.
    root = _declaring(tmp_path)

    with lock.acquire_workspace_lock(root):
        result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert result.data["lock_holder"]["pid"] == os.getpid()
    assert set(result.data["lock_holder"]) >= {"pid", "hostname", "acquired_at"}


def test_an_unreadable_lock_file_leaves_an_unknown_holder_and_no_issue(tmp_path):
    # `lock.lock_holder` raises `workspace-lock-unreadable` for a lock file that exists and cannot
    # be parsed, and both diagnostics catch it for the reason that function's own docstring gives:
    # whether a root is consistent must not depend on the transient runtime file beside it. The
    # holder is unknown and the session is still clean -- the same verdict `validate_workspace`
    # gives the same condition, so an assessor's exit code does not depend on which root they are
    # diagnosing. Letting it propagate would additionally break this module's no-raise contract and
    # degrade the answer to one issue carrying no `tracked_objects`, no `plan_binding_verified` and
    # no `repairs_available` -- the whole diagnosis withheld because a lock file could not be parsed.
    root = _declaring(tmp_path)
    lock.workspace_lock_path(root).write_text("{not json", encoding="utf-8")

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert list(result.issues) == []
    assert result.data["lock_holder"] is None
    assert result.data["plan_binding_verified"]["verified"] is True
    assert result.data["repairs_available"] == []
    assert {entry["status"] for entry in result.data["tracked_objects"].values()} == {"present"}


# --------------------------------------------------------------------------
# The audit log itself cannot be trusted -- fail closed, and repair nothing
# --------------------------------------------------------------------------


def test_a_corrupt_audit_log_blocks_the_diagnosis_rather_than_being_repaired(tmp_path):
    # `audit-log-corrupt` is deliberately not repairable: a log carrying a line that is not an event
    # cannot be caught up without deciding what the missing history was.
    root = _declaring(tmp_path)
    log = root / "audit" / "audit-log.jsonl"
    log.write_text(log.read_text(encoding="utf-8") + "{not an event\n", encoding="utf-8")

    diagnosis = session_view_service.validate_session(root)
    repair = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert "audit-log-corrupt" in [issue.code for issue in diagnosis.issues]
    assert diagnosis.data["repairs_available"] == []
    assert [issue.code for issue in repair.issues] == ["audit-log-corrupt"]


def test_an_unreadable_audit_log_blocks_the_diagnosis(tmp_path):
    root = _declaring(tmp_path)
    log = root / "audit" / "audit-log.jsonl"
    log.chmod(0o000)
    try:
        diagnosis = session_view_service.validate_session(root)
        repair = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)
    finally:
        log.chmod(0o644)

    assert "audit-log-unreadable" in [issue.code for issue in diagnosis.issues]
    assert [issue.code for issue in repair.issues] == ["audit-log-unreadable"]


def test_a_failed_catch_up_append_reports_what_it_had_recovered(tmp_path, monkeypatch):
    # The partial-recovery shape: whatever landed before the failure is named, so an assessor is
    # never told nothing happened when something did.
    from tools.assessment.workbench import audit
    from tools.assessment.workbench.errors import WorkbenchError

    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()

    def _unwritable(*args, **kwargs):
        raise WorkbenchError(
            code="audit-log-unwritable",
            message="simulated append failure",
            location="audit/audit-log.jsonl",
        )

    monkeypatch.setattr(audit, "append_audit_event", _unwritable)

    result = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["audit-log-unwritable"]
    assert result.data["repairs"] == ["missing-audit-entry"]
    assert result.data["recovered_operation_ids"] == []


def test_a_failed_concluding_commit_reports_what_was_recovered(tmp_path, monkeypatch):
    # The catch-up append already landed, so the repair really did change the session even though
    # the commit that records the repair did not.
    from tools.assessment.workbench import commit
    from tools.assessment.workbench.errors import Issue, Result

    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    monkeypatch.undo()
    interrupted = session_manifest._load_layout(root).last_operation

    def _refuse(*args, **kwargs):
        return Result.failure(
            Issue(
                code="workspace-manifest-unwritable",
                message="simulated commit failure",
                location="session.yaml",
            )
        )

    monkeypatch.setattr(commit, "commit_workspace_change", _refuse)

    result = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["workspace-manifest-unwritable"]
    assert result.data["recovered_operation_ids"] == [interrupted["operation_id"]]


# --------------------------------------------------------------------------
# The session manifest and the session root itself
# --------------------------------------------------------------------------


def test_validate_reports_an_unreadable_session_manifest(tmp_path):
    root = _session(tmp_path)
    manifest = root / assessment_session.SESSION_MANIFEST_NAME
    manifest.chmod(0o000)
    try:
        result = session_view_service.validate_session(root)
    finally:
        manifest.chmod(0o644)

    assert [issue.code for issue in result.issues] == ["workspace-manifest-unreadable"]


def test_init_reports_a_session_directory_it_cannot_create(tmp_path, monkeypatch):
    # `session-unwritable`: the one refusal that can only come from the filesystem itself.
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source)
    real_mkdir = Path.mkdir

    def _boom(self, *args, **kwargs):
        if self.name in assessment_session.SESSION_SUBDIRECTORIES:
            raise OSError("simulated mkdir failure")
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", _boom)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert [issue.code for issue in result.issues] == ["session-unwritable"]


# --------------------------------------------------------------------------
# A manifest edited out of band still gets a *diagnosis*, never exit 3
# --------------------------------------------------------------------------


def _edited_manifest(root: Path, edit) -> None:
    import yaml

    path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(manifest)
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize("key", [1, True, 1.5])
def test_the_session_verbs_report_a_non_string_bound_artifact_name(tmp_path, key):
    # `content_hashes` is read by name exactly as `objects` is, and `verify_plan_binding` unions its
    # keys with the six `frozen_bundle._FROZEN_ARTIFACT_NAMES` before sorting the union -- so a single
    # non-string key made `sorted()` raise `TypeError`, which reaches the CLI as exit 3, the code
    # this project reserves for a genuine programming bug. A manifest an assessor edited is exactly
    # what must be assumed, and `show`/`validate` are the two verbs reached for
    # when something is wrong: both must *diagnose* this, and neither may crash on it.
    root = _declaring(tmp_path)
    _edited_manifest(
        root,
        lambda manifest: manifest["plan_binding"]["content_hashes"].update(
            {key: "sha256:" + "0" * 64}
        ),
    )

    for result in (
        session_view_service.get_session_view(root),
        session_view_service.validate_session(root),
        session_service.read_session(root),
        session_service.open_session(root, actor=ACTOR, confirmed=True),
    ):
        assert [issue.code for issue in result.issues] == ["workspace-manifest-invalid"]
        assert json.dumps(result.to_json(), allow_nan=False)


@pytest.mark.parametrize("detail", [{"n": float("nan")}, {"n": float("inf")}, {1: "first"}])
def test_the_session_verbs_report_a_manifest_that_is_not_a_plain_json_tree(tmp_path, detail):
    # The half of the plain-JSON-tree guard `canonical_json_bytes` cannot supply: `json.dumps`
    # defaults to `allow_nan=True` and writes the bare tokens `NaN`/`Infinity`, and silently
    # stringifies non-string object keys. Both "serialize" and neither is JSON, so without
    # `json_tree_defect` these loaded `ok` and the session's own descriptor then failed a strict
    # reader on the far side of M2Db's stdio protocol -- the contract that check exists for.
    root = _declaring(tmp_path)
    _edited_manifest(root, lambda manifest: manifest["last_operation"].update({"detail": detail}))

    for result in (
        session_view_service.get_session_view(root),
        session_view_service.validate_session(root),
        session_service.read_session(root),
    ):
        assert [issue.code for issue in result.issues] == ["workspace-manifest-invalid"]
        # `allow_nan=False` is what makes this say "is JSON" rather than "Python's encoder produced
        # *something*": with the default it passes for a payload carrying `NaN` too, which is
        # precisely the wire value M2Db's far side refuses.
        assert json.dumps(result.to_json(), allow_nan=False)


def test_validate_reports_a_tracked_object_the_filesystem_cannot_be_asked_about(tmp_path):
    # The session half of the identical guard on the workspace root (`test_workspace_validate.py`):
    # an `objects` path with a component longer than the filesystem allows raises `OSError` out of
    # `Path.is_file()`, and `validate`/`repair` -- the two verbs run *because* something is wrong --
    # are exactly the two that reach it.
    root = _declaring(tmp_path)
    _edited_manifest(
        root,
        lambda manifest: manifest["objects"].update(
            {"broken": "declarations/" + "n" * 300 + ".json"}
        ),
    )

    result = session_view_service.validate_session(root)

    assert [issue.code for issue in result.issues] == ["object-unreadable"]
    assert result.issues[0].location == "objects.broken"
    assert result.data["tracked_objects"]["broken"]["status"] == "object-unreadable"


def test_every_session_verb_reports_a_root_the_filesystem_cannot_be_asked_about(tmp_path):
    # The `Path.is_file()` gap `workspace.missing_workspace_issue` was widened to close, on the
    # session's own pre-lock probe: a path component longer than the filesystem allows raises
    # `ENAMETOOLONG` rather than answering "no". The root is untrusted input the assessor typed, and
    # every caller runs the probe *outside* its `except WorkbenchError`, so without
    # the guard five of the seven session verbs reported it as exit 3, "a genuine programming bug".
    unaskable = tmp_path / ("n" * 300)

    probe = session_manifest._missing_session_issue(unaskable)
    assert probe is not None and probe.code == "session-root-invalid"

    for result in (
        participant_service.add_participant(unaskable, participant=_participant(), actor=ACTOR),
        declaration_service.declare(
            unaskable, kind="configuration-baseline", file=_file(tmp_path), actor=ACTOR
        ),
        session_service.open_session(unaskable, actor=ACTOR, confirmed=True),
        session_view_service.validate_session(unaskable),
        session_repair_service.repair_session(unaskable, actor=ACTOR, confirmed=True),
        # M3A-2a's five, added here rather than left to be noticed later: this is the test that
        # exists to keep an operator-typed root off exit 3, and a verb absent from the loop is a
        # verb the guard does not cover.
        trial_service.start_trial(
            unaskable, test_case_ref="tc-1", performed_by="op-1", actor=ACTOR
        ),
        trial_service.record_action(
            unaskable,
            trial_id="tri-" + "0" * 32,
            action="a",
            response="b",
            performed_by="op-1",
            actor=ACTOR,
        ),
        trial_service.close_trial(
            unaskable,
            trial_id="tri-" + "0" * 32,
            final_state="done",
            performed_by="op-1",
            actor=ACTOR,
            confirmed=True,
        ),
        evidence_service.add_evidence(
            unaskable,
            kind="note",
            file=_file(tmp_path),
            source="operator",
            collected_by="op-1",
            actor=ACTOR,
        ),
        evidence_service.get_evidence_view(unaskable),
    ):
        assert [issue.code for issue in result.issues] == ["session-root-invalid"]

    # ...and the two read-only verbs, which take no lock and so run no probe, still refuse rather
    # than crash: the manifest they try to read is simply unreadable.
    for result in (
        session_service.read_session(unaskable),
        session_view_service.get_session_view(unaskable),
    ):
        assert [issue.code for issue in result.issues] == ["workspace-manifest-unreadable"]
