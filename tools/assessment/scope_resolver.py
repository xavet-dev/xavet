"""Deterministic SUT Profile -> assessment scope resolver.

Pure functions over a plain profile dict. Like `applicability.py`'s
`find_missing_mandatory_fields`, `resolve_scope` never validates its input
(schema validation is `resolver.py`'s job, run separately); it takes
whatever `profile["layers"]`/`profile["layers"][].operations`/`...paths`
structure is present and resolves it deterministically against the loaded
`applicability-matrix.yaml`/`gates.yaml` catalogs.

Task 3 implements `claimed_layers`, `_has_ai_assisted_path`, and the
criteria-resolution portion of `resolve_scope` (the four `applies_to`
shapes documented in `applicability-matrix.yaml`, per Decision #1-#3).
Task 4 implements `_operations_in_scope`, `_gate_scope_basis`, the
mandatory/applicable two-bucket gate resolution (Decision #4), and
`per_layer_operations` -- completing `resolve_scope`'s full Technical
Details contract.

No mutation of the input profile; no ids/timestamps attached (this is a
resolution function, not a finding producer -- Decision #5: nothing here
feeds `finding.schema.json`, and no output schema exists for this part).
"""

from __future__ import annotations

from typing import Any, Mapping

from tools.assessment import catalog_loader

#: The one `path_class` that never counts as "AI-assisted" for D2.5's `ai-assisted-path-present`
#: condition (Decision #3).
_NO_LLM_PATH_CLASS = "mandatory-no-llm"


def claimed_layers(profile: dict[str, Any]) -> set[str]:
    """Return the set of `sut_layer` values with >=1 `operations[].applicable:
    true` entry in `profile["layers"]`.

    A layer claimed with only `applicable: false` operations is excluded --
    a schema-valid profile can legitimately resolve to an empty set here
    (Decision #8's empty-scope case).
    """
    layers: set[str] = set()
    for layer_claim in profile.get("layers") or []:
        for operation_claim in layer_claim.get("operations") or []:
            if operation_claim.get("applicable", False):
                layers.add(layer_claim.get("layer"))
                break
    return layers


def find_operation_claim(
    profile: dict[str, Any], layer: str | None, operation: str | None
) -> dict[str, Any] | None:
    """Return the SUT Profile's `{layer, operation}` operation-claim dict, or `None` if no such
    claim exists. A trivial structural lookup over the caller-supplied `profile` (not a
    derivation of any generated field) -- shared by `assessment_planner.plan_assessment` and
    `assessment_plan_integrity` (`_operation_claim`/`validate_assessment_plan_integrity`'s
    `developer_instructions_ref`/`path_ref` referential checks), so both modules resolve an
    operation claim identically instead of maintaining independent copies of this lookup.
    """
    for layer_claim in profile.get("layers") or []:
        if layer_claim.get("layer") != layer:
            continue
        for operation_claim in layer_claim.get("operations") or []:
            if operation_claim.get("operation") == operation:
                return operation_claim
    return None


def _has_ai_assisted_path(profile: dict[str, Any]) -> bool:
    """`True` iff any `operation_claim` with `applicable: true` has a
    `paths[]` entry whose `path_class` is not `mandatory-no-llm`.

    `applicable: false` claims are skipped entirely, even when their
    `paths` carry a non-`mandatory-no-llm` entry -- the schema allows an
    inapplicable claim to still carry leftover/irrelevant path data
    (Decision #3), and an unfiltered scan would false-trigger on it.
    """
    for layer_claim in profile.get("layers") or []:
        for operation_claim in layer_claim.get("operations") or []:
            if not operation_claim.get("applicable", False):
                continue
            for path in operation_claim.get("paths") or []:
                if path.get("path_class") != _NO_LLM_PATH_CLASS:
                    return True
    return False


def _criterion_applies(
    applies_to: Any,
    *,
    profile: dict[str, Any],
    layers: set[str],
    has_ai_assisted_path: bool,
) -> bool:
    """Resolve a single `criterion_applicability` entry's `applies_to` value
    (one of the four documented shapes) against `profile`."""
    if applies_to == "global":
        return True

    if isinstance(applies_to, dict):
        if "condition" in applies_to:
            # The one condition in the frozen catalog is `ai-assisted-path-present`; this
            # resolver has no other condition to dispatch on (Decision #3).
            return has_ai_assisted_path

        entry_layers = set(applies_to.get("layers", []))

        if "operations" in applies_to:
            allowed_operations = set(applies_to["operations"])
            for layer_claim in profile.get("layers") or []:
                if layer_claim.get("layer") not in entry_layers:
                    continue
                for operation_claim in layer_claim.get("operations") or []:
                    if (
                        operation_claim.get("applicable", False)
                        and operation_claim.get("operation") in allowed_operations
                    ):
                        return True
            return False

        return bool(entry_layers & layers)

    raise AssertionError(f"unrecognized applies_to shape: {applies_to!r}")


def _operations_in_scope(profile: dict[str, Any], *, mandatory_only: bool) -> list[dict[str, Any]]:
    """Every `{layer, operation, use_case_refs}` triple for an operation
    claim with `applicable: true` and, when `mandatory_only` is `True`,
    also `mandatory: true`.

    Order follows the profile's own `layers`/`operations` order (not
    sorted here -- callers that need a stable/sorted view sort separately,
    e.g. `per_layer_operations`).
    """
    result: list[dict[str, Any]] = []
    for layer_claim in profile.get("layers") or []:
        layer = layer_claim.get("layer")
        for operation_claim in layer_claim.get("operations") or []:
            if not operation_claim.get("applicable", False):
                continue
            if mandatory_only and not operation_claim.get("mandatory", False):
                continue
            result.append(
                {
                    "layer": layer,
                    "operation": operation_claim.get("operation"),
                    "use_case_refs": list(operation_claim.get("use_case_refs") or []),
                }
            )
    return result


def _gate_scope_basis(gate_id: str, matrix: Mapping[str, Any]) -> str:
    """Look up one gate's `scope_basis` (`"mandatory"` or `"applicable"`)
    from `matrix["gate_applicability"]` (Decision #4) -- no hardcoded
    gate-id sets in this module.
    """
    for entry in matrix["gate_applicability"]:
        if entry["gate_id"] == gate_id:
            return entry["scope_basis"]
    raise KeyError(f"no gate_applicability entry for gate_id {gate_id!r}")


def resolve_scope(
    profile: dict[str, Any],
    *,
    matrix: Mapping[str, Any] | None = None,
    gates_catalog: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure, deterministic: resolve `profile`'s assessment scope against the
    loaded `applicability-matrix.yaml`/`gates.yaml` catalogs.

    `matrix`/`gates_catalog` are a test seam (same convention as
    `applicability.py`): when omitted, the real committed catalogs are
    loaded via `catalog_loader`.
    """
    if matrix is None:
        matrix = catalog_loader.load_applicability_matrix()
    if gates_catalog is None:
        gates_catalog = catalog_loader.load_gates()

    layers = claimed_layers(profile)
    has_ai_assisted_path = _has_ai_assisted_path(profile)

    applicable_criteria = sorted(
        entry["criterion_id"]
        for entry in matrix["criterion_applicability"]
        if _criterion_applies(
            entry["applies_to"],
            profile=profile,
            layers=layers,
            has_ai_assisted_path=has_ai_assisted_path,
        )
    )

    mandatory_operations = _operations_in_scope(profile, mandatory_only=True)
    applicable_operations = _operations_in_scope(profile, mandatory_only=False)

    per_layer_operations: dict[str, list[str]] = {}
    for entry in applicable_operations:
        per_layer_operations.setdefault(entry["layer"], []).append(entry["operation"])
    per_layer_operations = {
        layer: sorted(operations) for layer, operations in sorted(per_layer_operations.items())
    }

    applicable_gates: list[dict[str, Any]] = []
    for gate in gates_catalog["gates"]:
        gate_id = gate["id"]
        scope_basis = _gate_scope_basis(gate_id, matrix)
        operations_in_scope = (
            mandatory_operations if scope_basis == "mandatory" else applicable_operations
        )
        if not operations_in_scope:
            continue
        applicable_gates.append(
            {
                "gate_id": gate_id,
                "criteria_links": list(gate.get("criteria_links", [])),
                "scope_basis": scope_basis,
                # Each gate record gets its own copy so future consumers can mutate one
                # gate's list without silently aliasing every other gate sharing this
                # `scope_basis`.
                "operations_in_scope": list(operations_in_scope),
            }
        )

    return {
        "layers_in_scope": sorted(layers),
        "per_layer_operations": per_layer_operations,
        "applicable_criteria": applicable_criteria,
        "applicable_gates": applicable_gates,
    }
