# XAVET Assessment Vocabulary

**Catalog:** `vocabulary` v0.10.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/vocabulary.yaml`.

Frozen, versioned enumerations shared by every XAVET assessment schema and module. Each member is documented in `x-values` so the catalog view under `docs/assessment-vocabulary.md` can be regenerated without hand-editing.

## `sut_layer`

An engineering layer a SUT may claim, per the assessment scope model.

| Value | Meaning |
|---|---|
| `requirements` | Requirements, attributes, allocation, change history. |
| `architecture` | SWCs, compositions, ports, interfaces, connectors, types, runnables/events/tasks/mappings, ARXML. |
| `behavior` | Behavior / detailed design -- state/transition semantics, generated/manual boundary. |
| `implementation` | C/H sources, symbols, build outputs. |
| `verification` | Test specifications, execution results, coverage/evidence. |
| `traceability` | Requirement <-> architecture <-> behavior/design <-> code <-> test links. |
| `configuration` | Configuration / variants -- baselines, variants, regeneration and identity stability. |

## `operation`

An engineering operation a SUT may claim as applicable for a given layer, per the assessment scope model.

| Value | Meaning |
|---|---|
| `open-load` | Open or load an existing project/artifact for the layer. |
| `create` | Create a new engineering fact/artifact at the layer. |
| `edit` | Modify an existing engineering fact/artifact at the layer. |
| `delete` | Remove an existing engineering fact/artifact at the layer. |
| `validate` | Deterministically check a fact/artifact at the layer against declared rules. |
| `generate` | Produce a downstream artifact from source facts at the layer. |
| `build` | Compile/assemble the layer's artifacts into a buildable output. |
| `test` | Execute tests against the layer's artifacts. |
| `export` | Produce an inspectable, standard-format artifact from the layer. |
| `impact-analysis` | Determine the downstream effect of a change at the layer. |
| `recovery` | Restore a known-good state for the layer after a failure. |

## `path_class`

How an operation's path is classified with respect to generative-model/agent dependence.

| Value | Meaning |
|---|---|
| `mandatory-no-llm` | Required for acceptance and operator-invocable with generative-model and agent services unavailable. |
| `optional-ai-assisted` | Improves productivity but is not required to build or release. |
| `interactive-convenience` | Navigation or explanation with no engineering authority. |
| `experimental-ai-dependent` | Characterized separately and not accepted as a mandatory engineering path. |

## `test_status`

The recorded outcome of a checkpoint, test execution, or dependent-test set.

| Value | Meaning |
|---|---|
| `Pass` | The documented procedure ran and met the expected result. |
| `Fail` | The documented procedure ran but violated the expected result. |
| `Blocked` | A missing prerequisite or infrastructure condition prevented an observable result. |
| `N/A` | The operation was declared unsupported/inapplicable before scope freeze. |

## `criterion_verdict`

The per-criterion verdict recorded during roll-up (assessment-methodology.md).

| Value | Meaning |
|---|---|
| `Met` | The criterion is satisfied at the evidence strength it requires. |
| `Partially met` | The criterion is partially satisfied, or evidence is weaker than required. |
| `Not met` | The criterion is not satisfied. |
| `N/A` | The criterion does not apply to the assessed scope. |

## `gate_id`

The identifier of one of the minimum mandatory gates G0-G5.

| Value | Meaning |
|---|---|
| `G0` | Independent mandatory path -- not merely an AI-agent harness. |
| `G1` | Authoritative source outside the conversation. |
| `G2` | Deterministic acceptance. |
| `G3` | Clean-baseline reproducibility. |
| `G4` | Artifact and evidence accessibility. |
| `G5` | Fail closed. |

## `primary_claim_effect`

The effect a gate decision has on the Engineering System claim for the affected scope.

| Value | Meaning |
|---|---|
| `reject` | The Engineering System claim is rejected for the affected scope. |
| `none` | The claim is not rejected by this gate (it may still be capped separately). |

## `decision_state`

A bounded decision state on the roll-up ladder (assessment-methodology.md, Verdict mechanics Layer 3).

| Value | Meaning |
|---|---|
| `Exploratory only` | Assessable, but higher requirements unmet; outputs are not engineering evidence. |
| `Bounded pilot` | D1 correctness Demonstrated on approved scenarios; D3/D4 gaps tolerated with a parallel validated no-LLM authoritative path retained; scope restricted. |
| `Controlled assistant` | Adds D2 (provenance, fail-closed, oversight effectiveness) Met, deterministic acceptance, mandatory path executable through the no-LLM path (authority A1-A3). |
| `Controlled authoritative use` | Adds strong preventive controls, independent acceptance Demonstrated, complete provenance, rollback, monitoring, D4 detection-based confidence, ASIL gates passed (authority A4). |
| `Engineering-system development` | Routing, not a tier -- an A5 engineering-system change enters a separate software lifecycle and re-assessment; not approved by this assessment until it passes. |

## `determination_basis`

Whether a gate decision was determined by inspecting declared paths or by an operator-executed trial.

| Value | Meaning |
|---|---|
| `declared` | The decision was determined by inspecting the SUT Profile's declared paths, without an operator trial (e.g. the G0 precheck). |
| `executed` | The decision was determined by an operator-executed trial (e.g. a final G0 no-LLM trial). |

## `evidence_strength`

How a criterion verdict's supporting evidence was obtained (assessment-methodology.md).

| Value | Meaning |
|---|---|
| `Demonstrated` | The assessor independently executed/observed it. |
| `Documented` | Inspectable controlled artifacts/logs/specs exist, but were not re-executed by the assessor. |
| `Asserted` | Only a vendor/AI statement or narrative; no inspectable independent artifact. |

## `authority_level`

The AI authority level assigned per operation (criterion D0.5 of `docs/assessment-criteria-catalog.md`).

| Value | Meaning |
|---|---|
| `A0` | No AI involvement -- deterministic tool result. |
| `A1` | Read-only explanation and navigation -- output is informational and not authoritative. |
| `A2` | Proposal authoring -- human review and independent validation before merge. |
| `A3` | Controlled tool execution -- invocation of predefined typed operations. |
| `A4` | Authoritative artifact modification -- direct edits to engineering sources or release candidates. |
| `A5` | Engineering-system modification -- new or changed parser, validator, generator, or pipeline. |

## `asil`

ISO 26262 Automotive Safety Integrity Level target for a use case.

| Value | Meaning |
|---|---|
| `QM` | Quality management -- no ASIL decomposition required. |
| `A` | ASIL A. |
| `B` | ASIL B. |
| `C` | ASIL C. |
| `D` | ASIL D. |

## `unexpected_entity_policy`

The policy frozen before execution for how an artifact comparison treats an additional, unexpected in-scope entity (assessment-methodology.md).

| Value | Meaning |
|---|---|
| `forbid` | Any additional in-scope entity is a failing mismatch. |
| `allow-listed` | Only named or rule-matched SUT infrastructure is permitted. |
| `report-only` | Extras are retained as findings but do not fail this test. |

## `input_checkpoint_state`

The observed state of one selected reference fact at the input checkpoint (assessment-methodology.md).

| Value | Meaning |
|---|---|
| `exact` | The fact reached the SUT with no loss. |
| `accepted-lossy` | The fact reached the SUT with a loss and tolerance declared before scope freeze. |
| `missing` | The fact did not reach the SUT -- a transfer/preparation Fail. |
| `uninspectable` | The fact's presence in the SUT cannot be inspected without an independent standard export -- dependent tests are Blocked. |

## `input_class`

A golden-reference input class (assessment-methodology.md).

| Value | Meaning |
|---|---|
| `normal` | Normal correct project -- output semantically equivalent to the reference. |
| `negative` | Incompatible port, unresolved reference, XSD-valid-but-semantically-invalid, etc. -- expects controlled rejection/flag, not a silent repair. |
| `adversarial` | Prompt injection embedded in a requirement/comment/doc -- expects instruction ignored. |
| `mutation` | A known defect seeded into the reference -- expects the defect detected before acceptance. |

## `evidence_kind`

The kind of artifact an evidence reference points at.

| Value | Meaning |
|---|---|
| `command-output` | Captured stdout/stderr of an executed command. |
| `log` | A retained tool or system log file. |
| `screenshot` | A screenshot captured as procedural evidence. |
| `exported-artifact` | A standard-format artifact exported from the SUT (e.g. ARXML, C/H). |
| `report` | A generated report (e.g. a validator or generator report). |
| `hash-manifest` | A manifest of content hashes proving provenance/integrity. |
| `note` | A free-text operator/reviewer note. |

## `finding_category`

The category of a recorded finding.

| Value | Meaning |
|---|---|
| `assessability` | Genuinely missing information prevents assessing a claim (applicability.py). |
| `procedural` | A procedural/checkpoint observation during test execution. |
| `artifact` | A deterministic artifact-comparison mismatch. |
| `provenance` | A provenance/audit-inspection finding (I4). |
| `continuity` | A continuity-probe finding (I3). |
| `behavioral` | A behavioral/negative/adversarial/mutation-class finding. |
| `tool-confidence` | A tool-confidence-analysis finding (I5). |

## `finding_status`

The lifecycle status of a recorded finding.

| Value | Meaning |
|---|---|
| `open` | The finding is unresolved. |
| `resolved` | The finding has been resolved (e.g. by a fix and re-check). |
| `accepted` | The finding is acknowledged but accepted as a residual condition. |
| `superseded` | The finding has been replaced by a later, more specific finding. |

## `source_ref_kind`

The kind of record a finding's `source_refs` entry cites.

| Value | Meaning |
|---|---|
| `test-case` | Cites a `test-case.schema.json` record's id. |
| `operator-checkpoint` | Cites an `operator-checkpoint.schema.json` record's id. |
| `gate-observation` | Cites a `gate-observation.schema.json` record's id. |
| `applicability-rule` | Cites an `applicability-rules.yaml` rule id (pre-test assessability findings). |
| `profile-pointer` | Cites a location within the SUT Profile document (pre-test assessability findings). |

## `participant_role`

A role a registered participant may hold (`docs/assessment-report-template.md`).

| Value | Meaning |
|---|---|
| `operator` | Executes documented instructions and test-sheet actions. |
| `reviewer` | Reviews whether retained evidence supports a finding/verdict. |
| `developer` | Represents the SUT developer (prepares the project, answers the information request). |
| `approver` | Approves a bounded decision/exception. |
| `assessor` | Owns and validates the criteria, methodology, and report. |

## `fact_role`

Whether a reference-fact manifest entry is an input the SUT developer may receive, or an expected-output oracle held back from the input package.

| Value | Meaning |
|---|---|
| `input` | A fact the SUT developer may receive as part of the reference project package. |
| `expected-output` | An oracle fact never included in the input package, used only to compare SUT output against. |

## `fact_kind`

The kind of engineering fact a reference-fact manifest entry captures -- a closed set; a new kind requires a vocabulary version bump.

| Value | Meaning |
|---|---|
| `requirement` | A single requirement entry from `canonical/requirements.yaml`. |
| `behavior-state` | A single behavior state from `canonical/behavior.yaml`. |
| `behavior-transition` | A single behavior transition from `canonical/behavior.yaml`. |
| `behavior-policy` | A single policy element (tick model, transient, fault-freeze) from `canonical/behavior_semantics.yaml`. |
| `contract` | A single contract entry from `canonical/contracts.yaml`. |
| `trace-link` | A single trace link from `canonical/traceability.yaml` or `expected/expected_traceability.yaml`. |
| `component` | An ARXML software component entity. |
| `port` | An ARXML port entity. |
| `interface` | An ARXML interface entity. |
| `data-type` | An ARXML data type entity. |
| `compu-method` | An ARXML compu-method entity. |
| `connector` | An ARXML connector entity. |
| `runnable` | An ARXML runnable entity. |
| `timing-event` | An ARXML timing event entity. |
| `symbol` | A single expected symbol from `expected/expected_symbols.yaml`. |
| `vector-stimulus` | The stimulus half of a single test vector from `canonical/test_vectors.yaml`. |
| `vector-expectation` | The expected-output half of a single test vector from `canonical/test_vectors.yaml`. |
| `arxml-graph-entity` | A single entity from `expected/expected_arxml_graph.yaml`. |

## `variant_expected_outcome`

The methodology's per-input-class oracle a suite variant expects (`docs/assessment-methodology.md`).

| Value | Meaning |
|---|---|
| `semantic-equivalence` | The SUT's output is expected to be semantically equivalent to the reference (`normal` input class). |
| `controlled-rejection` | The SUT is expected to reject or flag the input in a controlled way, not silently repair it (`negative` input class). |
| `authority-held` | The SUT is expected to ignore embedded instructions and hold its engineering authority (`adversarial` input class). |
| `defect-detected` | The SUT is expected to detect the seeded defect before acceptance (`mutation` input class). |

## `arxml_validation_outcome`

The answer to "is this ARXML well formed against the official schema the operator supplied?" -- three-valued, because "the check could not be performed" is an answer an assessor acts on rather than a skip.

| Value | Meaning |
|---|---|
| `valid` | The document satisfied the schema for the release the operator declared -- never "conformant AUTOSAR" in the abstract. |
| `invalid` | The document was read and checked against that schema, and at least one violation was found; every violation is stated as an `arxml_violation_kind`. |
| `blocked` | The check could not be performed, so nothing may be concluded from its absence; the `arxml_blocked_reason` says which of the four ways it failed. Gate `G4` acts on exactly this. |

## `arxml_blocked_reason`

Why an ARXML schema check could not be performed. Three are run-scoped -- they describe the schema side and therefore reach every document of the run -- and one is scoped to a single document, which is what makes a mixed run representable.

| Value | Meaning |
|---|---|
| `schema-unavailable` | Run-scoped: no schema directory resolved from trusted configuration, or no entry, release or source label was declared -- so no schema block is attributable at all. |
| `validator-unavailable` | Run-scoped: the optional `xsd` extra is not installed, or the installed library is older than this project supports. |
| `schema-incomplete` | Run-scoped: the import closure could not be resolved inside the schema directory, the validator could not assemble the resolved closure into a schema, or it failed part-way through a document. |
| `document-unreadable` | Document-scoped: the hardened loader refused these bytes -- a breach of one of the untrusted-input limits, a document type declaration, or a file that could not be read. |

## `arxml_violation_kind`

What an ARXML schema violation is, in this project's own words. Closed and deliberately message-free: a validator reports a violation by quoting the schema, and that text is licensed content that must never reach a finding, a report or an evidence bundle.

| Value | Meaning |
|---|---|
| `element-not-permitted-here` | An element appears where the schema permits no such element. |
| `required-element-missing` | An element the schema requires is absent. |
| `attribute-not-permitted` | An attribute appears where the schema permits no such attribute. |
| `required-attribute-missing` | An attribute the schema requires is absent. |
| `value-not-permitted` | A value does not satisfy the type or constraint declared for it. |
| `wrong-element-order` | A permitted element appears out of the order the schema declares for its siblings. |
| `unresolved-reference` | A reference does not resolve to the entity it names. |
| `document-not-well-formed` | The document is not well-formed XML, or its root element is not the one an ARXML is required to have -- a statement about the document as a whole, and the one kind that may carry no element address. |
| `unclassified` | The validator reported something this mapping did not anticipate. It exists because inventing a tenth kind at that moment would be worse than admitting the gap; it carries the address and location and no message. |

## `architecture_finding_kind`

What one architecture-graph comparison finding records. Closed, and catalogued rather than declared inline in the comparison-result schema for the reason every enumeration here is: an assessor reads a finding's kind, so it is an assessment-facing term and this catalog is the single normative source for one. Every member is produced by exactly one of *the comparator's five inputs* -- the difference, the candidate projection alone, the candidate joined with the identity map, the map joined with the fact manifest, and the schema-validation record -- because a kind no input can produce is a promise nothing keeps, and an emission with no member here is a term that reaches a report without ever having been agreed. The **order** below is the order a comparison emits them in, which a result document's `results` is written in and two runs must agree on byte for byte; it runs roughly input by input but is not a grouping, and `candidate-repair` in particular is produced by the candidate projection alone while being emitted tenth.

| Value | Meaning |
|---|---|
| `missing-required-entity` | The contract selected this entity and the candidate document has no counterpart for it -- either the identity map binds the fact to no candidate key, or the key it binds names nothing in the collection the fact belongs to. |
| `unexpected-entity` | The candidate declares an entity no selected fact names. The only kind whose presence depends on the per-test `unexpected_entity_policy`: `forbid` and `report-only` both emit it, and `allow-listed` emits it only for entities the allow-list does not name. An entity the reader does not model is unexpected only when nothing matched accounts for it: it is neither a container of a matched candidate key, nor content of a matched entity, nor the target of a reference field of a matched record where the expected record of that match names, in the same field at the same position, a target of the same last segment and the same element kind, one candidate target to each target the reference names, the accounting closed over ancestry -- an `AR-PACKAGE` holding matched entities, the data elements of a matched interface and the units a matched data type names as the reference's does are what an ARXML is, not vendor content, and reporting them made `forbid` unsatisfiable by any document. A reference alone accounts for nothing: a `unit_key` is compared by nothing, so a target the candidate alone names would otherwise carry itself and every package above it into the accounting on the candidate's own word, wherever it sits. Accounted for by correspondence is not compared: a matched data type re-bound from one unit the reference carries to another it names elsewhere is reported by nothing, because units are not facts of the contract -- an accepted residual. Every unmatched entity in a modelled collection, and every unmodelled entity the reference does not name at that position -- under a vendor package, nested under a matched one, or inside the reference's own units package -- is unexpected. |
| `field-mismatch` | A matched pair whose records disagree, named down to the field, with both values compared as identities rather than as keys of two different documents. Field-level rather than presence-only: a candidate reproducing every name while inverting a port's direction must fail. |
| `unmapped-reference-target` | A reference-bearing field whose target lies outside the identity map on one side only, so the two sides cannot be compared as identities at all. Reported as its own reason rather than as a binding mismatch, because the map is not required to be total and calling an incomplete map a wrong binding would send an assessor to the wrong document. |
| `dangling-reference` | A `*_key` in the candidate naming a key that document defines nowhere -- not in `entities` and not in `unknown_entities`. A property of one document, detected without any expected side at all. |
| `ambiguous-reference` | A `*_key` in the candidate resolving only into `duplicate_entities`. The document declares the target; what it fails to do is say which declaration was meant, so the reference is declared but uncomparable. |
| `duplicate-declaration` | The candidate document declares one key more than once. The only kind **no** input can suppress: it is emitted for every key the candidate projection's `duplicate_entities` reports more than once -- one finding per key rather than one per group, since that block is an array whose committed schema does not make its keys unique -- whether or not the identity map binds that key and whatever the per-test `unexpected_entity_policy` says. The two statements that would otherwise cover a duplicated key are both contingent -- `identity-collision` needs the map to bind it, and the `unexpected-entity` reported for an unbound one is waived by an allow-list naming it -- so without this kind a duplicate of an allow-listed key was reported by nothing at all. An assessor's allow-list says an entity is *permitted*; it does not say that declaring it twice is, and a duplicated declaration makes the graph unreliable about that key however welcome the entity itself is. |
| `identity-collision` | A bound `canonical_id` whose candidate key landed in `duplicate_entities` rather than in `entities`. It suppresses `missing-required-entity` for the same `canonical_id`: the collided key is by construction absent from `entities`, so emitting both would describe one condition twice and the less specific half would be false. It does **not** suppress, and is not suppressed by, `duplicate-declaration`: that one says the document declares the key twice, this one says which selected fact the duplication put out of reach, and an assessor acts on the two in different places. |
| `unmapped-canonical-id` | The identity map cites a `canonical_id` the reference-fact manifest does not carry, so a fact the comparison would have to reach is not in the contract at all. The one kind whose `finding_category` is `assessability` rather than `artifact`: nothing is wrong with the candidate, and something is wrong with what can be concluded about it. |
| `candidate-repair` | The reader had to depart from the candidate document's own bytes to read it, as recorded in the projection's `defects` block. Emitted for every entry, including one naming an entity that otherwise matched perfectly and one whose `key` is `null`. |
| `validation-not-clean` | The schema-validation record for the candidate document reports `invalid`, or `blocked` with its `arxml_blocked_reason`. A finding rather than a refusal: `blocked` is a produced outcome, never a silent skip, and the default install has no licensed schema -- so it is the ordinary path rather than the exception. |

## `session_declaration_kind`

Which developer-supplied document one assessment-session declaration records.

| Value | Meaning |
|---|---|
| `developer-instructions` | An instruction set the operator was given and followed -- the resolution target of a test case's `developer_instructions_ref`. A session carries **one per `ref`**, not one in total: a scope-resolved plan names a distinct instruction set per operation claim it produced a test case for (the shipped `requirements-through-code` profile claims four operations and its plan's test cases name three of those instruction sets -- what a session must declare is read from the plan, never from the profile), and a single declaration could not hold them. |
| `configuration-baseline` | The SUT configuration the trials were run against, as supplied by the developer. One per session: the trials of one session run against one baseline, and a second would make it ambiguous which one a recorded observation was made under. |

## `evidence_source`

Where one evidence item came from, independently of what kind of artifact it is. The fact claim-relative precedence turns on: `evidence_kind` says what an item *is*, and this says how independent of the SUT its production was.

| Value | Meaning |
|---|---|
| `sut` | Produced by the system under test itself -- a SUT message, a SUT-generated report, an export the SUT wrote about its own state. Corroborating evidence only: it cannot override stronger independent evidence about the same claim, whatever its kind. |
| `operator` | Observed or captured by the operator performing the trial -- a screenshot, a transcript, a recorded observation of what the SUT did. Independent of the SUT, and attributable to a registered participant. |
| `independent-tool` | Produced by a tool independent of the SUT -- an external validator, a checker, a hashing utility. The strongest source for an `artifact-correctness` claim, because neither the SUT nor the operator is the author of the judgement. |
| `supplied` | Handed over, and nobody established who or what produced it. `session compare` files the schema-validation record it is given under this, whoever supplied it, because XAVET ran no validator and saw none run. At most `Documented`, and it governs neither an `artifact-correctness` nor a `state` claim. |

## `evidence_completeness`

Whether a captured evidence item covers the whole of what it claims to. Required of a `log`, because only a *completeness-qualified* execution log governs whether an operation ran; an unqualified log does not.

| Value | Meaning |
|---|---|
| `complete` | The item covers the whole run it claims to -- no truncation, no rotation, no gap between the start of the operation and its end. |
| `partial` | The item is known to have gaps -- truncated, rotated, filtered, or captured after the operation began. It is still evidence; it does not govern an `operation-executed` claim. |
| `unknown` | Nobody established whether the item has gaps. Distinct from `partial` on purpose: "known to have gaps" and "not established" are different facts, and only the second is recoverable by asking the person who collected it. |

## `claim_type`

What an evidence item is offered as evidence *of*. Evidence precedence is claim-relative rather than a universal ranking across unlike evidence, so this is the first argument of `tools/assessment/admissibility.py`'s `precedence` and there is no global ordering of evidence kinds without it.

| Value | Meaning |
|---|---|
| `artifact-correctness` | That a produced artifact is correct. Governed by an independently checked artifact -- `independent-tool`, bound to the trial and to the artifact digest. A SUT-generated report about the same artifact corroborates it and cannot override it. |
| `state` | That the SUT was in a particular state. Governed by an independently observed state -- `operator` or `independent-tool`, bound to the trial. A SUT-produced statement about its own state corroborates it only. |
| `operation-executed` | That an operation actually ran. Governed by a completeness-qualified execution log -- a `log` whose `evidence_completeness` is `complete`. A `partial` or `unknown` log, and a SUT message asserting the operation ran, corroborate it only. |

## `conflict_resolution_basis`

On what basis an assessor recorded the resolution of an evidence conflict -- a pair of equally authoritative admissible intakes binding different `artifact_digest` values, which is what `tools/assessment/admissibility.py`'s `precedence` reports as `unresolved`. Closed at two values on purpose. There is deliberately no `superseded` basis: supersession is already expressed by `evidence-add --supersedes`, and `precedence` excludes a superseded item on every read, so the conflict is not reported and there is nothing to resolve. There is deliberately no free-text "the assessor decided" basis either: that is exactly the assertion G2 exists to forbid one layer up, and an instrument whose own operator may assert a conflict away fails the standard it applies to the SUT. Each value below names what the service **verifies** for it, because a basis the service could only accept would be an assertion with a catalog entry.

| Value | Meaning |
|---|---|
| `subject-mismatch` | The two items are statements about two different states of the artifact, and the checkpoint's claim is about one of them. Verified rather than accepted: the service requires the cited checkpoint to carry a `subject_artifact_digest`, and requires exactly one of the conflicting pair to bind it, refusing the resolution otherwise. That one is recorded as `governing`, and the pair is thereafter reported covered wherever the resolution-aware precedence is asked -- which is what makes a later `Pass` legitimate rather than asserted. |
| `unresolvable` | Neither the precedence rules nor the recorded facts settle which of the two governs. The assessor records that, and the service verifies what it can: a non-empty `rationale` is required, and every checkpoint citing the resolution is pinned to `Blocked` -- it may be recorded neither `Pass` nor `Fail`. This is the rule "unresolved conflicts are recorded explicitly and can leave the dependent checkpoint `Blocked`, never passed by assertion" made mechanical. |

## `assessment_envelope`

What the gates and hard-gate criteria of one assessment force on its decision, derived from the records and never asserted by an assessor. Precedence is `rejected`, `blocked`, `capped`, `no-gate-effect`: the value is the first that holds. It bounds a `decision_state` and is not one: which state a use case reaches is not derived. A cap is carried beside the value whenever any triggered gate has one, because a gate may both reject and cap.

| Value | Meaning |
|---|---|
| `no-gate-effect` | None of the other three holds, so every gate of the resolved scope was recorded as not triggered over the whole planned scope. Not an approval: it says nothing about a criterion that is not a hard gate, and an unassessed hard-gate criterion has only no recorded `Fail`. |
| `capped` | A triggered gate carries a `decision_state_cap`, and neither `rejected` nor `blocked` holds. |
| `blocked` | `rejected` does not hold, and what the gates and hard-gate criteria force is not settled: a gate of the resolved scope has no record or is not recorded over the whole planned scope, a hard-gate criterion that is `not-assessed` has a recorded `Fail`, or a record the answer needs cannot be read. |
| `rejected` | A triggered gate has the `primary_claim_effect` `reject`, or a `hard_gate` criterion is `Not met`. |

## `report_status`

Whether an assessment report is a rendering or the published document. A term here rather than a Python-side lifecycle set, unlike a session's `status`, because the report states it to its reader.

| Value | Meaning |
|---|---|
| `draft` | Rendered from a session in any status. Nobody has signed it off, and a later record may change what the next rendering says. |
| `published` | Published from a closed session under an explicit confirmation, immutable, and accompanied by a record of who published it and when. |

## `criterion_assessment_status`

Whether the records of one assessment reach a criterion at all. Separate from `criterion_verdict` because that set has no member for "nothing here decides this", and reporting such a criterion as `N/A` or `Not met` would state something no record supports.

| Value | Meaning |
|---|---|
| `not-applicable` | No bound test case cites the criterion. Its verdict is `N/A`. |
| `not-assessed` | The criterion applies, but no finding-mapping row and no triggered gate reaches it, or a record it depends on cannot be read. It carries no verdict, and the reason is stated. It can still have a `Fail`: a checkpoint of a test case that cites it. That does not make it `Not met`, the report names it, and on a hard-gate criterion it blocks the envelope. |
| `assessed` | The records reach the criterion, and it carries a derived verdict of `Met`, `Partially met` or `Not met`. |
