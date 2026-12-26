"""Operation-aware reference-fact selection (M2b1).

`select_scoped_facts` is the reference-neutral counterpart to
`manifest_conformance.check`: it takes already-loaded plain dicts (an M2a
`resolve_scope(...)` result, a schema-shaped reference-fact-manifest
document, a schema-shaped Reference Project Contract, and the loaded
`reference-selection-rules.yaml` catalog) and returns a plain, internal
`SelectionResult` dict -- no external artifact, no JSON schema (Decision #8).
It never imports anything from `tools.harness`, never hard-codes a reference
id, and never does file I/O of its own; callers load everything and pass it
in, exactly like `manifest_conformance.check` and `scope_resolver
.resolve_scope`.

**Precondition (documented, not re-checked here):** `resolved_scope` comes
from an M2a `resolve_scope` on a schema-valid, `profile_invariants`-clean
profile, and `fact_manifest`/`rpc` are shape-valid -- the M2b2 atomic
pipeline guarantees this ordering before calling here. Like
`applicability.py`/`manifest_conformance.py`, this module trusts its
documented precondition rather than re-validating.

Task 2 implemented the **input-selection + benign-coverage-gap** portion of
the algorithm (rule-seeded `selectable: true` inputs, Decision #2a; forward
closure over input `dependencies`; `coverage_gaps` for `unsupported` claims
and for supported claims matching zero selectable facts).

Task 3 adds the rest: the **reverse** oracle pass (Decision #3 -- an
`expected-output` fact is held back iff its `dependencies` is non-empty and
fully contained in the selected input set), capability annotation
(`comparing_capability_ids`, Decision #4), and the two blocking-issue
detectors that never silently drop or vacuously select anything: a
corrupt `input` -> `expected-output` dependency edge encountered during
forward closure (Decision #5), and any dependency-free `expected-output`
fact present anywhere in the manifest once the selection is non-empty
(Decision #6).
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from tools.assessment import catalog_loader
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest

#: `input_facts[].selection_reason` values (Decision #8). A fact reached both
#: as a direct rule seed and via dependency closure is recorded as `"seed"`
#: -- the direct match is the stronger, more informative reason.
REASON_SEED = "seed"
REASON_DEPENDENCY = "dependency"


def _rules_by_claim(rules: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(entry["claim"]["layer"], entry["claim"]["operation"]): entry for entry in rules}


def _copy_fact(fact: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Return a copy of `fact` safe to mutate independently of `fact_manifest`:
    a shallow `{**fact, ...}` merge only copies the top-level dict, leaving
    nested mutable fields (`dependencies` list, `source` dict) shared by
    reference with the caller's manifest. Deep-copy `fact` first, then merge
    in `extra` result-only annotations (`selection_reason`/`rule_ids`,
    `comparing_capability_ids`)."""
    return {**copy.deepcopy(fact), **extra}


def _rules_content_hash(rules: dict[str, Any]) -> str:
    """`sha256:<64 hex>` over the canonical-JSON serialization of the loaded
    `rules` dict (Decision #8) -- the same canonicalization
    `content_digest` uses (`tools.assessment._canonical_json`, shared with
    `reference_input_builder.py`). Defined over the parsed dict, not catalog
    bytes, so it is serialization-independent (whitespace/key-order in the
    YAML file never changes the hash)."""
    return _canonical_json_digest(rules)


def _seed_and_close_inputs(
    resolved_scope: dict[str, Any],
    rules_by_claim: dict[tuple[str, str], dict[str, Any]],
    facts_by_id: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Seed `fact_role: input` AND `selectable: true` facts per the claimed
    `(layer, operation)` rules (Decision #2a), then forward-close over
    `dependencies` among `fact_role: input` facts only. A dependency edge
    landing on an `expected-output` fact is a corrupt reference graph
    (Decision #5): it is never followed (the hold-back invariant holds --
    the oracle is never added to the input partition) and is instead
    recorded as a `blocking_issue`.

    Returns `(selected, coverage_gaps, blocking_issues)`, where `selected`
    maps `canonical_id -> {"rule_ids": set[str], "reason": str}` for every
    selected `input` fact.
    """
    selected: dict[str, dict[str, Any]] = {}
    fact: Optional[dict[str, Any]]
    coverage_gaps: list[dict[str, Any]] = []
    blocking_issues: list[dict[str, Any]] = []

    per_layer_operations = resolved_scope.get("per_layer_operations") or {}
    for layer in sorted(per_layer_operations):
        for operation in sorted(per_layer_operations[layer]):
            claim = (layer, operation)
            rule = rules_by_claim.get(claim)
            if rule is None:
                raise KeyError(
                    f"no reference-selection-rules entry for claimed (layer, operation) "
                    f"{claim!r} -- the catalog is expected to be 77-complete over the "
                    "vocabulary; this indicates a stale/incomplete catalog, not a normal "
                    "runtime condition"
                )

            if "unsupported" in rule:
                coverage_gaps.append(
                    {
                        "rule_id": rule["rule_id"],
                        "claim": {"layer": layer, "operation": operation},
                        "reason": rule["unsupported"]["reason"],
                    }
                )
                continue

            matched_any = False
            for selector in rule["seed_selectors"]:
                selector_layers = set(selector["layers"])
                selector_fact_kinds = set(selector["fact_kinds"])
                for canonical_id, fact in facts_by_id.items():
                    if fact.get("fact_role") != "input":
                        continue
                    if fact.get("selectable") is not True:
                        continue
                    if fact.get("layer") not in selector_layers:
                        continue
                    if fact.get("fact_kind") not in selector_fact_kinds:
                        continue
                    matched_any = True
                    entry = selected.setdefault(
                        canonical_id, {"rule_ids": set(), "reason": REASON_SEED}
                    )
                    entry["rule_ids"].add(rule["rule_id"])
                    entry["reason"] = REASON_SEED

            if not matched_any:
                coverage_gaps.append(
                    {
                        "rule_id": rule["rule_id"],
                        "claim": {"layer": layer, "operation": operation},
                        "reason": (
                            "supported claim matched zero selectable input facts in this "
                            "reference's manifest"
                        ),
                    }
                )

    # Forward closure: BFS over `dependencies`, restricted to `fact_role: input` facts.
    queue = list(selected.keys())
    while queue:
        canonical_id = queue.pop()
        fact = facts_by_id.get(canonical_id)
        if fact is None:
            continue
        # `dict.fromkeys(...)` dedupes while preserving order: a `dependencies` list with a
        # duplicate entry (schema-valid -- no `uniqueItems` constraint) must not produce
        # duplicate identical `blocking_issue`/closure-queue entries for the same edge.
        for dependency_id in dict.fromkeys(fact.get("dependencies") or []):
            dependency_fact = facts_by_id.get(dependency_id)
            if dependency_fact is None:
                continue  # dangling reference: manifest_conformance's concern, not ours
            if dependency_fact.get("fact_role") != "input":
                # Decision #5: a corrupt input -> oracle edge. Shipping the input while
                # holding the oracle back would leave the input missing a declared
                # dependency. Never followed (hold-back invariant intact) and never
                # silently held back -- it blocks.
                blocking_issues.append(
                    {
                        "issue_type": "input-oracle-dependency",
                        "input_canonical_id": canonical_id,
                        "oracle_canonical_id": dependency_id,
                        "reason": (
                            f"input fact {canonical_id!r} declares a dependency on "
                            f"{dependency_id!r}, an expected-output fact -- the oracle "
                            "would be held back while the input ships, leaving the "
                            "input missing a declared dependency"
                        ),
                    }
                )
                continue
            if dependency_id not in selected:
                selected[dependency_id] = {"rule_ids": set(), "reason": REASON_DEPENDENCY}
                queue.append(dependency_id)

    return selected, coverage_gaps, blocking_issues


def _reverse_select_and_annotate_oracles(
    selected_input_ids: set[str],
    facts_by_id: dict[str, dict[str, Any]],
    rpc: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Decision #3: an `expected-output` fact is held back iff its
    `dependencies` is **non-empty** and every entry is in the selected input
    set (dependency-free oracles are never selected here -- Decision #6
    handles them as a separate manifest-level scan). Each held-back oracle
    is annotated with the sorted `comparing_capability_ids` list of RPC
    `oracle_capabilities[]` whose `compares_fact_kinds` covers its
    `fact_kind` (Decision #4); an empty list is recorded as a
    `blocking_issue` rather than silently dropping the oracle -- it still
    appears in the returned held-back list.

    Returns `(held_back_oracle_facts, blocking_issues)`, both sorted by
    `canonical_id`.
    """
    capability_ids_by_fact_kind: dict[Optional[str], set[str]] = {}
    for capability in rpc.get("oracle_capabilities") or []:
        for fact_kind in capability.get("compares_fact_kinds") or []:
            capability_ids_by_fact_kind.setdefault(fact_kind, set()).add(
                capability["capability_id"]
            )

    held_back: list[dict[str, Any]] = []
    blocking_issues: list[dict[str, Any]] = []
    for canonical_id, fact in facts_by_id.items():
        if fact.get("fact_role") != "expected-output":
            continue
        dependencies = fact.get("dependencies") or []
        if not dependencies:
            continue  # dependency-free: Decision #6's separate scan, never reverse-selected here
        if not all(dependency_id in selected_input_ids for dependency_id in dependencies):
            continue

        fact_kind = fact.get("fact_kind")
        comparing_capability_ids = sorted(capability_ids_by_fact_kind.get(fact_kind, set()))
        held_back.append(_copy_fact(fact, comparing_capability_ids=comparing_capability_ids))
        if not comparing_capability_ids:
            blocking_issues.append(
                {
                    "issue_type": "oracle-capability-missing",
                    "canonical_id": canonical_id,
                    "fact_kind": fact_kind,
                    "reason": (
                        f"expected-output fact_kind {fact_kind!r} is not covered by any RPC "
                        "oracle_capabilities[].compares_fact_kinds"
                    ),
                }
            )

    held_back.sort(key=lambda fact: fact["canonical_id"])
    blocking_issues.sort(key=lambda issue: issue["canonical_id"])
    return held_back, blocking_issues


def _dependency_free_oracle_blocking_issues(
    facts_by_id: dict[str, dict[str, Any]],
    selection_is_nonempty: bool,
) -> list[dict[str, Any]]:
    """Decision #6: because oracles are never seeded and `dependencies` is
    their only applicability signal, an `expected-output` fact with
    empty/absent `dependencies` is a manifest-level defect -- undecidable
    per-oracle, so a single fixed rule scans the **whole manifest**: any
    such fact is a `blocking_issue` whenever the selection is non-empty
    (never partially or vacuously selected; an empty selection blocks
    nothing, since nothing is being shipped)."""
    if not selection_is_nonempty:
        return []
    issues: list[dict[str, Any]] = [
        {
            "issue_type": "dependency-free-oracle",
            "canonical_id": canonical_id,
            "fact_kind": fact.get("fact_kind"),
            "reason": (
                "expected-output fact has empty/absent dependencies -- oracle "
                "applicability is undecidable (oracles are never seeded directly), so "
                "the fixed rule treats this as a manifest-level defect whenever the "
                "selection is non-empty"
            ),
        }
        for canonical_id, fact in facts_by_id.items()
        if fact.get("fact_role") == "expected-output" and not fact.get("dependencies")
    ]
    issues.sort(key=lambda issue: issue["canonical_id"])
    return issues


def select_scoped_facts(
    resolved_scope: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    *,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure, deterministic: select the reference facts the claimed
    `(layer, operation)` capabilities in `resolved_scope` require.

    `rules` is a test seam (same convention as `scope_resolver.resolve_scope`'s
    `matrix`/`gates_catalog`): when omitted, the real committed
    `reference-selection-rules.yaml` catalog is loaded via `catalog_loader`.

    `rpc` supplies `oracle_capabilities[].compares_fact_kinds`, consulted
    when annotating each held-back oracle's `comparing_capability_ids`.

    Returns a `SelectionResult` dict: `input_facts` (sorted by
    `canonical_id`, each the fact's own fields plus `selection_reason`
    [`seed`|`dependency`] and sorted `rule_ids`), `held_back_oracle_facts`
    (role==`expected-output`, sorted by `canonical_id`, each the fact's own
    fields plus sorted `comparing_capability_ids`, Decisions #3/#4),
    `coverage_gaps` (benign: unsupported claims, and supported claims
    matching zero selectable facts), `blocking_issues` (must halt: a corrupt
    input->oracle dependency edge [#5], an oracle `fact_kind` with no
    covering capability [#4], any dependency-free `expected-output` fact
    once the selection is non-empty [#6]), and a `selection_basis` echo of
    `layers_in_scope`/`per_layer_operations` plus the selection-rules
    `{id, version, content_hash}` (Decision #8).
    """
    if rules is None:
        rules = catalog_loader.load_reference_selection_rules()

    rules_by_claim = _rules_by_claim(rules["rules"])
    facts_by_id = {fact["canonical_id"]: fact for fact in fact_manifest.get("facts") or []}

    selected, coverage_gaps, closure_blocking_issues = _seed_and_close_inputs(
        resolved_scope, rules_by_claim, facts_by_id
    )

    input_facts = [
        _copy_fact(
            facts_by_id[canonical_id],
            selection_reason=selected[canonical_id]["reason"],
            rule_ids=sorted(selected[canonical_id]["rule_ids"]),
        )
        for canonical_id in sorted(selected)
    ]

    held_back_oracle_facts, capability_blocking_issues = _reverse_select_and_annotate_oracles(
        set(selected), facts_by_id, rpc
    )
    dependency_free_blocking_issues = _dependency_free_oracle_blocking_issues(
        facts_by_id, selection_is_nonempty=bool(selected)
    )

    blocking_issues = sorted(
        [*closure_blocking_issues, *capability_blocking_issues, *dependency_free_blocking_issues],
        key=lambda issue: (
            issue["issue_type"],
            issue.get("canonical_id", ""),
            issue.get("input_canonical_id", ""),
            issue.get("oracle_canonical_id", ""),
        ),
    )

    return {
        "input_facts": input_facts,
        "held_back_oracle_facts": held_back_oracle_facts,
        "coverage_gaps": coverage_gaps,
        "blocking_issues": blocking_issues,
        "selection_basis": {
            "layers_in_scope": list(resolved_scope.get("layers_in_scope") or []),
            "per_layer_operations": {
                layer: list(operations)
                for layer, operations in (resolved_scope.get("per_layer_operations") or {}).items()
            },
            "selection_rules": {
                "id": rules["catalog"]["id"],
                "version": rules["catalog"]["version"],
                "content_hash": _rules_content_hash(rules),
            },
        },
    }
