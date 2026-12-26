"""The known-good EPB export: generated, drift-tested, and clean under `forbid`.

The exit condition of the calibration (M3C-0) -- *the reference, exported as one document, compares
clean against its own contract under the strictest policy the plan generator emits* -- is a sentence
about a document that did not exist before the calibration, and this module is where the sentence is
measured rather than argued. The document is `fixtures/arxml/epb/known-good-export.arxml`, assembled
by `_epb_candidate.build_known_good_export` from the two TRUSTED reference documents' bytes; the
policy is the one the committed `architecture-only` assessment plan gives its `normal` case
(`forbid`, no allow-list); the contract and the identity map are the committed ones, read through
`compare.comparison.compare_documents` exactly as `xavet arxml compare` reads them.

Five things are asserted, in the order they protect each other (the fifth, the generator's own
refusals on synthetic package text, is at the end):

1. **Byte stability.** The committed fixture is the generator's output and the committed record is
   `blocked_record_for`'s, so neither can be hand-edited into passing, and a change to either
   reference document shows up here as a drift rather than as a fixture that silently describes
   bytes the reference no longer has.
2. **The cut.** The export differs from the two sources' package subtrees in exactly the
   `PortPrototypeBlueprints` package -- fourteen blueprints and their container, nothing else --
   asserted over the parsed element histogram, which is independent of the text-level cut that
   produced it. And the head is the export's own: the project-authored header comment naming both
   sources and their digests, and one root provenance `SDG` in place of the two it replaces.
3. **The sentence.** Read without a single repair; compared under `forbid` with no allow-list to
   exactly `("validation-not-clean",)` -- the one finding CI cannot avoid, because the licensed
   schema is operator-local and the record is `blocked`. Non-vacuous on three counts: the policy is
   read back from the file it was written to, the test case is asserted to be the plan fixture's
   own `normal` case with `forbid` declared, and the export's `unknown_entities` are asserted
   non-empty, so the accounting rule of Task 6 is doing the work the sentence rests on.
4. **The mutants.** The two one-line mutations `test_reference_remediation.py` applies to the
   derived document, applied to the export, each produce exactly one `field-mismatch` on the named
   entity and field beside the blocked verdict -- driven through the same pipeline, each with a
   record of its own from `blocked_record_for`, which is how M3C will drive them.

The export's own verdict against the licensed R22-11 closure is the plan's Task 9 and is recorded
in `reference/epb/PROVENANCE.md`; nothing here reads the operator's schema.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

import pytest
import yaml

from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.arxml import loading
from tools.assessment.arxml import record as record_module
from tools.assessment.compare import comparison, oracle
from tools.assessment.tests import _epb_candidate, _wheel_inventory
from tools.harness import source_export
from tools.harness.tests._built_files import needs_derived_subset, needs_known_good_export

#: The `normal` case of the committed `architecture-only` assessment plan, whose policy is the
#: strictest the plan generator emits: `forbid` with no allow-list. The `create` one of the plan's
#: two `normal` cases (`create` and `edit` carry the same policy); pinned as a literal, as M3C will
#: cite it, and asserted below to be the fixture's own.
ASSESSMENT_PLAN_PATH = (
    _wheel_inventory.REPO_ROOT / "tools/assessment/fixtures/assessment-plan/architecture-only.yaml"
)
NORMAL_TEST_CASE = (
    "tc-architecture--create--uc-arch-edit--normal-baseline--cli-create--71a020833aaac7ce"
)

EXPORT = _epb_candidate.EXPORT_PATH
RECORD = _epb_candidate.RECORD_PATH
EXPORT_NAME = _epb_candidate.EXPORT_NAME
DERIVED = _epb_candidate.DERIVED_PATH
AUTHORED = _epb_candidate.AUTHORED_PATH

NS = "{http://autosar.org/schema/r4.0}"


def _local(tag: str) -> str:
    return tag[len(NS) :] if tag.startswith(NS) else tag


def _root(path: Path) -> ElementTree.Element:
    return ElementTree.fromstring(path.read_bytes())


def _histogram(element: ElementTree.Element) -> Counter:
    """Every element tag under `element`, `element` included, by local name."""
    return Counter(_local(child.tag) for child in element.iter())


def _root_packages(root: ElementTree.Element) -> ElementTree.Element:
    return root.find(f"{NS}AR-PACKAGES")


def _packages_histogram(root: ElementTree.Element) -> Counter:
    """The histogram of every top-level `AR-PACKAGE` subtree, the root `AR-PACKAGES` container
    excluded: two sources bring two containers and the export has one, and the container is the
    export's own, not carried."""
    return sum((_histogram(package) for package in _root_packages(root)), Counter())


def _short_names(element: ElementTree.Element) -> Counter:
    """Every `SHORT-NAME` under `element`, as a multiset: a name can be borne by a blueprint and by
    the port derived from it."""
    return Counter(node.text for node in element.iter(f"{NS}SHORT-NAME"))


# --------------------------------------------------------------------------
# 1. Byte stability.
# --------------------------------------------------------------------------


@needs_known_good_export
def test_the_committed_export_is_the_generators_output():
    """The drift test. A reference document that changes changes this fixture's bytes (the
    packages are carried verbatim and the digests are printed in the head), and the fixture is
    regenerated by running the generator, never by editing."""
    assert EXPORT.read_bytes() == _epb_candidate.build_known_good_export()


@needs_known_good_export
def test_the_committed_record_is_the_generators_output_and_pins_the_exports_digest():
    """The record beside the export is `blocked_record_for`'s text over the committed bytes, is a
    valid record, and names the export by its actual digest -- the assertion that keeps a drift in
    the fixture from turning every comparison over it into a *refusal* rather than a failure."""
    text = RECORD.read_text(encoding="utf-8")
    assert text == _epb_candidate.blocked_record_for(EXPORT.read_bytes(), EXPORT_NAME)

    document = yaml.safe_load(text)
    record_module.validate_record(document)

    assert document["schema"] is None
    assert document["validator"] is None
    assert set(document["documents"]) == {EXPORT_NAME}
    entry = document["documents"][EXPORT_NAME]
    assert entry["document_digest"] == loading.document_digest(EXPORT)
    assert entry["outcome"] == "blocked"
    assert entry["reason"] == "schema-unavailable"
    assert entry["violations"] == []


# --------------------------------------------------------------------------
# 2. The cut, and the head.
# --------------------------------------------------------------------------


@needs_derived_subset
@needs_known_good_export
def test_the_cut_removes_the_fourteen_blueprints_and_nothing_else():
    """Over the parsed element histogram, independently of the text-level cut that produced it:
    the export's packages plus the derived subset's `PortPrototypeBlueprints` package are exactly
    the two sources' packages, element for element, and the removed package holds exactly
    fourteen blueprints and no other package. Then the same by short name, so a blueprint that
    survived under another tag, or a package that went with it, is named rather than counted."""
    derived, authored, export = (_root(path) for path in (DERIVED, AUTHORED, EXPORT))
    blueprint_packages = [
        package
        for package in _root_packages(derived).iter(f"{NS}AR-PACKAGE")
        if package.find(f"{NS}SHORT-NAME").text == _epb_candidate.DROPPED_PACKAGE
    ]
    assert len(blueprint_packages) == 1
    removed = _histogram(blueprint_packages[0])

    assert removed["PORT-PROTOTYPE-BLUEPRINT"] == _epb_candidate.DROPPED_BLUEPRINT_COUNT == 14
    assert removed["AR-PACKAGE"] == 1
    assert _packages_histogram(export) + removed == _packages_histogram(
        derived
    ) + _packages_histogram(authored)
    assert _histogram(export)["PORT-PROTOTYPE-BLUEPRINT"] == 0

    blueprint_names = _short_names(blueprint_packages[0])
    assert sum(blueprint_names.values()) == 15  # fourteen blueprints and the package
    assert _short_names(export) + blueprint_names == _short_names(derived) + _short_names(authored)
    # A multiset, because the blueprint names are also the names of the derived port prototypes
    # (the blueprint is what each port was derived from), so they are still in the export as
    # *ports* -- one occurrence fewer each, and the package's name gone -- but none as a blueprint,
    # which is the whole point of the cut.
    assert _epb_candidate.DROPPED_PACKAGE not in _short_names(export)
    assert all(
        name in _short_names(export)
        for name in blueprint_names
        if name != _epb_candidate.DROPPED_PACKAGE
    )


@needs_derived_subset
@needs_known_good_export
def test_the_sources_packages_are_carried_verbatim():
    """Byte for byte inside the subtrees, which is what makes the export a statement about the
    reference's bytes rather than about a serializer: the authored file's whole package text and
    the derived file's package text either side of the cut are substrings of the export."""
    export = EXPORT.read_text(encoding="utf-8")
    derived = DERIVED.read_text(encoding="utf-8")
    authored = AUTHORED.read_text(encoding="utf-8")

    authored_packages = authored.split("\n  <AR-PACKAGES>\n", 1)[1].split(
        "\n  </AR-PACKAGES>\n", 1
    )[0]
    assert authored_packages in export

    derived_packages = derived.split("\n  <AR-PACKAGES>\n", 1)[1].split("\n  </AR-PACKAGES>\n", 1)[
        0
    ]
    before, rest = derived_packages.split(
        "        <AR-PACKAGE>\n          <SHORT-NAME>PortPrototypeBlueprints", 1
    )
    after = rest.split("        </AR-PACKAGE>\n", 1)[1]
    assert before in export
    assert after in export
    assert export.index(before) < export.index(after) < export.index(authored_packages)


@needs_derived_subset
@needs_known_good_export
def test_the_export_carries_its_own_header_and_provenance():
    """The head is the export's, not either source's.

    The header comment is the convention every committed fixture `.arxml` keeps (project-authored,
    the schema release named), and here it also names both source documents by path and digest, so
    a reader of the fixture alone can find what it was assembled from; no `--` inside it, which XML
    forbids in a comment. The root `ADMIN-DATA` is one provenance `SDG` in the sources' own `GID`
    that names the two `SDG`s it replaces -- the derived file's would label a two-document artifact
    "DERIVED SUBSET" and drop the authored file's provenance, so neither is carried. Every
    element-level `ADMIN-DATA` inside the packages is, untouched.
    """
    text = EXPORT.read_text(encoding="utf-8")
    head, body = text.split("-->", 1)
    comment = head.split("<!--", 1)[1]
    digests = {path: _epb_candidate.sha256(path.read_bytes()) for path in (DERIVED, AUTHORED)}

    assert "XAVET project-authored" in comment
    assert "AUTOSAR R22-11" in comment
    assert "--" not in comment
    for path, digest in digests.items():
        assert path.relative_to(_wheel_inventory.REPO_ROOT).as_posix() in comment
        assert digest in comment

    root = _root(EXPORT)
    assert [_local(child.tag) for child in root] == ["ADMIN-DATA", "AR-PACKAGES"]
    provenance = root.findall(f"{NS}ADMIN-DATA/{NS}SDGS/{NS}SDG/{NS}SD")
    assert len(provenance) == 1
    assert root.find(f"{NS}ADMIN-DATA/{NS}SDGS/{NS}SDG").get("GID") == "XAVET-DERIVATION"
    assert provenance[0].get("GID") == "provenance"
    statement = provenance[0].text
    assert statement.startswith("KNOWN-GOOD EXPORT")
    assert "DERIVED SUBSET" in statement and "AUTHORED" in statement
    for path, digest in digests.items():
        assert path.relative_to(_wheel_inventory.REPO_ROOT).as_posix() in statement
        assert digest in statement
    # The two sources' own root statements are gone, and only theirs: every provenance `SD` in the
    # whole document is this one, while the derived port prototypes' `direction-source` all travel.
    assert not statement.startswith("DERIVED SUBSET")
    assert body.count('<SD GID="provenance">') == 1
    for source in (DERIVED, AUTHORED):
        source_statement = _root(source).find(f"{NS}ADMIN-DATA/{NS}SDGS/{NS}SDG/{NS}SD").text
        assert source_statement not in text
    assert (
        text.count('<SD GID="direction-source">')
        == DERIVED.read_text(encoding="utf-8").count('<SD GID="direction-source">')
        > 0
    )


# --------------------------------------------------------------------------
# 3. The sentence.
# --------------------------------------------------------------------------


def _normal_test_case() -> dict:
    plan = yaml.safe_load(ASSESSMENT_PLAN_PATH.read_text(encoding="utf-8"))
    return {case["id"]: case for case in plan["test_cases"]}[NORMAL_TEST_CASE]


class _Run(NamedTuple):
    """A comparison and the policy file it was driven under, so a test reading the policy back
    reads the file the run read rather than a path guessed from the bundle's layout."""

    run: comparison.ComparisonRun
    policy: Path


def _compare(root: Path, document: bytes) -> _Run:
    """One whole comparison of `document`, filed as the export, against the committed EPB contract
    and identity map, under the `normal` case's policy -- the record generated from the bytes, so a
    mutant is compared rather than refused."""
    work = root / "bundle"
    work.mkdir(parents=True, exist_ok=True)
    (work / EXPORT_NAME).write_bytes(document)
    record = work / RECORD.name
    record.write_text(_epb_candidate.blocked_record_for(document, EXPORT_NAME), encoding="utf-8")
    policy = work / "policy.json"
    policy.write_bytes(_epb_candidate.policy_for(_normal_test_case()))
    run = comparison.compare_documents(
        candidate=work / EXPORT_NAME,
        contract=_epb_candidate.CONTRACT_PATH,
        identity_map=_epb_candidate.IDENTITY_MAP_PATH,
        validation_record=record,
        policy=policy,
        detected_at="2026-09-06T00:00:00Z",
    )
    return _Run(run, policy)


def test_the_policy_is_the_assessment_plans_own_normal_case():
    """`NORMAL_TEST_CASE` is a test case the committed `architecture-only` plan declares, of
    `input_class: normal`, with `unexpected_entity_policy: forbid` -- so the policy the sentence is
    measured under is the plan generator's, not this module's choice."""
    test_case = _normal_test_case()

    assert test_case["input_class"] == "normal"
    assert test_case["unexpected_entity_policy"] == oracle.POLICY_FORBID


def test_the_policy_is_canonical_and_refuses_a_test_case_that_states_none():
    """The bytes are pinned whole, because their digest is the result's `inputs.policy`: one
    spelling whatever the key order of the plan it came from. A test case with no policy is
    refused rather than read as `forbid`."""
    assert _epb_candidate.policy_for(
        {"unexpected_entity_policy": "report-only", "id": "tc-x", "input_class": "normal"}
    ) == (
        b'{"capability_id":"architecture-graph-diff","schema_version":"1","test_case_id":"tc-x",'
        b'"test_cases":{"tc-x":{"unexpected_entity_policy":"report-only"}}}'
    )
    with pytest.raises(KeyError):
        _epb_candidate.policy_for({"id": "tc-x"})


@needs_known_good_export
def test_the_known_good_export_compares_clean_under_forbid(tmp_path):
    """The exit sentence. Exactly one finding, the blocked schema verdict, and no other; the policy
    read back from the file the run was driven under, so a helper that defaulted to
    `allow-listed` would fail here rather than pass the export for the wrong reason."""
    run, policy_path = _compare(tmp_path, EXPORT.read_bytes())

    assert run.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)
    assert len(run.results) == 1
    assert run.document_key == EXPORT_NAME

    policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    assert policy["test_cases"][NORMAL_TEST_CASE] == {
        "unexpected_entity_policy": oracle.POLICY_FORBID
    }


@needs_known_good_export
def test_the_known_good_export_reads_without_repair():
    """Read without a single repair, and with something for the accounting rule to account for:
    the export's packages, data elements, component prototypes, internal behaviour and units are
    all `unknown` to the reader, and under `forbid` every one of them would be a finding without
    Task 6's rule. Their being there is what makes the clean comparison above non-vacuous."""
    projection = candidate_module.read_projection(EXPORT)

    assert projection["defects"] == []
    unknown = set(projection["unknown_entities"])
    assert {"/Epb_ConfigI", "/Epb_ConfigI/Units", "/Epb_ConfigI_Authored"} <= unknown
    assert "/Epb_ConfigI/PortPrototypeBlueprints" not in unknown


# --------------------------------------------------------------------------
# 4. The mutants.
# --------------------------------------------------------------------------

#: How many lines each mutation changes: the swapped endpoint is one line; the flipped port is
#: one port -- its opening tag, its interface reference element and its closing tag.
CHANGED_LINES = {"swapped-connector-endpoint": 1, "port-turned-from-p-to-r": 3}


def test_the_mutants_are_exactly_the_two_named_here():
    """`mutants()` reads the committed fixture (what M3C imports) and yields the two names the
    line-count table knows, in that order -- stated once, so the parametrization below can be over
    the names and a missing fixture fails this test rather than the module's collection."""
    assert [mutant.name for mutant in _epb_candidate.mutants()] == list(CHANGED_LINES)


@pytest.mark.parametrize("name", list(CHANGED_LINES))
def test_each_mutant_yields_exactly_one_field_mismatch(name, tmp_path):
    """The same two defects `test_reference_remediation.py` exhibits on the derived document,
    exhibited by the export through the whole pipeline: one `field-mismatch` on the named entity
    and field, the blocked verdict beside it, and nothing else -- so the export is not clean by
    being empty of what the contract compares."""
    mutant = {mutant.name: mutant for mutant in _epb_candidate.mutants()}[name]
    export_lines = EXPORT.read_text(encoding="utf-8").splitlines()
    mutant_lines = mutant.document.decode("utf-8").splitlines()
    assert len(mutant_lines) == len(export_lines)
    assert sum(a != b for a, b in zip(export_lines, mutant_lines)) == CHANGED_LINES[name]

    run, _ = _compare(tmp_path, mutant.document)

    assert run.kinds == (oracle.KIND_FIELD_MISMATCH, oracle.KIND_VALIDATION_NOT_CLEAN)
    mismatches = [entry for entry in run.results if entry["kind"] == oracle.KIND_FIELD_MISMATCH]
    assert len(mismatches) == 1
    description = mismatches[0]["finding"]["description"]
    assert description.startswith(mutant.expected_entity + ": ")
    assert f"`{mutant.expected_field}`" in description


#: The unit mutations of the export, spelled against the derived subset's own bytes. `Rad` is
#: named twice in the document -- by the matched data type `Ag1`'s `UNIT-REF` first, then by its
#: compu method's, which no compared field reads -- and `NoUnit` by nine data types; the `Units`
#: package holds four units, `Rad` first. Every mutant below re-binds a `UNIT-REF` to a unit the
#: reference names at no such position, adds or drops a `UNIT`, and nothing else.
RAD_REF = '<UNIT-REF DEST="UNIT">/Epb_ConfigI/Units/Rad</UNIT-REF>'
NO_UNIT_REF = '<UNIT-REF DEST="UNIT">/Epb_ConfigI/Units/NoUnit</UNIT-REF>'
RAD_UNIT = """            <UNIT>
              <SHORT-NAME>Rad</SHORT-NAME>
              <DISPLAY-NAME>rad</DISPLAY-NAME>
              <FACTOR-SI-TO-UNIT>1.0</FACTOR-SI-TO-UNIT>
            </UNIT>
"""
EVIL_UNIT = """            <UNIT>
              <SHORT-NAME>Evil</SHORT-NAME>
            </UNIT>
"""
UNITS_PACKAGE_OPEN = "          <SHORT-NAME>Units</SHORT-NAME>\n"
PACKAGE_CLOSE = "          </ELEMENTS>\n        </AR-PACKAGE>\n"
DOCUMENT_TAIL = "  </AR-PACKAGES>\n</AUTOSAR>\n"
#: A top-level `/Vendor` package holding `Evil` in a `Units` sub-package -- the seeded
#: `vendor-unit.arxml`'s shape, appended after every reference package.
VENDOR_PACKAGE = """    <AR-PACKAGE>
      <SHORT-NAME>Vendor</SHORT-NAME>
      <AR-PACKAGES>
        <AR-PACKAGE>
          <SHORT-NAME>Units</SHORT-NAME>
          <ELEMENTS>
            <UNIT>
              <SHORT-NAME>Evil</SHORT-NAME>
            </UNIT>
          </ELEMENTS>
        </AR-PACKAGE>
      </AR-PACKAGES>
    </AR-PACKAGE>
"""
#: A `VendorUnits` package holding `Evil`, inserted beside `Units` inside `/Epb_ConfigI` -- the
#: second review's shape, under the root every matched key sits under.
VENDOR_UNITS_PACKAGE = """        <AR-PACKAGE>
          <SHORT-NAME>VendorUnits</SHORT-NAME>
          <ELEMENTS>
            <UNIT>
              <SHORT-NAME>Evil</SHORT-NAME>
            </UNIT>
          </ELEMENTS>
        </AR-PACKAGE>
"""
VENDOR_UNIT_KEYS = ("/Vendor", "/Vendor/Units", "/Vendor/Units/Evil")


def _export_text() -> str:
    text = EXPORT.read_text(encoding="utf-8")
    assert text.count(RAD_REF) == 2 and text.count(RAD_UNIT) == 1 and text.endswith(DOCUMENT_TAIL)
    return text


def _rebound(document: str, old: str, new: str, count: int) -> str:
    """`document` with the first `count` occurrences of the reference `old` re-bound to `new`."""
    assert document.count(old) >= count
    return document.replace(old, new, count)


def _after_units_package(document: str, package: str) -> str:
    """`document` with `package` inserted directly after `/Epb_ConfigI/Units`."""
    end = document.index(PACKAGE_CLOSE, document.index(UNITS_PACKAGE_OPEN)) + len(PACKAGE_CLOSE)
    return document[:end] + package + document[end:]


def _unexpected_keys(run: comparison.ComparisonRun) -> tuple:
    """The keys the run reports as `unexpected-entity`, in the run's order, having asserted the
    run holds those findings, the blocked verdict and nothing else."""
    unexpected = tuple(
        entry["finding"]["description"].split(": ", 1)[0]
        for entry in run.results
        if entry["kind"] == oracle.KIND_UNEXPECTED_ENTITY
    )
    assert run.kinds == (oracle.KIND_UNEXPECTED_ENTITY, oracle.KIND_VALIDATION_NOT_CLEAN)
    assert len(run.results) == len(unexpected) + 1
    return unexpected


@needs_known_good_export
def test_a_matched_data_type_rebound_to_a_vendor_unit_reports_the_vendor_package(tmp_path):
    """The code review's escape, on the real contract and in the shape where it was silent.

    Both sides name a unit -- the expected `Ag1` names `/Epb_ConfigI/Units/Rad`, the mutant names
    `/Vendor/Units/Evil` -- and `unit_key` is untranslatable on both sides by design, so the
    re-binding is **no** `field-mismatch` and no `unmapped-reference-target`: `unexpected-entity`
    findings are all that stands between the vendor package and a clean comparison, and under the
    accounting rule as first written there were none (the reference admitted the unit, the closure
    admitted the package above it). The seeded `vendor-unit.arxml` drives the same mutation where
    the reference names no unit, which is why that fixture reports an `unmapped-reference-target`
    and this one must not.

    Four unexpected entities rather than three, and the fourth is the rule's own consequence:
    `Ag1` was the only matched record naming `/Epb_ConfigI/Units/Rad` (the compu method's
    `UNIT-REF` is read by no compared field), so once re-bound, the unit it left behind is
    referred to by nothing matched and is reported too -- a unit the export carries for no
    reason is exactly as unaccounted for as one it invented.
    """
    export = _export_text()
    mutated = _rebound(export, RAD_REF, '<UNIT-REF DEST="UNIT">/Vendor/Units/Evil</UNIT-REF>', 1)
    mutated = mutated[: -len(DOCUMENT_TAIL)] + VENDOR_PACKAGE + DOCUMENT_TAIL

    run, _ = _compare(tmp_path, mutated.encode("utf-8"))

    assert _unexpected_keys(run) == ("/Epb_ConfigI/Units/Rad",) + VENDOR_UNIT_KEYS


@needs_known_good_export
def test_a_vendor_unit_package_nested_under_the_reference_root_is_reported(tmp_path):
    """The second review's escape: the same re-binding with the vendor package placed *inside*
    `/Epb_ConfigI`, beside `Units`, both `Rad` references re-bound and `Rad` dropped, so the
    document is as consistent as the export. Every key a candidate writes sits under one root,
    and a rule admitting a referenced target because a container of it holds matched content
    admitted this one through `/Epb_ConfigI` -- zero findings besides the blocked verdict, where
    the same package unreferenced reports both keys. Rule 3 now admits a target only where the
    expected record names one of the same last segment at the same position; the reference's
    `Ag1` names `Rad`, so `Evil` and the package holding it are exactly what is reported."""
    export = _export_text()
    evil = '<UNIT-REF DEST="UNIT">/Epb_ConfigI/VendorUnits/Evil</UNIT-REF>'
    mutated = _rebound(export, RAD_REF, evil, 2).replace(RAD_UNIT, "", 1)
    mutated = _after_units_package(mutated, VENDOR_UNITS_PACKAGE)
    control = _after_units_package(export, VENDOR_UNITS_PACKAGE)

    run, _ = _compare(tmp_path / "referenced", mutated.encode("utf-8"))
    unreferenced, _ = _compare(tmp_path / "control", control.encode("utf-8"))

    nested = ("/Epb_ConfigI/VendorUnits", "/Epb_ConfigI/VendorUnits/Evil")
    assert _unexpected_keys(run) == nested
    assert _unexpected_keys(unreferenced) == nested


@needs_known_good_export
def test_a_foreign_unit_inside_the_references_units_package_is_reported(tmp_path):
    """The same escape with nowhere left to hide: `Evil` put inside `/Epb_ConfigI/Units` itself,
    the reference's own units package, and the first `NoUnit` data type re-bound to it -- a data
    type whose old unit other matched data types still name, so `NoUnit` and the package
    stay accounted for and `Evil` is exactly and only what is reported. A container clause could
    never report this shape, since the package that holds `Evil` holds `Rad` beside it."""
    export = _export_text()
    evil = '<UNIT-REF DEST="UNIT">/Epb_ConfigI/Units/Evil</UNIT-REF>'
    mutated = _rebound(export, NO_UNIT_REF, evil, 1).replace(RAD_UNIT, RAD_UNIT + EVIL_UNIT, 1)

    run, _ = _compare(tmp_path, mutated.encode("utf-8"))

    assert _unexpected_keys(run) == ("/Epb_ConfigI/Units/Evil",)


@needs_known_good_export
def test_a_rebinding_among_the_references_own_units_is_the_accepted_residual(tmp_path):
    """What the correspondence accepts, measured so it is not mistaken for coverage: both `Rad`
    references re-bound to `NoUnit`, a unit the reference carries and other matched data types
    name at their own `unit_key`, and `Rad` dropped. `NoUnit` is accounted for through those
    records; `Ag1`'s re-bound field corresponds to nothing and admits nothing; and `unit_key` is
    compared by nothing, because units are not facts of the contract. Clean under `forbid`,
    exactly as the export is. A limit of M3B-2a's fact scope, an M3B/M4 item -- named as such in
    `diff.py` and the calibration's plan."""
    export = _export_text()
    mutated = _rebound(export, RAD_REF, NO_UNIT_REF, 2).replace(RAD_UNIT, "", 1)

    run, _ = _compare(tmp_path, mutated.encode("utf-8"))

    assert run.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)
    assert len(run.results) == 1


def _same_named_package(package: str, element: str, name: str) -> str:
    """A top-level `package` holding, in a `Deep` sub-package, one `element` called `name`."""
    return (
        f"    <AR-PACKAGE>\n      <SHORT-NAME>{package}</SHORT-NAME>\n      <AR-PACKAGES>\n"
        "        <AR-PACKAGE>\n          <SHORT-NAME>Deep</SHORT-NAME>\n          <ELEMENTS>\n"
        f"            <{element}>\n              <SHORT-NAME>{name}</SHORT-NAME>\n"
        f"            </{element}>\n"
        "          </ELEMENTS>\n        </AR-PACKAGE>\n      </AR-PACKAGES>\n    </AR-PACKAGE>\n"
    )


VENDOR_NO_UNIT_REF = '<UNIT-REF DEST="UNIT">/VendorB/Deep/NoUnit</UNIT-REF>'


def _with_package(document: str, package: str) -> str:
    """`document` with `package` appended after its last top-level package."""
    return document[: -len(DOCUMENT_TAIL)] + package + DOCUMENT_TAIL


@needs_known_good_export
def test_a_target_of_the_references_name_but_another_kind_is_reported(tmp_path):
    """The third review's escape: a name alone is not a correspondence. Both `Rad` references are
    re-bound to a `BSW-MODULE-DESCRIPTION` called `Rad`, the first `NoUnit` one to a `SYSTEM`
    called `NoUnit`, each in a vendor package of its own. The last segments are the reference's,
    so while rule 3 compared nothing else both leaves were admitted, the closure admitted the
    packages above them, and the document compared clean under `forbid`. The reference's targets
    are `UNIT`s, so both leaves and everything above them are reported. In the
    control `/VendorA/Deep/Rad` is a `UNIT` and every reference to `Rad` names it: where the
    export keeps its units is the exporter's own choice, so it corresponds wherever it sits."""
    moved = _rebound(
        _export_text(), RAD_REF, '<UNIT-REF DEST="UNIT">/VendorA/Deep/Rad</UNIT-REF>', 2
    ).replace(RAD_UNIT, "", 1)
    rebound = _with_package(
        _rebound(moved, NO_UNIT_REF, VENDOR_NO_UNIT_REF, 1),
        _same_named_package("VendorA", "BSW-MODULE-DESCRIPTION", "Rad")
        + _same_named_package("VendorB", "SYSTEM", "NoUnit"),
    )
    relocated = _with_package(moved, _same_named_package("VendorA", "UNIT", "Rad"))

    run, _ = _compare(tmp_path / "kinds", rebound.encode("utf-8"))
    control, _ = _compare(tmp_path / "control", relocated.encode("utf-8"))

    assert _unexpected_keys(run) == (
        "/VendorA",
        "/VendorA/Deep",
        "/VendorA/Deep/Rad",
        "/VendorB",
        "/VendorB/Deep",
        "/VendorB/Deep/NoUnit",
    )
    assert control.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)


@needs_known_good_export
def test_a_second_unit_of_the_references_name_and_kind_is_reported(tmp_path):
    """The fourth review's escape: several matched data types name the reference's one `NoUnit`,
    and one of them is re-bound to a `UNIT` called `NoUnit` in a vendor package while the others
    keep the export's. Name and kind both hold, so while rule 3 judged each reference on its own
    the copy and its packages were admitted, and any number more could follow. One expected unit
    corresponds to one candidate unit: both are reported, since nothing says which is the
    reference's, and the export's `Units` package stays accounted for through `Rad`."""
    mutated = _with_package(
        _rebound(_export_text(), NO_UNIT_REF, VENDOR_NO_UNIT_REF, 1),
        _same_named_package("VendorB", "UNIT", "NoUnit"),
    )

    run, _ = _compare(tmp_path, mutated.encode("utf-8"))

    assert _unexpected_keys(run) == (
        "/Epb_ConfigI/Units/NoUnit",
        "/VendorB",
        "/VendorB/Deep",
        "/VendorB/Deep/NoUnit",
    )


# --------------------------------------------------------------------------
# 5. The generator's refusals, on synthetic package text.
# --------------------------------------------------------------------------

_BLUEPRINT = (
    "            <PORT-PROTOTYPE-BLUEPRINT>\n"
    "              <SHORT-NAME>B</SHORT-NAME>\n"
    "            </PORT-PROTOTYPE-BLUEPRINT>\n"
)
_OTHER_PACKAGE = (
    "        <AR-PACKAGE>\n          <SHORT-NAME>Other</SHORT-NAME>\n        </AR-PACKAGE>\n"
)
_NESTED_PACKAGE = (
    "          <AR-PACKAGES>\n            <AR-PACKAGE>\n              <SHORT-NAME>Inner</SHORT-NAME>\n"
    "            </AR-PACKAGE>\n          </AR-PACKAGES>\n"
)


def _blueprint_package(blueprints: int, nested: str = "") -> str:
    """A `PortPrototypeBlueprints` package at the derived subset's depth holding `blueprints`
    blueprints, and `nested` after its elements."""
    return (
        source_export._DROPPED_OPEN
        + "          <ELEMENTS>\n"
        + _BLUEPRINT * blueprints
        + "          </ELEMENTS>\n"
        + nested
        + source_export._PACKAGE_CLOSE
    )


def test_the_cut_accepts_exactly_the_shape_the_reference_has():
    """The control for the refusals below: one blueprint package of fourteen beside another package
    is cut to that other package, and nothing else."""
    packages = _OTHER_PACKAGE + _blueprint_package(14)

    assert source_export._drop_blueprint_package(packages) == _OTHER_PACKAGE


@pytest.mark.parametrize(
    ("packages", "message"),
    [
        pytest.param(
            _blueprint_package(14) * 2,
            "expected exactly one PortPrototypeBlueprints package",
            id="two-blueprint-packages",
        ),
        pytest.param(
            _blueprint_package(13),
            "the cut removes 13 blueprints, not 14",
            id="thirteen-blueprints",
        ),
        pytest.param(
            _blueprint_package(15),
            "the cut removes 15 blueprints, not 14",
            id="fifteen-blueprints",
        ),
        pytest.param(
            _blueprint_package(14, nested=_NESTED_PACKAGE),
            "removed more, or left more, than the blueprint package",
            id="a-package-nested-inside-it",
        ),
        pytest.param(
            _blueprint_package(14)
            + _OTHER_PACKAGE.replace("</SHORT-NAME>\n", "</SHORT-NAME>\n" + _BLUEPRINT, 1),
            "removed more, or left more, than the blueprint package",
            id="a-blueprint-left-in-the-remainder",
        ),
    ],
)
def test_the_cut_refuses_a_reference_that_is_not_shaped_as_asserted(packages, message):
    """Each refusal of `_drop_blueprint_package`, by name: a reference that grew a second
    blueprint package, lost or gained a blueprint, nested a package inside the one being cut, or
    keeps a blueprint outside it fails the generator rather than shipping a fixture that dropped
    the wrong thing."""
    with pytest.raises(ValueError, match=message):
        source_export._drop_blueprint_package(packages)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            "<AUTOSAR>\n  <AR-PACKAGES>\n  </AR-PACKAGES>\n  <AR-PACKAGES>\n  </AR-PACKAGES>\n</AUTOSAR>\n",
            id="two-roots",
        ),
        pytest.param("<AUTOSAR>\n  <AR-PACKAGES>\n</AUTOSAR>\n", id="no-closer"),
        pytest.param("<AUTOSAR>\n</AUTOSAR>\n", id="no-root"),
    ],
)
def test_the_root_packages_cut_refuses_anything_but_one_root(text):
    with pytest.raises(ValueError, match="derived: expected exactly one root AR-PACKAGES"):
        source_export._root_packages(text, "derived")


@needs_known_good_export
def test_the_mutations_refuse_a_document_without_their_anchor():
    """`_swapped_endpoint` needs its target line exactly once and `_flipped_port` needs the P-port
    block: an export in which the reference's own bytes moved fails the mutation rather than
    yielding a mutant identical to the export, which would then pass the field-mismatch test for
    the wrong reason -- by not compiling at all."""
    export = EXPORT.read_text(encoding="utf-8")
    assert export.count(_epb_candidate.SWAP_OLD) == 1

    with pytest.raises(AssertionError, match="not unique"):
        _epb_candidate._swapped_endpoint(export.replace(_epb_candidate.SWAP_OLD, ""))
    with pytest.raises(AssertionError, match="not unique"):
        _epb_candidate._swapped_endpoint(export + _epb_candidate.SWAP_OLD)
    with pytest.raises(AssertionError, match="EpbActrFltSt was not found"):
        _epb_candidate._flipped_port(export.replace("EpbActrFltSt", "Renamed"))
