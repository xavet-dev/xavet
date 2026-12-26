"""M2c2 acceptance suite.

Restates this plan's own deliverables list (Overview) as executable assertions, one section per
deliverable, mirroring `test_m2c1_acceptance.py`'s shape: this module is deliberately specific to
what **M2c2** (the external artifact contract, the developer-package binding, the semantic-integrity
checker, the primary `build_assessment_package_from_profile` entry point, and the three renderer
projections) commits to right now -- the public surface and reference-neutrality of
`assessment_package_builder.py` and `assessment_plan_integrity.py`, the "no id-string-parsing for
semantics" discipline, the "no `PlanningResult` parameter on the primary entry point" property, and
the packaging exact-inventory (12 schemas, 15 modules, 25 fixtures, 8 catalogs unchanged) checks.

**M2c2-only.** This suite does *not* restate the full M2 roadmap exit condition ("M2 -- Scope and
test-plan generator") -- that is `test_m2_exit_conditions.py`, a separate module mirroring
`test_m1_exit_conditions.py`'s own split from `test_m1_acceptance.py` (Task 13, same task, different
module, per this plan's own Testing Strategy).
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

import pytest

from tools.assessment import applicability, assessment_plan_integrity
from tools.assessment import assessment_package_builder as apb
from tools.assessment.tests import _wheel_inventory

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent

#: The four functions that comprise M2c2's public build pipeline (Decision #4): the primary entry
#: point plus the three lower-level, still-exported APIs.
_PUBLIC_BUILD_FUNCTIONS = (
    apb.build_developer_package,
    apb.build_assessment_plan,
    apb.build_assessment_package,
    apb.build_assessment_package_from_profile,
)

#: The one semantic-integrity checker and the three unschema'd deterministic projections
#: (Overview point 1) -- also public.
_PUBLIC_UTILITY_FUNCTIONS = (
    assessment_plan_integrity.validate_assessment_plan_integrity,
    apb.render_operator_test_sheet,
    apb.render_control_point_list,
    apb.render_evidence_request,
)

#: The builder and the integrity checks split out of it. The source scans below cover both.
_BUILDER_MODULES = (apb, assessment_plan_integrity)


# --------------------------------------------------------------------------
# "every new function importable/documented"
# --------------------------------------------------------------------------


def test_all_public_build_and_utility_functions_are_importable_and_callable():
    for fn in _PUBLIC_BUILD_FUNCTIONS + _PUBLIC_UTILITY_FUNCTIONS:
        assert callable(fn), fn


def test_all_public_build_and_utility_functions_have_a_docstring():
    for fn in _PUBLIC_BUILD_FUNCTIONS + _PUBLIC_UTILITY_FUNCTIONS:
        assert fn.__doc__ and fn.__doc__.strip(), f"{fn.__qualname__} has no docstring"


def test_finding_draft_key_is_importable_and_documented():
    assert callable(applicability.finding_draft_key)
    assert applicability.finding_draft_key.__doc__ and (
        applicability.finding_draft_key.__doc__.strip()
    )


def test_assessment_package_build_error_is_importable():
    assert issubclass(apb.AssessmentPackageBuildError, ValueError)


# --------------------------------------------------------------------------
# "build_assessment_package_from_profile's signature has no PlanningResult parameter (re-asserted
# here at the acceptance level, not just task 8's unit test)"
# --------------------------------------------------------------------------


def test_build_assessment_package_from_profile_signature_has_no_planning_result_parameter():
    params = inspect.signature(apb.build_assessment_package_from_profile).parameters
    assert "planning_result" not in params
    assert "selection" not in params
    assert "selection_result" not in params
    assert list(params)[0] == "profile"
    for keyword_only_name in (
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "generation_rules",
        "arxml_resolver",
        "finding_attribution",
    ):
        assert keyword_only_name in params
        assert params[keyword_only_name].kind == inspect.Parameter.KEYWORD_ONLY


def test_lower_level_functions_do_take_a_planning_result_parameter():
    # The inverse property, stated explicitly: the three lower-level APIs (Decision #4) *do*
    # accept an already-computed `PlanningResult` as their first positional parameter -- only the
    # primary entry point removes that seam.
    for fn in (
        apb.build_developer_package,
        apb.build_assessment_plan,
        apb.build_assessment_package,
    ):
        params = inspect.signature(fn).parameters
        assert list(params)[0] == "planning_result"


# --------------------------------------------------------------------------
# "reference-neutral (grep/AST guard: no tools.harness import, no hard-coded reference id, no
# id-string-parsing for variant_ref/path_ref/use_case_ref semantics)"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("module", _BUILDER_MODULES, ids=lambda module: module.__name__)
def test_assessment_package_builder_module_is_reference_neutral(module):
    # Textual guard for the `tools.harness` import, same pattern as
    # `test_m2c1_acceptance.py::test_assessment_planner_module_is_reference_neutral` /
    # `test_m2b2_acceptance.py::test_reference_input_builder_module_is_reference_neutral`.
    source = Path(module.__file__).read_text(encoding="utf-8")

    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    assert not harness_import_pattern.search(source), (
        f"found a `tools.harness` import in {module.__name__} -- the builder must stay "
        "reference-neutral, taking already-loaded plain dicts/bytes as arguments and delegating "
        "any non-generic (e.g. ARXML) resolution to a caller-supplied arxml_resolver"
    )

    # AST guard (not textual) for "no hard-coded reference id": module/function docstrings
    # legitimately use EPB as the illustrative example (see the module's own Task-by-task
    # docstring history) -- a blanket textual "epb" not in source.lower() check would
    # false-positive on that prose. Walk the parsed AST for every string-literal `ast.Constant`
    # node that is not a module/class/function docstring, and assert none of them contain "epb"
    # (case-insensitive).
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
        f"found hard-coded epb-shaped string literal(s) in {module.__name__}'s "
        f"executable code (not a docstring): {offending!r} -- the builder must accept "
        "fact_manifest/rpc/profile as plain dicts and never know which reference it is given"
    )


@pytest.mark.parametrize("module", _BUILDER_MODULES, ids=lambda module: module.__name__)
def test_assessment_package_builder_never_parses_ids_for_variant_ref_path_ref_use_case_ref_semantics(
    module,
):
    # "No parsing IDs for semantics": `variant_ref`/`path_ref` must always be read directly off
    # already-structured dict fields (`_external_test_case`/`_external_coverage_gap` rename
    # `variant_id`/`path_id` -> `variant_ref`/`path_ref` verbatim), never recovered by
    # splitting/regex-matching a test-case or gap `id`/slug string. This module needs no
    # string-parsing machinery at all to do that renaming, so its complete absence is the guard: no
    # `str.split`/`str.rsplit`/`str.partition` call anywhere, and no `re` module usage.
    source = Path(module.__file__).read_text(encoding="utf-8")
    for banned in (".split(", ".rsplit(", ".partition(", ".rpartition("):
        assert banned not in source, (
            f"found {banned!r} in {module.__name__} -- variant_ref/path_ref/"
            "use_case_ref must be read directly off dict fields, never parsed out of an id/slug "
            "string"
        )
    assert not re.search(r"^\s*import\s+re\b", source, re.MULTILINE)
    assert not re.search(r"^\s*from\s+re\s+import\b", source, re.MULTILINE)


# --------------------------------------------------------------------------
# "packaging exact-inventory (12 schemas, 15 modules, 25 fixtures, 8 catalogs unchanged) passes"
# --------------------------------------------------------------------------


#: M2c2's historical "exactly twelve schemas" claim, frozen independently of
#: `_wheel_inventory.EXPECTED_SCHEMA_FILES`: M2Da's workspace/audit/review/freeze schemas grow that
#: set past twelve, but M2c2 shipped exactly these twelve, and that historical fact must stay
#: checkable independent of whatever the current total inventory happens to be (subset pattern,
#: mirroring `M2B2_REQUIRED_MODULES` in `test_m2b2_acceptance.py` and `M2C1_REQUIRED_MODULES` in
#: `test_m2c1_acceptance.py`).
M2C2_EXPECTED_SCHEMA_FILES = {
    "assessment-plan.schema.json",
    "evidence-reference.schema.json",
    "finding.schema.json",
    "gate-observation.schema.json",
    "operator-checkpoint.schema.json",
    "participant.schema.json",
    "reference-fact-manifest.schema.json",
    "reference-input-manifest.schema.json",
    "reference-input-payload.schema.json",
    "reference-project-contract.schema.json",
    "sut-profile.schema.json",
    "test-case.schema.json",
}


#: M2c2's historical "exactly fifteen required modules" claim, frozen independently of
#: `_wheel_inventory.REQUIRED_MODULES` -- that set keeps growing as later milestones (M2Da's
#: `tools/assessment/workbench/*.py`) add their own modules, but M2c2 shipped exactly these
#: fifteen, and that historical fact must stay checkable independent of whatever the current total
#: inventory happens to be (the same subset pattern as :data:`M2C2_EXPECTED_SCHEMA_FILES` above).
M2C2_REQUIRED_MODULES = {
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
    "tools/assessment/assessment_package_builder.py",
}


def test_packaging_inventory_literals_reflect_m2c2_additions():
    assert "assessment-plan.schema.json" in _wheel_inventory.EXPECTED_SCHEMA_FILES
    # M2c2's historical "exactly twelve" claim checked as a subset of the current, growing
    # `EXPECTED_SCHEMA_FILES` total -- not equality, since later milestones (M2Da's workspace,
    # audit-event, review-record and freeze-record schemas) legitimately add their own.
    assert M2C2_EXPECTED_SCHEMA_FILES <= _wheel_inventory.EXPECTED_SCHEMA_FILES
    assert len(M2C2_EXPECTED_SCHEMA_FILES) == 12

    assert "tools/assessment/assessment_package_builder.py" in _wheel_inventory.REQUIRED_MODULES
    # M2c2's historical "exactly fifteen" claim checked as a subset of the current, growing
    # `REQUIRED_MODULES` total -- not equality, since later milestones (M2Da's workbench
    # application-service modules) legitimately add their own.
    assert M2C2_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(M2C2_REQUIRED_MODULES) == 15

    for name in (
        "architecture-only",
        "g0-chat-only",
        "incomplete-profile",
        "requirements-through-code",
    ):
        assert f"fixtures/assessment-plan/{name}.yaml" in _wheel_inventory.EXPECTED_FIXTURE_FILES
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) == 25

    # "8 catalogs unchanged" (Overview / Key design decision 7: "No new catalog") -- M2c2 adds no
    # catalog at all, so this count is M2c1's 8 plus the one later
    # addition, M3C's `finding-mapping.yaml`.
    assert len(_wheel_inventory.EXPECTED_CATALOG_FILES) == 9


def test_schema_directory_matches_inventory_literals_on_disk():
    present_schemas = {p.name for p in (ASSESSMENT_DIR / "schemas").glob("*.json")}
    # Exact equality stays, over the *union* of the current inventory literals and the declared arxml
    # delta (M3B-1a task 4): this is a drift guard against what is declared, not a milestone-specific
    # count, and an undeclared schema file still fails it. M2c2's own historical twelve keep their
    # subset assertion below.
    assert present_schemas == (
        _wheel_inventory.EXPECTED_SCHEMA_FILES
        | _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        | _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    )
    assert _wheel_inventory.EXPECTED_SCHEMA_FILES <= present_schemas
    assert M2C2_EXPECTED_SCHEMA_FILES <= present_schemas


def test_fixture_directory_matches_inventory_literals_on_disk():
    present_fixtures = {
        str(p.relative_to(ASSESSMENT_DIR)).replace("\\", "/")
        for p in (ASSESSMENT_DIR / "fixtures").rglob("*.yaml")
    }
    # "The current inventory literal, plus exactly the declared arxml delta" (M3B-1a task 5, the
    # first task to add a *YAML* fixture under this shared directory), filtered to the extension
    # this scan reads. Exact equality against the union stays: this is a drift guard against what is
    # declared, not a milestone-specific count, and an undeclared fixture still fails it. M2c2's own
    # historical twenty-five keeps its claim below, now stated as a subset.
    assert present_fixtures == (
        _wheel_inventory.EXPECTED_FIXTURE_FILES
        | _wheel_inventory.expected_arxml_fixtures_matching(".yaml")
    )
    assert _wheel_inventory.EXPECTED_FIXTURE_FILES <= present_fixtures
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) == 25


# --------------------------------------------------------------------------
# "no e2e suite applies" -- documented, not silently skipped. Same convention as
# test_m2c1_acceptance.py::test_no_e2e_test_module_exists_for_m2c1.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2c2():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set()


# --------------------------------------------------------------------------
# The two carried-forward, non-blocking caveats (Overview) remain correctly documented and
# untouched by M2c2: `unsupported-input-class` reachability and the empty-mutation-variant
# reference-data fix. Neither is a bug this plan fixes; both stay out of scope. No executable
# assertion applies (there is nothing to run) -- their continued correctness is verified by
# inspection during Task 13, per this plan's own checklist.
# --------------------------------------------------------------------------
