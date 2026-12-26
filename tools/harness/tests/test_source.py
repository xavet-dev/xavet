"""Tests for tools.harness.source (Task 2: preflight ARXML source/extract/verify)
and its two halves, source_facts (what is read) and source_emit (what is written).

Covers two of the three modes, and what the extractor derives from its facts:
* default/offline verify against the real, committed derived subset (and its
  tamper-detection), fully clean-checkout-safe (no upstream archive needed).
* --verify-upstream failure modes (missing path, not-a-zip, archive missing
  the expected AI-Specification files, archive whose content does not
  reproduce the committed subset).

`test_source_upstream.py` covers the third mode, --regenerate --out, and the way there: what the
extractor refuses in upstream's files, and ``extract_subset`` end to end.

None of these tests depend on the real, large upstream AUTOSAR archive being
present on disk -- that would break a clean checkout / CI. The extraction
against the real archive is run through ``--regenerate`` to produce the
committed `reference/epb/arch/Epb_ConfigI.arxml` (see PROVENANCE.md); it is
not re-run here, but the committed file's structure is pinned below.
"""

from __future__ import annotations

import ast
import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from tools.harness import source, source_emit, source_export, source_facts, source_files
from tools.harness.source_facts import Endpoint
from tools.harness.tests._built_files import needs_derived_subset
from tools.harness.tests._upstream_doubles import (
    _AR,
    _EPB_REFS,
    REFERENCE_PATH,
    REPO_ROOT,
    _assembly,
    _assert_absolute_references_only,
    _assert_resolves,
    _autosar_paths,
    _chassis_collection,
    _component_types,
    _compu_methods,
    _direction_source,
    _double_connectors,
    _double_directions,
    _double_facts,
    _package,
    _port_fact,
    _ports,
    _references,
    _subset_double,
    _unit_fact,
    _units,
)

# --------------------------------------------------------------------------
# The import order: source_facts < source_emit < source
# --------------------------------------------------------------------------


def _imported_modules(code: str) -> set[str]:
    """Every module an import statement of ``code`` may load, at module level or
    inside a function. ``from a import b`` counts as both ``a`` and ``a.b``,
    because ``b`` may be a module. A relative import is refused, not resolved."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import in line {node.lineno}"
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


@pytest.mark.parametrize(
    "statement",
    [
        "import tools.harness.source",
        "from tools.harness import source",
        "from tools.harness.source import extract_subset",
    ],
)
def test_the_import_reader_sees_every_absolute_spelling_also_inside_a_function(statement):
    assert "tools.harness.source" in _imported_modules(statement)
    assert "tools.harness.source" in _imported_modules(f"def f():\n    {statement}\n")


@pytest.mark.parametrize("module", [source_facts, source_emit, source_export, source_files])
def test_no_helper_of_the_extractor_imports_source(module):
    # `python -m tools.harness.source` runs source.py as `__main__`; a helper
    # that imported `tools.harness.source` would load a second copy of it.
    imported = _imported_modules(Path(module.__file__).read_text(encoding="utf-8"))
    assert "__future__" in imported  # the reader saw the real imports
    assert "tools.harness.source" not in imported


# --------------------------------------------------------------------------
# Offline mode
# --------------------------------------------------------------------------


@needs_derived_subset
def test_offline_verify_passes_on_the_real_committed_subset():
    result = source.verify_offline(REFERENCE_PATH)
    assert result.ok, result.message


@needs_derived_subset
def test_the_committed_subset_has_no_element_outside_the_autosar_namespace_and_no_project_tag():
    # Over the committed bytes, not a double: the remediation of 2026-08-23
    # (PROVENANCE.md, "Remediation (2026-08-23)") removed every project-specific
    # element -- the EPB-DIRECTION child of each blueprint and the ENDPOINT
    # children of the bare connectors -- and the regenerated file must stay
    # that way. Every element is in the R4.0 namespace, the two removed tags
    # are absent under any namespace, and the Connectors package is gone.
    root = ET.parse(REFERENCE_PATH / source.DERIVED_SUBSET_RELATIVE_PATH).getroot()
    assert root.tag == f"{_AR}AUTOSAR"
    tags = {elem.tag for elem in root.iter()}
    foreign = sorted(t for t in tags if not t.startswith(_AR))
    assert foreign == [], foreign
    local_names = {source_facts._local(t) for t in tags}
    assert "EPB-DIRECTION" not in local_names
    assert "ENDPOINT" not in local_names
    package_names = [pkg.findtext(f"{_AR}SHORT-NAME") for pkg in root.iter(f"{_AR}AR-PACKAGE")]
    assert "Connectors" not in package_names
    assert "SwComponentTypes" in package_names


# The calibration of 2026-09-06 (M3C-0, Tasks 2 and 4) changed what the
# extractor writes, and Task 4 regenerated the committed file through
# --regenerate (never edited; PROVENANCE.md, "Calibration (2026-09-06)").
# These two pins were a strict xfail between the two tasks; they hold on the
# committed bytes from Task 4 on.

#: The four units the committed subset's UNIT-REFs name, in first-reference
#: order (the ApplicationDataTypes package walks the ports sorted by name).
COMMITTED_UNITS = ["Rad", "NoUnit", "NwtMtr", "NwtMtrPerSec"]


@needs_derived_subset
def test_the_committed_subset_carries_no_base_attribute_and_only_absolute_references():
    root = ET.parse(REFERENCE_PATH / source.DERIVED_SUBSET_RELATIVE_PATH).getroot()
    _assert_absolute_references_only(root)


@needs_derived_subset
def test_the_committed_subset_carries_a_units_package_with_exactly_the_four_referenced_units():
    root = ET.parse(REFERENCE_PATH / source.DERIVED_SUBSET_RELATIVE_PATH).getroot()
    units = _units(root)
    assert [u.findtext(f"{_AR}SHORT-NAME") for u in units] == COMMITTED_UNITS
    for unit in units:
        assert [source_facts._local(c.tag) for c in unit] == [
            "SHORT-NAME",
            "DISPLAY-NAME",
            "FACTOR-SI-TO-UNIT",
        ], unit.findtext(f"{_AR}SHORT-NAME")
    assert not any(source_facts._local(e.tag) == "PHYSICAL-DIMENSION-REF" for e in root.iter())
    referenced = {
        r.text.rsplit("/", 1)[-1]
        for r in _references(root)
        if source_facts._local(r.tag) == "UNIT-REF"
    }
    assert referenced == set(COMMITTED_UNITS)


#: The hand-authored reference document (the derived subset is never edited);
#: Task 3 of the same calibration rewrote its eight references by hand, so
#: this pin is green from that task on and does not wait for the regeneration.
AUTHORED_RELATIVE_PATH = "arch/Epb_ConfigI_authored.arxml"

#: The authored file's two cross-document references, in document order: each
#: of its data types names the derived subset's `NoUnit`, because the reference
#: is one model in two documents (PROVENANCE.md, "Document pins"). Read alone,
#: these are the file's only references that resolve to nothing.
AUTHORED_CROSS_DOCUMENT_REFERENCES = ["/Epb_ConfigI/Units/NoUnit"] * 2


def test_the_authored_file_carries_no_base_attribute_and_only_absolute_references():
    root = ET.parse(REFERENCE_PATH / AUTHORED_RELATIVE_PATH).getroot()
    with_base = [(source_facts._local(e.tag), e.text) for e in root.iter() if "BASE" in e.attrib]
    assert with_base == [], with_base
    refs = _references(root)
    # The eight rewritten references and the one START-ON-EVENT-REF that was
    # absolute before the calibration and was the spelling to copy.
    assert len(refs) == 9, [(source_facts._local(r.tag), r.text) for r in refs]
    relative = [
        (source_facts._local(e.tag), e.text) for e in refs if not (e.text or "").startswith("/")
    ]
    assert relative == [], relative
    own = [r for r in refs if r.text.startswith("/Epb_ConfigI_Authored/")]
    foreign = [r for r in refs if r not in own]
    paths = _autosar_paths(root)
    for ref in own:
        _assert_resolves(paths, ref)
    assert [r.text for r in foreign] == AUTHORED_CROSS_DOCUMENT_REFERENCES
    assert {source_facts._local(r.tag) for r in foreign} == {"UNIT-REF"}
    assert {r.get("DEST") for r in foreign} == {"UNIT"}


def test_default_reference_path_is_cwd_independent(monkeypatch, tmp_path):
    # DEFAULT_REFERENCE_PATH must be anchored via REPO_ROOT (like every
    # sibling harness module), not a bare CWD-relative string -- otherwise
    # `python -m tools.harness.source` with no path argument silently
    # misresolves when invoked from outside the repo root.
    monkeypatch.chdir(tmp_path)
    assert source.DEFAULT_REFERENCE_PATH.is_absolute()
    assert source.DEFAULT_REFERENCE_PATH == REPO_ROOT / "reference" / "epb"
    assert source.DEFAULT_REFERENCE_PATH.exists()


@needs_derived_subset
def test_offline_verify_fails_when_subset_is_tampered(tmp_path):
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)

    subset_path = ref_copy / source.DERIVED_SUBSET_RELATIVE_PATH
    original = subset_path.read_bytes()
    tampered = bytearray(original)
    # Flip a single byte inside the file (well past the XML declaration).
    flip_index = len(tampered) // 2
    tampered[flip_index] ^= 0xFF
    subset_path.write_bytes(bytes(tampered))

    result = source.verify_offline(ref_copy)
    assert not result.ok
    assert "mismatch" in result.message


@needs_derived_subset
def test_offline_verify_fails_when_checksum_recomputed_against_wrong_value(tmp_path):
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)

    provenance_path = ref_copy / source.PROVENANCE_RELATIVE_PATH
    text = provenance_path.read_text(encoding="utf-8")
    wrong_hash = "0" * 64
    real_hash = source.sha256_file(ref_copy / source.DERIVED_SUBSET_RELATIVE_PATH)
    assert real_hash != wrong_hash
    text = text.replace(real_hash, wrong_hash)
    provenance_path.write_text(text, encoding="utf-8")

    result = source.verify_offline(ref_copy)
    assert not result.ok
    assert "mismatch" in result.message


def test_offline_verify_fails_when_subset_file_missing(tmp_path):
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)
    (ref_copy / source.DERIVED_SUBSET_RELATIVE_PATH).unlink(missing_ok=True)

    result = source.verify_offline(ref_copy)
    assert not result.ok
    assert "missing" in result.message


def test_offline_verify_fails_when_provenance_missing(tmp_path):
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)
    (ref_copy / source.PROVENANCE_RELATIVE_PATH).unlink()

    result = source.verify_offline(ref_copy)
    assert not result.ok
    assert "missing" in result.message


# --------------------------------------------------------------------------
# --verify-upstream mode
# --------------------------------------------------------------------------


@pytest.fixture
def reference_with_a_subset(tmp_path) -> Path:
    """What ``--verify-upstream`` reads of a reference: a derived subset, which no archive of the
    tests below reproduces."""
    subset = tmp_path / "reference" / source.DERIVED_SUBSET_RELATIVE_PATH
    subset.parent.mkdir(parents=True)
    subset.write_text("a subset", encoding="utf-8")
    return tmp_path / "reference"


def test_verify_upstream_fails_on_nonexistent_archive_path(tmp_path, reference_with_a_subset):
    missing = tmp_path / "does_not_exist.zip"
    result = source.verify_upstream(missing, reference_with_a_subset)
    assert not result.ok
    assert "not found" in result.message


def test_verify_upstream_fails_on_non_zip_file(tmp_path, reference_with_a_subset):
    not_a_zip = tmp_path / "fake_archive.zip"
    not_a_zip.write_bytes(b"this is not a zip file at all")

    result = source.verify_upstream(not_a_zip, reference_with_a_subset)
    assert not result.ok
    assert "not a valid zip" in result.message


def test_verify_upstream_fails_on_zip_missing_expected_files(tmp_path, reference_with_a_subset):
    incomplete_zip = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(incomplete_zip, "w") as zf:
        zf.writestr("readme.txt", "not the real AI-Specification package")

    result = source.verify_upstream(incomplete_zip, reference_with_a_subset)
    assert not result.ok
    assert "does not contain the expected" in result.message


def test_a_required_member_is_counted_once_however_many_paths_carry_its_basename(
    tmp_path, reference_with_a_subset
):
    """Five required files plus a second copy of one of them is six members
    and still one file short: the check is a set comparison over basenames,
    and the message names the absent one."""
    padded_zip = tmp_path / "padded.zip"
    with zipfile.ZipFile(padded_zip, "w") as zf:
        for name in source_facts.REQUIRED_UPSTREAM_FILES[:-1]:
            zf.writestr(name, "<x/>")
        zf.writestr("copy/" + source_facts.CHASSIS_FILE, "<x/>")

    result = source.verify_upstream(padded_zip, reference_with_a_subset)
    assert not result.ok
    assert "does not contain the expected" in result.message
    assert f"5/{len(source_facts.REQUIRED_UPSTREAM_FILES)}" in result.message
    assert f"missing {source_facts.REQUIRED_UPSTREAM_FILES[-1]}" in result.message


def test_verify_upstream_fails_when_archive_content_does_not_reproduce_subset(
    tmp_path, reference_with_a_subset
):
    """A tampered/wrong archive: it has every expected file by *name*,
    but their content does not encode the real Epb wiring, so extraction
    either fails outright or produces a hash that does not match the
    committed subset."""
    tampered_zip = tmp_path / "tampered.zip"
    empty_ar_package = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">'
        "<AR-PACKAGES></AR-PACKAGES></AUTOSAR>"
    )
    with zipfile.ZipFile(tampered_zip, "w") as zf:
        for name in source_facts.REQUIRED_UPSTREAM_FILES:
            zf.writestr(name, empty_ar_package)

    result = source.verify_upstream(tampered_zip, reference_with_a_subset)
    assert not result.ok
    assert "extraction failed" in result.message or "does not reproduce" in result.message


def test_verify_upstream_fails_when_committed_subset_missing(tmp_path):
    ref_copy = tmp_path / "epb"
    shutil.copytree(REFERENCE_PATH, ref_copy)
    (ref_copy / source.DERIVED_SUBSET_RELATIVE_PATH).unlink(missing_ok=True)

    fake_zip = tmp_path / "whatever.zip"
    with zipfile.ZipFile(fake_zip, "w") as zf:
        zf.writestr("placeholder.txt", "x")

    result = source.verify_upstream(fake_zip, ref_copy)
    assert not result.ok
    assert f"{source.DERIVED_SUBSET_RELATIVE_PATH} is missing" in result.message


# --------------------------------------------------------------------------
# Extraction logic (unit-level, exercised against small synthetic upstream
# fragments so tests don't need the real archive)
# --------------------------------------------------------------------------


def test_split_connector_name_handles_assembly_and_delegation():
    components = ["Epb", "Ssm", "Susp"]

    assembly = source_facts._split_connector_name(
        "EpbActrFltStOfEpbToEpbActrFltStOfSsm", components
    )
    assert assembly == [Endpoint("Epb", "EpbActrFltSt"), Endpoint("Ssm", "EpbActrFltSt")]

    delegation = source_facts._split_connector_name("EpbActvnToEpbActvnOfEpb", components)
    assert delegation == [Endpoint("Epb", "EpbActvn")]

    ambiguous_port_with_to = source_facts._split_connector_name(
        "VehBrkTqGrdtReqToEpbOfSsmToVehBrkTqGrdtReqToEpbOfEpb", components
    )
    assert ambiguous_port_with_to == [
        Endpoint("Ssm", "VehBrkTqGrdtReqToEpb"),
        Endpoint("Epb", "VehBrkTqGrdtReqToEpb"),
    ]


def test_discover_runnables_and_events_on_real_upstream_arxml_absent(tmp_path):
    # Synthetic ARXML with no RUNNABLE-ENTITY/EVENT anywhere.
    (tmp_path / "sample.arxml").write_text(
        '<?xml version="1.0"?><AUTOSAR xmlns="http://autosar.org/schema/r4.0">'
        "<AR-PACKAGES></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )
    result = source.discover_runnables_and_events(tmp_path)
    assert result["found"] is False
    assert result["total"] == 0


def test_discover_runnables_and_events_detects_when_present(tmp_path):
    (tmp_path / "sample.arxml").write_text(
        '<?xml version="1.0"?><AUTOSAR xmlns="http://autosar.org/schema/r4.0">'
        "<AR-PACKAGES><AR-PACKAGE><ELEMENTS>"
        "<RUNNABLE-ENTITY><SHORT-NAME>Foo</SHORT-NAME></RUNNABLE-ENTITY>"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES></AUTOSAR>",
        encoding="utf-8",
    )
    result = source.discover_runnables_and_events(tmp_path)
    assert result["found"] is True
    assert result["total"] == 1


# --------------------------------------------------------------------------
# Serialization (build_subset_tree) over an inline upstream double -- the
# schema-facing shape of what the extractor writes, independent of the archive
# --------------------------------------------------------------------------


def test_subset_root_admin_data_carries_the_provenance_note_as_a_derivation_sdg_not_a_desc():
    root = _subset_double()
    admin = root.find(f"{_AR}ADMIN-DATA")
    assert admin is not None
    assert admin.find(f"{_AR}DESC") is None, "ADMIN-DATA admits no DESC (R22-11)"
    assert [source_facts._local(c.tag) for c in admin] == ["SDGS"]
    sdg = admin.find(f"{_AR}SDGS/{_AR}SDG")
    assert sdg is not None
    assert sdg.get("GID") == "XAVET-DERIVATION"
    sds = sdg.findall(f"{_AR}SD")
    assert len(sds) == 1
    note = sds[0]
    assert note.get("GID") == "provenance"
    assert "DERIVED SUBSET" in (note.text or "")
    assert "SwComponentTypes" in (note.text or "")
    # The note no longer describes the invented, pre-remediation elements.
    assert "EPB-DIRECTION" not in (note.text or "")
    assert "ENDPOINT" not in (note.text or "")


def test_derivation_sdg_helper_writes_one_sd_per_keyword_in_the_given_order():
    parent = ET.Element(_AR + "P-PORT-PROTOTYPE")
    sdg = source_emit._derivation_sdg(
        parent, **{"direction-source": "assembly-connector", "note": "x"}
    )
    assert [source_facts._local(c.tag) for c in parent] == ["ADMIN-DATA"]
    assert sdg.tag == _AR + "SDG"
    assert sdg.get("GID") == "XAVET-DERIVATION"
    assert [(sd.get("GID"), sd.text) for sd in sdg] == [
        ("direction-source", "assembly-connector"),
        ("note", "x"),
    ]
    # Calling it again on the same parent reuses the one ADMIN-DATA/SDGS.
    source_emit._derivation_sdg(parent, extra="y")
    assert [source_facts._local(c.tag) for c in parent] == ["ADMIN-DATA"]
    assert len(parent.findall(f"{_AR}ADMIN-DATA/{_AR}SDGS")) == 1
    assert len(parent.findall(f"{_AR}ADMIN-DATA/{_AR}SDGS/{_AR}SDG")) == 2


def test_every_compu_method_puts_desc_before_category_and_scales_only_inside_internal_to_phys():
    root = _subset_double()
    methods = _compu_methods(root)
    assert set(methods) == {"BrkActrMod1", "Tq1"}
    for name, cm in methods.items():
        order = [source_facts._local(c.tag) for c in cm]
        if "DESC" in order:
            assert order.index("DESC") < order.index("CATEGORY"), name
        # No COMPU-SCALES directly under COMPU-METHOD; any scales sit under
        # COMPU-INTERNAL-TO-PHYS.
        assert "COMPU-SCALES" not in order, name
        for scales in cm.iter(f"{_AR}COMPU-SCALES"):
            parent = next(p for p in cm.iter() if scales in list(p))
            assert source_facts._local(parent.tag) == "COMPU-INTERNAL-TO-PHYS", name

    enum_cm = methods["BrkActrMod1"]
    assert [source_facts._local(c.tag) for c in enum_cm] == [
        "SHORT-NAME",
        "CATEGORY",
        "COMPU-INTERNAL-TO-PHYS",
    ]
    literals = [
        vt.text
        for vt in enum_cm.findall(
            f"{_AR}COMPU-INTERNAL-TO-PHYS/{_AR}COMPU-SCALES/{_AR}COMPU-SCALE/{_AR}COMPU-CONST/{_AR}VT"
        )
    ]
    assert literals == ["NoReq", "Apply", "Release"]

    linear_cm = methods["Tq1"]
    assert [source_facts._local(c.tag) for c in linear_cm] == [
        "SHORT-NAME",
        "DESC",
        "CATEGORY",
        "UNIT-REF",
    ]
    assert linear_cm.findtext(f"{_AR}CATEGORY") == "VALUE"


# --------------------------------------------------------------------------
# Calibration (2026-09-06): every reference absolute with no BASE, and the
# Units package holding exactly the referenced units
# --------------------------------------------------------------------------


def test_every_reference_the_subset_writes_is_absolute_carries_no_base_and_resolves():
    root = _subset_double()
    _assert_absolute_references_only(root)
    by_tag: dict[str, set[str]] = {}
    for ref in _references(root):
        by_tag.setdefault(source_facts._local(ref.tag), set()).add(ref.text)
    # The five verbatim-package emitters, each spelled as an absolute path
    # into the package that holds its target.
    assert by_tag["INTERFACE-REF"] == {
        "/Epb_ConfigI/PortInterfaces/EpbActrMod1",
        "/Epb_ConfigI/PortInterfaces/EpbActrTq1",
        "/Epb_ConfigI/PortInterfaces/EpbActvn1",
    }
    assert by_tag["TYPE-TREF"] >= {
        "/Epb_ConfigI/ApplicationDataTypes/BrkActrMod1",
        "/Epb_ConfigI/ApplicationDataTypes/Tq1",
    }
    assert by_tag["COMPU-METHOD-REF"] == {
        "/Epb_ConfigI/CompuMethods/BrkActrMod1",
        "/Epb_ConfigI/CompuMethods/Tq1",
    }
    assert by_tag["UNIT-REF"] == {"/Epb_ConfigI/Units/Nm"}
    # Both UNIT-REF sites -- the data type's and the compu method's.
    unit_ref_parents = {
        source_facts._local(parent.tag)
        for parent in root.iter()
        for child in parent
        if source_facts._local(child.tag) == "UNIT-REF"
    }
    assert unit_ref_parents == {"SW-DATA-DEF-PROPS-CONDITIONAL", "COMPU-METHOD"}


def test_units_in_reference_order_follows_the_first_reference_by_port_name_not_the_alphabet():
    facts = [
        _port_fact("EpbActrTq", "Tq1", direction="R", unit="Nm"),
        _port_fact("EpbActvn", "Ang1", direction="R", unit="Deg"),
        _port_fact("EpbActrMod", "BrkActrMod1", ["NoReq", "Apply"]),  # no unit
        _port_fact("EpbZ", "Tq1", unit="Nm"),  # Nm again, not a second entry
    ]
    assert source_facts._units_in_reference_order(facts) == ["Nm", "Deg"]
    assert source_facts._units_in_reference_order(list(reversed(facts))) == ["Nm", "Deg"]


def test_the_units_package_holds_exactly_the_referenced_units_in_first_reference_order_verbatim():
    facts = [
        _port_fact("EpbActrTq", "Tq1", direction="R", unit="Nm"),
        _port_fact(
            "EpbActvn",
            "Ang1",
            direction="R",
            direction_source=source_facts.DECLARED_DIRECTION_SOURCE,
            unit="Deg",
        ),
        _port_fact("EpbActrMod", "BrkActrMod1", ["NoReq", "Apply", "Release"]),
    ]
    units = [
        source_facts.UnitFact("Nm", "N·m", "1.0"),
        source_facts.UnitFact("Deg", None, "57.2957795131"),
    ]
    root = _subset_double(facts=facts, units=units)
    emitted = _units(root)
    assert [u.findtext(f"{_AR}SHORT-NAME") for u in emitted] == ["Nm", "Deg"]
    nm, deg = emitted
    # R22-11 child order, values verbatim; an absent child is omitted, not invented.
    assert [(source_facts._local(c.tag), c.text) for c in nm] == [
        ("SHORT-NAME", "Nm"),
        ("DISPLAY-NAME", "N·m"),
        ("FACTOR-SI-TO-UNIT", "1.0"),
    ]
    assert [(source_facts._local(c.tag), c.text) for c in deg] == [
        ("SHORT-NAME", "Deg"),
        ("FACTOR-SI-TO-UNIT", "57.2957795131"),
    ]
    # The package sits between the packages that reference it and the derived one.
    assert [
        p.findtext(f"{_AR}SHORT-NAME")
        for p in _package(root, "Epb_ConfigI").iter(f"{_AR}AR-PACKAGE")
    ][1:] == [
        "PortPrototypeBlueprints",
        "PortInterfaces",
        "ApplicationDataTypes",
        "CompuMethods",
        "Units",
        "SwComponentTypes",
    ]
    _assert_absolute_references_only(root)


def test_no_units_package_is_emitted_when_no_fact_references_a_unit():
    """Enum-only facts reference no unit, so ``units`` is empty and the tree
    carries no ``Units`` package at all -- an empty package is a shape the
    reference never has, and nothing would resolve into it. The committed
    derived file is unaffected: its data types do reference units."""
    facts = [
        _port_fact("EpbActrMod", "BrkActrMod1", ["NoReq", "Apply", "Release"]),
        _port_fact("EpbActrTq", "TqLvl1", ["Lo", "Hi"], direction="R"),
        _port_fact(
            "EpbActvn",
            "TqLvl1",
            ["Lo", "Hi"],
            direction="R",
            direction_source=source_facts.DECLARED_DIRECTION_SOURCE,
        ),
    ]
    assert all(fact.unit is None for fact in facts)
    assert source_facts._units_in_reference_order(facts) == []
    root = _subset_double(facts=facts, units=[])
    assert not any(source_facts._local(e.tag) == "UNIT" for e in root.iter())
    assert [
        p.findtext(f"{_AR}SHORT-NAME")
        for p in _package(root, "Epb_ConfigI").iter(f"{_AR}AR-PACKAGE")
    ][1:] == [
        "PortPrototypeBlueprints",
        "PortInterfaces",
        "ApplicationDataTypes",
        "CompuMethods",
        "SwComponentTypes",
    ]
    assert not any(source_facts._local(e.tag) == "UNIT-REF" for e in root.iter())


@pytest.mark.parametrize("with_units", [True, False])
def test_the_packages_and_their_elements_stand_in_the_order_of_the_file(with_units):
    # Not in name order, and two ports share an interface and a type: each
    # package sorts by port name and writes a shared element once.
    facts = [
        _port_fact("EpbActvn", "Ang1", direction="R", interface_name="Shared1", unit="Deg"),
        _port_fact("EpbActrTq", "Tq1", direction="R", interface_name="Shared1"),
        _port_fact("EpbActrMod", "Tq1"),
    ]
    units = [_unit_fact("Nm"), _unit_fact("Deg")] if with_units else []
    root = _subset_double(facts=facts, units=units)

    top = root.find(f"{_AR}AR-PACKAGES/{_AR}AR-PACKAGE")
    assert [source_facts._local(c.tag) for c in top] == ["SHORT-NAME", "AR-PACKAGES"]
    packages = []
    for package in top.find(f"{_AR}AR-PACKAGES"):
        assert [source_facts._local(c.tag) for c in package] == ["SHORT-NAME", "ELEMENTS"]
        elements = [
            (source_facts._local(e.tag), e.findtext(f"{_AR}SHORT-NAME"))
            for e in package.find(f"{_AR}ELEMENTS")
        ]
        packages.append((package.findtext(f"{_AR}SHORT-NAME"), elements))
    assert packages == [
        (
            "PortPrototypeBlueprints",
            [
                ("PORT-PROTOTYPE-BLUEPRINT", "EpbActrMod"),
                ("PORT-PROTOTYPE-BLUEPRINT", "EpbActrTq"),
                ("PORT-PROTOTYPE-BLUEPRINT", "EpbActvn"),
            ],
        ),
        (
            "PortInterfaces",
            [
                ("SENDER-RECEIVER-INTERFACE", "EpbActrMod1"),
                ("SENDER-RECEIVER-INTERFACE", "Shared1"),
            ],
        ),
        (
            "ApplicationDataTypes",
            [
                ("APPLICATION-PRIMITIVE-DATA-TYPE", "Tq1"),
                ("APPLICATION-PRIMITIVE-DATA-TYPE", "Ang1"),
            ],
        ),
        ("CompuMethods", [("COMPU-METHOD", "Tq1"), ("COMPU-METHOD", "Ang1")]),
        *([("Units", [("UNIT", "Nm"), ("UNIT", "Deg")])] if with_units else []),
        (
            "SwComponentTypes",
            [
                ("COMPOSITION-SW-COMPONENT-TYPE", "Epb"),
                ("COMPOSITION-SW-COMPONENT-TYPE", "Ssm"),
                ("COMPOSITION-SW-COMPONENT-TYPE", "Susp"),
                ("COMPOSITION-SW-COMPONENT-TYPE", "Chassis"),
            ],
        ),
    ]
    # The shared interface carries the data element of its first port by name.
    shared = _package(root, "PortInterfaces").findall(f"{_AR}ELEMENTS/*")[1]
    assert (
        shared.findtext(f"{_AR}DATA-ELEMENTS/{_AR}VARIABLE-DATA-PROTOTYPE/{_AR}SHORT-NAME")
        == "EpbActrTq"
    )


# --------------------------------------------------------------------------
# The derived SwComponentTypes package (Task 3 of the remediation plan): the
# component types, the composition and the standard connectors, derived from
# the facts the extractor already holds and stated in R22-11's own vocabulary
# --------------------------------------------------------------------------


def _desc_text(elem: ET.Element) -> str:
    return elem.findtext(f"{_AR}DESC/{_AR}L-2") or ""


def _iref_parts(iref: ET.Element) -> tuple[str, str]:
    """(CONTEXT-COMPONENT-REF text, TARGET-*-PORT-REF text) of an instance ref."""
    children = list(iref)
    assert source_facts._local(children[0].tag) == "CONTEXT-COMPONENT-REF"
    target_tag = source_facts._local(children[1].tag)
    assert target_tag.startswith("TARGET-") and target_tag.endswith("-PORT-REF")
    return children[0].text, children[1].text


def test_derived_package_emits_epb_with_p_and_r_port_prototypes_bound_to_the_blueprint_interfaces():
    root = _subset_double()
    paths = _autosar_paths(root)
    types = _component_types(root)
    assert set(types) == {"Epb", "Ssm", "Susp", "Chassis"}
    # Rule 4: upstream's own DEST for Epb/Ssm/Susp is COMPOSITION-SW-COMPONENT-TYPE.
    for name in ("Epb", "Ssm", "Susp", "Chassis"):
        assert source_facts._local(types[name].tag) == "COMPOSITION-SW-COMPONENT-TYPE", name

    epb_ports = _ports(types["Epb"])
    assert set(epb_ports) == {"EpbActrMod", "EpbActrTq", "EpbActvn"}
    assert source_facts._local(epb_ports["EpbActrMod"].tag) == "P-PORT-PROTOTYPE"
    assert source_facts._local(epb_ports["EpbActrTq"].tag) == "R-PORT-PROTOTYPE"
    assert source_facts._local(epb_ports["EpbActvn"].tag) == "R-PORT-PROTOTYPE"

    # Each blueprint's INTERFACE-REF is an absolute path (calibration of
    # 2026-09-06) that resolves to the interface the port must bind to.
    blueprints = {
        bp.findtext(f"{_AR}SHORT-NAME"): _assert_resolves(
            paths, bp.find(f"{_AR}INTERFACE-REF")
        ).findtext(f"{_AR}SHORT-NAME")
        for bp in _package(root, "PortPrototypeBlueprints").iter(f"{_AR}PORT-PROTOTYPE-BLUEPRINT")
    }
    for name, port in epb_ports.items():
        tref_tag = (
            "PROVIDED-INTERFACE-TREF"
            if source_facts._local(port.tag) == "P-PORT-PROTOTYPE"
            else "REQUIRED-INTERFACE-TREF"
        )
        assert [source_facts._local(c.tag) for c in port] == [
            "SHORT-NAME",
            "DESC",
            "ADMIN-DATA",
            tref_tag,
        ], name
        tref = port.find(f"{_AR}{tref_tag}")
        interface = _assert_resolves(paths, tref)
        assert interface.findtext(f"{_AR}SHORT-NAME") == blueprints[name]
        assert tref.get("DEST") == "SENDER-RECEIVER-INTERFACE"
        assert tref.text.startswith("/Epb_ConfigI/PortInterfaces/")

    assert _direction_source(epb_ports["EpbActrMod"]) == "assembly-connector"
    assert _direction_source(epb_ports["EpbActvn"]) == "delegation-declared"


def test_derived_package_gives_each_peer_component_the_opposite_direction_port_on_the_same_interface():
    root = _subset_double()
    types = _component_types(root)
    epb_ports = _ports(types["Epb"])

    ssm_ports = _ports(types["Ssm"])
    assert set(ssm_ports) == {"EpbActrMod"}
    assert source_facts._local(ssm_ports["EpbActrMod"].tag) == "R-PORT-PROTOTYPE"
    assert (
        ssm_ports["EpbActrMod"].find(f"{_AR}REQUIRED-INTERFACE-TREF").text
        == epb_ports["EpbActrMod"].find(f"{_AR}PROVIDED-INTERFACE-TREF").text
    )

    susp_ports = _ports(types["Susp"])
    assert set(susp_ports) == {"EpbActrTq"}
    assert source_facts._local(susp_ports["EpbActrTq"].tag) == "P-PORT-PROTOTYPE"
    assert (
        susp_ports["EpbActrTq"].find(f"{_AR}PROVIDED-INTERFACE-TREF").text
        == epb_ports["EpbActrTq"].find(f"{_AR}REQUIRED-INTERFACE-TREF").text
    )
    for port in (*ssm_ports.values(), *susp_ports.values()):
        assert _direction_source(port) == "assembly-connector-peer"

    # A peer type composes nothing: no empty COMPONENTS/CONNECTORS are written.
    for name in ("Epb", "Ssm", "Susp"):
        assert [source_facts._local(c.tag) for c in types[name]] == [
            "SHORT-NAME",
            "DESC",
            "PORTS",
        ], name


def test_derived_composition_holds_one_prototype_per_component_with_a_resolving_type_tref():
    root = _subset_double()
    paths = _autosar_paths(root)
    chassis = _component_types(root)["Chassis"]
    assert [source_facts._local(c.tag) for c in chassis] == [
        "SHORT-NAME",
        "DESC",
        "PORTS",
        "COMPONENTS",
        "CONNECTORS",
    ]

    prototypes = {p.findtext(f"{_AR}SHORT-NAME"): p for p in chassis.find(f"{_AR}COMPONENTS")}
    assert set(prototypes) == {"Epb", "Ssm", "Susp"}
    for name, proto in prototypes.items():
        assert source_facts._local(proto.tag) == "SW-COMPONENT-PROTOTYPE"
        assert [source_facts._local(c.tag) for c in proto] == ["SHORT-NAME", "DESC", "TYPE-TREF"]
        tref = proto.find(f"{_AR}TYPE-TREF")
        target = _assert_resolves(paths, tref)
        assert tref.get("DEST") == "COMPOSITION-SW-COMPONENT-TYPE"
        assert target.findtext(f"{_AR}SHORT-NAME") == name
        assert tref.text == f"/Epb_ConfigI/SwComponentTypes/{name}"

    # The composition's own ports are the delegation connectors' outer ports.
    outer = _ports(chassis)
    assert set(outer) == {"EpbActvn"}
    assert source_facts._local(outer["EpbActvn"].tag) == "R-PORT-PROTOTYPE"
    assert (
        outer["EpbActvn"].find(f"{_AR}REQUIRED-INTERFACE-TREF").text
        == _ports(_component_types(root)["Epb"])["EpbActvn"]
        .find(f"{_AR}REQUIRED-INTERFACE-TREF")
        .text
    )
    assert _direction_source(outer["EpbActvn"]) == "delegation-outer"


def test_derived_assembly_connectors_carry_provider_and_requester_irefs_that_resolve():
    root = _subset_double()
    paths = _autosar_paths(root)
    chassis = _component_types(root)["Chassis"]
    connectors = {c.findtext(f"{_AR}SHORT-NAME"): c for c in chassis.find(f"{_AR}CONNECTORS")}
    assert set(connectors) == {
        "EpbActrModOfEpbToEpbActrModOfSsm",
        "EpbActrTqOfSuspToEpbActrTqOfEpb",
        "EpbActvnToEpbActvnOfEpb",
    }

    for name in ("EpbActrModOfEpbToEpbActrModOfSsm", "EpbActrTqOfSuspToEpbActrTqOfEpb"):
        conn = connectors[name]
        assert source_facts._local(conn.tag) == "ASSEMBLY-SW-CONNECTOR"
        assert [source_facts._local(c.tag) for c in conn] == [
            "SHORT-NAME",
            "DESC",
            "PROVIDER-IREF",
            "REQUESTER-IREF",
        ]
        provider = conn.find(f"{_AR}PROVIDER-IREF")
        requester = conn.find(f"{_AR}REQUESTER-IREF")
        assert [source_facts._local(c.tag) for c in provider] == [
            "CONTEXT-COMPONENT-REF",
            "TARGET-P-PORT-REF",
        ]
        assert [source_facts._local(c.tag) for c in requester] == [
            "CONTEXT-COMPONENT-REF",
            "TARGET-R-PORT-REF",
        ]
        for ref in (*provider, *requester):
            _assert_resolves(paths, ref)
        assert provider[0].get("DEST") == "SW-COMPONENT-PROTOTYPE"
        assert provider[1].get("DEST") == "P-PORT-PROTOTYPE"
        assert requester[1].get("DEST") == "R-PORT-PROTOTYPE"

    # The provider is the P side, whichever component that is.
    epb_provides = connectors["EpbActrModOfEpbToEpbActrModOfSsm"]
    assert _iref_parts(epb_provides.find(f"{_AR}PROVIDER-IREF")) == (
        "/Epb_ConfigI/SwComponentTypes/Chassis/Epb",
        "/Epb_ConfigI/SwComponentTypes/Epb/EpbActrMod",
    )
    assert _iref_parts(epb_provides.find(f"{_AR}REQUESTER-IREF")) == (
        "/Epb_ConfigI/SwComponentTypes/Chassis/Ssm",
        "/Epb_ConfigI/SwComponentTypes/Ssm/EpbActrMod",
    )
    epb_requires = connectors["EpbActrTqOfSuspToEpbActrTqOfEpb"]
    assert _iref_parts(epb_requires.find(f"{_AR}PROVIDER-IREF")) == (
        "/Epb_ConfigI/SwComponentTypes/Chassis/Susp",
        "/Epb_ConfigI/SwComponentTypes/Susp/EpbActrTq",
    )
    assert _iref_parts(epb_requires.find(f"{_AR}REQUESTER-IREF")) == (
        "/Epb_ConfigI/SwComponentTypes/Chassis/Epb",
        "/Epb_ConfigI/SwComponentTypes/Epb/EpbActrTq",
    )


def test_derived_delegation_connector_carries_an_inner_iref_and_an_outer_port_ref_that_resolve():
    root = _subset_double()
    paths = _autosar_paths(root)
    chassis = _component_types(root)["Chassis"]
    connectors = {c.findtext(f"{_AR}SHORT-NAME"): c for c in chassis.find(f"{_AR}CONNECTORS")}
    conn = connectors["EpbActvnToEpbActvnOfEpb"]
    assert source_facts._local(conn.tag) == "DELEGATION-SW-CONNECTOR"
    assert [source_facts._local(c.tag) for c in conn] == [
        "SHORT-NAME",
        "DESC",
        "INNER-PORT-IREF",
        "OUTER-PORT-REF",
    ]
    inner = conn.find(f"{_AR}INNER-PORT-IREF")
    assert [source_facts._local(c.tag) for c in inner] == ["R-PORT-IN-COMPOSITION-INSTANCE-REF"]
    assert _iref_parts(inner[0]) == (
        "/Epb_ConfigI/SwComponentTypes/Chassis/Epb",
        "/Epb_ConfigI/SwComponentTypes/Epb/EpbActvn",
    )
    for ref in inner[0]:
        _assert_resolves(paths, ref)
    outer = conn.find(f"{_AR}OUTER-PORT-REF")
    assert outer.text == "/Epb_ConfigI/SwComponentTypes/Chassis/EpbActvn"
    assert outer.get("DEST") == "R-PORT-PROTOTYPE"
    _assert_resolves(paths, outer)


def test_every_derived_element_states_its_derivation_and_no_invented_element_remains():
    root = _subset_double()
    derived_tags = {
        "COMPOSITION-SW-COMPONENT-TYPE",
        "P-PORT-PROTOTYPE",
        "R-PORT-PROTOTYPE",
        "SW-COMPONENT-PROTOTYPE",
        "ASSEMBLY-SW-CONNECTOR",
        "DELEGATION-SW-CONNECTOR",
    }
    seen: set[str] = set()
    for elem in _package(root, "SwComponentTypes").iter():
        if source_facts._local(elem.tag) in derived_tags:
            seen.add(source_facts._local(elem.tag))
            text = _desc_text(elem)
            assert text.startswith("Derived "), (
                source_facts._local(elem.tag),
                elem.findtext(f"{_AR}SHORT-NAME"),
                text,
            )
            assert "Upstream" in text, (
                source_facts._local(elem.tag),
                elem.findtext(f"{_AR}SHORT-NAME"),
            )
        if source_facts._local(elem.tag) in ("P-PORT-PROTOTYPE", "R-PORT-PROTOTYPE"):
            assert _direction_source(elem) is not None, elem.findtext(f"{_AR}SHORT-NAME")
    assert seen == derived_tags

    tags = {e.tag for e in root.iter()}
    assert "EPB-DIRECTION" not in tags
    assert "ENDPOINT" not in tags
    assert all(t.startswith(_AR) for t in tags), sorted(t for t in tags if not t.startswith(_AR))
    assert all(
        pkg.findtext(f"{_AR}SHORT-NAME") != "Connectors" for pkg in root.iter(f"{_AR}AR-PACKAGE")
    )
    blueprint = next(root.iter(f"{_AR}PORT-PROTOTYPE-BLUEPRINT"))
    assert [source_facts._local(c.tag) for c in blueprint] == [
        "SHORT-NAME",
        "LONG-NAME",
        "DESC",
        "INTERFACE-REF",
    ]


def test_derived_package_is_deterministic_over_connector_order_and_duplicate_peer_ports():
    once = ET.tostring(_subset_double(), encoding="unicode")
    twice = ET.tostring(_subset_double(), encoding="unicode")
    assert once == twice
    reversed_connectors = ET.tostring(
        _subset_double(connectors=list(reversed(_double_connectors()))), encoding="unicode"
    )
    assert reversed_connectors == once
    reversed_facts = ET.tostring(
        _subset_double(facts=list(reversed(_double_facts()))), encoding="unicode"
    )
    assert reversed_facts == once

    # Two connectors that name the same peer port on Ssm (two Epb P-ports on
    # one interface, both wired to Ssm/EpbActrMod) emit that port once.
    facts = _double_facts() + [
        _port_fact(
            "EpbActrModAlt",
            "BrkActrMod1",
            ["NoReq", "Apply", "Release"],
            interface_name="EpbActrMod1",
        )
    ]
    connectors = _double_connectors() + [
        _assembly(Endpoint("Epb", "EpbActrModAlt"), Endpoint("Ssm", "EpbActrMod"))
    ]
    directions = {**_double_directions(), "Epb/EpbActrModAlt": "P"}
    root = _subset_double(facts, connectors, directions)
    types = _component_types(root)
    ssm = types["Ssm"].find(f"{_AR}PORTS")
    assert [p.findtext(f"{_AR}SHORT-NAME") for p in ssm] == ["EpbActrMod"]
    assert set(_ports(types["Epb"])) == {"EpbActrMod", "EpbActrModAlt", "EpbActrTq", "EpbActvn"}
    assert len(types["Chassis"].find(f"{_AR}CONNECTORS")) == 4
    assert ET.tostring(root, encoding="unicode") == ET.tostring(
        _subset_double(facts, list(reversed(connectors)), directions), encoding="unicode"
    )


def test_a_peer_port_named_with_two_different_interfaces_is_refused():
    facts = _double_facts() + [_port_fact("EpbActrModAlt", "Tq1")]  # interface EpbActrModAlt1
    connectors = _double_connectors() + [
        _assembly(Endpoint("Epb", "EpbActrModAlt"), Endpoint("Ssm", "EpbActrMod"))
    ]
    # The message names the port, the two interfaces and the two connectors
    # that derived it, not whole DerivedPort records.
    with pytest.raises(ValueError) as excinfo:
        _subset_double(facts, connectors)
    message = str(excinfo.value)
    assert "Ssm/EpbActrMod" in message
    assert "EpbActrMod1/R" in message and "EpbActrModAlt1/R" in message
    assert "Chassis/EpbActrModOfEpbToEpbActrModOfSsm" in message
    assert "Chassis/EpbActrModAltOfEpbToEpbActrModOfSsm" in message
    assert "DerivedPort(" not in message


def test_an_assembly_connector_whose_two_ends_name_the_same_component_is_refused():
    connectors = _double_connectors() + [
        _assembly(Endpoint("Epb", "EpbActrMod"), Endpoint("Epb", "EpbActrTq"))
    ]
    with pytest.raises(ValueError, match="same component"):
        _subset_double(connectors=connectors)


def test_an_assembly_connector_to_an_epb_port_the_extractor_did_not_resolve_is_refused():
    connectors = _double_connectors() + [
        _assembly(Endpoint("Epb", "EpbUnknown"), Endpoint("Ssm", "EpbUnknown"))
    ]
    with pytest.raises(ValueError, match="EpbUnknown"):
        _subset_double(connectors=connectors)


def test_composition_mining_picks_the_one_composition_whose_short_name_prefixes_every_connector_ref():
    chassis = _chassis_collection(
        ["Chassis", "Epb", "Ssm", "Susp"], _EPB_REFS, atomic_names=["Esc"]
    )
    facts = source_facts._epb_connector_facts(chassis)
    assert [f.ref_name for f in facts] == _EPB_REFS
    assert source_facts._epb_composition(chassis, facts) == "Chassis"
    # One scan serves both the connector-name dictionary (every component
    # DEST, the atomic Esc included) and the composition candidates
    # (composition DESTs only, so Esc is not one).
    assert source_facts._collection_refs(chassis, source_facts._COMPONENT_TYPE_DESTS) == {
        "Chassis",
        "Epb",
        "Ssm",
        "Susp",
        "Esc",
    }
    assert source_facts._collection_refs(chassis, (source_facts.COMPOSITION_DEST,)) == {
        "Chassis",
        "Epb",
        "Ssm",
        "Susp",
    }
    assert source_facts._collection_refs(chassis, ("ATOMIC-SW-COMPONENT-TYPE",)) == {"Esc"}


def test_composition_mining_refuses_zero_prefixing_compositions_naming_the_count():
    chassis = _chassis_collection(["Epb", "Ssm", "Susp"], _EPB_REFS)
    facts = source_facts._epb_connector_facts(chassis)
    assert len(facts) == 2
    with pytest.raises(ValueError, match=r"\b0\b"):
        source_facts._epb_composition(chassis, facts)

    # A composition that prefixes some refs but not every one does not count.
    split = _chassis_collection(
        ["Chassis", "Brake", "Epb", "Ssm", "Susp"],
        ["Chassis/EpbActrModOfEpbToEpbActrModOfSsm", "Brake/EpbActrTqOfSuspToEpbActrTqOfEpb"],
    )
    with pytest.raises(ValueError, match=r"\b0\b"):
        source_facts._epb_composition(split, source_facts._epb_connector_facts(split))


def test_composition_mining_refuses_several_prefixing_compositions_naming_the_count():
    nested = _chassis_collection(
        ["Chassis", "Chassis/Sub", "Epb", "Ssm", "Susp"],
        ["Chassis/Sub/EpbActrModOfEpbToEpbActrModOfSsm"],
    )
    facts = source_facts._epb_connector_facts(nested)
    assert len(facts) == 1
    with pytest.raises(ValueError, match=r"\b2\b"):
        source_facts._epb_composition(nested, facts)


def test_composition_mining_refuses_an_empty_connector_set():
    chassis = _chassis_collection(["Chassis"], [])
    with pytest.raises(ValueError):
        source_facts._epb_composition(chassis, [])
