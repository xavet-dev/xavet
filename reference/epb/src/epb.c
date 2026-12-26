/*
 * reference/epb/src/epb.c
 *
 * v1 EPB C reference implementation (Task 9 of
 * docs/plans/completed/20260718-golden-reference-epb-v1.md; reworked per
 * reference/epb/REMEDIATION_SPEC_2026-07-18.md, remediation step 5/7, to
 * implement Resolutions 1/2/3/5).
 *
 * Realizes the tick-based state machine defined in
 * reference/epb/canonical/behavior.yaml and
 * reference/epb/canonical/behavior_semantics.yaml, per the pre/
 * postconditions fixed in reference/epb/canonical/contracts.yaml. Every
 * `switch` over an ARXML-derived enum below lists every literal explicitly
 * (no `default:` case) so that adding a new literal to the enum without
 * updating this file is caught at compile time by -Wswitch-enum, rather than
 * silently falling through.
 *
 * Guard priority (behavior_semantics.yaml `guard_priority`): fault is the
 * highest priority and is checked FIRST, unconditionally, every tick, before
 * any auto-apply/manual-request/transient-completion guard is evaluated.
 * Per Resolution 2 this is no longer a `fault_from_*` transition to a common
 * fail-locked target -- it is a fail-FROZEN early return: on
 * EpbActrDiagRaw == Fault, this function does not touch state->current_state
 * or state->ticks_in_state at all, does not evaluate any transition guard,
 * and emits the CURRENTLY HELD state's normal outputs with only
 * EpbActrFltSt forced to Flt (see epb_emit_state_outputs / fault_recovery in
 * behavior_semantics.yaml). Within Reld, auto-apply and manual-request are
 * mutually exclusive by construction (guarded on disjoint EpbSwitchPos
 * values, Neutral vs. ApplyPull -- see behavior_semantics.yaml
 * `guard_priority_notes.determinism_note`), so their relative evaluation
 * order has no observable effect in v1, but auto-apply is still checked
 * first below to mirror the priority table faithfully.
 */

#include "epb.h"

/* Internal helper: classifies an OperModSt1 literal as "ignition-off-
 * eligible" per behavior_semantics.yaml `oper_mod.literals` (only PrepIdle
 * and Idle qualify; the auto-apply guard requires this classification).
 * `static` (internal) linkage -- must never appear as a global/exported
 * symbol; only Epb_Init and Epb_Tick are the contract's exported symbols. */
static int oper_mod_is_ignition_off_eligible(OperModSt1 mode)
{
    switch (mode) {
    case PrepIdle:
    case Idle:
        return 1;
    case PrepIdn:
    case IdAprvd:
    case AcsyPost:
    case Acsy:
    case IgnOnPost:
    case IgnOn:
    case EngRunng:
    case CrkPre:
    case Crk:
    case Invld:
        return 0;
    }
    return 0; /* unreachable: every OperModSt1 literal is handled above */
}

/* Internal helper: emits the state_outputs.yaml-mirrored per-tick outputs
 * for whichever BrkActrMod1 state is currently held (behavior_semantics.yaml
 * `state_outputs`). This is the SAME output computation used both for a
 * normal (non-fault) tick and for a frozen (fault) tick -- Resolution 2
 * requires that, while faulted, every output other than EpbActrFltSt keeps
 * reflecting the held state's ordinary values unchanged, so the fault path
 * in Epb_Tick calls this same helper and then overrides only EpbActrFltSt.
 * `static` (internal) linkage -- must never appear as a global/exported
 * symbol. */
static void epb_emit_state_outputs(BrkActrMod1 held_state, Epb_TickOutputs *outputs)
{
    switch (held_state) {
    case Reld:
        outputs->EpbActrMod = Reld;
        outputs->EpbActrFltSt = NoFlt;
        outputs->EpbBtnCtrlSt = NoReq;
        outputs->EpbDrvrActvnIndcn = Off;
        break;
    case DurgApply:
        outputs->EpbActrMod = DurgApply;
        outputs->EpbActrFltSt = NoFlt;
        outputs->EpbBtnCtrlSt = ApplyReq;
        outputs->EpbDrvrActvnIndcn = On;
        break;
    case Appld:
        outputs->EpbActrMod = Appld;
        outputs->EpbActrFltSt = NoFlt;
        outputs->EpbBtnCtrlSt = Actvd;
        outputs->EpbDrvrActvnIndcn = On;
        break;
    case DurgRels:
        outputs->EpbActrMod = DurgRels;
        outputs->EpbActrFltSt = NoFlt;
        outputs->EpbBtnCtrlSt = RelsReq;
        outputs->EpbDrvrActvnIndcn = On;
        break;
    case BrkgCtrlDyn:
        /* Unused/unreachable in v1 (deferred to v2); state->current_state is
         * never set to BrkgCtrlDyn by this file, so this branch is
         * defensive only. */
        outputs->EpbActrMod = BrkgCtrlDyn;
        outputs->EpbActrFltSt = NoFlt;
        outputs->EpbBtnCtrlSt = Ukwn;
        outputs->EpbDrvrActvnIndcn = Off;
        break;
    }
}

void Epb_Init(Epb_State *state)
{
    state->current_state = Reld;
    state->ticks_in_state = 0;
}

void Epb_Tick(Epb_State *state, const Epb_TickInputs *inputs, Epb_TickOutputs *outputs)
{
    /* Resolution 2 (freeze-on-fault), checked FIRST, unconditionally, every
     * tick: on EpbActrDiagRaw == Fault, no transition of any kind is
     * evaluated or performed -- state->current_state and
     * state->ticks_in_state are left completely untouched (this is what
     * makes resume-from-frozen fall out for free: the very next tick where
     * EpbActrDiagRaw == Nominal simply proceeds through the normal switch
     * below using whatever current_state/ticks_in_state values were last
     * set, including mid-transient). Only EpbActrFltSt is forced to Flt;
     * every other output continues to reflect the held state's ordinary
     * state_outputs values via the shared epb_emit_state_outputs helper. */
    if (inputs->EpbActrDiagRaw == Fault) {
        epb_emit_state_outputs(state->current_state, outputs);
        outputs->EpbActrFltSt = Flt;
        return;
    }

    switch (state->current_state) {
    case Reld: {
        /* auto-apply (REQ-EPB-004, Resolution 3): switch at rest (Neutral),
         * EPB activated, ESC currently owns the vehicle hold
         * (VehHldSt == VehHldByEsc, never VehHldByEpb), and OperMod is one
         * of the two ignition-off-eligible literals. */
        const int auto_apply_eligible =
            (inputs->EpbSwitchPos == Neutral) &&
            (inputs->EpbActvn == On) &&
            (inputs->VehHldSt == VehHldByEsc) &&
            oper_mod_is_ignition_off_eligible(inputs->OperMod);
        /* manual_apply (REQ-EPB-001/006): driver moves the switch to
         * ApplyPull while the EPB is activated. */
        const int manual_apply_eligible =
            (inputs->EpbSwitchPos == ApplyPull) &&
            (inputs->EpbActvn == On);

        if (auto_apply_eligible || manual_apply_eligible) {
            /* Resolution 5: the entry tick itself counts as tick 1 of the
             * transient, NOT 0. */
            state->current_state = DurgApply;
            state->ticks_in_state = 1;
        }
        /* else: no guard true this tick -- hold Reld (tick_model's
         * universal fallback action). */
        break;
    }
    case DurgApply:
        /* transient completion (REQ-EPB-003, Resolution 5): ticks_in_state
         * was set to 1 on entry, so ticks 1/2/3 are reported here with
         * ticks_in_state < 3 (increment-and-hold below); once
         * ticks_in_state >= 3 is satisfied at the START of this tick's
         * evaluation (i.e. this is tick 4), the transition completes this
         * same tick and outputs reflect Appld, not DurgApply. */
        if (state->ticks_in_state >= 3) {
            state->current_state = Appld;
            state->ticks_in_state = 0;
        } else {
            state->ticks_in_state += 1;
        }
        break;
    case Appld: {
        /* manual_release (REQ-EPB-002/006): driver moves the switch to
         * ReleasePush while the EPB is activated. EpbActrDiagRaw == Nominal
         * is already guaranteed here by the fault check above. */
        const int manual_release_eligible =
            (inputs->EpbSwitchPos == ReleasePush) &&
            (inputs->EpbActvn == On);

        if (manual_release_eligible) {
            /* Resolution 5: entry tick counts as tick 1, NOT 0. */
            state->current_state = DurgRels;
            state->ticks_in_state = 1;
        }
        /* else: hold Appld. */
        break;
    }
    case DurgRels:
        /* transient completion (REQ-EPB-003, Resolution 5): symmetric to
         * DurgApply above. */
        if (state->ticks_in_state >= 3) {
            state->current_state = Reld;
            state->ticks_in_state = 0;
        } else {
            state->ticks_in_state += 1;
        }
        break;
    case BrkgCtrlDyn:
        /* Unused/unreachable in v1 (deferred to v2); never assigned by
         * this file. Held defensively should it ever occur. */
        break;
    }

    /* Emit the per-tick outputs for the resulting (possibly
     * just-transitioned) state -- behavior_semantics.yaml `state_outputs`.
     * EpbActrDiagRaw == Nominal is guaranteed on this path (the fault case
     * returned early above), so no fault override applies here. */
    epb_emit_state_outputs(state->current_state, outputs);
}
