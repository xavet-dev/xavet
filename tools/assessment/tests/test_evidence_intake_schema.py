"""`evidence-intake-record.schema.json`'s shape (M3A-2a).

The intake record exists because M1's `evidence-reference.schema.json` is frozen, closed
(`unevaluatedProperties: false`) and deliberately small: `{id, kind, locator, hash, collected_by,
collected_at}` is enough to point at an artifact reproducibly and **not** enough to decide
admissibility, which turns on claim type, source independence, integrity, completeness and binding
to the same trial, configuration, checkpoint and artifact digest. Four of those five facts have
nowhere to live in the frozen shape, so intake **wraps** the reference whole rather than extending
it -- and the tests below hold that wrapping to two things at once:

* the `$ref` is *live*, not a restatement. A `reference` that violates M1's frozen shape is
  rejected by this schema, which is only true if the reference really is resolved through the
  registry rather than copied into this document and left to drift.
* everything the frozen shape could not carry is here and is shaped: `source` and `completeness`
  `$ref` `catalog/vocabulary.yaml` (no local `enum` -- the rule `test_schema_conventions.py`
  enforces over every schema with no exemptions), and `binding` carries the roadmap's four binding
  dimensions with only the configuration baseline required.

Two absences are deliberate and are tested as such. `binding.trial_ref` is **optional**, because
`gate-observation.schema.json` requires non-empty `evidence_refs` on every G0-G5 observation and
those are session-level rather than per-trial: a required `trial_ref` in a schema frozen at Release
0.1 would have forced M3A-2b to change it. And `binding.checkpoint_ref` is shape-constrained and
existence-unchecked, for the reason `test-case.schema.json` gives its own `gates` array -- the
record it would resolve against does not exist yet.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.tests._schema_walk import _iter_nodes

SCHEMA_NAME = "evidence-intake-record"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"
REFERENCE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-reference.schema.json"

VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"
REFERENCE_ID = "tag:tarandevich.org,2026:xavet:assessment:evidence-reference:v1"

#: A checkpoint reference of the shape `binding.checkpoint_ref` accepts. No checkpoint record exists
#: in this milestone -- the shape is fixed now precisely so M3A-2b inherits the prefix.
_CHECKPOINT_REF = "chk-" + "0123456789abcdef" * 2
_ARTIFACT_DIGEST = "sha256:" + "ab" * 32


def _reference(kind: str = "exported-artifact") -> dict:
    """A valid M1 `evidence-reference`, whose `id` is the intake's own `intake_id`: one id, not
    two, because M3C's `finding.source_refs` would otherwise cite whichever half was nearest."""
    return {
        "id": "evi-" + "a" * 32,
        "kind": kind,
        "locator": "build/out.arxml",
        "hash": "sha256:" + "cd" * 32,
        "collected_by": "par-operator-1",
        "collected_at": "2026-08-23T09:10:00Z",
    }


def _minimal_intake(kind: str = "exported-artifact") -> dict:
    return {
        "intake_id": "evi-" + "a" * 32,
        "session_id": "ses-0001",
        "reference": _reference(kind),
        "object": "evi-" + "a" * 32,
        "source": "operator",
        "binding": {
            "configuration_baseline_declaration": "dec-" + "1" * 32,
        },
        "recorded_by": "kta",
        "recorded_at": "2026-08-23T09:10:00Z",
    }


def _log_intake() -> dict:
    intake = _minimal_intake("log")
    intake["completeness"] = "complete"
    return intake


def _validate(intake: dict):
    return schema.validate_data(intake, SCHEMA_NAME, source_label="<test intake>")


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# The records `evidence-add` actually writes
# --------------------------------------------------------------------------


def test_minimal_intake_passes():
    result = _validate(_minimal_intake())
    assert result.ok, result.format_report()


def test_a_fully_populated_intake_passes():
    """Every optional at once -- a trial binding, an artifact digest, a checkpoint reference, a
    superseded predecessor and a completeness qualifier."""
    intake = _log_intake()
    intake["binding"]["trial_ref"] = "tri-" + "b" * 32
    intake["binding"]["artifact_digest"] = _ARTIFACT_DIGEST
    intake["binding"]["checkpoint_ref"] = _CHECKPOINT_REF
    intake["supersedes"] = "evi-" + "c" * 32
    result = _validate(intake)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Required fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "intake_id",
        "session_id",
        "reference",
        "object",
        "source",
        "binding",
        "recorded_by",
        "recorded_at",
    ],
)
def test_every_required_top_level_field_is_required(field):
    intake = copy.deepcopy(_minimal_intake())
    del intake[field]
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_unknown_top_level_property_is_rejected():
    intake = copy.deepcopy(_minimal_intake())
    intake["admissibility"] = "Demonstrated"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_no_admissibility_verdict_is_storable_on_an_intake():
    """Admissibility is *derived on every read* and never stored -- storing it would create a
    second truth over facts that keep changing after intake. The schema is where that is made
    unforgeable, and `unevaluatedProperties: false` is what makes it so."""
    document = _document()
    assert "admissibility" not in document["properties"]
    assert "authority" not in document["properties"]
    assert document["unevaluatedProperties"] is False


@pytest.mark.parametrize(
    ("field", "validator"),
    [
        # Which keyword refuses the empty string differs by field, and naming it is the point: a
        # bare "rejected" would pass on an unrelated rule. `intake_id` `$ref`s `intake_ref`, whose
        # `pattern` cannot match `""`; the other three `$ref` `non_empty_string`, where `minLength`
        # is what does the work.
        ("intake_id", "pattern"),
        ("session_id", "minLength"),
        ("object", "minLength"),
        ("recorded_by", "minLength"),
    ],
)
def test_an_empty_string_is_rejected_for_every_non_empty_field(field, validator):
    intake = copy.deepcopy(_minimal_intake())
    intake[field] = ""
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == validator for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "document",
    [[], "an intake", 3, None, True],
    ids=lambda value: repr(value)[:20],
)
def test_a_record_that_is_not_a_json_object_is_rejected(document):
    """`type: object` at the root, pinned: without it a JSON *list* validates against a schema whose
    every constraint is about properties, and a reader that indexed it would raise rather than
    refuse. The service re-validates on every read precisely so a hand-made file is diagnosed."""
    result = _validate(document)
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()


def test_recorded_at_must_be_a_date_time():
    intake = copy.deepcopy(_minimal_intake())
    intake["recorded_at"] = "this morning"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "format" for issue in result.issues), result.format_report()


# --------------------------------------------------------------------------
# `reference` -- M1's frozen shape, `$ref`ed whole and live
# --------------------------------------------------------------------------


def test_reference_is_a_ref_to_m1s_frozen_schema_and_not_a_restatement():
    reference = _document()["properties"]["reference"]
    assert reference["$ref"] == REFERENCE_ID
    assert "properties" not in reference


@pytest.mark.parametrize("field", ["id", "kind", "locator", "hash", "collected_by", "collected_at"])
def test_a_reference_missing_one_of_m1s_required_fields_is_rejected(field):
    """The `$ref` is live: M1's `required` is what rejects these, from the other document."""
    intake = copy.deepcopy(_minimal_intake())
    del intake["reference"][field]
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_reference_with_an_unknown_property_is_rejected():
    """M1's `unevaluatedProperties: false` reaching through the `$ref` -- the frozen shape cannot be
    extended, which is the whole reason intake wraps it instead."""
    intake = copy.deepcopy(_minimal_intake())
    intake["reference"]["source"] = "operator"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_a_reference_kind_outside_the_vocabulary_is_rejected():
    intake = copy.deepcopy(_minimal_intake())
    intake["reference"]["kind"] = "vibes"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_a_reference_hash_off_the_sha256_pattern_is_rejected():
    intake = copy.deepcopy(_minimal_intake())
    intake["reference"]["hash"] = "sha256:deadbeef"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_frozen_reference_carries_no_admissibility_facts():
    """Stated as a test rather than as prose, because it is the argument for this schema existing:
    four of the five facts admissibility turns on have nowhere to live in M1's shape."""
    frozen = json.loads(REFERENCE_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert set(frozen["properties"]) == {
        "id",
        "kind",
        "locator",
        "hash",
        "collected_by",
        "collected_at",
    }
    assert frozen["unevaluatedProperties"] is False


# --------------------------------------------------------------------------
# `completeness`, required exactly when the reference is a `log`
# --------------------------------------------------------------------------


def test_a_log_with_completeness_passes():
    result = _validate(_log_intake())
    assert result.ok, result.format_report()


def test_a_log_without_completeness_is_rejected():
    intake = _log_intake()
    del intake["completeness"]
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_a_non_log_without_completeness_passes():
    intake = _minimal_intake("exported-artifact")
    assert "completeness" not in intake
    assert _validate(intake).ok


def test_a_non_log_may_still_carry_completeness():
    """Optional rather than forbidden outside `log`: a partial screenshot set is a real fact, and
    the rule the roadmap states is only that an *unqualified log* does not govern
    `operation-executed`."""
    intake = _minimal_intake("screenshot")
    intake["completeness"] = "partial"
    assert _validate(intake).ok


@pytest.mark.parametrize("value", ["complete", "partial", "unknown"])
def test_completeness_accepts_every_vocabulary_value(value):
    intake = _log_intake()
    intake["completeness"] = value
    assert _validate(intake).ok


def test_completeness_rejects_a_value_outside_the_vocabulary():
    intake = _log_intake()
    intake["completeness"] = "mostly"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_the_completeness_conditional_is_spelled_with_const_and_selects_on_reference_kind():
    conditional = next(
        entry
        for entry in _document()["allOf"]
        if "completeness" in entry.get("then", {}).get("required", [])
    )
    reference = conditional["if"]["properties"]["reference"]
    assert reference["properties"]["kind"]["const"] == "log"
    assert reference["required"] == ["kind"]
    assert conditional["if"]["required"] == ["reference"]
    assert conditional["then"]["required"] == ["completeness"]
    assert "else" not in conditional


# --------------------------------------------------------------------------
# `source` -- the fact precedence turns on
# --------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["sut", "operator", "independent-tool", "supplied"])
def test_source_accepts_every_vocabulary_value(value):
    intake = copy.deepcopy(_minimal_intake())
    intake["source"] = value
    assert _validate(intake).ok


def test_source_rejects_a_value_outside_the_vocabulary():
    intake = copy.deepcopy(_minimal_intake())
    intake["source"] = "developer"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()


def test_source_and_completeness_ref_the_vocabulary_rather_than_restating_it():
    properties = _document()["properties"]
    assert properties["source"]["$ref"] == f"{VOCABULARY_ID}#/$defs/evidence_source"
    assert properties["completeness"]["$ref"] == f"{VOCABULARY_ID}#/$defs/evidence_completeness"


def test_the_schema_declares_no_enum_anywhere():
    """`test_schema_conventions.py` enforces this over every schema with no exemptions.
    Restated here so the rule also fails in the module a reader of the intake record opens."""
    offending = [node for node in _iter_nodes(_document()) if "enum" in node]
    assert offending == [], f"intake record declares a local enum: {offending!r}"


# --------------------------------------------------------------------------
# `binding` -- the roadmap's four dimensions
# --------------------------------------------------------------------------


def test_binding_requires_the_configuration_baseline_declaration():
    intake = copy.deepcopy(_minimal_intake())
    del intake["binding"]["configuration_baseline_declaration"]
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_binding_rejects_an_empty_configuration_baseline_declaration():
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["configuration_baseline_declaration"] = ""
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_binding_trial_ref_is_optional_so_gate_level_evidence_is_recordable():
    """`gate-observation.schema.json` requires non-empty `evidence_refs` on every G0-G5 observation
    and those are session-level, not per-trial. A required `trial_ref` in a schema frozen at
    Release 0.1 would have forced M3A-2b to change it."""
    intake = copy.deepcopy(_minimal_intake())
    assert "trial_ref" not in intake["binding"]
    assert _validate(intake).ok
    assert "trial_ref" not in _document()["$defs"]["binding"]["required"]


def test_binding_trial_ref_is_a_non_empty_string_resolved_by_the_service():
    """Not pattern-constrained here, for the reason the trial record's own `evidence_refs` are not:
    the reference is resolved against the session's tracked trials (`trial-unknown`), and a schema
    restating the identifier's shape would be a second place to change it."""
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["trial_ref"] = "tri-" + "b" * 32
    assert _validate(intake).ok
    intake["binding"]["trial_ref"] = ""
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "minLength" for issue in result.issues), result.format_report()


def test_binding_rejects_an_unknown_property():
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["operator"] = "par-operator-1"
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "unevaluatedProperties" for issue in result.issues), (
        result.format_report()
    )


def test_binding_artifact_digest_accepts_the_sha256_pattern():
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["artifact_digest"] = _ARTIFACT_DIGEST
    assert _validate(intake).ok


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
def test_binding_artifact_digest_rejects_anything_but_the_sha256_pattern(value):
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["artifact_digest"] = value
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_artifact_digest_is_a_different_fact_from_the_references_hash():
    """A validator report *about* `out.arxml` is evidence whose own bytes hash one way and whose
    subject hashes another; an `artifact-correctness` claim binds on the subject. Nothing here
    relates the two, and that is the point."""
    intake = copy.deepcopy(_minimal_intake("report"))
    intake["binding"]["artifact_digest"] = _ARTIFACT_DIGEST
    assert intake["binding"]["artifact_digest"] != intake["reference"]["hash"]
    assert _validate(intake).ok


def test_binding_checkpoint_ref_accepts_the_chk_pattern_and_is_existence_unchecked():
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["checkpoint_ref"] = _CHECKPOINT_REF
    assert _validate(intake).ok
    assert (
        _document()["$defs"]["checkpoint_ref"]["pattern"] == r"^(?![\s\S]*[\r\n])chk-[0-9a-f]{32}$"
    )


@pytest.mark.parametrize(
    "value",
    [
        "checkpoint-1",
        "chk-",
        "chk-" + "0" * 31,
        "chk-" + "0" * 33,
        "chk-" + "A" * 32,
        "chk-" + "0" * 32 + "\n",
        "chk-" + "0" * 32 + "\r\n",
        "\n" + "chk-" + "0" * 32,
    ],
)
def test_binding_checkpoint_ref_rejects_anything_but_the_chk_pattern(value):
    intake = copy.deepcopy(_minimal_intake())
    intake["binding"]["checkpoint_ref"] = value
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_checkpoint_ref_pattern_matches_the_trial_records_exactly():
    """One prefix family, fixed once. M3A-2b inherits `chk-` from both documents rather than
    choosing one, because narrowing either pattern later would change a schema frozen here."""
    trial = json.loads(
        (SCHEMA_PATH.parent / "trial-execution-record.schema.json").read_text(encoding="utf-8")
    )
    assert (
        _document()["$defs"]["checkpoint_ref"]["pattern"]
        == trial["$defs"]["checkpoint_ref"]["pattern"]
    )


# --------------------------------------------------------------------------
# `supersedes` -- how evidence is corrected, since none is ever deleted
# --------------------------------------------------------------------------


def test_supersedes_is_optional():
    intake = copy.deepcopy(_minimal_intake())
    assert "supersedes" not in intake
    assert _validate(intake).ok
    assert "supersedes" not in _document()["required"]


def test_supersedes_accepts_the_evi_pattern():
    intake = copy.deepcopy(_minimal_intake())
    intake["supersedes"] = "evi-" + "c" * 32
    assert _validate(intake).ok


@pytest.mark.parametrize(
    "value",
    [
        "evidence-1",
        "evi-",
        "evi-" + "0" * 31,
        "evi-" + "0" * 33,
        "evi-" + "A" * 32,
        "",
        "evi-" + "0" * 32 + "\n",
        "evi-" + "0" * 32 + "\r\n",
        "\n" + "evi-" + "0" * 32,
    ],
)
def test_supersedes_rejects_anything_but_the_evi_pattern(value):
    intake = copy.deepcopy(_minimal_intake())
    intake["supersedes"] = value
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "value",
    [
        "evidence-1",
        "evi-",
        "evi-" + "0" * 31,
        "evi-" + "0" * 33,
        "evi-" + "A" * 32,
        "",
        "evi-" + "0" * 32 + "\n",
        "evi-" + "0" * 32 + "\r\n",
        "\n" + "evi-" + "0" * 32,
    ],
)
def test_the_records_own_intake_id_is_held_to_the_evi_pattern(value):
    """`intake_id` `$ref`s `intake_ref` exactly as `supersedes` does, and is held to it here rather
    than only through the id it is compared against: the record's *primary* identifier is what every
    citation of it resolves, and an id nothing constrains is one a hand-edited record can spell any
    way at all."""
    intake = copy.deepcopy(_minimal_intake())
    intake["intake_id"] = value
    intake["reference"]["id"] = value
    result = _validate(intake)
    assert not result.ok
    assert any(issue.validator == "pattern" for issue in result.issues), result.format_report()


def test_the_intake_ref_pattern_refuses_a_line_break_ahead_of_everything_else():
    """Python's `re` -- the engine `jsonschema` uses -- matches `$` before a trailing newline, so
    `^evi-[0-9a-f]{32}$` alone accepts `evi-...\\n`. The leading lookahead is what makes the
    anchored pattern actually anchor, in a schema this milestone freezes at Release 0.1."""
    assert _document()["$defs"]["intake_ref"]["pattern"] == r"^(?![\s\S]*[\r\n])evi-[0-9a-f]{32}$"
    assert (
        _document()["$defs"]["artifact_digest"]["pattern"]
        == r"^(?![\s\S]*[\r\n])sha256:[0-9a-f]{64}$"
    )


# --------------------------------------------------------------------------
# Closedness, and the document's own identity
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
        "tag:tarandevich.org,2026:xavet:assessment:evidence-intake-record:v1"
    )
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
