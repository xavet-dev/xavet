"""`tools/assessment/workbench/plan_service.py` and `plan_freeze_service.py` unit tests.

`build_plan` is where the workbench finally calls the frozen M2c2 deterministic core, so these
tests are written against the *real* core and the *real*, committed EPB fixtures throughout -- no
stubbed builder, no hand-written assessment plan. What they pin down:

1. **Both intake modes reach the core, and the mode comes from what intake recorded.** The
   raw-mode flow (`g0-chat-only`, whose selected facts need no ARXML resolution) and the
   materialized-mode flow (`incomplete-profile`, the ARXML-dependent architecture-scope profile,
   imported from the committed M2b2 manifest/payload pair) both produce the full six-artifact
   bundle. The materialized flow is the one that matters most: it proves M3's primary scenario is
   buildable with **no `arxml_resolver` at all**, which is only true because `plan_assessment`
   never reads `source_docs`/`arxml_resolver`. A spy asserts the branch is taken via
   `intake_service.load_reference_material`'s `mode`, not re-derived here.
2. **`finding_attribution` is derived exactly as the plan specifies, and is reference-neutral.**
   Each `finding_id` equals its draft's `applicability.finding_draft_key`, `detected_by` equals the
   caller's `actor`, and one `detected_at` is shared by every finding in the call. The comparison
   is made against keys computed by a live `plan_assessment` + `finding_draft_key` call, never
   against a hard-coded id map -- copying
   `test_assessment_package_builder_epb.py::_finding_attribution_for` is exactly what the plan's
   round-5 review forbade.
3. **`detected_at` is load-bearing, in both directions.** Two builds with the same explicit
   `detected_at` are byte-identical; two with *different* values differ. Only the pair proves the
   parameter is real rather than decorative -- the first assertion alone would also pass for a
   `detected_at` that was ignored entirely.
4. **All three deterministic-core exception classes become issues.** One test per class, each
   triggered by a genuine reference-material problem rather than a patched-in raise: an invariant-
   violating profile (`PlanAssessmentError`), an insufficient `source_docs` set
   (`ReferenceInputBuildError`), a materialized package bound to a different profile
   (`AssessmentPackageBuildError`). An ordinary bad input must never leave a traceback at a public
   service boundary.
5. **The workbench's own disciplines still hold here.** Lock before load; one commit; six
   content-addressed objects under `generated/`; a frozen workspace refused; every collaborator
   called through its module attribute so the spies above are not silently defeated.

This file covers `build_plan`, and the recursive stages that both modules run over outside trees.
The rest of the group has its own files:

- `test_plan_service_review_view.py`: `get_plan_review_view` (Task 13);
- `test_plan_service_review.py`: `review_plan` and the schema of its record (Task 14);
- `test_plan_service_freeze.py`: `freeze_plan`.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from tools.assessment import (
    applicability,
    assessment_package_builder,
    assessment_plan_integrity,
    assessment_planner,
    catalog_loader,
)
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._plan_workspace import (
    ACTOR,
    DETECTED_AT,
    _codes,
    _freeze_record,
    _frozen_dir,
    _frozen_state,
    _manifest,
    _manifest_bytes,
    _materialized_workspace,
    _raw_workspace,
    _stored,
    _tree_state,
)
from tools.assessment.tests._workspaces import _initialized as _init
from tools.assessment.workbench import (
    commit,
    frozen_bundle,
    intake_service,
    lock,
    plan_freeze_service,
    plan_service,
    storage,
    workspace,
)
from tools.assessment.workbench.intake_service import MATERIALIZED_MODE, RAW_MODE, import_profile
from tools.assessment.workbench.plan_service import (
    GENERATED_ARTIFACT_NAMES,
    build_plan,
    get_plan_review_view,
    review_plan,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _live_attribution_keys(profile, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs) -> list:
    """The `finding_draft_key`s a *live* `plan_assessment` call produces for `profile`.

    Computed here rather than hard-coded: the key embeds the full canonical digest of the draft's
    own content, so a literal would be both unreadable and a silent second definition of what the
    core produces.
    """
    planning_result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=source_docs,
        rules=catalog_loader.load_reference_selection_rules(),
        generation_rules=None,
        arxml_resolver=None,
    )
    return [
        applicability.finding_draft_key(draft)
        for draft in planning_result["assessability_finding_drafts"]
    ]


# --------------------------------------------------------------------------
# the workspaces these tests run on
# --------------------------------------------------------------------------


def test_every_workspace_a_factory_makes_is_independent_of_the_others_and_of_its_template(
    raw_workspace, materialized_workspace, built_raw, reviewed_raw, reviewed_materialized
):
    for make in (
        raw_workspace,
        materialized_workspace,
        built_raw,
        reviewed_raw,
        reviewed_materialized,
    ):
        changed, other = make(), make()
        before = _tree_state(other)
        assert _tree_state(changed) == before

        for path in [path for path in changed.rglob("*") if path.is_file()]:
            path.write_bytes(b"changed")
        (changed / "added").write_bytes(b"added")

        assert _tree_state(other) == before
        # A third copy shows the template as it is now.
        assert _tree_state(make()) == before


# --------------------------------------------------------------------------
# the artifact-name contract Tasks 13-15 read
# --------------------------------------------------------------------------


def test_generated_artifact_names_are_the_documented_six():
    assert GENERATED_ARTIFACT_NAMES == (
        "assessment_plan",
        "reference_input_manifest",
        "reference_input_payload",
        "operator_test_sheet",
        "control_point_list",
        "evidence_request",
    )
    assert len(set(GENERATED_ARTIFACT_NAMES)) == 6
    assert set(plan_service.PROJECTION_ARTIFACT_NAMES) < set(GENERATED_ARTIFACT_NAMES)


# --------------------------------------------------------------------------
# raw mode: the full six-artifact bundle, end to end through the real core
# --------------------------------------------------------------------------


def test_raw_mode_builds_and_persists_the_six_artifact_bundle(raw_workspace, raw_profile):
    root = raw_workspace()

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert result.ok, result.to_json()
    assert result.data["mode"] == RAW_MODE
    assert result.data["profile_id"] == raw_profile["profile_id"]
    assert set(result.data["artifacts"]) == set(GENERATED_ARTIFACT_NAMES)

    manifest = _manifest(root)
    for name in GENERATED_ARTIFACT_NAMES:
        relative = manifest["objects"][name]
        assert relative.startswith("generated/"), relative
        assert Path(relative).name.startswith(f"{name}-")
        assert (root / relative).is_file()
        # Read back through the verifying reader: the bytes still hash to what the name claims.
        assert _stored(root, name) is not None
        assert result.data["artifacts"][name]["path"] == relative
        assert result.data["artifacts"][name]["content_hash"].startswith("sha256:")


def test_raw_mode_bundle_equals_a_live_core_build(
    raw_workspace, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # The service contributes no assessment logic: what it persists is what M2c2's own primary
    # entry point returns for the same inputs, document for document.
    root = raw_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    expected = assessment_package_builder.build_assessment_package_from_profile(
        raw_profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=catalog_loader.load_reference_selection_rules(),
        generation_rules=None,
        arxml_resolver=None,
        finding_attribution={},
    )

    for name in ("assessment_plan", "reference_input_manifest", "reference_input_payload"):
        assert _stored(root, name) == expected[name], name


def test_the_three_projections_are_the_real_renderers_output(raw_workspace):
    root = raw_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok
    plan = _stored(root, "assessment_plan")

    assert _stored(root, "operator_test_sheet") == (
        assessment_package_builder.render_operator_test_sheet(plan)
    )
    assert _stored(root, "control_point_list") == (
        assessment_package_builder.render_control_point_list(plan)
    )
    assert _stored(root, "evidence_request") == (
        assessment_package_builder.render_evidence_request(plan)
    )


def test_each_renderer_is_called_exactly_once_through_the_module_attribute(
    raw_workspace, monkeypatch
):
    root = raw_workspace()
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

        # Patched on the module object: a `from ... import render_*` binding in the service would
        # defeat this spy and make the assertion vacuous.
        monkeypatch.setattr(assessment_package_builder, renderer, _spy)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert sorted(calls) == [
        "render_control_point_list",
        "render_evidence_request",
        "render_operator_test_sheet",
    ]


# --------------------------------------------------------------------------
# materialized mode: an ARXML-dependent profile, built with no resolver at all
# --------------------------------------------------------------------------


def test_materialized_mode_builds_an_arxml_dependent_profile_without_a_resolver(
    materialized_workspace, materialized_profile
):
    root = materialized_workspace()

    # No `arxml_resolver` argument at all -- the whole point of the materialized seam.
    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert result.ok, result.to_json()
    assert result.data["mode"] == MATERIALIZED_MODE
    assert set(result.data["artifacts"]) == set(GENERATED_ARTIFACT_NAMES)

    plan = _stored(root, "assessment_plan")
    # The real, verified numbers for this profile against the real EPB reference.
    assert len(plan["test_cases"]) == 2
    assert len(plan["assessability_findings"]) == 3
    assert plan["scope_ref"]["profile_id"] == materialized_profile["profile_id"]
    assert "architecture" in plan["scope_ref"]["layers"]


def test_materialized_mode_carries_the_imported_package_through_unchanged(
    materialized_workspace, materialized_pair
):
    # The mode's whole premise: the reference-input package was built elsewhere and is *not* rebuilt
    # here. Persisting anything other than the imported documents would mean it had been.
    root = materialized_workspace()

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert _stored(root, "reference_input_manifest") == materialized_pair[0]
    assert _stored(root, "reference_input_payload") == materialized_pair[1]


def test_materialized_mode_equals_a_live_lower_level_core_build(
    materialized_workspace,
    materialized_profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    materialized_pair,
):
    root = materialized_workspace()
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    planning_result = assessment_planner.plan_assessment(
        materialized_profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs={},
        rules=catalog_loader.load_reference_selection_rules(),
        generation_rules=None,
        arxml_resolver=None,
    )
    attribution = {
        applicability.finding_draft_key(draft): {
            "finding_id": applicability.finding_draft_key(draft),
            "detected_by": ACTOR,
            "detected_at": DETECTED_AT,
            "evidence_refs": (),
        }
        for draft in planning_result["assessability_finding_drafts"]
    }
    expected = assessment_package_builder.build_assessment_plan(
        planning_result,
        profile=materialized_profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        finding_attribution=attribution,
        developer_package_manifest=materialized_pair[0],
        developer_package_payload=materialized_pair[1],
        generation_rules=None,
    )

    assert _stored(root, "assessment_plan") == expected


def test_the_mode_comes_from_the_shared_reference_reader(materialized_workspace, monkeypatch):
    root = materialized_workspace()
    reads: list[object] = []
    real_load = intake_service.load_reference_material

    def _spy(layout):
        material = real_load(layout)
        reads.append(material["mode"])
        return material

    monkeypatch.setattr(intake_service, "load_reference_material", _spy)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert result.ok, result.to_json()
    # Exactly one read, through Task 10's shared reader -- not a second, independently-written
    # `objects["reference_material"]` lookup, and not a mode re-derived from which fields happen to
    # be present.
    assert reads == [MATERIALIZED_MODE]
    assert result.data["mode"] == MATERIALIZED_MODE


def test_the_profile_is_read_through_the_shared_intake_reader(raw_workspace, monkeypatch):
    root = raw_workspace()
    reads: list[object] = []
    real_load = intake_service.load_profile

    def _spy(layout):
        reads.append(layout)
        return real_load(layout)

    monkeypatch.setattr(intake_service, "load_profile", _spy)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert len(reads) == 1
    assert isinstance(reads[0], workspace.WorkspaceLayout)


# --------------------------------------------------------------------------
# the finding_attribution derivation
# --------------------------------------------------------------------------


def test_every_finding_id_equals_its_own_finding_draft_key(
    materialized_workspace, materialized_profile, epb_manifest, epb_rpc, epb_manifest_bytes
):
    root = materialized_workspace()
    expected_keys = _live_attribution_keys(
        materialized_profile, epb_manifest, epb_rpc, epb_manifest_bytes, {}
    )
    assert len(expected_keys) == 3, "the fixture must produce drafts for this test to mean anything"

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    findings = _stored(root, "assessment_plan")["assessability_findings"]
    # `finding_id` reuses the key directly: no separate minting scheme, no randomness.
    assert [finding["id"] for finding in findings] == expected_keys


def test_detected_by_is_the_caller_and_detected_at_is_shared_by_every_finding(
    materialized_workspace,
):
    root = materialized_workspace()

    result = build_plan(root, actor="assessor-42", detected_at=DETECTED_AT)

    assert result.ok, result.to_json()
    findings = _stored(root, "assessment_plan")["assessability_findings"]
    assert len(findings) == 3
    assert {finding["detected_by"] for finding in findings} == {"assessor-42"}
    # One instant, captured once, shared by all three -- not one `now()` per draft.
    assert {finding["detected_at"] for finding in findings} == {DETECTED_AT}
    assert result.data["detected_at"] == DETECTED_AT


def test_an_omitted_detected_at_is_still_one_shared_instant(materialized_workspace):
    root = materialized_workspace()

    result = build_plan(root, actor=ACTOR)

    assert result.ok, result.to_json()
    findings = _stored(root, "assessment_plan")["assessability_findings"]
    assert len({finding["detected_at"] for finding in findings}) == 1
    assert result.data["detected_at"] == findings[0]["detected_at"]


def test_derive_finding_attribution_is_reference_neutral():
    # Fed a synthetic planning result, the derivation maps whatever drafts it is given: it reads no
    # rule id, no layer and no operation, so no reference-specific knowledge can hide in it.
    drafts = applicability.find_missing_mandatory_fields(
        _epb_selection.load_profile("incomplete-profile")
    )
    attribution = plan_service.derive_finding_attribution(
        {"assessability_finding_drafts": drafts}, actor="a", detected_at=DETECTED_AT
    )

    assert set(attribution) == {applicability.finding_draft_key(draft) for draft in drafts}
    for key, entry in attribution.items():
        assert entry == {
            "finding_id": key,
            "detected_by": "a",
            "detected_at": DETECTED_AT,
            "evidence_refs": (),
        }


def test_derive_finding_attribution_of_a_draftless_plan_is_empty():
    assert (
        plan_service.derive_finding_attribution(
            {"assessability_finding_drafts": []}, actor="a", detected_at=DETECTED_AT
        )
        == {}
    )


# --------------------------------------------------------------------------
# byte-identity: detected_at is load-bearing, in both directions
# --------------------------------------------------------------------------


def test_two_builds_with_the_same_detected_at_are_byte_identical(
    tmp_path,
    materialized_profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    materialized_pair,
):
    kwargs = dict(
        materialized_profile=materialized_profile,
        epb_manifest=epb_manifest,
        epb_rpc=epb_rpc,
        epb_manifest_bytes=epb_manifest_bytes,
        materialized_pair=materialized_pair,
    )
    first_root = _materialized_workspace(tmp_path, name="first", **kwargs)
    second_root = _materialized_workspace(tmp_path, name="second", **kwargs)

    first = build_plan(first_root, actor=ACTOR, detected_at=DETECTED_AT)
    second = build_plan(second_root, actor=ACTOR, detected_at=DETECTED_AT)

    assert first.ok and second.ok, (first.to_json(), second.to_json())
    for name in GENERATED_ARTIFACT_NAMES:
        assert (
            first.data["artifacts"][name]["content_hash"]
            == second.data["artifacts"][name]["content_hash"]
        ), name
        # Content-addressed, so byte-identity is also path-identity relative to each root.
        assert first.data["artifacts"][name]["path"] == second.data["artifacts"][name]["path"], name
        assert (first_root / first.data["artifacts"][name]["path"]).read_bytes() == (
            second_root / second.data["artifacts"][name]["path"]
        ).read_bytes(), name


def test_two_builds_with_different_detected_at_values_differ(
    tmp_path,
    materialized_profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    materialized_pair,
):
    # The converse, and the half that proves the parameter is not decorative: a `detected_at` that
    # was accepted and then ignored would pass the byte-identity test above and fail this one.
    kwargs = dict(
        materialized_profile=materialized_profile,
        epb_manifest=epb_manifest,
        epb_rpc=epb_rpc,
        epb_manifest_bytes=epb_manifest_bytes,
        materialized_pair=materialized_pair,
    )
    first_root = _materialized_workspace(tmp_path, name="first", **kwargs)
    second_root = _materialized_workspace(tmp_path, name="second", **kwargs)

    first = build_plan(first_root, actor=ACTOR, detected_at=DETECTED_AT)
    second = build_plan(second_root, actor=ACTOR, detected_at="2026-08-01T12:00:00Z")

    assert first.ok and second.ok, (first.to_json(), second.to_json())
    assert (
        first.data["artifacts"]["assessment_plan"]["content_hash"]
        != second.data["artifacts"]["assessment_plan"]["content_hash"]
    )
    # And every projection changes with it, since each embeds the plan's own content hash.
    for name in plan_service.PROJECTION_ARTIFACT_NAMES:
        assert (
            first.data["artifacts"][name]["content_hash"]
            != second.data["artifacts"][name]["content_hash"]
        ), name
    # The reference-input package is independent of attribution, so it must *not* change.
    for name in ("reference_input_manifest", "reference_input_payload"):
        assert (
            first.data["artifacts"][name]["content_hash"]
            == second.data["artifacts"][name]["content_hash"]
        ), name


# --------------------------------------------------------------------------
# the three deterministic-core exception classes, each converted to an issue
# --------------------------------------------------------------------------


def test_a_plan_assessment_error_becomes_an_issue(
    tmp_path, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # A schema-valid profile that violates a `profile_invariants` invariant: intake deliberately
    # does not judge invariants (Task 9), so this reaches `plan_assessment`, which fails closed.
    invalid = copy.deepcopy(raw_profile)
    invalid["use_cases"].append(copy.deepcopy(invalid["use_cases"][0]))
    root = _raw_workspace(
        tmp_path,
        raw_profile,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        profile=invalid,
    )
    listing_before = _listing(root)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["plan-assessment-failed"]
    assert "PlanAssessmentError" in result.issues[0].message
    assert "duplicate use_case_id" in result.issues[0].message
    assert _listing(root) == listing_before


def test_a_reference_input_build_error_becomes_an_issue(
    tmp_path, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes
):
    # Raw mode performs no cross-validation of `source_docs` against `fact_manifest` at intake time
    # (Task 10), by design -- an insufficient set is a real error, and this is exactly where the
    # plan says it surfaces.
    root = _raw_workspace(
        tmp_path,
        raw_profile,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        {},
        source_docs={},
    )
    listing_before = _listing(root)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["reference-input-build-failed"]
    assert "ReferenceInputBuildError" in result.issues[0].message
    assert _listing(root) == listing_before


def test_an_assessment_package_build_error_becomes_an_issue(
    tmp_path, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, materialized_pair
):
    # A materialized package that is real and schema-valid, but built for a *different* profile:
    # `_verify_developer_package_binding` refuses it, which is a reference-material problem, not a
    # programming bug, and must surface as a domain issue.
    root = _materialized_workspace(
        tmp_path,
        raw_profile,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        materialized_pair,
    )
    listing_before = _listing(root)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "AssessmentPackageBuildError" in result.issues[0].message
    assert _listing(root) == listing_before


def test_the_three_core_exceptions_are_each_caught_by_name():
    source = Path(plan_service.__file__).read_text(encoding="utf-8")

    assert "except assessment_planner.PlanAssessmentError" in source
    assert "except reference_input_builder.ReferenceInputBuildError" in source
    assert "except assessment_package_builder.AssessmentPackageBuildError" in source


# --------------------------------------------------------------------------
# the workbench's own disciplines: lock-then-load, one commit, refusals
# --------------------------------------------------------------------------


def test_build_plan_takes_a_root_and_never_a_caller_held_layout():
    parameters = inspect.signature(build_plan).parameters

    assert list(parameters)[0] == "root"
    assert "layout" not in parameters
    assert parameters["actor"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["detected_at"].default is None
    assert parameters["arxml_resolver"].default is None


def test_build_plan_acquires_the_lock_before_loading_the_workspace(raw_workspace, monkeypatch):
    root = raw_workspace()
    # The shared spy, not a local one: it records the lock on `__enter__` and asserts the lock file
    # exists *while* the manifest is read, so a `cm = acquire(...); load(); with cm:` defect fails
    # here rather than passing on the strength of the call order alone.
    order = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert order[:2] == ["lock", "load"]


def test_build_plan_calls_its_collaborators_through_module_attributes():
    source = Path(plan_service.__file__).read_text(encoding="utf-8")

    for expected in (
        "lock.acquire_workspace_lock(",
        "workspace._load_layout(",
        "intake_service.load_profile(",
        "intake_service.load_reference_material(",
        "storage.write_content_addressed_object(",
        "commit.commit_workspace_change(",
        "applicability.finding_draft_key(",
        "assessment_planner.plan_assessment(",
        "assessment_package_builder.build_assessment_package_from_profile(",
        "assessment_package_builder.build_assessment_plan(",
        "catalog_loader.load_reference_selection_rules(",
    ):
        assert expected in source, expected
    for forbidden in (
        "import acquire_workspace_lock",
        "import _load_layout",
        "import load_profile",
        "import plan_assessment",
        "import build_assessment_plan",
        "import finding_draft_key",
    ):
        assert forbidden not in source, forbidden


def test_build_plan_uses_the_frozen_catalog_defaults(raw_workspace, monkeypatch):
    # `rules` is the loaded `reference-selection-rules.yaml`; `generation_rules` is `None`, which
    # the core resolves to its own loaded default. No new catalog, no caller-supplied override.
    root = raw_workspace()
    seen: list[dict] = []
    real = assessment_planner.plan_assessment

    def _spy(profile, **kwargs):
        seen.append(kwargs)
        return real(profile, **kwargs)

    monkeypatch.setattr(assessment_planner, "plan_assessment", _spy)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert seen[0]["rules"] == catalog_loader.load_reference_selection_rules()
    assert seen[0]["generation_rules"] is None


def test_build_plan_commits_exactly_once_through_the_shared_protocol(raw_workspace, monkeypatch):
    root = raw_workspace()
    calls: list[dict] = []
    real_commit = commit.commit_workspace_change

    def _spy(commit_root, **kwargs):
        calls.append(kwargs)
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert len(calls) == 1
    assert calls[0]["operation_type"] == "plan-built"
    assert calls[0]["actor"] == ACTOR
    assert calls[0]["updated_status"] == "plan-generated"
    assert set(calls[0]["updated_objects"]) == set(GENERATED_ARTIFACT_NAMES)


def test_build_plan_moves_the_workspace_to_plan_generated_and_audits_it(raw_workspace):
    root = raw_workspace()

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    manifest = _manifest(root)
    assert manifest["status"] == "plan-generated"
    assert manifest["last_operation"]["operation_type"] == "plan-built"
    assert manifest["last_operation"]["detail"]["mode"] == RAW_MODE
    assert set(manifest["last_operation"]["detail"]["content_hashes"]) == set(
        GENERATED_ARTIFACT_NAMES
    )

    log = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert log["event_id"] == manifest["last_operation"]["operation_id"]
    assert log["event_type"] == "plan-built"
    assert log["detail"] == manifest["last_operation"]["detail"]


def test_build_plan_result_is_a_plain_json_tree(raw_workspace):
    root = raw_workspace()

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_build_plan_refuses_a_frozen_workspace(raw_workspace):
    root = raw_workspace()
    manifest = _manifest(root)
    manifest["status"] = "frozen"
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)
    bytes_before = _manifest_bytes(root)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["workspace-frozen"]
    assert _manifest_bytes(root) == bytes_before


def test_build_plan_refuses_a_workspace_with_no_profile(tmp_path):
    root = _init(tmp_path)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["profile-not-imported"]


def test_build_plan_refuses_a_workspace_with_no_reference_material(tmp_path, raw_profile):
    root = _init(tmp_path)
    assert import_profile(root, raw_profile, actor=ACTOR).ok

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["reference-not-imported"]


def test_build_plan_reports_a_missing_workspace_rather_than_a_lock_failure(tmp_path):
    result = build_plan(tmp_path / "nowhere", actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["workspace-not-found"]


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda root: build_plan(root, actor=ACTOR), id="build"),
        pytest.param(lambda root: review_plan(root, actor=ACTOR, confirmed=True), id="review"),
        pytest.param(
            lambda root: plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True),
            id="freeze",
        ),
    ],
)
def test_every_plan_transition_reports_a_root_that_cannot_be_asked_about(tmp_path, call):
    # All three go through `workspace.missing_workspace_issue`, which guards the `Path.exists()`
    # probe itself: a component longer than the filesystem allows raises `ENAMETOOLONG` instead of
    # answering "no". A workspace path is untrusted input the assessor typed, so it comes
    # back as an issue and exit 1, never as the bare `OSError` the CLI reports as exit 3.
    result = call(tmp_path / ("n" * 300))

    assert _codes(result) == ["workspace-root-invalid"]


@pytest.mark.parametrize(
    "status, code", [("frozen", "workspace-frozen"), ("reviewed", "stale-frozen-status")]
)
def test_a_closed_workspace_is_refused_before_its_content_is_read(tmp_path, status, code):
    # Neither workspace has a profile or a built plan, so a verb that read first would say so.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status=status)
    _workbench_fixtures.publish_frozen_bundle(root)

    built = build_plan(root, actor=ACTOR)
    reviewed = review_plan(root, actor=ACTOR, confirmed=True)

    assert (_codes(built), _codes(reviewed)) == ([code], [code])
    if status == "frozen":
        # One helper refuses for both verbs, each with its own text.
        assert "rebuilding" in built.issues[0].message
        assert "re-reviewing" in reviewed.issues[0].message


def test_build_plan_refuses_a_workspace_another_process_holds_the_lock_on(raw_workspace):
    root = raw_workspace()
    lock.workspace_lock_path(root).write_text(
        json.dumps({"pid": 1, "hostname": "some-other-host", "acquired_at": DETECTED_AT}),
        encoding="utf-8",
    )

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["workspace-locked"]


def test_build_plan_releases_the_lock_it_took(raw_workspace):
    root = raw_workspace()

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    assert not lock.workspace_lock_path(root).exists()


def test_build_plan_is_refused_while_a_prior_operation_is_unaudited(raw_workspace, monkeypatch):
    root = raw_workspace()
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)
    monkeypatch.undo()

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["unaudited-prior-operation"]


def test_an_artifact_that_cannot_be_hashed_is_refused_before_any_is_written(
    raw_workspace, monkeypatch
):
    # The artifact spoiled is the last of the six: with an earlier one, a build that hashes and
    # writes one artifact at a time would pass this test too.
    root = raw_workspace()
    spoiled = GENERATED_ARTIFACT_NAMES[-1]
    assert spoiled == "evidence_request"
    real = plan_service._build_artifacts

    def _spoil(*args, **kwargs):
        return {**real(*args, **kwargs), spoiled: {"entries": {"not", "json"}}}

    monkeypatch.setattr(plan_service, "_build_artifacts", _spoil)
    generated_before = _listing(root / plan_service.GENERATED_CATEGORY)
    tree_before = _tree_state(root)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["object-not-serializable"]
    assert _listing(root / plan_service.GENERATED_CATEGORY) == generated_before
    assert _tree_state(root) == tree_before


def test_rebuilding_reuses_the_content_addressed_paths_and_still_audits(raw_workspace):
    root = raw_workspace()
    first = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)
    lines_before = len(_workbench_fixtures.read_audit_log_lines(root))

    second = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert first.ok and second.ok, (first.to_json(), second.to_json())
    assert first.data["artifacts"] == second.data["artifacts"]
    # A rebuild is a consequential assessor action: the write is a no-op, the audit entry is not.
    lines_after = _workbench_fixtures.read_audit_log_lines(root)
    assert len(lines_after) == lines_before + 1


def test_build_plan_does_not_mutate_the_imported_objects(
    tmp_path, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # Built here, not copied: the last assertion is about the very object that was imported.
    root = _raw_workspace(
        tmp_path, raw_profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
    )
    manifest = _manifest(root)
    tracked = {
        name: (root / manifest["objects"][name]).read_bytes()
        for name in ("sut_profile", "reference_material")
    }
    supplied = copy.deepcopy(raw_profile)

    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok

    after = _manifest(root)
    for name, before in tracked.items():
        assert after["objects"][name] == manifest["objects"][name]
        assert (root / after["objects"][name]).read_bytes() == before
    assert raw_profile == supplied


# --------------------------------------------------------------------------
# Recursive stages these services run over outside trees
# --------------------------------------------------------------------------
#
# `errors.validate_tree` closes the schema validator at every boundary at once, but the validator is
# only one of the recursive stages these two modules run. Three more of them see an outside tree,
# each with its *own* depth limit, and two of those give out **earlier** than the validator that
# admitted the tree -- so a guard on the validator alone leaves them wide open:
#
#   - `copy.deepcopy` in `plan_freeze_service._freeze_data`, over the published freeze record (~half
#     the validator's);
#   - the deterministic core called by `plan_service._build_artifacts`, which deep-copies facts and
#     scopes;
#   - the renderers and `validate_assessment_plan_integrity` in `plan_service._inspect_plan`.
#
# Each is translated where it runs, under a code the boundary already owns.


def _deep_json_text(depth: int) -> str:
    """A `depth`-deep JSON object, assembled as *text* -- never through a recursive encoder."""
    return '{"c": ' * depth + '{"n": 1}' + "}" * depth


def _rewrite_freeze_record_with_deep_detail(root: Path, pristine: dict, depth: int) -> None:
    """Republish `pristine` with a `depth`-deep extra key under `freeze_operation.detail`.

    Spliced in as text for the reason `_deep_json_text` gives, and added *alongside* the bindings
    `frozen_bundle._freeze_record_disagreements` requires rather than replacing them, so the record
    stays a complete, self-consistent bundle -- the point being that the reader admits it.
    """
    record = copy.deepcopy(pristine)
    record["freeze_operation"]["detail"]["extra"] = "@@DEEP@@"
    (_frozen_dir(root) / frozen_bundle.FREEZE_RECORD_NAME).write_text(
        json.dumps(record).replace('"@@DEEP@@"', _deep_json_text(depth)), encoding="utf-8"
    )


def test_freeze_reports_a_published_record_too_deeply_nested_to_copy(reviewed_raw):
    # `copy.deepcopy` recurses about twice per nesting level, so it gives out at roughly *half* the
    # depth `frozen_bundle._frozen_bundle_record`'s own stages do: `json.loads` parses the record, the
    # `json_tree_defect` guard clears it, the schema validator walks it, every binding check passes
    # -- and then `_freeze_data`'s copy of that same admitted record raised `RecursionError` out of
    # `freeze_plan`, past its `except WorkbenchError`. `freeze_operation.detail` is deliberately
    # open, and `frozen/` is untrusted content like everything else in a workspace, so
    # the band is reachable by an out-of-band edit to a published bundle.
    root = reviewed_raw()
    assert plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True).ok
    pristine = _freeze_record(root)

    deepcopy_gave_out = False
    reader_admitted_a_record_the_copy_refused = False
    for depth in range(100, 1000, 100):
        _rewrite_freeze_record_with_deep_detail(root, pristine, depth)
        published = _frozen_state(root)

        # The reader's own verdict, so the two stages can be told apart below.
        record, reader_issues = frozen_bundle._frozen_bundle_record(root)
        if record is not None:
            try:
                copy.deepcopy(record)
            except RecursionError:
                deepcopy_gave_out = True

        result = plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)

        assert result.ok or _codes(result) == ["frozen-bundle-invalid"], depth
        assert json.dumps(result.to_json(), allow_nan=False), depth
        # A published bundle is the plan of record: neither answer republishes, repairs or deletes.
        assert _frozen_state(root) == published, depth
        if not reader_issues and record is not None and not result.ok:
            reader_admitted_a_record_the_copy_refused = True

    # Both halves of the point: the copy really does give out inside this sweep, and it does so for
    # a record the reader itself was perfectly happy with -- which is what makes the validator guard
    # alone insufficient here.
    assert deepcopy_gave_out
    assert reader_admitted_a_record_the_copy_refused


def test_review_view_translates_a_renderer_recursion_error_instead_of_raising(
    built_raw, monkeypatch
):
    # Each renderer schema-validates its input, and `jsonschema` walks an instance *recursively*, so
    # a persisted `assessment_plan` carrying a deep-enough open subtree (`parameters`, a finding's
    # `detail`) raises `RecursionError` -- a `RuntimeError`, not the `AssessmentPackageBuildError`
    # this function catches -- rather than reporting. Injected at the renderer rather than built as
    # a fixture because *which* plans reach that depth is a property of the schema's own recursion,
    # not something a test should encode; what must hold is that the translation exists at all.
    root = built_raw()

    def _too_deep(_plan):
        raise RecursionError("maximum recursion depth exceeded")

    # Patched on the module object, for the reason the renderer spy above documents.
    monkeypatch.setattr(assessment_package_builder, "render_operator_test_sheet", _too_deep)

    result = get_plan_review_view(root)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "RecursionError" in result.issues[0].message
    assert json.dumps(result.to_json(), allow_nan=False)


def test_review_view_translates_an_integrity_check_recursion_error_instead_of_raising(
    built_raw, monkeypatch
):
    # `validate_assessment_plan_integrity` walks and cross-indexes five untrusted documents, and its
    # findings are rendered through `json.dumps` -- both recursive, and neither bounded by the
    # validators that admitted those documents. It runs *after* the renderers succeed, so its own
    # depth failure is not covered by the guard above.
    root = built_raw()

    def _too_deep(*_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(assessment_plan_integrity, "validate_assessment_plan_integrity", _too_deep)

    result = get_plan_review_view(root)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "RecursionError" in result.issues[0].message
    assert json.dumps(result.to_json(), allow_nan=False)


def test_build_plan_translates_a_core_recursion_error_instead_of_raising(
    raw_workspace, monkeypatch
):
    # The deterministic core recurses over every input it is given -- `copy.deepcopy` of a resolved
    # fact (`reference_input_builder`) or a test case's scope (`assessment_package_builder`), and
    # `copy.deepcopy` gives out at roughly *half* the depth of the schema validators that admitted
    # those inputs. `source_docs` in particular is covered by no schema at all,
    # so a deep source document is admitted at intake and only fails here. All three of the core's
    # own exception classes are already converted at this boundary; `RecursionError` is the fourth
    # way it can fail, and it must not be the one that escapes.
    root = raw_workspace()
    before = _manifest_bytes(root)

    def _too_deep(*_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(assessment_planner, "plan_assessment", _too_deep)

    result = build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)

    assert _codes(result) == ["assessment-package-build-failed"]
    assert "RecursionError" in result.issues[0].message
    assert json.dumps(result.to_json(), allow_nan=False)
    # Nothing was persisted and nothing was committed: the refusal happens before the first write.
    assert _manifest_bytes(root) == before
