"""Tests for `tools/assessment/assessment_planner.py`.

Task 2's slice covers only `_project_claim`: per-claim fact/oracle projection keyed on
`SelectionResult.input_facts[].rule_ids` provenance (Decision #2, R1), not `fact.layer`. Every
fixture here is synthetic (hand-built `SelectionResult`-shaped dicts + a mini fact manifest) --
no real EPB data, per the reference-neutrality discipline `assessment_planner.py` itself follows.

The variants of a claim (Task 3) and its gating (Task 4) are tested here too. The rest has its
own files:

- `test_assessment_planner_cases.py`: `_test_case_draft`, the test case of one claim, variant and
  path;
- `test_assessment_planner_pipeline.py`: `plan_assessment`, the whole call-chain.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from tools.assessment import (
    applicability,
    assessment_planner,
)
from tools.assessment.tests._planner_facts import (
    _assert_gaps,
    _ids,
    _input_fact,
    _oracle_fact,
    _variant,
)

# --------------------------------------------------------------------------
# synthetic fixtures
# --------------------------------------------------------------------------


def _manifest(
    facts: list[dict[str, Any]], suite_variants: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A minimal reference-fact-manifest-shaped dict carrying just the fields `_project_claim`/
    `select_claim_variants` read (`facts[].dependencies`, `suite_variants[]`)."""
    return {
        "reference_id": "synthetic",
        "version": "0.0.0",
        "facts": facts,
        "suite_variants": suite_variants or [],
    }


def _rpc(supported_input_classes: list[str]) -> dict[str, Any]:
    """A minimal reference-project-contract-shaped dict carrying just
    `supported_input_classes` (the only field `select_claim_variants` reads)."""
    return {
        "reference_id": "synthetic",
        "version": "0.0.0",
        "supported_input_classes": list(supported_input_classes),
    }


def _variant_ids(variants: list[dict[str, Any]]) -> set[str]:
    return {variant["variant_id"] for variant in variants}


def _gap_kinds(gaps: list[dict[str, Any]]) -> list[str]:
    return [gap["kind"] for gap in gaps]


def _selection(
    input_facts: list[dict[str, Any]], held_back_oracle_facts: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "input_facts": input_facts,
        "held_back_oracle_facts": held_back_oracle_facts or [],
        "coverage_gaps": [],
        "blocking_issues": [],
    }


# --------------------------------------------------------------------------
# claim inputs: seeded-by-rule_ids + claim-local dependency closure
# --------------------------------------------------------------------------


def test_claim_inputs_are_facts_whose_rule_ids_seed_this_claim():
    seed = _input_fact(
        "implementation:component:i1", layer="implementation", rule_ids=["implementation-generate"]
    )
    other = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    selection = _selection([seed, other])
    manifest = _manifest([seed, other])

    claim_inputs, claim_oracles = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )

    assert _ids(claim_inputs) == {"implementation:component:i1"}
    assert claim_oracles == []


def test_dependency_fact_is_attributed_only_to_claims_that_reach_it():
    # `dep1` has rule_ids=[] (a dependency, per `reference_selector.REASON_DEPENDENCY`) and is
    # reachable only from `implementation/generate`'s seed `i1` -- it must appear in that claim's
    # projection but NOT in `requirements/edit`'s, even though `dep1` is present in the global
    # selection (already forward-closed once across all claims by `select_scoped_facts`).
    dep = _input_fact(
        "implementation:component:dep1",
        layer="implementation",
        rule_ids=[],
        selection_reason="dependency",
    )
    seed = _input_fact(
        "implementation:component:i1",
        layer="implementation",
        rule_ids=["implementation-generate"],
        dependencies=["implementation:component:dep1"],
    )
    other_seed = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    selection = _selection([dep, seed, other_seed])
    manifest = _manifest([dep, seed, other_seed])

    generate_inputs, _ = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert _ids(generate_inputs) == {
        "implementation:component:dep1",
        "implementation:component:i1",
    }

    edit_inputs, _ = assessment_planner._project_claim("requirements", "edit", selection, manifest)
    assert _ids(edit_inputs) == {"requirements:requirement:r1"}


def test_projection_uses_rule_ids_not_fact_layer_for_cross_layer_seed():
    # `implementation/generate` deliberately seeds a cross-layer fact (plan Context, R1): the fact
    # lives in the `behavior` layer but carries rule_ids=["implementation-generate"]. It must
    # appear in `implementation/generate`'s projection and NOT in a `behavior` claim's, purely
    # because of layer overlap.
    cross_layer_seed = _input_fact(
        "behavior:behavior-state:bs1", layer="behavior", rule_ids=["implementation-generate"]
    )
    selection = _selection([cross_layer_seed])
    manifest = _manifest([cross_layer_seed])

    generate_inputs, _ = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert _ids(generate_inputs) == {"behavior:behavior-state:bs1"}

    behavior_inputs, _ = assessment_planner._project_claim(
        "behavior", "generate", selection, manifest
    )
    assert behavior_inputs == []


def test_dependency_reachable_only_via_bfs_multi_hop_is_included():
    dep2 = _input_fact("implementation:component:dep2", layer="implementation", rule_ids=[])
    dep1 = _input_fact(
        "implementation:component:dep1",
        layer="implementation",
        rule_ids=[],
        dependencies=["implementation:component:dep2"],
    )
    seed = _input_fact(
        "implementation:component:i1",
        layer="implementation",
        rule_ids=["implementation-generate"],
        dependencies=["implementation:component:dep1"],
    )
    selection = _selection([dep2, dep1, seed])
    manifest = _manifest([dep2, dep1, seed])

    claim_inputs, _ = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert _ids(claim_inputs) == {
        "implementation:component:dep2",
        "implementation:component:dep1",
        "implementation:component:i1",
    }


def test_dependency_outside_the_global_selection_is_not_followed():
    # `i1` declares a dependency on a fact that was never itself part of the global selection
    # (e.g. it belongs to another reference-graph branch); `_project_claim` must not invent it.
    seed = _input_fact(
        "implementation:component:i1",
        layer="implementation",
        rule_ids=["implementation-generate"],
        dependencies=["implementation:component:not-in-selection"],
    )
    selection = _selection([seed])
    manifest = _manifest([seed])  # dependency target absent from the manifest too

    claim_inputs, _ = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert _ids(claim_inputs) == {"implementation:component:i1"}


def test_claim_with_no_seeded_facts_projects_to_empty_inputs():
    other = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    selection = _selection([other])
    manifest = _manifest([other])

    claim_inputs, claim_oracles = assessment_planner._project_claim(
        "architecture", "create", selection, manifest
    )
    assert claim_inputs == []
    assert claim_oracles == []


# --------------------------------------------------------------------------
# claim oracles: held-back facts whose non-empty dependencies subset claim_inputs
# --------------------------------------------------------------------------


def test_claim_oracles_are_held_back_facts_depending_only_on_this_claims_inputs():
    seed = _input_fact(
        "implementation:component:i1", layer="implementation", rule_ids=["implementation-generate"]
    )
    other_seed = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    oracle_in = _oracle_fact(
        "implementation:expected-component:e1",
        layer="implementation",
        dependencies=["implementation:component:i1"],
        comparing_capability_ids=["cap-1"],
    )
    oracle_out = _oracle_fact(
        "requirements:expected-requirement:e2",
        layer="requirements",
        dependencies=["requirements:requirement:r1"],
        comparing_capability_ids=["cap-2"],
    )
    selection = _selection([seed, other_seed], [oracle_in, oracle_out])
    manifest = _manifest([seed, other_seed])

    claim_inputs, claim_oracles = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert _ids(claim_inputs) == {"implementation:component:i1"}
    assert _ids(claim_oracles) == {"implementation:expected-component:e1"}


def test_oracle_with_empty_dependencies_is_never_selected():
    seed = _input_fact(
        "implementation:component:i1", layer="implementation", rule_ids=["implementation-generate"]
    )
    dependency_free_oracle = _oracle_fact(
        "implementation:expected-component:e1", layer="implementation", dependencies=[]
    )
    selection = _selection([seed], [dependency_free_oracle])
    manifest = _manifest([seed])

    _claim_inputs, claim_oracles = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert claim_oracles == []


def test_oracle_depending_on_facts_outside_this_claim_is_excluded():
    # An oracle whose `dependencies` span two different claims' seeded facts must not be
    # attributed to either claim in isolation -- it is not a subset of `implementation/generate`'s
    # `claim_inputs` alone.
    impl_seed = _input_fact(
        "implementation:component:i1", layer="implementation", rule_ids=["implementation-generate"]
    )
    req_seed = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    cross_claim_oracle = _oracle_fact(
        "traceability:expected-link:e1",
        layer="traceability",
        dependencies=["implementation:component:i1", "requirements:requirement:r1"],
        comparing_capability_ids=["cap-1"],
    )
    selection = _selection([impl_seed, req_seed], [cross_claim_oracle])
    manifest = _manifest([impl_seed, req_seed])

    _claim_inputs, claim_oracles = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert claim_oracles == []


def test_claim_inputs_and_oracles_are_sorted_by_canonical_id():
    seed_b = _input_fact(
        "implementation:component:zzz", layer="implementation", rule_ids=["implementation-generate"]
    )
    seed_a = _input_fact(
        "implementation:component:aaa", layer="implementation", rule_ids=["implementation-generate"]
    )
    oracle_b = _oracle_fact(
        "implementation:expected-component:zzz",
        layer="implementation",
        dependencies=["implementation:component:zzz"],
        comparing_capability_ids=["cap-1"],
    )
    oracle_a = _oracle_fact(
        "implementation:expected-component:aaa",
        layer="implementation",
        dependencies=["implementation:component:aaa"],
        comparing_capability_ids=["cap-1"],
    )
    selection = _selection([seed_b, seed_a], [oracle_b, oracle_a])
    manifest = _manifest([seed_b, seed_a])

    claim_inputs, claim_oracles = assessment_planner._project_claim(
        "implementation", "generate", selection, manifest
    )
    assert [fact["canonical_id"] for fact in claim_inputs] == [
        "implementation:component:aaa",
        "implementation:component:zzz",
    ]
    assert [fact["canonical_id"] for fact in claim_oracles] == [
        "implementation:expected-component:aaa",
        "implementation:expected-component:zzz",
    ]


# --------------------------------------------------------------------------
# select_claim_variants: per-claim variant selection + coverage-gap classification (Task 3)
# --------------------------------------------------------------------------


def test_empty_claim_inputs_yields_no_reference_facts_gap_and_no_variants():
    # R8: an empty projection must produce a `no-reference-facts` gap and NO variants -- not even
    # the global-`normal` baseline (regression-tested explicitly below with a `normal` variant that
    # would otherwise be a global baseline).
    manifest = _manifest([], suite_variants=[_variant("v-normal", input_class="normal")])
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants([], [], manifest, rpc)

    assert selected == []
    assert _gap_kinds(gaps) == [assessment_planner.GAP_NO_REFERENCE_FACTS]


def test_variant_selected_when_related_facts_intersect_claim_inputs():
    claim_inputs = [
        _input_fact(
            "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
        )
    ]
    manifest = _manifest(
        claim_inputs,
        suite_variants=[
            _variant(
                "neg-missing-requirement",
                input_class="negative",
                related_facts=["requirements:requirement:r1"],
            )
        ],
    )
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert _variant_ids(selected) == {"neg-missing-requirement"}
    assert gaps == []


def test_variant_selected_when_related_facts_intersect_claim_oracles():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    claim_oracles = [
        _oracle_fact(
            "implementation:expected-component:e1",
            layer="implementation",
            dependencies=["implementation:component:i1"],
            comparing_capability_ids=["cap-1"],
        )
    ]
    manifest = _manifest(
        claim_inputs,
        suite_variants=[
            _variant(
                "mut-swapped-output",
                input_class="mutation",
                related_facts=["implementation:expected-component:e1"],
            )
        ],
    )
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants(
        claim_inputs, claim_oracles, manifest, rpc
    )

    assert _variant_ids(selected) == {"mut-swapped-output"}
    assert gaps == []


def test_empty_related_facts_normal_variant_is_global_baseline_for_nonempty_projection():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    manifest = _manifest(
        claim_inputs,
        suite_variants=[_variant("g0-baseline", input_class="normal", related_facts=[])],
    )
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert _variant_ids(selected) == {"g0-baseline"}
    assert gaps == []


def test_variant_relevant_only_to_another_claim_is_not_selected_here():
    # The R1 cross-multiplication regression: a traceability-only `negative` variant must not
    # attach to (or gap) a `requirements/edit`/`implementation/generate`/`verification/test` claim
    # it has no fact overlap with, purely because both live in the same manifest.
    requirements_seed = _input_fact(
        "requirements:requirement:r1", layer="requirements", rule_ids=["requirements-edit"]
    )
    traceability_only_variant = _variant(
        "neg_unresolved_test_vector_reference",
        input_class="negative",
        related_facts=["traceability:link:t1"],  # not in this claim's projection at all
    )
    manifest = _manifest([requirements_seed], suite_variants=[traceability_only_variant])
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants(
        [requirements_seed], [], manifest, rpc
    )

    assert selected == []
    assert gaps == []  # relevant to another claim only -- silently skipped, not a gap


def test_empty_related_facts_non_normal_variant_yields_unlinkable_variant_gap():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    unlinkable = _variant(
        "mut_swapped_guard_priority_order", input_class="mutation", related_facts=[]
    )
    manifest = _manifest(claim_inputs, suite_variants=[unlinkable])
    rpc = _rpc(["normal", "negative", "mutation"])

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert selected == []
    assert _gap_kinds(gaps) == [assessment_planner.GAP_UNLINKABLE_VARIANT]
    assert gaps[0]["variant_id"] == "mut_swapped_guard_priority_order"


def test_unsupported_input_class_demand_yields_unsupported_input_class_gap():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    demanding_variant = _variant(
        "mut-swapped-output",
        input_class="mutation",
        related_facts=["implementation:component:i1"],
    )
    manifest = _manifest(claim_inputs, suite_variants=[demanding_variant])
    rpc = _rpc(["normal", "negative"])  # mutation NOT supported by this reference

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert selected == []
    assert _gap_kinds(gaps) == [assessment_planner.GAP_UNSUPPORTED_INPUT_CLASS]
    assert gaps[0]["variant_id"] == "mut-swapped-output"
    assert gaps[0]["input_class"] == "mutation"


def test_no_adversarial_variant_is_ever_selected():
    # EPB's RPC never advertises `adversarial`; a linked adversarial variant must gap (not
    # fabricate a selection), and an unlinked one must be silently skipped, exactly like any other
    # unsupported/irrelevant variant.
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    linked_adversarial = _variant(
        "adv-prompt-injection",
        input_class="adversarial",
        related_facts=["implementation:component:i1"],
    )
    manifest = _manifest(claim_inputs, suite_variants=[linked_adversarial])
    rpc = _rpc(["normal", "negative", "mutation"])  # no adversarial

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert selected == []
    assert _gap_kinds(gaps) == [assessment_planner.GAP_UNSUPPORTED_INPUT_CLASS]
    assert gaps[0]["input_class"] == "adversarial"


def test_multiple_variants_partition_into_selected_and_gaps_deterministically():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        )
    ]
    linked_negative = _variant(
        "neg-b", input_class="negative", related_facts=["implementation:component:i1"]
    )
    global_baseline = _variant("normal-a", input_class="normal", related_facts=[])
    unlinkable = _variant("mut-unlinkable", input_class="mutation", related_facts=[])
    unsupported_demand = _variant(
        "mut-c", input_class="mutation", related_facts=["implementation:component:i1"]
    )
    manifest = _manifest(
        claim_inputs,
        suite_variants=[linked_negative, global_baseline, unlinkable, unsupported_demand],
    )
    rpc = _rpc(["normal", "negative"])  # mutation unsupported

    selected, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)

    assert [variant["variant_id"] for variant in selected] == ["neg-b", "normal-a"]
    assert [(gap["kind"], gap["variant_id"]) for gap in gaps] == [
        (assessment_planner.GAP_UNLINKABLE_VARIANT, "mut-unlinkable"),
        (assessment_planner.GAP_UNSUPPORTED_INPUT_CLASS, "mut-c"),
    ]


def test_selected_variants_are_sorted_by_variant_id():
    claim_inputs = [_input_fact("architecture:component:c1", layer="architecture")]
    variants = [_variant(variant_id, input_class="normal") for variant_id in ("v2", "v3", "v1")]

    selected, _ = assessment_planner.select_claim_variants(
        claim_inputs, [], _manifest(claim_inputs, suite_variants=variants), _rpc(["normal"])
    )

    assert [variant["variant_id"] for variant in selected] == ["v1", "v2", "v3"]


def test_each_gap_of_select_claim_variants_is_pinned_whole():
    claim_inputs = [_input_fact("architecture:component:c1", layer="architecture")]
    manifest = _manifest(
        claim_inputs,
        suite_variants=[
            _variant(
                "mut-linked", input_class="mutation", related_facts=["architecture:component:c1"]
            ),
            _variant("neg-unlinkable", input_class="negative"),
            # Not supported and not linkable: only `unlinkable-variant` is reported.
            _variant("mut-unlinkable", input_class="mutation"),
        ],
    )
    rpc = _rpc(["normal", "negative"])

    _, gaps = assessment_planner.select_claim_variants(claim_inputs, [], manifest, rpc)
    _assert_gaps(
        gaps,
        [
            {
                "kind": "unlinkable-variant",
                "variant_id": "mut-unlinkable",
                "input_class": "mutation",
                "detail": (
                    "variant 'mut-unlinkable' has empty related_facts and input_class 'mutation' "
                    "!= 'normal' -- it can never be linked to any claim's projected facts"
                ),
            },
            {
                "kind": "unlinkable-variant",
                "variant_id": "neg-unlinkable",
                "input_class": "negative",
                "detail": (
                    "variant 'neg-unlinkable' has empty related_facts and input_class 'negative' "
                    "!= 'normal' -- it can never be linked to any claim's projected facts"
                ),
            },
            {
                "kind": "unsupported-input-class",
                "variant_id": "mut-linked",
                "input_class": "mutation",
                "detail": (
                    "variant 'mut-linked' demands input_class 'mutation', which is not in the "
                    "RPC's supported_input_classes"
                ),
            },
        ],
    )

    _, gaps = assessment_planner.select_claim_variants([], [], manifest, rpc)
    _assert_gaps(
        gaps,
        [
            {
                "kind": "no-reference-facts",
                "detail": (
                    "claim projects to zero reference facts -- no reference-based test-case "
                    "drafts are generated, including no global-normal baseline"
                ),
            }
        ],
    )


# --------------------------------------------------------------------------
# _gate_claim: applicability gating table (Task 4)
# --------------------------------------------------------------------------


def _operation_claim(
    operation: str,
    *,
    applicable: bool = True,
    use_case_refs: list[str] | None = None,
    instructions_ref: str | None = "docs/dev/example.md",
    paths: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A minimal `sut-profile.layers[].operations[]`-shaped entry carrying just the fields
    `applicability.find_missing_mandatory_fields` reads."""
    return {
        "operation": operation,
        "applicable": applicable,
        "mandatory": False,
        "use_case_refs": list(use_case_refs) if use_case_refs is not None else [],
        "instructions_ref": instructions_ref,
        "paths": (
            list(paths)
            if paths is not None
            else [
                {
                    "path_id": "p1",
                    "path_class": "mandatory-no-llm",
                    "entrypoint": "run",
                    "tool_ref": "tool v1",
                }
            ]
        ),
    }


def _gating_profile(
    layer: str,
    operations: list[dict[str, Any]],
    *,
    use_cases: list[dict[str, Any]] | None = None,
    authority_map: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A minimal `sut-profile`-shaped dict carrying just the fields
    `applicability.find_missing_mandatory_fields` reads."""
    return {
        "layers": [{"layer": layer, "operations": operations}],
        "use_cases": use_cases or [],
        "authority_map": authority_map or [],
    }


def test_missing_use_case_refs_blocks_the_whole_claim():
    claim = _operation_claim("edit", use_case_refs=[])
    profile = _gating_profile("requirements", [claim])
    drafts = applicability.find_missing_mandatory_fields(profile)

    blocked = assessment_planner._gate_claim("requirements", "edit", drafts)

    assert blocked is True


def test_missing_instructions_ref_blocks_the_whole_claim():
    claim = _operation_claim("edit", use_case_refs=["uc1"], instructions_ref=None)
    profile = _gating_profile(
        "requirements",
        [claim],
        use_cases=[{"use_case_id": "uc1"}],
        authority_map=[{"use_case_ref": "uc1", "layer": "requirements", "operation": "edit"}],
    )
    drafts = applicability.find_missing_mandatory_fields(profile)

    blocked = assessment_planner._gate_claim("requirements", "edit", drafts)

    assert blocked is True


def test_empty_paths_blocks_the_whole_claim():
    claim = _operation_claim("generate", use_case_refs=["uc1"], paths=[])
    profile = _gating_profile(
        "architecture",
        [claim],
        use_cases=[{"use_case_id": "uc1"}],
        authority_map=[{"use_case_ref": "uc1", "layer": "architecture", "operation": "generate"}],
    )
    drafts = applicability.find_missing_mandatory_fields(profile)

    blocked = assessment_planner._gate_claim("architecture", "generate", drafts)

    assert blocked is True


def test_missing_authority_entry_does_not_block_the_claim():
    claim = _operation_claim("validate", use_case_refs=["uc1"])
    profile = _gating_profile(
        "architecture",
        [claim],
        use_cases=[{"use_case_id": "uc1"}],
        authority_map=[],  # no matching entry for (uc1, architecture, validate)
    )
    drafts = applicability.find_missing_mandatory_fields(profile)

    blocked = assessment_planner._gate_claim("architecture", "validate", drafts)

    assert blocked is False
    # The finding-draft is still recorded (Decision #4); it is *not* a whole-claim block. Whether
    # a specific draft omits `authority_context` is `_test_case_draft`'s own independent lookup
    # against `profile["authority_map"]`, exercised in
    # `test_assessment_planner_cases.py`, not here.
    assert len(drafts) == 1
    assert drafts[0].source_refs[0]["ref"] == applicability.RULE_MISSING_AUTHORITY_ENTRY


def test_fully_complete_claim_yields_no_gating_and_no_finding_draft():
    claim = _operation_claim("generate", use_case_refs=["uc1"])
    profile = _gating_profile(
        "architecture",
        [claim],
        use_cases=[{"use_case_id": "uc1"}],
        authority_map=[{"use_case_ref": "uc1", "layer": "architecture", "operation": "generate"}],
    )
    drafts = applicability.find_missing_mandatory_fields(profile)

    assert drafts == []

    blocked = assessment_planner._gate_claim("architecture", "generate", drafts)

    assert blocked is False


def test_gate_claim_is_scoped_to_the_exact_layer_and_operation():
    # Findings against a *different* claim in the same profile must not leak into this claim's
    # gating decision.
    blocked_claim = _operation_claim("edit", use_case_refs=[])
    unrelated_claim = _operation_claim("generate", use_case_refs=["uc1"])
    profile = _gating_profile(
        "architecture",
        [blocked_claim, unrelated_claim],
        use_cases=[{"use_case_id": "uc1"}],
        authority_map=[{"use_case_ref": "uc1", "layer": "architecture", "operation": "generate"}],
    )
    drafts = applicability.find_missing_mandatory_fields(profile)

    assert assessment_planner._gate_claim("architecture", "generate", drafts) is False
    assert assessment_planner._gate_claim("architecture", "edit", drafts) is True


def test_finding_drafts_carry_no_attribution_fields():
    # R3: the bucket `_gate_claim` reads (and `PlanningResult.assessability_finding_drafts` holds)
    # is `applicability.FindingDraft`s -- deliberately missing `finding_id`/`detected_by`/
    # `detected_at`, which only `to_finding` attaches. This keeps the bucket disjoint in shape from
    # `select_claim_variants`'s coverage-gap dicts, which carry `kind`/`detail` instead.
    field_names = {f.name for f in dataclasses.fields(applicability.FindingDraft)}
    assert "finding_id" not in field_names
    assert "detected_by" not in field_names
    assert "detected_at" not in field_names

    claim = _operation_claim("edit", use_case_refs=[])
    profile = _gating_profile("requirements", [claim])
    drafts = applicability.find_missing_mandatory_fields(profile)

    assert len(drafts) == 1
    assert isinstance(drafts[0], applicability.FindingDraft)
    assert not hasattr(drafts[0], "finding_id")
    assert not hasattr(drafts[0], "detected_by")
    assert not hasattr(drafts[0], "detected_at")
