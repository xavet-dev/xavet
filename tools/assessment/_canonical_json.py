"""Shared canonical-JSON digest helper for `tools.assessment`-internal
modules.

`reference_selector.py`'s `_rules_content_hash` (M2b1) and
`reference_input_builder.py`'s `_canonical_json_digest` (M2b2) both need the
same algorithm -- `sha256:<64 hex>` over the canonical-JSON serialization
(UTF-8, sorted keys, compact separators) of an already-loaded plain dict/list
-- so this module is the single internal implementation both import,
following this repo's underscore-prefixed internal-module convention (see
`tools/assessment/tests/_wheel_inventory.py` et al.).

This is deliberately **not** shared with
`tools.harness.epb_manifest_builder.compute_content_digest`, which
reimplements the identical algorithm independently across the
harness/assessment boundary: `tools.assessment` must never import `tools.harness`. Byte-identity
between the two independent implementations is asserted by a dedicated drift-guard
test in `tools/assessment/tests/test_reference_input_builder.py`, the one
test file permitted to import `tools.harness` for that sole purpose.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json_bytes(obj: Any) -> bytes:
    """UTF-8 canonical-JSON serialization of `obj`: sorted keys, no ASCII
    escaping, compact `(",", ":")` separators."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def canonical_json_digest(obj: Any) -> str:
    """``sha256:<64 hex>`` over :func:`canonical_json_bytes`'s serialization
    of `obj` -- serialization-independent (whitespace/key-order differences
    in how `obj` was originally parsed never change the digest)."""
    return "sha256:" + hashlib.sha256(canonical_json_bytes(obj)).hexdigest()
