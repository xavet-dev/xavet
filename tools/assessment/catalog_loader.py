"""Plain YAML loaders for `tools/assessment/catalog/*.yaml`.

These loaders are deliberately **not** part of the JSON Schema registry (`tools/assessment/
resolver.py`): `criteria.yaml`, `applicability-rules.yaml`, and `gates.yaml` are catalogs of plain
data -- ids, titles, flags, effects -- not JSON Schema documents, and nothing `$ref`s into them.
Only `vocabulary.yaml` and `schemas/*.json` are registered for schema resolution.

`finding-mapping.yaml` is the one catalog validated on load: it joins the ids of three others, and a
row that is missing or misspelled would lose a finding's attribution without a trace.
"""

from __future__ import annotations

import copy
import io
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CATALOG_DIR = Path(__file__).resolve().parent / "catalog"
VOCABULARY_PATH = CATALOG_DIR / "vocabulary.yaml"
CRITERIA_PATH = CATALOG_DIR / "criteria.yaml"
APPLICABILITY_RULES_PATH = CATALOG_DIR / "applicability-rules.yaml"
GATES_PATH = CATALOG_DIR / "gates.yaml"
INFORMATION_REQUEST_PATH = CATALOG_DIR / "information-request.yaml"
APPLICABILITY_MATRIX_PATH = CATALOG_DIR / "applicability-matrix.yaml"
REFERENCE_SELECTION_RULES_PATH = CATALOG_DIR / "reference-selection-rules.yaml"
TEST_GENERATION_RULES_PATH = CATALOG_DIR / "test-generation-rules.yaml"
FINDING_MAPPING_PATH = CATALOG_DIR / "finding-mapping.yaml"

_FINDING_MAPPING_ROW_KEYS = {"kind", "criterion_ids", "gate_ids", "rationale"}


class CatalogError(ValueError):
    """A catalog whose content contradicts itself or the catalogs it refers to."""


def _load_yaml(path: Path) -> dict[str, Any]:
    """The file is read on every call and parsed once per content; each caller gets its own copy."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return copy.deepcopy(_parsed(str(path), fh.read()))


@lru_cache(maxsize=32)
def _parsed(name: str, text: str) -> Any:
    stream = io.StringIO(text)
    stream.name = name  # a YAML error names the file, as it did when the file was parsed directly
    return yaml.safe_load(stream)


def load_criteria(path: Path = CRITERIA_PATH) -> dict[str, Any]:
    """Load and parse `criteria.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_applicability_rules(path: Path = APPLICABILITY_RULES_PATH) -> dict[str, Any]:
    """Load and parse `applicability-rules.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_gates(path: Path = GATES_PATH) -> dict[str, Any]:
    """Load and parse `gates.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_information_request(path: Path = INFORMATION_REQUEST_PATH) -> dict[str, Any]:
    """Load and parse `information-request.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_applicability_matrix(path: Path = APPLICABILITY_MATRIX_PATH) -> dict[str, Any]:
    """Load and parse `applicability-matrix.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_reference_selection_rules(path: Path = REFERENCE_SELECTION_RULES_PATH) -> dict[str, Any]:
    """Load and parse `reference-selection-rules.yaml` as a plain dict, preserving key order."""
    return _load_yaml(path)


def load_test_generation_rules(path: Path = TEST_GENERATION_RULES_PATH) -> dict[str, Any]:
    """Load and parse `test-generation-rules.yaml` as a plain dict, preserving key order.

    M2c1's `assessment_planner.py` is this catalog's sole intended consumer -- the total
    `(operation, input_class)` lookup that owns per-test `operator_actions`/`control_points`/
    `required_evidence`/`unexpected_entity_policy`/`identity_mapping_rule`/`outcome_check`
    semantics (Decision #5, R10)."""
    return _load_yaml(path)


def _check_finding_mapping_row(row: Any, label: str, known_ids: dict[str, set[str]]) -> list[str]:
    """The defects of one row other than its `kind`'s place in the vocabulary."""
    if not isinstance(row, dict) or set(row) != _FINDING_MAPPING_ROW_KEYS:
        return [f"{label} must hold exactly {sorted(_FINDING_MAPPING_ROW_KEYS)}"]
    defects: list[str] = []
    if not isinstance(row["rationale"], str) or not row["rationale"].strip():
        defects.append(f"{label}: rationale must be a non-empty string")
    for column, known in known_ids.items():
        ids = row[column]
        if not isinstance(ids, list) or not all(isinstance(entry, str) for entry in ids):
            defects.append(f"{label}: {column} must be a list of ids")
            continue
        defects.extend(
            f"{label}: unknown id {entry!r} in {column}" for entry in ids if entry not in known
        )
        if len(ids) != len(set(ids)):
            defects.append(f"{label}: duplicate id in {column}")
    return defects


def load_finding_mapping_catalog(path: Path = FINDING_MAPPING_PATH) -> dict[str, Any]:
    """Load `finding-mapping.yaml` whole -- header, rows and rationales -- or raise `CatalogError`
    naming every defect found.

    The rows must be the vocabulary's `architecture_finding_kind` members, each once, and every id
    must be declared in `criteria.yaml` or `gates.yaml`.
    """
    document = _load_yaml(path)
    rows = document.get("mappings") if isinstance(document, dict) else None
    if not isinstance(rows, list):
        raise CatalogError(f"{Path(path).name}: mappings must be a list of rows")

    vocabulary = _load_yaml(VOCABULARY_PATH)
    kinds = vocabulary["$defs"]["architecture_finding_kind"]["enum"]
    known_ids = {
        "criterion_ids": known_criterion_ids(),
        "gate_ids": {entry["id"] for entry in load_gates()["gates"]},
    }

    defects: list[str] = []
    seen: list[Any] = []
    for index, row in enumerate(rows):
        kind = row.get("kind") if isinstance(row, dict) else None
        label = f"mappings[{index}] ({kind!r})"
        if kind not in kinds:
            defects.append(f"{label}: unknown finding kind")
        elif kind in seen:
            defects.append(f"{label}: duplicate finding kind")
        seen.append(kind)
        defects.extend(_check_finding_mapping_row(row, label, known_ids))
    defects.extend(f"missing finding kind {kind!r}" for kind in kinds if kind not in seen)
    if defects:
        raise CatalogError(f"{Path(path).name}: " + "; ".join(defects))
    return document


def finding_mapping_rows(document: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    """A loaded mapping catalog as `{kind: {"criterion_ids": [...], "gate_ids": [...]}}`."""
    return {
        row["kind"]: {"criterion_ids": row["criterion_ids"], "gate_ids": row["gate_ids"]}
        for row in document["mappings"]
    }


def load_finding_mapping(path: Path = FINDING_MAPPING_PATH) -> dict[str, dict[str, list[str]]]:
    """:func:`finding_mapping_rows` of the validated mapping catalog."""
    return finding_mapping_rows(load_finding_mapping_catalog(path))


def gate_by_id(gate_id: str, *, path: Path = GATES_PATH) -> dict[str, Any]:
    """Return the `gates.yaml` entry for `gate_id` (e.g. `"G0"`), raising
    `KeyError` if no such gate is defined. This is `gates.py`'s sole route to
    the catalog's *complete* structured effects (`on_trigger`/`on_pass`) --
    those are never recomputed or guessed in Python (Decision #4/#6)."""
    gates = load_gates(path)
    for entry in gates["gates"]:
        if entry["id"] == gate_id:
            return entry
    raise KeyError(f"unknown gate id: {gate_id!r}")


def known_criterion_ids(path: Path = CRITERIA_PATH) -> set[str]:
    """Return every id declared in `criteria.yaml` -- both `kind: criterion`
    (`D0.1`..`D4.4`) and `kind: disqualifier` (`DQ-01`..`DQ-12`) entries.

    This is the code-level counterpart to `test-case.schema.json`'s
    `criteria` field: that schema validates each entry only as a non-empty
    string (criterion ids are plain data, never part of the JSON Schema
    registry -- see `resolver.py`), so *existence* against `criteria.yaml`
    is checked here instead, by callers such as `test_test_case_schema.py`.
    """
    criteria = load_criteria(path)
    return {entry["id"] for entry in criteria["criteria"]}


def unknown_criterion_refs(refs: Iterable[str], *, path: Path = CRITERIA_PATH) -> list[str]:
    """Return the subset of `refs` that do not exist in `criteria.yaml`.

    An empty result means every ref is a known criterion/disqualifier id.
    """
    known_ids = known_criterion_ids(path)
    return [ref for ref in refs if ref not in known_ids]
