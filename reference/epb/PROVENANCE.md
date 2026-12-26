# PROVENANCE: `reference/epb/arch/Epb_ConfigI.arxml`

**Status:** extraction recorded (Task 2). **TRUSTED** as of revision
`5a545418f121314d2f1af59e9628e1a1f65a3710` — all three legs of the Task 16 trust gate
(independent review, independent tool/static-analysis cross-check, provenance sign-off) are
complete. This pin was moved forward from `f040412a3ae8af60119bb870319af6f52e79870d` on the
strength of a **bounded rename re-review** (2026-12-19; see the "Rename re-review" entry under
"Independent review & sign-off" for its exact scope) covering the rename of the authored
component `Epb` to `EpbCtrl`. Before that, it was moved from `b70405a33672d519a5672a141b6ed68a12be80d5` on the
strength of a **bounded calibration re-review** (2026-12-19; see the "Calibration re-review"
entry under "Independent review & sign-off" for its exact scope) covering what the 2026-09-06
oracle calibration changed in the two reference ARXML files. Before that, it was moved from
`9c8a274f9ef711cebe0f2f7761d3dc45c98299ac` on the
strength of a **bounded ARXML remediation re-review** (2026-08-23; see the "ARXML remediation
re-review" entry under "Independent review & sign-off" for its exact scope) covering the
2026-08-23 remediation of the two reference ARXML files — the EPB behavioral reference (canonical
YAML, C reference, vector suite) changed in neither and its trust basis rests unchanged on the earlier
rounds. Before that, the pin had been moved from `80dd24cef65d5516427b308cad862ad741c02c70` on the
strength of a **tooling trust-boundary re-check** (not a domain-content review) covering three
harness-tooling commits (`1448dc5`, `1717cbc`, `9c8a274`) that touched only
`tools/harness/vectors.py`, `tools/harness/suite.py`, and
`reference/epb/schema/test_vectors.schema.json` — no EPB domain content (canonical YAML, C
reference) changed. Before that, the pin was moved forward from the original
`d262b527e6b2deda9e13399ca1d84c5bd2ac0565` trust point on the strength of a **bounded** (not full)
domain re-review of the two canonical files that changed in between. See "Independent review &
sign-off" below — the "Round 5" entry for the bounded domain re-review, and the "Tooling
trust-boundary re-check" entry for the tooling check — for the full record and scope of what was
and wasn't re-checked at each step.

**Finding of 2026-08-14, closed 2026-08-23:** neither reference ARXML was schema-valid against
AUTOSAR R22-11 when first validated; both are recorded `valid` since the remediation of 2026-08-23
(`docs/plans/completed/20260822-reference-arxml-remediation.md`). See "Official-schema validation" below for
the verdict and the record, and "Remediation (2026-08-23)" for what changed. The TRUSTED pin above
was **not** moved by the finding; it was moved by the remediation's **bounded re-review of
2026-08-23** (the "ARXML remediation re-review" entry below), which covered exactly what the
remediation changed — the authored ARXML (digest `7bb24f2b…`, "Document pins" below) and the
derived subset — while the EPB behavioral reference (canonical YAML, C reference, vector suite),
which neither the finding nor the remediation touched, rests unchanged on the earlier rounds.

**Calibration of 2026-09-06 — TRUSTED pin moved on 2026-12-19:** the M3B-2a comparator, measuring the
reference as a candidate of its own contract, found every `BASE`-relative reference in both
reference ARXML files semantically dangling — neither document declares `REFERENCE-BASES`, so a
`BASE` attribute had nothing to resolve against — and thirteen `UNIT-REF`s naming units neither
document carried. The plan
`docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md` repaired both: the
extractor now writes absolute references and derives a `Units` package, the derived subset was
regenerated through `--regenerate` (digest `88593016…`, never edited) and the authored file's
eight references were rewritten by hand (`555e8c6b…`, no other byte); both were re-validated
`valid` against the same R22-11 closure on 2026-09-06, and the reference exported as one document
(the committed known-good export; "The comparator on the reference as one document" below)
now compares clean against its own contract under `forbid` — the plan's exit sentence,
measured operator-side with a `valid` record. See "Calibration (2026-09-06)" below for the
two rules, their warrants, the digests and the transcripts. As with the remediation before
it, the change itself did not move the pin: the owner's bounded re-review of exactly what the
calibration changed did, on 2026-12-19, to `f040412a…` (the "Calibration re-review" entry
below). The EPB behavioral reference (canonical YAML, C reference, vector suite), which the
calibration did not touch, rests unchanged on the earlier rounds.

**Rename of 2026-12-19 — TRUSTED pin moved on 2026-12-19:** the authored atomic component
`/Epb_ConfigI_Authored/SwComponentTypes/Epb` shared its `SHORT-NAME` with the extracted
composition `/Epb_ConfigI/SwComponentTypes/Epb`. AUTOSAR allows it, the two sitting in different
packages, but no real project names two component types alike, and some tools keep all component
types in one package and cannot import two with the same name. The owner decided to
rename the authored component to `EpbCtrl`; exactly its `SHORT-NAME` and the one absolute
reference that spells its path changed (`adf5f777…`, no other byte), the file was re-validated `valid` against the same R22-11 closure,
and the generated contract chain was regenerated (`docs/plans/completed/20261219-reference-rename-authored-epb.md`).
See "Rename (2026-12-19)" below. The change did not move the pin; the owner's bounded re-review of
it did, the same day, to `5a545418…` (the "Rename re-review" entry below). The derived subset and the EPB behavioral reference are untouched.

## Upstream source

- Package: `AUTOSAR_MOD_AISpecification.zip`
- Release: **AUTOSAR CP R22-11**
- Download location: `https://www.autosar.org/fileadmin/standards/R22-11/CP/AUTOSAR_MOD_AISpecification.zip`
- Upstream archive SHA-256: `29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863`
- Upstream files actually parsed by the extractor (`tools/harness/source.py`):
  - `AUTOSAR_MOD_AISpecification_Collection_Chassis_Blueprint.arxml`
  - `AUTOSAR_MOD_AISpecification_PortPrototypeBlueprint_Blueprint.arxml`
  - `AUTOSAR_MOD_AISpecification_PortInterface_Blueprint.arxml`
  - `AUTOSAR_MOD_AISpecification_ApplicationDataType_Blueprint.arxml`
  - `AUTOSAR_MOD_AISpecification_CompuMethod_Blueprint.arxml`
  - `AUTOSAR_MOD_AISpecification_Unit_Standard.arxml` (since the calibration of 2026-09-06: the
    four `UNIT`s the subset's `UNIT-REF`s name; see "Calibration (2026-09-06)" below)

## Derived subset

- File: `reference/epb/arch/Epb_ConfigI.arxml`
- **Epb_ConfigI.arxml SHA-256:** `88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5`
  (re-pinned by the calibration of 2026-09-06, see "Calibration (2026-09-06)" below; the
  remediation's digest `440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0` of 2026-08-23 and the
  pre-remediation digest `9ccf2cd982f77d285ef14660839f3f5fcb6a7bda721c22bec17dafa6c7156635` are kept verbatim in the
  dated records that cite them)
- Extraction command (reproducible): `python -m tools.harness.source --verify-upstream <path-to-AUTOSAR_MOD_AISpecification.zip>`
  (internally calls `tools.harness.source.extract_subset(upstream_dir)`); the file itself is
  written only by `python -m tools.harness.source --regenerate <archive> --out reference/epb/arch/Epb_ConfigI.arxml`
  — the same extraction, written to disk — added by the calibration of 2026-09-06 (see
  "Verification modes" below)
- Extraction is **deterministic**: same upstream bytes always produce the same derived-subset
  bytes (fixed traversal order, elements sorted by short name).

## Licensing note

The raw upstream ARXML files are **not** committed to this repository — they remain subject to
the AUTOSAR Terms of Use and must be sourced independently from autosar.org when reproducing the
extraction. `reference/epb/arch/Epb_ConfigI.arxml` is **our own derived, filtered extraction** —
a small, purpose-built subset (14 port blueprints + their interfaces/types/compu-methods and the
four units they name, reconstructed from upstream element content, plus a derived `SwComponentTypes` package — typed
components, the `Chassis` composition, its connectors and the port prototypes they join — produced
from upstream connector-name text by the rules in "Derivation table" below), not a copy of any
complete upstream file. It is committed to this repository with the explicit authorization of the
repository owner, who takes responsibility for AUTOSAR Terms of Use compliance for this derived
artifact.

## What the extraction actually found (important scope finding)

The public AI-Specification package does **not** contain a concrete `Epb` component-type
definition with instantiated ports/connectors — those live in a private, non-distributed
`SwComponentTypes_Example` package that upstream only references *by name* (`BASE=
"SwComponentTypes_Example"` `ELEMENT-REF`s). What upstream *does* contain, and what
`tools/harness/source.py` mechanically parses, is:

1. Reusable, direction-less `PORT-PROTOTYPE-BLUEPRINT` elements (named things like
   `EpbActrFltSt`, `SsmReqTypToEpb`, …) in `PortPrototypeBlueprint_Blueprint.arxml`.
2. A domain "collection" (`Collection_Chassis_Blueprint.arxml`) whose `ELEMENT-REF`s to
   `ASSEMBLY-SW-CONNECTOR` / `DELEGATION-SW-CONNECTOR` encode connector topology **as text**
   in the reference name itself: `<port>Of<component>To<port>Of<component>` (assembly) or
   `<outerPort>To<innerPort>Of<component>` (delegation). This is the *only* place upstream
   reveals which ports are actually wired to `Epb` in the shown example composition, and (for
   assembly connectors) which side provides (P) vs. requires (R).
3. Interface → data-element → type → compu-method chains in the remaining three files.

`source.py` combines (1) name-convention evidence (`Epb*` / `*ToEpb` port names) with (2)
mechanically-parsed connector evidence to discover the Epb port set — **not** a hand-typed port
list. Direction (P/R) is derived from assembly-connector evidence where it exists (provider side =
P, requester side = R); for the 3 ports only reachable via a delegation connector
(`EpbActvn`, `EpbDrvrActvnIndcn`, `OperMod`), the connector confirms Epb-boundary wiring but a
delegation connector does not by itself disambiguate P vs. R — those three directions are
corroborated by `docs/reference-epb-interfaces.md` (sourced from the human-readable
`AUTOSAR_EXP_AIChassis` functional description, which is **not** included in the downloaded
ARXML package and therefore is not independently mechanically re-derivable from this archive
alone). This is recorded transparently: each derived `P-PORT-PROTOTYPE` / `R-PORT-PROTOTYPE` in
the `SwComponentTypes` package carries, in its `ADMIN-DATA/SDGS/SDG[GID="XAVET-DERIVATION"]`, an
`SD GID="direction-source"` whose value is `assembly-connector` (mechanically corroborated) or
`delegation-declared` (declared, not re-derivable from connector shape) — plus the two values the
remediation added for the derived peer and outer ports, `assembly-connector-peer` and
`delegation-outer` (see "Remediation (2026-08-23)" below). Whatever its source, every derived
direction is additionally **cross-checked against upstream's own statement**: the Chassis
collection names each port as a `<component>/<port>` `ELEMENT-REF` whose `DEST` is
`P-PORT-PROTOTYPE` or `R-PORT-PROTOTYPE` (`Epb/EpbActvn` with `DEST="R-PORT-PROTOTYPE"`,
`Ssm/SsmStToEpb` with `DEST="P-PORT-PROTOTYPE"`, and so on), and the extractor refuses
(`ValueError` naming the port) any derived port prototype whose direction that `DEST` does not
state or states differently (`source.py`, `_corroborate_directions`); all 28 derived directions
agree. Before that remediation the same fact was written as a project-specific
`EPB-DIRECTION SOURCE="…"` child of each `PORT-PROTOTYPE-BLUEPRINT`, which the official schema does
not permit; the blueprints are now reconstructed verbatim and the direction lives only on the
derived port prototypes.

### Scope correction vs. the earlier manual research doc

`docs/reference-epb-interfaces.md` (written before this mechanical extraction) lists **5 provided
+ 19 required** ports for `Epb`, with a scope note already flagging that *"not all 19 required
ports are used in [Config I]; several relate to ESC coupling / dynamic apply"*. Mechanical
extraction confirms and sharpens that note:

- **5 provided ports**: all 5 (`EpbActrFltSt`, `EpbActrMod`, `EpbActrTq`, `EpbBtnCtrlSt`,
  `EpbDrvrActvnIndcn`) are corroborated — 4 by an explicit assembly connector to `Ssm`, 1
  (`EpbDrvrActvnIndcn`) by a delegation connector to the composition boundary.
- **Required ports**: only **9 of the 19** listed are mechanically corroborated by a connector
  in the Chassis collection actually wiring them to `Epb`: `EpbActvn`, `SsmReqTypToEpb`,
  `SsmStToEpb`, `VehBrkTqReqToEpb`, `VehBrkTqGrdtReqToEpb`, `OperMod`, `VehHldSt`,
  `PrkgBrkAppldIndcn`, `BodyPitchAgAbsltEstimd`.
- The remaining **10** (`VehMtnSt`, `VehSpdLgt`, `BrkPedlPsd`, `BrkActrOvrheatd`,
  `WhlBrkOvrheatd`, `WhlDirRotlMeasd`, `WhlSpdCircumlMeasd`, `WhlVAgrMeasd`,
  `YawRateMeasdByEsc`, `YawStabyInfoByEsc`) have **zero** structural evidence in the downloaded
  ARXML tying them to `Epb` — in the example collection they are wired only to the
  `CrsCtrlAndAcc` (cruise-control / ESC-coupled) component family, consistent with the doc's own
  "ESC coupling / dynamic apply" caveat. **v1's derived subset (`Epb_ConfigI.arxml`) therefore
  covers 5P + 9R = 14 ports** — this *is* the EPB stand-alone Config I subset the doc said would
  be "fixed when the reference is built." The excluded 10 are deferred along with the
  ESC-coupled/dynamic-apply behavior (out of v1 scope per the plan's Solution Overview).
- Two additional `Epb*`-named port blueprints exist upstream (`EpbActrFltSts`, `EpbBtnCtrlSts`,
  alternate client-server-style variants) but are **not** referenced by any connector in the
  Chassis collection at all — excluded as unused variants, not part of Config I.
- `docs/reference-epb-interfaces.md`'s scope note is updated to reflect this in Task 17, per the
  plan.

## Runnables/events probe (required finding)

`tools/harness/source.py:discover_runnables_and_events()` scans **every** `*.arxml` file shipped
in the upstream archive (not just the 5 files above) for `RUNNABLE-ENTITY` and any `*-EVENT`
element. Result: **zero matches in the entire package** (not just scoped to `Epb` — there are no
runnables or events anywhere in `AUTOSAR_MOD_AISpecification`, for any domain/component). This
confirms the expectation in the plan's D1 coverage matrix: the AI interface spec is a pure
application-interface catalog (compositions/components/ports/interfaces/types/connectors) with
**no internal behavior modeling**. Runnables, events, and the runnable→C-symbol link are therefore
**authored** in Task 4 (`Epb_ConfigI_authored.arxml`), with their own separate provenance, and are
subject to the same independent review as the other authored layers (Task 16 gate).

## Official-schema validation (M3B-1a, 2026-08-14; re-run after remediation, 2026-08-23; re-run after calibration, 2026-09-06; re-run after rename, 2026-12-19)

Both reference ARXML files were checked against the official AUTOSAR schema in a single run. The
machine-readable result is `reference/epb/arch/arxml-schema-validation.record.yaml`; this section
states what that record does and does not establish.

**Verdict: both files are VALID against the declared release.** The record was last re-rendered on
2026-12-19 by the same command, against the same schema closure and with the same validator, after
the rename described under "Rename (2026-12-19)" below: both documents came back `valid` with an
empty violation list, in one run. That is the fourth verdict this section has carried. The third,
of 2026-09-06, was reached the same way after the calibration described under "Calibration
(2026-09-06)" below. The second, of 2026-08-23, was reached the same way after the remediation described
under "Remediation (2026-08-23)" below — both `valid`, no violation. The first, of
2026-08-14, was **INVALID for both files** — 39 violations on the derived subset and 4 on the
authored file — and the two "What … was faulted on" sections below preserve that state in the past
tense, because it is the finding the remediation answered and a reader of the record alone cannot
see it. The re-validation took two iterations: the first run (over the regenerated subset and the
authored file as Task 2 left it) returned the subset `valid` and the authored file `invalid` with a
single `wrong-element-order` at its `TIMING-EVENT` (a `PERIOD` written before the
`START-ON-EVENT-REF` it must follow — a misplacement the M3B-1a run could not reach, because the
validator had stopped at the enclosing package's `element-not-permitted-here`); the authored file
was hand-edited to move that one element, and the second run returned both `valid`.

### What was checked, and against what

- Command: `xavet arxml validate --file reference/epb/arch/Epb_ConfigI.arxml
  --file reference/epb/arch/Epb_ConfigI_authored.arxml --schema-dir <operator-local>
  --schema-entry AUTOSAR_00051.xsd --schema-release "AUTOSAR R22-11"
  --schema-source "operator-local copy, not redistributed; AUTOSAR Foundation R22-11 Meta
  Model-generated XML Schema, Document ID 230, covered standards 4.8.0"
  --out-record reference/epb/arch/arxml-schema-validation.record.yaml`
- Validator: `xmlschema` 4.2.0 (the optional `xsd` extra), Python 3.9 — the same version on every
  run this section describes, including the 2026-08-23 re-validation. **The record names it too**,
  in its own `validator` block — not only this prose. A verdict is reproducible from its inputs
  *and* its instrument: the accepted range is `xmlschema>=3.3,<5`, and below that floor the same
  closure and the same bytes answered `blocked` for every document rather than `invalid` for two, so
  digests alone do not pin a verdict (ADR-0003, decision 4). The record was re-rendered on
  2026-08-19 when that block was added, and again on 2026-08-20 when review found the classifier
  reading `xmlschema`'s "unexpected child" phrasing backwards: three `COMPU-METHOD` violations that
  are a *misplaced* `DESC` had been recorded as elements the schema permits nowhere. Across both
  re-runs the verdict, the violation counts, the document digests and the closure digests are
  unchanged; only those three violation *kinds* moved, from `element-not-permitted-here` to
  `wrong-element-order`. The 2026-08-23 re-rendering is different in kind: the document digests
  changed because the documents did, and the verdict changed with them. The closure digests and the
  validator block did not. The 2026-09-06 re-rendering is of that second kind: both document
  digests changed because both documents did (the calibration's absolute references and the
  `Units` package), the verdict did not, and the closure digests and the validator block are
  again unchanged.
- Resolved import closure — the whole of it, keyed by path relative to the schema directory:
  - `AUTOSAR_00051.xsd` — `3317a4cf161869c000be489e30746ecab368ef8793adfe0e2af33723a0f5351b`
  - `xml.xsd` — `70a3c67959f9ad2333016328716101bf8b476e682f29830cc9ee8da63dca7cc2`

  These two files *are* the closure: `AUTOSAR_00051.xsd`'s only `schemaLocation` import is
  `xml.xsd`. The `autosar.soc` catalog shipped in the same package is imported by nothing and is
  therefore not a closure member — digesting it would describe the directory rather than the schema.

**On the release label.** It is recorded as `AUTOSAR R22-11`, not `AUTOSAR CP R22-11` as the M3B-1a
plan first wrote it. The package's own `_readme.txt` says *"Part of AUTOSAR Standard: Foundation"*,
not Classic Platform; the same file's release table maps `AUTOSAR_00051.xsd` to *"CP and AP Release
22-11 (covers 4.8.0)"*. The XML schema lives in Foundation and serves CP, so the two statements do
not conflict — but a release label is provenance, and this project's rule is that provenance is
declared from what the artifact claims and never fabricated. `AUTOSAR R22-11` is what the package
supports saying. The source label carries the package's own identifying metadata for the same
reason: Meta Model-generated XML Schema, Document Identification Number 230, status published, Part
of AUTOSAR Standard Foundation, Part of Standard Release R22-11, dated 2022-11-24, covered standards
4.8.0.

**The schema itself is not in this repository and never will be.** It is licensed AUTOSAR content
held only on the operator's machine. What is committed is the digest of every file in the closure —
the same trade this document already makes for `AUTOSAR_MOD_AISpecification.zip`. Nothing in the
record, and nothing in this section, quotes any part of a schema document or any validator message:
violations are recorded in this project's own closed vocabulary, with a structural address and a
line/column, and no text.

### Document pins

- **Epb_ConfigI.arxml SHA-256:** `88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5`
  (also recorded under "Derived subset" above; re-pinned by the calibration of 2026-09-06 —
  regenerated through `--regenerate`, never edited, see "Calibration (2026-09-06)" below — and
  the digest the 2026-09-06 `valid` verdict was reached about. It supersedes
  `440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0`, the remediation's digest of 2026-08-23 and
  the one the second `valid` verdict was reached about; the digest the 2026-08-14 `invalid`
  verdict was run against was `9ccf2cd982f77d285ef14660839f3f5fcb6a7bda721c22bec17dafa6c7156635`).
- **Epb_ConfigI_authored.arxml SHA-256:**
  `adf5f77704ee4958070f647873cadb09109f89b562622089f34e11de57fdf72c` — re-pinned by the rename
  of 2026-12-19 (see "Rename (2026-12-19)" below), and the digest the 2026-12-19 `valid` verdict was
  reached about: the authored component's `SHORT-NAME`, `Epb` → `EpbCtrl`, and the timing event's
  `START-ON-EVENT-REF`, whose absolute path runs through it, and no other byte.
  It supersedes `555e8c6be8e07a6ab3db410fb2df6a4afaddf2a64b3a75085a907c3ea656ca88`, re-pinned by the
  calibration of 2026-09-06 (see "Calibration (2026-09-06)" below;
  `docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md`, Task 3) and the
  digest the 2026-09-06 `valid` verdict was reached about. The calibration rewrote exactly the
  file's eight references as absolute paths with no `BASE`
  attribute — six into its own packages (`/Epb_ConfigI_Authored/PortInterfaces/…`,
  `/Epb_ConfigI_Authored/ApplicationDataTypes/…`, `/Epb_ConfigI_Authored/CompuMethods/…`) and the
  two `UNIT-REF`s as `/Epb_ConfigI/Units/NoUnit`, into the derived subset's `Units` package,
  because the reference is one model in two documents — and no other byte. It supersedes
  `7bb24f2b35a3069852357b0e64a90ad34d3ece8ad8cb8777e6ff6e7da92443c6` — the digest the 2026-08-23
  `valid` verdict was reached about, after the remediation's two editing rounds on this file — Task 2's
  four repairs (the root `ADMIN-DATA`, the two `COMPU-METHOD`s, and the component-type container
  `ATOMIC-SW-COMPONENT-TYPE`/`INTERNAL-BEHAVIOR` → `APPLICATION-SW-COMPONENT-TYPE`/
  `INTERNAL-BEHAVIORS`) at digest
  `4a6c739fe975e299e06e4957e4da5245a5da4e56dcd000531c5c019c4af36c54`, and Task 5's `TIMING-EVENT`
  child-order repair. The 2026-08-14 `invalid` verdict was run against
  `e1a9047e289ad27ad364fc4364b035790e0d8069d749c007da690e181034b039`, the first pin the authored
  file ever had: until then nothing detected a change to it. It is pinned here and in the
  validation record, and `tools/assessment/tests/test_reference_schema_validation.py` asserts the
  recorded digest still equals the file's current hash: changing either reference without re-running
  the validation turns the suite red rather than leaving a stale verdict standing.

### What the authored file was faulted on (`Epb_ConfigI_authored.arxml`, 4 violations, 2026-08-14; since repaired)

This is the pre-remediation state, kept in the past tense. All four were
`element-not-permitted-here` — an element appearing where the schema's content model did not admit
it:

- `/AUTOSAR[1]/ADMIN-DATA[1]` (line 3) — the file-level "AUTHORED" marker, then a `DESC`; now an
  `SDGS/SDG/SD`;
- two `COMPU-METHOD` elements under `.../AR-PACKAGE[3]/ELEMENTS[1]` (lines 81, 105) — a
  `COMPU-SCALES` written without its `COMPU-INTERNAL-TO-PHYS` wrapper; now wrapped;
- `.../AR-PACKAGE[4]/ELEMENTS[1]` (line 128) — the package holding the software-component
  definition, then an `ATOMIC-SW-COMPONENT-TYPE` with an `INTERNAL-BEHAVIOR` child; now an
  `APPLICATION-SW-COMPONENT-TYPE` with `INTERNAL-BEHAVIORS/SWC-INTERNAL-BEHAVIOR`.

Repairing the fourth exposed a fifth the 2026-08-14 run had not reached, reported by the first
re-validation run of 2026-08-23: one `wrong-element-order` at
`.../APPLICATION-SW-COMPONENT-TYPE[1]/INTERNAL-BEHAVIORS[1]/SWC-INTERNAL-BEHAVIOR[1]/EVENTS[1]/TIMING-EVENT[1]`
(line 163), a `PERIOD` written before the `START-ON-EVENT-REF`. Moved; the second run reported
nothing. No `L-2` text, no value and no name in the authored file changed in any of these repairs.

### What the derived subset was faulted on (`Epb_ConfigI.arxml`, 39 violations, 2026-08-14; since repaired)

This is the pre-remediation state, kept in the past tense; the file carrying it
(`9ccf2cd9…`) was regenerated, never edited, and the regenerated file (`3bcb4edf…`; re-pinned the
same day to `440f8fd6…` for a `DESC` rewording, see "The `--verify-upstream` run" below) was `valid`
on the first re-validation run of 2026-08-23. At 26 distinct addresses. **Twenty-nine of the
thirty-nine were this project's own deliberate, already-documented deviations**, in three separate
classes; ten were not documented anywhere:

- `/AUTOSAR[1]/ADMIN-DATA[1]` (1) — the offending child is the `DESC` holding this file's own
  "DERIVED SUBSET" provenance note (then at `Epb_ConfigI.arxml:3-5`), written by the extractor so
  the file says what it is. **Deliberate and documented** — overturned by the remediation (moved
  into `ADMIN-DATA/SDGS`).
- all 14 `PORT-PROTOTYPE-BLUEPRINT` elements (14) — the extractor deliberately added an
  `EPB-DIRECTION SOURCE="…"` annotation to each blueprint (see "What the extraction actually found"
  above), and that element was this project's own, not AUTOSAR's. **Deliberate and documented** —
  overturned (the direction evidence moved onto the derived port prototypes as an `SD`).
- `.../AR-PACKAGE[5]/ELEMENTS[1]`, the connector package (14 at one address, reported once per
  offending child: 11 `ASSEMBLY-SW-CONNECTOR` and 3 `DELEGATION-SW-CONNECTOR`) — a project-specific
  derivation, stated as one in the file's then extraction narrative (*"The EPB-DIRECTION and
  Connectors elements are project-specific annotations/derivations, not upstream AUTOSAR
  elements"*) and in `reference/epb/README.md`. Upstream names these connectors only as
  unstructured `ELEMENT-REF` text. **Deliberate and documented** — overturned (the connectors now
  live in a composition, in the schema's own shapes; see the derivation table below).
- 10 `COMPU-METHOD` elements (10) — **the undocumented remainder, and the only part of that verdict
  that was a surprise.** Seven were a `COMPU-SCALES` written without its `COMPU-INTERNAL-TO-PHYS`
  wrapper (`element-not-permitted-here`); three were a `DESC` the schema *does* declare for a
  `COMPU-METHOD`, written after `CATEGORY` instead of before it (`wrong-element-order` — a
  misplaced element, not a forbidden one, so the repair was to move it and not to delete it).
  Both repaired in the extractor.

All but those three were `element-not-permitted-here`.

### What this does and does not establish

- It **does** establish that both files are now a schema-conformant AUTOSAR serialization of the
  release named above — and, through its history, that neither was on 2026-08-14 and where.
- It **does not** say anything about the reference's *semantic* correctness in either direction. A
  schema-valid document is not a correct one, and a schema-invalid one is not thereby semantically
  wrong: `docs/assurance-driven-ai-enabled-autosar-x-as-code-assessment.md` already lists XSD
  validation among the insufficient evidences for a semantic AUTOSAR claim, and
  `docs/assessment-methodology.md:92` names "XSD-valid-but-semantically-invalid" as its own test
  category. The EPB behavioral reference — the canonical YAML, the C reference and the vector suite
  the TRUSTED pin above rests on — is untouched by this finding and its trust basis is unchanged.
- It **does not** repair anything by itself. The repair was the remediation plan's, described
  under "Remediation (2026-08-23)" below; this section records what the re-validation found.

### Disposition of `REVIEW_FINDINGS_2026-07-18.md:88`

That finding read: *"The authored ARXML should be validated against the official R22-11 XSD — the
single ATOMIC-SW-COMPONENT-TYPE and singular INTERNAL-BEHAVIOR look suspicious for a
standard-conformant AUTOSAR serialization."*

**Status: discharged by validation, remediated (this section), TRUSTED pin moved (2026-08-23).** The
check the finding asked for was performed against the release it named on 2026-08-14, and the
reviewer's suspicion was confirmed rather than dispelled: the container holding that component
definition was among the four faulted addresses. `REMEDIATION_SPEC_2026-07-18.md:68` deferred this
check to M3; M3B-1a delivered it. The repair followed in its own plan
(`docs/plans/completed/20260822-reference-arxml-remediation.md`), and on 2026-08-23 both files were
re-validated `valid` against the same closure. What the repair had to contend with, as foreseen when
the finding was discharged, was a scope of its own:

- it changes a **TRUSTED**, revision-pinned artifact — a pin this document records as having been
  moved twice already, each time with a written justification of exactly what was re-reviewed;
- `tools/assessment/manifest_conformance.py`, `tools/assessment/reference_selector.py`,
  `tools/assessment/tests/test_m1a_acceptance.py`, the `reference-input` fixtures and the EPB
  acceptance suites all consume these files;
- the derived subset is produced *mechanically* by `tools/harness/source.py`, so repairing it means
  changing the extractor and re-verifying the extraction against the upstream archive — not editing
  a file;
- and **three whole classes** of the derived subset's violations — the header `ADMIN-DATA/DESC`
  provenance note (1), the `EPB-DIRECTION` annotations (14) and the connector package (14), 29 of
  the 39 between them — were deliberate design decisions that the repair had to overturn or
  preserve on purpose, not by accident. It overturned all three, each with a stated replacement
  (see "Remediation (2026-08-23)"). Only the 10 `COMPU-METHOD` violations were undocumented, and
  three of those were a misplaced `DESC` rather than a forbidden element: the repair there was to
  move it, not to remove it.

That work got its own plan, and the plan's nine tasks are done. Its bounded review and the TRUSTED
re-pin that the changed authored file (digest `7bb24f2b…`, "Document pins" above) called for are
**recorded**: the "ARXML remediation re-review" entry under "Independent review & sign-off" states
exactly what was re-read and moves the pin to `b70405a33672d519a5672a141b6ed68a12be80d5`. The behavioral
sign-off rounds still name the revisions they were given at and are not rewritten; the record says
the files are schema-valid, the re-review says the changed files were read, and the earlier rounds
say which revision of the unchanged reference was behaviorally reviewed — three statements about
three properties, all true.

## Remediation (2026-08-23)

The plan `docs/plans/completed/20260822-reference-arxml-remediation.md` repairs the derived subset so that it
is a schema-conformant R22-11 serialization **without changing any upstream fact**. The extractor
(`tools/harness/source.py`) was changed, the subset was **regenerated** from the same archive
(`AUTOSAR_MOD_AISpecification.zip`, SHA-256
`29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863`, unchanged since the
"Upstream source" section above), and the file was never hand-edited. The three deliberate
violation classes the M3B-1a record names were overturned on purpose, as follows.

- The header provenance note moved from an `ADMIN-DATA/DESC` (not permitted there) into
  `ADMIN-DATA/SDGS/SDG[GID="XAVET-DERIVATION"]/SD[GID="provenance"]`, which the schema does permit
  and which is the AUTOSAR-sanctioned place for tool-specific data.
- The fourteen `EPB-DIRECTION` children of the `PORT-PROTOTYPE-BLUEPRINT`s are gone; the blueprints
  are now reconstructed verbatim from upstream. The direction evidence did not go away — it moved
  onto the derived port prototypes (below), as an `SD GID="direction-source"` under the same SDG GID.
- The project-specific `Connectors` package (bare `ASSEMBLY-SW-CONNECTOR`/`DELEGATION-SW-CONNECTOR`
  elements with `ENDPOINT` children directly under `ELEMENTS`) is gone. In its place the subset now
  carries a `SwComponentTypes` package holding the component types, the composition and the
  connectors in the shapes the schema defines — and therefore also the **derived** port prototypes
  those connectors need to refer to. This is the one place the remediation *adds* content that is
  not a verbatim upstream element, and so it is governed by the derivation table below.
- The ten `COMPU-METHOD` violations were repaired as the M3B-1a record said they should be:
  `DESC` before `CATEGORY`, `COMPU-SCALES` inside `COMPU-INTERNAL-TO-PHYS`. No compu-method value
  changed.

### Derivation table

Everything in the `SwComponentTypes` package is produced from upstream text by the rules below,
each with its warrant, in the same spirit as the `_DECLARED_DIRECTION` table in `source.py`.
Every derived element carries a `DESC` saying it is derived, and every derived port prototype
carries its `direction-source` in `ADMIN-DATA/SDGS/SDG[GID="XAVET-DERIVATION"]`. The Chassis
collection also names every port the rules below derive — the `Epb` ports, the peer ports and the
outer ports alike — as a `<component>/<port>` `ELEMENT-REF` whose `DEST` is `P-PORT-PROTOTYPE` or
`R-PORT-PROTOTYPE`; that `DEST` is upstream's own statement of the port's **name and direction**,
and the extractor cross-checks every derived direction against it (`_corroborate_directions`,
refusing on disagreement or absence). So for rules 1-3 the name and the direction are corroborated
by upstream; only the **interface** of a peer or outer port is an inference.

| # | Derived element | Rule | Warrant |
|---|---|---|---|
| 1 | An `Epb` port prototype's **direction and interface** | From the `PortFact` the extractor already computed: the interface from the `PORT-PROTOTYPE-BLUEPRINT`'s interface ref, the direction from assembly-connector evidence (provider side = P, requester side = R) or, for the three delegation-only ports, from the declared table. `direction-source` = `assembly-connector` / `delegation-declared`. | Unchanged from the original extraction ("What the extraction actually found" above). Corroborated on the `Epb` side by `docs/reference-epb-interfaces.md`, and the direction — the declared one of the three delegation-only ports included — by the `DEST` of upstream's `Epb/<port>` `ELEMENT-REF` (cross-checked by the extractor). |
| 2 | A **peer port** on `Ssm` / `Susp` | Its name is the peer port's name in the assembly-connector text (`<port>Of<component>To<port>Of<component>`); its interface is the `Epb` port's interface; its direction is the opposite of the `Epb` port's. `direction-source` = `assembly-connector-peer`. | **Name and direction corroborated by upstream; interface inferred.** The direction (opposite of the `Epb` end) is cross-checked against the `DEST` of upstream's own `Ssm/<port>` / `Susp/<port>` `ELEMENT-REF` and refused on disagreement. That an assembly connector joins one interface's P-port to its R-port is an AUTOSAR rule, not an upstream fact, so the interface is an inference; `docs/reference-epb-interfaces.md` does not corroborate the peer side. A same-component assembly connector, one without an `Epb` end, one whose peer is the composition itself, an `Epb` port the text names but the facts do not carry, or two connectors deriving the same peer with conflicting interface/direction are refused by the extractor (`ValueError`), not guessed. |
| 3 | A delegation connector's **outer port** on the composition | The outer port takes the inner (`Epb`) port's interface and direction, under the outer name the delegation text gives (`<outerPort>To<innerPort>Of<component>`). `direction-source` = `delegation-outer`. | **Name and direction corroborated by upstream; interface inferred.** The direction inherits the inner port's — including the declared direction of the three delegation-only ports — and is cross-checked against the `DEST` of upstream's own `Chassis/<port>` `ELEMENT-REF`, refused on disagreement. That a delegation connector links same-kind ports at two nesting levels, and so the outer port carries the inner port's interface, is an AUTOSAR rule, not an upstream fact: the interface is the inference. |
| 4 | `Epb`, `Ssm`, `Susp` emitted as **`COMPOSITION-SW-COMPONENT-TYPE`** with `PORTS` only | Each is written as a composition carrying its port prototypes directly, with `COMPONENTS` and `CONNECTORS` omitted. | **Upstream's own statement.** Every `ELEMENT-REF` to these three in the Chassis collection carries `DEST="COMPOSITION-SW-COMPONENT-TYPE"`, and no `ATOMIC-` reference exists anywhere in that file (measured in the plan's Task 1). A composition may carry ports directly and its components/connectors may be empty, so the derived type states exactly what upstream states and no more. The **authored** `Epb` (`Epb_ConfigI_authored.arxml`) stays the `APPLICATION-SW-COMPONENT-TYPE` it is, at its own path, because it hosts an internal behavior a composition cannot. |
| 5 | The **composition** `Chassis` | The one composition named in the Chassis collection whose short name prefixes every EPB connector reference (`Chassis/<connector>`). It carries the three `SW-COMPONENT-PROTOTYPE`s (typed by rule 4), the outer ports (rule 3), and the connectors as `ASSEMBLY-SW-CONNECTOR` (`PROVIDER-IREF`/`REQUESTER-IREF`) and `DELEGATION-SW-CONNECTOR` (`INNER-PORT-IREF`/`OUTER-PORT-REF`) with instance refs into the prototypes. | **Measured, with a stated criterion.** The collection references sixteen compositions (including `Epb`, `Ssm` and `Susp` themselves), so "exactly one composition reference" is *not* the criterion; the criterion is "exactly one prefixing composition", and the extractor refuses (`ValueError` naming the count) if zero or more than one composition prefixes the connector refs. All fourteen EPB connector refs carry the text `Chassis/<connector>` with `BASE="SwComponentTypes_Example"`. The `Chassis` package itself is not shipped in the archive. |

What the regenerated file therefore contains, measured on the committed bytes of 2026-08-23 (the
calibration of 2026-09-06 added a seventh package, `Units`, and absolutized every reference; see
"Calibration (2026-09-06)" below): six `AR-PACKAGE`s
(`Epb_ConfigI` and its children `PortPrototypeBlueprints`, `PortInterfaces`,
`ApplicationDataTypes`, `CompuMethods`, `SwComponentTypes`); under `SwComponentTypes` the types
`Epb` (5 P + 9 R ports, the same fourteen as before), `Ssm` (6 P + 4 R peer ports), `Susp` (1 P
peer port) and the composition `Chassis` (1 P + 2 R outer ports, 3 component prototypes, 11
assembly + 3 delegation connectors — the same fourteen connector names as before); 28
`direction-source` entries in all; no element outside the `http://autosar.org/schema/r4.0`
namespace and no `EPB-DIRECTION` or `ENDPOINT` tag. `tools/harness/tests/test_source.py` pins
those last two facts on the committed file.

### The `--verify-upstream` run

    $ shasum -a 256 AUTOSAR_MOD_AISpecification.zip
    29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863
    $ python -m tools.harness.source --verify-upstream AUTOSAR_MOD_AISpecification.zip
    [PASS] upstream reproduction OK (440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0)
    $ python -m tools.harness.source reference/epb
    [PASS] offline verify OK (440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0)

Run on 2026-08-23, after the review re-pin described next. The resulting file digest,
`440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0`, is the pin recorded under
"Derived subset" and "Document pins" above. It is the **second** digest the remediation produced:
the first regeneration, at the revision following `734a5e0` (the extractor change), hashed to
`3bcb4edf06a553a758b0b6d7fe57ddcaa79d5c4159dc88c79642b8494090ba38` and was the file the first
`valid` verdict, the three `compare` runs and the downstream chain were first measured on. Code
review then found that the `DESC` of the fourteen derived peer/outer port prototypes still read
"it is an inference, not an upstream fact" — contradicting the derivation table above, which the
same review had corrected to say that the direction is corroborated by the `DEST` of upstream's own
`<component>/<port>` `ELEMENT-REF` and only the interface is inferred. The two derivation strings
in `source.py` were reworded to state that warrant, and the file was regenerated through
`extract_subset` (never edited) to `440f8fd6…`; nothing but those fourteen `DESC` texts differs
between the two files. The schema re-validation, the three `compare` runs and the chain were then
re-run on the new bytes, as the sections below record. The pre-remediation digest
`9ccf2cd982f77d285ef14660839f3f5fcb6a7bda721c22bec17dafa6c7156635` remains in the dated
records that cite it (the M3B-1a verdict and the TRUSTED sign-off), which describe what was
verified at *their* revisions and are not rewritten. The official-schema re-validation of both
files, and the re-rendering of the validation record as `valid`, followed on the same day; see
"Official-schema validation" above for the verdict and the one further authored-file repair it
required.

### The comparator is no longer vacuous on the reference (operator-side, 2026-08-23)

Three `xavet arxml compare` runs (`docs/plans/completed/20260822-reference-arxml-remediation.md`, Task 8;
re-run on the re-pinned `440f8fd6…` bytes after the `DESC` rewording, with the same three outcomes
— the table records the re-run's digests),
each against the committed contract (`reference-project-contract.yaml`, SHA-256
`e7378ead3ad22083ae2bda7e396699a69be3873ab21c2ae092dc2170ffbfc527`) and identity map
(`architecture-identity-map.yaml`, `e310a2059806edfaf2ce6f83cc2ce5ae024df24c02b6f846b183518c41b7fcbf`),
under a `report-only` policy (`TC-ARCH-01`), `--detected-at 2026-08-23T00:00:00Z`. The two mutants
were made in a scratch directory outside the repository and each was validated against the
operator-local R22-11 schema first (same closure digests and `xmlschema` 4.2.0 as the committed
record), because `compare` refuses a candidate whose bytes no record describes. The CI-side
equivalent — the same three cases over the projection, needing no schema — is
`tools/assessment/tests/test_reference_remediation.py`.

| Run | Candidate (SHA-256) | Record (SHA-256), outcome | Findings beyond the shared baseline |
|---|---|---|---|
| 1. the committed `Epb_ConfigI.arxml` | `440f8fd6…9de2c0` (the committed bytes) | the committed `arxml-schema-validation.record.yaml`, `b8fb33a1…9ded06`, `valid` | **none**: 0 `field-mismatch`, and not one `missing-required-entity` for a fact the derived document holds |
| 2. swapped connector endpoint — `Chassis/BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb`'s `TARGET-R-PORT-REF` re-pointed from `Epb/BodyPitchAgAbsltEstimd` to `Epb/PrkgBrkAppldIndcn` | `ef548690c45ed9024e54a97a9c381288d23a6ff44467141b286b696ad1ccf5ac` | `51ed2b2c1e731bf69ac3b5f77bb22d796269d4af5e7a899d945c51f9fbba0280`, `valid`, 0 violations | exactly one `field-mismatch`: `connector/extracted/BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb`, field `endpoints` |
| 3. P-port turned R — `Epb/EpbActrFltSt`'s `P-PORT-PROTOTYPE` rewritten as `R-PORT-PROTOTYPE` (`PROVIDED-` → `REQUIRED-INTERFACE-TREF`, interface unchanged) | `0809faf5c1effd1cb1a9539bfcf79b4bd54b5bbd1de7ad3d18a85573d28c0950` | `f1e0a030c2b10ecd023b0e50b8cc42f9ccd2ea1d46e3e939dea6f734a179142a`, `valid`, 0 violations | exactly one `field-mismatch`: `port/extracted/Epb/EpbActrFltSt`, field `direction`, "expected 'P', candidate 'R'" |

The shared baseline every run reports, for the record: 144 results — 11 `missing-required-entity`
(exactly the eleven `…/authored/…` facts, which live in `Epb_ConfigI_authored.arxml`; `compare`
takes one candidate, and `docs/assessor-workbench-cli.md` §4.6 says neither EPB document alone
compares clean for that reason), 37 `unexpected-entity` under `report-only` (the six packages, the
three `SW-COMPONENT-PROTOTYPE`s, the fourteen blueprints, the fourteen data elements), and 48
`dangling-reference` + 48 `candidate-repair`, the reference's own reference-escaped `TREF`s that
`REFERENCE_DEFECT_COUNT` already pins. Before the remediation the expected side held no endpoint and
no direction, so runs 2 and 3 would have been indistinguishable from run 1.

Commands (the mutant directory as the working directory for `validate`, so that the record's keys
are stated against the record's own directory — which is what `compare` resolves a candidate
against; the committed record, written from the repository root, keys its documents
`reference/epb/arch/…`, so run 1 used a scratch copy of the committed record beside a byte-identical
copy of the candidate at that relative path):

    $ xavet arxml validate --file Epb_ConfigI.arxml --schema-dir <operator-local> \
        --schema-entry AUTOSAR_00051.xsd --schema-release "AUTOSAR R22-11" \
        --schema-source "<as in the committed record>" --out-record arxml-schema-validation.record.yaml
    $ xavet arxml compare --format json --candidate <dir>/Epb_ConfigI.arxml \
        --contract reference/epb/contract/reference-project-contract.yaml \
        --identity-map reference/epb/contract/architecture-identity-map.yaml \
        --validation-record <dir>/arxml-schema-validation.record.yaml \
        --policy <scratch>/policy.yaml --detected-at 2026-08-23T00:00:00Z

### What followed downstream (loader, generated chain, pins)

The two reference files are the head of a generated chain, and the remediation regenerated every
link in order, each link's drift test green before the next was touched
(`docs/plans/completed/20260822-reference-arxml-remediation.md`, Task 7):

- `tools/harness/arxml.py`, the reference-internal loader, now reads the standard shapes — the
  `*-SW-COMPONENT-TYPE`s, their `P-`/`R-PORT-PROTOTYPE`s (direction from the element tag,
  `direction_source` from the `XAVET-DERIVATION` SDG), and a composition's connectors through their
  instance references — and no longer synthesizes components from `ENDPOINT` attributes or reads
  `EPB-DIRECTION`. One parser serves both files. The graph it builds, measured by
  `python -m tools.harness.validate reference/epb`: 5 components (`Epb`, `Ssm`, `Susp`, `Chassis`
  extracted; `Epb` authored), 30 ports, 16 interfaces, 12 data types, 12 compu-methods, 14
  connectors, 1 runnable, 1 event; 9/9 self-validation checks and every suite variant pass.
- `expected/expected_arxml_graph.yaml` (91 rows, every port owner-qualified), the mutation suite's
  `mut_flipped_expected_port_direction` target, `contract/fact-manifest.yaml`,
  `contract/reference-project-contract.yaml` (`content_hash` `sha256:e078416b…`),
  `contract/architecture-identity-map.yaml` (91 entries), the four `reference-input` fixture pairs
  and the four assessment-plan fixtures were regenerated from the remediated files, in that order.
- The contract, the join and the builder moved together to version **`3.0.0`**: the fourteen
  name-only `port/extracted/<name>` ids (and their fourteen `arxml-graph-entity` mirrors) were
  retired for `port/extracted/Epb/<name>`, and the derived `Ssm`/`Susp`/`Chassis` ports and the
  `Chassis` component were added — the manifest's architecture layer went from 152 to 182 facts, its
  `arxml-graph-entity` half from 76 to 91, and every one of the 91 now joins
  (`architecture-join.yaml`'s `coverage_exceptions` is empty and pinned empty).
- The SUT-neutral reader (`tools/assessment/arxml/`) and its fixtures were not changed; measured
  through it, `Epb_ConfigI.arxml` holds 878 elements (117 `SHORT-NAME`-bearing, 761 not) and the
  authored file 122 (19 / 103), pinned by `tools/assessment/tests/test_arxml_entities.py`. The
  fourteen upstream `PORT-PROTOTYPE-BLUEPRINT`s, reconstructed verbatim, still read back through it
  as ownerless, directionless ports that no fact names; they fall beside the unknown entities and
  join nothing, which is why the projection's modelled-port count is 30 while the reader sees 44.

## Calibration (2026-09-06)

The plan `docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md` (M3C-0) repairs
what the M3B-2a comparator found when it measured the reference as a candidate of its own contract:
every `INTERFACE-REF`, `TYPE-TREF`, `COMPU-METHOD-REF` and `UNIT-REF` the derived subset wrote — 51
of them — and the authored file's eight references were `BASE`-relative short names copied from
upstream, while neither document declares `REFERENCE-BASES`. A `BASE` attribute with nothing to
resolve against is schema-valid AUTOSAR whose references are semantically dangling, and the
comparator read them as the 48 `candidate-repair` + 48 `dangling-reference` "shared baseline" of the
2026-08-23 table above (plus eight of each from the authored file, once the two documents are read
as one). Beneath that, thirteen of the derived `UNIT-REF`s (and the authored file's two) named units
— `Rad`, `NoUnit`, `NwtMtr`, `NwtMtrPerSec` — that existed in neither document: they live in
upstream's `AUTOSAR_MOD_AISpecification_Unit_Standard.arxml`, which the extraction had never parsed.

As with the remediation, the extractor (`tools/harness/source.py`) was changed and the subset was
**regenerated** from the same archive (`AUTOSAR_MOD_AISpecification.zip`, SHA-256
`29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863`, unchanged since the "Upstream source" section
above) — this time through the write mode the remediation lacked, `--regenerate` — and the file was
never hand-edited. The authored file's eight references were rewritten by hand and no other byte of
it changed (plan Task 3). The harness reader (`tools/harness/arxml.py`) was made indifferent to the
spelling **first**: it reduces every reference to its last segment, as it already did for port
interface references, so the expected graph, the fact manifest, the contract and the identity map
read the same from either spelling and do not move; the plan's Task 5 asserts that against the
committed bytes rather than arguing it.

### The two rules

| # | Rule | Warrant |
|---|---|---|
| 1 | **Absolute references, no `BASE`.** Every reference the derived subset writes is an absolute AUTOSAR path: `/Epb_ConfigI/PortInterfaces/<name>` (`INTERFACE-REF`, `PROVIDED-`/`REQUIRED-INTERFACE-TREF`), `/Epb_ConfigI/ApplicationDataTypes/<name>` (`TYPE-TREF`), `/Epb_ConfigI/CompuMethods/<name>` (`COMPU-METHOD-REF`), `/Epb_ConfigI/Units/<name>` (`UNIT-REF`); no element carries a `BASE` attribute. The authored file's references are `/Epb_ConfigI_Authored/…` for its own packages and `/Epb_ConfigI/Units/NoUnit` for the unit. | Three facts. **(a)** The extractor's own stated intent: its path comment read *"every reference the derived elements carry is absolute, so a reader needs no REFERENCE-BASE"* — true of the derived `SwComponentTypes` package since the remediation, false of the five verbatim-package emitters, which copied upstream's bare short names under a `BASE` this document never declared; the comment now says so. **(b)** The seeded synthetic family (`tools/assessment/fixtures/arxml/seeded/`), the comparator's own calibration set, writes absolute references and no `BASE`, and its tests name the EPB reference's former style as the shape that would emit dozens of repairs. **(c)** The semantic fact: AUTOSAR resolves a `BASE` attribute against a declared `REFERENCE-BASE`, and an undeclared base resolves nothing; the reader's honest treatment of one (anchor at the root, record the repair, report the dangle) is what produced the 48 + 48. A cross-document absolute reference — the authored file into the derived `Units` — is ordinary AUTOSAR: the reference is one model in two documents. |
| 2 | **The `Units` package.** `/Epb_ConfigI/Units` carries, in the order they are first referenced (the `ApplicationDataTypes` package's own order: `Rad`, `NoUnit`, `NwtMtr`, `NwtMtrPerSec`), exactly the `UNIT`s the carried `UNIT-REF`s name, each with its `SHORT-NAME`, `DISPLAY-NAME` and `FACTOR-SI-TO-UNIT` verbatim from upstream. Upstream's `LONG-NAME` and `DESC` are dropped as documentation the subset does not carry; its `PHYSICAL-DIMENSION-REF` (itself `BASE`-relative into a package not carried) is dropped because its target is not carried; none of the four defines `OFFSET-SI-TO-UNIT`, so none is written. The extractor refuses (`ExtractionError`) a referenced unit the file does not define, and a `Units` package that is not exactly the referenced set in that order. | Upstream's `AUTOSAR_MOD_AISpecification_Unit_Standard.arxml`: 30 `UNIT`s, all in its one package `Units_obsolete` — the derived package is named `Units` because that is what the carried `UNIT-REF`s named. Absolutizing the thirteen `UNIT-REF`s without carrying their targets would have turned a visibly relative reference into a confident absolute path to nothing. Every child of `UNIT` is `minOccurs="0"` in R22-11 (`AUTOSAR_00051.xsd`, group `UNIT`), and the re-validation below confirms the four as written. No physical dimension and no unit documentation is carried, by the plan's stated scope ("What this plan deliberately does not do"). |

Both rules are stated in `source.py`'s module docstring ("Calibration (2026-09-06)") and in the
file-level provenance `SD` the extractor writes into the subset's root `ADMIN-DATA`, so the
document says of itself what this section says of it.

### Digests before and after

| File | Before (2026-08-23) | After (2026-09-06) |
|---|---|---|
| `reference/epb/arch/Epb_ConfigI.arxml` (regenerated, never edited) | `440f8fd6fb3cd8aaa50541c18dd0018bd1e51f2fb707a5ae94f8da42a09de2c0` | `88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5` |
| `reference/epb/arch/Epb_ConfigI_authored.arxml` (eight lines by hand) | `7bb24f2b35a3069852357b0e64a90ad34d3ece8ad8cb8777e6ff6e7da92443c6` | `555e8c6be8e07a6ab3db410fb2df6a4afaddf2a64b3a75085a907c3ea656ca88` |
| `reference/epb/arch/arxml-schema-validation.record.yaml` (re-rendered) | `b8fb33a11848883b1c15af79b470c5687c3b92168c610595eb04f0497e9ded06` | `1d4f730e1e31b3100239612243556a8336f4351ec65152e2682615e9296a91c0` |

What differs between the two derived files, measured (`git diff`): 52 lines removed, 77 added —
the 51 reference lines (14 `INTERFACE-REF`, 14 `TYPE-TREF`, 10 `COMPU-METHOD-REF`, 13 `UNIT-REF`),
each rewritten from `BASE="…"` + short name to an absolute path; the root provenance `SD`, which
now states the two rules and lists `UNIT` among the verbatim-reconstructed elements; and the
25-line `Units` package, emitted after `CompuMethods` and before `SwComponentTypes` so the verbatim
packages read in reference-chain order. Nothing else — no `SHORT-NAME`, no `DESC`, no value, no
derived element — differs (1329 → 1354 lines). The regenerated file, measured: seven
`AR-PACKAGE`s (the remediation's six plus `Units`); 135 references, every one absolute and every
one resolving to an element of the same document; no element carrying a `BASE` attribute (the 49
textual occurrences of `BASE=` that remain are the derived `DESC`s quoting upstream's
`BASE="SwComponentTypes_Example"` `ELEMENT-REF`s); the fourteen blueprints and the 28 derived port
prototypes unchanged. `tools/harness/tests/test_source.py` pins the absolute-only and `Units`
facts on the committed bytes of both files.

### The `--regenerate` and `--verify-upstream` run

    $ shasum -a 256 AUTOSAR_MOD_AISpecification.zip
    29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863
    $ python -m tools.harness.source --regenerate AUTOSAR_MOD_AISpecification.zip --out reference/epb/arch/Epb_ConfigI.arxml
    [PASS] regenerated reference/epb/arch/Epb_ConfigI.arxml (88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5)
    $ python -m tools.harness.source --verify-upstream AUTOSAR_MOD_AISpecification.zip
    [PASS] upstream reproduction OK (88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5)
    $ python -m tools.harness.source reference/epb
    [PASS] offline verify OK (88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5)

Run on 2026-09-06 (plan Task 4). The digest is the one the plan's Task 2 had already produced into
a scratch file from the same archive when the extractor change landed; the committed file is the
first and only regeneration of this calibration, with no rewording round.

### The re-validation

    $ xavet arxml validate --file reference/epb/arch/Epb_ConfigI.arxml \
        --file reference/epb/arch/Epb_ConfigI_authored.arxml --schema-dir <operator-local> \
        --schema-entry AUTOSAR_00051.xsd --schema-release "AUTOSAR R22-11" \
        --schema-source "operator-local copy, not redistributed; AUTOSAR Foundation R22-11 Meta Model-generated XML Schema, Document ID 230, covered standards 4.8.0" \
        --out-record reference/epb/arch/arxml-schema-validation.record.yaml
    ok
      summary: 2 valid, 0 invalid, 0 blocked

The same command, flags and source label as the 2026-08-23 run ("Official-schema validation"
above), `xmlschema` 4.2.0; the closure digests in the record (`AUTOSAR_00051.xsd` `3317a4cf…`,
`xml.xsd` `70a3c679…`) unchanged. Both documents `valid` with an empty violation list on the first
run; the record's `validated_at` is `2026-09-06` and its two document digests are the "After"
column above.

### The comparator on the reference as one document (operator-side, 2026-09-06; re-run 2026-12-19)

The table below is the 2026-09-06 measurement, of the export as the calibration generated it. The
rename of 2026-12-19 regenerated the export (`41107264…`), and all four runs were repeated on it
with the same results; see "Rename (2026-12-19)", "The export, re-measured".

Four `xavet arxml compare` runs (plan Task 9), re-recording the 2026-08-23 table above over the
document the calibration was for: the known-good EPB export
`tools/assessment/fixtures/arxml/epb/known-good-export.arxml` (plan Task 8; the two TRUSTED
documents' packages assembled under one root, the fourteen `PORT-PROTOTYPE-BLUEPRINT`s cut, one
header and one provenance `SDG` of its own — the document a SUT's own export of the reference
model would be, and the one M3C compares). Each run was against the same committed contract
(`reference-project-contract.yaml`, SHA-256 `e7378ead…bfc527`) and identity map
(`architecture-identity-map.yaml`, `e310a205…b7fcbf`) as the 2026-08-23 table — neither moved,
which is the plan's Task 5 invariant — under the policy of the committed `architecture-only`
assessment plan's `normal` case
(`tc-architecture--create--uc-arch-edit--normal-baseline--cli-create--71a020833aaac7ce`,
capability `architecture-graph-diff`): `forbid` with an empty allow-list (policy file SHA-256
`88ca2570…0080da`), the strictest the plan generator emits, and once more under `report-only`
(`2612fb5d…300f30`); `--detected-at 2026-09-06T00:00:00Z`. The export and the two mutants were
written to a scratch directory outside the repository and each was validated against the
operator-local R22-11 closure first (same closure digests, `AUTOSAR_00051.xsd` `3317a4cf…` and
`xml.xsd` `70a3c679…`, and `xmlschema` 4.2.0 as the committed record), because `compare` refuses a
candidate whose bytes no record describes. The CI-side equivalent — the same three documents
under the same `forbid` policy, needing no schema — is
`tools/assessment/tests/test_epb_candidate.py`.

**The export's own verdict:** `valid`, 0 violations, against AUTOSAR R22-11 (`ok`, `summary: 1
valid, 0 invalid, 0 blocked`), so every committed `.arxml` has been checked against the official
schema before commit, and this one — the document M3C's acceptance rests on — with them. That
verdict lives in a scratch record (SHA-256 `70ce19d9…8953bd`) and only here: the committed
record beside the fixture, `known-good-export.record.yaml`, stays `blocked` for
`schema-unavailable`, because a `valid` record names the operator's own licensed files
(ADR-0003), and CI compares the export under that blocked record to exactly one finding,
`validation-not-clean`.

| Run | Candidate (SHA-256) | Record (SHA-256), outcome | Policy | Result |
|---|---|---|---|---|
| 1. the committed `known-good-export.arxml` | `2143f94ebb171810bb2d39614ffe72ac771a83320f6ae84b7d84d065f2b7219b` (the committed bytes) | `70ce19d95d8cb8d1992dbe03f6e4d8efda3390a68bbe935faf7c337f298953bd`, `valid`, 0 violations | `forbid` | **`ok`, `summary: 0 result(s)`** — no finding of any kind |
| 2. the same document and record | `2143f94e…b7219b` | `70ce19d9…8953bd`, `valid` | `report-only` | `ok`, `summary: 0 result(s)` — the unexpected set is empty under either policy, not merely tolerated |
| 3. swapped connector endpoint — `Chassis/BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb`'s `TARGET-R-PORT-REF` re-pointed from `Epb/BodyPitchAgAbsltEstimd` to `Epb/PrkgBrkAppldIndcn` (`_epb_candidate.mutants()[0]`) | `cabe760a8d2875ade2a77adb4f88dbf1bb73d75471f165bded2f49f644c7cb5f` | `11a4a9925d854209c42dc450f02cfb33e275618a7ab286af55a4409ab78d7335`, `valid`, 0 violations | `forbid` | `failed`, `summary: 1 result(s): 1 field-mismatch`: `connector/extracted/BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb`, field `endpoints`, and nothing else |
| 4. P-port turned R — `Epb/EpbActrFltSt`'s `P-PORT-PROTOTYPE` rewritten as `R-PORT-PROTOTYPE` (`PROVIDED-` → `REQUIRED-INTERFACE-TREF`, interface unchanged; `_epb_candidate.mutants()[1]`) | `a7b4fa736a5d0c3e2e279b4710ead8d4a371c3ed5e20d68a46c93c08a58af3e3` | `e543cff8364182e3d5f0675b75d0076df195b415acbb54c5972212c2a5b9f803`, `valid`, 0 violations | `forbid` | `failed`, `summary: 1 result(s): 1 field-mismatch`: `port/extracted/Epb/EpbActrFltSt`, field `direction`, "expected 'P', candidate 'R'", and nothing else |

The two mutants were also run under `report-only`, with the same one result each. The shared
baseline of the 2026-08-23 table — 144 results — is gone, and each of its four parts for a stated
reason: the 11 `missing-required-entity` because the export carries the authored file's packages
beside the derived subset's, so the eleven `…/authored/…` facts are found in the one candidate;
the 48 `dangling-reference` + 48 `candidate-repair` because every reference the two documents
now write is absolute and resolves (the calibration itself, "Digests before and after" above);
and the 37 `unexpected-entity` because the fourteen blueprints are cut from the export and every
other unmodelled entity it holds — its packages (`Units` and the authored file's among them), the
three `SW-COMPONENT-PROTOTYPE`s, the data elements — is accounted for by the comparator's
calibrated accounting rule (plan Task 6 as revised in its review rounds 2 and 3, vocabulary `0.8.1`): a
container of a matched candidate key, content of a matched entity, or the target of a reference
field of a matched record **where the expected record names a target of the same short name
and element kind in the same field** is not "unexpected", which is why the `report-only` run reports none either. Run 1 is
the plan's exit sentence, measured with a real `valid` record rather than the blocked one CI holds:
*the reference, exported as one document, compares clean against its own contract under the
strictest policy the plan generator emits.* Runs 3 and 4 are why that is not vacuous.

Commands (the candidate's scratch directory as the working directory for `validate`, so that each
record keys its document by bare name — the key `compare` resolves the candidate against; the
policy files written as `tools/assessment/tests/test_epb_candidate.py` writes them, from the plan
fixture's `normal` case):

    $ xavet arxml validate --file known-good-export.arxml --schema-dir <operator-local> \
        --schema-entry AUTOSAR_00051.xsd --schema-release "AUTOSAR R22-11" \
        --schema-source "<as in the committed record>" --out-record arxml-schema-validation.record.yaml
    ok
      summary: 1 valid, 0 invalid, 0 blocked
    $ xavet arxml compare --candidate <dir>/known-good-export.arxml \
        --contract reference/epb/contract/reference-project-contract.yaml \
        --identity-map reference/epb/contract/architecture-identity-map.yaml \
        --validation-record <dir>/arxml-schema-validation.record.yaml \
        --policy <scratch>/policy-forbid.yaml --detected-at 2026-09-06T00:00:00Z
    ok
      summary: 0 result(s)

### What the calibration leaves, and says so

- **The authored file alone keeps two cross-document references.** Its two `UNIT-REF`s are
  `/Epb_ConfigI/Units/NoUnit`, into the derived subset, because the reference is one model in two
  documents and `NoUnit` is carried once. Read *alone* through the comparator, the authored file
  therefore still reports two `dangling-reference`s; read with the derived subset, none. No test
  reads it alone, and the plan adds none.
- **No `REFERENCE-BASES` support in the reader.** The mechanism is real AUTOSAR, but this
  project's reference never declared bases and its seeded family never used them; a SUT exporting
  `BASE`-relative references against declared bases is a SUT-0 Stage 2 finding, recorded then.
- **The TRUSTED pin was not moved by this section.** The bounded re-review it called for —
  exactly what changed: the authored file's eight lines (diff against `7bb24f2b…`), the
  regeneration (the transcript above is the reproduction), the `Units` rule, and the comparator
  runs re-recorded above — was the owner's, and moved the pin on 2026-12-19 (the "Calibration
  re-review" entry under "Independent review & sign-off").

## Rename (2026-12-19)

**What changed.** Two lines of `reference/epb/arch/Epb_ConfigI_authored.arxml`: the authored
`APPLICATION-SW-COMPONENT-TYPE`'s `<SHORT-NAME>Epb</SHORT-NAME>` became `EpbCtrl`, and the timing
event's `START-ON-EVENT-REF`, the one reference whose absolute path runs through the component,
became `/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl/Epb_InternalBehavior/Epb_Tick`. The schema
does not check where a reference points, so the first edit alone validated `valid` with the reference
dangling; `tools/harness/tests/test_source.py` caught it. The runnable and event names (`Epb_InternalBehavior`, `Epb_Tick`, `Epb_Tick_TimingEvent`) and the extracted
composition `Epb` are unchanged.

**Why.** The two component types named `Epb` — the composition extracted from the
AISpecification and the atomic component this project authored — were legal AUTOSAR, in two
packages, but a clash no real project has, since developers would have to qualify every mention.
Some tools keep all component types in one package and cannot import two with the same name.
The clash was the reference's, so the reference changed. A test now
fails if any component-type `SHORT-NAME` occurs in two packages of the reference.

**Re-validation.** Both files, against the same R22-11 closure (`AUTOSAR_00051.xsd`
`3317a4cf…`, `xml.xsd` `70a3c679…`), with `xmlschema` 4.2.0, on 2026-12-19: 2 valid, 0 invalid,
0 blocked. The record `reference/epb/arch/arxml-schema-validation.record.yaml` names
`adf5f777…` for the authored file and the unchanged `88593016…` for the derived subset.

**Downstream.** The owner-qualified canonical ids of the component and of what it owns change
from `authored/Epb/…` to `authored/EpbCtrl/…` (the component, its two ports, the runnable and
the timing event: five architecture facts and their five expected-graph entities); the fact
count stays 91. The generated chain was regenerated in order and its version moved to 4.0.0,
since canonical ids changed: the expected graph (`02294ea8…`), the fact manifest (`d4712a57…`),
the contract (`2f754574…`, its `content_hash` and version), the authored join's
`reference_version`, the identity map (`c3957bc4…`), the known-good export
(`41107264807d5487ddeb4d4a743355c4dcedb36971b21e7711b3729bbb877735`, generated on 2026-12-19) and
its blocked record, and the reference-input and assessment-plan fixtures.
`tools/assessment/tests/test_m3c0_acceptance.py`'s literal pins of the chain moved to these
values; they had pinned that the calibration did not move the chain, which held until this
rename. The harness resolver looks a canonical-YAML port name up on both EPB components, `Epb`
and `EpbCtrl`, whose port sets are disjoint; one shared name had done that implicitly.

**The export, re-measured (operator-side, 2026-12-19).** The four runs of "The comparator on the
reference as one document" repeated on the regenerated export, by the same commands, each
candidate validated against the same R22-11 closure first (`ok`, `1 valid, 0 invalid, 0
blocked` each time):

| Run | Candidate (SHA-256) | Record (SHA-256), outcome | Policy | Result |
|---|---|---|---|---|
| 1. the committed `known-good-export.arxml` | `41107264807d5487ddeb4d4a743355c4dcedb36971b21e7711b3729bbb877735` | `e5ca611a236419c02f80f5b3bd35c51919d1afab35c9af3f1b654785b5665ae3`, `valid` | `forbid` | **`ok`, `summary: 0 result(s)`** |
| 2. the same document and record | `41107264…bb877735` | `e5ca611a…b5665ae3`, `valid` | `report-only` | `ok`, `summary: 0 result(s)` |
| 3. swapped connector endpoint (`_epb_candidate.mutants()[0]`) | `60d92e500216ee8d89f62e0d64d1ac82dd9fbde5ef4b6d56547caa33b05457ce` | `964d5ffbbed4a0d081ccd640c3c88e41c3755818b2830f360d91680c0eabf41d`, `valid` | `forbid` | `failed`, `1 field-mismatch`: `connector/extracted/BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb`, field `endpoints` |
| 4. P-port turned R (`_epb_candidate.mutants()[1]`) | `24d8b3fb7f3b53a6a4e05d7a6f324e6f9f88215e037bad7451bd78d7173cd52a` | `579210ae9965d4bc461663c4679929cf58f149ef955f3854af2ca6d654074937`, `valid` | `forbid` | `failed`, `1 field-mismatch`: `port/extracted/Epb/EpbActrFltSt`, field `direction` |

The reference, exported as one document after the rename, still compares clean against its own
contract under `forbid`, and the two mutants still yield exactly one finding each.

## Verification modes (`tools/harness/source.py`)

- **Default / offline** (clean-checkout-safe, no upstream archive needed):
  `python -m tools.harness.source reference/epb` — verifies the committed
  `arch/Epb_ConfigI.arxml` SHA-256 against the value recorded above in this file.
- **`--verify-upstream <archive>`**: `python -m tools.harness.source --verify-upstream <archive>`
  — reproduces the extraction from the given archive and confirms it is byte-identical to the
  committed derived subset.
- **`--regenerate <archive> --out <path>`** (added by the calibration of 2026-09-06):
  `python -m tools.harness.source --regenerate <archive> --out reference/epb/arch/Epb_ConfigI.arxml`
  — the one write path to the derived subset: the same extraction `--verify-upstream` runs,
  written to `--out` with its digest and the archive's printed. The archive's SHA-256 must be the
  upstream digest recorded above (`29cd98b3…`); any other archive is refused, because this mode
  replaces the TRUSTED file and cannot, as `--verify-upstream` can, rely on the committed bytes
  to catch a wrong archive (added by the calibration's code review). Nothing is written when the
  archive, the extraction or the output directory fails. The subset is never edited by hand.

## Independent review & sign-off (Task 16 gate — complete, reference TRUSTED)

See `REVIEW_GUIDE.md` for the reviewer's step-by-step process.

- [x] Independent review (reviewer, date, revision hash): **Reviewer:** Konstantin Tarandevich
  (repository owner) — an independent human review (the reviewer did not author any of the
  reviewed content, which was authored by Claude subagents), across four rounds:
  - **Round 1** (2026-07-18, rev `85cb4edcf901202c7e9f7e3f2da7c319c09dcf66`): **changes-requested**
    — 5 blocking findings (button semantics, fault-freeze policy, over-broad auto-apply, a
    port-direction error, a tick-semantics off-by-one). See `REVIEW_FINDINGS_2026-07-18.md`.
    Remediated per `REMEDIATION_SPEC_2026-07-18.md`, landing at rev
    `aec5bd3f726cbd8fd6e324c26e23da61b0d2b676`.
  - **Round 2** (2026-07-19, same revision): **changes-requested** — narrower "canonical-modeling
    follow-up"; the C implementation was confirmed correct on all 5 round-1 findings, but 4 new
    findings surfaced in the YAML/schema data layer (dead `target_state` field, traceability
    chains with no real fault-behavior target, a vector not proving no-queued-fault-request, and
    imprecise tick-model prose). Findings and resolutions recorded in
    `REMEDIATION_SPEC_2026-07-19.md`. Remediated, landing at rev
    `a8fa9325596a157b1c55af26a39e93a611b4a837`.
  - **Round 3** (same revision): **changes-requested** — one blocking finding:
    `fault_freeze.semantics_ref` pointed at `fault_recovery.policy` only, missing the sibling
    `.outputs` sub-key that holds the actual `EpbActrFltSt: Flt` override, contradicting the
    remediation spec's and `traceability.yaml`'s own prose. Fixed by widening `semantics_ref` to
    the whole `fault_recovery` block and syncing prose across the remediation spec,
    `traceability.yaml`, and the schema, landing at rev
    `c79639c2131b8a0e7e9a651a78c8b5a66d1ab167`.
  - **Round 4** (same revision): **approved-with-notes** — no blocking findings; one non-blocking
    note that two remaining prose claims still said `.policy` (not the whole `fault_recovery`
    block) was the "sole machine-readable source" of fault semantics. Corrected (a full-tree grep
    found 4 stale occurrences, not just the 2 flagged) to attribute this to the whole
    `fault_recovery` block.
  - **Final disposition: approved-with-notes. Final reviewed revision:**
    `d262b527e6b2deda9e13399ca1d84c5bd2ac0565`.
  - **Round 5** (2026-07-19, **BOUNDED** review — not a full re-review of the whole reference):
    after the round-1-4 TRUSTED sign-off at `d262b527e6b2deda9e13399ca1d84c5bd2ac0565`, three more
    commits landed (`0128bb6`, `0bf3bad`, `80dd24c`). The last of these, `80dd24c` (a
    review-phase-1 fixer commit), made real changes to two canonical domain files —
    `reference/epb/canonical/test_vectors.yaml` (2 new hand-derived vectors,
    `vec_activation_gating_blocks_manual_release` / `vec_activation_gating_blocks_auto_apply`) and
    `reference/epb/canonical/traceability.yaml` (a new `TRC-EPB-006-release` chain,
    `TRC-EPB-006-auto` repointed). Per this project's own "trusted is revision-pinned, domain
    changes need a fresh look" principle, this was flagged, so the reviewer performed a **bounded**
    check — scoped *only* to the diff of these two specific files between
    `d262b527e6b2deda9e13399ca1d84c5bd2ac0565` and `80dd24cef65d5516427b308cad862ad741c02c70`. This
    was explicitly **not** a full re-review of the whole reference — the rest of the reference's
    trust basis still rests entirely on the four full rounds recorded above.
    - **Reviewer:** Konstantin Tarandevich (repository owner) — same reviewer as all prior rounds.
    - **Reason bounded check was needed:** the two files are canonical domain content that changed
      after the original TRUSTED sign-off, so the existing revision pin no longer covered HEAD.
    - **Disposition: approved, no findings.**
    - **Verification detail (reviewer's hand-trace confirmations, recorded verbatim):**
      - Manual-release vector hand-trace confirmed: DurgApply x3 -> Appld x3 -> DurgRels x3 ->
        Reld; EpbActvn=Off/Err block release on ticks 5-6, On permits it on tick 7, and an Off
        occurring mid-transient on tick 8 does not prevent completion
        (`reference/epb/canonical/test_vectors.yaml:852`).
      - Auto-apply vector hand-trace confirmed: Reld x2 -> DurgApply x3 -> Appld; on ticks 1-2 all
        auto-apply conditions except `EpbActvn == On` hold true, tick 3 initiates apply once
        EpbActvn becomes On, and an Off on tick 4 (mid-transient) does not halt the transient
        (`reference/epb/canonical/test_vectors.yaml:942`).
      - This matches the real guards: manual_release (`reference/epb/canonical/behavior.yaml:185`),
        auto_apply (`reference/epb/canonical/behavior.yaml:219`), and transient completion being
        independent of EpbActvn (`reference/epb/canonical/behavior.yaml:167`, `:202`).
      - `contracts.yaml`'s `epb_tick_activation_gating` contract explicitly claims gating of all
        three initiation paths and no gating of an already-started transient
        (`reference/epb/canonical/contracts.yaml:212`) — confirmed consistent.
      - The new release-chain correctly points at `manual_release` and the dedicated release
        vector (`reference/epb/canonical/traceability.yaml:386`); the auto-chain is correctly
        repointed at the dedicated auto vector (`reference/epb/canonical/traceability.yaml:407`).
    - **Reviewed revision:** `80dd24cef65d5516427b308cad862ad741c02c70`.
  - **Tooling trust-boundary re-check** (2026-07-19, **NOT** a domain-content review — a check of
    the harness/oracle mechanism itself, distinct in kind from Round 5 above): after the round-5
    bounded domain check at `80dd24cef65d5516427b308cad862ad741c02c70`, three more commits landed
    that touched only the Python test-harness TOOLING, not EPB domain content: `1448dc5` (code
    smells: dead imports, path-resolution consistency), `1717cbc` (codex-review fixes: candidate
    header-resolution isolation in `vectors.py`, manifest-shape enforcement in `suite.py`,
    output-field validation tightening), and `9c8a274` (fix: staging filename collision in
    `vectors.py`'s `build_candidate_executable()`).
    - **Reviewer:** Konstantin Tarandevich (repository owner) — same reviewer as all prior rounds.
    - **Scope:** bounded to the diff of `tools/harness/vectors.py`, `tools/harness/suite.py`, and
      `reference/epb/schema/test_vectors.schema.json` between
      `80dd24cef65d5516427b308cad862ad741c02c70` and `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`.
      **No** `reference/epb/canonical/*.yaml` or `reference/epb/src/*.c`/`*.h` changed in this
      diff — EPB domain content is unaffected and does not require re-review; this check covers
      only the harness/oracle mechanism's own correctness.
    - **Reason this check was needed:** the harness tooling changed post-pin. Even though domain
      content was untouched, a bug in the tool that *validates* the reference (the oracle
      mechanism itself) would undermine what "trusted" means, so the tooling diff needed its own
      independent look — this is a check of the MECHANISM's correctness, not a re-review of EPB
      domain content, which remains unchanged and still rests entirely on the four full review
      rounds plus the Round-5 bounded domain check.
    - **Interim finding:** on the first pass, the reviewer found one real bug — a staging filename
      collision in `build_candidate_executable()` — already fixed (commit `9c8a274`) and
      re-reviewed.
    - **Disposition: APPROVED, no findings** (final pass).
    - **Verification detail (reviewer's confirmations, recorded verbatim):**
      - Staging uses fixed independent names `epb.h`, `candidate.c`, `driver.c`
        (`tools/harness/vectors.py:262`); overwrite due to matching original basenames is now
        impossible.
      - Positive regression test passes a valid explicit candidate named `epb_driver.c` through the
        public `run_vectors()` and requires a full pass (`tools/harness/tests/test_vectors.py:591`).
      - Negative regression test uses a stub with the same colliding name and requires specific
        behavioral-vector failures, confirming the CANDIDATE's own content is what's actually
        compiled (not silently dropped) (`tools/harness/tests/test_vectors.py:621`).
      - The previously-found stale comment about optional output fields is also corrected
        (`tools/harness/vectors.py:431`).
    - **Reviewed revision:** `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`.
  - **ARXML remediation re-review** (2026-08-23, **BOUNDED** — not a full re-review of the
    reference; a review of exactly what the 2026-08-23 remediation changed, which the plan's
    Post-Completion section scoped in advance): the remediation made both reference ARXML files
    schema-valid against AUTOSAR R22-11 (see "Remediation (2026-08-23)" above).
    - **Reviewer:** Konstantin Tarandevich (repository owner) — same reviewer as all prior rounds;
      the reviewer is also the owner of this project, which is stated rather than hidden.
    - **Scope, and what the reviewer confirmed:**
      1. the authored file's diff (`git diff cbcae82 -- reference/epb/arch/Epb_ConfigI_authored.arxml`):
         five structural repairs only — the provenance note moved into `ADMIN-DATA/SDGS/SDG/SD`,
         two `COMPU-SCALES` wrapped in `COMPU-INTERNAL-TO-PHYS`, `ATOMIC-` →
         `APPLICATION-SW-COMPONENT-TYPE` with `INTERNAL-BEHAVIORS`, and the
         `PERIOD`/`START-ON-EVENT-REF` order — with every description text, value, `SHORT-NAME`
         and reference verbatim (noted: the new wrapper carries `GID` addressing attributes and
         the old `L="EN"` fell away with the `DESC`→`SD` move; the content model is unchanged);
      2. upstream reproduction of the derived subset: `python -m tools.harness.source
         --verify-upstream AUTOSAR_MOD_AISpecification.zip` → `[PASS] upstream reproduction OK
         (440f8fd6…)`, exit 0, run by the reviewer;
      3. the derivation table of "Remediation (2026-08-23)": each of the five rules read and
         accepted — port names and directions corroborated by upstream `ELEMENT-REF`/`DEST`,
         peer/outer interfaces inferred by AUTOSAR's connector rule, `Chassis` selected by the
         unique prefix of all fourteen connector references; no underived new fact found;
      4. the three recorded comparator runs: the reference clean against itself, the endpoint
         mutant one `field-mismatch` on `endpoints`, the direction mutant one `field-mismatch`
         on `direction`;
      5. this section's own earlier records confirmed byte-identical to `cbcae82`.
    - **What this re-review did not cover** (unchanged content resting on the earlier rounds):
      the canonical YAML, the C reference and the vector suite; the harness tooling beyond the
      extractor/loader diffs exercised by the suites above.
    - **Disposition: APPROVED — TRUSTED pin moved to `b70405a33672d519a5672a141b6ed68a12be80d5`**
      (the revision holding the reviewed content; this record lands in the commit immediately
      after it).
  - **Calibration re-review** (2026-12-19, **BOUNDED** — not a full re-review of the reference; a
    review of exactly what the 2026-09-06 oracle calibration changed, which that plan's
    Post-Completion section scoped in advance; see "Calibration (2026-09-06)" above).
    - **Reviewer:** Konstantin Tarandevich (repository owner) — same reviewer as all prior rounds;
      the reviewer is also the owner of this project, which is stated rather than hidden.
    - **Scope, and what the reviewer accepted:**
      1. the authored file's diff (`git diff 3768be6 f040412 --
         reference/epb/arch/Epb_ConfigI_authored.arxml`, against digest `7bb24f2b…`): the eight
         `BASE`-relative references rewritten as absolute paths — six into the file's own
         packages and the two `UNIT-REF`s as `/Epb_ConfigI/Units/NoUnit`, into the derived
         subset — and no other byte;
      2. the derived subset's diff (`git diff 3768be6 f040412 --
         reference/epb/arch/Epb_ConfigI.arxml`): absolute references with no `BASE`, and the new
         `Units` package. Read as a diff; the reviewer did **not** re-run `--verify-upstream`, so
         the reproduction from the upstream archive rests on the transcript recorded under "The
         `--regenerate` and `--verify-upstream` run" above;
      3. the two rules of "Calibration (2026-09-06)", the `Units` derivation among them, as
         stated there; the four units' values were not compared against upstream's
         `Unit_Standard` file by the reviewer;
      4. the four recorded comparator runs: the reference as one document clean under `forbid`
         and under `report-only`, the endpoint mutant and the direction mutant one finding each.
    - **What this re-review did not cover** (unchanged content resting on the earlier rounds):
      the canonical YAML, the C reference and the vector suite; the contract chain (fact
      manifest, contract, identity map, expected graph), which the calibration left
      byte-identical; the harness and comparator code beyond what the recorded runs exercise.
    - **Disposition: APPROVED — TRUSTED pin moved to `f040412a3ae8af60119bb870319af6f52e79870d`** (the merge of the calibration
      into `main`, which holds the reviewed content; neither reference ARXML file has changed
      since).
  - **Rename re-review** (2026-12-19, **BOUNDED** — a review of exactly what the rename of
    2026-12-19 changed, as `docs/plans/completed/20261219-reference-rename-authored-epb.md`'s
    Post-Completion section scoped it; see "Rename (2026-12-19)" above).
    - **Reviewer:** Konstantin Tarandevich (repository owner) — same reviewer as all prior rounds;
      the reviewer is also the owner of this project, which is stated rather than hidden.
    - **Scope, and what the reviewer accepted:**
      1. the authored file's diff (`git diff 4e557be 5a54541 --
         reference/epb/arch/Epb_ConfigI_authored.arxml`, digest `adf5f777…`): the component's
         `SHORT-NAME` `Epb` → `EpbCtrl` and the timing event's `START-ON-EVENT-REF` through it,
         and no other byte;
      2. the re-validation record (`arxml-schema-validation.record.yaml`): both files `valid`
         against the same R22-11 closure on 2026-12-19, the derived subset's digest unchanged;
      3. this file's diff for the rename: the header, the fourth schema verdict, the new document
         pin, and "Rename (2026-12-19)" with the four comparator runs repeated on the regenerated
         export (clean under `forbid` and `report-only`, one finding per mutant).
    - **Checked by tool, not read line by line by the reviewer:** the regenerated chain. The fact
      manifest, the identity map and the expected graph at `5a54541` equal those at `4e557be`
      once `EpbCtrl` is read as `Epb` and the content digests, the version and the two
      `/components/<i>` selectors the reordering moved are set aside; the contract differs in
      its version, its comment and its `content_hash`. The drift tests and the full suite (8759
      passed, 5 skipped) hold the rest.
    - **What this re-review did not cover** (unchanged, resting on the earlier rounds): the derived
      subset, the canonical YAML, the C reference and the vector suite; the harness resolver's
      two-owner port lookup, which keeps the earlier behaviour and is covered by tests.
    - **Disposition: APPROVED — TRUSTED pin moved to `5a545418f121314d2f1af59e9628e1a1f65a3710`** (the merge of the rename into
      `main`, which holds the reviewed content).
- [x] Independent tool/static-analysis cross-check (tool, version, findings, revision hash):
  **Tool:** Clang Static Analyzer (`clang --analyze`), Apple clang version 21.0.0
  (clang-2100.1.1.101), target `arm64-apple-darwin25.5.0` — a deterministic, non-generative
  tool, independent of the LLM-based authoring path used to write `epb.c`/`epb.h`/
  `epb_driver.c`.
  **Commands run** (from the repository root):
  - `clang --analyze -Wall -Wextra -Ireference/epb/src reference/epb/src/epb.c`
  - `clang --analyze -Wall -Wextra -Ireference/epb/src reference/epb/src/epb_driver.c`
  **Findings:** No issues found. Both invocations exited 0 and produced an empty
  `<diagnostics>` array in their respective `.plist` reports (not committed — regenerable via
  the commands above). Supplementary: `tools/harness/tests/test_c_build.py::test_compile_epb_c_with_warnings_as_errors`
  compiles `epb.c` with `-Wall -Wextra -Werror -Wswitch-enum` (a second, independent
  compiler-diagnostic pass) and also passed clean.
  **Revision hash:** the original Round-1 record (2026-07-18) was made at parent commit
  `2078d7622949d8cc52e13e528a6c54ab1da24988`, *before* the Round-1 remediation reworked
  `epb.c`/`epb.h` (commit `5a77dc4`) and `epb_driver.c` (commit `ab51be6`). Because the C sources
  changed after that record, the analysis was **re-run** at the final trusted revision
  `d262b527e6b2deda9e13399ca1d84c5bd2ac0565` (2026-07-19) to confirm it still holds — result:
  clean, zero diagnostics, same as the original run. `git log --oneline -- reference/epb/src/epb.c
  reference/epb/src/epb.h reference/epb/src/epb_driver.c` confirms no C source has changed since
  this re-run, so this record remains current.
- [x] Provenance sign-off (checksum verified, reference marked trusted): **ARXML source checksum**
  re-verified at the final revision via `python -m tools.harness.source reference/epb` →
  `[PASS] offline verify OK (9ccf2cd982f77d285ef14660839f3f5fcb6a7bda721c22bec17dafa6c7156635)` —
  unchanged, matches the Task 2 record above. Full suite re-confirmed green at this revision:
  `pytest tools/harness/tests` → 303 passed; `python -m tools.harness.validate reference/epb` →
  `OVERALL: PASS` (exit 0). All three gates above — independent review, independent
  tool/static-analysis cross-check, and this sign-off — are now complete. **The reference is
  marked TRUSTED as of revision `d262b527e6b2deda9e13399ca1d84c5bd2ac0565`.**
  - **Pin update (2026-07-19):** the TRUSTED pin is moved forward to
    `80dd24cef65d5516427b308cad862ad741c02c70`. This move is justified *only* by the bounded
    round-5 review recorded above — the diff of `test_vectors.yaml` and `traceability.yaml`
    between the two revisions — not by a full re-review of the whole reference. Nothing else
    changed in `0128bb6`, `0bf3bad`, or `80dd24c` was re-examined beyond those two files; a future
    reader relying on this pin for anything outside that diff should know the underlying trust
    basis for the rest of the reference is still the four full rounds at
    `d262b527e6b2deda9e13399ca1d84c5bd2ac0565`, unchanged. **The reference is marked TRUSTED as of
    revision `80dd24cef65d5516427b308cad862ad741c02c70`.**
  - **Pin update (2026-07-19):** the TRUSTED pin is moved forward to
    `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`. This move is justified by the **tooling
    trust-boundary re-check** recorded above — covering the diff of `tools/harness/vectors.py`,
    `tools/harness/suite.py`, and `reference/epb/schema/test_vectors.schema.json` between
    `80dd24cef65d5516427b308cad862ad741c02c70` and `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac` — plus
    everything the prior pin already rested on: the four full domain-review rounds and the Round-5
    bounded domain re-review, all unchanged and still valid. EPB domain content (canonical YAML, C
    reference) was **not** touched by these three commits and does not require re-review. **The
    reference is marked TRUSTED as of revision `9c8a274f9ef711cebe0f2f7761d3dc45c98299ac`.**
