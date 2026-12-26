"""Tests for `tools/assessment/profile_invariants.py` (Task 6).

Per the plan's Decision #3, `profile_invariants.py` checks **contradictions
only**: duplicate ids, dangling refs, duplicate/undeclared authority
entries. The *absence* of an authority entry for a declared applicable claim
x use case is deliberately **not** an invariant error -- that is
`applicability.py`'s job (see `test_applicability.py`, and the cross-boundary
tests at the bottom of this file) -- so no condition is ever reported by
both modules.
"""

from __future__ import annotations

import copy

from tools.assessment import applicability, profile_invariants


def _narrative(summary: str = "some narrative text") -> dict:
    return {"summary": summary}


def _minimal_valid_profile() -> dict:
    """A clean profile: one use case, one applicable+mandatory claim with a
    single `mandatory-no-llm` path, and a matching authority entry -- no
    invariant errors, no assessability findings."""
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


def _check(profile: dict) -> list:
    return profile_invariants.check_invariants(profile)


# --------------------------------------------------------------------------
# Clean profile
# --------------------------------------------------------------------------


def test_clean_profile_has_no_invariant_errors():
    issues = _check(_minimal_valid_profile())
    assert issues == []


# --------------------------------------------------------------------------
# Duplicate use_case_id -> hard error
# --------------------------------------------------------------------------


def test_duplicate_use_case_id_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    duplicate = copy.deepcopy(profile["use_cases"][0])
    profile["use_cases"].append(duplicate)
    issues = _check(profile)
    assert any(issue.validator == "unique-use-case-id" for issue in issues)


# --------------------------------------------------------------------------
# Dangling use_case_refs / authority_map.use_case_ref -> hard error
# --------------------------------------------------------------------------


def test_dangling_use_case_refs_on_operation_claim_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["use_case_refs"] = ["uc-does-not-exist"]
    issues = _check(profile)
    assert any(issue.validator == "dangling-use-case-ref" for issue in issues)


def test_dangling_authority_map_use_case_ref_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"][0]["use_case_ref"] = "uc-does-not-exist"
    issues = _check(profile)
    assert any(issue.validator == "dangling-use-case-ref" for issue in issues)


# --------------------------------------------------------------------------
# Two authority entries for the same (use_case_ref, layer, operation) -> hard error
# --------------------------------------------------------------------------


def test_duplicate_authority_entry_for_same_triple_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"].append(copy.deepcopy(profile["authority_map"][0]))
    issues = _check(profile)
    assert any(issue.validator == "duplicate-authority-entry" for issue in issues)


# --------------------------------------------------------------------------
# Authority entry pointing at an undeclared claim -> hard error
# --------------------------------------------------------------------------


def test_authority_entry_pointing_at_undeclared_claim_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"][0]["operation"] = "delete"
    issues = _check(profile)
    assert any(issue.validator == "undeclared-claim" for issue in issues)


# --------------------------------------------------------------------------
# Duplicate (layer, operation) claims / duplicate path_id -> hard error
# --------------------------------------------------------------------------


def test_duplicate_layer_operation_claim_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"].append(copy.deepcopy(profile["layers"][0]))
    issues = _check(profile)
    assert any(issue.validator == "unique-operation-claim" for issue in issues)


def test_duplicate_path_id_within_claim_is_hard_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    path = profile["layers"][0]["operations"][0]["paths"][0]
    profile["layers"][0]["operations"][0]["paths"].append(copy.deepcopy(path))
    issues = _check(profile)
    assert any(issue.validator == "unique-path-id" for issue in issues)


# --------------------------------------------------------------------------
# Missing authority entry (absence, not contradiction) -> NO invariant error
# --------------------------------------------------------------------------


def test_missing_authority_entry_for_declared_claim_is_not_an_invariant_error():
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"] = []
    issues = _check(profile)
    assert issues == [], (
        "a missing authority entry for a declared applicable claim x use case is "
        "applicability.py's job, never profile_invariants.py's"
    )


# --------------------------------------------------------------------------
# No-double-reporting boundary: the same underlying condition never surfaces
# from both profile_invariants.py and applicability.py.
# --------------------------------------------------------------------------


def test_dangling_use_case_ref_reported_only_by_invariants_not_applicability():
    """A dangling use_case_refs entry is profile_invariants.py's hard error;
    applicability.py must skip it entirely (never re-report it as a missing
    authority entry)."""
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["layers"][0]["operations"][0]["use_case_refs"] = ["uc-does-not-exist"]

    invariant_issues = _check(profile)
    assert any(issue.validator == "dangling-use-case-ref" for issue in invariant_issues)

    drafts = applicability.find_missing_mandatory_fields(profile)
    assert drafts == [], "applicability.py must not report a dangling ref as a missing entry"


def test_missing_authority_entry_reported_only_by_applicability_not_invariants():
    """A missing (not dangling) authority entry is applicability.py's
    assessability finding; profile_invariants.py must not also flag it."""
    profile = copy.deepcopy(_minimal_valid_profile())
    profile["authority_map"] = []

    invariant_issues = _check(profile)
    assert invariant_issues == []

    drafts = applicability.find_missing_mandatory_fields(profile)
    assert any(
        ref["ref"] == "missing-authority-entry"
        for draft in drafts
        for ref in draft.source_refs
        if ref["ref_kind"] == "applicability-rule"
    )
