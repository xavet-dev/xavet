"""Cross-field contradiction checks for a SUT Profile (Task 6).

This module owns exactly one failure mode: **contradictions** in an
already-schema-valid SUT Profile, reported as hard errors. Per the plan's
Decision #3, contradictions are: duplicate `use_case_id`s; duplicate
`(layer, operation)` claims; duplicate `path_id`s within one claim; a
`use_case_refs`/`authority_map.use_case_ref` entry that does not resolve to
a declared use case (a *dangling* reference); an `authority_map` entry that
points at a `(layer, operation)` claim that was never declared; and more
than one `authority_map` entry for the same `(use_case_ref, layer,
operation)` triple.

The *absence* of an authority entry for a declared applicable claim x use
case is deliberately **not** checked here -- that is missing information,
owned exclusively by `applicability.py`. This module never reports an
absence, and `applicability.py` never reports a contradiction -- each
condition on a profile has exactly one owner, so no condition is ever
double-reported (see `tests/test_applicability.py`'s and
`tests/test_profile_invariants.py`'s cross-boundary tests).

`check_invariants` assumes its input already passed
`sut-profile.schema.json` (structural/enum validation) -- it does not
re-check types, only cross-field relationships that JSON Schema cannot
express declaratively (except the one contradiction cheap enough to encode
in the schema's `if`/`then`: `mandatory: true` requires `applicable: true`,
already enforced there).
"""

from __future__ import annotations

from typing import Any

from tools.assessment.schema import ValidationIssue


def check_invariants(profile: dict[str, Any]) -> list[ValidationIssue]:
    """Return every contradiction found in `profile`. An empty list means the
    profile has no hard errors (it may still have assessability findings --
    see `applicability.py` -- and may still fail a gate)."""
    issues: list[ValidationIssue] = []

    use_cases = profile.get("use_cases") or []
    declared_use_case_ids: set[str] = set()
    for idx, use_case in enumerate(use_cases):
        use_case_id = use_case.get("use_case_id")
        pointer = f"use_cases[{idx}]"
        if use_case_id in declared_use_case_ids:
            issues.append(
                ValidationIssue(
                    location=pointer,
                    message=f"duplicate use_case_id: {use_case_id!r}",
                    validator="unique-use-case-id",
                )
            )
        else:
            declared_use_case_ids.add(use_case_id)

    declared_claims: set[tuple[Any, Any]] = set()
    layers = profile.get("layers") or []
    for layer_idx, layer_claim in enumerate(layers):
        layer = layer_claim.get("layer")
        operations = layer_claim.get("operations") or []
        for op_idx, operation_claim in enumerate(operations):
            operation = operation_claim.get("operation")
            claim_pointer = f"layers[{layer_idx}].operations[{op_idx}]"
            claim_key = (layer, operation)
            if claim_key in declared_claims:
                issues.append(
                    ValidationIssue(
                        location=claim_pointer,
                        message=f"duplicate (layer, operation) claim: {claim_key!r}",
                        validator="unique-operation-claim",
                    )
                )
            else:
                declared_claims.add(claim_key)

            seen_path_ids: set[str] = set()
            for path_idx, path in enumerate(operation_claim.get("paths") or []):
                path_id = path.get("path_id")
                if path_id in seen_path_ids:
                    issues.append(
                        ValidationIssue(
                            location=f"{claim_pointer}.paths[{path_idx}]",
                            message=f"duplicate path_id within claim: {path_id!r}",
                            validator="unique-path-id",
                        )
                    )
                else:
                    seen_path_ids.add(path_id)

            for use_case_ref in operation_claim.get("use_case_refs") or []:
                if use_case_ref not in declared_use_case_ids:
                    issues.append(
                        ValidationIssue(
                            location=claim_pointer,
                            message=(
                                f"use_case_refs entry {use_case_ref!r} does not resolve to a "
                                "declared use case"
                            ),
                            validator="dangling-use-case-ref",
                        )
                    )

    authority_map = profile.get("authority_map") or []
    seen_authority_keys: set[tuple[Any, Any, Any]] = set()
    for idx, entry in enumerate(authority_map):
        pointer = f"authority_map[{idx}]"
        use_case_ref = entry.get("use_case_ref")
        layer = entry.get("layer")
        operation = entry.get("operation")

        if use_case_ref not in declared_use_case_ids:
            issues.append(
                ValidationIssue(
                    location=pointer,
                    message=(
                        f"authority_map.use_case_ref {use_case_ref!r} does not resolve to a "
                        "declared use case"
                    ),
                    validator="dangling-use-case-ref",
                )
            )

        if (layer, operation) not in declared_claims:
            issues.append(
                ValidationIssue(
                    location=pointer,
                    message=(
                        f"authority_map entry points at an undeclared (layer, operation) claim: "
                        f"{(layer, operation)!r}"
                    ),
                    validator="undeclared-claim",
                )
            )

        authority_key = (use_case_ref, layer, operation)
        if authority_key in seen_authority_keys:
            issues.append(
                ValidationIssue(
                    location=pointer,
                    message=f"duplicate authority_map entry for {authority_key!r}",
                    validator="duplicate-authority-entry",
                )
            )
        else:
            seen_authority_keys.add(authority_key)

    return issues
