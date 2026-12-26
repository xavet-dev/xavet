"""External assessment-artifact builder (M2c2).

Turns M2c1's internal, deterministic `PlanningResult` (`assessment_planner.plan_assessment`'s
return value) into the external, schema-frozen `assessment_plan` document plus its bound
developer package (reference-input manifest + payload) and the three unschema'd deterministic
projections (operator test sheet, control-point list, evidence request).

Like `assessment_planner.py`/`reference_input_builder.py`, this module is reference-neutral
(the plan's "Reference-neutrality discipline"): no reference id, no EPB layout, no
`tools.harness` import anywhere in this file. ARXML resolution stays a caller-supplied
`arxml_resolver`; EPB-specific data lives only in tests/fixtures.

**Trust model (Decision #4).** `PlanningResult` never crosses a real external trust boundary in
this system -- it is a Python value produced and consumed inside one process. Only the
fully-serialized `assessment_plan` JSON document crosses an external boundary; schema validation
plus `assessment_plan_integrity.validate_assessment_plan_integrity` are what genuinely protect
*that*. The lower-level functions in this module (`build_developer_package`,
`build_assessment_plan`, `build_assessment_package`) therefore trust an already-computed
`PlanningResult`'s *content* authenticity, verifying only cross-document *referential* consistency
(`_verify_planning_result_binding`, `_verify_developer_package_binding`, both in
`assessment_plan_integrity`) -- catching an honest in-process caller bug (e.g. a variable mix-up
pairing profile B with profile A's `PlanningResult`) *when* that mix-up changes the resolved scope,
not adversarial content tampering.

Tasks 3 and 5 added the two binding checks and `validate_assessment_plan_integrity`. They live in
`assessment_plan_integrity`; its docstring says what they verify and, under "Limitation", what the
binding does not: it compares the resolved scope, not the profile's identity.

Task 4 adds `build_developer_package` -- a lower-level API (Decision #4) that builds
the reference-input manifest/payload pair from an already-computed `PlanningResult["selection"]`,
never recomputing the selection itself (`select_scoped_facts` is never called here). It runs
`_verify_planning_result_binding` first and fails closed on any issue, then calls
`reference_input_builder.materialize_payload`/`build_reference_input_manifest` exactly as
`build_reference_input_package`'s own tail does -- nothing else, so its output is byte-identical to
`build_reference_input_package`'s own output given the same underlying inputs and a `PlanningResult`
whose `.selection` was computed from the same `(profile, fact_manifest, rpc, rules)`.

Task 6 adds `build_assessment_plan` (assembles the external `assessment_plan` document from an
already-computed `PlanningResult` and its already-bound developer package) and Task 7 adds
`build_assessment_package` (the composer: `build_developer_package` then `build_assessment_plan`
bound to its output, that order never reversed). Both remain lower-level APIs (Decision #4).

Task 8 adds `build_assessment_package_from_profile` -- the primary, documented entry point
(Decision #4). It owns the *only* call to `plan_assessment` anywhere in this module and its
signature has no `PlanningResult`-shaped parameter at all, so no externally-supplied
`PlanningResult` can ever cross its boundary and diverge from what `plan_assessment` actually
produced for the exact `(profile, fact_manifest, rpc, ...)` inputs supplied. Every EPB fixture,
the M2 exit-condition suite, and any real consumer should call this function, not the lower-level
ones directly.

Task 9 adds `render_operator_test_sheet` -- the first of the three unschema'd,
deterministic projections over a validated `assessment_plan` document (Overview point 1). Each
projection pre-validates its `assessment_plan` input against `assessment-plan.schema.json` and
fails closed, then embeds `assessment_plan_ref: {"content_hash": ...}` so a consumer can verify
which exact plan it was projected from.

Task 10 (this task) adds `render_control_point_list` -- the second of the three projections. It
flattens every test case's `control_points[]` into one row per `(test_case, control_point)` pair
(`{control_point, test_case_id, scope}`), following the same pre-validate/fail-closed/
`assessment_plan_ref`-embedding pattern.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from tools.assessment import applicability, assessment_plan_integrity
from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest
from tools.assessment.assessment_planner import plan_assessment
from tools.assessment.reference_input_builder import (
    ArxmlResolver,
    build_reference_input_manifest,
    materialize_payload,
)
from tools.assessment.schema import validate_data


class AssessmentPackageBuildError(ValueError):
    """Raised for anything this module's builder functions require to fail closed, never pass
    silently: a `PlanningResult` whose resolved scope is not bound to the supplied `(profile,
    fact_manifest, rpc)` triple (`_verify_planning_result_binding` issues -- scope-only; see the
    docstring of `assessment_plan_integrity`, "Limitation", for what this does and does not verify
    about `profile` identity), a developer package not bound to its `PlanningResult`
    (`_verify_developer_package_binding` issues), or a semantic-integrity violation in an
    assembled `assessment_plan` (`validate_assessment_plan_integrity` issues)."""


# --------------------------------------------------------------------------
# build_developer_package -- Task 4: build the reference-input manifest/payload pair from an
# already-computed PlanningResult, without recomputing the selection.
# --------------------------------------------------------------------------


def build_developer_package(
    planning_result: dict[str, Any],
    *,
    source_docs: dict[str, Any],
    arxml_resolver: ArxmlResolver | None = None,
    rpc: dict[str, Any],
    fact_manifest: dict[str, Any],
    source_manifest_bytes: bytes,
    profile: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the reference-input manifest/payload pair (`reference-input-manifest.schema.json`,
    `reference-input-payload.schema.json`) from `planning_result["selection"]` -- the
    already-computed `SelectionResult` `assessment_planner.plan_assessment` produced -- without
    ever recomputing it (`reference_selector.select_scoped_facts` is never called by this
    function or by anything it calls).

    Runs `_verify_planning_result_binding` first and fails closed
    (:class:`AssessmentPackageBuildError`) if it reports any issue -- refusing to build a developer
    package for a `PlanningResult` whose resolved *scope* is not bound to the supplied `(profile,
    fact_manifest, rpc)` triple. This is a scope-only check, not a `profile`-identity check (see
    the docstring of `assessment_plan_integrity`, "Limitation", and
    `_verify_planning_result_binding`'s own docstring): it does not catch a `planning_result`
    computed from a different profile that happens to resolve to the same scope as the supplied
    `profile`.

    Then calls `reference_input_builder.materialize_payload`/`build_reference_input_manifest`
    exactly as `build_reference_input_package`'s own tail does -- same argument shapes, same call
    order, nothing else -- so the returned `(manifest, payload)` is byte-identical to what
    `build_reference_input_package(profile, fact_manifest=fact_manifest, rpc=rpc,
    source_manifest_bytes=source_manifest_bytes, source_docs=source_docs, rules=rules,
    arxml_resolver=arxml_resolver)` itself would return, for a `planning_result` whose
    `.selection` was computed from that same `(profile, fact_manifest, rpc, rules)`.

    A lower-level API (Decision #4): trusts `planning_result`'s content authenticity, verifying
    only its referential binding to `(profile, fact_manifest, rpc)` -- not full-content
    re-derivation. `reference_id`/`version` are drawn from `fact_manifest`, matching
    `build_reference_input_package`'s own convention.

    Returns `(manifest, payload)`.
    """
    binding_issues = assessment_plan_integrity._verify_planning_result_binding(
        planning_result, profile=profile, fact_manifest=fact_manifest, rpc=rpc
    )
    if binding_issues:
        raise AssessmentPackageBuildError(
            "refusing to build a developer package: planning_result is not referentially bound "
            f"to the supplied (profile, fact_manifest, rpc): {binding_issues!r}"
        )

    selection = planning_result["selection"]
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


# --------------------------------------------------------------------------
# build_assessment_plan -- Task 6: assemble the schema-frozen, externally-serialized
# `assessment_plan` document (`assessment-plan.schema.json`) from an already-computed
# `PlanningResult` and its already-bound developer package. A lower-level API (Decision #4):
# trusts `planning_result`'s content authenticity, verifying only its referential binding to
# `(profile, fact_manifest, rpc)` and to the supplied developer package.
# --------------------------------------------------------------------------


def _external_test_case(draft: dict[str, Any]) -> dict[str, Any]:
    """Rename one internal test-case draft to its external shape (Decision #2): drop the internal
    `variant_id` (the draft already carries an identical-valued `variant_ref`, per
    `assessment_planner._test_case_draft`, so nothing is lost), rename `path_id` -> `path_ref`.
    Never recovers either from parsing `id`."""
    test_case = {k: v for k, v in draft.items() if k not in ("variant_id", "path_id")}
    test_case["path_ref"] = draft["path_id"]
    return test_case


def _external_coverage_gap(gap: dict[str, Any]) -> dict[str, Any]:
    """Rename one internal coverage-gap dict to its external shape (Decision #2): unlike test-case
    drafts, gaps carry only `variant_id`/`path_id` (no pre-existing `variant_ref` duplicate), and
    not every gap kind carries either -- `no-reference-facts` gaps carry neither. Renames whichever
    of the two are present; never recovers either from parsing an `id`/slug string."""
    coverage_gap = {k: v for k, v in gap.items() if k not in ("variant_id", "path_id")}
    if "variant_id" in gap:
        coverage_gap["variant_ref"] = gap["variant_id"]
    if "path_id" in gap:
        coverage_gap["path_ref"] = gap["path_id"]
    return coverage_gap


def _refuse_unbound_inputs(
    planning_result: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    developer_package_manifest: dict[str, Any],
    developer_package_payload: dict[str, Any],
) -> None:
    """Run both binding checks, the planning result first, and raise on the first with issues."""
    binding_issues = assessment_plan_integrity._verify_planning_result_binding(
        planning_result, profile=profile, fact_manifest=fact_manifest, rpc=rpc
    )
    if binding_issues:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: planning_result is not referentially bound "
            f"to the supplied (profile, fact_manifest, rpc): {binding_issues!r}"
        )

    dev_binding_issues = assessment_plan_integrity._verify_developer_package_binding(
        developer_package_manifest,
        developer_package_payload,
        profile=profile,
        fact_manifest=fact_manifest,
        planning_result=planning_result,
    )
    if dev_binding_issues:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: the supplied developer package is not "
            f"genuinely bound to planning_result: {dev_binding_issues!r}"
        )


#: What an entry of `finding_attribution` must hold; `evidence_refs` is optional.
_ATTRIBUTION_FIELDS = ("finding_id", "detected_by", "detected_at")


def _absent_attribution_fields(attribution: Any) -> list[str]:
    """The required fields that `attribution` does not supply as a non-empty string."""
    entry = attribution if isinstance(attribution, Mapping) else {}
    return [
        field
        for field in _ATTRIBUTION_FIELDS
        if not isinstance(entry.get(field), str) or not entry[field]
    ]


def _is_reference_list(value: Any) -> bool:
    """Whether `value` is a list or tuple of non-empty strings. A string is not one: it would be
    taken apart into its characters."""
    return isinstance(value, (list, tuple)) and all(isinstance(ref, str) and ref for ref in value)


def _attributed_findings(
    finding_drafts: list[applicability.FindingDraft],
    finding_attribution: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Every finding draft with its attribution, in draft order. Refuses, in this order, a draft
    without an entry, an entry without a draft, an entry without one of the fields a finding needs,
    a `finding_id` supplied twice, and `evidence_refs` that are no list of references."""
    draft_keys = [applicability.finding_draft_key(draft) for draft in finding_drafts]

    missing_attribution = sorted({key for key in draft_keys if key not in finding_attribution})
    if missing_attribution:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: missing finding_attribution entries for "
            f"finding_draft_key(s): {missing_attribution!r}"
        )

    orphaned_attribution = sorted({key for key in finding_attribution if key not in draft_keys})
    if orphaned_attribution:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: finding_attribution entries do not "
            f"correspond to any real finding draft: {orphaned_attribution!r}"
        )

    incomplete_attribution = {
        key: absent
        for key, attribution in sorted(finding_attribution.items())
        if (absent := _absent_attribution_fields(attribution))
    }
    if incomplete_attribution:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: each finding_attribution entry must supply "
            f"{', '.join(_ATTRIBUTION_FIELDS)} as non-empty strings; missing, by "
            f"finding_draft_key: {incomplete_attribution!r}"
        )

    attributed_finding_ids = [
        attribution["finding_id"] for attribution in finding_attribution.values()
    ]
    duplicate_finding_ids = sorted(
        {
            finding_id
            for finding_id in attributed_finding_ids
            if attributed_finding_ids.count(finding_id) > 1
        }
    )
    if duplicate_finding_ids:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: finding_attribution entries supply a "
            f"duplicate caller-chosen finding_id: {duplicate_finding_ids!r}"
        )

    unusable_evidence_refs = {
        key: attribution["evidence_refs"]
        for key, attribution in sorted(finding_attribution.items())
        if attribution.get("evidence_refs") is not None
        and not _is_reference_list(attribution["evidence_refs"])
    }
    if unusable_evidence_refs:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: evidence_refs of a finding_attribution entry "
            "must be a list or tuple of non-empty strings; it is not, by finding_draft_key: "
            f"{unusable_evidence_refs!r}"
        )

    assessability_findings = []
    for draft, key in zip(finding_drafts, draft_keys):
        attribution = finding_attribution[key]
        assessability_findings.append(
            applicability.to_finding(
                draft,
                finding_id=attribution["finding_id"],
                detected_by=attribution["detected_by"],
                detected_at=attribution["detected_at"],
                evidence_refs=tuple(attribution.get("evidence_refs") or ()),
            )
        )
    return assessability_findings


def _refuse_invalid_plan(
    assessment_plan: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    developer_package_manifest: dict[str, Any],
    developer_package_payload: dict[str, Any],
    generation_rules: dict[str, Any] | None,
) -> None:
    """Raise if the assembled plan fails the integrity check, then if it fails its schema."""
    integrity_issues = assessment_plan_integrity.validate_assessment_plan_integrity(
        assessment_plan,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        developer_package_manifest=developer_package_manifest,
        developer_package_payload=developer_package_payload,
        generation_rules=generation_rules,
    )
    if integrity_issues:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: validate_assessment_plan_integrity found "
            f"issue(s): {integrity_issues!r}"
        )

    schema_result = validate_data(
        assessment_plan, "assessment-plan", source_label="<build_assessment_plan output>"
    )
    if not schema_result.ok:
        raise AssessmentPackageBuildError(
            "refusing to build an assessment plan: assembled document is not schema-valid "
            f"against assessment-plan.schema.json:\n{schema_result.format_report()}"
        )


def build_assessment_plan(
    planning_result: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    finding_attribution: dict[str, dict[str, Any]],
    developer_package_manifest: dict[str, Any],
    developer_package_payload: dict[str, Any],
    generation_rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the external, schema-frozen `assessment_plan` document
    (`assessment-plan.schema.json`) from `planning_result` and its already-built developer package
    -- never recomputing `plan_assessment`/`select_scoped_facts`/`materialize_payload`/
    `build_reference_input_manifest`, all of which a caller (or, per Decision #4,
    `build_assessment_package`) has already run.

    `generation_rules` must be the same `test-generation-rules` catalog (or `None` for the loaded
    default) that was passed to the `plan_assessment` call that produced `planning_result` -- it is
    forwarded, unmodified, to the internal `validate_assessment_plan_integrity` call so that
    check's `planning_basis.generation_rules.content_hash` comparison is made against the catalog
    actually used, not always the default (a caller-supplied override would otherwise cause a
    spurious hash-mismatch failure even on a correctly and consistently built plan).

    Runs `_verify_planning_result_binding` then `_verify_developer_package_binding`, in that order,
    and fails closed (:class:`AssessmentPackageBuildError`) on either's issues -- refusing to
    assemble a plan for a `PlanningResult` whose resolved *scope* is not bound to `(profile,
    fact_manifest, rpc)`, or a developer package not genuinely bound to `planning_result`. As with
    `build_developer_package`, the `_verify_planning_result_binding` check is scope-only, not a
    `profile`-identity check (see the docstring of `assessment_plan_integrity`, "Limitation"): it
    cannot distinguish a `planning_result` computed from a different profile that resolves to the
    same scope as the supplied `profile`.

    Assembles `reference_input_ref` from the now-verified manifest/payload's own
    `canonical_json_digest` (whole, untruncated) -- not a re-assertion of either document's own
    claim about itself. Renames `variant_id`/`path_id` -> `variant_ref`/`path_ref` on every test
    case and coverage gap (Decision #2, `_external_test_case`/`_external_coverage_gap`). Assembles
    `scope_ref` directly from the already-verified `planning_basis` (never independently
    re-derived), so its consistency with `planning_basis` follows by construction.

    Attaches attribution to every `assessability_finding_drafts` entry via
    `applicability.finding_draft_key` + the caller-supplied `finding_attribution` map (Decision
    #5) and `applicability.to_finding`. Fails closed if: any draft's key has no matching
    `finding_attribution` entry; any `finding_attribution` entry's key does not correspond to any
    real draft (an orphaned entry); an entry lacks `finding_id`, `detected_by` or `detected_at`;
    two `finding_attribution` entries supply the same caller-chosen `finding_id`; or the optional
    `evidence_refs` of an entry are neither `None` nor a list or tuple of non-empty strings.

    Runs `validate_assessment_plan_integrity` internally on the assembled plan and fails closed on
    any issue, then validates the assembled plan against `assessment-plan.schema.json` and fails
    closed on any schema violation.

    A lower-level API (Decision #4): `build_assessment_package_from_profile` (a later task) is the
    primary, documented entry point.
    """
    _refuse_unbound_inputs(
        planning_result,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        developer_package_manifest=developer_package_manifest,
        developer_package_payload=developer_package_payload,
    )

    planning_basis = planning_result.get("planning_basis") or {}

    scope_ref = {
        "profile_id": profile.get("profile_id"),
        "layers": assessment_plan_integrity._sorted_layers_in_scope(planning_basis),
        "per_layer_operations": assessment_plan_integrity._sorted_per_layer_operations(
            planning_basis
        ),
    }
    reference_ref = {
        "reference_id": fact_manifest.get("reference_id"),
        "version": fact_manifest.get("version"),
    }
    sut_identity = assessment_plan_integrity.plan_sut_identity(profile)
    reference_input_ref = {
        "manifest_content_hash": _canonical_json_digest(developer_package_manifest),
        "payload_content_hash": _canonical_json_digest(developer_package_payload),
    }

    test_cases = [
        _external_test_case(draft) for draft in planning_result.get("test_case_drafts") or []
    ]
    coverage_gaps = [
        _external_coverage_gap(gap) for gap in planning_result.get("coverage_gaps") or []
    ]

    assessability_findings = _attributed_findings(
        planning_result.get("assessability_finding_drafts") or [], finding_attribution
    )

    assessment_plan = {
        "scope_ref": scope_ref,
        "reference_ref": reference_ref,
        **({"sut_identity": sut_identity} if sut_identity is not None else {}),
        "reference_input_ref": reference_input_ref,
        "planning_basis": planning_basis,
        "test_cases": test_cases,
        "assessability_findings": assessability_findings,
        "coverage_gaps": coverage_gaps,
    }

    _refuse_invalid_plan(
        assessment_plan,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        developer_package_manifest=developer_package_manifest,
        developer_package_payload=developer_package_payload,
        generation_rules=generation_rules,
    )
    return assessment_plan


# --------------------------------------------------------------------------
# build_assessment_package -- Task 7: the composer. Builds the developer package first, then the
# assessment plan bound to *its* output -- that order, never reversed (`build_assessment_plan`
# cannot assemble `reference_input_ref` or run `_verify_developer_package_binding` without an
# already-built developer package to bind to). A lower-level API (Decision #4):
# `build_assessment_package_from_profile` (a later task) is the primary, documented entry point.
# --------------------------------------------------------------------------


def build_assessment_package(
    planning_result: dict[str, Any],
    *,
    profile: dict[str, Any],
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    source_docs: dict[str, Any],
    arxml_resolver: ArxmlResolver | None = None,
    source_manifest_bytes: bytes,
    finding_attribution: dict[str, dict[str, Any]],
    generation_rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compose the full three-piece developer-facing bundle from an already-computed
    `PlanningResult`: the reference-input manifest, the reference-input payload, and the
    `assessment_plan` bound to both.

    Calls `build_developer_package(...)` first, then `build_assessment_plan(...,
    developer_package_manifest=manifest, developer_package_payload=payload)` on its result --
    that order, never reversed, since `build_assessment_plan` needs an already-built developer
    package to assemble `reference_input_ref` from and to bind against via
    `_verify_developer_package_binding`.

    `generation_rules` must be the same value (or `None`) that was passed to the `plan_assessment`
    call that produced `planning_result`; it is forwarded to `build_assessment_plan` unchanged, so
    that its internal `validate_assessment_plan_integrity` check compares against the catalog
    actually used rather than always the loaded default.

    Both calls independently fail closed (:class:`AssessmentPackageBuildError`) on their own
    checks. In particular, a `planning_result` whose resolved *scope* is not bound to `(profile,
    fact_manifest, rpc)` is rejected by `build_developer_package`'s own
    `_verify_planning_result_binding` call before any manifest, payload, or plan is built at all --
    `materialize_payload`/`build_reference_input_manifest` are never reached for a mismatched
    triple. As documented on `_verify_planning_result_binding` and in the docstring of
    `assessment_plan_integrity` ("Limitation"), that check is scope-only: a `planning_result`
    computed from a different `profile` that happens to resolve to the same scope as the supplied
    one is not caught.

    A lower-level API (Decision #4): trusts `planning_result`'s content authenticity, the same as
    `build_developer_package`/`build_assessment_plan` individually do.

    Returns `{"assessment_plan": ..., "reference_input_manifest": ..., "reference_input_payload":
    ...}`.
    """
    manifest, payload = build_developer_package(
        planning_result,
        source_docs=source_docs,
        arxml_resolver=arxml_resolver,
        rpc=rpc,
        fact_manifest=fact_manifest,
        source_manifest_bytes=source_manifest_bytes,
        profile=profile,
    )

    assessment_plan = build_assessment_plan(
        planning_result,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        finding_attribution=finding_attribution,
        developer_package_manifest=manifest,
        developer_package_payload=payload,
        generation_rules=generation_rules,
    )

    return {
        "assessment_plan": assessment_plan,
        "reference_input_manifest": manifest,
        "reference_input_payload": payload,
    }


# --------------------------------------------------------------------------
# build_assessment_package_from_profile -- Task 8: the primary, documented entry point
# (Decision #4). Owns the *only* call to `plan_assessment` anywhere in this module and never
# accepts an externally-supplied `PlanningResult` -- there is no seam for one to diverge from
# what `plan_assessment` actually produced. Every EPB fixture, the exit-condition suite, and any
# real consumer should use this function, not the lower-level `build_assessment_package`/
# `build_assessment_plan`/`build_developer_package` directly.
# --------------------------------------------------------------------------


def build_assessment_package_from_profile(
    profile: dict[str, Any],
    *,
    fact_manifest: dict[str, Any],
    rpc: dict[str, Any],
    source_manifest_bytes: bytes,
    source_docs: dict[str, Any],
    rules: dict[str, Any],
    generation_rules: dict[str, Any] | None = None,
    arxml_resolver: ArxmlResolver | None = None,
    finding_attribution: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """The primary, documented entry point (Decision #4). Calls `plan_assessment(profile,
    fact_manifest=fact_manifest, rpc=rpc, source_manifest_bytes=source_manifest_bytes,
    source_docs=source_docs, rules=rules, generation_rules=generation_rules,
    arxml_resolver=arxml_resolver)` -- the *only* call to `plan_assessment` anywhere in this
    module -- then immediately, in the same call, passes the freshly computed `PlanningResult` to
    `build_assessment_package(...)` to build the bound developer package and assessment plan.

    No externally-supplied `PlanningResult` ever crosses this function's boundary: there is no
    `planning_result`/`selection`-shaped parameter on its signature at all (guarded by a
    signature-inspection test), so there is no seam for a caller to hand in a `PlanningResult`
    that diverges from what `plan_assessment` actually produced from these exact inputs. This is
    what makes `_verify_planning_result_binding`'s job trivial here -- it still runs (inside
    `build_assessment_package` -> `build_developer_package`/`build_assessment_plan`), but it can
    never observe a mismatch produced by this entry point, since the `PlanningResult` it checks
    was computed, in-process, from the very `(profile, fact_manifest, rpc)` triple it is checked
    against.

    `plan_assessment` runs its own fixed, fail-closed validated call-chain (schema validation,
    invariant checks, manifest-conformance, scope resolution, fact selection) before this function
    ever sees a `PlanningResult` -- this function does not reimplement or duplicate any of that;
    a `PlanAssessmentError` `plan_assessment` raises propagates unchanged.

    The lower-level `build_assessment_package`/`build_assessment_plan`/`build_developer_package`
    remain available as internal APIs for callers that already have an in-process-computed
    `PlanningResult` in hand (e.g. this module's own tests, which need to inspect drafts before
    building `finding_attribution`) -- see this module's docstring for the trust-model rationale.

    Returns the same `{"assessment_plan": ..., "reference_input_manifest": ...,
    "reference_input_payload": ...}` shape `build_assessment_package` returns.
    """
    planning_result = plan_assessment(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=source_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
        generation_rules=generation_rules,
        arxml_resolver=arxml_resolver,
    )

    return build_assessment_package(
        planning_result,
        profile=profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_docs=source_docs,
        arxml_resolver=arxml_resolver,
        source_manifest_bytes=source_manifest_bytes,
        finding_attribution=finding_attribution,
        generation_rules=generation_rules,
    )


# --------------------------------------------------------------------------
# render_operator_test_sheet -- Task 9: the first of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document (Overview point 1: "one frozen schema,
# three unschema'd deterministic projections", the same "frozen source + generated view" pattern
# `catalog/render.py` already uses for the YAML catalogs, applied here to a per-run planning
# artifact instead of a committed catalog). Produces the operator-facing view of each test case --
# what to do and what to record while executing -- deliberately excluding both `criteria`/`gates`
# (assessor-facing classification, not an operator instruction) and `expected_results`/
# `deterministic_checks` (the golden-reference oracle an operator executing the test case must not
# see).
# --------------------------------------------------------------------------


def render_operator_test_sheet(assessment_plan: dict[str, Any]) -> dict[str, Any]:
    """Project `assessment_plan` (`assessment-plan.schema.json`-shaped) into the operator-facing
    test sheet.

    Validates `assessment_plan` against `assessment-plan.schema.json` first and fails closed
    (:class:`AssessmentPackageBuildError`) on any schema violation -- this projection never runs
    over a shape it cannot trust.

    Emits `{"assessment_plan_ref": {"content_hash": ...}, "test_cases": [...]}`. Each
    `test_cases[]` entry carries exactly `{test_case_id, use_case_ref, scope, operator_actions,
    control_points, preconditions, identity_mapping_rule, unexpected_entity_policy,
    required_evidence}` -- `id` renamed to `test_case_id` (readability in an operator-facing
    document, mirroring `variant_ref`/`path_ref`'s external-naming convention rather than
    reusing an internal field name unchanged). `criteria`/`gates` (assessor-facing
    classification) and `expected_results`/`deterministic_checks` (the golden-reference oracle) are
    deliberately never projected. `preconditions` is optional on `test-case.schema.json`; when
    absent on the source test case it normalizes to `[]` here -- a structural default, not invented
    content, since the source test case simply declares none.

    Embeds `assessment_plan_ref: {"content_hash": canonical_json_digest(assessment_plan)}` so a
    consumer can verify which exact plan this sheet was projected from. Pure and deterministic: the
    same `assessment_plan` always projects to a byte-identical sheet, and invents no data beyond
    what `assessment_plan` itself already states.
    """
    schema_result = validate_data(
        assessment_plan, "assessment-plan", source_label="<render_operator_test_sheet input>"
    )
    if not schema_result.ok:
        raise AssessmentPackageBuildError(
            "refusing to render an operator test sheet: assessment_plan is not schema-valid "
            f"against assessment-plan.schema.json:\n{schema_result.format_report()}"
        )

    test_cases = [
        {
            "test_case_id": test_case["id"],
            "use_case_ref": test_case["use_case_ref"],
            "scope": copy.deepcopy(test_case["scope"]),
            "operator_actions": list(test_case["operator_actions"]),
            "control_points": list(test_case["control_points"]),
            "preconditions": list(test_case.get("preconditions") or []),
            "identity_mapping_rule": test_case["identity_mapping_rule"],
            "unexpected_entity_policy": test_case["unexpected_entity_policy"],
            "required_evidence": list(test_case["required_evidence"]),
        }
        for test_case in assessment_plan.get("test_cases") or []
    ]

    return {
        "assessment_plan_ref": {"content_hash": _canonical_json_digest(assessment_plan)},
        "test_cases": test_cases,
    }


# --------------------------------------------------------------------------
# render_control_point_list -- Task 10: the second of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document (Overview point 1). Flattens every
# test case's `control_points[]` into one row per `(test_case, control_point)` pair -- the
# assessor-facing "what to check, and against which test case/scope" list, independent of the
# operator-facing action sequence `render_operator_test_sheet` already projects.
# --------------------------------------------------------------------------


def render_control_point_list(assessment_plan: dict[str, Any]) -> dict[str, Any]:
    """Project `assessment_plan` (`assessment-plan.schema.json`-shaped) into the flattened
    control-point list.

    Validates `assessment_plan` against `assessment-plan.schema.json` first and fails closed
    (:class:`AssessmentPackageBuildError`) on any schema violation -- this projection never runs
    over a shape it cannot trust.

    Emits `{"assessment_plan_ref": {"content_hash": ...}, "control_points": [...]}`. Each
    `control_points[]` row carries exactly `{control_point, test_case_id, scope}` -- one row per
    `(test_case, control_point)` pair, iterated in `test_cases[]` order and then in each test
    case's own `control_points[]` order, so a test case declaring N control points contributes
    exactly N rows to the output -- none dropped, none duplicated.

    Embeds `assessment_plan_ref: {"content_hash": canonical_json_digest(assessment_plan)}` so a
    consumer can verify which exact plan this list was projected from. Pure and deterministic: the
    same `assessment_plan` always projects to a byte-identical list, and invents no data beyond
    what `assessment_plan` itself already states.
    """
    schema_result = validate_data(
        assessment_plan, "assessment-plan", source_label="<render_control_point_list input>"
    )
    if not schema_result.ok:
        raise AssessmentPackageBuildError(
            "refusing to render a control-point list: assessment_plan is not schema-valid "
            f"against assessment-plan.schema.json:\n{schema_result.format_report()}"
        )

    control_points = [
        {
            "control_point": control_point,
            "test_case_id": test_case["id"],
            "scope": copy.deepcopy(test_case["scope"]),
        }
        for test_case in assessment_plan.get("test_cases") or []
        for control_point in test_case["control_points"]
    ]

    return {
        "assessment_plan_ref": {"content_hash": _canonical_json_digest(assessment_plan)},
        "control_points": control_points,
    }


# --------------------------------------------------------------------------
# render_evidence_request -- Task 11: the third and last of the three unschema'd, deterministic
# projections over a validated `assessment_plan` document (Overview point 1). Groups every test
# case's `required_evidence[]` entries by `evidence_kind`, with a reverse `test_case_id` link back
# to each test case that requires that kind -- the assessor-facing "what evidence to collect, and
# for which test cases" list, independent of the operator-facing action sequence and the
# assessor-facing control-point list the other two renderers already project.
# --------------------------------------------------------------------------


def render_evidence_request(assessment_plan: dict[str, Any]) -> dict[str, Any]:
    """Project `assessment_plan` (`assessment-plan.schema.json`-shaped) into the evidence
    request.

    Validates `assessment_plan` against `assessment-plan.schema.json` first and fails closed
    (:class:`AssessmentPackageBuildError`) on any schema violation -- this projection never runs
    over a shape it cannot trust.

    Emits `{"assessment_plan_ref": {"content_hash": ...}, "evidence_requests": [...]}`. Each
    `evidence_requests[]` entry carries exactly `{evidence_kind, test_case_ids}` -- one entry per
    distinct `evidence_kind` referenced anywhere in `test_cases[].required_evidence`, ordered by
    first appearance (iterating `test_cases[]` in order, then each test case's own
    `required_evidence[]` in order). `test_case_ids` is the reverse link: every `test_case_id`
    whose `required_evidence[]` names that `evidence_kind`, in `test_cases[]` order, with no
    duplicate `test_case_id` even if a test case's own `required_evidence[]` names the same kind
    more than once. Every `(test_case, evidence_kind)` pair implied by the source plan is present
    in exactly one group -- none dropped, none duplicated, none invented.

    Embeds `assessment_plan_ref: {"content_hash": canonical_json_digest(assessment_plan)}` so a
    consumer can verify which exact plan this request was projected from. Pure and deterministic:
    the same `assessment_plan` always projects to a byte-identical request, and invents no data
    beyond what `assessment_plan` itself already states.
    """
    schema_result = validate_data(
        assessment_plan, "assessment-plan", source_label="<render_evidence_request input>"
    )
    if not schema_result.ok:
        raise AssessmentPackageBuildError(
            "refusing to render an evidence request: assessment_plan is not schema-valid "
            f"against assessment-plan.schema.json:\n{schema_result.format_report()}"
        )

    test_case_ids_by_kind: dict[str, list[str]] = {}
    for test_case in assessment_plan.get("test_cases") or []:
        test_case_id = test_case["id"]
        for evidence_kind in test_case["required_evidence"]:
            test_case_ids = test_case_ids_by_kind.setdefault(evidence_kind, [])
            if test_case_id not in test_case_ids:
                test_case_ids.append(test_case_id)

    evidence_requests = [
        {"evidence_kind": evidence_kind, "test_case_ids": test_case_ids}
        for evidence_kind, test_case_ids in test_case_ids_by_kind.items()
    ]

    return {
        "assessment_plan_ref": {"content_hash": _canonical_json_digest(assessment_plan)},
        "evidence_requests": evidence_requests,
    }
