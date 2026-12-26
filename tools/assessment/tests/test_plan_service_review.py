"""`review_plan`: the schema of the review record, the confirmed transition, and every refusal.

The claims are the two the plan's earlier review rounds fought hardest over:

- **Confirming is a state transition, not a side effect of reading.** `get_plan_review_view` leaves
  the workspace byte-identical however many times it is called; only `review_plan(confirmed=True)`
  moves it to `reviewed` and leaves a record. The tests assert both halves -- a refused review
  (unconfirmed, or over any issue at all) changes nothing at all, and a freshly built,
  never-reviewed bundle simply has no review record for a later freeze to match (round 1).
- **The record hashes the fixed six and is not itself among them** (round 2). One test computes the
  review record file's *own* content hash and asserts it appears nowhere in `content_hashes`; one
  drops an extra object into `generated/` and asserts the record still covers exactly six; one
  asserts the record's own path is `reviews/...`, never `generated/...`. Together they rule out both
  failure modes the round-2 review named: a self-referential hash, and a "hash everything in
  `generated/`" rule that would guarantee every later freeze saw a stale review.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import assessment_package_builder, schema
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._plan_workspace import (
    ACTOR,
    DETECTED_AT,
    _audit_lines,
    _codes,
    _manifest,
    _manifest_bytes,
    _record_path,
    _repoint_object_out_of_band,
    _stored,
    _tree_state,
)
from tools.assessment.workbench import commit, lock, plan_service, storage, workspace
from tools.assessment.workbench.plan_service import (
    GENERATED_ARTIFACT_NAMES,
    REVIEW_RECORD_OBJECT_NAME,
    REVIEW_RECORD_SCHEMA_NAME,
    build_plan,
    get_plan_review_view,
    review_plan,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

# --------------------------------------------------------------------------
# review-record.schema.json: the repo's own schema conventions, plus shape
# --------------------------------------------------------------------------


REVIEW_RECORD_SCHEMA_PATH = _epb_selection.ASSESSMENT_DIR / "schemas" / "review-record.schema.json"


def _review_record_schema() -> dict:
    return json.loads(REVIEW_RECORD_SCHEMA_PATH.read_text(encoding="utf-8"))


def _valid_review_record() -> dict:
    return {
        "review_id": "rev-0123456789abcdef",
        "reviewed_at": "2026-07-30T09:00:00Z",
        "actor": ACTOR,
        "content_hashes": dict.fromkeys(GENERATED_ARTIFACT_NAMES, "sha256:" + "a" * 64),
    }


def test_the_review_record_schema_uses_the_existing_assessment_tag_namespace():
    # Round 5 found a draft inventing a separate `...:workbench:` namespace alongside the single
    # `...:assessment:` one, which `test_schema_conventions.py::test_every_schema_id_is_unique_and_versioned`
    # forbids outright.
    assert (
        _review_record_schema()["$id"]
        == "tag:tarandevich.org,2026:xavet:assessment:review-record:v1"
    )


def _subschemas(node):
    """Every dict anywhere in `node` -- the same generic walk `test_schema_conventions.py` uses."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _subschemas(value)
    elif isinstance(node, list):
        for item in node:
            yield from _subschemas(item)


def test_the_review_record_schema_declares_no_enum_anywhere():
    # The repo-wide ban: closed value sets live in `catalog/vocabulary.yaml`, never in a schema. The
    # `content_hashes` key set and this record's role in the lifecycle are Python-side invariants.
    document = _review_record_schema()

    assert [node for node in _subschemas(document) if "enum" in node] == []


def test_every_object_subschema_of_the_review_record_schema_is_closed():
    document = _review_record_schema()

    assert [
        node
        for node in _subschemas(document)
        if node.get("type") == "object" and node.get("unevaluatedProperties") is not False
    ] == []


def test_the_review_record_schema_is_closed_and_requires_the_four_documented_fields():
    document = _review_record_schema()

    assert document["unevaluatedProperties"] is False
    assert sorted(document["required"]) == ["actor", "content_hashes", "review_id", "reviewed_at"]


def test_a_minimal_review_record_validates():
    result = schema.validate_data(
        _valid_review_record(), REVIEW_RECORD_SCHEMA_NAME, source_label="<test>"
    )

    assert result.ok, result.format_report()


@pytest.mark.parametrize("missing", ["review_id", "reviewed_at", "actor", "content_hashes"])
def test_a_review_record_missing_a_required_field_is_rejected(missing):
    record = _valid_review_record()
    del record[missing]

    assert not schema.validate_data(record, REVIEW_RECORD_SCHEMA_NAME, source_label="<test>").ok


def test_a_review_record_with_an_undeclared_property_is_rejected():
    record = {**_valid_review_record(), "reviewed_everything": True}

    assert not schema.validate_data(record, REVIEW_RECORD_SCHEMA_NAME, source_label="<test>").ok


@pytest.mark.parametrize(
    "bad_hash", ["a" * 64, "sha256:" + "a" * 63, "sha256:" + "A" * 64, "sha256:nothex"]
)
def test_a_review_record_with_a_malformed_content_hash_is_rejected(bad_hash):
    record = _valid_review_record()
    record["content_hashes"]["assessment_plan"] = bad_hash

    assert not schema.validate_data(record, REVIEW_RECORD_SCHEMA_NAME, source_label="<test>").ok


# --------------------------------------------------------------------------
# review_plan: the confirmed transition
# --------------------------------------------------------------------------


def test_review_plan_records_a_confirmed_review_of_a_clean_bundle(
    built_raw, raw_profile, epb_manifest
):
    root = built_raw()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    record = result.data["review"]
    assert record["actor"] == ACTOR
    assert record["review_id"].startswith(plan_service.REVIEW_ID_PREFIX)
    assert record["reviewed_at"].endswith("Z")
    assert result.data["profile_id"] == raw_profile["profile_id"]
    assert result.data["reference_id"] == epb_manifest["reference_id"]
    assert result.data["workspace"]["status"] == "reviewed"


def test_review_plan_of_a_materialized_bundle_is_also_confirmable(materialized_workspace):
    root = materialized_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert _manifest(root)["status"] == "reviewed"


def test_review_plan_result_is_a_plain_json_tree(built_raw):
    root = built_raw()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_the_review_record_is_persisted_verifiably_and_tracked_as_the_latest_review(built_raw):
    root = built_raw()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    # The pointer Task 15's freeze follows: one tracked object name, resolved like every other.
    path = _record_path(root)
    assert path.exists()
    # Read back through the verifying reader -- a review record edited after the fact must be
    # refused, not trusted, which is only possible because it is content-addressed like the rest.
    assert storage.read_content_addressed_object(path) == result.data["review"]
    assert result.data["review_record"]["object"] == REVIEW_RECORD_OBJECT_NAME
    assert (
        result.data["review_record"]["path"]
        == _manifest(root)["objects"][REVIEW_RECORD_OBJECT_NAME]
    )
    assert schema.validate_data(
        result.data["review"], REVIEW_RECORD_SCHEMA_NAME, source_label="<persisted>"
    ).ok


def test_the_recorded_hashes_are_the_persisted_artifacts_own_hashes(built_raw):
    root = built_raw()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    hashes = result.data["review"]["content_hashes"]
    for name in GENERATED_ARTIFACT_NAMES:
        assert hashes[name] == "sha256:" + storage.content_hash_hex(_stored(root, name)), name
        # And the same value the object's own filename already embeds.
        assert (
            hashes[name] == "sha256:" + Path(_manifest(root)["objects"][name]).stem.split("-")[-1]
        )


# --------------------------------------------------------------------------
# review_plan: the record hashes the fixed six, and is not one of them
# --------------------------------------------------------------------------


def test_the_review_record_lives_outside_generated(built_raw):
    root = built_raw()
    generated_before = sorted(p.name for p in (root / "generated").iterdir())

    assert review_plan(root, actor=ACTOR, confirmed=True).ok

    path = _record_path(root)
    assert path.parent == root / plan_service.REVIEWS_CATEGORY
    assert path.parent != root / "generated"
    # Nothing new landed in `generated/`: the record is not among the files it describes.
    assert sorted(p.name for p in (root / "generated").iterdir()) == generated_before


def test_the_review_record_does_not_hash_its_own_file(built_raw):
    # The round-2 finding, asserted directly: a record written among the files it hashes would have
    # to hash itself (impossible) or except itself (the guaranteed stale-review mismatch).
    root = built_raw()

    assert review_plan(root, actor=ACTOR, confirmed=True).ok

    path = _record_path(root)
    record = storage.read_content_addressed_object(path)
    own_hash = "sha256:" + storage.content_hash_hex(record)

    assert own_hash not in record["content_hashes"].values()
    # Stated as paths rather than hashes too: what the record covers is exactly the six generated
    # objects, and its own file is not one of them.
    objects = _manifest(root)["objects"]
    covered = {root / objects[name] for name in record["content_hashes"]}
    assert path not in covered
    assert covered == {root / objects[name] for name in GENERATED_ARTIFACT_NAMES}


def test_the_review_record_hashes_the_fixed_six_not_whatever_is_in_generated(built_raw):
    # "Everything in `generated/`" and "the six `GENERATED_ARTIFACT_NAMES`" are different rules, and
    # this is the test that tells them apart: an extra, untracked object in the directory.
    root = built_raw()
    stray = storage.write_content_addressed_object(
        root / "generated", "stray", {"not": "part of the bundle"}
    )
    assert stray.exists()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert set(result.data["review"]["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)
    assert len(result.data["review"]["content_hashes"]) == 6


# --------------------------------------------------------------------------
# review_plan: it is a real transition, committed and audited
# --------------------------------------------------------------------------


def test_review_plan_moves_the_workspace_to_reviewed_and_audits_it(built_raw):
    root = built_raw()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    manifest = _manifest(root)
    assert manifest["status"] == "reviewed"
    assert manifest["last_operation"]["operation_type"] == "plan-reviewed"
    assert manifest["last_operation"]["actor"] == ACTOR
    assert manifest["last_operation"]["detail"]["review_id"] == result.data["review"]["review_id"]
    assert (
        manifest["last_operation"]["detail"]["content_hashes"]
        == result.data["review"]["content_hashes"]
    )

    log = json.loads(_audit_lines(root)[-1])
    assert log["event_id"] == manifest["last_operation"]["operation_id"]
    assert log["event_type"] == "plan-reviewed"
    assert log["detail"] == manifest["last_operation"]["detail"]


def test_review_plan_commits_exactly_once_through_the_shared_protocol(built_raw, monkeypatch):
    root = built_raw()
    calls: list[dict] = []
    real_commit = commit.commit_workspace_change

    def _spy(commit_root, **kwargs):
        calls.append(kwargs)
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)

    assert review_plan(root, actor=ACTOR, confirmed=True).ok

    assert len(calls) == 1
    assert calls[0]["operation_type"] == "plan-reviewed"
    assert calls[0]["actor"] == ACTOR
    assert calls[0]["updated_status"] == "reviewed"
    assert list(calls[0]["updated_objects"]) == [REVIEW_RECORD_OBJECT_NAME]


def test_review_plan_acquires_the_lock_before_loading_and_inspects_that_layout(
    built_raw, monkeypatch
):
    # The freshness a review confirms must be re-derived *inside* the lock, over the layout loaded
    # there -- a load-then-lock review would confirm a bundle that could have moved in between.
    root = built_raw()
    order = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)
    loaded: list[object] = []
    inspected: list[object] = []
    spied_load = workspace._load_layout
    real_inspect = plan_service._inspect_plan

    def _load_spy(*args, **kwargs):
        layout = spied_load(*args, **kwargs)
        loaded.append(layout)
        return layout

    def _inspect_spy(layout):
        order.append("inspect")
        inspected.append(layout)
        return real_inspect(layout)

    monkeypatch.setattr(workspace, "_load_layout", _load_spy)
    monkeypatch.setattr(plan_service, "_inspect_plan", _inspect_spy)

    assert review_plan(root, actor=ACTOR, confirmed=True).ok

    assert order[:3] == ["lock", "load", "inspect"]
    # The very same layout, not a second load taken outside the lock.
    assert inspected[0] is loaded[0]


def test_review_plan_reuses_the_shared_inspection_rather_than_a_second_freshness_definition(
    built_raw, monkeypatch
):
    # One freshness definition, not two: the hashes recorded are the inspection's own, and the
    # renderers run exactly once (a review that re-rendered separately would run them twice).
    root = built_raw()
    calls: list[str] = []
    for renderer in (
        "render_operator_test_sheet",
        "render_control_point_list",
        "render_evidence_request",
    ):
        real = getattr(assessment_package_builder, renderer)

        def _spy(plan, _real=real, _name=renderer):
            calls.append(_name)
            return _real(plan)

        monkeypatch.setattr(assessment_package_builder, renderer, _spy)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert sorted(calls) == [
        "render_control_point_list",
        "render_evidence_request",
        "render_operator_test_sheet",
    ]
    assert result.data["review"]["content_hashes"] == {
        name: get_plan_review_view(root).data["artifacts"][name]["content_hash"]
        for name in GENERATED_ARTIFACT_NAMES
    }


def test_review_plan_releases_the_lock_it_took(built_raw):
    root = built_raw()

    assert review_plan(root, actor=ACTOR, confirmed=True).ok

    assert not lock.workspace_lock_path(root).exists()


def test_review_plan_is_refused_while_a_prior_operation_is_unaudited(built_raw, monkeypatch):
    root = built_raw()
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        review_plan(root, actor=ACTOR, confirmed=True)
    monkeypatch.undo()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["unaudited-prior-operation"]


# --------------------------------------------------------------------------
# review_plan: every refusal changes nothing at all
# --------------------------------------------------------------------------


def test_an_unconfirmed_review_changes_nothing(built_raw):
    root = built_raw()
    manifest_before = _manifest_bytes(root)
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=False)

    assert _codes(result) == ["confirmation-required"]
    assert "`xavet plan review --actor NAME --confirm`" in result.issues[0].message
    # It still shows what *would* be confirmed -- a refusal that hides the bundle helps nobody.
    assert set(result.data["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)
    assert result.data["status"] == "plan-generated"
    assert _manifest_bytes(root) == manifest_before
    assert _tree_state(root) == tree_before
    assert REVIEW_RECORD_OBJECT_NAME not in _manifest(root)["objects"]
    assert list((root / plan_service.REVIEWS_CATEGORY).iterdir()) == []


@pytest.mark.parametrize("confirmed", ["yes", 1, [1], {"confirmed": True}])
def test_a_truthy_non_boolean_confirmation_does_not_confirm(built_raw, confirmed):
    # A confirmation flag that arrived as an unparsed string must not authorize a consequential
    # action; only `True` does.
    root = built_raw()
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=confirmed)

    assert _codes(result) == ["confirmation-required"]
    assert _tree_state(root) == tree_before


@pytest.mark.parametrize(
    "tampered", ["operator_test_sheet", "control_point_list", "evidence_request"]
)
def test_a_stale_projection_blocks_the_review_and_changes_nothing(built_raw, tampered):
    root = built_raw()
    wrong = copy.deepcopy(_stored(root, tampered))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, tampered, wrong)
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["projection-mismatch"]
    assert _tree_state(root) == tree_before
    assert _manifest(root)["status"] == "plan-generated"


def test_a_refused_review_names_every_stale_projection(built_raw):
    root = built_raw()
    stale = ("operator_test_sheet", "evidence_request")
    for name in stale:
        wrong = copy.deepcopy(_stored(root, name))
        wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
        _repoint_object_out_of_band(root, name, wrong)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["projection-mismatch"] * 2
    assert {issue.location for issue in result.issues} == {f"objects.{name}" for name in stale}


def test_a_schema_invalid_persisted_plan_blocks_the_review_as_an_issue_not_an_exception(built_raw):
    # The caught `AssessmentPackageBuildError` blocks the transition like any other issue -- it must
    # not escape as a traceback, and it must not be silently ignored either.
    root = built_raw()
    _repoint_object_out_of_band(root, "assessment_plan", {"not": "an assessment plan"})
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "AssessmentPackageBuildError" in result.issues[0].message
    assert _tree_state(root) == tree_before


def test_an_edited_in_place_artifact_blocks_the_review(built_raw):
    root = built_raw()
    path = root / _manifest(root)["objects"]["reference_input_payload"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"] = []
    path.write_text(json.dumps(payload), encoding="utf-8")
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["content-hash-mismatch"]
    assert result.data is None
    assert _tree_state(root) == tree_before


def test_a_cross_document_integrity_failure_blocks_the_review(built_raw):
    root = built_raw()
    wrong_plan = copy.deepcopy(_stored(root, "assessment_plan"))
    wrong_plan["reference_ref"]["version"] = "9.9.9-tampered"
    _repoint_object_out_of_band(root, "assessment_plan", wrong_plan)
    for name, projection in plan_service.render_projections(wrong_plan).items():
        _repoint_object_out_of_band(root, name, projection)
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["assessment-plan-reference-ref-mismatch"]
    assert _tree_state(root) == tree_before


def test_a_review_record_that_is_not_valid_is_refused_before_it_is_written(built_raw):
    root = built_raw()
    tree_before = _tree_state(root)

    result = review_plan(root, actor="", confirmed=True)

    assert _codes(result) == ["review-record-invalid"]
    assert _tree_state(root) == tree_before


def test_a_broken_bundle_is_reported_before_the_missing_confirmation_of_its_review(built_raw):
    root = built_raw()
    wrong = copy.deepcopy(_stored(root, "control_point_list"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "control_point_list", wrong)

    result = review_plan(root, actor=ACTOR, confirmed=False)

    assert _codes(result) == ["projection-mismatch"]
    assert set(result.data["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)


def test_review_plan_before_build_plan_has_run_reports_plan_not_built(raw_workspace):
    # Round 1's hole, from the other side: a never-built (and so never-reviewed) workspace has
    # nothing to confirm, and therefore nothing for a later freeze to match against.
    root = raw_workspace()

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["plan-not-built"]
    assert REVIEW_RECORD_OBJECT_NAME not in _manifest(root)["objects"]


def test_a_built_but_never_reviewed_bundle_tracks_no_review_record(built_raw):
    # `get_plan_review_view` is not a confirmation: calling it, however many times, leaves the
    # workspace exactly where `build_plan` left it (the round-1 finding).
    root = built_raw()

    assert get_plan_review_view(root).ok
    assert get_plan_review_view(root).ok

    assert _manifest(root)["status"] == "plan-generated"
    assert REVIEW_RECORD_OBJECT_NAME not in _manifest(root)["objects"]


def test_review_plan_refuses_a_frozen_workspace(built_raw):
    root = built_raw()
    manifest = _manifest(root)
    manifest["status"] = "frozen"
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)
    tree_before = _tree_state(root)

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-frozen"]
    assert _tree_state(root) == tree_before


def test_review_plan_reports_a_missing_workspace_rather_than_a_lock_failure(tmp_path):
    result = review_plan(tmp_path / "nowhere", actor=ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-not-found"]


def test_review_plan_refuses_a_workspace_another_process_holds_the_lock_on(built_raw):
    root = built_raw()
    lock.workspace_lock_path(root).write_text(
        json.dumps({"pid": 1, "hostname": "some-other-host", "acquired_at": DETECTED_AT}),
        encoding="utf-8",
    )

    result = review_plan(root, actor=ACTOR, confirmed=True)

    assert _codes(result) == ["workspace-locked"]


# --------------------------------------------------------------------------
# review_plan: a rebuild invalidates a review, and a re-confirm records the new content
# --------------------------------------------------------------------------


def test_a_rebuild_moves_the_workspace_back_out_of_reviewed(built_raw):
    root = built_raw()
    assert review_plan(root, actor=ACTOR, confirmed=True).ok
    assert _manifest(root)["status"] == "reviewed"

    assert build_plan(root, actor=ACTOR, detected_at="2026-07-31T12:00:00Z").ok

    # `build_plan` re-applies `plan-generated` on every build, rebuild included -- so a review of
    # the previous bundle can never stand in for a review of this one.
    assert _manifest(root)["status"] == "plan-generated"


def test_a_second_confirm_after_a_rebuild_records_the_new_content_not_the_stale_one(
    materialized_workspace,
):
    # The materialized `incomplete-profile` is the one committed fixture that produces
    # `assessability_finding_drafts`, so a rebuild under a different `detected_at` genuinely changes
    # the bundle's content -- which is what makes "the new record, not the stale one" testable.
    root = materialized_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok
    first = review_plan(root, actor=ACTOR, confirmed=True)
    assert first.ok, first.to_json()
    first_path = _record_path(root)

    # A rebuild with a different `detected_at` genuinely changes the bundle's content.
    assert build_plan(root, actor=ACTOR, detected_at="2026-07-31T12:00:00Z").ok
    second = review_plan(root, actor="assessor-2", confirmed=True)

    assert second.ok, second.to_json()
    assert second.data["review"]["review_id"] != first.data["review"]["review_id"]
    assert second.data["review"]["actor"] == "assessor-2"
    assert second.data["review"]["content_hashes"] != first.data["review"]["content_hashes"], (
        "the rebuild must have changed the content for this test to mean anything"
    )
    # The new record describes what is on disk *now*.
    for name in GENERATED_ARTIFACT_NAMES:
        assert second.data["review"]["content_hashes"][name] == "sha256:" + (
            storage.content_hash_hex(_stored(root, name))
        )
    # The tracked pointer moved to the new record; the old file is left where it was, referenced
    # by nothing.
    second_path = _record_path(root)
    assert second_path != first_path
    assert first_path.exists()
    assert storage.read_content_addressed_object(first_path) == first.data["review"]


def test_two_confirms_of_an_unchanged_bundle_each_record_their_own_act(built_raw):
    # A review is an act by an actor at an instant, not a function of content: confirming twice
    # records twice, and both entries reach the audit trail.
    root = built_raw()
    lines_before = len(_audit_lines(root))

    first = review_plan(root, actor=ACTOR, confirmed=True)
    second = review_plan(root, actor="assessor-2", confirmed=True)

    assert first.ok and second.ok, (first.to_json(), second.to_json())
    assert first.data["review"]["review_id"] != second.data["review"]["review_id"]
    assert first.data["review"]["content_hashes"] == second.data["review"]["content_hashes"]
    assert len(_audit_lines(root)) == lines_before + 2
    assert _record_path(root) == root / _manifest(root)["objects"][REVIEW_RECORD_OBJECT_NAME]
    assert storage.read_content_addressed_object(_record_path(root)) == second.data["review"]


# --------------------------------------------------------------------------
# review_plan: signature and call style
# --------------------------------------------------------------------------


def test_review_plan_takes_a_root_and_never_a_caller_held_layout():
    parameters = inspect.signature(review_plan).parameters

    assert list(parameters)[0] == "root"
    assert "layout" not in parameters
    assert parameters["actor"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["confirmed"].kind is inspect.Parameter.KEYWORD_ONLY


def test_review_plan_is_a_separate_public_function_from_the_read_only_view():
    # Not a flag on the view, not a side effect of it: two functions, one of which mutates.
    assert review_plan is not get_plan_review_view
    assert "confirmed" not in inspect.signature(get_plan_review_view).parameters


def test_review_plan_calls_its_collaborators_through_module_attributes():
    source = Path(plan_service.__file__).read_text(encoding="utf-8")

    for expected in (
        "lock.acquire_workspace_lock(",
        "workspace._load_layout(",
        "storage.write_content_addressed_object(",
        "commit.commit_workspace_change(",
        "commit._now_utc_iso(",
    ):
        assert expected in source, expected
    for forbidden in (
        "import commit_workspace_change",
        "import write_content_addressed_object",
    ):
        assert forbidden not in source, forbidden
