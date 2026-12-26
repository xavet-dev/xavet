"""Tests for `tools/assessment/schemas/participant.schema.json` (Task 8).

Per the plan's Technical Details: `participant.schema.json` records id, name,
`organization`, `roles` (`participant_role` enum members), and
`declared_independence: {organizationally_independent_of_sut_vendor,
relationship_to_sut, notes}` -- the participant register required by
`docs/assessment-report-template.md` (organization + declared independence).
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "participant"


def _minimal_valid_participant() -> dict:
    return {
        "id": "participant-1",
        "name": "Jane Operator",
        "organization": "Assessor Org",
        "roles": ["operator"],
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": True,
            "relationship_to_sut": "No commercial relationship with the SUT vendor.",
        },
    }


def _validate(participant: dict):
    return schema.validate_data(participant, SCHEMA_NAME, source_label="<test participant>")


def test_minimal_valid_participant_passes():
    result = _validate(_minimal_valid_participant())
    assert result.ok, result.format_report()


def test_declared_independence_with_notes_passes():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["declared_independence"]["notes"] = "Previously consulted on an unrelated project."
    result = _validate(participant)
    assert result.ok, result.format_report()


def test_multiple_roles_pass():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["roles"] = ["operator", "reviewer"]
    result = _validate(participant)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


def test_missing_id_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["id"]
    result = _validate(participant)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_name_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["name"]
    result = _validate(participant)
    assert not result.ok


def test_missing_organization_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["organization"]
    result = _validate(participant)
    assert not result.ok


def test_missing_roles_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["roles"]
    result = _validate(participant)
    assert not result.ok


def test_empty_roles_array_fails_min_items():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["roles"] = []
    result = _validate(participant)
    assert not result.ok


def test_missing_declared_independence_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["declared_independence"]
    result = _validate(participant)
    assert not result.ok


def test_declared_independence_missing_relationship_to_sut_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["declared_independence"]["relationship_to_sut"]
    result = _validate(participant)
    assert not result.ok


def test_declared_independence_missing_organizationally_independent_flag_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    del participant["declared_independence"]["organizationally_independent_of_sut_vendor"]
    result = _validate(participant)
    assert not result.ok


# --------------------------------------------------------------------------
# Unknown participant_role fails (via $ref into vocabulary.yaml's enum)
# --------------------------------------------------------------------------


def test_unknown_participant_role_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["roles"] = ["not-a-real-role"]
    result = _validate(participant)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["bogus"] = "nope"
    result = _validate(participant)
    assert not result.ok


def test_extra_property_on_declared_independence_fails():
    participant = copy.deepcopy(_minimal_valid_participant())
    participant["declared_independence"]["bogus"] = "nope"
    result = _validate(participant)
    assert not result.ok
