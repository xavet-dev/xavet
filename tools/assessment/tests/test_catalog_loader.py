"""Tests for how `tools/assessment/catalog_loader.py` reads a catalog file: parsed once per content,
with every caller given a document of its own."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.assessment import catalog_loader


@pytest.fixture
def catalog(tmp_path: Path) -> Path:
    """A catalog no other test has loaded; a committed one may already be cached."""
    path = tmp_path / "criteria.yaml"
    path.write_text("criteria:\n  - id: C-1\n", encoding="utf-8")
    return path


def test_loading_a_catalog_twice_parses_it_once(
    catalog: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parse = yaml.safe_load
    calls = []

    def counting_parse(stream):
        calls.append(stream)
        return parse(stream)

    monkeypatch.setattr(yaml, "safe_load", counting_parse)

    first = catalog_loader.load_criteria(catalog)
    second = catalog_loader.load_criteria(catalog)

    assert first == second == {"criteria": [{"id": "C-1"}]}
    assert len(calls) == 1


def test_changing_a_loaded_catalog_does_not_change_the_next_load(catalog: Path) -> None:
    document = catalog_loader.load_criteria(catalog)
    document["criteria"][0]["id"] = "changed"
    document["criteria"].append({"id": "added"})

    assert catalog_loader.load_criteria(catalog) == {"criteria": [{"id": "C-1"}]}


def test_a_catalog_edited_between_two_loads_gives_the_new_content(catalog: Path) -> None:
    catalog_loader.load_criteria(catalog)
    catalog.write_text("criteria:\n  - id: C-2\n", encoding="utf-8")

    assert catalog_loader.load_criteria(catalog) == {"criteria": [{"id": "C-2"}]}


def test_malformed_yaml_raises_an_error_that_names_the_file(catalog: Path) -> None:
    catalog.write_text("criteria: [unclosed\n", encoding="utf-8")

    with pytest.raises(yaml.YAMLError) as raised:
        catalog_loader.load_criteria(catalog)

    assert str(catalog) in str(raised.value)
