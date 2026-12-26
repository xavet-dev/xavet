"""Tests for `tools/assessment/assessment_package_builder.py` and for the first of the
checks it runs, the binding of a `PlanningResult`.

Task 3 covers `_verify_planning_result_binding` -- the first of the two binding checks
(Decision #4). Every synthetic test below builds a minimal, hand-rolled
`profile`/`fact_manifest`/`planning_result` triple: `_verify_planning_result_binding` recomputes
`scope_resolver.resolve_scope(profile)` with the real, committed `applicability-matrix.yaml`/
`gates.yaml` catalogs (no override parameter exists on its signature), but the two fields this
check actually reads off that result -- `layers_in_scope`/`per_layer_operations` -- depend only on
`profile["layers"]` itself (verified against `scope_resolver.py`: `claimed_layers`/
`_operations_in_scope` do no catalog lookup at all), so an arbitrary layer/operation name is safe
to use here without needing the real catalogs to know about it.

The real-EPB integration tests additionally exercise the same function against a
genuine `assessment_planner.plan_assessment(...)`-produced `PlanningResult`, cross-checking the
synthetic-test conclusions against the real pipeline.

Task 4 adds `build_developer_package` -- real-EPB integration tests only (no synthetic fixture is
rich enough to run `materialize_payload`/`build_reference_input_manifest` meaningfully; those
functions need real, resolvable selectors and a real source manifest). It is cross-checked against
`_epb_reference_input.build_package`'s own `build_reference_input_package(...)` call for byte
identity across all four EPB profiles.

Task 8 covers `build_assessment_package_from_profile` -- the primary, documented entry point
(Decision #4). Real-EPB only: a monkeypatch guard counts `plan_assessment` calls (delegating
through to the real function, since the produced `PlanningResult` is needed to build
`finding_attribution`); a faithfulness cross-check compares its output against the same inputs run
manually through `plan_assessment` + `build_assessment_package` (Task 3-7's own composition); a
schema-invalid profile shows `PlanAssessmentError` propagates unchanged, un-wrapped, since this
entry point never reimplements `plan_assessment`'s own fail-closed call-chain; a signature
inspection guards against a future `planning_result`-shaped parameter creeping back in.

The rest has its own files:

- `test_assessment_plan_integrity.py`: the binding of the developer package, and the integrity of
  a plan;
- `test_assessment_package_builder_renderers.py`: the operator sheet, the control points and the
  evidence request.
"""

from __future__ import annotations

import copy
import inspect

import pytest

from tools.assessment import (
    applicability,
    assessment_package_builder,
    assessment_plan_integrity,
    assessment_planner,
    reference_selector,
)
from tools.assessment import schema as assessment_schema
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.tests import _epb_reference_input, _epb_selection
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import plan_profile as _real_planning_result
from tools.assessment.tests._package_builder import (
    _BUILD_ASSESSMENT_PLAN,
    _BUILD_DEVELOPER_PACKAGE,
    _AssessmentPackageBuildError,
    _basis,
    _build_real_plan,
    _fixed_finding_attribution,
    _matched_dev_manifest_and_payload,
)

_VERIFY = assessment_plan_integrity._verify_planning_result_binding
_BUILD_ASSESSMENT_PACKAGE = assessment_package_builder.build_assessment_package
_BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE = (
    assessment_package_builder.build_assessment_package_from_profile
)

# --------------------------------------------------------------------------
# synthetic fixtures
# --------------------------------------------------------------------------


def _profile(layer: str = "architecture", operation: str = "create") -> dict:
    return {
        "profile_id": "synthetic-profile",
        "layers": [
            {
                "layer": layer,
                "operations": [
                    {
                        "operation": operation,
                        "applicable": True,
                        "mandatory": True,
                        "use_case_refs": [],
                        "paths": [],
                    }
                ],
            }
        ],
    }


def _fact_manifest(canonical_ids: list[str], variant_ids: list[str]) -> dict:
    return {
        "reference_id": "synthetic-ref",
        "version": "0.1.0",
        "facts": [{"canonical_id": canonical_id} for canonical_id in canonical_ids],
        "suite_variants": [{"variant_id": variant_id} for variant_id in variant_ids],
    }


def _planning_result(
    *,
    layer: str = "architecture",
    operation: str = "create",
    selection_basis: dict | None = None,
    planning_basis: dict | None = None,
    input_facts: list[str] | None = None,
    held_back_oracle_facts: list[str] | None = None,
    test_case_drafts: list[dict] | None = None,
    coverage_gaps: list[dict] | None = None,
) -> dict:
    matched_basis = _basis(layer, operation)
    return {
        "test_case_drafts": test_case_drafts or [],
        "assessability_finding_drafts": [],
        "coverage_gaps": coverage_gaps or [],
        "selection": {
            "input_facts": [{"canonical_id": canonical_id} for canonical_id in (input_facts or [])],
            "held_back_oracle_facts": [
                {"canonical_id": canonical_id} for canonical_id in (held_back_oracle_facts or [])
            ],
            "selection_basis": selection_basis if selection_basis is not None else matched_basis,
        },
        "planning_basis": planning_basis if planning_basis is not None else matched_basis,
    }


def _rpc() -> dict:
    return {}


# --------------------------------------------------------------------------
# correctly-matched triple -> zero issues
# --------------------------------------------------------------------------


def test_correctly_matched_triple_produces_zero_issues():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest(["architecture:component:c1"], ["v1"])
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        input_facts=["architecture:component:c1"],
        test_case_drafts=[
            {
                "id": "tc-1",
                "reference_facts": ["architecture:component:c1"],
                "variant_id": "v1",
            }
        ],
        coverage_gaps=[{"kind": "unlinkable-variant", "variant_id": "v1"}],
    )
    assert _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc()) == []


# --------------------------------------------------------------------------
# selection_basis vs. planning_basis mismatch -- two distinct checks (round 2's finding that the
# two echoes are independently populated and must each be checked separately)
# --------------------------------------------------------------------------


def test_rejects_selection_basis_mismatch_while_planning_basis_still_matches():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    wrong_basis = _basis("behavior", "generate")
    planning_result = _planning_result(
        layer="architecture", operation="create", selection_basis=wrong_basis
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-scope-mismatch"
        and issue["echo"] == "selection_basis"
        for issue in issues
    )
    assert not any(issue.get("echo") == "planning_basis" for issue in issues)


def test_rejects_planning_basis_mismatch_while_selection_basis_still_matches():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    wrong_basis = _basis("behavior", "generate")
    planning_result = _planning_result(
        layer="architecture", operation="create", planning_basis=wrong_basis
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-scope-mismatch"
        and issue["echo"] == "planning_basis"
        for issue in issues
    )
    assert not any(issue.get("echo") == "selection_basis" for issue in issues)


def test_rejects_per_layer_operations_mismatch_even_when_layers_in_scope_matches():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    # Same `layers_in_scope`, but a different operation under that layer -- the
    # `per_layer_operations` field must be checked independently of `layers_in_scope`.
    wrong_basis = {
        "layers_in_scope": ["architecture"],
        "per_layer_operations": {"architecture": ["edit"]},
    }
    planning_result = _planning_result(
        layer="architecture", operation="create", selection_basis=wrong_basis
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-scope-mismatch"
        and issue["echo"] == "selection_basis"
        and issue["field"] == "per_layer_operations"
        for issue in issues
    )


# --------------------------------------------------------------------------
# canonical_id / variant_id existence checks against fact_manifest
# --------------------------------------------------------------------------


def test_rejects_reference_facts_canonical_id_missing_from_fact_manifest():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])  # no facts at all
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        test_case_drafts=[
            {
                "id": "tc-1",
                "reference_facts": ["architecture:component:missing"],
                "variant_id": None,
            }
        ],
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-unknown-canonical-id"
        and issue["canonical_id"] == "architecture:component:missing"
        for issue in issues
    )


def test_rejects_selection_input_facts_canonical_id_missing_from_fact_manifest():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        input_facts=["architecture:component:missing"],
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-unknown-canonical-id"
        and issue["source"] == "selection.input_facts"
        for issue in issues
    )


def test_rejects_test_case_draft_variant_id_missing_from_fact_manifest():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])  # no suite_variants at all
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        test_case_drafts=[{"id": "tc-1", "reference_facts": [], "variant_id": "v-missing"}],
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-unknown-variant-id"
        and issue["source"] == "test_case_drafts"
        and issue["variant_id"] == "v-missing"
        for issue in issues
    )


def test_rejects_coverage_gap_variant_id_missing_from_fact_manifest():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        coverage_gaps=[{"kind": "unlinkable-variant", "variant_id": "v-missing"}],
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert any(
        issue["issue_type"] == "planning-result-unknown-variant-id"
        and issue["source"] == "coverage_gaps"
        and issue["variant_id"] == "v-missing"
        for issue in issues
    )


# --------------------------------------------------------------------------
# never raises
# --------------------------------------------------------------------------


def test_never_raises_on_a_completely_empty_planning_result():
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    issues = _VERIFY({}, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())
    assert isinstance(issues, list)
    assert issues  # an empty PlanningResult's empty bases mismatch the real resolved scope


# --------------------------------------------------------------------------
# select_scoped_facts is never called (Decision #4: only resolve_scope is recomputed)
# --------------------------------------------------------------------------


def test_never_calls_select_scoped_facts(monkeypatch):
    def _select_scoped_facts_should_not_be_reached(*args, **kwargs):
        raise AssertionError("_verify_planning_result_binding must never call select_scoped_facts")

    monkeypatch.setattr(
        reference_selector, "select_scoped_facts", _select_scoped_facts_should_not_be_reached
    )

    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest(["architecture:component:c1"], ["v1"])
    planning_result = _planning_result(
        layer="architecture",
        operation="create",
        input_facts=["architecture:component:c1"],
    )
    # Must not raise -- proves select_scoped_facts was never reached.
    _VERIFY(planning_result, profile=profile, fact_manifest=fact_manifest, rpc=_rpc())


# --------------------------------------------------------------------------
# real EPB integration
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_planning_result_binds_cleanly_to_its_own_profile(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=epb_manifest, rpc=epb_rpc)
    assert issues == []


def test_real_epb_planning_result_rejected_against_a_different_profile(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # architecture-only (create+edit) vs. incomplete-profile (edit+generate+validate) claim
    # different (layer, operation) scopes -- a `PlanningResult` computed from one, checked
    # against the other's profile, must be rejected on both echoes at once (each independently
    # mismatching the freshly recomputed scope).
    planning_result = _real_planning_result(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    other_profile = _epb_selection.load_profile("incomplete-profile")
    issues = _VERIFY(
        planning_result, profile=other_profile, fact_manifest=epb_manifest, rpc=epb_rpc
    )
    echoes_flagged = {
        issue["echo"] for issue in issues if issue["issue_type"] == "planning-result-scope-mismatch"
    }
    assert echoes_flagged == {"selection_basis", "planning_basis"}


def test_real_epb_planning_result_rejected_when_a_referenced_fact_is_pruned_from_the_manifest(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile("architecture-only")
    planning_result = _real_planning_result(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    referenced_canonical_id = planning_result["selection"]["input_facts"][0]["canonical_id"]
    tampered_manifest = copy.deepcopy(epb_manifest)
    tampered_manifest["facts"] = [
        fact
        for fact in tampered_manifest["facts"]
        if fact["canonical_id"] != referenced_canonical_id
    ]
    issues = _VERIFY(planning_result, profile=profile, fact_manifest=tampered_manifest, rpc=epb_rpc)
    assert any(
        issue["issue_type"] == "planning-result-unknown-canonical-id"
        and issue["canonical_id"] == referenced_canonical_id
        for issue in issues
    )


# --------------------------------------------------------------------------
# build_developer_package (Task 4)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_build_developer_package_matches_build_reference_input_package(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    manifest, payload = _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )

    expected_manifest, expected_payload = _epb_reference_input.build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    assert manifest == expected_manifest
    assert payload == expected_payload


def test_build_developer_package_rejects_a_mismatched_planning_result_profile_triple(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    planning_result = _real_planning_result(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    other_profile = _epb_selection.load_profile("incomplete-profile")

    with pytest.raises(assessment_package_builder.AssessmentPackageBuildError):
        _BUILD_DEVELOPER_PACKAGE(
            planning_result,
            source_docs=epb_source_docs,
            arxml_resolver=epb_arxml_resolver,
            rpc=epb_rpc,
            fact_manifest=epb_manifest,
            source_manifest_bytes=epb_manifest_bytes,
            profile=other_profile,
        )


def test_build_developer_package_never_calls_select_scoped_facts(
    monkeypatch,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    epb_rules,
    epb_arxml_resolver,
):
    profile = _epb_selection.load_profile("architecture-only")
    planning_result = _real_planning_result(
        "architecture-only",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    def _select_scoped_facts_should_not_be_reached(*args, **kwargs):
        raise AssertionError("build_developer_package must never call select_scoped_facts")

    monkeypatch.setattr(
        reference_selector, "select_scoped_facts", _select_scoped_facts_should_not_be_reached
    )

    # Must not raise -- proves select_scoped_facts was never reached (resolve_scope, called by
    # _verify_planning_result_binding, is untouched and still runs normally).
    _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )


# --------------------------------------------------------------------------
# build_assessment_plan (Task 6, Decision #2/#4/#5). Synthetic fixtures exercise the fail-closed
# attribution/binding paths (pure dict-shape checks -- `test_case_drafts`/`coverage_gaps` are left
# empty, so these never need to satisfy `assessment-plan.schema.json`'s test-case/coverage-gap
# shapes); real-EPB integration exercises the full successful-build path (rename, `scope_ref`
# assembled from `planning_basis`, internal `validate_assessment_plan_integrity` enforcement,
# schema validity, byte-identity across two calls).
# --------------------------------------------------------------------------


def _finding_draft(description: str = "a missing field") -> applicability.FindingDraft:
    return applicability.FindingDraft(
        finding_category="assessability",
        affected_scope=[{"layer": "architecture", "operation": "create"}],
        description=description,
        source_refs=[{"ref_kind": "applicability-rule", "ref": applicability.RULE_EMPTY_PATHS}],
    )


def _matched_synthetic_inputs(*, finding_drafts: list | None = None):
    """A `(planning_result, profile, fact_manifest, manifest, payload)` tuple that is
    referentially self-consistent per `_verify_planning_result_binding`/
    `_verify_developer_package_binding` -- but carries no `test_case_drafts`/`coverage_gaps`, so
    it is only suitable for exercising `build_assessment_plan`'s fail-closed attribution/binding
    paths, never its full successful-build path (which real-EPB fixtures below cover)."""
    profile = _profile("architecture", "create")
    fact_manifest = _fact_manifest([], [])
    planning_result = _planning_result(layer="architecture", operation="create")
    planning_result["assessability_finding_drafts"] = finding_drafts or []
    manifest, payload = _matched_dev_manifest_and_payload([])
    return planning_result, profile, fact_manifest, manifest, payload


def test_build_assessment_plan_missing_finding_attribution_raises():
    draft = _finding_draft()
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs(
        finding_drafts=[draft]
    )
    with pytest.raises(_AssessmentPackageBuildError, match="missing finding_attribution"):
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution={},
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )


def test_build_assessment_plan_orphaned_finding_attribution_entry_raises():
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs()
    with pytest.raises(_AssessmentPackageBuildError, match="do not correspond to any real"):
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution={
                "not-a-real-draft-key": {
                    "finding_id": "finding-orphan",
                    "detected_by": "test-harness",
                    "detected_at": "2026-01-01T00:00:00Z",
                }
            },
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )


_ATTRIBUTION = {
    "finding_id": "finding-1",
    "detected_by": "test-harness",
    "detected_at": "2026-01-01T00:00:00Z",
}


def _refused_attribution(*entries) -> str:
    """What `build_assessment_plan` says about `entries`, one for each of as many drafts."""
    drafts = [_finding_draft(f"missing field {number}") for number, _ in enumerate(entries)]
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs(
        finding_drafts=drafts
    )
    with pytest.raises(_AssessmentPackageBuildError) as caught:
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution=dict(zip(map(applicability.finding_draft_key, drafts), entries)),
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )
    return str(caught.value)


@pytest.mark.parametrize("field", sorted(_ATTRIBUTION))
@pytest.mark.parametrize("value", ["absent", None, "", 7, ["x"]])
def test_build_assessment_plan_incomplete_attribution_raises(field, value):
    entry = {**_ATTRIBUTION, field: value}
    if value == "absent":
        del entry[field]

    assert f": ['{field}']}}" in _refused_attribution(entry)


@pytest.mark.parametrize("entry", [None, "finding-1"])
def test_build_assessment_plan_attribution_that_is_no_mapping_raises(entry):
    assert "['finding_id', 'detected_by', 'detected_at']" in _refused_attribution(entry)


def test_build_assessment_plan_entries_without_an_id_are_no_duplicates():
    """Two of them were refused as the duplicate id `None`, and beside two that share an id the
    duplicates could not be sorted."""
    without = {key: value for key, value in _ATTRIBUTION.items() if key != "finding_id"}

    for entries in ([without] * 2, [without, _ATTRIBUTION] * 2):
        message = _refused_attribution(*entries)
        assert message.count("['finding_id']") == 2 and "duplicate" not in message


_UNUSABLE_EVIDENCE_REFS = "evidence_refs of a finding_attribution entry must be a list or tuple"


@pytest.mark.parametrize(
    "value",
    [5, 0, False, "", "evidence-1", b"evidence-1", {"evidence-1": 1}, {"evidence-1"}]
    + [[""], [None], ["evidence-1", 5], ("evidence-1", "")],
    ids=repr,
)
def test_build_assessment_plan_evidence_refs_that_are_no_list_of_references_raise(value):
    """A number ended in a `TypeError`, and a string was split into its characters."""
    message = _refused_attribution(
        _ATTRIBUTION, {**_ATTRIBUTION, "finding_id": "finding-2", "evidence_refs": value}
    )
    assert _UNUSABLE_EVIDENCE_REFS in message and f": {value!r}}}" in message


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("absent", None),
        (None, None),
        ([], None),
        ((), None),
        (["b", "a"], ["b", "a"]),
        (("b", "a"), ["b", "a"]),
    ],
    ids=repr,
)
def test_usable_evidence_refs_reach_the_finding_in_their_order(value, expected):
    draft = _finding_draft()
    entry = {**_ATTRIBUTION, "evidence_refs": value}
    if value == "absent":
        del entry["evidence_refs"]

    (finding,) = assessment_package_builder._attributed_findings(
        [draft], {applicability.finding_draft_key(draft): entry}
    )

    assert finding.get("evidence_refs") == expected


def test_build_assessment_plan_duplicate_finding_id_raises():
    draft_a = _finding_draft("first missing field")
    draft_b = _finding_draft("second missing field")
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs(
        finding_drafts=[draft_a, draft_b]
    )
    key_a = applicability.finding_draft_key(draft_a)
    key_b = applicability.finding_draft_key(draft_b)
    assert key_a != key_b  # distinct descriptions -> distinct digests -> distinct keys

    with pytest.raises(_AssessmentPackageBuildError, match="duplicate caller-chosen finding_id"):
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution={
                key_a: {
                    "finding_id": "same-finding-id",
                    "detected_by": "test-harness",
                    "detected_at": "2026-01-01T00:00:00Z",
                },
                key_b: {
                    "finding_id": "same-finding-id",
                    "detected_by": "test-harness",
                    "detected_at": "2026-01-01T00:00:00Z",
                },
            },
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )


def test_build_assessment_plan_rejects_a_mismatched_planning_result_profile_triple():
    planning_result, _matched_profile, fact_manifest, manifest, payload = (
        _matched_synthetic_inputs()
    )
    other_profile = _profile("behavior", "generate")
    with pytest.raises(_AssessmentPackageBuildError, match="not referentially bound"):
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=other_profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution={},
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )


def test_build_assessment_plan_rejects_a_developer_package_not_bound_to_planning_result():
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs()
    tampered_payload = copy.deepcopy(payload)
    tampered_payload["entries"] = [{"canonical_id": "unexpected:entry"}]
    with pytest.raises(_AssessmentPackageBuildError, match="not genuinely bound"):
        _BUILD_ASSESSMENT_PLAN(
            planning_result,
            profile=profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            finding_attribution={},
            developer_package_manifest=manifest,
            developer_package_payload=tampered_payload,
        )


# --------------------------------------------------------------------------
# build_assessment_plan -- real EPB integration
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_build_assessment_plan_produces_a_schema_valid_plan(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    plan, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    result = assessment_schema.validate_data(
        plan, "assessment-plan", source_label=f"<{name} assessment_plan>"
    )
    assert result.ok, result.format_report()


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_scope_ref_is_assembled_from_planning_basis(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    plan, planning_result, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    planning_basis = planning_result["planning_basis"]
    assert plan["scope_ref"]["layers"] == list(planning_basis["layers_in_scope"])
    assert plan["scope_ref"]["per_layer_operations"] == {
        layer: list(operations)
        for layer, operations in planning_basis["per_layer_operations"].items()
    }


def test_real_epb_variant_id_and_path_id_renamed_on_every_test_case_and_coverage_gap(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # g0-chat-only produces both a test-case draft (variant_id+path_id) and a
    # no-deterministic-check coverage gap carrying variant_id *and* path_id -- exercising both
    # renames on both document sections in one profile.
    name = "g0-chat-only"
    plan, planning_result, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert planning_result["test_case_drafts"], "need at least one draft to exercise the rename"
    assert any("path_id" in gap for gap in planning_result["coverage_gaps"]), (
        "need at least one coverage gap carrying path_id to exercise the rename"
    )

    for test_case in plan["test_cases"]:
        assert "variant_id" not in test_case
        assert "path_id" not in test_case
        assert test_case["variant_ref"]
        assert test_case["path_ref"]

    for gap in plan["coverage_gaps"]:
        assert "variant_id" not in gap
        assert "path_id" not in gap
    assert any("variant_ref" in gap for gap in plan["coverage_gaps"])
    assert any("path_ref" in gap for gap in plan["coverage_gaps"])


def test_real_epb_build_assessment_plan_byte_identical_across_two_calls_with_identical_inputs(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "architecture-only"
    args = (
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    plan_1, *_ = _build_real_plan(*args)
    plan_2, *_ = _build_real_plan(*args)
    assert canonical_json_digest(plan_1) == canonical_json_digest(plan_2)


def test_real_epb_build_assessment_plan_rejects_unknown_criteria_ref_via_internal_integrity_check(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "architecture-only"
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert planning_result["test_case_drafts"], "need at least one draft to tamper"
    assert not planning_result["assessability_finding_drafts"], (
        "architecture-only is expected to be a complete profile with no finding drafts"
    )

    manifest, payload = _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )

    # Tampering `criteria` alone leaves every referenced fact/variant/path id untouched, so
    # neither binding check (_verify_planning_result_binding/_verify_developer_package_binding)
    # rejects this -- only the internal validate_assessment_plan_integrity call catches it.
    tampered = copy.deepcopy(planning_result)
    tampered["test_case_drafts"][0]["criteria"] = ["not-a-real-criterion"]

    with pytest.raises(_AssessmentPackageBuildError, match="unknown-criteria-refs"):
        _BUILD_ASSESSMENT_PLAN(
            tampered,
            profile=profile,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            finding_attribution={},
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        )


def test_real_epb_attaches_non_empty_evidence_refs_when_finding_attribution_supplies_them(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """`finding_attribution`'s optional `evidence_refs` (threaded through `build_assessment_plan`
    into `applicability.to_finding`) is exercised here with a genuinely non-empty value --
    elsewhere in this module `_fixed_finding_attribution` never sets it, so a regression in that
    wiring (e.g. `to_finding` silently dropping `evidence_refs`, or `build_assessment_plan` never
    forwarding it) would otherwise go undetected. `incomplete-profile` is the only real EPB
    SUT-profile fixture with any `assessability_finding_drafts` to attach attribution to."""
    name = "incomplete-profile"
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    drafts = planning_result["assessability_finding_drafts"]
    assert len(drafts) == 3

    manifest, payload = _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )

    ordered = sorted(drafts, key=applicability.finding_draft_key)
    finding_attribution = {
        applicability.finding_draft_key(draft): {
            "finding_id": f"finding-{index:03d}",
            "detected_by": "test-assessment-package-builder",
            "detected_at": "2026-01-01T00:00:00Z",
            # Only the first entry carries evidence_refs, to also prove the field stays optional
            # (absent on the others) rather than leaking across attribution entries.
            **({"evidence_refs": ["docs/dev/evidence-001.md"]} if index == 0 else {}),
        }
        for index, draft in enumerate(ordered)
    }

    plan = _BUILD_ASSESSMENT_PLAN(
        planning_result,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        finding_attribution=finding_attribution,
        developer_package_manifest=manifest,
        developer_package_payload=payload,
    )

    result = assessment_schema.validate_data(
        plan, "assessment-plan", source_label=f"<{name} assessment_plan with evidence_refs>"
    )
    assert result.ok, result.format_report()

    findings_by_id = {finding["id"]: finding for finding in plan["assessability_findings"]}
    assert findings_by_id["finding-000"]["evidence_refs"] == ["docs/dev/evidence-001.md"]
    assert "evidence_refs" not in findings_by_id["finding-001"]
    assert "evidence_refs" not in findings_by_id["finding-002"]


# --------------------------------------------------------------------------
# build_assessment_package (Task 7, Decision #4) -- the composer. Calls
# `build_developer_package` first, then `build_assessment_plan` bound to *its* output, that order
# never reversed. Synthetic fixtures exercise call-order instrumentation and the
# rejected-before-anything-is-built path; real-EPB integration exercises the successful
# three-piece-bundle path (reference_input_ref agreement, byte-identity across two calls).
# --------------------------------------------------------------------------


def test_build_assessment_package_calls_build_developer_package_before_build_assessment_plan(
    monkeypatch,
):
    planning_result, profile, fact_manifest, manifest, payload = _matched_synthetic_inputs()
    call_order: list[str] = []

    def _fake_build_developer_package(*args, **kwargs):
        call_order.append("build_developer_package")
        return manifest, payload

    def _fake_build_assessment_plan(*args, **kwargs):
        call_order.append("build_assessment_plan")
        assert call_order == ["build_developer_package", "build_assessment_plan"], (
            "build_assessment_package must call build_developer_package before "
            "build_assessment_plan -- never the reverse"
        )
        assert kwargs["developer_package_manifest"] is manifest
        assert kwargs["developer_package_payload"] is payload
        return {
            "scope_ref": {},
            "reference_ref": {},
            "reference_input_ref": {},
            "planning_basis": {},
            "test_cases": [],
            "assessability_findings": [],
            "coverage_gaps": [],
        }

    monkeypatch.setattr(
        assessment_package_builder, "build_developer_package", _fake_build_developer_package
    )
    monkeypatch.setattr(
        assessment_package_builder, "build_assessment_plan", _fake_build_assessment_plan
    )

    result = _BUILD_ASSESSMENT_PACKAGE(
        planning_result,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=_rpc(),
        source_docs={},
        arxml_resolver=None,
        source_manifest_bytes=b"",
        finding_attribution={},
    )

    assert call_order == ["build_developer_package", "build_assessment_plan"]
    assert set(result) == {"assessment_plan", "reference_input_manifest", "reference_input_payload"}
    assert result["reference_input_manifest"] is manifest
    assert result["reference_input_payload"] is payload


def test_build_assessment_package_rejects_mismatched_triple_before_any_package_is_built(
    monkeypatch,
):
    planning_result, _matched_profile, fact_manifest, _manifest, _payload = (
        _matched_synthetic_inputs()
    )
    other_profile = _profile("behavior", "generate")

    def _materialize_payload_should_not_be_reached(*args, **kwargs):
        raise AssertionError(
            "build_assessment_package must not build any package for a planning_result not "
            "referentially bound to the supplied (profile, fact_manifest, rpc)"
        )

    def _build_reference_input_manifest_should_not_be_reached(*args, **kwargs):
        raise AssertionError(
            "build_assessment_package must not build any package for a planning_result not "
            "referentially bound to the supplied (profile, fact_manifest, rpc)"
        )

    monkeypatch.setattr(
        assessment_package_builder,
        "materialize_payload",
        _materialize_payload_should_not_be_reached,
    )
    monkeypatch.setattr(
        assessment_package_builder,
        "build_reference_input_manifest",
        _build_reference_input_manifest_should_not_be_reached,
    )

    with pytest.raises(_AssessmentPackageBuildError, match="not referentially bound"):
        _BUILD_ASSESSMENT_PACKAGE(
            planning_result,
            profile=other_profile,
            fact_manifest=fact_manifest,
            rpc=_rpc(),
            source_docs={},
            arxml_resolver=None,
            source_manifest_bytes=b"",
            finding_attribution={},
        )


def _build_real_package(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    finding_attribution = _fixed_finding_attribution(
        planning_result["assessability_finding_drafts"]
    )
    return _BUILD_ASSESSMENT_PACKAGE(
        planning_result,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        source_manifest_bytes=epb_manifest_bytes,
        finding_attribution=finding_attribution,
    )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_build_assessment_package_reference_input_ref_matches_returned_digests(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    package = _build_real_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    reference_input_ref = package["assessment_plan"]["reference_input_ref"]
    assert reference_input_ref["manifest_content_hash"] == canonical_json_digest(
        package["reference_input_manifest"]
    )
    assert reference_input_ref["payload_content_hash"] == canonical_json_digest(
        package["reference_input_payload"]
    )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_build_assessment_package_matches_separate_lower_level_calls(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Cross-check: the composed bundle must be identical to what a caller manually running
    # build_developer_package then build_assessment_plan (Task 4's/Task 6's own tests) would
    # produce -- proving build_assessment_package adds no behavior of its own beyond composition.
    package = _build_real_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    expected_plan, _planning_result, _profile, expected_manifest, expected_payload = (
        _build_real_plan(
            name,
            epb_manifest,
            epb_rpc,
            epb_manifest_bytes,
            epb_source_docs,
            epb_rules,
            epb_arxml_resolver,
        )
    )
    assert package["reference_input_manifest"] == expected_manifest
    assert package["reference_input_payload"] == expected_payload
    assert package["assessment_plan"] == expected_plan


def test_real_epb_build_assessment_package_byte_identical_across_two_calls_with_identical_inputs(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "architecture-only"
    args = (
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    package_1 = _build_real_package(*args)
    package_2 = _build_real_package(*args)
    assert canonical_json_digest(package_1) == canonical_json_digest(package_2)


# --------------------------------------------------------------------------
# build_assessment_package_from_profile (Task 8, Decision #4) -- the primary, documented entry
# point. Owns the only `plan_assessment` call in this module and never accepts an externally
# supplied `PlanningResult` at all.
# --------------------------------------------------------------------------


def test_real_epb_build_assessment_package_from_profile_calls_plan_assessment_exactly_once(
    monkeypatch,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    epb_rules,
    epb_arxml_resolver,
):
    # architecture-only is a complete profile with no finding drafts (asserted elsewhere in this
    # file), so finding_attribution={} is valid here without needing to inspect drafts first.
    profile = _epb_selection.load_profile("architecture-only")
    real_plan_assessment = assessment_package_builder.plan_assessment
    calls: list[int] = []

    def _counting_plan_assessment(*args, **kwargs):
        calls.append(1)
        return real_plan_assessment(*args, **kwargs)

    monkeypatch.setattr(assessment_package_builder, "plan_assessment", _counting_plan_assessment)

    _BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
        finding_attribution={},
    )

    assert len(calls) == 1


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_real_epb_build_assessment_package_from_profile_matches_manual_composition(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Faithfulness cross-check: build_assessment_package_from_profile(profile, ...) must produce
    # the identical bundle a caller manually running plan_assessment(...) then
    # build_assessment_package(planning_result, ...) on the same inputs would produce -- proving
    # this entry point adds no behavior of its own beyond that exact composition.
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    finding_attribution = _fixed_finding_attribution(
        planning_result["assessability_finding_drafts"]
    )

    expected = _BUILD_ASSESSMENT_PACKAGE(
        planning_result,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        source_manifest_bytes=epb_manifest_bytes,
        finding_attribution=finding_attribution,
    )

    actual = _BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
        finding_attribution=finding_attribution,
    )

    assert actual == expected


def test_real_epb_build_assessment_package_from_profile_propagates_plan_assessment_error(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # A schema-invalid profile is rejected by plan_assessment's own fixed, fail-closed call-chain
    # -- build_assessment_package_from_profile must not catch/wrap/reimplement any of that; the
    # same PlanAssessmentError plan_assessment itself would raise propagates unchanged.
    profile = copy.deepcopy(_epb_selection.load_profile("architecture-only"))
    del profile["profile_id"]

    with pytest.raises(assessment_planner.PlanAssessmentError):
        _BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE(
            profile,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            source_manifest_bytes=epb_manifest_bytes,
            source_docs=epb_source_docs,
            rules=epb_rules,
            arxml_resolver=epb_arxml_resolver,
            finding_attribution={},
        )


def test_real_epb_build_assessment_package_from_profile_byte_identical_across_two_calls(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile("architecture-only")
    kwargs = dict(
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
        finding_attribution={},
    )
    result_1 = _BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE(profile, **kwargs)
    result_2 = _BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE(profile, **kwargs)
    assert canonical_json_digest(result_1) == canonical_json_digest(result_2)


def test_build_assessment_package_from_profile_signature_has_no_planning_result_parameter():
    # Guards against future scope creep re-adding an external PlanningResult injection seam
    # (Decision #4) -- this function's signature must never grow a planning_result/selection-
    # shaped parameter.
    params = inspect.signature(_BUILD_ASSESSMENT_PACKAGE_FROM_PROFILE).parameters
    assert "planning_result" not in params
    assert "selection" not in params
    assert "selection_result" not in params
    assert set(params) == {
        "profile",
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "generation_rules",
        "arxml_resolver",
        "finding_attribution",
    }
