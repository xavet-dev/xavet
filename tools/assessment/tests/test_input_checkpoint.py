"""`tools/assessment/input_checkpoint.py`'s completeness rules (M3A-2b).

The module is a **pure** one beside `admissibility.py`, `review.py` and `gates.py`: no I/O, no
workbench import, functions from recorded facts to answers. Nothing it produces is ever stored --
`input-checkpoint-record.schema.json` has no property a derived consequence could be written to, and
`unevaluatedProperties: false` is what makes that unforgeable rather than merely conventional -- for
`admissibility.py`'s reason, verbatim: a stored consequence is a second source of truth that a later
rule change silently contradicts, and M3C re-derives from the same function rather than trusting a
field.

So the tests below are the **rule table** and the implementation is what makes them hold:

* `seed_facts` reproducing the bound manifest's `selected_facts[]` in manifest order, copying the
  four seeded fields verbatim and nothing else, so two reads of one bundle seed byte-identical
  inventories;
* `unrecorded` naming every fact the operator has not answered -- which is the whole of what
  `input-checkpoint-close` refuses on -- with a value outside M1's frozen four counting as *not an
  answer* rather than as one;
* `fact_issues` as the per-fact table of `docs/assessment-methodology.md`'s own sentences: an
  inspection method and an evidence reference for every state including `exact`, the SUT-side
  identity as an id or the rule that produces it, and `accepted-lossy` "valid only when the loss and
  tolerance were declared before scope freeze" -- verified against the frozen manifest's
  `coverage_gaps[]` rather than taken on trust;
* `consequences` deriving only the two statements the methodology makes -- a `missing` fact is a
  transfer/preparation `Fail`, an `uninspectable` fact leaves dependent tests `Blocked` -- and
  deriving **no** verdict for the states it says nothing about, because a criterion verdict is M3C's
  and a checkpoint status is the assessor's;
* every function **never raising for content**, because it runs inside a read path over untrusted
  root content and an escaping `KeyError` would reach the CLI as exit 3 -- the code
  reserved for a genuine programming bug -- for a document somebody hand-edited.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from tools.assessment import input_checkpoint
from tools.assessment.catalog import render
from tools.assessment.input_checkpoint import (
    Consequences,
    consequences,
    declared_tolerance_reasons,
    fact_issues,
    seed_facts,
    unrecorded,
)
from tools.assessment.tests import _wheel_inventory

MODULE_PATH = Path(input_checkpoint.__file__).resolve()

DIGEST_ONE = "sha256:" + "11" * 32
DIGEST_TWO = "sha256:" + "22" * 32
DIGEST_THREE = "sha256:" + "33" * 32
DIGEST_FOUR = "sha256:" + "44" * 32

INTAKE_A = "evi-" + "a" * 32
INTAKE_B = "evi-" + "b" * 32


def _selected_fact(
    canonical_id: str = "REQ-001",
    *,
    layer: str = "requirements",
    fact_kind: str = "requirement",
    content_digest: str = DIGEST_ONE,
    payload_ref: str = "REQ-001",
) -> dict:
    """One `selected_facts[]` entry of a `reference-input-manifest`, in its frozen M2b2 shape."""
    return {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "content_digest": content_digest,
        "payload_ref": payload_ref,
    }


def _manifest(*selected, coverage_gaps=()) -> dict:
    """A `reference-input-manifest` reduced to the two arrays this module reads.

    The other eight required fields are omitted deliberately: this module is handed the parsed
    document `bound_plan.read_bound_artifact` returns, and asserting against a manifest that
    carries only what the rules consult is what keeps a later field addition from silently becoming
    an input here.
    """
    return {
        "selected_facts": list(selected) if selected else [_selected_fact()],
        "coverage_gaps": list(coverage_gaps),
    }


def _gap(layer: str, operation: str, reason: str) -> dict:
    """One `coverage_gaps[]` entry, in M2's frozen `{claim: {layer, operation}, reason}` shape."""
    return {"claim": {"layer": layer, "operation": operation}, "reason": reason}


def _recorded_fact(
    canonical_id: str = "REQ-001",
    *,
    state: str = "exact",
    **overrides,
) -> dict:
    """A seeded fact with the fields `input-fact` writes, less whatever the caller removes.

    `overrides` set to `None` remove a field, so a table row reads as the one thing it is missing.
    """
    fact = {
        "canonical_id": canonical_id,
        "layer": "requirements",
        "fact_kind": "requirement",
        "content_digest": DIGEST_ONE,
        "state": state,
        "expected_sut_id": "SUT::REQ-001",
        "inspection_method": "read the SUT requirement table",
        "evidence_refs": [INTAKE_A],
        "recorded_by": "P-01",
        "recorded_at": "2026-08-24T10:00:00Z",
    }
    if state == input_checkpoint.STATE_ACCEPTED_LOSSY:
        fact["tolerance_claim"] = {"layer": "architecture", "operation": "export"}
        fact["tolerance_reasons"] = ["the SUT exports one SWC at a time"]
    fact.update(overrides)
    return {key: value for key, value in fact.items() if value is not None}


#: The manifest that declares the tolerance `_recorded_fact` claims for `accepted-lossy`.
TOLERANT_MANIFEST = _manifest(
    _selected_fact(),
    coverage_gaps=[_gap("architecture", "export", "the SUT exports one SWC at a time")],
)


def _checkpoint(*facts, status: str = "in-progress") -> dict:
    """An `input-checkpoint-record` reduced to what this module reads."""
    return {"status": status, "facts": list(facts)}


# --------------------------------------------------------------------------
# `seed_facts` -- the manifest decides what must be answered
# --------------------------------------------------------------------------


def test_seed_facts_produces_one_entry_per_selected_fact_in_manifest_order():
    """ "Manifest-backed" is this: the inventory is the manifest's list, not a list the operator
    assembled, and it arrives in the order the frozen bundle carries."""
    manifest = _manifest(
        _selected_fact("REQ-003", content_digest=DIGEST_THREE),
        _selected_fact("REQ-001", content_digest=DIGEST_ONE),
        _selected_fact("REQ-002", content_digest=DIGEST_TWO),
    )

    seeded = seed_facts(manifest)

    assert [fact["canonical_id"] for fact in seeded] == ["REQ-003", "REQ-001", "REQ-002"]


def test_seed_facts_copies_the_four_seeded_fields_verbatim_and_nothing_else():
    """The four fields the record carries so it is readable without the manifest -- and `payload_ref`
    is not one of them: it names an entry of the reference-input *payload*, which is a fact about the
    published bundle rather than about what the operator observed."""
    manifest = _manifest(
        _selected_fact(
            "ARC-007",
            layer="architecture",
            fact_kind="component",
            content_digest=DIGEST_TWO,
            payload_ref="ARC-007",
        )
    )

    (seeded,) = seed_facts(manifest)

    assert seeded == {
        "canonical_id": "ARC-007",
        "layer": "architecture",
        "fact_kind": "component",
        "content_digest": DIGEST_TWO,
    }
    assert input_checkpoint.SEEDED_FACT_FIELDS == (
        "canonical_id",
        "layer",
        "fact_kind",
        "content_digest",
    )


def test_seed_facts_carries_no_observed_state():
    """Absence is what `input-checkpoint-close` reads as "unanswered", so a seeded entry must carry
    no `state` -- not a null and not an "unknown" member, either of which would be a third state
    meaning neither."""
    (seeded,) = seed_facts(_manifest())

    assert "state" not in seeded
    assert set(seeded) == set(input_checkpoint.SEEDED_FACT_FIELDS)


def test_seed_facts_is_stable_across_two_reads_of_one_bundle():
    """Two reads of an unchanged bundle seed byte-identical inventories, which is what a record whose
    consequences are re-derived on every read has to guarantee."""
    manifest = _manifest(
        _selected_fact("REQ-001"),
        _selected_fact("REQ-002", content_digest=DIGEST_TWO),
    )

    assert seed_facts(manifest) == seed_facts(manifest)


def test_seed_facts_returns_fresh_mutable_entries_the_caller_owns():
    """The service fills these in place as `input-fact` runs, so two calls must not share a dict --
    and a seeded entry must not alias the manifest's own, or filling one would edit the bound plan of
    record in memory."""
    manifest = _manifest(_selected_fact("REQ-001"))

    first = seed_facts(manifest)
    second = seed_facts(manifest)
    first[0]["state"] = input_checkpoint.STATE_EXACT

    assert "state" not in second[0]
    assert "state" not in manifest["selected_facts"][0]


# --------------------------------------------------------------------------
# `seed_facts` over content the rules cannot make out
# --------------------------------------------------------------------------


def test_seed_facts_reports_a_manifest_with_no_selected_facts_as_an_empty_inventory():
    """A manifest that selects nothing cannot be checkpointed -- `input-checkpoint-start` refuses it
    and the record's own `minItems: 1` refuses the document -- so the answer here is an empty list
    rather than a raise."""
    assert seed_facts({"selected_facts": [], "coverage_gaps": []}) == []
    assert seed_facts({"coverage_gaps": []}) == []


def test_seed_facts_never_raises_for_a_manifest_whose_shape_cannot_be_made_out():
    for manifest in (
        None,
        "a manifest",
        7,
        [],
        {"selected_facts": "REQ-001"},
        {"selected_facts": 3},
    ):
        assert seed_facts(manifest) == []


def test_seed_facts_does_not_shorten_the_manifest_when_an_entry_cannot_be_read():
    """A `selected_facts[]` entry this function cannot read yields an entry it cannot fill, never a
    silently shorter inventory: the record's own schema then refuses the document, which is
    fail-closed, where dropping the entry would quietly answer a manifest with fewer facts than it
    selects."""
    manifest = {
        "selected_facts": [_selected_fact("REQ-001"), "not a mapping", _selected_fact("REQ-002")],
        "coverage_gaps": [],
    }

    seeded = seed_facts(manifest)

    assert len(seeded) == 3
    assert seeded[1] == {}
    assert [fact.get("canonical_id") for fact in seeded] == ["REQ-001", None, "REQ-002"]


def test_seed_facts_copies_only_the_seeded_fields_a_partial_entry_carries():
    """The same fail-closed shape one field down: what is there is copied, what is not is left
    absent, and the record's `required` list is what refuses the result."""
    manifest = {
        "selected_facts": [{"canonical_id": "REQ-001", "layer": "requirements"}],
        "coverage_gaps": [],
    }

    assert seed_facts(manifest) == [{"canonical_id": "REQ-001", "layer": "requirements"}]


# --------------------------------------------------------------------------
# `unrecorded` -- what `input-checkpoint-close` refuses on
# --------------------------------------------------------------------------


def test_unrecorded_names_every_seeded_fact_of_a_freshly_started_checkpoint():
    manifest = _manifest(_selected_fact("REQ-001"), _selected_fact("REQ-002"))
    checkpoint = _checkpoint(*seed_facts(manifest))

    assert unrecorded(checkpoint) == ("REQ-001", "REQ-002")


def test_unrecorded_names_only_the_facts_still_unanswered_in_record_order():
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001"),
        {
            "canonical_id": "REQ-002",
            "layer": "requirements",
            "fact_kind": "requirement",
            "content_digest": DIGEST_TWO,
        },
        _recorded_fact(
            "REQ-003",
            state=input_checkpoint.STATE_MISSING,
            expected_sut_id=None,
            mapping_rule="canonical id, uppercased",
        ),
        {
            "canonical_id": "REQ-004",
            "layer": "requirements",
            "fact_kind": "requirement",
            "content_digest": DIGEST_FOUR,
        },
    )

    assert unrecorded(checkpoint) == ("REQ-002", "REQ-004")


def test_unrecorded_is_empty_once_every_fact_carries_a_state():
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001"),
        _recorded_fact("REQ-002", state=input_checkpoint.STATE_UNINSPECTABLE),
    )

    assert unrecorded(checkpoint) == ()


def test_a_state_outside_m1s_frozen_four_is_not_an_answer():
    """Fail-closed, and the reason is that `state` `$ref`s M1's frozen `input_checkpoint_state`: a
    value outside those four is not one of the things the methodology says an operator can observe,
    so it cannot discharge the fact. `input-checkpoint-close` refuses, rather than closing an
    inventory over a word nothing defines."""
    for state in ("", "Exact", "exact ", "recorded", "unknown", None, 7, True, ["exact"]):
        checkpoint = _checkpoint(_recorded_fact("REQ-001", state=state))

        assert unrecorded(checkpoint) == ("REQ-001",), state


def test_unrecorded_names_an_unreadable_entry_positionally():
    """A fact whose shape cannot be made out has no `canonical_id` to be named by, and leaving it
    unnamed would let a close succeed over an entry nobody answered. The positional label is a
    diagnostic, not a contract field: it is stable, it is derived from nothing an editor controls,
    and it is exactly what `input-checkpoint-incomplete` needs in order to name every one."""
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001"),
        "not a mapping",
        {"layer": "requirements"},
    )

    assert unrecorded(checkpoint) == ("facts[1]", "facts[2]")


def test_unrecorded_never_raises_for_a_checkpoint_whose_shape_cannot_be_made_out():
    for checkpoint in (None, "a checkpoint", 7, [], {}, {"facts": None}, {"facts": "REQ-001"}):
        assert unrecorded(checkpoint) == ()


# --------------------------------------------------------------------------
# `fact_issues` -- the per-fact table, one row per methodology sentence
# --------------------------------------------------------------------------


def test_a_fully_recorded_fact_of_every_state_has_no_issues():
    for state in sorted(input_checkpoint.INPUT_CHECKPOINT_STATES):
        assert fact_issues(_recorded_fact(state=state), manifest=TOLERANT_MANIFEST) == (), state


def test_the_inspection_method_is_required_for_every_state_including_exact():
    """The methodology lists the inspection method unconditionally, `exact` included, because "we
    looked and it was there" is not reproducible unless it says how it was looked at."""
    for state in sorted(input_checkpoint.INPUT_CHECKPOINT_STATES):
        for absent in (None, "", 7):
            fact = _recorded_fact(state=state, inspection_method=absent)
            if absent is None:
                assert "inspection_method" not in fact

            assert input_checkpoint.REASON_INSPECTION_METHOD_MISSING in fact_issues(
                fact, manifest=TOLERANT_MANIFEST
            ), (state, absent)


def test_an_evidence_reference_is_required_for_every_state_including_missing():
    """`missing` is the one state where the reference may reasonably be a note rather than an
    artifact -- and a note is still an intake. Nothing here restricts the *kind*: "screenshots and
    developer assertions may support procedural evidence but cannot prove machine-readable semantic
    completeness" is a **precedence** statement, which `admissibility.py` already implements."""
    for state in sorted(input_checkpoint.INPUT_CHECKPOINT_STATES):
        for absent in (None, [], "", INTAKE_A, [""], [7], {}):
            issues = fact_issues(
                _recorded_fact(state=state, evidence_refs=absent), manifest=TOLERANT_MANIFEST
            )

            assert input_checkpoint.REASON_EVIDENCE_REFS_MISSING in issues, (state, absent)

    assert (
        fact_issues(_recorded_fact(evidence_refs=[INTAKE_A, INTAKE_B]), manifest=TOLERANT_MANIFEST)
        == ()
    )


def test_the_sut_side_identity_may_be_an_id_or_the_rule_that_produces_it():
    """The methodology's identity policy: exact names are required only where the test makes naming
    part of the oracle, and otherwise the developer provides a one-to-one canonical-to-SUT mapping at
    the input checkpoint. So a record may name the id, or name the rule -- and **both together is not
    a contradiction**: a rule and the id it produced for this fact are different facts, which is what
    `input-checkpoint-record.schema.json`'s own `mapping_rule` description already states."""
    only_id = _recorded_fact(mapping_rule=None)
    only_rule = _recorded_fact(expected_sut_id=None, mapping_rule="canonical id, uppercased")
    both = _recorded_fact(mapping_rule="canonical id, uppercased")

    assert fact_issues(only_id, manifest=TOLERANT_MANIFEST) == ()
    assert fact_issues(only_rule, manifest=TOLERANT_MANIFEST) == ()
    assert fact_issues(both, manifest=TOLERANT_MANIFEST) == ()


def test_neither_a_sut_id_nor_a_mapping_rule_is_an_issue_for_every_state():
    for state in sorted(input_checkpoint.INPUT_CHECKPOINT_STATES):
        for empty in ("", 7):
            issues = fact_issues(
                _recorded_fact(state=state, expected_sut_id=empty, mapping_rule=empty),
                manifest=TOLERANT_MANIFEST,
            )

            assert input_checkpoint.REASON_SUT_IDENTITY_MISSING in issues, (state, empty)

        assert input_checkpoint.REASON_SUT_IDENTITY_MISSING in fact_issues(
            _recorded_fact(state=state, expected_sut_id=None), manifest=TOLERANT_MANIFEST
        ), state


def test_the_issues_of_one_fact_are_reported_together_and_in_a_fixed_order():
    """A refusal that named one missing field at a time would make the operator re-run the verb once
    per field. The order is the order the checks run in, so two reads agree byte for byte."""
    bare = {
        "canonical_id": "REQ-001",
        "layer": "requirements",
        "fact_kind": "requirement",
        "content_digest": DIGEST_ONE,
        "state": input_checkpoint.STATE_EXACT,
    }

    assert fact_issues(bare, manifest=TOLERANT_MANIFEST) == (
        input_checkpoint.REASON_INSPECTION_METHOD_MISSING,
        input_checkpoint.REASON_SUT_IDENTITY_MISSING,
        input_checkpoint.REASON_EVIDENCE_REFS_MISSING,
    )
    assert fact_issues(bare, manifest=TOLERANT_MANIFEST) == fact_issues(
        bare, manifest=TOLERANT_MANIFEST
    )


# --------------------------------------------------------------------------
# `accepted-lossy` -- "valid only when the loss and tolerance were declared before scope freeze"
# --------------------------------------------------------------------------


def test_accepted_lossy_requires_a_tolerance_claim():
    issues = fact_issues(
        _recorded_fact(
            state=input_checkpoint.STATE_ACCEPTED_LOSSY,
            tolerance_claim=None,
            tolerance_reasons=None,
        ),
        manifest=TOLERANT_MANIFEST,
    )

    assert input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING in issues


def test_every_other_state_refuses_a_tolerance_claim():
    """A tolerance recorded against an `exact` or a `missing` fact would be a claim about nothing."""
    others = input_checkpoint.INPUT_CHECKPOINT_STATES - {input_checkpoint.STATE_ACCEPTED_LOSSY}
    for state in sorted(others):
        issues = fact_issues(
            _recorded_fact(
                state=state,
                tolerance_claim={"layer": "architecture", "operation": "export"},
                tolerance_reasons=["the SUT exports one SWC at a time"],
            ),
            manifest=TOLERANT_MANIFEST,
        )

        assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNEXPECTED in issues, state
        assert input_checkpoint.REASON_TOLERANCE_REASONS_UNEXPECTED in issues, state


def test_tolerance_reasons_without_a_claim_are_refused_for_accepted_lossy_too():
    issues = fact_issues(
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_claim=None),
        manifest=TOLERANT_MANIFEST,
    )

    assert input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING in issues
    assert input_checkpoint.REASON_TOLERANCE_REASONS_UNEXPECTED in issues


def test_a_tolerance_claim_the_frozen_manifest_does_not_carry_is_refused():
    """This is the whole of what makes `accepted-lossy` verified rather than asserted: a tolerance
    the frozen bundle does not carry is not a tolerance declared before scope freeze."""
    issues = fact_issues(
        _recorded_fact(
            state=input_checkpoint.STATE_ACCEPTED_LOSSY,
            tolerance_claim={"layer": "implementation", "operation": "export"},
            tolerance_reasons=["the SUT exports one SWC at a time"],
        ),
        manifest=TOLERANT_MANIFEST,
    )

    assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED in issues


def test_a_manifest_carrying_no_coverage_gaps_declares_no_tolerance_at_all():
    issues = fact_issues(
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY), manifest=_manifest()
    )

    assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED in issues


def test_a_tolerance_claim_that_is_not_a_layer_operation_pair_is_reported_as_malformed():
    """Reported as malformed rather than as undeclared, because the two are different findings: one
    says the record is unreadable, the other says the frozen bundle disagrees with it."""
    for claim in (
        None,
        "architecture/export",
        7,
        [],
        {},
        {"layer": "architecture"},
        {"operation": "export"},
        {"layer": "", "operation": "export"},
        {"layer": "architecture", "operation": 7},
    ):
        issues = fact_issues(
            _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_claim=claim),
            manifest=TOLERANT_MANIFEST,
        )

        expected = (
            input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING
            if claim is None
            else input_checkpoint.REASON_TOLERANCE_CLAIM_MALFORMED
        )
        assert expected in issues, claim
        assert input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED not in issues, claim


def test_tolerance_reasons_must_carry_every_matching_gaps_reason_verbatim():
    """Several gaps may share one claim pair -- M2's frozen `coverage_gap` shape has no finer key --
    and a record that kept only one would show a reader a precision the frozen contract cannot
    express. So the record carries all of them, in manifest order, and anything else is a mismatch."""
    manifest = _manifest(
        _selected_fact(),
        coverage_gaps=[
            _gap("architecture", "export", "whole-model export only"),
            _gap("implementation", "generate", "unrelated gap"),
            _gap("architecture", "export", "one SWC at a time"),
        ],
    )
    both = ["whole-model export only", "one SWC at a time"]

    assert declared_tolerance_reasons(manifest, layer="architecture", operation="export") == tuple(
        both
    )
    assert (
        fact_issues(
            _recorded_fact(
                state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_reasons=list(both)
            ),
            manifest=manifest,
        )
        == ()
    )
    for wrong in ([both[0]], [both[1]], list(reversed(both)), both + ["invented"], ["invented"]):
        assert input_checkpoint.REASON_TOLERANCE_REASONS_MISMATCH in fact_issues(
            _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_reasons=wrong),
            manifest=manifest,
        ), wrong


def test_tolerance_reasons_are_required_beside_a_declared_claim():
    for absent in (None, [], "", "one SWC at a time"):
        issues = fact_issues(
            _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_reasons=absent),
            manifest=TOLERANT_MANIFEST,
        )

        assert input_checkpoint.REASON_TOLERANCE_REASONS_MISSING in issues, absent


def test_the_reasons_check_is_skipped_while_the_claim_itself_is_unusable():
    """One finding per fault: a reasons list held against a claim the manifest does not carry would
    report a second issue that says nothing the first does not."""
    issues = fact_issues(
        _recorded_fact(
            state=input_checkpoint.STATE_ACCEPTED_LOSSY,
            tolerance_claim={"layer": "implementation", "operation": "export"},
        ),
        manifest=TOLERANT_MANIFEST,
    )

    assert issues == (input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED,)


def test_declared_tolerance_reasons_is_the_one_spelling_the_service_populates_from():
    """The service writes what this returns and this checks what the service wrote, so the two cannot
    drift into a record that fails its own rule the moment it is read back."""
    manifest = _manifest(
        _selected_fact(),
        coverage_gaps=[_gap("architecture", "export", "one SWC at a time")],
    )

    assert declared_tolerance_reasons(manifest, layer="architecture", operation="export") == (
        "one SWC at a time",
    )
    assert declared_tolerance_reasons(manifest, layer="implementation", operation="export") == ()
    for unreadable in (
        None,
        "a manifest",
        7,
        [],
        {"coverage_gaps": "gaps"},
        {"coverage_gaps": [None, "gap", {"claim": 7}, {"claim": {}, "reason": ""}]},
    ):
        assert (
            declared_tolerance_reasons(unreadable, layer="architecture", operation="export") == ()
        )


# --------------------------------------------------------------------------
# `fact_issues` over content the rules cannot make out
# --------------------------------------------------------------------------


def test_a_fact_that_is_not_a_mapping_is_reported_and_does_not_raise():
    for fact in (None, "REQ-001", 7, [], ("REQ-001",)):
        assert fact_issues(fact, manifest=TOLERANT_MANIFEST) == (
            input_checkpoint.REASON_FACT_NOT_A_MAPPING,
        ), fact


def test_a_fact_with_no_canonical_id_is_reported():
    issues = fact_issues(_recorded_fact(canonical_id=None), manifest=TOLERANT_MANIFEST)

    assert issues == (input_checkpoint.REASON_CANONICAL_ID_MISSING,)


def test_an_unanswered_fact_is_reported_as_unanswered_and_nothing_else():
    """The state-conditional rules are conditioned on a state, so a fact carrying none produces one
    finding rather than a cascade of four. Which fact is unanswered is `unrecorded`'s question, and
    this is the same answer at the other grain."""
    (seeded,) = seed_facts(_manifest())

    assert fact_issues(seeded, manifest=TOLERANT_MANIFEST) == (
        input_checkpoint.REASON_STATE_MISSING,
    )


def test_a_state_outside_the_frozen_four_is_reported_as_unrecognized():
    for state in ("Exact", "recorded", "", 7, ["exact"]):
        issues = fact_issues(_recorded_fact(state=state), manifest=TOLERANT_MANIFEST)

        expected = (
            input_checkpoint.REASON_STATE_MISSING
            if state in ("", 7, ["exact"])
            else input_checkpoint.REASON_STATE_UNRECOGNIZED
        )
        assert issues == (expected,), state


def test_fact_issues_never_raises_for_a_manifest_whose_shape_cannot_be_made_out():
    """The frozen manifest is read through the plan binding, so an unreadable one is nearly
    unreachable -- and "nearly" is why this answers rather than raises: an escaping `KeyError` would
    reach the CLI as exit 3, the code reserved for a genuine programming bug."""
    for manifest in (None, "a manifest", 7, [], {}):
        assert fact_issues(_recorded_fact(), manifest=manifest) == ()
        assert fact_issues(
            _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY), manifest=manifest
        ) == (input_checkpoint.REASON_TOLERANCE_CLAIM_UNDECLARED,)


def test_every_reason_the_table_can_produce_is_a_declared_member():
    """`FACT_ISSUES` is not read at run time -- the service copies what it is handed. It is the
    declaration this function's whole output is held to, so a reason minted inline fails the build
    rather than reaching an assessor as a slug no rule table names."""
    manifest = _manifest(
        _selected_fact(),
        coverage_gaps=[_gap("architecture", "export", "one SWC at a time")],
    )
    produced = set()
    for fact in (
        "not a mapping",
        _recorded_fact(canonical_id=None),
        seed_facts(_manifest())[0],
        _recorded_fact(state="Exact"),
        _recorded_fact(inspection_method=None, expected_sut_id=None, evidence_refs=None),
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_claim=None),
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_claim=7),
        _recorded_fact(
            state=input_checkpoint.STATE_ACCEPTED_LOSSY,
            tolerance_claim={"layer": "implementation", "operation": "export"},
        ),
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_reasons=None),
        _recorded_fact(state=input_checkpoint.STATE_ACCEPTED_LOSSY, tolerance_reasons=["nope"]),
        _recorded_fact(
            state=input_checkpoint.STATE_EXACT,
            tolerance_claim={"layer": "architecture", "operation": "export"},
            tolerance_reasons=["one SWC at a time"],
        ),
    ):
        produced.update(fact_issues(fact, manifest=manifest))

    assert produced == input_checkpoint.FACT_ISSUES


# --------------------------------------------------------------------------
# `consequences` -- the two statements the methodology makes, and no third
# --------------------------------------------------------------------------


def test_consequences_partitions_a_checkpoint_holding_all_four_states():
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001", state=input_checkpoint.STATE_EXACT),
        _recorded_fact("REQ-002", state=input_checkpoint.STATE_ACCEPTED_LOSSY),
        _recorded_fact("REQ-003", state=input_checkpoint.STATE_MISSING),
        _recorded_fact("REQ-004", state=input_checkpoint.STATE_UNINSPECTABLE),
        seed_facts(_manifest(_selected_fact("REQ-005")))[0],
    )

    derived = consequences(checkpoint)

    assert derived.exact == ("REQ-001",)
    assert derived.accepted_lossy == ("REQ-002",)
    assert derived.missing == ("REQ-003",)
    assert derived.uninspectable == ("REQ-004",)
    assert derived.unrecorded == ("REQ-005",)


def test_every_fact_lands_in_exactly_one_of_the_five_groups():
    """The partition is what lets a reader add the groups up and get the manifest back -- a fact
    counted twice, or in none, would make the inventory unreadable as an inventory."""
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001", state=input_checkpoint.STATE_EXACT),
        _recorded_fact("REQ-002", state=input_checkpoint.STATE_ACCEPTED_LOSSY),
        _recorded_fact("REQ-003", state=input_checkpoint.STATE_MISSING),
        _recorded_fact("REQ-004", state=input_checkpoint.STATE_UNINSPECTABLE),
        _recorded_fact("REQ-005", state="invented"),
        "not a mapping",
    )

    derived = consequences(checkpoint)
    groups = (
        derived.exact
        + derived.accepted_lossy
        + derived.missing
        + derived.uninspectable
        + derived.unrecorded
    )

    assert sorted(groups) == ["REQ-001", "REQ-002", "REQ-003", "REQ-004", "REQ-005", "facts[5]"]
    assert len(groups) == len(set(groups))


def test_consequences_reports_unrecorded_through_the_same_function_the_close_refuses_on():
    """One rule, one spelling: the close's refusal and this view cannot disagree about which facts
    were answered."""
    checkpoint = _checkpoint(
        _recorded_fact("REQ-001"),
        seed_facts(_manifest(_selected_fact("REQ-002")))[0],
        _recorded_fact("REQ-003", state="invented"),
    )

    assert consequences(checkpoint).unrecorded == unrecorded(checkpoint)


def test_a_missing_fact_is_a_transfer_preparation_fail():
    """The methodology's own sentence, and M1's frozen `test_status` member for it -- no fifth term is
    invented for an axis M1 already has one for."""
    derived = consequences(
        _checkpoint(_recorded_fact("REQ-001", state=input_checkpoint.STATE_MISSING))
    )

    assert derived.preparation_status == "Fail"
    assert derived.preparation_status == input_checkpoint.PREPARATION_FAIL


def test_an_uninspectable_fact_leaves_dependent_tests_blocked():
    derived = consequences(
        _checkpoint(_recorded_fact("REQ-001", state=input_checkpoint.STATE_UNINSPECTABLE))
    )

    assert derived.dependent_tests_status == "Blocked"
    assert derived.dependent_tests_status == input_checkpoint.DEPENDENT_TESTS_BLOCKED


def test_the_two_statements_are_independent_of_each_other():
    both = consequences(
        _checkpoint(
            _recorded_fact("REQ-001", state=input_checkpoint.STATE_MISSING),
            _recorded_fact("REQ-002", state=input_checkpoint.STATE_UNINSPECTABLE),
        )
    )

    assert both.preparation_status == input_checkpoint.PREPARATION_FAIL
    assert both.dependent_tests_status == input_checkpoint.DEPENDENT_TESTS_BLOCKED


def test_no_statement_is_derived_where_the_methodology_makes_none():
    """`None` is "this module derives no statement", never "Pass". Deriving a pass would be a verdict,
    and a verdict over criteria is M3C's while a checkpoint status is the assessor's -- this plan
    records observations and does not yet claim semantic acceptance."""
    clean = consequences(
        _checkpoint(
            _recorded_fact("REQ-001", state=input_checkpoint.STATE_EXACT),
            _recorded_fact("REQ-002", state=input_checkpoint.STATE_ACCEPTED_LOSSY),
        )
    )

    assert clean.preparation_status is None
    assert clean.dependent_tests_status is None
    assert not [
        field
        for field in dataclasses.fields(Consequences)
        if field.name in {"passed", "status", "verdict", "result"}
    ]


def test_an_unrecorded_fact_derives_no_statement_either():
    """An inventory that is not finished has no consequences to state: `input-checkpoint-close`
    refuses it, which is a stronger answer than a derived `Fail` over facts nobody looked at."""
    derived = consequences(_checkpoint(seed_facts(_manifest())[0]))

    assert derived.unrecorded == ("REQ-001",)
    assert derived.preparation_status is None
    assert derived.dependent_tests_status is None


def test_consequences_never_raises_for_a_checkpoint_whose_shape_cannot_be_made_out():
    empty = Consequences(
        exact=(),
        accepted_lossy=(),
        missing=(),
        uninspectable=(),
        unrecorded=(),
        preparation_status=None,
        dependent_tests_status=None,
    )

    for checkpoint in (None, "a checkpoint", 7, [], {}, {"facts": None}, {"facts": "REQ-001"}):
        assert consequences(checkpoint) == empty, checkpoint


def test_consequences_is_a_frozen_dataclass_nothing_can_write_back():
    derived = consequences(_checkpoint(_recorded_fact("REQ-001")))

    assert dataclasses.is_dataclass(Consequences)
    assert Consequences.__dataclass_params__.frozen
    assert consequences(_checkpoint(_recorded_fact("REQ-001"))) == derived


# --------------------------------------------------------------------------
# The member sets stay tied to the catalog, since a pure module cannot `$ref` one
# --------------------------------------------------------------------------


def test_the_state_members_match_the_vocabulary():
    """The module is pure, so it cannot `$ref` anything -- this test is the tie that keeps its
    Python-side membership equal to `catalog/vocabulary.yaml`'s, exactly as `admissibility.py`'s
    three member sets are held to theirs."""
    vocabulary = render.load_vocabulary()

    assert input_checkpoint.INPUT_CHECKPOINT_STATES == frozenset(
        vocabulary["$defs"]["input_checkpoint_state"]["enum"]
    )
    assert input_checkpoint.INPUT_CHECKPOINT_STATES == {
        input_checkpoint.STATE_EXACT,
        input_checkpoint.STATE_ACCEPTED_LOSSY,
        input_checkpoint.STATE_MISSING,
        input_checkpoint.STATE_UNINSPECTABLE,
    }


def test_the_two_derived_statements_are_m1s_frozen_test_status_members():
    """No fifth term is invented for an axis M1 already has one for, and the two this module can
    reach are exactly the two the methodology names."""
    vocabulary = render.load_vocabulary()
    statuses = set(vocabulary["$defs"]["test_status"]["enum"])

    assert input_checkpoint.PREPARATION_FAIL in statuses
    assert input_checkpoint.DEPENDENT_TESTS_BLOCKED in statuses


def test_the_uninspectable_qualifier_is_kept_verbatim_from_the_vocabulary():
    """The vocabulary's own gloss carries the qualifier the methodology states -- "without an
    independent standard export" -- and this module has no way to see whether such an export exists,
    so recording the state *is* the statement that none was available. Keeping the wording rather than
    paraphrasing it is what stops the two drifting into different rules."""
    vocabulary = render.load_vocabulary()
    gloss = vocabulary["$defs"]["input_checkpoint_state"]["x-values"]["uninspectable"]

    assert "independent standard export" in gloss
    assert "independent standard export" in input_checkpoint.__doc__


# --------------------------------------------------------------------------
# The module stays pure, and is declared where a shipped module is declared
# --------------------------------------------------------------------------


def test_the_module_imports_no_workbench_and_does_no_io():
    """ "Pure" is a claim about the source, so it is asserted over the source -- `admissibility.py`'s
    own guard, applied to the module beside it. A rule table that reaches for the filesystem or the
    workbench is a rule table whose inputs its signature no longer names."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.MULTILINE)

    assert imports
    for imported in imports:
        assert not imported.startswith("tools."), imported
        assert imported.split(".")[0] not in {
            "os",
            "io",
            "json",
            "pathlib",
            "yaml",
            "urllib",
            "subprocess",
        }, imported
    assert re.search(r"\bopen\(", source) is None


def test_nothing_here_is_storable_on_the_record():
    """The record has no property a derived consequence could be written to, and
    `unevaluatedProperties: false` is what makes that unforgeable. This test is the tie: a field name
    added to `Consequences` that the schema also accepts would be a second source of truth."""
    import json

    schema = json.loads(
        (MODULE_PATH.parent / "schemas" / "input-checkpoint-record.schema.json").read_text(
            encoding="utf-8"
        )
    )
    fact_properties = set(schema["$defs"]["fact"]["properties"])
    record_properties = set(schema["properties"])
    derived = {field.name for field in dataclasses.fields(Consequences)}

    assert schema["unevaluatedProperties"] is False
    assert schema["$defs"]["fact"]["unevaluatedProperties"] is False
    assert derived & fact_properties == set()
    assert derived & record_properties == set()


def test_the_module_is_declared_in_the_packaging_inventory():
    """A top-level module is under neither `arxml/` nor `workbench/`, so it joins `REQUIRED_MODULES`
    through `EXPECTED_ADMISSIBILITY_MODULES` -- the delta set that already carries its own
    `+ len(...)`
    term in the acceptance arithmetic -- and never by bumping the pinned literal that arithmetic is
    expressed against."""
    assert "tools/assessment/input_checkpoint.py" in _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES <= _wheel_inventory.REQUIRED_MODULES
