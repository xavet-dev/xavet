"""Deep Reference Project Contract (RPC) <-> reference-fact-manifest
conformance checking.

This module is **generic**: it takes only already-loaded plain dicts (a
schema-shaped RPC document, a schema-shaped reference-fact-manifest document)
and the manifest's raw bytes, and returns a plain list of issues. It never
imports anything from `tools.harness`, never knows anything EPB-specific
(no reference id is hard-coded, no source-file layout is assumed), and never
does file I/O of its own -- callers (tests, a future CLI) load the YAML/JSON
and read the manifest's bytes themselves and pass all three in. This mirrors
`tools/assessment/schema.py`'s structural-validation boundary: that module
validates one document's *shape* against one schema; this module validates
the *semantic* relationship between two already-shape-valid documents.

`check()` verifies the seven conditions design decision 7 of the plan lists,
plus two additional integrity checks (duplicate `canonical_id`s, duplicate
`variant_id`s) added after the plan closed, each producing zero or more
:class:`~tools.assessment.schema.ValidationIssue` entries (the same
result-item type `schema.py` already uses, so callers that already know how
to report one know how to report the other):

1. `reference_id` and `version` both match between the RPC and the manifest.
2. the RPC's `fact_manifest_ref.content_hash` matches the actual manifest
   bytes (`sha256:<64 hex>` over the raw bytes given).
3. every fact's `layer` is one of the RPC's `supported_layers`.
4. every suite variant's `input_class` is one of the RPC's
   `supported_input_classes`.
5. every fact `dependencies` entry and every suite variant `related_facts`
   entry resolves to a real fact `canonical_id` in the same manifest.
6. every `expected-output` fact's `fact_kind` is covered by at least one of
   the RPC's `oracle_capabilities[].compares_fact_kinds`.
7. every fact's `canonical_id` follows the normative
   `<layer>:<fact_kind>:<local_key>` grammar (charset `[A-Za-z0-9_./>-]`,
   `:` forbidden inside `local_key` -- plan design decision 2), AND the
   grammar's own `<layer>` and `<fact_kind>` segments actually match that
   fact's own `layer`/`fact_kind` fields (a fact must not be able to lie
   about its own identity in its id while passing shape validation). This
   grammar is universal (stated once, here, for any reference), not an
   EPB-specific rule -- `tools/harness/epb_manifest_builder.py` enforces
   the same grammar independently, at build time, for the one concrete
   reference that exists today.
8. no two facts share the same `canonical_id` -- a duplicate id would make
   `dependencies`/`related_facts` resolution ambiguous even though it
   trivially "resolves" to *a* fact.
9. no two suite variants share the same `variant_id` -- the same
   ambiguity as (8), for the identical reason, on `suite_variants[]`
   instead of `facts[]`. `tools/harness/epb_manifest_builder.py`'s
   `_check_unique_variant_ids` already enforces this at build time for the
   one concrete reference that exists today, but this module must guard it
   independently too: it is the generic, reference-neutral safety net for
   any hand-authored or future manifest, not just ones produced by that
   builder.

Nothing here raises for a violation -- every check accumulates issues and
`check()` returns the full list (empty if the pair is fully conformant), so a
caller can report every violation found in one pass rather than stopping at
the first.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from tools.assessment.schema import ValidationIssue

_CANONICAL_ID_TOKEN = r"[A-Za-z0-9_./>-]+"
_CANONICAL_ID_RE = re.compile(
    rf"^{_CANONICAL_ID_TOKEN}:{_CANONICAL_ID_TOKEN}:{_CANONICAL_ID_TOKEN}$"
)


def _issue(location: str, message: str, validator: str) -> ValidationIssue:
    return ValidationIssue(location=location, message=message, validator=validator)


def _check_reference_identity(
    contract: dict[str, Any], manifest: dict[str, Any]
) -> list[ValidationIssue]:
    issues = []
    contract_ref = contract.get("reference_id")
    manifest_ref = manifest.get("reference_id")
    if contract_ref != manifest_ref:
        issues.append(
            _issue(
                "<root>.reference_id",
                f"RPC reference_id {contract_ref!r} does not match manifest reference_id "
                f"{manifest_ref!r}",
                "reference-identity-mismatch",
            )
        )
    contract_version = contract.get("version")
    manifest_version = manifest.get("version")
    if contract_version != manifest_version:
        issues.append(
            _issue(
                "<root>.version",
                f"RPC version {contract_version!r} does not match manifest version "
                f"{manifest_version!r}",
                "reference-identity-mismatch",
            )
        )
    return issues


def _check_content_hash(contract: dict[str, Any], manifest_bytes: bytes) -> list[ValidationIssue]:
    fact_manifest_ref = contract.get("fact_manifest_ref") or {}
    declared_hash = fact_manifest_ref.get("content_hash")
    actual_hash = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if declared_hash != actual_hash:
        return [
            _issue(
                "<root>.fact_manifest_ref.content_hash",
                f"RPC fact_manifest_ref.content_hash {declared_hash!r} is stale: the manifest "
                f"bytes given actually hash to {actual_hash!r}",
                "stale-content-hash",
            )
        ]
    return []


def _check_layers_supported(
    contract: dict[str, Any], manifest: dict[str, Any]
) -> list[ValidationIssue]:
    supported = set(contract.get("supported_layers") or [])
    issues = []
    for fact in manifest.get("facts") or []:
        layer = fact.get("layer")
        if layer not in supported:
            issues.append(
                _issue(
                    f"facts[{fact.get('canonical_id')!r}].layer",
                    f"fact layer {layer!r} is not in the RPC's supported_layers {sorted(supported)!r}",
                    "layer-not-supported",
                )
            )
    return issues


def _check_input_classes_supported(
    contract: dict[str, Any], manifest: dict[str, Any]
) -> list[ValidationIssue]:
    supported = set(contract.get("supported_input_classes") or [])
    issues = []
    for variant in manifest.get("suite_variants") or []:
        input_class = variant.get("input_class")
        if input_class not in supported:
            issues.append(
                _issue(
                    f"suite_variants[{variant.get('variant_id')!r}].input_class",
                    f"suite variant input_class {input_class!r} is not in the RPC's "
                    f"supported_input_classes {sorted(supported)!r}",
                    "input-class-not-supported",
                )
            )
    return issues


def _check_references_resolve(manifest: dict[str, Any]) -> list[ValidationIssue]:
    facts = manifest.get("facts") or []
    fact_ids = {fact.get("canonical_id") for fact in facts}
    issues = []
    for fact in facts:
        for dependency in fact.get("dependencies") or []:
            if dependency not in fact_ids:
                issues.append(
                    _issue(
                        f"facts[{fact.get('canonical_id')!r}].dependencies",
                        f"dangling dependency: {dependency!r} does not resolve to any fact's "
                        "canonical_id",
                        "dangling-reference",
                    )
                )
    for variant in manifest.get("suite_variants") or []:
        for related in variant.get("related_facts") or []:
            if related not in fact_ids:
                issues.append(
                    _issue(
                        f"suite_variants[{variant.get('variant_id')!r}].related_facts",
                        f"dangling related_facts entry: {related!r} does not resolve to any "
                        "fact's canonical_id",
                        "dangling-reference",
                    )
                )
    return issues


def _check_oracle_capability_coverage(
    contract: dict[str, Any], manifest: dict[str, Any]
) -> list[ValidationIssue]:
    covered_kinds: set[str] = set()
    for capability in contract.get("oracle_capabilities") or []:
        covered_kinds.update(capability.get("compares_fact_kinds") or [])
    issues = []
    for fact in manifest.get("facts") or []:
        if fact.get("fact_role") != "expected-output":
            continue
        fact_kind = fact.get("fact_kind")
        if fact_kind not in covered_kinds:
            issues.append(
                _issue(
                    f"facts[{fact.get('canonical_id')!r}].fact_kind",
                    f"expected-output fact_kind {fact_kind!r} is not covered by any RPC "
                    "oracle_capabilities[].compares_fact_kinds",
                    "oracle-capability-missing",
                )
            )
    return issues


def _check_canonical_id_grammar(manifest: dict[str, Any]) -> list[ValidationIssue]:
    issues = []
    for fact in manifest.get("facts") or []:
        canonical_id = fact.get("canonical_id")
        if not isinstance(canonical_id, str) or not _CANONICAL_ID_RE.fullmatch(canonical_id):
            issues.append(
                _issue(
                    f"facts[{canonical_id!r}].canonical_id",
                    f"canonical_id {canonical_id!r} violates the <layer>:<fact_kind>:<local_key> "
                    "grammar (charset [A-Za-z0-9_./>-], ':' forbidden inside local_key)",
                    "canonical-id-grammar-violation",
                )
            )
            continue
        id_layer, id_fact_kind, _local_key = canonical_id.split(":", 2)
        layer = fact.get("layer")
        fact_kind = fact.get("fact_kind")
        if id_layer != layer or id_fact_kind != fact_kind:
            issues.append(
                _issue(
                    f"facts[{canonical_id!r}].canonical_id",
                    f"canonical_id {canonical_id!r}'s <layer>:<fact_kind> prefix "
                    f"({id_layer!r}:{id_fact_kind!r}) does not match this fact's own "
                    f"layer {layer!r} / fact_kind {fact_kind!r}",
                    "canonical-id-identity-mismatch",
                )
            )
    return issues


def _check_duplicate_canonical_ids(manifest: dict[str, Any]) -> list[ValidationIssue]:
    issues = []
    seen: set[str] = set()
    for fact in manifest.get("facts") or []:
        canonical_id = fact.get("canonical_id")
        if canonical_id in seen:
            issues.append(
                _issue(
                    f"facts[{canonical_id!r}].canonical_id",
                    f"duplicate canonical_id: {canonical_id!r} is used by more than one fact",
                    "duplicate-canonical-id",
                )
            )
        else:
            seen.add(canonical_id)
    return issues


def _check_duplicate_variant_ids(manifest: dict[str, Any]) -> list[ValidationIssue]:
    issues = []
    seen: set[str] = set()
    for variant in manifest.get("suite_variants") or []:
        variant_id = variant.get("variant_id")
        if variant_id in seen:
            issues.append(
                _issue(
                    f"suite_variants[{variant_id!r}].variant_id",
                    f"duplicate variant_id: {variant_id!r} is used by more than one suite variant",
                    "duplicate-variant-id",
                )
            )
        else:
            seen.add(variant_id)
    return issues


def check(
    contract: dict[str, Any],
    manifest: dict[str, Any],
    manifest_bytes: bytes,
) -> list[ValidationIssue]:
    """Deep conformance check between an already-loaded RPC document
    (`contract`), an already-loaded reference-fact-manifest document
    (`manifest`), and the manifest's own raw bytes (`manifest_bytes`, used
    only to verify the RPC's declared content hash -- never re-derived from
    `manifest` itself, since a stale hash must be detectable even when the
    dict and the bytes it was parsed from have drifted apart).

    Returns every issue found, in a fixed check order (identity, content
    hash, layer coverage, input-class coverage, dangling references, oracle
    coverage, canonical-id grammar/identity, duplicate canonical_ids,
    duplicate variant_ids) -- an empty list means the pair is fully
    conformant. Never raises for a conformance violation; never does file
    I/O; never imports anything reference-specific.
    """
    issues: list[ValidationIssue] = []
    issues += _check_reference_identity(contract, manifest)
    issues += _check_content_hash(contract, manifest_bytes)
    issues += _check_layers_supported(contract, manifest)
    issues += _check_input_classes_supported(contract, manifest)
    issues += _check_references_resolve(manifest)
    issues += _check_oracle_capability_coverage(contract, manifest)
    issues += _check_canonical_id_grammar(manifest)
    issues += _check_duplicate_canonical_ids(manifest)
    issues += _check_duplicate_variant_ids(manifest)
    return issues
