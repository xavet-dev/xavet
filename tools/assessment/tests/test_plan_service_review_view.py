"""`get_plan_review_view`: the clean bundle, the re-derivation, and what it refuses to review.

The central claim is that **review re-derives rather than hashes**, and the tests prove it with two
constructions that are deliberately each other's opposite:

- a projection **replaced by a different, internally consistent object** -- computed wrong on
  purpose, written under its own correct hash-suffixed path, with `workspace.yaml.objects` repointed
  at it by a direct manifest write that bypasses `commit_workspace_change` entirely. It passes
  `storage.read_content_addressed_object` by construction (the file really does hash to what its own
  name claims) and is caught **only** by re-deriving the projections from the plan;
- an artifact **edited in place**, its bytes changed under an unchanged filename. It is caught by
  the storage layer's content-address check, and a re-derivation alone would never see it -- the
  test asserts exactly that, by showing the freshly rendered projections still match while the read
  is refused.

Together those two are the independence claim the plan's round-5 review demanded be asserted
explicitly, not merely described.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import assessment_package_builder, assessment_plan_integrity
from tools.assessment.tests._plan_workspace import (
    ACTOR,
    DETECTED_AT,
    _codes,
    _manifest,
    _manifest_bytes,
    _repoint_object_out_of_band,
    _stored,
    _tree_state,
)
from tools.assessment.tests._workspaces import _initialized as _init
from tools.assessment.workbench import lock, plan_service, storage
from tools.assessment.workbench.plan_service import (
    GENERATED_ARTIFACT_NAMES,
    build_plan,
    get_plan_review_view,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

# --------------------------------------------------------------------------
# get_plan_review_view: the clean bundle
# --------------------------------------------------------------------------


def test_review_view_returns_the_six_artifacts_of_a_clean_bundle(
    built_raw, raw_profile, epb_manifest
):
    root = built_raw()

    result = get_plan_review_view(root)

    assert result.ok, result.to_json()
    assert result.data["status"] == "plan-generated"
    assert result.data["profile_id"] == raw_profile["profile_id"]
    assert result.data["reference_id"] == epb_manifest["reference_id"]
    assert set(result.data["artifacts"]) == set(GENERATED_ARTIFACT_NAMES)

    manifest = _manifest(root)
    for name in GENERATED_ARTIFACT_NAMES:
        entry = result.data["artifacts"][name]
        assert entry["object"] == name
        assert entry["path"] == manifest["objects"][name]
        # The hash is the one the object's own filename embeds -- read back, not remembered.
        assert entry["content_hash"] == "sha256:" + Path(entry["path"]).stem.split("-")[-1]
        assert entry["content"] == _stored(root, name)


def test_review_view_of_a_materialized_bundle_is_also_clean(materialized_workspace):
    root = materialized_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    result = get_plan_review_view(root)

    assert result.ok, result.to_json()
    assert result.data["artifacts"]["assessment_plan"]["content"] == _stored(
        root, "assessment_plan"
    )


def test_review_view_result_is_a_plain_json_tree(built_raw):
    root = built_raw()

    result = get_plan_review_view(root)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


# --------------------------------------------------------------------------
# get_plan_review_view: it re-derives, it does not merely hash
# --------------------------------------------------------------------------


def test_review_view_re_runs_the_three_renderers_on_every_call(built_raw, monkeypatch):
    # The distinguishing behaviour: a hash-only review would read the recorded hashes and call no
    # renderer at all.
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

    assert get_plan_review_view(root).ok

    assert sorted(calls) == [
        "render_control_point_list",
        "render_evidence_request",
        "render_operator_test_sheet",
    ]


@pytest.mark.parametrize(
    "tampered", ["operator_test_sheet", "control_point_list", "evidence_request"]
)
def test_a_tampered_projection_is_caught_by_re_derivation(built_raw, tampered):
    root = built_raw()
    assert get_plan_review_view(root).ok, "the bundle must start clean for this to mean anything"

    # Step 1: a deliberately *wrong* projection -- not what this workspace's real `assessment_plan`
    # renders to. Steps 2 and 3 are the helper's.
    wrong = copy.deepcopy(_stored(root, tampered))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    assert wrong != _stored(root, tampered)
    _repoint_object_out_of_band(root, tampered, wrong)

    result = get_plan_review_view(root)

    assert _codes(result) == ["projection-mismatch"]
    assert result.issues[0].location == f"objects.{tampered}"
    # The view still shows what is there -- a review that hides the bundle it objects to is useless.
    assert result.data["artifacts"][tampered]["content"] == wrong


def test_the_tampered_projection_passes_the_storage_layer_check_it_is_independent_of(built_raw):
    # Independence, direction one: the substituted object is internally consistent, so Task 3's
    # content-address verification accepts it without complaint. Only re-derivation catches it.
    root = built_raw()
    wrong = copy.deepcopy(_stored(root, "control_point_list"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    path = _repoint_object_out_of_band(root, "control_point_list", wrong)

    # No raise: the file really does hash to the value its own filename claims.
    assert storage.read_content_addressed_object(path) == wrong

    result = get_plan_review_view(root)

    assert "content-hash-mismatch" not in _codes(result)
    assert _codes(result) == ["projection-mismatch"]


def test_an_edited_in_place_artifact_is_caught_by_the_storage_check_re_derivation_cannot_see(
    built_raw,
):
    # Independence, direction two: bytes changed under an unchanged filename. The projections still
    # follow from the plan -- asserted here directly -- so re-derivation alone would report nothing;
    # the content-address check is what refuses the read.
    root = built_raw()
    plan = _stored(root, "assessment_plan")
    fresh = plan_service.render_projections(plan)
    for name in plan_service.PROJECTION_ARTIFACT_NAMES:
        assert fresh[name] == _stored(root, name), name

    path = root / _manifest(root)["objects"]["reference_input_payload"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"] = []
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = get_plan_review_view(root)

    assert _codes(result) == ["content-hash-mismatch"]
    assert result.data is None


def test_a_schema_invalid_persisted_plan_is_caught_as_an_issue_not_an_exception(
    built_raw, monkeypatch
):
    # Reached by the same three-step construction: an object that is perfectly self-consistent and
    # is simply not an assessment plan. Every renderer schema-validates its input first, so this is
    # `AssessmentPackageBuildError` -- which the review path catches at its own boundary, not only
    # `build_plan` at its.
    root = built_raw()
    _repoint_object_out_of_band(root, "assessment_plan", {"not": "an assessment plan"})

    integrity_calls: list[object] = []
    monkeypatch.setattr(
        assessment_plan_integrity,
        "validate_assessment_plan_integrity",
        lambda *args, **kwargs: integrity_calls.append(kwargs) or [],
    )

    result = get_plan_review_view(root)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "AssessmentPackageBuildError" in result.issues[0].message
    # The cross-document check is not run over a document the renderers already refused: one
    # diagnosis of a broken plan, not a second derived from it.
    assert integrity_calls == []


def test_the_review_path_catches_the_package_build_error_by_name():
    source = Path(plan_service.__file__).read_text(encoding="utf-8")

    # Round 5 found this exception class named only at `build_plan`'s boundary. It must be named at
    # the re-derivation's too -- twice in this module, once per boundary.
    assert source.count("except assessment_package_builder.AssessmentPackageBuildError") == 2


# --------------------------------------------------------------------------
# get_plan_review_view: validate_assessment_plan_integrity
# --------------------------------------------------------------------------


def test_review_view_surfaces_plan_integrity_issues(built_raw):
    root = built_raw()
    # A plan that stays schema-valid and stays consistent with its own projections (they are
    # re-rendered from it below), but no longer agrees with the reference material it names -- so
    # the *only* thing that can catch it is the cross-document integrity check.
    wrong_plan = copy.deepcopy(_stored(root, "assessment_plan"))
    wrong_plan["reference_ref"]["version"] = "9.9.9-tampered"
    _repoint_object_out_of_band(root, "assessment_plan", wrong_plan)
    for name, projection in plan_service.render_projections(wrong_plan).items():
        _repoint_object_out_of_band(root, name, projection)

    result = get_plan_review_view(root)

    assert _codes(result) == ["assessment-plan-reference-ref-mismatch"]
    assert result.issues[0].location == "objects.assessment_plan"
    assert "9.9.9-tampered" in result.issues[0].message


def test_the_integrity_check_is_run_over_the_persisted_documents(
    built_raw, monkeypatch, raw_profile
):
    root = built_raw()
    seen: list[dict] = []
    real = assessment_plan_integrity.validate_assessment_plan_integrity

    def _spy(assessment_plan, **kwargs):
        seen.append({"assessment_plan": assessment_plan, **kwargs})
        return real(assessment_plan, **kwargs)

    monkeypatch.setattr(assessment_plan_integrity, "validate_assessment_plan_integrity", _spy)

    assert get_plan_review_view(root).ok

    assert len(seen) == 1
    # The developer package it is judged against is the bundle's *own* persisted pair, not the
    # imported reference material and not a freshly rebuilt one.
    assert seen[0]["assessment_plan"] == _stored(root, "assessment_plan")
    assert seen[0]["developer_package_manifest"] == _stored(root, "reference_input_manifest")
    assert seen[0]["developer_package_payload"] == _stored(root, "reference_input_payload")
    assert seen[0]["profile"] == raw_profile
    assert seen[0]["generation_rules"] is None


def test_a_reference_input_document_tampered_into_another_shape_is_reported_not_raised(built_raw):
    # The integrity check indexes straight into `selected_facts[].canonical_id`; a document tampered
    # into a different shape must be reported before it gets there, never raise out of a public
    # service boundary.
    root = built_raw()
    _repoint_object_out_of_band(root, "reference_input_manifest", {"not": "a manifest"})

    result = get_plan_review_view(root)

    assert "reference-input-manifest-invalid" in _codes(result)
    assert result.data["artifacts"]["reference_input_manifest"]["content"] == {"not": "a manifest"}


# --------------------------------------------------------------------------
# get_plan_review_view: it mutates nothing, and refuses what it cannot review
# --------------------------------------------------------------------------


def test_review_view_mutates_nothing(built_raw, monkeypatch):
    root = built_raw()
    manifest_before = _manifest_bytes(root)
    tree_before = _tree_state(root)

    def _no_lock(*args, **kwargs):
        raise AssertionError("get_plan_review_view is a pure read and must take no lock")

    monkeypatch.setattr(lock, "acquire_workspace_lock", _no_lock)

    assert get_plan_review_view(root).ok

    assert _manifest_bytes(root) == manifest_before
    assert _tree_state(root) == tree_before
    # Not even the transient lock file, which the spy above would already have caught.
    assert not lock.workspace_lock_path(root).exists()


def test_review_view_mutates_nothing_even_when_it_finds_problems(built_raw):
    root = built_raw()
    wrong = copy.deepcopy(_stored(root, "evidence_request"))
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "evidence_request", wrong)
    manifest_before = _manifest_bytes(root)
    tree_before = _tree_state(root)

    result = get_plan_review_view(root)

    assert _codes(result) == ["projection-mismatch"]
    # Detects, never fixes -- the same discipline `validate_workspace` follows.
    assert _manifest_bytes(root) == manifest_before
    assert _tree_state(root) == tree_before


def test_review_view_before_build_plan_has_run_reports_plan_not_built(raw_workspace):
    root = raw_workspace()

    result = get_plan_review_view(root)

    assert _codes(result) == ["plan-not-built"]
    assert result.data is None


def test_review_view_of_a_bundle_missing_one_artifact_reports_plan_not_built(built_raw):
    root = built_raw()
    manifest = _manifest(root)
    del manifest["objects"]["control_point_list"]
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)

    result = get_plan_review_view(root)

    assert _codes(result) == ["plan-not-built"]
    assert "control_point_list" in result.issues[0].message


def test_review_view_of_an_empty_workspace_reports_plan_not_built(tmp_path):
    result = get_plan_review_view(_init(tmp_path))

    assert _codes(result) == ["plan-not-built"]


def test_review_view_reports_a_missing_workspace(tmp_path):
    result = get_plan_review_view(tmp_path / "nowhere")

    assert _codes(result) == ["workspace-not-found"]


def test_review_view_takes_a_root_and_nothing_else():
    parameters = inspect.signature(get_plan_review_view).parameters

    assert list(parameters) == ["root"]


def test_review_view_calls_its_collaborators_through_module_attributes():
    source = Path(plan_service.__file__).read_text(encoding="utf-8")

    for expected in (
        "assessment_plan_integrity.validate_assessment_plan_integrity(",
        "assessment_package_builder.render_operator_test_sheet(",
        "storage.read_content_addressed_object(",
        "intake_service.load_reference_material(",
    ):
        assert expected in source, expected
    for forbidden in (
        "import validate_assessment_plan_integrity",
        "import read_content_addressed_object",
    ):
        assert forbidden not in source, forbidden
