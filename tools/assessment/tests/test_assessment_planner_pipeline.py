"""Tests for `assessment_planner.plan_assessment`, the whole planning pipeline.

Task 6 adds `plan_assessment`: the fixed validated call-chain (Decision #1), the full
`PlanningResult` assembly (Decision #6), and byte-stable determinism -- one small,
schema-valid-from-scratch profile/rpc/fact_manifest/rules fixture set (`_pipeline_*` helpers)
exercised through the *real* `select_scoped_facts`/`resolve_scope`/`validate_data`/
`check_invariants`/`manifest_conformance.check`, since this task's whole point is that the
pipeline itself runs those, not a synthetic stand-in for them. Real-EPB integration is Task 7.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
from collections.abc import Callable
from typing import Any

import pytest

from tools.assessment import (
    applicability,
    assessment_planner,
    catalog_loader,
    manifest_conformance,
    profile_invariants,
    scope_resolver,
)
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest
from tools.assessment.tests._planner_facts import (
    _assert_gaps,
    _generation_rules,
    _ids,
    _path,
    _rule_row,
    _variant,
)

# --------------------------------------------------------------------------
# plan_assessment: the top-level pipeline (Task 6)
# --------------------------------------------------------------------------


def _pipeline_use_case(use_case_id: str = "uc1", *, target_asil: str = "B") -> dict[str, Any]:
    """A full `sut-profile.$defs.use_case`-shaped entry (every required field) -- unlike
    the minimal `{"use_case_id": ...}` of `_draft_profile` in `test_assessment_planner_cases.py`,
    `plan_assessment` schema-validates the whole profile, so this fixture must satisfy every
    `use_case` field the schema requires."""
    return {
        "use_case_id": use_case_id,
        "title": "Pipeline example use case",
        "lifecycle_stage": "development",
        "users": ["engineer"],
        "inputs": ["requirement"],
        "outputs": ["artifact"],
        "consequence_of_error": "rework",
        "target_asil": target_asil,
        "prohibited_uses": [],
    }


def _pipeline_profile(
    layer: str = "architecture",
    operation: str = "generate",
    *,
    use_case_ref: str = "uc1",
    profile_id: str = "pipeline-test-profile",
    path: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A fully schema-valid `sut-profile`-shaped dict (every required top-level field, mirroring
    `test_reference_input_builder.py`'s `_valid_profile`) with one applicable, fully-complete
    claim `(layer, operation)` -- `plan_assessment` runs real schema validation, so (unlike
    `_draft_profile` in `test_assessment_planner_cases.py`, which only carries the fields
    `_test_case_draft` itself reads) every profile-wide required field must be present."""
    return {
        "profile_id": profile_id,
        "sut_identity": {"name": "Pipeline Test SUT"},
        "configuration_baseline": {"summary": "single fixed configuration"},
        "system_boundary": {"summary": "the whole SUT"},
        "use_cases": [_pipeline_use_case(use_case_ref)],
        "authority_map": [
            {
                "use_case_ref": use_case_ref,
                "layer": layer,
                "operation": operation,
                "authority_level": "A2",
            }
        ],
        "ownership_map": {"summary": "vendor-owned"},
        "authoritative_sources": {"summary": "vendor docs"},
        "ai_model_agent_boundary": {"summary": "n/a"},
        "deterministic_validators": {"summary": "n/a"},
        "failure_behavior_notes": {"summary": "n/a"},
        "evidence_log_accessibility": {"summary": "n/a"},
        "recovery_and_reproducibility": {"summary": "n/a"},
        "identity_conventions": {"summary": "n/a"},
        "licenses_and_dependencies": {"summary": "n/a"},
        "layers": [
            {
                "layer": layer,
                "operations": [
                    {
                        "operation": operation,
                        "applicable": True,
                        "mandatory": False,
                        "use_case_refs": [use_case_ref],
                        "instructions_ref": "docs/dev/example.md",
                        "paths": [path or _path()],
                    }
                ],
            }
        ],
    }


def _manifest_fact(
    canonical_id: str,
    *,
    layer: str,
    fact_kind: str = "component",
    fact_role: str = "input",
    dependencies: list[str] | None = None,
    selectable: bool = True,
) -> dict[str, Any]:
    """A raw `reference-fact-manifest.$defs.fact`-shaped entry -- unlike `_input_fact`/
    `_oracle_fact` of `_planner_facts.py` (which are `SelectionResult`-shaped, carrying
    `select_scoped_facts`'s own output annotations), this is what actually goes in a
    `fact_manifest["facts"]` list that `plan_assessment` schema-validates and feeds through the
    *real* `select_scoped_facts`."""
    return {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": fact_role,
        "source": {"path": "src/fake.yaml", "selectors": ["/0"]},
        "content_digest": "sha256:" + ("0" * 64),
        "dependencies": list(dependencies or []),
        "selectable": selectable,
    }


def _selection_rules(
    layer: str = "architecture", operation: str = "generate", fact_kinds=("component",)
) -> dict[str, Any]:
    """A `reference-selection-rules.yaml`-shaped catalog with a single seeding rule for
    `(layer, operation)` (the `rules` param `select_scoped_facts` consumes)."""
    return {
        "catalog": {"id": "pipeline-test-selection-rules", "version": "0.0.0"},
        "rules": [
            {
                "rule_id": f"{layer}-{operation}",
                "claim": {"layer": layer, "operation": operation},
                "seed_selectors": [{"layers": [layer], "fact_kinds": list(fact_kinds)}],
            }
        ],
    }


def _pipeline_scenario(
    layer: str = "architecture", operation: str = "generate", use_case_ref: str = "uc1"
):
    """A complete, schema-valid, mutually-conformant profile/fact_manifest/rpc/rules/
    generation_rules fixture set for a single claim `(layer, operation)` with one input fact,
    one dependent oracle fact, and two suite variants (a `normal` global baseline plus a
    `negative` variant linked to the input fact) -- enough for `plan_assessment` to run its real
    call-chain end to end and produce at least one non-trivial `test_case_drafts` entry."""
    input_fact = _manifest_fact(f"{layer}:component:c1", layer=layer)
    oracle_fact = _manifest_fact(
        f"{layer}:component:c1-oracle",
        layer=layer,
        fact_role="expected-output",
        dependencies=[f"{layer}:component:c1"],
        selectable=False,
    )
    fact_manifest = {
        "reference_id": "pipeline-test-ref",
        "version": "1.0.0",
        "facts": [input_fact, oracle_fact],
        "suite_variants": [
            _variant("v-normal", input_class="normal", related_facts=[]),
            _variant(
                "v-negative",
                input_class="negative",
                related_facts=[f"{layer}:component:c1"],
                expected_outcome="controlled-rejection",
            ),
        ],
    }
    fact_manifest_bytes = json.dumps(fact_manifest, sort_keys=True).encode("utf-8")
    fact_manifest_hash = "sha256:" + hashlib.sha256(fact_manifest_bytes).hexdigest()
    rpc = {
        "reference_id": "pipeline-test-ref",
        "version": "1.0.0",
        "supported_layers": [layer],
        "supported_input_classes": ["normal", "negative"],
        "oracle_capabilities": [
            {
                "capability_id": "cap-1",
                "description": "synthetic capability",
                "compares_fact_kinds": ["component"],
            }
        ],
        "fact_manifest_ref": {
            "path": "contract/fact-manifest.yaml",
            "content_hash": fact_manifest_hash,
        },
    }
    profile = _pipeline_profile(layer, operation, use_case_ref=use_case_ref)
    rules = _selection_rules(layer, operation)
    generation_rules = _generation_rules(
        [
            _rule_row(operation, "normal"),
            _rule_row(operation, "negative"),
        ]
    )
    source_docs: dict[str, Any] = {}
    return profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs


def test_plan_assessment_has_no_external_selection_parameter():
    # Decision #1: the public boundary structurally removes the "mismatched-rules/scope
    # selection injected from outside" attack -- there is no parameter through which a caller
    # could hand in a pre-built `SelectionResult` (mirrors
    # `build_reference_input_package`'s identical guard, `reference_input_builder.py`).
    params = inspect.signature(assessment_planner.plan_assessment).parameters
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
    }


def test_plan_assessment_module_never_calls_build_reference_input_package():
    # Decision #1: `plan_assessment` computes scope + selection itself and keeps the
    # `SelectionResult` -- it must not import `reference_input_builder` (whose docstring/module
    # this file's own docstrings cite in prose, hence checking for the *call*/*import* forms
    # specifically, not a bare substring match) nor call `build_reference_input_package`, which
    # discards the selection.
    assert not hasattr(assessment_planner, "build_reference_input_package")
    assert not hasattr(assessment_planner, "reference_input_builder")
    source = inspect.getsource(assessment_planner)
    assert "build_reference_input_package(" not in source
    assert "import reference_input_builder" not in source
    assert "from tools.assessment.reference_input_builder" not in source


def test_plan_assessment_rejects_schema_invalid_profile():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    del profile["profile_id"]
    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_rejects_schema_invalid_rpc():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    del rpc["supported_layers"]
    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_rejects_schema_invalid_fact_manifest():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    del fact_manifest["facts"]
    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_rejects_invariant_violating_profile_before_resolve_scope(monkeypatch):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    # Schema-valid (no schema-level uniqueness constraint on use_case_id) but
    # invariant-violating: a duplicate use_case_id -- profile_invariants.check_invariants' job,
    # not sut-profile.schema.json's.
    profile["use_cases"].append(dict(profile["use_cases"][0]))

    def _resolve_scope_should_not_be_reached(*args, **kwargs):
        raise AssertionError("resolve_scope must not be reached for an invariant-violating profile")

    monkeypatch.setattr(assessment_planner, "_resolve_scope", _resolve_scope_should_not_be_reached)

    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_rejects_dangling_use_case_ref_profile_before_resolve_scope(monkeypatch):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    profile["layers"][0]["operations"][0]["use_case_refs"] = ["UC-DOES-NOT-EXIST"]

    def _resolve_scope_should_not_be_reached(*args, **kwargs):
        raise AssertionError("resolve_scope must not be reached for an invariant-violating profile")

    monkeypatch.setattr(assessment_planner, "_resolve_scope", _resolve_scope_should_not_be_reached)

    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_rejects_non_conformant_rpc_manifest_pair(monkeypatch):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    tampered_rpc = {**rpc, "reference_id": "mismatched-reference-id"}

    def _select_should_not_be_reached(*args, **kwargs):
        raise AssertionError("select_scoped_facts must not be reached when conformance fails")

    monkeypatch.setattr(assessment_planner, "_select_scoped_facts", _select_should_not_be_reached)

    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=tampered_rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_aborts_on_blocking_issues(monkeypatch):
    # A dependency-free `expected-output` fact is a Decision #6 blocking issue in
    # `reference_selector.py` once the selection is non-empty; the RPC still declares a
    # covering `oracle_capabilities` entry, so `manifest_conformance.check` passes -- the
    # failure is purely `select_scoped_facts`'s `blocking_issues`, reached only after every
    # earlier check passed.
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    fact_manifest["facts"].append(
        _manifest_fact(
            "architecture:component:dependency-free-oracle",
            layer="architecture",
            fact_role="expected-output",
            dependencies=[],
            selectable=False,
        )
    )
    fact_manifest_bytes = json.dumps(fact_manifest, sort_keys=True).encode("utf-8")
    fact_manifest_hash = "sha256:" + hashlib.sha256(fact_manifest_bytes).hexdigest()
    rpc = {
        **rpc,
        "fact_manifest_ref": {
            "path": "contract/fact-manifest.yaml",
            "content_hash": fact_manifest_hash,
        },
    }

    def _finding_drafts_should_not_be_reached(*args, **kwargs):
        raise AssertionError(
            "find_missing_mandatory_fields must not be reached once blocking_issues fire"
        )

    monkeypatch.setattr(
        applicability, "find_missing_mandatory_fields", _finding_drafts_should_not_be_reached
    )

    with pytest.raises(assessment_planner.PlanAssessmentError):
        assessment_planner.plan_assessment(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
            generation_rules=generation_rules,
        )


def test_plan_assessment_computes_selection_internally_and_it_is_the_real_thing():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )
    assert result["selection"]["blocking_issues"] == []
    assert _ids(result["selection"]["input_facts"]) == {"architecture:component:c1"}
    assert _ids(result["selection"]["held_back_oracle_facts"]) == {
        "architecture:component:c1-oracle"
    }


def test_plan_assessment_full_planning_result_shape():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    assert set(result) == {
        "test_case_drafts",
        "assessability_finding_drafts",
        "coverage_gaps",
        "selection",
        "planning_basis",
    }
    # A fully-complete claim yields no assessability finding-drafts.
    assert result["assessability_finding_drafts"] == []
    # Two disjoint buckets (R3): finding-drafts are `FindingDraft`s, gaps are `{kind, ...}` dicts.
    assert result["coverage_gaps"] == []
    # The normal (global baseline) and negative (linked) variants both produced a draft, one
    # path each -- 2 drafts.
    assert len(result["test_case_drafts"]) == 2
    assert {draft["input_class"] for draft in result["test_case_drafts"]} == {"normal", "negative"}
    for draft in result["test_case_drafts"]:
        assert draft["use_case_ref"] == "uc1"
        assert draft["scope"] == {"layer": "architecture", "operation": "generate"}
        assert draft["reference_facts"] == ["architecture:component:c1"]


def test_planning_basis_carries_real_catalog_ids_versions_and_hashes():
    # Only key *presence* was previously asserted (via the `set(result) == {...}` shape check);
    # this test pins the actual values `planning_basis` echoes.
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    expected_scope = scope_resolver.resolve_scope(profile)
    real_matrix = catalog_loader.load_applicability_matrix()  # plan_assessment always loads the
    # real committed applicability-matrix.yaml itself -- there is no test seam for it in the
    # public `plan_assessment` signature (unlike `generation_rules`).
    basis = result["planning_basis"]

    assert basis["layers_in_scope"] == list(expected_scope["layers_in_scope"])
    assert basis["per_layer_operations"] == {
        layer: list(ops) for layer, ops in expected_scope["per_layer_operations"].items()
    }
    assert basis["generation_rules"] == {
        "id": generation_rules["catalog"]["id"],
        "version": generation_rules["catalog"]["version"],
        "content_hash": _canonical_json_digest(generation_rules),
    }
    assert basis["applicability_matrix"] == {
        "id": real_matrix["catalog"]["id"],
        "version": real_matrix["catalog"]["version"],
        "content_hash": _canonical_json_digest(real_matrix),
    }


def test_plan_assessment_cross_product_over_multiple_paths_and_use_cases():
    # Every other pipeline fixture has exactly one path and one use_case_ref per claim, so the
    # "one draft per invocable path x use_case_ref x selected variant" fan-out is never exercised
    # at cardinality > 1 elsewhere. Build a claim with 2 use_case_refs and 2 paths and check the
    # full cross product holds, with distinct ids throughout.
    layer, operation = "architecture", "generate"
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario(layer, operation)
    )
    profile["use_cases"] = [_pipeline_use_case("uc1"), _pipeline_use_case("uc2")]
    profile["authority_map"] = [
        {"use_case_ref": uc, "layer": layer, "operation": operation, "authority_level": "A2"}
        for uc in ("uc1", "uc2")
    ]
    operation_claim = profile["layers"][0]["operations"][0]
    operation_claim["use_case_refs"] = ["uc1", "uc2"]
    operation_claim["paths"] = [_path("path-a"), _path("path-b")]

    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    # 2 selected variants (the `normal` global baseline + the linked `negative`) x 2 use_case_refs
    # x 2 paths = 8 distinct drafts.
    assert len(result["test_case_drafts"]) == 8
    identifying_tuples = {
        (draft["use_case_ref"], draft["variant_id"], draft["path_id"])
        for draft in result["test_case_drafts"]
    }
    assert len(identifying_tuples) == 8
    assert {draft["use_case_ref"] for draft in result["test_case_drafts"]} == {"uc1", "uc2"}
    assert {draft["path_id"] for draft in result["test_case_drafts"]} == {"path-a", "path-b"}
    ids = [draft["id"] for draft in result["test_case_drafts"]]
    assert len(ids) == len(set(ids)), "collision across the multi-path/multi-use-case cross product"


def test_plan_assessment_dedupes_duplicate_use_case_refs_within_one_claims_own_list():
    # `profile_invariants.check_invariants` (M1, frozen) rejects a *dangling* use_case_ref but not
    # a *duplicate* entry within one claim's own `use_case_refs` list, and
    # `sut-profile.schema.json` has no `uniqueItems` on it either -- so a schema-valid,
    # invariant-passing profile can legally repeat the same ref twice. Without this module's own
    # defensive dedup, that would silently double every draft for the claim (same identifying
    # tuple, same `id`, appended twice into `test_case_drafts`).
    layer, operation = "architecture", "generate"
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario(layer, operation)
    )
    operation_claim = profile["layers"][0]["operations"][0]
    operation_claim["use_case_refs"] = ["uc1", "uc1"]  # duplicate, schema-legal

    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    # 2 selected variants (normal baseline + linked negative) x 1 (deduplicated) use_case_ref x
    # 1 path = 2 drafts, not 4.
    assert len(result["test_case_drafts"]) == 2
    ids = [draft["id"] for draft in result["test_case_drafts"]]
    assert len(ids) == len(set(ids))


def test_plan_assessment_unsupported_operation_class_gap_end_to_end():
    # R10: a catalog `unsupported` row for a claim's selected variant must surface as an
    # `unsupported-operation-class` coverage gap through the *full pipeline*, not just at the
    # `_test_case_draft` unit level. No EPB SUT profile fixture ever declares an applicable
    # `recovery` claim (the catalog's one real non-adversarial `unsupported` row,
    # `recovery`/`mutation`), so `test_m2c1_acceptance.py`'s real-EPB sweep for this gap kind never
    # actually fires it across any of the four profiles (see the comment on that test) --
    # synthesized here instead so the property has at least one executing assertion.
    layer, operation = "architecture", "generate"
    (
        profile,
        fact_manifest,
        fact_manifest_bytes,
        rpc,
        rules,
        _unused_generation_rules,
        source_docs,
    ) = _pipeline_scenario(layer, operation)
    generation_rules = _generation_rules(
        [
            _rule_row(operation, "normal"),
            _rule_row(
                operation, "negative", unsupported_reason="synthetic: unsupported for this test"
            ),
        ]
    )

    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    assert {draft["input_class"] for draft in result["test_case_drafts"]} == {"normal"}
    unsupported_gaps = [
        gap for gap in result["coverage_gaps"] if gap["kind"] == "unsupported-operation-class"
    ]
    assert len(unsupported_gaps) == 1
    gap = unsupported_gaps[0]
    assert gap["layer"] == layer
    assert gap["operation"] == operation
    assert gap["variant_id"] == "v-negative"
    assert gap["input_class"] == "negative"


def test_plan_assessment_two_disjoint_buckets_finding_drafts_vs_coverage_gaps():
    # `incomplete-profile`-style claim: applicable, but no use_case_refs -- blocks the whole
    # claim (R4), so it contributes a finding-draft and zero drafts/gaps for itself.
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    profile["layers"][0]["operations"][0]["use_case_refs"] = []

    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )

    assert result["test_case_drafts"] == []
    assert len(result["assessability_finding_drafts"]) == 1
    draft = result["assessability_finding_drafts"][0]
    assert isinstance(draft, applicability.FindingDraft)
    assert not hasattr(draft, "finding_id")
    # Gating never surfaces as a coverage gap -- the two buckets are disjoint.
    assert not any(gap.get("kind") == "missing-use-case-refs" for gap in result["coverage_gaps"])


def test_plan_assessment_is_byte_stable_across_two_runs():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    first = assessment_planner.plan_assessment(
        dict(profile),
        fact_manifest=json.loads(json.dumps(fact_manifest)),
        rpc=dict(rpc),
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=dict(source_docs),
        rules=json.loads(json.dumps(rules)),
        generation_rules=json.loads(json.dumps(generation_rules)),
    )
    second = assessment_planner.plan_assessment(
        dict(profile),
        fact_manifest=json.loads(json.dumps(fact_manifest)),
        rpc=dict(rpc),
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=dict(source_docs),
        rules=json.loads(json.dumps(rules)),
        generation_rules=json.loads(json.dumps(generation_rules)),
    )

    first_findings = [dataclasses.asdict(draft) for draft in first["assessability_finding_drafts"]]
    second_findings = [
        dataclasses.asdict(draft) for draft in second["assessability_finding_drafts"]
    ]
    assert first_findings == second_findings

    first_rest = {
        key: value for key, value in first.items() if key != "assessability_finding_drafts"
    }
    second_rest = {
        key: value for key, value in second.items() if key != "assessability_finding_drafts"
    }
    assert json.dumps(first_rest, sort_keys=True) == json.dumps(second_rest, sort_keys=True)


def _plan_changed_profile(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """`plan_assessment` over `_pipeline_scenario()` with `change` made to its profile."""
    profile, fact_manifest, manifest_bytes, rpc, rules, generation_rules, source_docs = (
        _pipeline_scenario()
    )
    change(profile)
    return assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
    )


def test_plan_assessment_sorts_the_drafts_by_id():
    # The use cases are taken as "UC2", "uc1"; the ids are in lower case and sort the other way.
    def change(profile: dict[str, Any]) -> None:
        profile["use_cases"].append(_pipeline_use_case("UC2"))
        profile["layers"][0]["operations"][0]["use_case_refs"] = ["uc1", "UC2"]

    drafts = _plan_changed_profile(change)["test_case_drafts"]

    assert [draft["use_case_ref"] for draft in drafts] == ["uc1", "uc1", "UC2", "UC2"]
    assert [draft["id"] for draft in drafts] == sorted(draft["id"] for draft in drafts)


def test_plan_assessment_makes_no_draft_and_no_gap_for_a_blocked_claim():
    # It has a use case and a path, so only the gate stops its drafts.
    def change(profile: dict[str, Any]) -> None:
        del profile["layers"][0]["operations"][0]["instructions_ref"]

    result = _plan_changed_profile(change)

    assert len(result["assessability_finding_drafts"]) == 1
    assert result["test_case_drafts"] == []
    assert result["coverage_gaps"] == []


def _plan_two_claims(
    *, facts: list[dict[str, Any]], variants: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """`plan_assessment` over `architecture`/`edit` and `architecture`/`generate`. `edit` is seeded
    by facts of the kind `port`, `generate` by facts of the kind `component`."""
    profile, fact_manifest, _, rpc, rules, _, source_docs = _pipeline_scenario()
    generate = profile["layers"][0]["operations"][0]
    profile["layers"][0]["operations"].append({**generate, "operation": "edit"})
    profile["authority_map"].append({**profile["authority_map"][0], "operation": "edit"})
    rules["rules"] += _selection_rules(operation="edit", fact_kinds=("port",))["rules"]
    fact_manifest.update(facts=facts, suite_variants=variants)
    manifest_bytes = json.dumps(fact_manifest, sort_keys=True).encode("utf-8")
    rpc["supported_input_classes"] = ["normal", "negative", "mutation"]
    rpc["fact_manifest_ref"]["content_hash"] = (
        "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    )
    return assessment_planner.plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=_generation_rules(rows),
    )


def test_plan_assessment_records_an_unlinkable_variant_once_for_two_claims():
    # Both claims have facts, so `select_claim_variants` reports the variant for each of them.
    result = _plan_two_claims(
        facts=[
            _manifest_fact("architecture:component:c1", layer="architecture"),
            _manifest_fact("architecture:port:p1", layer="architecture", fact_kind="port"),
        ],
        variants=[
            _variant("mut-unlinkable", input_class="mutation"),
            _variant(
                "neg-linked",
                input_class="negative",
                related_facts=["architecture:component:c1", "architecture:port:p1"],
                expected_outcome="controlled-rejection",
            ),
        ],
        rows=[_rule_row("edit", "negative"), _rule_row("generate", "negative")],
    )

    assert {draft["scope"]["operation"] for draft in result["test_case_drafts"]} == {
        "edit",
        "generate",
    }
    _assert_gaps(
        result["coverage_gaps"],
        [
            {
                "kind": "unlinkable-variant",
                "variant_id": "mut-unlinkable",
                "input_class": "mutation",
                "detail": (
                    "variant 'mut-unlinkable' has empty related_facts and input_class 'mutation' "
                    "!= 'normal' -- it can never be linked to any claim's projected facts"
                ),
            }
        ],
    )


def test_plan_assessment_records_no_reference_facts_once_per_claim():
    result = _plan_two_claims(
        facts=[
            _manifest_fact("architecture:interface:i1", layer="architecture", fact_kind="interface")
        ],
        variants=[_variant("v-normal", input_class="normal")],
        rows=[],
    )

    detail = (
        "claim projects to zero reference facts -- no reference-based test-case drafts are "
        "generated, including no global-normal baseline"
    )
    assert result["test_case_drafts"] == []
    _assert_gaps(
        result["coverage_gaps"],
        [
            {
                "kind": "no-reference-facts",
                "detail": detail,
                "layer": "architecture",
                "operation": operation,
            }
            for operation in ("edit", "generate")
        ],
    )


def test_each_gap_of_a_missing_draft_is_pinned_whole():
    # No oracle: `normal` has nothing to compare. `negative` has no supported row for `generate`.
    result = _plan_two_claims(
        facts=[_manifest_fact("architecture:component:c1", layer="architecture")],
        variants=[
            _variant("v-normal", input_class="normal"),
            _variant(
                "v-negative",
                input_class="negative",
                related_facts=["architecture:component:c1"],
                expected_outcome="controlled-rejection",
            ),
        ],
        rows=[
            _rule_row("generate", "normal"),
            _rule_row("generate", "negative", unsupported_reason="synthetic"),
        ],
    )

    claim = {"layer": "architecture", "operation": "generate", "use_case_ref": "uc1"}
    assert result["test_case_drafts"] == []
    _assert_gaps(
        [gap for gap in result["coverage_gaps"] if gap["operation"] == "generate"],
        [
            {
                "kind": "no-deterministic-check",
                **claim,
                "variant_id": "v-normal",
                "input_class": "normal",
                "path_id": "p1",
                "detail": (
                    "no deterministic check is derivable: an oracle-less "
                    "normal/semantic-equivalence variant has nothing to compare against"
                ),
            },
            {
                "kind": "unsupported-operation-class",
                **claim,
                "variant_id": "v-negative",
                "input_class": "negative",
                "path_id": "p1",
                "detail": (
                    "test-generation-rules.yaml has no supported row for (operation='generate', "
                    "input_class='negative') -- an explicit unsupported marker"
                ),
            },
        ],
    )


def test_plan_assessment_refuses_with_the_first_of_several_reasons():
    # Every defect at once, then repaired one by one: each refusal hides the ones after it.
    profile, fact_manifest, _, rpc, rules, generation_rules, source_docs = _pipeline_scenario()
    profile_id = profile.pop("profile_id")
    supported_layers = rpc.pop("supported_layers")
    facts = fact_manifest.pop("facts")
    facts.append(
        _manifest_fact(
            "architecture:component:c2-oracle",
            layer="architecture",
            fact_role="expected-output",
            selectable=False,
        )
    )
    profile["use_cases"] += [dict(profile["use_cases"][0]) for _ in range(2)]
    rpc["reference_id"] = "another-ref"
    manifest_bytes = json.dumps({**fact_manifest, "facts": facts}).encode("utf-8")

    def refusal() -> str:
        with pytest.raises(assessment_planner.PlanAssessmentError) as refused:
            assessment_planner.plan_assessment(
                profile,
                fact_manifest=fact_manifest,
                rpc=rpc,
                source_manifest_bytes=manifest_bytes,
                source_docs=source_docs,
                rules=rules,
                generation_rules=generation_rules,
            )
        return str(refused.value)

    not_valid = "is not schema-valid against"
    assert refusal().startswith(f"<plan_assessment profile> {not_valid} sut-profile.schema.json:")
    profile["profile_id"] = profile_id
    assert refusal().startswith(
        f"<plan_assessment rpc> {not_valid} reference-project-contract.schema.json:"
    )
    rpc["supported_layers"] = supported_layers
    assert refusal().startswith(
        f"<plan_assessment fact_manifest> {not_valid} reference-fact-manifest.schema.json:"
    )
    fact_manifest["facts"] = facts
    invariants = profile_invariants.check_invariants(profile)
    assert len(invariants) > 1
    assert refusal() == "profile fails profile_invariants.check_invariants: " + "; ".join(
        str(issue) for issue in invariants
    )
    del profile["use_cases"][1:]
    conformance = manifest_conformance.check(rpc, fact_manifest, manifest_bytes)
    assert len(conformance) > 1
    assert refusal() == "rpc/fact_manifest fail manifest_conformance.check: " + "; ".join(
        str(issue) for issue in conformance
    )
    rpc["reference_id"] = fact_manifest["reference_id"]
    rpc["fact_manifest_ref"]["content_hash"] = (
        "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    )
    assert refusal().startswith(
        "refusing to plan an assessment: 1 blocking_issue(s) in the computed selection: ["
    )
