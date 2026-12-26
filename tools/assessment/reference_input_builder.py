"""Reference-neutral reference-input package builder (M2b2).

Builds the two developer-facing, frozen artifacts a reference-input package
consists of: the **payload** (`reference-input-payload.schema.json` -- the
actual safe content) and the **manifest**
(`reference-input-manifest.schema.json` -- the provenance-binding index that
references the payload by digest, never copying it). Like
`reference_selector.py`/`manifest_conformance.py`, this module is
reference-neutral: it takes already-loaded plain dicts/bytes and does no
file I/O and no `tools.harness` import of its own -- a future reference's
ARXML (or other non-JSON-Pointer) selectors are resolved by a
caller-supplied ``arxml_resolver``, never by code living here.

Task 2 implemented the **materializer** slice: ``materialize_payload`` plus
its two generic helpers, ``_canonical_json_digest`` (canonical-JSON digest,
byte-identical to `tools.harness.epb_manifest_builder.compute_content_digest`'s
algorithm -- Decision #5, cross-checked by a dedicated test rather than
importing that module here) and ``_resolve_json_pointer`` (strict RFC 6901
resolution, fail-closed on any non-resolving segment).

Task 3 (this task) adds the **provenance-verifying builder**
(``build_reference_input_manifest``) and the **atomic pipeline**
(``build_reference_input_package``) -- the module's public entry point
(Decision #2). The pipeline is the only place a `SelectionResult` is ever
computed: it validates the profile/RPC/fact-manifest, checks the profile's
cross-field invariants, deep-conformance-checks the RPC against the
fact-manifest, resolves scope (M2a), selects (M2b1), fails closed on any
`blocking_issues`, materializes, and builds -- in the fixed order the plan's
Technical Details section specifies, honoring every existing callee's
documented precondition. It therefore imports the other `tools.assessment`
modules that own each of those steps (`schema`, `profile_invariants`,
`manifest_conformance`, `scope_resolver`, `reference_selector`) -- all
reference-neutral siblings, never `tools.harness`.

Oracle safety: ``materialize_payload`` resolves **only** the selectors
belonging to ``selection["input_facts"]`` -- `held_back_oracle_facts` is
never touched, so oracle content that shares a source file with input
content (e.g. EPB's `canonical/test_vectors.yaml`, whose stimulus/
expectation selectors interleave in the same document) can never leak into
the payload. As defense-in-depth, every fact materialized here is asserted
to be ``fact_role: input`` even though `SelectionResult.input_facts` should
already guarantee that (Decision #3 of the plan).
"""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Callable

import yaml

from tools.assessment import _yaml_loading
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest
from tools.assessment.manifest_conformance import check as check_manifest_conformance
from tools.assessment.profile_invariants import check_invariants
from tools.assessment.reference_selector import select_scoped_facts
from tools.assessment.schema import validate_data
from tools.assessment.scope_resolver import resolve_scope

#: `path, selector -> resolved node`, supplied by the caller for selectors
#: that are not RFC 6901 JSON Pointers (e.g. EPB's ARXML entity-locator
#: selectors, resolved by `tools.harness`'s reader in EPB-integration
#: tests/callers -- never imported here).
ArxmlResolver = Callable[[str, str], Any]


class ReferenceInputBuildError(ValueError):
    """Raised for anything this module requires to fail closed, never pass
    silently: a non-resolving JSON Pointer selector, an ARXML-shaped
    selector with no `arxml_resolver` supplied, a materialized fact whose
    recomputed digest disagrees with its origin `content_digest`, a fact
    that is not `fact_role: input`, a schema-invalid/invariant-violating
    profile, a non-conformant RPC/fact-manifest pair, a non-empty
    `blocking_issues` on the computed selection, a `source_manifest` that
    does not verifiably parse from `source_manifest_bytes`, a selected fact
    that does not verifiably match the source manifest, a broken
    `selected_facts <-> payload_entries` bijection, or a payload entry whose
    declared `content_digest` disagrees with the digest recomputed from its
    own `nodes`."""


# --------------------------------------------------------------------------
# Generic helpers: RFC 6901 JSON Pointer resolution + canonical-JSON digest
#
# The canonical-JSON digest (`_canonical_json_digest`, imported from
# `tools.assessment._canonical_json` -- shared with `reference_selector.py`'s
# `_rules_content_hash`) is byte-identical to
# `tools.harness.epb_manifest_builder.compute_content_digest`'s algorithm
# (verified by `test_reference_input_builder.py`'s cross-check test), but
# reimplemented independently there rather than imported, so `tools.assessment`
# stays free of any `tools.harness` dependency (Decision #5). RFC 6901 JSON
# Pointer resolution (`_resolve_json_pointer` below) follows the same
# reimplemented-not-imported discipline for the same reason.
# --------------------------------------------------------------------------


def _resolve_json_pointer(doc: Any, pointer: str) -> Any:
    """Strictly resolve one RFC 6901 JSON Pointer against an already-loaded
    document. Raises :class:`ReferenceInputBuildError` if any segment does
    not resolve -- a pointer that does not resolve is always a build error,
    never silently skipped."""
    if not pointer.startswith("/"):
        raise ReferenceInputBuildError(
            f"selector {pointer!r} is not an RFC 6901 JSON Pointer (must start with '/')"
        )
    node = doc
    for raw_segment in pointer[1:].split("/"):
        if re.search(r"~(?![01])", raw_segment):
            raise ReferenceInputBuildError(
                f"selector {pointer!r}: segment {raw_segment!r} has an invalid RFC 6901 "
                "escape sequence (only '~0' and '~1' are defined)"
            )
        segment = raw_segment.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            if not re.fullmatch(r"\d+", segment):
                raise ReferenceInputBuildError(
                    f"selector {pointer!r}: non-integer index {segment!r} into a list"
                )
            if segment != "0" and segment.startswith("0"):
                raise ReferenceInputBuildError(
                    f"selector {pointer!r}: index {segment!r} has a leading zero, not a "
                    "valid RFC 6901 array index (must be '0' or a digit sequence not "
                    "starting with '0')"
                )
            index = int(segment)
            if index >= len(node):
                raise ReferenceInputBuildError(
                    f"selector {pointer!r}: index {index} out of range "
                    f"(list has {len(node)} item(s))"
                )
            node = node[index]
        elif isinstance(node, dict):
            if segment not in node:
                raise ReferenceInputBuildError(f"selector {pointer!r}: key {segment!r} not found")
            node = node[segment]
        else:
            raise ReferenceInputBuildError(
                f"selector {pointer!r}: cannot descend into a leaf value at {segment!r}"
            )
    return node


# --------------------------------------------------------------------------
# Selector resolution (JSON Pointer, generic; ARXML, delegated)
# --------------------------------------------------------------------------


def _resolve_selector(
    path: str,
    selector: str,
    source_docs: dict[str, Any],
    arxml_resolver: ArxmlResolver | None,
) -> Any:
    """Resolve one `source.selectors[]` entry against `source_docs` (a
    `path -> already-loaded document` mapping). RFC 6901 JSON Pointers
    (selectors starting with `/`) are resolved generically; any other
    selector shape is assumed to be a non-generic (e.g. ARXML) entity
    locator and is delegated to `arxml_resolver(path, selector)` -- if none
    was supplied, this fails closed with a documented error rather than
    guessing."""
    if selector.startswith("/"):
        if path not in source_docs:
            raise ReferenceInputBuildError(
                f"no source document supplied for path {path!r} (needed to resolve "
                f"selector {selector!r})"
            )
        return _resolve_json_pointer(source_docs[path], selector)
    if arxml_resolver is None:
        raise ReferenceInputBuildError(
            f"selector {selector!r} on {path!r} is not an RFC 6901 JSON Pointer (does not "
            "start with '/') and no arxml_resolver was supplied to resolve it -- "
            "reference_input_builder has no built-in non-generic selector resolution "
            "(reference-neutrality discipline); pass an arxml_resolver=(path, selector) "
            "-> node callable for references with non-JSON-Pointer selectors"
        )
    return arxml_resolver(path, selector)


# --------------------------------------------------------------------------
# Materializer
# --------------------------------------------------------------------------


def materialize_payload(
    selection: dict[str, Any],
    source_docs: dict[str, Any],
    *,
    reference_id: str,
    version: str,
    arxml_resolver: ArxmlResolver | None = None,
) -> dict[str, Any]:
    """Materialize the safe, format-frozen payload from `selection`'s
    **input side only** (`selection["input_facts"]`) -- `held_back_oracle_
    facts` is never read, so oracle content can never reach the returned
    payload, even when an oracle's selectors point into the same source
    document as a selected input's (Decision #5 of the plan).

    For each input fact: assert `fact_role: input` (defense-in-depth --
    Decision #3); resolve its `source.selectors` in order into `nodes` (RFC
    6901 JSON Pointer against `source_docs[source.path]`, or
    `arxml_resolver(path, selector)` for a non-JSON-Pointer selector, else
    raise) -- each resolved node is deep-copied before it is kept, so the
    returned payload never aliases mutable state inside `source_docs` or an
    `arxml_resolver`'s return value; recompute the canonical-JSON digest over
    `nodes` and assert it equals the fact's own `content_digest` (fail closed
    on any mismatch, e.g. a stale/tampered manifest). Returns a
    `reference-input-payload.schema.json`-shaped dict: `reference_id`,
    `version` (both supplied by the caller -- `SelectionResult` carries
    neither), and `entries` sorted by `canonical_id`.

    Raises :class:`ReferenceInputBuildError` for a non-`input` fact, a
    non-resolving selector, an unresolvable non-JSON-Pointer selector with
    no `arxml_resolver`, or a digest mismatch.
    """
    entries: list[dict[str, Any]] = []
    for fact in selection.get("input_facts") or []:
        canonical_id = fact["canonical_id"]
        if fact.get("fact_role") != "input":
            raise ReferenceInputBuildError(
                f"materialize_payload: fact {canonical_id!r} is not fact_role: input "
                f"(got {fact.get('fact_role')!r}) -- refusing to materialize a non-input fact"
            )
        source = fact["source"]
        path = source["path"]
        # Deep-copy every resolved node: `_resolve_selector` can return a
        # mutable node held by reference inside `source_docs` (a dict/list
        # reached by descending a JSON Pointer) or returned by a
        # caller-supplied `arxml_resolver`. Without copying, mutating
        # `source_docs`/resolver-returned nodes after this call mutates the
        # payload already returned to (and possibly already digested/
        # persisted by) the caller, silently invalidating
        # `manifest["payload_ref"]["content_hash"]`.
        nodes = [
            copy.deepcopy(_resolve_selector(path, selector, source_docs, arxml_resolver))
            for selector in source["selectors"]
        ]
        content_digest = _canonical_json_digest(nodes)
        if content_digest != fact["content_digest"]:
            raise ReferenceInputBuildError(
                f"materialize_payload: fact {canonical_id!r}'s recomputed content_digest "
                f"{content_digest!r} does not equal its origin content_digest "
                f"{fact['content_digest']!r} -- the source document(s) no longer match the "
                "fact manifest this selection was computed from"
            )
        entries.append(
            {
                "canonical_id": canonical_id,
                "layer": fact["layer"],
                "fact_kind": fact["fact_kind"],
                "nodes": nodes,
                "content_digest": content_digest,
            }
        )

    entries.sort(key=lambda entry: entry["canonical_id"])

    return {
        "reference_id": reference_id,
        "version": version,
        "entries": entries,
    }


# --------------------------------------------------------------------------
# build_reference_input_manifest -- the provenance-verifying builder
# --------------------------------------------------------------------------


def _validate_schema_or_raise(data: Any, schema_name: str, *, label: str) -> None:
    """Run `schema.validate_data` and raise :class:`ReferenceInputBuildError`
    if it finds any issue -- `validate_data` itself never raises on invalid
    data (Technical Details call-chain steps 1-2), so the caller is
    responsible for inspecting `.issues` and failing closed."""
    result = validate_data(data, schema_name, source_label=label)
    if not result.ok:
        raise ReferenceInputBuildError(
            f"{label} is not schema-valid against {schema_name}.schema.json:\n"
            f"{result.format_report()}"
        )


def _verify_selected_facts_against_source_manifest(
    input_facts: list[dict[str, Any]], source_manifest: dict[str, Any]
) -> None:
    """Look up each selected `fact_role: input` fact in `source_manifest` by
    `canonical_id` and assert `fact_role`/`layer`/`fact_kind`/`source`
    (path+selectors)/`content_digest` all match -- defense-in-depth against a
    `SelectionResult` that did not actually come from `source_manifest`
    (Decision #4 of the plan). `select_scoped_facts` always produces facts
    that satisfy this by construction (it deep-copies straight from the
    manifest); this exists to catch a hand-crafted or tampered
    `SelectionResult` passed to this lower-level function directly, and to
    verify the property independently rather than trusting the caller."""
    facts_by_id = {fact.get("canonical_id"): fact for fact in source_manifest.get("facts") or []}
    for fact in input_facts:
        canonical_id = fact.get("canonical_id")
        origin = facts_by_id.get(canonical_id)
        if origin is None:
            raise ReferenceInputBuildError(
                f"selected fact {canonical_id!r} does not exist in source_manifest -- refusing "
                "to build a manifest for a selection not verifiably drawn from this source"
            )
        for field_name in ("fact_role", "layer", "fact_kind", "content_digest"):
            if fact.get(field_name) != origin.get(field_name):
                raise ReferenceInputBuildError(
                    f"selected fact {canonical_id!r}'s {field_name} ({fact.get(field_name)!r}) "
                    f"does not match source_manifest's ({origin.get(field_name)!r}) -- refusing "
                    "to build a manifest from a mismatched/tampered selection"
                )
        if fact.get("source") != origin.get("source"):
            raise ReferenceInputBuildError(
                f"selected fact {canonical_id!r}'s source (path/selectors) does not match "
                "source_manifest's -- refusing to build a manifest from a mismatched/tampered "
                "selection"
            )
        if fact.get("fact_role") != "input":
            raise ReferenceInputBuildError(
                f"selected fact {canonical_id!r} is not fact_role: input (got "
                f"{fact.get('fact_role')!r}) -- refusing to build a manifest that would bind an "
                "oracle fact into selected_facts"
            )


def _bijection_check(
    input_facts: list[dict[str, Any]], payload_entries: list[dict[str, Any]]
) -> None:
    """Assert `input_facts` <-> `payload_entries` is an exact bijection by
    `canonical_id`: no duplicates on either side, no selected fact left
    without a matching payload entry, and -- the specific leak this guards
    against (Decision #4: "rejects extra payload entries") -- no **extra**
    payload entry with no matching selected fact."""
    selected_ids = [fact["canonical_id"] for fact in input_facts]
    payload_ids = [entry["canonical_id"] for entry in payload_entries]
    if len(selected_ids) != len(set(selected_ids)):
        raise ReferenceInputBuildError("selected_facts contains a duplicate canonical_id")
    if len(payload_ids) != len(set(payload_ids)):
        raise ReferenceInputBuildError("payload_entries contains a duplicate canonical_id")
    selected_set = set(selected_ids)
    payload_set = set(payload_ids)
    extra = sorted(payload_set - selected_set)
    if extra:
        raise ReferenceInputBuildError(
            f"payload has extra entr{'y' if len(extra) == 1 else 'ies'} not present in "
            f"selected_facts: {extra!r} -- refusing to build a manifest that would bind "
            "un-selected payload content"
        )
    missing = sorted(selected_set - payload_set)
    if missing:
        raise ReferenceInputBuildError(
            f"selected_facts {missing!r} have no corresponding payload_entries -- the payload "
            "and the selection have drifted apart"
        )


def build_reference_input_manifest(
    selection: dict[str, Any],
    *,
    profile_id: str,
    reference_id: str,
    version: str,
    rpc: dict[str, Any],
    source_manifest: dict[str, Any],
    source_manifest_bytes: bytes,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Build the `reference-input-manifest.schema.json`-shaped provenance-
    binding index from a computed `SelectionResult` (`selection`) plus the
    verified RPC/source-manifest/payload the pipeline already produced.

    Fails closed (raises :class:`ReferenceInputBuildError`) on: a non-empty
    `selection["blocking_issues"]` (Decision #3/Problem #1 -- checked
    first, before any other derivation); the payload's own `reference_id`/
    `version` not matching the ones passed in; `rpc`'s `reference_id`/
    `version` not matching; `source_manifest_bytes` not hashing to
    `rpc["fact_manifest_ref"]["content_hash"]` (a mismatched/stale source);
    `source_manifest` not being what `source_manifest_bytes` actually parses
    to (a hash match alone does not prove `source_manifest`, the dict every
    later check runs against, was truly parsed from those bytes); any
    selected fact not verifiably present in `source_manifest` with matching
    `fact_role`/`layer`/`fact_kind`/`source`/`content_digest`; a broken
    `selected_facts <-> payload_entries` bijection (including extra payload
    entries); or a payload entry's `content_digest` disagreeing with both
    its selected fact's `content_digest` and its own recomputed digest over
    `entry["nodes"]`.

    Every identity/hash field in the returned manifest is *derived* from
    these verified inputs, never independently asserted by a caller-supplied
    field (Decision #4 of the plan): `scope_ref` from `profile_id` (the
    pipeline's validated profile) + `selection["selection_basis"]`;
    `selection_rules_ref` from `selection["selection_basis"]
    ["selection_rules"]`; `source_manifest_ref` from
    `rpc["fact_manifest_ref"]` (`path`) + the freshly recomputed hash of
    `source_manifest_bytes`; `rpc_ref` from the verified `rpc`;
    `payload_ref.content_hash` = `_canonical_json_digest(payload)`. No
    `held_back_oracle_facts`/`blocking_issues` field exists on the returned
    manifest -- oracle facts and blocking issues never reach it.
    """
    blocking_issues = selection.get("blocking_issues") or []
    if blocking_issues:
        raise ReferenceInputBuildError(
            f"refusing to build a reference-input manifest: {len(blocking_issues)} "
            f"blocking_issue(s) present in the selection: {blocking_issues!r}"
        )

    if payload.get("reference_id") != reference_id or payload.get("version") != version:
        raise ReferenceInputBuildError(
            f"payload identity ({payload.get('reference_id')!r}, {payload.get('version')!r}) "
            f"does not match the derived identity ({reference_id!r}, {version!r})"
        )

    if rpc.get("reference_id") != reference_id or rpc.get("version") != version:
        raise ReferenceInputBuildError(
            f"RPC identity ({rpc.get('reference_id')!r}, {rpc.get('version')!r}) does not match "
            f"the derived identity ({reference_id!r}, {version!r})"
        )

    fact_manifest_ref = rpc.get("fact_manifest_ref") or {}
    actual_source_hash = "sha256:" + hashlib.sha256(source_manifest_bytes).hexdigest()
    declared_source_hash = fact_manifest_ref.get("content_hash")
    if declared_source_hash != actual_source_hash:
        raise ReferenceInputBuildError(
            f"source_manifest_bytes hashes to {actual_source_hash!r}, but the RPC's "
            f"fact_manifest_ref.content_hash declares {declared_source_hash!r} -- refusing to "
            "bind a manifest to mismatched/stale source bytes"
        )

    # A matching hash only proves `source_manifest_bytes` is *some* bytes the
    # RPC expects -- it does not prove `source_manifest` (the dict every
    # later check below is run against) was actually parsed from those
    # bytes. Without this, a caller could pass the genuine bytes (so the
    # hash check above passes) alongside an unrelated/hand-crafted
    # `source_manifest` dict, and every downstream check would verify
    # `selection`/`payload` against that unrelated dict while the manifest
    # claims provenance from the real bytes. Re-parsing and comparing closes
    # that gap: `source_manifest` must be exactly what `source_manifest_bytes`
    # actually parses to.
    try:
        reparsed_source_manifest = _yaml_loading.safe_load(source_manifest_bytes)
    except yaml.YAMLError as exc:
        raise ReferenceInputBuildError(
            f"source_manifest_bytes could not be parsed as YAML/JSON to verify it matches "
            f"source_manifest: {exc}"
        ) from exc
    if reparsed_source_manifest != source_manifest:
        raise ReferenceInputBuildError(
            "source_manifest does not match the document parsed from source_manifest_bytes -- "
            "refusing to build a manifest for a source_manifest not verifiably drawn from these "
            "bytes"
        )

    input_facts = selection.get("input_facts") or []
    _verify_selected_facts_against_source_manifest(input_facts, source_manifest)

    payload_entries = payload.get("entries") or []
    _bijection_check(input_facts, payload_entries)

    payload_entries_by_id = {entry["canonical_id"]: entry for entry in payload_entries}
    for fact in input_facts:
        entry = payload_entries_by_id[fact["canonical_id"]]
        # Recompute the digest from `entry["nodes"]` itself -- never trust
        # `entry["content_digest"]` as a bare label. Without this, a
        # tampered/hand-crafted payload could carry oracle or otherwise
        # altered `nodes` while leaving the original (correct) digest field
        # untouched, and the check below (which only compares two *declared*
        # digest fields to each other) would not catch it.
        recomputed_digest = _canonical_json_digest(entry.get("nodes"))
        if recomputed_digest != entry["content_digest"]:
            raise ReferenceInputBuildError(
                f"payload entry {fact['canonical_id']!r}'s declared content_digest "
                f"{entry['content_digest']!r} does not match the digest recomputed from its "
                f"own nodes ({recomputed_digest!r}) -- refusing to build a manifest for a "
                "payload entry whose nodes were tampered with after its digest was set"
            )
        if entry["content_digest"] != fact["content_digest"]:
            raise ReferenceInputBuildError(
                f"payload entry {fact['canonical_id']!r}'s content_digest "
                f"{entry['content_digest']!r} does not match its selected fact's "
                f"content_digest {fact['content_digest']!r}"
            )

    selection_basis = selection.get("selection_basis") or {}
    scope_ref = {
        "profile_id": profile_id,
        "layers": list(selection_basis.get("layers_in_scope") or []),
        "per_layer_operations": {
            layer: list(operations)
            for layer, operations in (selection_basis.get("per_layer_operations") or {}).items()
        },
    }
    selection_rules_ref = dict(selection_basis.get("selection_rules") or {})

    selected_facts = [
        {
            "canonical_id": fact["canonical_id"],
            "layer": fact["layer"],
            "fact_kind": fact["fact_kind"],
            "content_digest": fact["content_digest"],
            "payload_ref": fact["canonical_id"],
        }
        for fact in sorted(input_facts, key=lambda f: f["canonical_id"])
    ]
    payload_entries_out = [
        {"canonical_id": entry["canonical_id"], "content_digest": entry["content_digest"]}
        for entry in sorted(payload_entries, key=lambda e: e["canonical_id"])
    ]
    coverage_gaps = [
        {"claim": gap["claim"], "reason": gap["reason"]}
        for gap in selection.get("coverage_gaps") or []
    ]

    return {
        "reference_id": reference_id,
        "version": version,
        "scope_ref": scope_ref,
        "selection_rules_ref": selection_rules_ref,
        "source_manifest_ref": {
            "path": fact_manifest_ref.get("path"),
            "content_hash": actual_source_hash,
        },
        "rpc_ref": {"reference_id": rpc.get("reference_id"), "version": rpc.get("version")},
        "payload_ref": {"content_hash": _canonical_json_digest(payload)},
        "selected_facts": selected_facts,
        "payload_entries": payload_entries_out,
        "coverage_gaps": coverage_gaps,
    }


# --------------------------------------------------------------------------
# build_reference_input_package -- the atomic public pipeline (Decision #2)
# --------------------------------------------------------------------------


def build_reference_input_package(
    profile: dict[str, Any],
    *,
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    source_manifest_bytes: bytes,
    source_docs: dict[str, Any],
    rules: dict[str, Any],
    arxml_resolver: ArxmlResolver | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The public, atomic entry point (Decision #2 of the plan). Runs the
    fixed external-contract call chain the plan's Technical Details section
    specifies, in this exact order, honoring every existing callee's
    documented precondition:

    1. `validate_data(profile, "sut-profile")` -> raise on any issue.
    2. `validate_data(rpc, "reference-project-contract")` and
       `validate_data(fact_manifest, "reference-fact-manifest")` -> raise on
       any issue (shape-valid before conformance).
    3. `check_invariants(profile)` -> raise on any issue (assumes 1 passed;
       catches duplicate ids/dangling refs the schema deliberately does not
       -- `resolve_scope` assumes an invariant-clean profile).
    4. `manifest_conformance.check(rpc, fact_manifest, source_manifest_bytes)`
       -> raise on any issue (assumes 2 passed).
    5. `resolve_scope(profile)` (M2a) -- assumes a schema-valid,
       invariant-clean profile (now guaranteed by 1+3).
    6. `select_scoped_facts(resolved_scope, fact_manifest, rpc, rules=rules)`
       (M2b1) -> `SelectionResult`; raise if `.blocking_issues`.
    7. `reference_id`/`version` := `fact_manifest["reference_id"]`/`["version"]`
       (verified source).
    8. `materialize_payload(selection, source_docs, reference_id=...,
       version=..., arxml_resolver=...)`.
    9. `build_reference_input_manifest(selection, profile_id=profile
       ["profile_id"], reference_id=..., version=..., rpc=rpc,
       source_manifest=fact_manifest, source_manifest_bytes=
       source_manifest_bytes, payload=payload)`.

    Every one of `validate_data`/`check_invariants`/`manifest_conformance
    .check` returns a list of issues (or a result with `.issues`) and never
    raises on its own -- this function is what inspects each and fails
    closed (Problem #2/#3 of the plan). Because the `SelectionResult` is
    **computed** here from verified inputs and is never accepted as an
    external parameter, a selection built from mismatched rules/scope on
    the same manifest cannot be injected at this boundary -- the class of
    attack is structurally removed, not merely checked for.

    Returns `(manifest, payload)`.
    """
    _validate_schema_or_raise(
        profile, "sut-profile", label="<build_reference_input_package profile>"
    )
    _validate_schema_or_raise(
        rpc, "reference-project-contract", label="<build_reference_input_package rpc>"
    )
    _validate_schema_or_raise(
        fact_manifest,
        "reference-fact-manifest",
        label="<build_reference_input_package fact_manifest>",
    )

    invariant_issues = check_invariants(profile)
    if invariant_issues:
        raise ReferenceInputBuildError(
            "profile fails profile_invariants.check_invariants: "
            + "; ".join(str(issue) for issue in invariant_issues)
        )

    conformance_issues = check_manifest_conformance(rpc, fact_manifest, source_manifest_bytes)
    if conformance_issues:
        raise ReferenceInputBuildError(
            "rpc/fact_manifest fail manifest_conformance.check: "
            + "; ".join(str(issue) for issue in conformance_issues)
        )

    resolved_scope = resolve_scope(profile)
    selection = select_scoped_facts(resolved_scope, fact_manifest, rpc, rules=rules)
    if selection["blocking_issues"]:
        raise ReferenceInputBuildError(
            f"refusing to build a reference-input package: "
            f"{len(selection['blocking_issues'])} blocking_issue(s) in the computed selection: "
            f"{selection['blocking_issues']!r}"
        )

    reference_id = fact_manifest["reference_id"]
    version = fact_manifest["version"]

    payload = materialize_payload(
        selection,
        source_docs,
        reference_id=reference_id,
        version=version,
        arxml_resolver=arxml_resolver,
    )

    manifest = build_reference_input_manifest(
        selection,
        profile_id=profile["profile_id"],
        reference_id=reference_id,
        version=version,
        rpc=rpc,
        source_manifest=fact_manifest,
        source_manifest_bytes=source_manifest_bytes,
        payload=payload,
    )

    return manifest, payload
