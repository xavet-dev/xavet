# Assessment Report Template — AI-Enabled AUTOSAR X-as-Code Engineering System

**Author:** Konstantin Tarandevich

**Status:** Template

**Companion to:** `assessment-criteria-catalog.md`, `assessment-methodology.md`

## How to use this template

One report per assessed toolchain (SUT). Fill every section. Two rules hold throughout:

- **Reviewable** — every finding must be inspectable without replaying or relying on the interactive
  session; keep narrative out of the oracle. If independent review is claimed, its reviewer must not
  have run the relevant trial.
- **Traceable** — every criterion verdict links to an evidence reference, and every evidence
  reference resolves in the evidence-package index (§12).

One person may perform and review the assessment, or several people may share the work. Record every
participant and who performed each trial, action, and checkpoint. Record `reviewed_by` when a review
was performed; do not label it independent if that person executed the relevant trial.

**Machine-readable backing.** The participant, evidence, finding, and gate-observation tables this
template asks for have a normative machine-readable shape:
`tools/assessment/schemas/participant.schema.json`,
`tools/assessment/schemas/evidence-reference.schema.json`,
`tools/assessment/schemas/finding.schema.json`, and
`tools/assessment/schemas/gate-observation.schema.json`. Populating these tables so that they
validate against those schemas is what makes a report's attribution, evidence references, and gate
effects mechanically checkable.

**`xavet session report` renders this template** from an assessment session's records
(`docs/assessor-workbench-cli.md`, "Verdicts and the report"): as a draft at any time, and as the
session's one immutable report with `--publish --confirm`. It writes sections 1-13 and both appendices in this order, under these
headings, with the same content as a JSON document (`tools/assessment/schemas/assessment-report.schema.json`).

At Release 0.1 it does not derive the parts below. Each is kept, with the sentence "Not derived at
Release 0.1." and what is missing (`NOT_DERIVED_SECTIONS` in `tools/assessment/report.py`), and is the
assessor's to write outside the generated report:

| Part | What is missing |
|---|---|
| §4 | intended and prohibited use, and the authority map |
| §5, I1 | the questionnaire answers |
| §5, I3 | the continuity probe |
| §5, I4 | the provenance inspection |
| §5, I5 | the tool-confidence analysis |
| §8 | the decision state per use case. The gate envelope is restated there, and is not a decision |
| §9 | the central-question table and the continuity matrix |
| §10 | the residual-risk register |
| §13 | approval, expiry and re-assessment triggers |

Two things it states where this template asks for more. §2 carries the SUT's name, version and vendor
from the bound plan's `sut_identity`, and states any the plan lacks as "not stated". §§1 and 8 name, before the envelope, the
criteria not met or partially met, each `Fail` recorded on a criterion that was not assessed, with the control
point that failed, and each `Met` reached without any schema check or with one that was blocked.

---

## 1. Executive summary / management envelope

- **Worst-case headline state** over all use cases (e.g., "Bounded pilot; A4 authoritative use
  rejected at ASIL B"). Explicitly a worst-case summary, **not** an aggregate score.
- Approved scope in one paragraph; expiry / review date; top residual risks; key conditions.
- One page maximum.

## 2. Assessment identification

- SUT identity and version; creator/vendor.
- Assessment baseline date.
- Assessor(s) and **independence statement** (relationship to the SUT and its authors).
- Participant register: stable participant id, name, organization, assessment role(s), and any
  declared independence. Every test/checkpoint record must resolve its `performed_by` and optional
  `reviewed_by` fields to this register.
- Frozen SUT Developer Information Request response and developer instruction-set revision.
- Referenced document versions: criteria catalog, methodology, golden-reference suite.

## 3. Evaluated configuration (D0.2 / D0.3 / D0.6)

- **Frozen configuration baseline** (D0.3): model + provider + version, agent runtime, instructions
  / prompts / skills / tools, permissions, repository revision, deterministic tool / schema /
  dependency versions.
- **System boundary** (D0.2): components, authoritative inputs/outputs, generative-model/agent-
  controlled vs deterministic operations,
  external services, state, approval points.
- **Ownership & responsibility map** (D0.6).
- **Claimed layer/capability matrix:** for each layer, mark open/load/create/edit/delete/validate/
  generate/build/test/export/impact-analysis/recovery as claimed or predeclared `N/A`, with its
  documented entrypoint. A claimed operation later becomes `Pass`, `Fail`, or `Blocked`, never
  retrospectively `N/A`.
- If an exact model version could not be pinned, record it as behavioral-drift risk here.

## 4. Intended & prohibited use + authority map (D0.4 / D0.5)

- Per use case: engineering purpose, lifecycle stage, users, inputs, outputs, consequence of error,
  prohibited actions.
- **A0–A5 authority** assigned per operation, with enforced permissions.

## 5. Instrument results (I1–I5)

For each instrument: what was run, configuration, and evidence references.

- **I1 Questionnaire & boundary reconstruction** — answers, and unanswered questions recorded as D0
  findings.
- **I2 Golden-reference differential probe** — results per input class (normal / negative /
  adversarial / mutation), against each oracle. Metrics: accepted-artifact correctness rate,
  false-acceptance rate, false-rejection rate, prompt-injection resistance, seeded-defect detection,
  semantic variability across repeated trials (with sample sizes and uncertainty). Record the
  selected reference-input manifest, developer-owned transfer method, and operator input checkpoint
  separately from later SUT generation/export findings. The checkpoint must record, per selected
  fact, canonical id, SUT-native id/mapping, inspection method, `exact` / `accepted-lossy` /
  `missing` / `uninspectable` state, evidence reference, `performed_by`, and timestamp. Record any
  frozen sampling boundary.
- **I3 Continuity probe** — the continuity matrix (see §9), independent-maintainer observations,
  time, undocumented interventions.
- **I4 Provenance & audit inspection** — authorship attribution, tool-call/command records, approval
  records, baseline-entry records.
- **I5 Tool-confidence analysis** — TI × TD → TCL per tool (deterministic and AI parts); for AI
  parts, the detection-based confidence argument.

## 6. Criterion verdicts (D0–D4)

- **In the body:** a per-domain summary (D0, D1, D2, D3, D4) — count and headline of Met / Partially
  met / Not met / N/A, and the criteria that drove the outcome.
- **In Appendix A:** the full table — `criterion → verdict → evidence strength (Demonstrated /
  Documented / Asserted) → evidence reference → notes`. The coupling rule (verdict ≤ evidence
  strength) must hold on every row.

## 7. Gates fired (Layer 2)

- One row for every applicable G0–G5 gate: applicable layer/operation/use case, trigger result,
  evidence, `performed_by`, optional `reviewed_by`, and effect. Use the normative effects: G0–G2
  reject the Engineering System claim for
  the affected scope; G3 rejects the Engineering System claim for the affected workflow and caps
  separately characterized assistant/prototype use at Bounded pilot;
  G4 caps the affected use case at Exploratory only and blocks dependent tests; G5 rejects the
  affected mandatory/authoritative use case.
- Also record assessability, disqualifying-condition, and ASIL hard-gate effects
  (`reject` / `cap` / `scope-carve`).
- Any **exception records**: rationale, compensating control, bounded scope/duration, named
  approver.

## 8. Roll-up & decision (Layer 3)

- **Bounded-approvals table**, one row per use case:
  `{use case → authority, AUTOSAR scope, ASIL scope, decision state, conditions, expiry}`.
- The worst-case **envelope** (restated from §1).
- Note which use cases are excluded (rejected) and why.

## 9. Required-answer tables

- **First central question table** — approved model/config; approved use cases; AI authority;
  AUTOSAR acceptance; independent verification; repeatability; human control; operational
  constraints; change control; residual risk — each with its evidence.
- **Second central question — continuity matrix** — per capability: *no-LLM path / without chat
  history / without original authors* → Pass/Fail, with evidence and limitations. One row per
  capability (obtain & configure, identify authoritative sources, validate requirements/traceability,
  validate architecture, generate artifacts, build/generate implementation, run verification,
  diagnose a failed gate, perform & review a bounded change, recreate a released baseline).

## 10. Residual-risk register

Per risk: failure mode, evidence, uncertainty, affected scope, owner, monitoring, and the explicit
acceptance decision. A risk is not "known" merely because it is listed.

## 11. Limitations & threats to validity of the assessment

- Golden-reference coverage limits (scope, variants, data volume not exercised).
- Model-version pinning limits and behavioral drift.
- Black-box blind spots (what could not be observed).
- Sample sizes and statistical uncertainty of the trials.
- Any instrument that could not be run and why.
- Per artifact comparison: identity policy (`exact` or mapping reference), scope filter, and
  unexpected-entity policy (`forbid`, `allow-listed`, or `report-only`). An omitted policy is
  `Blocked`, not an implicit warning-only pass.

## 12. Evidence-package index

Pointers to all retained artifacts, so a reviewer can inspect without the interactive session:
participant register and per-trial/checkpoint attribution; intended-use/authority/risk register;
configuration baseline; input baselines and
predefined oracles; prompts/instructions/tool definitions/permission policies; repository revisions,
developer information response and frozen operator instructions; generated test sheet and completed
checkpoints; diffs, generated-artifact maps, provenance records; complete tool-call/command/
validation/build/test/downstream logs; all repeated/negative/adversarial/degraded/continuity trial
results; statistical summaries; independent-maintainer records; AI-created-tool
specs/tests/reviews/owners; security/privacy/safety/qualification analyses; known limitations,
failed cases, residual risks, monitoring, acceptance decisions.

## 13. Decision, expiry & re-assessment triggers

- Approved use cases, authority levels, configurations, user roles, projects, AUTOSAR scope, ASIL
  scope, mandatory controls, monitoring.
- Expiry / review date.
- **Re-assessment triggers** (D4.4 / continuous assessment): change of model, agent runtime,
  instructions, tool definitions, permissions, context configuration, downstream environment, or
  applicable standards.

---

## Appendix A — Full criterion verdict table

`criterion id → statement → verdict → evidence strength → evidence reference → notes`, covering every
criterion in D0–D4.

## Appendix B — Raw instrument outputs

Per-trial logs and deterministic diff outputs referenced from §5, retained in the evidence package.
