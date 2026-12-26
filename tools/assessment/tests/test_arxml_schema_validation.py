"""Validation outcomes and XAVET-vocabulary findings.

Four families of assertion, each existing because the obvious implementation of its subject is
wrong in a way a green suite would not show.

* **Three-valued, and `blocked` is an answer.** `valid`, `invalid` and `blocked` are all *recorded*
  outcomes; nothing here raises for a configuration it cannot satisfy, because "we tried and could
  not" is the evidence gate `G4` acts on and a silent skip is what the roadmap forbids. All four
  blocked reasons are exercised, including the three run-scoped ones -- and CI has neither a schema
  nor the validator, so the paths that matter most are the ones it takes on every run.
* **Run-scoped and document-scoped are different scopes.** A run validates several documents against
  **one** schema. `schema-unavailable`, `validator-unavailable` and `schema-incomplete` describe the
  schema side and therefore reach every document; `document-unreadable` describes one document's
  bytes. The mixed run -- schema fine, one document validated, another refused by the loader -- is
  the case that distinguishes them, and without it a refused document would have no representable
  outcome at all.
* **The nullability invariants, in both directions.** `reason` is non-null exactly when the outcome
  is `blocked`; `schema` is `None` only for `schema-unavailable` and survives both other run-scoped
  blocks carrying whatever the directory yielded; a `valid` or `invalid` verdict always names a
  release, because `valid` means *valid against the release the operator declared* and an
  unattributed verdict must not be recordable as the attributed one.
* **The mapping is exercised against real phrasings.** The `reason` strings in
  :data:`KIND_EXPECTATIONS` were captured from `xmlschema` 4.2.0 driving this repository's own
  project-authored fixture schemas, not invented -- a classifier tested only against its author's
  imagination classifies nothing. `unclassified` is asserted too: a validator will eventually report
  something this mapping did not anticipate, and the honest answer then is a path and a location with
  no message.

The rest of the group has its own files:

- `test_arxml_schema_validation_messages.py`: what is read from the parent's content model instead
  of the message, and the rule that a validator's own words reach neither a finding nor the
  process's output;
- `test_arxml_schema_validation_real.py`: the optional extra, a real validator end to end, no
  network.

Everything except the end-to-end tests runs with **no schema and no validator installed**, which is
exactly how CI runs. Those need the optional `xsd` extra and skip without it; they use this
project's own tiny fixture schemas, never AUTOSAR's.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from tools.assessment.arxml import loading, schema_source, schema_validation
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._arxml_validation import (
    ASSESSMENT_DIR,
    SCHEMA_FIXTURE_DIR,
    _document,
    _run,
    _self_contained_run,
)

SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / "arxml-schema-validation.schema.json"
FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml-validation"
VALID_FIXTURE_DIR = FIXTURE_DIR / "valid"
INVALID_FIXTURE_DIR = FIXTURE_DIR / "invalid"
HOSTILE_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "hostile"

#: Every `invalid/` fixture with **every** error it is supposed to provoke, and no other: the JSON
#: Schema keyword, the instance location, and the last four steps of the *schema* location that
#: reported it. The reasoning is `test_arxml_record.py`'s table's, in full -- a keyword plus a
#: message substring names no rule, because `_arxml_doubles.all_errors` flattens `oneOf` context and
#: the null
#: branch of every `nullable_*` reference contributes a free `type` error at the same place; and
#: pinning the whole set is what notices a fixture that later becomes invalid for a *second*,
#: accidental reason. Branch indices under a `oneOf`/`anyOf` collapse to `*`.
INVALID_FIXTURE_ERRORS = {
    "null-path-on-an-element-violation": {
        ("const", "$.violations[0].kind", ("then", "properties", "kind", "const")),
    },
    "absolute-closure-digest-key": {
        ("oneOf", "$.schema", ("properties", "schema", "oneOf")),
        (
            "pattern",
            "$.schema.closure_digests",
            ("properties", "closure_digests", "propertyNames", "pattern"),
        ),
        ("type", "$.schema", ("schema", "oneOf", "*", "type")),
    },
    "blocked-outcome-without-a-reason": {
        ("enum", "$.reason", ("then", "properties", "reason", "enum")),
        ("type", "$.reason", ("then", "properties", "reason", "type")),
    },
    "document-digest-not-a-sha256": {
        ("oneOf", "$.document_digest", ("properties", "document_digest", "oneOf")),
        ("pattern", "$.document_digest", ("document_digest", "oneOf", "*", "pattern")),
        ("type", "$.document_digest", ("document_digest", "oneOf", "*", "type")),
    },
    "line-break-in-a-closure-digest-key": {
        ("oneOf", "$.schema", ("properties", "schema", "oneOf")),
        (
            "pattern",
            "$.schema.closure_digests",
            ("properties", "closure_digests", "propertyNames", "pattern"),
        ),
        ("type", "$.schema", ("schema", "oneOf", "*", "type")),
    },
    "resolved-schema-beside-a-schema-unavailable-reason": {
        ("type", "$.schema", ("then", "properties", "schema", "type")),
    },
    "schema-missing-release": {
        ("oneOf", "$.schema", ("properties", "schema", "oneOf")),
        ("required", "$.schema", ("schema", "oneOf", "*", "required")),
        ("type", "$.schema", ("schema", "oneOf", "*", "type")),
    },
    "schema-null-beside-a-valid-outcome": {
        ("const", "$.reason", ("then", "properties", "reason", "const")),
    },
    "unknown-violation-kind": {
        ("enum", "$.violations[0].kind", ("items", "properties", "kind", "enum")),
    },
    "valid-outcome-carrying-a-reason": {
        ("type", "$.reason", ("else", "properties", "reason", "type")),
    },
    "valid-outcome-carrying-violations": {
        ("maxItems", "$.violations", ("else", "properties", "violations", "maxItems")),
    },
    "valid-outcome-without-a-digest": {
        ("const", "$.outcome", ("then", "properties", "outcome", "const")),
    },
    "violation-carrying-a-message": {
        (
            "unevaluatedProperties",
            "$.violations[0]",
            ("properties", "violations", "items", "unevaluatedProperties"),
        ),
    },
}

#: Real `xmlschema` 4.2.0 `reason` strings, captured by driving that library against this
#: repository's own fixture schemas, mapped onto the kind each must become. The last two are
#: deliberately not from the library: no validator ever reports `document-not-well-formed` through
#: this module's own flow, because the hardened loader parses first -- and since the fourth review
#: round that refusal is a *verdict* carrying exactly this kind rather than a block, so the mapping
#: keeps the phrasing for a validator that produced it some other way. The final entry is the one no
#: mapping anticipates.
#:
#: Three entries are deliberate `unclassified`s that a phrasing *is* recognised for. A duplicate
#: identity-constraint value is not an unresolved reference and none of the other eight kinds
#: describes it either. And the two "unexpected child" phrasings are the pair the *text* cannot
#: separate: `xmlschema` appends `Tag 'X' expected.` according to whether the content model still
#: had a determinate next expectation, which cuts across the out-of-order/forbidden distinction
#: rather than along it -- a genuinely misplaced child gets each phrasing in different documents,
#: and so does a genuinely forbidden one. That pair is answered from the parent's content model by
#: `classify_children_violation` instead; on the *text* alone the honest answer is `unclassified`.
#: Naming either as a kind would be a mistranslation dressed as a classification.
KIND_EXPECTATIONS = (
    (
        "The content of element 'CONFIGURATION' is not complete. Tag 'ITEM' expected.",
        "required-element-missing",
    ),
    (
        "Unexpected child with tag 'SECOND' at position 1. Tag 'FIRST' expected.",
        "unclassified",
    ),
    ("Unexpected child with tag 'OTHER' at position 2.", "unclassified"),
    ("'NOPE' is not an element of the schema", "element-not-permitted-here"),
    ("missing required attribute 'uuid'", "required-attribute-missing"),
    ("'extra' attribute not allowed for element", "attribute-not-permitted"),
    ("value ('zz',) not found for XsdKey(name='firstKey')", "unresolved-reference"),
    (
        "duplicated value ('Alpha',) for {'name': 'itemKey'} identity constraint",
        "unclassified",
    ),
    (
        "value doesn't match any pattern of ['[A-Za-z][A-Za-z0-9_]*']",
        "value-not-permitted",
    ),
    ("the document is not well-formed XML", "document-not-well-formed"),
    ("a phrasing no version of any validator has ever produced", "unclassified"),
)


# --------------------------------------------------------------------------
# Fakes. The validator is an injected seam precisely so these tests need neither the licensed
# schema nor the optional extra -- the two things CI does not have. The doubles themselves live in
# `_arxml_doubles.py`, shared with the record and CLI suites.
# --------------------------------------------------------------------------


_unavailable_factory = _arxml_doubles.failing_factory(
    schema_validation.ValidatorUnavailable("the fake validator is deliberately absent")
)

_not_buildable_factory = _arxml_doubles.failing_factory(
    schema_validation.SchemaNotBuildable("the fake closure is deliberately unassemblable")
)


@pytest.fixture(scope="module")
def document_validator():
    """The committed single-document schema, validated through the package's own offline registry."""
    return _arxml_doubles.schema_validator(SCHEMA_PATH)


# --------------------------------------------------------------------------
# The committed schema and its conformance fixtures.
# --------------------------------------------------------------------------


def test_the_schema_carries_at_least_one_valid_and_one_invalid_fixture():
    """A schema that shipped unexercised is the failure mode this repository's fixture convention
    exists to prevent, so the count is asserted rather than assumed."""
    assert sorted(p.name for p in VALID_FIXTURE_DIR.glob("*.json"))
    assert sorted(p.name for p in INVALID_FIXTURE_DIR.glob("*.json"))


@pytest.mark.parametrize(
    "path", sorted(VALID_FIXTURE_DIR.glob("*.json")), ids=lambda path: path.stem
)
def test_every_valid_fixture_validates_against_the_committed_schema(path, document_validator):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    errors = _arxml_doubles.all_errors(document_validator, fixture)
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize(
    "path", sorted(INVALID_FIXTURE_DIR.glob("*.json")), ids=lambda path: path.stem
)
def test_every_invalid_fixture_fails_exactly_where_its_name_claims(path, document_validator):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    errors = _arxml_doubles.all_errors(document_validator, fixture)
    assert errors, f"{path.name} is supposed to be rejected, and validated cleanly"
    signatures = {_arxml_doubles.error_signature(error) for error in errors}
    assert signatures == INVALID_FIXTURE_ERRORS[path.stem], (
        f"{path.name} does not fail exactly where its name claims: {sorted(signatures)}"
    )


def test_the_expectation_table_covers_every_invalid_fixture():
    """Non-vacuity for the table above: a fixture added without an expectation would otherwise be
    silently unasserted, and the parametrization would raise a `KeyError` no reader could act on."""
    on_disk = {path.stem for path in INVALID_FIXTURE_DIR.glob("*.json")}
    assert on_disk == set(INVALID_FIXTURE_ERRORS)


def test_the_schema_and_its_fixtures_are_declared_in_the_arxml_delta_sets():
    """Declared in the same commit that adds them (the plan's "staged expectations, not deferred
    ones"), and declared in the *arxml* deltas rather than added to the assessment inventories that
    six milestone acceptance suites assert counts against."""
    assert "arxml-schema-validation.schema.json" in _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    assert "arxml-schema-validation.schema.json" not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    for path in sorted(FIXTURE_DIR.rglob("*.json")):
        relative = path.relative_to(ASSESSMENT_DIR).as_posix()
        assert relative in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        assert relative not in _wheel_inventory.EXPECTED_FIXTURE_FILES


#: A value carrying a line break, once for each field whose pattern anchors with `^`...`$`. Two
#: shapes per field, because they defeat the anchors differently: an *embedded* newline stops a `.`
#: in a lookahead (so `relative_path`'s `..`, `//` and trailing-`/` clauses never see the rest of
#: the value), and a *trailing* one exploits `$` matching before a final newline (so the value is
#: accepted whole, in a non-canonical spelling nothing else in this project would ever emit).
LINE_BREAK_VALUES = (
    ("embedded", "a\n/../../../../etc/passwd"),
    ("trailing", "documents/architecture.arxml\n"),
    ("embedded-empty-segment", "a\n//b"),
    ("carriage-return", "documents/architecture.arxml\r"),
)


@pytest.mark.parametrize("label,value", LINE_BREAK_VALUES, ids=[v[0] for v in LINE_BREAK_VALUES])
def test_no_relative_path_carrying_a_line_break_is_accepted(label, value, document_validator):
    """`read_record` is this milestone's trust boundary for a hand-edited artifact, and
    `relative_path` is what it rests on: it claims no `..` segment, no empty segment and no absolute
    path. Python's `re` -- the engine `jsonschema` uses -- makes each of those claims false for a
    value with a newline in it unless the pattern says otherwise."""
    entry = json.loads((VALID_FIXTURE_DIR / "valid-outcome.json").read_text(encoding="utf-8"))
    entry["schema"]["entry"] = value
    entry["schema"]["closure_digests"] = {value: "a" * 64}

    errors = _arxml_doubles.all_errors(document_validator, entry)

    assert {error.json_path for error in errors} >= {"$.schema.entry", "$.schema.closure_digests"}


@pytest.mark.parametrize(
    "suffix", ["\n", "\r", "\n/OTHER[1]"], ids=["trailing-lf", "trailing-cr", "embedded-lf"]
)
def test_no_digest_or_violation_path_carrying_a_line_break_is_accepted(suffix, document_validator):
    """The same hole in the two remaining patterns here. A digest with a newline glued to it is not
    the digest it claims to be -- CI compares it against a file -- and a violation address that is
    not one address is not an address."""
    outcome = json.loads((VALID_FIXTURE_DIR / "invalid-outcome.json").read_text(encoding="utf-8"))
    outcome["document_digest"] = "a" * 64 + suffix
    outcome["violations"][0]["path"] = outcome["violations"][0]["path"] + suffix

    errors = _arxml_doubles.all_errors(document_validator, outcome)

    assert {error.json_path for error in errors} >= {
        "$.document_digest",
        "$.violations[0].path",
    }


# --------------------------------------------------------------------------
# The four blocked reasons, three run-scoped and one per document.
# --------------------------------------------------------------------------


def test_no_schema_directory_blocks_every_document_with_schema_unavailable(tmp_path):
    document = _document(tmp_path)

    run = _run([document])

    assert run.reason == "schema-unavailable"
    assert run.schema is None
    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason, outcome.schema) == (
        "blocked",
        "schema-unavailable",
        None,
    )
    assert outcome.violations == ()


def test_a_missing_validator_blocks_with_validator_unavailable_and_keeps_the_schema(tmp_path):
    """The schema block survives: losing the operator's declared release because the *validator* was
    missing would discard exactly the provenance the record exists to hold."""
    document = _document(tmp_path)

    run = _self_contained_run([document], factory=_unavailable_factory)

    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason) == ("blocked", "validator-unavailable")
    assert outcome.schema is not None
    assert outcome.schema.release == _arxml_doubles.DECLARED["release"]
    assert outcome.schema.closure_digests


def test_an_unresolvable_closure_blocks_with_schema_incomplete_and_keeps_the_schema(tmp_path):
    document = _document(tmp_path)

    run = _run([document], schema_dir=SCHEMA_FIXTURE_DIR / "missing-import", entry="root.xsd")

    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason) == ("blocked", "schema-incomplete")
    assert outcome.schema is not None
    assert outcome.schema.release == _arxml_doubles.DECLARED["release"]
    # A partial closure is never recorded: the caller is owed a whole closure or a named refusal.
    assert outcome.schema.closure_digests == {}


def test_a_closure_the_validator_cannot_assemble_blocks_with_schema_incomplete(tmp_path):
    """The factory's *other* failure, which nothing drove.

    A validator that is present and working but cannot build a schema out of the resolved closure is
    a different situation from a missing validator, and it reaches a different reason -- one that
    keeps the reason set closed at four while keeping the operator's declared release in the record.
    """
    document = _document(tmp_path)

    run = _self_contained_run([document], factory=_not_buildable_factory)

    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason) == ("blocked", "schema-incomplete")
    assert outcome.schema is not None
    assert outcome.schema.release == _arxml_doubles.DECLARED["release"]
    assert run.reason == schema_validation.REASON_SCHEMA_INCOMPLETE


def test_the_default_factory_refuses_a_schema_it_cannot_assemble(tmp_path):
    """The same failure through the real library rather than through a raising double: an XSD that
    parses as XML and is not a schema anything can be built from."""
    pytest.importorskip("xmlschema")
    unassemblable = tmp_path / "root.xsd"
    unassemblable.write_text(
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        '  <xs:element name="CONFIGURATION" type="NoSuchTypeAnywhere"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )

    with pytest.raises(schema_validation.SchemaNotBuildable) as caught:
        schema_validation.default_validator_factory(unassemblable)

    # The library's own words do not travel: they quote the schema they were reading. `from None`
    # is what keeps them out of a printed traceback -- `__context__` still holds the original, and
    # `__suppress_context__` is what stops Python from rendering it.
    assert "NoSuchTypeAnywhere" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


def test_a_validator_that_raises_mid_document_blocks_instead_of_escaping(tmp_path):
    """The one output channel that could carry a schema's own words.

    An exception out of `iter_errors` -- an internal library error, a `RecursionError` on a deeply
    recursive schema, which this very milestone already sees warned about on the real AUTOSAR
    entry -- would otherwise propagate to the CLI's exit-3 guard, which prints a traceback. That is
    a crash where the contract promises a recorded outcome, and a leak channel besides.
    """
    sentinel = "LICENSED-SCHEMA-TEXT-3f9a2c"
    document = _document(tmp_path)

    def build_errors(root):
        raise RuntimeError(f"the validator failed inside XsdGroup({sentinel})")

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    outcome = run.documents[str(document)]

    assert (outcome.outcome, outcome.reason) == ("blocked", "schema-incomplete")
    assert outcome.document_digest is not None
    assert sentinel not in json.dumps(schema_validation.to_mapping(outcome), sort_keys=True)
    assert sentinel not in repr(outcome)


def test_a_validator_failure_says_so_instead_of_pointing_at_the_schema_directory(tmp_path):
    """`schema-incomplete` is documented -- in both committed schemas and in the CLI -- as a
    closure that could not be resolved. On this path the closure *did* resolve, every file in it was
    digested and the schema built, so the reason alone sends an operator to look at the one thing
    already known to be sound. The run's detail is what tells them where to look instead."""
    document = _document(tmp_path)
    unreached = _document(tmp_path, name="second.arxml")

    def build_errors(root):
        raise RuntimeError("the validator failed inside XsdGroup(...)")

    run = _self_contained_run(
        [document, unreached],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )

    assert run.reason is None
    assert run.detail is not None
    assert "the validator could not get through 2 of 2 document(s)" in run.detail
    assert "root.xsd" in run.detail
    # And nothing else acquires one: a run whose documents all pass carries no detail at all.
    clean = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)
    assert clean.detail is None


def test_a_defect_in_this_projects_own_code_is_not_reported_as_a_schema_problem(
    tmp_path, monkeypatch
):
    """The guard around `iter_errors` is broad because a library's exception hierarchy is not
    importable here -- but a `KeyError` raised by *this* package is not a statement about the
    operator's schema, and recording it as `schema-incomplete` would hide a defect here behind a
    claim about their files. Those are re-raised; the CLI's exit-3 guard is the right place for
    them, and their text is this project's own."""
    document = _document(tmp_path)
    loaded = loading.load_document(document, require_root=loading.ROOT_ELEMENT_NAME)
    # The closure is resolved *first*, because the loader this patches is the one `schema_source`
    # walks the closure with too, and the defect being provoked belongs to validation.
    resolution = schema_source.resolve_schema_source(
        schema_dir=SCHEMA_FIXTURE_DIR / "self-contained",
        entry="root.xsd",
        environ={},
        **_arxml_doubles.DECLARED,
    )
    # A document whose position map has lost an entry its path map still names: an invariant of this
    # package broken from outside, rather than by editing the package to have a defect in it.
    monkeypatch.setattr(
        loading, "load_document", lambda *args, **kwargs: dataclasses.replace(loaded, locations={})
    )

    def build_errors(root):
        return [_arxml_doubles.FakeError("'OTHER' is not an element of the schema", root)]

    with pytest.raises(KeyError):
        schema_validation.validate_documents(
            [document],
            resolution=resolution,
            validator_factory=_arxml_doubles.fake_factory(build_errors),
            require_root=loading.ROOT_ELEMENT_NAME,
        )


def test_the_ownership_test_survives_a_frame_whose_file_cannot_be_resolved(tmp_path):
    """The worst-placed `Path.resolve()` in this package: it runs *inside* an `except` handler.

    Up to Python 3.12 a symlink cycle is a `RuntimeError`, not an `OSError` -- so a guard
    naming only `OSError` would let this question ("was that exception ours?") raise an exception of
    its own, replacing the very failure it was called to classify and printing the operator's
    absolute path in its message. A frame whose file cannot be resolved is not this package's, and
    saying so is the only answer that keeps the original exception intact.
    """
    loop = tmp_path / "impostor.py"
    other = tmp_path / "other.py"
    loop.symlink_to(other)
    other.symlink_to(loop)

    # A real traceback whose innermost frame claims the unresolvable file as its own source.
    try:
        exec(compile("raise KeyError('from a file that is a symlink loop')", str(loop), "exec"), {})
    except KeyError as raised:
        caught = raised

    assert schema_validation._raised_inside_this_package(caught) is False

    # And the real thing still answers `True`, so the guard is not merely refusing everything.
    try:
        loading.load_document(tmp_path / "absent.arxml")
    except loading.LoadError as raised:
        assert schema_validation._raised_inside_this_package(raised) is True


def test_a_document_the_loader_refuses_blocks_with_document_unreadable(tmp_path):
    """Seven of the loader's nine fine-grained refusals collapse into this single document-scoped
    reason, so the finer set never reaches an assessor. The other two are a verdict; see below."""
    hostile = HOSTILE_FIXTURE_DIR / "dtd-internal-subset.arxml"

    run = _self_contained_run([hostile], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(hostile)]
    assert (outcome.outcome, outcome.reason) == ("blocked", "document-unreadable")
    assert outcome.schema is not None
    assert outcome.violations == ()
    # The loader's own sentence rides along for the operator's console -- and it is the loader's,
    # so a missing file and a limit breach do not read alike.
    assert outcome.detail == "the document carries a document type declaration"


# --------------------------------------------------------------------------
# Two of the loader's refusals are a verdict, not a block.
# --------------------------------------------------------------------------


def test_a_malformed_document_is_invalid_rather_than_blocked(tmp_path):
    """`blocked` means "the check could not be performed, so nothing may be concluded".

    About a document that is not well-formed XML something *can* be concluded -- it is not a valid
    AUTOSAR document -- so answering `blocked` would under-report a real defect in an assessed
    party's export as "unknown", and would drive gate G4 to cap the claim over a document that
    plainly failed. `document-not-well-formed` is one of the nine kinds this milestone advertises,
    and this is what makes it reachable from real input at all.
    """
    document = _document(
        tmp_path,
        "malformed.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<AUTOSAR>\n  <AR-PACKAGES>\n</AUTOSAR>\n',
    )

    run = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason) == ("invalid", None)
    (violation,) = outcome.violations
    assert violation.kind == schema_validation.KIND_DOCUMENT_NOT_WELL_FORMED
    assert violation.location.line >= 1
    # The address is the element the parser was inside when it stopped -- not the root by default,
    # and not one invented for the occasion.
    assert violation.path == "/AUTOSAR[1]/AR-PACKAGES[1]"
    # A verdict is attributable and hashable, like every other verdict.
    assert outcome.schema is run.schema
    assert outcome.document_digest == loading.document_digest(document)


def test_a_document_whose_root_is_not_autosar_is_invalid_rather_than_blocked(tmp_path):
    """The second of the two, and the one an operator meets by pointing the verb at the wrong file.

    Addressed at the element that is actually there, so the violation names what was found rather
    than what was expected -- and carries no message, because the only text available to fill one
    with would be about the document's content.
    """
    hostile = HOSTILE_FIXTURE_DIR / "root-not-autosar.arxml"

    run = _self_contained_run([hostile], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(hostile)]
    assert (outcome.outcome, outcome.reason) == ("invalid", None)
    (violation,) = outcome.violations
    assert violation.kind == schema_validation.KIND_DOCUMENT_NOT_WELL_FORMED
    assert violation.path is not None and violation.path.endswith("[1]")
    assert violation.path.startswith("/")


def test_a_document_with_no_element_at_all_is_invalid_with_no_address(tmp_path):
    """The shape a nullable `path` exists for: nothing was open, so there is nothing to name.

    Naming the root the document was required to have would invent an address for something that is
    not there -- and the position is recorded either way, so the violation is still located.
    """
    document = _document(tmp_path, "empty.arxml", "")

    run = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(document)]
    assert outcome.outcome == "invalid"
    (violation,) = outcome.violations
    assert (violation.path, violation.kind) == (None, "document-not-well-formed")
    assert violation.location.line >= 1


def test_the_reclassified_reasons_are_exactly_the_two_that_conclude_something(tmp_path):
    """The split, stated against the loader's own constants rather than duplicated by hand.

    A tenth loader refusal arriving without a decision about which side of this line it falls on
    fails here, which is the reminder this assertion exists to give.
    """
    assert schema_validation.RECLASSIFIED_LOAD_REASONS == {
        loading.REASON_NOT_WELL_FORMED,
        loading.REASON_UNEXPECTED_ROOT_ELEMENT,
    }
    assert schema_validation.RECLASSIFIED_LOAD_REASONS < loading.LOAD_REFUSAL_REASONS
    still_blocked = loading.LOAD_REFUSAL_REASONS - schema_validation.RECLASSIFIED_LOAD_REASONS
    assert len(still_blocked) == 7


def test_a_malformed_document_under_a_run_scoped_block_stays_blocked(tmp_path):
    """The reclassification's boundary, pinned so the answer cannot drift.

    A run-scoped block loads no document at all -- it only hashes it -- so a document that is not
    well-formed is `blocked` for the run's reason rather than `invalid`. That is the shape CI's
    validator-free leg runs in on every push, and it is the outcome model being consistent with
    itself rather than a gap: `invalid` means *invalid against the release the operator named*, so
    an `invalid` outcome beside `schema: null` is unrepresentable by design -- `SchemaValidation`
    refuses it and so does the committed record schema's first nullability invariant. A run that
    resolved no schema has nothing to be invalid *against*.

    `docs/assessor-workbench-cli.md` §4.4 documents it; this test is what keeps that text honest.
    """
    document = _document(
        tmp_path,
        "malformed.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<AUTOSAR>\n  <AR-PACKAGES>\n</AUTOSAR>\n',
    )
    blocked_runs = {
        # No schema directory at all: the schema block is `None`, which is exactly the state an
        # `invalid` outcome could not be recorded beside.
        "schema-unavailable": _run([document], require_root=loading.ROOT_ELEMENT_NAME),
        "validator-unavailable": _self_contained_run(
            [document], factory=_unavailable_factory, require_root=loading.ROOT_ELEMENT_NAME
        ),
        "schema-incomplete": _run(
            [document],
            schema_dir=SCHEMA_FIXTURE_DIR / "missing-import",
            entry="root.xsd",
            require_root=loading.ROOT_ELEMENT_NAME,
        ),
    }

    for reason, run in blocked_runs.items():
        outcome = run.documents[str(document)]
        assert (outcome.outcome, outcome.reason) == ("blocked", reason)
        # No verdict, so no violation either -- and the bytes are still hashed, because the record
        # must name *which* document went unchecked.
        assert outcome.violations == ()
        assert outcome.document_digest == loading.document_digest(document)

    # Non-vacuous: the very same bytes are `invalid` the moment a validator exists to judge them.
    judged = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)
    verdict = judged.documents[str(document)]
    assert verdict.outcome == "invalid"
    assert [violation.kind for violation in verdict.violations] == [
        schema_validation.KIND_DOCUMENT_NOT_WELL_FORMED
    ]


def test_a_malformed_document_that_cannot_even_be_hashed_stays_blocked(tmp_path, monkeypatch):
    """A verdict carries a digest, so where there are no bytes to name there is no verdict.

    The file is refused as malformed and then vanishes before it can be hashed -- a race, but the
    one the invariant is written for: `invalid` with no digest is unrepresentable, so the honest
    answer falls back to `blocked`.
    """
    document = _document(tmp_path, "malformed.arxml", "<AUTOSAR><A></B></AUTOSAR>")
    monkeypatch.setattr(schema_validation, "_digest", lambda path: None)

    run = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(document)]
    assert (outcome.outcome, outcome.reason, outcome.document_digest) == (
        "blocked",
        "document-unreadable",
        None,
    )


def test_only_a_whole_document_violation_may_go_without_an_address():
    """The invariant held where the value is built, not merely encoded in the committed schema."""
    with pytest.raises(ValueError):
        schema_validation.SchemaViolation(
            path=None,
            kind=schema_validation.KIND_ELEMENT_NOT_PERMITTED_HERE,
            location=loading.Location(1, 0),
        )
    assert (
        schema_validation.SchemaViolation(
            path=None,
            kind=schema_validation.KIND_DOCUMENT_NOT_WELL_FORMED,
            location=loading.Location(1, 0),
        ).path
        is None
    )


# --------------------------------------------------------------------------
# The run names the validator that reached its verdicts.
# --------------------------------------------------------------------------


def test_a_run_names_the_validator_that_produced_its_verdicts(tmp_path):
    """A record pins the document's bytes and every file of the closure; without this it does not
    pin the thing that read them, and the verdict demonstrably varies across the accepted range."""
    document = _document(tmp_path)

    run = _self_contained_run([document], require_root=loading.ROOT_ELEMENT_NAME)

    assert run.validator is not None
    assert run.validator.name and run.validator.version


def test_a_run_that_built_no_validator_names_none(tmp_path):
    """`validator: null` is the honest answer for every run-scoped block: nothing was ever built."""
    document = _document(tmp_path)

    assert _run([document]).validator is None
    assert _self_contained_run([document], factory=_unavailable_factory).validator is None
    assert (
        _run(
            [document], schema_dir=SCHEMA_FIXTURE_DIR / "missing-import", entry="root.xsd"
        ).validator
        is None
    )


def test_a_verdict_without_a_validator_is_unrepresentable(tmp_path):
    """Held at the object, so no caller can assemble a run whose verdict nothing accounts for."""
    schema = schema_source.SchemaSource(
        entry="root.xsd", release="r", source_label="s", closure_digests={"root.xsd": "0" * 64}
    )
    verdict = schema_validation.SchemaValidation(
        outcome="valid", reason=None, schema=schema, document_digest="a" * 64
    )

    with pytest.raises(ValueError):
        schema_validation.ValidationRun(
            schema=schema, reason=None, detail=None, documents={"a.arxml": verdict}
        )
    # A run that blocked every document needs none, which is what makes the rule one-directional.
    schema_validation.ValidationRun(
        schema=schema,
        reason=schema_validation.REASON_VALIDATOR_UNAVAILABLE,
        detail=None,
        documents={
            "a.arxml": schema_validation.SchemaValidation(
                outcome="blocked",
                reason=schema_validation.REASON_VALIDATOR_UNAVAILABLE,
                schema=schema,
                document_digest="a" * 64,
            )
        },
    )


def test_the_validator_is_described_by_its_own_library_name_and_version():
    """Derived from the built object rather than from the factory, because what a record must name
    is whatever actually read the documents -- including a caller's wrapper or a test double."""
    xmlschema = pytest.importorskip("xmlschema")

    identity = schema_validation.describe_validator(
        xmlschema.XMLSchema(str(SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd"))
    )

    assert identity.name == "xmlschema"
    assert identity.version == xmlschema.__version__


def test_a_validator_whose_library_declares_no_version_is_recorded_as_unknown():
    """An honest gap rather than a refusal: an unrecognisable version is a fact about a dependency's
    packaging, and turning a working validator into a blocked run over it would be the worse
    answer."""
    identity = schema_validation.describe_validator(object())

    assert identity.version == schema_validation.UNKNOWN_VALIDATOR_VERSION
    assert identity.name == "builtins"


def test_a_validator_whose_class_declares_no_module_is_recorded_as_unknown():
    """The other half of the same honesty, and the one the record schema forces.

    A class built dynamically, or defined in a `__main__` that was never imported, can carry an
    empty `__module__`; `non_empty_string` would refuse the name that produced. The fallback is
    named for the field it fills rather than borrowing the version's constant, so a rename of either
    cannot leave one field quietly reading the other's word.
    """
    anonymous = type("AnonymousValidator", (), {"__module__": ""})()

    identity = schema_validation.describe_validator(anonymous)

    assert identity.name == schema_validation.UNKNOWN_VALIDATOR_NAME
    assert identity.name
    assert identity.version == schema_validation.UNKNOWN_VALIDATOR_VERSION


def test_no_blocked_path_raises(tmp_path):
    """All four, driven through the one entry point: a blocked check is a *recorded* outcome, never
    an exception a caller has to remember to catch."""
    document = _document(tmp_path)
    hostile = HOSTILE_FIXTURE_DIR / "dtd-internal-subset.arxml"

    reasons = {
        _run([document]).documents[str(document)].reason,
        _self_contained_run([document], factory=_unavailable_factory)
        .documents[str(document)]
        .reason,
        _run([document], schema_dir=SCHEMA_FIXTURE_DIR / "missing-import", entry="root.xsd")
        .documents[str(document)]
        .reason,
        _self_contained_run([hostile], require_root=loading.ROOT_ELEMENT_NAME)
        .documents[str(hostile)]
        .reason,
    }

    assert reasons == set(schema_validation.BLOCKED_REASONS)


def test_a_mixed_run_shares_one_schema_block_and_blocks_only_the_refused_document(tmp_path):
    """The case `document-unreadable` exists for: the schema is fine, one document validates and
    another is refused by the loader's limits."""
    good = _document(tmp_path)
    hostile = HOSTILE_FIXTURE_DIR / "deep-nesting.arxml"

    run = _self_contained_run([good, hostile], require_root=loading.ROOT_ELEMENT_NAME)

    assert run.reason is None
    good_outcome = run.documents[str(good)]
    hostile_outcome = run.documents[str(hostile)]
    assert good_outcome.outcome == "valid"
    assert (hostile_outcome.outcome, hostile_outcome.reason) == ("blocked", "document-unreadable")
    # One run, one schema: the two documents do not merely agree about the schema, they share it.
    assert good_outcome.schema is hostile_outcome.schema is run.schema


def test_a_blocked_document_still_carries_its_digest(tmp_path):
    """The assessor must know *which* document went unchecked, so the bytes are hashed even where no
    schema ran at all."""
    document = _document(tmp_path)
    expected = loading.document_digest(document)

    run = _run([document])

    assert run.documents[str(document)].document_digest == expected


def test_a_document_whose_bytes_cannot_be_read_has_no_digest(tmp_path):
    """The one case a digest is absent: there are no bytes to hash. Recorded as `None` rather than
    fabricated, and necessarily beside a blocked outcome."""
    missing = tmp_path / "not-there.arxml"

    run = _self_contained_run([missing], require_root=loading.ROOT_ELEMENT_NAME)

    outcome = run.documents[str(missing)]
    assert (outcome.outcome, outcome.reason, outcome.document_digest) == (
        "blocked",
        "document-unreadable",
        None,
    )


# --------------------------------------------------------------------------
# The invariants, held at the object rather than reconstructed downstream.
# --------------------------------------------------------------------------


def _validation(**overrides):
    fields = {
        "outcome": "valid",
        "reason": None,
        "schema": schema_source.SchemaSource(
            entry="root.xsd", release="r", source_label="s", closure_digests={"root.xsd": "0" * 64}
        ),
        "document_digest": "a" * 64,
        "violations": (),
    }
    fields.update(overrides)
    return schema_validation.SchemaValidation(**fields)


def test_reason_is_non_null_exactly_when_the_outcome_is_blocked():
    with pytest.raises(ValueError):
        _validation(outcome="valid", reason="document-unreadable")
    with pytest.raises(ValueError):
        _validation(outcome="blocked", reason=None)
    with pytest.raises(ValueError):
        _validation(outcome="blocked", reason="no-such-reason")
    with pytest.raises(ValueError):
        _validation(outcome="no-such-outcome", reason=None)
    assert _validation(outcome="blocked", reason="validator-unavailable").reason


def test_a_null_schema_is_representable_only_for_schema_unavailable():
    with pytest.raises(ValueError):
        _validation(outcome="blocked", reason="validator-unavailable", schema=None)
    with pytest.raises(ValueError):
        _validation(schema=None)
    assert _validation(outcome="blocked", reason="schema-unavailable", schema=None).schema is None


def test_a_verdict_always_names_a_release():
    """`valid` means *valid against the release the operator named*; an unattributed verdict must not
    be recordable as an attributed one."""
    unattributed = schema_source.SchemaSource(
        entry="root.xsd", release="   ", source_label="s", closure_digests={}
    )
    with pytest.raises(ValueError):
        _validation(outcome="valid", schema=unattributed)
    with pytest.raises(ValueError):
        _validation(
            outcome="invalid",
            schema=unattributed,
            violations=(
                schema_validation.SchemaViolation(
                    path="/AUTOSAR[1]", kind="unclassified", location=loading.Location(1, 0)
                ),
            ),
        )


def test_violations_are_representable_only_beside_an_invalid_outcome():
    violation = schema_validation.SchemaViolation(
        path="/AUTOSAR[1]", kind="unclassified", location=loading.Location(1, 0)
    )
    with pytest.raises(ValueError):
        _validation(outcome="valid", violations=(violation,))
    with pytest.raises(ValueError):
        _validation(outcome="invalid", violations=())
    with pytest.raises(ValueError):
        schema_validation.SchemaViolation(
            path="/AUTOSAR[1]", kind="not-a-kind", location=loading.Location(1, 0)
        )


# --------------------------------------------------------------------------
# The boundary: a validator's own words stop here.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("reason,kind", KIND_EXPECTATIONS, ids=lambda value: value[:40])
def test_each_validator_phrasing_maps_onto_its_kind(reason, kind):
    assert schema_validation.classify_violation_kind(reason) == kind


def test_every_kind_the_mapping_can_produce_is_in_the_closed_set():
    produced = {
        schema_validation.classify_violation_kind(reason) for reason, _ in KIND_EXPECTATIONS
    }
    assert produced <= schema_validation.VIOLATION_KINDS
    assert len(schema_validation.VIOLATION_KINDS) == 9


# --------------------------------------------------------------------------
# Serialization: what a record will carry.
# --------------------------------------------------------------------------


def test_every_outcome_this_module_produces_validates_against_the_committed_schema(
    tmp_path, document_validator
):
    document = _document(tmp_path)
    hostile = HOSTILE_FIXTURE_DIR / "quadratic-blowup.arxml"

    def build_errors(root):
        return [_arxml_doubles.FakeError("'OTHER' is not an element of the schema", root)]

    runs = [
        _run([document]),
        _self_contained_run([document], factory=_unavailable_factory),
        _run([document], schema_dir=SCHEMA_FIXTURE_DIR / "missing-import", entry="root.xsd"),
        _self_contained_run([document, hostile], require_root=loading.ROOT_ELEMENT_NAME),
        _self_contained_run(
            [document],
            factory=_arxml_doubles.fake_factory(build_errors),
            require_root=loading.ROOT_ELEMENT_NAME,
        ),
    ]

    outcomes = set()
    for run in runs:
        for outcome in run.documents.values():
            errors = _arxml_doubles.all_errors(
                document_validator, schema_validation.to_mapping(outcome)
            )
            assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]
            outcomes.add(outcome.outcome)
    assert outcomes == set(schema_validation.VALIDATION_OUTCOMES)
