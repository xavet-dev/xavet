"""Tests for `tools/assessment/catalog/finding-mapping.yaml`, its validating loader and its rendered
view (M3C)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.assessment import catalog_loader
from tools.assessment.catalog import render

#: The v0.1.0 content, restated from the plan rather than read from the file under test.
BOTH = ["D1.2", "D1.4"]
EXPECTED_CRITERIA = {
    "missing-required-entity": BOTH,
    "unexpected-entity": BOTH,
    "field-mismatch": BOTH,
    "unmapped-reference-target": BOTH,
    "dangling-reference": BOTH,
    "ambiguous-reference": BOTH,
    "duplicate-declaration": BOTH,
    "identity-collision": BOTH,
    "unmapped-canonical-id": ["D1.2"],
    "candidate-repair": ["D1.2"],
    "validation-not-clean": ["D1.2"],
}


@pytest.fixture(scope="module")
def document() -> dict:
    return yaml.safe_load(catalog_loader.FINDING_MAPPING_PATH.read_text(encoding="utf-8"))


def _refusal(tmp_path: Path, document: object) -> str:
    """The reason the loader gives for refusing `document`."""
    path = tmp_path / "finding-mapping.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    with pytest.raises(catalog_loader.CatalogError) as caught:
        catalog_loader.load_finding_mapping(path)
    return str(caught.value)


# --------------------------------------------------------------------------
# the committed catalog
# --------------------------------------------------------------------------


def test_the_catalog_header_is_pinned(document: dict):
    assert document["catalog"] == {"id": "finding-mapping", "version": "0.1.0"}


def test_the_rows_are_the_eleven_kinds_in_vocabulary_order(document: dict):
    kinds = render.load_vocabulary()["$defs"]["architecture_finding_kind"]["enum"]
    assert [row["kind"] for row in document["mappings"]] == kinds
    assert len(kinds) == 11


def test_the_loader_returns_the_planned_mapping():
    assert catalog_loader.load_finding_mapping() == {
        kind: {"criterion_ids": criteria, "gate_ids": []}
        for kind, criteria in EXPECTED_CRITERIA.items()
    }


def test_every_mapped_id_resolves():
    """Against the source catalogs directly, not through the loader's own check."""
    gate_ids = {gate["id"] for gate in catalog_loader.load_gates()["gates"]}
    for kind, row in catalog_loader.load_finding_mapping().items():
        assert catalog_loader.unknown_criterion_refs(row["criterion_ids"]) == [], kind
        assert set(row["gate_ids"]) <= gate_ids, kind


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


def test_a_missing_kind_is_refused(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    removed = mutated["mappings"].pop(3)["kind"]
    assert f"missing finding kind {removed!r}" in _refusal(tmp_path, mutated)


def test_a_duplicated_kind_is_refused(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    mutated["mappings"].append(copy.deepcopy(mutated["mappings"][0]))
    reason = _refusal(tmp_path, mutated)
    assert "mappings[11] ('missing-required-entity'): duplicate finding kind" in reason


def test_a_kind_outside_the_vocabulary_is_refused(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    mutated["mappings"].append({**mutated["mappings"][0], "kind": "vendor-extension"})
    reason = _refusal(tmp_path, mutated)
    assert "mappings[11] ('vendor-extension'): unknown finding kind" in reason


@pytest.mark.parametrize(
    ("column", "unknown"), [("criterion_ids", "D9.9"), ("gate_ids", "G9"), ("gate_ids", "D1.2")]
)
def test_an_unknown_id_is_refused(document: dict, tmp_path: Path, column: str, unknown: str):
    mutated = copy.deepcopy(document)
    mutated["mappings"][2][column] = [unknown]
    reason = _refusal(tmp_path, mutated)
    assert f"mappings[2] ('field-mismatch'): unknown id {unknown!r} in {column}" in reason


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"criterion_ids": "D1.2"}, "criterion_ids must be a list of ids"),
        ({"gate_ids": None}, "gate_ids must be a list of ids"),
        ({"criterion_ids": [["D1.2"]]}, "criterion_ids must be a list of ids"),
        ({"criterion_ids": ["D1.2", "D1.2"]}, "duplicate id in criterion_ids"),
        ({"rationale": " "}, "rationale must be a non-empty string"),
        ({"criteria": ["D1.2"]}, "must hold exactly"),
    ],
)
def test_a_malformed_row_is_refused(document: dict, tmp_path: Path, change: dict, expected: str):
    mutated = copy.deepcopy(document)
    mutated["mappings"][0].update(change)
    reason = _refusal(tmp_path, mutated)
    assert "mappings[0] ('missing-required-entity')" in reason
    assert expected in reason


def test_a_row_without_a_required_column_is_refused(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    del mutated["mappings"][0]["gate_ids"]
    assert "must hold exactly" in _refusal(tmp_path, mutated)


@pytest.mark.parametrize("malformed", [None, [], {"catalog": {}}, {"mappings": {}}])
def test_a_document_without_a_list_of_rows_is_refused(tmp_path: Path, malformed: object):
    assert "mappings must be a list of rows" in _refusal(tmp_path, malformed)


def test_a_row_that_is_not_a_mapping_is_refused(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    mutated["mappings"][0] = "missing-required-entity"
    reason = _refusal(tmp_path, mutated)
    assert "mappings[0] (None): unknown finding kind" in reason
    assert "missing finding kind 'missing-required-entity'" in reason


def test_every_defect_is_named_at_once(document: dict, tmp_path: Path):
    mutated = copy.deepcopy(document)
    mutated["mappings"][0]["criterion_ids"] = ["D9.9"]
    removed = mutated["mappings"].pop()["kind"]
    reason = _refusal(tmp_path, mutated)
    assert "unknown id 'D9.9'" in reason
    assert f"missing finding kind {removed!r}" in reason


# --------------------------------------------------------------------------
# the rendered view
# --------------------------------------------------------------------------


def test_the_rendered_view_matches_the_committed_doc():
    rendered = render.render_finding_mapping_markdown(render.load_finding_mapping_catalog())
    assert rendered.encode("utf-8") == render.FINDING_MAPPING_DOC_PATH.read_bytes()


def test_the_rendered_view_shows_a_gate_when_a_row_names_one(document: dict):
    """No committed row names a gate, so the column is exercised on a copy."""
    mutated = copy.deepcopy(document)
    mutated["mappings"][0]["gate_ids"] = ["G2", "G5"]
    rendered = render.render_finding_mapping_markdown(mutated)
    assert "| `missing-required-entity` | `D1.2`, `D1.4` | `G2`, `G5` |" in rendered
    assert "| `field-mismatch` | `D1.2`, `D1.4` | none |" in rendered
