"""Tests for `tools/assessment/schemas/evidence-reference.schema.json` (Task 8).

Per the plan's Technical Details / Decision #8: `kind` is a vocabulary enum
(`evidence_kind`), `hash` matches `^sha256:[0-9a-f]{64}$`, and `collected_at`
is `format: date-time` -- so evidence references are reproducible and
timestamped, and `schema.py`'s `FormatChecker` (Task 4) actually enforces the
timestamp format here, not just declares it.
"""

from __future__ import annotations

import copy

from tools.assessment import schema

SCHEMA_NAME = "evidence-reference"

VALID_HASH = "sha256:" + "a" * 64


def _minimal_valid_evidence_reference() -> dict:
    return {
        "id": "evidence-1",
        "kind": "command-output",
        "locator": "artifacts/run-1/stdout.log",
        "hash": VALID_HASH,
        "collected_by": "participant-1",
        "collected_at": "2026-07-21T12:00:00Z",
    }


def _validate(evidence_reference: dict):
    return schema.validate_data(
        evidence_reference, SCHEMA_NAME, source_label="<test evidence reference>"
    )


def test_minimal_valid_evidence_reference_passes():
    result = _validate(_minimal_valid_evidence_reference())
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


def test_missing_id_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["id"]
    result = _validate(evidence_reference)
    assert not result.ok


def test_missing_kind_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["kind"]
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_missing_locator_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["locator"]
    result = _validate(evidence_reference)
    assert not result.ok


def test_missing_hash_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["hash"]
    result = _validate(evidence_reference)
    assert not result.ok


def test_missing_collected_by_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["collected_by"]
    result = _validate(evidence_reference)
    assert not result.ok


def test_missing_collected_at_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    del evidence_reference["collected_at"]
    result = _validate(evidence_reference)
    assert not result.ok


# --------------------------------------------------------------------------
# kind: unknown evidence_kind fails (via $ref into vocabulary.yaml's enum)
# --------------------------------------------------------------------------


def test_unknown_kind_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["kind"] = "not-a-real-kind"
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# hash: must match ^sha256:[0-9a-f]{64}$
# --------------------------------------------------------------------------


def test_malformed_hash_wrong_prefix_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["hash"] = "md5:" + "a" * 32
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_malformed_hash_too_short_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["hash"] = "sha256:" + "a" * 10
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_malformed_hash_uppercase_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["hash"] = "sha256:" + "A" * 64
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# collected_at: must be format: date-time (FormatChecker enforced)
# --------------------------------------------------------------------------


def test_malformed_collected_at_fails_date_time_format():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["collected_at"] = "NOT-A-DATETIME"
    result = _validate(evidence_reference)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_valid_collected_at_with_offset_passes():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["collected_at"] = "2026-07-21T12:00:00+02:00"
    result = _validate(evidence_reference)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Closedness: unevaluatedProperties: false
# --------------------------------------------------------------------------


def test_extra_top_level_property_fails():
    evidence_reference = copy.deepcopy(_minimal_valid_evidence_reference())
    evidence_reference["bogus"] = "nope"
    result = _validate(evidence_reference)
    assert not result.ok
