# Reference EPB SW-C Interfaces (extracted)

**Status:** Extracted source material for the golden reference (not the reference itself)

**Companion to:** `../reference/epb/README.md`

## Source & provenance

Extracted from the **public** AUTOSAR Classic Platform Application Interface specification:

- Package: `AUTOSAR_MOD_AISpecification.zip`, AUTOSAR CP **R22-11** (freely downloadable from
  autosar.org/fileadmin/standards/R22-11/CP/).
- Relevant ARXML files inside: `..._Collection_Chassis_Blueprint.arxml` (SW-C `Epb` ports and
  connectors), `..._PortPrototypeBlueprint_Blueprint.arxml` (port → interface), `..._PortInterface_
  Blueprint.arxml` (interface → data element → type), `..._ApplicationDataType_Blueprint.arxml` and
  `..._CompuMethod_Blueprint.arxml` (types → enumeration literals), and
  `AUTOSAR_MOD_AISpecification_Unit_Standard.arxml` (the four `UNIT`s the data types' `UNIT-REF`s
  name; since the 2026-09-06 calibration).

This document contains **our derived extraction** (a table of interface facts), not a copy of the
AUTOSAR ARXML. The raw AUTOSAR files are subject to AUTOSAR Terms of Use and are **not** committed to
this repository; source them from the AUTOSAR release archive when building.

## SW-C `Epb` (Electronic Parking Brake) — Chassis Domain

Functions (per `AUTOSAR_EXP_AIChassis`): controls the parking-brake actuator; realizes braking
requests from `Ssm` (Stand-still Manager); interprets the driver's EPB button. Interface count:
**5 provided (P) + 19 required (R)**. Values in braces are the exact enumeration literals; "numeric"
denotes a continuous/measured quantity; blank values are array/record types (per-wheel vectors,
order FL, FR, RL, RR).

### Provided ports (P) — 5

| Port | Interface | DataElement | Type | Values | Description |
|---|---|---|---|---|---|
| `EpbActrFltSt` | EpbActrFltSt1 | EpbActrFltSt | DevErrSt2 | {NoFlt, Flt} | Failure state of the parking brake actuators |
| `EpbActrMod` | EpbActrMod1 | EpbActrMod | BrkActrMod1 | {Reld, DurgRels, DurgApply, Appld, BrkgCtrlDyn} | Action executed by the parking brake actuator or its status |
| `EpbActrTq` | EpbActrTq1 | EpbActrTq | Tq4 | numeric | Brake torque applied by the EPB actuator |
| `EpbBtnCtrlSt` | EpbBtnCtrlSt1 | EpbBtnCtrlSt | EpbBtnCtrlSt1 | {NoReq, ApplyReq, RelsReq, Actvd, Ukwn} | Status of the EPB control button (push-only uses 0,3,4; push/pull uses 0,1,2,4) |
| `EpbDrvrActvnIndcn` | EpbDrvrActvnIndcn1 | EpbDrvrActvnIndcn | DevSt4 | {Off, On, Err} | Indication to HMI that driver applied/released the parking brake |

### Required ports (R) — 19

| Port | Interface | DataElement | Type | Values | Description |
|---|---|---|---|---|---|
| `EpbActvn` | EpbActvn1 | EpbActvn | DevSt4 | {Off, On, Err} | Activation/deactivation of the EPB |
| `SsmReqTypToEpb` | BrkReqTyp1 | BrkReqTyp | BrkReqTyp1 | {NoReq, CmdToEpbSet, SpclMod} | Type of deceleration force requested by SSM to EPB |
| `SsmStToEpb` | SsmSt1 | SsmSt | DevErrSt2 | {NoFlt, Flt} | Generic failure status of the SSM request |
| `VehBrkTqReqToEpb` | VehBrkTqReq1 | VehBrkTqReq | Tq4 | numeric | Requested longitudinal vehicle brake torque |
| `VehBrkTqGrdtReqToEpb` | VehBrkTqGrdtReq1 | VehBrkTqGrdtReq | TqGrdt1 | numeric | Time derivative of the requested total vehicle brake torque |
| `OperMod` | OperModSt1 | St | OperModSt1 | {PrepIdle, Idle, PrepIdn, IdAprvd, AcsyPost, Acsy, IgnOnPost, IgnOn, EngRunng, CrkPre, Crk, Invld} | Vehicle operation state (abstraction/extension of ignition clamp position) |
| `VehMtnSt` | VehMtnSt1 | VehMtnSt | VehMtnSt1 | {RollgBackw, StandStill, RollgFwd, Ukwn} | Vehicle motion state (moving fwd/backw or standstill) |
| `VehHldSt` | VehHldSt1 | VehHldSt | VehHldSt1 | {NoVehHld, VehHldByEsc, VehHldByEpb} | Whether the vehicle is held, and by which system |
| `VehSpdLgt` | VehSpdLgt1 | VehSpdLgt | Spd1 | numeric | Vehicle longitudinal speed (ISO 8855, referred to CoG) |
| `BrkPedlPsd` | BrkPedlPsd1 | BrkPedlPsd | PsdNotPsd1 | {NotPsd, Psd} | Brake pedal pressed |
| `PrkgBrkAppldIndcn` | PrkgBrkAppldIndcn1 | PrkgBrkAppldIndcn | DevSt4 | {Off, On, Err} | HMI indication that parking brake is activated |
| `BrkActrOvrheatd` | BrkActrOvrheatd1 | BrkActrOvrheatd | TSt1 | {Norm, Ovrheatd} | At least one actuator component overheated (critical condition) |
| `WhlBrkOvrheatd` | WhlBrkOvrheatd1 | WhlBrkOvrheatd | TSt1 | {Norm, Ovrheatd} | At least one wheel brake (caliper/disc/pad) temperature high |
| `BodyPitchAgAbsltEstimd` | BodyPitchAg1 | BodyPitchAg | Ag1 | numeric | Body pitch angle |
| `WhlDirRotlMeasd` | WhlDirRotl1 | WhlDirRotl | WhlDirRotlPerWhl1 | (per-wheel) | Direction of rotation of each wheel (FL, FR, RL, RR) |
| `WhlSpdCircumlMeasd` | WhlSpdCircuml1 | WhlSpdCircuml | WhlSpdCircumlPerWhl1 | (per-wheel) | Wheel circumferential speed (FL, FR, RL, RR) |
| `WhlVAgrMeasd` | WhlVAgr1 | WhlVAgr | WhlVAgrPerWhl1 | (per-wheel) | Angular velocity of individual wheels (FL, FR, RL, RR) |
| `YawRateMeasdByEsc` | YawRate1 | YawRate | AgSpd3 | numeric | Yaw rate about vehicle z-axis (ISO 8855) |
| `YawStabyInfoByEsc` | YawStabyInfo1 | YawStabyInfo | Perc6 | numeric | Yaw stability info (−understeer / +oversteer; ±100 = control intervention) |

## How this feeds the golden reference

- **Canonical model input** — these are machine-readable AUTOSAR facts; they seed the canonical
  semantic model directly, without any LLM in the path.
- **Negative / mutation classes** — the enumeration literals define the exact valid value sets, so a
  negative input (a value outside `BrkReqTyp1 = {NoReq, CmdToEpbSet, SpclMod}`) or a mutation has a
  precise, deterministic oracle: the SUT must reject or flag it.
- **Architecture & traceability skeleton** — the `Ssm → Epb` request ports (`SsmReqTypToEpb`,
  `VehBrkTqReqToEpb`) and the driver-button ports (`EpbBtnCtrlSt`, `EpbDrvrActvnIndcn`) anchor the
  composition and the requirement→architecture links.

## Scope note

**Update (post-build, corrected against mechanical extraction):** the 5 provided + 19 required count
above came from this document's own manual research pass over the human-readable
`AUTOSAR_EXP_AIChassis` description. When the golden reference was actually built,
`tools/harness/source.py` mechanically
parsed the downloaded `AUTOSAR_MOD_AISpecification` ARXML's connector topology
(`ASSEMBLY-SW-CONNECTOR`/`DELEGATION-SW-CONNECTOR` `ELEMENT-REF` name text) to discover which ports
are *actually wired to `Epb`* in the shown example composition — rather than relying on name
convention alone. That mechanical corroboration found only **14 of the 24 ports** wired to `Epb`:
**5 provided** (all 5 above) + **9 required** (`EpbActvn`, `SsmReqTypToEpb`, `SsmStToEpb`,
`VehBrkTqReqToEpb`, `VehBrkTqGrdtReqToEpb`, `OperMod`, `VehHldSt`, `PrkgBrkAppldIndcn`,
`BodyPitchAgAbsltEstimd`). The remaining 10 required ports listed above (`VehMtnSt`, `VehSpdLgt`,
`BrkPedlPsd`, `BrkActrOvrheatd`, `WhlBrkOvrheatd`, `WhlDirRotlMeasd`, `WhlSpdCircumlMeasd`,
`WhlVAgrMeasd`, `YawRateMeasdByEsc`, `YawStabyInfoByEsc`) have **zero** connector evidence tying them
to `Epb` in the downloaded package — in the example composition they are wired only to the
ESC-coupled `CrsCtrlAndAcc` component family, consistent with this document's own original caveat
("several relate to ESC coupling / dynamic apply"). **v1's actual Config-I subset is therefore
5P + 9R = 14 ports**, not 5P + 19R = 24. The golden reference (`reference/epb/arch/Epb_ConfigI.arxml`)
was built against this corrected 14-port set. For the full corroboration record — including how
direction (P/R) was derived from connector evidence, and the three P-vs-R-ambiguous delegation-only
ports (`EpbActvn`, `EpbDrvrActvnIndcn`, `OperMod`) resolved by cross-reference to this document — see
`reference/epb/PROVENANCE.md`'s "What the
extraction actually found" section and `reference/epb/arch/COVERAGE.md`'s D1 coverage matrix.

Since the reference-ARXML remediation of 2026-08-23, the derived subset states each of those
fourteen directions in the schema's own shape — a `P-PORT-PROTOTYPE` or `R-PORT-PROTOTYPE` on a
derived `Epb` component type, with the evidence (`assembly-connector` or `delegation-declared`)
recorded beside it as an `SD GID="direction-source"` — instead of a project-specific annotation on
the direction-less upstream blueprint, and both reference files are schema-valid against R22-11. The
subset also derives the fourteen peer and outer ports the connectors join to (on `Ssm`, `Susp` and
the `Chassis` composition), by inference from AUTOSAR's connector rules: this document corroborates
the `Epb` side of each connector only, not the peer side, and `PROVENANCE.md`'s "Derivation table"
says so.

Since the oracle calibration of 2026-09-06, every reference the
derived subset carries — the blueprints' `INTERFACE-REF`s, the interfaces' `TYPE-TREF`s, the data
types' `COMPU-METHOD-REF`s and `UNIT-REF`s — is an absolute AUTOSAR path
(`/Epb_ConfigI/<package>/<name>`) with no `BASE` attribute, and the four units the data types name
(`Rad`, `NoUnit`, `NwtMtr`, `NwtMtrPerSec`) are carried in a derived `Units` package taken verbatim
from upstream's `AUTOSAR_MOD_AISpecification_Unit_Standard.arxml`. The port set, the directions and
the interface chains in this document's tables are unchanged by it: the calibration changed how the
subset spells a reference, not what it references (`PROVENANCE.md`, "Calibration (2026-09-06)").
