"""Tests for `tools/assessment/schema.py` (Task 4: structural JSON-Schema
validation helper with `FormatChecker` enabled).

Mirrors `tools/harness/schema.py`'s result shape (`SchemaValidationResult`/
`ValidationIssue`, `validate_data`/`validate_yaml_file`), adapted to this
package's schema-by-name-under-`schemas/` + offline-registry-for-`$ref`
conventions (see `resolver.py`). As of Task 4, `tools/assessment/schemas/`
does not exist yet (Task 5 onward populate it) -- so every fixture schema
here is a small inline dict, exercised directly through `validate_data`.

The most important assertion in this module is that an invalid `date-time`
string against a `format: date-time` fixture schema actually **fails**:
`jsonschema`'s `FormatChecker` registers no `date-time` checker unless
`rfc3339-validator` (or an equivalent) is importable in the environment --
see this plan's Context section ("Verified gap") and Task 12, which makes
that dependency an explicit, declared one in `pyproject.toml`/the lock file.
Without it physically installed, this test would silently pass for the wrong
reason (the value merely satisfying `type: string`) -- see this run's
progress log for how that gap was handled for Task 4.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment import resolver, schema

TIMESTAMPED_FIXTURE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "tag:tarandevich.org,2026:xavet:assessment:test-fixture:timestamped:v1",
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "collected_at": {"type": "string", "format": "date-time"},
    },
    "required": ["id", "collected_at"],
    "unevaluatedProperties": False,
}

VOCAB_REF_FIXTURE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "tag:tarandevich.org,2026:xavet:assessment:test-fixture:layer-ref:v1",
    "type": "object",
    "properties": {
        "layer": {
            "$ref": "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1#/$defs/sut_layer"
        },
    },
    "required": ["layer"],
    "unevaluatedProperties": False,
}


# --------------------------------------------------------------------------
# Result shape (mirrors tools/harness/schema.py)
# --------------------------------------------------------------------------


def test_validate_data_valid_document_ok_and_no_issues():
    result = schema.validate_data(
        {"id": "x", "collected_at": "2026-07-21T12:00:00Z"},
        TIMESTAMPED_FIXTURE_SCHEMA,
    )
    assert result.ok, result.format_report()
    assert result.issues == []


def test_validate_data_missing_required_field_fails_with_clear_error():
    result = schema.validate_data({"id": "x"}, TIMESTAMPED_FIXTURE_SCHEMA)
    assert not result.ok
    assert any(
        issue.validator == "required" and "collected_at" in issue.message for issue in result.issues
    ), result.format_report()


def test_validate_data_extra_property_fails_unevaluated_properties():
    result = schema.validate_data(
        {"id": "x", "collected_at": "2026-07-21T12:00:00Z", "bogus": 1},
        TIMESTAMPED_FIXTURE_SCHEMA,
    )
    assert not result.ok


def test_validation_issue_str_includes_location_and_message():
    result = schema.validate_data({"id": "x"}, TIMESTAMPED_FIXTURE_SCHEMA)
    assert not result.ok
    issue = result.issues[0]
    text = str(issue)
    assert issue.location in text
    assert issue.message in text


def test_result_format_report_pass_and_fail_shapes():
    ok_result = schema.validate_data(
        {"id": "x", "collected_at": "2026-07-21T12:00:00Z"}, TIMESTAMPED_FIXTURE_SCHEMA
    )
    assert ok_result.format_report().startswith("[PASS]")

    bad_result = schema.validate_data({"id": "x"}, TIMESTAMPED_FIXTURE_SCHEMA)
    assert bad_result.format_report().startswith("[FAIL]")


# --------------------------------------------------------------------------
# FormatChecker: the core Task 4 gap this task exists to close
# --------------------------------------------------------------------------


def test_invalid_date_time_string_fails_validation():
    """Proves FormatChecker is active and `format: date-time` is actually
    enforced, not just declared."""
    result = schema.validate_data(
        {"id": "x", "collected_at": "NOT-A-DATETIME"}, TIMESTAMPED_FIXTURE_SCHEMA
    )
    assert not result.ok, (
        "invalid date-time string was accepted -- FormatChecker has no "
        "date-time checker registered (rfc3339-validator not importable "
        "in this environment)"
    )
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_valid_date_time_string_passes():
    result = schema.validate_data(
        {"id": "x", "collected_at": "2026-07-21T12:00:00+00:00"}, TIMESTAMPED_FIXTURE_SCHEMA
    )
    assert result.ok, result.format_report()


def test_format_checker_has_date_time_checker_registered():
    """Direct, minimal proof the dependency is actually installed and active
    in the environment these tests run in -- independent of any particular
    schema, so a future regression here fails fast with an unambiguous
    message rather than a confusing downstream schema-test failure."""
    from jsonschema import FormatChecker

    assert "date-time" in FormatChecker().checkers, (
        "rfc3339-validator (or an equivalent) is not installed in this "
        "environment -- jsonschema's FormatChecker registers no date-time "
        "checker without it, so format: date-time is silently unenforced"
    )


# --------------------------------------------------------------------------
# $ref resolution through the offline registry (resolver.py)
# --------------------------------------------------------------------------


def test_validate_data_resolves_vocabulary_ref_offline():
    result = schema.validate_data({"layer": "architecture"}, VOCAB_REF_FIXTURE_SCHEMA)
    assert result.ok, result.format_report()


def test_validate_data_rejects_value_outside_vocabulary_enum():
    result = schema.validate_data({"layer": "not-a-real-layer"}, VOCAB_REF_FIXTURE_SCHEMA)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Named-schema loading (schemas/ directory; empty until Task 5)
# --------------------------------------------------------------------------


def test_load_schema_unknown_name_raises_schema_not_found_error():
    with pytest.raises(schema.SchemaNotFoundError):
        schema.load_schema("does-not-exist")


# --------------------------------------------------------------------------
# validate_yaml_file: end-to-end through a real YAML file on disk
# --------------------------------------------------------------------------


def test_validate_yaml_file_valid_document_passes(tmp_path):
    yaml_path = tmp_path / "doc.yaml"
    yaml_path.write_text(
        yaml.safe_dump({"id": "x", "collected_at": "2026-07-21T12:00:00Z"}),
        encoding="utf-8",
    )
    result = schema.validate_yaml_file(yaml_path, TIMESTAMPED_FIXTURE_SCHEMA)
    assert result.ok, result.format_report()
    assert result.source_label == str(yaml_path)


def test_validate_yaml_file_missing_file_reports_clear_error():
    result = schema.validate_yaml_file(Path("/nonexistent/doc.yaml"), TIMESTAMPED_FIXTURE_SCHEMA)
    assert not result.ok
    assert "not found" in result.format_report()


def test_validate_yaml_file_bad_yaml_reports_clear_error(tmp_path):
    yaml_path = tmp_path / "broken.yaml"
    yaml_path.write_text("id: [unterminated", encoding="utf-8")
    result = schema.validate_yaml_file(yaml_path, TIMESTAMPED_FIXTURE_SCHEMA)
    assert not result.ok
    assert any(issue.validator == "yaml-parse" for issue in result.issues)


def test_the_registry_is_built_once_however_many_documents_are_validated(monkeypatch):
    """Parsing the vocabulary on every validation once made up most of the test suite's run time."""
    parses = []
    original = resolver._load_vocabulary_schema
    monkeypatch.setattr(resolver, "_load_vocabulary_schema", lambda: parses.append(1) or original())
    resolver.build_registry.cache_clear()
    for _ in range(3):
        schema.validate_data({}, "assessment-session")
    assert len(parses) == 1
