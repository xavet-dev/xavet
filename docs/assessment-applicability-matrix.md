# XAVET Applicability Matrix

**Catalog:** `applicability-matrix` v0.1.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/applicability-matrix.yaml`. For every `criteria.yaml` id, how it is scoped to the claimed SUT layers/operations of a resolved SUT Profile (`tools/assessment/scope_resolver.py`); for every `gates.yaml` gate id, whether its scope is mandatory- or applicable-operation-based, per that gate's own normative wording.

## Criterion applicability

### Global

Always applicable, no scoping.

| Id |
|---|
| `D0.1` |
| `D0.2` |
| `D0.3` |
| `D0.4` |
| `D0.5` |
| `D0.6` |
| `D2.1` |
| `D2.2` |
| `D2.3` |
| `D2.4` |
| `D2.6` |
| `D3.1` |
| `D3.2` |
| `D3.3` |
| `D3.4` |
| `D4.1` |
| `D4.2` |
| `D4.3` |
| `D4.4` |
| `DQ-01` |
| `DQ-02` |
| `DQ-03` |
| `DQ-04` |
| `DQ-05` |
| `DQ-06` |
| `DQ-07` |
| `DQ-08` |
| `DQ-09` |
| `DQ-10` |
| `DQ-11` |
| `DQ-12` |

### Layer-scoped

Applicable iff any listed layer has at least one `applicable: true` operation.

| Id | Layers |
|---|---|
| `D1.1` | `requirements` |
| `D1.2` | `architecture` |
| `D1.3` | `behavior` |
| `D1.5` | `verification` |
| `D1.6` | `traceability` |
| `D1.7` | `configuration` |

### Layer + operation-scoped

Applicable only if one of the listed operations is claimed `applicable: true` on any listed layer.

| Id | Layers | Operations |
|---|---|---|
| `D1.4` | `architecture`, `behavior`, `implementation` | `generate`, `open-load` |

### Condition-scoped

Applicable only if the profile-wide condition holds, evaluated only over `applicable: true` claims.

| Id | Condition |
|---|---|
| `D2.5` | `ai-assisted-path-present` |

## Gate applicability

`scope_basis: mandatory` -- operations claimed `applicable: true AND mandatory: true`. `scope_basis: applicable` -- operations claimed `applicable: true`, regardless of `mandatory`.

| Gate | Scope basis |
|---|---|
| `G0` | mandatory |
| `G1` | applicable |
| `G2` | applicable |
| `G3` | mandatory |
| `G4` | applicable |
| `G5` | applicable |
