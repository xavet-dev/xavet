"""M2b2 acceptance suite.

Restates this plan's own deliverables list (Overview) as executable
assertions, one section per deliverable, mirroring `test_m2a_acceptance.py`'s
and `test_m2b1_acceptance.py`'s shape: this module is deliberately specific
to what **M2b2** (the developer-facing, schema'd reference-input package +
manifest that consumes M2b1's `SelectionResult`) commits to right now -- the
two new schemas (`reference-input-payload.schema.json`,
`reference-input-manifest.schema.json`), `reference_input_builder.py`'s
public surface (`build_reference_input_package`, `materialize_payload`,
`build_reference_input_manifest`) and its reference-neutrality, the atomic
pipeline's "`SelectionResult` never an external parameter" property, the
fail-closed/provenance-bound/no-leak/drift properties across the four real
EPB SUT-profile scopes, the base-manifest-carries-no-suite-variant-data
boundary note (Decision #9), and the packaging exact-inventory (11 schemas,
21 fixtures) + required-module (13 modules) checks.

**M2b2-only.** This suite does *not* assert the full M2 roadmap exit
condition ("M2 -- Scope and test-plan generator") -- M2 completes only after **M2c**
(test-plan/test-sheet generation), which does not exist yet (see this plan's Overview/
Post-Completion).
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

import pytest

from tools.assessment import reference_input_builder as rib
from tools.assessment import resolver, schema
from tools.assessment.tests import _epb_selection, _wheel_inventory
from tools.assessment.tests._epb_reference_input import build_package, serialize_fixture
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = ASSESSMENT_DIR / "schemas"
FIXTURES_DIR = ASSESSMENT_DIR / "fixtures"
REFERENCE_INPUT_FIXTURES_DIR = FIXTURES_DIR / "reference-input"

PAYLOAD_SCHEMA_ID = "tag:tarandevich.org,2026:xavet:assessment:reference-input-payload:v1"
MANIFEST_SCHEMA_ID = "tag:tarandevich.org,2026:xavet:assessment:reference-input-manifest:v1"


# --------------------------------------------------------------------------
# "two new normative schemas ... auto-registered in the offline resolver,
# unevaluatedProperties: false"
# --------------------------------------------------------------------------


def test_both_schema_files_exist_and_declare_the_documented_id():
    payload_doc = schema.load_schema("reference-input-payload")
    assert payload_doc["$id"] == PAYLOAD_SCHEMA_ID
    assert payload_doc["unevaluatedProperties"] is False

    manifest_doc = schema.load_schema("reference-input-manifest")
    assert manifest_doc["$id"] == MANIFEST_SCHEMA_ID
    assert manifest_doc["unevaluatedProperties"] is False


def test_both_schemas_are_auto_registered_in_the_offline_resolver():
    registered_ids = set(iter(resolver.build_registry()))
    assert PAYLOAD_SCHEMA_ID in registered_ids
    assert MANIFEST_SCHEMA_ID in registered_ids


def test_manifest_schema_permits_no_held_back_oracle_facts_or_blocking_issues_property():
    # Decision #3/Problem #1: oracle facts and blocking issues never reach the manifest --
    # `unevaluatedProperties: false` on the manifest's top level means an instance carrying either
    # key is rejected outright.
    manifest_doc = schema.load_schema("reference-input-manifest")
    assert "held_back_oracle_facts" not in manifest_doc["required"]
    assert "held_back_oracle_facts" not in manifest_doc["properties"]
    assert "blocking_issues" not in manifest_doc["required"]
    assert "blocking_issues" not in manifest_doc["properties"]


# --------------------------------------------------------------------------
# "build_reference_input_package (public pipeline), materialize_payload, and
# build_reference_input_manifest importable with documented signatures and
# reference-neutral (grep/AST guard: no tools.harness import, no hard-coded
# reference id)"
# --------------------------------------------------------------------------


def test_build_reference_input_package_importable_with_the_documented_signature():
    params = inspect.signature(rib.build_reference_input_package).parameters
    assert list(params) == [
        "profile",
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "arxml_resolver",
    ]
    assert params["profile"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    for keyword_only_name in (
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "arxml_resolver",
    ):
        assert params[keyword_only_name].kind == inspect.Parameter.KEYWORD_ONLY
    assert params["arxml_resolver"].default is None
    # The atomic pipeline's whole point (Decision #2/Problem #2): no parameter named
    # `selection`/`selection_result` exists anywhere on the public entry point -- the
    # `SelectionResult` is computed internally, never accepted from outside.
    assert "selection" not in params
    assert "selection_result" not in params


def test_materialize_payload_importable_with_the_documented_signature():
    params = inspect.signature(rib.materialize_payload).parameters
    assert list(params) == ["selection", "source_docs", "reference_id", "version", "arxml_resolver"]
    assert params["selection"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert params["source_docs"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    for keyword_only_name in ("reference_id", "version", "arxml_resolver"):
        assert params[keyword_only_name].kind == inspect.Parameter.KEYWORD_ONLY
    assert params["arxml_resolver"].default is None


def test_build_reference_input_manifest_importable_with_the_documented_signature():
    params = inspect.signature(rib.build_reference_input_manifest).parameters
    assert list(params) == [
        "selection",
        "profile_id",
        "reference_id",
        "version",
        "rpc",
        "source_manifest",
        "source_manifest_bytes",
        "payload",
    ]
    assert params["selection"].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
    for keyword_only_name in (
        "profile_id",
        "reference_id",
        "version",
        "rpc",
        "source_manifest",
        "source_manifest_bytes",
        "payload",
    ):
        assert params[keyword_only_name].kind == inspect.Parameter.KEYWORD_ONLY


def test_reference_input_builder_module_is_reference_neutral():
    # Textual regression guard for the `tools.harness` import, same pattern as
    # `test_m2b1_acceptance.py::test_reference_selector_module_is_reference_neutral`
    # (itself following `test_m2a_acceptance.py`'s
    # `test_gate_scope_basis_reads_from_catalog_not_a_hardcoded_module_level_set`).
    source = Path(rib.__file__).read_text(encoding="utf-8")

    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    assert not harness_import_pattern.search(source), (
        "found a `tools.harness` import in reference_input_builder.py -- the builder must stay "
        "reference-neutral, taking already-loaded plain dicts/bytes as arguments and delegating "
        "any non-generic (e.g. ARXML) selector resolution to a caller-supplied arxml_resolver "
        "(Decision #5 of the M2b2 plan)"
    )

    # AST guard (not textual) for "no hard-coded reference id": unlike `reference_selector.py`
    # (which mentions no reference by name at all, so `test_m2b1_acceptance.py` can use a blanket
    # textual "epb" not in source.lower() check), `reference_input_builder.py`'s module/function
    # docstrings *legitimately* use EPB as the illustrative example when explaining the
    # caller-supplied `arxml_resolver` pattern -- a blanket textual search would false-positive on
    # that prose. The actual defect this guards against is a hard-coded reference-id string
    # literal baked into *executable code* (e.g. a comparison or default reading
    # `reference_id == "epb"`), not a docstring mentioning a reference by name. Walk the parsed
    # AST for every string-literal `ast.Constant` node that is not a module/class/function
    # docstring, and assert none of them contain "epb" (case-insensitive).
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
        f"found hard-coded epb-shaped string literal(s) in reference_input_builder.py's "
        f"executable code (not a docstring): {offending!r} -- the builder must accept "
        "fact_manifest/rpc/profile as plain dicts and never know which reference it is given"
    )


# --------------------------------------------------------------------------
# "the atomic pipeline computes the selection internally (no external
# SelectionResult parameter)" -- behavioral confirmation on top of the
# signature check above: changing `rules` changes the produced package, and
# there is no code path that lets a caller inject a pre-built
# SelectionResult.
# --------------------------------------------------------------------------


def test_changing_the_rules_argument_changes_the_produced_manifest(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # architecture-only claims exactly (architecture, create) + (architecture, edit) (verified
    # directly against `expected-scope/architecture-only.yaml`). `select_scoped_facts` requires a
    # rules entry for every *claimed* pair (the catalog need not be 77-complete over pairs the
    # scope never claims), so an emptied *whole* rules list would raise KeyError rather than
    # demonstrate anything -- instead, mutate only the two claimed rules (clearing their
    # `seed_selectors` to match nothing), leaving the other 75 entries untouched.
    profile = _epb_selection.load_profile("architecture-only")
    manifest_default, _payload_default = rib.build_reference_input_package(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
    )

    mutated_claims = (
        {"layer": "architecture", "operation": "create"},
        {"layer": "architecture", "operation": "edit"},
    )
    mutated_rules = {
        "catalog": dict(epb_rules["catalog"]),
        "rules": [
            {**rule, "seed_selectors": []} if rule["claim"] in mutated_claims else rule
            for rule in epb_rules["rules"]
        ],
    }
    manifest_mutated, _payload_mutated = rib.build_reference_input_package(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=mutated_rules,
        arxml_resolver=epb_arxml_resolver,
    )

    assert manifest_default["selected_facts"] != manifest_mutated["selected_facts"]
    default_ids = {fact["canonical_id"] for fact in manifest_default["selected_facts"]}
    mutated_ids = {fact["canonical_id"] for fact in manifest_mutated["selected_facts"]}
    assert mutated_ids < default_ids


def test_no_public_pipeline_parameter_accepts_a_pre_built_selection_result():
    # Restates the signature guard above as an explicit deliverable-shaped assertion: every
    # parameter name on the public entry point is one of the plan's fixed external-contract
    # inputs (profile/fact_manifest/rpc/source_manifest_bytes/source_docs/rules/arxml_resolver) --
    # none of them is, or could be mistaken for, a `SelectionResult`.
    params = set(inspect.signature(rib.build_reference_input_package).parameters)
    assert params == {
        "profile",
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "arxml_resolver",
    }


# --------------------------------------------------------------------------
# "the fail-closed + provenance-bound + no-leak + drift properties hold on
# all four EPB scopes"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_fail_closed_zero_blocking_issues_and_both_artifacts_schema_valid(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # Fail-closed (Problem #1): the well-formed, committed EPB reference produces zero
    # blocking_issues for any of the four claimed scopes -- if it didn't, build_reference_input_
    # package would have raised ReferenceInputBuildError instead of returning.
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    manifest_result = schema.validate_data(
        manifest, "reference-input-manifest", source_label=f"<{name} manifest>"
    )
    assert manifest_result.ok, manifest_result.format_report()
    payload_result = schema.validate_data(
        payload, "reference-input-payload", source_label=f"<{name} payload>"
    )
    assert payload_result.ok, payload_result.format_report()


def test_fail_closed_refuses_to_build_on_a_non_conformant_rpc_manifest_pair(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # A mismatched source_manifest_bytes (tampered/stale relative to the RPC's declared
    # content_hash) must fail manifest_conformance.check inside the pipeline, before any
    # selection/materialization/build step runs -- the pipeline's own fail-closed call chain
    # (Technical Details steps 1-4), exercised here at the acceptance-suite level.
    profile = _epb_selection.load_profile("architecture-only")
    tampered_bytes = epb_manifest_bytes + b"\n# tampered\n"
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=epb_manifest,
            rpc=epb_rpc,
            source_manifest_bytes=tampered_bytes,
            source_docs=epb_source_docs,
            rules=epb_rules,
            arxml_resolver=epb_arxml_resolver,
        )


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_provenance_bound_scope_ref_and_digests_agree(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    profile = _epb_selection.load_profile(name)
    assert manifest["scope_ref"]["profile_id"] == profile["profile_id"]
    assert manifest["reference_id"] == payload["reference_id"] == epb_manifest["reference_id"]
    assert manifest["version"] == payload["version"] == epb_manifest["version"]

    payload_entries_by_id = {entry["canonical_id"]: entry for entry in payload["entries"]}
    for selected in manifest["selected_facts"]:
        entry = payload_entries_by_id[selected["payload_ref"]]
        assert entry["content_digest"] == selected["content_digest"]


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_no_oracle_leak_every_selected_fact_is_role_input(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    facts_by_id = {fact["canonical_id"]: fact for fact in epb_manifest["facts"]}
    for selected in manifest["selected_facts"]:
        assert facts_by_id[selected["canonical_id"]]["fact_role"] == "input"
    payload_ids = {entry["canonical_id"] for entry in payload["entries"]}
    selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
    assert payload_ids == selected_ids


def test_no_oracle_pointed_content_leaks_for_the_test_vectors_scope(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    # `requirements-through-code` is the one fixture whose scope reaches `canonical/
    # test_vectors.yaml` -- the plan's concrete oracle-leak scenario (interleaved
    # vector-stimulus/vector-expectation selectors in one document).
    manifest, payload = build_package(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    vector_expectation_ids = {
        fact["canonical_id"]
        for fact in epb_manifest["facts"]
        if fact["source"]["path"] == "canonical/test_vectors.yaml"
        and fact["fact_role"] == "expected-output"
    }
    assert vector_expectation_ids  # sanity: the scenario is non-vacuous
    payload_ids = {entry["canonical_id"] for entry in payload["entries"]}
    selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
    assert payload_ids.isdisjoint(vector_expectation_ids)
    assert selected_ids.isdisjoint(vector_expectation_ids)


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_drift_committed_fixtures_match_a_fresh_build(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    manifest_path = REFERENCE_INPUT_FIXTURES_DIR / f"{name}.manifest.yaml"
    payload_path = REFERENCE_INPUT_FIXTURES_DIR / f"{name}.payload.yaml"
    assert manifest_path.is_file()
    assert payload_path.is_file()

    assert serialize_fixture(manifest) == manifest_path.read_bytes()
    assert serialize_fixture(payload) == payload_path.read_bytes()


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_build_is_byte_reproducible_across_two_runs(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    first = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    second = build_package(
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
# "the base manifest carries no suite-variant data" (Decision #9's boundary
# note): the base manifest schema/builder output must carry no suite-variant
# data anywhere.
# --------------------------------------------------------------------------


def test_manifest_schema_has_no_suite_variant_property_anywhere():
    manifest_doc = schema.load_schema("reference-input-manifest")

    def _iter_dicts(node):
        if isinstance(node, dict):
            yield node
            for value in node.values():
                yield from _iter_dicts(value)
        elif isinstance(node, list):
            for item in node:
                yield from _iter_dicts(item)

    for node in _iter_dicts(manifest_doc):
        assert "suite_variants" not in node
        assert "suite_variant_id" not in node
        assert "variant_id" not in node


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_base_manifest_output_carries_no_suite_variant_data(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, _payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert "suite_variants" not in manifest
    variant_ids = {variant["variant_id"] for variant in epb_manifest.get("suite_variants") or []}
    if variant_ids:
        selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
        assert selected_ids.isdisjoint(variant_ids)


# --------------------------------------------------------------------------
# "the packaging exact-inventory (11 schemas, 21 fixtures) + required-module
# (13) checks pass"
# --------------------------------------------------------------------------

#: M2b2's historical "exactly eleven schema files" claim, frozen independently of
#: `_wheel_inventory.EXPECTED_SCHEMA_FILES` above -- that set keeps growing as later milestones
#: (e.g. M2c2's `assessment-plan.schema.json`) add their own schemas, but M2b2 shipped exactly
#: these eleven, and that historical fact must stay checkable independent of whatever the current
#: total inventory happens to be (subset pattern, mirroring `M2B1_REQUIRED_MODULES` in
#: `test_m2b1_acceptance.py` and this module's own `M2B2_REQUIRED_MODULES` below).
M2B2_EXPECTED_SCHEMA_FILES = {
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

#: M2b2's historical "exactly thirteen required modules" claim, frozen independently of
#: `_wheel_inventory.REQUIRED_MODULES` above -- that set keeps growing as later milestones (e.g.
#: M2c1's `assessment_planner.py`) add their own modules, but M2b2 shipped exactly these thirteen,
#: and that historical fact must stay checkable independent of whatever the current total inventory
#: happens to be (mirrors `M2B1_REQUIRED_MODULES` in `test_m2b1_acceptance.py`).

#: M2b2's historical "exactly twenty-one fixture files" claim, frozen independently of
#: `_wheel_inventory.EXPECTED_FIXTURE_FILES` above -- that set keeps growing as later milestones
#: (e.g. M2c2's `fixtures/assessment-plan/*.yaml`) add their own fixtures, but M2b2 shipped exactly
#: these twenty-one, and that historical fact must stay checkable independent of whatever the
#: current total inventory happens to be (subset pattern, mirroring `M2B2_EXPECTED_SCHEMA_FILES`
#: above and `M2B2_REQUIRED_MODULES` below).
M2B2_EXPECTED_FIXTURE_FILES = {
    "fixtures/sut-profiles/architecture-only.yaml",
    "fixtures/sut-profiles/g0-chat-only.yaml",
    "fixtures/sut-profiles/incomplete-profile.yaml",
    "fixtures/sut-profiles/requirements-through-code.yaml",
    "fixtures/sut-profiles/unknown-value.yaml",
    "fixtures/expected-applicability/architecture-only.yaml",
    "fixtures/expected-applicability/g0-chat-only.yaml",
    "fixtures/expected-applicability/incomplete-profile.yaml",
    "fixtures/expected-applicability/requirements-through-code.yaml",
    "fixtures/expected-scope/architecture-only.yaml",
    "fixtures/expected-scope/g0-chat-only.yaml",
    "fixtures/expected-scope/incomplete-profile.yaml",
    "fixtures/expected-scope/requirements-through-code.yaml",
    "fixtures/reference-input/architecture-only.manifest.yaml",
    "fixtures/reference-input/architecture-only.payload.yaml",
    "fixtures/reference-input/g0-chat-only.manifest.yaml",
    "fixtures/reference-input/g0-chat-only.payload.yaml",
    "fixtures/reference-input/incomplete-profile.manifest.yaml",
    "fixtures/reference-input/incomplete-profile.payload.yaml",
    "fixtures/reference-input/requirements-through-code.manifest.yaml",
    "fixtures/reference-input/requirements-through-code.payload.yaml",
}

M2B2_REQUIRED_MODULES = {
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
}


def test_packaging_inventory_literals_reflect_m2b2_additions():
    assert "reference-input-manifest.schema.json" in _wheel_inventory.EXPECTED_SCHEMA_FILES
    assert "reference-input-payload.schema.json" in _wheel_inventory.EXPECTED_SCHEMA_FILES
    # M2b2's historical "exactly eleven" claim checked as a subset of the current, growing
    # `EXPECTED_SCHEMA_FILES` total -- not equality, since later milestones (e.g. M2c2's
    # assessment-plan.schema.json) legitimately add their own schemas.
    assert M2B2_EXPECTED_SCHEMA_FILES <= _wheel_inventory.EXPECTED_SCHEMA_FILES
    assert len(M2B2_EXPECTED_SCHEMA_FILES) == 11

    # M2b2's historical "exactly twenty-one" claim checked as a subset of the current, growing
    # `EXPECTED_FIXTURE_FILES` total -- not equality, since later milestones (e.g. M2c2's
    # fixtures/assessment-plan/*.yaml) legitimately add their own fixtures.
    assert M2B2_EXPECTED_FIXTURE_FILES <= _wheel_inventory.EXPECTED_FIXTURE_FILES
    assert len(M2B2_EXPECTED_FIXTURE_FILES) == 21
    for name in SUT_PROFILE_NAMES:
        assert (
            f"fixtures/reference-input/{name}.manifest.yaml"
            in _wheel_inventory.EXPECTED_FIXTURE_FILES
        )
        assert (
            f"fixtures/reference-input/{name}.payload.yaml"
            in _wheel_inventory.EXPECTED_FIXTURE_FILES
        )

    assert "tools/assessment/reference_input_builder.py" in _wheel_inventory.REQUIRED_MODULES
    assert "tools/assessment/_canonical_json.py" in _wheel_inventory.REQUIRED_MODULES
    # M2b2's historical "exactly thirteen" claim checked as a subset of the current, growing
    # `REQUIRED_MODULES` total -- not equality, since later milestones (e.g. M2c1's
    # assessment_planner.py) legitimately add their own modules.
    assert M2B2_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(M2B2_REQUIRED_MODULES) == 13


def test_schema_directory_matches_inventory_literals_on_disk():
    present_schemas = {p.name for p in SCHEMAS_DIR.glob("*.json")}
    # "The current inventory literals, plus exactly the declared arxml delta" (M3B-1a task 4): the
    # validator's schemas are assessment documents and do live in this directory, but they are
    # declared beside `EXPECTED_SCHEMA_FILES` rather than inside it, because that literal's count is
    # a claim six milestone suites -- this one included -- assert against.
    assert present_schemas == (
        _wheel_inventory.EXPECTED_SCHEMA_FILES
        | _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        | _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    )
    assert _wheel_inventory.EXPECTED_SCHEMA_FILES <= present_schemas
    # M2b2's historical "exactly eleven" claim checked as a subset of what's actually on disk --
    # not equality, since later milestones legitimately add their own schema files. The count
    # itself (`len(M2B2_EXPECTED_SCHEMA_FILES) == 11`) is asserted once, in
    # `test_packaging_inventory_literals_reflect_m2b2_additions` above.
    assert M2B2_EXPECTED_SCHEMA_FILES <= present_schemas


def test_fixture_directory_matches_inventory_literals_on_disk():
    present_fixtures = {
        f"fixtures/{p.relative_to(FIXTURES_DIR).as_posix()}" for p in FIXTURES_DIR.rglob("*.yaml")
    }
    # "The current inventory literal, plus exactly the declared arxml delta" (M3B-1a task 5, the
    # first task to add a *YAML* fixture under this shared directory), filtered to the extension
    # this scan reads. Exact equality against the union stays -- an undeclared fixture still fails
    # here -- and the arxml fixtures are declared beside `EXPECTED_FIXTURE_FILES` rather than inside
    # it, because that literal's count is a claim this suite asserts against.
    assert present_fixtures == (
        _wheel_inventory.EXPECTED_FIXTURE_FILES
        | _wheel_inventory.expected_arxml_fixtures_matching(".yaml")
    )
    assert _wheel_inventory.EXPECTED_FIXTURE_FILES <= present_fixtures
    # M2b2's historical "exactly twenty-one" claim checked as a subset of what's actually on disk
    # -- not equality, since later milestones legitimately add their own fixture files. The count
    # itself (`len(M2B2_EXPECTED_FIXTURE_FILES) == 21`) is asserted once, in
    # `test_packaging_inventory_literals_reflect_m2b2_additions` above.
    assert M2B2_EXPECTED_FIXTURE_FILES <= present_fixtures


# --------------------------------------------------------------------------
# "M2 completes after M2c" -- this suite verifies M2b2's own deliverables
# only, matching test_m2a_acceptance.py's/test_m2b1_acceptance.py's own
# framing (see this module's docstring). M2c (suite-variant selection,
# test-case generation, full M2 acceptance/roadmap close-out) is a separate,
# later plan.
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# "no e2e suite applies" -- documented, not silently skipped. Same
# convention as test_m2a_acceptance.py::test_no_e2e_test_module_exists_for_m2a
# and test_m2b1_acceptance.py::test_no_e2e_test_module_exists_for_m2b1: this
# plan's Testing Strategy section states "No e2e/UI tests apply" explicitly.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2b2():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set()
