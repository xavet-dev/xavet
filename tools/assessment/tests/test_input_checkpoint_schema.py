r"""`input-checkpoint-record.schema.json`'s shape (M3A-2b).

The input checkpoint is the one M3A-2b record kind that does **not** wrap a frozen M1 document, and
the tests below are where that decision is held to its argument. M1's `operator-checkpoint` is a
pass/fail outcome *of one test case*: `test_case_ref` and `status` are both required and the shape
is `unevaluatedProperties: false`. An input checkpoint is a per-fact inventory *of a session* -- it
is about the bound bundle's `reference_input_manifest`, not about any test case, and it has no
`test_status` of its own. Forcing it into the frozen wrapper would mean fabricating a required
`test_case_ref` and a required `status` that mean nothing, so this document is authored from the
deliverable's own description in `docs/assessment-methodology.md` and `$ref`s M1's frozen
`input_checkpoint_state` vocabulary term for the one field M1 did define.

What the schema pins, and what it deliberately leaves to `input_checkpoint_service`, is the second
thing these tests hold:

* pinned here -- the manifest reference every fact was seeded from, the `icp-`/`evi-`/`sha256:`
  identifier shapes with the leading `(?![\s\S]*[\r\n])` guard M3A-2a's `checkpoint_ref`
  documents, the vocabulary `$ref`s (no local `enum`, the rule `test_schema_conventions.py`
  enforces with no exemptions), and that a `closed` record carries a `closed_at` while an
  `in-progress` one carries none -- the treatment `trial-execution-record.schema.json` gives its
  own lifecycle status, and for its stated reason: a record read out of an archive must be tellable
  well-formed from malformed without the service that wrote it.
* left to the service -- every `state`-conditional requirement (`expected_sut_id` or
  `mapping_rule`, `inspection_method`, `evidence_refs`, and `tolerance_claim` for
  `accepted-lossy`), because a per-item conditional cannot see the manifest the record must be
  *complete* against. The completeness rule is already in the service, and splitting one rule
  across two enforcement points would give it two spellings.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes

SCHEMA_NAME = "input-checkpoint-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"
OPERATOR_CHECKPOINT_PATH = SCHEMA_PATH.parent / "operator-checkpoint.schema.json"
INTAKE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-intake-record.schema.json"

VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"

_ICP_ID = "icp-" + "0123456789abcdef" * 2
_MANIFEST_HASH = "sha256:" + "ab" * 32
_FACT_DIGEST = "sha256:" + "cd" * 32
_EVIDENCE_REF = "evi-" + "a" * 32


def _seeded_fact() -> dict:
    """One fact as `input-checkpoint-start` seeds it: the manifest's four facts copied verbatim and
    **no observed state**. `input-fact` is what fills the rest in."""
    return {
        "canonical_id": "REQ-001",
        "layer": "requirements",
        "fact_kind": "requirement",
        "content_digest": _FACT_DIGEST,
    }


def _recorded_fact(state: str = "exact") -> dict:
    fact = _seeded_fact()
    fact.update(
        {
            "state": state,
            "expected_sut_id": "SUT::REQ_001",
            "inspection_method": "read back through the SUT's requirements table",
            "evidence_refs": [_EVIDENCE_REF],
            "recorded_by": "par-operator-1",
            "recorded_at": "2026-08-24T09:10:00Z",
        }
    )
    return fact


def _minimal_checkpoint() -> dict:
    """The document `input-checkpoint-start` commits: seeded, in progress, nothing observed."""
    return {
        "input_checkpoint_id": _ICP_ID,
        "session_id": "ses-0001",
        "manifest_ref": {
            "artifact": "reference_input_manifest",
            "content_hash": _MANIFEST_HASH,
            "reference_id": "epb-reference-input-1",
        },
        "status": "in-progress",
        "facts": [_seeded_fact()],
        "performed_by": "par-operator-1",
        "recorded_at": "2026-08-24T09:00:00Z",
    }


def _closed_checkpoint() -> dict:
    checkpoint = _minimal_checkpoint()
    checkpoint["status"] = "closed"
    checkpoint["facts"] = [_recorded_fact()]
    checkpoint["closed_at"] = "2026-08-24T10:00:00Z"
    return checkpoint


def _validate(checkpoint):
    return schema.validate_data(checkpoint, SCHEMA_NAME, source_label="<test input checkpoint>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The records the three verbs actually write
# --------------------------------------------------------------------------


def test_a_seeded_in_progress_checkpoint_passes():
    result = _validate(_minimal_checkpoint())
    assert result.ok, result.format_report()


def test_a_closed_fully_recorded_checkpoint_passes():
    result = _validate(_closed_checkpoint())
    assert result.ok, result.format_report()


def test_a_fully_populated_checkpoint_passes():
    """Every optional at once -- an `accepted-lossy` fact with its declared tolerance and the
    reasons of every gap sharing that claim pair, a mapping rule beside an expected id, notes, and
    a superseded predecessor."""
    checkpoint = _closed_checkpoint()
    fact = _recorded_fact("accepted-lossy")
    fact["mapping_rule"] = "canonical `REQ-<n>` maps to the SUT's `REQ_<n>`"
    fact["tolerance_claim"] = {"layer": "architecture", "operation": "export"}
    fact["tolerance_reasons"] = [
        "whole-model export drops compu-method units",
        "one-SWC export drops the same units",
    ]
    fact["notes"] = "unit suffix dropped, tolerated per the frozen bundle"
    checkpoint["facts"] = [fact]
    checkpoint["supersedes"] = "icp-" + "b" * 32
    result = _validate(checkpoint)
    assert result.ok, result.format_report()


def test_a_checkpoint_carries_one_entry_per_selected_fact():
    """Several facts is the ordinary case -- the manifest decides how many, and the record is the
    inventory of exactly those."""
    checkpoint = _minimal_checkpoint()
    second = _seeded_fact()
    second["canonical_id"] = "COMP-001"
    second["layer"] = "architecture"
    second["fact_kind"] = "component"
    checkpoint["facts"] = [_seeded_fact(), second]
    assert _validate(checkpoint).ok


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "input_checkpoint_id",
        "session_id",
        "manifest_ref",
        "status",
        "facts",
        "performed_by",
        "recorded_at",
    ],
)
def test_every_required_top_level_field_is_required(field):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    del checkpoint[field]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_the_top_level_property_set_is_exactly_this_set():
    """A schema that does not pin its own key set is a schema a later edit can widen silently: an
    optional property added beside these would satisfy `unevaluatedProperties: false` (it would be
    *evaluated*, by its own new subschema) and pass every existing test unnoticed. Read as a set
    because `properties` order is not itself a guarantee."""
    assert set(_document()["properties"].keys()) == {
        "input_checkpoint_id",
        "session_id",
        "manifest_ref",
        "status",
        "facts",
        "performed_by",
        "recorded_at",
        "closed_at",
        "supersedes",
    }


def test_the_top_level_required_list_is_exactly_this_list():
    """The companion pin: `required` is a list, not a set, and the schema's own order is what a
    diff would show, so it is compared as one rather than downgraded to a set that would hide a
    reorder-and-add."""
    assert _document()["required"] == [
        "input_checkpoint_id",
        "session_id",
        "manifest_ref",
        "status",
        "facts",
        "performed_by",
        "recorded_at",
    ]


def test_unknown_top_level_property_is_rejected():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["consequences"] = {"blocked_tests": []}
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_no_derived_consequence_is_storable_on_the_record():
    """A `missing` fact is a transfer/preparation `Fail` and an `uninspectable` required fact makes
    dependent tests `Blocked` -- both are computed on every read by `tools/assessment/
    input_checkpoint.py` and never stored, for `admissibility.py`'s reason: a stored consequence is
    a second source of truth that a later rule change silently contradicts. The schema is where
    that is made unforgeable."""
    document = _document()
    assert "consequences" not in document["properties"]
    assert "blocked_tests" not in document["properties"]
    assert document["unevaluatedProperties"] is False
    fact_properties = document["$defs"]["fact"]["properties"]
    assert "consequence" not in fact_properties
    assert "verdict" not in fact_properties


@pytest.mark.parametrize(
    ("field", "validator"),
    [
        # Which keyword refuses the empty string differs by field, and naming it is the point: a
        # bare "rejected" would pass on an unrelated rule.
        ("input_checkpoint_id", "pattern"),
        ("session_id", "minLength"),
        ("status", "minLength"),
        ("performed_by", "minLength"),
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_field(field, validator):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint[field] = ""
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["session_id", "status", "performed_by"])
@pytest.mark.parametrize("value", [None, 3, True], ids=["null", "number", "boolean"])
def test_a_non_string_value_is_rejected_for_every_non_empty_field(field, value):
    """`non_empty_string`'s own `type: "string"` is what refuses these. Widening it to
    `["string", "null"]` would let `null` sail straight through -- `minLength` does not apply to a
    non-string instance, so a `null` would satisfy the whole `$def` with nothing left to catch it.
    A number and a boolean are refused by the same `type` keyword and are worth pinning beside it
    so the fix cannot be `"string"` narrowed back to only exclude `null`."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint[field] = value
    result = _validate(checkpoint)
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
    than refuse. The service re-validates on every read precisely so a hand-made file is
    diagnosed."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["recorded_at", "closed_at"])
def test_every_timestamp_must_be_a_date_time(field):
    checkpoint = _closed_checkpoint()
    checkpoint[field] = "this morning"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_a_facts_recorded_at_must_be_a_date_time():
    checkpoint = _closed_checkpoint()
    checkpoint["facts"][0]["recorded_at"] = "just now"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `facts` -- the manifest's inventory, never an empty one
# --------------------------------------------------------------------------


def test_an_empty_facts_array_is_rejected():
    """A manifest that selects no facts cannot be checkpointed at all -- `input-checkpoint-start`
    refuses it -- so an empty inventory is a record no supported command sequence can produce."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"] = []
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


def test_facts_must_be_an_array():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"] = {"REQ-001": _seeded_fact()}
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["canonical_id", "layer", "fact_kind", "content_digest"])
def test_every_seeded_field_is_required_on_every_fact(field):
    """The four fields `input-checkpoint-start` copies verbatim out of `selected_facts[]`. They are
    required because a fact entry that does not say which manifest entry it answers is not an
    answer, and the completeness check has nothing to match on."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    del checkpoint["facts"][0][field]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_fact_with_an_unknown_property_is_rejected():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"][0]["payload_ref"] = "REQ-001"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_a_fact_that_is_not_an_object_is_rejected():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"] = ["REQ-001"]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "field",
    [
        "canonical_id",
        "expected_sut_id",
        "mapping_rule",
        "inspection_method",
        "recorded_by",
        "notes",
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_fact_field(field):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["mapping_rule"] = "a rule"
    fact["notes"] = "a note"
    fact[field] = ""
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# The vocabulary `$ref`s -- no member set is restated here
# --------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["exact", "accepted-lossy", "missing", "uninspectable"])
def test_state_accepts_every_input_checkpoint_state(value):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"] = [_recorded_fact(value)]
    if value == "accepted-lossy":
        checkpoint["facts"][0]["tolerance_claim"] = {
            "layer": "architecture",
            "operation": "export",
        }
        checkpoint["facts"][0]["tolerance_reasons"] = ["units are dropped on export"]
    assert _validate(checkpoint).ok


def test_state_rejects_a_value_outside_the_vocabulary():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["state"] = "roughly-right"
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_layer_and_fact_kind_reject_values_outside_the_vocabulary():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"][0]["layer"] = "middleware"
    checkpoint["facts"][0]["fact_kind"] = "vibes"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_a_tolerance_claim_operation_outside_the_vocabulary_is_rejected():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact("accepted-lossy")
    fact["tolerance_claim"] = {"layer": "architecture", "operation": "teleport"}
    fact["tolerance_reasons"] = ["units are dropped on export"]
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_the_vocabulary_terms_are_refed_rather_than_restated():
    fact = _document()["$defs"]["fact"]["properties"]
    assert fact["layer"]["$ref"] == f"{VOCABULARY_ID}#/$defs/sut_layer"
    assert fact["fact_kind"]["$ref"] == f"{VOCABULARY_ID}#/$defs/fact_kind"
    assert fact["state"]["$ref"] == f"{VOCABULARY_ID}#/$defs/input_checkpoint_state"
    claim = _document()["$defs"]["tolerance_claim"]["properties"]
    assert claim["layer"]["$ref"] == f"{VOCABULARY_ID}#/$defs/sut_layer"
    assert claim["operation"]["$ref"] == f"{VOCABULARY_ID}#/$defs/operation"


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions.
    Restated here so the rule also fails in the module a reader of this record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"input checkpoint record declares a local enum: {offending!r}"


# --------------------------------------------------------------------------
# `manifest_ref` -- what makes the control manifest-backed
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["artifact", "content_hash", "reference_id"])
def test_manifest_ref_requires_all_three_fields(field):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    del checkpoint["manifest_ref"][field]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_manifest_ref_names_the_reference_input_manifest_and_nothing_else():
    """Written with `const` rather than an `enum`: this names one of
    `plan_service.GENERATED_ARTIFACT_NAMES`, it does not restate that set. A checkpoint seeded from
    any other bound artifact would be an inventory of the wrong thing."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["manifest_ref"]["artifact"] = "assessment_plan"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "const" for issue in result.issues), result.format_report()
    assert (
        _document()["$defs"]["manifest_ref"]["properties"]["artifact"]["const"]
        == "reference_input_manifest"
    )


def test_manifest_ref_rejects_an_unknown_property():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["manifest_ref"]["path"] = "generated/reference_input_manifest.yaml"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


@pytest.mark.parametrize(
    "value",
    ["epb-reference-input-1", ["reference_input_manifest"]],
    ids=["string", "array"],
)
def test_manifest_ref_that_is_not_an_object_is_rejected(value):
    """`type: object` on `manifest_ref`, pinned: drop it and the three required-property checks
    below still fire against an object, but a bare string or an array in `manifest_ref`'s place
    would satisfy every one of them vacuously (`required` and `properties` do not apply to a
    non-object instance) and validate as a manifest reference that names no manifest at all."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["manifest_ref"] = value
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "deadbeef",
        "sha256:",
        "sha256:" + "0" * 63,
        "sha256:" + "0" * 65,
        "sha256:" + "A" * 64,
        # Python's `re` -- the engine `jsonschema` uses -- matches `$` before a trailing newline,
        # so `^...$` alone accepts a digest with a line break glued to it: a value that compares
        # unequal to the digest it claims to be, in a schema frozen at Release 0.1.
        "sha256:" + "0" * 64 + "\n",
        "sha256:" + "0" * 64 + "\r\n",
        "\n" + "sha256:" + "0" * 64,
    ],
)
def test_the_manifest_content_hash_is_held_to_the_sha256_pattern(value):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["manifest_ref"]["content_hash"] = value
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "deadbeef",
        "sha256:" + "0" * 63,
        "sha256:" + "A" * 64,
        "sha256:" + "0" * 64 + "\n",
        "\n" + "sha256:" + "0" * 64,
    ],
)
def test_a_facts_content_digest_is_held_to_the_same_sha256_pattern(value):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"][0]["content_digest"] = value
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_sha256_pattern_refuses_a_line_break_ahead_of_everything_else():
    assert (
        _document()["$defs"]["sha256_digest"]["pattern"]
        == r"^(?![\s\S]*[\r\n])sha256:[0-9a-f]{64}$"
    )


# --------------------------------------------------------------------------
# The `icp-` namespace, deliberately not `chk-`
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "input-checkpoint-1",
        "icp-",
        "icp-" + "0" * 31,
        "icp-" + "0" * 33,
        "icp-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "icp-" + "0" * 32 + "\n",
        "icp-" + "0" * 32 + "\r\n",
        "\n" + "icp-" + "0" * 32,
    ],
)
def test_the_records_own_id_is_held_to_the_icp_pattern(value):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["input_checkpoint_id"] = value
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "icp-",
        "icp-" + "0" * 31,
        "icp-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "icp-" + "0" * 32 + "\n",
        "\n" + "icp-" + "0" * 32,
    ],
)
def test_supersedes_is_held_to_the_icp_pattern(value):
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["supersedes"] = value
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_supersedes_is_optional():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    assert "supersedes" not in checkpoint
    assert _validate(checkpoint).ok
    assert "supersedes" not in _document()["required"]


def test_the_icp_pattern_refuses_a_line_break_ahead_of_everything_else():
    assert (
        _document()["$defs"]["input_checkpoint_ref"]["pattern"]
        == r"^(?![\s\S]*[\r\n])icp-[0-9a-f]{32}$"
    )


def test_the_input_checkpoint_namespace_is_disjoint_from_the_procedural_checkpoints():
    """`icp-` and `chk-` are two namespaces on purpose. A trial's `checkpoint_refs` pointing at the
    input checkpoint would be meaningless -- there is one per session and it is about the manifest
    rather than about any trial -- and sharing one namespace would make that meaningless reference
    *representable*. Separate prefixes make it unrepresentable, which is the cheaper guarantee."""
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    chk_pattern = intake["$defs"]["checkpoint_ref"]["pattern"]
    icp_pattern = _document()["$defs"]["input_checkpoint_ref"]["pattern"]
    assert icp_pattern != chk_pattern
    assert "chk-" not in icp_pattern
    assert "icp-" not in chk_pattern


# --------------------------------------------------------------------------
# `evidence_refs` -- the `evi-` ids the service existence-checks
# --------------------------------------------------------------------------


def test_evidence_refs_accept_the_evi_pattern():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    checkpoint["facts"] = [_recorded_fact()]
    checkpoint["facts"][0]["evidence_refs"] = [_EVIDENCE_REF, "evi-" + "b" * 32]
    assert _validate(checkpoint).ok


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
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["evidence_refs"] = [value]
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_an_empty_evidence_refs_array_is_rejected():
    """The methodology lists an evidence reference as an unconditional part of the record, so the
    array is absent while the fact is unrecorded and non-empty once it is. An empty list would be a
    third state meaning neither."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["evidence_refs"] = []
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


def test_the_evi_pattern_matches_the_intake_records_exactly():
    """One prefix family, fixed once: this document cites intakes minted by `evidence-add`."""
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert _document()["$defs"]["intake_ref"]["pattern"] == intake["$defs"]["intake_ref"]["pattern"]


def test_evidence_refs_as_a_bare_string_is_rejected():
    """`type: array` on `evidence_refs`, pinned: drop it and a bare string such as `evi-...` would
    satisfy `items`/`minItems` vacuously -- a string has no items for either keyword to look at --
    which bypasses the `evi-` item pattern entirely rather than merely relaxing it. This is the
    exact case, not a stand-in for it."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["evidence_refs"] = _EVIDENCE_REF
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_evidence_refs_as_an_object_is_rejected():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact()
    fact["evidence_refs"] = {"ref": _EVIDENCE_REF}
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `tolerance_claim` -- the claim pair of a frozen `coverage_gaps[]` entry
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["layer", "operation"])
def test_a_tolerance_claim_requires_both_halves_of_the_pair(field):
    """The frozen `coverage_gap` shape is `{claim: {layer, operation}, reason}` and carries no id,
    so the pair *is* the reference. Half a pair references nothing."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact("accepted-lossy")
    fact["tolerance_claim"] = {"layer": "architecture", "operation": "export"}
    fact["tolerance_reasons"] = ["units are dropped on export"]
    del fact["tolerance_claim"][field]
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_tolerance_claim_rejects_an_unknown_property():
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact("accepted-lossy")
    fact["tolerance_claim"] = {
        "layer": "architecture",
        "operation": "export",
        "reason": "units dropped",
    }
    fact["tolerance_reasons"] = ["units are dropped on export"]
    checkpoint["facts"] = [fact]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_tolerance_reasons_hold_every_matching_gaps_text_and_are_never_empty():
    """Several `coverage_gaps[]` entries may share one claim pair, and the record captures **all**
    of their `reason` texts verbatim so a reader sees the ambiguity instead of a precision the
    frozen contract cannot express."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    fact = _recorded_fact("accepted-lossy")
    fact["tolerance_claim"] = {"layer": "architecture", "operation": "export"}
    fact["tolerance_reasons"] = ["whole-model export drops units", "one-SWC export drops units"]
    checkpoint["facts"] = [fact]
    assert _validate(checkpoint).ok

    fact["tolerance_reasons"] = []
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()

    fact["tolerance_reasons"] = [""]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_the_state_conditional_rules_are_left_to_the_service():
    """A per-item conditional cannot see the manifest the record must be *complete* against, so the
    completeness rule is already in the service and the per-fact rules stay beside it rather than
    getting a second spelling here. The schema therefore accepts a fact shaped in ways
    `input_checkpoint_service` refuses -- `input-fact-invalid` and
    `input-fact-tolerance-invalid` are service refusals, not schema errors."""
    checkpoint = copy.deepcopy(_minimal_checkpoint())
    lossy = _seeded_fact()
    lossy["state"] = "accepted-lossy"  # no tolerance claim, no inspection method, no evidence
    checkpoint["facts"] = [lossy]
    assert _validate(checkpoint).ok
    assert _document()["$defs"]["fact"]["required"] == [
        "canonical_id",
        "layer",
        "fact_kind",
        "content_digest",
    ]


# --------------------------------------------------------------------------
# `status`, and the one conditional this document does pin
# --------------------------------------------------------------------------


def test_status_is_a_plain_string_whose_membership_is_python_side():
    """No `enum` in `schemas/*.json` (the repo-wide rule), and a *workbench* lifecycle status is
    not an assessment term either, so it does not belong in `catalog/vocabulary.yaml`. Membership
    is `assessment_session.INPUT_CHECKPOINT_STATUS_VALUES`, enforced on every read -- exactly the
    answer `assessment-session.schema.json` and `trial-execution-record.schema.json` both give."""
    status = _document()["properties"]["status"]
    assert status["$ref"] == "#/$defs/non_empty_string"
    assert "enum" not in status
    assert "const" not in status


def test_a_closed_checkpoint_without_a_closed_at_is_rejected():
    checkpoint = _closed_checkpoint()
    del checkpoint["closed_at"]
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_an_in_progress_checkpoint_carrying_a_closed_at_is_rejected():
    checkpoint = _minimal_checkpoint()
    checkpoint["closed_at"] = "2026-08-24T10:00:00Z"
    result = _validate(checkpoint)
    assert not result.ok
    assert any(issue.validator == "not" for issue in result.issues), result.format_report()


def test_the_lifecycle_conditional_is_spelled_with_const_and_selects_on_status():
    conditional = next(
        entry
        for entry in _document()["allOf"]
        if "closed_at" in entry.get("then", {}).get("required", [])
    )
    assert conditional["if"]["properties"]["status"]["const"] == "closed"
    assert conditional["if"]["required"] == ["status"]
    assert conditional["then"]["required"] == ["closed_at"]
    assert conditional["else"] == {"not": {"required": ["closed_at"]}}


# --------------------------------------------------------------------------
# Why this record does not wrap M1's frozen `operator-checkpoint`
# --------------------------------------------------------------------------


def test_the_frozen_operator_checkpoint_cannot_carry_a_per_fact_inventory():
    """Stated as a test rather than as prose, because it is the argument for this schema existing:
    M1's shape is a pass/fail outcome of one *test case*, with `test_case_ref` and `status` both
    required and the document closed. An input checkpoint is about the manifest and has no
    `test_status`, so wrapping would mean fabricating two required fields that mean nothing."""
    frozen = json.loads(OPERATOR_CHECKPOINT_PATH.read_text(encoding="utf-8"))
    assert "test_case_ref" in frozen["required"]
    assert "status" in frozen["required"]
    assert "facts" not in frozen["properties"]
    assert frozen["unevaluatedProperties"] is False


def test_this_document_refs_no_frozen_m1_record_shape():
    """The other half of the same argument: unlike `evidence-intake-record.schema.json`, this
    document `$ref`s nothing but `catalog/vocabulary.yaml` and its own `$defs`."""
    refs = {node["$ref"] for node in _iter_nodes(_document()) if "$ref" in node}
    assert not any(ref.startswith("tag:") and ":vocabulary:" not in ref for ref in refs), (
        f"the input checkpoint wraps no frozen record shape: {sorted(refs)!r}"
    )


# --------------------------------------------------------------------------
# Closedness, and the document's own identity
# --------------------------------------------------------------------------


def test_every_object_subschema_is_closed():
    """This repo's rule, restated over this document alone so the failure names it. `if`/`then`/
    `else` branch subschemas never carry `type: object` and are therefore not in scope, which is
    what lets the lifecycle conditional compose with `unevaluatedProperties: false` at the top."""
    document = _document()
    open_objects = [
        node
        for node in _iter_nodes(document)
        if node.get("type") == "object" and node.get("unevaluatedProperties") is not False
    ]
    assert open_objects == [], f"open object subschema(s): {open_objects!r}"


def test_the_schema_id_is_versioned_and_matches_its_filename():
    document = _document()
    assert document["$id"] == (
        "tag:tarandevich.org,2026:xavet:assessment:input-checkpoint-record:v1"
    )
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_the_schema_is_declared_in_the_session_schema_inventory():
    """`_wheel_inventory.py`'s own rule: a set grows in the same task and the same commit that adds
    the file it names, and a session schema joins the shipped set through
    `EXPECTED_SESSION_SCHEMAS` -- never by growing `EXPECTED_SCHEMA_FILES`, whose count is pinned
    by three acceptance suites."""
    from tools.assessment.tests import _wheel_inventory

    assert SCHEMA_PATH.name in _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    assert SCHEMA_PATH.name not in _wheel_inventory.EXPECTED_SCHEMA_FILES
