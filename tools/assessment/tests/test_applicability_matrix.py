"""Tests for `tools/assessment/catalog/applicability-matrix.yaml` and its rendered Markdown
view (Task 2).

Two sections, each cross-checked for completeness against the catalog it scopes:
`criterion_applicability` against `criteria.yaml`'s 39 ids (Decision #1-#3), `gate_applicability`
against `gates.yaml`'s six gate ids (Decision #4). Task 2 adds a byte-for-byte drift test between
`render.render_applicability_matrix_markdown(...)` and the committed
`docs/assessment-applicability-matrix.md`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment import catalog_loader
from tools.assessment.catalog import render
from tools.assessment.tests._vocabulary_snapshot import VALID_OPERATIONS, VALID_SUT_LAYERS

#: Decision #2/#3's exact mapping for the seven D1.* ids and D2.5 -- every other id must be
#: `"global"`.
EXPECTED_NON_GLOBAL = {
    "D1.1": {"layers": ["requirements"]},
    "D1.2": {"layers": ["architecture"]},
    "D1.3": {"layers": ["behavior"]},
    "D1.4": {
        "layers": ["architecture", "behavior", "implementation"],
        "operations": ["generate", "open-load"],
    },
    "D1.5": {"layers": ["verification"]},
    "D1.6": {"layers": ["traceability"]},
    "D1.7": {"layers": ["configuration"]},
    "D2.5": {"condition": "ai-assisted-path-present"},
}

#: G0/G3 "mandatory"; G1/G2/G4/G5 "applicable" -- Decision #4, verbatim from
#: `docs/assessment-criteria-catalog.md`'s gate table wording.
EXPECTED_GATE_SCOPE_BASIS = {
    "G0": "mandatory",
    "G1": "applicable",
    "G2": "applicable",
    "G3": "mandatory",
    "G4": "applicable",
    "G5": "applicable",
}


@pytest.fixture(scope="module")
def matrix() -> dict:
    return catalog_loader.load_applicability_matrix()


@pytest.fixture(scope="module")
def criteria() -> dict:
    return catalog_loader.load_criteria()


@pytest.fixture(scope="module")
def gates_catalog() -> dict:
    return catalog_loader.load_gates()


@pytest.fixture(scope="module")
def all_criterion_ids(criteria: dict) -> set[str]:
    return {entry["id"] for entry in criteria["criteria"]}


@pytest.fixture(scope="module")
def all_gate_ids(gates_catalog: dict) -> set[str]:
    return {entry["id"] for entry in gates_catalog["gates"]}


@pytest.fixture(scope="module")
def entries_by_id(matrix: dict) -> dict:
    """`criterion_id -> applies_to`, built once per module for the tests below that look up
    individual entries rather than iterating the whole list."""
    return {
        entry["criterion_id"]: entry["applies_to"] for entry in matrix["criterion_applicability"]
    }


# --------------------------------------------------------------------------
# catalog header
# --------------------------------------------------------------------------


def test_applicability_matrix_file_exists():
    assert catalog_loader.APPLICABILITY_MATRIX_PATH.is_file()


def test_applicability_matrix_parses_as_yaml(matrix: dict):
    assert isinstance(matrix, dict)


def test_applicability_matrix_has_catalog_header(matrix: dict):
    assert "catalog" in matrix
    catalog = matrix["catalog"]
    assert catalog["id"] == "applicability-matrix"
    assert isinstance(catalog["version"], str)
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


# --------------------------------------------------------------------------
# criterion_applicability: completeness against criteria.yaml, shape validity
# --------------------------------------------------------------------------


def test_criterion_applicability_covers_every_criteria_id_exactly_once(
    matrix: dict, all_criterion_ids: set[str]
):
    entries = matrix["criterion_applicability"]
    ids = [entry["criterion_id"] for entry in entries]
    assert len(ids) == len(set(ids)), "duplicate criterion_id in criterion_applicability"
    assert set(ids) == all_criterion_ids


def test_criterion_applicability_has_exactly_39_entries(matrix: dict):
    assert len(matrix["criterion_applicability"]) == 39


def _applies_to_shape(applies_to) -> str:
    if applies_to == "global":
        return "global"
    if isinstance(applies_to, dict):
        if "condition" in applies_to:
            return "condition"
        if "operations" in applies_to:
            return "layers+operations"
        if "layers" in applies_to:
            return "layers"
    raise AssertionError(f"applies_to is not one of the four documented shapes: {applies_to!r}")


def test_every_applies_to_is_one_of_four_documented_shapes(matrix: dict):
    for entry in matrix["criterion_applicability"]:
        _applies_to_shape(entry["applies_to"])  # raises AssertionError if invalid


def test_every_layers_value_is_a_valid_sut_layer(matrix: dict):
    for entry in matrix["criterion_applicability"]:
        applies_to = entry["applies_to"]
        if isinstance(applies_to, dict) and "layers" in applies_to:
            for layer in applies_to["layers"]:
                assert layer in VALID_SUT_LAYERS, (
                    f"{entry['criterion_id']}: invalid sut_layer {layer!r}"
                )


def test_every_operations_qualified_entry_uses_valid_operations(matrix: dict):
    for entry in matrix["criterion_applicability"]:
        applies_to = entry["applies_to"]
        if isinstance(applies_to, dict) and "operations" in applies_to:
            for operation in applies_to["operations"]:
                assert operation in VALID_OPERATIONS, (
                    f"{entry['criterion_id']}: invalid operation {operation!r}"
                )


def test_the_one_condition_qualified_entry_is_ai_assisted_path_present(matrix: dict):
    condition_entries = [
        entry
        for entry in matrix["criterion_applicability"]
        if isinstance(entry["applies_to"], dict) and "condition" in entry["applies_to"]
    ]
    assert len(condition_entries) == 1
    assert condition_entries[0]["criterion_id"] == "D2.5"
    assert condition_entries[0]["applies_to"]["condition"] == "ai-assisted-path-present"


@pytest.mark.parametrize("criterion_id", sorted(EXPECTED_NON_GLOBAL))
def test_expected_non_global_entries_match_decision_2_and_3(entries_by_id: dict, criterion_id: str):
    assert entries_by_id[criterion_id] == EXPECTED_NON_GLOBAL[criterion_id]


def test_every_other_id_is_global(entries_by_id: dict, all_criterion_ids: set[str]):
    expected_global_ids = all_criterion_ids - set(EXPECTED_NON_GLOBAL)
    for criterion_id in expected_global_ids:
        assert entries_by_id[criterion_id] == "global", f"{criterion_id} expected global"


def test_d1_4_has_exactly_generate_and_open_load(entries_by_id: dict):
    assert entries_by_id["D1.4"]["operations"] == ["generate", "open-load"]


# --------------------------------------------------------------------------
# gate_applicability: completeness against gates.yaml, scope_basis validity
# --------------------------------------------------------------------------


def test_gate_applicability_has_exactly_six_entries(matrix: dict):
    assert len(matrix["gate_applicability"]) == 6


def test_gate_applicability_covers_every_gate_id_exactly_once(matrix: dict, all_gate_ids: set[str]):
    entries = matrix["gate_applicability"]
    ids = [entry["gate_id"] for entry in entries]
    assert len(ids) == len(set(ids)), "duplicate gate_id in gate_applicability"
    assert set(ids) == all_gate_ids


def test_every_scope_basis_is_mandatory_or_applicable(matrix: dict):
    for entry in matrix["gate_applicability"]:
        assert entry["scope_basis"] in {"mandatory", "applicable"}


@pytest.mark.parametrize("gate_id", sorted(EXPECTED_GATE_SCOPE_BASIS))
def test_gate_scope_basis_matches_decision_4(matrix: dict, gate_id: str):
    entries_by_id = {
        entry["gate_id"]: entry["scope_basis"] for entry in matrix["gate_applicability"]
    }
    assert entries_by_id[gate_id] == EXPECTED_GATE_SCOPE_BASIS[gate_id]


# --------------------------------------------------------------------------
# rendered Markdown view: drift test against the committed doc (Task 2)
# --------------------------------------------------------------------------


def test_render_applicability_matrix_markdown_matches_committed_doc(matrix: dict):
    rendered = render.render_applicability_matrix_markdown(matrix)
    committed = Path(render.APPLICABILITY_MATRIX_DOC_PATH).read_text(encoding="utf-8")
    assert rendered == committed


def test_rendered_applicability_matrix_markdown_embeds_catalog_version(matrix: dict):
    rendered = render.render_applicability_matrix_markdown(matrix)
    assert matrix["catalog"]["version"] in rendered


def test_render_applicability_matrix_markdown_is_deterministic(matrix: dict):
    assert render.render_applicability_matrix_markdown(
        matrix
    ) == render.render_applicability_matrix_markdown(matrix)


def test_rendered_applicability_matrix_markdown_groups_by_shape(matrix: dict):
    rendered = render.render_applicability_matrix_markdown(matrix)
    assert "## Criterion applicability" in rendered
    assert "### Global" in rendered
    assert "### Layer-scoped" in rendered
    assert "### Layer + operation-scoped" in rendered
    assert "### Condition-scoped" in rendered
    # spot-check: D1.4 (layer+operation) appears in that section, not the layer-only one
    layers_ops_idx = rendered.index("### Layer + operation-scoped")
    condition_idx = rendered.index("### Condition-scoped")
    assert "`D1.4`" in rendered[layers_ops_idx:condition_idx]
    # spot-check: D2.5 (condition) appears in the condition section
    gate_idx = rendered.index("## Gate applicability")
    assert "`D2.5`" in rendered[condition_idx:gate_idx]
    assert "`ai-assisted-path-present`" in rendered[condition_idx:gate_idx]


def test_rendered_applicability_matrix_markdown_has_gate_table(matrix: dict):
    rendered = render.render_applicability_matrix_markdown(matrix)
    assert "## Gate applicability" in rendered
    for gate_id, scope_basis in EXPECTED_GATE_SCOPE_BASIS.items():
        assert f"| `{gate_id}` | {scope_basis} |" in rendered
