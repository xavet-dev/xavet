# The `xavet` command line: reference

This document is for lookup: every command, its options, its output, the files it writes and the rules it applies.
How to conduct an assessment is in the [user guide](user-guide.md), which also explains the terms. The method, its
gates and its verdict rules are in [`assessment-methodology.md`](assessment-methodology.md).

## 1. The program

The package installs the command `xavet`. `python -m tools.assessment.workbench.cli.main` does the same.

A command works on one of two kinds of directory. In a **workspace** a plan is prepared and frozen. In a **session**
an assessment against that plan is conducted. The `arxml` commands use neither: they read the files that you name.

The same services are available to other programs over the `xavet/1` protocol
([`assessor-workbench-protocol.md`](assessor-workbench-protocol.md)), but only for five commands that read a workspace.
The `data` trees of section 4.2 and the issue codes of section 5.3 are the same there. One thing differs: the command
line turns a relative `--workspace` into an absolute path, and the protocol does not.

## 2. Directories and files

### 2.1 A workspace

```text
<workspace>/
  workspace.yaml              the manifest: version, status, tracked objects, last operation
  intake/                     the imported SUT profile
  reference/                  the imported reference material, of either intake mode
  generated/                  the six documents of `plan build`
  reviews/                    the review records
  audit/audit-log.jsonl       one JSON object per line; lines are only added
  frozen/                     the published plan and freeze-record.json; made by `plan freeze`
  .workspace.lock             present while a command writes
  .frozen-staging-<random>/   left over when a freeze was killed
```

| Tracked object | File | Written by |
| --- | --- | --- |
| `sut_profile` | `intake/sut_profile-<digest>.json` | `intake import-profile` |
| `reference_material` | `reference/reference_material-<digest>.json` | `intake import-reference` |
| `assessment_plan`, `reference_input_manifest`, `reference_input_payload`, `operator_test_sheet`, `control_point_list`, `evidence_request` | `generated/<name>-<digest>.json` | `plan build` |
| `review_record` | `reviews/<review id>-<digest>.json` | `plan review --confirm` |

`review_record` names the latest review. The files in `frozen/` are not tracked objects. `frozen/freeze-record.json`
lists them, with `freeze_id`, `frozen_at`, `actor`, `profile_id`, `review_id`, `content_hashes` and
`freeze_operation`.

### 2.2 A session

```text
<session>/
  session.yaml                the manifest: version, session id, status, plan binding, tracked objects,
                              last operation
  participants/               the participant register
  declarations/               each declaration and a copy of the declared file
  trials/                     the trial records
  evidence/                   each intake record and a copy of the file
  checkpoints/                the input checkpoint (icp-...) and the checkpoints (chk-...)
  resolutions/                the resolutions of evidence conflicts
  gates/                      the gate records
  comparisons/                the comparison records
  audit/audit-log.jsonl       as in a workspace
  report/                     made by `session report --publish --confirm`
    assessment-report.json
    assessment-report.md
    report-record.json        who published, when, and the digests of the other two
  .workspace.lock             present while a command writes
  .report-staging-<random>/, .comparison-staging-<random>/   left over when a command was killed
```

`plan_binding` in `session.yaml` names the frozen plan: `freeze_id`, `frozen_at`, `frozen_by`, `profile_id`,
`review_id`, `content_hashes` (the digests of the six documents), `source_root` (the absolute path of the workspace),
`bound_at` and `bound_by`. The session holds no copy of the plan. Every command that needs it reads it from
`source_root` and compares the bytes with the digest. A file that was only re-indented is refused too.

The ids of a session begin with `ses-` (session), `reg-` (register), `dec-` (declaration), `tri-` (trial), `evi-`
(evidence), `icp-` (input checkpoint), `chk-` (checkpoint), `res-` (resolution), `gob-` (gate record), `cmp-`
(comparison) and `rpt-` (report).

### 2.3 How records are kept

- **The name of a file holds the digest of its content.** Every read computes the digest again and refuses a mismatch
  (`content-hash-mismatch`). The digest of a record is that of its JSON content; the digest of a copied file is that of
  its bytes.
- **Nothing is overwritten.** A changed record is a new file beside the old one, and the manifest then names the new
  one. A file that no manifest names is not read.
- **Each command that writes makes one commit:** it replaces the manifest and then adds one entry to the audit log,
  with `event_id`, `event_type`, `occurred_at`, `actor` and `detail`. If it is killed between the two steps, the next
  command that writes refuses with `unaudited-prior-operation` until `repair` has run.
- **One command writes at a time.** The lock file names the process, the computer and the time. The lock of a dead
  process on the same computer is removed by the next command that writes. Any other lock is refused at once, without
  waiting. Commands that only read take no lock.
- **Staging directories** and files that no manifest names are harmless. You can delete a staging directory while no
  command is running.
- The manifests are YAML, but they may hold only what JSON can hold. Do not edit them.

## 3. Life cycles

### 3.1 The status of a workspace

| Status | Reached by |
| --- | --- |
| `new` | `workspace init` |
| `intake-complete` | `intake import-profile` |
| `reference-complete` | `intake import-reference` |
| `validated` | reserved; no command writes it |
| `plan-generated` | `plan build` |
| `reviewed` | `plan review --confirm` |
| `frozen` | `plan freeze --confirm`; final |

Importing or building again moves the status back, so a later step must be repeated. A frozen workspace refuses every
command that writes with `workspace-frozen`, except `plan freeze` and `workspace repair`.

### 3.2 The two intake modes

`intake import-reference` takes the facts in exactly one of two ways. Both modes first check that the contract
(`--rpc`) and the fact manifest describe the same reference at the same version, and that the digest in the contract
is the digest of the manifest file.

| | Source documents (`raw`) | Package (`materialized`) |
| --- | --- | --- |
| Options | `--source-docs-dir` | `--reference-manifest` and `--reference-payload` |
| Input | the reference's own documents and an `index.json` | a reference input package made for this profile |
| Facts from ARXML | not possible | already in the package |

- Both modes together, or neither, is a wrong command line (exit 2). Half of the package, or `--reference-payload`
  beside `--source-docs-dir`, is refused with `reference-mode-invalid` (exit 1).
- `index.json` is one JSON object. It maps the `source.path` of each document in the fact manifest to a file, relative
  to the directory. An entry that leads out of the directory is refused with `source-docs-path-escape`, and so is an
  `index.json` that is a link out of it.
- The import does not know which documents the profile needs. If one is missing, `plan build` reports it with
  `reference-input-build-failed`.

### 3.3 Review and freeze

`plan review` derives the test sheet, the control point list and the evidence request again from the plan and compares
them with the stored ones. It also checks the plan against the profile and the reference. With any issue, the plan
cannot be confirmed. Each confirmation makes a new review record, also for an unchanged plan.

`plan freeze` checks in this order and stops at the first failure: is the workspace already frozen; the documents; a
`frozen/` that is already there; the audit log; the status `reviewed`; the review record; the digests that were
reviewed (`stale-review`); and last `--confirm`. The published directory appears complete, in one step.

Freezing a frozen workspace again succeeds and writes nothing, with `idempotent: true`, if the documents are unchanged.
If they are not, it is refused with `freeze-conflict`, and the published plan stays as it is. There is no way to
unfreeze: make a new workspace.

### 3.4 The status of a session, and what freezes when

| Status | Reached by | Commands that write in this status |
| --- | --- | --- |
| `new` | `session init` | `add-participant`, `declare` |
| `declaring` | the first participant or declaration | `add-participant`, `correct-participant`, `declare`, `open` |
| `open` | `session open --confirm` | all recording commands, and `close` |
| `closed` | `session close --confirm`; final | `report --publish`, once |

`session repair` runs in every status, and so do the commands that only read. The recording commands are `trial-start`,
`trial-action`, `trial-close`, `evidence-add`, `input-checkpoint-start`, `input-fact`, `input-checkpoint-close`,
`checkpoint`, `evidence-resolve`, `gate-record` and `compare`.

| Act | What can no longer change |
| --- | --- |
| `session init` | the plan that the session is bound to |
| `session open --confirm` | the participants and the declarations |
| `session input-checkpoint-close` | the answers of this input checkpoint; a new one can replace it |
| `session trial-close --confirm` | the actions and the final state of the trial; a second attempt is a new trial |
| `session close --confirm` | everything recorded |
| `session report --publish --confirm` | the report; there is no second one |

- **Before the opening** `correct-participant` can change the name, the organization, the roles and the independence
  statement of a participant. It never changes an id and never removes a participant. For a wrong id, start a new
  session.
- **`session open` checks** the plan binding, the register with at least one participant, the configuration baseline
  and one instruction document for every `developer_instructions_ref` in the plan, and last `--confirm`. Opening an
  open session again succeeds and writes nothing.
- **Declaring again** replaces the baseline, or the instructions with the same `--ref`.
- **A session never goes back.** Its status is compared with the recorded operations. A status that was set back, for
  example by restoring an old `session.yaml`, is reported as `workspace-manifest-invalid` at `status`, and `repair`
  sets it right. A record made in a status that does not allow it is `operation-out-of-order`; for that there is no
  repair.
- **The remedy for a session closed in error** is a new session against the same frozen plan.

## 4. Commands

### 4.1 Global options

Every command accepts these options, before the group, after it, or after the command.

| Option | Meaning |
| --- | --- |
| `-w PATH`, `--workspace PATH` | The directory to work on: a session for the `session` commands, a workspace for the others. Default: the current directory. The `arxml` commands ignore it. |
| `--format {text,json}` | The output format (section 5.1). Default: `text`. |
| `-h`, `--help` | Show the options of a program, a group or a command, and exit with 0. |

Write the names of options in full. The parser also accepts the beginning of a name, but a later release can make that
ambiguous.

### 4.2 Commands and their `data`

How to read the tables: an option in square brackets may be left out. `…` means that the option can be repeated. Of
two options joined by "or", give one. "Writes" says whether the command changes the workspace or the session.

| Command | Options | Writes |
| --- | --- | --- |
| `workspace init` | `--actor` | yes |
| `workspace show` | none | no |
| `workspace validate` | none | no |
| `workspace repair` | `--actor`, [`--confirm`] | with `--confirm` |
| `intake import-profile` | `--profile`, `--actor` | yes |
| `intake import-reference` | `--fact-manifest`, `--rpc`, `--source-docs-dir` or `--reference-manifest`, [`--reference-payload`], `--actor` | yes |
| `intake show` | none | no |
| `scope show` | none | no |
| `plan build` | `--actor`, [`--detected-at`] | yes |
| `plan review` | [`--actor`], [`--confirm`] | with `--confirm` |
| `plan freeze` | `--actor`, [`--confirm`] | yes (needs `--confirm`) |
| `session init` | `--from-frozen`, `--actor` | yes |
| `session add-participant` | `--id`, `--name`, `--organization`, `--role` …, `--independent-of-vendor` or `--not-independent-of-vendor`, `--relationship-to-sut`, [`--independence-notes`], `--actor` | yes |
| `session correct-participant` | `--id`, [`--name`], [`--organization`], [`--role` …], [`--independent-of-vendor` or `--not-independent-of-vendor`], [`--relationship-to-sut`], [`--independence-notes`], `--actor` | yes |
| `session declare` | `--kind`, `--file`, [`--ref`], `--actor` | yes |
| `session open` | [`--confirm`], `--actor` | yes (needs `--confirm`) |
| `session trial-start` | `--test-case`, `--performed-by`, [`--note`], `--actor` | yes |
| `session trial-action` | `--trial`, `--action`, `--response`, `--performed-by`, [`--evidence` …], [`--note`], `--actor` | yes |
| `session trial-close` | `--trial`, `--final-state`, `--performed-by`, [`--deviation` …], [`--reviewed-by`], [`--execution-independent` or `--not-execution-independent`], [`--confirm`], `--actor` | yes (needs `--confirm`) |
| `session evidence-add` | `--kind`, `--file`, `--source`, `--collected-by`, [`--trial`], [`--completeness`], [`--artifact-digest`], [`--checkpoint`], [`--supersedes`], `--actor` | yes |
| `session evidence-show` | [`--trial`] | no |
| `session input-checkpoint-start` | `--performed-by`, [`--supersedes`], `--actor` | yes |
| `session input-fact` | `--canonical-id`, `--state`, `--inspection-method`, [`--expected-sut-id`], [`--mapping-rule`], [`--tolerance-claim`], [`--evidence` …], `--recorded-by`, [`--note`], `--actor` | yes |
| `session input-checkpoint-close` | `--actor` | yes |
| `session checkpoint` | `--trial`, `--control-point`, `--status`, `--claim-type`, `--performed-by`, `--recorded-by`, [`--evidence` …], [`--resolution` …], [`--subject-artifact-digest`], [`--reviewed-by`], [`--execution-independent` or `--not-execution-independent`], [`--supersedes`], [`--note`], `--actor` | yes |
| `session evidence-resolve` | `--checkpoint`, `--conflict-first`, `--conflict-second`, `--basis`, `--rationale`, [`--governing`], `--resolved-by`, `--actor` | yes |
| `session gate-record` | `--gate`, `--triggered` or `--not-triggered`, [`--scope` …], `--reason`, [`--evidence` …], [`--checkpoint` …], [`--dependent-test` …], `--performed-by`, `--recorded-by`, [`--reviewed-by`], [`--execution-independent` or `--not-execution-independent`], `--actor` | yes |
| `session checkpoint-show` | [`--trial`] | no |
| `session compare` | `--trial`, `--candidate`, `--validation-record`, `--identity-map`, `--contract`, `--performed-by`, [`--recorded-by`], [`--supersedes`], `--actor` | yes |
| `session verdicts` | none | no |
| `session report` | [`--out`], [`--publish`], [`--confirm`], [`--actor`] | with `--publish` |
| `session close` | [`--confirm`], [`--accept-outstanding-gates`], `--actor` | yes (needs `--confirm`) |
| `session show` | none | no |
| `session validate` | none | no |
| `session repair` | [`--confirm`], `--actor` | with `--confirm` |
| `arxml validate` | `--file` …, [`--schema-dir`], [`--schema-entry`], [`--schema-release`], [`--schema-source`], [`--out-record`] | no; writes the file of `--out-record` |
| `arxml read` | `--file`, [`--projection`] | no |
| `arxml compare` | `--candidate`, `--contract`, `--identity-map`, `--validation-record`, `--policy`, [`--detected-at`] | no |

These options take one of a fixed set of values:

| Option | Values |
| --- | --- |
| `--role` | `operator`, `reviewer`, `developer`, `approver`, `assessor` |
| `declare --kind` | `configuration-baseline`, `developer-instructions` |
| `evidence-add --kind` | `command-output`, `log`, `screenshot`, `exported-artifact`, `report`, `hash-manifest`, `note` |
| `--source` | `sut`, `operator`, `independent-tool`, `supplied` |
| `--completeness` | `complete`, `partial`, `unknown` |
| `--state` | `exact`, `accepted-lossy`, `missing`, `uninspectable` |
| `--status` | `Pass`, `Fail`, `Blocked`, `N/A` |
| `--claim-type` | `artifact-correctness`, `state`, `operation-executed` |
| `--basis` | `subject-mismatch`, `unresolvable` |
| `--gate` | `G0`, `G1`, `G2`, `G3`, `G4`, `G5` |

Notes on the options:

- **`workspace init`** and **`session init`** need a new or an empty directory.
- **`--detected-at`** is a time in UTC in the form of RFC 3339. With the same value, the same input gives the same
  bytes. The default is the current time.
- **`--actor`** is the person who runs the command. **`--performed-by`**, `--recorded-by`, `--collected-by`,
  `--reviewed-by` and `--resolved-by` are ids from the participant register.
- **`correct-participant`** replaces the whole list of roles and the whole independence statement. Give every part.
- **`--ref`** is required for `developer-instructions` and refused for `configuration-baseline`. **`--completeness`** is
  required for a `log`.
- **`--artifact-digest`** and **`--subject-artifact-digest`** are `sha256:` and 64 lowercase hexadecimal digits. The
  first is the digest of the SUT's file that the evidence is about, not of the evidence file. The second is the digest
  of the file that the checkpoint is about.
- **`--reviewed-by`** needs `--execution-independent` or `--not-execution-independent`, and neither makes sense
  alone (`review-incomplete`). A review of one's own work is recorded as not independent; it is not refused.
- **`input-fact`** needs at least one `--evidence`, and `--expected-sut-id` or `--mapping-rule` or both.
  `--tolerance-claim` is required for `accepted-lossy` and refused for the other states.
- **`gate-record`** needs at least one `--scope` and one `--evidence`. G4 with `--triggered` also needs
  `--dependent-test`.
- **`--control-point`** counts from 0. **`--checkpoint`** can be repeated for `gate-record` only.
- **`--supersedes`** names the record that the new one corrects. Only the current record can be named for a
  checkpoint, an input checkpoint and a comparison.
- **`session report`** takes `--actor` and `--confirm` only together with `--publish`, and `--out` only without it.
  Every other combination is a wrong command line (exit 2).

There is no command that removes a participant or a record, and none that records a verdict.

#### The shape of `data`

With `--format json`, `data` has exactly these keys. The table is the parity contract: the `xavet/1` protocol must give
the same keys. After a refusal `data` is `null`, except for the refusals listed below.

| Command | Keys of `data` |
| --- | --- |
| `workspace init`, `workspace show` | `root`, `workspace_version`, `status`, `objects`, `last_operation`. This is the *workspace descriptor*, the value of `workspace` below. |
| `workspace validate` | `workspace`, `frozen_bundle_present`, `repairs_available`, `lock_holder` |
| `workspace repair` | `workspace`, `repairs`, `recovered_operation_ids` |
| `intake import-profile` | `workspace`, `profile_id`, `object`, `path`, `content_hash` |
| `intake import-reference` | `workspace`, `mode`, `reference_id`, `object`, `path`, `content_hash` |
| `intake show` | `profile_id`, `object`, `path`, `content_hash`, `profile` |
| `scope show` | `profile_id`, `scope` (`layers_in_scope`, `per_layer_operations`, `applicable_criteria`, `applicable_gates`) |
| `plan build` | `workspace`, `mode`, `profile_id`, `reference_id`, `detected_at`, `artifacts` (by name: `object`, `path`, `content_hash`) |
| `plan review` | `status`, `profile_id`, `reference_id`, `artifacts` (by name: `object`, `path`, `content_hash`, `content`) |
| `plan review --confirm` | `workspace`, `profile_id`, `reference_id`, `review`, `review_record` |
| `plan freeze` | `workspace`, `freeze`, `frozen_bundle`, `idempotent` |
| `session init` | `session`. This is the *session descriptor*: `root`, `session_version`, `session_id`, `status`, `plan_binding`, `objects`, `last_operation`. |
| `session add-participant` | `session`, `register_id`, `participant_count`, `object`, `path`, `content_hash` |
| `session correct-participant` | `session`, `register_id`, `participant_id`, `corrected_fields`, `participant_count`, `object`, `path`, `content_hash_before`, `content_hash` |
| `session declare` | `session`, `declaration_id`, `kind`, `ref`, `hash`, `replaced`, `object`, `path`, `content_hash`, `bytes_object`, `bytes_path` |
| `session open` | `session`, `opened`, `idempotent` |
| `session trial-start` | `session`, `trial_id`, `test_case_ref`, `status`, `initial_state`, `performed_by`, `independence`, `object`, `path`, `content_hash` |
| `session trial-action` | `session`, `trial_id`, `sequence`, `action_count`, `evidence_refs`, `object`, `path`, `content_hash` |
| `session trial-close` | `session`, `trial_id`, `status`, `final_state`, `deviations`, `action_count`, `review`, `independence`, `object`, `path`, `content_hash` |
| `session evidence-add` | `session`, `intake_id`, `reference`, `binding`, `supersedes`, `admissibility`, `object`, `path`, `content_hash`, `bytes_object`, `bytes_path` |
| `session evidence-show` | `session`, `evidence`, `conflicts` (`trial_ref`, `claim_type`, `unresolved`) |
| `session input-checkpoint-start` | `session`, `input_checkpoint_id`, `status`, `manifest_ref`, `fact_count`, `unrecorded`, `performed_by`, `supersedes`, `object`, `path`, `content_hash` |
| `session input-fact` | `session`, `input_checkpoint_id`, `canonical_id`, `state`, `fact`, `unrecorded`, `object`, `path`, `content_hash` |
| `session input-checkpoint-close` | `session`, `input_checkpoint_id`, `status`, `closed_at`, `fact_count`, `consequences`, `object`, `path`, `content_hash` |
| `session checkpoint` | `session`, `checkpoint_record_id`, `trial_ref`, `control_point_index`, `control_point`, `status`, `claim_type`, `performed_by`, `recorded_by`, `evidence_refs`, `resolution_refs`, `supersedes`, `review`, `independence`, `governing`, `corroborating`, `excluded`, `unresolved`, `object`, `path`, `content_hash`, `trial_content_hash` |
| `session evidence-resolve` | `session`, `resolution_id`, `checkpoint_ref`, `claim_type`, `conflict`, `basis`, `governing`, `resolved_by`, `resolved_at`, `precedence`, `object`, `path`, `content_hash` |
| `session gate-record` | `session`, `gate_record_id`, `gate_id`, `triggered`, `determination_basis`, `primary_claim_effect`, `decision_state_cap`, `dependent_tests`, `affected_scope`, `reason`, `evidence_refs`, `checkpoint_refs`, `performed_by`, `recorded_by`, `recorded_at`, `review`, `independence`, `object`, `path`, `content_hash` |
| `session checkpoint-show` | `session`, `input_checkpoint` (`record`, `consequences`; or `null`), `checkpoints`, `resolutions`, `gate_records`, `comparisons` |
| `session compare` | `session`, `comparison_id`, `trial_ref`, `test_case_ref`, `performed_by`, `recorded_by`, `supersedes`, `contract_ref`, `policy`, `evidence_refs` (`candidate`, `validation_record`, `result`), `inputs`, `summary`, `mapped`, `object`, `path`, `content_hash` |
| `session verdicts` | `session`, `criteria`, `gates`, `envelope`, `procedural_findings` |
| `session report` | `document`, `markdown`, `status` (`draft` or `published`); with `--out` also `files` |
| `session report --publish` | `session`, `document`, `markdown`, `status`, `record`, `path` |
| `session close` | `session`, `closed`, `idempotent` |
| `session show` | `session`, `participants`, `declarations`, `trials`, `evidence`, `counts`, `close_readiness` (`closable`, `idempotent`, `gate_envelope`, `checks`) |
| `session validate` | `session`, `tracked_objects`, `plan_binding_verified`, `evidence_admissible`, `repairs_available`, `lock_holder` |
| `session repair` | `session`, `repairs`, `recovered_operation_ids` |
| `arxml validate` | `summary`, `record`, `record_path` |
| `arxml read` | `summary`, `graph`, `projection` |
| `arxml compare` | `summary`, `result` |

- `object`, `path` and `content_hash` describe the record, `bytes_object` and `bytes_path` the copied file.
  `idempotent: true` means that the command succeeded and had nothing to do.
- `inputs` of `session compare` holds five digests as bare hexadecimal digits, without `sha256:`.
- `admissibility`, `consequences`, `governing`, `corroborating`, `excluded`, `unresolved`, `precedence`, `mapped` and
  all verdicts are computed on every read and stored nowhere. `evidence-resolve` gives the `precedence` before it.
- `counts` of `session show` has `trials`, `evidence`, `checkpoints`, `resolutions`, `gate_records` and `comparisons`,
  replaced records included, and `report`, which is `true` when the session has published.
- `declarations` of `session show` has the keys `configuration-baseline` and `developer-instructions`, the second by
  `--ref`.
- A command that shows a damaged session reports the damage as issues **beside** what it could read. `participants` is
  `null` when there is no readable register. `trials` and `evidence` are empty lists when nothing was recorded.
- `session checkpoint-show --trial` narrows the checkpoints, their resolutions and the comparisons, and nothing else.

These refusals carry `data`:

| Refusal of | Keys of `data` |
| --- | --- |
| `plan review --confirm`, `plan freeze` | `status`, `profile_id`, `reference_id`, `content_hashes`; for `freeze-conflict` the published plan, as after success |
| `workspace repair`, `session repair` | as after success, with what the repair would do or had done |
| `session open` | `status`, `session_id`, `plan_binding`, `participant_count`, `declared_kinds` |
| `session trial-close` without `--confirm` | `trial_id`, `status`, `action_count`, `deviation_count` |
| `session input-checkpoint-close` with unanswered facts | `input_checkpoint_id`, `status`, `fact_count`, `unrecorded` |
| `session checkpoint`, for a reason in the evidence | `governing`, `corroborating`, `excluded`, `unresolved` |
| `session evidence-resolve`, for a reason in the evidence | `precedence` |
| `session close`, for a check of section 6.8 | as `session open`, and `input_checkpoint`, `trial_count`, `trials_in_progress`, `checkpoint_count`, `gate_envelope` |
| `arxml` commands | all their keys; those without an answer are `null` |

### 4.3 `--actor` and `--confirm`

**`--actor` is required by every command that writes to a workspace or a session.** There is no default. The name goes
into the audit log as it is given; XAVET does not check it. Commands that only read have no `--actor`.

**`--confirm` is required by these commands:** `plan review` (to record the review), `plan freeze`, `session open`,
`session trial-close`, `session close`, `session report --publish`, `workspace repair` and `session repair`. Without it
the command writes nothing. It checks everything else first and reports `confirmation-required` last, so you can use it
to see whether the step would succeed. A repair with nothing to repair succeeds without `--confirm`. The other commands
that write take effect at once; a `trial-start` or a triggered `gate-record` cannot be withdrawn.

`plan review` takes `--actor` and `--confirm` together, or neither. One alone is refused with `review-mode-invalid`.

### 4.4 `xavet arxml validate`: the check against the official schema

The command answers one question: does the file follow the official AUTOSAR schema? It does not say that the content is
right. Section 9 of the user guide explains how to get and configure the licensed schema, with an example.

| Option | Meaning |
| --- | --- |
| `--file` | A document to check. All documents of one call go into one record. |
| `--schema-dir` | The directory of the schema. Default: `XAVET_ARXML_SCHEMA_DIR`. |
| `--schema-entry` | The main file, relative to that directory and without `..`. Default: `XAVET_ARXML_SCHEMA_ENTRY`. |
| `--schema-release` | The release, in your own words. Default: `XAVET_ARXML_SCHEMA_RELEASE`. |
| `--schema-source` | The origin of the copy, in your own words. Default: `XAVET_ARXML_SCHEMA_SOURCE`. |
| `--out-record` | Write the record to this file. Without it the record is only printed. |

XAVET does not guess any of these values and does not take them from a workspace. `valid` means: valid against the
release that you named.

| Outcome | When |
| --- | --- |
| `valid` | The document follows the schema. |
| `invalid` | The document breaks the schema, is not well-formed XML, or has a root element other than `AUTOSAR`. |
| `blocked` | The check could not be made. Nothing may be concluded. |

The message names the reason for `blocked`: `schema-unavailable` (no schema directory is named, or it cannot be used),
`validator-unavailable` (the package `xmlschema` is missing or older than 3.3), `schema-incomplete` (a part of the
schema is missing, or the validator failed) or `document-unreadable` (the document cannot be read or exceeds a limit of
section 4.5). The first three apply to the whole call: no document is read, so a malformed one is `blocked` too.

**Exit codes:** 0 when every document is `valid`; 1 when one is `invalid` or `blocked`, with one issue for each, or when
the record could not be written; 2 when a schema directory is set and the main file, the release or the source is
missing or not usable, or when `--file` is missing.

**The record** names each document by its path **relative to the current directory**, with its digest, outcome and
violations. It also has the digest of every schema file used and the name and version of the validator.
`arxml compare` and `session compare` look for that path relative to the directory **of the record**. So change to the
directory of the document, and write the record there. A document outside the current directory has no such path: with
`--out-record` this is `arxml-record-unwritable`, and without it `record` is `null`. The outcomes are reported in any
case.

A record and a message never hold text of the licensed schema. A violation has a place and one of nine kinds.

### 4.5 `xavet arxml read`: what a document says

The command reads one document into a normalized graph of components, ports, interfaces, data types, connectors,
runnables and events. It needs no schema, compares nothing and writes nothing.

`--file` names the document, once. With `--projection` the command prints the projection instead of the full graph.
`data.graph` is the full graph, `data.projection` the projection; the one you did not ask for is `null`. The
projection leaves out everything about the bytes: `source`, `unmodelled_nodes`, and the path and the line of each
entity. Two documents that differ only in the order of elements, the namespace prefix or the white space have the same
projection, byte for byte. One order counts: the literals of an enumeration.

`entities` holds what the reader models, by collection. `unknown_entities` are named elements that it does not model,
for example packages and units. `duplicate_entities` are keys that the document declares more than once. `defects` lists
each place where the reader had to change, drop or join what the document wrote. Only the full graph has
`unmodelled_nodes`, the number of other elements, and `source`, the file name, size and digest of the document.

A key is the path of `SHORT-NAME`s, as in `/Package/Component/Port`. A name that would make a key ambiguous is
escaped, and the change is listed in `defects`. The kinds are `short-name-escaped`, `short-name-dropped`,
`reference-escaped`, `qualified-tag-escaped`, `line-break-in-value`, `mixed-content-flattened` and `value-dropped`.

**Reading is not validating.** The reader reports what the document wrote. A missing `SHORT-NAME`, or one on an element
that should have none, shifts the keys below it, and the reader does not report that. Only the schema check finds it.

**Limits.** A document is refused when it is larger than 64 MiB, is nested deeper than 512 levels, has more than two
million elements, has a document type declaration or refers to an external entity. The root must be `AUTOSAR` in the
namespace `http://autosar.org/schema/r4.0`, so an AUTOSAR 3.x file cannot be read. The encoding that the document
declares must be UTF-8, UTF-16 or one with a single byte for each character, for example ISO-8859-1 or windows-1252.
UTF-8 may also be spelled `utf8` or `utf_8`, in any case. Shift_JIS, ISO-2022-JP, UTF-32 and the other multi-byte
encodings cannot be read, and neither can EBCDIC. There is never a partial graph.

**Exit codes:** 0 when the document was read, also with `defects`; 1 when it was refused (`arxml-document-unreadable`),
and then all keys of `data` are `null`; 2 when `--file` is missing or given twice.

### 4.6 `xavet arxml compare`: one document against the reference

The command compares one document with what the reference project contract requires, and reports each difference as a
finding. It records nothing and gives no verdict. Inside a session, `session compare` runs the same comparison and
records it (section 6.6).

| Option | Meaning |
| --- | --- |
| `--candidate` | The document to compare, exactly one. |
| `--contract` | The reference project contract. The fact manifest that it names and the `architecture-join.yaml` beside it are read too. |
| `--identity-map` | Where the document keeps each fact: a map from canonical ids to keys. A fact without an entry is reported as missing. |
| `--validation-record` | The record that `arxml validate` made of this document. |
| `--policy` | The test case that the comparison is run as, and what to do about additional entities. |
| `--detected-at` | The time that every finding carries. With the same value, two runs on the same input print the same bytes. Default: the current time. |

**The validation record is required and must describe these bytes.** The comparison is refused with
`arxml-comparison-unverified-candidate` when the record cannot be read, does not name the document, or has no digest or
another digest for it. The document is looked up by its path relative to the directory of the record. A record that
says `invalid` or `blocked` is accepted and gives one `validation-not-clean` finding.

**One document is compared with all facts of the reference.** An architecture that is exported as several files is
therefore never clean. This is also true of the reference itself: **neither EPB document alone compares clean.** The
contract selects 91 facts. `reference/epb/arch/Epb_ConfigI.arxml` holds 80 of them and
`reference/epb/arch/Epb_ConfigI_authored.arxml` the other 11, so each run reports the facts of the other file as
missing. The second file also reports two references to a unit that only the first one has. The two files joined into
one document, `tools/assessment/fixtures/arxml/epb/known-good-export.arxml`, do compare clean, apart from the finding
that their record is `blocked`.

A comparison with the EPB reference reads both EPB documents. The public repository does not hold the first one, nor the
joined one: [build them](../README.md#two-files-that-you-build-yourself). Until then the comparison is refused with
`arxml-comparison-refused`.

The committed record `reference/epb/arch/arxml-schema-validation.record.yaml` cannot be used to compare these files
where they are: it names them relative to the root of the repository. Make a record beside a copy of the file.

**The policy** is a small YAML file:

```yaml
schema_version: "1"
capability_id: architecture-graph-diff
test_case_id: TRY-1
test_cases:
  TRY-1:
    unexpected_entity_policy: allow-listed
    allow_list: ["/Sut/Pkg"]
```

| `unexpected_entity_policy` | An entity that the reference does not have |
| --- | --- |
| `forbid` (the default) | is a finding |
| `report-only` | is a finding too, and the exit code is 1 too; the text of the finding names the policy |
| `allow-listed` | is a finding unless `allow_list` holds its key; a key does not cover what is below it |

- Not unexpected are: the packages above a matched entity, elements inside a matched entity that the reader does not
  model, and a unit that a matched data type refers to where the reference refers to a unit of the same name.
- Therefore an unknown element inside a matched entity is reported only if a compared field shows it. A data type that
  refers to another unit of the reference is not reported either.
- A key that the document declares twice is always a finding, whatever the policy says.

**`architecture-join.yaml`** connects the fact manifest with the ARXML files of the reference. You write one only for a
new reference. Its keys are `schema_version`, `reference_id`, `reference_version`, `capability_id`, `fact_kind`,
`collections` (the collection name in a canonical id and the collection of the graph), `sources` (the source tag of a
canonical id and the ARXML file) and `coverage_exceptions`. A fact listed under `coverage_exceptions` is not compared,
and a document without it gets no finding. For EPB the list is empty. A fact that is in neither the files nor the list
stops the comparison with the reason `coverage-shortfall`.

The kinds of findings are in [`assessment-finding-mapping.md`](assessment-finding-mapping.md). `data.result` has
`schema_version`, `inputs` (the digests of the five files) and `results`, a list of `{kind, finding}`. `data.summary`
counts them by kind.

**Exit codes:** 0 when there is no finding; 1 when there are findings (`arxml-comparison-finding`, one issue for each)
or the comparison was refused, and the issue code tells which; 2 when one of the five required options is missing.

## 5. Output, exit codes and issue codes

### 5.1 Output

**`--format json`** prints one object with three keys. Use it in scripts.

```json
{
  "data": {"profile_id": "...", "scope": {}},
  "issues": [{"code": "...", "message": "...", "location": "..."}],
  "ok": false
}
```

`ok` is `true` exactly when `issues` is empty. All keys are sorted. An issue has three parts: the code is stable, the
message is for people and may change, and the location names the field, the record or the file.

**`--format text`**, the default, is a summary of the same answer: `ok` or `failed`, one line for each key of `data`
and one for each issue. Long values are cut and lists are shown as `[3 items]`.

**`session report --format text`** prints the whole report as Markdown, and its issues go to the standard error output.
A refusal is printed as an ordinary summary.

### 5.2 Exit codes

| Exit code | Meaning |
| --- | --- |
| **0** | Success, without issues. Also `--help`. |
| **1** | At least one issue. The command was refused, or it answered and reports a problem. |
| **2** | A wrong command line. The message and the usage go to the standard error output, and nothing is written. |
| **3** | A defect in XAVET. The traceback goes to the standard error output. |

- A file that does not exist or cannot be parsed gives 1, not 2.
- 2 also covers rules between options that the usage line does not show: a second `--file` for `arxml read`, a second
  `--checkpoint` for `evidence-add` or `evidence-resolve`, an incomplete description of the schema for
  `arxml validate`, and the options of `session report`.
- `arxml validate` and `arxml compare` give 1 when they ran and found something. `session compare` gives 0 in that
  case.

### 5.3 Issue codes

One code means the same everywhere. The codes that begin with `workspace-` or `object-` are used for a session too, and
the location names the file. One family is not listed: `plan review` and `plan freeze` pass on each finding of the
plan's integrity check under the type that the check gives it.

**Directories, manifests, stored files, locks and audit log**

| Code | Meaning |
| --- | --- |
| `workspace-not-found`, `session-not-found` | The directory holds no `workspace.yaml` or no `session.yaml`. |
| `workspace-already-initialized`, `session-already-initialized` | `init` on a directory that is one already. |
| `workspace-not-empty`, `session-not-empty` | `init` on a directory that holds something else. |
| `workspace-root-invalid`, `session-root-invalid` | The path is not a directory or cannot be examined. |
| `workspace-unwritable`, `session-unwritable` | The subdirectories cannot be created. |
| `workspace-manifest-unreadable`, `workspace-manifest-unwritable` | The manifest cannot be read or is a link out of the directory, or it could not be replaced. The old one is unchanged. |
| `workspace-manifest-invalid` | The manifest is damaged. At `status` of a session: not the status that the recorded operations reached. |
| `unsupported-workspace-version`, `unknown-workspace-status` | A newer XAVET wrote the manifest, or its status is not one of section 3. |
| `missing-tracked-object`, `unknown-object` | The manifest names a file that is not there, or does not name the object that was asked for. |
| `untracked-object` | `comparisons/` or a published `report/` holds something that the manifest does not name. Move it out. |
| `workspace-path-escape` | A recorded path leads out of the directory. |
| `content-address-invalid`, `invalid-object-name` | The name of a stored file holds no digest, or the name of an object cannot be used in a path. |
| `content-hash-mismatch` | A stored file was changed, or is not the one that its record names. |
| `object-unreadable`, `object-unwritable`, `object-not-serializable` | A stored file cannot be read or parsed, or cannot be written, or its content is not JSON. |
| `workspace-frozen`, `workspace-not-frozen` | The workspace is frozen and takes no change, or it is not, and `session init` needs a frozen one. |
| `workspace-locked` | Another command is writing, or a lock from another computer is left. |
| `workspace-lock-unreadable`, `workspace-lock-unwritable` | The lock file names no holder, or cannot be created or removed. |
| `audit-log-unreadable`, `audit-log-corrupt` | The audit log cannot be read, or a line is not a valid entry. Nothing is written or repaired. |
| `audit-entry-unparseable`, `audit-entry-invalid` | The line in question: not JSON, or not an entry. |
| `audit-log-unwritable` | The entry could not be added. The change itself is made; run `repair`. |
| `audit-event-invalid`, `commit-arguments-invalid` | The new entry, or the commit, is not valid. |
| `unaudited-prior-operation` | The last operation has no entry in the audit log. Run `repair`. |
| `operation-out-of-order` | An operation was recorded in a status that does not allow it. There is no repair. |
| `operation-invalid` | The operation is not valid, for example with an empty `--actor`. |
| `confirmation-required` | Everything else is in order; add `--confirm`. |
| `session-changed` | Another command wrote to the session during the read. Run it again. |

**Intake, plan, review and freeze**

| Code | Meaning |
| --- | --- |
| `input-file-unreadable`, `input-file-invalid` | A file named on the command line, `index.json` or a document that it names is missing, cannot be read or cannot be parsed. |
| `profile-not-imported`, `reference-not-imported` | The import has not been made yet. |
| `profile-invalid` | The SUT profile does not follow its schema. |
| `fact-manifest-invalid`, `reference-project-contract-invalid` | The fact manifest or the contract does not follow its schema. |
| `manifest-conformance-failed` | The contract and the fact manifest do not belong together. |
| `reference-mode-invalid` | The options mix the two intake modes or name half of a package. |
| `source-docs-index-invalid` | `index.json` can be parsed, but is not one JSON object that maps source paths to files. |
| `source-docs-invalid` | The service got no mapping of source paths to documents. The command line checks that before, with the codes above. |
| `source-docs-path-escape` | `index.json`, or an entry of it, leads out of the directory. |
| `materialized-manifest-invalid`, `materialized-payload-invalid` | A file of the package does not follow its schema. |
| `reference-material-invalid`, `source-manifest-bytes-invalid` | The stored reference material is damaged. |
| `plan-not-built` | There is no plan yet. |
| `plan-assessment-failed` | The profile and the reference give no plan. |
| `reference-input-build-failed`, `assessment-package-build-failed` | The reference input, for example for lack of a document, or the test sheet and its companions cannot be built. |
| `reference-input-manifest-invalid`, `reference-input-payload-invalid` | The stored reference input is damaged. |
| `projection-mismatch` | A stored document is not the one that follows from the plan. |
| `review-mode-invalid` | `plan review` with only one of `--actor` and `--confirm`. |
| `plan-not-reviewed`, `review-not-recorded` | The status is not `reviewed`, or there is no review record. |
| `review-record-invalid`, `stale-review` | The review record is damaged, or the plan was built again after the review. |
| `freeze-conflict` | Already frozen, and the stored documents are not the published ones. |
| `freeze-record-invalid`, `frozen-publish-failed` | The freeze could not be completed. Nothing was published. |
| `stale-frozen-status` | The plan was published, but the freeze was interrupted. Run `workspace repair`. |
| `frozen-bundle-invalid`, `frozen-bundle-missing` | `frozen/` is incomplete or changed, or is gone. |

**`arxml` commands**

| Code | Meaning |
| --- | --- |
| `arxml-schema-invalid` | The document breaks the schema. |
| `arxml-validation-blocked` | The document could not be checked. The message has the reason. |
| `arxml-record-unwritable` | There is a result, but the record could not be written. |
| `arxml-document-unreadable` | `arxml read` refused the document. |
| `arxml-comparison-unverified-candidate` | The validation record does not prove which bytes are compared. |
| `arxml-comparison-refused` | Another input cannot be used: the contract, the fact manifest, the join, the map or the policy. |
| `arxml-comparison-finding` | The comparison ran. One issue for each finding. |

**Session: status, people, trials, evidence, checkpoints and gates**

| Code | Meaning |
| --- | --- |
| `session-not-open`, `session-open`, `session-closed` | The session is not open yet; or it is open, so participants and declarations are fixed; or it is closed. |
| `plan-binding-unreachable` | The frozen plan, or one of its documents, is not where the session expects it. |
| `plan-binding-drift` | The plan's bytes, or the binding, were changed after `session init`. |
| `participant-invalid`, `participant-id-duplicate` | The participant does not follow its schema, or the id is taken. |
| `participant-unknown` | No participant has this id. |
| `participant-correction-empty` | The correction changes nothing. |
| `role-not-held` | The participant is not an `operator` (section 6.1). |
| `attribution-invalid`, `review-incomplete` | The statement about the reviewer is not complete. |
| `register-not-recorded`, `register-incomplete` | There are no participants. |
| `declaration-kind-invalid`, `declaration-ref-invalid` | Wrong `--kind`, or `--ref` missing or not allowed. |
| `declaration-missing` | The baseline or an instruction document is not declared. The message names it. |
| `declaration-file-unreadable`, `evidence-file-unreadable` | The file to copy cannot be read. |
| `test-case-unknown` | The plan has no such test case. |
| `trial-unknown`, `evidence-unknown` | The session has no such trial or evidence. |
| `trial-closed`, `trial-in-progress` | The trial is closed; start a new one. Or a trial is not closed, so the session cannot be. |
| `evidence-completeness-missing` | A `log` needs `--completeness`. |
| `evidence-held-by-comparison` | The evidence belongs to the current comparison. Use `session compare --supersedes`. |
| `input-checkpoint-missing` | There is no input checkpoint, or not the one that `--supersedes` names. |
| `input-checkpoint-exists` | There is one already. Name the current one with `--supersedes`. |
| `input-checkpoint-in-progress`, `input-checkpoint-closed` | It is not closed yet, or it is closed and takes no answer. |
| `input-checkpoint-incomplete` | Some facts have no answer. The message names them. |
| `input-fact-unknown` | The plan did not select this fact. |
| `input-fact-invalid` | The answer is incomplete. The message names everything that is missing. |
| `input-fact-tolerance-invalid` | `--tolerance-claim` is missing, not allowed, or not a gap that the plan declares. |
| `checkpoint-unknown`, `resolution-unknown` | The session has no such checkpoint or resolution. |
| `control-point-unknown` | The test case has no control point with this number. |
| `checkpoint-exists`, `checkpoint-missing` | The control point has an answer; name the current one with `--supersedes`. Or it has none. |
| `checkpoint-ungoverned` | Nothing that was cited can prove this claim, so `Pass` is not possible. |
| `checkpoint-conflict-unresolved` | The cited evidence disagrees, so `Pass` is not possible. The message names the pair. |
| `checkpoint-subject-mismatch` | The deciding evidence is about another file than the checkpoint. |
| `checkpoint-blocked-by-resolution` | A cited resolution says `unresolvable`, so only `Blocked` is possible. |
| `checkpoint-contradicts-comparison`, `checkpoint-contradicted` | The comparison of the trial has a finding against the file, so `Pass` is not possible; or a later comparison contradicts a recorded `Pass`. |
| `conflict-after-record` | Evidence that came later disagrees with that of a recorded checkpoint. |
| `conflict-not-unresolved` | These two items are not in an open conflict at this checkpoint. |
| `resolution-basis-unsupported` | The digests do not support the basis or `--governing`. |
| `resolution-checkpoint-mismatch`, `resolution-subject-mismatch` | The resolution was made for another checkpoint, or for another `--subject-artifact-digest`. |
| `gate-invalid` | The gate record lacks a scope, evidence, a reason or, for G4, a dependent test. |
| `gates-outstanding` | Gates have no complete answer. Record them, or add `--accept-outstanding-gates`. |

**Session: damaged records.** A record is also damaged when it is not the one that the audit log states, or when the
log states one that the manifest does not name.

| Code | Meaning |
| --- | --- |
| `participant-register-invalid`, `declaration-invalid`, `trial-invalid`, `evidence-invalid`, `input-checkpoint-invalid`, `resolution-invalid`, `gate-record-invalid`, `comparison-record-invalid` | A record of this kind is damaged, or a new one would not follow its schema. |
| `checkpoint-invalid` | The same for a checkpoint. Also: `--supersedes` names a checkpoint of another control point. |
| `register-session-mismatch`, `declaration-session-mismatch`, `trial-session-mismatch`, `evidence-session-mismatch`, `input-checkpoint-session-mismatch`, `checkpoint-session-mismatch`, `resolution-session-mismatch`, `gate-record-session-mismatch`, `comparison-session-mismatch` | The record belongs to another session. |

**Session: comparison, verdicts and report**

| Code | Meaning |
| --- | --- |
| `comparison-trial-unknown`, `comparison-unknown` | The session has no such trial, or `--supersedes` names no comparison of this trial. |
| `comparison-not-planned`, `comparison-not-supported` | The plan asks for no comparison in this test case, or the case is not a `normal` one with an unchanged export. |
| `comparison-contract-drift` | The contract or its fact manifest is not the one of the plan. |
| `comparison-input-unreadable` | The export, the record or the identity map cannot be read. |
| `comparison-unverified-candidate` | The validation record does not prove which bytes are compared. |
| `comparison-refused` | Another input cannot be used. The location is the reason. |
| `comparison-already-recorded` | The trial has a comparison. Name the current one with `--supersedes`. |
| `comparison-missing` | A closed trial that needs a comparison has none. |
| `comparison-evidence-superseded` | Evidence of the comparison was replaced without it. Compare again. |
| `applicability-matrix-drift` | This release of XAVET has another applicability matrix than the plan. |
| `record-unreadable`, `basis-unresolved` | The report lacks a record, or a verdict rests on an id that it does not hold. |
| `report-session-not-closed`, `report-already-published` | Only a closed session can publish, and only once. |
| `report-publish-conflict` | There is a `report/` that the manifest does not name. |
| `report-record-invalid`, `report-invalid` | The published report or its record is missing or was changed. |
| `report-output-refused` | `--out` is in the session, or something that is not a file has the name of the report. |

## 6. Rules of a session

### 6.1 People and roles

Every record names the participant who did the work (`performed_by`) and, where that can be somebody else, the one who
wrote it down (`recorded_by`). The audit log names the actor.

The role `operator` is required of `--performed-by` for a trial, the input checkpoint, a checkpoint and a comparison,
and of `--recorded-by` for an input fact. Otherwise the command is refused with `role-not-held`. No other field
requires a role: anyone can collect evidence, review, record a gate or resolve a conflict.

### 6.2 Evidence

Evidence is never refused because it is weak. XAVET records what it is and derives on each read what it can prove.

| `authority` | Evidence |
| --- | --- |
| `Demonstrated` | from `operator` or `independent-tool`, bound to a trial, and complete if its completeness is stated |
| `Documented` | without a trial, with `partial` or `unknown` completeness, from somebody who is not registered, or `supplied` |
| `Asserted` | from the `sut`, or not admissible |

Which item **governs** a claim, that is, can prove it, depends on `--claim-type`:

| `--claim-type` | Governed by |
| --- | --- |
| `artifact-correctness` | a check by an `independent-tool`, not bound to another trial, with `--artifact-digest` |
| `state` | an observation by an `operator` or an `independent-tool`, not bound to another trial |
| `operation-executed` | a `log` with `--completeness complete` |

- Evidence that is bound to another trial, another baseline or another checkpoint does not count for the claim.
  Neither does replaced evidence. Evidence without a trial or a checkpoint does count, but without a trial it is at
  most `Documented`.
- Of several equal items the first recorded one governs.
- `evidence-add --supersedes` replaces an item. The old one stays in the session. This also corrects an item whose
  stored file was damaged.

### 6.3 The input checkpoint

`input-checkpoint-start` takes the list of facts from the frozen plan. Each fact needs an answer with a method, at
least one item of evidence, and an id in the SUT or a mapping rule.

| `--state` | Meaning | Consequence |
| --- | --- | --- |
| `exact` | The fact arrived without loss. | none |
| `accepted-lossy` | It arrived with a loss that the plan had declared. `--tolerance-claim LAYER/OPERATION` names that gap. | none |
| `missing` | It did not arrive. | `preparation_status` is `Fail` |
| `uninspectable` | Nobody can see whether it arrived. | `dependent_tests_status` is `Blocked` |

A session has one current input checkpoint. Until it is closed, an answer can be given again and replaces the old one.

### 6.4 What a `Pass` needs

A checkpoint with `Pass` is refused unless all of this holds. `Fail`, `Blocked` and `N/A` need none of it.

1. No two of the cited items are in an open conflict (`checkpoint-conflict-unresolved`).
2. One of them governs the claim (`checkpoint-ungoverned`).
3. With `--subject-artifact-digest`, that item is not about another file (`checkpoint-subject-mismatch`).
4. For `artifact-correctness`, the current comparison of the trial has no finding against the file, cited or not
   (`checkpoint-contradicts-comparison`).

XAVET asks again on every read, with the evidence that has come since. If a recorded `Pass` no longer holds, the record
stays as it is, but `session validate` and `session checkpoint-show` report it, its verdict does not count as passed,
and the session cannot be closed. Correct it with a new checkpoint and `--supersedes`.

### 6.5 Conflicts of evidence

Two items are in conflict when both could govern the claim with the same authority and their `--artifact-digest`
differs. Items without a digest are never in conflict. To resolve one:

1. Record the checkpoint as `Blocked`. Cite both items, and name the file in question with
   `--subject-artifact-digest`.
2. Run `session evidence-resolve` for this checkpoint, with a basis and a rationale.
3. Record the checkpoint again with `--supersedes`, `--resolution`, the same evidence and the same
   `--subject-artifact-digest`.

| `--basis` | When | Effect |
| --- | --- | --- |
| `subject-mismatch` | Exactly one of the two items is about the file that the checkpoint names. | That item governs. `Pass` is possible. |
| `unresolvable` | Nothing settles it. `--governing` is not allowed. | The conflict stays. Only `Blocked` is possible. |

There is no basis for "the assessor decided". To replace a wrong item, use `evidence-add --supersedes` instead.

**If the second item came after the checkpoint** (`conflict-after-record`), that checkpoint does not cite it, so
`evidence-resolve` refuses with `conflict-not-unresolved`. Begin with step 1: a new checkpoint that replaces the old one
and cites both.

### 6.6 The comparison in a session

`session compare` works like `arxml compare`, with these differences:

- It records the result, and three items of evidence: the export (`sut`), the validation record (`supplied`) and the
  result (`independent-tool`). Cite the last one, `data.evidence_refs.result`, in a checkpoint.
- A finding does not make it fail: the exit code is 0.
- There is no policy file. The policy comes from the test case of the plan.
- `--contract` must be the one of the plan, and so must the fact manifest that it names.
- The test case must plan the check `architecture-graph-diff`, be of the class `normal` and expect an unchanged export.

A trial has one current comparison. A second one needs `--supersedes` and replaces the evidence of the first, so a
checkpoint that cited the old result must be recorded again. The three items cannot be replaced one by one.

`data.mapped` connects the findings with criteria. `findings` holds all of them, `unattributed` the ids of those that
concern no criterion of the test case, and `by_criterion` the ids by criterion. `artifact_findings` count against the
file; `assessability_findings` limit what can be said. `validation_blocked` tells whether the schema check was blocked.
`issues` lists what could not be read; if it is not empty, the lack of a finding proves nothing.

### 6.7 Gates

`gate-record` takes what was observed. The effect of a gate comes from the catalog and cannot be stated.

- `--scope` is `USE_CASE`, `USE_CASE/LAYER` or `USE_CASE/LAYER/OPERATION`. A shorter form covers everything below it. A
  name that the plan does not have is accepted and covers nothing.
- A gate is answered when its records together cover the whole planned scope.
- A triggered record keeps its effect. A later record does not cancel it.
- Where the plan names no use case for an operation, the use case is `*`, and the layer and the operation are needed.

### 6.8 When a session can be closed

`session close` makes these checks in this order and stops at the first that fails. `session show` makes them all and
lists them in `close_readiness`; `holds` is `null` for a check that it cannot make.

| Check | What must hold | Refused with |
| --- | --- | --- |
| `already-closed` | If the session is closed, the command succeeds and does nothing. | |
| `session-open` | The session is open. | `session-not-open`, `workspace-manifest-invalid`, `operation-out-of-order` |
| `plan-binding-verified` | The frozen plan is unchanged. | `plan-binding-unreachable`, `plan-binding-drift` |
| `input-checkpoint-closed` | The input checkpoint is closed. | `input-checkpoint-missing`, `input-checkpoint-in-progress` |
| `trials-closed` | All trials are closed. | `trial-in-progress` |
| `control-points-recorded` | Every control point of every trial has a checkpoint. | `checkpoint-missing` |
| `outcomes-supportable` | Every current checkpoint still holds (sections 6.4 and 6.5), and no evidence is damaged. | the codes of those sections, `conflict-after-record`, `checkpoint-contradicted`, `content-hash-mismatch` and others |
| `commit-precondition-met` | No operation is unfinished. | `unaudited-prior-operation` |
| `comparisons-recorded` | Every closed trial that can be compared has a comparison. | `comparison-missing`, `comparison-evidence-superseded` |
| `confirmed` | `--confirm` is given, and the gates are answered or `--accept-outstanding-gates` is given. | `confirmation-required`, `gates-outstanding` |

You need not attempt every test case. A second trial of a test case needs all its checkpoints again.

Some damage does not stop the close but stops the publication: a lost gate record, resolution or declaration, and
anything untracked in `comparisons/` or `report/`. Run `session validate` and render a draft before you close.

### 6.9 Verdicts and the report

Verdicts are derived on every read and never recorded. Their rules are in the methodology, under "Finding-to-criterion
mapping and verdict derivation". `session verdicts` gives:

| Key | Content |
| --- | --- |
| `criteria` | one row for each criterion: `status` (`assessed`, `not-assessed`, `not-applicable`), `verdict`, `evidence_strength`, `reasons`, and in `basis` the ids it rests on |
| `gates` | one entry for each gate that is owed or recorded |
| `envelope` | `value` (`rejected`, `blocked`, `capped` or `no-gate-effect`), `cap`, `reasons`, `basis` |
| `procedural_findings` | facts of the input checkpoint that did not arrive, cannot be seen or have no answer |

**A draft** can be made in every status. `--out` writes `assessment-report.json` and `assessment-report.md` to a
directory outside the session and replaces older copies. A record that cannot be read is `null` in the report, with an
issue. Two drafts of the same session are the same, byte for byte.

**The publication** needs a closed session without any damage. It writes `report/` in one step. From then on
`session report` returns the published files and no draft.

## 7. Diagnosis and repair

`workspace validate` and `session validate` write nothing and take no lock. They report everything that is wrong, list
the possible repairs in `repairs_available`, and name the holder of the lock in `lock_holder`.

`repair --confirm` makes these repairs and no others:

| Repair | Root | Diagnosed by | What it does |
| --- | --- | --- | --- |
| `missing-audit-entry` | both | `unaudited-prior-operation` | adds the missing entry of the last operation to the audit log |
| `stale-frozen-status` | workspace | `stale-frozen-status` | finishes an interrupted freeze |
| `stale-status` | session | `workspace-manifest-invalid` at `status` | sets the status that the operations reached |
| `uncommitted-report` | session | `report-publish-conflict` | finishes an interrupted publication |

- The repaired operation keeps its original actor and time. The repair is an entry of its own, with your `--actor`.
- `repair` answers with exit code 0 only when nothing is wrong afterwards. A lost or edited file cannot be repaired.
- A `report/` is accepted only if the session is closed, has no other damage, and the files are exactly what its
  records give. Otherwise move the directory out and publish again, unless the audit log already holds a publication.
- A command that was killed before its commit leaves nothing to repair. Run it again.
- `session validate` does not report a lost declaration record. `session show`, `session verdicts` and a draft do.

## 8. Known limits

What a session protects against, and what it does not:

- **Nothing signs the audit log.** A changed record or manifest is detected, because the log states the digests.
  Somebody who rewrites the log as well is not. An invented last operation in `session.yaml` looks like an interrupted
  command, and `repair` would accept it under the name that it carries.
- **Names are not checked.** `--actor` and `published_by` are statements. An exact copy of the report that somebody
  puts into `report/` under another name would be accepted by `repair`.
- **Some fields are in no log entry:** the original path (`locator`) and the time of a declaration, and the digests in
  `plan_binding`. Somebody who changes the frozen plan and its digest in `session.yaml` is not detected.
- **The reference's ARXML files and `architecture-join.yaml` are trusted.** The plan fixes only the contract and the
  fact manifest. Use an unchanged copy of the reference.
- **The session keeps only the digest of the identity map.** Keep the file, or the comparison cannot be repeated.
- **Conflicts are found by digest only.** Two observations that disagree but name no digest count as agreement.
- **A damaged item of a comparison cannot be replaced.** Restore the file, or assess in a new session.
- **An interrupted publication must be repaired with the release that made it,** if another release writes the report
  differently.
- **`no-gate-effect` can stand beside `Not met`.** The envelope covers the gates and the hard-gate criteria only. The
  report names the other criteria before the envelope.
- **Locks work on one computer.** Do not write to one directory from two.

Section 11 of every report states the limits of the method.
