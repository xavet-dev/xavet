"""Tests for the three renderers of `tools/assessment/assessment_package_builder.py`.

Task 9 covers `render_operator_test_sheet` -- the first of the three unschema'd deterministic
projections over a validated `assessment_plan` document. Synthetic, hand-assembled `assessment_plan`
fixtures (mirroring `test_assessment_plan_schema.py`'s own minimal-valid-plan helpers) exercise the
schema-invalid-input rejection, the exact per-test-case projected shape (explicitly excluding
`criteria`/`gates`/`expected_results`/`deterministic_checks`), the `preconditions`-absent-normalizes-
to-`[]` case, `test_case_id` round-tripping, `assessment_plan_ref.content_hash` correctness, and
byte-stability; a real-EPB integration test additionally runs the renderer over a genuine
`build_assessment_plan(...)` output.

Task 10 covers `render_control_point_list` -- the second of the three projections. Reuses Task 9's
`_sheet_plan`/`_sheet_test_case` synthetic fixtures; exercises the schema-invalid-input rejection,
the exact flattened `{control_point, test_case_id, scope}` row shape, one row per
`(test_case, control_point)` pair (including a multi-control-point test case, to prove none are
dropped or duplicated), `assessment_plan_ref.content_hash` correctness, and byte-stability; a
real-EPB integration test runs the renderer over a genuine `build_assessment_plan(...)` output and
checks the total row count equals the sum of every real test case's `control_points[]` length.

Task 11 covers `render_evidence_request` -- the third and last of the three projections. Reuses
Task 9's `_sheet_plan`/`_sheet_test_case` synthetic fixtures; exercises the schema-invalid-input
rejection, the `evidence_kind`-grouped shape with reverse `test_case_id` links (one group per
distinct `evidence_kind` referenced anywhere in `test_cases[]`, ordered by first appearance),
every `required_evidence` entry present in exactly one group (none dropped, none duplicated, none
invented), `assessment_plan_ref.content_hash` correctness, and byte-stability; a real-EPB
integration test runs the renderer over a genuine `build_assessment_plan(...)` output and checks
every real test case's `required_evidence` entries are represented.
"""

from __future__ import annotations

import copy

import pytest

from tools.assessment import (
    assessment_package_builder,
)
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.tests._package_builder import _AssessmentPackageBuildError, _build_real_plan

_RENDER_OPERATOR_TEST_SHEET = assessment_package_builder.render_operator_test_sheet
_RENDER_CONTROL_POINT_LIST = assessment_package_builder.render_control_point_list
_RENDER_EVIDENCE_REQUEST = assessment_package_builder.render_evidence_request

# --------------------------------------------------------------------------
# render_operator_test_sheet (Task 9) -- the first of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document (Overview point 1). Synthetic fixtures
# mirror `test_assessment_plan_schema.py`'s own minimal-valid-plan helpers, since this renderer's
# concern is projection shape, not planning semantics.
# --------------------------------------------------------------------------

_VALID_DIGEST = "sha256:" + "a" * 64
_OTHER_DIGEST = "sha256:" + "b" * 64


def _sheet_test_case(
    *,
    id_: str = "tc-arch-generate-normal-1",
    use_case_ref: str = "uc-arch-edit",
    with_preconditions: bool = True,
    with_gates: bool = True,
    control_points: list[str] | None = None,
) -> dict:
    test_case = {
        "id": id_,
        "title": "Generate ARXML from a normal reference project",
        "use_case_ref": use_case_ref,
        "input_class": "normal",
        "scope": {"layer": "architecture", "operation": "generate"},
        "criteria": ["D1.4"],
        "developer_instructions_ref": "docs/dev/generate-arxml.md",
        "operator_actions": ["Run the documented CLI generate command."],
        "control_points": (
            control_points
            if control_points is not None
            else ["Compare generated ARXML against the golden reference."]
        ),
        "expected_results": ["Generated ARXML is semantically equivalent to the reference."],
        "deterministic_checks": ["arxml-typed-graph-diff"],
        "identity_mapping_rule": "Exact reference identifiers required.",
        "unexpected_entity_policy": "forbid",
        "required_evidence": ["command-output", "exported-artifact"],
        "variant_ref": "var-normal-1",
        "path_ref": "cli-generate",
    }
    if with_preconditions:
        test_case["preconditions"] = ["Reference project checked out at the frozen commit."]
    if with_gates:
        test_case["gates"] = ["G1"]
    return test_case


def _sheet_finding() -> dict:
    return {
        "id": "finding-1",
        "finding_category": "assessability",
        "finding_status": "open",
        "affected_scope": [{"layer": "architecture", "operation": "generate"}],
        "source_refs": [{"ref_kind": "applicability-rule", "ref": "rule-1"}],
        "description": "Missing mandatory profile data for this claim.",
        "detected_by": "assessment_package_builder",
        "detected_at": "2026-07-27T00:00:00Z",
    }


def _sheet_coverage_gap() -> dict:
    return {
        "kind": "no-reference-facts",
        "detail": "No reference facts of any kind selected for this claim.",
        "layer": "architecture",
        "operation": "generate",
    }


def _sheet_plan(test_cases: list[dict] | None = None) -> dict:
    return {
        "scope_ref": {
            "profile_id": "profile-1",
            "layers": ["architecture"],
            "per_layer_operations": {"architecture": ["generate"]},
        },
        "reference_ref": {"reference_id": "widget", "version": "1.0.0"},
        "reference_input_ref": {
            "manifest_content_hash": _VALID_DIGEST,
            "payload_content_hash": _OTHER_DIGEST,
        },
        "planning_basis": {
            "layers_in_scope": ["architecture"],
            "per_layer_operations": {"architecture": ["generate"]},
            "generation_rules": {
                "id": "test-generation-rules",
                "version": "0.1.0",
                "content_hash": _VALID_DIGEST,
            },
            "applicability_matrix": {
                "id": "applicability-matrix",
                "version": "0.1.0",
                "content_hash": _OTHER_DIGEST,
            },
        },
        "test_cases": test_cases if test_cases is not None else [_sheet_test_case()],
        "assessability_findings": [_sheet_finding()],
        "coverage_gaps": [_sheet_coverage_gap()],
    }


def test_render_operator_test_sheet_rejects_schema_invalid_assessment_plan():
    invalid_plan = _sheet_plan()
    del invalid_plan["reference_ref"]
    with pytest.raises(_AssessmentPackageBuildError):
        _RENDER_OPERATOR_TEST_SHEET(invalid_plan)


def test_render_operator_test_sheet_projects_exact_shape_excluding_criteria_and_gates():
    plan = _sheet_plan([_sheet_test_case()])
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)

    assert len(sheet["test_cases"]) == 1
    entry = sheet["test_cases"][0]
    assert set(entry) == {
        "test_case_id",
        "use_case_ref",
        "scope",
        "operator_actions",
        "control_points",
        "preconditions",
        "identity_mapping_rule",
        "unexpected_entity_policy",
        "required_evidence",
    }
    source = plan["test_cases"][0]
    assert entry["test_case_id"] == source["id"]
    assert entry["use_case_ref"] == source["use_case_ref"]
    assert entry["scope"] == source["scope"]
    assert entry["operator_actions"] == source["operator_actions"]
    assert entry["control_points"] == source["control_points"]
    assert entry["preconditions"] == source["preconditions"]
    assert entry["identity_mapping_rule"] == source["identity_mapping_rule"]
    assert entry["unexpected_entity_policy"] == source["unexpected_entity_policy"]
    assert entry["required_evidence"] == source["required_evidence"]
    # criteria/gates/expected_results/deterministic_checks are assessor/oracle-facing -- never
    # projected onto the operator-facing sheet.
    assert "criteria" not in entry
    assert "gates" not in entry
    assert "expected_results" not in entry
    assert "deterministic_checks" not in entry
    assert "id" not in entry
    assert "title" not in entry


def test_render_operator_test_sheet_missing_preconditions_normalizes_to_empty_list():
    plan = _sheet_plan([_sheet_test_case(with_preconditions=False)])
    assert "preconditions" not in plan["test_cases"][0]
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)
    assert sheet["test_cases"][0]["preconditions"] == []


def test_render_operator_test_sheet_every_test_case_id_resolves_back_to_a_real_plan_entry():
    plan = _sheet_plan(
        [
            _sheet_test_case(id_="tc-1", use_case_ref="uc-1"),
            _sheet_test_case(id_="tc-2", use_case_ref="uc-1", with_gates=False),
        ]
    )
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)
    projected_ids = {entry["test_case_id"] for entry in sheet["test_cases"]}
    source_ids = {test_case["id"] for test_case in plan["test_cases"]}
    assert projected_ids == source_ids == {"tc-1", "tc-2"}


def test_render_operator_test_sheet_assessment_plan_ref_content_hash_matches_actual_digest():
    plan = _sheet_plan()
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)
    assert sheet["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}


def test_render_operator_test_sheet_scope_is_not_aliased_to_the_source_plan():
    plan = _sheet_plan()
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)
    plan_digest_before = canonical_json_digest(plan)
    sheet["test_cases"][0]["scope"]["layer"] = "mutated-layer"
    assert canonical_json_digest(plan) == plan_digest_before
    assert plan["test_cases"][0]["scope"]["layer"] != "mutated-layer"


def test_render_operator_test_sheet_byte_stable_across_two_calls():
    plan = _sheet_plan()
    sheet_1 = _RENDER_OPERATOR_TEST_SHEET(copy.deepcopy(plan))
    sheet_2 = _RENDER_OPERATOR_TEST_SHEET(copy.deepcopy(plan))
    assert canonical_json_digest(sheet_1) == canonical_json_digest(sheet_2)


def test_render_operator_test_sheet_no_test_cases_projects_an_empty_list():
    plan = _sheet_plan([])
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)
    assert sheet["test_cases"] == []


def test_real_epb_render_operator_test_sheet_projects_every_real_test_case(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "g0-chat-only"
    plan, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    sheet = _RENDER_OPERATOR_TEST_SHEET(plan)

    assert len(sheet["test_cases"]) == len(plan["test_cases"])
    projected_ids = [entry["test_case_id"] for entry in sheet["test_cases"]]
    source_ids = [test_case["id"] for test_case in plan["test_cases"]]
    assert projected_ids == source_ids
    for entry in sheet["test_cases"]:
        assert "criteria" not in entry
        assert "gates" not in entry
        assert "expected_results" not in entry
        assert "deterministic_checks" not in entry
    assert sheet["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}


# --------------------------------------------------------------------------
# render_control_point_list (Task 10) -- the second of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document. Reuses Task 9's `_sheet_plan`/
# `_sheet_test_case` synthetic fixtures.
# --------------------------------------------------------------------------


def test_render_control_point_list_rejects_schema_invalid_assessment_plan():
    invalid_plan = _sheet_plan()
    del invalid_plan["reference_ref"]
    with pytest.raises(_AssessmentPackageBuildError):
        _RENDER_CONTROL_POINT_LIST(invalid_plan)


def test_render_control_point_list_projects_exact_shape():
    plan = _sheet_plan([_sheet_test_case()])
    result = _RENDER_CONTROL_POINT_LIST(plan)

    assert len(result["control_points"]) == 1
    row = result["control_points"][0]
    assert set(row) == {"control_point", "test_case_id", "scope"}
    source = plan["test_cases"][0]
    assert row["control_point"] == source["control_points"][0]
    assert row["test_case_id"] == source["id"]
    assert row["scope"] == source["scope"]


def test_render_control_point_list_one_row_per_test_case_control_point_pair_none_dropped_or_duplicated():
    plan = _sheet_plan(
        [
            _sheet_test_case(
                id_="tc-1",
                control_points=["check A", "check B", "check C"],
            ),
            _sheet_test_case(id_="tc-2", control_points=["check D"]),
        ]
    )
    result = _RENDER_CONTROL_POINT_LIST(plan)

    assert len(result["control_points"]) == 4
    rows = [(row["test_case_id"], row["control_point"]) for row in result["control_points"]]
    assert rows == [
        ("tc-1", "check A"),
        ("tc-1", "check B"),
        ("tc-1", "check C"),
        ("tc-2", "check D"),
    ]
    # every row is unique (none duplicated) and every source control point is represented
    # (none dropped).
    assert len(set(rows)) == len(rows) == 4


def test_render_control_point_list_assessment_plan_ref_content_hash_matches_actual_digest():
    plan = _sheet_plan()
    result = _RENDER_CONTROL_POINT_LIST(plan)
    assert result["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}


def test_render_control_point_list_scope_is_not_aliased_to_the_source_plan():
    plan = _sheet_plan()
    result = _RENDER_CONTROL_POINT_LIST(plan)
    plan_digest_before = canonical_json_digest(plan)
    result["control_points"][0]["scope"]["layer"] = "mutated-layer"
    assert canonical_json_digest(plan) == plan_digest_before
    assert plan["test_cases"][0]["scope"]["layer"] != "mutated-layer"


def test_render_control_point_list_byte_stable_across_two_calls():
    plan = _sheet_plan()
    result_1 = _RENDER_CONTROL_POINT_LIST(copy.deepcopy(plan))
    result_2 = _RENDER_CONTROL_POINT_LIST(copy.deepcopy(plan))
    assert canonical_json_digest(result_1) == canonical_json_digest(result_2)


def test_render_control_point_list_no_test_cases_projects_an_empty_list():
    plan = _sheet_plan([])
    result = _RENDER_CONTROL_POINT_LIST(plan)
    assert result["control_points"] == []


def test_real_epb_render_control_point_list_one_row_per_real_control_point(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "g0-chat-only"
    plan, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    result = _RENDER_CONTROL_POINT_LIST(plan)

    expected_total = sum(len(tc["control_points"]) for tc in plan["test_cases"])
    assert len(result["control_points"]) == expected_total

    # rebuild the expected flattened rows directly from the source plan and compare in order --
    # proves none are dropped, none duplicated, and none invented.
    expected_rows = [
        (test_case["id"], control_point, canonical_json_digest(test_case["scope"]))
        for test_case in plan["test_cases"]
        for control_point in test_case["control_points"]
    ]
    actual_rows = [
        (row["test_case_id"], row["control_point"], canonical_json_digest(row["scope"]))
        for row in result["control_points"]
    ]
    assert actual_rows == expected_rows
    assert result["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}


# --------------------------------------------------------------------------
# render_evidence_request (Task 11) -- the third and last of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document. Groups every test case's
# `required_evidence[]` by `evidence_kind`, with a reverse `test_case_id` link back to each test
# case that requires it -- the assessor-facing "what evidence to collect, and for which test
# cases" list.
# --------------------------------------------------------------------------


def test_render_evidence_request_rejects_schema_invalid_assessment_plan():
    invalid_plan = _sheet_plan()
    del invalid_plan["reference_ref"]
    with pytest.raises(_AssessmentPackageBuildError):
        _RENDER_EVIDENCE_REQUEST(invalid_plan)


def test_render_evidence_request_projects_exact_shape():
    plan = _sheet_plan([_sheet_test_case()])
    result = _RENDER_EVIDENCE_REQUEST(plan)

    source = plan["test_cases"][0]
    assert set(result["evidence_requests"][0]) == {"evidence_kind", "test_case_ids"}
    kinds = [group["evidence_kind"] for group in result["evidence_requests"]]
    assert kinds == source["required_evidence"]
    for group in result["evidence_requests"]:
        assert group["test_case_ids"] == [source["id"]]


def test_render_evidence_request_groups_by_kind_with_reverse_test_case_id_links():
    plan = _sheet_plan(
        [
            _sheet_test_case(id_="tc-1", control_points=["check A"]),
            _sheet_test_case(id_="tc-2", control_points=["check B"]),
        ]
    )
    # both synthetic test cases share `required_evidence == ["command-output",
    # "exported-artifact"]` (see `_sheet_test_case`) -- each evidence_kind group should list both
    # test_case_ids, in test_cases[] order.
    result = _RENDER_EVIDENCE_REQUEST(plan)

    by_kind = {
        group["evidence_kind"]: group["test_case_ids"] for group in result["evidence_requests"]
    }
    assert by_kind == {
        "command-output": ["tc-1", "tc-2"],
        "exported-artifact": ["tc-1", "tc-2"],
    }


def test_render_evidence_request_evidence_kind_order_is_first_appearance_across_test_cases():
    plan = _sheet_plan(
        [
            _sheet_test_case(id_="tc-1", control_points=["check A"]),
        ]
    )
    plan["test_cases"][0]["required_evidence"] = ["log", "command-output"]
    plan["test_cases"].append(
        {
            **_sheet_test_case(id_="tc-2", control_points=["check B"]),
            "required_evidence": ["screenshot", "log"],
        }
    )
    result = _RENDER_EVIDENCE_REQUEST(plan)

    kinds = [group["evidence_kind"] for group in result["evidence_requests"]]
    assert kinds == ["log", "command-output", "screenshot"]


def test_render_evidence_request_every_required_evidence_entry_present_in_exactly_one_group_none_dropped_or_duplicated():
    plan = _sheet_plan(
        [
            _sheet_test_case(id_="tc-1", control_points=["check A"]),
            _sheet_test_case(id_="tc-2", control_points=["check B"]),
        ]
    )
    result = _RENDER_EVIDENCE_REQUEST(plan)

    # every (test_case, evidence_kind) pair implied by the source plan's `required_evidence[]`
    # appears in exactly one group's `test_case_ids[]` -- none dropped, none duplicated, none
    # invented.
    expected_pairs = {
        (test_case["id"], kind)
        for test_case in plan["test_cases"]
        for kind in test_case["required_evidence"]
    }
    actual_pairs = {
        (test_case_id, group["evidence_kind"])
        for group in result["evidence_requests"]
        for test_case_id in group["test_case_ids"]
    }
    assert actual_pairs == expected_pairs
    for group in result["evidence_requests"]:
        assert len(group["test_case_ids"]) == len(set(group["test_case_ids"]))
    assert len({group["evidence_kind"] for group in result["evidence_requests"]}) == len(
        result["evidence_requests"]
    )


def test_render_evidence_request_dedupes_a_test_case_whose_own_required_evidence_repeats_a_kind():
    # `test-case.schema.json` declares no `uniqueItems` on `required_evidence`, so a single test
    # case's own list is schema-legal even when it names the same evidence_kind twice. The
    # dedup guard (`if test_case_id not in test_case_ids`) must keep that test_case_id in its
    # group exactly once, not once per repeated occurrence in the source list.
    plan = _sheet_plan(
        [
            {
                **_sheet_test_case(id_="tc-1", control_points=["check A"]),
                "required_evidence": ["command-output", "command-output", "exported-artifact"],
            },
        ]
    )
    result = _RENDER_EVIDENCE_REQUEST(plan)

    by_kind = {
        group["evidence_kind"]: group["test_case_ids"] for group in result["evidence_requests"]
    }
    assert by_kind == {
        "command-output": ["tc-1"],
        "exported-artifact": ["tc-1"],
    }


def test_render_evidence_request_assessment_plan_ref_content_hash_matches_actual_digest():
    plan = _sheet_plan()
    result = _RENDER_EVIDENCE_REQUEST(plan)
    assert result["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}


def test_render_evidence_request_byte_stable_across_two_calls():
    plan = _sheet_plan()
    result_1 = _RENDER_EVIDENCE_REQUEST(copy.deepcopy(plan))
    result_2 = _RENDER_EVIDENCE_REQUEST(copy.deepcopy(plan))
    assert canonical_json_digest(result_1) == canonical_json_digest(result_2)


def test_render_evidence_request_no_test_cases_projects_an_empty_list():
    plan = _sheet_plan([])
    result = _RENDER_EVIDENCE_REQUEST(plan)
    assert result["evidence_requests"] == []


def test_real_epb_render_evidence_request_every_required_evidence_entry_represented(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    name = "g0-chat-only"
    plan, *_ = _build_real_plan(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    result = _RENDER_EVIDENCE_REQUEST(plan)

    expected_pairs = {
        (test_case["id"], kind)
        for test_case in plan["test_cases"]
        for kind in test_case["required_evidence"]
    }
    actual_pairs = {
        (test_case_id, group["evidence_kind"])
        for group in result["evidence_requests"]
        for test_case_id in group["test_case_ids"]
    }
    assert actual_pairs == expected_pairs
    assert result["assessment_plan_ref"] == {"content_hash": canonical_json_digest(plan)}
