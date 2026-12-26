/*
 * reference/epb/src/epb.h
 *
 * v1 EPB C reference implementation (Task 9 of
 * docs/plans/completed/20260718-golden-reference-epb-v1.md).
 *
 * This header is the ONE source of truth for the C types the contracts in
 * reference/epb/canonical/contracts.yaml describe. It declares:
 *   - the enum types matching the ARXML-derived literal sets (extracted
 *     ports: EpbActvn/DevSt4, VehHldSt/VehHldSt1, OperMod/OperModSt1,
 *     EpbActrMod/BrkActrMod1, EpbActrFltSt/DevErrSt2, EpbBtnCtrlSt/
 *     EpbBtnCtrlSt1, EpbDrvrActvnIndcn/DevSt4; authored ports:
 *     EpbSwitchPos/EpbSwitchPosSt1, EpbActrDiagRaw/EpbActrDiagRawSt1) --
 *     see reference/epb/arch/Epb_ConfigI.arxml,
 *     reference/epb/arch/Epb_ConfigI_authored.arxml, and
 *     tools/harness/arxml.py's canonical graph for the exact literal
 *     spellings this header mirrors;
 *   - Epb_State / Epb_TickInputs / Epb_TickOutputs, exactly as documented in
 *     contracts.yaml's shared-types header comment;
 *   - the Epb_Init / Epb_Tick function prototypes, matching contracts.yaml's
 *     `signature` strings verbatim.
 *
 * The state machine itself (Reld -> DurgApply -> Appld -> DurgRels -> Reld,
 * auto-apply, fault) is realized in epb.c per behavior.yaml /
 * behavior_semantics.yaml; this header only fixes the C-level contract.
 *
 * Reworked per reference/epb/REMEDIATION_SPEC_2026-07-18.md (remediation
 * step 5/7, C reference rework) for Resolutions 1/2/3/5:
 *   - EpbSwitchRaw/EpbSwitchRawSt1 ({Released, Pressed}) is renamed to
 *     EpbSwitchPos/EpbSwitchPosSt1 ({Neutral, ApplyPull, ReleasePush}) --
 *     Resolution 1: a decoded logical position of a 3-position
 *     spring-return rocker switch (spring-returns to Neutral when not
 *     actuated), not a raw two-position electrical level. Raw electrical
 *     contact levels and debounce upstream of this decoded position are
 *     explicitly out of v1 scope.
 */

#ifndef REFERENCE_EPB_SRC_EPB_H
#define REFERENCE_EPB_SRC_EPB_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Authored R-port EpbSwitchPos (decoded logical position of a 3-position
 * spring-return rocker switch; raw button/HMI input, never an output).
 * Renamed from EpbSwitchRaw/EpbSwitchRawSt1 {Released, Pressed} per
 * REMEDIATION_SPEC_2026-07-18.md Resolution 1: the old two-position level
 * model could not express "no request pending" independently of "released".
 * The switch spring-returns to Neutral when not actuated; ApplyPull and
 * ReleasePush each unambiguously encode driver intent on their own -- no
 * toggle logic or edge/previous-value detection is used. Raw electrical
 * contact levels and debounce upstream of this decoded position are
 * explicitly out of v1 scope. */
typedef enum {
    Neutral,
    ApplyPull,
    ReleasePush
} EpbSwitchPosSt1;

/* Authored R-port EpbActrDiagRaw (raw actuator diagnostic input, never the
 * observable fault-status output -- that is EpbActrFltSt/DevErrSt2 below). */
typedef enum {
    Nominal,
    Fault
} EpbActrDiagRawSt1;

/* Extracted R-port EpbActvn (activation gate input) and provided P-port
 * EpbDrvrActvnIndcn (interpreted driver-activation-indication output);
 * both share the ARXML type DevSt4. */
typedef enum {
    Off,
    On,
    Err
} DevSt4;

/* Extracted R-port VehHldSt (vehicle-hold status input). */
typedef enum {
    NoVehHld,
    VehHldByEsc,
    VehHldByEpb
} VehHldSt1;

/* Extracted R-port OperMod (operating-mode input); all 12 literals, see
 * behavior_semantics.yaml `oper_mod.literals` for the ignition-off-eligible
 * vs ignition-on vs other classification. */
typedef enum {
    PrepIdle,
    Idle,
    PrepIdn,
    IdAprvd,
    AcsyPost,
    Acsy,
    IgnOnPost,
    IgnOn,
    EngRunng,
    CrkPre,
    Crk,
    Invld
} OperModSt1;

/* Extracted P-port EpbActrMod (actuator-mode output); v1 uses only
 * {Reld, DurgApply, Appld, DurgRels} -- BrkgCtrlDyn is a structurally valid
 * literal, deferred to v2, and is never emitted by Epb_Tick in v1. */
typedef enum {
    Reld,
    DurgRels,
    DurgApply,
    Appld,
    BrkgCtrlDyn
} BrkActrMod1;

/* Extracted P-port EpbActrFltSt (observable fault-status output). */
typedef enum {
    NoFlt,
    Flt
} DevErrSt2;

/* Extracted P-port EpbBtnCtrlSt (interpreted button-control-status output). */
typedef enum {
    NoReq,
    ApplyReq,
    RelsReq,
    Actvd,
    Ukwn
} EpbBtnCtrlSt1;

/* Persistent internal state carried across Epb_Tick calls. */
typedef struct {
    BrkActrMod1 current_state;  /* one of {Reld, DurgApply, Appld, DurgRels} */
    uint32_t    ticks_in_state; /* elapsed ticks since entering current_state;
                                   used only by the DurgApply/DurgRels
                                   transient-completion guards. Resolution 5:
                                   the entry tick that enters DurgApply/
                                   DurgRels sets this to 1 (not 0) -- see
                                   behavior_semantics.yaml transient_states
                                   for the full tick model. */
} Epb_State;

/* Per-tick required inputs (raw stimuli only -- never interpreted results). */
typedef struct {
    EpbSwitchPosSt1   EpbSwitchPos;
    EpbActrDiagRawSt1 EpbActrDiagRaw;
    DevSt4            EpbActvn;
    VehHldSt1         VehHldSt;
    OperModSt1        OperMod;
} Epb_TickInputs;

/* Per-tick provided outputs (interpreted results only -- never guard
 * inputs). */
typedef struct {
    BrkActrMod1   EpbActrMod;
    DevErrSt2     EpbActrFltSt;
    EpbBtnCtrlSt1 EpbBtnCtrlSt;
    DevSt4        EpbDrvrActvnIndcn;
} Epb_TickOutputs;

/*
 * Epb_Init: one-time state initialization (behavior.yaml `initial_state`).
 *
 * Preconditions: `state` points to a caller-allocated Epb_State; any prior
 * contents are ignored and overwritten.
 * Postconditions: state->current_state == Reld; state->ticks_in_state == 0.
 */
void Epb_Init(Epb_State *state);

/*
 * Epb_Tick: the single per-tick runnable entry point (authored runnable
 * Epb_Tick, Epb_Tick_TimingEvent, period 0.01s -- see
 * reference/epb/arch/Epb_ConfigI_authored.arxml and
 * behavior_semantics.yaml `tick_model`).
 *
 * Reads *inputs, evaluates the guard categories in priority order
 * (fault > auto-apply > manual-request, behavior_semantics.yaml
 * `guard_priority`), performs at most one transition, and writes *outputs
 * for the resulting state -- see reference/epb/canonical/contracts.yaml for
 * the per-concern pre/postconditions this single call realizes.
 */
void Epb_Tick(Epb_State *state, const Epb_TickInputs *inputs, Epb_TickOutputs *outputs);

#ifdef __cplusplus
}
#endif

#endif /* REFERENCE_EPB_SRC_EPB_H */
