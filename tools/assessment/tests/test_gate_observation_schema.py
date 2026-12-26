"""Tests for `tools/assessment/schemas/gate-observation.schema.json` (Task 10).

Per the plan's Technical Details / Decision #4: `gate_id`, `triggered`,
`determination_basis`, `affected_scope` (**always required**, regardless of
`triggered`), `primary_claim_effect`, optional `decision_state_cap`, optional
`dependent_tests: {refs[], status}` with `status` schema-pinned to the
literal `Blocked` via `if`/`then` + `const` whenever `dependent_tests` is
present, `reason` (**always required**), `evidence_refs` (**minItems: 1**),
**`performed_by` (required)**, optional `review`, `timestamp`.
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "gate-observation"


def _minimal_valid_observation() -> dict:
    return {
        "gate_id": "G1",
        "triggered": False,
        "determination_basis": "declared",
        "affected_scope": [
            {"use_case_id": "uc-1", "layer": "architecture", "operation": "generate"}
        ],
        "primary_claim_effect": "none",
        "reason": "No G1 concern detected for this scope.",
        "evidence_refs": ["evidence-1"],
        "performed_by": "participant-1",
        "timestamp": "2026-07-21T12:00:00Z",
    }


def _triggered_g4_observation() -> dict:
    observation = _minimal_valid_observation()
    observation.update(
        {
            "gate_id": "G4",
            "triggered": True,
            "primary_claim_effect": "none",
            "decision_state_cap": "Exploratory only",
            "dependent_tests": {"refs": ["tc-1"], "status": "Blocked"},
            "reason": "Artifact/evidence accessibility gap detected.",
        }
    )
    return observation


def _validate(observation: dict):
    return schema.validate_data(observation, SCHEMA_NAME, source_label="<test gate observation>")


def test_minimal_valid_observation_passes():
    result = _validate(_minimal_valid_observation())
    assert result.ok, result.format_report()


def test_triggered_g4_observation_with_dependent_tests_passes():
    result = _validate(_triggered_g4_observation())
    assert result.ok, result.format_report()


def test_observation_with_review_passes():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["review"] = {"reviewed_by": "participant-2", "execution_independent": True}
    result = _validate(observation)
    assert result.ok, result.format_report()


def test_scope_entry_with_only_use_case_id_passes():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["affected_scope"] = [{"use_case_id": "uc-1"}]
    result = _validate(observation)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# performed_by: required
# --------------------------------------------------------------------------


def test_missing_performed_by_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    del observation["performed_by"]
    result = _validate(observation)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# affected_scope, reason, evidence_refs: always required, regardless of triggered
# --------------------------------------------------------------------------


def test_missing_affected_scope_fails_when_not_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = False
    del observation["affected_scope"]
    result = _validate(observation)
    assert not result.ok


def test_missing_affected_scope_fails_when_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = True
    del observation["affected_scope"]
    result = _validate(observation)
    assert not result.ok


def test_empty_affected_scope_fails_min_items():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["affected_scope"] = []
    result = _validate(observation)
    assert not result.ok


def test_missing_reason_fails_when_not_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = False
    del observation["reason"]
    result = _validate(observation)
    assert not result.ok


def test_missing_reason_fails_when_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = True
    del observation["reason"]
    result = _validate(observation)
    assert not result.ok


def test_empty_evidence_refs_fails_when_not_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = False
    observation["evidence_refs"] = []
    result = _validate(observation)
    assert not result.ok


def test_empty_evidence_refs_fails_when_triggered():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["triggered"] = True
    observation["evidence_refs"] = []
    result = _validate(observation)
    assert not result.ok


def test_missing_evidence_refs_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    del observation["evidence_refs"]
    result = _validate(observation)
    assert not result.ok


# --------------------------------------------------------------------------
# dependent_tests.status is schema-pinned to the literal "Blocked" (if/then + const)
# --------------------------------------------------------------------------


def test_dependent_tests_status_not_blocked_fails():
    observation = copy.deepcopy(_triggered_g4_observation())
    observation["dependent_tests"]["status"] = "Pass"
    result = _validate(observation)
    assert not result.ok


def test_dependent_tests_status_fail_value_fails():
    observation = copy.deepcopy(_triggered_g4_observation())
    observation["dependent_tests"]["status"] = "Fail"
    result = _validate(observation)
    assert not result.ok


def test_dependent_tests_missing_refs_fails():
    observation = copy.deepcopy(_triggered_g4_observation())
    del observation["dependent_tests"]["refs"]
    result = _validate(observation)
    assert not result.ok


def test_dependent_tests_absent_does_not_force_status():
    # dependent_tests entirely absent -- no constraint on any status field applies.
    observation = copy.deepcopy(_minimal_valid_observation())
    assert "dependent_tests" not in observation
    result = _validate(observation)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# determination_basis: required and enum-checked
# --------------------------------------------------------------------------


def test_missing_determination_basis_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    del observation["determination_basis"]
    result = _validate(observation)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_unknown_determination_basis_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["determination_basis"] = "guessed"
    result = _validate(observation)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# gate_id / primary_claim_effect: enum-checked
# --------------------------------------------------------------------------


def test_unknown_gate_id_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["gate_id"] = "G9"
    result = _validate(observation)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_unknown_primary_claim_effect_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["primary_claim_effect"] = "warn"
    result = _validate(observation)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_scope_entry_missing_use_case_id_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["affected_scope"] = [{"layer": "architecture", "operation": "generate"}]
    result = _validate(observation)
    assert not result.ok


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["bogus"] = "nope"
    result = _validate(observation)
    assert not result.ok


def test_extra_property_on_scope_entry_fails():
    observation = copy.deepcopy(_minimal_valid_observation())
    observation["affected_scope"][0]["bogus"] = "nope"
    result = _validate(observation)
    assert not result.ok
