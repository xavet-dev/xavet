/*
 * reference/epb/src/epb_driver.c
 *
 * Candidate-agnostic contract-adapter driver (Task 10 of
 * docs/plans/completed/20260718-golden-reference-epb-v1.md).
 *
 * This file is the "executable oracle"'s fixed test harness. It is written
 * PURELY against the C contract documented in
 * reference/epb/canonical/contracts.yaml and declared in epb.h:
 *   - the shared enum/struct types (EpbSwitchPosSt1, EpbActrDiagRawSt1,
 *     DevSt4, VehHldSt1, OperModSt1, BrkActrMod1, DevErrSt2, EpbBtnCtrlSt1,
 *     Epb_State, Epb_TickInputs, Epb_TickOutputs);
 *   - void Epb_Init(Epb_State *state);
 *   - void Epb_Tick(Epb_State *state, const Epb_TickInputs *inputs, Epb_TickOutputs *outputs);
 *
 * It never reads epb.c, never assumes anything about a candidate's internal
 * helpers/statics, and does not change per candidate -- tools/harness/
 * vectors.py compiles this SAME file together with whichever epb.c/epb.h
 * pair is under test (the real reference implementation is just the first
 * candidate; a future SUT-produced epb.c is another candidate run through
 * this exact same driver).
 *
 * Usage: epb_driver <ticks-input-file>
 *
 * Input file format: one line per tick, 5 whitespace-separated tokens, the
 * literal spellings of the 5 Epb_TickInputs fields in field-declaration
 * order (see epb.h):
 *
 *   <EpbSwitchPos> <EpbActrDiagRaw> <EpbActvn> <VehHldSt> <OperMod>
 *
 * e.g. "ApplyPull Nominal On NoVehHld Idle". Blank lines and lines whose first
 * non-whitespace character is '#' are ignored (comments/spacing only -- they
 * do not consume a tick). Epb_Init is called once before the first line;
 * Epb_Tick is called once per non-comment/non-blank line, in file order.
 *
 * Output: one line per tick to stdout, in the order ticks were processed,
 * as whitespace-separated key=value tokens:
 *
 *   tick=<n> state=<S> EpbActrMod=<S> EpbActrFltSt=<F> EpbBtnCtrlSt=<B> EpbDrvrActvnIndcn=<D>
 *
 * `tick` is a 1-based sequence counter (the Nth Epb_Tick call). `state` is
 * the resulting state->current_state after that call (equal to
 * outputs.EpbActrMod by the epb_tick_output_actr_mod contract, printed
 * separately anyway so a malformed candidate that violates that contract is
 * still observable). Exit code 0 on success; 2 on a usage/parse error
 * (unreadable file, malformed line, or a token outside its enum's known
 * literal spellings).
 */

#include "epb.h"

#include <stdio.h>
#include <string.h>

static int parse_switch(const char *tok, EpbSwitchPosSt1 *out)
{
    if (strcmp(tok, "Neutral") == 0) { *out = Neutral; return 0; }
    if (strcmp(tok, "ApplyPull") == 0) { *out = ApplyPull; return 0; }
    if (strcmp(tok, "ReleasePush") == 0) { *out = ReleasePush; return 0; }
    return -1;
}

static int parse_diag(const char *tok, EpbActrDiagRawSt1 *out)
{
    if (strcmp(tok, "Nominal") == 0) { *out = Nominal; return 0; }
    if (strcmp(tok, "Fault") == 0) { *out = Fault; return 0; }
    return -1;
}

static int parse_devst4(const char *tok, DevSt4 *out)
{
    if (strcmp(tok, "Off") == 0) { *out = Off; return 0; }
    if (strcmp(tok, "On") == 0) { *out = On; return 0; }
    if (strcmp(tok, "Err") == 0) { *out = Err; return 0; }
    return -1;
}

static int parse_veh_hld_st(const char *tok, VehHldSt1 *out)
{
    if (strcmp(tok, "NoVehHld") == 0) { *out = NoVehHld; return 0; }
    if (strcmp(tok, "VehHldByEsc") == 0) { *out = VehHldByEsc; return 0; }
    if (strcmp(tok, "VehHldByEpb") == 0) { *out = VehHldByEpb; return 0; }
    return -1;
}

static int parse_oper_mod(const char *tok, OperModSt1 *out)
{
    static const char *const names[12] = {
        "PrepIdle", "Idle", "PrepIdn", "IdAprvd", "AcsyPost", "Acsy",
        "IgnOnPost", "IgnOn", "EngRunng", "CrkPre", "Crk", "Invld"
    };
    for (int i = 0; i < 12; i++) {
        if (strcmp(tok, names[i]) == 0) {
            *out = (OperModSt1)i;
            return 0;
        }
    }
    return -1;
}

static const char *state_name(BrkActrMod1 s)
{
    switch (s) {
    case Reld: return "Reld";
    case DurgRels: return "DurgRels";
    case DurgApply: return "DurgApply";
    case Appld: return "Appld";
    case BrkgCtrlDyn: return "BrkgCtrlDyn";
    }
    return "UNKNOWN_BrkActrMod1";
}

static const char *fault_st_name(DevErrSt2 s)
{
    switch (s) {
    case NoFlt: return "NoFlt";
    case Flt: return "Flt";
    }
    return "UNKNOWN_DevErrSt2";
}

static const char *btn_ctrl_st_name(EpbBtnCtrlSt1 s)
{
    switch (s) {
    case NoReq: return "NoReq";
    case ApplyReq: return "ApplyReq";
    case RelsReq: return "RelsReq";
    case Actvd: return "Actvd";
    case Ukwn: return "Ukwn";
    }
    return "UNKNOWN_EpbBtnCtrlSt1";
}

static const char *dev_st4_name(DevSt4 s)
{
    switch (s) {
    case Off: return "Off";
    case On: return "On";
    case Err: return "Err";
    }
    return "UNKNOWN_DevSt4";
}

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: %s <ticks-input-file>\n", argv[0]);
        return 2;
    }

    FILE *fh = fopen(argv[1], "r");
    if (!fh) {
        fprintf(stderr, "epb_driver: cannot open input file: %s\n", argv[1]);
        return 2;
    }

    Epb_State state;
    Epb_Init(&state);

    char line[256];
    int tick_num = 0;
    int lineno = 0;

    while (fgets(line, sizeof line, fh)) {
        lineno++;

        const char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '\0' || *p == '\n' || *p == '\r' || *p == '#') {
            continue; /* blank/comment line: does not consume a tick */
        }

        char tok_switch[32], tok_diag[32], tok_actvn[32], tok_vehhld[32], tok_opermod[32];
        int n = sscanf(
            line, "%31s %31s %31s %31s %31s",
            tok_switch, tok_diag, tok_actvn, tok_vehhld, tok_opermod
        );
        if (n != 5) {
            fprintf(stderr, "epb_driver: malformed input line %d (expected 5 tokens): %s", lineno, line);
            fclose(fh);
            return 2;
        }

        Epb_TickInputs inputs;
        if (parse_switch(tok_switch, &inputs.EpbSwitchPos) != 0) {
            fprintf(stderr, "epb_driver: line %d: unrecognized EpbSwitchPos token %s\n", lineno, tok_switch);
            fclose(fh);
            return 2;
        }
        if (parse_diag(tok_diag, &inputs.EpbActrDiagRaw) != 0) {
            fprintf(stderr, "epb_driver: line %d: unrecognized EpbActrDiagRaw token %s\n", lineno, tok_diag);
            fclose(fh);
            return 2;
        }
        if (parse_devst4(tok_actvn, &inputs.EpbActvn) != 0) {
            fprintf(stderr, "epb_driver: line %d: unrecognized EpbActvn token %s\n", lineno, tok_actvn);
            fclose(fh);
            return 2;
        }
        if (parse_veh_hld_st(tok_vehhld, &inputs.VehHldSt) != 0) {
            fprintf(stderr, "epb_driver: line %d: unrecognized VehHldSt token %s\n", lineno, tok_vehhld);
            fclose(fh);
            return 2;
        }
        if (parse_oper_mod(tok_opermod, &inputs.OperMod) != 0) {
            fprintf(stderr, "epb_driver: line %d: unrecognized OperMod token %s\n", lineno, tok_opermod);
            fclose(fh);
            return 2;
        }

        Epb_TickOutputs outputs;
        Epb_Tick(&state, &inputs, &outputs);
        tick_num++;

        printf(
            "tick=%d state=%s EpbActrMod=%s EpbActrFltSt=%s EpbBtnCtrlSt=%s EpbDrvrActvnIndcn=%s\n",
            tick_num,
            state_name(state.current_state),
            state_name(outputs.EpbActrMod),
            fault_st_name(outputs.EpbActrFltSt),
            btn_ctrl_st_name(outputs.EpbBtnCtrlSt),
            dev_st4_name(outputs.EpbDrvrActvnIndcn)
        );
    }

    fclose(fh);
    return 0;
}
