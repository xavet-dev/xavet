"""The integrity checks of an assessment plan: the two binding checks and the cross-document check
(M2c2).

`assessment_package_builder` runs them while it builds and fails closed on what they report;
`plan_service` runs `validate_assessment_plan_integrity` again over the persisted documents. The
module raises nothing of its own and does not import the builder. The trust model (Decision #4) is
in the docstring of `assessment_package_builder`.

**Limitation (scope-only binding, not profile identity).** `PlanningResult`
(`assessment_planner.plan_assessment`'s return value) carries no `profile_id`, or any other
profile-identity-bearing field, anywhere in its shape -- `planning_basis` (`assessment_planner.py`)
and `selection`'s `selection_basis` (`reference_selector.py`) each echo only
`layers_in_scope`/`per_layer_operations` plus catalog-content hashes (confirmed: zero occurrences
of `profile_id` in either `assessment_planner.py` or `reference_selector.py`). Consequently
`_verify_planning_result_binding` (and, transitively, `_verify_developer_package_binding`, which is
built on the same `planning_basis` echo) can only verify that `planning_result`'s resolved *scope*
agrees with what `scope_resolver.resolve_scope(profile)` produces for the supplied `profile` --
**not** that `planning_result` was genuinely computed from *this exact* `profile` object. Two
profiles that resolve to an identical scope (e.g. differing only in `profile_id`, or in some other
field `resolve_scope` never consults) are indistinguishable to this check: a caller-side variable
mix-up between two such profiles passes with zero reported issues. Closing this gap would require
either carrying a profile-identity field through `PlanningResult` (a change to
`assessment_planner.plan_assessment`'s output shape, out of this module's scope) or re-deriving
identity from full profile content, which Decision #4 explicitly rejects (see Task 3's paragraph
below) as reimplementing derivation logic a second time.
`assessment_package_builder.build_assessment_package_from_profile` is the primary, documented entry
point: it owns the only call to `plan_assessment` and never accepts an externally-supplied
`PlanningResult` at all, removing the injection seam entirely for the one pipeline that matters --
and is therefore wholly unaffected by this limitation, since no external `PlanningResult`
(correctly or incorrectly bound) ever crosses its boundary.

Task 3 added `_verify_planning_result_binding` -- the first of the two binding checks this module
is built around, verifying an already-computed `PlanningResult`'s resolved *scope* agrees with
what `(profile, fact_manifest, rpc)` (the triple a caller now supplies alongside it) resolves to
-- not that `planning_result` was genuinely computed from this exact `profile` object (see
"Limitation" above). Per Decision #4
(strengthened from the M2c2 plan's round 1/round 2 findings): it recomputes only
`scope_resolver.resolve_scope(profile)` (never `reference_selector.select_scoped_facts` -- that
would mean recomputing the *selection*, not merely checking it was referentially bound to the
right scope) and compares the fresh result's `layers_in_scope`/`per_layer_operations` against
**both** `planning_result["selection"]["selection_basis"]` and `planning_result["planning_basis"]`
-- two independent, separately-populated echoes of the same scope, so a caller that tampered with
only one of them is still caught. It also checks every `canonical_id`/`variant_id` referenced
anywhere in `planning_result` (`selection.input_facts`/`selection.held_back_oracle_facts`,
`test_case_drafts[].reference_facts`/`.variant_id`, `coverage_gaps[].variant_id`) actually exists
in `fact_manifest`. Like every check function in this module (Decision #6), it never raises --
it returns an issues list a caller (`build_developer_package`/`build_assessment_plan`) fails
closed on.

Task 5 adds the module's second binding check, `_verify_developer_package_binding` (Decision #3),
and the expanded `validate_assessment_plan_integrity` (Decision #6). Together they close the gap
`_verify_planning_result_binding` deliberately leaves open: a `PlanningResult` bound to the right
`(profile, fact_manifest, rpc)` triple says nothing about whether a *separately* supplied
developer-package manifest/payload pair is genuinely the one built alongside it, or an
already-serialized `assessment_plan` document's own binding claim is still honest. Both functions
never raise -- they return an issues list a caller (`build_assessment_plan`) fails closed on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tools.assessment import catalog_loader
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest
from tools.assessment.scope_resolver import find_operation_claim as _operation_claim
from tools.assessment.scope_resolver import resolve_scope


def _sorted_layers_in_scope(
    source: dict[str, Any] | None, *, key: str = "layers_in_scope"
) -> list[str]:
    """Sort-normalize `source[key]` (a list of layer names) for order-insensitive
    comparison/embedding. A missing/`None` `source` or missing `key` normalizes to `[]`. `key`
    defaults to `"layers_in_scope"` (`resolved_scope`/`selection_basis`/`planning_basis` shape);
    pass `key="layers"` for the developer-package manifest's `scope_ref` shape."""
    return sorted((source or {}).get(key) or [])


def _sorted_per_layer_operations(source: dict[str, Any] | None) -> dict[str, list[str]]:
    """Sort-normalize `source["per_layer_operations"]` (`{layer: [operation, ...]}`) for
    order-insensitive comparison/embedding. A missing/`None` `source` or missing key normalizes
    to `{}`."""
    return {
        layer: sorted(operations)
        for layer, operations in ((source or {}).get("per_layer_operations") or {}).items()
    }


def _scope_ref(
    profile: dict[str, Any], source: dict[str, Any] | None, *, key: str
) -> dict[str, Any]:
    """The `profile_id` of `profile` and the sort-normalized scope of `source`, in the shape of a
    `scope_ref`. `key` names the layer list of `source`, as in `_sorted_layers_in_scope`. A
    document's own `scope_ref` is passed as both."""
    return {
        "profile_id": profile.get("profile_id"),
        "layers": _sorted_layers_in_scope(source, key=key),
        "per_layer_operations": _sorted_per_layer_operations(source),
    }


def _mismatch(issue_type: str, expected: Any, actual: Any, **context: Any) -> list[dict[str, Any]]:
    """One finding if `actual` differs from `expected`, else none. `context` stands between the
    `issue_type` and the two values, in the order given: the order of the keys is output."""
    if actual != expected:
        return [{"issue_type": issue_type, **context, "expected": expected, "actual": actual}]
    return []


def _scope_echo_issues(
    planning_result: dict[str, Any], profile: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compare both echoes of the scope in `planning_result` with the scope of `profile`."""
    issues: list[dict[str, Any]] = []

    resolved_scope = resolve_scope(profile)
    expected_layers = _sorted_layers_in_scope(resolved_scope)
    expected_per_layer_operations = _sorted_per_layer_operations(resolved_scope)

    echoes = {
        "selection_basis": ((planning_result.get("selection") or {}).get("selection_basis")) or {},
        "planning_basis": planning_result.get("planning_basis") or {},
    }
    for echo_name, basis in echoes.items():
        issues += _mismatch(
            "planning-result-scope-mismatch",
            expected_layers,
            _sorted_layers_in_scope(basis),
            echo=echo_name,
            field="layers_in_scope",
        )
        issues += _mismatch(
            "planning-result-scope-mismatch",
            expected_per_layer_operations,
            _sorted_per_layer_operations(basis),
            echo=echo_name,
            field="per_layer_operations",
        )

    return issues


def _unknown_reference_issues(
    planning_result: dict[str, Any], fact_manifest: dict[str, Any]
) -> list[dict[str, Any]]:
    """Every `canonical_id`/`variant_id` in `planning_result` that `fact_manifest` lacks."""
    issues: list[dict[str, Any]] = []

    known_canonical_ids = {fact["canonical_id"] for fact in fact_manifest.get("facts") or []}
    known_variant_ids = {
        variant["variant_id"] for variant in fact_manifest.get("suite_variants") or []
    }

    selection = planning_result.get("selection") or {}
    for source in ("input_facts", "held_back_oracle_facts"):
        for fact in selection.get(source) or []:
            canonical_id = fact.get("canonical_id")
            if canonical_id not in known_canonical_ids:
                issues.append(
                    {
                        "issue_type": "planning-result-unknown-canonical-id",
                        "source": f"selection.{source}",
                        "canonical_id": canonical_id,
                    }
                )

    for draft in planning_result.get("test_case_drafts") or []:
        for canonical_id in draft.get("reference_facts") or []:
            if canonical_id not in known_canonical_ids:
                issues.append(
                    {
                        "issue_type": "planning-result-unknown-canonical-id",
                        "source": "test_case_drafts.reference_facts",
                        "test_case_id": draft.get("id"),
                        "canonical_id": canonical_id,
                    }
                )
        variant_id = draft.get("variant_id")
        if variant_id is not None and variant_id not in known_variant_ids:
            issues.append(
                {
                    "issue_type": "planning-result-unknown-variant-id",
                    "source": "test_case_drafts",
                    "test_case_id": draft.get("id"),
                    "variant_id": variant_id,
                }
            )

    for gap in planning_result.get("coverage_gaps") or []:
        variant_id = gap.get("variant_id")
        if variant_id is not None and variant_id not in known_variant_ids:
            issues.append(
                {
                    "issue_type": "planning-result-unknown-variant-id",
                    "source": "coverage_gaps",
                    "kind": gap.get("kind"),
                    "variant_id": variant_id,
                }
            )

    return issues


def _verify_planning_result_binding(
    planning_result: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
) -> list[dict[str, Any]]:
    """Verify `planning_result`'s resolved *scope* agrees with `(profile, fact_manifest, rpc)`.

    **What this does and does not verify.** This check recomputes and compares only
    `layers_in_scope`/`per_layer_operations` (via `resolve_scope(profile)`) and the
    `canonical_id`/`variant_id` references `planning_result` makes into `fact_manifest`. It does
    **not** and cannot verify that `planning_result` was genuinely computed from this exact
    `profile` object: `PlanningResult` carries no `profile_id`, or any other profile-identity
    field, anywhere in its shape (see this module's docstring, "Limitation"), so two profiles that
    resolve to an identical scope but differ in `profile_id` (or any other field
    `resolve_scope` never consults) are indistinguishable to this check -- a caller-side variable
    mix-up between two such profiles is not caught.

    `rpc` is accepted for interface parity with this module's other check functions and with the
    builder functions of `assessment_package_builder` (which do need it, e.g.
    `build_developer_package`'s own signature) -- this particular check's existence checks are all
    against `fact_manifest`; no `canonical_id`/`variant_id` referenced anywhere in a
    `PlanningResult` is drawn from `rpc`.

    Recomputes `resolve_scope(profile)` **only** -- never `select_scoped_facts` (that would mean
    re-deriving the selection itself, which the lower-level functions of
    `assessment_package_builder` explicitly trust, per Decision #4 -- see that module's docstring).
    Compares the freshly recomputed `layers_in_scope`/`per_layer_operations` against **both**
    `planning_result["selection"]["selection_basis"]` and `planning_result["planning_basis"]`
    independently, since the two are separately-populated echoes of the same scope that could, in
    principle, have been tampered with independently of each other.

    Never raises -- returns a list of issue dicts (empty when `planning_result` is genuinely
    bound to `(profile, fact_manifest, rpc)`).
    """
    del rpc  # accepted for interface parity only -- see docstring.

    return [
        *_scope_echo_issues(planning_result, profile),
        *_unknown_reference_issues(planning_result, fact_manifest),
    ]


# --------------------------------------------------------------------------
# _verify_developer_package_binding -- Task 5: verify a *separately supplied* developer-package
# manifest/payload pair is genuinely bound to the PlanningResult it is about to be paired with in
# an assessment_plan, not merely drawn from the same profile with tampered content.
# --------------------------------------------------------------------------


def _bijection_issues(manifest: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Check that `manifest["selected_facts"]` and `payload["entries"]` pair up one to one."""
    issues: list[dict[str, Any]] = []

    # Bijection by canonical_id -- four distinct sub-checks (round 3's fix), never a single
    # set-equality comparison (which would silently pass a duplicated canonical_id on one side
    # checked against a de-duplicated set on the other).
    manifest_ids = [fact["canonical_id"] for fact in manifest.get("selected_facts") or []]
    payload_ids = [entry["canonical_id"] for entry in payload.get("entries") or []]

    manifest_duplicates = sorted({cid for cid in manifest_ids if manifest_ids.count(cid) > 1})
    if manifest_duplicates:
        issues.append(
            {
                "issue_type": "developer-package-duplicate-selected-fact",
                "canonical_ids": manifest_duplicates,
            }
        )
    payload_duplicates = sorted({cid for cid in payload_ids if payload_ids.count(cid) > 1})
    if payload_duplicates:
        issues.append(
            {
                "issue_type": "developer-package-duplicate-payload-entry",
                "canonical_ids": payload_duplicates,
            }
        )

    manifest_id_set = set(manifest_ids)
    payload_id_set = set(payload_ids)
    missing = sorted(manifest_id_set - payload_id_set)
    if missing:
        issues.append(
            {"issue_type": "developer-package-payload-entry-missing", "canonical_ids": missing}
        )
    extra = sorted(payload_id_set - manifest_id_set)
    if extra:
        issues.append(
            {"issue_type": "developer-package-payload-entry-extra", "canonical_ids": extra}
        )

    return issues


def _verify_developer_package_binding(
    manifest: dict[str, Any],
    payload: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    planning_result: dict[str, Any],
) -> list[dict[str, Any]]:
    """Verify `(manifest, payload)` is genuinely the developer package bound to `planning_result`
    -- not merely a manifest/payload pair drawn from the same profile/reference whose *content*
    was altered after the manifest was built (Decision #3, round 2's finding).

    Four checks, each independent (an issue from one never suppresses another):

    1. `manifest["scope_ref"]` (`profile_id` **and** `layers` **and** `per_layer_operations`,
       compared as one structural unit -- round 2's regression was a check that compared
       `profile_id` alone) against `profile["profile_id"]` + `planning_result["planning_basis"]`.
    2. `manifest["reference_id"]`/`["version"]` against `fact_manifest`'s own.
    3. `manifest["payload_ref"]["content_hash"] == canonical_json_digest(payload)` -- the actual
       supplied payload's digest, not a re-assertion of the manifest's own claim about it. This is
       the check that catches a same-profile pair whose payload content was edited after the
       manifest was built.
    4. A true bijection between `manifest["selected_facts"]` and `payload["entries"]` by
       `canonical_id`, mirroring `reference_input_builder._bijection_check`'s exact four
       sub-checks (round 3's fix) rather than one set-equality comparison: no duplicate
       `canonical_id` on the manifest side, no duplicate `canonical_id` on the payload side, no
       manifest-selected fact missing its payload entry, no payload entry extra beyond what the
       manifest selected.

    Never raises -- returns a list of issue dicts (empty when `(manifest, payload)` is genuinely
    bound to `planning_result`).
    """
    issues: list[dict[str, Any]] = []

    planning_basis = planning_result.get("planning_basis") or {}
    expected_scope_ref = _scope_ref(profile, planning_basis, key="layers_in_scope")
    manifest_scope_ref = manifest.get("scope_ref") or {}
    issues += _mismatch(
        "developer-package-scope-ref-mismatch",
        expected_scope_ref,
        _scope_ref(manifest_scope_ref, manifest_scope_ref, key="layers"),
    )
    issues += _mismatch(
        "developer-package-reference-id-mismatch",
        fact_manifest.get("reference_id"),
        manifest.get("reference_id"),
    )
    issues += _mismatch(
        "developer-package-version-mismatch",
        fact_manifest.get("version"),
        manifest.get("version"),
    )

    declared_payload_hash = (manifest.get("payload_ref") or {}).get("content_hash")
    issues += _mismatch(
        "developer-package-payload-content-hash-mismatch",
        _canonical_json_digest(payload),
        declared_payload_hash,
    )

    issues += _bijection_issues(manifest, payload)
    return issues


# --------------------------------------------------------------------------
# validate_assessment_plan_integrity -- Task 5: the expanded, fully-enforced semantic-integrity
# checker (Decision #6). Standalone-callable (re-validating an already-serialized assessment_plan
# loaded from disk, together with a separately-supplied manifest/payload) as well as run
# internally by `build_assessment_plan` (a later task).
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _KnownIds:
    """What the refs of a test case may name, built once per plan."""

    use_cases: set[Any]
    variants: dict[Any, dict[str, Any]]
    facts: set[Any]
    selected_facts: set[Any]
    payload_entries: set[Any]


def _identity_issues(
    assessment_plan: dict[str, Any], *, profile: dict[str, Any], fact_manifest: dict[str, Any]
) -> list[dict[str, Any]]:
    """The plan's own claims about its scope, its reference and its SUT."""
    issues: list[dict[str, Any]] = []

    expected_scope_ref = _scope_ref(profile, resolve_scope(profile), key="layers_in_scope")
    plan_scope_ref = assessment_plan.get("scope_ref") or {}
    issues += _mismatch(
        "assessment-plan-scope-ref-mismatch",
        expected_scope_ref,
        _scope_ref(plan_scope_ref, plan_scope_ref, key="layers"),
    )

    expected_reference_ref = {
        "reference_id": fact_manifest.get("reference_id"),
        "version": fact_manifest.get("version"),
    }
    plan_reference_ref = assessment_plan.get("reference_ref") or {}
    actual_reference_ref = {
        "reference_id": plan_reference_ref.get("reference_id"),
        "version": plan_reference_ref.get("version"),
    }
    issues += _mismatch(
        "assessment-plan-reference-ref-mismatch", expected_reference_ref, actual_reference_ref
    )

    if "sut_identity" in assessment_plan:
        issues += _mismatch(
            "assessment-plan-sut-identity-mismatch",
            plan_sut_identity(profile),
            assessment_plan["sut_identity"],
        )
    return issues


def _test_case_issues(
    test_case: dict[str, Any], profile: dict[str, Any], known: _KnownIds
) -> list[dict[str, Any]]:
    """Every ref of one test case: use case, variant, path, facts, criteria, instructions."""
    issues: list[dict[str, Any]] = []

    test_case_id = test_case.get("id")
    use_case_ref = test_case.get("use_case_ref")
    if use_case_ref not in known.use_cases:
        issues.append(
            {
                "issue_type": "test-case-unknown-use-case-ref",
                "test_case_id": test_case_id,
                "use_case_ref": use_case_ref,
            }
        )

    variant_ref = test_case.get("variant_ref")
    variant = known.variants.get(variant_ref)
    if variant is None:
        issues.append(
            {
                "issue_type": "test-case-unknown-variant-ref",
                "test_case_id": test_case_id,
                "variant_ref": variant_ref,
            }
        )
    else:
        issues += _mismatch(
            "test-case-input-class-mismatch",
            variant.get("input_class"),
            test_case.get("input_class"),
            test_case_id=test_case_id,
            variant_ref=variant_ref,
        )

    scope = test_case.get("scope") or {}
    operation_claim = _operation_claim(profile, scope.get("layer"), scope.get("operation"))
    known_path_ids = {path.get("path_id") for path in (operation_claim or {}).get("paths") or []}
    path_ref = test_case.get("path_ref")
    if path_ref not in known_path_ids:
        issues.append(
            {
                "issue_type": "test-case-unknown-path-ref",
                "test_case_id": test_case_id,
                "path_ref": path_ref,
            }
        )

    issues += _reference_fact_issues(test_case, known)

    unknown_criteria = catalog_loader.unknown_criterion_refs(test_case.get("criteria") or [])
    if unknown_criteria:
        issues.append(
            {
                "issue_type": "test-case-unknown-criteria-refs",
                "test_case_id": test_case_id,
                "criteria_refs": unknown_criteria,
            }
        )

    issues += _mismatch(
        "test-case-developer-instructions-ref-mismatch",
        (operation_claim or {}).get("instructions_ref"),
        test_case.get("developer_instructions_ref"),
        test_case_id=test_case_id,
    )
    return issues


def _reference_fact_issues(test_case: dict[str, Any], known: _KnownIds) -> list[dict[str, Any]]:
    """Look every fact of one test case up in the three documents, fact by fact."""
    documents = (
        ("test-case-reference-fact-unknown-to-fact-manifest", known.facts),
        ("test-case-reference-fact-not-in-developer-package-manifest", known.selected_facts),
        ("test-case-reference-fact-not-in-developer-package-payload", known.payload_entries),
    )
    return [
        {
            "issue_type": issue_type,
            "test_case_id": test_case.get("id"),
            "canonical_id": canonical_id,
        }
        for canonical_id in test_case.get("reference_facts") or []
        for issue_type, known_ids in documents
        if canonical_id not in known_ids
    ]


def _catalog_hash_issues(
    assessment_plan: dict[str, Any], generation_rules: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """The two catalog hashes in `planning_basis`, against the rules used and the matrix loaded."""
    planning_basis = assessment_plan.get("planning_basis") or {}
    actual_generation_rules = (
        generation_rules
        if generation_rules is not None
        else catalog_loader.load_test_generation_rules()
    )
    return [
        *_mismatch(
            "planning-basis-generation-rules-hash-mismatch",
            _canonical_json_digest(actual_generation_rules),
            (planning_basis.get("generation_rules") or {}).get("content_hash"),
        ),
        *_mismatch(
            "planning-basis-applicability-matrix-hash-mismatch",
            _canonical_json_digest(catalog_loader.load_applicability_matrix()),
            (planning_basis.get("applicability_matrix") or {}).get("content_hash"),
        ),
    ]


def _duplicate_id_issues(assessment_plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Ids that two test cases share, then ids that two assessability findings share."""
    issues: list[dict[str, Any]] = []

    test_case_ids = [test_case.get("id") for test_case in assessment_plan.get("test_cases") or []]
    duplicate_test_case_ids = sorted({tid for tid in test_case_ids if test_case_ids.count(tid) > 1})
    if duplicate_test_case_ids:
        issues.append({"issue_type": "duplicate-test-case-id", "ids": duplicate_test_case_ids})

    finding_ids = [
        finding.get("id") for finding in assessment_plan.get("assessability_findings") or []
    ]
    duplicate_finding_ids = sorted({fid for fid in finding_ids if finding_ids.count(fid) > 1})
    if duplicate_finding_ids:
        issues.append(
            {"issue_type": "duplicate-assessability-finding-id", "ids": duplicate_finding_ids}
        )
    return issues


def _input_ref_issues(
    assessment_plan: dict[str, Any], manifest: dict[str, Any], payload: dict[str, Any]
) -> list[dict[str, Any]]:
    """The two hashes in `reference_input_ref`, against the developer package supplied."""
    reference_input_ref = assessment_plan.get("reference_input_ref") or {}
    return [
        *_mismatch(
            "reference-input-ref-manifest-content-hash-mismatch",
            _canonical_json_digest(manifest),
            reference_input_ref.get("manifest_content_hash"),
        ),
        *_mismatch(
            "reference-input-ref-payload-content-hash-mismatch",
            _canonical_json_digest(payload),
            reference_input_ref.get("payload_content_hash"),
        ),
    ]


def validate_assessment_plan_integrity(
    assessment_plan: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    developer_package_manifest: dict[str, Any],
    developer_package_payload: dict[str, Any],
    generation_rules: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Check `assessment_plan`'s cross-document semantic integrity against the inputs it claims to
    have been built from (Decision #6). Shape validity against `assessment-plan.schema.json` is a
    separate, prior concern (this function assumes a schema-valid `assessment_plan`); this
    function checks content agreement across documents schema validation alone cannot express.

    `rpc` is accepted for interface parity with this module's other check functions -- none of
    this function's checks are drawn from `rpc` directly (identity is checked against
    `fact_manifest`, which `build_reference_input_package`/`build_developer_package` already
    verify is conformant with `rpc` at build time).

    Checks, each independent:

    - `assessment_plan["scope_ref"]` matches a freshly recomputed `scope_resolver.resolve_scope
      (profile)` (never `select_scoped_facts` -- same recompute-only-the-scope discipline as
      `_verify_planning_result_binding`), and `assessment_plan["reference_ref"]` matches
      `fact_manifest["reference_id"]`/`["version"]` -- closing the standalone-revalidation gap for
      the plan's own root identity claims: an already-serialized `assessment_plan` document whose
      `scope_ref`/`reference_ref` was edited after being built is caught even when re-validated
      standalone, not only when freshly built (where the two would trivially agree by
      construction);
    - every `test_cases[].use_case_ref` resolves to a real `profile["use_cases"][].use_case_id`;
    - every `test_cases[].variant_ref` resolves to a real `fact_manifest["suite_variants"]
      [].variant_id`, **and** that variant's declared `input_class` matches the test case's own
      `input_class` (catching a tampered `input_class` left next to an untouched, still-resolvable
      `variant_ref`);
    - every `test_cases[].path_ref` resolves to a real `path_id` under the matching
      `{scope.layer, scope.operation}` operation claim in `profile`;
    - every `test_cases[].reference_facts[]` canonical id exists in `fact_manifest["facts"]`, in
      `developer_package_manifest["selected_facts"]`, and in
      `developer_package_payload["entries"]` -- three independent checks, since a fact could be
      known to `fact_manifest` yet dropped from the bound developer package (or vice versa);
    - every `test_cases[].criteria[]` ref is a known criterion/disqualifier id
      (`catalog_loader.unknown_criterion_refs`, reused rather than reinvented);
    - every `test_cases[].developer_instructions_ref` matches the matching operation claim's own
      `instructions_ref`;
    - `planning_basis.generation_rules.content_hash`/`planning_basis.applicability_matrix
      .content_hash` match the digest of the actually-used `test-generation-rules.yaml` (the
      caller-supplied `generation_rules` override if one was given to the `plan_assessment` call
      this plan was built from, else the loaded catalog default -- mirroring `plan_assessment`'s
      own `generation_rules is None` fallback exactly, so an override does not spuriously fail
      this check) and the loaded `applicability-matrix.yaml` catalog (no override exists for the
      applicability matrix) (catching a stale/tampered echo of a catalog that has since changed);
    - `test_cases[].id` has no duplicates, and separately `assessability_findings[].id` has no
      duplicates;
    - `reference_input_ref.manifest_content_hash`/`.payload_content_hash` match
      `canonical_json_digest(developer_package_manifest)`/`canonical_json_digest
      (developer_package_payload)` -- round 3's fix, closing the standalone-revalidation gap: a
      tampered `reference_input_ref` in an already-serialized plan is caught even when re-validated
      standalone against the real manifest/payload, not only when freshly built (where the two
      would trivially agree by construction).

    Never raises -- returns a list of issue dicts (empty when `assessment_plan` is fully
    consistent with the supplied inputs).
    """
    del rpc  # accepted for interface parity only -- see docstring.

    issues = _identity_issues(assessment_plan, profile=profile, fact_manifest=fact_manifest)

    known = _KnownIds(
        use_cases={use_case.get("use_case_id") for use_case in profile.get("use_cases") or []},
        variants={
            variant["variant_id"]: variant for variant in fact_manifest.get("suite_variants") or []
        },
        facts={fact["canonical_id"] for fact in fact_manifest.get("facts") or []},
        selected_facts={
            fact["canonical_id"] for fact in developer_package_manifest.get("selected_facts") or []
        },
        payload_entries={
            entry["canonical_id"] for entry in developer_package_payload.get("entries") or []
        },
    )
    for test_case in assessment_plan.get("test_cases") or []:
        issues += _test_case_issues(test_case, profile, known)

    issues += _catalog_hash_issues(assessment_plan, generation_rules)
    issues += _duplicate_id_issues(assessment_plan)
    issues += _input_ref_issues(
        assessment_plan, developer_package_manifest, developer_package_payload
    )
    return issues


def plan_sut_identity(profile: dict[str, Any]) -> dict[str, str] | None:
    """The profile's SUT name, version and vendor as a plan carries them, or `None` without a name.

    A key whose value is not a non-empty string is left out, so a profile that leaves vendor or
    version empty yields a plan, and a report, that does not state it.
    """
    identity = profile.get("sut_identity")
    if not isinstance(identity, dict):
        return None
    copied = {
        key: identity[key]
        for key in ("name", "version", "vendor")
        if isinstance(identity.get(key), str) and identity[key]
    }
    return copied if "name" in copied else None
