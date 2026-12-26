"""EPB integration tests for `assessment_planner.plan_assessment`.

Unlike `test_assessment_planner.py` (synthetic manifests/profiles, per the reference-neutrality
discipline `assessment_planner.py` itself follows), this module runs the full, real pipeline --
`plan_assessment(profile, fact_manifest=..., rpc=..., source_manifest_bytes=..., source_docs=...,
rules=..., arxml_resolver=...)` -- against the real, committed EPB `fact-manifest.yaml`/
`reference-project-contract.yaml` and each of the four schema-valid SUT-profile fixtures under
`tools/assessment/fixtures/sut-profiles/` (`unknown-value.yaml` is excluded: schema-invalid by
design, per M2a's established convention -- it never reaches `plan_assessment`'s own
`validate_data` step).

This module reuses the exact fixture-loading/scaffolding conventions M2b1/M2b2's own EPB
integration modules established (`test_reference_selector_epb.py`, `test_reference_input_builder_
epb.py`): `_epb_selection.py` supplies `SUT_PROFILE_NAMES`/`load_profile`, and the
`epb_manifest`/`epb_rpc`/`epb_manifest_bytes`/`epb_source_docs`/`epb_rules`/`epb_arxml_resolver`
fixtures come from `conftest.py` (already shared by `test_reference_input_builder_epb.py` /
`test_m2b2_acceptance.py`). No new fixture-loading code is invented here -- `_plan()` below is a
thin, module-local wrapper around `assessment_planner.plan_assessment` that just forwards those
already-shared fixtures, mirroring `_epb_reference_input.build_package`'s own shape.

Every assertion below is grounded in a full, real `plan_assessment` run (verified directly against
the real EPB fixtures while writing this module) -- the plan's Task 7 explicitly calls for
"concrete `(scope, use_case_ref, variant_id, input_class, path_id)` tuples, not whole
`PlanningResult`s", so the expected-tuple sets below are the actual real output, not invented data.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tools.assessment import assessment_planner, catalog_loader, scope_resolver
from tools.assessment.tests import _epb_selection
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import finding_rule_id as _finding_rule_id
from tools.assessment.tests._epb_selection import plan_profile as _plan


def _draft_tuple(draft: dict[str, Any]) -> tuple[tuple[str, str], str, str, str, str]:
    """`(scope, use_case_ref, variant_id, input_class, path_id)` -- the concrete identifying tuple
    the plan's Task 7 checklist calls for, cheap to compare across profiles/runs without dragging
    in every other draft field (criteria/gates/expected_results/etc. are covered by
    `test_assessment_planner_cases.py`'s synthetic unit tests already)."""
    scope = draft["scope"]
    return (
        (scope["layer"], scope["operation"]),
        draft["use_case_ref"],
        draft["variant_id"],
        draft["input_class"],
        draft["path_id"],
    )


# --------------------------------------------------------------------------
# "architecture-only vs. requirements-through-code produce different, correct draft sets"
# --------------------------------------------------------------------------

#: The real `architecture-only` draft set (verified directly against the committed EPB reference):
#: `create`/`edit` each get the manifest's `mut_flipped_expected_port_direction` mutation variant
#: (linked via `architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod`) plus the empty-
#: `related_facts` `normal_baseline` global baseline -- both claims are architecture-layer, both
#: reach that port fact, both have a non-empty oracle-bearing projection.
_ARCHITECTURE_ONLY_EXPECTED_TUPLES = {
    (
        ("architecture", "create"),
        "uc-arch-edit",
        "mut_flipped_expected_port_direction",
        "mutation",
        "cli-create",
    ),
    (("architecture", "create"), "uc-arch-edit", "normal_baseline", "normal", "cli-create"),
    (
        ("architecture", "edit"),
        "uc-arch-edit",
        "mut_flipped_expected_port_direction",
        "mutation",
        "cli-edit",
    ),
    (("architecture", "edit"), "uc-arch-edit", "normal_baseline", "normal", "cli-edit"),
}

#: The real `requirements-through-code` draft set: `requirements/edit` projects to zero oracle
#: facts and produces no draft for `normal_baseline` (a `no-deterministic-check` gap instead, R6);
#: `implementation/generate` and `verification/test` each get only the `normal_baseline` global
#: baseline (no manifest suite-variant's `related_facts` reaches those layers); `traceability/
#: validate` additionally gets `neg_unresolved_test_vector_reference` (linked via
#: `traceability:trace-link:TRC-EPB-001`) -- the R1 property this module exists to check on real
#: data: that traceability-only variant must not attach to `requirements/edit`, `implementation/
#: generate`, or `verification/test`, even though all four claims share one profile/run.
_REQUIREMENTS_THROUGH_CODE_EXPECTED_TUPLES = {
    (
        ("implementation", "generate"),
        "uc-req-to-code",
        "normal_baseline",
        "normal",
        "cli-generate-implementation",
    ),
    (
        ("traceability", "validate"),
        "uc-req-to-code",
        "neg_unresolved_test_vector_reference",
        "negative",
        "cli-validate-traceability",
    ),
    (
        ("traceability", "validate"),
        "uc-req-to-code",
        "normal_baseline",
        "normal",
        "cli-validate-traceability",
    ),
    (("verification", "test"), "uc-req-to-code", "normal_baseline", "normal", "cli-run-tests"),
}


def test_architecture_only_produces_the_expected_concrete_draft_tuples(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    actual = {_draft_tuple(draft) for draft in result["test_case_drafts"]}
    assert actual == _ARCHITECTURE_ONLY_EXPECTED_TUPLES


def test_requirements_through_code_produces_the_expected_concrete_draft_tuples(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    actual = {_draft_tuple(draft) for draft in result["test_case_drafts"]}
    assert actual == _REQUIREMENTS_THROUGH_CODE_EXPECTED_TUPLES


def test_architecture_only_and_requirements_through_code_draft_sets_are_disjoint_and_different(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    architecture_only = _plan(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    requirements_through_code = _plan(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    architecture_tuples = {_draft_tuple(d) for d in architecture_only["test_case_drafts"]}
    requirements_tuples = {_draft_tuple(d) for d in requirements_through_code["test_case_drafts"]}
    assert architecture_tuples != requirements_tuples
    assert architecture_tuples.isdisjoint(requirements_tuples)


# --------------------------------------------------------------------------
# "verify no variant is attached to a claim outside its projection" (the R1 fix, real data)
# --------------------------------------------------------------------------


def test_traceability_only_variant_never_attaches_to_the_other_three_req_to_code_claims(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """`neg_unresolved_test_vector_reference`'s `related_facts` is
    `traceability:trace-link:TRC-EPB-001` -- it must attach only to the `traceability/validate`
    claim, never to `requirements/edit`, `implementation/generate`, or `verification/test`, even
    though `requirements-through-code` claims all four in the same profile/run (the R1
    cross-multiplication regression, checked on real data)."""
    result = _plan(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    other_claim_scopes = {
        ("requirements", "edit"),
        ("implementation", "generate"),
        ("verification", "test"),
    }
    for draft in result["test_case_drafts"]:
        if draft["variant_id"] == "neg_unresolved_test_vector_reference":
            assert (draft["scope"]["layer"], draft["scope"]["operation"]) not in other_claim_scopes


def test_behavior_only_variants_never_attach_outside_behavior_generate(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """`neg_out_of_enum_brkreqtyp1`/`neg_out_of_enum_vehhldst1` are linked via
    `behavior:behavior-transition:auto_apply` -- they must never appear in `architecture-only`'s or
    `requirements-through-code`'s drafts (neither profile claims the `behavior` layer at all)."""
    behavior_only_variant_ids = {"neg_out_of_enum_brkreqtyp1", "neg_out_of_enum_vehhldst1"}
    for name in ("architecture-only", "requirements-through-code"):
        result = _plan(
            name,
            epb_manifest,
            epb_rpc,
            epb_manifest_bytes,
            epb_source_docs,
            epb_rules,
            epb_arxml_resolver,
        )
        for draft in result["test_case_drafts"]:
            assert draft["variant_id"] not in behavior_only_variant_ids, (name, draft["id"])


def test_architecture_only_mutation_variant_never_attaches_to_behavior_generate(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """`mut_flipped_expected_port_direction` is linked via
    `architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod` -- it must never appear on
    `g0-chat-only`'s `behavior/generate` claim (a different layer entirely)."""
    result = _plan(
        "g0-chat-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    for draft in result["test_case_drafts"]:
        assert draft["variant_id"] != "mut_flipped_expected_port_direction"


# --------------------------------------------------------------------------
# "g0-chat-only": inputs but no oracles -> normal variant is a no-deterministic-check gap, no
# draft (R6); any draft produced substitutes the real chat-generate path (R7)
# --------------------------------------------------------------------------


def test_g0_chat_only_normal_variant_yields_no_deterministic_check_gap_and_no_draft(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "g0-chat-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    for draft in result["test_case_drafts"]:
        assert draft["variant_id"] != "normal_baseline", (
            "behavior/generate has inputs but zero oracle facts in the real EPB manifest -- "
            "its normal variant must yield no draft (R6)"
        )

    matching_gaps = [
        gap
        for gap in result["coverage_gaps"]
        if gap["kind"] == "no-deterministic-check"
        and gap.get("layer") == "behavior"
        and gap.get("operation") == "generate"
        and gap.get("variant_id") == "normal_baseline"
    ]
    assert len(matching_gaps) == 1, result["coverage_gaps"]


def test_g0_chat_only_produced_drafts_substitute_the_real_chat_generate_path(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "g0-chat-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    # g0-chat-only's negative variants (linked via behavior:behavior-transition:auto_apply) do
    # produce drafts even though the claim has no oracles -- their outcome_check is oracle-free
    # (R6/R9). Sanity: at least one draft exists, so the substitution assertion below is
    # non-vacuous.
    assert result["test_case_drafts"], "expected at least one behavior/generate draft"

    for draft in result["test_case_drafts"]:
        assert draft["path_id"] == "chat-generate"
        for action in draft["operator_actions"]:
            assert (
                "chat: 'generate behavior specification for ...'" in action
                or "{path_" not in action
            )
            assert "{path_" not in action, action


# --------------------------------------------------------------------------
# "incomplete-profile": drafts for architecture/validate only, without authority_context, and
# exactly three finding-drafts
# --------------------------------------------------------------------------


def test_incomplete_profile_produces_drafts_for_validate_only_without_authority_context(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "incomplete-profile",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    assert result["test_case_drafts"], "expected at least one architecture/validate draft"
    scopes = {(d["scope"]["layer"], d["scope"]["operation"]) for d in result["test_case_drafts"]}
    assert scopes == {("architecture", "validate")}

    for draft in result["test_case_drafts"]:
        assert "authority_context" not in draft


def test_incomplete_profile_produces_exactly_three_finding_drafts(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        "incomplete-profile",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    finding_drafts = result["assessability_finding_drafts"]
    assert len(finding_drafts) == 3

    by_operation = {
        (draft.affected_scope[0]["layer"], draft.affected_scope[0]["operation"]): _finding_rule_id(
            draft
        )
        for draft in finding_drafts
    }
    assert by_operation == {
        ("architecture", "generate"): "empty-paths",
        ("architecture", "edit"): "missing-use-case-refs",
        ("architecture", "validate"): "missing-authority-entry",
    }


# --------------------------------------------------------------------------
# "mut_swapped_guard_priority_order is an unlinkable-variant coverage gap (never in any
# selected-variant set)"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_mut_swapped_guard_priority_order_is_always_an_unlinkable_variant_gap_never_a_draft(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    for draft in result["test_case_drafts"]:
        assert draft["variant_id"] != "mut_swapped_guard_priority_order"

    matching_gaps = [
        gap
        for gap in result["coverage_gaps"]
        if gap["kind"] == "unlinkable-variant"
        and gap.get("variant_id") == "mut_swapped_guard_priority_order"
    ]
    assert len(matching_gaps) == 1, result["coverage_gaps"]


# --------------------------------------------------------------------------
# "no adversarial variant appears anywhere"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_no_adversarial_variant_ever_appears_in_a_draft(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    for draft in result["test_case_drafts"]:
        assert draft["input_class"] != "adversarial"


# --------------------------------------------------------------------------
# "deterministic across two runs"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_plan_assessment_is_deterministic_across_two_runs_on_the_real_epb_reference(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    first = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    second = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert first == second


# --------------------------------------------------------------------------
# A `{condition: ...}` criterion is in every test case or in none
# --------------------------------------------------------------------------


def _ai_path_placements(profile: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """`(profile, has an AI-assisted path)`: the profile as committed, with no such path, and with
    one on each applicable operation in turn, so that the other operations have none."""
    none = copy.deepcopy(profile)
    claims = [claim for layer in none["layers"] for claim in layer["operations"]]
    for claim in claims:
        for path in claim["paths"]:
            path["path_class"] = "mandatory-no-llm"
    placements = [(profile, scope_resolver._has_ai_assisted_path(profile)), (none, False)]
    for index, claim in enumerate(claims):
        if claim["applicable"] and claim["paths"]:
            one = copy.deepcopy(none)
            changed = [entry for layer in one["layers"] for entry in layer["operations"]][index]
            changed["paths"][0]["path_class"] = "optional-ai-assisted"
            placements.append((one, True))
    return placements


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_a_conditional_criterion_is_in_every_test_case_or_in_none(
    name,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    epb_rules,
    epb_arxml_resolver,
):
    """`workbench.report_assembly._resolved_scope` reads the condition back off the test cases, the
    bound plan being all it has."""
    conditional = {
        entry["criterion_id"]
        for entry in catalog_loader.load_applicability_matrix()["criterion_applicability"]
        if isinstance(entry["applies_to"], dict) and "condition" in entry["applies_to"]
    }
    assert conditional
    placements = _ai_path_placements(_epb_selection.load_profile(name))
    assert {present for _, present in placements} == {True, False}
    for profile, present in placements:
        result = assessment_planner.plan_assessment(
            profile,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            source_manifest_bytes=epb_manifest_bytes,
            source_docs=epb_source_docs,
            rules=epb_rules,
            arxml_resolver=epb_arxml_resolver,
        )
        applicable = set(scope_resolver.resolve_scope(profile)["applicable_criteria"])
        expected = conditional if present else set()
        assert conditional & applicable == expected
        assert result["test_case_drafts"]
        for draft in result["test_case_drafts"]:
            assert conditional.intersection(draft["criteria"]) == expected
