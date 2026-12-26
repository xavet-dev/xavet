"""The validators, document builders and graph readers that `test_arxml_candidate*.py` share."""

from __future__ import annotations

import ast

import pytest

from tools.assessment.arxml import candidate
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_doubles import (
    ASSESSMENT_DIR,
    CANDIDATE_DIR,
    GRAPH_SCHEMA,
    PROJECTION_SCHEMA,
)

READER_SOURCE = ASSESSMENT_DIR / "arxml" / "candidate.py"
AUTOSAR_NS = "http://autosar.org/schema/r4.0"


@pytest.fixture(scope="module")
def graph_validator():
    return _arxml_doubles.schema_validator(GRAPH_SCHEMA)


@pytest.fixture(scope="module")
def projection_validator():
    return _arxml_doubles.schema_validator(PROJECTION_SCHEMA)


def _read_fixture(name: str):
    """One committed candidate fixture, read into a graph."""
    return candidate.read_candidate(CANDIDATE_DIR / name)


def _package(inner, name="Pkg", root=""):
    """One document with `inner` written inside a package's `ELEMENTS`.

    The envelope every hand-written fixture in these files needs, spelled once. It was spelled by
    hand eleven times beside this, which is not merely repetition: a fixture whose envelope differs
    is a fixture asserting about a document shape nobody chose, and two of the hand-written copies
    were themselves package builders. `root` carries an attribute onto the root element, which is
    how the `xml:space` cases declare inheritance from the top.
    """
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{AUTOSAR_NS}"{root}>\n'
        f"  <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>{name}</SHORT-NAME><ELEMENTS>\n"
        f"{inner}"
        "  </ELEMENTS></AR-PACKAGE></AR-PACKAGES>\n"
        "</AUTOSAR>\n"
    )


def _raw_of(graph, kind: str) -> set:
    """Every `raw` the graph reports under one defect kind.

    The question many assertions in these files ask, spelled once: "which values did the reader say
    it could not carry unchanged, here". A set rather than a list, because `defects` is a set of
    departures -- deduplicated and sorted by the writer -- so an assertion over it may not depend on
    how many elements happened to produce one entry.
    """
    return {entry["raw"] for entry in graph["defects"] if entry["defect"] == kind}


def _reader_module():
    return ast.parse(READER_SOURCE.read_text(encoding="utf-8"))


def _duplicate_group(graph, key):
    return next(group for group in graph["duplicate_entities"] if group["key"] == key)


def _every_key_field(graph):
    """Every key a record of this graph holds in a `*_key` field, endpoints and data elements
    included.

    The question the smuggling tests ask -- "did any reference the document hid reach a field a
    comparator reads as a relationship" -- asked over the whole graph rather than over the one field
    a test happened to name. A decoy that reached some *other* record's key would be exactly the bug,
    and an assertion pointed only at the expected field would pass through it.
    """
    found = []

    def walk(node):
        if isinstance(node, dict):
            for field, value in node.items():
                if field.endswith("_key") and isinstance(value, str):
                    found.append(value)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(graph["entities"])
    return found
