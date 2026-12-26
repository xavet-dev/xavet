"""`tools/assessment/workbench/commit.py` unit tests.

The commit protocol is where M2Da's "all consequential assessor actions enter the audit trail"
requirement stops being a convention and becomes a checkable invariant. Four properties are pinned
down here, and every later service task depends on all four:

1. **One operation record, two places, no regeneration.** The record embedded in
   `workspace.yaml.last_operation` and the audit entry appended immediately afterwards are the same
   five values -- id, type, actor, instant, detail -- so "was this operation audited?" is answered
   by an id comparison rather than by a heuristic reconciliation of two independently minted
   records.
2. **The manifest replace is the commit point.** Everything before it is preparation a crash
   discards; the audit append is the only step that can still fail *after* the workspace has already
   changed, and that failure is exactly the recoverable state the next two properties are about.
3. **A commit is self-defending.** If the workspace's *current* `last_operation` has no audit entry,
   the next commit refuses rather than overwriting it -- because overwriting would destroy the only
   evidence that an operation was ever unaudited, silently converting a detectable inconsistency
   into an undetectable one. The refusal happens before any write at all.
4. **It fails closed on an unreadable log, with a distinct code.** "The log is readable and this
   operation is not in it" (repairable by `repair_workspace`) and "the log cannot be read at all"
   (not repairable -- a catch-up append against unreadable data risks double-recording an entry that
   is already there) are different diagnoses, and conflating them would let `repair_workspace` run
   against data it cannot see.

The crashed-mid-commit state is produced by `_workbench_fixtures.inject_crash_after_manifest_
replace`, which patches `append_audit_event` **on the `audit` module object**. That is only
effective because `commit.py` calls it through the module attribute; the source-level assertion in
`test_audit_append_is_called_through_the_module_attribute` is what keeps a future
`from ... import append_audit_event` refactor from silently turning this suite's crash tests
vacuous.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import pytest
import yaml

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.workbench import audit, commit, storage
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH, Issue, Result, WorkbenchError
from tools.assessment.workbench.layout import ManifestLayout
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME, WorkspaceLayout

ACTOR = "assessor-1"


def _layout(root: Path) -> WorkspaceLayout:
    """The layout of a hand-built workspace (`_load_layout` arrives in Task 7)."""
    return WorkspaceLayout.from_manifest(root, _workbench_fixtures.read_manifest(root))


def _manifest_bytes(root: Path) -> bytes:
    return (root / WORKSPACE_MANIFEST_NAME).read_bytes()


def _codes(result: Result) -> list[str]:
    return [issue.code for issue in result.issues]


# --------------------------------------------------------------------------
# prepare_operation
# --------------------------------------------------------------------------


def test_prepare_operation_returns_one_valid_five_field_record():
    operation = commit.prepare_operation(
        operation_type="profile-imported", actor=ACTOR, detail={"profile_id": "g0-chat-only"}
    )

    assert set(operation) == {
        "operation_id",
        "operation_type",
        "actor",
        "occurred_at",
        "detail",
    }
    assert operation["operation_type"] == "profile-imported"
    assert operation["actor"] == ACTOR
    assert operation["detail"] == {"profile_id": "g0-chat-only"}
    # Valid as `workspace.yaml.last_operation`...
    manifest = {
        "workspace_version": 1,
        "status": "new",
        "objects": {},
        "last_operation": operation,
    }
    assert schema.validate_data(manifest, "assessment-workspace", source_label="<t>").ok
    # ...and, renamed, as an audit event -- the two shapes a commit has to satisfy at once.
    assert schema.validate_data(
        audit.audit_event_for_operation(operation), "audit-event", source_label="<t>"
    ).ok


def test_prepare_operation_captures_a_utc_timestamp_once_per_record():
    operation = commit.prepare_operation(operation_type="workspace-init", actor=ACTOR, detail={})
    # Parseable as an aware UTC instant, not merely as a string the schema's `date-time` accepts.
    parsed = datetime.fromisoformat(operation["occurred_at"].replace("Z", "+00:00"))
    assert parsed.utcoffset() is not None
    assert parsed.utcoffset().total_seconds() == 0


def test_prepare_operation_mints_a_distinct_id_per_call():
    ids = {
        commit.prepare_operation(operation_type="plan-generated", actor=ACTOR, detail={})[
            "operation_id"
        ]
        for _ in range(5)
    }
    assert len(ids) == 5


def test_prepare_operation_copies_detail_rather_than_aliasing_it():
    detail = {"note": "before"}
    operation = commit.prepare_operation(
        operation_type="plan-generated", actor=ACTOR, detail=detail
    )
    detail["note"] = "after"
    assert operation["detail"] == {"note": "before"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"operation_type": "", "actor": ACTOR, "detail": {}},
        {"operation_type": "plan-generated", "actor": "", "detail": {}},
        {"operation_type": "plan-generated", "actor": ACTOR, "detail": "not-a-mapping"},
        {"operation_type": None, "actor": ACTOR, "detail": {}},
    ],
)
def test_prepare_operation_rejects_a_malformed_argument(kwargs):
    with pytest.raises(WorkbenchError) as excinfo:
        commit.prepare_operation(**kwargs)
    assert excinfo.value.code == "operation-invalid"


def test_prepare_operation_rejects_a_detail_that_is_not_a_plain_json_tree():
    # Caught here rather than at the audit append, which happens *after* the commit point: a
    # `Path` in `detail` would otherwise turn a serialization bug into an unaudited workspace.
    with pytest.raises(WorkbenchError) as excinfo:
        commit.prepare_operation(
            operation_type="plan-generated", actor=ACTOR, detail={"where": Path("/tmp")}
        )
    assert excinfo.value.code == "operation-invalid"


# --------------------------------------------------------------------------
# A successful commit
# --------------------------------------------------------------------------


def test_commit_writes_a_manifest_and_audit_entry_that_agree_field_for_field(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    before = _events(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="profile-imported",
        actor=ACTOR,
        detail={"profile_id": "g0-chat-only", "nested": {"count": 2}},
    )
    assert result.ok, result.to_json()

    operation = _workbench_fixtures.read_manifest(root)["last_operation"]
    events = _events(root)
    assert len(events) == len(before) + 1
    # Field-for-field, `detail` included: the audit entry is a rename of the manifest's record, not
    # a second, independently minted description of the same event.
    assert events[-1] == {
        "event_id": operation["operation_id"],
        "event_type": operation["operation_type"],
        "occurred_at": operation["occurred_at"],
        "actor": operation["actor"],
        "detail": operation["detail"],
    }
    assert operation["detail"] == {"profile_id": "g0-chat-only", "nested": {"count": 2}}


def test_commit_result_data_is_the_new_manifest_as_a_plain_json_tree(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="workspace-validated", actor=ACTOR, detail={}
    )

    assert result.ok, result.to_json()
    assert result.data == _workbench_fixtures.read_manifest(root)
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_commit_merges_updated_objects_and_status(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, objects={"sut_profile": "intake/sut_profile-" + "a" * 64 + ".json"}
    )
    written = root / "reference" / ("reference_input_manifest-" + "b" * 64 + ".json")
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text("{}", encoding="utf-8")

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="reference-imported",
        actor=ACTOR,
        detail={},
        updated_objects={"reference_input_manifest": written},
        updated_status="reference-complete",
    )
    assert result.ok, result.to_json()

    manifest = _workbench_fixtures.read_manifest(root)
    assert manifest["status"] == "reference-complete"
    # The pre-existing entry survives; the new one is recorded workspace-relative, never absolute.
    assert manifest["objects"] == {
        "sut_profile": "intake/sut_profile-" + "a" * 64 + ".json",
        "reference_input_manifest": "reference/reference_input_manifest-" + "b" * 64 + ".json",
    }
    assert manifest["workspace_version"] == 1


def test_commit_accepts_an_already_relative_object_path(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    relative = "generated/assessment_plan-" + "c" * 64 + ".json"

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="plan-generated",
        actor=ACTOR,
        detail={},
        updated_objects={"assessment_plan": relative},
    )

    assert result.ok, result.to_json()
    assert _workbench_fixtures.read_manifest(root)["objects"]["assessment_plan"] == relative


def test_commit_leaves_status_unchanged_when_no_new_status_is_supplied(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="plan-generated")

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-reviewed", actor=ACTOR, detail={}
    )

    assert result.ok, result.to_json()
    assert _workbench_fixtures.read_manifest(root)["status"] == "plan-generated"


def test_commit_without_a_prior_operation_skips_the_precondition(tmp_path):
    # `init_workspace`'s (Task 7) very first commit: nothing to precondition-check against, but the
    # operation is still recorded and audited, so the workspace is auditable from its first instant.
    root = tmp_path / "fresh"
    (root / "audit").mkdir(parents=True)
    layout = WorkspaceLayout(root=root, workspace_version=1, status="new", objects={})
    assert layout.last_operation is None

    result = commit.commit_workspace_change(
        root, layout=layout, operation_type="workspace-init", actor=ACTOR, detail={}
    )

    assert result.ok, result.to_json()
    manifest = _workbench_fixtures.read_manifest(root)
    assert [event["event_id"] for event in _events(root)] == [
        manifest["last_operation"]["operation_id"]
    ]


# --------------------------------------------------------------------------
# The prepared-operation path
# --------------------------------------------------------------------------


def test_prepared_operation_is_reused_field_for_field_in_manifest_and_audit(tmp_path):
    # Freeze's path (Task 15): the operation is minted and persisted inside `freeze-record.json`
    # *before* publication, and this commit must reuse that exact record afterwards -- otherwise a
    # crash between the two would leave a freeze whose recorded provenance is not the committed one.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="reviewed")
    prepared = commit.prepare_operation(
        operation_type="plan-frozen",
        actor=ACTOR,
        detail={"review_id": "review-00000001", "profile_id": "g0-chat-only"},
    )

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        prepared_operation=prepared,
        updated_status="frozen",
    )
    assert result.ok, result.to_json()

    assert _workbench_fixtures.read_manifest(root)["last_operation"] == prepared
    assert _events(root)[-1] == audit.audit_event_for_operation(prepared)


def test_prepared_operation_is_copied_rather_than_aliased(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    prepared = commit.prepare_operation(
        operation_type="plan-frozen", actor=ACTOR, detail={"note": "before"}
    )
    snapshot = json.loads(json.dumps(prepared))

    result = commit.commit_workspace_change(root, layout=_layout(root), prepared_operation=prepared)
    assert result.ok, result.to_json()
    prepared["detail"]["note"] = "after"

    assert _workbench_fixtures.read_manifest(root)["last_operation"] == snapshot


def test_commit_refuses_an_invalid_prepared_operation_without_writing(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        prepared_operation={"operation_id": "op-1", "operation_type": "plan-frozen"},
    )

    assert _codes(result) == ["operation-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


@pytest.mark.parametrize(
    "detail",
    [
        {"n": float("nan")},
        {"n": float("inf")},
        {"n": float("-inf")},
        {1: "first"},
        {"nested": {"deeper": [1, float("nan")]}},
    ],
    ids=["nan", "inf", "-inf", "numeric-key", "nested-nan"],
)
def test_commit_refuses_a_detail_that_is_not_a_plain_json_tree(tmp_path, detail):
    # The *write*-side member of the strict-JSON family (`errors.json_tree_defect`), and the one
    # that matters most: `detail` is schema-open, so `canonical_json_bytes` alone accepts all of
    # these -- `json.dumps` defaults to `allow_nan=True` and silently stringifies non-string keys.
    # Without this guard a direct `commit_workspace_change` writes a non-strict `workspace.yaml`
    # *and* audit line and hands the bad tree back as `Result.data`, leaving the read-side guards
    # to discover it later (the audit reader would then declare the log corrupt).
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="plan-frozen",
        actor=ACTOR,
        detail=detail,
    )

    assert _codes(result) == ["operation-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    # `allow_nan=False` is what makes this say "is JSON" rather than "the encoder produced
    # something": with the default it passes for the very payload M2Db's far side would refuse.
    assert json.dumps(result.to_json(), allow_nan=False)


def _nested_detail(depth: int, leaf: dict) -> dict:
    """A `detail` nested `depth` levels deep with `leaf` at the bottom, built iteratively."""
    detail: dict = {}
    node = detail
    for _ in range(depth):
        child: dict = {}
        node["c"] = child
        node = child
    node.update(leaf)
    return detail


def _operation_with(detail: dict) -> dict:
    return {
        "operation_id": "op-1",
        "operation_type": "plan-frozen",
        "actor": ACTOR,
        "occurred_at": "2026-07-28T09:00:00Z",
        "detail": detail,
    }


#: From what every stage accepts to past the nesting limit.
_NESTING_SWEEP = range(MAX_NESTING_DEPTH - 20, MAX_NESTING_DEPTH + 10)


def test_commit_checks_the_json_tree_before_the_schema_validator_recurses_into_it(tmp_path):
    # An ordering test, not a second copy of the guard above. `jsonschema` walks the instance
    # *recursively*, so a `detail` nested past the depth it can reach raised `RecursionError` out of
    # `iter_errors` before a guard placed after the validation could ever run -- the guard was
    # correct and unreachable for exactly the trees it exists to catch. Every `detail` in this sweep
    # carries a `NaN`, so with the guard running first there is one answer at every depth: the guard
    # names the `NaN`. "Nested too deeply" is the *validator's* answer, and it is reachable only if
    # the guard has been moved back behind it.
    for depth in _NESTING_SWEEP:
        operation = _operation_with(_nested_detail(depth, {"n": float("nan")}))
        issues = commit._operation_issues(operation)
        assert [issue.code for issue in issues] == ["operation-invalid"], depth
        assert "not a plain JSON tree" in issues[0].message, depth

    # ...and the service refuses such a record without touching the workspace.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="plan-frozen",
        actor=ACTOR,
        detail=_nested_detail(max(_NESTING_SWEEP), {"n": float("nan")}),
    )

    assert _codes(result) == ["operation-invalid"]
    assert "not a plain JSON tree" in result.issues[0].message
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert json.dumps(result.to_json(), allow_nan=False)


def test_commit_never_lets_a_recursion_error_escape_at_any_detail_depth():
    # The companion to the ordering test above, with a *plain* deep `detail`: the guard answers "can
    # JSON represent this?", not "may a document be this deep?". Depth is a property of the record,
    # reported as an invalid operation rather than raised past the commit point, and at the same
    # depth on every Python version.
    def refused(depth: int) -> bool:
        issues = commit._operation_issues(_operation_with(_nested_detail(depth, {"n": 1})))
        assert [issue.code for issue in issues] in ([], ["operation-invalid"]), depth
        return bool(issues)

    # The record is checked as the manifest that will hold it: the manifest, the record, and the
    # innermost object of the `detail` are the three levels around the nested ones.
    deepest = MAX_NESTING_DEPTH - 3
    assert [depth for depth in _NESTING_SWEEP if not refused(depth)] == list(
        range(_NESTING_SWEEP.start, deepest + 1)
    )


@pytest.mark.parametrize("detail", [{"n": float("nan")}, {1: "first"}], ids=["nan", "numeric-key"])
def test_prepare_operation_refuses_a_detail_that_is_not_a_plain_json_tree(detail):
    # The same gate one layer up, so a caller that mints a record for later use (freeze) is refused
    # at the mint rather than at the commit that reuses it.
    with pytest.raises(WorkbenchError) as excinfo:
        commit.prepare_operation(operation_type="plan-frozen", actor=ACTOR, detail=detail)

    assert excinfo.value.code == "operation-invalid"


# --------------------------------------------------------------------------
# Argument validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({}, id="neither-form"),
        pytest.param({"operation_type": "plan-generated"}, id="partial-field-form"),
        pytest.param({"operation_type": "plan-generated", "actor": ACTOR}, id="missing-detail"),
        pytest.param(
            {
                "operation_type": "plan-generated",
                "actor": ACTOR,
                "detail": {},
                "prepared_operation": {
                    "operation_id": "op-1",
                    "operation_type": "plan-generated",
                    "actor": ACTOR,
                    "occurred_at": "2026-07-28T09:00:00Z",
                    "detail": {},
                },
            },
            id="both-forms",
        ),
    ],
)
def test_commit_requires_exactly_one_operation_form(tmp_path, kwargs):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(root, layout=_layout(root), **kwargs)

    assert _codes(result) == ["commit-arguments-invalid"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


def test_commit_rejects_an_unknown_updated_status_without_writing(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before = _manifest_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="plan-generated",
        actor=ACTOR,
        detail={},
        updated_status="almost-frozen",
    )

    assert _codes(result) == ["unknown-workspace-status"]
    assert _manifest_bytes(root) == manifest_before


def test_commit_rejects_a_layout_belonging_to_another_workspace(tmp_path):
    # Lock-then-load discipline means the layout a mutating service
    # passes here was loaded from the very root it locked; a mismatch is a programming bug, and
    # committing anyway would write one workspace's state into another's manifest.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, name="a")
    other = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, name="b")
    manifest_before = _manifest_bytes(root)

    result = commit.commit_workspace_change(
        root, layout=_layout(other), operation_type="plan-generated", actor=ACTOR, detail={}
    )

    assert _codes(result) == ["commit-arguments-invalid"]
    assert _manifest_bytes(root) == manifest_before


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../outside/object.json", "reference/../../object.json"]
)
def test_commit_rejects_an_object_path_that_escapes_the_workspace(tmp_path, path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="reference-imported",
        actor=ACTOR,
        detail={},
        updated_objects={"reference_input_payload": path},
    )

    assert _codes(result) == ["workspace-path-escape"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("kind", ["behind a loop", "unreadable"])
def test_commit_rejects_a_symlink_that_escapes_unseen(tmp_path, unreadable_links, kind, absolute):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    (tmp_path / "secret.json").write_text("{}", encoding="utf-8")
    (root / "extra").mkdir()
    path = "extra/unreadable.json"
    if kind == "unreadable":
        (root / path).symlink_to("../../secret.json")
    else:
        _workbench_fixtures.link_through_a_loop(root / path, "../../secret.json")
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="reference-imported",
        actor=ACTOR,
        detail={},
        updated_objects={"reference_input_payload": root / path if absolute else path},
    )

    assert _codes(result) == ["workspace-path-escape"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


@pytest.mark.parametrize("root_spec", ["ws", "./ws", "../ws"])
def test_commit_records_a_root_relative_entry_when_the_root_itself_is_relative(
    tmp_path, monkeypatch, root_spec
):
    # The pairing this depends on: `storage.write_content_addressed_object` hands back an absolute
    # path whatever it was given, so this rebase always has two absolute paths to work from. Fed a
    # path relative to the *process's* directory instead, it could only store it verbatim -- an
    # entry that is relative to neither the root nor anything a later read joins it to.
    working = tmp_path / "cwd"
    working.mkdir()
    monkeypatch.chdir(working)
    _workbench_fixtures.make_bare_workspace(
        working if root_spec != "../ws" else tmp_path, actor=ACTOR, name="ws"
    )
    root = Path(root_spec)
    written = storage.write_content_addressed_object(
        root / "reference", "reference_input_manifest", {"probe": 1}
    )

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="reference-imported",
        actor=ACTOR,
        detail={},
        updated_objects={"reference_input_manifest": written},
    )

    assert result.ok, result.to_json()
    entry = _workbench_fixtures.read_manifest(root)["objects"]["reference_input_manifest"]
    expected_hex = storage.content_hash_hex({"probe": 1})
    assert entry == f"reference/reference_input_manifest-{expected_hex}.json"
    assert (root / entry).is_file()


def test_commit_rejects_a_malformed_object_name(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="reference-imported",
        actor=ACTOR,
        detail={},
        updated_objects={"": "reference/object.json"},
    )

    assert _codes(result) == ["invalid-object-name"]


# --------------------------------------------------------------------------
# The crashed-mid-commit state, and the self-defending precondition
# --------------------------------------------------------------------------


def test_a_crash_after_the_manifest_replace_leaves_an_unaudited_operation(tmp_path, monkeypatch):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)

    with pytest.raises(crash):
        commit.commit_workspace_change(
            root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
        )

    # The commit point was passed: the manifest already carries the new operation...
    operation = _workbench_fixtures.read_manifest(root)["last_operation"]
    assert operation["operation_type"] == "plan-generated"
    # ...but the log has no entry for it. That asymmetry is the whole point: it is *detectable*.
    assert operation["operation_id"] not in {event["event_id"] for event in _events(root)}


def test_a_second_commit_against_an_unaudited_operation_is_refused_before_any_write(
    tmp_path, monkeypatch
):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        commit.commit_workspace_change(
            root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
        )
    monkeypatch.undo()

    lost = _workbench_fixtures.read_manifest(root)["last_operation"]
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-reviewed", actor=ACTOR, detail={}
    )

    assert _codes(result) == ["unaudited-prior-operation"]
    assert "repair" in result.issues[0].message
    # Byte-identical, both files: overwriting `last_operation` here would destroy the only evidence
    # that `lost` was ever unaudited.
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert _workbench_fixtures.read_manifest(root)["last_operation"] == lost


def test_the_refusal_lifts_once_the_missing_entry_is_caught_up(tmp_path, monkeypatch):
    # `repair_workspace` (Task 8) is the only sanctioned way to reach this state; the direct
    # catch-up append it performs is modelled here, so this task can prove the refusal is
    # *recoverable* rather than terminal.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        commit.commit_workspace_change(
            root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
        )
    monkeypatch.undo()

    lost = _workbench_fixtures.read_manifest(root)["last_operation"]
    audit.append_audit_event(root, audit.audit_event_for_operation(lost))

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-reviewed", actor=ACTOR, detail={}
    )

    assert result.ok, result.to_json()
    assert [event["event_type"] for event in _events(root)][-2:] == [
        "plan-generated",
        "plan-reviewed",
    ]


def test_an_unreadable_audit_log_fails_closed_with_a_distinct_code(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    audit.audit_log_path(root).write_bytes(b"\xff\xfe not utf-8 at all\n")
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
    )

    # Never conflated with `unaudited-prior-operation`: `repair_workspace` must not append a
    # catch-up entry against a log it cannot read.
    assert _codes(result) == ["audit-log-unreadable"]
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before


def test_a_corrupted_audit_entry_also_fails_closed_but_under_its_own_code(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    with audit.audit_log_path(root).open("a", encoding="utf-8") as handle:
        handle.write("{ this line is not json\n")
    manifest_before = _manifest_bytes(root)

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
    )

    # The current operation *is* in the readable part of the log, but the log as a whole is not
    # trustworthy, so the commit is refused exactly as for an unreadable file. It is **not**
    # reported as one, though: this log opened and parsed line by line, and telling an assessor it
    # is unreadable diagnoses the wrong thing and points at no way out. The message must name the
    # log and the only remedy there is, since `repair_workspace` fails closed here too.
    assert _codes(result) == ["audit-log-corrupt"]
    assert audit.AUDIT_LOG_RELATIVE_PATH in result.issues[0].message
    assert "out of band" in result.issues[0].message
    assert _manifest_bytes(root) == manifest_before


def test_a_prior_operation_without_an_id_is_refused_rather_than_overwritten(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    layout = WorkspaceLayout(
        root=root,
        workspace_version=1,
        status="new",
        objects={},
        last_operation={"operation_type": "plan-generated"},
    )

    result = commit.commit_workspace_change(
        root, layout=layout, operation_type="plan-reviewed", actor=ACTOR, detail={}
    )

    assert _codes(result) == ["unaudited-prior-operation"]


# --------------------------------------------------------------------------
# A failing audit append after the commit point
# --------------------------------------------------------------------------


def test_an_audit_append_failure_after_the_commit_point_is_reported_with_the_new_state(
    tmp_path, monkeypatch
):
    # The manifest replace already happened, so the honest report is "the workspace changed AND the
    # audit entry is missing", not a bare failure: the caller (and `repair_workspace`) needs both
    # facts. Returned as issues + data rather than raised, because this is a public boundary.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)

    def _unwritable(*args, **kwargs):
        raise WorkbenchError(
            code="audit-log-unwritable", message="simulated I/O failure", location="audit"
        )

    monkeypatch.setattr(audit, "append_audit_event", _unwritable)
    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="plan-generated", actor=ACTOR, detail={}
    )
    monkeypatch.undo()

    assert _codes(result) == ["audit-log-unwritable"]
    assert result.data == _workbench_fixtures.read_manifest(root)
    assert result.data["last_operation"]["operation_type"] == "plan-generated"


# --------------------------------------------------------------------------
# Structural guards
# --------------------------------------------------------------------------


def test_audit_append_is_called_through_the_module_attribute():
    # `_workbench_fixtures.inject_crash_after_manifest_replace` patches `append_audit_event` on the
    # `audit` module object. A `from ... import append_audit_event` binding here would keep every
    # crash test in this file green while silently testing nothing, so the call style is asserted
    # directly rather than trusted.
    source = Path(commit.__file__).read_text(encoding="utf-8")
    assert "audit.append_audit_event(" in source
    assert "import append_audit_event" not in source


def test_every_issue_this_module_raises_is_a_workbench_issue(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    result = commit.commit_workspace_change(root, layout=_layout(root))
    assert not result.ok
    assert all(isinstance(issue, Issue) for issue in result.issues)
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_commit_refuses_a_detail_the_yaml_emitter_cannot_serialize(tmp_path):
    # The **shallowest** recursive stage in the whole workbench, and the one that sits at the commit
    # point. `yaml.safe_dump` burns several frames per nesting level and gives out near 330 levels,
    # below the nesting limit that every other stage goes to -- so a `detail` in that band clears
    # `json_tree_defect`, clears `_operation_issues`' schema probe, clears `canonical_json_bytes`,
    # clears the new manifest's own validation, and then raised `RecursionError` out of
    # `storage.atomic_replace_manifest`: the one exception no caller here catches, escaping a
    # public application-service function at the exact moment the workspace is being rewritten.
    #
    # `detail` is free-form and reaches this module from services that assemble it, and through
    # `repair_workspace` from a published freeze record -- untrusted content -- so
    # this band is reachable, not theoretical.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    emitter_gave_out = False
    emitter_band_refused = False
    for depth in range(200, sys.getrecursionlimit(), 50):
        detail = _nested_detail(depth, {"n": 1})
        try:
            yaml.safe_dump(detail)
        except RecursionError:
            emitter_gave_out = True

        result = commit.commit_workspace_change(
            root,
            layout=_layout(root),
            operation_type="plan-frozen",
            actor=ACTOR,
            detail=detail,
        )

        # Either the commit went through (shallow enough for every stage) or it was refused --
        # `operation-invalid` once the schema validator is the stage that gives out first,
        # `workspace-manifest-invalid` in the band below it where only the emitter does. Never a
        # `RecursionError`, and never a half-written workspace.
        assert result.ok or _codes(result) in (
            ["workspace-manifest-invalid"],
            ["operation-invalid"],
        ), depth
        assert json.dumps(result.to_json(), allow_nan=False), depth
        if not result.ok:
            # Refused *before* the replace: nothing was written, so the previous manifest and the
            # audit log are exactly as this iteration found them.
            assert _manifest_bytes(root) == manifest_before, depth
            assert _log_bytes(root) == log_before, depth
        if _codes(result) == ["workspace-manifest-invalid"]:
            emitter_band_refused = True
        manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    # The sweep really did reach depths the emitter refuses, and really did exercise the band in
    # which the *emitter* -- not the validator above it -- is the stage that had to say so. Without
    # the second assertion this test would pass against a build in which only the validator guard
    # existed, which is exactly the hole it was written for.
    assert emitter_gave_out
    assert emitter_band_refused


# --------------------------------------------------------------------------
# Characters the manifest and the audit log cannot both keep
# --------------------------------------------------------------------------

#: The three characters `commit._FORBIDDEN_OPERATION_CHARACTERS` names, restated here so a test
#: failure reads as a character name rather than an invisible literal.
LINE_SEPARATOR_CHARACTERS = {
    "U+2028": "\u2028",
    "U+2029": "\u2029",
    "U+0085": "\u0085",
}


def test_the_forbidden_character_set_is_exactly_the_three_line_separators():
    assert {
        name.split()[0]: character for character, name in commit._FORBIDDEN_OPERATION_CHARACTERS
    } == (LINE_SEPARATOR_CHARACTERS)


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_prepare_operation_refuses_an_actor_carrying_a_line_separator(name):
    # `--actor` is unconstrained assessor input, and these three characters ride in routinely with
    # text pasted from a PDF or a web page. Refused at the one write-side boundary, so no manifest
    # and no audit line can ever carry one.
    with pytest.raises(WorkbenchError) as excinfo:
        commit.prepare_operation(
            operation_type="workspace-init",
            actor="Alice" + LINE_SEPARATOR_CHARACTERS[name] + "Smith",
            detail={},
        )
    assert excinfo.value.code == "operation-invalid"
    # The message names the character and the field, because the assessor cannot see either.
    assert name in excinfo.value.issue.message
    assert "actor" in excinfo.value.issue.message


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_prepare_operation_refuses_a_line_separator_in_a_detail_value_or_key(name):
    # The second vector: every `detail` value derived from an untrusted document (`profile_id`,
    # `reference_id`, fact-manifest source paths) is a `non_empty_string` the schema does not
    # constrain further. The scan runs over the whole record, at any depth, keys included.
    character = LINE_SEPARATOR_CHARACTERS[name]
    for detail in (
        {"profile_id": "g0" + character + "chat"},
        {"sources": [{"path": "docs/a" + character + "b.md"}]},
        {"k" + character: "value"},
    ):
        with pytest.raises(WorkbenchError) as excinfo:
            commit.prepare_operation(operation_type="plan-generated", actor=ACTOR, detail=detail)
        assert excinfo.value.code == "operation-invalid", detail
        assert "detail" in excinfo.value.issue.message, detail


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_commit_refuses_a_prepared_operation_carrying_a_line_separator_and_writes_nothing(
    name, tmp_path
):
    # The `prepared_operation` branch is the other way into the commit protocol (`freeze_plan` mints
    # its record before publishing). It goes through the same gate, and the refusal is emitted
    # before the commit point, so both files stay byte-identical.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    prepared = commit.prepare_operation(
        operation_type="plan-frozen", actor=ACTOR, detail={"review_id": "review-1"}
    )
    prepared["actor"] = "Alice" + LINE_SEPARATOR_CHARACTERS[name] + "Smith"
    before_manifest, before_log = _manifest_bytes(root), _log_bytes(root)

    result = commit.commit_workspace_change(root, layout=_layout(root), prepared_operation=prepared)

    assert not result.ok
    assert _codes(result) == ["operation-invalid"]
    assert _manifest_bytes(root) == before_manifest
    assert _log_bytes(root) == before_log


@pytest.mark.parametrize(
    "actor",
    [
        "Zoë Ashbury-Guerin",
        "\U0001f600 robot-assessor",
        "assessor\twith\ttabs",
        "assessor\rwith\rcarriage\rreturns",
        "assessor\x0bwith\x0cform-feeds",
        "assessor\x1cwith\x1efile-separators",
        "\ufeffassessor-with-a-bom",
    ],
    ids=["accented", "astral", "tab", "cr", "vt-ff", "fs-rs", "bom"],
)
def test_commit_still_accepts_every_other_awkward_character_verbatim(actor, tmp_path):
    # The refusal is exactly three characters wide. Everything else -- including the C0 controls
    # `json.dumps` escapes and `yaml.safe_dump` quotes -- round-trips through both files unchanged,
    # so the guard cannot be quietly widened into a general "no odd characters in names" rule.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)

    result = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="workspace-validated", actor=actor, detail={}
    )

    assert result.ok, result.to_json()
    manifest = _workbench_fixtures.read_manifest(root)
    assert manifest["last_operation"]["actor"] == actor
    # The point of the pairing: the manifest and the trail record the *same* actor.
    assert _events(root)[-1]["actor"] == actor
    assert audit.read_audit_log(root).ok


def test_a_committed_actor_reads_back_identically_from_the_manifest_and_the_audit_log(tmp_path):
    # The invariant the three-character refusal exists to protect, stated directly. Before the fix
    # `yaml.safe_dump` wrote U+0085 raw and `yaml.safe_load` folded it to a space, so the manifest
    # said "Alice Smith" while the audit event said "Alice<U+0085>Smith" -- and the commit
    # precondition that proves an operation was audited compared two values that no longer matched.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)

    result = commit.commit_workspace_change(
        root,
        layout=_layout(root),
        operation_type="workspace-validated",
        actor="Alice Smith",
        detail={},
    )

    assert result.ok, result.to_json()
    manifest = _workbench_fixtures.read_manifest(root)
    assert manifest["last_operation"]["actor"] == _events(root)[-1]["actor"]
    # And the very next commit -- which is what the precondition gates -- proceeds.
    again = commit.commit_workspace_change(
        root, layout=_layout(root), operation_type="workspace-validated", actor=ACTOR, detail={}
    )
    assert again.ok, again.to_json()


# --------------------------------------------------------------------------
# A second manifest-governed root (M3A-1 Task 2)
#
# The commit protocol was M2Da's and knew only `workspace.yaml`. M3A-1 adds a session root governed
# the same way, so the tests below drive `commit_workspace_change` over a layout that differs from
# `WorkspaceLayout` in **every** parameter the protocol reads -- manifest name, version key, schema,
# status set -- and carries an extra top-level key of its own. They are the proof that the four-step
# commit and its preconditions are root-agnostic rather than workspace-shaped, and that a layout's
# own manifest content survives a commit instead of being flattened to the four workspace keys.
# --------------------------------------------------------------------------

#: The schema `_RecordLayout` names. Inline and monkeypatched in rather than committed under
#: `schemas/`: it describes no assessment artifact and exists only to give this test's layout a
#: schema of its own, which is the property being tested (the protocol validates against
#: `layout.schema_name`, not against one module constant). `schemas/` is the repo's frozen contract
#: surface and a test fixture does not belong in it.
_RECORD_ROOT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "tag:tarandevich.org,2026:xavet:assessment:test-record-root:v1",
    "title": "A second manifest-governed root, for M3A-1 Task 2's root-agnosticism tests",
    "type": "object",
    "properties": {
        "record_version": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "minLength": 1},
        "objects": {"type": "object", "additionalProperties": {"type": "string"}},
        "binding": {"type": "object", "additionalProperties": True},
        "last_operation": {"type": "object", "additionalProperties": True},
    },
    "required": ["record_version", "status", "objects", "binding", "last_operation"],
    "unevaluatedProperties": False,
}

RECORD_MANIFEST_NAME = "record.yaml"
RECORD_SCHEMA_NAME = "test-record-root"
RECORD_STATUS_VALUES = frozenset({"opened", "sealed"})


@dataclass(frozen=True)
class _RecordLayout(ManifestLayout):
    """A manifest-governed root that is not a workspace, in every respect the protocol reads."""

    root: Path
    record_version: int
    status: str
    objects: dict
    #: The extra field the workspace has no analogue of -- a stand-in for a session's
    #: `plan_binding`, and the reason `to_manifest` is abstract rather than shared.
    binding: dict
    last_operation: Optional[dict] = None

    manifest_name = RECORD_MANIFEST_NAME
    schema_name = RECORD_SCHEMA_NAME
    status_values = RECORD_STATUS_VALUES

    def to_manifest(self, status, object_entries, last_operation):
        return {
            "record_version": self.record_version,
            "status": status,
            "objects": {**dict(self.objects), **dict(object_entries)},
            "binding": dict(self.binding),
            "last_operation": None if last_operation is None else dict(last_operation),
        }


@pytest.fixture
def record_schema(monkeypatch):
    """Resolve `RECORD_SCHEMA_NAME` to the inline schema above, leaving every other name alone."""
    real_load_schema = schema.load_schema

    def load(name):
        return _RECORD_ROOT_SCHEMA if name == RECORD_SCHEMA_NAME else real_load_schema(name)

    monkeypatch.setattr(schema, "load_schema", load)
    return _RECORD_ROOT_SCHEMA


def _record_root(tmp_path: Path) -> Path:
    root = tmp_path / "record-root"
    root.mkdir()
    (root / "objects").mkdir()
    return root


def _record_layout(root: Path, **overrides) -> _RecordLayout:
    kwargs = dict(
        root=root,
        record_version=3,
        status="opened",
        objects={},
        binding={"freeze_id": "frz-abc", "content_hashes": {"plan": "sha256:" + "0" * 64}},
        last_operation=None,
    )
    kwargs.update(overrides)
    return _RecordLayout(**kwargs)


def test_commit_drives_a_root_governed_by_a_second_manifest_layout(tmp_path, record_schema):
    root = _record_root(tmp_path)
    tracked = root / "objects" / f"note-{'a' * 64}.json"
    tracked.write_text("{}", encoding="utf-8")

    result = commit.commit_workspace_change(
        root,
        layout=_record_layout(root, objects={"kept": "objects/kept.json"}),
        operation_type="record-sealed",
        actor=ACTOR,
        detail={"why": "task 2"},
        updated_objects={"note": tracked},
        updated_status="sealed",
    )

    assert result.ok, result.to_json()
    manifest = result.data
    # The layout's own keys survived: neither flattened away nor replaced by the workspace's four.
    assert manifest["record_version"] == 3
    assert manifest["binding"] == {
        "freeze_id": "frz-abc",
        "content_hashes": {"plan": "sha256:" + "0" * 64},
    }
    # A status from this layout's set, which is disjoint from the workspace's, was accepted.
    assert manifest["status"] == "sealed"
    # Objects merged over the loaded ones, and recorded root-relative.
    assert manifest["objects"] == {
        "kept": "objects/kept.json",
        "note": f"objects/note-{'a' * 64}.json",
    }


def test_the_second_layout_writes_its_own_manifest_and_no_workspace_yaml(tmp_path, record_schema):
    root = _record_root(tmp_path)

    result = commit.commit_workspace_change(
        root,
        layout=_record_layout(root),
        operation_type="record-opened",
        actor=ACTOR,
        detail={},
    )

    assert result.ok, result.to_json()
    assert (root / RECORD_MANIFEST_NAME).is_file()
    assert not (root / WORKSPACE_MANIFEST_NAME).exists()

    written = yaml.safe_load((root / RECORD_MANIFEST_NAME).read_text(encoding="utf-8"))
    assert written == result.data

    # The audit entry is still a faithful copy of `last_operation` -- the guarantee the whole
    # protocol exists for, unchanged by which root it ran over.
    events = _events(root)
    assert len(events) == 1
    operation = written["last_operation"]
    assert events[0]["event_id"] == operation["operation_id"]
    assert events[0]["event_type"] == operation["operation_type"]
    for field in ("actor", "occurred_at", "detail"):
        assert events[0][field] == operation[field]


def test_the_second_layout_is_held_to_its_own_status_set(tmp_path, record_schema):
    root = _record_root(tmp_path)

    result = commit.commit_workspace_change(
        root,
        layout=_record_layout(root),
        operation_type="record-opened",
        actor=ACTOR,
        detail={},
        # A perfectly good *workspace* status, and not one of this root's.
        updated_status="reviewed",
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["unknown-workspace-status"]
    assert not (root / RECORD_MANIFEST_NAME).exists()


def test_the_second_layouts_manifest_is_validated_against_its_own_schema(tmp_path, record_schema):
    root = _record_root(tmp_path)

    class _Broken(_RecordLayout):
        def to_manifest(self, status, object_entries, last_operation):
            manifest = super().to_manifest(status, object_entries, last_operation)
            manifest.pop("binding")
            return manifest

    result = commit.commit_workspace_change(
        root,
        layout=_Broken(root=root, record_version=3, status="opened", objects={}, binding={}),
        operation_type="record-opened",
        actor=ACTOR,
        detail={},
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["workspace-manifest-invalid"]
    assert RECORD_SCHEMA_NAME in result.issues[0].message
    assert not (root / RECORD_MANIFEST_NAME).exists()
