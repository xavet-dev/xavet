"""Offline JSON Schema registry for `tools/assessment/`.

Builds a `referencing.Registry` containing **only** two things: the vocabulary
(`catalog/vocabulary.yaml`, itself a Draft 2020-12 JSON Schema-in-YAML
document) and every object schema under `schemas/*.json`. Nothing else is
registered -- in particular, `criteria.yaml` (and later
`applicability-rules.yaml`/`gates.yaml`) are plain YAML data catalogs, never
JSON Schema documents, and nothing `$ref`s into them (see
`catalog_loader.py`'s module docstring for the same rule stated from the
loader side).

Every schema in this registry is keyed by its own absolute `$id`, an RFC 4151
`tag:` URI (`tag:tarandevich.org,2026:xavet:assessment:...`, decision D4) --
there is no relative-path or filename-based resolution. A `tag:` URI is a
permanent, deliberately non-resolvable identifier, so keying on it implies no
dereferencing promise. The registry is **fail-closed by construction**: its
`retrieve` callback always raises :class:`UnresolvableReferenceError` for any
URI that was not already pre-loaded here. There is no network access and no
fallback filesystem lookup at resolve time -- an unregistered `$ref` is a bug,
not a lazy-load opportunity.

Files are read via `importlib.resources.files("tools.assessment")` rather
than a hand-built `Path(__file__).parent / ...`, so this module works
identically whether `tools.assessment` is imported from a plain checkout or
from an installed wheel/zipped package (packaging-safe resource access).
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

import yaml
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

PACKAGE = "tools.assessment"
VOCABULARY_RESOURCE_PARTS = ("catalog", "vocabulary.yaml")
SCHEMAS_SUBDIR = "schemas"


class UnresolvableReferenceError(LookupError):
    """Raised when a `$ref`/`$id` is not registered in the offline resolver
    registry built by :func:`build_registry`.

    The registry never falls back to retrieving anything at resolve time --
    only `vocabulary.yaml` and `schemas/*.json` are pre-loaded (never
    `criteria.yaml`, which is plain data, not a schema -- see
    `catalog_loader.py`). Any other URI, registered or not, that the
    registry's `retrieve` callback is asked to fetch raises this error
    immediately; :func:`resolve_ref` also raises this error (instead of a raw
    `referencing.exceptions.Unresolvable`) for any lookup that fails for any
    reason, so callers only need to catch one exception type.
    """


def _read_resource_text(*parts: str) -> str:
    """Read a resource's text via `importlib.resources`, packaging-safe:
    identical bytes whether `tools.assessment` is a plain checkout directory
    or an installed/zipped package."""
    target = resources.files(PACKAGE)
    for part in parts:
        target = target.joinpath(part)
    return target.read_text(encoding="utf-8")


def _load_vocabulary_schema() -> dict[str, Any]:
    return yaml.safe_load(_read_resource_text(*VOCABULARY_RESOURCE_PARTS))


def _load_schema_documents() -> list[dict[str, Any]]:
    """Every `schemas/*.json` document, parsed, sorted by filename for
    deterministic registration order. Returns an empty list if the `schemas/`
    directory does not exist yet -- true as of Task 3, before Task 5 onward
    add any schema files there."""
    schemas_dir = resources.files(PACKAGE).joinpath(SCHEMAS_SUBDIR)
    if not schemas_dir.is_dir():
        return []
    documents = []
    for entry in sorted(schemas_dir.iterdir(), key=lambda p: p.name):
        if entry.name.endswith(".json"):
            documents.append(json.loads(entry.read_text(encoding="utf-8")))
    return documents


def _retrieve(uri: str) -> Resource:
    """The registry's `retrieve` callback: always fail-closed. Every real
    schema this package owns is pre-loaded into the registry by
    :func:`build_registry` before any lookup happens, so this callback is
    only ever reached for a `$ref`/`$id` that is genuinely unregistered --
    exactly the condition this module must reject immediately, never resolve
    lazily."""
    raise UnresolvableReferenceError(
        f"{uri!r} is not registered in the offline resolver registry (only "
        f"vocabulary.yaml and schemas/*.json are pre-loaded; nothing is "
        f"fetched at resolve time -- register the schema first)"
    )


@cache
def build_registry() -> Registry:
    """Build the offline registry: `vocabulary.yaml` + every `schemas/*.json`
    document, each keyed by its own absolute `$id`. `criteria.yaml` (and any
    other plain-data catalog) is never part of this registry.

    Built once per process and shared: it holds only this package's own resources, and one session
    read validates some hundred records. Callers must not modify the documents it returns."""
    registry: Registry = Registry(retrieve=_retrieve)  # type: ignore[call-arg]  # an attrs alias mypy does not see

    vocabulary_schema = _load_vocabulary_schema()
    registry = registry.with_resource(
        vocabulary_schema["$id"],
        Resource.from_contents(vocabulary_schema, default_specification=DRAFT202012),
    )

    for schema in _load_schema_documents():
        registry = registry.with_resource(
            schema["$id"],
            Resource.from_contents(schema, default_specification=DRAFT202012),
        )

    return registry.crawl()


def resolve_ref(registry: Registry, ref: str) -> Any:
    """Resolve an absolute-URI `$ref` (e.g.
    `"tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1#/$defs/sut_layer"`)
    against `registry`, returning the resolved contents. Raises
    :class:`UnresolvableReferenceError`
    -- never a raw `referencing` exception -- for anything that cannot be
    resolved: an unregistered base URI, a registered document with no such
    pointer/anchor, or any other resolution failure."""
    try:
        resolved = registry.resolver().lookup(ref)
    except Unresolvable as exc:
        raise UnresolvableReferenceError(f"cannot resolve {ref!r}: {exc}") from exc
    return resolved.contents
