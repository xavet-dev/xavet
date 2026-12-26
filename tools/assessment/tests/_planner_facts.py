"""The synthetic facts, variants, paths and rules that `test_assessment_planner*.py` share."""

from __future__ import annotations

from typing import Any


def _input_fact(
    canonical_id: str,
    *,
    layer: str,
    fact_kind: str = "component",
    rule_ids: list[str] | None = None,
    selection_reason: str = "seed",
    dependencies: list[str] | None = None,
) -> dict[str, Any]:
    """A `SelectionResult.input_facts[]`-shaped entry: the fact's own fields plus the
    `selection_reason`/`rule_ids` annotations `reference_selector.select_scoped_facts` attaches."""
    return {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": "input",
        "source": {"path": "src/fake.yaml", "selectors": ["/0"]},
        "content_digest": "sha256:" + ("0" * 64),
        "dependencies": list(dependencies or []),
        "selectable": True,
        "selection_reason": selection_reason,
        "rule_ids": sorted(rule_ids or []),
    }


def _oracle_fact(
    canonical_id: str,
    *,
    layer: str,
    fact_kind: str = "expected-component",
    dependencies: list[str] | None = None,
    comparing_capability_ids: list[str] | None = None,
) -> dict[str, Any]:
    """A `SelectionResult.held_back_oracle_facts[]`-shaped entry."""
    return {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": "expected-output",
        "source": {"path": "src/fake.yaml", "selectors": ["/0"]},
        "content_digest": "sha256:" + ("1" * 64),
        "dependencies": list(dependencies or []),
        "selectable": True,
        "comparing_capability_ids": sorted(comparing_capability_ids or []),
    }


def _variant(
    variant_id: str,
    *,
    input_class: str,
    related_facts: list[str] | None = None,
    transformation: str = "synthetic-transformation",
    expected_outcome: str = "semantic-equivalence",
) -> dict[str, Any]:
    """A `reference-fact-manifest`'s `suite_variants[]`-shaped entry."""
    return {
        "variant_id": variant_id,
        "input_class": input_class,
        "source": {"path": "suite/fake/manifest.yaml", "selectors": ["/variants/0"]},
        "transformation": transformation,
        "expected_outcome": expected_outcome,
        "related_facts": list(related_facts or []),
    }


def _ids(facts: list[dict[str, Any]]) -> set[str]:
    return {fact["canonical_id"] for fact in facts}


def _assert_gaps(gaps: list[dict[str, Any]], expected: list[dict[str, Any]]) -> None:
    """The whole gaps: every field with its value, the order of the fields and of the gaps."""
    assert gaps == expected
    assert [list(gap) for gap in gaps] == [list(gap) for gap in expected]


def _path(
    path_id: str = "p1",
    *,
    entrypoint: str = "run entry",
    tool_ref: str = "tool v1",
    path_class: str = "mandatory-no-llm",
) -> dict[str, Any]:
    """A minimal `sut-profile`'s `operation_claim.paths[]`-shaped entry."""
    return {
        "path_id": path_id,
        "path_class": path_class,
        "entrypoint": entrypoint,
        "tool_ref": tool_ref,
    }


def _rule_row(
    operation: str,
    input_class: str,
    *,
    unsupported_reason: str | None = None,
    operator_actions: list[str] | None = None,
    control_points: list[str] | None = None,
    required_evidence: list[str] | None = None,
    unexpected_entity_policy: str = "forbid",
    identity_mapping_rule: str = "canonical-with-developer-mapping",
    outcome_check: str = "the outcome matches the expected check phrasing",
) -> dict[str, Any]:
    """A single `test-generation-rules.yaml` row, either a supported body or an `unsupported`
    marker (mutually exclusive, mirroring the real catalog's shape)."""
    if unsupported_reason is not None:
        return {
            "rule_id": f"{operation}-{input_class}",
            "operation": operation,
            "input_class": input_class,
            "unsupported": {"reason": unsupported_reason},
        }
    return {
        "rule_id": f"{operation}-{input_class}",
        "operation": operation,
        "input_class": input_class,
        "operator_actions": operator_actions
        or ["invoke path {path_entrypoint} (path {path_id}, tool {path_tool_ref})"],
        "control_points": control_points or ["checkpoint recorded"],
        "required_evidence": required_evidence or ["command-output"],
        "unexpected_entity_policy": unexpected_entity_policy,
        "identity_mapping_rule": identity_mapping_rule,
        "outcome_check": outcome_check,
    }


def _generation_rules(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"catalog": {"id": "test-generation-rules", "version": "0.0.0"}, "rules": rows}
