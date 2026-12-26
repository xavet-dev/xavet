"""Tests for `assessment_planner._test_case_draft`, the test case of one claim, variant and path.

Task 5 adds `_test_case_draft`: per-`(claim, variant, path)` test-case generation (R2/R6/R7/R9/
R10/R11) -- synthetic generation-rules/matrix/resolved-scope/profile fixtures throughout, plus one
integration-style test against the real committed `test-generation-rules.yaml`/
`applicability-matrix.yaml` catalogs (mirroring `test_scope_resolver.py`'s
`test_resolve_scope_open_load_triggers_d1_4_against_real_committed_catalog` pattern).
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tools.assessment import (
    assessment_planner,
    catalog_loader,
    scope_resolver,
)
from tools.assessment.tests._planner_facts import (
    _generation_rules,
    _input_fact,
    _oracle_fact,
    _path,
    _rule_row,
    _variant,
)

# --------------------------------------------------------------------------
# _test_case_draft: per-(claim, variant, path) test-case generation (Task 5)
# --------------------------------------------------------------------------


def _draft_profile(
    layer: str,
    operation: str,
    *,
    use_case_ref: str = "uc1",
    instructions_ref: str | None = "docs/dev/example.md",
    target_asil: str | None = "B",
    authority_level: str | None = "A2",
    path: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A minimal `sut-profile`-shaped dict carrying just the fields `_test_case_draft` reads:
    the claim's `instructions_ref`/`paths`, the use case's `target_asil`, and the matching
    `authority_map` entry's `authority_level` (omitted from `authority_map` when
    `authority_level` is `None`)."""
    use_case: dict[str, Any] = {"use_case_id": use_case_ref}
    if target_asil is not None:
        use_case["target_asil"] = target_asil
    authority_map = (
        [
            {
                "use_case_ref": use_case_ref,
                "layer": layer,
                "operation": operation,
                "authority_level": authority_level,
            }
        ]
        if authority_level is not None
        else []
    )
    return {
        "layers": [
            {
                "layer": layer,
                "operations": [
                    {
                        "operation": operation,
                        "applicable": True,
                        "mandatory": False,
                        "use_case_refs": [use_case_ref],
                        "instructions_ref": instructions_ref,
                        "paths": [path or _path()],
                    }
                ],
            }
        ],
        "use_cases": [use_case],
        "authority_map": authority_map,
    }


def _resolved_scope(
    *,
    applicable_criteria: list[str] | None = None,
    applicable_gates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A minimal `scope_resolver.resolve_scope`-shaped result dict carrying just the fields
    `_test_case_draft` reads (`applicable_criteria`/`applicable_gates`)."""
    return {
        "layers_in_scope": [],
        "per_layer_operations": {},
        "applicable_criteria": applicable_criteria or [],
        "applicable_gates": applicable_gates or [],
    }


def _matrix(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """A minimal `applicability-matrix.yaml`-shaped dict carrying just `criterion_applicability`
    (the only section `_criteria_for_claim` reads)."""
    return {
        "catalog": {"id": "test-matrix", "version": "0.0.0"},
        "criterion_applicability": entries,
        "gate_applicability": [],
    }


def _draft(
    *,
    layer: str = "implementation",
    operation: str = "generate",
    use_case_ref: str = "uc1",
    profile: dict[str, Any] | None = None,
    resolved_scope: dict[str, Any] | None = None,
    variant: dict[str, Any] | None = None,
    path: dict[str, Any] | None = None,
    claim_inputs: list[dict[str, Any]] | None = None,
    claim_oracles: list[dict[str, Any]] | None = None,
    generation_rules: dict[str, Any] | None = None,
    matrix: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Call `_test_case_draft` with sensible defaults for every argument, so each test only
    overrides what it actually exercises. Returns just the draft half of `_test_case_draft`'s
    `(draft, gap_kind)` result -- use `_draft_result` when a test needs the `gap_kind` too."""
    return _draft_result(
        layer=layer,
        operation=operation,
        use_case_ref=use_case_ref,
        profile=profile,
        resolved_scope=resolved_scope,
        variant=variant,
        path=path,
        claim_inputs=claim_inputs,
        claim_oracles=claim_oracles,
        generation_rules=generation_rules,
        matrix=matrix,
    )[0]


def _draft_result(
    *,
    layer: str = "implementation",
    operation: str = "generate",
    use_case_ref: str = "uc1",
    profile: dict[str, Any] | None = None,
    resolved_scope: dict[str, Any] | None = None,
    variant: dict[str, Any] | None = None,
    path: dict[str, Any] | None = None,
    claim_inputs: list[dict[str, Any]] | None = None,
    claim_oracles: list[dict[str, Any]] | None = None,
    generation_rules: dict[str, Any] | None = None,
    matrix: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Like `_draft`, but returns the full `(draft, gap_kind)` tuple `_test_case_draft` itself
    returns."""
    resolved_path = path or _path()
    return assessment_planner._test_case_draft(
        profile
        if profile is not None
        else _draft_profile(layer, operation, use_case_ref=use_case_ref),
        resolved_scope if resolved_scope is not None else _resolved_scope(),
        layer,
        operation,
        use_case_ref,
        variant if variant is not None else _variant("v1", input_class="normal"),
        resolved_path,
        claim_inputs if claim_inputs is not None else [],
        claim_oracles if claim_oracles is not None else [],
        generation_rules
        if generation_rules is not None
        else _generation_rules(
            [_rule_row(operation, (variant or _variant("v1", input_class="normal"))["input_class"])]
        ),
        matrix=matrix if matrix is not None else _matrix([]),
    )


def test_draft_id_is_deterministic_slug_of_identifying_tuple_and_stable_across_calls():
    variant = _variant(
        "neg_missing_ref", input_class="negative", expected_outcome="controlled-rejection"
    )
    path = _path("path-a")
    kwargs = dict(
        layer="requirements",
        operation="edit",
        use_case_ref="uc1",
        variant=variant,
        path=path,
        generation_rules=_generation_rules([_rule_row("edit", "negative")]),
    )

    draft_1 = _draft(**kwargs)
    draft_2 = _draft(**kwargs)

    assert draft_1 is not None
    assert draft_1 == draft_2  # byte-stable across two runs
    # readable prefix + "--" + a 16-hex-digit disambiguator suffix (see `_slugify`).
    assert re.fullmatch(
        r"tc-requirements--edit--uc1--neg-missing-ref--path-a--[0-9a-f]{16}", draft_1["id"]
    )


def test_slugify_is_collision_free_across_a_hyphen_boundary():
    # R11 regression: the earlier `_slugify` implementation joined raw parts with "-" and *then*
    # collapsed the whole string, making the join separator indistinguishable from a hyphen
    # already inside a field's own value -- both tuples below collapsed to the identical string
    # "architecture-generate-uc-1-v1-p1". Collapsing each part independently before joining with a
    # `--` delimiter (which can never appear inside a per-part token) fixes this.
    first = assessment_planner._slugify("architecture", "generate", "uc-1", "v1", "p1")
    second = assessment_planner._slugify("architecture", "generate", "uc", "1-v1", "p1")
    assert first != second


def test_slugify_is_collision_free_across_case_and_separator_near_misses():
    # Deeper R11 regression: the per-part collapse itself is lossy -- it lowercases and treats
    # space/hyphen/underscore (and any other non-`[a-z0-9]` run) as equivalent, so distinct
    # schema-valid `non_empty_string` values like "UC A", "UC-A", and "uc_a" all collapse to the
    # identical readable token "uc-a". Without a disambiguator, three genuinely distinct
    # identifying tuples that differ only in this way would produce the same id. The
    # length-prefixed-hash suffix must keep them apart even though their readable prefixes match.
    near_misses = ["UC A", "UC-A", "uc_a", "uc  a", "UC_A"]
    slugs = [
        assessment_planner._slugify("architecture", "generate", value, "v1", "p1")
        for value in near_misses
    ]
    # Sanity check: the readable prefixes really do collide (otherwise this test proves nothing).
    readable_prefixes = {slug.rsplit("--", 1)[0] for slug in slugs}
    assert len(readable_prefixes) == 1, readable_prefixes
    # But the full ids -- including the disambiguator suffix -- must all be distinct.
    assert len(set(slugs)) == len(near_misses), slugs


def test_draft_id_is_collision_free_across_different_identifying_tuples():
    base_kwargs = dict(
        layer="requirements",
        operation="edit",
        use_case_ref="uc1",
        path=_path("path-a"),
        generation_rules=_generation_rules([_rule_row("edit", "negative")]),
    )
    draft_a = _draft(
        variant=_variant(
            "variant-one", input_class="negative", expected_outcome="controlled-rejection"
        ),
        **base_kwargs,
    )
    draft_b = _draft(
        variant=_variant(
            "variant-two", input_class="negative", expected_outcome="controlled-rejection"
        ),
        **base_kwargs,
    )

    assert draft_a is not None and draft_b is not None
    assert draft_a["id"] != draft_b["id"]


def test_draft_title_follows_normative_template_over_identifying_tuple():
    draft = _draft(
        layer="behavior",
        operation="validate",
        use_case_ref="uc7",
        variant=_variant("neg-x", input_class="negative", expected_outcome="controlled-rejection"),
        path=_path("chat-generate"),
        generation_rules=_generation_rules([_rule_row("validate", "negative")]),
    )

    assert draft is not None
    assert draft["title"] == "validate behavior for uc7 -- variant neg-x via chat-generate"


def test_reference_facts_are_the_claims_projected_inputs():
    claim_inputs = [
        _input_fact(
            "implementation:component:i1",
            layer="implementation",
            rule_ids=["implementation-generate"],
        ),
        _input_fact(
            "implementation:component:i2",
            layer="implementation",
            rule_ids=["implementation-generate"],
        ),
    ]
    draft = _draft(
        variant=_variant("v-normal", input_class="normal"),
        claim_inputs=claim_inputs,
        claim_oracles=[
            _oracle_fact(
                "implementation:expected-component:e1",
                layer="implementation",
                dependencies=["implementation:component:i1"],
                comparing_capability_ids=["cap-1"],
            )
        ],
        generation_rules=_generation_rules([_rule_row("generate", "normal")]),
    )

    assert draft is not None
    assert draft["reference_facts"] == [
        "implementation:component:i1",
        "implementation:component:i2",
    ]


def test_expected_results_carries_outcome_transformation_and_oracle_refs_when_present():
    oracle = _oracle_fact(
        "implementation:expected-component:e1",
        layer="implementation",
        dependencies=["implementation:component:i1"],
        comparing_capability_ids=["cap-1"],
    )
    variant = _variant(
        "v-normal",
        input_class="normal",
        transformation="normal-transformation",
        expected_outcome="semantic-equivalence",
    )
    draft = _draft(
        variant=variant,
        claim_oracles=[oracle],
        generation_rules=_generation_rules([_rule_row("generate", "normal")]),
    )

    assert draft is not None
    assert draft["expected_results"] == [
        "expected_outcome: semantic-equivalence",
        "transformation: normal-transformation",
        "oracle_refs: implementation:expected-component:e1",
    ]


def test_expected_results_list_the_oracle_refs_in_order():
    draft = _draft(claim_oracles=[_oracle_fact(ref, layer="behavior") for ref in ("o2", "o1")])

    assert draft is not None
    assert draft["expected_results"] == [
        "expected_outcome: semantic-equivalence",
        "transformation: synthetic-transformation",
        "oracle_refs: o1, o2",
    ]


def test_expected_results_non_empty_via_outcome_for_oracle_less_negative_draft():
    # R9: an oracle-less negative/mutation variant still produces a draft; its expected_results is
    # non-empty via the variant's controlled-rejection outcome + transformation alone.
    variant = _variant(
        "neg-x",
        input_class="negative",
        transformation="neg-transformation",
        expected_outcome="controlled-rejection",
    )
    draft = _draft(
        variant=variant,
        claim_oracles=[],
        generation_rules=_generation_rules([_rule_row("generate", "negative")]),
    )

    assert draft is not None
    assert draft["expected_results"] == [
        "expected_outcome: controlled-rejection",
        "transformation: neg-transformation",
    ]
    assert draft["deterministic_checks"]  # R9: >=1 check via outcome_check, no oracle needed


def test_operator_actions_substitutes_path_fields_with_no_residual_placeholder():
    path = _path("real-path-id", entrypoint="chat: 'do the thing'", tool_ref="assistant")
    row = _rule_row(
        "generate",
        "normal",
        operator_actions=[
            "invoke the documented generate path {path_entrypoint} (path {path_id}, tool {path_tool_ref})"
        ],
    )
    draft = _draft(
        variant=_variant("v-normal", input_class="normal"),
        path=path,
        claim_oracles=[
            _oracle_fact(
                "implementation:expected-component:e1",
                layer="implementation",
                dependencies=[],
                comparing_capability_ids=["cap-1"],
            )
        ],
        generation_rules=_generation_rules([row]),
    )

    assert draft is not None
    assert draft["operator_actions"] == [
        "invoke the documented generate path chat: 'do the thing' (path real-path-id, tool assistant)"
    ]
    assert not any("{path_" in action for action in draft["operator_actions"])


def test_deterministic_checks_combines_oracle_capability_ids_and_outcome_check():
    oracle_1 = _oracle_fact(
        "implementation:expected-component:e1",
        layer="implementation",
        dependencies=["implementation:component:i1"],
        comparing_capability_ids=["cap-b", "cap-a"],
    )
    row = _rule_row("generate", "normal", outcome_check="the outcome is semantically equivalent")
    draft = _draft(
        variant=_variant("v-normal", input_class="normal", expected_outcome="semantic-equivalence"),
        claim_oracles=[oracle_1],
        generation_rules=_generation_rules([row]),
    )

    assert draft is not None
    assert draft["deterministic_checks"] == [
        "cap-a",
        "cap-b",
        "the outcome is semantically equivalent",
    ]


def test_oracle_less_normal_variant_returns_none():
    # R6/R9: an oracle-less normal/semantic-equivalence variant has nothing to compare against --
    # no draft, not a draft with empty deterministic_checks (which would be schema-invalid anyway).
    draft, gap_kind = _draft_result(
        variant=_variant("v-normal", input_class="normal", expected_outcome="semantic-equivalence"),
        claim_oracles=[],
        generation_rules=_generation_rules([_rule_row("generate", "normal")]),
    )

    assert draft is None
    assert gap_kind == assessment_planner.GAP_NO_DETERMINISTIC_CHECK


def test_oracle_less_negative_and_mutation_variants_produce_a_draft():
    for input_class, expected_outcome in [
        ("negative", "controlled-rejection"),
        ("mutation", "defect-detected"),
    ]:
        draft = _draft(
            variant=_variant(
                f"v-{input_class}", input_class=input_class, expected_outcome=expected_outcome
            ),
            claim_oracles=[],
            generation_rules=_generation_rules([_rule_row("generate", input_class)]),
        )
        assert draft is not None, input_class
        assert draft["deterministic_checks"] == [
            _rule_row("generate", input_class)["outcome_check"]
        ]


def test_unsupported_operation_class_row_returns_none():
    # R10: a catalog `unsupported` marker yields no draft even when the fact intersection matched.
    draft, gap_kind = _draft_result(
        variant=_variant("adv-1", input_class="adversarial"),
        claim_oracles=[],
        generation_rules=_generation_rules(
            [_rule_row("generate", "adversarial", unsupported_reason="deferred to v2")]
        ),
    )

    assert draft is None
    assert gap_kind == assessment_planner.GAP_UNSUPPORTED_OPERATION_CLASS


def test_generation_rule_row_raises_key_error_for_a_pair_missing_from_the_catalog():
    # `test-generation-rules.yaml` is a *total* 44-row lookup (R10) -- a `(operation, input_class)`
    # pair entirely absent from the catalog (as opposed to present with an `unsupported` marker)
    # indicates a stale/incomplete catalog, which is a fail-fast condition, not a normal runtime
    # gap. Construct a deliberately incomplete catalog (missing the (generate, mutation) row) to
    # exercise that guard.
    incomplete_rules = _generation_rules(
        [_rule_row("generate", "normal"), _rule_row("generate", "negative")]
    )

    with pytest.raises(KeyError):
        assessment_planner._generation_rule_row("generate", "mutation", incomplete_rules)


def test_criteria_are_filtered_to_this_claim_via_applicability_matrix():
    matrix = _matrix(
        [
            {"criterion_id": "GLOBAL-1", "applies_to": "global"},
            {"criterion_id": "COND-1", "applies_to": {"condition": "ai-assisted-path-present"}},
            {"criterion_id": "LAYER-ARCH", "applies_to": {"layers": ["architecture"]}},
            {
                "criterion_id": "D1.4-LIKE",
                "applies_to": {"layers": ["architecture"], "operations": ["generate"]},
            },
            {"criterion_id": "NOT-APPLICABLE", "applies_to": {"layers": ["requirements"]}},
        ]
    )
    resolved_scope = _resolved_scope(
        applicable_criteria=["GLOBAL-1", "COND-1", "LAYER-ARCH", "D1.4-LIKE"]
    )

    generate_draft = _draft(
        layer="architecture",
        operation="generate",
        matrix=matrix,
        resolved_scope=resolved_scope,
        variant=_variant("v-normal", input_class="normal"),
        claim_oracles=[
            _oracle_fact(
                "architecture:expected-component:e1",
                layer="architecture",
                dependencies=[],
                comparing_capability_ids=["cap-1"],
            )
        ],
        generation_rules=_generation_rules([_rule_row("generate", "normal")]),
    )
    assert generate_draft is not None
    assert generate_draft["criteria"] == ["COND-1", "D1.4-LIKE", "GLOBAL-1", "LAYER-ARCH"]

    edit_draft = _draft(
        layer="architecture",
        operation="edit",
        matrix=matrix,
        resolved_scope=resolved_scope,
        variant=_variant("v-normal-2", input_class="normal"),
        claim_oracles=[
            _oracle_fact(
                "architecture:expected-component:e2",
                layer="architecture",
                dependencies=[],
                comparing_capability_ids=["cap-1"],
            )
        ],
        generation_rules=_generation_rules([_rule_row("edit", "normal")]),
    )
    assert edit_draft is not None
    # D1.4-LIKE is generate-only -- must not leak into the edit claim's criteria.
    assert edit_draft["criteria"] == ["COND-1", "GLOBAL-1", "LAYER-ARCH"]


def test_gates_are_filtered_to_operations_in_scope_for_this_claim():
    matching_gate = {
        "gate_id": "G0",
        "criteria_links": [],
        "scope_basis": "mandatory",
        "operations_in_scope": [
            {"layer": "architecture", "operation": "generate", "use_case_refs": ["uc1"]}
        ],
    }
    other_gate = {
        "gate_id": "G1",
        "criteria_links": [],
        "scope_basis": "applicable",
        "operations_in_scope": [
            {"layer": "requirements", "operation": "edit", "use_case_refs": ["uc1"]}
        ],
    }
    resolved_scope = _resolved_scope(applicable_gates=[matching_gate, other_gate])

    draft = _draft(
        layer="architecture",
        operation="generate",
        resolved_scope=resolved_scope,
        variant=_variant("v-normal", input_class="normal"),
        claim_oracles=[
            _oracle_fact(
                "architecture:expected-component:e1",
                layer="architecture",
                dependencies=[],
                comparing_capability_ids=["cap-1"],
            )
        ],
        generation_rules=_generation_rules([_rule_row("generate", "normal")]),
    )

    assert draft is not None
    assert draft["gates"] == ["G0"]


def test_catalog_fields_carried_verbatim_from_generation_rules_row():
    row = _rule_row(
        "test",
        "mutation",
        control_points=["input checkpoint", "defect flagged"],
        required_evidence=["command-output", "report"],
        unexpected_entity_policy="report-only",
        identity_mapping_rule="exact-ids-only",
        outcome_check="the seeded defect is flagged",
    )
    draft = _draft(
        layer="verification",
        operation="test",
        variant=_variant("mut-1", input_class="mutation", expected_outcome="defect-detected"),
        claim_oracles=[],
        generation_rules=_generation_rules([row]),
    )

    assert draft is not None
    assert draft["control_points"] == ["input checkpoint", "defect flagged"]
    assert draft["required_evidence"] == ["command-output", "report"]
    assert draft["unexpected_entity_policy"] == "report-only"
    assert draft["identity_mapping_rule"] == "exact-ids-only"


def test_profile_fields_carried_into_draft():
    profile = _draft_profile(
        "requirements",
        "edit",
        use_case_ref="uc1",
        instructions_ref="docs/dev/edit-instructions.md",
        target_asil="C",
        authority_level="A3",
    )
    draft = _draft(
        layer="requirements",
        operation="edit",
        use_case_ref="uc1",
        profile=profile,
        variant=_variant("neg-1", input_class="negative", expected_outcome="controlled-rejection"),
        generation_rules=_generation_rules([_rule_row("edit", "negative")]),
    )

    assert draft is not None
    assert draft["use_case_ref"] == "uc1"
    assert draft["developer_instructions_ref"] == "docs/dev/edit-instructions.md"
    assert draft["asil_context"] == "C"
    assert draft["authority_context"] == "A3"
    assert draft["scope"] == {"layer": "requirements", "operation": "edit"}
    assert draft["variant_id"] == "neg-1"
    assert draft["variant_ref"] == "neg-1"
    assert draft["path_id"] == "p1"
    assert draft["input_class"] == "negative"


def test_asil_context_omitted_when_the_use_case_has_no_target_asil():
    profile = _draft_profile("architecture", "validate", use_case_ref="uc1", target_asil=None)
    draft = _draft(
        layer="architecture",
        operation="validate",
        use_case_ref="uc1",
        profile=profile,
        variant=_variant("neg-1", input_class="negative", expected_outcome="controlled-rejection"),
        generation_rules=_generation_rules([_rule_row("validate", "negative")]),
    )

    assert draft is not None
    assert "asil_context" not in draft


def test_authority_context_omitted_when_no_authority_map_entry():
    profile = _draft_profile("architecture", "validate", use_case_ref="uc1", authority_level=None)
    draft = _draft(
        layer="architecture",
        operation="validate",
        use_case_ref="uc1",
        profile=profile,
        variant=_variant("neg-1", input_class="negative", expected_outcome="controlled-rejection"),
        generation_rules=_generation_rules([_rule_row("validate", "negative")]),
    )

    assert draft is not None
    assert "authority_context" not in draft


def test_draft_against_real_committed_catalogs():
    # Integration-style sanity check (mirrors test_scope_resolver.py's real-catalog pattern): the
    # real test-generation-rules.yaml row for (generate, negative) composes correctly with the real
    # applicability-matrix.yaml via a real resolve_scope() result, on a small synthetic-but-schema-
    # shaped profile.
    profile = _draft_profile("architecture", "generate", use_case_ref="uc1")
    resolved_scope = scope_resolver.resolve_scope(profile)
    generation_rules = catalog_loader.load_test_generation_rules()

    draft, gap_kind = assessment_planner._test_case_draft(
        profile,
        resolved_scope,
        "architecture",
        "generate",
        "uc1",
        _variant("neg-1", input_class="negative", expected_outcome="controlled-rejection"),
        _path(),
        [],
        [],
        generation_rules,
    )

    assert gap_kind is None
    assert draft is not None
    assert "D1.4" in draft["criteria"]
    assert draft["operator_actions"]
    assert not any("{path_" in action for action in draft["operator_actions"])
    assert draft["deterministic_checks"]
