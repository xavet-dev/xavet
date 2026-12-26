"""Shared recursive walkers: the leaf fields of `schemas/sut-profile.schema.json`, and every dict of
any document.

`test_information_request_coverage.py` (Part C, Task 1) and `test_m1_acceptance.py` (Part C, Task 4)
both need to recursively enumerate every leaf field of the SUT Profile schema -- through `$defs` and
array `items` -- to check Information Request coverage. This module is the single source of truth
for what counts as a "leaf" so a future schema-shape extension (e.g. a new nesting form) only needs
fixing in one place.

The session records' schema tests (`test_trial_record_schema.py` and its siblings) use the second
walker, `_iter_nodes`, on their schema documents.
"""

from __future__ import annotations

from typing import Any, Iterator

#: Not a URN: decision D4 moved every owned identifier to an RFC 4151 `tag:` URI, so this constant
#: is named for what it is -- an `$id` prefix -- rather than for a scheme it no longer uses.
VOCABULARY_ID_PREFIX = "tag:tarandevich.org,2026:xavet:assessment:vocabulary"


def iter_schema_leaves(schema_doc: dict[str, Any]) -> Iterator[str]:
    """Yield every leaf field's `schema_pointer` in `schema_doc`, walked recursively from the
    document root through `properties`, local `$ref`s (`#/$defs/...`), and array `items`.

    A node is a **leaf** once it is neither an object-with-properties nor an array-with-items after
    resolving any local `$ref` -- in particular, a `$ref` into `vocabulary.yaml`
    (`tag:tarandevich.org,2026:xavet:assessment:vocabulary:...`) is always a leaf (every vocabulary
    `$defs` entry is a plain string enum; `test_schema_conventions.py` already enforces that no
    schema restates an `enum` locally, so this walker never needs to actually resolve the vocabulary
    document to know that).
    """

    def walk(node: dict[str, Any], path: str) -> Iterator[str]:
        if "$ref" in node:
            ref = node["$ref"]
            if ref.startswith(VOCABULARY_ID_PREFIX):
                yield path
                return
            if ref.startswith("#/$defs/"):
                resolved = schema_doc["$defs"][ref.split("/")[-1]]
                yield from walk(resolved, path)
                return
            raise ValueError(f"unexpected $ref outside vocabulary/local $defs: {ref!r}")
        if node.get("type") == "object" and "properties" in node:
            for prop, subschema in node["properties"].items():
                yield from walk(subschema, f"{path}/{prop}")
            return
        if node.get("type") == "array" and "items" in node:
            yield from walk(node["items"], f"{path}[]")
            return
        yield path

    yield from walk(schema_doc, "")


def _iter_nodes(node):
    """Every dict anywhere in the document, the walk `test_schema_conventions.py` uses."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_nodes(item)
