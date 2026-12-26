"""Tests for `tools/assessment/schemas/operator-checkpoint.schema.json` (Task 10).

Per the plan's Technical Details: checkpoint id, test-case ref, `status`
(`test_status` enum), **`performed_by` (required)**, optional
`review {reviewed_by, execution_independent}`, `timestamp`
(`format: date-time`), evidence refs, notes.
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "operator-checkpoint"


def _minimal_valid_checkpoint() -> dict:
    return {
        "checkpoint_id": "chk-1",
        "test_case_ref": "tc-1",
        "status": "Pass",
        "performed_by": "participant-1",
        "timestamp": "2026-07-21T12:00:00Z",
    }


def _validate(checkpoint: dict):
    return schema.validate_data(checkpoint, SCHEMA_NAME, source_label="<test checkpoint>")


def test_minimal_valid_checkpoint_passes():
    result = _validate(_minimal_valid_checkpoint())
    assert result.ok, result.format_report()


def test_checkpoint_with_review_passes():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["review"] = {"reviewed_by": "participant-2", "execution_independent": True}
    result = _validate(checkpoint)
    assert result.ok, result.format_report()


def test_checkpoint_with_evidence_refs_and_notes_passes():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["evidence_refs"] = ["evidence-1"]
    checkpoint["notes"] = "Ran clean."
    result = _validate(checkpoint)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


def test_missing_checkpoint_id_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    del checkpoint["checkpoint_id"]
    result = _validate(checkpoint)
    assert not result.ok


def test_missing_test_case_ref_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    del checkpoint["test_case_ref"]
    result = _validate(checkpoint)
    assert not result.ok


def test_missing_status_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    del checkpoint["status"]
    result = _validate(checkpoint)
    assert not result.ok


def test_missing_performed_by_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    del checkpoint["performed_by"]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_timestamp_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    del checkpoint["timestamp"]
    result = _validate(checkpoint)
    assert not result.ok


# --------------------------------------------------------------------------
# status: unknown test_status fails (via $ref into vocabulary.yaml's enum)
# --------------------------------------------------------------------------


def test_unknown_status_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["status"] = "not-a-real-status"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# review: both sub-fields required when present
# --------------------------------------------------------------------------


def test_review_missing_reviewed_by_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["review"] = {"execution_independent": True}
    result = _validate(checkpoint)
    assert not result.ok


def test_review_missing_execution_independent_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["review"] = {"reviewed_by": "participant-2"}
    result = _validate(checkpoint)
    assert not result.ok


def test_review_extra_property_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["review"] = {
        "reviewed_by": "participant-2",
        "execution_independent": True,
        "bogus": "nope",
    }
    result = _validate(checkpoint)
    assert not result.ok


# --------------------------------------------------------------------------
# timestamp: must be format: date-time (FormatChecker enforced)
# --------------------------------------------------------------------------


def test_malformed_timestamp_fails_date_time_format():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["timestamp"] = "NOT-A-DATETIME"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    checkpoint = copy.deepcopy(_minimal_valid_checkpoint())
    checkpoint["bogus"] = "nope"
    result = _validate(checkpoint)
    assert not result.ok
