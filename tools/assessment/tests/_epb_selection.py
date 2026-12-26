"""Shared EPB-loading + real-pipeline selection helpers for
`test_reference_selector_epb.py` (Task 5 integration tests) and
`test_m2b1_acceptance.py` (Task 6 acceptance suite) -- both run the real
`scope_resolver.resolve_scope` -> `reference_selector.select_scoped_facts`
pipeline against the committed EPB `fact-manifest.yaml`/
`reference-project-contract.yaml` and the four schema-valid SUT-profile
fixtures under `tools/assessment/fixtures/sut-profiles/` (`unknown-value
.yaml` is excluded: schema-invalid by design, per M2a's established
convention -- it never reaches `resolve_scope` in the real pipeline).

Both modules previously duplicated this scaffolding verbatim (found in code review). This module is
the single source of truth for it; each test module keeps only its own distinct test
functions/assertions, following the same convention `_wheel_inventory.py` established for
`test_packaging.py`/`test_m1_acceptance.py`.

The plan created `test_reference_selector_epb.py` and `test_m2b1_acceptance.py`
as separate task deliverables (Task 5 = EPB integration tests, Task 6 =
acceptance suite) on purpose, so neither module is deleted or merged. Where
both modules independently asserted a genuinely identical property against a
genuinely identical fixture set, that *assertion body* (not the test function
itself) is factored into one `assert_*` helper below -- each module still
declares its own `test_*` function (own name, own docstring/parametrization)
that simply calls the shared helper, keeping each task's own stated test
shape intact while removing the duplicated body.

Three helpers serve the suites that go on from a selected profile:
`plan_profile` runs the real `plan_assessment` for one, and
`finding_rule_id` and `drafts_to_comparable` read the `FindingDraft`s a
profile gives. The M1 and M2 acceptance suites, the planner, package builder
and plan integrity tests and `test_sut_profile_fixtures.py` take them from
here and keep their own assertions.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from tools.assessment import (
    applicability,
    assessment_planner,
    reference_selector,
    scope_resolver,
)

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = Path(__file__).resolve().parents[3]
SUT_PROFILES_DIR = ASSESSMENT_DIR / "fixtures" / "sut-profiles"
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
CONTRACT_DIR = REFERENCE_PATH / "contract"
RPC_PATH = CONTRACT_DIR / "reference-project-contract.yaml"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"

#: All four schema-valid SUT profile fixtures (`unknown-value.yaml` is deliberately schema-invalid
#: and excluded, per M2a's established convention -- it never reaches `resolve_scope` in the real
#: pipeline).
SUT_PROFILE_NAMES = [
    "architecture-only",
    "g0-chat-only",
    "incomplete-profile",
    "requirements-through-code",
]

#: Layers for which the EPB manifest has at least one `expected-output` fact (verified directly:
#: `behavior` and `requirements` have none).
LAYERS_WITH_ORACLES_IN_EPB = {"architecture", "implementation", "traceability", "verification"}


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_profile(name: str) -> dict:
    return load_yaml(SUT_PROFILES_DIR / f"{name}.yaml")


def select(name: str, epb_manifest: dict, epb_rpc: dict) -> dict:
    profile = load_profile(name)
    resolved_scope = scope_resolver.resolve_scope(profile)
    return reference_selector.select_scoped_facts(resolved_scope, epb_manifest, epb_rpc)


def input_ids(result: dict) -> set[str]:
    return {fact["canonical_id"] for fact in result["input_facts"]}


def oracle_ids(result: dict) -> set[str]:
    return {fact["canonical_id"] for fact in result["held_back_oracle_facts"]}


def plan_profile(
    name: str,
    epb_manifest: dict,
    epb_rpc: dict,
    epb_manifest_bytes: bytes,
    epb_source_docs: dict,
    epb_rules: dict,
    epb_arxml_resolver,
) -> dict:
    """Run the real `plan_assessment(...)` pipeline for the named SUT-profile fixture
    (`tools/assessment/fixtures/sut-profiles/<name>.yaml`) against the real, committed EPB inputs.
    Mirrors `_epb_reference_input.build_package`'s shape for `build_reference_input_package`."""
    profile = load_profile(name)
    return assessment_planner.plan_assessment(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
    )


def finding_rule_id(finding_draft: applicability.FindingDraft) -> str | None:
    for ref in finding_draft.source_refs:
        if ref.get("ref_kind") == "applicability-rule":
            return ref.get("ref")
    return None


def drafts_to_comparable(drafts: list[applicability.FindingDraft]) -> list[dict]:
    """Reduce a list of `FindingDraft`s to the same `{rule_id, affected_scope}` shape the
    expected-applicability fixtures use -- deterministic, no ids/timestamps to compare."""
    comparable = []
    for draft in drafts:
        rule_id = next(
            ref["ref"] for ref in draft.source_refs if ref["ref_kind"] == "applicability-rule"
        )
        assert len(draft.affected_scope) == 1
        comparable.append({"rule_id": rule_id, "affected_scope": draft.affected_scope[0]})
    return comparable


# --------------------------------------------------------------------------
# Shared assertion bodies -- both `test_reference_selector_epb.py` and
# `test_m2b1_acceptance.py` declare their own `test_*` function (own name,
# own docstring/parametrization) that calls one of these; the property being
# checked and the fixtures it runs against are identical in both modules, so
# only the body lives here.
# --------------------------------------------------------------------------


def assert_zero_blocking_issues(name: str, epb_manifest: dict, epb_rpc: dict) -> None:
    result = select(name, epb_manifest, epb_rpc)
    assert result["blocking_issues"] == [], result["blocking_issues"]


def assert_oracle_set_non_empty_where_claimed_layers_have_oracles(
    name: str, epb_manifest: dict, epb_rpc: dict
) -> None:
    profile = load_profile(name)
    resolved_scope = scope_resolver.resolve_scope(profile)
    result = reference_selector.select_scoped_facts(resolved_scope, epb_manifest, epb_rpc)

    claimed_layers = set(resolved_scope["per_layer_operations"])
    if claimed_layers & LAYERS_WITH_ORACLES_IN_EPB:
        assert result["held_back_oracle_facts"], (
            f"{name} claims a layer with EPB oracles but selected none"
        )
    else:
        # e.g. g0-chat-only: `behavior` has zero expected-output facts in the EPB manifest, so
        # an empty oracle set is the correct, non-vacuous result.
        assert result["held_back_oracle_facts"] == []


def assert_hold_back_invariant(name: str, epb_manifest: dict, epb_rpc: dict) -> None:
    result = select(name, epb_manifest, epb_rpc)
    assert all(fact["fact_role"] == "input" for fact in result["input_facts"])
    assert all(fact["fact_role"] == "expected-output" for fact in result["held_back_oracle_facts"])
    assert input_ids(result).isdisjoint(oracle_ids(result))


def assert_every_held_back_oracle_has_a_comparing_capability(
    name: str, epb_manifest: dict, epb_rpc: dict
) -> None:
    result = select(name, epb_manifest, epb_rpc)
    for fact in result["held_back_oracle_facts"]:
        assert fact["comparing_capability_ids"], fact["canonical_id"]


def assert_selection_is_deterministic_across_two_runs(
    name: str, epb_manifest: dict, epb_rpc: dict
) -> None:
    first = select(name, epb_manifest, epb_rpc)
    second = select(name, epb_manifest, epb_rpc)
    assert first == second


def assert_architecture_only_differs_from_incomplete_profile(
    epb_manifest: dict, epb_rpc: dict
) -> None:
    # architecture-only (create+edit) vs. incomplete-profile (edit+generate+validate): both claim
    # the `architecture` layer but with different operations, so selection must genuinely differ
    # on the fact sets -- never merely on `selection_basis` (Decision #2 / the plan's Overview
    # problem (1)).
    architecture_only = select("architecture-only", epb_manifest, epb_rpc)
    incomplete_profile = select("incomplete-profile", epb_manifest, epb_rpc)

    assert input_ids(architecture_only) != input_ids(incomplete_profile)
    assert oracle_ids(architecture_only) != oracle_ids(incomplete_profile)
