# SUT Developer Information Request

**Catalog:** `information-request` v0.1.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/information-request.yaml`. Every leaf field of `tools/assessment/schemas/sut-profile.schema.json` is covered here by a question's `schema_pointer`, or is listed in that catalog's `coverage_exceptions` with a written justification -- see `tools/assessment/tests/test_information_request_coverage.py`.

`schema_pointer` and `profile_path_template` both locate the same SUT Profile field; `profile_path_template` is the JSONPath-flavoured form for a person filling out an actual profile document.

## Questions

### `profile_id`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `profile_id` | Assign a short, stable, unique identifier for this SUT Profile (used to cross-reference it from evidence, findings, and gate observations). | yes | `/profile_id` |

### `sut_identity`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `sut_identity.name` | What is the SUT's name? | yes | `/sut_identity/name` |
| `sut_identity.vendor` | Who is the SUT's vendor or maintaining organization, if applicable? | no | `/sut_identity/vendor` |
| `sut_identity.version` | What version/release of the SUT is being assessed? | no | `/sut_identity/version` |
| `sut_identity.description` | Provide a short free-text description of what the SUT is. | no | `/sut_identity/description` |

### `configuration_baseline`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `configuration_baseline.summary` | Summarize the frozen configuration baseline (model/tool versions, settings, prompts, plugin set) the assessment will be run against. | yes | `/configuration_baseline/summary` |
| `configuration_baseline.items` | List the individual configuration items (versions, settings, prompt files, plugins, etc.) that make up the baseline. | no | `/configuration_baseline/items[]` |

### `system_boundary`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `system_boundary.summary` | Summarize the SUT's system boundary: what is inside the assessed system versus external to it. | yes | `/system_boundary/summary` |
| `system_boundary.items` | List the individual components, services, or integrations that are explicitly inside (or explicitly excluded from) the system boundary. | no | `/system_boundary/items[]` |

### `use_cases`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `use_cases.use_case_id` | Assign a short, stable identifier for this use case. | yes | `/use_cases[]/use_case_id` |
| `use_cases.title` | What is this use case called? | yes | `/use_cases[]/title` |
| `use_cases.lifecycle_stage` | Which engineering lifecycle stage does this use case belong to (e.g. requirements authoring, architecture design, implementation)? | yes | `/use_cases[]/lifecycle_stage` |
| `use_cases.users` | Who are the intended users of this use case (roles, not individual names)? | yes | `/use_cases[]/users[]` |
| `use_cases.inputs` | What inputs does this use case consume? | yes | `/use_cases[]/inputs[]` |
| `use_cases.outputs` | What outputs does this use case produce? | yes | `/use_cases[]/outputs[]` |
| `use_cases.consequence_of_error` | What is the consequence if this use case's output is wrong and the error goes undetected? | yes | `/use_cases[]/consequence_of_error` |
| `use_cases.target_asil` | What ASIL (or QM) is this use case's output ultimately intended to support? | yes | `/use_cases[]/target_asil` |
| `use_cases.prohibited_uses` | Are there any explicitly prohibited uses for this use case (things it must never be used for)? | yes | `/use_cases[]/prohibited_uses[]` |

### `authority_map`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `authority_map.use_case_ref` | For each declared (use case, layer, operation) combination: which use case does this authority entry apply to? | yes | `/authority_map[]/use_case_ref` |
| `authority_map.layer` | For each declared (use case, layer, operation) combination: which engineering layer does this authority entry apply to? | yes | `/authority_map[]/layer` |
| `authority_map.operation` | For each declared (use case, layer, operation) combination: which operation does this authority entry apply to? | yes | `/authority_map[]/operation` |
| `authority_map.authority_level` | For each declared (use case, layer, operation) combination: what authority level does the AI model/agent hold (e.g. suggest-only vs. autonomous act)? | yes | `/authority_map[]/authority_level` |

### `ownership_map`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `ownership_map.summary` | Summarize who owns/approves changes produced through the SUT (roles and responsibilities). | yes | `/ownership_map/summary` |
| `ownership_map.items` | List the individual ownership/approval assignments. | no | `/ownership_map/items[]` |

### `authoritative_sources`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `authoritative_sources.summary` | Summarize where authoritative engineering facts live (e.g. version-controlled repositories, not chat/agent memory). | yes | `/authoritative_sources/summary` |
| `authoritative_sources.items` | List the individual authoritative source locations (repositories, databases, document stores). | no | `/authoritative_sources/items[]` |

### `ai_model_agent_boundary`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `ai_model_agent_boundary.summary` | Summarize the boundary between the AI model/agent and the deterministic tooling around it: what the model decides versus what deterministic code enforces. | yes | `/ai_model_agent_boundary/summary` |
| `ai_model_agent_boundary.items` | List the individual model/agent-vs-deterministic-tooling boundary points. | no | `/ai_model_agent_boundary/items[]` |

### `deterministic_validators`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `deterministic_validators.summary` | Summarize what deterministic (non-model) validators exist to check the AI model/agent's output. | yes | `/deterministic_validators/summary` |
| `deterministic_validators.items` | List the individual deterministic validators (linters, schema checkers, compilers, test suites, etc.). | no | `/deterministic_validators/items[]` |

### `failure_behavior_notes`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `failure_behavior_notes.summary` | Summarize how the SUT behaves when an input, tool, or model service is unavailable or a validator fails -- does it fail closed? | yes | `/failure_behavior_notes/summary` |
| `failure_behavior_notes.items` | List the individual documented failure-behavior notes (one per known failure mode). | no | `/failure_behavior_notes/items[]` |

### `evidence_log_accessibility`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `evidence_log_accessibility.summary` | Summarize how an operator can access the evidence log / run history produced by the SUT (exportable, inspectable, or not). | yes | `/evidence_log_accessibility/summary` |
| `evidence_log_accessibility.items` | List the individual evidence log access points or export mechanisms. | no | `/evidence_log_accessibility/items[]` |

### `recovery_and_reproducibility`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `recovery_and_reproducibility.summary` | Summarize how a workflow run through the SUT can be reproduced from a clean/frozen baseline. | yes | `/recovery_and_reproducibility/summary` |
| `recovery_and_reproducibility.items` | List the individual recovery/reproducibility mechanisms (e.g. seed control, cache clearing, snapshot restore). | no | `/recovery_and_reproducibility/items[]` |

### `identity_conventions`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `identity_conventions.summary` | Summarize the identity/naming conventions the SUT relies on (ids, symbol names, traceability keys). | yes | `/identity_conventions/summary` |
| `identity_conventions.items` | List the individual identity/naming conventions. | no | `/identity_conventions/items[]` |

### `licenses_and_dependencies`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `licenses_and_dependencies.summary` | Summarize the SUT's licensing terms and third-party/model dependencies relevant to the assessment. | yes | `/licenses_and_dependencies/summary` |
| `licenses_and_dependencies.items` | List the individual licenses and third-party/model dependencies. | no | `/licenses_and_dependencies/items[]` |

### `layers`

| Field id | Question | Mandatory | Schema pointer |
|---|---|---|---|
| `layers.layer` | Which engineering layer does this claim cover (e.g. requirements, architecture, implementation)? | yes | `/layers[]/layer` |
| `layers.operations.operation` | Which operation on this layer are you claiming support for (e.g. create, edit, validate, generate)? | yes | `/layers[]/operations[]/operation` |
| `layers.operations.applicable` | Is this operation actually applicable to your SUT (does it exist at all), or is it out of scope? | yes | `/layers[]/operations[]/applicable` |
| `layers.operations.mandatory` | Is this operation mandatory for at least one of your declared use cases, or merely optional/convenience? | yes | `/layers[]/operations[]/mandatory` |
| `layers.operations.use_case_refs` | Which declared use case(s) does this operation claim serve? (Required once the operation is applicable.) | no | `/layers[]/operations[]/use_case_refs[]` |
| `layers.operations.instructions_ref` | Where can the operator find the authoritative developer instructions for invoking this operation? (Required once the operation is applicable.) | no | `/layers[]/operations[]/instructions_ref` |
| `layers.operations.import_export_formats` | What import/export formats does this operation support, if any? | no | `/layers[]/operations[]/import_export_formats[]` |
| `layers.operations.unsupported_or_lossy_transformations` | Are there any known unsupported or lossy transformations for this operation? | no | `/layers[]/operations[]/unsupported_or_lossy_transformations[]` |
| `layers.operations.paths.path_id` | Assign a short, stable identifier for this invocation path. | yes | `/layers[]/operations[]/paths[]/path_id` |
| `layers.operations.paths.path_class` | What class of path is this (mandatory-no-llm, optional-ai-assisted, interactive-convenience, experimental-ai-dependent)? | yes | `/layers[]/operations[]/paths[]/path_class` |
| `layers.operations.paths.entrypoint` | What is the concrete entrypoint (command, menu item, API) an operator uses to invoke this path? | yes | `/layers[]/operations[]/paths[]/entrypoint` |
| `layers.operations.paths.tool_ref` | Which specific tool/binary/service implements this path? | yes | `/layers[]/operations[]/paths[]/tool_ref` |

## Coverage exceptions

None as of this catalog version -- every `sut-profile.schema.json` leaf field is directly question-covered.
