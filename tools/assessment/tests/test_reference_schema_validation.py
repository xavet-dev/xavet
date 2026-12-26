"""The verdict on this project's own reference ARXML files.

The run these assertions describe cannot happen here. It needs the licensed AUTOSAR R22-11 schema
on the operator's machine, which is never committed and is not present in CI -- so what is pinned
is the **record** that run produced, `reference/epb/arch/arxml-schema-validation.record.yaml`, and
nothing in this module imports `xmlschema` or reads an `.xsd`. That is the same trade
`reference/epb/PROVENANCE.md` already makes for the upstream release package: the licensed bytes
stay out, the digest goes in.

The verdict is that **both** reference documents are valid against AUTOSAR R22-11. That was not
always so: the M3B-1a run of 2026-08-14 recorded both `invalid` (39 violations on the derived
subset, 4 on the authored file), which confirmed a finding of the July review. The remediation
repaired the extractor and the authored file, regenerated the subset from the upstream archive and
re-ran the same command against the same closure; this module pins the remediated state. The
pre-remediation violation tables live in `PROVENANCE.md`'s "Official-schema validation" section,
written in the past tense, and in this file's git history.

Three families of assertion, and the third is the one that earns the module's keep:

* **The record is a record.** It exists, it validates against task 5's *aggregate* schema, and its
  two documents sit under **one shared** `schema` block -- a record is the result of a single run
  against a single schema, and documents that disagreed about which schema judged them would make
  the aggregate meaningless.
* **The record still describes these bytes.** Each recorded `document_digest` equals the current
  file's hash. This is what makes task 8's CI check meaningful: without it, a record could go on
  asserting a verdict about a file that has since changed.
* **The valid state is pinned.** Both outcomes are `valid` and both violation lists are empty --
  asserted as an empty *list*, not merely as an outcome, so a record whose outcome and violations
  disagreed would be caught here as well as by `read_record`. A change to either reference turns
  the digest tests red and forces the verdict to be re-established rather than silently inherited.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

from tools.assessment.arxml import loading, record, schema_validation
from tools.assessment.tests._arxml_doubles import BlockXmlschema as _BlockXmlschema
from tools.assessment.tests._arxml_doubles import schema_validator as _schema_validator
from tools.harness.tests._built_files import document_parameters, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
RECORD_SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / "arxml-schema-validation-record.schema.json"

#: The reference the verdict is about, and the prose that describes it beside the record.
REFERENCE_DIR = REPO_ROOT / "reference" / "epb"
PROVENANCE_PATH = REFERENCE_DIR / "PROVENANCE.md"

#: The documents that tell a reader where to get the schema. The guide states the digests.
README_PATH = REPO_ROOT / "README.md"
GUIDE_PATH = REPO_ROOT / "docs" / "user-guide.md"
OFFICIAL_ARCHIVE = (
    "<https://www.autosar.org/fileadmin/standards/R22-11/FO/AUTOSAR_MMOD_XMLSchema.zip>"
)

#: The committed verdict, beside the reference it describes -- the same place `PROVENANCE.md`,
#: `COVERAGE.md` and the remediation specs already put provenance about this reference. The file
#: name comes from `record.py` rather than being spelled here: this module and the CI currency
#: guard both locate the same artifact, and two spellings of one path is how they stop doing so.
RECORD_PATH = REFERENCE_DIR / "arch" / record.RECORD_FILE_NAME

#: The two documents the run covered, as the record keys them: repo-relative, POSIX-separated.
EXTRACTED_KEY = "reference/epb/arch/Epb_ConfigI.arxml"
AUTHORED_KEY = "reference/epb/arch/Epb_ConfigI_authored.arxml"

#: What the operator declared for the run. Pinned because `valid`/`invalid` means *against the
#: release the operator named* and nothing stronger, so a record that lost its attribution would be
#: an unattributed verdict wearing an attributed one's shape.
DECLARED_RELEASE = "AUTOSAR R22-11"
DECLARED_ENTRY = "AUTOSAR_00051.xsd"

#: The closure the entry actually reached: the entry and the W3C `xml.xsd` it imports, and nothing
#: else. `autosar.soc` ships in the same package but is an OASIS catalog that nothing imports, so it
#: is not a closure member -- a digest of it would describe the directory rather than the schema.
EXPECTED_CLOSURE = {
    "AUTOSAR_00051.xsd": "3317a4cf161869c000be489e30746ecab368ef8793adfe0e2af33723a0f5351b",
    "xml.xsd": "70a3c67959f9ad2333016328716101bf8b476e682f29830cc9ee8da63dca7cc2",
}

#: Both documents were re-validated together by the remediation of 2026-08-23 and came back with
#: no violation at all. The tables that once pinned 4 + 39 `(path, kind)` entries are gone because
#: the record carries none; the pre-remediation state is `PROVENANCE.md`'s "What ... was faulted
#: on" sections (past tense) and this file's history before that date.
EXPECTED_VIOLATIONS: list = []


@pytest.fixture(scope="module")
def reference_record():
    """The committed record, read through `record.read_record` -- which validates it on the way in.

    Reading through the project's own reader rather than `yaml.safe_load` on purpose: the reader is
    what a consumer would use, so a record this suite accepted but `read_record` rejected would be a
    green test for an unusable artifact.
    """
    return record.read_record(RECORD_PATH)


@pytest.fixture(scope="module")
def record_validator():
    """Task 5's aggregate schema, resolved offline through the project's own registry."""
    return _schema_validator(RECORD_SCHEMA_PATH)


# --------------------------------------------------------------------------
# The record is a record.
# --------------------------------------------------------------------------


def test_the_reference_validation_record_is_committed():
    """The verdict exists at all. Task 8's CI guard has nothing to compare against without it."""
    assert RECORD_PATH.is_file(), (
        f"missing {RECORD_PATH.relative_to(REPO_ROOT)}: the reference carries no schema verdict. "
        "Re-run `xavet arxml validate` against the operator's licensed schema."
    )


def test_the_record_validates_against_the_aggregate_schema(reference_record, record_validator):
    errors = sorted(record_validator.iter_errors(reference_record), key=lambda e: list(e.path))
    assert not errors, [f"{list(error.path)}: {error.message}" for error in errors]


def test_both_reference_documents_are_covered_by_one_shared_schema_block(reference_record):
    """One run, one schema, both documents -- the aggregate's whole reason for being keyed."""
    assert set(reference_record["documents"]) == {EXTRACTED_KEY, AUTHORED_KEY}
    schema = reference_record["schema"]
    assert schema is not None, "a schema resolved, so the record must carry its declaration"
    assert schema["entry"] == DECLARED_ENTRY
    assert schema["release"] == DECLARED_RELEASE
    assert schema["source_label"].startswith("operator-local copy, not redistributed")
    assert schema["closure_digests"] == EXPECTED_CLOSURE
    for key, document in reference_record["documents"].items():
        assert "schema" not in document, (
            f"{key} carries its own schema block; a record covers one run against one schema"
        )


def test_the_record_names_the_validator_that_reached_the_verdict(reference_record):
    """A verdict is reproducible from its inputs *and* its instrument, so the record names both.

    The schema block pins what the documents were read against; this pins what read them. It is not
    decoration: the `xsd` extra accepts `xmlschema>=3.3,<5`, and below that floor the very same
    closure and the very same bytes answered `blocked` for every document rather than `invalid` for
    two -- so a record carrying digests alone could not reproduce its own verdict, and the CI
    staleness guard could not tell a verdict that changed under a different validator from one whose
    input bytes changed.

    The version is asserted only to be at or above the declared floor rather than pinned to a
    literal: re-validating on a newer library is a legitimate act that rewrites this field, and a
    test that turned that into a red build would be pinning the operator's machine. What must never
    happen is the field going missing or naming a library below the floor.
    """
    validator = reference_record["validator"]
    assert validator is not None, (
        "the reference verdict is `valid`, so a validator produced it and the record must name it"
    )
    assert validator["name"] == "xmlschema"

    version = tuple(int(part) for part in re.findall(r"\d+", validator["version"])[:2])
    assert version >= schema_validation.MINIMUM_XMLSCHEMA_VERSION, (
        f"the record names {validator['version']}, below the floor "
        f"{schema_validation.MINIMUM_XMLSCHEMA_VERSION}, on which every document came back blocked"
    )


def test_the_prose_names_the_same_validator_as_the_record(reference_record):
    """`PROVENANCE.md` states the verdict in prose, and the two must not drift apart.

    The same reasoning as the digest-quoting test below: a human reads the prose and a machine reads
    the record, and a reader who believed the prose would be reading about a run that did not happen.
    """
    prose = (REFERENCE_DIR / "PROVENANCE.md").read_text(encoding="utf-8")
    validator = reference_record["validator"]
    assert f"`{validator['name']}` {validator['version']}" in prose


def test_the_record_is_dated_by_day_and_names_no_machine(reference_record):
    """A day, not a wall clock: no time, no timezone, no host, nothing of the operator's machine."""
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", reference_record["validated_at"])


# --------------------------------------------------------------------------
# The record still describes these bytes.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("key", document_parameters([EXTRACTED_KEY, AUTHORED_KEY]))
def test_the_recorded_digest_is_the_current_file_hash(reference_record, key):
    """Without this, the record could go on asserting a verdict about bytes that have changed.

    This is the predicate task 8 puts in CI; it needs neither the schema nor the validator, which is
    exactly why it can run where the verdict itself cannot be reproduced.
    """
    recorded = reference_record["documents"][key]["document_digest"]
    assert recorded == loading.document_digest(REPO_ROOT / key), (
        f"{key} has changed since it was validated. Re-run `xavet arxml validate` against the "
        "operator's licensed schema and commit the new record; the recorded verdict does not "
        "describe the current file."
    )


# --------------------------------------------------------------------------
# The valid state, pinned so it cannot change quietly.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("key", [EXTRACTED_KEY, AUTHORED_KEY])
def test_both_reference_documents_are_recorded_valid(reference_record, key):
    """The verdict itself. `reason` is null because `valid` is an answer, not a block."""
    document = reference_record["documents"][key]
    assert document["outcome"] == schema_validation.OUTCOME_VALID
    assert document["reason"] is None


@pytest.mark.parametrize("key", [EXTRACTED_KEY, AUTHORED_KEY])
def test_both_reference_documents_carry_no_violation(reference_record, key):
    """`violations` is an empty list for both -- a list, present, and empty.

    The July finding was discharged by the M3B-1a run that recorded 4 and 39 violations; the
    remediation plan repaired every one of them at its source (the extractor, or the authored file
    by hand) and regenerated the derived subset. A remediation that "fixed" the record rather than
    the files would fail the digest tests above instead.
    """
    violations = reference_record["documents"][key]["violations"]
    assert isinstance(violations, list)
    assert violations == EXPECTED_VIOLATIONS


def test_the_prose_beside_the_record_quotes_the_same_digest(reference_record):
    """`PROVENANCE.md` states the authored file's SHA-256 in prose, and prose does not update itself.

    Only the record's copy is guarded by the currency check, so a re-validation that rewrote the
    record would leave the paragraph beside it asserting a hash of bytes that no longer exist --
    a provenance document quietly disagreeing with the artifact it documents.
    """
    recorded = reference_record["documents"][AUTHORED_KEY]["document_digest"]

    provenance = PROVENANCE_PATH.read_text(encoding="utf-8")

    assert recorded in provenance, (
        f"{PROVENANCE_PATH.name} does not quote the digest the record pins for "
        f"{AUTHORED_KEY}. Update the prose beside the record it describes."
    )
    # Non-vacuous: the file really was read, and it really is about this reference.
    assert "Epb_ConfigI_authored.arxml" in provenance


def test_the_guide_states_the_digests_of_the_record(reference_record):
    """A reader compares a download with the guide, so its table is the closure of the record: the same
    files, the same digests and no other line."""
    guide = GUIDE_PATH.read_text(encoding="utf-8")
    table = re.findall(r"(?m)^\| `([^`]+)` \| `([0-9a-f]{64})` \|$", guide)

    assert len(re.findall(r"\b[0-9a-f]{64}\b", guide)) == len(table)
    assert sorted(table) == sorted(reference_record["schema"]["closure_digests"].items())


@pytest.mark.parametrize("path", [README_PATH, GUIDE_PATH], ids=lambda path: path.name)
def test_the_documents_name_the_official_archive_and_its_files(reference_record, path):
    document = path.read_text(encoding="utf-8")

    assert OFFICIAL_ARCHIVE in document
    for name in reference_record["schema"]["closure_digests"]:
        assert f"`{name}`" in document


@needs_derived_subset
def test_the_committed_verdict_is_readable_without_schema_or_validator(monkeypatch):
    """The record is evidence, and evidence must be re-checkable where it cannot be reproduced.

    CI has neither the licensed schema nor the optional extra, so reading this record back and
    re-hashing the files it describes has to work with both absent -- which is what makes task 8's
    guard possible at all.
    """
    monkeypatch.setattr(sys, "meta_path", [_BlockXmlschema(), *sys.meta_path])
    for name in [
        name
        for name in sys.modules
        if name == "tools.assessment.arxml" or name.startswith("tools.assessment.arxml.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delitem(sys.modules, "xmlschema", raising=False)

    reader = importlib.import_module("tools.assessment.arxml.record")
    hasher = importlib.import_module("tools.assessment.arxml.loading")
    reread = reader.read_record(RECORD_PATH)

    assert "xmlschema" not in sys.modules
    for key, document in reread["documents"].items():
        assert document["document_digest"] == hasher.document_digest(REPO_ROOT / key)
