r"""`evidence-resolution-record.schema.json`'s shape (M3A-2b).

`tools/assessment/admissibility.py`'s `precedence` has reported `unresolved` pairs since M3A-2a --
two equally authoritative admissible intakes binding **different** `artifact_digest` values for one
claim -- and has had no production caller and no way to record what an assessor concluded about one.
Its own docstring names this milestone as what turns those items into a `Blocked` checkpoint. This
record is the other half: what an assessor may state about such a pair, and what the service
verifies rather than accepts.

The tests below hold it to four things:

* **it is bound to a claim, through a checkpoint.** `checkpoint_ref` is required and `claim_type` is
  carried beside it, copied from that checkpoint by the service. A conflict is only ever unresolved
  *for a claim*, and until M3A-2b there was no session record that carried one -- which is exactly
  M3A-2a's stated reason for deferring this record.
* **the basis set is closed at two, and lives in the catalog.** `basis` `$ref`s
  `conflict_resolution_basis`; there is no local `enum` (the rule `test_schema_conventions.py`
  enforces with no exemptions), no `superseded` member and no free-text one.
* **`governing` is pinned to the basis that can have one**, by an `if`/`then`/`else` -- present for
  `subject-mismatch`, absent for `unresolvable`. That is a shape rule between two fields of one
  document, which a lexical schema can see, unlike the input checkpoint's manifest-completeness
  rule; and the `else` arm is present because naming the winner of a conflict the same record
  declares unwinnable is contradictory rather than merely unused.
* **nothing derived and nothing verified is storable.** Whether the pair really is unresolved
  (`conflict-not-unresolved`) and whether the digests bear out a `subject-mismatch`
  (`resolution-basis-unsupported`) are re-derived by the service over records this document cannot
  see. A field that recorded either answer would be a second source of truth.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes

SCHEMA_NAME = "evidence-resolution-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"
CHECKPOINT_SCHEMA_PATH = SCHEMA_PATH.parent / "checkpoint-record.schema.json"
INTAKE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-intake-record.schema.json"
TRIAL_SCHEMA_PATH = SCHEMA_PATH.parent / "trial-execution-record.schema.json"
VOCABULARY_PATH = SCHEMA_PATH.parent.parent / "catalog" / "vocabulary.yaml"

VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"

_RES_ID = "res-" + "0123456789abcdef" * 2
_CHK_REF = "chk-" + "b" * 32
_FIRST = "evi-" + "1" * 32
_SECOND = "evi-" + "2" * 32


def _minimal_record(basis: str = "subject-mismatch") -> dict:
    """The document `session evidence-resolve` commits: the pair, the basis, the rationale, and the
    checkpoint whose claim it settles. `governing` is present exactly for `subject-mismatch`."""
    record = {
        "resolution_id": _RES_ID,
        "session_id": "ses-0001",
        "checkpoint_ref": _CHK_REF,
        "claim_type": "artifact-correctness",
        "conflict": {"first": _FIRST, "second": _SECOND},
        "basis": basis,
        "rationale": "the two exports are of different revisions of the same SWC",
        "resolved_by": "kta",
        "resolved_at": "2026-08-24T12:00:00Z",
    }
    if basis == "subject-mismatch":
        record["governing"] = _FIRST
    return record


def _validate(record):
    return schema.validate_data(record, SCHEMA_NAME, source_label="<test resolution record>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The records the resolution verb actually writes
# --------------------------------------------------------------------------


def test_a_subject_mismatch_resolution_passes():
    result = _validate(_minimal_record("subject-mismatch"))
    assert result.ok, result.format_report()


def test_an_unresolvable_resolution_passes():
    """The basis that records that neither the rules nor the recorded facts settle it. It carries no
    `governing` item because there is none -- and every checkpoint citing it is pinned to `Blocked`
    by the service (`checkpoint-blocked-by-resolution`), which is the roadmap's *can leave the
    dependent checkpoint Blocked* made mechanical."""
    record = _minimal_record("unresolvable")
    assert "governing" not in record
    result = _validate(record)
    assert result.ok, result.format_report()


@pytest.mark.parametrize("claim_type", ["artifact-correctness", "state", "operation-executed"])
def test_every_claim_type_is_recordable(claim_type):
    record = _minimal_record()
    record["claim_type"] = claim_type
    assert _validate(record).ok


def test_the_claim_type_is_refed_rather_than_restated():
    """`claim_type`'s twin in `checkpoint-record.schema.json` is `$ref`ed rather than restated so
    the member set the vocabulary defines keeps exactly one definition; this document copies the
    claim type from the cited checkpoint, and it must resolve through the same term or the two
    could drift. Asserted on the resolved `$ref` URI -- not a bare string compare against the term
    name -- so repointing this field at any other `$def` (`non_empty_string` included) is caught
    even when every currently-recordable value still happens to validate."""
    assert _document()["properties"]["claim_type"]["$ref"] == f"{VOCABULARY_ID}#/$defs/claim_type"


def test_a_claim_type_outside_the_vocabulary_is_rejected():
    """The negative half of the same pin: repointing `claim_type` at `non_empty_string` would pass
    every currently-recordable value and this one alike, since neither the `$ref` assertion above
    nor a value from the closed set would notice. A claim type outside the set is what only the
    live vocabulary `enum` refuses."""
    record = copy.deepcopy(_minimal_record())
    record["claim_type"] = "vibes"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# Required fields, closedness and the shape of the document
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "resolution_id",
        "session_id",
        "checkpoint_ref",
        "claim_type",
        "conflict",
        "basis",
        "rationale",
        "resolved_by",
        "resolved_at",
    ],
)
def test_every_required_top_level_field_is_required(field):
    record = copy.deepcopy(_minimal_record())
    del record[field]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_the_top_level_property_set_is_exactly_this_set():
    """A schema that does not pin its own key set is a schema a later edit can widen silently: an
    optional property added beside these would satisfy `unevaluatedProperties: false` (it would be
    *evaluated*, by its own new subschema) and pass every existing test unnoticed."""
    assert set(_document()["properties"].keys()) == {
        "resolution_id",
        "session_id",
        "checkpoint_ref",
        "claim_type",
        "conflict",
        "basis",
        "rationale",
        "governing",
        "resolved_by",
        "resolved_at",
    }


def test_the_top_level_required_list_is_exactly_this_list():
    """The companion pin: `required` is a list, not a set, compared as one so a reorder-and-add
    cannot hide behind a set comparison."""
    assert _document()["required"] == [
        "resolution_id",
        "session_id",
        "checkpoint_ref",
        "claim_type",
        "conflict",
        "basis",
        "rationale",
        "resolved_by",
        "resolved_at",
    ]


def test_unknown_top_level_property_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["excluded"] = [_SECOND]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


@pytest.mark.parametrize(
    ("field", "validator"),
    [
        # Which keyword refuses the empty string differs by field, and naming it is the point: a
        # bare "rejected" would pass on an unrelated rule.
        ("resolution_id", "pattern"),
        ("session_id", "minLength"),
        ("checkpoint_ref", "pattern"),
        ("rationale", "minLength"),
        ("resolved_by", "minLength"),
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_field(field, validator):
    record = copy.deepcopy(_minimal_record())
    record[field] = ""
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


def test_the_rationale_is_required_for_both_bases_and_never_empty():
    """An `unresolvable` record with no rationale says only that someone gave up; a
    `subject-mismatch` one with none leaves a reader of the two digests unable to tell which state
    of the artifact the claim was about."""
    assert "rationale" in _document()["required"]
    for basis in ("subject-mismatch", "unresolvable"):
        record = copy.deepcopy(_minimal_record(basis))
        record["rationale"] = ""
        result = _validate(record)
        assert not result.ok
        assert any(issue.validator == "minLength" for issue in result.issues)


@pytest.mark.parametrize("field", ["session_id", "rationale", "resolved_by"])
@pytest.mark.parametrize("value", [None, 3, True], ids=["null", "number", "boolean"])
def test_a_non_string_value_is_rejected_for_every_non_empty_field(field, value):
    """`non_empty_string`'s own `type: "string"` is what refuses these. Widening it to
    `["string", "null"]` would let `null` sail straight through -- `minLength` does not apply to a
    non-string instance, so a `null` would satisfy the whole `$def` with nothing left to catch it.
    A number and a boolean are refused by the same `type` keyword and are worth pinning beside it
    so the fix cannot be `"string"` narrowed back to only exclude `null`."""
    record = copy.deepcopy(_minimal_record())
    record[field] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "document",
    [[], "a resolution", 3, None, True],
    ids=lambda value: repr(value)[:20],
)
def test_a_record_that_is_not_a_json_object_is_rejected(document):
    """`type: object` at the root, pinned: without it a JSON *list* validates against a schema whose
    every constraint is about properties, and a reader that indexed it would raise rather than
    refuse."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_resolved_at_must_be_a_date_time():
    record = copy.deepcopy(_minimal_record())
    record["resolved_at"] = "after lunch"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_no_derived_or_verified_answer_is_storable_on_the_record():
    """Whether the pair really is one `precedence` reports as unresolved
    (`conflict-not-unresolved`), and whether the digests bear out a `subject-mismatch`
    (`resolution-basis-unsupported`), are the service's questions against records this document
    cannot see. A field carrying either answer would be `admissibility.py`'s own named failure: a
    second source of truth that a later rule change silently contradicts."""
    document = _document()
    for absent in ("unresolved", "verified", "precedence", "admissibility", "excluded", "status"):
        assert absent not in document["properties"]
    assert document["unevaluatedProperties"] is False


# --------------------------------------------------------------------------
# `basis` -- the closed set, and the `governing` conditional it drives
# --------------------------------------------------------------------------


def test_the_basis_is_refed_rather_than_restated():
    assert (
        _document()["properties"]["basis"]["$ref"]
        == f"{VOCABULARY_ID}#/$defs/conflict_resolution_basis"
    )


@pytest.mark.parametrize("value", ["subject-mismatch", "unresolvable"])
def test_both_bases_resolve_through_the_vocabulary(value):
    assert _validate(_minimal_record(value)).ok


@pytest.mark.parametrize(
    "value",
    [
        "superseded",
        "the assessor decided",
        "assessor-judgement",
        "subject_mismatch",
        "Subject-Mismatch",
        "",
    ],
)
def test_a_basis_outside_the_vocabulary_is_rejected(value):
    """`superseded` in particular: supersession is already `evidence-add --supersedes`, and
    `precedence` excludes a superseded item on every read, so the conflict is not reported and there
    is nothing to resolve -- a basis that recorded what the rules already do would be a second
    spelling of one rule. And no free-text basis, because that is exactly the assertion G2 exists to
    forbid one layer up."""
    record = copy.deepcopy(_minimal_record())
    record["basis"] = value
    record.pop("governing", None)
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_governing_is_required_for_a_subject_mismatch():
    """Its absence is not a tolerable omission: a `subject-mismatch` says one of the pair is the one
    the checkpoint's claim is about, and a record that does not say which has recorded nothing the
    service could have verified."""
    record = copy.deepcopy(_minimal_record("subject-mismatch"))
    del record["governing"]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_governing_is_refused_on_an_unresolvable_resolution():
    """The `else` arm, present unlike `gate-observation.schema.json`'s single-armed conditional
    because this is genuinely contradictory rather than merely unused: it would name the winner of a
    conflict the same record declares unwinnable."""
    record = copy.deepcopy(_minimal_record("unresolvable"))
    record["governing"] = _FIRST
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "not" for issue in result.issues), result.format_report()


def test_the_governing_conditional_names_one_member_and_restates_no_member_set():
    """`const` rather than `enum`, the treatment every conditional in this package's schemas uses:
    naming one member to select a branch is not restating the member set, which stays in
    `catalog/vocabulary.yaml`."""
    (conditional,) = _document()["allOf"]
    assert conditional["if"]["properties"]["basis"] == {"const": "subject-mismatch"}
    assert conditional["if"]["required"] == ["basis"]
    assert conditional["then"] == {"required": ["governing"]}
    assert conditional["else"] == {"not": {"required": ["governing"]}}


def test_the_conditional_branches_declare_no_object_type():
    """Neither branch asserts `type: object`: the top-level schema already does, and repeating it
    would force each branch to carry `unevaluatedProperties: false` (this repo's rule for every
    object subschema), which inside an `if`/`then`/`else` would reject every property that branch
    does not itself name and so break the conditional it is part of. The rule
    `test_schema_conventions.py` enforces, asserted here in the module a reader of this record
    opens."""
    (conditional,) = _document()["allOf"]
    for arm in ("if", "then", "else"):
        assert "type" not in conditional[arm]


def test_governing_is_not_in_the_top_level_required_list():
    """It is required by the branch, never unconditionally -- an `unresolvable` resolution is a
    complete record."""
    assert "governing" not in _document()["required"]


# --------------------------------------------------------------------------
# The conflicting pair
# --------------------------------------------------------------------------


@pytest.mark.parametrize("half", ["first", "second"])
def test_both_halves_of_the_pair_are_required(half):
    record = copy.deepcopy(_minimal_record())
    del record["conflict"][half]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [_FIRST, [_FIRST, _SECOND]],
    ids=["string", "array"],
)
def test_conflict_that_is_not_an_object_is_rejected(value):
    """`type: object` on `conflict`, pinned: drop it and a bare `evi-` string or a two-element
    array in `conflict`'s place would satisfy `required`/`properties` vacuously (neither keyword
    applies to a non-object instance), which would validate as a conflicting pair that names no
    `first`/`second` at all."""
    record = copy.deepcopy(_minimal_record())
    record["conflict"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_an_unknown_property_inside_the_conflict_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["conflict"]["third"] = "evi-" + "3" * 32
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


@pytest.mark.parametrize("half", ["first", "second"])
@pytest.mark.parametrize(
    "value",
    [
        "evidence-1",
        "evi-",
        "evi-" + "0" * 31,
        "evi-" + "0" * 33,
        "evi-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "evi-" + "0" * 32 + "\n",
        "evi-" + "0" * 32 + "\r\n",
        "\n" + "evi-" + "0" * 32,
    ],
)
def test_the_pair_rejects_anything_but_the_evi_pattern(half, value):
    record = copy.deepcopy(_minimal_record())
    record["conflict"][half] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "res-" + "0" * 32,
        "chk-" + "0" * 32,
        "",
        "evi-" + "A" * 32,
        "evi-" + "0" * 32 + "\n",
    ],
)
def test_governing_is_held_to_the_same_evi_pattern(value):
    record = copy.deepcopy(_minimal_record("subject-mismatch"))
    record["governing"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_a_pair_naming_one_intake_twice_is_left_to_the_service():
    """Deliberately schema-valid. The service re-derives the pair from `precedence` over the cited
    checkpoint's evidence and refuses anything not currently reported as unresolved
    (`conflict-not-unresolved`), which subsumes the degenerate case *and* every other way a caller
    could name a pair that is not one. A lexical inequality check here would be a second, weaker
    spelling of that rule -- it would pass a pair of two distinct intakes in no conflict at all."""
    record = copy.deepcopy(_minimal_record())
    record["conflict"] = {"first": _FIRST, "second": _FIRST}
    assert _validate(record).ok


# --------------------------------------------------------------------------
# The identifier namespaces, inherited rather than chosen
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "resolution-1",
        "res-",
        "res-" + "0" * 31,
        "res-" + "0" * 33,
        "res-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "res-" + "0" * 32 + "\n",
        "res-" + "0" * 32 + "\r\n",
        "\n" + "res-" + "0" * 32,
    ],
)
def test_the_records_own_id_is_held_to_the_res_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["resolution_id"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_res_pattern_is_the_one_the_citing_schema_already_fixed():
    """`checkpoint-record.schema.json` fixed `res-` one task before this record was authored --
    exactly the treatment M3A-2a gave `chk-` -- precisely so this document would *inherit* the
    prefix. A record whose own id matched a different pattern would be unreachable from the
    `resolution_refs` that cites it, and narrowing a schema frozen at Release 0.1 to repair that is
    not available."""
    mine = _document()["$defs"]["resolution_ref"]["pattern"]
    citing = json.loads(CHECKPOINT_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert mine == citing["$defs"]["resolution_ref"]["pattern"]
    assert mine == r"^(?![\s\S]*[\r\n])res-[0-9a-f]{32}$"


@pytest.mark.parametrize(
    "value",
    [
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "A" * 32,
        "",
        "icp-" + "0" * 32,
        "res-" + "0" * 32,
        "chk-" + "0" * 32 + "\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_the_checkpoint_ref_is_held_to_the_chk_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["checkpoint_ref"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_chk_pattern_matches_every_other_document_that_names_a_checkpoint():
    """One identifier, one spelling, across all four documents that carry it. The `icp-` namespace
    is deliberately unrepresentable here: a resolution settles a conflict for a *claim*, and the
    session's manifest-backed input checkpoint makes none."""
    mine = _document()["$defs"]["checkpoint_ref"]["pattern"]
    for path in (CHECKPOINT_SCHEMA_PATH, TRIAL_SCHEMA_PATH, INTAKE_SCHEMA_PATH):
        other = json.loads(path.read_text(encoding="utf-8"))
        assert mine == other["$defs"]["checkpoint_ref"]["pattern"], path.name
    assert "icp-" not in mine


def test_the_evi_pattern_matches_the_intake_records_exactly():
    """One prefix family, fixed once: this document cites intakes minted by `evidence-add`."""
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert _document()["$defs"]["intake_ref"]["pattern"] == intake["$defs"]["intake_ref"]["pattern"]


def test_the_session_id_is_a_plain_non_empty_string():
    """The call `input-checkpoint-record` and `checkpoint-record` both made: the trial and intake
    records hold their own `session_id` the same way and let the service compare it against
    `session.yaml` on every read, so a pattern here would be a second, weaker spelling of an exact
    check."""
    assert _document()["properties"]["session_id"]["$ref"] == "#/$defs/non_empty_string"


def test_the_resolver_is_held_to_no_role_by_this_document():
    """Judging evidence is the assessor's act by definition, and the register's roles distinguish
    who may *operate the SUT* from who may be attributed at all. `resolved_by` is therefore a plain
    participant reference here and carries no role field -- a role requirement invented in this
    document would be a second, unstated policy beside the one M3A-2a wrote down."""
    document = _document()
    assert document["properties"]["resolved_by"]["$ref"] == "#/$defs/non_empty_string"
    for absent in ("required_role", "role", "resolved_by_role"):
        assert absent not in document["properties"]


# --------------------------------------------------------------------------
# Conventions, closedness and the document's own identity
# --------------------------------------------------------------------------


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions.
    Restated here so the rule also fails in the module a reader of this record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"resolution record declares a local enum: {offending!r}"


def test_the_basis_member_set_is_the_catalogs_and_only_the_catalogs():
    """The two members are read back from `catalog/vocabulary.yaml` rather than restated here, so
    this test fails if the catalog ever grows the free-text or `superseded` basis this design
    excludes."""
    import yaml

    catalog = yaml.safe_load(VOCABULARY_PATH.read_text(encoding="utf-8"))
    assert catalog["$defs"]["conflict_resolution_basis"]["enum"] == [
        "subject-mismatch",
        "unresolvable",
    ]


def test_every_object_subschema_is_closed():
    document = _document()
    open_objects = [
        node
        for node in _iter_nodes(document)
        if node.get("type") == "object" and node.get("unevaluatedProperties") is not False
    ]
    assert open_objects == [], f"open object subschema(s): {open_objects!r}"


def test_the_schema_id_is_versioned_and_matches_its_filename():
    document = _document()
    assert (
        document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:evidence-resolution-record:v1"
    )
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_the_schema_is_declared_in_the_session_schema_inventory():
    """`_wheel_inventory.py`'s own rule: a set grows in the same task and the same commit that adds
    the file it names, and a session schema joins the shipped set through
    `EXPECTED_SESSION_SCHEMAS` -- never by growing `EXPECTED_SCHEMA_FILES`, whose count is pinned by
    three acceptance suites."""
    from tools.assessment.tests import _wheel_inventory

    assert SCHEMA_PATH.name in _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    assert SCHEMA_PATH.name not in _wheel_inventory.EXPECTED_SCHEMA_FILES


def test_the_python_constants_are_the_ones_this_schema_documents():
    """The naming family the services reach for, declared at the bottom of the stack beside the
    trial's, the intake's and both checkpoint kinds'."""
    from tools.assessment.workbench import assessment_session

    assert assessment_session.RESOLUTION_SCHEMA_NAME == SCHEMA_NAME
    assert assessment_session.RESOLUTION_ID_PREFIX == "res-"
