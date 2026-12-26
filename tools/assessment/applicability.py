"""Missing-information rules for a SUT Profile (Task 6).

This module owns exactly one failure mode: genuinely **absent** information
on an `applicable: true` operation claim, reported as assessability
findings. Per the plan's Decision #3, the four shapes checked here (each
tied to a stable `rule_id` in `catalog/applicability-rules.yaml`) are: an
applicable claim with no `paths`; an applicable claim with no
`instructions_ref`; an applicable claim with no `use_case_refs`; and a
declared applicable claim's use case with no matching `authority_map` entry.

**Contradictions** (duplicate ids, dangling refs, duplicate/undeclared
authority entries) are never checked here -- they are
`profile_invariants.py`'s hard errors, checked separately. In particular, a
dangling `use_case_refs` entry (one that does not resolve to a declared use
case) is silently skipped by the authority-entry check below: reporting it
as "no authority entry" here as well as "dangling ref" in
`profile_invariants.py` would double-report the same condition, which the
plan's boundary explicitly forbids.

A **complete** claim that merely fails a gate (e.g. a mandatory operation
whose only path is `optional-ai-assisted`) produces no finding here -- that
is G0's territory (`tools/assessment/gates.py`, Task 11). `applicable:
false` operations are skipped entirely, matching `gates.evaluate_g0_declared`
(Task 11), which skips them too.

Detection is a separate step from attribution: `find_missing_mandatory_fields`
returns deterministic, unattributed `FindingDraft`s (no ids, no timestamps);
`to_finding` attaches `finding_id`/`detected_by`/`detected_at` and produces a
record that validates against `finding.schema.json`.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

from tools.assessment._canonical_json import canonical_json_digest as _canonical_json_digest

# Stable rule ids, mirroring `catalog/applicability-rules.yaml`'s `rule_id`s. Kept as named
# constants (rather than re-parsed from the YAML at import time) so this module has no import-time
# dependency on catalog_loader; the YAML remains the documentation/versioning source of truth, and
# `tests/test_applicability.py` cross-checks these constants against it.
RULE_EMPTY_PATHS = "empty-paths"
RULE_MISSING_INSTRUCTIONS_REF = "missing-instructions-ref"
RULE_MISSING_USE_CASE_REFS = "missing-use-case-refs"
RULE_MISSING_AUTHORITY_ENTRY = "missing-authority-entry"


@dataclass(frozen=True)
class FindingDraft:
    """An unattributed, deterministic assessability finding: no `id`, no
    `detected_by`/`detected_at` -- those are attached by `to_finding`."""

    finding_category: str
    affected_scope: list[dict[str, str]]
    description: str
    source_refs: list[dict[str, str]]
    # `finding.schema.json` only checks each `criterion_refs` entry is a non-empty string;
    # existence against `criteria.yaml` is a code-level check, `catalog_loader
    # .unknown_criterion_refs`/`known_criterion_ids` -- the same helper Task 9 added for
    # `test-case.schema.json`'s `criteria` field (see `tests/test_applicability.py`).
    # `find_missing_mandatory_fields` never populates this (assessability findings have no
    # criterion of their own); it exists for other/future finding producers.
    criterion_refs: list[str] = field(default_factory=list)
    gate_refs: list[str] = field(default_factory=list)


def finding_draft_key(draft: FindingDraft) -> str:
    """A stable, deterministic identity for an unattributed `FindingDraft`, used by M2c2's
    `assessment_package_builder.build_assessment_plan` to key caller-supplied
    `finding_attribution` entries (Decision #5).

    A readable prefix -- the draft's `applicability-rule` source ref plus `affected_scope[0]`'s
    `layer`/`operation` -- followed by `"--"` and the full, **untruncated**
    `canonical_json_digest(dataclasses.asdict(draft))` string (including its leading `"sha256:"`;
    no slicing). This is collision-resistant at full SHA-256 strength, never "collision-free": no
    finite-length digest is provably free of collisions by construction, and describing it that
    way would be false. The full digest also removes any ambiguity a truncated slice would
    introduce (how many hex digits, counted from where).

    Every `FindingDraft` this module constructs (`find_missing_mandatory_fields`, via `_draft`)
    always carries a non-empty `affected_scope[0]` with both `layer`/`operation` populated and a
    real `applicability-rule` source ref, so this indexes directly rather than defending against a
    shape no producer here ever creates."""
    rule_id = next(
        ref["ref"] for ref in draft.source_refs if ref.get("ref_kind") == "applicability-rule"
    )
    scope = draft.affected_scope[0]
    layer = scope["layer"]
    operation = scope["operation"]
    digest = _canonical_json_digest(dataclasses.asdict(draft))
    return f"{rule_id}--{layer}--{operation}--{digest}"


def _draft(
    *,
    rule_id: str,
    scope: dict[str, str],
    description: str,
    profile_pointer: str,
) -> FindingDraft:
    return FindingDraft(
        finding_category="assessability",
        affected_scope=[scope],
        description=description,
        source_refs=[
            {"ref_kind": "applicability-rule", "ref": rule_id},
            {"ref_kind": "profile-pointer", "ref": profile_pointer},
        ],
    )


def find_missing_mandatory_fields(profile: dict[str, Any]) -> list[FindingDraft]:
    """Return one `FindingDraft` per genuinely missing piece of information
    found on `profile`'s applicable operation claims. Deterministic: the same
    profile always yields the same drafts, in the same order, with no ids or
    timestamps attached."""
    drafts: list[FindingDraft] = []

    declared_use_case_ids = {
        use_case.get("use_case_id") for use_case in profile.get("use_cases") or []
    }
    authority_index = {
        (entry.get("use_case_ref"), entry.get("layer"), entry.get("operation"))
        for entry in profile.get("authority_map") or []
    }

    for layer_idx, layer_claim in enumerate(profile.get("layers") or []):
        layer = layer_claim.get("layer")
        for op_idx, operation_claim in enumerate(layer_claim.get("operations") or []):
            if not operation_claim.get("applicable", False):
                continue  # inapplicable claims are excluded from applicability rules entirely

            operation = operation_claim.get("operation")
            pointer = f"layers[{layer_idx}].operations[{op_idx}]"

            if not operation_claim.get("paths"):
                drafts.append(
                    _draft(
                        rule_id=RULE_EMPTY_PATHS,
                        scope={"layer": layer, "operation": operation},
                        description=(f"Applicable claim {layer}/{operation} declares no paths."),
                        profile_pointer=pointer,
                    )
                )

            if not operation_claim.get("instructions_ref"):
                drafts.append(
                    _draft(
                        rule_id=RULE_MISSING_INSTRUCTIONS_REF,
                        scope={"layer": layer, "operation": operation},
                        description=(
                            f"Applicable claim {layer}/{operation} has no instructions_ref."
                        ),
                        profile_pointer=pointer,
                    )
                )

            use_case_refs = operation_claim.get("use_case_refs") or []
            if not use_case_refs:
                drafts.append(
                    _draft(
                        rule_id=RULE_MISSING_USE_CASE_REFS,
                        scope={"layer": layer, "operation": operation},
                        description=(f"Applicable claim {layer}/{operation} has no use_case_refs."),
                        profile_pointer=pointer,
                    )
                )

            for use_case_ref in use_case_refs:
                if use_case_ref not in declared_use_case_ids:
                    # Dangling ref: profile_invariants.py's contradiction, not ours -- skip so the
                    # condition is never double-reported.
                    continue
                if (use_case_ref, layer, operation) not in authority_index:
                    drafts.append(
                        _draft(
                            rule_id=RULE_MISSING_AUTHORITY_ENTRY,
                            scope={
                                "use_case_id": use_case_ref,
                                "layer": layer,
                                "operation": operation,
                            },
                            description=(
                                f"No authority_map entry for ({use_case_ref}, {layer}, "
                                f"{operation})."
                            ),
                            profile_pointer=pointer,
                        )
                    )

    return drafts


def to_finding(
    draft: FindingDraft,
    *,
    finding_id: str,
    detected_by: str,
    detected_at: str,
    evidence_refs: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Attach attribution (`finding_id`, `detected_by`, `detected_at`, and
    optional `evidence_refs`) to an unattributed `FindingDraft`, producing a
    record that validates against `finding.schema.json`. `finding_status`
    defaults to `open` -- a freshly detected finding has not yet been
    reviewed."""
    record: dict[str, Any] = {
        "id": finding_id,
        "finding_category": draft.finding_category,
        "finding_status": "open",
        "affected_scope": [dict(scope) for scope in draft.affected_scope],
        "source_refs": [dict(ref) for ref in draft.source_refs],
        "description": draft.description,
        "detected_by": detected_by,
        "detected_at": detected_at,
    }
    if draft.criterion_refs:
        record["criterion_refs"] = list(draft.criterion_refs)
    if draft.gate_refs:
        record["gate_refs"] = list(draft.gate_refs)
    if evidence_refs:
        record["evidence_refs"] = list(evidence_refs)
    return record
