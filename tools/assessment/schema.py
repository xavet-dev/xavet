"""Structural JSON-Schema validation for `tools/assessment/`'s documents.

Mirrors `tools/harness/schema.py`'s result shape (`SchemaValidationResult`/
`ValidationIssue`, `validate_data`/`validate_yaml_file`), adapted to this
package's conventions:

- a schema may be given either **by name** (loaded from
  `schemas/<name>.schema.json` via `importlib.resources`, packaging-safe --
  same approach as `resolver.py`) or as an **already-loaded dict** (useful
  for small inline/fixture schemas in tests, and the only option available
  before Task 5 populates `schemas/`);
- `$ref`s resolve through the offline registry built by
  `resolver.build_registry()` (vocabulary + `schemas/*.json`, fail-closed for
  anything unregistered) -- never a live/network lookup;
- `jsonschema.FormatChecker()` is always passed to the validator, so
  `format: date-time` (evidence timestamps, gate-observation timestamps, ...)
  is actually enforced, not just declared. This only works because
  `rfc3339-validator` is importable in the environment -- see the plan's
  Context section ("Verified gap") and Task 12, which makes that dependency
  explicit in `pyproject.toml`/the lock file.

Like `tools/harness/schema.py`, this module performs **structural validation
only** -- it never resolves cross-document references beyond what the
offline registry already carries (e.g. "does this `criterion_refs` entry
exist in `criteria.yaml`?"), and never does anything semantic. Those checks
are deliberately left to the callers named in later tasks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from tools.assessment import resolver

PACKAGE = "tools.assessment"
SCHEMAS_SUBDIR = "schemas"


class SchemaNotFoundError(FileNotFoundError):
    """Raised when a named schema does not exist under `schemas/`."""


@dataclass
class ValidationIssue:
    """One structural problem found in a document, translated from a raw
    `jsonschema.ValidationError` into an actionable, location-aware
    message."""

    location: str
    message: str
    validator: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.location}: {self.message}"


@dataclass
class SchemaValidationResult:
    """Outcome of validating one document against one schema."""

    schema_name: str
    source_label: str
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def format_report(self) -> str:
        """Human-readable, multi-line report suitable for CLI/log output."""
        if self.ok:
            return f"[PASS] {self.source_label}: valid against {self.schema_name}"
        lines = [
            f"[FAIL] {self.source_label}: {len(self.issues)} error(s) against {self.schema_name}"
        ]
        lines.extend(f"  - {issue}" for issue in self.issues)
        return "\n".join(lines)


def load_schema(schema_name: str) -> dict[str, Any]:
    """Load and parse a named schema's JSON from
    `schemas/<schema_name>.schema.json`, via `importlib.resources`
    (packaging-safe -- mirrors `resolver.py`'s approach).

    Raises `SchemaNotFoundError` if the schema file does not exist (true for
    every name as of Task 4 -- `schemas/` is still empty; Task 5 onward
    populate it), and `ValueError` if it is not valid JSON.
    """
    target = (
        resources.files(PACKAGE).joinpath(SCHEMAS_SUBDIR).joinpath(f"{schema_name}.schema.json")
    )
    if not target.is_file():
        raise SchemaNotFoundError(
            f"no schema named {schema_name!r} at {target} under tools/assessment/schemas/"
        )
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"schema file {target} is not valid JSON: {exc}") from exc


def _resolve_schema(schema: str | dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Accept either a schema name (loaded from `schemas/`) or an
    already-loaded schema dict (inline/fixture schema); return
    `(schema_dict, name_for_reporting)`."""
    if isinstance(schema, str):
        return load_schema(schema), schema
    return schema, schema.get("$id", "<inline schema>")


def _format_location(error: ValidationError) -> str:
    """Render a jsonschema error's absolute path as a readable dotted /
    bracketed location string, e.g. `use_cases[0].use_case_id`. Falls back
    to `<root>` for document-level errors."""
    parts = list(error.absolute_path)
    if not parts:
        return "<root>"
    out = ""
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def _format_message(error: ValidationError) -> str:
    """Turn a raw jsonschema message into something more actionable by
    naming the validator kind (required/type/enum/pattern/format/anyOf/...)."""
    validator = error.validator
    if validator == "required":
        return f"missing required field(s): {error.message.split(' is ')[0].strip()}"
    if validator == "type":
        return f"wrong type: {error.message}"
    if validator == "enum":
        return f"value not in allowed set: {error.message}"
    if validator == "pattern":
        return f"does not match required pattern: {error.message}"
    if validator == "format":
        return f"does not match required format: {error.message}"
    if validator == "anyOf":
        return f"does not satisfy any allowed alternative: {error.message}"
    return error.message


def _issues_from_errors(errors: list[ValidationError]) -> list[ValidationIssue]:
    issues = []
    for error in sorted(errors, key=lambda e: list(map(str, e.absolute_path))):
        issues.append(
            ValidationIssue(
                location=_format_location(error),
                message=_format_message(error),
                validator=str(error.validator),
            )
        )
    return issues


def validate_data(
    data: Any,
    schema: str | dict[str, Any],
    source_label: str | None = None,
) -> SchemaValidationResult:
    """Validate an already-loaded mapping/list against a schema, given
    either by name (loaded from `schemas/`) or as an already-loaded dict.

    `$ref`s resolve through the offline registry (`resolver.build_registry()`)
    and `format: date-time` (and any other declared format) is enforced via
    `jsonschema.FormatChecker()`.
    """
    schema_dict, schema_name = _resolve_schema(schema)
    registry = resolver.build_registry()
    validator = Draft202012Validator(schema_dict, registry=registry, format_checker=FormatChecker())
    errors = list(validator.iter_errors(data))
    return SchemaValidationResult(
        schema_name=schema_name,
        source_label=source_label or f"<inline {schema_name} data>",
        issues=_issues_from_errors(errors),
    )


def validate_yaml_file(
    yaml_path: Path,
    schema: str | dict[str, Any],
) -> SchemaValidationResult:
    """Load a YAML file and validate it against a schema (by name or as an
    already-loaded dict)."""
    yaml_path = Path(yaml_path)
    # For error reporting before the schema is actually needed, a string name
    # is used as-is; a dict schema's `$id` (or the inline-schema fallback) is
    # used instead -- neither path requires loading a named schema from disk
    # just to report an unrelated file/YAML error.
    schema_name = schema if isinstance(schema, str) else schema.get("$id", "<inline schema>")

    if not yaml_path.is_file():
        return SchemaValidationResult(
            schema_name=schema_name,
            source_label=str(yaml_path),
            issues=[
                ValidationIssue(
                    location="<root>",
                    message=f"file not found: {yaml_path}",
                    validator="file-exists",
                )
            ],
        )

    try:
        with yaml_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        return SchemaValidationResult(
            schema_name=schema_name,
            source_label=str(yaml_path),
            issues=[
                ValidationIssue(
                    location="<root>",
                    message=f"not valid YAML: {exc}",
                    validator="yaml-parse",
                )
            ],
        )

    return validate_data(data, schema, source_label=str(yaml_path))
