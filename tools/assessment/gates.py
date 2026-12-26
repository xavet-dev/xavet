"""G0-G5 gate catalog, two-stage evaluator, declared-G0 precheck (Task 11), executed-G0
observation (M3A-2b).

Per Decision #4, `catalog/gates.yaml` stores each gate's *complete* structured effect
(`on_trigger`/`on_pass`: `primary_claim_effect`, an optional `decision_state_cap`, and G4's literal
`dependent_tests: {status: Blocked}`). This module never recomputes or guesses an effect -- it is
always looked up from the catalog via `catalog_loader.gate_by_id`.

Evaluation is two-stage:

- A pure `GateDecision` (this module's dataclass) carries the factual outcome of evaluating one
  gate -- no `performed_by`, `timestamp`, or `evidence_refs`. Three constructors produce one:

  - `evaluate_g0_declared(profile)` (Decision #5): a **declared-path precheck**. It inspects the
    SUT Profile's *declared* paths only -- every `applicable: true, mandatory: true` operation
    claim must have at least one `mandatory-no-llm` path. `determination_basis` is always
    `"declared"`. This is never a final G0 verdict: a final G0 requires an operator-executed trial
    with generative-model/agent services unavailable (`determination_basis: "executed"`), which is
    `evaluate_g0_executed`'s territory, not this one's.
  - `evaluate_gate(gate_id, *, triggered, affected_scope, reason, dependent_test_refs=None)`
    (Decision #6), for G1-G5: the caller states the observed factual basis (what was checked, and
    whether it triggered); only the resulting *effect* is looked up from `gates.yaml`, never
    supplied by the caller. `determination_basis` is always `"executed"`. It refuses G0, which has
    its own two entry points for the reason Decision #5 states.
  - `evaluate_g0_executed(*, triggered, affected_scope, reason, dependent_test_refs=None)`
    (M3A-2b): the **executed** G0 observation -- an operator followed the frozen no-LLM procedure
    and observed whether every applicable mandatory operation has an operator-invocable path. It
    takes the same explicit caller-supplied factual basis `evaluate_gate` takes, shares its
    argument validation and its catalog lookup (so the two cannot drift), and produces
    `determination_basis: "executed"`.

- `to_observation(decision, *, performed_by, timestamp, evidence_refs, review=None)` attaches
  attribution to a `GateDecision`, producing a record that validates against
  `gate-observation.schema.json`. `affected_scope`, `reason`, and non-empty `evidence_refs` are
  required on every observation regardless of `triggered` -- a passed gate must prove what scope
  was checked and on what basis, not just a rejected one (Decision #4). Both `evidence_refs` and
  `decision.affected_scope` are checked for non-emptiness here and raise `GateEvaluationError` if
  either is empty -- `evaluate_g0_declared` can legitimately produce a `GateDecision` with an empty
  `affected_scope` (nothing was checked), and `to_observation` is where that can never silently
  become a schema-invalid record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence, cast

from tools.assessment import catalog_loader

MANDATORY_NO_LLM = "mandatory-no-llm"


class GateEvaluationError(ValueError):
    """Raised for a gate-evaluation validation failure: an unrecognized `gate_id`, a missing
    `reason`, an empty `affected_scope` (or an `affected_scope` entry with no non-empty
    `use_case_id`), a missing `dependent_test_refs`/`evidence_refs` where one is required, or a
    `dependent_test_refs` entry that is empty or whitespace-only."""


def _gate_by_id_or_raise(gate_id: str) -> dict[str, Any]:
    """Look up `gate_id` in `gates.yaml`, raising `GateEvaluationError` (not `catalog_loader
    .gate_by_id`'s raw `KeyError`) for an unrecognized id -- consistent with this module's other
    validation failures (missing `reason`, empty `affected_scope`, `gate_id == "G0"` passed to
    `evaluate_gate`), all of which are `GateEvaluationError`."""
    try:
        return catalog_loader.gate_by_id(gate_id)
    except KeyError as exc:
        raise GateEvaluationError(f"unknown gate id: {gate_id!r}") from exc


@dataclass(frozen=True)
class GateDecision:
    """A pure gate decision: the factual outcome of evaluating one gate, with no attribution
    attached. `affected_scope` is a list of `{use_case_id, layer?, operation?}` triples (Decision
    #1) -- `use_case_id` is always populated, since `gate-observation.schema.json`'s scope entries
    require it."""

    gate_id: str
    triggered: bool
    determination_basis: str
    affected_scope: list[dict[str, str]]
    primary_claim_effect: str
    reason: str
    decision_state_cap: str | None = None
    dependent_tests: dict[str, Any] | None = None


def _mandatory_applicable_claims(profile: dict[str, Any]):
    """Yield `(layer, operation_claim)` for every `applicable: true, mandatory: true` operation
    claim in `profile` -- the population G0 checks. Mirrors `applicability.py`'s and
    `gates.evaluate_g0_declared`'s shared rule: `applicable: false` operations are excluded
    entirely (tested in both modules)."""
    for layer_claim in profile.get("layers") or []:
        layer = layer_claim.get("layer")
        for operation_claim in layer_claim.get("operations") or []:
            if not operation_claim.get("applicable", False):
                continue
            if not operation_claim.get("mandatory", False):
                continue
            yield layer, operation_claim


def _claim_scope_entries(layer: str, operation_claim: dict[str, Any]) -> list[dict[str, str]]:
    """Build one `{use_case_id, layer, operation}` scope entry per `use_case_ref` on
    `operation_claim` (Decision #1: one operation claim can carry multiple parallel use cases, so
    it can contribute multiple scope entries)."""
    operation = cast(str, operation_claim.get("operation"))  # required by the profile schema
    use_case_refs = operation_claim.get("use_case_refs") or []
    return [
        {"use_case_id": use_case_ref, "layer": layer, "operation": operation}
        for use_case_ref in use_case_refs
    ]


def evaluate_g0_declared(profile: dict[str, Any]) -> GateDecision:
    """Declared-path precheck for G0 (Decision #5): every `applicable: true, mandatory: true`
    operation claim in `profile` must have at least one `mandatory-no-llm` path.
    `determination_basis` is always `"declared"`.

    When at least one claim is offending, `triggered` is `True`, the looked-up `on_trigger` effect
    applies, and `affected_scope` is built from the offending claims only (the scope the rejection
    actually applies to). When no claim is offending, `triggered` is `False`, the looked-up
    `on_pass` effect applies, and `affected_scope` is built from every *checked* claim instead --
    a passed gate must still prove what scope was verified (Decision #4), not just a rejected one.
    `reason` is derived deterministically from the offending (or checked) claims in both cases --
    the caller never supplies one (unlike `evaluate_gate`, this is Part A's only gate evaluated
    from declared data rather than an explicit caller-observed fact)."""
    checked_scope: list[dict[str, str]] = []
    offending_scope: list[dict[str, str]] = []
    offending_claims: list[str] = []

    for layer, operation_claim in _mandatory_applicable_claims(profile):
        operation = operation_claim.get("operation")
        scope_entries = _claim_scope_entries(layer, operation_claim)
        checked_scope.extend(scope_entries)

        paths = operation_claim.get("paths") or []
        has_no_llm_path = any(path.get("path_class") == MANDATORY_NO_LLM for path in paths)
        if not has_no_llm_path:
            offending_scope.extend(scope_entries)
            offending_claims.append(f"{layer}/{operation}")

    gate_def = _gate_by_id_or_raise("G0")
    triggered = bool(offending_claims)

    if triggered:
        effect = gate_def["on_trigger"]
        affected_scope = offending_scope
        reason = "No mandatory-no-llm path declared for: " + ", ".join(offending_claims) + "."
    else:
        effect = gate_def["on_pass"]
        affected_scope = checked_scope
        reason = (
            "Every applicable mandatory operation claim has at least one mandatory-no-llm path."
        )

    return GateDecision(
        gate_id="G0",
        triggered=triggered,
        determination_basis="declared",
        affected_scope=affected_scope,
        primary_claim_effect=effect["primary_claim_effect"],
        reason=reason,
        decision_state_cap=effect.get("decision_state_cap"),
        dependent_tests=None,
    )


def evaluate_gate(
    gate_id: str,
    *,
    triggered: bool,
    affected_scope: Sequence[Mapping[str, Any]],
    reason: str,
    dependent_test_refs: Sequence[str] | None = None,
) -> GateDecision:
    """Evaluate one of G1-G5 from an explicit, caller-supplied factual basis (Decision #6): the
    caller states what was observed (`triggered`, `affected_scope`, `reason`, and -- only when this
    gate's `on_trigger` effect includes `dependent_tests` (G4) and `triggered` is `True` --
    `dependent_test_refs`); only the resulting *effect* (`primary_claim_effect`,
    `decision_state_cap`, `dependent_tests.status`) is looked up from `gates.yaml`, never supplied
    by the caller. `determination_basis` is always `"executed"` -- this function is never used for
    a declared-path precheck, that is `evaluate_g0_declared`'s sole territory, restricted to G0.

    Raises `GateEvaluationError` if `gate_id` is `"G0"`, `reason` is empty, `affected_scope` is
    empty or contains an entry with no non-empty `use_case_id` (`gate-observation.schema.json`'s
    `scope_entry` requires it -- this is checked here, at the point the caller's raw input is
    given, rather than deferred to `to_observation`), or this gate's triggered effect requires
    `dependent_test_refs` but none were given, or any given `dependent_test_refs` entry is empty
    or whitespace-only.
    """
    if gate_id == "G0":
        raise GateEvaluationError(
            "evaluate_gate does not evaluate G0 -- G0 has its own two entry points "
            "(Decision #5): use evaluate_g0_declared for the declared-path precheck "
            "(determination_basis 'declared') or evaluate_g0_executed for the operator-executed "
            "observation (determination_basis 'executed')"
        )
    return _executed_decision(
        gate_id,
        triggered=triggered,
        affected_scope=affected_scope,
        reason=reason,
        dependent_test_refs=dependent_test_refs,
    )


def evaluate_g0_executed(
    *,
    triggered: bool,
    affected_scope: Sequence[Mapping[str, Any]],
    reason: str,
    dependent_test_refs: Sequence[str] | None = None,
) -> GateDecision:
    """Evaluate G0 from an explicit, caller-supplied factual basis observed in an
    operator-executed trial: the operator ran the frozen procedure with generative-model/agent
    services unavailable and observed whether every applicable mandatory operation has an
    operator-invocable path. As with `evaluate_gate`, the caller states what was observed
    (`triggered`, `affected_scope`, `reason`) and only the resulting *effect* is looked up from
    `gates.yaml` (Decision #4/#6), never supplied. `determination_basis` is always `"executed"`.

    **Why this is a separate function and not a relaxed `gate_id == "G0"` guard in
    `evaluate_gate`:** the declared/executed split for G0 is a stated decision (Decision #5) --
    `evaluate_g0_declared` inspects the SUT Profile's *declared* paths and can never be a final G0
    verdict, while an executed G0 rests on an observed trial. That split's visibility in the code
    is the point of it. A function named for the executed basis keeps it visible at every call
    site; deleting `evaluate_gate`'s guard would erase it and let a caller reach an executed G0 by
    passing a string, without ever confronting which basis they hold.

    Validation and catalog lookup are shared with `evaluate_gate` (`_executed_decision`) rather
    than duplicated, so the two cannot drift on what an empty `reason`, an empty `affected_scope`,
    or a scope entry with no `use_case_id` means. Raises `GateEvaluationError` for each of those,
    and for the `dependent_test_refs` failures `evaluate_gate` raises. G0's `on_trigger` effect
    carries no `dependent_tests`, so `dependent_test_refs` is never consulted and
    `dependent_tests` on the returned decision is always `None` -- exactly as it is for G1, G2, G3
    and G5 in `evaluate_gate`, whose effects carry none either. The parameter exists because the
    factual basis is shared whole rather than pruned per gate, which is what keeps the two
    constructors one signature.
    """
    return _executed_decision(
        "G0",
        triggered=triggered,
        affected_scope=affected_scope,
        reason=reason,
        dependent_test_refs=dependent_test_refs,
    )


def _executed_decision(
    gate_id: str,
    *,
    triggered: bool,
    affected_scope: Sequence[Mapping[str, Any]],
    reason: str,
    dependent_test_refs: Sequence[str] | None,
) -> GateDecision:
    """The shared body of `evaluate_gate` (G1-G5) and `evaluate_g0_executed` (G0): validate the
    caller-supplied factual basis, look up this gate's triggered/passed effect from `gates.yaml`,
    and build the `GateDecision`. Extracted rather than duplicated so the two executed-basis
    constructors cannot drift on what an empty `reason` or a scope entry with no `use_case_id`
    means -- the G0 guard is the *only* difference between them, and it lives in `evaluate_gate`
    where Decision #5 makes it visible."""
    if not reason or not reason.strip():
        raise GateEvaluationError(f"{gate_id}: reason is required")
    if not affected_scope:
        raise GateEvaluationError(f"{gate_id}: affected_scope must be non-empty")
    for index, entry in enumerate(affected_scope):
        use_case_id = entry.get("use_case_id") if isinstance(entry, dict) else None
        if not use_case_id or not str(use_case_id).strip():
            raise GateEvaluationError(
                f"{gate_id}: affected_scope[{index}] must have a non-empty use_case_id -- "
                "gate-observation.schema.json's scope_entry requires it"
            )

    gate_def = _gate_by_id_or_raise(gate_id)
    effect = gate_def["on_trigger"] if triggered else gate_def["on_pass"]

    dependent_tests: dict[str, Any] | None = None
    if triggered and "dependent_tests" in effect:
        if not dependent_test_refs:
            raise GateEvaluationError(
                f"{gate_id}: dependent_test_refs is required when triggered -- this gate's "
                "on_trigger effect includes dependent_tests"
            )
        if any(not ref or not ref.strip() for ref in dependent_test_refs):
            raise GateEvaluationError(
                f"{gate_id}: dependent_test_refs must not contain empty or whitespace-only refs"
            )
        dependent_tests = {
            "refs": list(dependent_test_refs),
            "status": effect["dependent_tests"]["status"],
        }

    return GateDecision(
        gate_id=gate_id,
        triggered=triggered,
        determination_basis="executed",
        affected_scope=[dict(scope) for scope in affected_scope],
        primary_claim_effect=effect["primary_claim_effect"],
        reason=reason,
        decision_state_cap=effect.get("decision_state_cap"),
        dependent_tests=dependent_tests,
    )


def to_observation(
    decision: GateDecision,
    *,
    performed_by: str,
    timestamp: str,
    evidence_refs: list[str],
    review: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach attribution (`performed_by`, `timestamp`, `evidence_refs`, optional `review`) to a
    pure `GateDecision`, producing a record that validates against `gate-observation.schema.json`.

    `evidence_refs` must be non-empty regardless of `triggered` -- a passed gate must prove what
    scope was checked and on what basis, not just a rejected one (Decision #4); raises
    `GateEvaluationError` if empty. `decision.affected_scope` is checked for the same reason:
    `evaluate_g0_declared` can legitimately produce a pure `GateDecision` with an empty
    `affected_scope` (e.g. a profile with no `applicable: true, mandatory: true` operation claims
    at all -- nothing was checked, so there is nothing to name), but `gate-observation.schema.json`
    requires `affected_scope` to be non-empty on every attributed record; raising here -- rather
    than letting `to_observation` silently emit a schema-invalid record -- is what actually
    enforces that invariant (Decision #4) at the one place attribution is attached.
    """
    if not evidence_refs:
        raise GateEvaluationError("evidence_refs must be non-empty")
    if not decision.affected_scope:
        raise GateEvaluationError(
            "affected_scope must be non-empty -- gate-observation.schema.json requires it "
            "regardless of triggered; this decision checked no scope (e.g. no applicable/"
            "mandatory claims), so it cannot be turned into an attributed observation"
        )

    record: dict[str, Any] = {
        "gate_id": decision.gate_id,
        "triggered": decision.triggered,
        "determination_basis": decision.determination_basis,
        "affected_scope": [dict(scope) for scope in decision.affected_scope],
        "primary_claim_effect": decision.primary_claim_effect,
        "reason": decision.reason,
        "evidence_refs": list(evidence_refs),
        "performed_by": performed_by,
        "timestamp": timestamp,
    }
    if decision.decision_state_cap is not None:
        record["decision_state_cap"] = decision.decision_state_cap
    if decision.dependent_tests is not None:
        record["dependent_tests"] = dict(decision.dependent_tests)
    if review is not None:
        record["review"] = dict(review)
    return record
