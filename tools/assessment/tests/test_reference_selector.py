"""Tests for `tools/assessment/reference_selector.py`.

Task 2's slice covers only the **input-selection + benign-coverage-gap**
portion of `select_scoped_facts`: rule-seeded `selectable: true` inputs
(Decision #2a, including the negative case -- a `selectable: false` input
fact matching a rule is never seeded directly), forward closure over input
`dependencies` (which may pull in `selectable: false` inputs), and
`coverage_gaps` for `unsupported` claims and for supported claims matching
zero selectable facts. `held_back_oracle_facts`/`blocking_issues` are
asserted empty there (`FACT_MANIFEST` has no `expected-output` facts at
all, so Task 3's additions are inert against it).

Task 3 adds the reverse oracle pass (Decision #3), capability annotation
(Decision #4), the corrupt input->oracle edge blocking issue (Decision #5),
the dependency-free-oracle blocking issue (Decision #6), and the two-bucket
`coverage_gaps`/`blocking_issues` classification (Decision #7). Its tests
use a second, extended manifest (`ORACLE_FACT_MANIFEST`) and an extended
rules catalog (`ORACLE_RULES_CATALOG`) so the Task 2 fixtures/tests above
stay untouched. Operation-awareness/EPB-integration tests are added in
Tasks 4-5.

Every fixture here is synthetic (a hand-built mini rules catalog + mini
fact manifest) -- no real EPB data, per the reference-neutrality discipline
`reference_selector.py` itself follows.
"""

from __future__ import annotations

import copy
from typing import Any

from tools.assessment import reference_selector

# --------------------------------------------------------------------------
# synthetic fixtures
# --------------------------------------------------------------------------

RULES_CATALOG: dict[str, Any] = {
    "catalog": {"id": "reference-selection-rules", "version": "0.1.0-test"},
    "rules": [
        {
            "rule_id": "architecture-create",
            "claim": {"layer": "architecture", "operation": "create"},
            "seed_selectors": [{"layers": ["architecture"], "fact_kinds": ["component"]}],
        },
        {
            "rule_id": "architecture-edit",
            "claim": {"layer": "architecture", "operation": "edit"},
            "seed_selectors": [{"layers": ["architecture"], "fact_kinds": ["component", "port"]}],
        },
        {
            "rule_id": "traceability-build",
            "claim": {"layer": "traceability", "operation": "build"},
            "unsupported": {
                "reason": "no reference fact kind corresponds to building the traceability layer"
            },
        },
        {
            "rule_id": "verification-create",
            "claim": {"layer": "verification", "operation": "create"},
            "seed_selectors": [{"layers": ["verification"], "fact_kinds": ["vector-stimulus"]}],
        },
        {
            "rule_id": "requirements-open-load",
            "claim": {"layer": "requirements", "operation": "open-load"},
            "seed_selectors": [{"layers": ["requirements"], "fact_kinds": ["requirement"]}],
        },
        {
            "rule_id": "requirements-create",
            "claim": {"layer": "requirements", "operation": "create"},
            "seed_selectors": [{"layers": ["requirements"], "fact_kinds": ["requirement"]}],
        },
    ],
}


def _fact(
    canonical_id: str,
    *,
    layer: str,
    fact_kind: str,
    fact_role: str = "input",
    selectable: bool = True,
    dependencies: list[str] | None = None,
) -> dict[str, Any]:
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


SELECTABLE_COMPONENT = _fact(
    "architecture:component:selectable-1", layer="architecture", fact_kind="component"
)
NOT_SELECTABLE_COMPONENT = _fact(
    "architecture:component:not-selectable-1",
    layer="architecture",
    fact_kind="component",
    selectable=False,
)
PORT_DEPENDS_ON_NOT_SELECTABLE = _fact(
    "architecture:port:port-1",
    layer="architecture",
    fact_kind="port",
    dependencies=["architecture:component:not-selectable-1"],
)
BEHAVIOR_STATE_UNCLAIMED = _fact(
    "behavior:behavior-state:bs-1", layer="behavior", fact_kind="behavior-state"
)
REQUIREMENT_FACT = _fact(
    "requirements:requirement:req-1", layer="requirements", fact_kind="requirement"
)

FACT_MANIFEST: dict[str, Any] = {
    "reference_id": "synthetic",
    "version": "0.0.0",
    "facts": [
        SELECTABLE_COMPONENT,
        NOT_SELECTABLE_COMPONENT,
        PORT_DEPENDS_ON_NOT_SELECTABLE,
        BEHAVIOR_STATE_UNCLAIMED,
        REQUIREMENT_FACT,
    ],
    "suite_variants": [],
}

EMPTY_RPC: dict[str, Any] = {}


def _resolved_scope(per_layer_operations: dict[str, list[str]]) -> dict[str, Any]:
    return {
        "layers_in_scope": sorted(per_layer_operations),
        "per_layer_operations": per_layer_operations,
        "applicable_criteria": [],
        "applicable_gates": [],
    }


def _input_ids(result: dict[str, Any]) -> set[str]:
    return {fact["canonical_id"] for fact in result["input_facts"]}


# --------------------------------------------------------------------------
# seeding: only `fact_role: input` AND `selectable: true` facts matching a rule
# --------------------------------------------------------------------------


def test_seeds_only_selectable_input_facts_matching_the_rule():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert _input_ids(result) == {"architecture:component:selectable-1"}
    assert result["coverage_gaps"] == []


def test_selectable_false_input_fact_matching_the_rule_is_not_seeded_directly():
    # Decision #2a: `architecture:component:not-selectable-1` has the same layer/fact_kind as
    # the `architecture-create` rule's selector but `selectable: false` -- it must not appear
    # in `input_facts` when nothing else's dependencies reach it.
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert "architecture:component:not-selectable-1" not in _input_ids(result)


def test_non_selectable_input_enters_only_via_dependency_closure():
    # `architecture-edit` seeds `port-1` (selectable, fact_kind=port), whose `dependencies`
    # names the non-selectable component -- forward closure must pull it in even though it was
    # never itself a valid seed.
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert _input_ids(result) == {
        "architecture:component:selectable-1",
        "architecture:port:port-1",
        "architecture:component:not-selectable-1",
    }
    by_id = {fact["canonical_id"]: fact for fact in result["input_facts"]}
    not_selectable_entry = by_id["architecture:component:not-selectable-1"]
    assert not_selectable_entry["selection_reason"] == "dependency"
    assert not_selectable_entry["rule_ids"] == []
    assert not_selectable_entry["selectable"] is False


# --------------------------------------------------------------------------
# coverage gaps: unsupported claims and zero-match supported claims
# --------------------------------------------------------------------------


def test_unsupported_claim_produces_benign_coverage_gap_with_reason_and_no_seeds():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"traceability": ["build"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert result["input_facts"] == []
    assert result["coverage_gaps"] == [
        {
            "rule_id": "traceability-build",
            "claim": {"layer": "traceability", "operation": "build"},
            "reason": "no reference fact kind corresponds to building the traceability layer",
        }
    ]


def test_supported_claim_matching_zero_selectable_facts_produces_benign_coverage_gap():
    # `verification-create` is supported but the manifest has no `vector-stimulus` fact -- a
    # benign coverage gap, never an implicit "all facts of the layer" fallback and never a
    # blocking issue.
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"verification": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert result["input_facts"] == []
    assert len(result["coverage_gaps"]) == 1
    gap = result["coverage_gaps"][0]
    assert gap["rule_id"] == "verification-create"
    assert gap["claim"] == {"layer": "verification", "operation": "create"}
    assert gap["reason"]


def test_unclaimed_layer_contributes_no_facts_and_no_coverage_gap():
    # `behavior:behavior-state:bs-1` exists in the manifest, but `behavior` is never claimed --
    # it must be neither seeded nor mentioned in coverage_gaps (no rule was even consulted).
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert "behavior:behavior-state:bs-1" not in _input_ids(result)
    assert result["coverage_gaps"] == []


# --------------------------------------------------------------------------
# input_facts shape: sorted, selection_reason + rule_ids
# --------------------------------------------------------------------------


def test_input_facts_sorted_by_canonical_id():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    ids = [fact["canonical_id"] for fact in result["input_facts"]]
    assert ids == sorted(ids)


def test_seed_reason_and_rule_ids_recorded_for_a_directly_seeded_fact():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    (fact,) = result["input_facts"]
    assert fact["canonical_id"] == "architecture:component:selectable-1"
    assert fact["selection_reason"] == "seed"
    assert fact["rule_ids"] == ["architecture-create"]


def test_fact_seeded_by_multiple_rules_carries_every_contributing_rule_id_sorted():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"requirements": ["create", "open-load"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    (fact,) = result["input_facts"]
    assert fact["canonical_id"] == "requirements:requirement:req-1"
    assert fact["selection_reason"] == "seed"
    assert fact["rule_ids"] == ["requirements-create", "requirements-open-load"]


def test_original_fact_fields_are_preserved_on_the_input_facts_entry():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    (fact,) = result["input_facts"]
    assert fact["layer"] == "architecture"
    assert fact["fact_kind"] == "component"
    assert fact["fact_role"] == "input"
    assert fact["selectable"] is True
    assert fact["content_digest"] == SELECTABLE_COMPONENT["content_digest"]


# --------------------------------------------------------------------------
# Task 2 scope: oracle/blocking work always empty, no mutation, no I/O side effects
# --------------------------------------------------------------------------


def test_held_back_oracle_facts_and_blocking_issues_are_empty_as_of_task_2():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert result["held_back_oracle_facts"] == []
    assert result["blocking_issues"] == []


def test_empty_scope_yields_empty_selection_and_empty_coverage_gaps():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert result["input_facts"] == []
    assert result["coverage_gaps"] == []
    assert result["held_back_oracle_facts"] == []
    assert result["blocking_issues"] == []


def test_does_not_mutate_the_fact_manifest_or_rules_catalog():
    manifest_before = copy.deepcopy(FACT_MANIFEST)
    rules_before = copy.deepcopy(RULES_CATALOG)
    reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    assert FACT_MANIFEST == manifest_before
    assert RULES_CATALOG == rules_before


# --------------------------------------------------------------------------
# selection_basis echo
# --------------------------------------------------------------------------


def test_selection_basis_echoes_scope_and_rules_identity():
    scope = _resolved_scope({"architecture": ["create"]})
    result = reference_selector.select_scoped_facts(
        scope, FACT_MANIFEST, EMPTY_RPC, rules=RULES_CATALOG
    )
    basis = result["selection_basis"]
    assert basis["layers_in_scope"] == scope["layers_in_scope"]
    assert basis["per_layer_operations"] == scope["per_layer_operations"]
    assert basis["selection_rules"]["id"] == "reference-selection-rules"
    assert basis["selection_rules"]["version"] == "0.1.0-test"
    assert basis["selection_rules"]["content_hash"].startswith("sha256:")
    assert len(basis["selection_rules"]["content_hash"]) == len("sha256:") + 64


def test_selection_basis_content_hash_is_the_canonical_json_digest_of_the_rules_dict():
    import hashlib
    import json

    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    expected = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                RULES_CATALOG, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
    )
    assert result["selection_basis"]["selection_rules"]["content_hash"] == expected


# --------------------------------------------------------------------------
# real committed catalog: rules=None default loads it, and it is 77-complete enough that any
# claim used in the M2a fixtures resolves without KeyError
# --------------------------------------------------------------------------


def test_default_rules_loads_the_real_committed_catalog():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
    )
    assert result["selection_basis"]["selection_rules"]["id"] == "reference-selection-rules"
    # The real catalog's `architecture-create` selector is `{component, port, interface,
    # data-type, connector}` (the plan's own worked example) -- it matches the synthetic
    # manifest's selectable component *and* port facts, and forward closure over the port's
    # `dependencies` then pulls in the non-selectable component too.
    assert _input_ids(result) == {
        "architecture:component:selectable-1",
        "architecture:port:port-1",
        "architecture:component:not-selectable-1",
    }


def test_unknown_claim_not_covered_by_the_rules_catalog_raises_keyerror():
    import pytest

    with pytest.raises(KeyError):
        reference_selector.select_scoped_facts(
            _resolved_scope({"configuration": ["build"]}),
            FACT_MANIFEST,
            EMPTY_RPC,
            rules={"catalog": {"id": "x", "version": "0.0.0"}, "rules": []},
        )


# ==========================================================================
# Task 3: reverse oracle selection, hold-back, capability annotation,
# blocking-issue detection (Decisions #3-#6), two-bucket classification (#7)
# ==========================================================================

# `ORACLE_RULES_CATALOG` extends `RULES_CATALOG` with one more claim
# (`architecture-validate`) used only to seed the corrupt-edge fixture below
# without disturbing any Task 2 fixture/test.
ORACLE_RULES_CATALOG: dict[str, Any] = {
    "catalog": {"id": "reference-selection-rules", "version": "0.1.0-test"},
    "rules": [
        *RULES_CATALOG["rules"],
        {
            "rule_id": "architecture-validate",
            "claim": {"layer": "architecture", "operation": "validate"},
            "seed_selectors": [{"layers": ["architecture"], "fact_kinds": ["connector"]}],
        },
    ],
}

# A satisfied oracle: depends only on `selectable-1`, which `architecture-create` seeds.
ORACLE_SATISFIED = _fact(
    "architecture:arxml-graph-entity:oracle-satisfied-1",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=["architecture:component:selectable-1"],
)
# An unsatisfied oracle: depends on `not-selectable-1`, which `architecture-create` (alone)
# never selects (it is only reachable via `architecture-edit`'s port dependency closure).
ORACLE_UNSATISFIED = _fact(
    "architecture:arxml-graph-entity:oracle-unsatisfied-1",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=["architecture:component:not-selectable-1"],
)
# A dependency-free oracle: Decision #6's manifest-level defect.
ORACLE_DEPENDENCY_FREE = _fact(
    "behavior:behavior-state:oracle-dependency-free-1",
    layer="behavior",
    fact_kind="behavior-state",
    fact_role="expected-output",
    dependencies=[],
)
# A `verification` input + oracle pair whose fact_kind the RPC below deliberately does not cover
# (Decision #4).
VECTOR_STIMULUS_FACT = _fact(
    "verification:vector-stimulus:vs-1", layer="verification", fact_kind="vector-stimulus"
)
ORACLE_NO_CAPABILITY = _fact(
    "verification:vector-expectation:oracle-no-capability-1",
    layer="verification",
    fact_kind="vector-expectation",
    fact_role="expected-output",
    dependencies=["verification:vector-stimulus:vs-1"],
)
# Extend `ORACLE_RULES_CATALOG` with the verification seed used by the two facts just above.
ORACLE_RULES_CATALOG["rules"].append(
    {
        "rule_id": "verification-open-load",
        "claim": {"layer": "verification", "operation": "open-load"},
        "seed_selectors": [{"layers": ["verification"], "fact_kinds": ["vector-stimulus"]}],
    }
)
# A corrupt input->oracle edge: `corrupt-1` is a valid `architecture-validate` seed whose
# `dependencies` names `oracle-satisfied-1`, an `expected-output` fact (Decision #5).
CORRUPT_INPUT = _fact(
    "architecture:connector:corrupt-1",
    layer="architecture",
    fact_kind="connector",
    dependencies=["architecture:arxml-graph-entity:oracle-satisfied-1"],
)

ORACLE_FACT_MANIFEST: dict[str, Any] = {
    "reference_id": "synthetic",
    "version": "0.0.0",
    "facts": [
        *FACT_MANIFEST["facts"],
        ORACLE_SATISFIED,
        ORACLE_UNSATISFIED,
        ORACLE_DEPENDENCY_FREE,
        VECTOR_STIMULUS_FACT,
        ORACLE_NO_CAPABILITY,
        CORRUPT_INPUT,
    ],
    "suite_variants": [],
}

RPC_WITH_ARCHITECTURE_CAPABILITY: dict[str, Any] = {
    "oracle_capabilities": [
        {
            "capability_id": "architecture-graph-diff",
            "description": "Compares the built architecture graph.",
            "compares_fact_kinds": ["arxml-graph-entity"],
        }
    ]
}


def _oracle_ids(result: dict[str, Any]) -> set[str]:
    return {fact["canonical_id"] for fact in result["held_back_oracle_facts"]}


def _issue_types(result: dict[str, Any]) -> list[str]:
    return [issue["issue_type"] for issue in result["blocking_issues"]]


# --------------------------------------------------------------------------
# reverse oracle selection (Decision #3) + hold-back invariant
# --------------------------------------------------------------------------


def test_oracle_with_all_nonempty_dependencies_satisfied_is_held_back():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "architecture:arxml-graph-entity:oracle-satisfied-1" in _oracle_ids(result)
    assert "architecture:arxml-graph-entity:oracle-satisfied-1" not in _input_ids(result)


def test_oracle_with_unsatisfied_dependency_is_not_selected():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "architecture:arxml-graph-entity:oracle-unsatisfied-1" not in _oracle_ids(result)


def test_dependency_free_oracle_is_never_reverse_selected():
    # Decision #6: a dependency-free oracle is a blocking issue when the selection is non-empty
    # (see below) but it is NEVER placed in `held_back_oracle_facts` -- never vacuously selected.
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "behavior:behavior-state:oracle-dependency-free-1" not in _oracle_ids(result)


def test_hold_back_invariant_no_expected_output_fact_role_in_input_facts():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert all(fact["fact_role"] == "input" for fact in result["input_facts"])
    assert all(fact["fact_role"] == "expected-output" for fact in result["held_back_oracle_facts"])


# --------------------------------------------------------------------------
# capability annotation (Decision #4)
# --------------------------------------------------------------------------


def test_held_back_oracle_carries_sorted_comparing_capability_ids():
    rpc = {
        "oracle_capabilities": [
            {
                "capability_id": "capability-b",
                "description": "d",
                "compares_fact_kinds": ["arxml-graph-entity"],
            },
            {
                "capability_id": "capability-a",
                "description": "d",
                "compares_fact_kinds": ["arxml-graph-entity"],
            },
        ]
    }
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        rpc,
        rules=ORACLE_RULES_CATALOG,
    )
    by_id = {fact["canonical_id"]: fact for fact in result["held_back_oracle_facts"]}
    oracle = by_id["architecture:arxml-graph-entity:oracle-satisfied-1"]
    assert oracle["comparing_capability_ids"] == ["capability-a", "capability-b"]


def test_oracle_fact_kind_covered_by_no_capability_is_a_blocking_issue():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"verification": ["open-load"]}),
        ORACLE_FACT_MANIFEST,
        EMPTY_RPC,  # covers nothing
        rules=ORACLE_RULES_CATALOG,
    )
    by_id = {fact["canonical_id"]: fact for fact in result["held_back_oracle_facts"]}
    oracle = by_id["verification:vector-expectation:oracle-no-capability-1"]
    assert oracle["comparing_capability_ids"] == []  # not silently dropped, still present
    issue = next(
        issue
        for issue in result["blocking_issues"]
        if issue["issue_type"] == "oracle-capability-missing"
    )
    assert issue["canonical_id"] == "verification:vector-expectation:oracle-no-capability-1"
    assert issue["fact_kind"] == "vector-expectation"
    assert issue["reason"]


def test_oracle_fact_kind_covered_by_capability_is_not_a_blocking_issue():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "oracle-capability-missing" not in _issue_types(result)


# --------------------------------------------------------------------------
# corrupt input -> oracle dependency edge (Decision #5)
# --------------------------------------------------------------------------


def test_input_dependency_on_an_oracle_is_a_blocking_issue_and_the_oracle_is_held_back_not_shipped():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["validate"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    # `corrupt-1` is still shipped as an input (it was a valid seed)...
    assert "architecture:connector:corrupt-1" in _input_ids(result)
    # ...but the oracle it depends on is never added to the input partition (hold-back holds)...
    assert "architecture:arxml-graph-entity:oracle-satisfied-1" not in _input_ids(result)
    # ...and the corrupt edge is recorded as a blocking issue, not silently held back.
    issue = next(
        issue
        for issue in result["blocking_issues"]
        if issue["issue_type"] == "input-oracle-dependency"
    )
    assert issue["input_canonical_id"] == "architecture:connector:corrupt-1"
    assert issue["oracle_canonical_id"] == "architecture:arxml-graph-entity:oracle-satisfied-1"
    assert issue["reason"]


def test_no_corrupt_edge_present_yields_no_input_oracle_dependency_issue():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "input-oracle-dependency" not in _issue_types(result)


# --------------------------------------------------------------------------
# dependency-free oracle (Decision #6): blocking iff the selection is non-empty
# --------------------------------------------------------------------------


def test_dependency_free_oracle_blocks_when_the_selection_is_nonempty():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    issue = next(
        issue
        for issue in result["blocking_issues"]
        if issue["issue_type"] == "dependency-free-oracle"
    )
    assert issue["canonical_id"] == "behavior:behavior-state:oracle-dependency-free-1"
    assert issue["reason"]


def test_dependency_free_oracle_does_not_block_when_the_selection_is_empty():
    # `traceability: build` is `unsupported` -- zero facts selected -- so the dependency-free
    # oracle elsewhere in the manifest must NOT block (Decision #6: "never partially or
    # vacuously selected" pairs with "an empty selection blocks nothing").
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"traceability": ["build"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert result["input_facts"] == []
    assert "dependency-free-oracle" not in _issue_types(result)


# --------------------------------------------------------------------------
# two-bucket classification (Decision #7)
# --------------------------------------------------------------------------


def test_coverage_gaps_and_blocking_issues_are_classified_into_the_correct_bucket():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["validate"], "traceability": ["build"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    # benign: the unsupported `traceability: build` claim
    assert any(gap["rule_id"] == "traceability-build" for gap in result["coverage_gaps"])
    assert all("issue_type" not in gap for gap in result["coverage_gaps"])
    # blocking: the corrupt input->oracle edge and the dependency-free oracle -- neither leaks
    # into coverage_gaps
    assert "input-oracle-dependency" in _issue_types(result)
    assert "dependency-free-oracle" in _issue_types(result)
    for issue in result["blocking_issues"]:
        assert "rule_id" not in issue


# --------------------------------------------------------------------------
# empty scope -> empty selection, empty buckets (re-asserted with oracle-bearing manifest/RPC)
# --------------------------------------------------------------------------


def test_empty_scope_yields_empty_selection_and_empty_buckets_even_with_oracles_present():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert result["input_facts"] == []
    assert result["held_back_oracle_facts"] == []
    assert result["coverage_gaps"] == []
    assert result["blocking_issues"] == []


# --------------------------------------------------------------------------
# full `SelectionResult` shape + determinism
# --------------------------------------------------------------------------


def test_full_selection_result_has_all_five_top_level_keys():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert set(result.keys()) == {
        "input_facts",
        "held_back_oracle_facts",
        "coverage_gaps",
        "blocking_issues",
        "selection_basis",
    }


def test_held_back_oracle_facts_sorted_by_canonical_id():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"], "verification": ["open-load"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    ids = [fact["canonical_id"] for fact in result["held_back_oracle_facts"]]
    assert ids == sorted(ids)
    assert len(ids) >= 2


def test_selection_is_deterministic_across_repeated_calls():
    scope = _resolved_scope({"architecture": ["validate"], "verification": ["open-load"]})
    first = reference_selector.select_scoped_facts(
        scope, ORACLE_FACT_MANIFEST, RPC_WITH_ARCHITECTURE_CAPABILITY, rules=ORACLE_RULES_CATALOG
    )
    second = reference_selector.select_scoped_facts(
        scope, ORACLE_FACT_MANIFEST, RPC_WITH_ARCHITECTURE_CAPABILITY, rules=ORACLE_RULES_CATALOG
    )
    assert first == second


def test_does_not_mutate_the_oracle_fact_manifest_or_rpc_or_rules_catalog():
    manifest_before = copy.deepcopy(ORACLE_FACT_MANIFEST)
    rpc_before = copy.deepcopy(RPC_WITH_ARCHITECTURE_CAPABILITY)
    rules_before = copy.deepcopy(ORACLE_RULES_CATALOG)
    reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["validate"], "verification": ["open-load"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert ORACLE_FACT_MANIFEST == manifest_before
    assert RPC_WITH_ARCHITECTURE_CAPABILITY == rpc_before
    assert ORACLE_RULES_CATALOG == rules_before


# ==========================================================================
# Task 4: operation-awareness conformance test (Decision #2, plan Testing
# Strategy) -- `architecture` create+edit vs. `architecture`
# generate+edit+validate must select genuinely different facts, using the
# **real, committed** `reference-selection-rules.yaml` catalog (`rules=None`
# default), not a synthetic rules fixture. Compared on the
# `input_facts[].canonical_id` set and the `held_back_oracle_facts[]
# .canonical_id` set separately -- never on whole `SelectionResult`s, which
# always differ trivially on `selection_basis.per_layer_operations`
# regardless of which facts were actually selected.
#
# This is checked against the real catalog rows authored in Task 1:
#   architecture-create / architecture-edit  -> architecture:
#       {component, port, interface, data-type, connector}
#   architecture-generate -> requirements: {requirement} +
#       architecture: {component, port, interface, data-type, compu-method,
#                       connector, runnable, timing-event}
#   architecture-validate -> architecture:
#       {component, port, interface, data-type, compu-method, connector,
#        runnable, timing-event}
# create+edit's union omits `compu-method`/`runnable`/`timing-event` (never
# selected by create or edit) and the cross-layer `requirements:requirement`
# seed (never selected by edit or validate alone) that generate+edit+validate
# picks up -- the two claims genuinely differ, so no Task 1 catalog revision
# was needed to make this test non-vacuous.
# ==========================================================================

ARCH_COMPONENT_OA = _fact(
    "architecture:component:oa-1", layer="architecture", fact_kind="component"
)
ARCH_PORT_OA = _fact("architecture:port:oa-1", layer="architecture", fact_kind="port")
ARCH_INTERFACE_OA = _fact(
    "architecture:interface:oa-1", layer="architecture", fact_kind="interface"
)
ARCH_DATA_TYPE_OA = _fact(
    "architecture:data-type:oa-1", layer="architecture", fact_kind="data-type"
)
ARCH_CONNECTOR_OA = _fact(
    "architecture:connector:oa-1", layer="architecture", fact_kind="connector"
)
# Only in `architecture-generate`'s and `architecture-validate`'s selectors -- never in
# `architecture-create`'s or `architecture-edit`'s.
ARCH_COMPU_METHOD_OA = _fact(
    "architecture:compu-method:oa-1", layer="architecture", fact_kind="compu-method"
)
ARCH_RUNNABLE_OA = _fact("architecture:runnable:oa-1", layer="architecture", fact_kind="runnable")
ARCH_TIMING_EVENT_OA = _fact(
    "architecture:timing-event:oa-1", layer="architecture", fact_kind="timing-event"
)
# Only `architecture-generate` seeds a cross-layer `requirements:requirement` fact.
REQUIREMENT_OA = _fact(
    "requirements:requirement:oa-1", layer="requirements", fact_kind="requirement"
)

# One oracle satisfied by a fact common to both claims, one satisfied only by a fact that only
# generate+edit+validate selects -- so `held_back_oracle_facts` differs too, not just `input_facts`.
ORACLE_FROM_COMPONENT_OA = _fact(
    "architecture:arxml-graph-entity:oa-from-component",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=["architecture:component:oa-1"],
)
ORACLE_FROM_COMPU_METHOD_OA = _fact(
    "architecture:arxml-graph-entity:oa-from-compu-method",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=["architecture:compu-method:oa-1"],
)

OPERATION_AWARENESS_FACT_MANIFEST: dict[str, Any] = {
    "reference_id": "synthetic",
    "version": "0.0.0",
    "facts": [
        ARCH_COMPONENT_OA,
        ARCH_PORT_OA,
        ARCH_INTERFACE_OA,
        ARCH_DATA_TYPE_OA,
        ARCH_CONNECTOR_OA,
        ARCH_COMPU_METHOD_OA,
        ARCH_RUNNABLE_OA,
        ARCH_TIMING_EVENT_OA,
        REQUIREMENT_OA,
        ORACLE_FROM_COMPONENT_OA,
        ORACLE_FROM_COMPU_METHOD_OA,
    ],
    "suite_variants": [],
}

OPERATION_AWARENESS_RPC: dict[str, Any] = {
    "oracle_capabilities": [
        {
            "capability_id": "architecture-graph-diff",
            "description": "Compares the built architecture graph.",
            "compares_fact_kinds": ["arxml-graph-entity"],
        }
    ]
}


def test_architecture_create_edit_differs_from_generate_edit_validate_using_the_real_catalog():
    create_edit_result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create", "edit"]}),
        OPERATION_AWARENESS_FACT_MANIFEST,
        OPERATION_AWARENESS_RPC,
    )
    generate_edit_validate_result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["generate", "edit", "validate"]}),
        OPERATION_AWARENESS_FACT_MANIFEST,
        OPERATION_AWARENESS_RPC,
    )

    # Real catalog: both used `rules=None` (the committed `reference-selection-rules.yaml`).
    assert (
        create_edit_result["selection_basis"]["selection_rules"]["id"]
        == "reference-selection-rules"
    )

    create_edit_inputs = _input_ids(create_edit_result)
    generate_edit_validate_inputs = _input_ids(generate_edit_validate_result)
    assert create_edit_inputs != generate_edit_validate_inputs

    # create+edit: architecture's five shared native fact kinds only.
    assert create_edit_inputs == {
        "architecture:component:oa-1",
        "architecture:port:oa-1",
        "architecture:interface:oa-1",
        "architecture:data-type:oa-1",
        "architecture:connector:oa-1",
    }
    # generate+edit+validate: the same five plus compu-method/runnable/timing-event (validate and
    # generate) plus the cross-layer requirement (generate only).
    assert generate_edit_validate_inputs == create_edit_inputs | {
        "architecture:compu-method:oa-1",
        "architecture:runnable:oa-1",
        "architecture:timing-event:oa-1",
        "requirements:requirement:oa-1",
    }

    create_edit_oracles = _oracle_ids(create_edit_result)
    generate_edit_validate_oracles = _oracle_ids(generate_edit_validate_result)
    assert create_edit_oracles != generate_edit_validate_oracles
    assert create_edit_oracles == {"architecture:arxml-graph-entity:oa-from-component"}
    assert generate_edit_validate_oracles == {
        "architecture:arxml-graph-entity:oa-from-component",
        "architecture:arxml-graph-entity:oa-from-compu-method",
    }

    # Compared as `SelectionResult`s the two would differ trivially on `selection_basis` even if
    # selection were identical -- the real assertion is the fact-set comparisons above.
    assert (
        create_edit_result["selection_basis"]["per_layer_operations"]
        != generate_edit_validate_result["selection_basis"]["per_layer_operations"]
    )


# ==========================================================================
# Review-finding regression tests (added post-Task-6, addressing gaps found
# in code review):
#   - multi-selector rules' per-claim (not per-selector) coverage-gap
#     semantics were never exercised;
#   - the dangling-dependency-reference defensive branch had zero coverage;
#   - Decision #3's "ALL non-empty dependencies must be satisfied" (`all()`,
#     not `any()`) was unverified -- every prior oracle fixture had exactly
#     one dependency;
#   - returned `input_facts`/`held_back_oracle_facts` entries were shallow
#     copies sharing nested mutable fields (`dependencies`, `source`) with
#     `fact_manifest` by reference.
# ==========================================================================


# --------------------------------------------------------------------------
# multi-selector rules: coverage-gap check is per-claim, evaluated across
# ALL of a rule's seed_selectors, not per-selector (Decision #2's
# "matched_any" language) -- a rule with 2 seed_selectors where only one
# matches produces NO coverage_gap, since the claim as a whole matched at
# least one selectable fact. This is the deliberate, documented behavior;
# it is asserted here rather than changed.
# --------------------------------------------------------------------------

MULTI_SELECTOR_RULES_CATALOG: dict[str, Any] = {
    "catalog": {"id": "reference-selection-rules", "version": "0.1.0-test"},
    "rules": [
        {
            "rule_id": "architecture-generate-multi-selector",
            "claim": {"layer": "architecture", "operation": "generate"},
            "seed_selectors": [
                # matches `SELECTABLE_COMPONENT` in `FACT_MANIFEST`
                {"layers": ["architecture"], "fact_kinds": ["component"]},
                # matches nothing -- no fact of this kind exists anywhere in the manifest
                {"layers": ["architecture"], "fact_kinds": ["nonexistent-fact-kind"]},
            ],
        },
    ],
}


def test_multi_selector_rule_coverage_gap_is_per_claim_not_per_selector():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["generate"]}),
        FACT_MANIFEST,
        EMPTY_RPC,
        rules=MULTI_SELECTOR_RULES_CATALOG,
    )
    # the claim matched at least one selectable fact (via the first selector) -- no coverage
    # gap, even though the second selector alone matched zero facts.
    assert result["coverage_gaps"] == []
    assert "architecture:component:selectable-1" in _input_ids(result)


# --------------------------------------------------------------------------
# dangling dependency reference: `dependencies` naming a `canonical_id`
# absent from the manifest must be skipped, never raise.
# --------------------------------------------------------------------------

DANGLING_DEPENDENCY_INPUT = _fact(
    "architecture:component:dangling-dep-1",
    layer="architecture",
    fact_kind="component",
    dependencies=["architecture:component:does-not-exist"],
)

DANGLING_DEPENDENCY_FACT_MANIFEST: dict[str, Any] = {
    "reference_id": "synthetic",
    "version": "0.0.0",
    "facts": [*FACT_MANIFEST["facts"], DANGLING_DEPENDENCY_INPUT],
    "suite_variants": [],
}


def test_dangling_dependency_reference_is_skipped_without_raising():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        DANGLING_DEPENDENCY_FACT_MANIFEST,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    input_ids = _input_ids(result)
    assert "architecture:component:dangling-dep-1" in input_ids
    assert "architecture:component:does-not-exist" not in input_ids
    assert result["blocking_issues"] == []


# --------------------------------------------------------------------------
# Decision #3: an oracle with >=2 dependencies is held back iff ALL of them
# are selected -- a partially-satisfied oracle (some, not all, deps
# selected) is neither held back nor a blocking issue, just a genuinely
# unsatisfied claim. Every other oracle fixture in this module has exactly
# one dependency, so `all()` and `any()` are behaviorally indistinguishable
# there; this test uses two dependencies specifically to distinguish them.
# --------------------------------------------------------------------------

# Depends on `selectable-1` (a component) AND `port-1` (a port) -- both selected under
# `architecture: edit` (the rule's own two-fact_kind selector).
TWO_DEP_ORACLE_ALL_SELECTED = _fact(
    "architecture:arxml-graph-entity:oracle-two-dep-all-selected",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=[
        "architecture:component:selectable-1",
        "architecture:port:port-1",
    ],
)
# Depends on `selectable-1` (selected under `architecture: edit`) AND `req-1` (a `requirements`
# fact never selected when only `architecture: edit` is claimed) -- only some of its
# dependencies are in scope.
TWO_DEP_ORACLE_PARTIALLY_SELECTED = _fact(
    "architecture:arxml-graph-entity:oracle-two-dep-partially-selected",
    layer="architecture",
    fact_kind="arxml-graph-entity",
    fact_role="expected-output",
    dependencies=[
        "architecture:component:selectable-1",
        "requirements:requirement:req-1",
    ],
)
ORACLE_FACT_MANIFEST["facts"].extend(
    [TWO_DEP_ORACLE_ALL_SELECTED, TWO_DEP_ORACLE_PARTIALLY_SELECTED]
)


def test_oracle_with_all_of_two_or_more_dependencies_selected_is_held_back():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    assert "architecture:arxml-graph-entity:oracle-two-dep-all-selected" in _oracle_ids(result)


def test_oracle_with_only_some_of_two_or_more_dependencies_selected_is_not_held_back_and_not_blocking():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["edit"]}),
        ORACLE_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    partial_id = "architecture:arxml-graph-entity:oracle-two-dep-partially-selected"
    assert partial_id not in _oracle_ids(result)
    assert partial_id not in _input_ids(result)
    assert all(issue.get("canonical_id") != partial_id for issue in result["blocking_issues"])
    assert all(
        issue.get("oracle_canonical_id") != partial_id for issue in result["blocking_issues"]
    )


# --------------------------------------------------------------------------
# a `dependencies` list with a duplicate entry pointing at the same
# expected-output fact must produce exactly one `input-oracle-dependency`
# blocking_issue, not one per raw duplicate entry (no `uniqueItems`
# constraint on `dependencies` in the schema, so this is schema-valid).
# --------------------------------------------------------------------------

DUPLICATE_DEPENDENCY_INPUT = _fact(
    "architecture:connector:duplicate-dep-1",
    layer="architecture",
    fact_kind="connector",
    dependencies=[
        "architecture:arxml-graph-entity:oracle-satisfied-1",
        "architecture:arxml-graph-entity:oracle-satisfied-1",
    ],
)
DUPLICATE_DEPENDENCY_FACT_MANIFEST: dict[str, Any] = {
    "reference_id": "synthetic",
    "version": "0.0.0",
    "facts": [*ORACLE_FACT_MANIFEST["facts"], DUPLICATE_DEPENDENCY_INPUT],
    "suite_variants": [],
}
DUPLICATE_DEPENDENCY_RULES_CATALOG: dict[str, Any] = {
    "catalog": {"id": "reference-selection-rules", "version": "0.1.0-test"},
    "rules": [
        *ORACLE_RULES_CATALOG["rules"],
        {
            "rule_id": "architecture-open-load",
            "claim": {"layer": "architecture", "operation": "open-load"},
            "seed_selectors": [{"layers": ["architecture"], "fact_kinds": ["connector"]}],
        },
    ],
}


def test_duplicate_dependency_entry_produces_exactly_one_blocking_issue():
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["open-load"]}),
        DUPLICATE_DEPENDENCY_FACT_MANIFEST,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=DUPLICATE_DEPENDENCY_RULES_CATALOG,
    )
    matching_issues = [
        issue
        for issue in result["blocking_issues"]
        if issue["issue_type"] == "input-oracle-dependency"
        and issue["input_canonical_id"] == "architecture:connector:duplicate-dep-1"
    ]
    assert len(matching_issues) == 1


# --------------------------------------------------------------------------
# returned `input_facts`/`held_back_oracle_facts` entries must be safe to
# mutate: nested mutable fields (`dependencies`, `source`) must be deep
# copies, not shared by reference with `fact_manifest`.
# --------------------------------------------------------------------------


def test_returned_input_fact_nested_fields_are_independent_of_the_source_manifest():
    manifest = copy.deepcopy(FACT_MANIFEST)
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        manifest,
        EMPTY_RPC,
        rules=RULES_CATALOG,
    )
    (returned_fact,) = result["input_facts"]
    returned_fact["dependencies"].append("mutated-in-place")
    returned_fact["source"]["path"] = "mutated-in-place"

    source_fact = next(
        fact
        for fact in manifest["facts"]
        if fact["canonical_id"] == "architecture:component:selectable-1"
    )
    assert "mutated-in-place" not in source_fact["dependencies"]
    assert source_fact["source"]["path"] != "mutated-in-place"


def test_returned_held_back_oracle_nested_fields_are_independent_of_the_source_manifest():
    manifest = copy.deepcopy(ORACLE_FACT_MANIFEST)
    result = reference_selector.select_scoped_facts(
        _resolved_scope({"architecture": ["create"]}),
        manifest,
        RPC_WITH_ARCHITECTURE_CAPABILITY,
        rules=ORACLE_RULES_CATALOG,
    )
    returned_fact = next(
        fact
        for fact in result["held_back_oracle_facts"]
        if fact["canonical_id"] == "architecture:arxml-graph-entity:oracle-satisfied-1"
    )
    returned_fact["dependencies"].append("mutated-in-place")
    returned_fact["source"]["path"] = "mutated-in-place"

    source_fact = next(
        fact
        for fact in manifest["facts"]
        if fact["canonical_id"] == "architecture:arxml-graph-entity:oracle-satisfied-1"
    )
    assert "mutated-in-place" not in source_fact["dependencies"]
    assert source_fact["source"]["path"] != "mutated-in-place"
