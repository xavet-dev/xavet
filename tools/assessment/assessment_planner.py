"""M2c1 assessment planner: the semantic core that turns a frozen SUT Profile + trusted reference
into an internal, deterministic `PlanningResult` -- which test cases the assessment runs, with which
per-claim reference facts, suite variants, frozen expected results, and per-test criteria/gates/
operator-actions/control-points/checks/evidence/identity-policy/unexpected-entity-policy, plus
which claims or reference variants cannot be covered and why.

This module is reference-neutral (Decision #5/#8 of the plan's "Reference-neutrality discipline"):
no reference id, no EPB layout, no `tools.harness` import anywhere in this file. ARXML resolution
(when a caller needs it) is a caller-supplied `arxml_resolver`; EPB-specific data lives only in
tests.

Task 2 implements `_project_claim` -- the first step of Decision #2 (R1): **per-claim** fact/oracle
projection, keyed on `SelectionResult.input_facts[].rule_ids` provenance rather than `fact.layer`
(a cross-layer-seeded fact, e.g. one `implementation/generate` deliberately seeds outside its own
layer, must land in the claim that seeded it, not in every claim sharing its `layer`). A dependency
fact carries `rule_ids=[]` (`reference_selector.REASON_DEPENDENCY`) because the global selection's
forward closure (`reference_selector._seed_and_close_inputs`) already merged every claim's
dependency closure into one flat `input_facts` list; `_project_claim` re-closes the dependency graph
**per claim**, restricted to facts already present in the global selection, so a shared dependency is
attributed only to the claims that actually reach it -- never to every claim in the profile.

Task 3 adds `select_claim_variants` -- per-claim suite-variant selection (Decision #2, the rest of
R1) plus the planner-side coverage-gap classification (R8/R10, Decision #2/#3): an empty
`claim_inputs` projection never reaches variant selection at all (a `no-reference-facts` gap, no
variants -- **not even** the global-`normal` baseline); within a non-empty projection, a variant is
selected **only** when it is actually linked to *this* claim's projected facts (or is the
empty-`related_facts` `normal` global baseline) **and** its `input_class` is one the RPC actually
supports -- a variant relevant only to another claim is silently skipped here (the R1
cross-multiplication fix), never turned into a gap. `select_claim_variants` takes no claim identity
(only the already-projected `claim_inputs`/`claim_oracles`), so its gaps carry the variant/class
identity but not a `(layer, operation)` -- attaching claim context to a gap for the final
`PlanningResult.coverage_gaps` list (and deduplicating a structurally-unlinkable variant that would
otherwise recur once per claim) is the top-level `plan_assessment` pipeline's job (Task 6).

Task 4 adds `_gate_claim` -- the normative gating table over `applicability
.find_missing_mandatory_fields` drafts (Decision #4, R4): for a given claim `(layer, operation)`,
decides whether any of that claim's `FindingDraft`s (filtered from the profile-wide list the caller
already computed once, per Decision #1) **block the whole claim** (`missing-use-case-refs`,
`missing-instructions-ref`, `empty-paths` -- `use_case_ref`, `developer_instructions_ref`, and
`operator_actions`/`deterministic_checks`-from-paths are all required and underivable, so no draft
can be generated at all for this claim). `missing-authority-entry` is a **per-`(claim, use_case)`
partial** (`authority_context` is optional on a test-case draft, so the claim's drafts are still
generated, just without `authority_context` for that specific use case) and plays no part in this
function's `blocked` decision -- `_test_case_draft` determines, per use case, whether to omit
`authority_context` by consulting `profile["authority_map"]` directly (`_find_authority_level`),
which is the single source of truth for that decision, so `_gate_claim` does not duplicate it. This
function makes no finding-bucket decision of its own: `finding_drafts` (the full,
profile-wide `applicability.find_missing_mandatory_fields(profile)` output) already *is*
`PlanningResult.assessability_finding_drafts` (Decision #3) -- `_gate_claim` only reads it to decide
whether this claim's draft generation proceeds at all.

Task 5 adds `_test_case_draft` -- per-`(claim, variant, path)` test-case generation (Decision #5,
R2/R6/R7/R9/R10/R11): a total 44-row `test-generation-rules.yaml` lookup on
`(operation, variant.input_class)` supplies the catalog fields (with the `operator_actions`
template's `{path_*}` placeholders substituted from the claim's actual invocable `path`, R7);
`criteria`/`gates` are derived from `applicability-matrix.yaml`/`resolved_scope.applicable_gates`;
`deterministic_checks` is the claim's projected oracles' `comparing_capability_ids` plus the
variant's catalog `outcome_check` -- included unconditionally for `negative`/`mutation` (R9) but
only when oracles exist for `normal`/`semantic-equivalence`, since there is otherwise nothing to
compare (R6); `expected_results` always carries the variant's `expected_outcome` +
`transformation`, plus oracle refs when the claim has projected oracles (R2); `id`/`title` are a
deterministic slug/template over the draft's identifying tuple `(layer, operation, use_case_ref,
variant_id, path_id)` (R11). Returns `(None, gap_kind)` -- no draft, plus the discriminated reason
-- when the catalog row is an `unsupported` marker (`GAP_UNSUPPORTED_OPERATION_CLASS`, R10) or when
`deterministic_checks` would otherwise be empty (`GAP_NO_DETERMINISTIC_CHECK`, R6); the caller
(`plan_assessment`, Task 6) records the matching coverage gap directly from the returned
`gap_kind`, without re-deriving it via a second catalog lookup.

Task 6 adds the top-level `plan_assessment` pipeline (Decision #1/#6): it runs M2b2's fixed
validated call-chain itself -- `validate_data` (profile, then rpc + fact_manifest),
`profile_invariants.check_invariants`, `manifest_conformance.check`, `resolve_scope`,
`select_scoped_facts` -- failing closed at the first step that reports an issue, exactly as
`reference_input_builder.build_reference_input_package` does, but **keeps** the computed
`SelectionResult` instead of discarding it (Decision #1): `plan_assessment` never calls
`build_reference_input_package` and accepts no external `selection`/`selection_result` parameter (a
caller cannot inject a selection built from mismatched rules/scope, mirroring
`build_reference_input_package`'s own Problem #2 defense, verified by a signature test). What it
then does per claim, and how the coverage gaps of the claims are collected, is in its docstring.
Pure, deterministic: no input mutation, every list sorted, so two calls on the same input are
byte-identical.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from tools.assessment import applicability, catalog_loader
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest
from tools.assessment.manifest_conformance import check as _check_manifest_conformance
from tools.assessment.profile_invariants import check_invariants as _check_invariants
from tools.assessment.reference_selector import select_scoped_facts as _select_scoped_facts
from tools.assessment.schema import validate_data as _validate_data
from tools.assessment.scope_resolver import find_operation_claim as _find_operation_claim
from tools.assessment.scope_resolver import resolve_scope as _resolve_scope

#: `applicability.FindingDraft` rule ids (via `source_refs[].ref` where `ref_kind ==
#: "applicability-rule"`) that block generation of every draft for the whole claim (Decision #4):
#: `use_case_ref`, `developer_instructions_ref`, and path-derived fields (`operator_actions`/
#: `deterministic_checks`) are all schema-required and cannot be invented.
_BLOCKING_RULE_IDS = frozenset(
    {
        applicability.RULE_EMPTY_PATHS,
        applicability.RULE_MISSING_INSTRUCTIONS_REF,
        applicability.RULE_MISSING_USE_CASE_REFS,
    }
)


def _finding_draft_rule_id(draft: applicability.FindingDraft) -> str | None:
    """The `applicability-rule` ref id a `FindingDraft` carries in its `source_refs`, or `None`
    if (unexpectedly) absent."""
    for ref in draft.source_refs:
        if ref.get("ref_kind") == "applicability-rule":
            return ref.get("ref")
    return None


def _gate_claim(
    layer: str,
    operation: str,
    finding_drafts: list[applicability.FindingDraft],
) -> bool:
    """Per Decision #4 (R4): does any of `finding_drafts` (the profile-wide
    `applicability.find_missing_mandatory_fields(profile)` output) scoped to this exact
    `(layer, operation)` claim block the whole claim's draft generation?

    Returns `True` iff a `missing-use-case-refs`, `missing-instructions-ref`, or `empty-paths`
    finding fired on this claim -- any one of these makes **every** draft for this claim
    underivable, so the caller generates none.

    A `missing-authority-entry` finding is a per-`(claim, use_case)` **partial**, not a
    whole-claim block (Decision #4), and does not affect this `blocked` decision at all: this
    function does not track *which* use case it fired for, because that would duplicate
    information `_test_case_draft` already derives independently and correctly from
    `profile["authority_map"]` (`_find_authority_level`) -- the single source of truth for whether
    a given draft gets an `authority_context`. Computing the same fact twice from two different
    code paths risks the two disagreeing; only `_find_authority_level` computes it.
    """
    for draft in finding_drafts:
        scope = draft.affected_scope[0] if draft.affected_scope else {}
        if scope.get("layer") != layer or scope.get("operation") != operation:
            continue
        if _finding_draft_rule_id(draft) in _BLOCKING_RULE_IDS:
            return True
    return False


def _project_claim(
    claim_layer: str,
    claim_operation: str,
    selection: dict[str, Any],
    fact_manifest: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Per Decision #2 (R1): project `selection` (a `reference_selector.select_scoped_facts`
    `SelectionResult`) onto the single claim `(claim_layer, claim_operation)`.

    `claim_inputs` = the subset of `selection["input_facts"]` whose `rule_ids` contains
    `"<claim_layer>-<claim_operation>"` (the claim's seeding rule id, matching
    `reference_selector`'s `rule_id` convention), **plus** the claim-local dependency closure:
    a breadth-first walk over `fact_manifest`'s `dependencies` edges, restricted to facts that are
    also present in `selection["input_facts"]` (a dependency outside the global selection is not
    this function's concern -- `manifest_conformance`/`reference_selector` already guarantee every
    dependency of a selected input fact is itself selected). This closure uses `rule_ids`
    provenance, **never** `fact.layer` -- a fact seeded by a cross-layer rule is attributed to its
    seeding claim, not to every claim sharing its `layer` (the R1 cross-multiplication regression
    this function exists to prevent).

    `claim_oracles` = the subset of `selection["held_back_oracle_facts"]` whose `dependencies` is
    **non-empty** and fully contained in this claim's `claim_inputs` (an oracle with empty/absent
    `dependencies` is never selected here -- `reference_selector` never holds one back in the first
    place; an oracle whose dependencies span another claim's inputs is excluded even if it is
    present somewhere in the global selection).

    Both returned lists are sorted by `canonical_id` for determinism. Returns `([], [])` for a
    claim with no seeded facts at all (Task 3 turns this into a `no-reference-facts` coverage gap,
    per R8 -- this function itself makes no gating decision).
    """
    claim_rule_id = f"{claim_layer}-{claim_operation}"

    selected_by_id: dict[str, dict[str, Any]] = {
        fact["canonical_id"]: fact for fact in selection.get("input_facts") or []
    }
    manifest_by_id: dict[str, dict[str, Any]] = {
        fact["canonical_id"]: fact for fact in fact_manifest.get("facts") or []
    }

    closure_ids: set[str] = set()
    queue: list[str] = []
    for canonical_id, fact in selected_by_id.items():
        if claim_rule_id in (fact.get("rule_ids") or []):
            closure_ids.add(canonical_id)
            queue.append(canonical_id)

    while queue:
        canonical_id = queue.pop()
        # Prefer the manifest's own record of `dependencies` (the normative source of the
        # dependency graph); fall back to the selection's copy if the manifest lacks the fact for
        # any reason (defensive -- every selected fact is expected to originate in the manifest).
        source_fact = manifest_by_id.get(canonical_id) or selected_by_id[canonical_id]
        for dependency_id in dict.fromkeys(source_fact.get("dependencies") or []):
            if dependency_id not in selected_by_id:
                continue  # not part of the global selection -- nothing to attribute here
            if dependency_id in closure_ids:
                continue
            closure_ids.add(dependency_id)
            queue.append(dependency_id)

    claim_inputs = sorted(
        (selected_by_id[canonical_id] for canonical_id in closure_ids),
        key=lambda fact: fact["canonical_id"],
    )

    claim_oracles = sorted(
        (
            oracle
            for oracle in selection.get("held_back_oracle_facts") or []
            if oracle.get("dependencies") and set(oracle["dependencies"]) <= closure_ids
        ),
        key=lambda fact: fact["canonical_id"],
    )

    return claim_inputs, claim_oracles


#: `coverage_gaps[].kind` values this module emits (Decision #3; disjoint from
#: `assessability_finding_drafts`, which are `applicability.FindingDraft`s against the SUT).
GAP_NO_REFERENCE_FACTS = "no-reference-facts"
GAP_UNLINKABLE_VARIANT = "unlinkable-variant"
GAP_UNSUPPORTED_INPUT_CLASS = "unsupported-input-class"
#: Emitted by `plan_assessment` (Task 6) when `_test_case_draft` returns `None`: the catalog row
#: for `(operation, variant.input_class)` is an explicit `unsupported` marker (R10).
GAP_UNSUPPORTED_OPERATION_CLASS = "unsupported-operation-class"
#: Emitted by `plan_assessment` (Task 6) when `_test_case_draft` returns `None` for the other
#: reason: an oracle-less `normal`/`semantic-equivalence` variant has no deterministic check to
#: derive (R6).
GAP_NO_DETERMINISTIC_CHECK = "no-deterministic-check"


def _unlinkable_gap(variant: dict[str, Any]) -> dict[str, Any]:
    # Empty related_facts + non-normal: never linkable to any claim -- a manifest-level defect of the
    # variant itself (e.g. a mutation variant with no manifest fact to anchor it), not an artifact
    # of this particular claim's projection.
    return {
        "kind": GAP_UNLINKABLE_VARIANT,
        "variant_id": variant["variant_id"],
        "input_class": variant["input_class"],
        "detail": (
            f"variant {variant['variant_id']!r} has empty related_facts and "
            f"input_class {variant['input_class']!r} != 'normal' -- it can never be linked "
            "to any claim's projected facts"
        ),
    }


def _unsupported_class_gap(variant: dict[str, Any]) -> dict[str, Any]:
    # NOTE (known M1b/M2c1 design gap, not a bug in this function): through the real
    # `plan_assessment` entry point this function is actually unreachable. `plan_assessment` runs
    # `manifest_conformance.check` (M1b, frozen, fail-closed) *before* `select_claim_variants` is
    # ever called, and that check's `input-class-not-supported` rule already rejects *any* suite
    # variant anywhere in the manifest whose `input_class` is not in the RPC's
    # `supported_input_classes` -- unconditionally, regardless of whether the variant is linked to
    # any claim. So a variant that would reach this function only exists in an `rpc`/`fact_manifest`
    # pair that `manifest_conformance.check` already flagged as non-conformant, and
    # `plan_assessment` raises `PlanAssessmentError` on that before its per-claim loop (and
    # therefore `select_claim_variants`) ever runs. This function -- and the
    # `GAP_UNSUPPORTED_INPUT_CLASS` coverage gap it produces -- is reachable only by calling
    # `select_claim_variants` directly (as the unit tests in `test_assessment_planner.py` do), never
    # end-to-end through `plan_assessment`. Kept (not deleted) because
    # `select_claim_variants` is a public, independently-testable unit of this module, and because a
    # future caller could invoke it without the M1b conformance gate in front.
    return {
        "kind": GAP_UNSUPPORTED_INPUT_CLASS,
        "variant_id": variant["variant_id"],
        "input_class": variant["input_class"],
        "detail": (
            f"variant {variant['variant_id']!r} demands input_class "
            f"{variant['input_class']!r}, which is not in the RPC's supported_input_classes"
        ),
    }


def select_claim_variants(
    claim_inputs: list[dict[str, Any]],
    claim_oracles: list[dict[str, Any]],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Per Decision #2 (rest of R1) + R8/R10: select the `fact_manifest["suite_variants"]` entries
    that apply to **this** already-projected claim (`claim_inputs`/`claim_oracles`, as returned by
    `_project_claim`), and classify the planner-side coverage gaps the selection surfaces.

    **Coverage is checked before variant selection (R8):** an empty `claim_inputs` -- an
    `unsupported` operation, a supported claim the reference has no facts for, or one already
    flagged by `select_scoped_facts` -- returns `([], [{"kind": "no-reference-facts", ...}])`
    immediately. The global-`normal` baseline rule below never fires for an empty projection --
    there is nothing there for it to be a baseline *of*.

    Otherwise, every `suite_variants[]` entry is considered **against this claim's projected facts
    only** (never the global selection -- the R1 cross-multiplication fix):

    - **linked**: `variant["related_facts"]` intersects `{f["canonical_id"] for f in claim_inputs}
      | {f["canonical_id"] for f in claim_oracles}`.
    - **global baseline**: `related_facts` is empty AND `variant["input_class"] == "normal"` (only
      reachable here because `claim_inputs` is already known non-empty).
    - a variant that is neither linked nor the global baseline is relevant only to some *other*
      claim (or to none) -- it is skipped **silently**: no gap, not selected. This is the R1 fix --
      e.g. a traceability-only `negative` variant must not attach to (or gap) a
      `requirements/edit` claim just because both exist in the same manifest.
    - a variant with **empty `related_facts` and a non-`normal` `input_class`** can never be linked
      to *any* claim (it declares no facts to intersect and is not the normal baseline) -- a
      structural defect of the variant itself, recorded as a `GAP_UNLINKABLE_VARIANT` gap
      regardless of which claim's projection triggered this call.
    - a linked-or-baseline variant whose `input_class` is **not** in RPC
      `supported_input_classes` is a real demand this claim makes that the reference cannot
      satisfy: a `GAP_UNSUPPORTED_INPUT_CLASS` gap, not selected. (EPB's RPC never advertises
      `adversarial`, so an `adversarial` variant -- linked or not -- is never selected: either it
      is skipped silently as irrelevant, or it reaches this branch and gaps. Either way, `adversarial`
      is never fabricated.)
    - otherwise: selected.

    Returns `(selected_variants, gaps)`, both sorted deterministically (`variant_id`, then `kind`).
    This function receives no claim `(layer, operation)` identity -- attaching claim context to a
    gap (and deduplicating a `GAP_UNLINKABLE_VARIANT` that would otherwise recur once per claim,
    since it is a manifest-level property, not a per-claim one) is `plan_assessment`'s job (Task 6).
    """
    if not claim_inputs:
        return [], [
            {
                "kind": GAP_NO_REFERENCE_FACTS,
                "detail": (
                    "claim projects to zero reference facts -- no reference-based test-case "
                    "drafts are generated, including no global-normal baseline"
                ),
            }
        ]

    claim_fact_ids = {fact["canonical_id"] for fact in claim_inputs} | {
        fact["canonical_id"] for fact in claim_oracles
    }
    supported_input_classes = set(rpc.get("supported_input_classes") or [])

    selected: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []

    for variant in fact_manifest.get("suite_variants") or []:
        related_facts = set(variant.get("related_facts") or [])
        input_class = variant["input_class"]
        linked = bool(related_facts & claim_fact_ids)
        is_global_baseline = not related_facts and input_class == "normal"

        if not linked and not is_global_baseline:
            if not related_facts:
                gaps.append(_unlinkable_gap(variant))
            # Non-empty related_facts with no overlap: relevant only to some other claim (or none)
            # -- silently not selected here, no gap (the R1 fix).
            continue

        if input_class not in supported_input_classes:
            gaps.append(_unsupported_class_gap(variant))
            continue

        selected.append(variant)

    selected.sort(key=lambda variant: variant["variant_id"])
    gaps.sort(key=lambda gap: (gap["kind"], gap["variant_id"]))
    return selected, gaps


# --------------------------------------------------------------------------
# _test_case_draft: per-(claim, variant, path) test-case generation (Task 5, Decision #5)
# --------------------------------------------------------------------------

#: The `{path_*}` placeholder names a catalog `operator_actions` template may use (R7); substituted
#: from the claim's actual invocable `operation.paths[]` entry (`path_id`/`entrypoint`/`tool_ref`,
#: verified fields per the plan's Context).
_PATH_ENTRYPOINT_PLACEHOLDER = "path_entrypoint"
_PATH_ID_PLACEHOLDER = "path_id"
_PATH_TOOL_REF_PLACEHOLDER = "path_tool_ref"

#: `variant_expected_outcome` value that requires a projected oracle to be a meaningful check (R6)
#: -- a `normal` variant's outcome_check is "semantically equivalent to the reference", which is
#: vacuous with nothing to compare against. Every other outcome (`controlled-rejection` for
#: `negative`, `defect-detected` for `mutation`) is a property of the SUT's own behavior, checkable
#: with or without an oracle (R9).
_OUTCOME_REQUIRES_ORACLE = "semantic-equivalence"


def _generation_rule_row(
    operation: str, input_class: str, generation_rules: dict[str, Any]
) -> dict[str, Any] | None:
    """Look up the single `test-generation-rules.yaml` row for `(operation, input_class)` -- a
    total 44-row lookup (R10). Returns `None` when the row is an explicit `unsupported` marker
    (the caller records an `unsupported-operation-class` coverage gap and generates no draft).
    Raises `KeyError` if the pair is entirely absent from `generation_rules` -- that indicates a
    stale/incomplete catalog, not a normal runtime condition (mirrors
    `reference_selector._seed_and_close_inputs`'s equivalent raise for a missing selection rule)."""
    for row in generation_rules.get("rules") or []:
        if row.get("operation") == operation and row.get("input_class") == input_class:
            if "unsupported" in row:
                return None
            return row
    raise KeyError(
        f"no test-generation-rules row for (operation, input_class) = "
        f"({operation!r}, {input_class!r}) -- the catalog is expected to be a total 44-row "
        "lookup; this indicates a stale/incomplete catalog, not a normal runtime condition"
    )


def _substitute_operator_actions(template: list[str], path: dict[str, Any]) -> list[str]:
    """Substitute a catalog `operator_actions` template's `{path_*}` placeholders with `path`'s
    actual `entrypoint`/`path_id`/`tool_ref` fields (R7). `str.format` raises if the template
    references any name outside the three substitutions below, which is the desired fail-fast
    behavior for a catalog typo."""
    substitutions = {
        _PATH_ENTRYPOINT_PLACEHOLDER: path["entrypoint"],
        _PATH_ID_PLACEHOLDER: path["path_id"],
        _PATH_TOOL_REF_PLACEHOLDER: path["tool_ref"],
    }
    return [action.format(**substitutions) for action in template]


def _slugify(*parts: str) -> str:
    """Slug `parts` per R11's `id` rule, **collision-free by construction**: a human-readable
    prefix (each `part` lowercased and collapsed *independently* -- every run of its own
    non-`[a-z0-9]` characters becomes a single `-`, with no leading/trailing `-` -- then joined
    with a `--` delimiter) followed by a `--` and a 16-hex-digit disambiguator suffix.

    The readable prefix alone is **not** collision-free, and per-part collapsing (joining with a
    `--` delimiter that can never appear inside a per-part token) only closes one specific
    collision -- the join-separator/in-value-hyphen ambiguity where e.g. `("uc-1", "v1")` and
    `("uc", "1-v1")` would otherwise both collapse to the same joined string. It does **not**
    close collisions from case-folding or from treating distinct separator characters as
    equivalent: `"UC A"`, `"UC-A"`, and `"uc_a"` all lowercase-and-collapse to the identical
    per-part token `"uc-a"` (space, hyphen, and underscore are all "non-`[a-z0-9]`" and collapse
    the same way), so two schema-valid but genuinely distinct identifying tuples that differ only
    in this way would still produce the same readable prefix.

    The disambiguator suffix closes this for good: it is the first 16 hex digits of the SHA-256
    digest of an **injective, length-prefixed encoding of the raw `parts`** -- `repr(len(part))`
    then `":"` then the raw (non-lowercased, non-normalized, not-assumed-printable) `part` itself,
    concatenated across all parts with no other separator. Because each segment is prefixed with
    its own exact length, two different raw tuples can never encode to the same string (a length
    prefix can't be "faked" by shifting characters across a part boundary the way a plain
    delimiter can, and nothing is assumed about `part`'s character set -- a bare `non_empty_string`
    may legally contain control characters, including the encoding's own `:` separator, without
    creating ambiguity, since the length prefix -- not the separator -- is what disambiguates a
    boundary). Two genuinely distinct tuples therefore always hash to different digests for all
    practical purposes, so their ids differ even when their readable prefixes collide (e.g.
    `("uc a",)` and `("uc-a",)` collapse to the identical prefix `uc-a` but get different
    16-hex-digit suffixes and thus different ids overall)."""
    tokens = [re.sub(r"[^a-z0-9]+", "-", str(part).lower()).strip("-") for part in parts]
    readable = "--".join(tokens)
    encoded = "".join(f"{len(str(part))}:{part}" for part in parts)
    disambiguator = hashlib.sha256(encoded.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]
    return f"{readable}--{disambiguator}"


def _criteria_for_claim(
    layer: str,
    operation: str,
    matrix: dict[str, Any],
    applicable_criteria: list[str],
) -> list[str]:
    """`applicable_criteria` (the profile-wide list `scope_resolver.resolve_scope` already
    computed once) filtered down to the entries whose `applicability-matrix.yaml` `applies_to`
    shape actually scopes to this single `(layer, operation)` claim -- mirroring
    `scope_resolver._criterion_applies`'s four shapes, but at per-claim rather than whole-profile
    granularity:

    - `"global"`: applies to every claim (no further scoping).
    - `{condition: ...}`: the one condition in the frozen catalog (`ai-assisted-path-present`) is a
      profile-level fact, not a per-claim one -- already resolved into `applicable_criteria`, so it
      applies to every claim uniformly here too, exactly like `"global"`.
    - `{layers, operations}`: applies only when this claim's `layer` and `operation` are both
      listed (D1.4's shape).
    - `{layers}`: applies when this claim's `layer` is listed.

    Membership in `applicable_criteria` is checked first (a cheap profile-wide filter); a criterion
    absent from it can never apply to any single claim either.
    """
    applicable_set = set(applicable_criteria)
    result: list[str] = []
    for entry in matrix.get("criterion_applicability") or []:
        criterion_id = entry["criterion_id"]
        if criterion_id not in applicable_set:
            continue
        applies_to = entry["applies_to"]
        if applies_to == "global":
            result.append(criterion_id)
        elif isinstance(applies_to, dict) and "condition" in applies_to:
            result.append(criterion_id)
        elif isinstance(applies_to, dict) and "operations" in applies_to:
            if layer in applies_to.get("layers", []) and operation in applies_to["operations"]:
                result.append(criterion_id)
        elif isinstance(applies_to, dict):
            if layer in applies_to.get("layers", []):
                result.append(criterion_id)
    return sorted(result)


def _gates_for_claim(
    layer: str, operation: str, applicable_gates: list[dict[str, Any]]
) -> list[str]:
    """`applicable_gates` (`resolved_scope["applicable_gates"]`) filtered to the `gate_id`s whose
    `operations_in_scope` includes this exact `(layer, operation)` claim."""
    return sorted(
        gate["gate_id"]
        for gate in applicable_gates
        if any(
            entry.get("layer") == layer and entry.get("operation") == operation
            for entry in gate.get("operations_in_scope") or []
        )
    )


def _find_use_case(profile: dict[str, Any], use_case_ref: str) -> dict[str, Any] | None:
    for use_case in profile.get("use_cases") or []:
        if use_case.get("use_case_id") == use_case_ref:
            return use_case
    return None


def _find_authority_level(
    profile: dict[str, Any], use_case_ref: str, layer: str, operation: str
) -> str | None:
    for entry in profile.get("authority_map") or []:
        if (
            entry.get("use_case_ref") == use_case_ref
            and entry.get("layer") == layer
            and entry.get("operation") == operation
        ):
            return entry.get("authority_level")
    return None


def _deterministic_checks(
    row: dict[str, Any], variant: dict[str, Any], claim_oracles: list[dict[str, Any]]
) -> list[str]:
    """The capability ids of the claim's oracles, sorted, then the `outcome_check` of the catalog
    `row`. Empty for an oracle-less `normal`/`semantic-equivalence` variant (R6)."""
    deterministic_checks = sorted(
        {
            capability_id
            for oracle in claim_oracles
            for capability_id in oracle.get("comparing_capability_ids") or []
        }
    )
    # The outcome_check is always a valid check for negative/mutation (a property of the SUT's own
    # behavior); for normal/semantic-equivalence it is only meaningful when an oracle exists to
    # compare against (R6/R9).
    if variant["expected_outcome"] != _OUTCOME_REQUIRES_ORACLE or claim_oracles:
        deterministic_checks.append(row["outcome_check"])
    return deterministic_checks


def _expected_results(variant: dict[str, Any], claim_oracles: list[dict[str, Any]]) -> list[str]:
    """The variant's `expected_outcome` and `transformation`, then the refs of the claim's oracles
    if it has any (R2)."""
    expected_results = [
        f"expected_outcome: {variant['expected_outcome']}",
        f"transformation: {variant['transformation']}",
    ]
    if claim_oracles:
        oracle_refs = ", ".join(sorted(oracle["canonical_id"] for oracle in claim_oracles))
        expected_results.append(f"oracle_refs: {oracle_refs}")
    return expected_results


def _test_case_draft(
    profile: dict[str, Any],
    resolved_scope: dict[str, Any],
    layer: str,
    operation: str,
    use_case_ref: str,
    variant: dict[str, Any],
    path: dict[str, Any],
    claim_inputs: list[dict[str, Any]],
    claim_oracles: list[dict[str, Any]],
    generation_rules: dict[str, Any],
    *,
    matrix: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Per Decision #5 (R2/R6/R7/R9/R10/R11): generate one internal test-case draft for the
    already-selected `variant` on the already-projected claim `(layer, operation, use_case_ref)`,
    via the single invocable `path`.

    `matrix` is a test seam (same convention as `scope_resolver.resolve_scope`'s `matrix`/
    `gates_catalog`): when omitted, the real committed `applicability-matrix.yaml` is loaded via
    `catalog_loader`.

    Returns `(draft, gap_kind)`:

    - `(dict, None)` -- a draft carrying every `test-case.schema.json` field this planner can
      derive (M2c2 serializes it, resolving the variant-linkage question, Decision #7) plus the
      internal `variant_id`/`variant_ref`/`path_id` fields the schema does not yet have a home for;
    - `(None, GAP_UNSUPPORTED_OPERATION_CLASS)` -- the `(operation, variant["input_class"])`
      `test-generation-rules.yaml` row is an explicit `unsupported` marker (R10);
    - `(None, GAP_NO_DETERMINISTIC_CHECK)` -- the derived `deterministic_checks` would otherwise be
      empty: an oracle-less `normal`/`semantic-equivalence` variant, where there is nothing to
      compare (R6).

    Returning the gap kind directly (rather than a bare `None` the caller must re-derive by
    repeating this function's own catalog lookup) keeps this single call the one place that
    decides which of the two `None` reasons applies.
    """
    if matrix is None:
        matrix = catalog_loader.load_applicability_matrix()

    row = _generation_rule_row(operation, variant["input_class"], generation_rules)
    if row is None:
        return None, GAP_UNSUPPORTED_OPERATION_CLASS  # `unsupported` catalog row (R10)

    deterministic_checks = _deterministic_checks(row, variant, claim_oracles)
    if not deterministic_checks:
        return None, GAP_NO_DETERMINISTIC_CHECK  # oracle-less normal/semantic-equivalence (R6)

    expected_results = _expected_results(variant, claim_oracles)
    operator_actions = _substitute_operator_actions(row["operator_actions"], path)
    criteria = _criteria_for_claim(
        layer, operation, matrix, resolved_scope.get("applicable_criteria") or []
    )
    gates = _gates_for_claim(layer, operation, resolved_scope.get("applicable_gates") or [])

    operation_claim = _find_operation_claim(profile, layer, operation) or {}
    use_case = _find_use_case(profile, use_case_ref) or {}
    authority_level = _find_authority_level(profile, use_case_ref, layer, operation)

    draft_id = (
        f"tc-{_slugify(layer, operation, use_case_ref, variant['variant_id'], path['path_id'])}"
    )
    title = (
        f"{operation} {layer} for {use_case_ref} -- variant {variant['variant_id']} "
        f"via {path['path_id']}"
    )

    draft: dict[str, Any] = {
        "id": draft_id,
        "title": title,
        "use_case_ref": use_case_ref,
        "input_class": variant["input_class"],
        "scope": {"layer": layer, "operation": operation},
        "criteria": criteria,
        "gates": gates,
        "reference_facts": [fact["canonical_id"] for fact in claim_inputs],
        "developer_instructions_ref": operation_claim.get("instructions_ref"),
        "operator_actions": operator_actions,
        "control_points": list(row["control_points"]),
        "expected_results": expected_results,
        "deterministic_checks": deterministic_checks,
        "identity_mapping_rule": row["identity_mapping_rule"],
        "unexpected_entity_policy": row["unexpected_entity_policy"],
        "required_evidence": list(row["required_evidence"]),
        "variant_id": variant["variant_id"],
        "variant_ref": variant["variant_id"],
        "path_id": path["path_id"],
    }

    target_asil = use_case.get("target_asil")
    if target_asil is not None:
        draft["asil_context"] = target_asil
    if authority_level is not None:
        draft["authority_context"] = authority_level

    return draft, None


# --------------------------------------------------------------------------
# plan_assessment: the top-level pipeline (Task 6, Decision #1/#6)
# --------------------------------------------------------------------------


class PlanAssessmentError(ValueError):
    """Raised for anything `plan_assessment` requires to fail closed, never pass silently: a
    schema-invalid profile/rpc/fact_manifest, a profile that fails
    `profile_invariants.check_invariants`, a non-conformant `(rpc, fact_manifest)` pair, or a
    non-empty `blocking_issues` on the internally computed `SelectionResult` -- exactly the same
    fail-closed conditions `reference_input_builder.ReferenceInputBuildError` guards (Decision #1
    keeps the call-chain identical; only the outcome, a `PlanningResult` with its `selection`
    retained, differs)."""


def _validate_schema_or_raise(data: Any, schema_name: str, *, label: str) -> None:
    """Run `schema.validate_data` and raise `PlanAssessmentError` if it finds any issue --
    `validate_data` itself never raises on invalid data, so the caller inspects `.issues`/`.ok`
    and fails closed (mirrors `reference_input_builder._validate_schema_or_raise`)."""
    result = _validate_data(data, schema_name, source_label=label)
    if not result.ok:
        raise PlanAssessmentError(
            f"{label} is not schema-valid against {schema_name}.schema.json:\n"
            f"{result.format_report()}"
        )


def _dedupe_key(gap: dict[str, Any]) -> tuple[Any, ...]:
    """A stable, hashable key for a claim-agnostic `select_claim_variants` gap
    (`unlinkable-variant`/`unsupported-input-class`), so the same manifest-level defect
    encountered from multiple claims' projections is recorded once in `PlanningResult
    .coverage_gaps`, not once per claim that happens to trigger it."""
    return (gap["kind"], gap["variant_id"], gap["input_class"])


def _gap_sort_key(gap: dict[str, Any]) -> str:
    """Sort `coverage_gaps` deterministically without assuming a common shape across gap kinds
    (a `no-reference-facts` gap carries `layer`/`operation`, an `unlinkable-variant` gap carries
    `variant_id`/`input_class`, etc.) -- the canonical-JSON serialization of each gap dict is a
    total, stable order over any JSON-shaped gap."""
    return json.dumps(gap, sort_keys=True, ensure_ascii=False)


def _checked_selection(
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    source_manifest_bytes: bytes,
    rules: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Steps 1 to 6 of `plan_assessment`: raise `PlanAssessmentError` at the first step that
    reports an issue, else return `(resolved_scope, selection)`."""
    _validate_schema_or_raise(profile, "sut-profile", label="<plan_assessment profile>")
    _validate_schema_or_raise(rpc, "reference-project-contract", label="<plan_assessment rpc>")
    _validate_schema_or_raise(
        fact_manifest, "reference-fact-manifest", label="<plan_assessment fact_manifest>"
    )

    invariant_issues = _check_invariants(profile)
    if invariant_issues:
        raise PlanAssessmentError(
            "profile fails profile_invariants.check_invariants: "
            + "; ".join(str(issue) for issue in invariant_issues)
        )

    conformance_issues = _check_manifest_conformance(rpc, fact_manifest, source_manifest_bytes)
    if conformance_issues:
        raise PlanAssessmentError(
            "rpc/fact_manifest fail manifest_conformance.check: "
            + "; ".join(str(issue) for issue in conformance_issues)
        )

    resolved_scope = _resolve_scope(profile)
    selection = _select_scoped_facts(resolved_scope, fact_manifest, rpc, rules=rules)
    if selection["blocking_issues"]:
        raise PlanAssessmentError(
            f"refusing to plan an assessment: {len(selection['blocking_issues'])} "
            f"blocking_issue(s) in the computed selection: {selection['blocking_issues']!r}"
        )
    return resolved_scope, selection


def _claim_gaps(
    variant_gaps: list[dict[str, Any]], layer: str, operation: str, seen: set[tuple[Any, ...]]
) -> list[dict[str, Any]]:
    """What the `select_claim_variants` gaps of one claim add to `coverage_gaps`. `seen` holds the
    keys of the manifest-level gaps recorded so far in this run, and is extended here."""
    claim_gaps: list[dict[str, Any]] = []
    for gap in variant_gaps:
        if gap["kind"] == GAP_NO_REFERENCE_FACTS:
            claim_gaps.append({**gap, "layer": layer, "operation": operation})
            continue
        # unlinkable-variant / unsupported-input-class: a property of the variant itself,
        # not of this particular claim -- record once across the whole run.
        key = _dedupe_key(gap)
        if key in seen:
            continue
        seen.add(key)
        claim_gaps.append(dict(gap))
    return claim_gaps


def _undrafted_gap(
    gap_kind: str | None,
    layer: str,
    operation: str,
    use_case_ref: str,
    variant: dict[str, Any],
    path: dict[str, Any],
) -> dict[str, Any]:
    """The coverage gap for a `_test_case_draft` call that returned no draft but `gap_kind`."""
    # `_test_case_draft` already picked the reason (R6/R10) -- no re-derivation
    # / second catalog scan needed here.
    if gap_kind == GAP_UNSUPPORTED_OPERATION_CLASS:
        detail = (
            f"test-generation-rules.yaml has no supported row for (operation={operation!r}, "
            f"input_class={variant['input_class']!r}) -- an explicit unsupported marker"
        )
    else:
        assert gap_kind == GAP_NO_DETERMINISTIC_CHECK
        detail = (
            "no deterministic check is derivable: an oracle-less normal/semantic-equivalence "
            "variant has nothing to compare against"
        )
    return {
        "kind": gap_kind,
        "layer": layer,
        "operation": operation,
        "use_case_ref": use_case_ref,
        "variant_id": variant["variant_id"],
        "input_class": variant["input_class"],
        "path_id": path["path_id"],
        "detail": detail,
    }


def _claim_drafts(
    profile: dict[str, Any],
    resolved_scope: dict[str, Any],
    layer: str,
    operation: str,
    selected_variants: list[dict[str, Any]],
    claim_inputs: list[dict[str, Any]],
    claim_oracles: list[dict[str, Any]],
    generation_rules: dict[str, Any],
    *,
    matrix: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One `_test_case_draft` per use case x variant x path of one claim. Returns
    `(drafts, gaps)`, with a gap for every combination that gives no draft."""
    operation_claim = _find_operation_claim(profile, layer, operation) or {}
    # Deduplicated: `sut-profile.schema.json` does not declare `uniqueItems` on `use_case_refs`, and
    # `profile_invariants.check_invariants` (M1, frozen) rejects a dangling ref but not a *duplicate*
    # ref within one claim's own `use_case_refs` list -- so a schema-valid, invariant-passing profile
    # could otherwise repeat the same use_case_ref twice, producing two byte-identical drafts (same
    # identifying tuple, same `id`) in `test_case_drafts`. `set()` here is this module's own defense
    # against that, without touching the frozen M1 validators.
    use_case_refs = sorted(set(operation_claim.get("use_case_refs") or []))
    paths = sorted(operation_claim.get("paths") or [], key=lambda path: path["path_id"])

    drafts: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for use_case_ref in use_case_refs:
        for variant in selected_variants:
            for path in paths:
                draft, gap_kind = _test_case_draft(
                    profile,
                    resolved_scope,
                    layer,
                    operation,
                    use_case_ref,
                    variant,
                    path,
                    claim_inputs,
                    claim_oracles,
                    generation_rules,
                    matrix=matrix,
                )
                if draft is not None:
                    drafts.append(draft)
                    continue
                gaps.append(_undrafted_gap(gap_kind, layer, operation, use_case_ref, variant, path))
    return drafts, gaps


def _planning_basis(
    resolved_scope: dict[str, Any], generation_rules: dict[str, Any], matrix: dict[str, Any]
) -> dict[str, Any]:
    """The resolved scope and the two catalogs the plan was made from, each catalog with the hash
    of its content."""
    return {
        "layers_in_scope": list(resolved_scope.get("layers_in_scope") or []),
        "per_layer_operations": {
            layer: list(operations)
            for layer, operations in (resolved_scope.get("per_layer_operations") or {}).items()
        },
        "generation_rules": {
            "id": generation_rules["catalog"]["id"],
            "version": generation_rules["catalog"]["version"],
            "content_hash": _canonical_json_digest(generation_rules),
        },
        "applicability_matrix": {
            "id": matrix["catalog"]["id"],
            "version": matrix["catalog"]["version"],
            "content_hash": _canonical_json_digest(matrix),
        },
    }


def plan_assessment(
    profile: dict[str, Any],
    *,
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    source_manifest_bytes: bytes,
    source_docs: dict[str, Any],
    rules: dict[str, Any],
    generation_rules: dict[str, Any] | None = None,
    arxml_resolver: Any = None,
) -> dict[str, Any]:
    """The public, atomic entry point (Decision #1/#6). Runs the same fixed validated call-chain
    `reference_input_builder.build_reference_input_package` runs, through `select_scoped_facts`, in
    the same order, failing closed at the first step that reports an issue:

    1. `validate_data(profile, "sut-profile")`.
    2. `validate_data(rpc, "reference-project-contract")` and
       `validate_data(fact_manifest, "reference-fact-manifest")`.
    3. `profile_invariants.check_invariants(profile)`.
    4. `manifest_conformance.check(rpc, fact_manifest, source_manifest_bytes)`.
    5. `resolve_scope(profile)`.
    6. `select_scoped_facts(resolved_scope, fact_manifest, rpc, rules=rules)` -> raise if
       `.blocking_issues`.

    Unlike `build_reference_input_package`, this function stops here (Decision #1): it never
    calls `materialize_payload`/`build_reference_input_manifest`/
    `build_reference_input_package` itself, and keeps the computed `SelectionResult` in the
    returned `PlanningResult` (`.selection`) rather than discarding it. `source_docs` and
    `arxml_resolver` are accepted (kept for interface parity with
    `build_reference_input_package`, since a caller typically has both in hand when building a
    `PlanningResult`) but unused here -- M2c2's future developer-package build is what consumes
    them, from `PlanningResult.selection`, without recomputing the selection.

    Then, per generatable claim `(layer, operation)` in `resolved_scope["per_layer_operations"]`
    (sorted, per `resolve_scope`'s own contract):

    - `_gate_claim(layer, operation, finding_drafts)` (Decision #4) -- a **blocked**
      claim contributes no drafts at all (its finding-draft(s) are already in the profile-wide
      `finding_drafts` list, which *is* `PlanningResult.assessability_finding_drafts`, Decision
      #3); an unblocked claim proceeds (a per-use-case `missing-authority-entry` partial is
      handled inside `_test_case_draft` itself, via `authority_context` being omitted -- no
      special-casing needed here).
    - `_project_claim` + `select_claim_variants` (Decision #2, R1/R8) -- an empty projection
      yields a `no-reference-facts` gap (claim-scoped) and no drafts; otherwise every selected
      variant is crossed with every invocable path (`operation_claim["paths"]`) and every
      (deduplicated, non-dangling) `use_case_ref` the claim declares, generating one
      `_test_case_draft` each (R7's path-as-cross-product-dimension). A `_test_case_draft` `None`
      draft return already carries the matching gap kind directly, as the second element of its
      `(draft, gap_kind)` return (no re-derivation here): an `unsupported` catalog row ->
      `unsupported-operation-class` (R10); otherwise -> `no-deterministic-check` (R6).
    - `select_claim_variants`'s own `unlinkable-variant`/`unsupported-input-class` gaps are
      manifest-level, not claim-level -- deduplicated here across claims (`_dedupe_key`) so a
      structurally broken variant is recorded once, not once per claim whose projection happens
      to reach it.

    Returns a `PlanningResult` dict: `test_case_drafts` (sorted by `id`),
    `assessability_finding_drafts` (`applicability.FindingDraft`s, Decision #3),
    `coverage_gaps` (sorted deterministically, Decision #3), `selection` (the full
    `SelectionResult`, so M2c2 builds the developer package without recomputing it, Decision #1),
    and `planning_basis` (an echo of the generation-rules/applicability-matrix catalogs used,
    mirroring `SelectionResult`'s own `selection_basis` echo of the selection-rules catalog).

    Pure, deterministic, no input mutation: two calls on the same input produce byte-identical
    (`json.dumps(..., sort_keys=True)`-equal) results.
    """
    del source_docs, arxml_resolver  # accepted for interface parity; unused by M2c1 (see above)

    resolved_scope, selection = _checked_selection(
        profile, fact_manifest, rpc, source_manifest_bytes, rules
    )
    if generation_rules is None:
        generation_rules = catalog_loader.load_test_generation_rules()
    matrix = catalog_loader.load_applicability_matrix()

    finding_drafts = applicability.find_missing_mandatory_fields(profile)

    test_case_drafts: list[dict[str, Any]] = []
    coverage_gaps: list[dict[str, Any]] = []
    seen_manifest_level_gaps: set[tuple[Any, ...]] = set()

    for layer, operations in (resolved_scope.get("per_layer_operations") or {}).items():
        for operation in operations:
            if _gate_claim(layer, operation, finding_drafts):
                continue  # no drafts derivable; the finding_draft(s) are already recorded above

            claim_inputs, claim_oracles = _project_claim(layer, operation, selection, fact_manifest)
            selected_variants, variant_gaps = select_claim_variants(
                claim_inputs, claim_oracles, fact_manifest, rpc
            )
            coverage_gaps += _claim_gaps(variant_gaps, layer, operation, seen_manifest_level_gaps)

            if not selected_variants:
                continue

            drafts, gaps = _claim_drafts(
                profile,
                resolved_scope,
                layer,
                operation,
                selected_variants,
                claim_inputs,
                claim_oracles,
                generation_rules,
                matrix=matrix,
            )
            test_case_drafts += drafts
            coverage_gaps += gaps

    test_case_drafts.sort(key=lambda draft: draft["id"])
    coverage_gaps.sort(key=_gap_sort_key)

    return {
        "test_case_drafts": test_case_drafts,
        "assessability_finding_drafts": finding_drafts,
        "coverage_gaps": coverage_gaps,
        "selection": selection,
        "planning_basis": _planning_basis(resolved_scope, generation_rules, matrix),
    }
