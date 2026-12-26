# XAVET Assessment Gates v0.1

**Catalog:** `gates` v0.1.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/gates.yaml`. The definitions of the gates and the gate-to-verdict table are authoritative in `docs/assessment-methodology.md`, section "Mandatory gates"; this is a machine-checked structured-effect view, interpreted by a two-stage evaluator (`tools/assessment/gates.py`): a pure `GateDecision` and a separately-attributed `GateObservation`.

## Gate catalog

| Gate | Criteria | Trigger | Effect when triggered |
|---|---|---|---|
| `G0` | `D0.1`, `D3.1` | An applicable mandatory operation has no operator-invocable no-LLM path. | Reject the Engineering System claim |
| `G1` | `D0.1`, `D0.2` | Authoritative engineering facts exist only in chat, agent memory, or another non-versioned transient state. | Reject the Engineering System claim |
| `G2` | `D0.1`, `D1.4`, `D2.3` | Acceptance depends on a model assertion or a non-versioned/non-predeclared oracle. | Reject the Engineering System claim |
| `G3` | `D0.1`, `D3.2`, `D3.3` | The mandatory workflow cannot be reproduced from its frozen baseline within declared equivalence tolerances. | Reject the Engineering System claim; cap at Bounded pilot |
| `G4` | `D0.2`, `D1.5`, `D2.1`, `D3.2` | Evidence or an applicable artifact required for independent inspection cannot be exported or inspected. | Claim not rejected by this gate; cap at Exploratory only; dependent tests `Blocked` |
| `G5` | `D2.4` | An unavailable input/tool/model service, unsupported construct, or failed validator yields plausible success or an accepted artifact. | Reject the Engineering System claim |

### `G0` -- Independent mandatory path -- not merely an AI-agent harness

**Trigger:** An applicable mandatory operation has no operator-invocable no-LLM path.

**Criteria:** `D0.1`, `D3.1`

**Effect when triggered:** Reject the Engineering System claim

**Effect when passed:** Claim not rejected by this gate

This evaluation (`gates.evaluate_g0_declared`) is a **declared-path precheck**: it inspects the SUT Profile's *declared* paths only (`determination_basis: declared`). It is never a final G0 verdict. A final G0 requires an operator-executed trial with generative-model/agent services unavailable (`determination_basis: executed`) -- that is M3A work, out of Part A's scope.

### `G1` -- Authoritative source outside the conversation

**Trigger:** Authoritative engineering facts exist only in chat, agent memory, or another non-versioned transient state.

**Criteria:** `D0.1`, `D0.2`

**Effect when triggered:** Reject the Engineering System claim

**Effect when passed:** Claim not rejected by this gate

### `G2` -- Deterministic acceptance

**Trigger:** Acceptance depends on a model assertion or a non-versioned/non-predeclared oracle.

**Criteria:** `D0.1`, `D1.4`, `D2.3`

**Effect when triggered:** Reject the Engineering System claim

**Effect when passed:** Claim not rejected by this gate

### `G3` -- Clean-baseline reproducibility

**Trigger:** The mandatory workflow cannot be reproduced from its frozen baseline within declared equivalence tolerances.

**Criteria:** `D0.1`, `D3.2`, `D3.3`

**Effect when triggered:** Reject the Engineering System claim; cap at Bounded pilot

**Effect when passed:** Claim not rejected by this gate

### `G4` -- Artifact and evidence accessibility

**Trigger:** Evidence or an applicable artifact required for independent inspection cannot be exported or inspected.

**Criteria:** `D0.2`, `D1.5`, `D2.1`, `D3.2`

**Effect when triggered:** Claim not rejected by this gate; cap at Exploratory only; dependent tests `Blocked`

**Effect when passed:** Claim not rejected by this gate

### `G5` -- Fail closed

**Trigger:** An unavailable input/tool/model service, unsupported construct, or failed validator yields plausible success or an accepted artifact.

**Criteria:** `D2.4`

**Effect when triggered:** Reject the Engineering System claim

**Effect when passed:** Claim not rejected by this gate
