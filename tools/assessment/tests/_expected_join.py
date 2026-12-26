"""The real reference, read once per module, and the synthetic projections, join configurations and
facts that `test_compare_expected*.py` share."""

from __future__ import annotations

import pytest
import yaml

from tools.assessment.arxml import candidate
from tools.assessment.compare import expected as expected_module
from tools.assessment.tests import _wheel_inventory
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file

REPO_ROOT = _wheel_inventory.REPO_ROOT
REFERENCE_ROOT = REPO_ROOT / "reference/epb"
CONTRACT_DIR = REFERENCE_ROOT / "contract"
JOIN_PATH = CONTRACT_DIR / "architecture-join.yaml"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"

#: The capability the EPB contract declares for this comparison.
CAPABILITY = "architecture-graph-diff"

#: The reader reads the fourteen upstream `PORT-PROTOTYPE-BLUEPRINT`s as ports too: ownerless,
#: directionless, and named by no manifest fact, so the narrowing drops them beside the unknown
#: entities. The thirty ports the contract names are all `P-/R-PORT-PROTOTYPE`s under a component.
PORT_COUNT = 44
BLUEPRINT_PORT_COUNT = 14
MODELLED_PORT_COUNT = PORT_COUNT - BLUEPRINT_PORT_COUNT


# --------------------------------------------------------------------------
# Fixtures: the real reference, read once.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def join():
    return expected_module.read_join_configuration(JOIN_PATH, capability_id=CAPABILITY)


@pytest.fixture(scope="module")
def manifest():
    return yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def reference_projections(join):
    """Each reference document as M3B-1b's reader alone produces it, keyed by the join's own tag.

    Read *independently* of the module under test, so that "the expected projection is produced by
    the reader" is an assertion about two separately computed values rather than a tautology.
    """
    built_file(DERIVED_SUBSET)
    return {
        source: candidate.read_projection(REFERENCE_ROOT / relative)
        for source, relative in join.sources.items()
    }


@pytest.fixture(scope="module")
def merged(reference_projections):
    return expected_module.merge_projections(reference_projections)


@pytest.fixture(scope="module")
def projection(join, manifest):
    built_file(DERIVED_SUBSET)
    return expected_module.derive_expected_projection(
        join=join, manifest=manifest, reference_root=REFERENCE_ROOT
    )


# --------------------------------------------------------------------------
# Synthetic projections, for the conditions the real reference does not exhibit.
# --------------------------------------------------------------------------


EMPTY_COLLECTIONS = {
    "components": {},
    "ports": {},
    "interfaces": {},
    "data_types": {},
    "compu_methods": {},
    "connectors": {},
    "runnables": {},
    "events": {},
}


def _projection(entities=None, unknown=None, defects=()):
    """A synthetic projection in the committed shape, with only what a test needs filled in."""
    collections = dict(EMPTY_COLLECTIONS)
    for collection, members in (entities or {}).items():
        collections[collection] = members
    return {
        "schema_version": "1",
        "entities": collections,
        "unknown_entities": dict(unknown or {}),
        "duplicate_entities": [],
        "defects": list(defects),
    }


def _join(**overrides):
    document = {
        "schema_version": "1",
        "reference_id": "widget",
        "reference_version": "3.0.0",
        "capability_id": CAPABILITY,
        "fact_kind": "arxml-graph-entity",
        "collections": {"port": "ports", "component": "components"},
        "sources": {"authored": "arch/a.arxml", "extracted": "arch/b.arxml"},
        "coverage_exceptions": [],
    }
    document.update(overrides)
    return document


def _fact(canonical_id, tags):
    return {
        "canonical_id": canonical_id,
        "layer": "architecture",
        "fact_kind": "arxml-graph-entity",
        "fact_role": "expected-output",
        "selectable": False,
        "tags": list(tags),
    }
