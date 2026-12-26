"""EPB integration tests for `build_assessment_package_from_profile`.

Unlike `test_assessment_package_builder.py` (mostly synthetic fixtures, per the
reference-neutrality discipline `assessment_package_builder.py` itself follows -- with a handful of
real-EPB integration tests of its own for each individual function), this module runs the full,
real **six-artifact bundle** -- assessment plan, reference-input manifest, reference-input payload,
operator test sheet, control-point list, evidence request -- via
`build_assessment_package_from_profile` (the primary entry point, Decision #4), against the real,
committed EPB `fact-manifest.yaml`/`reference-project-contract.yaml` and each of the four
schema-valid SUT-profile fixtures under `tools/assessment/fixtures/sut-profiles/`
(`unknown-value.yaml` is excluded: schema-invalid by design, per the established convention --
see `test_assessment_planner_epb.py`/`test_reference_input_builder_epb.py`).

`incomplete-profile` is the only real EPB SUT-profile fixture that produces any
`assessability_finding_drafts` (exactly three, verified directly against the real EPB reference in
`test_assessment_planner_epb.py`'s `test_incomplete_profile_produces_exactly_three_finding_drafts`).
`_INCOMPLETE_PROFILE_ATTRIBUTION_BY_RULE_ID` below gives each of those three a fixed, documented,
non-`now()` `finding_id`/`detected_by`/`detected_at` -- matched to the right draft at runtime by its
applicability rule id, via `_finding_attribution_for`'s own preliminary, disposable
`plan_assessment` call (`finding_attribution` must be supplied to
`build_assessment_package_from_profile` *before* it computes its own internal `PlanningResult`,
since `applicability.finding_draft_key`'s digest depends on the draft's exact content and cannot be
hardcoded as a literal string; `plan_assessment` is pure/deterministic per M2c1, so the drafts --
and hence their keys -- this preliminary call sees are exactly the ones the primary entry point's
own internal call will see). Every other real EPB SUT-profile fixture produces zero finding drafts
(verified directly against the real EPB reference while writing this module), so
`finding_attribution={}` is valid, and required, for them (`build_assessment_plan` fails closed on
an orphaned attribution entry).

Commits `fixtures/assessment-plan/<profile>.yaml` as a generated snapshot of each profile's
`assessment_plan` document only -- its bound reference-input manifest/payload are *not*
re-committed here: `test_developer_package_is_byte_identical_to_the_committed_m2b2_fixture` checks
each bundle's own manifest/payload against the already-committed M2b2 fixtures under
`fixtures/reference-input/` instead, so there is exactly one committed copy of each document, never
two to keep in sync. `test_committed_assessment_plan_fixture_matches_a_fresh_build` is the drift
test that freezes the new fixtures, mirroring `test_reference_input_builder_epb.py`'s own
`_FIXTURE_HEADER`/`serialize_fixture` convention (reimplemented locally below, crediting the right
pipeline function and plan, rather than reusing `_epb_reference_input.serialize_fixture`'s header
text verbatim, which names a different pipeline).
"""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from tools.assessment import applicability, assessment_plan_integrity, assessment_planner
from tools.assessment import assessment_package_builder as apb
from tools.assessment import schema as assessment_schema
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.tests import _epb_reference_input, _epb_selection
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import finding_rule_id as _finding_rule_id

FIXTURES_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "assessment-plan"
REFERENCE_INPUT_FIXTURES_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"


#: Fixed, documented, non-`now()` attribution constants for `incomplete-profile`'s three real
#: `FindingDraft`s, keyed by applicability rule id (verified real ids -- matching
#: `test_assessment_planner_epb.py`'s `by_operation` mapping: architecture/generate ->
#: empty-paths, architecture/edit -> missing-use-case-refs, architecture/validate ->
#: missing-authority-entry).
_INCOMPLETE_PROFILE_ATTRIBUTION_BY_RULE_ID = {
    "empty-paths": {
        "finding_id": "finding-incomplete-profile-empty-paths",
        "detected_by": "m2c2-epb-fixture-generator",
        "detected_at": "2026-07-27T00:00:00Z",
    },
    "missing-use-case-refs": {
        "finding_id": "finding-incomplete-profile-missing-use-case-refs",
        "detected_by": "m2c2-epb-fixture-generator",
        "detected_at": "2026-07-27T00:00:00Z",
    },
    "missing-authority-entry": {
        "finding_id": "finding-incomplete-profile-missing-authority-entry",
        "detected_by": "m2c2-epb-fixture-generator",
        "detected_at": "2026-07-27T00:00:00Z",
    },
}


def _finding_attribution_for(
    name: str,
    epb_manifest: dict,
    epb_rpc: dict,
    epb_manifest_bytes: bytes,
    epb_source_docs: dict,
    epb_rules: dict,
    epb_arxml_resolver,
) -> dict[str, dict[str, Any]]:
    """Build the `finding_attribution` map `build_assessment_package_from_profile` requires for the
    named profile, keyed by `applicability.finding_draft_key` -- computed from a preliminary,
    disposable `plan_assessment` call against the same real inputs (see this module's docstring for
    why this cannot be a literal hardcoded digest)."""
    profile = _epb_selection.load_profile(name)
    planning_result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
    )
    drafts = planning_result["assessability_finding_drafts"]

    if name != "incomplete-profile":
        assert drafts == [], (name, drafts)
        return {}

    assert len(drafts) == 3, drafts
    attribution: dict[str, dict[str, Any]] = {}
    for draft in drafts:
        rule_id = _finding_rule_id(draft)
        attribution[applicability.finding_draft_key(draft)] = (
            _INCOMPLETE_PROFILE_ATTRIBUTION_BY_RULE_ID[rule_id]
        )
    return attribution


def _build(
    name: str,
    epb_manifest: dict,
    epb_rpc: dict,
    epb_manifest_bytes: bytes,
    epb_source_docs: dict,
    epb_rules: dict,
    epb_arxml_resolver,
) -> dict[str, Any]:
    """Run the real `build_assessment_package_from_profile(...)` pipeline (the primary entry
    point) for the named SUT-profile fixture against the real, committed EPB inputs, with this
    module's fixed `finding_attribution` constants."""
    profile = _epb_selection.load_profile(name)
    finding_attribution = _finding_attribution_for(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    return apb.build_assessment_package_from_profile(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
        finding_attribution=finding_attribution,
    )


#: `# GENERATED -- do not hand-edit` header prefixed to every committed
#: `fixtures/assessment-plan/*.yaml`, mirroring `_epb_reference_input.py`'s own
#: `_FIXTURE_HEADER` convention -- reimplemented locally (not imported) because it names a
#: different pipeline function.
_FIXTURE_HEADER = """\
# GENERATED -- do not hand-edit. Produced by running the real
# `build_assessment_package_from_profile(...)` pipeline
# (tools/assessment/assessment_package_builder.py) against the real, committed
# reference/epb fact-manifest.yaml/reference-project-contract.yaml and this
# SUT-profile fixture (tools/assessment/fixtures/sut-profiles/), with this
# module's fixed finding_attribution constants, per
# docs/plans/20260727-m2c2-external-artifacts-and-m2-close-out.md (Task 12).
# Re-running the pipeline against an unmodified checkout reproduces this file
# byte-for-byte -- see this module's drift test
# (test_committed_assessment_plan_fixture_matches_a_fresh_build).
#
"""


def _serialize_fixture(doc: dict) -> bytes:
    body = yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)
    return (_FIXTURE_HEADER + body).encode("utf-8")


# --------------------------------------------------------------------------
# "the pipeline succeeds against the real EPB reference, for every profile, and the assessment
# plan is schema-valid"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_pipeline_succeeds_and_assessment_plan_is_schema_valid(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    result = assessment_schema.validate_data(
        bundle["assessment_plan"], "assessment-plan", source_label=f"<{name} assessment_plan>"
    )
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# "validate_assessment_plan_integrity returns zero issues for every committed plan"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_validate_assessment_plan_integrity_returns_zero_issues(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    profile = _epb_selection.load_profile(name)
    issues = assessment_plan_integrity.validate_assessment_plan_integrity(
        bundle["assessment_plan"],
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        developer_package_manifest=bundle["reference_input_manifest"],
        developer_package_payload=bundle["reference_input_payload"],
    )
    assert issues == [], issues


# --------------------------------------------------------------------------
# "each committed plan's reference_input_ref correctly matches its bound developer-package
# digests, and that manifest/payload is byte-identical to the corresponding already-committed
# M2b2 fixture"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_reference_input_ref_matches_the_bound_developer_package(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    plan = bundle["assessment_plan"]
    assert plan["reference_input_ref"]["manifest_content_hash"] == canonical_json_digest(
        bundle["reference_input_manifest"]
    )
    assert plan["reference_input_ref"]["payload_content_hash"] == canonical_json_digest(
        bundle["reference_input_payload"]
    )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_developer_package_is_byte_identical_to_the_committed_m2b2_fixture(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    manifest_fixture = REFERENCE_INPUT_FIXTURES_DIR / f"{name}.manifest.yaml"
    payload_fixture = REFERENCE_INPUT_FIXTURES_DIR / f"{name}.payload.yaml"
    assert manifest_fixture.is_file(), f"missing committed fixture: {manifest_fixture}"
    assert payload_fixture.is_file(), f"missing committed fixture: {payload_fixture}"
    assert (
        _epb_reference_input.serialize_fixture(bundle["reference_input_manifest"])
        == manifest_fixture.read_bytes()
    )
    assert (
        _epb_reference_input.serialize_fixture(bundle["reference_input_payload"])
        == payload_fixture.read_bytes()
    )


# --------------------------------------------------------------------------
# "all three renderers run over every committed plan without error"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_all_three_renderers_run_without_error_over_the_real_plan(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    plan = bundle["assessment_plan"]
    plan_hash = canonical_json_digest(plan)

    operator_sheet = apb.render_operator_test_sheet(plan)
    control_point_list = apb.render_control_point_list(plan)
    evidence_request = apb.render_evidence_request(plan)

    assert operator_sheet["assessment_plan_ref"]["content_hash"] == plan_hash
    assert control_point_list["assessment_plan_ref"]["content_hash"] == plan_hash
    assert evidence_request["assessment_plan_ref"]["content_hash"] == plan_hash

    assert len(operator_sheet["test_cases"]) == len(plan["test_cases"])

    expected_control_point_rows = sum(
        len(test_case["control_points"]) for test_case in plan["test_cases"]
    )
    assert len(control_point_list["control_points"]) == expected_control_point_rows

    expected_evidence_kinds = {
        evidence_kind
        for test_case in plan["test_cases"]
        for evidence_kind in test_case["required_evidence"]
    }
    actual_evidence_kinds = {
        entry["evidence_kind"] for entry in evidence_request["evidence_requests"]
    }
    assert actual_evidence_kinds == expected_evidence_kinds


# --------------------------------------------------------------------------
# "deterministic across two runs (all six bundle pieces, per profile)"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_full_bundle_is_deterministic_across_two_runs(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    first = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    second = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert first == second

    first_sheet = apb.render_operator_test_sheet(first["assessment_plan"])
    second_sheet = apb.render_operator_test_sheet(second["assessment_plan"])
    assert first_sheet == second_sheet

    first_control_points = apb.render_control_point_list(first["assessment_plan"])
    second_control_points = apb.render_control_point_list(second["assessment_plan"])
    assert first_control_points == second_control_points

    first_evidence = apb.render_evidence_request(first["assessment_plan"])
    second_evidence = apb.render_evidence_request(second["assessment_plan"])
    assert first_evidence == second_evidence


# --------------------------------------------------------------------------
# "architecture-only vs. requirements-through-code differ in concrete, asserted ways"
# --------------------------------------------------------------------------


def test_architecture_only_and_requirements_through_code_plans_differ_concretely(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    architecture_only = _build(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )["assessment_plan"]
    requirements_through_code = _build(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )["assessment_plan"]

    arch_ids = {test_case["id"] for test_case in architecture_only["test_cases"]}
    req_ids = {test_case["id"] for test_case in requirements_through_code["test_cases"]}
    assert arch_ids != req_ids
    assert arch_ids.isdisjoint(req_ids)

    arch_scopes = {
        (test_case["scope"]["layer"], test_case["scope"]["operation"])
        for test_case in architecture_only["test_cases"]
    }
    req_scopes = {
        (test_case["scope"]["layer"], test_case["scope"]["operation"])
        for test_case in requirements_through_code["test_cases"]
    }
    assert arch_scopes != req_scopes
    assert arch_scopes.isdisjoint(req_scopes)

    assert (
        architecture_only["scope_ref"]["layers"] != requirements_through_code["scope_ref"]["layers"]
    )
    assert architecture_only["assessability_findings"] == []
    assert requirements_through_code["assessability_findings"] == []


# --------------------------------------------------------------------------
# Drift: the committed `fixtures/assessment-plan/*.yaml` byte-equal a fresh build (the
# `fact-manifest.yaml`/`fixtures/reference-input/*` generated-snapshot pattern).
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_committed_assessment_plan_fixture_matches_a_fresh_build(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    bundle = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    fixture_path = FIXTURES_DIR / f"{name}.yaml"
    assert fixture_path.is_file(), f"missing committed fixture: {fixture_path}"
    assert _serialize_fixture(bundle["assessment_plan"]) == fixture_path.read_bytes()


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_committed_assessment_plan_fixture_parses_and_validates_against_schema(name):
    """The committed fixture itself (not a fresh build) must parse as YAML and validate --
    guards against a hand-edit that happens to be byte-identical to nothing (i.e. a corrupt
    commit) slipping past the drift test above."""
    fixture_path = FIXTURES_DIR / f"{name}.yaml"
    with fixture_path.open("r", encoding="utf-8") as fh:
        plan = yaml.safe_load(fh)

    result = assessment_schema.validate_data(
        plan, "assessment-plan", source_label=str(fixture_path)
    )
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Regression: a caller-supplied `generation_rules` override must not cause a spurious
# planning-basis-generation-rules-hash-mismatch. `build_assessment_package_from_profile` exposes
# `generation_rules` as a public override parameter (asserted part of the signature contract by
# `test_m2c2_acceptance.py`); before this fix,
# `validate_assessment_plan_integrity` (run internally by `build_assessment_plan`, which every
# build path -- including this primary entry point -- goes through) always recomputed the
# comparison hash from `catalog_loader.load_test_generation_rules()` regardless of what was
# actually supplied to `plan_assessment`, so any override that differs from the default catalog
# made a correctly and consistently built plan fail closed. Reproduced here against the real
# `g0-chat-only` EPB fixture, the profile this was originally reported against.
# --------------------------------------------------------------------------


def test_generation_rules_override_does_not_cause_a_spurious_hash_mismatch(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    import copy

    from tools.assessment import catalog_loader

    default_generation_rules = catalog_loader.load_test_generation_rules()
    override_generation_rules = copy.deepcopy(default_generation_rules)
    # A trivial, content-hash-changing edit that leaves every (operation, input_class) rule row
    # untouched, so claim generation for g0-chat-only proceeds identically to the default catalog
    # -- the point is to prove the *hash comparison* follows the override, not that the override
    # changes what test cases get generated.
    override_generation_rules["catalog"]["version"] = "0.1.0+override-regression-test"
    assert canonical_json_digest(override_generation_rules) != canonical_json_digest(
        default_generation_rules
    )

    profile = _epb_selection.load_profile("g0-chat-only")
    bundle = apb.build_assessment_package_from_profile(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        generation_rules=override_generation_rules,
        arxml_resolver=epb_arxml_resolver,
        finding_attribution={},
    )

    plan = bundle["assessment_plan"]
    result = assessment_schema.validate_data(
        plan, "assessment-plan", source_label="<g0-chat-only override assessment_plan>"
    )
    assert result.ok, result.format_report()
    assert plan["planning_basis"]["generation_rules"]["content_hash"] == canonical_json_digest(
        override_generation_rules
    )

    # Standalone re-validation (the same check `build_assessment_plan` ran internally) must also
    # pass when the same override is supplied -- and must actually detect a mismatch if it isn't.
    issues = assessment_plan_integrity.validate_assessment_plan_integrity(
        plan,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        developer_package_manifest=bundle["reference_input_manifest"],
        developer_package_payload=bundle["reference_input_payload"],
        generation_rules=override_generation_rules,
    )
    assert issues == [], issues

    issues_without_override = assessment_plan_integrity.validate_assessment_plan_integrity(
        plan,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        developer_package_manifest=bundle["reference_input_manifest"],
        developer_package_payload=bundle["reference_input_payload"],
    )
    assert any(
        issue["issue_type"] == "planning-basis-generation-rules-hash-mismatch"
        for issue in issues_without_override
    )
