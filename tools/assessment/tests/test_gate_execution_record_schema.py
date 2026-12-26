r"""`gate-execution-record.schema.json`'s shape (M3A-2b).

`gates.evaluate_gate` and `gates.to_observation` have existed since M1, produce
`determination_basis: "executed"`, and have **no caller anywhere in the repository** -- they are
exercised only by `test_gates.py`. M3A's exit condition asks for the G0-G5 *execution* records, and
this record is the session-side wrapper that makes one storable: the observation whole, plus the
bindings that say which session it belongs to and which recorded control-point outcomes it rests on.

The tests below hold the wrap to three things:

* the `$ref` into M1's frozen `gate-observation.schema.json` is *live*, not a restatement. An
  observation that violates the frozen shape -- `evidence_refs: []`, a missing required field, an
  unknown property, a `dependent_tests` whose status is not `Blocked` -- is rejected here, which is
  only true if the frozen document is really resolved through the registry rather than copied into
  this one and left to drift. `"properties" not in observation` is asserted directly, exactly as
  `test_evidence_intake_schema.py` asserts it of `reference` and `test_checkpoint_record_schema.py`
  of `checkpoint`.
* the session bindings the frozen shape could not carry are here and are shaped: `session_id`,
  `checkpoint_refs` (required-and-possibly-empty, `chk-`-only), `recorded_by` and `recorded_at`, the
  last two distinct from the observation's own `performed_by` and `timestamp`.
* `determination_basis` is **not** re-pinned here. It is always `executed` on this record kind and
  the *service* asserts it, because a sibling `const` inside the wrap would restate a frozen field
  -- the one thing the `$ref`-and-restate-nothing discipline forbids.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes

SCHEMA_NAME = "gate-execution-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"
GATE_OBSERVATION_PATH = SCHEMA_PATH.parent / "gate-observation.schema.json"
CHECKPOINT_SCHEMA_PATH = SCHEMA_PATH.parent / "checkpoint-record.schema.json"
INTAKE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-intake-record.schema.json"

GATE_OBSERVATION_ID = "tag:tarandevich.org,2026:xavet:assessment:gate-observation:v1"

_GOB_ID = "gob-" + "0123456789abcdef" * 2
_CHK_REF = "chk-" + "b" * 32
_EVIDENCE_REF = "evi-" + "a" * 32


def _observation(triggered: bool = False) -> dict:
    """A valid M1 `gate-observation`, exactly as `gates.to_observation` emits one: the basis is
    `executed`, and `affected_scope`, `reason` and `evidence_refs` are required whether or not the
    gate triggered -- a passed gate must prove what scope was checked and on what basis."""
    return {
        "gate_id": "G3",
        "triggered": triggered,
        "determination_basis": "executed",
        "affected_scope": [
            {"use_case_id": "UC-EXPORT-01", "layer": "architecture", "operation": "export"}
        ],
        "primary_claim_effect": "reject" if triggered else "none",
        "reason": "every mandatory operation has an operator-invocable path",
        "evidence_refs": [_EVIDENCE_REF],
        "performed_by": "par-operator-1",
        "timestamp": "2026-08-24T12:30:00Z",
    }


def _minimal_record() -> dict:
    """The document `session gate` commits: the observation whole, and the session bindings beside
    it. `checkpoint_refs` is present and empty when the determination rests on no recorded
    control-point outcome -- G0's no-LLM-path check being the obvious one."""
    return {
        "gate_record_id": _GOB_ID,
        "session_id": "ses-0001",
        "observation": _observation(),
        "checkpoint_refs": [],
        "recorded_by": "kta",
        "recorded_at": "2026-08-24T12:35:00Z",
    }


def _validate(record):
    return schema.validate_data(record, SCHEMA_NAME, source_label="<test gate execution record>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The records the gate verb actually writes
# --------------------------------------------------------------------------


def test_a_minimal_gate_execution_record_passes():
    result = _validate(_minimal_record())
    assert result.ok, result.format_report()


@pytest.mark.parametrize("gate_id", ["G0", "G1", "G2", "G3", "G4", "G5"])
def test_every_gate_is_recordable(gate_id):
    """All six, including G0 -- which `evaluate_gate` refuses by design and
    `gates.evaluate_g0_executed` (added by this milestone) produces, because an executed G0 has no
    entry point today and a session records exactly one: an operator following the frozen no-LLM
    procedure and observing whether every applicable mandatory operation has an operator-invocable
    path."""
    record = copy.deepcopy(_minimal_record())
    record["observation"]["gate_id"] = gate_id
    assert _validate(record).ok, _validate(record).format_report()


def test_a_triggered_determination_resting_on_checkpoints_passes():
    """The bound case: a gate determination that rests on recorded control-point outcomes, carrying
    G4's structured `dependent_tests` effect and M1's optional review."""
    record = copy.deepcopy(_minimal_record())
    record["observation"] = _observation(triggered=True)
    record["observation"]["gate_id"] = "G4"
    # G4's own effect in `catalog/gates.yaml`, copied rather than invented: the claim effect is
    # `none` and the cap is what carries the consequence.
    record["observation"]["primary_claim_effect"] = "none"
    record["observation"]["decision_state_cap"] = "Exploratory only"
    record["observation"]["dependent_tests"] = {
        "refs": ["TC-ARCH-EXPORT-001"],
        "status": "Blocked",
    }
    record["observation"]["review"] = {
        "reviewed_by": "par-assessor-1",
        "execution_independent": True,
    }
    record["checkpoint_refs"] = [_CHK_REF, "chk-" + "c" * 32]
    result = _validate(record)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields and closedness
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "gate_record_id",
        "session_id",
        "observation",
        "checkpoint_refs",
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
        "gate_record_id",
        "session_id",
        "observation",
        "checkpoint_refs",
        "recorded_by",
        "recorded_at",
    }


def test_the_top_level_required_list_is_exactly_this_list():
    """The companion pin: `required` is a list, not a set, compared as one so a reorder-and-add
    cannot hide behind a set comparison. Every top-level property of this record happens to be
    required -- unlike its siblings, nothing here is optional -- so the two lists agree, and this
    still fails the moment either one grows or shrinks alone."""
    assert _document()["required"] == [
        "gate_record_id",
        "session_id",
        "observation",
        "checkpoint_refs",
        "recorded_by",
        "recorded_at",
    ]
    assert set(_document()["required"]) == set(_document()["properties"].keys())


def test_the_citation_array_is_required_and_may_be_empty():
    """Required-and-possibly-empty rather than optional, the treatment
    `trial-execution-record.schema.json` gives its own `evidence_refs` and `deviations` and
    `checkpoint-record.schema.json` its two citation arrays: a determination that rests on no
    recorded checkpoint and one whose citations were forgotten are different facts, and only the
    first is writable."""
    document = _document()
    assert "checkpoint_refs" in document["required"]
    assert "minItems" not in document["properties"]["checkpoint_refs"]
    assert _minimal_record()["checkpoint_refs"] == []
    assert _validate(_minimal_record()).ok


def test_unknown_top_level_property_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["verdict"] = "Reject"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


@pytest.mark.parametrize(
    ("field", "validator"),
    [
        ("gate_record_id", "pattern"),
        ("session_id", "minLength"),
        ("recorded_by", "minLength"),
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_field(field, validator):
    record = copy.deepcopy(_minimal_record())
    record[field] = ""
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["session_id", "recorded_by"])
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
    [[], "a gate record", 3, None, True],
    ids=lambda value: repr(value)[:20],
)
def test_a_record_that_is_not_a_json_object_is_rejected(document):
    """`type: object` at the root, pinned: without it a JSON *list* validates against a schema whose
    every constraint is about properties, and a reader that indexed it would raise rather than
    refuse."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_recorded_at_must_be_a_date_time():
    record = copy.deepcopy(_minimal_record())
    record["recorded_at"] = "sometime tuesday"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_the_recorder_and_the_performer_are_two_fields_and_two_facts():
    """`observation.performed_by` is who made the determination; `recorded_by` is who ran the
    recording act. The same two-facts-one-field distinction `performed_by`/`actor` already carries
    on every trial verb, and collapsing them would make an assessment record unable to say that an
    assessor recorded what an operator observed."""
    record = _minimal_record()
    assert record["recorded_by"] != record["observation"]["performed_by"]
    assert _validate(record).ok
    document = _document()
    assert "performed_by" not in document["properties"]
    assert "timestamp" not in document["properties"]


# --------------------------------------------------------------------------
# `observation` -- M1's frozen shape, `$ref`ed whole and live
# --------------------------------------------------------------------------


def test_observation_is_a_ref_to_m1s_frozen_schema_and_not_a_restatement():
    """The precedent, verbatim from `evidence-intake-record.schema.json`'s `reference` and
    `checkpoint-record.schema.json`'s `checkpoint`: the frozen document is carried whole so
    `gate_id`'s closed set, the `minItems` guarantees and M1's own required fields keep exactly one
    definition, and a change to the frozen document cannot silently fail to reach this one."""
    observation = _document()["properties"]["observation"]
    assert observation["$ref"] == GATE_OBSERVATION_ID
    assert "properties" not in observation
    assert "required" not in observation


@pytest.mark.parametrize(
    "field",
    [
        "gate_id",
        "triggered",
        "determination_basis",
        "affected_scope",
        "primary_claim_effect",
        "reason",
        "evidence_refs",
        "performed_by",
        "timestamp",
    ],
)
def test_an_observation_missing_one_of_m1s_required_fields_is_rejected(field):
    """The `$ref` is live rather than decorative: M1's own `required` list is what refuses this."""
    record = copy.deepcopy(_minimal_record())
    del record["observation"][field]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_an_observation_with_empty_evidence_refs_is_rejected():
    """M1 froze `evidence_refs` at `minItems: 1` and it stays that way: a **passed** gate must prove
    what scope was checked and on what basis, not only a rejected one. That the entries name intakes
    this session tracks is the service's question (`evidence-unknown`); that there is at least one
    is this frozen document's, reached live through the wrap."""
    record = copy.deepcopy(_minimal_record())
    record["observation"]["evidence_refs"] = []
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


def test_an_observation_with_an_empty_affected_scope_is_rejected():
    """The other `minItems: 1` M1 froze, and for the same reason: a determination that names no
    scope has not said what it was about."""
    record = copy.deepcopy(_minimal_record())
    record["observation"]["affected_scope"] = []
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "minItems" for issue in result.issues), result.format_report()


def test_an_observation_with_an_unknown_property_is_rejected():
    """M1's frozen document is `unevaluatedProperties: false`, and wrapping it must not open it --
    which is exactly why the session facts are added *beside* the frozen half rather than inside
    it."""
    record = copy.deepcopy(_minimal_record())
    record["observation"]["checkpoint_refs"] = [_CHK_REF]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_an_observation_gate_id_outside_the_vocabulary_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["observation"]["gate_id"] = "G6"
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_a_dependent_tests_status_other_than_blocked_is_rejected_through_the_wrap():
    """M1 pins G4's structured effect to `status: Blocked` with its own top-level `if`/`then` +
    `const`, and the wrap must not lose it -- a conditional that stopped firing once the document
    was embedded would be the silent drift the `$ref` exists to prevent."""
    record = copy.deepcopy(_minimal_record())
    record["observation"]["dependent_tests"] = {"refs": ["TC-1"], "status": "Fail"}
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "const" for issue in result.issues), result.format_report()


def test_the_determination_basis_is_not_re_pinned_by_this_document():
    """It is always `executed` on this record kind -- the kind *is* the G0-G5 execution records --
    and the **service** asserts it, because the only producers it calls (`gates.evaluate_gate` and
    `gates.evaluate_g0_executed`) hard-code it. A sibling `const` inside the wrap would restate a
    frozen field, which is the one thing the `$ref`-and-restate-nothing discipline forbids, and it
    would also be a second spelling of a guarantee `gates.py` already gives."""
    document = _document()
    assert document["properties"]["observation"] == {
        "$ref": GATE_OBSERVATION_ID,
        "description": document["properties"]["observation"]["description"],
    }
    assert "determination_basis" not in document["properties"]
    assert "allOf" not in document
    assert "if" not in document

    record = copy.deepcopy(_minimal_record())
    record["observation"]["determination_basis"] = "declared"
    assert _validate(record).ok


def test_the_frozen_observation_carries_no_session_bindings():
    """Stated as a test rather than as prose, because it is the argument for this record existing:
    M1's shape says which gate, whether it triggered, on what scope and with what effect, and holds
    none of the session facts that make such a determination resolvable."""
    frozen = json.loads(GATE_OBSERVATION_PATH.read_text(encoding="utf-8"))
    for absent in ("session_id", "checkpoint_refs", "recorded_by", "recorded_at"):
        assert absent not in frozen["properties"]
    assert frozen["unevaluatedProperties"] is False
    assert frozen["properties"]["evidence_refs"]["minItems"] == 1


# --------------------------------------------------------------------------
# The identifier namespaces
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "gate-1",
        "gob-",
        "gob-" + "0" * 31,
        "gob-" + "0" * 33,
        "gob-" + "A" * 32,
        "",
        "chk-" + "0" * 32,
        "res-" + "0" * 32,
        "gob-" + "0" * 32 + "\n",
        "gob-" + "0" * 32 + "\r\n",
        "\n" + "gob-" + "0" * 32,
    ],
)
def test_the_records_own_id_is_held_to_the_gob_pattern(value):
    record = copy.deepcopy(_minimal_record())
    record["gate_record_id"] = value
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_gob_namespace_is_its_own_and_is_disjoint_from_the_others():
    """A gate determination is neither a control-point outcome nor a resolution, and no citation
    written for one record kind may name another -- the same guarantee `icp-`/`chk-` separation
    gives inside the shared `checkpoints/` category, made unrepresentable rather than merely
    unlikely."""
    document = _document()
    own = document["$defs"]["gate_record_ref"]["pattern"]
    assert own == r"^(?![\s\S]*[\r\n])gob-[0-9a-f]{32}$"
    for foreign in ("chk-", "res-", "icp-", "evi-", "tri-"):
        assert foreign not in own


@pytest.mark.parametrize(
    "value",
    [
        "checkpoint-1",
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "A" * 32,
        "",
        "icp-" + "0" * 32,
        "gob-" + "0" * 32,
        "chk-" + "0" * 32 + "\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_checkpoint_refs_reject_anything_but_the_chk_pattern(value):
    """`icp-` included: the session's manifest-backed input checkpoint is an inventory of reference
    facts rather than an outcome a gate could rest on, and its consequences reach a gate through the
    tests they block rather than through a citation."""
    record = copy.deepcopy(_minimal_record())
    record["checkpoint_refs"] = [value]
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_checkpoint_refs_as_a_bare_string_is_rejected():
    """`type: array` on `checkpoint_refs`, pinned: drop it and a bare string such as `chk-...`
    would satisfy `items` vacuously -- a string has no items for the keyword to look at -- which
    bypasses the `chk-` item pattern entirely rather than merely relaxing it. This is the exact
    case, not a stand-in for it."""
    record = copy.deepcopy(_minimal_record())
    record["checkpoint_refs"] = _CHK_REF
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_checkpoint_refs_as_an_object_is_rejected():
    record = copy.deepcopy(_minimal_record())
    record["checkpoint_refs"] = {"ref": _CHK_REF}
    result = _validate(record)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_the_chk_pattern_matches_the_checkpoint_records_exactly():
    """One identifier, one spelling, across every document that names it -- this record cites
    checkpoints minted by `session checkpoint`."""
    mine = _document()["$defs"]["checkpoint_ref"]["pattern"]
    for path in (CHECKPOINT_SCHEMA_PATH, INTAKE_SCHEMA_PATH):
        other = json.loads(path.read_text(encoding="utf-8"))
        assert mine == other["$defs"]["checkpoint_ref"]["pattern"], path.name


def test_the_session_id_is_a_plain_non_empty_string():
    """The call every M3A record makes: the service compares it against `session.yaml` on every
    read, so a pattern here would be a second, weaker spelling of an exact check."""
    assert _document()["properties"]["session_id"]["$ref"] == "#/$defs/non_empty_string"


# --------------------------------------------------------------------------
# Conventions, closedness and the document's own identity
# --------------------------------------------------------------------------


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions.
    Restated here so the rule also fails in the module a reader of this record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"gate execution record declares a local enum: {offending!r}"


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
    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:gate-execution-record:v1"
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
    trial's, the intake's, both checkpoint kinds' and the resolution's."""
    from tools.assessment.workbench import assessment_session

    assert assessment_session.GATE_RECORD_SCHEMA_NAME == SCHEMA_NAME
    assert assessment_session.GATE_RECORD_ID_PREFIX == "gob-"
