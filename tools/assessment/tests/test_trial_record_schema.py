"""`trial-execution-record.schema.json`'s shape, and `TRIAL_STATUS_VALUES` (M3A-2a).

The trial record is the same two-faced contract every other document in this package carries: the
schema states what a well-formed record *is*, and Python states the parts a lexical schema cannot
see. Three of those parts are named in the schema's own description and are tested here only in the
negative -- that the schema deliberately does not express them:

* `status`'s closed membership is :data:`TRIAL_STATUS_VALUES`, because no `schemas/*.json` document
  in this repo may declare a JSON Schema `enum` and a workbench lifecycle status is not a frozen M1
  assessment term either. The `assessment-session.schema.json` precedent, followed verbatim.
* `test_case_ref` naming a test case that exists is the frozen plan of record's question
  (`test-case-unknown`), not this schema's.
* `actions[].sequence` being dense and 1-based is the service's, because a per-item constraint
  cannot see its siblings.

What the schema *does* pin, rather than leaving to the service, is the `closed`/`in-progress` split:
a closed record carries `final_state`, `closed_at` and may carry a `review`; an open one carries
none of the three. It is expressed as `if`/`then`/`else` + `const` -- the only spelling of a closed
membership the no-`enum` meta-test permits, and the one `gate-observation.schema.json` already uses
for its `dependent_tests.status` -- for that schema's own stated reason: a record read out of an
archive must be tellable well-formed from malformed without the service that wrote it.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes
from tools.assessment.workbench.assessment_session import (
    TRIAL_CLOSED_STATUS,
    TRIAL_IN_PROGRESS_STATUS,
    TRIAL_STATUS_VALUES,
)

SCHEMA_NAME = "trial-execution-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"

#: A checkpoint reference of the shape `checkpoint_refs` accepts: `chk-` + 32 lowercase hex. No
#: checkpoint record exists in this milestone -- the shape is fixed now precisely so M3A-2b inherits
#: the prefix instead of choosing one.
_CHECKPOINT_REF = "chk-" + "0123456789abcdef" * 2


def _minimal_in_progress_trial() -> dict:
    """A trial as `session trial-start` writes it: normalized, so every list is present, and
    empty."""
    return {
        "trial_id": "tri-" + "0" * 32,
        "session_id": "ses-0001",
        "test_case_ref": "TC-003",
        "status": TRIAL_IN_PROGRESS_STATUS,
        "initial_state": {
            "configuration_baseline_declaration": "dec-" + "1" * 32,
            "developer_instructions_declaration": "dec-" + "2" * 32,
            "developer_instructions_ref": "instructions/export-arxml.md",
        },
        "actions": [],
        "deviations": [],
        "evidence_refs": [],
        "checkpoint_refs": [],
        "performed_by": "par-operator-1",
        "started_at": "2026-08-23T09:00:00Z",
    }


def _action(sequence: int = 1) -> dict:
    return {
        "sequence": sequence,
        "action": "open the project in the IDE",
        "response": "project loaded, 0 warnings",
        "performed_by": "par-operator-1",
        "occurred_at": "2026-08-23T09:05:00Z",
        "evidence_refs": [],
    }


def _closed_trial() -> dict:
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["status"] = TRIAL_CLOSED_STATUS
    trial["actions"] = [_action(1), _action(2)]
    trial["final_state"] = {
        "observed": "project closed, workspace clean",
        "observed_at": "2026-08-23T09:30:00Z",
    }
    trial["closed_at"] = "2026-08-23T09:30:00Z"
    return trial


def _validate(trial: dict):
    return schema.validate_data(trial, SCHEMA_NAME, source_label="<test trial>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The two records this milestone's verbs actually write
# --------------------------------------------------------------------------


def test_minimal_in_progress_trial_passes():
    result = _validate(_minimal_in_progress_trial())
    assert result.ok, result.format_report()


def test_closed_trial_with_final_state_and_closed_at_passes():
    result = _validate(_closed_trial())
    assert result.ok, result.format_report()


def test_a_fully_populated_closed_trial_passes():
    """Every optional the three verbs can populate, at once -- notes, deviations, evidence refs, a
    review, and an action citing an intake."""
    trial = _closed_trial()
    trial["initial_state"]["notes"] = "clean checkout, no local modifications"
    trial["actions"][0]["notes"] = "menu path: File > Open"
    trial["actions"][1]["evidence_refs"] = ["evi-" + "a" * 32]
    trial["evidence_refs"] = ["evi-" + "a" * 32, "evi-" + "b" * 32]
    trial["deviations"] = [
        {
            "description": "step 4 skipped: menu item absent",
            "recorded_at": "2026-08-23T09:29:00Z",
            "performed_by": "par-operator-1",
            "sequence": 2,
        }
    ]
    trial["review"] = {"reviewed_by": "par-reviewer-1", "execution_independent": True}
    trial["checkpoint_refs"] = [_CHECKPOINT_REF]
    result = _validate(trial)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "trial_id",
        "session_id",
        "test_case_ref",
        "status",
        "initial_state",
        "actions",
        "deviations",
        "evidence_refs",
        "checkpoint_refs",
        "performed_by",
        "started_at",
    ],
)
def test_every_required_top_level_field_is_required(field):
    trial = copy.deepcopy(_minimal_in_progress_trial())
    del trial[field]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_the_four_lists_are_required_so_empty_has_one_spelling():
    """The record is *normalized*: an absent list and an empty one would be two spellings of
    "nothing recorded yet", and a reader would have to tell them apart for no gain. The
    parametrization above covers each one individually; this states why they are in it."""
    document = _document()
    for name in ("actions", "deviations", "evidence_refs", "checkpoint_refs"):
        assert name in document["required"]
        assert document["properties"][name]["type"] == "array"


def test_unknown_top_level_property_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["verdict"] = "Pass"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_empty_trial_id_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["trial_id"] = ""
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_empty_performed_by_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["performed_by"] = ""
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_started_at_must_be_a_date_time():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["started_at"] = "yesterday"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `status`: a plain string here, a Python-side membership
# --------------------------------------------------------------------------


def test_closed_at_must_be_a_date_time():
    trial = _closed_trial()
    trial["closed_at"] = "yesterday evening"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_an_actions_occurred_at_must_be_a_date_time():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [
        {
            "sequence": 1,
            "action": "open the project",
            "response": "it opened",
            "performed_by": "par-operator-1",
            "occurred_at": "this morning",
            "evidence_refs": [],
        }
    ]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "document",
    [[], "a trial", 3, None, True],
    ids=lambda value: repr(value)[:20],
)
def test_a_record_that_is_not_a_json_object_is_rejected(document):
    """`type: object` at the root, pinned: without it a JSON *list* validates against a schema whose
    every constraint is about properties, and a reader that indexed it would raise rather than
    refuse. The service re-validates on every read precisely so a hand-made file is diagnosed."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_review_rejects_an_unknown_property():
    """`unevaluatedProperties: false` on `review`, the shape M1's frozen records share: a fourth key
    smuggled in beside the pair would be an attestation this repository never defined."""
    trial = _closed_trial()
    trial["review"] = {
        "reviewed_by": "par-reviewer-1",
        "execution_independent": True,
        "organizationally_independent": True,
    }
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions. Restated
    here so the rule fails in this module too -- the one a reader of the trial record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"trial record declares a local enum: {offending!r}"


def test_status_is_a_plain_non_empty_string_whose_description_names_the_python_membership():
    document = _document()
    status = document["properties"]["status"]
    assert status["$ref"] == "#/$defs/non_empty_string"
    assert "TRIAL_STATUS_VALUES" in status["description"]
    assert "assessment_session.py" in status["description"]


def test_a_status_outside_the_python_membership_is_still_schema_valid():
    """The other half of the contract, stated as a test rather than left implicit: the schema
    deliberately cannot reject it, which is exactly why `TRIAL_STATUS_VALUES` is enforced on every
    read (`trial-invalid`)."""
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["status"] = "abandoned"
    assert trial["status"] not in TRIAL_STATUS_VALUES
    assert _validate(trial).ok


def test_an_empty_status_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["status"] = ""
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_trial_status_values_is_exactly_in_progress_and_closed():
    assert TRIAL_STATUS_VALUES == frozenset({"in-progress", "closed"})
    assert TRIAL_IN_PROGRESS_STATUS == "in-progress"
    assert TRIAL_CLOSED_STATUS == "closed"
    assert isinstance(TRIAL_STATUS_VALUES, frozenset)


def test_there_is_no_abandoned_trial_status():
    """Deliberate, and stated in the plan: a trial that went nowhere is closed with its deviations
    recorded. A status that erases it would be less true, not more convenient."""
    assert "abandoned" not in TRIAL_STATUS_VALUES


def test_a_trial_status_is_not_a_test_status():
    """`Pass`/`Fail`/`Blocked`/`N/A` belong to the checkpoint a trial feeds (M3A-2b); this record
    carries no verdict of any kind."""
    assert TRIAL_STATUS_VALUES.isdisjoint({"Pass", "Fail", "Blocked", "N/A"})


# --------------------------------------------------------------------------
# The `closed` conditional: `if`/`then`/`else` + `const`
# --------------------------------------------------------------------------


def test_closed_without_final_state_is_rejected():
    trial = _closed_trial()
    del trial["final_state"]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_closed_without_closed_at_is_rejected():
    trial = _closed_trial()
    del trial["closed_at"]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_in_progress_with_final_state_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["final_state"] = {
        "observed": "project closed",
        "observed_at": "2026-08-23T09:30:00Z",
    }
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "not" for issue in result.issues), result.format_report()


def test_in_progress_with_closed_at_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["closed_at"] = "2026-08-23T09:30:00Z"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "not" for issue in result.issues), result.format_report()


def test_the_conditional_is_spelled_with_const_and_selects_on_status():
    conditional = _document()["allOf"][0]
    assert conditional["if"]["properties"]["status"]["const"] == TRIAL_CLOSED_STATUS
    assert conditional["if"]["required"] == ["status"]
    assert set(conditional["then"]["required"]) == {"final_state", "closed_at"}


# --------------------------------------------------------------------------
# `final_state`
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["observed", "observed_at"])
def test_final_state_requires_both_of_its_fields(field):
    trial = _closed_trial()
    del trial["final_state"][field]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_final_state_rejects_an_unknown_property():
    trial = _closed_trial()
    trial["final_state"]["verdict"] = "Pass"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_final_state_observed_at_must_be_a_date_time():
    trial = _closed_trial()
    trial["final_state"]["observed_at"] = "later"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `review` -- optional, the M1 pair, and only on a closed record
# --------------------------------------------------------------------------


def test_review_is_optional_on_a_closed_trial():
    trial = _closed_trial()
    assert "review" not in trial
    assert _validate(trial).ok


def test_review_on_an_in_progress_trial_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["review"] = {"reviewed_by": "par-reviewer-1", "execution_independent": True}
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "not" for issue in result.issues), result.format_report()


@pytest.mark.parametrize("field", ["reviewed_by", "execution_independent"])
def test_review_requires_the_pair_m1s_records_carry(field):
    trial = _closed_trial()
    trial["review"] = {"reviewed_by": "par-reviewer-1", "execution_independent": True}
    del trial["review"][field]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_review_execution_independent_must_be_a_boolean():
    trial = _closed_trial()
    trial["review"] = {"reviewed_by": "par-reviewer-1", "execution_independent": "yes"}
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_a_self_review_is_schema_valid_and_therefore_recordable():
    """M1 Decision #9: a self-review is *recorded as non-independent*, never refused. The schema is
    not where that judgement lives -- `review.classify_independence` is."""
    trial = _closed_trial()
    trial["review"] = {"reviewed_by": trial["performed_by"], "execution_independent": False}
    assert _validate(trial).ok


def test_the_review_object_matches_operator_checkpoints_exactly():
    """The same required pair M1's checkpoint and gate records carry, so `resolve_attribution` takes
    it unchanged rather than growing a second shape to translate."""
    checkpoint_path = SCHEMA_PATH.parent / "operator-checkpoint.schema.json"
    checkpoint_review = json.loads(checkpoint_path.read_text(encoding="utf-8"))["$defs"]["review"]
    review = _document()["$defs"]["review"]
    assert set(review["properties"]) == set(checkpoint_review["properties"])
    assert sorted(review["required"]) == sorted(checkpoint_review["required"])
    assert review["properties"]["execution_independent"]["type"] == "boolean"


# --------------------------------------------------------------------------
# `initial_state`
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "configuration_baseline_declaration",
        "developer_instructions_declaration",
        "developer_instructions_ref",
    ],
)
def test_initial_state_requires_the_three_frozen_declaration_facts(field):
    trial = copy.deepcopy(_minimal_in_progress_trial())
    del trial["initial_state"][field]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_initial_state_notes_are_optional():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["initial_state"]["notes"] = "clean checkout"
    assert _validate(trial).ok


def test_initial_state_rejects_an_unknown_property():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["initial_state"]["baseline_hash"] = "sha256:" + "0" * 64
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


# --------------------------------------------------------------------------
# `actions`
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field", ["sequence", "action", "response", "performed_by", "occurred_at", "evidence_refs"]
)
def test_every_action_field_but_notes_is_required(field):
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    del trial["actions"][0][field]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_action_sequence_is_a_one_based_integer():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(0)]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minimum" for issue in result.issues), result.format_report()


def test_action_sequence_rejects_a_string():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    trial["actions"][0]["sequence"] = "1"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_a_sparse_sequence_is_schema_valid_because_density_is_the_services():
    """A per-item constraint cannot see its siblings, so `[1, 3]` passes here. The dense, 1-based
    invariant is enforced across the array by `trial_service.record_action`."""
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1), _action(3)]
    assert _validate(trial).ok


def test_an_action_may_name_a_different_operator_than_the_trial():
    """The methodology says the work may be split between several people, and that the protocol
    records who performed every action."""
    trial = copy.deepcopy(_minimal_in_progress_trial())
    second = _action(1)
    second["performed_by"] = "par-operator-2"
    trial["actions"] = [second]
    assert _validate(trial).ok


def test_action_rejects_an_unknown_property():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    trial["actions"][0]["status"] = "Pass"
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_an_empty_action_text_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    trial["actions"][0]["action"] = ""
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_an_empty_response_is_rejected():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    trial["actions"][0]["response"] = ""
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_action_evidence_refs_reject_an_empty_entry():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["actions"] = [_action(1)]
    trial["actions"][0]["evidence_refs"] = [""]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `deviations`
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["description", "recorded_at", "performed_by"])
def test_every_deviation_field_but_sequence_is_required(field):
    trial = _closed_trial()
    deviation = {
        "description": "step 4 skipped: menu item absent",
        "recorded_at": "2026-08-23T09:29:00Z",
        "performed_by": "par-operator-1",
    }
    del deviation[field]
    trial["deviations"] = [deviation]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_deviation_need_not_name_an_action():
    trial = _closed_trial()
    trial["deviations"] = [
        {
            "description": "the instruction set names a menu the SUT does not have",
            "recorded_at": "2026-08-23T09:29:00Z",
            "performed_by": "par-operator-1",
        }
    ]
    assert _validate(trial).ok


@pytest.mark.parametrize(
    ("value", "validator"),
    [(0, "minimum"), (-1, "minimum"), (1.5, "type"), ("1", "type"), (None, "type")],
    ids=lambda value: repr(value)[:20],
)
def test_a_deviation_sequence_is_a_one_based_integer(value, validator):
    """The `actions[].sequence` a deviation applies to, held to the same shape as the field it
    names -- the *action* equivalent is pinned, and an asymmetry here would be a constraint one
    hand-edited record could walk through."""
    trial = _closed_trial()
    trial["deviations"] = [
        {
            "description": "step 4 skipped",
            "recorded_at": "2026-08-23T09:29:00Z",
            "performed_by": "par-operator-1",
            "sequence": value,
        }
    ]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


def test_a_deviation_may_name_the_action_it_applies_to():
    trial = _closed_trial()
    trial["deviations"] = [
        {
            "description": "step 4 skipped",
            "recorded_at": "2026-08-23T09:29:00Z",
            "performed_by": "par-operator-1",
            "sequence": 1,
        }
    ]
    assert _validate(trial).ok


def test_a_deviations_recorded_at_must_be_a_date_time():
    trial = _closed_trial()
    trial["deviations"] = [
        {
            "description": "step 4 skipped",
            "recorded_at": "some time on Tuesday",
            "performed_by": "par-operator-1",
        }
    ]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


def test_deviation_rejects_an_unknown_property():
    trial = _closed_trial()
    trial["deviations"] = [
        {
            "description": "step 4 skipped",
            "recorded_at": "2026-08-23T09:29:00Z",
            "performed_by": "par-operator-1",
            "severity": "major",
        }
    ]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


# --------------------------------------------------------------------------
# `evidence_refs` and `checkpoint_refs`
# --------------------------------------------------------------------------


def test_evidence_refs_reject_an_empty_entry():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["evidence_refs"] = [""]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_checkpoint_refs_accept_the_chk_pattern():
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["checkpoint_refs"] = [_CHECKPOINT_REF]
    assert _validate(trial).ok


@pytest.mark.parametrize(
    "value",
    [
        "checkpoint-1",
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "0" * 33,
        "chk-" + "A" * 32,
        "CHK-" + "0" * 32,
        # A trailing newline: Python's `re` -- the engine `jsonschema` uses -- matches `$` before
        # one, so an id with a line break glued to it slips past `^...$` alone while comparing
        # unequal to the checkpoint it claims to name.
        "chk-" + "0" * 32 + "\n",
        "chk-" + "0" * 32 + "\r\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_checkpoint_refs_reject_anything_but_the_chk_pattern(value):
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["checkpoint_refs"] = [value]
    result = _validate(trial)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_checkpoint_refs_are_existence_unchecked():
    """No checkpoint record exists in this milestone. The reference is shape-constrained and nothing
    more -- the treatment, and the reason for it, that `test-case.schema.json` gives its `gates`
    array. M3A-2b adds the existence check without changing the shape."""
    trial = copy.deepcopy(_minimal_in_progress_trial())
    trial["checkpoint_refs"] = [_CHECKPOINT_REF]
    assert _validate(trial).ok
    assert (
        _document()["$defs"]["checkpoint_ref"]["pattern"] == r"^(?![\s\S]*[\r\n])chk-[0-9a-f]{32}$"
    )


# --------------------------------------------------------------------------
# Closedness, at every object level
# --------------------------------------------------------------------------


def test_every_object_subschema_is_closed():
    """This repo's rule, restated over this document alone so the failure names it. `if`/`then`
    branch subschemas never carry `type: object` and are therefore not in scope, which is what lets
    the conditional above compose with `unevaluatedProperties: false` at the top."""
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
        "tag:tarandevich.org,2026:xavet:assessment:trial-execution-record:v1"
    )
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
