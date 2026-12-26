"""The planning results, developer packages and real EPB plans that
`test_assessment_package_builder*.py` and `test_assessment_plan_integrity.py` share."""

from __future__ import annotations

from tools.assessment import (
    applicability,
    assessment_package_builder,
)
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.tests import _epb_selection
from tools.assessment.tests._epb_selection import plan_profile as _real_planning_result

_BUILD_DEVELOPER_PACKAGE = assessment_package_builder.build_developer_package
_BUILD_ASSESSMENT_PLAN = assessment_package_builder.build_assessment_plan
_AssessmentPackageBuildError = assessment_package_builder.AssessmentPackageBuildError


def _basis(layer: str, operation: str) -> dict:
    return {"layers_in_scope": [layer], "per_layer_operations": {layer: [operation]}}


def _dev_manifest(
    *,
    profile_id: str = "synthetic-profile",
    layer: str = "architecture",
    operation: str = "create",
    reference_id: str = "synthetic-ref",
    version: str = "0.1.0",
    selected_facts: list[str] | None = None,
    payload_content_hash: str = "sha256:" + "0" * 64,
) -> dict:
    return {
        "reference_id": reference_id,
        "version": version,
        "scope_ref": {
            "profile_id": profile_id,
            "layers": [layer],
            "per_layer_operations": {layer: [operation]},
        },
        "payload_ref": {"content_hash": payload_content_hash},
        "selected_facts": [
            {"canonical_id": canonical_id} for canonical_id in (selected_facts or [])
        ],
    }


def _dev_payload(entries: list[str] | None = None) -> dict:
    return {"entries": [{"canonical_id": canonical_id} for canonical_id in (entries or [])]}


def _matched_dev_manifest_and_payload(
    canonical_ids: list[str], **manifest_kwargs
) -> tuple[dict, dict]:
    """A `(manifest, payload)` pair that is fully self-consistent: `selected_facts`/`entries`
    carry the same duplicate-free `canonical_ids`, and the manifest's own `payload_ref
    .content_hash` genuinely matches `canonical_json_digest(payload)`."""
    payload = _dev_payload(canonical_ids)
    manifest = _dev_manifest(
        selected_facts=canonical_ids,
        payload_content_hash=canonical_json_digest(payload),
        **manifest_kwargs,
    )
    return manifest, payload


def _fixed_finding_attribution(drafts: list) -> dict:
    """Fixed, deterministic (non-`now()`) attribution constants for whichever real
    `FindingDraft`s a given EPB profile happens to produce -- Task 12 commits a similar convention
    for `incomplete-profile`'s three drafts; the tests that use this only need determinism across
    two calls with the same drafts, not any particular committed value."""
    ordered = sorted(drafts, key=applicability.finding_draft_key)
    return {
        applicability.finding_draft_key(draft): {
            "finding_id": f"finding-{index:03d}",
            "detected_by": "test-assessment-package-builder",
            "detected_at": "2026-01-01T00:00:00Z",
        }
        for index, draft in enumerate(ordered)
    }


def _build_real_plan(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    profile = _epb_selection.load_profile(name)
    planning_result = _real_planning_result(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    manifest, payload = _BUILD_DEVELOPER_PACKAGE(
        planning_result,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
        rpc=epb_rpc,
        fact_manifest=epb_manifest,
        source_manifest_bytes=epb_manifest_bytes,
        profile=profile,
    )
    finding_attribution = _fixed_finding_attribution(
        planning_result["assessability_finding_drafts"]
    )
    plan = _BUILD_ASSESSMENT_PLAN(
        planning_result,
        profile=profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        finding_attribution=finding_attribution,
        developer_package_manifest=manifest,
        developer_package_payload=payload,
    )
    return plan, planning_result, profile, manifest, payload
