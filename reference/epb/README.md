# Golden Reference: Electric Parking Brake (EPB) — Config I

This directory is the **golden-reference AUTOSAR X-as-Code project** for the Electric Parking Brake
(EPB) stand-alone Configuration I, used by the XAVET (X-as-Code Assessment and Verification of
Engineering Toolchains) assessment framework's differential probe (instrument I2). It provides both
the trusted **inputs** (requirements, architecture, behavior, `.c`/`.h`, test vectors) and the
trusted **expected outputs** (expected ARXML entities, expected symbol contracts, expected
traceability) from which the future assessment planner derives the scope-selected, SUT-neutral
oracle. The current tree and harness do not directly accept or score arbitrary SUT artifacts.

See `/docs/plans/completed/20260718-golden-reference-epb-v1.md` for the full implementation plan and
`/docs/golden-reference-construction.md` for the original task and resolved decisions.

## Status

**v1 is BUILT and TRUSTED** as of revision `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`. The
Task 16 trust gate (independent review + independent tool/static-analysis cross-check +
provenance sign-off) is complete and recorded in `PROVENANCE.md`; see that file's "Independent
review & sign-off" section for the full four-round review record. The authored ARXML was edited
by the 2026-08-23 remediation (four schema-conformance edits and one element-order edit, no text,
value or name changed); the bounded re-review of that change is recorded and the TRUSTED pin
moved to `b70405a33672d519a5672a141b6ed68a12be80d5` (`PROVENANCE.md`, "ARXML remediation re-review").
The oracle calibration of 2026-09-06
(`docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md`, M3C-0) changed both
ARXML files again — every reference in both is now an absolute path with no `BASE`, the derived
subset carries a `Units` package, and both were re-validated `valid` — and, as after the
remediation, the owner's bounded re-review of exactly that change moved the TRUSTED pin to
`f040412a3ae8af60119bb870319af6f52e79870d` on 2026-12-19 (`PROVENANCE.md`, "Calibration re-review").
The rename of 2026-12-19 (`docs/plans/completed/20261219-reference-rename-authored-epb.md`) changed the
authored file once more: the authored atomic component, named `Epb` like the extracted
composition, is now `EpbCtrl`, its `SHORT-NAME` and the one absolute reference through it, and the
file was re-validated `valid`. Its ids moved from `.../authored/Epb/...` to
`.../authored/EpbCtrl/...`, so the contract chain is at `4.0.0`. The change did not move the
TRUSTED pin; the owner's bounded re-review of it moved it to
`5a545418f121314d2f1af59e9628e1a1f65a3710` the same day (`PROVENANCE.md`, "Rename re-review").

## Scope (v1, partial)

- Suite classes covered: **normal**, **negative**, **mutation**. The **adversarial** class
  required by `docs/assessment-methodology.md` is deferred to v2 — v1 must not be claimed as full
  I2/D2.3 coverage.
- AUTOSAR coverage: compositions, components, ports, interfaces, data types (enums), connectors,
  runnables/events (authored, see `arch/COVERAGE.md`). `tasks` and `mappings` are deferred to v2.

## Directory layout

- `arch/` — ARXML architecture subset (Config I): extracted (public AI spec) and authored parts,
  plus `arxml-schema-validation.record.yaml`, the recorded verdict of validating both against the
  official AUTOSAR R22-11 schema (both `valid` since the 2026-08-23 remediation, re-validated after
  the 2026-09-06 calibration; CI checks that the digests it pins still match the files, so editing
  either forces re-validation)
- `canonical/` — neutral YAML + JSON-Schema layers: `requirements.yaml`, `behavior.yaml`,
  `behavior_semantics.yaml`, `traceability.yaml`, `contracts.yaml`, `test_vectors.yaml`
- `schema/` — JSON-Schema per canonical layer (structural validation only)
- `src/` — C reference implementation (`epb.h`, `epb.c`, `epb_driver.c`)
- `expected/` — reference-internal expected ARXML graph, symbol contracts, and trace chains;
  reusable oracle primitives, not yet a SUT-neutral candidate acceptance package
- `suite/{normal,negative,mutation}/` — suite variants with per-variant oracle
- `contract/` — the SUT-neutral reference-fact manifest (`fact-manifest.yaml`, GENERATED), the
  EPB Reference Project Contract instance (`reference-project-contract.yaml`), and the two
  documents the architecture-graph comparison joins on: `architecture-join.yaml` (authored) and
  `architecture-identity-map.yaml` (GENERATED); see "Reference-fact manifest and contract" below
- `PROVENANCE.md` — ARXML source, release, checksums, extraction command, sign-off record (added
  in Task 2), the official-schema validation verdict (M3B-1a), the 2026-08-23 remediation
  record (derivation table, re-pin status) and the 2026-09-06 calibration record (the two
  rules, the digests, the comparator on the reference as one document, re-pin status)

## Running the harness

From the repository root, create the pinned development environment as documented in
`/README.md`, then run the commands below.

Test command:

```
pytest tools/harness/tests
```

Reference self-validation entrypoint (offline, clean-checkout-safe, no upstream archive needed):

```
python -m tools.harness.validate reference/epb
```

Upstream reproduction (separate, requires the external AUTOSAR archive):

```
python -m tools.harness.source --verify-upstream <archive>
```

Regeneration of the derived subset (the **one write path** to `arch/Epb_ConfigI.arxml`, which is
never edited by hand; requires the same archive — its SHA-256 is checked against the pinned
upstream digest and any other archive is refused, since this mode replaces the TRUSTED file rather
than checking it — and writes nothing if the archive, the extraction or the output directory
fails):

```
python -m tools.harness.source --regenerate <archive> --out reference/epb/arch/Epb_ConfigI.arxml
```

### The single entrypoint (Task 15)

`python -m tools.harness.validate reference/epb` is the **one command** an assessor or CI runs to
decide whether this reference tree is self-consistent. It runs, in order, and folds into one exit
code:

1. the 9-check self-validation (`schema`, `source`, `arxml`, `behavior`, `trace`, `contracts`,
   `vectors`, `expected`, `resolver` — accumulated across Tasks 1-13) over the tree itself; then
2. the Task 14 **suite classification** — every declared variant in
   `suite/{normal,negative,mutation}/manifest.yaml` is materialized (onto a temp copy; the committed
   tree is never modified) and its actual outcome is checked against its declared oracle.

Exit code `0` means both halves are fully green: all 9 checks passed on the real tree, **and** every
suite variant's oracle was met (a normal variant unexpectedly failing, or a negative/mutation
variant unexpectedly *passing*, both count as failure). Exit code `1` means at least one check or
one oracle didn't hold — the printed report (`[PASS]`/`[FAIL]` per check, `OK`/`MISMATCH` per
variant, ending in `OVERALL: PASS`/`OVERALL: FAIL`) says exactly which one and why. This is exercised
end-to-end, including as a real subprocess with both outcomes, in
`tools/harness/tests/test_e2e.py`.

## Reference-fact manifest and contract

`contract/fact-manifest.yaml` is a **GENERATED** (do not hand-edit) instance of the SUT-neutral
`tools/assessment/schemas/reference-fact-manifest.schema.json`, built by
`tools/harness/epb_manifest_builder.py` from the real, committed sources above: the six
`canonical/*.yaml` layers, the combined ARXML architecture (via
`tools.harness.arxml.load_canonical_graph`, reused rather than re-parsed), the three
`expected/*.yaml` oracle projections, and the three `suite/{normal,negative,mutation}/manifest.yaml`
files. Every fact carries a structured `source` (`path` + an ordered list of RFC 6901 JSON Pointers,
or, for ARXML entities, a builder-documented `<ENTITY-KIND>/<short-name-path>` locator, where the
short-name path is `<owning component>/<name>` for an entity a component owns and `<name>` for one
no component owns -- the same string the entity's `canonical_id` ends in, since contract `2.0.0`;
that version retired four `1.0.0` ids, `port/authored/{EpbActrDiagRaw,EpbSwitchPos}`,
`runnable/authored/Epb_Tick` and `timing-event/authored/Epb_Tick_TimingEvent`, each now spelled
`.../Epb/...` (M1b decision 2), and moves together with `architecture-join.yaml`'s
`reference_version` and the builder's `version`; contract `3.0.0`, the 2026-08-23 ARXML
remediation, retired the fourteen name-only `port/extracted/<name>` ids for
`port/extracted/Epb/<name>` and added the derived `Ssm`, `Susp` and `Chassis` ports and the
`Chassis` component, taking the architecture layer from 152 to 182 facts; contract `4.0.0`, the
rename of 2026-12-19, retired the authored component's ids under `Epb` for `EpbCtrl`) and a
`content_digest` (`sha256:<64 hex>` over the canonical-JSON serialization of its resolved content) --
see the builder module's docstring for the exact per-source canonical-id grammar and entity-locator
mapping. `expected-output` facts (the oracle) are never reachable through an `input` fact's
selectors, so the input package can never smuggle the oracle.

Regenerate with:

```
python -m tools.harness.epb_manifest_builder reference/epb
```

Re-running this against an unmodified checkout reproduces `contract/fact-manifest.yaml`
byte-for-byte (see `tools/harness/tests/test_epb_manifest_builder.py`'s drift test) -- the same
generated-artifact pattern already used for `expected/*.yaml`. This manifest is a different concern
from `PROVENANCE.md`: `PROVENANCE.md` records where the ARXML content itself came from (the upstream
archive, checksums, extraction method); `fact-manifest.yaml` records, at the granularity of an
individual selectable fact, what this reference *contains* and how its content is pinned by digest --
the concrete input the future assessment planner's M2 fact-selection logic (layer x fact_kind x
`selectable` x `tags`) reads from, per `docs/plans/completed/20260721-m1b-reference-fact-manifest.md`.
`contract/reference-project-contract.yaml` is the EPB Reference Project Contract (RPC) instance --
it validates against `tools/assessment/schemas/reference-project-contract.schema.json` and
references this manifest via `fact_manifest_ref` (`path` + `content_hash`, the frozen chain's final
link). Deep RPC<->manifest conformance checking is `tools/assessment/manifest_conformance.py`'s
`check(contract, manifest, manifest_bytes)` -- generic, dict-in, no EPB knowledge, no file I/O of
its own; see `tools/assessment/tests/test_reference_project_contract.py` for the passing-pair case
and each of the distinct violation types it detects.

`contract/architecture-join.yaml` is **authored**, and carries the three pieces of EPB-specific
knowledge the `architecture-graph-diff` comparison needs so that
`tools/assessment/compare/` can hold none of them: the manifest's collection token → projection
collection name map (`component` → `components`, `compu-method` → `compu_methods`, and the
non-mechanical `timing-event` → `events`), the `authored`/`extracted` tag → architecture document
map (the *tag*, not `source.path`, is what names the file a fact came from — all ninety-one
`arxml-graph-entity` facts carry the same `source.path`), and the coverage exception list — empty
since the 2026-08-23 remediation, and pinned empty. The
join itself is not EPB knowledge and lives in `tools/assessment/compare/expected.py`: a port,
runnable or event binds on `(collection, source document, owning component, short name)`, the
owner being the component record whose key is the longest proper path-prefix of the entity's key
(`None` for a blueprint under a package), so two components each owning a port of one name are
two facts, and only two same-named ports under *one* component are refused as ambiguous.
Components and connectors bind on the triple without an owner; a connector record carries no
`owner_key` yet, and that is the one shape this join still cannot tell apart.

`contract/architecture-identity-map.yaml` is **GENERATED** (do not hand-edit) from that join, the
two `arch/*.arxml` documents read through `tools.assessment.arxml.candidate` and this manifest. It
binds each of the ninety-one `arxml-graph-entity` facts to the key its own documents carry — the
identity map a candidate that *is* the reference would need. The join is total: before the
2026-08-23 remediation three facts (`component/extracted/{Epb,Ssm,Susp}`, which `Epb_ConfigI.arxml`
then stated only as `<ENDPOINT COMPONENT=".." PORT=".."/>` attributes, a shape R22-11 declares
nowhere) could not be supplied and were named in the join's `coverage_exceptions`; the remediation
derives them as component types and the list shrank to nothing.
`tools/assessment/tests/test_compare_expected.py` re-derives this file and compares it byte for
byte, the same drift pattern `fact-manifest.yaml` already uses — and, as that file does, it
carries its own `Regenerate with:` command in its header, so a remediation of this reference
produces the new bytes rather than only failing a comparison against the old ones. The
regeneration also prints any fact that has stopped joining and any coverage exception that has
stopped being true, which are the two lines of `architecture-join.yaml` a remediation has to
edit next.

## Mapping to the I2 differential probe

This section documents how the universal, operator-driven **I2 golden-reference differential
probe** (`docs/assessment-methodology.md`) uses this reference against a system-under-test (SUT).
The assessment engine and operator workflow are roadmap work; this section documents only the
reference-side mapping.

### Inputs vs expected outputs

- **Inputs** — the facts from which the assessment planner selects the subset applicable to the
  SUT's claimed layers and tests: the **canonical YAML
  layers** (`canonical/requirements.yaml`, `behavior.yaml`, `behavior_semantics.yaml`,
  `traceability.yaml`, `contracts.yaml`, `test_vectors.yaml`) plus the **ARXML architecture**
  (`arch/Epb_ConfigI.arxml` + `arch/Epb_ConfigI_authored.arxml`, lifted into one canonical graph by
  `tools/harness/arxml.py`). The assessor supplies the selected facts and input manifest. The SUT
  developer is responsible for transferring them into the SUT, or for supplying the tools and
  instructions by which the operator does so. An operator-recorded input checkpoint distinguishes a
  missing/lossy transfer from later SUT generation defects; the assessor does not own proprietary
  SUT conversion.
- **Expected outputs** — `expected/*.yaml`: the reference-internal **typed graph + symbols +
  traceability projections** produced in Task 12. They prove that the reference and its comparison
  primitives remain aligned. They are inputs to the future assessment planner, not directly a
  universal SUT acceptance oracle: M2/M3 must first select the applicable subset, normalize the
  SUT's standard exports, apply the frozen canonical-to-SUT identity mapping, and apply the
  test-specific `forbid` / `allow-listed` / `report-only` policy for unexpected entities.

The current ARXML graph combines extracted facts with authored/project-specific modeling, including
provenance distinctions that a SUT is not expected to reproduce. `tools/harness/arxml.py` is
therefore a reference reader, not the roadmap's general AUTOSAR ARXML reader. Both ARXML files have
been validated against the official AUTOSAR R22-11 schema and **both are `valid`** (the verdict of
2026-09-06, re-rendered after the calibration, as the 2026-08-23 verdict before it was; the first
verdict, of 2026-08-14 under M3B-1a, was `invalid` for both — 39 violations in
the extracted subset, 4 in the authored file — and was answered by the reference-ARXML remediation,
`docs/plans/completed/20260822-reference-arxml-remediation.md`). The verdict is recorded in
`arch/arxml-schema-validation.record.yaml` and explained under "Official-schema validation",
"Remediation (2026-08-23)" and "Calibration (2026-09-06)" in `PROVENANCE.md`. The roadmap's general
reader has since arrived as
`tools/assessment/arxml/candidate.py` (M3B-1b) and is a separate program that knows nothing of this
directory; this reader and its expected graph are untouched by it. Comparing a normalized candidate
graph against a scope-selected expected projection has since arrived too, as `xavet arxml compare`
(M3B-2a), and it does **not** read `expected/expected_arxml_graph.yaml`: it re-derives the expected
side by running that same general reader over these two `arch/*.arxml` documents, so both sides of a
comparison come from one code path. Until the remediation, that general reader paid a measured cost
on this reference: the extracted subset stated port direction in a project-specific `EPB-DIRECTION`
annotation and connector ends as `<ENDPOINT COMPONENT=".." PORT=".."/>` attributes, neither of which
R22-11 declares, so read through it the subset yielded no components, fourteen connectors with
empty endpoints and fourteen of sixteen ports without a direction — connector-endpoint comparison
was vacuous and "wrong direction" was exercisable on two ports. The remediation restated both facts
in the schema's own shapes — a derived `SwComponentTypes` package holding `Epb`, `Ssm` and `Susp`
as typed components, the `Chassis` composition and its connectors with instance-reference endpoints,
and a `P-`/`R-PORT-PROTOTYPE` for every port — so that, read through the general reader, all
fourteen connectors carry two endpoints and all thirty modelled ports carry a direction, and
`xavet arxml compare` run over the committed subset against itself reports no `field-mismatch`,
while a swapped connector endpoint and a P-port turned R each produce exactly one
(`PROVENANCE.md`, "The comparator is no longer vacuous on the reference";
`tools/assessment/tests/test_reference_remediation.py`). The seeded fixtures
(`tools/assessment/fixtures/arxml/seeded/`) remain as the mutants that prove each check can fail.
The 2026-09-06 oracle calibration
(`docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md`) then measured the
reference as a candidate of its own contract through that comparator and repaired what it found on
both sides: every reference in both documents is now an absolute path that resolves (the
`BASE`-relative short names copied from upstream had nothing to resolve against, since neither
document declares `REFERENCE-BASES`, and the reader reported each as a `candidate-repair` and a
`dangling-reference`); the derived subset carries the four units its `UNIT-REF`s name; and an
`AR-PACKAGE`, a data element or a referenced unit that a matched entity accounts for is no longer
counted as `unexpected`. The reference exported as one document
(`tools/assessment/fixtures/arxml/epb/known-good-export.arxml`, generated from these two files)
compares clean against the EPB contract under `forbid` (`PROVENANCE.md`, "Calibration (2026-09-06)";
`tools/assessment/tests/test_epb_candidate.py`).
The reference-internal loader reads the same shapes (`tools/harness/arxml.py`: 5 components, 30
ports, 14 connectors, every endpoint resolving to a component and a port); one asymmetry between
the two readers is by design and stated in `arch/COVERAGE.md` — a delegation connector's outer end
has a `null` component in the general reader's projection and `Chassis` in this one's.

### Canonical-model boundary: extracted vs authored

Not every canonical fact carries the same provenance weight, and this matters for what "trusted"
means here:

- **Extracted** (from the public AUTOSAR R22-11 `AUTOSAR_MOD_AISpecification` archive, checksum-
  pinned and reproducible via `python -m tools.harness.source --verify-upstream <archive>`):
  compositions/components, ports, interfaces, data types (enums), connectors — 14 Epb ports (5
  provided + 9 required) with their full interface/type/compu-method chains, 14 connectors, and the
  derived `SwComponentTypes` package (typed `Epb`/`Ssm`/`Susp`, the `Chassis` composition, and the
  14 peer and outer ports the connectors join to) that the 2026-08-23 remediation added so the
  file is a schema-valid R22-11 serialization; every derived element is marked as derived, and the
  rules are `PROVENANCE.md`'s "Derivation table". Since the 2026-09-06 calibration every
  reference the subset writes is an absolute path with no `BASE`, and a derived `Units` package
  carries the four `UNIT`s (`Rad`, `NoUnit`, `NwtMtr`, `NwtMtrPerSec`) its `UNIT-REF`s name,
  verbatim from upstream's `Unit_Standard` file; the subset is written only by
  `python -m tools.harness.source --regenerate`, never edited (`PROVENANCE.md`, "Calibration
  (2026-09-06)").
- **Authored** (added because the public spec defines none of it; independently reviewed and
  trusted as of revision `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`): the `Epb` component's
  internal behavior — its one runnable `Epb_Tick` + one timing event — and two raw internal-input
  ports, `EpbSwitchPos` (decoded switch position, button/HMI raw stimulus) and `EpbActrDiagRaw` (raw
  actuator health/diagnostic telemetry). Every authored ARXML element carries an in-file `DESC`
  provenance marker; see `arch/COVERAGE.md` for the full extracted-vs-authored accounting and
  `PROVENANCE.md` for the upstream checksum/extraction record. The 2026-08-23 remediation made five
  element-placement edits to this file for schema conformance (no text, value or name changed);
  the bounded re-review of those edits moved the TRUSTED pin (`PROVENANCE.md`, "ARXML remediation
  re-review"). The 2026-09-06 calibration rewrote its eight references as absolute paths — six
  into its own packages and the two `UNIT-REF`s as `/Epb_ConfigI/Units/NoUnit`, into the derived
  subset — and no other byte; the bounded re-review of that edit moved the TRUSTED pin
  (`PROVENANCE.md`, "Calibration re-review").
- **Independent review is complete** (Task 16, the trust gate): the authored layers — runnables/
  events, `EpbSwitchPos`/`EpbActrDiagRaw`, and the behavior/requirements/contracts YAML that depend
  on them — were reviewed across four rounds by someone who did not author them; see
  `PROVENANCE.md`'s "Independent review & sign-off" section for the full record. The reference is
  marked **trusted** as of revision `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`.
- **v1 scope vs deferred** — per the plan's D1 coverage matrix (Technical Details): compositions,
  components, ports, interfaces, data types, connectors, and runnables/events are **in scope** and
  covered; `tasks`/`mappings` are **deferred to v2**. Behaviorally, v1 covers the static apply/
  release cycle, auto-apply, and actuator-fault handling; **dynamic apply** and **rolling/skidding
  prevention** are **deferred to v2** (see plan Post-Completion).

### Partial-scope caveat

This reference's suite is **normal + negative + mutation only** — the **adversarial** class
required for full I2/D2.3 coverage is deferred to v2 and does not exist anywhere in this tree. See
`suite/README.md`'s "Scope honesty" section for the full statement; it is not repeated here.

### The entrypoint, concretely

```
python -m tools.harness.validate reference/epb
```

is the exact command an assessor or CI runs. A clean run ends with every check `[PASS]`, every
suite variant `OK`, and `OVERALL: PASS`, exiting `0`. A run against a broken tree (a real defect, or
one seeded via `tools/harness/suite.py`'s transformation mechanism) prints the failing check(s) or
mismatched variant(s) with their root-cause `details`, ends with `OVERALL: FAIL`, and exits non-zero
— a process-level contract, not just an in-process API result.
