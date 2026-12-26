"""Tests for reference/epb/canonical/behavior.yaml +
reference/epb/canonical/behavior_semantics.yaml and tools/harness/behavior.py
(the behavior state machine and its execution semantics).

Covers:
* both canonical YAML files validate against their Task-3 schemas;
* states are exactly the v1 BrkActrMod1 subset {Reld, DurgApply, Appld,
  DurgRels} (BrkgCtrlDyn deferred to v2);
* every transition declares a non-empty trigger and guard;
* the guard-priority table is present, has exactly 3 entries in the
  fault > auto-apply > manual-request order, and passes the totality check;
* no unreachable/dead states on the real, committed behavior.yaml;
* Resolution 1: the new 3-position EpbSwitchPos guards (ApplyPull /
  ReleasePush / Neutral), and that a started transient's own completion
  guard never references EpbSwitchPos;
* Resolution 2: fault is not modeled as a transition/category any more, and
  the fault-freeze invariant (every transition's guard requires
  EpbActrDiagRaw == Nominal) holds -- plus semantic, behavior-level tests of
  freeze-from-every-state and resume-from-frozen-state, exercised directly
  against the guard strings and the tick-model/fault_recovery documentation;
* Resolution 3: the narrowed auto-apply guard (VehHldSt == VehHldByEsc
  only; VehHldByEpb is never a trigger anywhere);
* Resolution 5: the corrected transient tick semantics (entry = tick 1,
  ticks 1-3 report the transient, completion at the start of tick 4);
* a seeded unreachable-state negative fixture is detected;
* a seeded guard-gap negative fixture (missing OperMod literal, and
  separately a category missing from guard_priority) is detected;
* a seeded fault-freeze-violation negative fixture (a transition missing
  the required EpbActrDiagRaw == Nominal clause, and a re-introduced
  fault-category transition) is detected;
* transient-state completion (duration) is declared for both DurgApply and
  DurgRels.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.harness import behavior, schema

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
BEHAVIOR_PATH = REFERENCE_PATH / "canonical" / "behavior.yaml"
SEMANTICS_PATH = REFERENCE_PATH / "canonical" / "behavior_semantics.yaml"

V1_STATES = {"Reld", "DurgApply", "Appld", "DurgRels"}


def _load_behavior() -> dict:
    with BEHAVIOR_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_semantics() -> dict:
    with SEMANTICS_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def behavior_doc() -> dict:
    return _load_behavior()


@pytest.fixture(scope="module")
def semantics_doc() -> dict:
    return _load_semantics()


def _transitions_by_id(behavior_doc: dict) -> dict:
    return {t["id"]: t for t in behavior_doc["transitions"]}


# --------------------------------------------------------------------------
# Schema validation of the real, authored files
# --------------------------------------------------------------------------


def test_behavior_yaml_exists():
    assert BEHAVIOR_PATH.is_file(), f"missing {BEHAVIOR_PATH}"


def test_behavior_semantics_yaml_exists():
    assert SEMANTICS_PATH.is_file(), f"missing {SEMANTICS_PATH}"


def test_behavior_yaml_validates_against_schema():
    result = schema.validate_yaml_file(BEHAVIOR_PATH, "behavior", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_behavior_semantics_yaml_validates_against_schema():
    result = schema.validate_yaml_file(SEMANTICS_PATH, "behavior_semantics", REFERENCE_PATH)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# States: exactly the v1 BrkActrMod1 subset
# --------------------------------------------------------------------------


def test_states_are_exactly_the_v1_subset(behavior_doc):
    assert set(behavior_doc["states"]) == V1_STATES


def test_brkg_ctrl_dyn_is_not_used_in_v1(behavior_doc):
    # BrkgCtrlDyn is a valid BrkActrMod1 literal structurally, but deferred
    # to v2 per the plan's Solution Overview -- it must not appear as a used
    # state, nor as a `from`/`to` on any transition.
    assert "BrkgCtrlDyn" not in behavior_doc["states"]
    for t in behavior_doc["transitions"]:
        assert t["from"] != "BrkgCtrlDyn"
        assert t["to"] != "BrkgCtrlDyn"


def test_initial_state_is_reld(behavior_doc):
    assert behavior_doc["initial_state"] == "Reld"


# --------------------------------------------------------------------------
# Every transition has both a trigger and a guard
# --------------------------------------------------------------------------


def test_every_transition_has_trigger_and_guard(behavior_doc):
    for t in behavior_doc["transitions"]:
        assert t.get("trigger", "").strip(), f"{t.get('id')}: missing/empty trigger"
        assert t.get("guard", "").strip(), f"{t.get('id')}: missing/empty guard"


def test_every_transition_has_a_known_category(behavior_doc):
    for t in behavior_doc["transitions"]:
        assert t.get("category") in behavior.KNOWN_CATEGORIES, (
            f"{t.get('id')}: category {t.get('category')!r} not in {behavior.KNOWN_CATEGORIES}"
        )


def test_transition_ids_are_unique(behavior_doc):
    ids = [t["id"] for t in behavior_doc["transitions"]]
    assert len(ids) == len(set(ids)), f"duplicate transition ids: {ids}"


# --------------------------------------------------------------------------
# Guard priority table
# --------------------------------------------------------------------------


def test_guard_priority_is_exactly_three_entries_in_fault_auto_manual_order(semantics_doc):
    assert semantics_doc["guard_priority"] == ["fault", "auto-apply", "manual-request"]


def test_real_files_pass_totality_check(behavior_doc, semantics_doc):
    findings = behavior.check_guard_totality(behavior_doc, semantics_doc)
    assert findings == [], [str(f) for f in findings]


def test_real_files_analyze_cleanly():
    result = behavior.analyze(reference_path=REFERENCE_PATH)
    assert result.ok, [str(f) for f in result.findings]


# --------------------------------------------------------------------------
# Reachability: positive test on the real behavior.yaml
# --------------------------------------------------------------------------


def test_no_unreachable_states_in_real_behavior_yaml(behavior_doc):
    findings = behavior.check_reachability(behavior_doc)
    assert findings == [], [str(f) for f in findings]


def test_every_state_has_at_least_one_outgoing_transition(behavior_doc):
    # No dead-ended state (none are intentionally terminal in v1 -- it's a
    # manual/auto-apply cycle with fault expressed as a cross-cutting
    # inhibitor rather than a distinct terminal/self-loop state).
    sources = {t["from"] for t in behavior_doc["transitions"]}
    for s in behavior_doc["states"]:
        assert s in sources, f"state {s!r} has no outgoing transition (dead end)"


# --------------------------------------------------------------------------
# Determinism: no state has two same-category outgoing transitions
# --------------------------------------------------------------------------


def test_no_determinism_conflicts_in_real_behavior_yaml(behavior_doc):
    findings = behavior.check_determinism(behavior_doc)
    assert findings == []


# --------------------------------------------------------------------------
# Transient-state completion defined for both DurgApply and DurgRels
# --------------------------------------------------------------------------


def test_transient_completion_defined_for_durg_apply_and_durg_rels(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    assert set(by_state) == {"DurgApply", "DurgRels"}
    for state, ts in by_state.items():
        completion = ts["completion"]
        assert completion["type"] in ("duration", "condition")
        if completion["type"] == "duration":
            assert isinstance(completion.get("ticks"), int) and completion["ticks"] >= 1, (
                f"{state}: duration completion needs a positive tick count"
            )


# --------------------------------------------------------------------------
# Resolution 5: tick semantics (entry = 1, ticks 1-3 transient, tick 4 =
# target) are documented precisely, and the abstraction is disclaimed.
# --------------------------------------------------------------------------


def test_transient_duration_is_three_ticks_for_both_states(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    assert by_state["DurgApply"]["completion"]["ticks"] == 3
    assert by_state["DurgRels"]["completion"]["ticks"] == 3


def test_tick_semantics_document_entry_equals_tick_one_not_zero(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    for state, ts in by_state.items():
        desc = ts["description"]
        assert "ticks_in_state is set to 1" in desc or "ticks_in_state=1" in desc, (
            f"{state}: transient_states description must state entry sets "
            f"ticks_in_state to 1 (not 0), per Resolution 5"
        )
        assert "not 0" in desc or "NOT 0" in desc, (
            f"{state}: transient_states description must explicitly rule "
            f"out the old off-by-one (entry = 0) semantics"
        )


def test_tick_semantics_document_completion_at_tick_four(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    for state, ts in by_state.items():
        assert "tick 4" in ts["description"], (
            f"{state}: transient_states description must state completion "
            f"happens at the start of tick 4"
        )


def test_thirty_ms_abstraction_is_disclaimed(semantics_doc):
    # Resolution 5: 3 ticks x 10ms = 30ms must be documented as a
    # deliberately abstracted oracle value, NOT a real actuator travel time.
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    apply_desc = by_state["DurgApply"]["description"]
    assert "30ms" in apply_desc
    assert "abstract" in apply_desc.lower()
    assert "NOT a claim" in apply_desc or "not a claim" in apply_desc.lower()


def test_fault_freezes_ticks_in_state_per_transient_description(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    for state, ts in by_state.items():
        desc = ts["description"]
        assert "FREEZES ticks_in_state" in desc or "freezes ticks_in_state" in desc.lower(), (
            f"{state}: must document that fault freezes (not resets) ticks_in_state"
        )
        assert "does not reset to 1" in desc, (
            f"{state}: must explicitly rule out resetting ticks_in_state to 1 on fault"
        )


# --------------------------------------------------------------------------
# Resolution 1: button semantics (EpbSwitchPos, 3 positions)
# --------------------------------------------------------------------------


def test_manual_guards_use_epb_switch_pos_not_epb_switch_raw(behavior_doc):
    manual_transitions = [
        t for t in behavior_doc["transitions"] if t.get("category") == "manual-request"
    ]
    assert manual_transitions
    for t in manual_transitions:
        assert "EpbSwitchPos" in t["guard"]
        assert "EpbSwitchRaw" not in t["guard"]
        assert "EpbBtnCtrlSt" not in t["guard"]
        assert "EpbDrvrActvnIndcn" not in t["guard"]


def test_manual_apply_trigger_is_apply_pull(behavior_doc):
    t = _transitions_by_id(behavior_doc)["manual_apply"]
    assert t["from"] == "Reld"
    assert t["to"] == "DurgApply"
    assert "EpbSwitchPos == ApplyPull" in t["guard"]
    assert "Pressed" not in t["guard"]
    assert "Released" not in t["guard"]


def test_manual_release_trigger_is_release_push(behavior_doc):
    t = _transitions_by_id(behavior_doc)["manual_release"]
    assert t["from"] == "Appld"
    assert t["to"] == "DurgRels"
    assert "EpbSwitchPos == ReleasePush" in t["guard"]
    assert "EpbActvn == On" in t["guard"]
    assert "EpbActrDiagRaw == Nominal" in t["guard"]
    assert "Pressed" not in t["guard"]
    assert "Released" not in t["guard"]


def test_no_level_based_switch_literals_survive_anywhere(behavior_doc):
    # The old 2-position {Released, Pressed} level-check must be fully gone.
    for t in behavior_doc["transitions"]:
        assert "EpbSwitchRaw" not in t["guard"], t["id"]
        assert "Released" not in t["guard"], t["id"]
        assert "Pressed" not in t["guard"], t["id"]


def test_started_transient_completion_never_references_switch_position(behavior_doc):
    # Resolution 1: once DurgApply/DurgRels has started, EpbSwitchPos must
    # NOT gate that transient's own completion -- only tick count does.
    by_id = _transitions_by_id(behavior_doc)
    for tid in ("apply_transient_complete", "release_transient_complete"):
        assert "EpbSwitchPos" not in by_id[tid]["guard"], (
            f"{tid}: completion guard must not reference EpbSwitchPos"
        )


# --------------------------------------------------------------------------
# Resolution 3: narrowed auto-apply guard
# --------------------------------------------------------------------------


def test_auto_apply_guard_is_the_narrowed_esc_handoff_condition(behavior_doc):
    t = _transitions_by_id(behavior_doc)["auto_apply"]
    guard = t["guard"]
    assert "EpbSwitchPos == Neutral" in guard
    assert "EpbActvn == On" in guard
    assert "EpbActrDiagRaw == Nominal" in guard
    assert "VehHldSt == VehHldByEsc" in guard
    assert "ignition-off-eligible" in guard
    # The old catch-all guard, and the never-a-trigger EPB-owned-hold value,
    # must both be fully gone.
    assert "!= NoVehHld" not in guard
    assert "VehHldByEpb" not in guard


def test_veh_hld_by_epb_never_used_as_a_trigger_anywhere(behavior_doc):
    # Resolution 3: VehHldSt == VehHldByEpb must NEVER be used as a trigger
    # condition anywhere in behavior.yaml (it would be circular -- EPB
    # cannot trigger off a hold it already owns).
    for t in behavior_doc["transitions"]:
        assert "VehHldByEpb" not in t["guard"], (
            f"{t['id']}: VehHldByEpb must never appear in a guard"
        )


def test_veh_mtn_st_still_absent(behavior_doc):
    for t in behavior_doc["transitions"]:
        assert "VehMtnSt" not in t["guard"]


# --------------------------------------------------------------------------
# Resolution 2: fault is not a transition/category; freeze invariant holds
# --------------------------------------------------------------------------


def test_no_fault_category_transitions_exist(behavior_doc):
    fault_transitions = [t for t in behavior_doc["transitions"] if t.get("category") == "fault"]
    assert fault_transitions == [], (
        "Resolution 2 retires 'fault' as a transition-edge category -- "
        f"found: {[t['id'] for t in fault_transitions]}"
    )


def test_fault_guard_uses_epb_actr_diag_raw_not_epb_actr_flt_st(behavior_doc):
    # Plan Technical Details: the fault inhibitor must be driven by a
    # required INPUT (the authored EpbActrDiagRaw), never by EpbActrFltSt,
    # which is a provided/output port (the observable result, never a guard
    # input).
    for t in behavior_doc["transitions"]:
        assert "EpbActrDiagRaw" in t["guard"], t["id"]
        assert "EpbActrFltSt" not in t["guard"], t["id"]


def test_every_transition_requires_the_fault_inhibitor_clause(behavior_doc):
    for t in behavior_doc["transitions"]:
        assert behavior.REQUIRED_FAULT_INHIBITOR_CLAUSE in t["guard"], (
            f"{t['id']}: guard must contain {behavior.REQUIRED_FAULT_INHIBITOR_CLAUSE!r}"
        )


def test_fault_freeze_invariant_check_passes_on_real_files(behavior_doc):
    findings = behavior.check_fault_freeze_invariant(behavior_doc)
    assert findings == [], [str(f) for f in findings]


def test_analyze_result_exposes_fault_freeze_field():
    result = behavior.analyze(reference_path=REFERENCE_PATH)
    assert result.fault_freeze == []
    assert hasattr(result, "fault_freeze")


# --- Freeze behavior, derived from the guard invariant: from every state,
# EpbActrDiagRaw == Fault makes every declared transition's guard false, so
# the tick model holds the current state and does not advance
# ticks_in_state. This is exercised here by evaluating each state's outgoing
# guards against a Fault input directly (the guards are pseudocode strings,
# so this substitutes the one relevant clause rather than invoking a full
# expression evaluator, consistent with this module's documented choice not
# to parse guard strings as a formal language).


def _guard_requires_nominal(guard: str) -> bool:
    return behavior.REQUIRED_FAULT_INHIBITOR_CLAUSE in guard


@pytest.mark.parametrize("state", sorted(V1_STATES))
def test_freeze_from_every_state_no_transition_guard_can_be_true_under_fault(behavior_doc, state):
    outgoing = [t for t in behavior_doc["transitions"] if t["from"] == state]
    assert outgoing, f"{state}: no outgoing transitions declared at all"
    for t in outgoing:
        assert _guard_requires_nominal(t["guard"]), (
            f"{state}: transition {t['id']!r} could fire under "
            f"EpbActrDiagRaw == Fault -- freeze invariant violated"
        )


def test_fault_recovery_documents_freeze_not_fail_lock(semantics_doc):
    fr = semantics_doc["fault_recovery"]
    assert fr["condition"].strip()
    condition = fr["condition"]
    assert "does NOT change" in condition or "does not change" in condition.lower()
    assert "does NOT advance" in condition or "not advance" in condition.lower()
    assert fr["outputs"]["EpbActrFltSt"] == "Flt"
    # Only EpbActrFltSt is a fixed fault-time override -- the other 3
    # provided ports are deliberately NOT hardcoded any more (Resolution 2:
    # they must continue reflecting the frozen state's own state_outputs
    # entry, not a fixed fail-locked-Appld set).
    assert set(fr["outputs"]) == {"EpbActrFltSt"}


def test_fault_recovery_policy_describes_freeze_and_resume(semantics_doc):
    policy = semantics_doc["fault_recovery"]["policy"]
    assert policy["on_fault"] == "freeze"
    assert policy["state_change"] == "none"
    assert policy["ticks_in_state_change"] == "none"
    assert policy["new_transitions_initiated"] == "none"
    assert policy["resume_on_clear"] == "from_frozen_state_and_tick_count"
    assert policy["resets_tick_counter_on_clear"] is False


def test_fault_recovery_target_state_does_not_reappear(semantics_doc):
    # `target_state` must be removed from `fault_recovery` entirely -- not set to `null`, which
    # would still preserve the obsolete "fail-locked to one common state"
    # concept structurally. This is a regression guard against this exact
    # class of leftover-field drift.
    fr = semantics_doc["fault_recovery"]
    assert "target_state" not in fr


def test_deprecated_fields_check_passes_on_real_semantics(semantics_doc):
    # The assertion above only proves the CURRENTLY-COMMITTED file lacks `target_state` -- it says
    # nothing about whether the check LOGIC would actually catch a reintroduction, and
    # behavior_semantics.schema.json's `fault_recovery` object deliberately
    # keeps `additionalProperties: true` (so schema validation alone would
    # silently accept a schema-valid PR that re-adds `target_state`; see
    # behavior_semantics.schema.json's `fault_recovery.description`). This
    # test exercises the actual mechanism (behavior.check_no_deprecated_fields)
    # against the real file; the seeded test immediately below proves that
    # mechanism actually flags a reintroduced `target_state`.
    findings = behavior.check_no_deprecated_fields(semantics_doc)
    assert findings == [], [str(f) for f in findings]


def test_seeded_reintroduced_target_state_is_detected_by_deprecated_fields_check(
    semantics_doc,
):
    # The stronger regression guard Correction 1 calls for: construct a
    # behavior_semantics.yaml-shaped dict with `target_state` re-added under
    # `fault_recovery` and confirm the harness-level check flags it. This is
    # deliberately independent of, and in addition to, the "real file
    # doesn't have it" assertion above -- it proves the CHECK ITSELF would
    # catch a reintroduction, not merely that today's file happens to lack
    # the field. (Schema validation alone would NOT catch this seeded fixture
    # -- `fault_recovery`'s `additionalProperties: true` lets an unknown key
    # through -- which is exactly why this dedicated check exists.)
    seeded = copy.deepcopy(semantics_doc)
    seeded["fault_recovery"]["target_state"] = "Appld"

    schema_result = schema.validate_data(
        seeded, "behavior_semantics", REFERENCE_PATH, source_label="seeded"
    )
    assert schema_result.ok, (
        "sanity: the schema's additionalProperties:true on fault_recovery "
        "means a reintroduced target_state is schema-valid -- if this ever "
        "fails, the schema itself started rejecting it and this harness "
        "check may have become redundant (still fine to keep, but worth "
        f"noting): {schema_result.format_report()}"
    )

    findings = behavior.check_no_deprecated_fields(seeded)
    assert any("target_state" in str(f) for f in findings), [str(f) for f in findings]


def test_deprecated_fields_check_still_passes_when_nothing_is_seeded(semantics_doc):
    # Sanity: the seeded-fixture test above isn't a false-positive generator.
    findings = behavior.check_no_deprecated_fields(semantics_doc)
    assert findings == []


def test_analyze_result_exposes_deprecated_fields_field():
    result = behavior.analyze(reference_path=REFERENCE_PATH)
    assert result.deprecated_fields == []
    assert hasattr(result, "deprecated_fields")


def test_state_outputs_description_specifies_fault_output_override_merge(semantics_doc):
    desc = semantics_doc["state_outputs"]["description"]
    assert "EpbActrFltSt" in desc
    assert "Flt" in desc
    # Must specify the other 3 outputs are read UNCHANGED from the held
    # state's entry, not force to a fixed fail-locked set.
    assert "UNCHANGED" in desc or "unchanged" in desc.lower()


# --------------------------------------------------------------------------
# Correction 4: the rewritten tick-model prose states the precise,
# state-local ticks_in_state timer rule (increments on every nominal tick
# in-state, not just "at entry" and "at completion").
# --------------------------------------------------------------------------


def test_tick_model_description_states_per_tick_increment_rule(semantics_doc):
    desc = semantics_doc["tick_model"]["description"]
    assert "ticks_in_state < 3" in desc
    assert "increments by 1" in desc
    assert "EVERY SUBSEQUENT tick" in desc or "every subsequent tick" in desc.lower()
    # Must not read as if only entry/completion do anything.
    assert "does not increment" in desc.lower()


def test_transient_states_descriptions_state_per_tick_increment_rule(semantics_doc):
    by_state = {ts["state"]: ts for ts in semantics_doc["transient_states"]}
    for state, ts in by_state.items():
        desc = ts["description"]
        assert "ticks_in_state < 3" in desc, (
            f"{state}: description must state the < 3 increment condition"
        )
        assert "increments by 1" in desc, (
            f"{state}: description must state the +1 per-tick increment"
        )


# --------------------------------------------------------------------------
# Correction 2: `policy_elements` (behavior.yaml) -- the fault_freeze policy
# element, and id-uniqueness across states/transitions/policy_elements.
# --------------------------------------------------------------------------


def test_policy_elements_contains_exactly_fault_freeze(behavior_doc):
    policy_elements = behavior_doc.get("policy_elements")
    assert policy_elements is not None
    assert len(policy_elements) == 1
    fault_freeze = policy_elements[0]
    assert set(fault_freeze) == {
        "id",
        "kind",
        "condition",
        "applies_to",
        "semantics_ref",
    }
    assert fault_freeze["id"] == "fault_freeze"
    assert fault_freeze["kind"] == "cross-cutting-inhibitor"
    assert fault_freeze["condition"] == "EpbActrDiagRaw == Fault"
    assert fault_freeze["applies_to"] == "all_states"
    assert fault_freeze["semantics_ref"] == "fault_recovery"


def test_policy_elements_yaml_validates_against_schema():
    result = schema.validate_yaml_file(BEHAVIOR_PATH, "behavior", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_id_uniqueness_check_passes_on_real_behavior_yaml(behavior_doc):
    findings = behavior.check_id_uniqueness(behavior_doc)
    assert findings == [], [str(f) for f in findings]


def test_analyze_result_exposes_id_uniqueness_field():
    result = behavior.analyze(reference_path=REFERENCE_PATH)
    assert result.id_uniqueness == []
    assert hasattr(result, "id_uniqueness")


def test_seeded_duplicate_id_across_namespaces_is_detected(behavior_doc):
    # Inject a policy_elements entry that reuses an existing transition id
    # ("manual_apply") -- the id-uniqueness check must flag the collision
    # across the transitions/policy_elements namespaces. (A fuller
    # dangling-reference negative test, across contracts.yaml/
    # traceability.yaml once those reference policy elements, comes later in
    # the remediation sequence -- this is the basic, behavior.py-local
    # version.)
    seeded = copy.deepcopy(behavior_doc)
    seeded.setdefault("policy_elements", []).append(
        {
            "id": "manual_apply",
            "kind": "cross-cutting-inhibitor",
            "condition": "EpbActrDiagRaw == Fault",
            "applies_to": "all_states",
            "semantics_ref": "fault_recovery.policy",
        }
    )
    findings = behavior.check_id_uniqueness(seeded)
    assert any(
        "manual_apply" in str(f) and "transitions" in str(f) and "policy_elements" in str(f)
        for f in findings
    ), [str(f) for f in findings]


def test_seeded_duplicate_id_reusing_a_state_id_is_detected(behavior_doc):
    # Also cover a policy_elements id colliding with a *state* id (not just a
    # transition id) -- the check must treat all three namespaces
    # (states/transitions/policy_elements) as one combined id space.
    seeded = copy.deepcopy(behavior_doc)
    seeded.setdefault("policy_elements", []).append(
        {
            "id": "Reld",
            "kind": "cross-cutting-inhibitor",
            "condition": "EpbActrDiagRaw == Fault",
            "applies_to": "all_states",
            "semantics_ref": "fault_recovery.policy",
        }
    )
    findings = behavior.check_id_uniqueness(seeded)
    assert any(
        "Reld" in str(f) and "states" in str(f) and "policy_elements" in str(f) for f in findings
    ), [str(f) for f in findings]


def test_id_uniqueness_check_still_passes_when_nothing_is_seeded(behavior_doc):
    findings = behavior.check_id_uniqueness(behavior_doc)
    assert findings == []


def test_duplicate_transition_id_within_transitions_is_detected(behavior_doc):
    # A codex review pass flagged that check_id_uniqueness() might only
    # check collisions ACROSS the states/transitions/policy_elements
    # namespaces, never a duplicate id WITHIN transitions itself -- and
    # that neither behavior.schema.json (no uniqueItems on `transitions`)
    # nor any other check would catch it either. Verified: the check DOES
    # already catch this (occurrences[id] accumulates every occurrence
    # without deduplicating, so two same-list entries show up as e.g.
    # ["transitions", "transitions"], length > 1). This test pins that
    # down explicitly so a future refactor (e.g. someone "simplifying"
    # occurrences to a set per namespace) cannot silently reopen the gap.
    seeded = copy.deepcopy(behavior_doc)
    first_transition = copy.deepcopy(seeded["transitions"][0])
    duplicate_transition = copy.deepcopy(first_transition)
    duplicate_transition["id"] = first_transition["id"]  # deliberately reuse the id
    seeded["transitions"].append(duplicate_transition)

    findings = behavior.check_id_uniqueness(seeded)
    assert any(first_transition["id"] in str(f) and "transitions" in str(f) for f in findings), [
        str(f) for f in findings
    ]


# --------------------------------------------------------------------------
# OperMod classification (unchanged content; reconciled wording)
# --------------------------------------------------------------------------


def test_oper_mod_classifies_all_twelve_opermodst1_literals(semantics_doc):
    literals = semantics_doc["oper_mod"]["literals"]
    assert set(literals) == set(behavior.OPER_MOD_ST1_LITERALS)
    for lit, category in literals.items():
        assert category in ("ignition-off-eligible", "ignition-on", "other"), (
            f"{lit}: unexpected category {category!r}"
        )


def test_running_literals_are_not_ignition_off_eligible(semantics_doc):
    # REQ-EPB-004 wording: IgnOn/EngRunng/Crk/CrkPre must never be
    # classified as the auto-apply-eligible "ignition off" condition.
    literals = semantics_doc["oper_mod"]["literals"]
    for lit in ("IgnOn", "EngRunng", "Crk", "CrkPre"):
        assert literals[lit] != "ignition-off-eligible", lit


def test_ignition_off_eligible_literals_are_prep_idle_and_idle(semantics_doc):
    literals = semantics_doc["oper_mod"]["literals"]
    eligible = {lit for lit, cat in literals.items() if cat == "ignition-off-eligible"}
    assert eligible == {"PrepIdle", "Idle"}


def test_oper_mod_description_reconciles_with_req_epb_004_wording(semantics_doc):
    # Resolution 3's "additional corrections": the OperMod classification's
    # prose must reference the same ESC-to-EPB hold-handoff concept
    # REQ-EPB-004 was rewritten to describe (not the old, retired
    # "standstill" framing).
    desc = semantics_doc["oper_mod"]["description"]
    assert "REQ-EPB-004" in desc
    assert "standstill" not in desc.lower()


# --------------------------------------------------------------------------
# Seeded negative fixture: unreachable state is DETECTED
# --------------------------------------------------------------------------


def test_seeded_unreachable_state_is_detected(behavior_doc):
    seeded = copy.deepcopy(behavior_doc)
    # Add a 5th state with no incoming transition from the rest of the graph.
    seeded["states"].append("StrandedState")
    findings = behavior.check_reachability(seeded)
    assert any("StrandedState" in str(f) for f in findings), [str(f) for f in findings]


def test_reachability_check_still_passes_when_no_state_is_seeded_as_unreachable(behavior_doc):
    # Sanity: the seeded-fixture test above isn't a false positive generator
    # -- the unmodified doc must still be clean.
    findings = behavior.check_reachability(behavior_doc)
    assert findings == []


# --------------------------------------------------------------------------
# Seeded negative fixture: guard gap is DETECTED
# --------------------------------------------------------------------------


def test_seeded_guard_gap_missing_opermod_literal_is_detected(behavior_doc, semantics_doc):
    seeded_semantics = copy.deepcopy(semantics_doc)
    # Remove one literal's classification -- the auto-apply guard's truth
    # value becomes undefined for that OperMod input value.
    del seeded_semantics["oper_mod"]["literals"]["PrepIdle"]
    findings = behavior.check_guard_totality(behavior_doc, seeded_semantics)
    assert any("PrepIdle" in str(f) for f in findings), [str(f) for f in findings]


def test_seeded_guard_gap_missing_priority_category_is_detected(behavior_doc, semantics_doc):
    seeded_semantics = copy.deepcopy(semantics_doc)
    # Drop "auto-apply" from the priority table -- the auto-apply
    # transition's precedence becomes undefined.
    seeded_semantics["guard_priority"] = ["fault", "manual-request"]
    findings = behavior.check_guard_totality(behavior_doc, seeded_semantics)
    assert any("auto-apply" in str(f) for f in findings), [str(f) for f in findings]
    assert any("guard_priority must be exactly" in str(f) for f in findings), [
        str(f) for f in findings
    ]


def test_seeded_unknown_category_transition_is_detected(behavior_doc, semantics_doc):
    seeded_behavior = copy.deepcopy(behavior_doc)
    seeded_behavior["transitions"][0]["category"] = "mystery-category"
    findings = behavior.check_guard_totality(seeded_behavior, semantics_doc)
    assert any("mystery-category" in str(f) for f in findings), [str(f) for f in findings]


def test_totality_check_still_passes_when_nothing_is_seeded(behavior_doc, semantics_doc):
    findings = behavior.check_guard_totality(behavior_doc, semantics_doc)
    assert findings == []


# --------------------------------------------------------------------------
# Seeded negative fixture: determinism conflict is DETECTED
# --------------------------------------------------------------------------


def test_seeded_determinism_conflict_is_detected(behavior_doc):
    seeded = copy.deepcopy(behavior_doc)
    # Add a second manual-request-category transition out of Appld -- the
    # priority table cannot disambiguate two same-category siblings.
    seeded["transitions"].append(
        {
            "id": "manual_release_duplicate",
            "from": "Appld",
            "to": "DurgRels",
            "trigger": "manual_release_request",
            "category": "manual-request",
            "guard": "EpbSwitchPos == ReleasePush AND EpbActrDiagRaw == Nominal",
        }
    )
    findings = behavior.check_determinism(seeded)
    assert any("Appld" in str(f) and "manual-request" in str(f) for f in findings), [
        str(f) for f in findings
    ]


# --------------------------------------------------------------------------
# Seeded negative fixture: fault-freeze invariant violations are DETECTED
# --------------------------------------------------------------------------


def test_seeded_reintroduced_fault_transition_is_detected(behavior_doc):
    seeded = copy.deepcopy(behavior_doc)
    seeded["transitions"].append(
        {
            "id": "fault_from_reld_reintroduced",
            "from": "Reld",
            "to": "Appld",
            "trigger": "actuator_fault_detected",
            "category": "fault",
            "guard": "EpbActrDiagRaw == Fault",
        }
    )
    findings = behavior.check_fault_freeze_invariant(seeded)
    assert any(
        "fault_from_reld_reintroduced" in str(f) and "category 'fault'" in str(f) for f in findings
    ), [str(f) for f in findings]


def test_seeded_missing_fault_inhibitor_clause_is_detected(behavior_doc):
    seeded = copy.deepcopy(behavior_doc)
    # Simulate a transition that forgot the required inhibitor clause -- it
    # could fire even while EpbActrDiagRaw == Fault.
    for t in seeded["transitions"]:
        if t["id"] == "manual_apply":
            t["guard"] = "EpbSwitchPos == ApplyPull AND EpbActvn == On"
    findings = behavior.check_fault_freeze_invariant(seeded)
    assert any("manual_apply" in str(f) for f in findings), [str(f) for f in findings]


def test_fault_freeze_check_still_passes_when_nothing_is_seeded(behavior_doc):
    findings = behavior.check_fault_freeze_invariant(behavior_doc)
    assert findings == []


# Note: a prior version of this file had a
# test_seeded_veh_hld_by_epb_as_auto_apply_trigger_is_flagged_by_the_test_itself
# test here. It was removed (code-review finding, confirmed): it seeded
# nothing and called no harness function -- its closing assertion compared
# two hardcoded string literals ("VehHldByEpb" != "VehHldByEsc") to each
# other, which is always true and can never fail. The real regression
# protection for "VehHldByEpb must never be a trigger" already lives in
# test_auto_apply_guard_is_the_narrowed_esc_handoff_condition (asserts
# "VehHldSt == VehHldByEsc" in the real auto_apply guard and "VehHldByEpb"
# not in it) and test_veh_hld_by_epb_never_used_as_a_trigger_anywhere
# (asserts "VehHldByEpb" not in ANY transition's guard, a superset check) --
# both above, both exercising the live behavior_doc fixture.
