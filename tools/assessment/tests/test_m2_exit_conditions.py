"""M2 exit-condition suite.

Restates the roadmap's M2 **Exit condition** paragraph, verbatim, as executable assertions -- and
*only* that paragraph, mirroring `test_m1_exit_conditions.py`'s shape and split-boundary discipline
(M2's own **deliverables** -- the applicability matrix, scope resolver, reference-input manifest,
generated artifacts, frozen expected results, identity mapping -- are M2a/M2b1/M2b2/M2c1/M2c2's own
acceptance suites' job, not this module's):

    "the same engine generates different, correct test sets for architecture-only and
    requirements-through-code fixture SUTs without SUT-specific code; missing mandatory profile
    data produces deterministic assessability findings rather than guessed scope; repeated
    generation from the same frozen inputs is byte-identical."

One test section below per clause, in the order the roadmap states them. Every clause is exercised
through `build_assessment_package_from_profile` -- M2c2's primary, documented entry point
(Decision #4) -- against the real, committed EPB `fact-manifest.yaml`/
`reference-project-contract.yaml` and the real `fixtures/sut-profiles/*.yaml` fixtures, never a
synthetic stand-in: the roadmap's exit condition is a claim about the real engine against real
fixture SUTs.

Verification-only: every assertion below composes calls into the already-implemented,
already-unit-tested functions of `assessment_package_builder.py`, `assessment_plan_integrity.py`
and the planner under them. No new production logic is added by this module.
"""

from __future__ import annotations

from typing import Any

import pytest

from tools.assessment import applicability, assessment_plan_integrity, assessment_planner
from tools.assessment import assessment_package_builder as apb
from tools.assessment.tests import _epb_selection
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import finding_rule_id as _finding_rule_id

#: Fixed, documented, non-`now()` attribution constants for `incomplete-profile`'s three real
#: `FindingDraft`s, keyed by applicability rule id -- same values
#: `test_assessment_package_builder_epb.py` commits to its own fixtures with, reimplemented
#: locally (not imported) so this exit-condition suite stays independently auditable against the
#: roadmap paragraph alone, per this module's docstring.
_INCOMPLETE_PROFILE_ATTRIBUTION_BY_RULE_ID = {
    "empty-paths": {
        "finding_id": "finding-incomplete-profile-empty-paths",
        "detected_by": "m2-exit-condition-suite",
        "detected_at": "2026-07-27T00:00:00Z",
    },
    "missing-use-case-refs": {
        "finding_id": "finding-incomplete-profile-missing-use-case-refs",
        "detected_by": "m2-exit-condition-suite",
        "detected_at": "2026-07-27T00:00:00Z",
    },
    "missing-authority-entry": {
        "finding_id": "finding-incomplete-profile-missing-authority-entry",
        "detected_by": "m2-exit-condition-suite",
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
    named profile, via a preliminary, disposable `plan_assessment` call against the same real
    inputs -- `applicability.finding_draft_key`'s digest depends on the draft's exact content, so it
    cannot be hardcoded as a literal string (see `test_assessment_package_builder_epb.py`'s
    docstring for the full rationale)."""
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
    point) for the named SUT-profile fixture against the real, committed EPB inputs."""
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


def _full_bundle(
    name: str,
    epb_manifest: dict,
    epb_rpc: dict,
    epb_manifest_bytes: bytes,
    epb_source_docs: dict,
    epb_rules: dict,
    epb_arxml_resolver,
) -> dict[str, Any]:
    """The full six-artifact bundle the roadmap's "generated assessment plan, operator test sheet,
    control-point list, and evidence request" deliverables line names, plus the two developer-
    package documents `build_assessment_package_from_profile` also returns -- assessment plan,
    reference-input manifest, reference-input payload, operator test sheet, control-point list,
    evidence request."""
    package = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    plan = package["assessment_plan"]
    return {
        "assessment_plan": plan,
        "reference_input_manifest": package["reference_input_manifest"],
        "reference_input_payload": package["reference_input_payload"],
        "operator_test_sheet": apb.render_operator_test_sheet(plan),
        "control_point_list": apb.render_control_point_list(plan),
        "evidence_request": apb.render_evidence_request(plan),
    }


# --------------------------------------------------------------------------
# clause 1: "the same engine generates different, correct test sets for architecture-only and
# requirements-through-code fixture SUTs without SUT-specific code"
# --------------------------------------------------------------------------


def test_architecture_only_and_requirements_through_code_produce_different_correct_test_sets(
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

    # "different" test sets: disjoint test-case ids and disjoint (layer, operation) scopes -- the
    # same engine call produces genuinely different content for genuinely different profiles.
    arch_ids = {test_case["id"] for test_case in architecture_only["test_cases"]}
    req_ids = {test_case["id"] for test_case in requirements_through_code["test_cases"]}
    assert arch_ids and req_ids
    assert arch_ids.isdisjoint(req_ids)

    arch_scopes = {
        (test_case["scope"]["layer"], test_case["scope"]["operation"])
        for test_case in architecture_only["test_cases"]
    }
    req_scopes = {
        (test_case["scope"]["layer"], test_case["scope"]["operation"])
        for test_case in requirements_through_code["test_cases"]
    }
    assert arch_scopes.isdisjoint(req_scopes)

    # "correct" test sets: each plan is schema-valid and passes the full semantic-integrity check
    # (referential consistency against the fact manifest, the bound developer package, and the
    # criteria catalog -- not merely well-formed).
    for name, _plan in (
        ("architecture-only", architecture_only),
        ("requirements-through-code", requirements_through_code),
    ):
        profile = _epb_selection.load_profile(name)
        package = _build(
            name,
            epb_manifest,
            epb_rpc,
            epb_manifest_bytes,
            epb_source_docs,
            epb_rules,
            epb_arxml_resolver,
        )
        issues = assessment_plan_integrity.validate_assessment_plan_integrity(
            package["assessment_plan"],
            profile=profile,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            developer_package_manifest=package["reference_input_manifest"],
            developer_package_payload=package["reference_input_payload"],
        )
        assert issues == [], (name, issues)


def test_engine_is_reference_neutral_no_sut_specific_code():
    # "without SUT-specific code": the same `assessment_package_builder.py`/
    # `assessment_plan_integrity.py`/`assessment_planner.py` source ran for both profiles above --
    # no per-SUT branch, no reference id, no EPB layout baked into the engine itself. Verified by
    # construction (textual guard on the three modules that together comprise "the same engine": no
    # `tools.harness` import -- EPB-specific ARXML resolution/layout knowledge lives only in
    # `tools.harness`, never in the planner/builder themselves), mirroring
    # `test_m2c1_acceptance.py`'s identical guard on `assessment_planner.py`.
    import re
    from pathlib import Path

    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    for module in (assessment_planner, apb, assessment_plan_integrity):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert not harness_import_pattern.search(source), (
            f"found a tools.harness import in {module.__file__} -- the engine must stay "
            "reference-neutral / SUT-neutral"
        )


# --------------------------------------------------------------------------
# clause 2: "missing mandatory profile data produces deterministic assessability findings rather
# than guessed scope"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_missing_mandatory_profile_data_never_produces_guessed_scope(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # A whole-claim-blocking finding (empty-paths / missing-use-case-refs / missing-instructions-ref)
    # must never coexist with a generated test case for that exact (layer, operation) scope -- no
    # "guessed scope" test case slipping through for data that was actually missing.
    package = _build(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    plan = package["assessment_plan"]
    blocking_finding_ids = {
        "finding-incomplete-profile-empty-paths",
        "finding-incomplete-profile-missing-use-case-refs",
    }
    blocked_scopes = set()
    for finding in plan["assessability_findings"]:
        if finding["id"] in blocking_finding_ids:
            for scope in finding["affected_scope"]:
                blocked_scopes.add((scope.get("layer"), scope.get("operation")))

    for test_case in plan["test_cases"]:
        scope_key = (test_case["scope"]["layer"], test_case["scope"]["operation"])
        assert scope_key not in blocked_scopes, (
            f"{name}: test case {test_case['id']!r} generated for a scope with missing mandatory "
            "profile data -- scope must never be guessed"
        )


def test_incomplete_profile_produces_deterministic_assessability_findings(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # `incomplete-profile` is the one real EPB SUT-profile fixture with missing mandatory data
    # (verified directly in `test_assessment_planner_epb.py`); it must produce real, non-empty,
    # deterministic assessability findings -- not merely an empty/absent scope.
    first = _build(
        "incomplete-profile",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )["assessment_plan"]
    second = _build(
        "incomplete-profile",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )["assessment_plan"]

    assert len(first["assessability_findings"]) == 3
    assert first["assessability_findings"] == second["assessability_findings"]
    first_ids = {finding["id"] for finding in first["assessability_findings"]}
    assert first_ids == {
        "finding-incomplete-profile-empty-paths",
        "finding-incomplete-profile-missing-use-case-refs",
        "finding-incomplete-profile-missing-authority-entry",
    }


# --------------------------------------------------------------------------
# clause 3: "repeated generation from the same frozen inputs is byte-identical"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_repeated_generation_from_the_same_frozen_inputs_is_byte_identical(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # The full six-artifact bundle -- assessment plan, reference-input manifest, reference-input
    # payload, operator test sheet, control-point list, evidence request -- across two
    # `build_assessment_package_from_profile` calls with identical frozen inputs.
    first = _full_bundle(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    second = _full_bundle(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert first == second
