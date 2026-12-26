"""The assessment-plan integrity checks: the order of their findings, how they are called, and what
they accept and refuse.

`build_assessment_plan` prints the findings with `repr` in its error texts, so the order of the list
and the order of the keys inside a finding are both output. The first tests pin the whole ordered
answer of each check, on an input with every defect it knows and on a few smaller ones. The next
ones cover how `assessment_package_builder` calls the checks and in which order it refuses, and the
module's own limits: what it imports, that it raises nothing, and its place in the packaging
inventory.

The two sections after them test what `_verify_developer_package_binding` and
`validate_assessment_plan_integrity` accept and refuse. They are from M2c2, whose tasks they name:

Task 5 covers `_verify_developer_package_binding` (synthetic, hand-rolled manifest/payload pairs --
the four checks it runs are pure dict-shape comparisons, no real selector/manifest needed) and the
expanded `validate_assessment_plan_integrity` (real-EPB: a `assessment_plan` document is
hand-assembled directly from a genuine `plan_assessment(...)` `PlanningResult` plus Task 4's
`build_developer_package(...)` output -- `build_assessment_plan` itself does not exist until Task
6, so this task's tests perform that assembly inline, renaming `variant_id`/`path_id` to
`variant_ref`/`path_ref` exactly as Task 6 will).

What `_verify_planning_result_binding` accepts and refuses is tested in
`test_assessment_package_builder.py`.
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.assessment import (
    applicability,
    assessment_package_builder,
    assessment_plan_integrity,
    catalog_loader,
)
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.tests import _epb_selection, _wheel_inventory
from tools.assessment.tests._epb_selection import plan_profile as _real_planning_result
from tools.assessment.tests._package_builder import (
    _BUILD_DEVELOPER_PACKAGE,
    _basis,
    _dev_manifest,
    _dev_payload,
    _matched_dev_manifest_and_payload,
)

PROFILE = {
    "profile_id": "profile-1",
    "sut_identity": {"name": "SUT", "version": "1", "vendor": "Vendor"},
    "use_cases": [{"use_case_id": "uc-1"}],
    "layers": [
        {
            "layer": layer,
            "operations": [
                {
                    "operation": operation,
                    "applicable": True,
                    "mandatory": True,
                    "use_case_refs": ["uc-1"],
                    "instructions_ref": f"{layer}/{operation}.md",
                    "paths": [{"path_id": f"{operation}-path"}],
                }
                for operation in operations
            ],
        }
        for layer, operations in (("behavior", ["generate"]), ("architecture", ["edit", "create"]))
    ],
}
#: What the checks make of `PROFILE`: the lists are sorted, the layers of the mapping are not.
LAYERS = ["architecture", "behavior"]
OPERATIONS = {"architecture": ["create", "edit"], "behavior": ["generate"]}

FACT_MANIFEST = {
    "reference_id": "ref-1",
    "version": "0.1.0",
    "facts": [{"canonical_id": "fact-known"}],
    "suite_variants": [{"variant_id": "variant-1", "input_class": "valid"}],
}


def _assert_findings(actual, expected):
    """The same findings in the same order, each with its keys in the same order."""
    assert actual == expected
    assert repr(actual) == repr(expected)


def _facts(*canonical_ids) -> list:
    return [{"canonical_id": canonical_id} for canonical_id in canonical_ids]


def test_a_plan_with_every_defect_gives_every_finding_in_order():
    manifest = {"selected_facts": _facts("fact-known")}
    payload = {"entries": _facts("fact-known")}
    plan = {
        "scope_ref": {
            "profile_id": "profile-2",
            "layers": ["verification", "behavior"],
            "per_layer_operations": {"behavior": ["trace", "generate"]},
        },
        "reference_ref": {"reference_id": "ref-2", "version": "0.2.0"},
        "sut_identity": {"name": "Another SUT"},
        "reference_input_ref": {
            "manifest_content_hash": "manifest-hash",
            "payload_content_hash": "payload-hash",
        },
        "planning_basis": {
            "generation_rules": {"content_hash": "rules-hash"},
            "applicability_matrix": {"content_hash": "matrix-hash"},
        },
        "test_cases": [
            {
                "id": "tc-1",
                "use_case_ref": "uc-8",
                "variant_ref": "variant-8",
                "input_class": "valid",
                "scope": {"layer": "architecture", "operation": "create"},
                "path_ref": "edit-path",
                "reference_facts": ["fact-b", "fact-known", "fact-a"],
                "criteria": ["D9.9", "D1.2", "D9.8"],
                "developer_instructions_ref": "architecture/edit.md",
            },
            {
                "id": "tc-1",
                "use_case_ref": "uc-9",
                "variant_ref": "variant-1",
                "input_class": "invalid",
                # The profile has no such operation, so there are no paths and no instructions.
                "scope": {"layer": "architecture", "operation": "trace"},
                "path_ref": "create-path",
                "reference_facts": ["fact-c"],
                "criteria": ["D9.7"],
                "developer_instructions_ref": "architecture/trace.md",
            },
        ],
        "assessability_findings": [{"id": i} for i in ("f-2", "f-1", "f-3", "f-1", "f-2")],
    }

    actual = assessment_plan_integrity.validate_assessment_plan_integrity(
        plan,
        profile=PROFILE,
        fact_manifest=FACT_MANIFEST,
        rpc={},
        developer_package_manifest=manifest,
        developer_package_payload=payload,
    )

    def unknown_fact(canonical_id) -> list:
        return [
            {
                "issue_type": f"test-case-reference-fact-{place}",
                "test_case_id": "tc-1",
                "canonical_id": canonical_id,
            }
            for place in (
                "unknown-to-fact-manifest",
                "not-in-developer-package-manifest",
                "not-in-developer-package-payload",
            )
        ]

    _assert_findings(
        actual,
        [
            {
                "issue_type": "assessment-plan-scope-ref-mismatch",
                "expected": {
                    "profile_id": "profile-1",
                    "layers": LAYERS,
                    "per_layer_operations": OPERATIONS,
                },
                "actual": {
                    "profile_id": "profile-2",
                    "layers": ["behavior", "verification"],
                    "per_layer_operations": {"behavior": ["generate", "trace"]},
                },
            },
            {
                "issue_type": "assessment-plan-reference-ref-mismatch",
                "expected": {"reference_id": "ref-1", "version": "0.1.0"},
                "actual": {"reference_id": "ref-2", "version": "0.2.0"},
            },
            {
                "issue_type": "assessment-plan-sut-identity-mismatch",
                "expected": {"name": "SUT", "version": "1", "vendor": "Vendor"},
                "actual": {"name": "Another SUT"},
            },
            {
                "issue_type": "test-case-unknown-use-case-ref",
                "test_case_id": "tc-1",
                "use_case_ref": "uc-8",
            },
            {
                "issue_type": "test-case-unknown-variant-ref",
                "test_case_id": "tc-1",
                "variant_ref": "variant-8",
            },
            {
                "issue_type": "test-case-unknown-path-ref",
                "test_case_id": "tc-1",
                "path_ref": "edit-path",
            },
            *unknown_fact("fact-b"),
            *unknown_fact("fact-a"),
            {
                "issue_type": "test-case-unknown-criteria-refs",
                "test_case_id": "tc-1",
                "criteria_refs": ["D9.9", "D9.8"],
            },
            {
                "issue_type": "test-case-developer-instructions-ref-mismatch",
                "test_case_id": "tc-1",
                "expected": "architecture/create.md",
                "actual": "architecture/edit.md",
            },
            {
                "issue_type": "test-case-unknown-use-case-ref",
                "test_case_id": "tc-1",
                "use_case_ref": "uc-9",
            },
            {
                "issue_type": "test-case-input-class-mismatch",
                "test_case_id": "tc-1",
                "variant_ref": "variant-1",
                "expected": "valid",
                "actual": "invalid",
            },
            {
                "issue_type": "test-case-unknown-path-ref",
                "test_case_id": "tc-1",
                "path_ref": "create-path",
            },
            *unknown_fact("fact-c"),
            {
                "issue_type": "test-case-unknown-criteria-refs",
                "test_case_id": "tc-1",
                "criteria_refs": ["D9.7"],
            },
            {
                "issue_type": "test-case-developer-instructions-ref-mismatch",
                "test_case_id": "tc-1",
                "expected": None,
                "actual": "architecture/trace.md",
            },
            {
                "issue_type": "planning-basis-generation-rules-hash-mismatch",
                "expected": canonical_json_digest(catalog_loader.load_test_generation_rules()),
                "actual": "rules-hash",
            },
            {
                "issue_type": "planning-basis-applicability-matrix-hash-mismatch",
                "expected": canonical_json_digest(catalog_loader.load_applicability_matrix()),
                "actual": "matrix-hash",
            },
            {"issue_type": "duplicate-test-case-id", "ids": ["tc-1"]},
            {"issue_type": "duplicate-assessability-finding-id", "ids": ["f-1", "f-2"]},
            {
                "issue_type": "reference-input-ref-manifest-content-hash-mismatch",
                "expected": canonical_json_digest(manifest),
                "actual": "manifest-hash",
            },
            {
                "issue_type": "reference-input-ref-payload-content-hash-mismatch",
                "expected": canonical_json_digest(payload),
                "actual": "payload-hash",
            },
        ],
    )


def test_an_empty_plan_gives_the_findings_of_the_parts_that_are_always_compared():
    """No finding about `sut_identity`, which a plan may leave out, and none about an id."""
    _assert_findings(
        assessment_plan_integrity.validate_assessment_plan_integrity(
            {},
            profile=PROFILE,
            fact_manifest=FACT_MANIFEST,
            rpc={},
            developer_package_manifest={},
            developer_package_payload={},
        ),
        [
            {
                "issue_type": "assessment-plan-scope-ref-mismatch",
                "expected": {
                    "profile_id": "profile-1",
                    "layers": LAYERS,
                    "per_layer_operations": OPERATIONS,
                },
                "actual": {"profile_id": None, "layers": [], "per_layer_operations": {}},
            },
            {
                "issue_type": "assessment-plan-reference-ref-mismatch",
                "expected": {"reference_id": "ref-1", "version": "0.1.0"},
                "actual": {"reference_id": None, "version": None},
            },
            {
                "issue_type": "planning-basis-generation-rules-hash-mismatch",
                "expected": canonical_json_digest(catalog_loader.load_test_generation_rules()),
                "actual": None,
            },
            {
                "issue_type": "planning-basis-applicability-matrix-hash-mismatch",
                "expected": canonical_json_digest(catalog_loader.load_applicability_matrix()),
                "actual": None,
            },
            {
                "issue_type": "reference-input-ref-manifest-content-hash-mismatch",
                "expected": canonical_json_digest({}),
                "actual": None,
            },
            {
                "issue_type": "reference-input-ref-payload-content-hash-mismatch",
                "expected": canonical_json_digest({}),
                "actual": None,
            },
        ],
    )


def test_a_fact_missing_from_all_three_documents_gives_three_findings_in_a_row():
    manifest = {"selected_facts": _facts("fact-known")}
    payload = {"entries": _facts("fact-known")}
    plan = {
        "scope_ref": {
            "profile_id": "profile-1",
            "layers": LAYERS,
            "per_layer_operations": OPERATIONS,
        },
        "reference_ref": {"reference_id": "ref-1", "version": "0.1.0"},
        "reference_input_ref": {
            "manifest_content_hash": canonical_json_digest(manifest),
            "payload_content_hash": canonical_json_digest(payload),
        },
        "planning_basis": {
            "generation_rules": {
                "content_hash": canonical_json_digest(catalog_loader.load_test_generation_rules())
            },
            "applicability_matrix": {
                "content_hash": canonical_json_digest(catalog_loader.load_applicability_matrix())
            },
        },
        "test_cases": [
            {
                "id": "tc-1",
                "use_case_ref": "uc-1",
                "variant_ref": "variant-1",
                "input_class": "valid",
                "scope": {"layer": "architecture", "operation": "create"},
                "path_ref": "create-path",
                "reference_facts": ["fact-known", "fact-missing"],
                "criteria": ["D1.2"],
                "developer_instructions_ref": "architecture/create.md",
            }
        ],
    }

    _assert_findings(
        assessment_plan_integrity.validate_assessment_plan_integrity(
            plan,
            profile=PROFILE,
            fact_manifest=FACT_MANIFEST,
            rpc={},
            developer_package_manifest=manifest,
            developer_package_payload=payload,
        ),
        [
            {
                "issue_type": f"test-case-reference-fact-{place}",
                "test_case_id": "tc-1",
                "canonical_id": "fact-missing",
            }
            for place in (
                "unknown-to-fact-manifest",
                "not-in-developer-package-manifest",
                "not-in-developer-package-payload",
            )
        ],
    )


@pytest.mark.parametrize(
    ("facts", "selected", "entries", "place"),
    [
        ([], ["fact-1"], ["fact-1"], "unknown-to-fact-manifest"),
        (["fact-1"], [], ["fact-1"], "not-in-developer-package-manifest"),
        (["fact-1"], ["fact-1"], [], "not-in-developer-package-payload"),
    ],
)
def test_a_fact_missing_from_one_document_is_reported_for_that_document(
    facts, selected, entries, place
):
    findings = assessment_plan_integrity.validate_assessment_plan_integrity(
        {"test_cases": [{"id": "tc-1", "reference_facts": ["fact-1"]}]},
        profile=PROFILE,
        fact_manifest={**FACT_MANIFEST, "facts": _facts(*facts)},
        rpc={},
        developer_package_manifest={"selected_facts": _facts(*selected)},
        developer_package_payload={"entries": _facts(*entries)},
    )

    assert [finding["issue_type"] for finding in findings if "canonical_id" in finding] == [
        f"test-case-reference-fact-{place}"
    ]


def test_a_planning_result_with_every_defect_gives_every_finding_in_order():
    planning_result = {
        "selection": {
            "selection_basis": {
                "layers_in_scope": ["verification", "behavior"],
                "per_layer_operations": {"behavior": ["trace", "generate"]},
            },
            "held_back_oracle_facts": _facts("fact-d", "fact-known"),
            "input_facts": _facts("fact-known", "fact-c", "fact-b"),
        },
        "planning_basis": {"layers_in_scope": ["architecture"], "per_layer_operations": {}},
        "test_case_drafts": [
            {
                "id": "tc-2",
                "reference_facts": ["fact-b", "fact-known", "fact-a"],
                "variant_id": "variant-9",
            },
            {"id": "tc-1", "reference_facts": ["fact-c"], "variant_id": "variant-8"},
        ],
        "coverage_gaps": [
            {"kind": "unlinkable-variant", "variant_id": "variant-7"},
            {"kind": "no-reference-facts"},
            {"kind": "no-deterministic-check", "variant_id": "variant-6"},
        ],
    }

    actual = assessment_plan_integrity._verify_planning_result_binding(
        planning_result, profile=PROFILE, fact_manifest=FACT_MANIFEST, rpc={}
    )

    def scope(echo, field, expected, found) -> dict:
        return {
            "issue_type": "planning-result-scope-mismatch",
            "echo": echo,
            "field": field,
            "expected": expected,
            "actual": found,
        }

    def unknown_fact(source, canonical_id, **context) -> dict:
        return {
            "issue_type": "planning-result-unknown-canonical-id",
            "source": source,
            **context,
            "canonical_id": canonical_id,
        }

    def unknown_variant(source, variant_id, **context) -> dict:
        return {
            "issue_type": "planning-result-unknown-variant-id",
            "source": source,
            **context,
            "variant_id": variant_id,
        }

    drafts, drafted_facts = "test_case_drafts", "test_case_drafts.reference_facts"
    _assert_findings(
        actual,
        [
            scope("selection_basis", "layers_in_scope", LAYERS, ["behavior", "verification"]),
            scope(
                "selection_basis",
                "per_layer_operations",
                OPERATIONS,
                {"behavior": ["generate", "trace"]},
            ),
            scope("planning_basis", "layers_in_scope", LAYERS, ["architecture"]),
            scope("planning_basis", "per_layer_operations", OPERATIONS, {}),
            unknown_fact("selection.input_facts", "fact-c"),
            unknown_fact("selection.input_facts", "fact-b"),
            unknown_fact("selection.held_back_oracle_facts", "fact-d"),
            unknown_fact(drafted_facts, "fact-b", test_case_id="tc-2"),
            unknown_fact(drafted_facts, "fact-a", test_case_id="tc-2"),
            unknown_variant(drafts, "variant-9", test_case_id="tc-2"),
            unknown_fact(drafted_facts, "fact-c", test_case_id="tc-1"),
            unknown_variant(drafts, "variant-8", test_case_id="tc-1"),
            unknown_variant("coverage_gaps", "variant-7", kind="unlinkable-variant"),
            unknown_variant("coverage_gaps", "variant-6", kind="no-deterministic-check"),
        ],
    )


def test_a_developer_package_with_every_defect_gives_every_finding_in_order():
    manifest = {
        "reference_id": "ref-2",
        "version": "0.2.0",
        "scope_ref": {
            "profile_id": "profile-2",
            "layers": ["verification", "behavior"],
            "per_layer_operations": {"behavior": ["trace", "generate"]},
        },
        "payload_ref": {"content_hash": "payload-hash"},
        "selected_facts": _facts("m-2", "both", "m-1", "m-2", "m-1"),
    }
    payload = {"entries": _facts("p-2", "p-1", "both", "p-1", "p-2")}

    actual = assessment_plan_integrity._verify_developer_package_binding(
        manifest,
        payload,
        profile=PROFILE,
        fact_manifest=FACT_MANIFEST,
        planning_result={
            "planning_basis": {
                "layers_in_scope": ["behavior", "architecture"],
                "per_layer_operations": {"architecture": ["edit", "create"]},
            }
        },
    )

    _assert_findings(
        actual,
        [
            {
                "issue_type": "developer-package-scope-ref-mismatch",
                "expected": {
                    "profile_id": "profile-1",
                    "layers": LAYERS,
                    "per_layer_operations": {"architecture": ["create", "edit"]},
                },
                "actual": {
                    "profile_id": "profile-2",
                    "layers": ["behavior", "verification"],
                    "per_layer_operations": {"behavior": ["generate", "trace"]},
                },
            },
            {
                "issue_type": "developer-package-reference-id-mismatch",
                "expected": "ref-1",
                "actual": "ref-2",
            },
            {
                "issue_type": "developer-package-version-mismatch",
                "expected": "0.1.0",
                "actual": "0.2.0",
            },
            {
                "issue_type": "developer-package-payload-content-hash-mismatch",
                "expected": canonical_json_digest(payload),
                "actual": "payload-hash",
            },
            {
                "issue_type": "developer-package-duplicate-selected-fact",
                "canonical_ids": ["m-1", "m-2"],
            },
            {
                "issue_type": "developer-package-duplicate-payload-entry",
                "canonical_ids": ["p-1", "p-2"],
            },
            {
                "issue_type": "developer-package-payload-entry-missing",
                "canonical_ids": ["m-1", "m-2"],
            },
            {
                "issue_type": "developer-package-payload-entry-extra",
                "canonical_ids": ["p-1", "p-2"],
            },
        ],
    )


CHECKS = (
    "_verify_planning_result_binding",
    "_verify_developer_package_binding",
    "validate_assessment_plan_integrity",
)


def _patch_checks(monkeypatch, failing) -> None:
    for check in CHECKS:
        issues = [f"planted in {check}"] if check in failing else []
        monkeypatch.setattr(
            assessment_plan_integrity, check, lambda *args, _issues=issues, **kwargs: _issues
        )


@pytest.mark.parametrize("failing", CHECKS)
def test_build_assessment_plan_calls_each_check_through_the_module(monkeypatch, failing):
    _patch_checks(monkeypatch, (failing,))

    with pytest.raises(
        assessment_package_builder.AssessmentPackageBuildError, match=f"planted in {failing}"
    ):
        assessment_package_builder.build_assessment_plan(
            {},
            profile=PROFILE,
            fact_manifest=FACT_MANIFEST,
            rpc={},
            finding_attribution={},
            developer_package_manifest={},
            developer_package_payload={},
        )


FINDING_DRAFT = applicability.FindingDraft(
    finding_category="assessability",
    affected_scope=[{"layer": "architecture", "operation": "create"}],
    description="No path is named.",
    source_refs=[{"ref_kind": "applicability-rule", "ref": "empty-paths"}],
)
#: Two entries for no draft, with the same `finding_id`.
ORPHANS = {"orphan-1": {"finding_id": "f-1"}, "orphan-2": {"finding_id": "f-1"}}


@pytest.mark.parametrize(
    ("failing", "attribution", "refusal"),
    [
        (CHECKS, ORPHANS, "planted in _verify_planning_result_binding"),
        (CHECKS[1:], ORPHANS, "planted in _verify_developer_package_binding"),
        (CHECKS[2:], ORPHANS, "missing finding_attribution entries"),
        (
            CHECKS[2:],
            {applicability.finding_draft_key(FINDING_DRAFT): {}, **ORPHANS},
            "do not correspond to any real finding draft",
        ),
    ],
)
def test_build_assessment_plan_refuses_with_the_first_of_several_reasons(
    monkeypatch, failing, attribution, refusal
):
    _patch_checks(monkeypatch, failing)

    with pytest.raises(assessment_package_builder.AssessmentPackageBuildError, match=refusal):
        assessment_package_builder.build_assessment_plan(
            {"assessability_finding_drafts": [FINDING_DRAFT]},
            profile=PROFILE,
            fact_manifest=FACT_MANIFEST,
            rpc={},
            finding_attribution=attribution,
            developer_package_manifest={},
            developer_package_payload={},
        )


def test_build_assessment_plan_refuses_a_plan_that_breaks_only_the_schema(monkeypatch):
    _patch_checks(monkeypatch, ())

    with pytest.raises(
        assessment_package_builder.AssessmentPackageBuildError, match="is not schema-valid"
    ):
        assessment_package_builder.build_assessment_plan(
            {},
            profile=PROFILE,
            fact_manifest=FACT_MANIFEST,
            rpc={},
            finding_attribution={},
            developer_package_manifest={},
            developer_package_payload={},
        )


def test_build_developer_package_calls_its_check_through_the_module(monkeypatch):
    _patch_checks(monkeypatch, ("_verify_planning_result_binding",))

    with pytest.raises(assessment_package_builder.AssessmentPackageBuildError, match="planted in"):
        assessment_package_builder.build_developer_package(
            {},
            source_docs={},
            rpc={},
            fact_manifest=FACT_MANIFEST,
            source_manifest_bytes=b"",
            profile=PROFILE,
        )


def test_the_module_raises_nothing_and_does_not_import_the_builder():
    tree = ast.parse(Path(assessment_plan_integrity.__file__).read_text(encoding="utf-8"))
    nodes = list(ast.walk(tree))
    imported = {
        f"{node.module}.{alias.name}" if isinstance(node, ast.ImportFrom) else alias.name
        for node in nodes
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }

    assert not [node.lineno for node in nodes if isinstance(node, ast.Raise)]
    assert imported == {
        "__future__.annotations",
        "dataclasses.dataclass",
        "typing.Any",
        "tools.assessment.catalog_loader",
        "tools.assessment._canonical_json.canonical_json_digest",
        "tools.assessment.scope_resolver.find_operation_claim",
        "tools.assessment.scope_resolver.resolve_scope",
    }


def test_the_module_is_declared_in_the_packaging_inventory():
    declared = _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert "tools/assessment/assessment_plan_integrity.py" in declared
    assert declared <= _wheel_inventory.REQUIRED_MODULES


_VERIFY_DEV_BINDING = assessment_plan_integrity._verify_developer_package_binding
_VALIDATE_INTEGRITY = assessment_plan_integrity.validate_assessment_plan_integrity

# --------------------------------------------------------------------------
# _verify_developer_package_binding (Task 5, Decision #3) -- synthetic fixtures. All four checks
# are pure dict-shape comparisons over `manifest`/`payload`/`profile`/`fact_manifest`/
# `planning_result` -- no real selector/source-manifest pipeline is needed to exercise any of them.
# --------------------------------------------------------------------------


def _dev_profile(profile_id: str = "synthetic-profile") -> dict:
    return {"profile_id": profile_id}


def _dev_fact_manifest(reference_id: str = "synthetic-ref", version: str = "0.1.0") -> dict:
    return {"reference_id": reference_id, "version": version}


def _dev_planning_result(layer: str = "architecture", operation: str = "create") -> dict:
    return {"planning_basis": _basis(layer, operation)}


def test_dev_binding_correctly_matched_pair_produces_zero_issues():
    manifest, payload = _matched_dev_manifest_and_payload(["ref:fact:a", "ref:fact:b"])
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert issues == []


def test_dev_binding_rejects_scope_divergence_even_when_profile_id_matches():
    # The round-2 regression: profile_id alone matching is not sufficient -- layers/
    # per_layer_operations must be checked too.
    manifest, payload = _matched_dev_manifest_and_payload(
        ["ref:fact:a"], profile_id="synthetic-profile", layer="behavior", operation="generate"
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile("synthetic-profile"),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result("architecture", "create"),
    )
    assert any(issue["issue_type"] == "developer-package-scope-ref-mismatch" for issue in issues)


def test_dev_binding_rejects_payload_content_altered_after_manifest_built():
    manifest, payload = _matched_dev_manifest_and_payload(["ref:fact:a"])
    tampered_payload = copy.deepcopy(payload)
    tampered_payload["entries"][0]["content_digest"] = "sha256:" + "9" * 64
    issues = _VERIFY_DEV_BINDING(
        manifest,
        tampered_payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert any(
        issue["issue_type"] == "developer-package-payload-content-hash-mismatch" for issue in issues
    )
    # The bijection by canonical_id is unaffected by this tamper -- only the hash check fires.
    assert not any(
        issue["issue_type"].startswith("developer-package-payload-entry") for issue in issues
    )
    assert not any(
        issue["issue_type"].startswith("developer-package-duplicate") for issue in issues
    )


def test_dev_binding_rejects_duplicated_canonical_id_in_manifest_selected_facts():
    # manifest: [A, A]; payload: [A] -- a naive set-equality check would silently pass this (both
    # reduce to {A}) -- round 3's fix requires this be caught as an explicit duplicate.
    payload = _dev_payload(["ref:fact:a"])
    manifest = _dev_manifest(
        selected_facts=["ref:fact:a", "ref:fact:a"],
        payload_content_hash=canonical_json_digest(payload),
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert any(
        issue["issue_type"] == "developer-package-duplicate-selected-fact"
        and issue["canonical_ids"] == ["ref:fact:a"]
        for issue in issues
    )


def test_dev_binding_rejects_duplicated_canonical_id_in_payload_entries():
    # payload: [A, A]; manifest: [A] -- separately rejected from the manifest-side duplicate case.
    payload = _dev_payload(["ref:fact:a", "ref:fact:a"])
    manifest = _dev_manifest(
        selected_facts=["ref:fact:a"], payload_content_hash=canonical_json_digest(payload)
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert any(
        issue["issue_type"] == "developer-package-duplicate-payload-entry"
        and issue["canonical_ids"] == ["ref:fact:a"]
        for issue in issues
    )


def test_dev_binding_rejects_manifest_selected_fact_missing_its_payload_entry():
    payload = _dev_payload(["ref:fact:a"])
    manifest = _dev_manifest(
        selected_facts=["ref:fact:a", "ref:fact:b"],
        payload_content_hash=canonical_json_digest(payload),
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert any(
        issue["issue_type"] == "developer-package-payload-entry-missing"
        and issue["canonical_ids"] == ["ref:fact:b"]
        for issue in issues
    )


def test_dev_binding_rejects_payload_entry_extra_beyond_what_manifest_selected():
    payload = _dev_payload(["ref:fact:a", "ref:fact:b"])
    manifest = _dev_manifest(
        selected_facts=["ref:fact:a"], payload_content_hash=canonical_json_digest(payload)
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(),
        planning_result=_dev_planning_result(),
    )
    assert any(
        issue["issue_type"] == "developer-package-payload-entry-extra"
        and issue["canonical_ids"] == ["ref:fact:b"]
        for issue in issues
    )


def test_dev_binding_rejects_reference_id_and_version_mismatch_against_fact_manifest():
    manifest, payload = _matched_dev_manifest_and_payload(
        ["ref:fact:a"], reference_id="other-ref", version="9.9.9"
    )
    issues = _VERIFY_DEV_BINDING(
        manifest,
        payload,
        profile=_dev_profile(),
        fact_manifest=_dev_fact_manifest(reference_id="synthetic-ref", version="0.1.0"),
        planning_result=_dev_planning_result(),
    )
    assert any(issue["issue_type"] == "developer-package-reference-id-mismatch" for issue in issues)
    assert any(issue["issue_type"] == "developer-package-version-mismatch" for issue in issues)


# --------------------------------------------------------------------------
# validate_assessment_plan_integrity (Task 5, Decision #6) -- real EPB. `build_assessment_plan`
# does not exist until Task 6, so the `assessment_plan` document is hand-assembled here directly
# from a genuine `PlanningResult` (renaming `variant_id`/`path_id` -> `variant_ref`/`path_ref`
# exactly as Task 6 will) plus Task 4's `build_developer_package(...)` output.
# --------------------------------------------------------------------------


def _plan_from_planning_result(
    planning_result: dict, *, profile: dict, fact_manifest: dict, manifest: dict, payload: dict
) -> dict:
    test_cases = []
    for draft in planning_result["test_case_drafts"]:
        test_case = {k: v for k, v in draft.items() if k not in ("variant_id", "path_id")}
        test_case["path_ref"] = draft["path_id"]
        test_cases.append(test_case)

    coverage_gaps = []
    for gap in planning_result["coverage_gaps"]:
        coverage_gap = {k: v for k, v in gap.items() if k not in ("variant_id", "path_id")}
        if "variant_id" in gap:
            coverage_gap["variant_ref"] = gap["variant_id"]
        if "path_id" in gap:
            coverage_gap["path_ref"] = gap["path_id"]
        coverage_gaps.append(coverage_gap)

    planning_basis = planning_result["planning_basis"]
    return {
        "scope_ref": {
            "profile_id": profile["profile_id"],
            "layers": list(planning_basis["layers_in_scope"]),
            "per_layer_operations": {
                layer: list(operations)
                for layer, operations in planning_basis["per_layer_operations"].items()
            },
        },
        "reference_ref": {
            "reference_id": fact_manifest["reference_id"],
            "version": fact_manifest["version"],
        },
        "reference_input_ref": {
            "manifest_content_hash": canonical_json_digest(manifest),
            "payload_content_hash": canonical_json_digest(payload),
        },
        "planning_basis": planning_basis,
        "test_cases": test_cases,
        "assessability_findings": [],
        "coverage_gaps": coverage_gaps,
    }


@pytest.fixture
def integrity_fixture(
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
    manifest, payload = _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )
    plan = _plan_from_planning_result(
        planning_result,
        profile=profile,
        fact_manifest=epb_manifest,
        manifest=manifest,
        payload=payload,
    )
    return SimpleNamespace(
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        manifest=manifest,
        payload=payload,
        plan=plan,
    )


def _validate(fixture, plan=None):
    return _VALIDATE_INTEGRITY(
        plan if plan is not None else fixture.plan,
        profile=fixture.profile,
        fact_manifest=fixture.fact_manifest,
        rpc=fixture.rpc,
        developer_package_manifest=fixture.manifest,
        developer_package_payload=fixture.payload,
    )


def test_validate_integrity_hand_assembled_valid_plan_yields_zero_issues(integrity_fixture):
    assert _validate(integrity_fixture) == []


def test_plan_sut_identity_copies_name_version_vendor_and_drops_empty_values():
    profile = {"sut_identity": {"name": "Tool", "version": "2.1", "vendor": "", "description": "x"}}
    assert assessment_plan_integrity.plan_sut_identity(profile) == {
        "name": "Tool", "version": "2.1"
    }  # fmt: skip
    assert assessment_plan_integrity.plan_sut_identity({}) is None


def test_validate_integrity_accepts_the_profiles_sut_identity_and_rejects_another(
    integrity_fixture,
):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["sut_identity"] = assessment_plan_integrity.plan_sut_identity(integrity_fixture.profile)
    assert plan["sut_identity"]["name"]
    assert _validate(integrity_fixture, plan) == []
    plan["sut_identity"] = {**plan["sut_identity"], "name": "Another Tool"}
    assert [issue["issue_type"] for issue in _validate(integrity_fixture, plan)] == [
        "assessment-plan-sut-identity-mismatch"
    ]


def test_validate_integrity_rejects_nonexistent_variant_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["variant_ref"] = "not-a-real-variant"
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-unknown-variant-ref"
        and issue["test_case_id"] == plan["test_cases"][0]["id"]
        for issue in issues
    )


def test_validate_integrity_rejects_input_class_mismatch_against_a_still_resolvable_variant_ref(
    integrity_fixture,
):
    plan = copy.deepcopy(integrity_fixture.plan)
    real_test_case = plan["test_cases"][0]
    other_input_class = "negative" if real_test_case["input_class"] != "negative" else "adversarial"
    real_test_case["input_class"] = other_input_class
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-input-class-mismatch"
        and issue["test_case_id"] == real_test_case["id"]
        for issue in issues
    )


def test_validate_integrity_rejects_nonexistent_path_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["path_ref"] = "not-a-real-path"
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-unknown-path-ref"
        and issue["test_case_id"] == plan["test_cases"][0]["id"]
        for issue in issues
    )


def test_validate_integrity_rejects_bad_use_case_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["use_case_ref"] = "not-a-real-use-case"
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-unknown-use-case-ref"
        and issue["test_case_id"] == plan["test_cases"][0]["id"]
        for issue in issues
    )


def test_validate_integrity_rejects_reference_fact_unknown_to_fact_manifest(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["reference_facts"].append("architecture:component:not-a-real-fact")
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-reference-fact-unknown-to-fact-manifest"
        and issue["canonical_id"] == "architecture:component:not-a-real-fact"
        for issue in issues
    )


def test_validate_integrity_rejects_reference_fact_absent_from_bound_developer_package(
    integrity_fixture,
):
    # A canonical id genuinely known to fact_manifest, but not selected for architecture-only's
    # developer package -- absent from the manifest/payload's selected_facts/entries, not from
    # fact_manifest itself.
    selected_ids = {fact["canonical_id"] for fact in integrity_fixture.manifest["selected_facts"]}
    unselected = next(
        fact["canonical_id"]
        for fact in integrity_fixture.fact_manifest["facts"]
        if fact["canonical_id"] not in selected_ids
    )
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["reference_facts"].append(unselected)
    issues = _validate(integrity_fixture, plan)
    assert not any(
        issue["issue_type"] == "test-case-reference-fact-unknown-to-fact-manifest"
        and issue["canonical_id"] == unselected
        for issue in issues
    )
    assert any(
        issue["issue_type"] == "test-case-reference-fact-not-in-developer-package-manifest"
        and issue["canonical_id"] == unselected
        for issue in issues
    )
    assert any(
        issue["issue_type"] == "test-case-reference-fact-not-in-developer-package-payload"
        and issue["canonical_id"] == unselected
        for issue in issues
    )


def test_validate_integrity_rejects_unknown_criteria_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["criteria"] = list(plan["test_cases"][0]["criteria"]) + [
        "NOT-A-CRITERION"
    ]
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-unknown-criteria-refs"
        and "NOT-A-CRITERION" in issue["criteria_refs"]
        for issue in issues
    )


def test_validate_integrity_rejects_developer_instructions_ref_mismatch(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["test_cases"][0]["developer_instructions_ref"] = "docs/dev/not-the-real-instructions.md"
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "test-case-developer-instructions-ref-mismatch"
        and issue["test_case_id"] == plan["test_cases"][0]["id"]
        for issue in issues
    )


def test_validate_integrity_rejects_generation_rules_hash_mismatch(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["planning_basis"]["generation_rules"]["content_hash"] = "sha256:" + "9" * 64
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "planning-basis-generation-rules-hash-mismatch" for issue in issues
    )


def test_validate_integrity_rejects_applicability_matrix_hash_mismatch(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["planning_basis"]["applicability_matrix"]["content_hash"] = "sha256:" + "9" * 64
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "planning-basis-applicability-matrix-hash-mismatch"
        for issue in issues
    )


def test_validate_integrity_rejects_duplicate_test_case_id(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    assert len(plan["test_cases"]) >= 2
    plan["test_cases"][1]["id"] = plan["test_cases"][0]["id"]
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "duplicate-test-case-id"
        and plan["test_cases"][0]["id"] in issue["ids"]
        for issue in issues
    )


def test_validate_integrity_rejects_duplicate_assessability_finding_id(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["assessability_findings"] = [{"id": "dup-finding"}, {"id": "dup-finding"}]
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "duplicate-assessability-finding-id"
        and "dup-finding" in issue["ids"]
        for issue in issues
    )


def test_validate_integrity_rejects_tampered_scope_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["scope_ref"]["profile_id"] = "some-other-profile"
    issues = _validate(integrity_fixture, plan)
    assert any(issue["issue_type"] == "assessment-plan-scope-ref-mismatch" for issue in issues)


def test_validate_integrity_rejects_tampered_reference_ref(integrity_fixture):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["reference_ref"]["version"] = "9.9.9-tampered"
    issues = _validate(integrity_fixture, plan)
    assert any(issue["issue_type"] == "assessment-plan-reference-ref-mismatch" for issue in issues)


def test_validate_integrity_rejects_tampered_manifest_content_hash_in_reference_input_ref(
    integrity_fixture,
):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["reference_input_ref"]["manifest_content_hash"] = "sha256:" + "9" * 64
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "reference-input-ref-manifest-content-hash-mismatch"
        for issue in issues
    )


def test_validate_integrity_rejects_tampered_payload_content_hash_in_reference_input_ref(
    integrity_fixture,
):
    plan = copy.deepcopy(integrity_fixture.plan)
    plan["reference_input_ref"]["payload_content_hash"] = "sha256:" + "9" * 64
    issues = _validate(integrity_fixture, plan)
    assert any(
        issue["issue_type"] == "reference-input-ref-payload-content-hash-mismatch"
        for issue in issues
    )


def test_validate_integrity_never_raises_on_a_completely_empty_plan():
    issues = _VALIDATE_INTEGRITY(
        {},
        profile={},
        fact_manifest={},
        rpc={},
        developer_package_manifest={},
        developer_package_payload={},
    )
    assert isinstance(issues, list)
