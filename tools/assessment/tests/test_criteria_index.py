"""Tests for `tools/assessment/catalog/criteria.yaml`, its loader, and its rendered Markdown view.

Per the plan's Technical Details section, `criteria.yaml` is plain YAML -- never registered in the
JSON Schema registry -- with one entry per `D0.1`...`D4.4` criterion (`{id, kind: criterion, domain,
title, hard_gate}`) and one entry per overlay disqualifier (`{id: DQ-01..DQ-12, kind: disqualifier,
title, hard_gate: true}`). A consistency test regex-scans `docs/assessment-criteria-catalog.md` --
the prose source of truth for ids and inline hard-gate markers -- so this test module fails if the
catalog drifts from the prose doc.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.assessment import catalog_loader
from tools.assessment.catalog import render

CRITERIA_PATH = render.CRITERIA_PATH
CRITERIA_DOC_PATH = render.CRITERIA_DOC_PATH
CRITERIA_CATALOG_MD_PATH = (
    Path(__file__).resolve().parents[3] / "docs" / "assessment-criteria-catalog.md"
)

_CRITERION_ID_RE = re.compile(r"D\d\.\d")
_HARD_GATE_MARKER_RE = re.compile(r"\*\*(D\d\.\d)[^*]*\*\*\s*\*\(hard gate\)\*")
_OVERLAY_HEADING_RE = re.compile(r"^## Overlay", re.MULTILINE)
_NEXT_HEADING_RE = re.compile(r"^## ", re.MULTILINE)
_NUMBERED_ITEM_RE = re.compile(r"^(\d+)\.\s", re.MULTILINE)


@pytest.fixture(scope="module")
def criteria_doc_text() -> str:
    return CRITERIA_CATALOG_MD_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def doc_criterion_ids(criteria_doc_text: str) -> set[str]:
    return set(_CRITERION_ID_RE.findall(criteria_doc_text))


@pytest.fixture(scope="module")
def doc_hard_gate_criterion_ids(criteria_doc_text: str) -> set[str]:
    return set(_HARD_GATE_MARKER_RE.findall(criteria_doc_text))


@pytest.fixture(scope="module")
def doc_disqualifier_ids(criteria_doc_text: str) -> set[str]:
    overlay_start = _OVERLAY_HEADING_RE.search(criteria_doc_text)
    assert overlay_start, "expected an '## Overlay' heading in the criteria catalog doc"
    rest = criteria_doc_text[overlay_start.end() :]
    next_heading = _NEXT_HEADING_RE.search(rest)
    overlay_section = rest[: next_heading.start()] if next_heading else rest
    numbers = [int(n) for n in _NUMBERED_ITEM_RE.findall(overlay_section)]
    assert numbers, "expected a numbered list of disqualifying conditions"
    return {f"DQ-{n:02d}" for n in numbers}


@pytest.fixture(scope="module")
def criteria() -> dict:
    return render.load_criteria()


@pytest.fixture(scope="module")
def criterion_entries(criteria: dict) -> list[dict]:
    return [entry for entry in criteria["criteria"] if entry["kind"] == "criterion"]


@pytest.fixture(scope="module")
def disqualifier_entries(criteria: dict) -> list[dict]:
    return [entry for entry in criteria["criteria"] if entry["kind"] == "disqualifier"]


def test_criteria_file_exists() -> None:
    assert CRITERIA_PATH.is_file()


def test_criteria_parses_as_yaml(criteria: dict) -> None:
    assert isinstance(criteria, dict)


def test_criteria_has_catalog_header(criteria: dict) -> None:
    assert "catalog" in criteria
    catalog = criteria["catalog"]
    assert catalog["id"] == "criteria"
    assert isinstance(catalog["version"], str)
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


def test_criterion_ids_match_doc_exactly(
    criterion_entries: list[dict], doc_criterion_ids: set[str]
) -> None:
    yaml_ids = {entry["id"] for entry in criterion_entries}
    assert yaml_ids == doc_criterion_ids


def test_disqualifier_ids_match_doc_exactly(
    disqualifier_entries: list[dict], doc_disqualifier_ids: set[str]
) -> None:
    yaml_ids = {entry["id"] for entry in disqualifier_entries}
    assert yaml_ids == doc_disqualifier_ids
    assert yaml_ids == {f"DQ-{n:02d}" for n in range(1, 13)}


def test_criterion_hard_gate_matches_inline_markers(
    criterion_entries: list[dict], doc_hard_gate_criterion_ids: set[str]
) -> None:
    yaml_hard_gate_ids = {entry["id"] for entry in criterion_entries if entry["hard_gate"]}
    assert yaml_hard_gate_ids == doc_hard_gate_criterion_ids


def test_all_disqualifiers_are_unconditionally_hard_gates(
    disqualifier_entries: list[dict],
) -> None:
    assert disqualifier_entries, "expected disqualifier entries"
    for entry in disqualifier_entries:
        assert entry["kind"] == "disqualifier"
        assert entry["hard_gate"] is True


def test_every_criterion_entry_has_required_fields(criterion_entries: list[dict]) -> None:
    for entry in criterion_entries:
        assert entry["kind"] == "criterion"
        assert entry.get("domain"), f"{entry['id']}: missing domain"
        assert entry["id"].startswith(entry["domain"]), (
            f"{entry['id']}: domain {entry['domain']} does not prefix id"
        )
        assert entry.get("title"), f"{entry['id']}: missing title"
        assert isinstance(entry["hard_gate"], bool), f"{entry['id']}: hard_gate must be boolean"


def test_every_disqualifier_entry_has_required_fields(disqualifier_entries: list[dict]) -> None:
    for entry in disqualifier_entries:
        assert entry.get("title"), f"{entry['id']}: missing title"


def test_no_duplicate_ids(criteria: dict) -> None:
    ids = [entry["id"] for entry in criteria["criteria"]]
    assert len(ids) == len(set(ids))


def test_catalog_loader_load_criteria_returns_same_data(criteria: dict) -> None:
    loaded = catalog_loader.load_criteria()
    assert loaded == criteria


def test_render_criteria_index_markdown_matches_committed_doc(criteria: dict) -> None:
    rendered = render.render_criteria_index_markdown(criteria)
    committed = Path(CRITERIA_DOC_PATH).read_text(encoding="utf-8")
    assert rendered == committed


def test_rendered_markdown_embeds_catalog_version(criteria: dict) -> None:
    rendered = render.render_criteria_index_markdown(criteria)
    version = criteria["catalog"]["version"]
    assert version in rendered


def test_render_is_deterministic(criteria: dict) -> None:
    assert render.render_criteria_index_markdown(criteria) == render.render_criteria_index_markdown(
        criteria
    )
