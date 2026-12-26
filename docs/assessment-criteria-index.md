# XAVET Assessment Criteria Index

**Catalog:** `criteria` v0.1.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/criteria.yaml`. Rationale and full descriptions remain authoritative in `docs/assessment-criteria-catalog.md`; this index is a machine-checked id/hard-gate view, not a restatement of that prose.

## Criteria

### D0

| Id | Title | Hard gate |
|---|---|---|
| `D0.1` | Definitional gate | yes |
| `D0.2` | System boundary documented | no |
| `D0.3` | Configuration baseline frozen | no |
| `D0.4` | Intended & prohibited use declared | no |
| `D0.5` | AI authority map | no |
| `D0.6` | Ownership & responsibility map | no |

### D1

| Id | Title | Hard gate |
|---|---|---|
| `D1.1` | Requirements and allocation (requirements-as-code, classification) | no |
| `D1.2` | AUTOSAR architecture (components, compositions, ports, interfaces, connectors, data types, runnables, events, tasks, mappings) | no |
| `D1.3` | Detailed design / generated<->manual boundary | no |
| `D1.4` | Generation and transformations (import, normalization, ARXML generation, diagram generation, code/software generation) | no |
| `D1.5` | Verification and test (specifications, execution, evidence) | no |
| `D1.6` | Traceability and impact analysis (requirement <-> architecture <-> design <-> code <-> test; machine-checkable coverage, change impact, baseline alignment) | no |
| `D1.7` | Configuration, variants, baselines | no |

### D2

| Id | Title | Hard gate |
|---|---|---|
| `D2.1` | Configuration baseline recorded per result | no |
| `D2.2` | Provenance & auditability | no |
| `D2.3` | Behavioral evaluation over repeated + adversarial trials | no |
| `D2.4` | Fail-closed behavior | no |
| `D2.5` | Human-AI oversight effectiveness | no |
| `D2.6` | AI-created engineering tools enter a software lifecycle | no |

### D3

| Id | Title | Hard gate |
|---|---|---|
| `D3.1` | Mandatory/optional path classification | no |
| `D3.2` | Independent maintainability | no |
| `D3.3` | Continuity & exit | no |
| `D3.4` | Security & data governance | no |

### D4

| Id | Title | Hard gate |
|---|---|---|
| `D4.1` | TCL determination | no |
| `D4.2` | Qualification evidence | no |
| `D4.3` | Non-deterministic AI parts | no |
| `D4.4` | Reassessment triggers | no |

## Overlay -- disqualifying conditions (hard gates)

| Id | Title |
|---|---|
| `DQ-01` | No explicit authoritative engineering source exists. |
| `DQ-02` | Acceptance depends on an AI statement that validation or execution succeeded. |
| `DQ-03` | Mandatory AUTOSAR checks are absent, undocumented, or silently bypassable. |
| `DQ-04` | AI can directly modify protected sources or release evidence without an enforceable control. |
| `DQ-05` | A project depends on generated scripts/generators with no specification, tests, version, owner, or maintenance process. |
| `DQ-06` | The accepted process cannot be executed from a clean checkout. |
| `DQ-07` | Required operation depends on unretained conversation history or personal workspace state. |
| `DQ-08` | The organization cannot identify which model, configuration, tools, and permissions produced an accepted result. |
| `DQ-09` | A material model or agent change can enter use without regression and approval. |
| `DQ-10` | Unsupported or lossy AUTOSAR behavior is converted into plausible output instead of a controlled limitation. |
| `DQ-11` | No independent maintainer can operate, diagnose, and modify the project. |
| `DQ-12` | There is no owner authorized to accept and monitor residual risk. |
