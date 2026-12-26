"""Tests for `tools/assessment/resolver.py`'s offline JSON Schema registry.

Per the plan's Technical Details section: the registry contains only
`vocabulary.yaml` + `schemas/*.json`, located via `importlib.resources` (so it
works identically from a checkout or an installed package); `criteria.yaml`
(plain data, never a JSON Schema document -- see `catalog_loader.py`) must
never appear in it; and any unregistered `$ref` fails immediately with
`UnresolvableReferenceError`, never a raw `referencing` exception and never a
silent partial resolution.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from tools.assessment import resolver

REPO_ROOT = Path(__file__).resolve().parents[3]
VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"


@pytest.fixture(scope="module")
def registry():
    return resolver.build_registry()


def test_vocabulary_ref_resolves_offline(registry) -> None:
    resolved = resolver.resolve_ref(registry, f"{VOCABULARY_ID}#/$defs/sut_layer")
    assert resolved["type"] == "string"
    assert "architecture" in resolved["enum"]


def test_another_vocabulary_defs_entry_resolves(registry) -> None:
    resolved = resolver.resolve_ref(registry, f"{VOCABULARY_ID}#/$defs/gate_id")
    assert set(resolved["enum"]) == {"G0", "G1", "G2", "G3", "G4", "G5"}


def test_unregistered_base_uri_raises_immediately(registry) -> None:
    with pytest.raises(resolver.UnresolvableReferenceError):
        resolver.resolve_ref(
            registry, "tag:tarandevich.org,2026:xavet:assessment:does-not-exist:v1#/$defs/anything"
        )


def test_unregistered_pointer_within_registered_document_raises(registry) -> None:
    with pytest.raises(resolver.UnresolvableReferenceError):
        resolver.resolve_ref(registry, f"{VOCABULARY_ID}#/$defs/nonexistent_concept")


def test_registry_retrieve_callback_raises_unresolvable_reference_error() -> None:
    with pytest.raises(resolver.UnresolvableReferenceError):
        resolver._retrieve("tag:tarandevich.org,2026:xavet:assessment:not-preloaded:v1")


def test_vocabulary_is_registered_under_its_own_id(registry) -> None:
    assert VOCABULARY_ID in registry


def test_criteria_yaml_is_absent_from_the_registry(registry) -> None:
    # criteria.yaml has no $id (it is plain data, not a JSON Schema document)
    # and nothing in this package should ever register it. As of Task 3 this
    # was checkable via strict equality against {VOCABULARY_ID} (schemas/ was
    # still empty); Task 5 onward add real schema files there (e.g.
    # sut-profile.schema.json), so the assertion here is relaxed to what this
    # test actually owns: the vocabulary is present, and nothing registered
    # is ever criteria.yaml (no registered id contains "criteria").
    registered_ids = set(iter(resolver.build_registry()))
    assert VOCABULARY_ID in registered_ids
    for uri in registered_ids:
        assert "criteria" not in uri


def test_schemas_directory_absent_yields_no_extra_registrations(monkeypatch) -> None:
    # As of Task 3, tools/assessment/schemas/ did not exist yet -- this test originally checked
    # the real checkout, guarded by `if not schemas_dir.is_dir()`. Task 5 onward permanently
    # created schemas/ with real files, so that guard never executes against the real checkout
    # any more (a permanently vacuous test). Point resolver.SCHEMAS_SUBDIR at a subdirectory name
    # that genuinely does not exist instead, so this test actually exercises
    # _load_schema_documents' "directory absent" branch and build_registry()'s handling of it,
    # regardless of what schemas/ looks like in the real package.
    monkeypatch.setattr(resolver, "SCHEMAS_SUBDIR", "does-not-exist-subdir")
    schemas_dir = resources.files(resolver.PACKAGE).joinpath(resolver.SCHEMAS_SUBDIR)
    assert not schemas_dir.is_dir()
    # Past the cache, which holds the real package's registry.
    registry = resolver.build_registry.__wrapped__()
    assert set(iter(registry)) == {VOCABULARY_ID}


def test_importlib_resources_reads_same_bytes_as_direct_checkout_read() -> None:
    via_resources = (
        resources.files(resolver.PACKAGE).joinpath("catalog", "vocabulary.yaml").read_bytes()
    )
    direct = (REPO_ROOT / "tools" / "assessment" / "catalog" / "vocabulary.yaml").read_bytes()
    assert via_resources == direct


def test_build_registry_is_repeatable() -> None:
    first = set(iter(resolver.build_registry()))
    second = set(iter(resolver.build_registry()))
    assert first == second
