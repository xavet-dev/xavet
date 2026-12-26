"""M2c1 acceptance suite.

Restates this plan's own deliverables list (Overview) as executable assertions, one section per
deliverable, mirroring `test_m2a_acceptance.py`/`test_m2b1_acceptance.py`'s shape: this module is
deliberately specific to what **M2c1** (the assessment-planner *planning semantics* -- per-claim
projection, per-claim variant selection, the applicability gating table, and deterministic
test-case-draft generation) commits to right now -- the `test-generation-rules.yaml` catalog
(44-complete total lookup), `assessment_planner.py`'s public/internal surface and
reference-neutrality, the projection/selection/gating/draft-generation/pipeline properties across
the four real EPB SUT-profile scopes, and the packaging exact-inventory (8 catalogs, 14 modules)
checks.

**M2c1-only.** This suite does *not* assert the full M2 roadmap exit condition ("M2 -- Scope and
test-plan generator"), any external assessment-plan/operator-sheet/evidence-request schema/artifact,
the `test-case.schema.json` variant-linkage resolution (Decision #7), the developer-package build,
or the roadmap M2-complete close-out -- all of that is **M2c2**, a separate, later plan written
against this plan's *actual* `PlanningResult` contract (see this plan's Overview/Post-Completion).
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

import pytest

from tools.assessment import assessment_planner, catalog_loader
from tools.assessment.tests import _epb_selection, _wheel_inventory
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES
from tools.assessment.tests._epb_selection import plan_profile as _plan
from tools.assessment.tests._vocabulary_snapshot import ALL_OPERATION_INPUT_CLASS_PAIRS
from tools.assessment.tests.test_m2b1_acceptance import M2B1_CATALOG_NAMES, M2B1_REQUIRED_MODULES

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
CATALOG_DIR = ASSESSMENT_DIR / "catalog"


# --------------------------------------------------------------------------
# "test-generation-rules.yaml versioned + a total 44-pair (operation, input_class) lookup"
# --------------------------------------------------------------------------


def test_test_generation_rules_catalog_exists_and_is_versioned():
    assert (CATALOG_DIR / "test-generation-rules.yaml").exists()
    rules = catalog_loader.load_test_generation_rules()
    assert rules["catalog"]["id"] == "test-generation-rules"
    version_parts = rules["catalog"]["version"].split(".")
    assert len(version_parts) == 3
    assert all(part.isdigit() for part in version_parts)


def test_test_generation_rules_covers_all_44_operation_input_class_pairs_exactly_once():
    rules = catalog_loader.load_test_generation_rules()
    pairs = [(entry["operation"], entry["input_class"]) for entry in rules["rules"]]
    assert len(pairs) == len(set(pairs)), "duplicate (operation, input_class) pair"
    assert set(pairs) == ALL_OPERATION_INPUT_CLASS_PAIRS
    assert len(pairs) == 44


# --------------------------------------------------------------------------
# "assessment_planner.plan_assessment/select_claim_variants/_project_claim are importable +
# reference-neutral (grep/AST guard: no tools.harness import, no hard-coded reference id)"
# --------------------------------------------------------------------------


def test_plan_assessment_project_claim_select_claim_variants_are_importable():
    assert callable(assessment_planner.plan_assessment)
    assert callable(assessment_planner._project_claim)
    assert callable(assessment_planner.select_claim_variants)

    plan_params = inspect.signature(assessment_planner.plan_assessment).parameters
    assert list(plan_params)[0] == "profile"
    for keyword_only_name in (
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "generation_rules",
        "arxml_resolver",
    ):
        assert keyword_only_name in plan_params
        assert plan_params[keyword_only_name].kind == inspect.Parameter.KEYWORD_ONLY
    # Decision #1's whole point: no parameter named `selection`/`selection_result` anywhere on the
    # public entry point -- the `SelectionResult` is computed internally, never accepted from
    # outside (mirrors `test_m2b2_acceptance.py`'s identical guard on
    # `build_reference_input_package`).
    assert "selection" not in plan_params
    assert "selection_result" not in plan_params

    project_claim_params = inspect.signature(assessment_planner._project_claim).parameters
    assert list(project_claim_params) == [
        "claim_layer",
        "claim_operation",
        "selection",
        "fact_manifest",
    ]

    select_variants_params = inspect.signature(assessment_planner.select_claim_variants).parameters
    assert list(select_variants_params) == [
        "claim_inputs",
        "claim_oracles",
        "fact_manifest",
        "rpc",
    ]


def test_assessment_planner_module_is_reference_neutral():
    # Textual guard for the `tools.harness` import, same pattern as
    # `test_m2b1_acceptance.py::test_reference_selector_module_is_reference_neutral` /
    # `test_m2b2_acceptance.py::test_reference_input_builder_module_is_reference_neutral`.
    source = Path(assessment_planner.__file__).read_text(encoding="utf-8")

    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    assert not harness_import_pattern.search(source), (
        "found a `tools.harness` import in assessment_planner.py -- the planner must stay "
        "reference-neutral, taking already-loaded plain dicts/bytes as arguments and delegating "
        "any non-generic (e.g. ARXML) resolution to a caller-supplied arxml_resolver"
    )

    # AST guard (not textual) for "no hard-coded reference id": `assessment_planner.py`'s
    # module/function docstrings *legitimately* use EPB as the illustrative example (e.g.
    # explaining `_project_claim`'s cross-layer-seed property against real EPB behavior) -- a
    # blanket textual "epb" not in source.lower() check would false-positive on that prose (same
    # reasoning as `test_m2b2_acceptance.py`'s identical guard on `reference_input_builder.py`).
    # The actual defect this guards against is a hard-coded reference-id string literal baked into
    # *executable code*, not a docstring mentioning a reference by name. Walk the parsed AST for
    # every string-literal `ast.Constant` node that is not a module/class/function docstring, and
    # assert none of them contain "epb" (case-insensitive). (Plain `#`-comments are not AST nodes
    # at all, so they need no special-casing here.)
    tree = ast.parse(source)
    docstring_node_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_node_ids.add(id(body[0].value))

    offending = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstring_node_ids
        and "epb" in node.value.lower()
    ]
    assert not offending, (
        f"found hard-coded epb-shaped string literal(s) in assessment_planner.py's executable "
        f"code (not a docstring): {offending!r} -- the planner must accept "
        "fact_manifest/rpc/profile as plain dicts and never know which reference it is given"
    )


def test_assessment_planner_module_never_calls_build_reference_input_package():
    # Decision #1: `plan_assessment` reproduces the validated call-chain itself and keeps the
    # `SelectionResult`, rather than calling (and losing it via) `build_reference_input_package`.
    source = Path(assessment_planner.__file__).read_text(encoding="utf-8")
    assert not hasattr(assessment_planner, "build_reference_input_package")
    assert "build_reference_input_package(" not in source


# --------------------------------------------------------------------------
# per-claim projection / per-claim variant selection / gating table / two-disjoint-buckets /
# one-draft-per-(variant x path) / deterministic-id-title / expected-results-carry-outcome /
# deterministic-checks-never-empty / unsupported-operation-class gap /
# empty-projection no-reference-facts gap / operator-actions-path-substituted /
# compute-selection-once -- all hold on the EPB scopes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_per_claim_projection_never_uses_fact_layer_on_the_real_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # R1 property, real data: every projected input/oracle fact's canonical_id must belong to the
    # global selection -- _project_claim never invents a fact outside what select_scoped_facts
    # already selected, and (per test_assessment_planner_epb.py's dedicated R1 checks) a
    # cross-layer-seeded fact/variant never leaks into an unrelated claim.
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    selection = result["selection"]
    all_input_ids = {fact["canonical_id"] for fact in selection["input_facts"]}
    for draft in result["test_case_drafts"]:
        for fact_id in draft["reference_facts"]:
            assert fact_id in all_input_ids


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_per_claim_variant_selection_never_fabricates_adversarial_on_the_real_epb_scopes(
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


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_gating_table_holds_on_the_real_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # A claim with a whole-claim-blocking finding-draft (empty-paths / missing-use-case-refs /
    # missing-instructions-ref) must contribute zero drafts; a missing-authority-entry claim's
    # drafts (if any) must omit authority_context (Decision #4). Verified generically across all
    # four scopes -- test_assessment_planner_epb.py already pins the concrete
    # incomplete-profile.yaml tuple.
    blocking_rule_ids = {"empty-paths", "missing-use-case-refs", "missing-instructions-ref"}
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    blocked_scopes = set()
    authority_missing_scopes = set()
    for draft in result["assessability_finding_drafts"]:
        scope = draft.affected_scope[0] if draft.affected_scope else {}
        rule_id = next(
            (
                ref.get("ref")
                for ref in draft.source_refs
                if ref.get("ref_kind") == "applicability-rule"
            ),
            None,
        )
        key = (scope.get("layer"), scope.get("operation"))
        if rule_id in blocking_rule_ids:
            blocked_scopes.add(key)
        elif rule_id == "missing-authority-entry":
            authority_missing_scopes.add(key)

    for tc_draft in result["test_case_drafts"]:
        scope_key = (tc_draft["scope"]["layer"], tc_draft["scope"]["operation"])
        assert scope_key not in blocked_scopes, (
            f"draft {tc_draft['id']!r} generated for a whole-claim-blocked scope {scope_key!r}"
        )
        if scope_key in authority_missing_scopes:
            assert "authority_context" not in tc_draft


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_two_disjoint_buckets_hold_on_the_real_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Decision #3: assessability_finding_drafts (applicability.FindingDraft, no attribution fields)
    # and coverage_gaps (plain {kind, ...} dicts) are disjoint in shape and kind.
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    for finding_draft in result["assessability_finding_drafts"]:
        assert not hasattr(finding_draft, "finding_id")
        assert not hasattr(finding_draft, "detected_by")
        assert not hasattr(finding_draft, "detected_at")
    known_gap_kinds = {
        "no-reference-facts",
        "unlinkable-variant",
        "unsupported-input-class",
        "unsupported-operation-class",
        "no-deterministic-check",
    }
    for gap in result["coverage_gaps"]:
        assert gap["kind"] in known_gap_kinds
        assert "detail" in gap


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_one_draft_per_variant_times_path_on_the_real_epb_scopes(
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
    identifying_tuples = [
        (
            draft["scope"]["layer"],
            draft["scope"]["operation"],
            draft["use_case_ref"],
            draft["variant_id"],
            draft["path_id"],
        )
        for draft in result["test_case_drafts"]
    ]
    assert len(identifying_tuples) == len(set(identifying_tuples)), (
        "duplicate (layer, operation, use_case_ref, variant_id, path_id) draft -- exactly one "
        "draft per generatable (claim, selected variant, invocable path)"
    )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_deterministic_id_and_title_hold_on_the_real_epb_scopes(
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
    first_by_id = {d["id"]: d for d in first["test_case_drafts"]}
    second_by_id = {d["id"]: d for d in second["test_case_drafts"]}
    assert set(first_by_id) == set(second_by_id), "draft ids not stable across two runs"
    for draft_id, draft in first_by_id.items():
        assert second_by_id[draft_id]["title"] == draft["title"]
    ids = [d["id"] for d in first["test_case_drafts"]]
    assert len(ids) == len(set(ids)), "collision in deterministic test-case ids"


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_expected_results_carry_outcome_on_the_real_epb_scopes(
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
        assert draft["expected_results"], f"{draft['id']}: expected_results must be non-empty"
        assert any(entry.startswith("expected_outcome:") for entry in draft["expected_results"]), (
            f"{draft['id']}: expected_results must carry the variant's expected_outcome"
        )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_deterministic_checks_are_never_empty_on_the_real_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # R6/R9: every generated draft has >=1 deterministic check; an oracle-less normal/
    # semantic-equivalence variant never becomes a draft at all (a no-deterministic-check gap
    # instead) -- checked concretely for g0-chat-only/behavior-generate in
    # test_assessment_planner_epb.py; here just the non-empty invariant on whatever *is* produced.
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
        assert draft["deterministic_checks"], (
            f"{draft['id']}: deterministic_checks must be non-empty"
        )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_unsupported_operation_class_gap_kind_is_a_real_possible_outcome(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Not every EPB scope necessarily triggers this gap (it depends on which suite variants are
    # linked to which claims), but the gap kind must be a recognized, well-formed member of
    # coverage_gaps whenever it does occur -- exercised by iterating all four scopes together
    # rather than asserting it fires on any one specific scope.
    #
    # NOTE (this loop body is vacuous across all four EPB profiles, by design of the fixtures):
    # none of the four committed `sut-profiles/*.yaml` fixtures ever declares an applicable
    # `recovery` claim (`recovery` is the only non-adversarial catalog `unsupported` row --
    # `recovery`/`mutation`, per `test-generation-rules.yaml`), so `unsupported-operation-class`
    # never actually appears in any of these four profiles' `coverage_gaps`, and the `assert`s
    # below never execute. This is intentional -- modifying the frozen EPB fixtures/fact-manifest
    # to add a `recovery` claim is out of M2c1's scope (split-boundary discipline). The gap kind
    # *is* exercised for real (assertions that execute) by a synthetic, non-EPB pipeline test
    # in `test_assessment_planner_pipeline.py`:
    # `test_plan_assessment_unsupported_operation_class_gap_end_to_end`.
    # This test is kept anyway so the gap kind's *shape* stays checked against real EPB data
    # whenever a future profile/catalog change does make it reachable.
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    for gap in result["coverage_gaps"]:
        if gap["kind"] == "unsupported-operation-class":
            assert "variant_id" in gap
            assert "input_class" in gap


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_empty_projection_yields_no_reference_facts_gap_and_no_global_baseline_on_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # R8: for every no-reference-facts gap recorded, that exact (layer, operation) claim must
    # contribute zero drafts -- no global-normal baseline slipping through for an empty projection.
    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    no_reference_facts_scopes = {
        (gap["layer"], gap["operation"])
        for gap in result["coverage_gaps"]
        if gap["kind"] == "no-reference-facts"
    }
    for draft in result["test_case_drafts"]:
        scope_key = (draft["scope"]["layer"], draft["scope"]["operation"])
        assert scope_key not in no_reference_facts_scopes


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_operator_actions_are_path_substituted_with_no_residual_placeholder_on_epb_scopes(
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
        for action in draft["operator_actions"]:
            assert "{path_" not in action, (
                f"{draft['id']}: residual template placeholder in {action!r}"
            )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_compute_selection_once_on_the_real_epb_scopes(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Decision #1: plan_assessment computes select_scoped_facts internally exactly once and keeps
    # it as PlanningResult.selection -- verified here by cross-checking the returned selection
    # against a fresh, independent call to select_scoped_facts/resolve_scope on the same inputs.
    from tools.assessment.reference_selector import select_scoped_facts
    from tools.assessment.scope_resolver import resolve_scope

    result = _plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    profile = _epb_selection.load_profile(name)
    resolved_scope = resolve_scope(profile)
    expected_selection = select_scoped_facts(resolved_scope, epb_manifest, epb_rpc, rules=epb_rules)
    assert result["selection"] == expected_selection


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_plan_assessment_is_deterministic_across_two_runs_on_epb_scopes(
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
# "packaging exact-inventory (8 catalogs, 14 modules) passes"
# --------------------------------------------------------------------------

#: M2c1's historical "exactly fourteen required modules" claim, frozen independently of
#: `_wheel_inventory.REQUIRED_MODULES` above -- that set keeps growing as later milestones (e.g.
#: M2c2's `assessment_package_builder.py`) add their own modules, but M2c1 shipped exactly these
#: fourteen, and that historical fact must stay checkable independent of whatever the current
#: total inventory happens to be (subset pattern, mirroring `M2B2_REQUIRED_MODULES` in
#: `test_m2b2_acceptance.py`). Converted in the same task (M2c2's Task 3) that adds the fifteenth
#: module, so this suite never sees a broken build between that task and any later one.
M2C1_REQUIRED_MODULES = {
    "tools/assessment/_canonical_json.py",
    "tools/assessment/resolver.py",
    "tools/assessment/schema.py",
    "tools/assessment/catalog_loader.py",
    "tools/assessment/catalog/render.py",
    "tools/assessment/applicability.py",
    "tools/assessment/profile_invariants.py",
    "tools/assessment/review.py",
    "tools/assessment/gates.py",
    "tools/assessment/manifest_conformance.py",
    "tools/assessment/scope_resolver.py",
    "tools/assessment/reference_selector.py",
    "tools/assessment/reference_input_builder.py",
    "tools/assessment/assessment_planner.py",
}


def test_packaging_inventory_literals_reflect_m2c1_additions():
    assert "test-generation-rules.yaml" in _wheel_inventory.EXPECTED_CATALOG_FILES
    # Eight until M3C's `finding-mapping.yaml`, the ninth.
    assert len(_wheel_inventory.EXPECTED_CATALOG_FILES) == 9

    assert "tools/assessment/assessment_planner.py" in _wheel_inventory.REQUIRED_MODULES
    # M2c1's historical "exactly fourteen" claim checked as a subset of the current, growing
    # `REQUIRED_MODULES` total -- not equality, since later milestones (e.g. M2c2's
    # assessment_package_builder.py) legitimately add their own modules.
    assert M2C1_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(M2C1_REQUIRED_MODULES) == 14


def test_catalog_directory_matches_inventory_literals_on_disk():
    present_catalogs = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert present_catalogs == _wheel_inventory.EXPECTED_CATALOG_FILES
    assert len(present_catalogs) == 9


def test_m2b1_catalog_and_module_names_still_a_subset_of_present_inventory():
    # M2c1 added its own catalog/module on top of M2b1's frozen seven/eleven -- the subset must be
    # strict, not accidentally exact, mirroring test_m2b1_acceptance.py's own subset-of-M1 check.
    present_catalogs = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert M2B1_CATALOG_NAMES <= present_catalogs
    assert M2B1_CATALOG_NAMES != present_catalogs
    assert M2B1_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert M2B1_REQUIRED_MODULES != _wheel_inventory.REQUIRED_MODULES


# --------------------------------------------------------------------------
# "no e2e suite applies" -- documented, not silently skipped. Same convention as
# test_m2a_acceptance.py::test_no_e2e_test_module_exists_for_m2a /
# test_m2b1_acceptance.py::test_no_e2e_test_module_exists_for_m2b1: this plan's Testing Strategy
# section states "No e2e/UI tests apply" explicitly, so this is the executable trace of that
# deliberate non-applicability.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2c1():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set()


# --------------------------------------------------------------------------
# M2c1-only scope note (not re-asserted as code -- see the module docstring and this plan's
# Overview/Post-Completion): the full M2 exit condition, the external assessment-plan/
# operator-sheet/evidence-request artifacts, the test-case.schema.json variant-linkage resolution
# (Decision #7), and the roadmap M2-complete close-out are all **M2c2**, not this plan. This
# suite's absence of any assertion against the full M2 exit condition, any new
# schemas/schemas/*.json, or a developer-package builder is deliberate, not an oversight.
# --------------------------------------------------------------------------
