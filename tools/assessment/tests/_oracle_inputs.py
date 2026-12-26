"""The small world, the policies and the seeded families that `test_compare_oracle*.py` share.
`test_m3c_acceptance.py` runs the seeded families too."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

from tools.assessment.compare import comparison, oracle
from tools.assessment.tests import _compare_doubles

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_NAME = "architecture-comparison-result.schema.json"
FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "comparison-result"
CAPABILITY = "architecture-graph-diff"
TEST_CASE = "TC-EPB-ARCH-001"

#: A small world in the two identifier spaces a comparison actually holds. Real EPB `canonical_id`s
#: rather than invented ones, for the reason Task 1's suite uses them: an invented id would let a
#: narrowing of the grammar pass unnoticed.
PORT = _compare_doubles.PORT
OTHER_PORT = _compare_doubles.OTHER_PORT
COMPONENT = _compare_doubles.COMPONENT
INTERFACE = _compare_doubles.INTERFACE

CANDIDATE_KEYS = {
    COMPONENT: "/Sut/Pkg/Epb",
    PORT: "/Sut/Pkg/Epb/EpbSwitchPos",
    OTHER_PORT: "/Sut/Pkg/Epb/EpbActrDiagRaw",
    INTERFACE: "/Sut/Pkg/If/EpbSwitchPosIf",
}
EXPECTED_KEYS = {canonical_id: f"/Ref{key}" for canonical_id, key in CANDIDATE_KEYS.items()}


# --------------------------------------------------------------------------
# Builders.
# --------------------------------------------------------------------------


def _policy(**overrides):
    values = {"test_case_id": TEST_CASE}
    values.update(overrides)
    return oracle.ComparisonPolicy(**values)


def _defect(
    defect="short-name-escaped",
    key="/Sut/Pkg/Epb%2FBrake",
    field="short_name",
    raw="Epb/Brake",
):
    return {"defect": defect, "key": key, "field": field, "raw": raw}


def _blocked_validation():
    return oracle.ValidationOutcome(
        document_key="tools/assessment/fixtures/arxml/candidate/prefixed-composition.arxml",
        outcome="blocked",
        reason="validator-unavailable",
    )


# --------------------------------------------------------------------------
# The seeded references, their candidates and what each must produce.
# --------------------------------------------------------------------------

SEEDED_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "seeded"
SEEDED_MAP = ASSESSMENT_DIR / "fixtures" / "identity-map" / "seeded" / "seeded-candidate.yaml"
SEEDED_RECORD_DIR = ASSESSMENT_DIR / "fixtures" / "comparison-records"

#: The one document in `fixtures/arxml/seeded/` that is not a candidate: the reference the facts are
#: declared against and the expected projection is derived from. It carries no validation record for
#: the reason the others do carry one -- `compare` requires a record for the document it is
#: *pointed at*, and this one is never that document.
SEEDED_REFERENCE = "reference.arxml"

#: The test case every seeded policy runs as, and the one every seeded finding's `source_refs`
#: cites. `finding.schema.json` requires at least one `source_ref`, which is where the requirement
#: for a `test_case_id` comes from at all.
SEEDED_TEST_CASE = "TC-SEEDED-ARCH-01"

#: The manifest the seeded contract selects: one `arxml-graph-entity` fact per entity
#: `reference.arxml` declares, keyed by the `<collection-token>/<source-tag>/<short-name-path>` local
#: key the EPB manifest uses -- the path is `<owning component>/<name>` for the two ports `Ctrl`
#: owns. Seven, and the seeded identity map binds seven -- which
#: `test_the_seeded_map_validates_and_binds_every_seeded_fact` holds the two to.
SEEDED_LOCAL_KEYS = (
    "component/authored/Ctrl",
    "compu-method/authored/SwitchScale",
    "data-type/authored/SwitchType",
    "interface/authored/ActrIf",
    "interface/authored/SwitchIf",
    "port/authored/Ctrl/ActrOut",
    "port/authored/Ctrl/SwitchIn",
)

#: The manifest collection token -> projection collection name map the join needs. Reference
#: knowledge, which is why it lives in a document beside the reference rather than in
#: `tools/assessment/compare/` -- here it is the seeded reference's own, authored in this module
#: the way `reference/epb/contract/architecture-join.yaml` is authored beside EPB's.
SEEDED_COLLECTIONS = {
    "component": "components",
    "compu-method": "compu_methods",
    "data-type": "data_types",
    "interface": "interfaces",
    "port": "ports",
}


def _seeded_fact(local_key: str) -> str:
    return f"architecture:arxml-graph-entity:{local_key}"


CTRL = _seeded_fact("component/authored/Ctrl")
SWITCH_SCALE = _seeded_fact("compu-method/authored/SwitchScale")
SWITCH_TYPE = _seeded_fact("data-type/authored/SwitchType")
SWITCH_IN = _seeded_fact("port/authored/Ctrl/SwitchIn")

#: The second seeded family: a reference with two components, `Left` and `Right`, **each** owning
#: a `P-PORT-PROTOTYPE` `Out` and an `R-PORT-PROTOTYPE` `In`, bound to one interface. Four ports
#: under two names is ordinary AUTOSAR (a `SHORT-NAME` is unique only within its parent) and is
#: what the owner-qualified id and the `(collection, source, owner, short name)` join exist for;
#: this family proves the whole chain -- reader, manifest, join, identity map, oracle -- on it.
SAME_NAMED_PORTS_REFERENCE = "same-named-ports-reference.arxml"
SAME_NAMED_PORTS_MAP = SEEDED_MAP.parent / "same-named-ports.yaml"
SAME_NAMED_PORTS_LOCAL_KEYS = (
    "component/authored/Left",
    "component/authored/Right",
    "interface/authored/SigIf",
    "port/authored/Left/In",
    "port/authored/Left/Out",
    "port/authored/Right/In",
    "port/authored/Right/Out",
)
SAME_NAMED_PORTS_COLLECTIONS = {
    "component": "components",
    "interface": "interfaces",
    "port": "ports",
}
RIGHT_IN = _seeded_fact("port/authored/Right/In")

#: Every seeded fixture and the findings it must produce, as `(kind, identity, detail)` in emission
#: order -- the identity being the leading term of the finding's description, which is where the
#: `canonical_id` lives because `finding.schema.json` admits no other home for it.
#:
#: The `validation-not-clean` every bundle necessarily carries is **not** written here: it is
#: appended by `_expected_results` in `test_compare_oracle_seeded.py`, so no row can forget it and
#: none can be quietly dropped by an edit to one row.
#:
#: Two fixtures carry a second row, and neither is an accident of the fixture:
#:
#: * `missing-port` -- a component's `ports` field holds keys, so a port that is not declared also
#:   changes what its owning component says about itself. One finding per differing *field* is what
#:   makes "named down to the field" true of the artifact rather than only of the difference.
#: * `invalid-reference` -- read alone the candidate names a key it never defines
#:   (`dangling-reference`); read against the reference, one side's `interface_key` translates to a
#:   `canonical_id` and the other to nothing, so the two cannot be compared as identities at all
#:   (`unmapped-reference-target`). Reporting the second as a binding mismatch would tell an
#:   assessor the port is bound to the wrong interface when it is bound to no interface that exists.
SEEDED_EXPECTATIONS = {
    # The control. An oracle that fires on everything is as useless as one that fires on nothing,
    # and this is the fixture that says so: a candidate in a different key space, with its packages
    # and its ports in a different order, reproducing every selected fact.
    "known-good": (),
    "missing-port": (
        (oracle.KIND_MISSING_REQUIRED_ENTITY, SWITCH_IN, "no counterpart"),
        (oracle.KIND_FIELD_MISMATCH, CTRL, "`ports`"),
    ),
    "wrong-direction": ((oracle.KIND_FIELD_MISMATCH, SWITCH_IN, "`direction`"),),
    "wrong-binding": ((oracle.KIND_FIELD_MISMATCH, SWITCH_IN, "`interface_key`"),),
    "invalid-reference": (
        (oracle.KIND_UNMAPPED_REFERENCE_TARGET, SWITCH_IN, "`interface_key`"),
        (
            oracle.KIND_DANGLING_REFERENCE,
            "/Sut/Application/Ctrl/SwitchIn",
            "/Sut/Signals/SwitchSignalIf",
        ),
    ),
    # Four findings, not three, and the third is the one added after a review found that the two
    # statements about a duplicated key were both contingent. Here the map *does* bind the key, so
    # `identity-collision` fires as it always did; `duplicate-declaration` fires beside it because
    # it fires for every duplicated key, bound or not, which is what makes it unsuppressable.
    "identity-mismatch": (
        (oracle.KIND_FIELD_MISMATCH, CTRL, "`ports`"),
        (oracle.KIND_AMBIGUOUS_REFERENCE, "/Sut/Application/Ctrl", "more than once"),
        (
            oracle.KIND_DUPLICATE_DECLARATION,
            "/Sut/Application/Ctrl/SwitchIn",
            "declares this key 2 times",
        ),
        (oracle.KIND_IDENTITY_COLLISION, SWITCH_IN, "declared 2 times"),
    ),
    "forbidden-extra-entity": (
        (oracle.KIND_UNEXPECTED_ENTITY, "/Sut/Signals/VendorIf", "no selected fact names it"),
    ),
    # M3C-0's mutant, and the other half of the calibration: a top-level `/Vendor` package holding
    # one interface with one data element. Three unexpected entities, none accounted for by
    # anything matched -- the package contains no matched key, the interface is in a modelled
    # collection and unmatched, the data element is content of an *unmatched* entity -- so the
    # rule that stopped reporting the known-good bundle's own packages and data elements reports
    # every one of these. The interface comes first because the difference orders `unexpected` by
    # collection (`COMPARED_COLLECTIONS`, `unknown` last) and then by key; measured, not assumed.
    "vendor-package": (
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor/VendorIf", "interfaces entity"),
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor", "unknown entity"),
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor/VendorIf/Sig", "unknown entity"),
    ),
    # The code review's mutant: the matched data type `SwitchType` re-bound by a `UNIT-REF` to a
    # vendor unit under a top-level `/Vendor` package. `unit_key` is compared by nothing (it is
    # untranslatable on both sides by design), so under the accounting rule as first written the
    # reference admitted the unit and the closure admitted the two packages above it -- zero
    # findings under every policy. Rule 3 now admits a referenced target only where the expected
    # record names, at the same position, a target of the same last segment -- and this family's
    # reference names no unit -- so all three keys are reported, from `unknown`, key-sorted. The
    # fourth row is this family's, not the rule's: the seeded reference names no unit, so the
    # expected `unit_key` is `null` against a candidate value the map does not bind. On the EPB
    # reference, whose data types do name units, that row does not fire (`test_epb_candidate.py`
    # drives that shape), and the three above are all that reports the package.
    "vendor-unit": (
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor", "unknown entity"),
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor/Units", "unknown entity"),
        (oracle.KIND_UNEXPECTED_ENTITY, "/Vendor/Units/Evil", "unknown entity"),
        (oracle.KIND_UNMAPPED_REFERENCE_TARGET, SWITCH_TYPE, "`unit_key`"),
    ),
    "reordered-enum-literals": ((oracle.KIND_FIELD_MISMATCH, SWITCH_SCALE, "`enum_literals`"),),
    # The second family's control: two same-named port pairs under two owners, reproduced exactly,
    # compare clean -- a comparator that collapsed each pair to one would pass here for the wrong
    # reason, which is what the wrong-direction fixture beside it catches.
    "same-named-ports-known-good": (),
    # Exactly one finding, against `Right`'s `In` and never `Left`'s: the defect is on one of two
    # same-named ports, and the `canonical_id` it is reported under must be the owner-qualified one.
    "same-named-ports-wrong-direction": ((oracle.KIND_FIELD_MISMATCH, RIGHT_IN, "`direction`"),),
}


@dataclasses.dataclass(frozen=True)
class SeededFamily:
    """One seeded reference and the committed candidates compared against it.

    Every document under `fixtures/arxml/seeded/` belongs to exactly one family and is classified
    within it: the reference, the known-good candidate, a named defect, or a case the exit
    condition does not name. Stated as a table so that a fixture arriving without a classification
    is swept by no seeded test and cannot be mistaken for coverage -- the treatment M3B-1b's
    equivalence set already gets -- and so that a second family is a second row rather than a
    second copy of every helper.
    """

    reference: str
    collections: dict[str, str]
    identity_map: Path
    local_keys: tuple[str, ...]
    known_good: str
    defects: tuple[str, ...]
    unnamed_by_the_exit_condition: tuple[str, ...] = ()

    @property
    def stems(self) -> tuple:
        return (self.known_good, *self.defects, *self.unnamed_by_the_exit_condition)


#: The first family: M3B-2a task 8's eight documents plus M3C-0's two (task 7's `vendor-package`
#: and the code review's `vendor-unit`). **Eight defect documents, five defect classes.** The exit
#: condition names five: its "wrong direction/binding" is one clause and two fixtures, because a
#: direction and a binding are different fields and a comparator can get one right while getting the
#: other wrong; and its "forbidden extra entity" is one clause and three fixtures since the
#: calibration, because an extra entity *inside* a selected package, an extra package *with its own
#: content* and an extra package *a matched record refers to* are told apart by the accounting rule,
#: and a comparator can report the first while excusing the second, or the first two while excusing
#: the third.
KNOWN_GOOD = "known-good"
SEEDED_DEFECTS = (
    "missing-port",
    "wrong-direction",
    "wrong-binding",
    "invalid-reference",
    "identity-mismatch",
    "forbidden-extra-entity",
    "vendor-package",
    "vendor-unit",
)
UNNAMED_BY_THE_EXIT_CONDITION = ("reordered-enum-literals",)

SEEDED_FAMILY = SeededFamily(
    reference=SEEDED_REFERENCE,
    collections=SEEDED_COLLECTIONS,
    identity_map=SEEDED_MAP,
    local_keys=SEEDED_LOCAL_KEYS,
    known_good=KNOWN_GOOD,
    defects=SEEDED_DEFECTS,
    unnamed_by_the_exit_condition=UNNAMED_BY_THE_EXIT_CONDITION,
)

#: The second family: same-named ports under two owners, one known-good candidate and one defect
#: on one of the two `In`s.
SAME_NAMED_PORTS_FAMILY = SeededFamily(
    reference=SAME_NAMED_PORTS_REFERENCE,
    collections=SAME_NAMED_PORTS_COLLECTIONS,
    identity_map=SAME_NAMED_PORTS_MAP,
    local_keys=SAME_NAMED_PORTS_LOCAL_KEYS,
    known_good="same-named-ports-known-good",
    defects=("same-named-ports-wrong-direction",),
)

SEEDED_FAMILIES = (SEEDED_FAMILY, SAME_NAMED_PORTS_FAMILY)


def _family_of(stem: str) -> SeededFamily:
    (family,) = [family for family in SEEDED_FAMILIES if stem in family.stems]
    return family


def _seeded_reference(root: Path, family: SeededFamily = SEEDED_FAMILY) -> Path:
    """A seeded reference tree -- the document, its fact manifest, its join configuration and its
    contract -- returning the contract path, which is the only one of the four `compare` is given.

    The three YAML documents are authored here rather than committed for the reason the CLI suite
    authors its own: they are *reference* material, and this repository's committed reference is
    EPB. What is committed is the ARXML the expected projection is derived from, because that is the
    artifact the seeded defects are defects *against*.

    The scaffolding is `_compare_doubles.synthetic_reference`, shared with the CLI suite; everything
    reference-specific comes from the family's row, which is what keeps the helper from being a
    third reference nobody committed. Both families build under the same `reference_id` --
    `synthetic_reference` hosts one reference tree per call, so a second family needs no second id.
    """
    reference_root = root / "ref"
    document = family.reference
    return _compare_doubles.synthetic_reference(
        reference_root,
        reference_id="seeded",
        capability_id=CAPABILITY,
        documents={f"arch/{document}": (SEEDED_DIR / document).read_text(encoding="utf-8")},
        facts=[
            _compare_doubles.fact(_seeded_fact(local_key), selectable=False)
            for local_key in family.local_keys
        ],
        collections=family.collections,
        # The tag names the file, never `source.path`: every fact here carries the same one.
        sources={"authored": f"arch/{document}"},
    )


def _seeded_bundle(root: Path, stem: str) -> Path:
    """One seeded bundle assembled in `root`: the committed candidate beside the committed record.

    Beside, because that is what the record says of itself. `$defs.document_key` states its keys
    against "the directory the record's keys are stated against", which is the record's own -- and a
    delivered export arrives exactly that way, the record travelling with the documents it
    describes. Both files are copied byte for byte, so the pinned digest is a statement about the
    committed fixture rather than about anything this test wrote.
    """
    work = root / "bundle"
    work.mkdir(parents=True, exist_ok=True)
    shutil.copy(SEEDED_DIR / f"{stem}.arxml", work / f"{stem}.arxml")
    shutil.copy(SEEDED_RECORD_DIR / f"{stem}.record.yaml", work / f"{stem}.record.yaml")
    return work


def _seeded_policy(path: Path, *, unexpected_entity_policy="forbid", allow_list=()) -> Path:
    """The policy a seeded run is driven under: `forbid` with no allow-list unless a test says
    otherwise -- the strictest policy there is, and the one every `normal` generated case gets."""
    return _compare_doubles.write_yaml(
        path,
        _compare_doubles.policy_document(
            capability_id=CAPABILITY,
            test_case_id=SEEDED_TEST_CASE,
            unexpected_entity_policy=unexpected_entity_policy,
            allow_list=allow_list,
        ),
    )


@dataclasses.dataclass(frozen=True)
class SeededRun(comparison.ComparisonRun):
    """A :class:`comparison.ComparisonRun` that also says which policy file it was driven under,
    so a test reading the policy back reads the file the run read rather than a path it guessed
    from the bundle's layout."""

    policy: Path


def _run_seeded(root: Path, stem: str, **policy_overrides) -> SeededRun:
    """One whole comparison over a committed seeded bundle, through the real pipeline.

    The reference and the identity map are those of the family `stem` belongs to; the policy is
    `forbid` with no allow-list unless `policy_overrides` says otherwise. The clock is injected
    rather than read, which is what makes a seeded fixture's result a function of its inputs alone.
    """
    family = _family_of(stem)
    contract = _seeded_reference(root, family)
    work = _seeded_bundle(root, stem)
    policy = _seeded_policy(work / "policy.yaml", **policy_overrides)
    run = comparison.compare_documents(
        candidate=work / f"{stem}.arxml",
        contract=contract,
        identity_map=family.identity_map,
        validation_record=work / f"{stem}.record.yaml",
        policy=policy,
        detected_at="2026-08-21T00:00:00Z",
    )
    return SeededRun(result=run.result, document_key=run.document_key, policy=policy)
