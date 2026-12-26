"""The validation record -- aggregate schema, writing and reading.

Five families of assertion, each existing because the obvious implementation of its subject is
wrong in a way a green suite would not show.

* **The aggregate is a different object from a single outcome.** Task 4's
  `arxml-schema-validation` describes *one document's* verdict; a record covers several documents
  validated in one run against one schema. The first test below asserts that a record **fails**
  against the single-document schema, so the two can never be confused again -- which is the whole
  reason they are two documents rather than one with optional halves.
* **The invariants live in the schema, in both directions.** `schema: null` if and only if every
  document is `blocked` for `schema-unavailable`; `reason` is non-null exactly when the outcome is
  `blocked`. Each has a `valid/` fixture showing the shape it permits and an `invalid/` fixture for
  each direction it forbids, pinned to the keyword that must report it rather than merely asserted
  to fail somewhere.
* **What is *not* asserted matters as much.** There is deliberately no "unsorted documents" and no
  "duplicate path" negative fixture. The first would be schema-**valid** -- JSON Schema cannot
  express lexicographic order at all -- so a test asserting it would be asserting something the
  schema never claimed; the second is unrepresentable once `documents` is keyed by path. Both were
  reachable only under the array shape this record deliberately does not use. Byte-stability is a
  **writer** property, so it is tested procedurally instead: the record read back with its keys in
  arbitrary order re-renders to the canonical bytes.
* **A record travels, so nothing of the operator's machine may be in it.** An absolute document key,
  a `..` segment, a wall-clock timestamp and a `message` field are each refused -- by the schema
  where it can be, and by `record.py` at every boundary that builds or reads one.
* **The record is the CI guard's raw material.** Task 8 compares a file's current hash against the
  digest recorded here, so a blocked document still carries its digest and the round trip through
  `write_record`/`read_record` has to be exact.

Everything here runs with **no schema and no validator installed**, which is exactly how CI runs:
the runs it records are driven through the same injected validator seam task 4 introduced.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from tools.assessment.arxml import loading, record, schema_source, schema_validation
from tools.assessment.tests import _arxml_doubles, _wheel_inventory

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
RECORD_SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / "arxml-schema-validation-record.schema.json"
DOCUMENT_SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / "arxml-schema-validation.schema.json"
FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml-record"
VALID_FIXTURE_DIR = FIXTURE_DIR / "valid"
INVALID_FIXTURE_DIR = FIXTURE_DIR / "invalid"
SCHEMA_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "schema"
HOSTILE_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "hostile"

#: Every `invalid/` fixture with **every** error it is supposed to provoke, and no other: the JSON
#: Schema keyword, the instance location it points at, and the last four steps of the *schema*
#: location that reported it. Same shape as task 4's table and for the same reasons, both of which
#: are ones a weaker table hides:
#:
#: * A keyword and a message substring do not identify a *rule*. `_arxml_doubles.all_errors`
#:   flattens `oneOf`
#:   context, so the null branch of every `nullable_*` reference contributes a free `type` error at
#:   the same instance location -- and an expectation of `("type", ".reason")` is then satisfied by
#:   the real defect, by an unrecognised value, and by an integer alike. Deleting the `else` half of
#:   the `reason` biconditional would leave such a table green. The schema location is what says
#:   which branch of which invariant actually fired.
#: * Pinning the *set* is what notices a fixture that becomes invalid for a **second**, accidental
#:   reason later -- a stray key, a mistyped digest -- which an "at least one error matches"
#:   assertion cannot see at all.
#:
#: Branch indices under a `oneOf`/`anyOf` are collapsed to `*` by
#: :func:`_arxml_doubles.error_signature` -- the reading this table and task 4's share: which of
#: the nine `const`s of a closed vocabulary rejected a value is noise, while `allOf[0]` versus
#: `allOf[2]` is a different invariant and is kept.
INVALID_FIXTURE_ERRORS = {
    "no-validator-beside-a-verdict": {
        (
            "const",
            "$.documents['documents/architecture.arxml'].outcome",
            ("additionalProperties", "properties", "outcome", "const"),
        ),
    },
    "absolute-document-key": {
        ("pattern", "$.documents", ("properties", "documents", "propertyNames", "pattern")),
    },
    "backslash-in-a-document-key": {
        ("pattern", "$.documents", ("properties", "documents", "propertyNames", "pattern")),
    },
    "blocked-document-without-a-reason": {
        (
            "enum",
            "$.documents['documents/architecture.arxml'].reason",
            ("then", "properties", "reason", "enum"),
        ),
        (
            "type",
            "$.documents['documents/architecture.arxml'].reason",
            ("then", "properties", "reason", "type"),
        ),
    },
    "document-digest-not-a-sha256": {
        (
            "oneOf",
            "$.documents['documents/architecture.arxml'].document_digest",
            ("additionalProperties", "properties", "document_digest", "oneOf"),
        ),
        (
            "pattern",
            "$.documents['documents/architecture.arxml'].document_digest",
            ("document_digest", "oneOf", "*", "pattern"),
        ),
        (
            "type",
            "$.documents['documents/architecture.arxml'].document_digest",
            ("document_digest", "oneOf", "*", "type"),
        ),
    },
    "document-missing-its-violations-key": {
        (
            "required",
            "$.documents['documents/architecture.arxml']",
            ("properties", "documents", "additionalProperties", "required"),
        ),
    },
    "invalid-outcome-carrying-no-violations": {
        (
            "minItems",
            "$.documents['documents/architecture.arxml'].violations",
            ("then", "properties", "violations", "minItems"),
        ),
    },
    "no-document-at-all": {
        ("minProperties", "$.documents", ("properties", "documents", "minProperties")),
    },
    "null-digest-beside-a-verdict": {
        (
            "const",
            "$.documents['documents/architecture.arxml'].outcome",
            ("then", "properties", "outcome", "const"),
        ),
    },
    "line-break-in-a-document-key": {
        ("pattern", "$.documents", ("properties", "documents", "propertyNames", "pattern")),
    },
    "parent-segment-in-a-document-key": {
        ("pattern", "$.documents", ("properties", "documents", "propertyNames", "pattern")),
    },
    "per-document-schema-block": {
        (
            "unevaluatedProperties",
            "$.documents['documents/architecture.arxml']",
            ("properties", "documents", "additionalProperties", "unevaluatedProperties"),
        ),
    },
    "reason-set-on-a-valid-document": {
        (
            "type",
            "$.documents['documents/architecture.arxml'].reason",
            ("else", "properties", "reason", "type"),
        ),
    },
    "record-missing-validated-at": {
        ("required", "$", ("required",)),
    },
    "repeated-separator-in-a-document-key": {
        ("pattern", "$.documents", ("properties", "documents", "propertyNames", "pattern")),
    },
    "resolved-schema-beside-a-blanket-schema-unavailable": {
        (
            "not",
            "$.documents['documents/architecture.arxml'].reason",
            ("additionalProperties", "properties", "reason", "not"),
        ),
    },
    "schema-missing-release": {
        ("oneOf", "$.schema", ("properties", "schema", "oneOf")),
        ("required", "$.schema", ("schema", "oneOf", "*", "required")),
        ("type", "$.schema", ("schema", "oneOf", "*", "type")),
    },
    "schema-null-beside-a-valid-document": {
        (
            "const",
            "$.documents['documents/architecture.arxml'].outcome",
            ("additionalProperties", "properties", "outcome", "const"),
        ),
        (
            "const",
            "$.documents['documents/architecture.arxml'].reason",
            ("additionalProperties", "properties", "reason", "const"),
        ),
    },
    "timestamp-validated-at": {
        ("pattern", "$.validated_at", ("properties", "validated_at", "pattern")),
    },
    "unknown-record-schema-version": {
        ("const", "$.schema_version", ("properties", "schema_version", "const")),
    },
    "valid-outcome-carrying-violations": {
        (
            "maxItems",
            "$.documents['documents/architecture.arxml'].violations",
            ("else", "properties", "violations", "maxItems"),
        ),
    },
    "violation-carrying-a-message": {
        (
            "unevaluatedProperties",
            "$.documents['documents/behavior.arxml'].violations[0]",
            ("properties", "violations", "items", "unevaluatedProperties"),
        ),
    },
}


# --------------------------------------------------------------------------
# Fakes and helpers. The validator is an injected seam precisely so these tests need neither the
# licensed schema nor the optional extra -- the two things CI does not have.
# --------------------------------------------------------------------------


def _run(paths, *, schema_dir=None, entry=None, factory=None):
    return schema_validation.validate_documents(
        paths,
        schema_dir=schema_dir,
        entry=entry,
        environ={},
        validator_factory=factory or _arxml_doubles.fake_factory(_arxml_doubles.no_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
        **_arxml_doubles.DECLARED,
    )


def _resolved_run(paths, *, factory=None):
    return _run(
        paths, schema_dir=SCHEMA_FIXTURE_DIR / "self-contained", entry="root.xsd", factory=factory
    )


def _load_fixture(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def record_validator():
    """The committed aggregate schema, validated through the package's own offline registry."""
    return _arxml_doubles.schema_validator(RECORD_SCHEMA_PATH)


@pytest.fixture(scope="module")
def document_validator():
    """Task 4's single-document schema -- here only to prove it cannot validate an aggregate."""
    return _arxml_doubles.schema_validator(DOCUMENT_SCHEMA_PATH)


# --------------------------------------------------------------------------
# The committed schema, its fixtures, and its distinctness from task 4's.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", sorted(VALID_FIXTURE_DIR.glob("*.yaml")), ids=lambda path: path.stem
)
def test_the_aggregate_fails_against_the_single_document_schema(path, document_validator):
    """The reason the two are separate documents, asserted so that it cannot pass by accident.

    A bare `assert errors` is satisfied by four plain `required` failures -- which *any* object at
    all produces against that schema, including an empty one -- so what is pinned instead is the
    discriminating error: the single-document schema closes over its own properties, so an aggregate
    is rejected at the root for carrying keys that schema has never heard of. Every valid record is
    driven, not one, because a record shape that happened to lack a distinguishing key would
    otherwise slip through.
    """
    aggregate = _load_fixture(path)

    errors = _arxml_doubles.all_errors(document_validator, aggregate)

    assert "unevaluatedProperties" in {error.validator for error in errors}, [
        (error.validator, error.json_path) for error in errors
    ]
    assert "$" in {error.json_path for error in errors}


def test_a_single_document_outcome_fails_against_the_aggregate_schema(record_validator):
    """The converse, which the claim above leans on and nothing tested: the two schemas reject each
    other's documents, so neither can be used for the other by mistake in either direction."""
    outcome = json.loads(
        (
            ASSESSMENT_DIR / "fixtures" / "arxml-validation" / "valid" / "valid-outcome.json"
        ).read_text(encoding="utf-8")
    )

    errors = _arxml_doubles.all_errors(record_validator, outcome)

    assert errors, "a single-document outcome must not validate against the aggregate schema"
    assert "required" in {error.validator for error in errors}


def test_every_arxml_schema_carries_at_least_one_valid_and_one_invalid_fixture():
    """Driven off the declared schema inventory rather than off this module's own two directories.

    `test_protocol_contract.py` makes the same claim for the protocol package; without an equivalent
    here, a third arxml schema added later could ship with no conformance fixtures at all and no
    test would notice, which is the failure this repository's fixture convention exists to prevent.
    """
    #: Which fixture directory each committed arxml schema is exercised by. Stated rather than
    #: derived because the two names do not follow one rule -- and a third schema arriving without
    #: an entry here fails this test, which is exactly the reminder it exists to give.
    fixture_directories = {
        "arxml-schema-validation.schema.json": "arxml-validation",
        "arxml-schema-validation-record.schema.json": "arxml-record",
        # M3B-1b task 1's pair. Their own conformance suite is `test_arxml_graph_schema.py`; the
        # entries are here because this assertion is stated over the *declared schema inventory*,
        # which is precisely what makes it notice a schema arriving with no fixtures at all.
        "normalized-architecture-graph.schema.json": "normalized-graph",
        "normalized-architecture-projection.schema.json": "normalized-projection",
        # M3B-2a task 1's identity map. Its own conformance suite is
        # `test_identity_map_schema.py`; the entry is here because the assertion below is stated
        # over the declared schema inventory and is asserted *equal* to it -- which is exactly what
        # makes it notice a schema arriving with no fixtures at all.
        "architecture-identity-map.schema.json": "identity-map",
        # M3B-2a task 6's comparison result -- the one artifact a comparison produces that crosses
        # a boundary. Its own conformance suite is `test_compare_oracle.py`, and the entry is here
        # for the same reason the one above it is: this assertion is stated over the declared schema
        # inventory and asserted *equal* to it.
        "architecture-comparison-result.schema.json": "comparison-result",
    }

    assert set(fixture_directories) == _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    for schema_name, directory_name in sorted(fixture_directories.items()):
        directory = ASSESSMENT_DIR / "fixtures" / directory_name
        assert list((directory / "valid").iterdir()), schema_name
        assert list((directory / "invalid").iterdir()), schema_name


@pytest.mark.parametrize(
    "path", sorted(VALID_FIXTURE_DIR.glob("*.yaml")), ids=lambda path: path.stem
)
def test_every_valid_fixture_validates_against_the_committed_schema(path, record_validator):
    errors = _arxml_doubles.all_errors(record_validator, _load_fixture(path))
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize(
    "path", sorted(INVALID_FIXTURE_DIR.glob("*.yaml")), ids=lambda path: path.stem
)
def test_every_invalid_fixture_fails_exactly_where_its_name_claims(path, record_validator):
    errors = _arxml_doubles.all_errors(record_validator, _load_fixture(path))
    assert errors, f"{path.name} is supposed to be rejected, and validated cleanly"
    signatures = {_arxml_doubles.error_signature(error) for error in errors}
    assert signatures == INVALID_FIXTURE_ERRORS[path.stem], (
        f"{path.name} does not fail exactly where its name claims: {sorted(signatures)}"
    )


def test_the_expectation_table_covers_every_invalid_fixture():
    on_disk = {path.stem for path in INVALID_FIXTURE_DIR.glob("*.yaml")}
    assert on_disk == set(INVALID_FIXTURE_ERRORS)


def test_the_documents_map_reports_no_error_about_a_key_that_is_perfectly_fine(record_validator):
    """The bogus-error guard, pinned where it was found.

    `documents` deliberately carries no `unevaluatedProperties`: `additionalProperties` already
    constrains every member, so the keyword can reject nothing -- but it *can* fire as
    annotation-dropping cascade noise, naming a legitimate document key as "unexpected". Since
    `validate_record` joins every issue into one message, that noise led the operator-facing text
    for `per-document-schema-block` with the opposite of the truth.
    """
    fixture = _load_fixture(INVALID_FIXTURE_DIR / "per-document-schema-block.yaml")

    errors = _arxml_doubles.all_errors(record_validator, fixture)

    assert [error.validator for error in errors] == ["unevaluatedProperties"]
    assert "'schema' was unexpected" in errors[0].message
    # And the joined message an operator actually reads leads with the real defect.
    with pytest.raises(record.RecordError) as caught:
        record.validate_record(fixture)
    assert "'documents/architecture.arxml' was unexpected" not in str(caught.value)


def test_no_unsorted_or_duplicate_path_negative_fixture_exists():
    """Deliberate absences, pinned so a later reader does not "fix" them. JSON Schema cannot express
    lexicographic order, so an "unsorted documents" fixture would be schema-*valid* and its test
    would assert something the schema never claimed; a duplicate key is unrepresentable once
    `documents` is keyed. Both were reachable only under the rejected array shape.
    """
    stems = {path.stem for path in INVALID_FIXTURE_DIR.glob("*.yaml")}

    assert not [stem for stem in stems if "unsorted" in stem or "duplicate" in stem]
    # And the reason the first would be pointless: an out-of-order record really does validate.
    unsorted = _load_fixture(VALID_FIXTURE_DIR / "several-documents.yaml")
    unsorted["documents"] = dict(reversed(list(unsorted["documents"].items())))
    record.validate_record(unsorted)


def test_the_schema_and_its_fixtures_are_declared_in_the_arxml_delta_sets():
    """Declared in the same commit that adds them, and declared in the *arxml* deltas rather than
    added to the assessment inventories six milestone acceptance suites assert counts against."""
    assert "arxml-schema-validation-record.schema.json" in _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    assert (
        "arxml-schema-validation-record.schema.json" not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    )
    assert "tools/assessment/arxml/record.py" in _wheel_inventory.EXPECTED_ARXML_MODULES
    assert "tools/assessment/arxml/record.py" in _wheel_inventory.REQUIRED_MODULES
    for path in sorted(FIXTURE_DIR.rglob("*.yaml")):
        relative = path.relative_to(ASSESSMENT_DIR).as_posix()
        assert relative in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        assert relative not in _wheel_inventory.EXPECTED_FIXTURE_FILES


# --------------------------------------------------------------------------
# Building a record from a run.
# --------------------------------------------------------------------------


def test_a_run_over_several_documents_yields_one_record_under_one_schema_block(tmp_path):
    first = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    second = _arxml_doubles.document(tmp_path, "documents/behavior.arxml")

    built = record.build_record(_resolved_run([first, second]), base_dir=tmp_path)

    assert set(built["documents"]) == {
        "documents/architecture.arxml",
        "documents/behavior.arxml",
    }
    assert built["schema"]["release"] == _arxml_doubles.DECLARED["release"]
    assert built["schema"]["closure_digests"]
    assert built["schema_version"] == record.RECORD_SCHEMA_VERSION
    record.validate_record(built)


def test_a_document_key_is_repository_relative_never_absolute(tmp_path):
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")

    built = record.build_record(_resolved_run([document]), base_dir=tmp_path)

    (key,) = built["documents"]
    assert key == "documents/architecture.arxml"
    assert not Path(key).is_absolute()
    assert ".." not in key


def test_a_document_outside_the_base_directory_has_no_representable_key(tmp_path):
    """A refusal rather than a fallback to an absolute path: the record is committed, and a key
    nobody else can resolve is worse than no record at all."""
    inside = tmp_path / "tree"
    inside.mkdir()
    outside = _arxml_doubles.document(tmp_path, "elsewhere/architecture.arxml")

    with pytest.raises(record.DocumentKeyError) as caught:
        record.build_record(_resolved_run([outside]), base_dir=inside)

    # The refusal names the file -- both halves, because an empty message would satisfy the second
    # assertion on its own and say nothing.
    assert "architecture.arxml" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_an_unnameable_document_is_the_one_refusal_a_caller_can_tell_apart(tmp_path):
    """`DocumentKeyError` is a subclass, not a sibling, and only this refusal raises it.

    Every existing handler of `RecordError` therefore still catches it, while the command surface
    can distinguish the one benign case -- a document with no key relative to the directory the
    keys are stated against, which matters only when something is being committed -- from every
    refusal that says the record itself is unusable. Matching on message text would be the
    alternative, and it would go stale the first time a sentence is reworded.
    """
    assert issubclass(record.DocumentKeyError, record.RecordError)

    inside = tmp_path / "tree"
    inside.mkdir()
    outside = _arxml_doubles.document(tmp_path, "elsewhere/architecture.arxml")

    with pytest.raises(record.DocumentKeyError):
        record.document_key(outside, inside)
    with pytest.raises(record.DocumentKeyError):
        record.document_key(inside, inside)

    # And a refusal about the record's *contents* is the plain class: a `validated_at` carrying a
    # time is nothing to do with naming a document.
    with pytest.raises(record.RecordError) as caught:
        record.build_record(
            _resolved_run([_arxml_doubles.document(inside, "architecture.arxml")]),
            base_dir=inside,
            validated_at=datetime(2026, 8, 11, 12, 0, 0),
        )
    assert not isinstance(caught.value, record.DocumentKeyError)


def test_two_documents_that_would_collide_on_one_key_are_refused(tmp_path):
    """One key, one outcome. Two paths that resolve to the same file can reach a run under
    different strings -- an absolute one and a relative one, or one through a symlinked directory --
    and a record that silently kept whichever arrived last would report a verdict that was never
    reached about the file it names."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    run = _resolved_run([document])
    (validation,) = run.documents.values()
    disagreeing = schema_validation.ValidationRun(
        schema=run.schema,
        reason=None,
        detail=None,
        validator=run.validator,
        documents={
            str(document): validation,
            # The same file, named relatively, with a different outcome.
            "documents/architecture.arxml": schema_validation.SchemaValidation(
                outcome="blocked",
                reason="document-unreadable",
                schema=run.schema,
                document_digest=validation.document_digest,
            ),
        },
    )

    with pytest.raises(record.RecordError) as caught:
        record.build_record(disagreeing, base_dir=tmp_path)

    assert "documents/architecture.arxml" in str(caught.value)


def test_a_relative_document_is_keyed_against_the_base_directory_not_the_process(
    tmp_path, monkeypatch
):
    """`base_dir` is what the keys are stated against, so it is what a relative path is resolved
    against too. Driven from a *different* working directory, because resolving against the process
    instead would key the document under a root nobody named -- and would pass unnoticed anywhere
    the two happen to be the same directory, which is every call the CLI makes."""
    _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert record.document_key("documents/architecture.arxml", tmp_path) == (
        "documents/architecture.arxml"
    )


def test_a_document_that_is_a_symlink_loop_is_refused_rather_than_raising(tmp_path):
    """The refusal `Path.resolve()` does not make on every Python version.

    Up to Python 3.12 it answers a symlink cycle with `RuntimeError("Symlink loop from '<absolute
    path>'")`, which once left `document_key` as a traceback embedding the operator's absolute path.
    From 3.13 on it returns the path, and a document nobody can open would get a key. A cycle in a
    delivered artifact tree is something the assessed party supplies, so this is reachable from
    untrusted input.
    """
    loop = tmp_path / "architecture.arxml"
    other = tmp_path / "other.arxml"
    loop.symlink_to(other)
    other.symlink_to(loop)

    with pytest.raises(record.DocumentKeyError) as caught:
        record.document_key(loop, tmp_path)

    assert "architecture.arxml" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_a_document_path_carrying_a_null_byte_is_refused_rather_than_raising(tmp_path):
    """The second non-`OSError` refusal, same guard and same reason.

    Unreachable through argv, which cannot carry a NUL -- reachable from any programmatic caller,
    and `ValueError('embedded null byte')` escaping here would be the same uncaught exception in
    place of a named refusal.
    """
    with pytest.raises(record.DocumentKeyError):
        record.document_key(str(tmp_path / "architect\x00ure.arxml"), tmp_path)


def test_a_key_naming_the_base_directory_itself_is_refused(tmp_path):
    """A record's document key names a file. The directory resolves relative to itself as `.`,
    which is representable as a path and meaningless as a document."""
    with pytest.raises(record.RecordError):
        record.document_key(tmp_path, tmp_path)


def test_the_record_names_the_validator_that_reached_the_verdict(tmp_path):
    """A record pins its inputs -- the document's bytes, every file of the closure -- so it claims
    to be reproducible. The instrument is the other half of that claim: the accepted `xmlschema`
    range spans four major versions, and below the declared floor the very same closure and bytes
    answered `blocked` for every document rather than a verdict for any."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    run = _resolved_run([document])

    built = record.build_record(run, base_dir=tmp_path)

    assert built["validator"] == {
        "name": run.validator.name,
        "version": run.validator.version,
    }
    # Emitted where the declared key order puts it, between what was validated against and when.
    assert list(built) == list(record.RECORD_KEY_ORDER)
    record.validate_record(built)


def test_a_run_where_nothing_resolved_still_produces_a_record(tmp_path):
    """The roadmap wants `blocked` recorded, not skipped: "we tried and could not" is exactly the
    evidence gate G4 acts on, and the assessor must know *which* document went unchecked."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")

    built = record.build_record(_run([document]), base_dir=tmp_path)

    assert built["schema"] is None
    # Nothing was ever built, so there is no instrument to name -- and the schema forbids a verdict
    # beside a null validator, which is what makes the pairing checkable rather than conventional.
    assert built["validator"] is None
    entry = built["documents"]["documents/architecture.arxml"]
    assert (entry["outcome"], entry["reason"]) == ("blocked", "schema-unavailable")
    assert entry["document_digest"] == loading.document_digest(document)
    record.validate_record(built)


def test_a_mixed_run_records_document_unreadable_per_document_under_a_shared_schema(tmp_path):
    good = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    hostile = tmp_path / "documents" / "hostile.arxml"
    hostile.write_bytes((HOSTILE_FIXTURE_DIR / "dtd-internal-subset.arxml").read_bytes())

    built = record.build_record(_resolved_run([good, hostile]), base_dir=tmp_path)

    assert built["schema"] is not None
    assert built["documents"]["documents/architecture.arxml"]["outcome"] == "valid"
    refused = built["documents"]["documents/hostile.arxml"]
    assert (refused["outcome"], refused["reason"]) == ("blocked", "document-unreadable")
    record.validate_record(built)


def test_a_document_validated_against_a_different_schema_cannot_enter_a_record(tmp_path):
    """One record, one run, one schema. A per-document schema block is unrepresentable in the
    committed shape, so a run whose documents disagree is refused where it is built."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    run = _resolved_run([document])
    other = schema_source.SchemaSource(
        entry="other.xsd", release="another release", source_label="s", closure_digests={}
    )
    mismatched = schema_validation.ValidationRun(
        schema=run.schema,
        reason=None,
        detail=None,
        validator=run.validator,
        documents={
            path: schema_validation.SchemaValidation(
                outcome="valid", reason=None, schema=other, document_digest="a" * 64
            )
            for path in run.documents
        },
    )

    with pytest.raises(record.RecordError):
        record.build_record(mismatched, base_dir=tmp_path)


def test_violations_reach_the_record_in_xavet_vocabulary_and_carry_no_message(tmp_path):
    sentinel = "LICENSED-SCHEMA-TEXT-3f9a2c"
    document = _arxml_doubles.document(tmp_path, "documents/behavior.arxml")

    def build_errors(root):
        return [
            _arxml_doubles.FakeError(
                f"element 'X' is not allowed, expected one of ({sentinel})", root
            )
        ]

    built = record.build_record(
        _resolved_run([document], factory=_arxml_doubles.fake_factory(build_errors)),
        base_dir=tmp_path,
    )
    entry = built["documents"]["documents/behavior.arxml"]

    assert entry["outcome"] == "invalid"
    (violation,) = entry["violations"]
    assert violation["kind"] in schema_validation.VIOLATION_KINDS
    assert set(violation) == {"path", "kind", "location"}
    assert sentinel not in record.render_record(built)


# --------------------------------------------------------------------------
# Writing: the same input must produce the same bytes.
# --------------------------------------------------------------------------


def _sample_record():
    return _load_fixture(VALID_FIXTURE_DIR / "several-documents.yaml")


def _reversed_maps(document):
    """`document` with every mapping's keys in the opposite order, arrays untouched.

    Membership in a keyed map is unordered, so this is the *same* record -- which is exactly why a
    writer, not the schema, is what has to make two identical records identical byte for byte.
    """
    if isinstance(document, dict):
        return {key: _reversed_maps(document[key]) for key in reversed(list(document))}
    if isinstance(document, list):
        return [_reversed_maps(item) for item in document]
    return document


def _reversed_violations(document):
    """`document` with every document's violations in the opposite order.

    Separate from :func:`_reversed_maps` because it is the opposite claim: an array *is* ordered
    data, so reversing one produces a **different** record, and the writer must preserve it rather
    than normalize it.
    """
    reversed_record = dict(document.items())
    reversed_record["documents"] = {
        key: {**outcome, "violations": list(reversed(outcome["violations"]))}
        for key, outcome in document["documents"].items()
    }
    return reversed_record


def test_two_runs_over_the_same_input_produce_identical_bytes(tmp_path):
    first = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    second = _arxml_doubles.document(tmp_path, "documents/behavior.arxml")
    day = date(2026, 8, 11)

    one = record.build_record(_resolved_run([first, second]), base_dir=tmp_path, validated_at=day)
    two = record.build_record(_resolved_run([second, first]), base_dir=tmp_path, validated_at=day)

    assert record.render_record(one) == record.render_record(two)


def test_documents_and_closure_digests_are_emitted_in_sorted_key_order():
    """Driven from a *reversed* input, so the assertion cannot pass by the fixture already being
    sorted. Read back through the YAML loader rather than by scanning indentation: a mapping's
    emitted order survives the round trip, and a text scan would be a second, weaker parser."""
    reversed_input = _reversed_maps(_sample_record())

    reloaded = yaml.safe_load(record.render_record(reversed_input))

    documents = list(reloaded["documents"])
    digests = list(reloaded["schema"]["closure_digests"])
    assert len(documents) > 1 and documents == sorted(documents)
    assert len(digests) > 1 and digests == sorted(digests)
    # The declared field order, for everything that is not a map keyed by data.
    assert list(reloaded) == list(record.RECORD_KEY_ORDER)
    assert list(reloaded["schema"]) == list(record.SCHEMA_KEY_ORDER)
    entry = reloaded["documents"]["documents/behavior.arxml"]
    assert list(entry) == list(record.DOCUMENT_KEY_ORDER)
    assert list(entry["violations"][0]) == list(record.VIOLATION_KEY_ORDER)
    assert list(entry["violations"][0]["location"]) == list(record.LOCATION_KEY_ORDER)


def test_violations_keep_the_order_they_arrive_in_rather_than_being_re_sorted():
    """The other half of the ordering rule, and the half a sorted fixture cannot state.

    `several-documents.yaml`'s two violations happen to be in path order already, so an assertion
    driven from it unchanged stays green even against a writer that sorts violations itself. Driven
    from an explicitly **reversed** list instead: an array is ordered data, `schema_validation`
    already emits violations sorted by `(path, kind, position)`, and re-sorting them here would be a
    second statement of that rule, free to drift from the one that matters.
    """
    reversed_input = _reversed_violations(_sample_record())
    behavior = reversed_input["documents"]["documents/behavior.arxml"]
    assert [violation["path"] for violation in behavior["violations"]] != sorted(
        violation["path"] for violation in behavior["violations"]
    ), "the fixture must arrive out of path order for this to assert anything"

    reloaded = yaml.safe_load(record.render_record(reversed_input))

    assert [
        violation["path"]
        for violation in reloaded["documents"]["documents/behavior.arxml"]["violations"]
    ] == [violation["path"] for violation in behavior["violations"]]


def test_a_rendered_record_ends_in_exactly_one_trailing_newline():
    rendered = record.render_record(_sample_record())

    assert rendered.endswith("\n")
    assert not rendered.endswith("\n\n")


def test_rewriting_a_record_read_in_arbitrary_order_produces_the_canonical_bytes(tmp_path):
    """The one invariant left outside the schema. Membership in a keyed map is unordered, so a
    record whose keys arrive in any order is the *same* record -- and the writer is what makes two
    identical records identical byte for byte.
    """
    canonical = record.render_record(_sample_record())
    shuffled = _reversed_maps(_sample_record())
    path = tmp_path / "shuffled.yaml"
    path.write_text(yaml.safe_dump(shuffled, sort_keys=False), encoding="utf-8")

    assert record.render_record(record.read_record(path)) == canonical


def test_writing_and_reading_round_trips_to_the_same_values(tmp_path):
    written = _sample_record()

    path = record.write_record(written, tmp_path / "nested" / record.RECORD_FILE_NAME)

    assert path.exists()
    assert record.read_record(path) == written


def test_a_record_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    """The write is atomic, and the failure leaves nothing behind.

    `workbench/storage.py` establishes same-directory temp file plus `os.replace` as this
    repository's write protocol, precisely because a half-written artifact is worse than none: a
    record is committed, and `read_record` refuses a truncated one -- which is a refusal nobody can
    act on if the truncation is what the operator now has instead of their previous record.
    """
    written = _sample_record()
    target = tmp_path / "record.yaml"
    record.write_record(written, target)
    original = target.read_bytes()

    real_replace = os.replace

    def failing_replace(source, destination):
        raise OSError(28, "No space left on device", str(destination))

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(record.RecordError) as caught:
        record.write_record(written, target)
    monkeypatch.setattr(os, "replace", real_replace)

    # The previous record survives untouched, and no partial file is left in its directory.
    assert target.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["record.yaml"]
    # And the refusal names the file's own name, never the absolute path the `OSError` carried.
    assert "record.yaml" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_an_unwritable_destination_is_a_record_error_naming_only_the_file(tmp_path):
    """The second half of `ISSUE_RECORD_UNWRITABLE`'s documented causes. A directory where the
    record's parent should be is an ordinary operator mistake, and it must not surface as a
    traceback or as the operator's filesystem printed back at them."""
    blocked = tmp_path / "occupied"
    blocked.mkdir()

    with pytest.raises(record.RecordError) as caught:
        record.write_record(_sample_record(), blocked)

    assert "occupied" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_a_record_written_from_a_run_reads_back_with_the_digest_ci_compares(tmp_path):
    """What makes task 8's CI guard possible: the digest survives the round trip unchanged, so a
    changed file can be caught by a check that has neither schema nor validator."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")
    built = record.build_record(_resolved_run([document]), base_dir=tmp_path)

    path = record.write_record(built, tmp_path / record.RECORD_FILE_NAME)

    read_back = record.read_record(path)
    assert read_back == built
    assert read_back["documents"]["documents/architecture.arxml"]["document_digest"] == (
        loading.document_digest(document)
    )


# --------------------------------------------------------------------------
# Reading: a record in a repository is not a record to be trusted.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", sorted(INVALID_FIXTURE_DIR.glob("*.yaml")), ids=lambda path: path.stem
)
def test_reading_refuses_every_record_the_schema_refuses(path):
    """`read_record` validates rather than trusting: a record is a file in a repository, so it can
    be hand-edited, badly merged or written by an older version of this code."""
    with pytest.raises(record.RecordError):
        record.read_record(path)


@pytest.mark.parametrize(
    "level,mutate",
    [
        ("record", lambda doc: doc.update({"message": "a note someone thought would help"})),
        (
            "schema block",
            lambda doc: doc["schema"].update({"message": "the schema said something"}),
        ),
        (
            "document",
            lambda doc: doc["documents"]["documents/behavior.arxml"].update({"message": "..."}),
        ),
        (
            "violation",
            lambda doc: doc["documents"]["documents/behavior.arxml"]["violations"][0].update(
                {"message": "element 'X' is not allowed, expected one of (A, B, C)"}
            ),
        ),
        (
            "location",
            lambda doc: doc["documents"]["documents/behavior.arxml"]["violations"][0][
                "location"
            ].update({"message": "at line 42, matching XsdGroup(...)"}),
        ),
    ],
)
def test_a_free_text_message_field_is_refused_wherever_it_is_added(level, mutate):
    """The no-leak rule surviving a future well-meaning edit: a validator reports a violation by
    quoting the schema, and that text is licensed content.

    All five levels a record nests to, not three. Two of them -- the schema block and the location
    -- are protected by `unevaluatedProperties` in the *single-document* schema's `$defs`, which the
    record references rather than restates; without a case here, deleting either would be caught by
    nothing. The keyword is asserted too, so a refusal that happened for some unrelated reason does
    not read as this rule holding.
    """
    mutated = _sample_record()
    mutate(mutated)

    with pytest.raises(record.RecordError) as caught:
        record.validate_record(mutated)

    assert "unevaluatedProperties" in str(caught.value) or "message" in str(caught.value), level


@pytest.mark.parametrize(
    "key",
    ["/documents/architecture.arxml", "../documents/architecture.arxml", "a/../../b.arxml"],
)
def test_a_document_key_that_is_absolute_or_climbs_out_is_refused(key):
    mutated = _sample_record()
    mutated["documents"] = {key: mutated["documents"]["documents/architecture.arxml"]}

    with pytest.raises(record.RecordError):
        record.validate_record(mutated)


#: One line break in each field a record anchors with a pattern, in both shapes that defeat those
#: anchors: *embedded*, which stops a `.` inside a lookahead so every clause after it sees nothing
#: (`relative_path`'s `..`, `//` and trailing-`/` rules), and *trailing*, which slips past `$` --
#: Python's `re`, the engine `jsonschema` uses, matches `$` before a final newline. Every one of
#: these was accepted by `validate_record` before the patterns said otherwise, including the
#: `..`-bearing document key that `test_reference_validation_currency` joins onto a base directory
#: and opens.
LINE_BREAK_MUTATIONS = {
    "embedded-in-a-document-key": lambda r: _rekey_document(r, "a\n/../../../../etc/passwd"),
    "trailing-in-a-document-key": lambda r: _rekey_document(r, "documents/architecture.arxml\n"),
    "embedded-in-a-closure-digest-key": lambda r: r["schema"]["closure_digests"].__setitem__(
        "a\n/../root.xsd", "b" * 64
    ),
    "trailing-in-a-closure-digest-key": lambda r: r["schema"]["closure_digests"].__setitem__(
        "root.xsd\n", "b" * 64
    ),
    "embedded-in-the-schema-entry": lambda r: r["schema"].__setitem__("entry", "a\n/../root.xsd"),
    "trailing-in-the-schema-entry": lambda r: r["schema"].__setitem__("entry", "root.xsd\n"),
    "trailing-in-a-document-digest": lambda r: r["documents"][
        "documents/architecture.arxml"
    ].__setitem__("document_digest", "a" * 64 + "\n"),
    "trailing-in-validated-at": lambda r: r.__setitem__("validated_at", "2026-08-11\n"),
    "embedded-in-a-violation-path": lambda r: _first_violation(r).__setitem__(
        "path", "/AUTOSAR[1]\n/AR-PACKAGES[1]"
    ),
}


def _rekey_document(mutated, key):
    mutated["documents"] = {key: mutated["documents"]["documents/architecture.arxml"]}


def _first_violation(mutated):
    document = mutated["documents"]["documents/behavior.arxml"]
    return document["violations"][0]


@pytest.mark.parametrize("case", sorted(LINE_BREAK_MUTATIONS), ids=sorted(LINE_BREAK_MUTATIONS))
def test_no_value_carrying_a_line_break_survives_the_reading_boundary(tmp_path, case):
    """`read_record` is the boundary for a file that "can be hand-edited, merged badly, or written
    by an older version of this code", and a value with a newline in it is exactly what a bad merge
    produces. Asserted through the file rather than the mapping alone, because a record that
    survives a YAML round trip is one that stays in the repository."""
    mutated = _sample_record()
    LINE_BREAK_MUTATIONS[case](mutated)

    with pytest.raises(record.RecordError):
        record.validate_record(mutated)

    written = tmp_path / "hand-edited.yaml"
    written.write_text(yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8")
    with pytest.raises(record.RecordError):
        record.read_record(written)


def test_an_unreadable_or_unparseable_record_is_a_record_error(tmp_path):
    with pytest.raises(record.RecordError):
        record.read_record(tmp_path / "not-there.yaml")

    broken = tmp_path / "broken.yaml"
    broken.write_text("documents: [unterminated\n", encoding="utf-8")
    with pytest.raises(record.RecordError):
        record.read_record(broken)

    scalar = tmp_path / "scalar.yaml"
    scalar.write_text("just a string\n", encoding="utf-8")
    with pytest.raises(record.RecordError):
        record.read_record(scalar)


# --------------------------------------------------------------------------
# `validated_at`: a date, and nothing finer.
# --------------------------------------------------------------------------


def test_validated_at_is_a_date_with_no_time_timezone_or_machine_identity(tmp_path):
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")

    built = record.build_record(
        _resolved_run([document]), base_dir=tmp_path, validated_at=date(2026, 8, 11)
    )

    assert built["validated_at"] == "2026-08-11"
    rendered = record.render_record(built)
    assert "T00:00" not in rendered and "+00:00" not in rendered and "Z'" not in rendered
    # Read back as a string, not as a YAML timestamp: YAML resolves an unquoted `2026-08-11` to a
    # `datetime.date`, so the value read out of the file would not be the value written into it.
    read_back = record.read_record(record.write_record(built, tmp_path / "written.yaml"))
    assert read_back["validated_at"] == "2026-08-11"
    assert isinstance(read_back["validated_at"], str)


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 8, 11, 12, 30),
        "2026-08-11T12:30:00",
        "2026-08-11 12:30:00+02:00",
        "20260811",
        "11.08.2026",
        "",
    ],
)
def test_anything_finer_or_looser_than_a_date_is_refused(tmp_path, value):
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")

    with pytest.raises(record.RecordError):
        record.build_record(_resolved_run([document]), base_dir=tmp_path, validated_at=value)


def test_an_omitted_date_defaults_to_today(tmp_path):
    """Asserted against the day on both sides of the call rather than against one reading of it: a
    single `date.today()` compared to another taken a moment later fails once a year at midnight,
    and a test that fails for the clock teaches its reader to ignore it."""
    document = _arxml_doubles.document(tmp_path, "documents/architecture.arxml")

    before = date.today().isoformat()
    built = record.build_record(_resolved_run([document]), base_dir=tmp_path)
    after = date.today().isoformat()

    assert built["validated_at"] in {before, after}
