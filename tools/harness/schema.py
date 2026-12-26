"""JSON-Schema structural validation for the canonical YAML layers.

This module loads one of the six per-layer schemas in
``reference/epb/schema/`` and validates a YAML file (or an already-loaded
mapping) against it, translating raw ``jsonschema`` errors into clear,
actionable messages: which field is missing/wrong-typed/out-of-enum, and in
which file.

**Structural validation only.** This module never resolves references across
canonical files (e.g. "does this ``requirement_id`` exist in
``requirements.yaml``?") and never checks ARXML-derived enum membership (e.g.
"is this port name a real port in the architecture?"). Those cross-layer
semantic checks are deliberately kept separate and are wired into
``tools/harness/resolver.py`` in Task 13.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
SCHEMA_SUBDIR = "schema"

#: The six canonical YAML layers this schema set governs, and the schema
#: file name (without extension) that validates each one.
SCHEMA_NAMES = (
    "requirements",
    "behavior",
    "behavior_semantics",
    "traceability",
    "contracts",
    "test_vectors",
)


class SchemaNotFoundError(FileNotFoundError):
    """Raised when a named schema (or the schema directory) does not exist."""


@dataclass
class ValidationIssue:
    """One structural problem found in a YAML document, translated from a
    raw ``jsonschema.ValidationError`` into an actionable, file-aware
    message."""

    location: str
    message: str
    validator: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.location}: {self.message}"


@dataclass
class SchemaValidationResult:
    """Outcome of validating one document against one named schema."""

    schema_name: str
    source_label: str
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def format_report(self) -> str:
        """Human-readable, multi-line report suitable for CLI/log output."""
        if self.ok:
            return f"[PASS] {self.source_label}: valid against {self.schema_name}.schema.json"
        lines = [
            f"[FAIL] {self.source_label}: {len(self.issues)} error(s) against "
            f"{self.schema_name}.schema.json"
        ]
        lines.extend(f"  - {issue}" for issue in self.issues)
        return "\n".join(lines)


def schema_path(schema_name: str, reference_path: Path = DEFAULT_REFERENCE_PATH) -> Path:
    """Path to the named schema file under ``<reference_path>/schema/``."""
    return Path(reference_path) / SCHEMA_SUBDIR / f"{schema_name}.schema.json"


def load_schema(schema_name: str, reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict:
    """Load and parse a named schema's JSON.

    Raises ``SchemaNotFoundError`` if the schema file does not exist, and
    ``ValueError`` if it is not valid JSON.
    """
    path = schema_path(schema_name, reference_path)
    if not path.is_file():
        raise SchemaNotFoundError(
            f"no schema named {schema_name!r} at {path} (known schemas: {', '.join(SCHEMA_NAMES)})"
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"schema file {path} is not valid JSON: {exc}") from exc


def _format_location(error: ValidationError) -> str:
    """Render a jsonschema error's absolute path as a readable dotted /
    bracketed location string, e.g. ``requirements[0].source``. Falls back
    to ``<root>`` for document-level errors."""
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
    naming the validator kind (required/type/enum/pattern/anyOf/...)."""
    validator = error.validator
    if validator == "required":
        return f"missing required field(s): {error.message.split(' is ')[0].strip()}"
    if validator == "type":
        return f"wrong type: {error.message}"
    if validator == "enum":
        return f"value not in allowed set: {error.message}"
    if validator == "pattern":
        return f"does not match required pattern: {error.message}"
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
    schema_name: str,
    reference_path: Path = DEFAULT_REFERENCE_PATH,
    source_label: str | None = None,
) -> SchemaValidationResult:
    """Validate an already-loaded mapping/list against a named schema.

    Useful for tests that construct fixtures inline rather than reading a
    YAML file from disk.
    """
    schema = load_schema(schema_name, reference_path)
    validator = Draft202012Validator(schema)
    errors = list(validator.iter_errors(data))
    return SchemaValidationResult(
        schema_name=schema_name,
        source_label=source_label or f"<inline {schema_name} data>",
        issues=_issues_from_errors(errors),
    )


def validate_yaml_file(
    yaml_path: Path,
    schema_name: str,
    reference_path: Path = DEFAULT_REFERENCE_PATH,
) -> SchemaValidationResult:
    """Load a YAML file and validate it against a named schema."""
    yaml_path = Path(yaml_path)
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

    return validate_data(
        data,
        schema_name,
        reference_path=reference_path,
        source_label=str(yaml_path),
    )


def validate_canonical_layer(
    layer_name: str,
    reference_path: Path = DEFAULT_REFERENCE_PATH,
) -> SchemaValidationResult:
    """Convenience: validate ``<reference_path>/canonical/<layer_name>.yaml``
    against the schema of the same name."""
    yaml_path = Path(reference_path) / "canonical" / f"{layer_name}.yaml"
    return validate_yaml_file(yaml_path, layer_name, reference_path=reference_path)
