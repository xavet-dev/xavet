"""Tests for `tools/assessment/applicability.py` (Task 6).

Per the plan's Decision #3, `applicability.py` checks **absence** only:
empty `paths`, missing `instructions_ref`, missing `use_case_refs`, and a
missing `authority_map` entry for a declared applicable claim x use case.
It never reports a contradiction (that is `profile_invariants.py`'s job --
see `test_profile_invariants.py`'s cross-boundary tests), and a complete
claim that only fails a gate (mandatory operation, `optional-ai-assisted`
only path) produces zero findings here -- that is G0's territory.

Also covers Decision #7's attribution step: `to_finding(...)` output must
validate against `finding.schema.json`.
"""

from __future__ import annotations

import copy
import dataclasses

from tools.assessment import applicability, assessment_planner, catalog_loader, schema
from tools.assessment.tests import _epb_selection

FINDING_SCHEMA_NAME = "finding"


def _narrative(summary: str = "some narrative text") -> dict:
    return {"summary": summary}


def _minimal_valid_profile() -> dict:
    """A clean profile: one use case, one applicable+mandatory claim with a
    single `mandatory-no-llm` path, and a matching authority entry -- no
    assessability findings."""
    return {
        "profile_id": "profile-minimal",
        "sut_identity": {"name": "Example SUT"},
        "configuration_baseline": _narrative(),
        "system_boundary": _narrative(),
        "use_cases": [
            {
                "use_case_id": "uc-arch-edit",
                "title": "Edit architecture",
                "lifecycle_stage": "production",
                "users": ["architect"],
                "inputs": ["ARXML"],
                "outputs": ["ARXML"],
                "consequence_of_error": "Incorrect composition shipped downstream.",
                "target_asil": "QM",
                "prohibited_uses": [],
            }
        ],
        "authority_map": [
            {
                "use_case_ref": "uc-arch-edit",
                "layer": "architecture",
                "operation": "generate",
                "authority_level": "A3",
            }
        ],
        "ownership_map": _narrative(),
        "authoritative_sources": _narrative(),
        "ai_model_agent_boundary": _narrative(),
        "deterministic_validators": _narrative(),
        "failure_behavior_notes": _narrative(),
        "evidence_log_accessibility": _narrative(),
        "recovery_and_reproducibility": _narrative(),
        "identity_conventions": _narrative(),
        "licenses_and_dependencies": _narrative(),
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": True,
                        "mandatory": True,
                        "use_case_refs": ["uc-arch-edit"],
                        "instructions_ref": "docs/dev/generate-arxml.md",
                        "import_export_formats": ["ARXML"],
                        "unsupported_or_lossy_transformations": [],
                        "paths": [
                            {
                                "path_id": "cli-generate",
                                "path_class": "mandatory-no-llm",
                                "entrypoint": "arxml-gen --config ...",
                                "tool_ref": "arxml-gen v2.3",
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _rule_ids(drafts) -> list[str]:
    ids = []
    for draft in drafts:
        for ref in draft.source_refs:
            if ref["ref_kind"] == "applicability-rule":
                ids.append(ref["ref"])
    return ids


# --------------------------------------------------------------------------
# Clean profile -> no drafts
# --------------------------------------------------------------------------


def test_clean_profile_produces_no_drafts():
    drafts = applicability.find_missing_mandatory_fields(_minimal_valid_profile())
    assert drafts == []


# --------------------------------------------------------------------------
# Applicable operation with empty paths -> assessability draft
# --------------------------------------------------------------------------


def test_applicable_operation_with_empty_paths_produces_draft():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert applicability.RULE_EMPTY_PATHS in _rule_ids(drafts)
    draft = next(d for d in drafts if d.finding_category == "assessability")
    assert draft.affected_scope == [{"layer": "architecture", "operation": "generate"}]


# --------------------------------------------------------------------------
# Applicable claim missing instructions_ref -> assessability draft
# --------------------------------------------------------------------------


def test_applicable_claim_missing_instructions_ref_produces_draft():
    profile = copy.deepcopy(_minimal_valid_profile())
    del profile["layers"][0]["operations"][0]["instructions_ref"]
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert applicability.RULE_MISSING_INSTRUCTIONS_REF in _rule_ids(drafts)


# --------------------------------------------------------------------------
# Claim without use_case_refs -> assessability draft, scoped by
# layer/operation only (no use_case_id available)
# --------------------------------------------------------------------------


def test_claim_without_use_case_refs_produces_draft_scoped_by_layer_operation_only():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["use_case_refs"] = []
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert applicability.RULE_MISSING_USE_CASE_REFS in _rule_ids(drafts)
    draft = next(
        d
        for d in drafts
        for ref in d.source_refs
        if ref.get("ref") == applicability.RULE_MISSING_USE_CASE_REFS
    )
    assert draft.affected_scope == [{"layer": "architecture", "operation": "generate"}]
    assert "use_case_id" not in draft.affected_scope[0]


def test_claim_with_absent_use_case_refs_key_also_produces_draft():
    profile = copy.deepcopy(_minimal_valid_profile())
    del profile["layers"][0]["operations"][0]["use_case_refs"]
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert applicability.RULE_MISSING_USE_CASE_REFS in _rule_ids(drafts)


# --------------------------------------------------------------------------
# Declared applicable claim x use case with no authority entry -> draft
# --------------------------------------------------------------------------


def test_declared_claim_with_no_authority_entry_produces_draft():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"] = []
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert applicability.RULE_MISSING_AUTHORITY_ENTRY in _rule_ids(drafts)
    draft = next(
        d
        for d in drafts
        for ref in d.source_refs
        if ref.get("ref") == applicability.RULE_MISSING_AUTHORITY_ENTRY
    )
    assert draft.affected_scope == [
        {"use_case_id": "uc-arch-edit", "layer": "architecture", "operation": "generate"}
    ]


# --------------------------------------------------------------------------
# Complete mandatory operation, only optional-ai-assisted path -> ZERO drafts
# --------------------------------------------------------------------------


def test_complete_mandatory_operation_with_only_optional_ai_assisted_path_produces_zero_drafts():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = [
        {
            "path_id": "chat-generate",
            "path_class": "optional-ai-assisted",
            "entrypoint": "chat: 'generate ARXML for ...'",
            "tool_ref": "assistant",
        }
    ]
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert drafts == [], "a complete-but-gate-failing claim is G0's territory, not applicability's"


# --------------------------------------------------------------------------
# applicable: false operations produce nothing
# --------------------------------------------------------------------------


def test_inapplicable_operation_produces_no_drafts_even_when_incomplete():
    profile = copy.deepcopy(_minimal_valid_profile())
    op = profile["layers"][0]["operations"][0]
    op["applicable"] = False
    op["mandatory"] = False
    op["paths"] = []
    del op["instructions_ref"]
    op["use_case_refs"] = []
    drafts = applicability.find_missing_mandatory_fields(profile)
    assert drafts == []


# --------------------------------------------------------------------------
# Determinism: same profile -> same drafts, no ids/timestamps
# --------------------------------------------------------------------------


def test_drafts_are_deterministic_across_calls():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    first = applicability.find_missing_mandatory_fields(profile)
    second = applicability.find_missing_mandatory_fields(profile)
    assert first == second


def test_finding_draft_has_no_id_or_timestamp_fields():
    draft_fields = applicability.FindingDraft.__dataclass_fields__
    assert "id" not in draft_fields
    assert "detected_by" not in draft_fields
    assert "detected_at" not in draft_fields


def test_draft_cites_rule_id_and_profile_pointer_in_source_refs():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    drafts = applicability.find_missing_mandatory_fields(profile)
    draft = drafts[0]
    ref_kinds = {ref["ref_kind"] for ref in draft.source_refs}
    assert ref_kinds == {"applicability-rule", "profile-pointer"}
    pointer_ref = next(ref for ref in draft.source_refs if ref["ref_kind"] == "profile-pointer")
    assert pointer_ref["ref"] == "layers[0].operations[0]"


# --------------------------------------------------------------------------
# Attribution: to_finding(...) output validates against finding.schema.json
# --------------------------------------------------------------------------


def test_to_finding_output_validates_against_finding_schema():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]

    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )

    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert result.ok, result.format_report()


def test_to_finding_requires_detected_by_and_detected_at():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]
    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    del record["detected_by"]
    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert not result.ok

    record2 = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    del record2["detected_at"]
    result2 = schema.validate_data(record2, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert not result2.ok


def test_to_finding_affected_scope_satisfies_anyof():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["use_case_refs"] = []
    draft = next(
        d
        for d in applicability.find_missing_mandatory_fields(profile)
        for ref in d.source_refs
        if ref.get("ref") == applicability.RULE_MISSING_USE_CASE_REFS
    )
    record = applicability.to_finding(
        draft,
        finding_id="finding-002",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    # scoped by layer/operation only -- still satisfies the anyOf (no use_case_id required)
    assert record["affected_scope"] == [{"layer": "architecture", "operation": "generate"}]
    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert result.ok, result.format_report()


def test_to_finding_invalid_datetime_fails_format_check():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]
    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="NOT-A-DATETIME",
    )
    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert not result.ok, "invalid detected_at must fail format:date-time"


# --------------------------------------------------------------------------
# criterion_refs: non-empty strings, existence checked in code (not by
# schema) -- mirrors test-case.schema.json's `criteria` field (Task 9's
# `catalog_loader.unknown_criterion_refs`/`known_criterion_ids`), per the
# plan's Technical Details finding.schema.json bullet: "criterion_refs
# (checked against criteria.yaml)".
# --------------------------------------------------------------------------


def _finding_draft_with_criterion_refs(criterion_refs: list[str]) -> applicability.FindingDraft:
    return applicability.FindingDraft(
        finding_category="assessability",
        affected_scope=[{"layer": "architecture", "operation": "generate"}],
        description="some finding",
        source_refs=[{"ref_kind": "applicability-rule", "ref": applicability.RULE_EMPTY_PATHS}],
        criterion_refs=criterion_refs,
    )


def test_finding_with_nonexistent_criterion_ref_passes_schema_but_fails_code_level_check():
    """`finding.schema.json`'s `criterion_refs` items are only checked as non-empty strings; a
    criterion id that does not exist in `criteria.yaml` is NOT a schema error -- it is caught by
    `catalog_loader.unknown_criterion_refs`, the same code-level check Task 9 added for
    `test-case.schema.json`'s `criteria` field."""
    draft = _finding_draft_with_criterion_refs(["NOT-A-REAL-CRITERION-ID"])
    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert result.ok, result.format_report()

    unknown = catalog_loader.unknown_criterion_refs(record["criterion_refs"])
    assert unknown == ["NOT-A-REAL-CRITERION-ID"]


def test_finding_with_real_criterion_ids_passes_code_level_check():
    draft = _finding_draft_with_criterion_refs(["D1.4", "DQ-10"])
    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    result = schema.validate_data(record, FINDING_SCHEMA_NAME, source_label="<test finding>")
    assert result.ok, result.format_report()

    unknown = catalog_loader.unknown_criterion_refs(record["criterion_refs"])
    assert unknown == []


def test_to_finding_source_refs_are_typed_correctly():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]
    record = applicability.to_finding(
        draft,
        finding_id="finding-001",
        detected_by="assessor-1",
        detected_at="2026-07-21T00:00:00Z",
    )
    for source_ref in record["source_refs"]:
        assert source_ref["ref_kind"] in {
            "test-case",
            "operator-checkpoint",
            "gate-observation",
            "applicability-rule",
            "profile-pointer",
        }


# --------------------------------------------------------------------------
# finding_draft_key (M2c2 Decision #5): a stable, deterministic identity for an unattributed
# FindingDraft, keying caller-supplied `finding_attribution`. Full, untruncated
# canonical_json_digest suffix -- collision-resistant, never described as collision-free.
# --------------------------------------------------------------------------


def test_finding_draft_key_is_deterministic_across_calls():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]
    assert applicability.finding_draft_key(draft) == applicability.finding_draft_key(draft)


def test_finding_draft_key_suffix_is_the_full_untruncated_canonical_json_digest():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["paths"] = []
    draft = applicability.find_missing_mandatory_fields(profile)[0]

    key = applicability.finding_draft_key(draft)
    expected_digest = applicability._canonical_json_digest(dataclasses.asdict(draft))

    assert key.endswith(expected_digest)
    assert expected_digest.startswith("sha256:")
    # No 16-hex slicing anywhere: the suffix is the full "sha256:" + 64 hex digits.
    assert len(expected_digest) == len("sha256:") + 64


def test_finding_draft_key_distinct_for_incomplete_profile_epb_fixtures(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """The real `incomplete-profile` EPB fixture produces exactly three distinct FindingDrafts
    (per `test_assessment_planner_epb.py`'s
    `test_incomplete_profile_produces_exactly_three_finding_drafts`) -- their finding_draft_keys
    must be pairwise distinct."""
    profile = _epb_selection.load_profile("incomplete-profile")
    result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
    )
    drafts = result["assessability_finding_drafts"]
    assert len(drafts) == 3

    keys = [applicability.finding_draft_key(draft) for draft in drafts]
    assert len(set(keys)) == 3


def test_finding_draft_key_distinct_for_drafts_sharing_prefix_but_differing_description():
    base = applicability.FindingDraft(
        finding_category="assessability",
        affected_scope=[{"layer": "architecture", "operation": "generate"}],
        description="first description",
        source_refs=[{"ref_kind": "applicability-rule", "ref": applicability.RULE_EMPTY_PATHS}],
    )
    other = dataclasses.replace(base, description="a completely different description")

    key_base = applicability.finding_draft_key(base)
    key_other = applicability.finding_draft_key(other)

    # Same readable prefix (same rule id/layer/operation)...
    assert key_base.split("--")[:3] == key_other.split("--")[:3]
    # ...but distinct overall, since the digest covers the whole draft content.
    assert key_base != key_other


def test_finding_draft_key_distinct_for_drafts_sharing_prefix_but_differing_criterion_refs():
    base = applicability.FindingDraft(
        finding_category="assessability",
        affected_scope=[{"layer": "architecture", "operation": "generate"}],
        description="same description",
        source_refs=[{"ref_kind": "applicability-rule", "ref": applicability.RULE_EMPTY_PATHS}],
        criterion_refs=["D1.4"],
    )
    other = dataclasses.replace(base, criterion_refs=["D1.4", "DQ-10"])

    key_base = applicability.finding_draft_key(base)
    key_other = applicability.finding_draft_key(other)

    assert key_base.split("--")[:3] == key_other.split("--")[:3]
    assert key_base != key_other
