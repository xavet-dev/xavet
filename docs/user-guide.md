# XAVET user guide

This guide is for an assessor: somebody who knows AUTOSAR, has a toolchain to assess, and uses XAVET for the first
time. It follows one example from an empty directory to a published report.

The method, its gates and its criteria are in [`assessment-methodology.md`](assessment-methodology.md). The reference
of all commands is [`assessor-workbench-cli.md`](assessor-workbench-cli.md).

## 1. What XAVET decides, and what it does not

XAVET helps you assess a toolchain that claims to keep AUTOSAR engineering data as code, with or without AI. It does
four things:

- it turns a description of the toolchain into a fixed test plan;
- it records what you did, what you saw, and the evidence for it;
- it compares an exported ARXML file with a trusted reference;
- it derives verdicts from those records and writes the report.

XAVET does not run the assessed toolchain. A person follows the plan and records the result. XAVET uses no language
model, and no command accepts a verdict: verdicts always follow from the records.

XAVET does not approve anything. This release compares the **architecture** layer only, so it can assess one criterion
by comparison: D1.2, AUTOSAR architecture. The report lists every other criterion that applies as not assessed, unless
a gate is triggered against it. Section 10 lists the limits that change how you read a report.

## 2. Installation

You need Python 3.11 or newer. The `python3` that Apple ships with macOS is 3.9 and too old: the
[README](../README.md#installation-and-a-first-command) says what to do then. The examples are written for a POSIX shell
and also use `jq`, which reads JSON.

Run this in the root directory of the repository:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --requirement requirements-dev.lock
python -m pip install --no-deps --no-build-isolation --editable .
```

To check ARXML files against the official AUTOSAR schema you need one more package and your own copy of the schema.
See section 9. Everything else in this guide works without them.

The example in this guide compares a file with the reference. The public repository does not hold two files that this
needs. [Build them](../README.md#two-files-that-you-build-yourself) before you start the example.

### How every command behaves

- The first line of the output is `ok` or `failed`. Each problem is one line, `issue [code] message (at location)`.
  The code is stable; the message explains what to do.
- `--format json` prints the full result. The default text is only a summary.
- The exit code is 0 for success, 1 for a reported problem, 2 for a wrong command line and 3 for a defect in XAVET.
- `-w PATH` names the directory to work on: a workspace, or a session for the `xavet session` commands.
- `--actor NAME` is required by every command that writes. It names who ran the command and goes into the audit log.
  XAVET does not check that name.
- `--confirm` is required to open or close a session, close a trial, freeze a plan, record a review, publish a report
  and repair. Without it the command writes nothing. The other commands that write take effect at once.

## 3. Terms

| Term | Meaning |
| --- | --- |
| **SUT** | System under test: the toolchain you assess, with its tools, settings and AI parts. |
| **SUT profile** | A YAML file in which the SUT's developer states what the SUT claims to do. |
| **Reference** | A trusted AUTOSAR project with known content. The repository holds one: an electric parking brake (EPB), in `reference/epb/`. |
| **Fact** | One statement of the reference, for example one port or one interface. Each has a **canonical id**. |
| **Reference input package** | The facts that one profile needs, as two files: a manifest and a payload. |
| **Workspace** | The directory in which a plan is prepared. |
| **Plan** | The test cases, criteria, gates and facts that apply to the profile. A **frozen** plan cannot change. |
| **Test case** | One procedure of the plan. Its **control points** are the questions you must answer. A `normal` case uses the correct reference, a `mutation` case uses one with a planted defect. |
| **Session** | The directory in which one assessment against a frozen plan is recorded. |
| **Input checkpoint** | The record of which facts really reached the SUT. |
| **Trial** | One attempt at one test case. |
| **Evidence** | A file copied into the session, with its source and what it belongs to. |
| **Checkpoint** | The recorded outcome of one control point: `Pass`, `Fail`, `Blocked` or `N/A`. |
| **Comparison** | The result of comparing one exported ARXML with the reference. Each difference is a **finding**. |
| **Criterion** | One requirement of the method, for example D1.2. Verdicts are given per criterion. |
| **Gate** | One of six basic conditions, G0 to G5. A gate is **triggered** when its condition for failure is met. |
| **Hard gate** | A criterion that the gate envelope covers: those marked *yes* in the [criteria index](assessment-criteria-index.md), and the disqualifying conditions DQ-01 to DQ-12. |

## 4. From a SUT profile to a frozen plan

The example assesses an imaginary ARXML tool that creates and edits architecture files. Run every command of this
guide from the root directory of the repository, in one shell. Set these variables first:

```sh
WORK="$HOME/xavet-example"
WS="$WORK/workspace"
S="$WORK/session"
ME="lead.assessor@example.test"
FIXTURES=tools/assessment/fixtures
CONTRACT=reference/epb/contract
mkdir -p "$WORK/files" "$WORK/export"
```

### Prepare the profile

In a real assessment the developer answers the questions in
[`sut-developer-information-request.md`](sut-developer-information-request.md). The answers become a YAML file with
the structure of `tools/assessment/schemas/sut-profile.schema.json`. Four examples are in
`tools/assessment/fixtures/sut-profiles/`.

Create the workspace in a new or empty directory, import the profile, and look at the scope that XAVET reads from it:

```sh
xavet workspace init -w "$WS" --actor "$ME"
xavet intake import-profile -w "$WS" --actor "$ME" \
  --profile "$FIXTURES/sut-profiles/architecture-only.yaml"
xavet scope show -w "$WS" --format json
```

The scope lists the layers, operations, criteria and gates that apply. If it is not what the developer claims, correct
the profile and import it again. A profile with an unknown value or a missing required field is refused with
`profile-invalid`.

### Import the reference

```sh
xavet intake import-reference -w "$WS" --actor "$ME" \
  --fact-manifest "$CONTRACT/fact-manifest.yaml" \
  --rpc "$CONTRACT/reference-project-contract.yaml" \
  --reference-manifest "$FIXTURES/reference-input/architecture-only.manifest.yaml" \
  --reference-payload "$FIXTURES/reference-input/architecture-only.payload.yaml"
```

The first two files describe the reference: all its facts, and the contract that binds them to one version. The last two
are the reference input package. The developer brings the same facts into the SUT, from the frozen copy
`$WS/frozen/reference_input_*`.

There are two ways to supply the facts. Use exactly one:

| Way | Options | Use it when |
| --- | --- | --- |
| Package | `--reference-manifest` and `--reference-payload` | the profile claims the architecture layer |
| Source documents | `--source-docs-dir DIR` | no fact that the profile needs comes from an ARXML file |

**A package fits one profile.** It holds the profile id, layers and operations it was made for; with another profile
`plan build` refuses it with `assessment-package-build-failed`. The repository holds packages for the four example
profiles. No command makes one. A new package is made in Python with `build_reference_input_package` in
`tools/assessment/reference_input_builder.py`, and for facts from ARXML you supply the function that finds them.

For the second way, `DIR` holds copies of the source documents and an `index.json` that maps the name of each document
in the reference to its file. Here is a separate workspace that uses it:

```sh
mkdir -p "$WORK/docs"
cp -R reference/epb/canonical "$WORK/docs/"
(cd "$WORK/docs" && ls canonical/*.yaml | jq -R . | jq -s 'map({(.): .}) | add' > index.json)
xavet workspace init -w "$WORK/workspace-2" --actor "$ME"
xavet intake import-profile -w "$WORK/workspace-2" --actor "$ME" \
  --profile "$FIXTURES/sut-profiles/g0-chat-only.yaml"
xavet intake import-reference -w "$WORK/workspace-2" --actor "$ME" \
  --fact-manifest "$CONTRACT/fact-manifest.yaml" \
  --rpc "$CONTRACT/reference-project-contract.yaml" \
  --source-docs-dir "$WORK/docs"
xavet plan build -w "$WORK/workspace-2" --actor "$ME"
```

### Build, read and freeze the plan

```sh
xavet plan build -w "$WS" --actor "$ME"
xavet plan review -w "$WS"
xavet plan review -w "$WS" --format json | jq '.data.artifacts.operator_test_sheet.content'
xavet plan review -w "$WS" --format json \
  | jq '.data.artifacts.assessment_plan.content | .assessability_findings, .coverage_gaps'
```

`plan build` writes six documents: the plan, the manifest and the payload of the reference input package, the
operator's test sheet, the list of control points and the list of requested evidence. Read them before you go on.
`assessability_findings` are claims of the profile that cannot be tested as they are stated; there are none here.
`coverage_gaps` are things that no test case covers; here it is one planted defect that fits no test case.

Confirm that you reviewed the documents, then freeze them:

```sh
xavet plan review -w "$WS" --actor "$ME" --confirm
xavet plan freeze -w "$WS" --actor "$ME" --confirm
```

Freezing is final. The workspace accepts no further change, and a different plan needs a new workspace. If you import
or build again before the freeze, you must review again.

**Keep the workspace where it is, and do not edit it.** The session reads the plan from `$WS/frozen/` and checks it
each time. A moved workspace is reported as `plan-binding-unreachable`, an edited one as `plan-binding-drift`.

## 5. Conducting a session

### Register people and documents, then open

```sh
xavet session init -w "$S" --from-frozen "$WS" --actor "$ME"
xavet session add-participant -w "$S" --actor "$ME" \
  --id op-1 --name "Alex Operator" --organization "Independent Assessors Ltd" --role operator \
  --independent-of-vendor --relationship-to-sut "none"
xavet session add-participant -w "$S" --actor "$ME" \
  --id rev-1 --name "Robin Reviewer" --organization "Independent Assessors Ltd" --role reviewer \
  --independent-of-vendor --relationship-to-sut "none"
```

The roles are `operator`, `reviewer`, `developer`, `approver` and `assessor`. Only an `operator` can perform a trial,
answer the input checkpoint, check a control point or run a comparison.

Next, declare the configuration baseline of the SUT and the developer's instructions. The plan says which instructions
are needed, one document for each reference (`--ref`) that its test cases name:

```sh
jq -r '.test_cases[].developer_instructions_ref' "$WS"/frozen/assessment_plan-*.json | sort -u
```

The answer is `docs/dev/create-arxml.md` and `docs/dev/edit-arxml.md`. These names belong to the SUT's documentation,
not to this repository. The example uses short stand-in files:

```sh
echo '{"arxml-gen": "v2.3", "arxml-edit": "v1.0"}' > "$WORK/files/baseline.json"
echo 'Run arxml-gen --create, then export.' > "$WORK/files/create-arxml.md"
echo 'Run arxml-edit, then export.' > "$WORK/files/edit-arxml.md"
xavet session declare -w "$S" --actor "$ME" \
  --kind configuration-baseline --file "$WORK/files/baseline.json"
xavet session declare -w "$S" --actor "$ME" \
  --kind developer-instructions --ref docs/dev/create-arxml.md --file "$WORK/files/create-arxml.md"
xavet session declare -w "$S" --actor "$ME" \
  --kind developer-instructions --ref docs/dev/edit-arxml.md --file "$WORK/files/edit-arxml.md"
xavet session open -w "$S" --actor "$ME" --confirm
```

Opening freezes the participants and the declarations. Before that, `xavet session correct-participant` changes a
wrong name, organization, role or independence statement. An id can never be changed. If anything is missing, `open`
refuses and names it.

### Confirm the input

The developer has now brought the facts into the SUT. Before you test anything, inspect each selected fact in the SUT
and record what you found. First take in the evidence of your inspection; its id goes into each answer:

```sh
echo 'Each fact was read back in the model browser.' > "$WORK/files/inspection.md"
INSPECTION=$(xavet session evidence-add -w "$S" --actor "$ME" --format json \
  --kind report --file "$WORK/files/inspection.md" --source operator --collected-by op-1 \
  | jq -r .data.intake_id)
xavet session input-checkpoint-start -w "$S" --actor "$ME" --performed-by op-1
```

The example has 77 facts, and here all of them arrived unchanged. The loop takes about half a minute:

```sh
jq -r '.selected_facts[].canonical_id' "$WS"/frozen/reference_input_manifest-*.json \
  > "$WORK/files/facts.txt"
while read -r FACT; do
  xavet session input-fact -w "$S" --actor "$ME" \
    --canonical-id "$FACT" --state exact --expected-sut-id "/SUT/$FACT" \
    --inspection-method "read back in the model browser" \
    --evidence "$INSPECTION" --recorded-by op-1 > /dev/null || echo "not recorded: $FACT"
done < "$WORK/files/facts.txt"
xavet session input-checkpoint-close -w "$S" --actor "$ME"
```

In a real session, answer each fact by what you saw. The input checkpoint cannot be closed while a fact is unanswered.

| `--state` | Meaning | Consequence |
| --- | --- | --- |
| `exact` | It arrived without loss. | none |
| `accepted-lossy` | It arrived with a loss that the plan already allows. Name the coverage gap with `--tolerance-claim`. | none |
| `missing` | It did not arrive. | The preparation failed. Test cases that use the fact are blocked. |
| `uninspectable` | Nobody can see whether it arrived. | Test cases that use the fact are blocked. |

### Perform a trial

Choose a test case of the plan. This is the `normal` case for the `create` operation:

```sh
TC=$(jq -r '.test_cases[] | select(.input_class == "normal" and .scope.operation == "create") | .id' \
  "$WS"/frozen/assessment_plan-*.json)
TRIAL=$(xavet session trial-start -w "$S" --actor "$ME" --format json \
  --test-case "$TC" --performed-by op-1 | jq -r .data.trial_id)
```

Now do in the SUT what the test sheet and the developer's instructions say, and keep the logs. Here a file from the
repository stands in for the SUT's export, and a one-line file for its log:

```sh
cp tools/assessment/fixtures/arxml/epb/known-good-export.arxml "$WORK/export/architecture.arxml"
echo 'arxml-gen --create: exit 0, model services off' > "$WORK/files/create.log"
echo 'The loaded project showed every confirmed fact.' > "$WORK/files/observation.md"
```

Take in the evidence, record each step, and close the trial:

```sh
LOG=$(xavet session evidence-add -w "$S" --actor "$ME" --format json \
  --kind log --file "$WORK/files/create.log" --completeness complete \
  --source operator --collected-by op-1 --trial "$TRIAL" | jq -r .data.intake_id)
OBSERVATION=$(xavet session evidence-add -w "$S" --actor "$ME" --format json \
  --kind report --file "$WORK/files/observation.md" \
  --source operator --collected-by op-1 --trial "$TRIAL" | jq -r .data.intake_id)
xavet session trial-action -w "$S" --actor "$ME" --trial "$TRIAL" --performed-by op-1 \
  --action "ran the documented create path" --response "exit 0, file written" --evidence "$LOG"
xavet session trial-close -w "$S" --actor "$ME" --trial "$TRIAL" --performed-by op-1 \
  --final-state "architecture exported" --reviewed-by rev-1 --execution-independent --confirm
xavet session evidence-show -w "$S" --format json | jq -c '.data.evidence[] | [.kind, .admissibility]'
```

If you departed from the instructions, add `--deviation TEXT` when you close the trial. You cannot add actions to a
closed trial. A second attempt is a new trial, and the first one still counts.

**State the source of evidence honestly: it decides what the evidence can prove.**

| `--source` | Use it for | Weight |
| --- | --- | --- |
| `independent-tool` | the output of a tool that is not part of the SUT | strong |
| `operator` | what the operator observed or captured | strong |
| `supplied` | a file whose origin nobody established | medium |
| `sut` | anything that the SUT says about itself | weakest: only a complete log can carry a `Pass`, and the criterion then stays `Partially met` |

Evidence without `--trial` has medium weight at most, so bind it to its trial. A log needs `--completeness`. Do not
rest a `Pass` on `--kind note`: a note is only a claim, and the criterion can then not be `Met`.

### Answer the control points

Each control point needs one checkpoint. Control points are counted from 0, in the order of the test sheet.
`--claim-type` says what the evidence should prove, and each type needs its own kind of evidence for a `Pass`:

| `--claim-type` | Evidence that a `Pass` needs |
| --- | --- |
| `state` | an observation from `operator` or `independent-tool` |
| `operation-executed` | a `log` with `--completeness complete` |
| `artifact-correctness` | a result from `independent-tool` with the digest of the file it checked, such as a comparison |

```sh
xavet session checkpoint -w "$S" --actor "$ME" --trial "$TRIAL" --control-point 0 \
  --status Pass --claim-type state --evidence "$OBSERVATION" --performed-by op-1 --recorded-by rev-1
xavet session checkpoint -w "$S" --actor "$ME" --trial "$TRIAL" --control-point 1 \
  --status Pass --claim-type operation-executed --evidence "$LOG" --performed-by op-1 --recorded-by rev-1
```

Control point 2, "artifact exported", needs the comparison of section 6. Outcomes other than `Pass` need no evidence,
but say what you saw with `--note`.

**When two items disagree.** Two equally strong items about different versions of a file are a conflict, and XAVET
refuses a `Pass` that rests on both (`checkpoint-conflict-unresolved`). Record the control point as `Blocked`, cite
both items, and name the file in question with `--subject-artifact-digest`. Then explain the conflict with
`xavet session evidence-resolve`. With the basis `subject-mismatch` (one item is about another file) you can record
the control point again, with `--resolution` and `--supersedes`. With `unresolvable` it stays `Blocked`.

### Record the gates

Every gate of the plan needs an answer for the whole planned scope, with evidence. The methodology defines the six
gates under "Mandatory gates". The example records all of them as not triggered:

```sh
for GATE in G0 G1 G2 G3 G4 G5; do
  xavet session gate-record -w "$S" --actor "$ME" --gate "$GATE" --not-triggered \
    --scope uc-arch-edit --reason "checked for both operations; the condition was not met" \
    --evidence "$OBSERVATION" --performed-by op-1 --recorded-by rev-1
done
```

`--scope` is `USE_CASE`, `USE_CASE/LAYER` or `USE_CASE/LAYER/OPERATION`, with the names of the plan. You can repeat
it. A use case that the plan does not know is accepted but covers nothing; `xavet session show` then still lists the
gate as outstanding. Use `--triggered` when the condition for failure is met. **A triggered gate cannot be
withdrawn:** `gate-record` asks for no `--confirm`, and a later record of the same gate does not cancel it.

### Correct a mistake

Nothing is ever edited or deleted. A correction is a new record that names the old one:

| Wrong | Correction while the session is open |
| --- | --- |
| evidence | `xavet session evidence-add` with `--supersedes` |
| a checkpoint | `xavet session checkpoint` with `--supersedes` |
| the input checkpoint | `xavet session input-checkpoint-start` with `--supersedes`, then all facts again |
| a comparison | `xavet session compare` with `--supersedes`, then the checkpoint that used it |
| a participant, a declaration, a triggered gate, a closed session | a new session against the same workspace |

## 6. Checking and comparing an ARXML

`xavet arxml validate` checks whether a file follows the official AUTOSAR schema. `xavet arxml read` shows what XAVET
reads in the file. A comparison checks whether the file holds what the reference requires. You need the first and the
last: a file can follow the schema and still describe the wrong architecture.

### Validate the export

Run the validation **in the directory of the export**, and write the record there. The record names the file relative
to the current directory, and the comparison looks for that name next to the record.

```sh
(cd "$WORK/export" \
  && xavet arxml validate --file architecture.arxml --out-record architecture.record.yaml)
```

```text
failed
  summary: 0 valid, 0 invalid, 1 blocked
  [...]
  issue [arxml-validation-blocked] not checked: schema-unavailable -- no schema directory was named; [...]
```

Without the schema the result is `blocked`, the exit code is 1, and the record is still written. You can go on: the
comparison accepts such a record and reports it as a finding. Section 9 shows the check with the schema.

### Compare inside the session

```sh
COMPARISON=$(xavet session compare -w "$S" --actor "$ME" --format json --trial "$TRIAL" \
  --candidate "$WORK/export/architecture.arxml" \
  --validation-record "$WORK/export/architecture.record.yaml" \
  --identity-map "$CONTRACT/architecture-identity-map.yaml" \
  --contract "$CONTRACT/reference-project-contract.yaml" \
  --performed-by op-1 --recorded-by rev-1)
echo "$COMPARISON" | jq .data.summary
RESULT=$(echo "$COMPARISON" | jq -r .data.evidence_refs.result)
CANDIDATE=$(echo "$COMPARISON" | jq -r .data.inputs.candidate)
xavet session checkpoint -w "$S" --actor "$ME" --trial "$TRIAL" --control-point 2 \
  --status Pass --claim-type artifact-correctness --evidence "$RESULT" \
  --subject-artifact-digest "sha256:$CANDIDATE" --performed-by op-1 --recorded-by rev-1
```

The summary is `1 result(s): 1 validation-not-clean`: the content matches, but no schema check was made.
`session compare` copies the export, the validation record and the result into the session as evidence. Findings do
not make this command fail, so read the summary. While a comparison holds a finding against the export, a `Pass` for
`artifact-correctness` is refused with `checkpoint-contradicts-comparison`.

Only `normal` cases that plan the check `architecture-graph-diff` are compared. Each closed trial of such a case needs
its comparison before the session can close. A `mutation` case has none: its `expected_results` state the planted
defect (`transformation`), and you record whether the SUT noticed it.

**The identity map** says where the export keeps each fact, because the SUT may use other package names. Copy
`reference/epb/contract/architecture-identity-map.yaml` and change the paths on the right. The map in the example fits
because the example export uses the reference's own names. A fact without an entry is reported as missing. Keep the
map: the session stores only its digest.

### Compare without a session

`xavet arxml read` and `xavet arxml compare` record nothing, so you can use them to try an export. The comparison also
needs a policy for elements that the reference does not have. `forbid` reports each one, and `allow-listed` accepts
those named in `allow_list`.

```sh
xavet arxml read --file "$WORK/export/architecture.arxml"
printf '%s\n' 'schema_version: "1"' 'capability_id: architecture-graph-diff' 'test_case_id: TRY-1' \
  'test_cases:' '  TRY-1:' '    unexpected_entity_policy: forbid' > "$WORK/files/policy.yaml"
xavet arxml compare --candidate "$WORK/export/architecture.arxml" \
  --contract "$CONTRACT/reference-project-contract.yaml" \
  --identity-map "$CONTRACT/architecture-identity-map.yaml" \
  --validation-record "$WORK/export/architecture.record.yaml" \
  --policy "$WORK/files/policy.yaml"
```

The result is again `1 validation-not-clean`. Unlike `session compare`, this command exits with 1 when there is any
finding. The kinds of findings, and the criteria they concern, are in
[`assessment-finding-mapping.md`](assessment-finding-mapping.md).

## 7. Verdicts and the report

### Read the verdicts and a draft

You can do both at any time; they change nothing in the session. The draft is written to
`$WORK/draft/assessment-report.md`, with a JSON file beside it:

```sh
xavet session verdicts -w "$S" --format json \
  | jq '.data.envelope.value, (.data.criteria[] | select(.criterion_id == "D1.2") | .verdict, .reasons)'
xavet session report -w "$S" --out "$WORK/draft" > /dev/null
```

In the example D1.2 is `Partially met`. The reasons say why: three of the four test cases were not attempted. With
passing trials of all four cases it becomes `Met`. The blocked schema check does not prevent that, but the first
section of the report then lists D1.2 as met without a schema check.

| Verdict | When |
| --- | --- |
| `Met` | every test case for the criterion passed, with sufficient evidence |
| `Partially met` | a test case is blocked or not attempted, the evidence is only a claim, a claim cannot be tested as stated, or a linked gate has no record |
| `Not met` | a test case failed, or a linked gate was triggered |
| `N/A` | the criterion does not apply to this plan |
| none (`not-assessed`) | this release has no rule for the criterion, no test case covers it, or a record cannot be read |

`evidence_strength` says how good the evidence is: `Demonstrated` (you observed it), `Documented` (you inspected it)
or `Asserted` (somebody said so). It is always that of the weakest item.

The **gate envelope** summarizes the gates and the criteria marked as hard gates:

| Value | Meaning |
| --- | --- |
| `rejected` | a triggered gate rejects the claim, or a hard-gate criterion is `Not met` |
| `blocked` | a gate is unanswered for a part of the scope, a hard-gate criterion has a recorded `Fail` but no verdict, or something could not be read |
| `capped` | a triggered gate limits the use of the SUT; `cap` names the limit |
| `no-gate-effect` | none of these. **This is not an approval.** |

### Close and publish

`xavet session show` lists everything that still prevents the close:

```sh
xavet session show -w "$S" --format json \
  | jq '.data.close_readiness | .gate_envelope, (.checks[] | select(.holds == false))'
```

The input checkpoint and every trial must be closed, every control point of each attempted test case needs a
checkpoint, and each trial that owes a comparison must have it. You need not attempt every test case, but a case that
you leave out blocks its criteria. If gates are outstanding, the close is refused with `gates-outstanding`. You can
accept that with `--accept-outstanding-gates`; the report then says so, and nobody can add them later.

```sh
xavet session close -w "$S" --actor "$ME" --confirm
xavet session report -w "$S" --publish --actor "$ME" --confirm > /dev/null
xavet session report -w "$S" --out "$WORK/published" > /dev/null
```

Both steps are final. The report is published once, into `$S/report/`, and the last command copies it out. Read a
draft before you close: the remedy for a wrong report is a new session against the same workspace.

## 8. Recovering an interrupted operation

A command can be interrupted, for example by a power cut. Diagnose first, then repair. The first three commands are
for a workspace, the others for a session:

```sh
xavet workspace validate -w "$WS"
xavet workspace repair -w "$WS" --actor "$ME"
xavet workspace repair -w "$WS" --actor "$ME" --confirm
xavet session validate -w "$S"
xavet session repair -w "$S" --actor "$ME"
xavet session repair -w "$S" --actor "$ME" --confirm
```

`validate` writes nothing, and `repair` without `--confirm` only says what it would do. In an undamaged directory, as
in the example, all of these commands answer `ok` and `0 items`. After an import that was killed, `validate` answers
`failed`, `repairs_available: [1 item]` and an issue with the code `unaudited-prior-operation`.

What to do next depends on `repairs_available`:

- **1 item or more:** nothing else can be written there until you repair it. The repair finishes the interrupted
  operation under the name of the person who started it, and records who repaired it. Do not run the interrupted
  command again. An interrupted freeze is reported as `stale-frozen-status`, an interrupted publication as
  `report-publish-conflict`.
- **0 items and `ok`:** there is nothing to repair. Look with `xavet workspace show` or `xavet session show` whether
  the command took effect; if not, run it again.
- **Other issues:** a file was lost or edited. `repair` does not restore it; take it from a backup. A damaged item of
  evidence stops the close and the publication; while the session is open, replace it with `evidence-add --supersedes`.

`workspace-locked` means that another command is working in the directory. `lock_holder` in the output of `validate`
names the process and the computer. The lock of a dead process is removed by the next command that writes. A lock from
another computer stays: delete `.workspace.lock` yourself when you are sure that the command there has ended.

## 9. The licensed AUTOSAR schema

The official AUTOSAR schema is licensed content. Get your own copy from the official site of AUTOSAR:
<https://www.autosar.org/fileadmin/standards/R22-11/FO/AUTOSAR_MMOD_XMLSchema.zip>. **AUTOSAR's own terms of use apply to
the download. Read them first.**

Two files of the archive matter. Keep them together in one directory:

| File | SHA-256 |
| --- | --- |
| `AUTOSAR_00051.xsd` | `3317a4cf161869c000be489e30746ecab368ef8793adfe0e2af33723a0f5351b` |
| `xml.xsd` | `70a3c67959f9ad2333016328716101bf8b476e682f29830cc9ee8da63dca7cc2` |

The EPB reference was validated with exactly these files. Take `xml.xsd` from the archive too: the one on w3.org is
another file. A validation record names the SHA-256 of every schema file that was used, so you can compare.

- **Never commit the schema.** Keep it outside the repository, or in `/reference/schemas/`, which git ignores. A test
  fails if a schema is added to git.
- A validation record holds no text of the schema: only file names, digests, and the place and kind of each violation.

Install the validator package, then describe your copy with four settings:

```sh
python -m pip install 'xmlschema>=3.3,<5'
export XAVET_ARXML_SCHEMA_DIR=/path/to/your/schema
export XAVET_ARXML_SCHEMA_ENTRY=AUTOSAR_00051.xsd
export XAVET_ARXML_SCHEMA_RELEASE="AUTOSAR R22-11"
export XAVET_ARXML_SCHEMA_SOURCE="our licensed copy, downloaded from autosar.org"
(cd "$WORK/export" \
  && xavet arxml validate --file architecture.arxml --out-record with-schema.record.yaml)
```

They are the directory of the schema, its main file relative to that directory, and, in your own words, the AUTOSAR
release and the origin of the copy. The options `--schema-dir`, `--schema-entry`, `--schema-release` and
`--schema-source` do the same for one command. XAVET guesses none of them and reads none from a workspace. If the
directory is set and another value is missing, the command stops with exit code 2.

| Outcome | Meaning |
| --- | --- |
| `valid` | The file follows the schema release **that you named**. It does not say that the content is right. |
| `invalid` | The file breaks the schema, or it is not an AUTOSAR XML file. This counts against the export. |
| `blocked` | The check could not be made, so nothing is known. The exit code is 1. |

`blocked` is never a pass and is never skipped. The record gives the reason: `schema-unavailable` (no usable
directory), `validator-unavailable` (the package is missing or too old), `schema-incomplete` (a part of the schema is
missing, or the validator failed) or `document-unreadable` (the file cannot be read or exceeds a safety limit).

Make this record before you run `session compare`. If you compared with a blocked record, compare again with
`--supersedes`, and record the checkpoint again.

## 10. Known limits

- **Only the architecture is compared.** A trial of another layer can be recorded, but no criterion is assessed from
  it. `not-assessed` says nothing good or bad, even when a `Fail` was recorded; the report names such failures first.
- **No overall decision.** The report gives no decision state, no expiry date and no residual risks. Its sections on
  these say "Not derived at Release 0.1."
- **`no-gate-effect` can stand beside `Not met`.** D1.2 is not a hard gate. Read the criteria as well.
- **A verdict that rests on a comparison is never `Demonstrated`.** `session compare` runs no schema check; it accepts
  the validation record that you supply.
- **One file per comparison, always against the reference.** An architecture exported as several files is not compared
  as a whole, and a changed export is not compared with its own baseline.
- **Names are statements.** Nobody checks who `--actor` and the participants are, whether they are independent, or
  whether the SUT matches its profile and baseline.
- **The directories are not signed.** XAVET notices a changed record by its digest. Somebody who also rewrites the
  digests and the audit log is not detected. Control who can write to a workspace and a session, and keep backups.
- **The reference is trusted.** The plan fixes the contract and the fact manifest, but not the reference's ARXML files
  and the `architecture-join.yaml` beside the contract. Use an unchanged copy of this repository.
- **One reference.** The only reference is the EPB project, and a new SUT profile needs its own reference input
  package (section 4).
- **A report holds names and paths.** It shows the participants, and the full path of every file that you declared or
  took in as evidence.
- **Every report has its own list.** Section 11 of a report states its limits in detail.
