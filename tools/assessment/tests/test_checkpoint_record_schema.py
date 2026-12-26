r"""`checkpoint-record.schema.json`'s shape (M3A-2b).

M1 froze `operator-checkpoint.schema.json` -- `{checkpoint_id, test_case_ref, status, performed_by,
review?, timestamp, evidence_refs?, notes?}`, closed with `unevaluatedProperties: false` -- and it
is exactly the right shape for what it describes: the recorded outcome of one operator-executed
checkpoint. What it has nowhere to hold is the *session* facts making such an outcome resolvable:
which trial produced it, which control point of which test case it answers, which claim type its
evidence is offered for, which artifact digest the claim is about, which intakes and which recorded
conflict resolutions it rests on. So this record **wraps** the frozen document whole rather than
extending it, and `evidence-intake-record.schema.json` is the precedent it copies: that record
carries M1's frozen `evidence-reference` under `reference` and adds the admissibility facts beside
it, for the identical reason and with the identical `$ref`-and-restate-nothing discipline.

The tests below hold the wrap to three things:

* the `$ref` is *live*, not a restatement. A `checkpoint` that violates M1's frozen shape is
  rejected here, which is only true if the frozen document is really resolved through the registry
  rather than copied into this one and left to drift. `"properties" not in checkpoint` is asserted
  directly, exactly as `test_evidence_intake_schema.py` asserts it of `reference`.
* everything the frozen shape could not carry is here and is shaped: `claim_type` `$ref`s
  `catalog/vocabulary.yaml` (no local `enum` -- the rule `test_schema_conventions.py` enforces
  with no exemptions), the `chk-` identifier is the one `trial-execution-record.schema.json`'s
  `checkpoint_refs` and `evidence-intake-record.schema.json`'s `binding.checkpoint_ref` already
  fixed, and `evidence_refs`/`resolution_refs` are required-and-possibly-empty, not optional.
* the **grain** is refined on purpose. M1's shape is per-*test case* -- `test_case_ref` is required
  and no control-point field exists -- so `control_point_index` and `control_point` are what carry
  the per-control-point granularity the frozen document does not, and one test case yields one
  record per control point rather than one per case.

Two things are deliberately *not* here, and are tested as absences. No derived conflict answer is
storable: whether an unresolved pair still stands over the cited evidence is re-derived on every
read through `admissibility.precedence_with_resolutions`, for `admissibility.py`'s own reason -- a
stored verdict names a conclusion nothing recomputes. And nothing here asserts that a cited
identifier resolves to a record this session tracks (`checkpoint-unknown`, `evidence-unknown`,
`resolution-unknown`, `trial-unknown`): the service holds the manifest a document cannot see.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes

SCHEMA_NAME = "checkpoint-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"
OPERATOR_CHECKPOINT_PATH = SCHEMA_PATH.parent / "operator-checkpoint.schema.json"
INTAKE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-intake-record.schema.json"
TRIAL_SCHEMA_PATH = SCHEMA_PATH.parent / "trial-execution-record.schema.json"

VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"
OPERATOR_CHECKPOINT_ID = "tag:tarandevich.org,2026:xavet:assessment:operator-checkpoint:v1"

_CHK_ID = "chk-" + "0123456789abcdef" * 2
_TRIAL_REF = "tri-" + "b" * 32
_EVIDENCE_REF = "evi-" + "a" * 32
_RESOLUTION_REF = "res-" + "c" * 32
_ARTIFACT_DIGEST = "sha256:" + "ab" * 32


def _operator_checkpoint(status: str = "Pass") -> dict:
    """A valid M1 `operator-checkpoint`, whose `checkpoint_id` is this record's own
    `checkpoint_record_id`: one recorded act, one identifier, exactly as an intake's `intake_id` is
    also its wrapped `reference.id`."""
    return {
        "checkpoint_id": _CHK_ID,
        "test_case_ref": "TC-ARCH-EXPORT-001",
        "status": status,
        "performed_by": "par-operator-1",
        "timestamp": "2026-08-24T11:00:00Z",
    }


def _minimal_record(status: str = "Pass") -> dict:
    """The document `session checkpoint` commits: the frozen outcome, the session bindings, and the
    two citation arrays -- present and empty when the checkpoint cites nothing."""
    return {
        "checkpoint_record_id": _CHK_ID,
        "session_id": "ses-0001",
        "checkpoint": _operator_checkpoint(status),
        "trial_ref": _TRIAL_REF,
        "control_point_index": 0,
        "control_point": "the exported ARXML is written to the configured output path",
        "claim_type": "artifact-correctness",
        "evidence_refs": [],
        "resolution_refs": [],
        "recorded_by": "kta",
        "recorded_at": "2026-08-24T11:05:00Z",
    }


def _validate(record):
    return schema.validate_data(record, SCHEMA_NAME, source_label="<test checkpoint record>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The records the checkpoint verb actually writes
# --------------------------------------------------------------------------


def test_a_minimal_checkpoint_record_passes():
    result = _validate(_minimal_record())
    assert result.ok, result.format_report()


@pytest.mark.parametrize("status", ["Pass", "Fail", "Blocked", "N/A"])
def test_every_test_status_is_recordable(status):
    """The wrapper carries no verdict of its own: what the checkpoint concluded is M1's `status`,
    and all four members are recordable here. Which of them the *service* will refuse over an
    uncovered conflict (`checkpoint-conflict-unresolved`) is a rule about the session's evidence,
    which no document can see."""
    assert _validate(_minimal_record(status)).ok


def test_a_fully_populated_record_passes():
    """Every optional at once -- the subject digest a `subject-mismatch` resolution is verified
    against, cited evidence, a cited resolution, a superseded predecessor, and M1's own optional
    review, evidence refs and notes inside the frozen half."""
    record = _minimal_record("Blocked")
    record["subject_artifact_digest"] = _ARTIFACT_DIGEST
    record["evidence_refs"] = [_EVIDENCE_REF, "evi-" + "d" * 32]
    record["resolution_refs"] = [_RESOLUTION_REF]
    record["supersedes"] = "chk-" + "e" * 32
    record["checkpoint"]["evidence_refs"] = [_EVIDENCE_REF, "evi-" + "d" * 32]
    record["checkpoint"]["notes"] = "conflicting digests over the same export"
    record["checkpoint"]["review"] = {
        "reviewed_by": "par-assessor-1",
        "execution_independent": True,
    }
    result = _validate(record)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "checkpoint_record_id",
        "session_id",
        "checkpoint",
        "trial_ref",
        "control_point_index",
        "control_point",
        "claim_type",
        "evidence_refs",
        "resolution_refs",
        "recorded_by",
        "recorded_at",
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
        "checkpoint_record_id",
        "session_id",
        "checkpoint",
        "trial_ref",
        "control_point_index",
        "control_point",
        "claim_type",
        "subject_artifact_digest",
        "evidence_refs",
        "resolution_refs",
        "supersedes",
        "recorded_by",
        "recorded_at",
    }


def test_the_top_level_required_list_is_exactly_this_list():
    """The companion pin: `required` is a list, not a set, compared as one so a reorder-and-add
    cannot hide behind a set comparison."""
    assert _document()["required"] == [
        "checkpoint_record_id",
        "session_id",
        "checkpoint",
        "trial_ref",
        "control_point_index",
        "control_point",
        "claim_type",
        "evidence_refs",
        "resolution_refs",
        "recorded_by",
        "recorded_at",
    ]


def test_the_two_citation_arrays_are_required_and_may_be_empty():
    """Required-and-possibly-empty rather than optional, the treatment
    `trial-execution-record.schema.json` gives its own `evidence_refs` and `deviations`: a record
    that cites nothing and a record that forgot to say are different facts, and only the first is
    writable."""
    document = _document()
    assert "evidence_refs" in document["required"]
    assert "resolution_refs" in document["required"]
    assert "minItems" not in document["properties"]["evidence_refs"]
    assert "minItems" not in document["properties"]["resolution_refs"]
    assert _validate(_minimal_record()).ok


def test_unknown_top_level_property_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["conflicts"] = []
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_no_derived_conflict_answer_is_storable_on_the_record():
    """Whether an unresolved pair still stands over the cited evidence is re-derived on every read
    by `admissibility.precedence_with_resolutions` -- the writer and the read views call the same
    pure function so they cannot disagree -- and a later intake that puts the recorded base into
    conflict raises a `conflict-after-record` flag that is likewise derived and stored nowhere.
    The schema is where that is made unforgeable."""
    document = _document()
    for absent in ("conflicts", "unresolved", "admissibility", "governing", "verdict"):
        assert absent not in document["properties"]
    assert document["unevaluatedProperties"] is False


@pytest.mark.parametrize(
    ("field", "validator"),
    [
        # Which keyword refuses the empty string differs by field, and naming it is the point: a
        # bare "rejected" would pass on an unrelated rule.
        ("checkpoint_record_id", "pattern"),
        ("session_id", "minLength"),
        ("trial_ref", "minLength"),
        ("control_point", "minLength"),
        ("recorded_by", "minLength"),
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_field(field, validator):
    record = copy.deepcopy(_minimal_record())
    record[field] = ""
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["session_id", "trial_ref", "control_point", "recorded_by"])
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
    [[], "a checkpoint", 3, None, True],
    ids=lambda value: repr(value)[:20],
)
def test_a_record_that_is_not_a_json_object_is_rejected(document):
    """`type: object` at the root, pinned: without it a JSON *list* validates against a schema
    whose every constraint is about properties, and a reader that indexed it would raise rather
    than refuse."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_recorded_at_must_be_a_date_time():
    record = copy.deepcopy(_minimal_record())
    record["recorded_at"] = "this morning"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `checkpoint` -- M1's frozen shape, `$ref`ed whole and live
# --------------------------------------------------------------------------


def test_checkpoint_is_a_ref_to_m1s_frozen_schema_and_not_a_restatement():
    """The precedent, verbatim from `evidence-intake-record.schema.json`'s `reference`: the frozen
    document is carried whole so `test_status`'s closed set and M1's own required fields keep
    exactly one definition, and a change to the frozen document cannot silently fail to reach this
    one."""
    checkpoint = _document()["properties"]["checkpoint"]
    assert checkpoint["$ref"] == OPERATOR_CHECKPOINT_ID
    assert "properties" not in checkpoint
    assert "required" not in checkpoint


@pytest.mark.parametrize(
    "field", ["checkpoint_id", "test_case_ref", "status", "performed_by", "timestamp"]
)
def test_a_checkpoint_missing_one_of_m1s_required_fields_is_rejected(field):
    """The `$ref` is live rather than decorative: M1's own `required` list is what refuses this."""
    record = copy.deepcopy(_minimal_record())
    del record["checkpoint"][field]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_checkpoint_with_an_unknown_property_is_rejected():
    """M1's frozen document is `unevaluatedProperties: false`, and wrapping it must not open it --
    which is exactly why the session facts are added *beside* the frozen half rather than inside
    it."""
    record = copy.deepcopy(_minimal_record())
    record["checkpoint"]["control_point_index"] = 0
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_a_checkpoint_status_outside_the_vocabulary_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["checkpoint"]["status"] = "Probably"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_the_frozen_checkpoint_carries_no_control_point_and_no_session_bindings():
    """Stated as a test rather than as prose, because it is the argument for this record existing:
    M1's shape is per-*test case* and holds none of the session facts that make an outcome
    resolvable, so the wrapper adds them beside it and refines the grain to one record per control
    point."""
    frozen = json.loads(OPERATOR_CHECKPOINT_PATH.read_text(encoding="utf-8"))
    assert "test_case_ref" in frozen["required"]
    for absent in ("control_point_index", "control_point", "trial_ref", "claim_type"):
        assert absent not in frozen["properties"]
    assert frozen["unevaluatedProperties"] is False


def test_the_embedded_checkpoint_id_and_the_records_own_id_share_a_pattern():
    """They are the same id: one recorded act, one identifier, the rule `evidence-intake-record`
    already states for its `intake_id` and the wrapped `reference.id`. What a document can pin is
    that the shape is one shape -- the wrapper's `chk-` pattern is the one both citing schemas
    already fixed, and M1's `checkpoint_id` accepts exactly it -- while the *equality* is
    `checkpoint_service.record_checkpoint`'s to keep, because M1's frozen field is a
    `non_empty_string` and this document restates none of its fields."""
    document = _document()
    assert document["properties"]["checkpoint_record_id"]["$ref"] == "#/$defs/checkpoint_ref"

    frozen = json.loads(OPERATOR_CHECKPOINT_PATH.read_text(encoding="utf-8"))
    assert frozen["properties"]["checkpoint_id"] == {"$ref": "#/$defs/non_empty_string"}

    record = _minimal_record()
    assert record["checkpoint"]["checkpoint_id"] == record["checkpoint_record_id"]
    assert _validate(record).ok


# --------------------------------------------------------------------------
# The `chk-` namespace, inherited rather than chosen
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "checkpoint-1",
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "0" * 33,
        "chk-" + "A" * 32,
        "",
        "icp-" + "0" * 32,
        "chk-" + "0" * 32 + "\n",
        "chk-" + "0" * 32 + "\r\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_the_records_own_id_is_held_to_the_chk_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["checkpoint_record_id"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "A" * 32,
        "",
        "icp-" + "0" * 32,
        "chk-" + "0" * 32 + "\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_supersedes_is_held_to_the_chk_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["supersedes"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_supersedes_is_optional():
    """A re-record after a resolution is a **new** record carrying `supersedes`, never an edit of
    the blocked one: nothing here is ever deleted, and an earlier audit entry names the bytes of
    the record it supersedes."""
    record = copy.deepcopy(_minimal_record())
    assert "supersedes" not in record
    assert _validate(record).ok
    assert "supersedes" not in _document()["required"]


def test_the_chk_pattern_is_the_one_both_citing_schemas_already_fixed():
    """M3A-2a pinned `chk-` in `trial-execution-record.schema.json`'s `checkpoint_refs` and
    `evidence-intake-record.schema.json`'s `binding.checkpoint_ref` precisely so M3A-2b would
    *inherit* the prefix rather than choose one. A record whose own id matched a different pattern
    would be unreachable from either citation -- and narrowing a schema frozen at Release 0.1 to
    repair that is not available."""
    mine = _document()["$defs"]["checkpoint_ref"]["pattern"]
    trial = json.loads(TRIAL_SCHEMA_PATH.read_text(encoding="utf-8"))
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert mine == trial["$defs"]["checkpoint_ref"]["pattern"]
    assert mine == intake["$defs"]["checkpoint_ref"]["pattern"]
    assert mine == r"^(?![\s\S]*[\r\n])chk-[0-9a-f]{32}$"


def test_the_chk_namespace_is_disjoint_from_the_input_checkpoints():
    """`icp-` is the other namespace, and the disjointness is the whole guarantee: a trial's
    `checkpoint_refs` pointing at the session's manifest-backed input checkpoint would be
    meaningless, and separate prefixes make it unrepresentable rather than merely unlikely."""
    input_checkpoint = json.loads(
        (SCHEMA_PATH.parent / "input-checkpoint-record.schema.json").read_text(encoding="utf-8")
    )
    icp_pattern = input_checkpoint["$defs"]["input_checkpoint_ref"]["pattern"]
    chk_pattern = _document()["$defs"]["checkpoint_ref"]["pattern"]
    assert icp_pattern != chk_pattern
    assert "icp-" not in chk_pattern


# --------------------------------------------------------------------------
# The session bindings the frozen shape could not carry
# --------------------------------------------------------------------------


def test_the_claim_type_is_refed_rather_than_restated():
    assert _document()["properties"]["claim_type"]["$ref"] == f"{VOCABULARY_ID}#/$defs/claim_type"


@pytest.mark.parametrize("value", ["artifact-correctness", "state", "operation-executed"])
def test_every_claim_type_is_recordable(value):
    record = copy.deepcopy(_minimal_record())
    record["claim_type"] = value
    assert _validate(record).ok


def test_a_claim_type_outside_the_vocabulary_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["claim_type"] = "vibes"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_the_trial_ref_is_a_plain_non_empty_string():
    """Not pattern-constrained, for the reason `trial-execution-record.schema.json` gives for its
    own `trial_id` and `evidence-intake-record.schema.json` for its `binding.trial_ref`: a trial
    reference is resolved against the session's tracked trials (`trial-unknown`), and a schema that
    restated the identifier's shape would be a second place to change it -- one that the trial
    record's own id does not itself carry."""
    assert _document()["properties"]["trial_ref"]["$ref"] == "#/$defs/non_empty_string"
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert intake["$defs"]["binding"]["properties"]["trial_ref"]["$ref"] == (
        "#/$defs/non_empty_string"
    )


def test_a_control_point_index_is_a_non_negative_integer():
    record = copy.deepcopy(_minimal_record())
    record["control_point_index"] = 3
    assert _validate(record).ok


@pytest.mark.parametrize(
    ("value", "validator"),
    [
        (-1, "minimum"),
        ("0", "type"),
        (1.5, "type"),
        (None, "type"),
        ([0], "type"),
    ],
    ids=["negative", "string", "fractional", "null", "list"],
)
def test_a_control_point_index_that_is_not_a_non_negative_integer_is_rejected(value, validator):
    """The index addresses `test-case.schema.json`'s `control_points` array, which is
    `minItems: 1`, so 0 is the first control point and a negative index addresses nothing. Which
    indices actually exist is the service's question against the bound plan
    (`control-point-unknown`), because a document cannot see the plan."""
    record = copy.deepcopy(_minimal_record())
    record["control_point_index"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


def test_the_control_point_text_is_carried_verbatim_beside_its_index():
    """Both, not one: the index is what resolves against the bound plan, and the text is what makes
    the record readable without it -- the same reason a trial's `initial_state` carries the
    `developer_instructions_ref` beside the declaration id."""
    document = _document()
    assert document["properties"]["control_point"]["$ref"] == "#/$defs/non_empty_string"
    assert "control_point_index" in document["required"]
    assert "control_point" in document["required"]


# --------------------------------------------------------------------------
# `evidence_refs`, `resolution_refs` and the subject digest
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "evidence-1",
        "evi-",
        "evi-" + "0" * 31,
        "evi-" + "A" * 32,
        "",
        "evi-" + "0" * 32 + "\n",
        "\n" + "evi-" + "0" * 32,
    ],
)
def test_evidence_refs_reject_anything_but_the_evi_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["evidence_refs"] = [value]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_evi_pattern_matches_the_intake_records_exactly():
    """One prefix family, fixed once: this document cites intakes minted by `evidence-add`."""
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    mine = _document()["$defs"]["intake_ref"]["pattern"]
    assert mine == intake["$defs"]["intake_ref"]["pattern"]


def test_evidence_refs_as_a_bare_string_is_rejected():
    """`type: array` on `evidence_refs`, pinned: drop it and a bare string such as `evi-...` would
    satisfy `items` vacuously -- a string has no items for the keyword to look at -- which bypasses
    the `evi-` item pattern entirely rather than merely relaxing it. This is the exact case, not a
    stand-in for it."""
    record = copy.deepcopy(_minimal_record())
    record["evidence_refs"] = _EVIDENCE_REF
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_evidence_refs_as_an_object_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["evidence_refs"] = {"ref": _EVIDENCE_REF}
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "resolution-1",
        "res-",
        "res-" + "0" * 31,
        "res-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "res-" + "0" * 32 + "\n",
        "\n" + "res-" + "0" * 32,
    ],
)
def test_resolution_refs_reject_anything_but_the_res_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["resolution_refs"] = [value]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_res_pattern_is_fixed_here_for_the_record_task_4_adds():
    """The treatment M3A-2a gave `chk-`, applied one task early rather than one task late: the
    citation is written before the record it resolves to exists, so the prefix is fixed here and
    `evidence-resolution-record.schema.json` inherits it. The alternative -- leaving the citation
    open and narrowing it afterwards -- is a change to a schema frozen at Release 0.1."""
    assert (
        _document()["$defs"]["resolution_ref"]["pattern"] == r"^(?![\s\S]*[\r\n])res-[0-9a-f]{32}$"
    )


@pytest.mark.parametrize(
    "value",
    [
        "deadbeef",
        "sha256:",
        "sha256:" + "0" * 63,
        "sha256:" + "0" * 65,
        "sha256:" + "A" * 64,
        "sha256:" + "0" * 64 + "\n",
        "\n" + "sha256:" + "0" * 64,
    ],
)
def test_the_subject_artifact_digest_is_held_to_the_sha256_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["subject_artifact_digest"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_subject_artifact_digest_is_optional_and_is_what_a_resolution_is_verified_against():
    """Optional because not every claim is about an artifact -- a `state` or an
    `operation-executed` checkpoint has no subject digest to name -- and required *by the
    resolution*: `record_resolution` refuses a `subject-mismatch` basis when the cited checkpoint
    carries none (`resolution-basis-unsupported`), which is what makes that basis a fact the
    service checks rather than a preference it takes on trust."""
    assert "subject_artifact_digest" not in _document()["required"]
    record = copy.deepcopy(_minimal_record())
    record["subject_artifact_digest"] = _ARTIFACT_DIGEST
    assert _validate(record).ok


def test_the_subject_digest_is_the_same_shape_the_intakes_binding_carries():
    """It is compared against `binding.artifact_digest` when a resolution is verified, so the two
    must be one shape or the comparison is between spellings rather than between digests."""
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert (
        _document()["$defs"]["sha256_digest"]["pattern"]
        == intake["$defs"]["artifact_digest"]["pattern"]
    )


# --------------------------------------------------------------------------
# Conventions, closedness and the document's own identity
# --------------------------------------------------------------------------


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions.
    Restated here so the rule also fails in the module a reader of this record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"checkpoint record declares a local enum: {offending!r}"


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
    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:checkpoint-record:v1"
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_the_schema_is_declared_in_the_session_schema_inventory():
    """`_wheel_inventory.py`'s own rule: a set grows in the same task and the same commit that adds
    the file it names, and a session schema joins the shipped set through
    `EXPECTED_SESSION_SCHEMAS` -- never by growing `EXPECTED_SCHEMA_FILES`, whose count is pinned
    by three acceptance suites."""
    from tools.assessment.tests import _wheel_inventory

    assert SCHEMA_PATH.name in _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    assert SCHEMA_PATH.name not in _wheel_inventory.EXPECTED_SCHEMA_FILES
