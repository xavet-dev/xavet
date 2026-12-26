"""Tests for `tools/assessment/verdicts.py` -- the pure verdict, gate and envelope rules (M3C).

The catalogs are the real ones. The comparisons are mapped by the service's own projection over what
the real oracle emits, so the shape the rules read is the shape the session produces.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from pathlib import Path

import pytest

from tools.assessment import admissibility, catalog_loader, input_checkpoint, verdicts
from tools.assessment.catalog import render
from tools.assessment.compare import comparison, oracle
from tools.assessment.tests import _wheel_inventory
from tools.assessment.workbench import assessment_session, session_comparisons

MODULE_PATH = Path(verdicts.__file__)
CRITERIA = catalog_loader.load_criteria()
GATES = catalog_loader.load_gates()
MAPPING = catalog_loader.load_finding_mapping()
VOCABULARY = render.load_vocabulary()["$defs"]
ALL_GATES = [gate["id"] for gate in GATES["gates"]]

CASE = "tc-1"
TRIAL = "tri-1"
FACT = "architecture:component:authored/EpbCtrl"
#: The `architecture-only` plan's shape: D1.2, the gates' criteria, no D1.4.
SCOPE = [
    {"use_case_id": "uc-1", "layer": "architecture", "operation": op} for op in ("create", "edit")
]
CITED = ["D0.1", "D0.2", "D1.2", "D2.1", "D2.3", "D2.4", "D3.1", "D3.2", "D3.3", "DQ-01"]
#: Values no reader may trip over, hashable or not.
JUNK = [None, 7, True, "text", [], [None], [["x"]], {}, {"x": [1]}, [{}]]


def _case(case_id=CASE, *, criteria=CITED, **fields) -> dict:
    return {
        "id": case_id,
        "criteria": list(criteria),
        "gates": ALL_GATES,
        "control_points": ["first", "second"],
        "reference_facts": [FACT],
        **fields,
    }


def _trial(trial_id=TRIAL, *, case_id=CASE, status="closed") -> dict:
    return {"trial_id": trial_id, "test_case_ref": case_id, "status": status}


def _evidence(source="operator", *, kind="log", admissible=True, reasons=(), **fields) -> dict:
    return {
        "intake_id": f"evi-{source}-{kind}",
        "kind": kind,
        "source": source,
        "superseded_by": None,
        "admissibility": {
            "admissible": admissible,
            "authority": "Demonstrated",
            "reasons": list(reasons),
        },
        **fields,
    }


def _checkpoint(index, status="Pass", *, trial_id=TRIAL, evidence=None, **fields) -> dict:
    precedence = {"governing": "evi-1", "corroborating": [], "excluded": [], "unresolved": []}
    return {
        "checkpoint_record_id": f"chk-{trial_id}-{index}",
        "trial_ref": trial_id,
        "control_point_index": index,
        "status": status,
        "precedence": precedence,
        "current_precedence": precedence,
        "conflict_after_record": [],
        "status_unsupported": [],
        "contradicted_after_record": [],
        "evidence": [_evidence()] if evidence is None else evidence,
        **fields,
    }


def _entry(kind="field-mismatch", finding_id="f-1") -> dict:
    return {
        "kind": kind,
        "finding": {
            "id": finding_id,
            "finding_category": oracle.FINDING_CATEGORIES.get(kind, "artifact"),
            "description": "a description",
        },
    }


def _validation(outcome) -> dict:
    """The entry the real oracle and the real stamping produce for this outcome."""
    blocked = outcome == "blocked"
    drafts = oracle._validation_not_clean(
        oracle.ValidationOutcome(
            document_key="export.arxml",
            outcome=outcome,
            reason="schema-unavailable" if blocked else None,
            violation_count=0 if blocked else 2,
        ),
        oracle.ComparisonPolicy(test_case_id=CASE),
    )
    (entry,) = comparison.stamp(drafts, detected_at="2026-12-13T00:00:00Z")
    return entry


def _comparison(*entries, trial_id=TRIAL, case=None, **fields) -> dict:
    case = case or _case()
    return {
        "comparison_id": f"cmp-{trial_id}",
        "trial_ref": trial_id,
        "test_case_ref": case["id"],
        "evidence_refs": {"candidate": "evi-a", "validation_record": "evi-b", "result": "evi-c"},
        "mapped": session_comparisons._mapped_comparison(
            {"result": {"results": list(entries)}}, test_case=case, mapping=MAPPING
        ),
        **fields,
    }


def _gate(gate_id, triggered=False, *, refs=(CASE,), suffix="", **observed) -> dict:
    (row,) = [row for row in GATES["gates"] if row["id"] == gate_id]
    effect = copy.deepcopy(row["on_trigger" if triggered else "on_pass"])
    if "dependent_tests" in effect:
        effect["dependent_tests"]["refs"] = list(refs)
    return {
        "gate_record_id": f"gob-{gate_id}{suffix}",
        "observation": {
            "gate_id": gate_id,
            "triggered": triggered,
            "determination_basis": "executed",
            "affected_scope": [{"use_case_id": "uc-1"}],
            **effect,
            **observed,
        },
    }


def _gate_records(*replaced) -> list:
    by_id = {record["observation"]["gate_id"]: record for record in replaced}
    return [by_id.get(gate_id) or _gate(gate_id) for gate_id in ALL_GATES]


def _consequences(**groups) -> dict:
    return {
        "exact": [FACT],
        "accepted_lossy": [],
        "missing": [],
        "uninspectable": [],
        "unrecorded": [],
        "preparation_status": None,
        "dependent_tests_status": None,
        **groups,
    }


def _bundle(**fields) -> verdicts.Bundle:
    """One comparable case, attempted once, clean throughout, every gate recorded."""
    return verdicts.Bundle(
        **{
            "criteria_catalog": CRITERIA,
            "gates_catalog": GATES,
            "finding_mapping": MAPPING,
            "applicability": CITED,
            "resolved_gates": [
                {"gate_id": row["id"], "criteria_links": row["criteria_links"]}
                for row in GATES["gates"]
            ],
            "planned_scope": SCOPE,
            "test_cases": [_case()],
            "comparability": {CASE: True},
            "trials": [_trial()],
            "checkpoints": [_checkpoint(0), _checkpoint(1)],
            "comparisons": [_comparison()],
            "superseded_evidence": ["evi-z"],
            "gate_records": _gate_records(),
            "input_checkpoint_consequences": _consequences(),
            **fields,
        }
    )


def _row(bundle, criterion_id="D1.2") -> verdicts.CriterionVerdict:
    (row,) = [r for r in verdicts.derive(bundle).criteria if r.criterion_id == criterion_id]
    return row


def _gate_status(bundle, gate_id):
    statuses = {gate.gate_id: gate for gate in verdicts.derive(bundle).gates}
    return statuses.get(gate_id)


def _codes(item) -> set:
    return {reason.code for reason in item.reasons}


def _answer(row) -> tuple:
    return row.status, row.verdict, row.evidence_strength


# --------------------------------------------------------------------------
# the clean session
# --------------------------------------------------------------------------


def test_a_clean_session_is_met_and_documented_and_names_what_it_rests_on():
    row = _row(_bundle())

    # The operator's evidence is the strongest there is; the supplied validation holds it down.
    assert _answer(row) == ("assessed", "Met", "Documented")
    assert row.basis == (
        CASE,
        TRIAL,
        "chk-tri-1-0",
        "evi-operator-log",
        "chk-tri-1-1",
        "cmp-tri-1",
        "evi-a",
        "evi-b",
        "evi-c",
    )
    assert row.reasons == (
        verdicts.Reason("test-cases-passed", "D1.2"),
        verdicts.Reason("validation-supplied", "cmp-tri-1"),
    )


def test_a_clean_session_assesses_one_criterion_and_its_gates_force_nothing():
    derived = verdicts.derive(_bundle())

    assert [row.criterion_id for row in derived.criteria] == [
        row["id"] for row in CRITERIA["criteria"]
    ]
    assert [r.criterion_id for r in derived.criteria if r.status == "assessed"] == ["D1.2"]
    assert {r.criterion_id for r in derived.criteria if r.status == "not-assessed"} == set(
        CITED
    ) - {"D1.2"}
    assert (derived.envelope.value, derived.envelope.cap) == ("no-gate-effect", None)
    assert derived.envelope.basis == tuple(f"gob-{gate_id}" for gate_id in ALL_GATES)
    assert derived.envelope.reasons == derived.procedural_findings == ()
    assert derived.unassessed_fails == ()


# --------------------------------------------------------------------------
# the verdict table
# --------------------------------------------------------------------------


def test_a_criterion_no_case_cites_is_not_applicable():
    row = _row(_bundle(), "D1.7")

    assert _answer(row) == ("not-applicable", "N/A", None)
    assert _codes(row) == {"no-test-case"}


def test_an_applicable_criterion_no_case_cites_is_not_called_inapplicable():
    row = _row(_bundle(applicability=[*CITED, "D1.4"]), "D1.4")

    assert _answer(row) == ("not-assessed", None, None)
    assert _codes(row) == {"no-test-case"}


def test_a_criterion_no_rule_reaches_is_not_assessed_and_still_names_a_failure():
    assert _answer(_row(_bundle(), "D0.1")) == ("not-assessed", None, None)

    row = _row(_bundle(checkpoints=[_checkpoint(0, "Fail"), _checkpoint(1)]), "D0.1")
    assert _answer(row) == ("not-assessed", None, None)
    assert _codes(row) == {"no-rule-reaches-criterion", "checkpoint-failed"}


@pytest.mark.parametrize(
    "criteria, gates, envelope",
    [
        (["D0.1", "D2.1"], (), "blocked"),
        (["D2.1"], (), "no-gate-effect"),
        (["D0.1", "D2.1"], ("G5",), "rejected"),
    ],
)
def test_a_fail_on_an_unassessed_criterion_is_named_and_blocks_a_hard_gate(
    criteria, gates, envelope
):
    """D0.1 is a hard gate and D2.1 is not."""
    failed = [_checkpoint(0, "Fail"), _checkpoint(1)]
    derived = verdicts.derive(
        _bundle(
            test_cases=[_case(criteria=criteria)],
            checkpoints=failed,
            gate_records=_gate_records(*(_gate(gate_id, True) for gate_id in gates)),
        )
    )
    assert derived.unassessed_fails == (
        verdicts.UnassessedFail("chk-tri-1-0", CASE, tuple(criteria)),
    )
    assert {row.status for row in derived.criteria if row.criterion_id in criteria} == {
        "not-assessed"
    }
    assert derived.envelope.value == envelope
    named = verdicts.Reason("hard-gate-fail-recorded", "D0.1") in derived.envelope.reasons
    assert named is ("D0.1" in criteria)


PROBLEMS = {
    "failed-checkpoint": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, "Fail")]},
        "Not met",
        "checkpoint-failed",
    ),
    "artifact-finding": ({"comparisons": [_comparison(_entry())]}, "Not met", "artifact-finding"),
    "invalid-export": (
        {"comparisons": [_comparison(_validation("invalid"))]},
        "Not met",
        "artifact-finding",
    ),
    "blocked-checkpoint": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, "Blocked")]},
        "Partially met",
        "checkpoint-blocked",
    ),
    "unrecorded-control-point": (
        {"checkpoints": [_checkpoint(0)]},
        "Partially met",
        "control-point-unrecorded",
    ),
    "everything-n/a": (
        {"checkpoints": [_checkpoint(0, "N/A"), _checkpoint(1, "N/A")]},
        "Partially met",
        "nothing-judged",
    ),
    "unattempted": (
        {"trials": [], "checkpoints": [], "comparisons": []},
        "Partially met",
        "test-case-unattempted",
    ),
    "open-trial": ({"trials": [_trial(status="in-progress")]}, "Partially met", "trial-not-closed"),
    "no-comparison": ({"comparisons": []}, "Partially met", "comparison-missing"),
    **{
        f"superseded-{role}": (
            {"superseded_evidence": [intake]},
            "Partially met",
            "comparison-evidence-superseded",
        )
        for role, intake in _comparison()["evidence_refs"].items()
    },
    "superseded-export-with-a-finding": (
        {"comparisons": [_comparison(_entry())], "superseded_evidence": ["evi-a"]},
        "Not met",
        "artifact-finding",
    ),
    "assessability-finding": (
        {"comparisons": [_comparison(_entry("unmapped-canonical-id"))]},
        "Partially met",
        "assessability-finding",
    ),
    "contradicted-pass": (
        {
            "checkpoints": [
                _checkpoint(0),
                _checkpoint(1, contradicted_after_record=[{"code": "x"}]),
            ]
        },
        "Partially met",
        "checkpoint-contradicted",
    ),
    "unsupported-pass": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, status_unsupported=[{"code": "x"}])]},
        "Partially met",
        "checkpoint-unsupported",
    ),
    "conflicted-pass": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, conflict_after_record=[["a", "b"]])]},
        "Partially met",
        "checkpoint-unsupported",
    ),
    "missing-fact": (
        {"input_checkpoint_consequences": _consequences(exact=[], missing=[FACT])},
        "Partially met",
        "fact-missing",
    ),
    "uninspectable-fact": (
        {"input_checkpoint_consequences": _consequences(exact=[], uninspectable=[FACT])},
        "Partially met",
        "fact-uninspectable",
    ),
    "unrecorded-fact": (
        {"input_checkpoint_consequences": _consequences(exact=[], unrecorded=[FACT])},
        "Partially met",
        "fact-unrecorded",
    ),
    "fact-nobody-holds": (
        {"input_checkpoint_consequences": _consequences(exact=[])},
        "Partially met",
        "fact-unrecorded",
    ),
    "no-input-checkpoint": (
        {"input_checkpoint_consequences": None},
        "Partially met",
        "input-checkpoint-unreadable",
    ),
    "note-only": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, evidence=[_evidence(kind="note")])]},
        "Partially met",
        "evidence-asserted",
    ),
}


@pytest.mark.parametrize("fields, verdict, code", PROBLEMS.values(), ids=PROBLEMS)
def test_each_problem_takes_its_row_of_the_table(fields, verdict, code):
    row = _row(_bundle(**fields))

    assert (row.status, row.verdict) == ("assessed", verdict)
    assert code in _codes(row)
    if verdict == "Not met":
        assert row.evidence_strength is None


def test_a_met_row_says_when_no_export_was_checked_against_the_schema():
    """A blocked validation in one case counts for nothing beside a clean one in another."""
    alone = _bundle(comparability={CASE: False}, comparisons=[])
    assert _answer(_row(alone)) == ("assessed", "Met", "Demonstrated")
    assert _codes(_row(alone)) == {"test-cases-passed", "schema-unchecked"}


def test_a_blocked_validation_lowers_the_strength_and_blocks_nothing():
    row = _row(_bundle(comparisons=[_comparison(_validation("blocked"))]))

    assert _answer(row) == ("assessed", "Met", "Documented")
    assert _codes(row) == {"test-cases-passed", "validation-blocked", "schema-unchecked"}


def test_an_n_a_control_point_beside_a_pass_changes_nothing():
    row = _row(_bundle(checkpoints=[_checkpoint(0), _checkpoint(1, "N/A")]))

    assert _answer(row) == ("assessed", "Met", "Documented")


def test_one_case_of_several_is_enough_to_withhold_met():
    cases = [_case(), _case("tc-2")]
    comparability = {CASE: True, "tc-2": False}
    second = {
        "test_cases": cases,
        "comparability": comparability,
        "trials": [_trial(), _trial("tri-2", case_id="tc-2")],
    }
    passed = [_checkpoint(index, trial_id=trial) for trial in (TRIAL, "tri-2") for index in (0, 1)]

    assert _row(_bundle(**second, checkpoints=passed)).verdict == "Met"
    failed = [*passed[:3], _checkpoint(1, "Fail", trial_id="tri-2")]
    assert _row(_bundle(**second, checkpoints=failed)).verdict == "Not met"
    row = _row(_bundle(test_cases=cases, comparability=comparability))
    assert (row.verdict, "test-case-unattempted" in _codes(row)) == ("Partially met", True)


def test_a_later_attempt_does_not_retire_a_failed_one():
    again = "tri-2"
    row = _row(
        _bundle(
            trials=[_trial(), _trial(again)],
            checkpoints=[
                _checkpoint(0),
                _checkpoint(1, "Fail"),
                _checkpoint(0, trial_id=again),
                _checkpoint(1, trial_id=again),
            ],
            comparisons=[_comparison(), _comparison(trial_id=again)],
        )
    )
    assert row.verdict == "Not met"


def test_a_finding_fails_only_the_criteria_it_is_mapped_to():
    case = _case(criteria=["D1.2", "D1.4"])
    bundle = _bundle(
        test_cases=[case], comparisons=[_comparison(_entry("candidate-repair"), case=case)]
    )

    assert verdicts.test_case_outcome(bundle, CASE, "D1.2").status == "Fail"
    assert verdicts.test_case_outcome(bundle, CASE, "D1.4").status == "Pass"
    assert (_row(bundle).verdict, _row(bundle, "D1.4").verdict) == ("Not met", "Met")


def test_a_met_criterion_waits_for_the_gate_linked_to_it():
    case = _case(criteria=["D1.4"])
    records = [record for record in _gate_records() if record["gate_record_id"] != "gob-G2"]
    row = _row(_bundle(test_cases=[case], gate_records=records), "D1.4")

    assert (row.verdict, _codes(row)) == (
        "Partially met", {"gate-unrecorded", "validation-supplied"}
    )  # fmt: skip


# --------------------------------------------------------------------------
# evidence strength
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "evidence, strength",
    [
        ([_evidence("operator")], "Demonstrated"),
        ([_evidence("independent-tool")], "Demonstrated"),
        ([_evidence("sut"), _evidence("operator")], "Demonstrated"),
        ([_evidence("sut")], "Documented"),
        ([_evidence("supplied")], "Documented"),
        ([_evidence("sut"), _evidence("operator", kind="note")], "Documented"),
        ([_evidence("operator", kind="note")], "Asserted"),
        ([_evidence("operator", admissible=False)], "Asserted"),
        ([_evidence("operator", admissible="yes")], "Asserted"),
        ([_evidence("operator", superseded_by="evi-2")], "Asserted"),
        ([_evidence("operator", reasons=["trial-mismatch"])], "Asserted"),
        ([_evidence("operator", admissibility={"admissible": True})], "Asserted"),
        ([_evidence("somebody")], "Asserted"),
        ([_evidence("operator", kind=None)], "Asserted"),
        ([], "Asserted"),
        (None, "Asserted"),
        ([None, 3], "Asserted"),
    ],
)
def test_the_strength_of_one_checkpoint_is_its_best_usable_item(evidence, strength):
    checkpoint = {**_checkpoint(0), "evidence": evidence}

    assert verdicts.evidence_strength([checkpoint], [])[0] == strength
    # A clean comparison beside it lifts nothing, and holds it at `Documented`.
    beside = "Documented" if strength == "Demonstrated" else strength
    assert verdicts.evidence_strength([checkpoint], [_comparison()])[0] == beside


def test_the_weakest_link_decides_and_nothing_has_no_strength():
    strong, weak = _checkpoint(0), _checkpoint(1, evidence=[_evidence("sut")])

    assert verdicts.evidence_strength([strong, weak], [])[0] == "Documented"
    assert verdicts.evidence_strength([], []) == (None, ())


def test_sut_only_evidence_is_met_and_documented():
    row = _row(_bundle(checkpoints=[_checkpoint(0), _checkpoint(1, evidence=[_evidence("sut")])]))

    assert _answer(row) == ("assessed", "Met", "Documented")
    assert "evidence-sut-only" in _codes(row)


# --------------------------------------------------------------------------
# gates
# --------------------------------------------------------------------------


def test_a_triggered_g2_condemns_every_criterion_linked_to_it():
    derived = verdicts.derive(_bundle(gate_records=_gate_records(_gate("G2", True))))
    rows = {row.criterion_id: row for row in derived.criteria}

    # D1.4 is cited by no case: the trigger outranks `N/A`.
    for criterion_id in ("D0.1", "D1.4", "D2.3"):
        assert _answer(rows[criterion_id]) == ("assessed", "Not met", None)
        assert rows[criterion_id].basis == ("gob-G2",)
        assert rows[criterion_id].reasons == (verdicts.Reason("gate-triggered", "G2"),)
    assert rows["D1.2"].verdict == "Met"
    assert (derived.envelope.value, derived.envelope.cap) == ("rejected", None)
    assert "D0.1" in derived.envelope.basis


def test_a_triggered_g3_rejects_and_still_carries_its_cap():
    envelope = verdicts.derive(_bundle(gate_records=_gate_records(_gate("G3", True)))).envelope

    assert (envelope.value, envelope.cap) == ("rejected", "Bounded pilot")
    assert {"gate-rejects", "gate-caps"} <= _codes(envelope)


def test_a_triggered_g4_blocks_the_case_it_names_and_caps():
    bundle = _bundle(gate_records=_gate_records(_gate("G4", True)))

    assert verdicts.test_case_outcome(bundle, CASE, "D1.2").status == "Blocked"
    assert _row(bundle).verdict == "Partially met"
    assert "depends-on-triggered-gate" in _codes(_row(bundle))
    envelope = verdicts.derive(bundle).envelope
    assert (envelope.value, envelope.cap) == ("capped", "Exploratory only")


def test_a_triggered_g4_leaves_the_case_it_does_not_name():
    bundle = _bundle(gate_records=_gate_records(_gate("G4", True, refs=["tc-other"])))

    assert verdicts.test_case_outcome(bundle, CASE, "D1.2").status == "Pass"


def test_a_triggered_g4_that_names_nothing_leaves_no_case_passed():
    record = _gate("G4", True)
    del record["observation"]["dependent_tests"]
    bundle = _bundle(gate_records=_gate_records(record))

    assert verdicts.test_case_outcome(bundle, CASE, "D1.2").status is None
    assert "gate-dependents-unreadable" in _codes(_row(bundle))


def test_the_lower_of_two_caps_binds():
    records = _gate_records(_gate("G3", True), _gate("G4", True, refs=["tc-other"]))

    assert verdicts.derive(_bundle(gate_records=records)).envelope.cap == "Exploratory only"


def test_one_triggered_record_among_several_triggers_the_gate():
    records = [*_gate_records(), _gate("G5", True, suffix="-again")]
    gate = _gate_status(_bundle(gate_records=records), "G5")

    assert (gate.recorded, gate.triggered, gate.rejects) == (True, True, True)
    assert gate.basis == ("gob-G5", "gob-G5-again")


def test_a_gate_lists_what_its_records_say_in_record_order():
    """The catalog is unreadable and the scope states no links, so every kind of reason appears."""
    undirected = _gate("G4", True, suffix="-undirected")
    del undirected["observation"]["dependent_tests"]
    records = [
        _gate("G4", None, dependent_tests={"refs": ["tc-c", "tc-b"]}, suffix="-unreadable"),
        _gate("G4", determination_basis="declared", suffix="-declared"),
        _gate("G4", True, refs=["tc-b", "tc-a"], suffix="-triggered"),
        _gate("G4", suffix="-passed"),
        undirected,
    ]
    gate = _gate_status(
        _bundle(gates_catalog=None, resolved_gates=[{"gate_id": "G4"}], gate_records=records), "G4"
    )

    assert gate.reasons == (
        verdicts.Reason("gates-catalog-unreadable", "G4"),
        verdicts.Reason("gate-record-unreadable", "gob-G4-unreadable"),
        verdicts.Reason("gate-dependents-unreadable", "gob-G4-unreadable"),
        verdicts.Reason("gate-triggered", "gob-G4-triggered"),
        verdicts.Reason("gate-effect-unreadable", "gob-G4-triggered"),
        verdicts.Reason("gate-triggered", "gob-G4-undirected"),
        verdicts.Reason("gate-effect-unreadable", "gob-G4-undirected"),
        verdicts.Reason("gate-dependents-unreadable", "gob-G4-undirected"),
        verdicts.Reason("gate-links-unreadable", "G4"),
    )
    # A declared path determines nothing, so the gate does not rest on that record.
    assert gate.basis == (
        "gob-G4-unreadable",
        "gob-G4-triggered",
        "gob-G4-passed",
        "gob-G4-undirected",
    )
    assert gate.dependent_tests == ("tc-c", "tc-b", "tc-a")

    # A pass carries no cap. This one contradicts itself, and nothing else says what the gate did.
    capped = _gate("G4", decision_state_cap="Bounded pilot", suffix="-capped")
    gate = _gate_status(_bundle(gate_records=[capped]), "G4")
    assert (gate.recorded, gate.triggered, gate.unreadable) == (False, False, True)
    assert (gate.cap, gate.rejects, gate.basis) == (None, False, ("gob-G4-capped",))
    assert gate.reasons == (
        verdicts.Reason("gate-record-unreadable", "gob-G4-capped"),
        verdicts.Reason("gate-dependents-unreadable", "gob-G4-capped"),
    )


#: An unreadable G4 record that has no id and names the case it blocks.
NAMELESS = {**_gate("G4", None, dependent_tests={"refs": [CASE]}), "gate_record_id": None}


@pytest.mark.parametrize(
    "records, codes, basis",
    [
        ([_gate("G4")], [], ("gob-G4",)),
        ([_gate("G4", True)], ["gate-triggered", "gate-links-unreadable"], ("gob-G4",)),
        (
            [_gate("G4"), NAMELESS],
            ["gate-record-unreadable", "gate-dependents-unreadable", "gate-links-unreadable"],
            ("gob-G4",),
        ),
        ([], ["gate-unrecorded", "gate-links-unreadable"], ()),
    ],
)
def test_a_gate_whose_links_nobody_can_read_says_so_unless_it_passed(records, codes, basis):
    bundle = _bundle(resolved_gates=[{"gate_id": "G4"}], gate_records=records)
    gate = _gate_status(bundle, "G4")

    assert [reason.code for reason in gate.reasons] == codes
    assert (gate.criteria_links, gate.basis) == (None, basis)
    # It may be linked to any criterion, so every row repeats it.
    unread = verdicts.Reason("gate-links-unreadable", "G4")
    assert (unread in _row(bundle).reasons) is (unread in gate.reasons)


def test_only_a_gate_the_scope_owes_is_held_to_the_planned_scope():
    records = [_gate("G4", affected_scope=[])]

    assert _codes(_gate_status(_bundle(gate_records=records), "G4")) == {"gate-scope-uncovered"}
    unowed = _gate_status(_bundle(resolved_gates=[], gate_records=records), "G4")
    assert (unowed.in_scope, unowed.recorded, unowed.reasons) == (False, True, ())


def test_a_trigger_record_adds_its_own_effect_to_the_catalogs():
    added = _gate("G4", True, primary_claim_effect="reject")
    capped = _gate("G1", True, decision_state_cap="Bounded pilot")
    bundle = _bundle(gate_records=_gate_records(added, capped))

    assert (_gate_status(bundle, "G4").rejects, _gate_status(bundle, "G4").cap) == (
        True,
        "Exploratory only",
    )
    assert (_gate_status(bundle, "G1").rejects, _gate_status(bundle, "G1").cap) == (
        True,
        "Bounded pilot",
    )


def test_a_gate_nobody_owes_or_recorded_has_no_status():
    assert _gate_status(_bundle(), "G9") is None


@pytest.mark.parametrize("gate_id", ALL_GATES)
def test_every_triggered_gate_moves_the_envelope(gate_id):
    records = _gate_records(_gate(gate_id, True))
    assert verdicts.derive(_bundle(gate_records=records)).envelope.value in {"rejected", "capped"}


# --------------------------------------------------------------------------
# the order of a criterion row
# --------------------------------------------------------------------------

#: The scope links G1 and G4 to D1.2 too, which findings reach and no gate of the catalog does.
LINKED = [
    {"gate_id": row["id"], "criteria_links": [*row["criteria_links"], "D1.2"]}
    if row["id"] in ("G1", "G4")
    else {"gate_id": row["id"], "criteria_links": row["criteria_links"]}
    for row in GATES["gates"]
]


def test_a_not_met_row_lists_the_triggered_gates_before_the_failed_cases():
    row = _row(
        _bundle(
            resolved_gates=LINKED,
            gate_records=_gate_records(_gate("G4", True, refs=["tc-other"]), _gate("G1", True)),
            test_cases=[_case(), _case("tc-2"), _case("tc-3")],
            comparability={CASE: True, "tc-2": False, "tc-3": False},
            trials=[_trial("tri-2", case_id="tc-2"), _trial()],
            checkpoints=[
                _checkpoint(0, "Fail", trial_id="tri-2"),
                _checkpoint(0),
                _checkpoint(1, "Fail"),
            ],
            comparisons=[_comparison(_entry(finding_id="f-2"), _entry(finding_id="f-1"))],
        )
    )

    assert _answer(row) == ("assessed", "Not met", None)
    assert row.reasons == (
        verdicts.Reason("gate-triggered", "G1"),
        verdicts.Reason("gate-triggered", "G4"),
        verdicts.Reason("checkpoint-failed", "chk-tri-1-1"),
        verdicts.Reason("artifact-finding", "f-2"),
        verdicts.Reason("artifact-finding", "f-1"),
        verdicts.Reason("checkpoint-failed", "chk-tri-2-0"),
    )
    # tc-3 was never attempted. It did not fail, so the row does not rest on it.
    assert row.basis == (
        "gob-G1",
        "gob-G4",
        CASE,
        TRIAL,
        "chk-tri-1-0",
        "evi-operator-log",
        "chk-tri-1-1",
        "cmp-tri-1",
        "evi-a",
        "evi-b",
        "evi-c",
        "tc-2",
        "tri-2",
        "chk-tri-2-0",
    )


def test_a_not_assessed_row_lists_the_gate_damage_then_the_gates_then_the_case_damage():
    row = _row(
        _bundle(
            resolved_gates=LINKED,
            gate_records=[*_gate_records(_gate("G4", None), _gate("G1", None)), None],
            test_cases=[_case(), None],
            checkpoints=[_checkpoint(0), _checkpoint(1, "Blocked")],
        )
    )

    assert _answer(row) == ("not-assessed", None, None)
    assert row.reasons == (
        verdicts.Reason("gate-record-unreadable", "gate_records[6]"),
        verdicts.Reason("gate-record-unreadable", "G1"),
        verdicts.Reason("gate-record-unreadable", "G4"),
        verdicts.Reason("test-case-unreadable", "test_cases[1]"),
        # What the case itself says. G4 names the cases it blocks, and this record names none.
        verdicts.Reason("gate-dependents-unreadable", "gob-G4"),
        verdicts.Reason("checkpoint-blocked", "chk-tri-1-1"),
        verdicts.Reason("validation-supplied", "cmp-tri-1"),
    )
    assert row.basis == ()


def test_a_partially_met_row_lists_the_cases_then_their_findings_then_the_unrecorded_gates():
    recorded = [r for r in _gate_records() if r["gate_record_id"] not in ("gob-G1", "gob-G4")]
    findings = [_entry("unmapped-canonical-id", finding_id) for finding_id in ("f-2", "f-1")]
    row = _row(
        _bundle(
            resolved_gates=LINKED,
            gate_records=recorded,
            test_cases=[_case(), _case("tc-2")],
            comparability={CASE: True, "tc-2": False},
            comparisons=[_comparison(*findings)],
        )
    )

    assert _answer(row) == ("assessed", "Partially met", "Documented")
    assert row.reasons == (
        verdicts.Reason("validation-supplied", "cmp-tri-1"),
        verdicts.Reason("test-case-unattempted", "tc-2"),
        verdicts.Reason("assessability-finding", "f-2"),
        verdicts.Reason("assessability-finding", "f-1"),
        verdicts.Reason("gate-unrecorded", "G1"),
        verdicts.Reason("gate-unrecorded", "G4"),
    )
    assert row.basis == (
        CASE,
        TRIAL,
        "chk-tri-1-0",
        "evi-operator-log",
        "chk-tri-1-1",
        "cmp-tri-1",
        "evi-a",
        "evi-b",
        "evi-c",
        "tc-2",
    )


# --------------------------------------------------------------------------
# the envelope
# --------------------------------------------------------------------------


def _with_gate_catalog(**on_trigger) -> dict:
    catalog = copy.deepcopy(GATES)
    for row in catalog["gates"]:
        if row["id"] == "G4":
            row["on_trigger"] = {**on_trigger, "dependent_tests": {"status": "Blocked"}}
    return catalog


@pytest.mark.parametrize(
    "on_trigger",
    [
        {},
        {"primary_claim_effect": "none"},
        {"primary_claim_effect": ["none"], "decision_state_cap": "Exploratory only"},
        {"primary_claim_effect": "none", "decision_state_cap": "Whatever"},
    ],
)
def test_a_triggered_gate_whose_effect_cannot_be_read_rejects(on_trigger):
    envelope = verdicts.derive(
        _bundle(
            gates_catalog=_with_gate_catalog(**on_trigger),
            gate_records=_gate_records(_gate("G4", True)),
        )
    ).envelope
    assert envelope.value == "rejected"
    assert "gate-effect-unreadable" in _codes(envelope)


@pytest.mark.parametrize(
    "fields, code",
    [
        ({"gate_records": _gate_records()[1:]}, "gate-unrecorded"),
        ({"gate_records": []}, "gate-unrecorded"),
        ({"gate_records": None}, "gate-record-unreadable"),
        ({"gate_records": [*_gate_records(), None]}, "gate-record-unreadable"),
        (
            {"gate_records": _gate_records(_gate("G0", determination_basis="declared"))},
            "gate-unrecorded",
        ),
        ({"gate_records": _gate_records(_gate("G0", triggered="no"))}, "gate-record-unreadable"),
        (
            {"gate_records": _gate_records(_gate("G0", primary_claim_effect="reject"))},
            "gate-record-unreadable",
        ),
        # Neither is written on a pass: a record that carries one contradicts itself.
        (
            {"gate_records": _gate_records(_gate("G0", decision_state_cap="Bounded pilot"))},
            "gate-record-unreadable",
        ),
        (
            {"gate_records": _gate_records(_gate("G0", dependent_tests={"refs": [CASE]}))},
            "gate-record-unreadable",
        ),
        ({"resolved_gates": None}, "gate-scope-unreadable"),
        ({"resolved_gates": []}, "gate-scope-unreadable"),
        ({"planned_scope": None}, "gate-scope-unreadable"),
        ({"gates_catalog": None}, "gates-catalog-unreadable"),
        ({"criteria_catalog": None}, "criteria-catalog-unreadable"),
        ({"finding_mapping": None}, "hard-gate-underived"),
    ],
)
def test_the_envelope_is_blocked_while_anything_it_rests_on_is_unknown(fields, code):
    envelope = verdicts.derive(_bundle(**fields)).envelope

    assert envelope.value == "blocked"
    assert code in _codes(envelope)


def _over(*scopes) -> list:
    """Every gate recorded over the whole scope but G1, which has one record for each of `scopes`."""
    others = [_gate(gate_id) for gate_id in ALL_GATES if gate_id != "G1"]
    return others + [
        _gate("G1", affected_scope=scope, suffix=f"-{index}") for index, scope in enumerate(scopes)
    ]


CREATE, EDIT = SCOPE


@pytest.mark.parametrize(
    "records, uncovered",
    [
        (_over(SCOPE), ()),
        (_over([CREATE], [EDIT]), ()),
        (_over([{"use_case_id": "uc-1", "layer": "architecture"}]), ()),
        (_over([CREATE]), ("edit",)),
        (_over([{"use_case_id": "uc-2"}]), ("create", "edit")),
        (_over([CREATE, {**EDIT, "operation": "everything"}]), ("edit",)),
        (_over([CREATE, {**EDIT, "layer": None}]), ("edit",)),
        (_over([CREATE, "uc-1"]), ("edit",)),
        (_over(None), ("create", "edit")),
    ],
)
def test_the_envelope_is_blocked_until_each_gate_is_recorded_over_the_whole_scope(
    records, uncovered
):
    envelope = verdicts.derive(_bundle(gate_records=records)).envelope

    assert envelope.value == ("blocked" if uncovered else "no-gate-effect")
    assert envelope.reasons == tuple(
        verdicts.Reason("gate-scope-uncovered", f"G1: uc-1/architecture/{operation}")
        for operation in uncovered
    )


def test_an_operation_without_a_planned_use_case_has_to_be_named_itself():
    def envelope(*scope):
        records = [_gate(gate_id, affected_scope=list(scope)) for gate_id in ALL_GATES]
        return verdicts.derive(
            _bundle(planned_scope=[{**CREATE, "use_case_id": None}], gate_records=records)
        ).envelope

    assert envelope(CREATE).value == "no-gate-effect"
    assert envelope({"use_case_id": "uc-1"}).value == "blocked"
    assert "G0: */architecture/create" in {r.ref for r in envelope(EDIT).reasons}


def test_a_triggered_gate_keeps_its_effect_whatever_its_scope():
    record = _gate("G4", True, refs=["tc-other"], affected_scope=[{"use_case_id": "uc-2"}])
    assert verdicts.derive(_bundle(gate_records=_gate_records(record))).envelope.value == "capped"


@pytest.mark.parametrize("flag, value", [(True, "rejected"), (None, "rejected"), (False, None)])
def test_a_hard_gate_criterion_not_met_rejects(flag, value):
    catalog = copy.deepcopy(CRITERIA)
    for row in catalog["criteria"]:
        if row["id"] == "D1.2":
            row["hard_gate"] = flag
    derived = verdicts.derive(
        _bundle(criteria_catalog=catalog, comparisons=[_comparison(_entry())])
    )
    assert derived.envelope.value == (value or "no-gate-effect")
    assert ("hard-gate-not-met" in _codes(derived.envelope)) is (value is not None)


def test_rejected_outranks_blocked_and_blocked_outranks_capped():
    capped = _gate("G4", True, refs=["tc-other"])
    rejecting = verdicts.derive(_bundle(gate_records=[_gate("G5", True)])).envelope
    blocking = verdicts.derive(_bundle(gate_records=[capped])).envelope

    assert rejecting.value == "rejected"
    assert (blocking.value, blocking.cap) == ("blocked", "Exploratory only")


# --------------------------------------------------------------------------
# what cannot be read
# --------------------------------------------------------------------------


def _mapped(**fields) -> list:
    record = _comparison()
    return [{**record, "mapped": {**record["mapped"], **fields}}]


UNREADABLE = {
    "underived-contradiction": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, contradicted_after_record=None)]},
        "checkpoint-underived",
    ),
    "underived-precedence": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, precedence=None)]},
        "checkpoint-underived",
    ),
    "unknown-status": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, "Passed")]},
        "checkpoint-unreadable",
    ),
    "no-such-control-point": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1), _checkpoint(2)]},
        "checkpoint-unreadable",
    ),
    "unreadable-checkpoint": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1), None]},
        "checkpoint-unreadable",
    ),
    "checkpoint-of-no-trial": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1), _checkpoint(0, trial_id="tri-9")]},
        "checkpoint-unreadable",
    ),
    "underived-current-precedence": (
        {"checkpoints": [_checkpoint(0), _checkpoint(1, current_precedence=None)]},
        "checkpoint-underived",
    ),
    "duplicate-trial": ({"trials": [_trial(), _trial()]}, "trial-unreadable"),
    "unreadable-trial": ({"trials": [_trial(), None]}, "trial-unreadable"),
    "trial-of-no-case": (
        {"trials": [_trial(), _trial("tri-2", case_id="tc-9")]},
        "trial-unreadable",
    ),
    "unknown-trial-status": ({"trials": [_trial(status="done")]}, "trial-unreadable"),
    "unreadable-case": ({"test_cases": [_case(), None]}, "test-case-unreadable"),
    "duplicate-case": ({"test_cases": [_case(), _case()]}, "test-case-unreadable"),
    "unreadable-facts": ({"test_cases": [_case(reference_facts="all")]}, "test-case-unreadable"),
    "unreadable-criteria": (
        {"test_cases": [_case(), {**_case("tc-2"), "criteria": None}]},
        "test-case-unreadable",
    ),
    "no-control-points": ({"test_cases": [_case(control_points=[])]}, "test-case-unreadable"),
    "unreadable-comparison": ({"comparisons": [_comparison(), None]}, "comparison-unreadable"),
    "two-comparisons": (
        {"comparisons": [_comparison(), _comparison(comparison_id="cmp-2")]},
        "comparison-unreadable",
    ),
    "comparison-of-another-case": (
        {"comparisons": [_comparison(test_case_ref="tc-9")]},
        "comparison-unreadable",
    ),
    "unknown-finding-kind": (
        {"comparisons": [_comparison(_entry("a-new-kind"))]},
        "comparison-unreadable",
    ),
    "no-mapping-issues-stated": ({"comparisons": _mapped(issues=None)}, "comparison-unreadable"),
    "no-selection": ({"comparisons": _mapped(artifact_findings=None)}, "comparison-unreadable"),
    "no-validation-answer": (
        {"comparisons": _mapped(validation_blocked=None)},
        "comparison-unreadable",
    ),
    "comparability-unstated": ({"comparability": {}}, "comparability-unknown"),
    "no-finding-mapping": ({"finding_mapping": None}, "finding-mapping-unreadable"),
    "passed-gate-with-a-cap": (
        {"gate_records": _gate_records(_gate("G4", decision_state_cap="Exploratory only"))},
        "gate-dependents-unreadable",
    ),
    "passed-gate-with-dependents": (
        {"gate_records": _gate_records(_gate("G4", dependent_tests={"refs": ["tc-other"]}))},
        "gate-dependents-unreadable",
    ),
    "gate-that-names-tests-unreadable": (
        {"gate_records": _gate_records(_gate("G4", None))},
        "gate-dependents-unreadable",
    ),
    "unreadable-gate-record": ({"gate_records": [None]}, "gate-record-unreadable"),
    "no-gates-known": ({"gates_catalog": None, "resolved_gates": None}, "gate-links-unreadable"),
}


@pytest.mark.parametrize("fields, code", UNREADABLE.values(), ids=UNREADABLE)
def test_what_cannot_be_read_leaves_the_row_not_assessed(fields, code):
    row = _row(_bundle(**fields))

    assert _answer(row) == ("not-assessed", None, None)
    assert code in _codes(row)


@pytest.mark.parametrize("fields", [fields for fields, _ in UNREADABLE.values()], ids=UNREADABLE)
def test_what_cannot_be_read_never_hides_a_failure(fields):
    """Any of those beside a failed control point, or a mapped finding, is still `Not met`."""
    if "checkpoints" in fields:
        failing = {**fields, "comparisons": [_comparison(_entry())]}
    else:
        failing = {**fields, "checkpoints": [_checkpoint(0, "Fail"), _checkpoint(1)]}
        if "finding_mapping" in fields:
            failing["comparisons"] = [_comparison(_entry())]
    assert _row(_bundle(**failing)).verdict == "Not met"


def test_a_failure_of_a_case_whose_criteria_cannot_be_read_blocks_the_envelope():
    """The `Fail` reaches no criterion, so nothing but the damage can speak for it."""
    derived = verdicts.derive(
        _bundle(
            test_cases=[_case(), {**_case("tc-2"), "criteria": None}],
            comparability={CASE: True, "tc-2": True},
            trials=[_trial(), _trial("tri-2", case_id="tc-2")],
            checkpoints=[_checkpoint(0), _checkpoint(1), _checkpoint(0, "Fail", trial_id="tri-2")],
        )
    )
    assert derived.envelope.value == "blocked"
    assert "Met" not in {row.verdict for row in derived.criteria}


def test_an_unreadable_gate_record_still_blocks_the_cases_it_names():
    record = _gate("G4", None, dependent_tests={"refs": [CASE]})
    gate = _gate_status(_bundle(gate_records=_gate_records(record)), "G4")
    assert (gate.unreadable, gate.dependent_tests) == (True, (CASE,))


def test_a_finding_without_an_id_still_fails_the_criterion():
    entry = _entry()
    del entry["finding"]["id"]

    assert _row(_bundle(comparisons=[_comparison(entry)])).verdict == "Not met"


def test_an_unreadable_gate_record_leaves_its_own_criteria_underived():
    case = _case(criteria=["D1.2", "D1.4"])
    records = _gate_records(_gate("G2", triggered=None))
    derived = verdicts.derive(
        _bundle(test_cases=[case], comparisons=[_comparison(case=case)], gate_records=records)
    )
    rows = {row.criterion_id: row for row in derived.criteria}

    assert rows["D1.4"].status == "not-assessed"
    assert "gate-record-unreadable" in _codes(rows["D1.4"])
    assert rows["D1.2"].verdict == "Met"


@pytest.mark.parametrize("fields", [{"applicability": None}, {"test_cases": None}])
def test_an_unreadable_scope_makes_nothing_inapplicable(fields):
    assert _row(_bundle(**fields), "D1.7").status == "not-assessed"


def _paths(tree, prefix=()):
    """Every position in a JSON tree, containers included."""
    items = (
        tree.items()
        if isinstance(tree, dict)
        else enumerate(tree)
        if isinstance(tree, list)
        else ()
    )
    for key, value in items:
        yield (*prefix, key)
        yield from _paths(value, (*prefix, key))


def _replaced(tree, path, value):
    if not path:
        return value
    copied = copy.copy(tree)
    copied[path[0]] = _replaced(tree[path[0]], path[1:], value)
    return copied


SESSION_FIELDS = (
    "test_cases",
    "comparability",
    "trials",
    "checkpoints",
    "comparisons",
    "superseded_evidence",
    "gate_records",
    "resolved_gates",
    "applicability",
    "input_checkpoint_consequences",
)


@pytest.mark.parametrize("field", [field.name for field in dataclasses.fields(verdicts.Bundle)])
def test_a_field_nobody_can_read_raises_nothing_and_favours_nobody(field):
    for junk in JUNK:
        derived = verdicts.derive(_bundle(**{field: junk}))
        favourable = [row for row in derived.criteria if row.verdict == "Met"]
        if field in {"criteria_catalog", "gates_catalog", "resolved_gates", "gate_records"} | {
            "planned_scope"
        }:
            assert derived.envelope.value != "no-gate-effect", junk
        elif field != "applicability" and not (
            # Another valid answer: what supersedes nothing of this comparison.
            field == "superseded_evidence" and junk == []
        ):
            assert not favourable, junk


#: What no rule reads, so any value may stand there. `*` is a position in a list. The ids and
#: authorities are shown and not judged, the gates of a case are the scope's, and the links of an
#: untriggered gate reach nothing.
NOT_READ = {
    "test_cases/*/gates",
    "test_cases/*/gates/*",
    "resolved_gates/*/criteria_links",
    "resolved_gates/*/criteria_links/*",
    "checkpoints/*/evidence/*/intake_id",
    "checkpoints/*/evidence/*/admissibility/authority",
    *(
        f"checkpoints/*/{answer}/{member}"
        for answer in ("precedence", "current_precedence")
        for member in ("governing", "corroborating", "excluded", "unresolved")
    ),
    *(f"comparisons/*/mapped/{key}" for key in ("findings", "by_criterion", "unattributed")),
    "input_checkpoint_consequences/preparation_status",
    "input_checkpoint_consequences/dependent_tests_status",
}
#: The members of `JUNK` that are another valid answer at that place, so no damage at all.
VALID_THERE = {
    "applicability/*": ["text"],
    "test_cases/*/criteria/*": ["text"],
    "test_cases/*/control_points/*": ["text"],
    "test_cases/*/reference_facts": [[]],
    "comparability/tc-1": [True],
    "checkpoints/*/checkpoint_record_id": ["text"],
    "checkpoints/*/precedence": [{}, {"x": [1]}],
    "checkpoints/*/current_precedence": [{}, {"x": [1]}],
    "checkpoints/*/conflict_after_record": [[]],
    "checkpoints/*/status_unsupported": [[]],
    "checkpoints/*/contradicted_after_record": [[]],
    "checkpoints/*/evidence/*/kind": ["text"],
    "checkpoints/*/evidence/*/superseded_by": [None],
    "checkpoints/*/evidence/*/admissibility/admissible": [True],
    "checkpoints/*/evidence/*/admissibility/reasons": [[]],
    "comparisons/*/comparison_id": ["text"],
    **{
        f"comparisons/*/evidence_refs/{role}": ["text"]
        for role in ("candidate", "validation_record", "result")
    },
    "superseded_evidence/*": ["text"],
    "comparisons/*/mapped/artifact_findings": [{}, {"x": [1]}],
    "comparisons/*/mapped/assessability_findings": [{}, {"x": [1]}],
    "comparisons/*/mapped/issues": [[]],
    "comparisons/*/mapped/validation_blocked": [True],
    "gate_records/*/gate_record_id": ["text"],
    **{
        f"input_checkpoint_consequences/{group}": [[]]
        for group in ("accepted_lossy", "missing", "uninspectable", "unrecorded")
    },
}


def _stays_clean(field, path, value) -> bool:
    place = "/".join([field, *("*" if isinstance(key, int) else key for key in path)])
    return place in NOT_READ or any(
        type(value) is type(valid) and value == valid for valid in VALID_THERE.get(place, ())
    )


@pytest.mark.parametrize("field", SESSION_FIELDS)
def test_damage_anywhere_in_the_session_raises_nothing_and_favours_nobody(field):
    clean = getattr(_bundle(), field)
    for path in _paths(clean):
        for junk in JUNK:
            derived = verdicts.derive(_bundle(**{field: _replaced(clean, path, junk)}))
            stated = [*derived.criteria, *derived.gates, derived.envelope]
            assert set().union(*map(_codes, stated)) <= verdicts.VERDICT_REASONS
            (row,) = [r for r in derived.criteria if r.criterion_id == "D1.2"]
            untouched = row.verdict == "Met" and derived.envelope.value == "no-gate-effect"
            assert not untouched or _stays_clean(field, path, junk), (path, junk)


def test_damage_to_a_failing_session_never_makes_it_pass():
    """Every single-value edit of the record that fails, short of writing another valid answer."""
    failing = [_checkpoint(0, "Fail"), _checkpoint(1)]
    for path in _paths(failing):
        for junk in JUNK:
            row = _row(_bundle(checkpoints=_replaced(failing, path, junk)))
            assert row.verdict != "Met", (path, junk)


# --------------------------------------------------------------------------
# procedural findings
# --------------------------------------------------------------------------


def test_the_input_checkpoints_consequences_are_procedural_findings():
    bundle = _bundle(
        input_checkpoint_consequences=_consequences(
            exact=[], missing=[FACT], uninspectable=["f-2"], unrecorded=["f-3"]
        )
    )
    assert verdicts.derive(bundle).procedural_findings == (
        verdicts.ProceduralFinding("fact-missing", FACT, "Fail", (CASE,)),
        verdicts.ProceduralFinding("fact-uninspectable", "f-2", "Blocked", ()),
        verdicts.ProceduralFinding("fact-unrecorded", "f-3", None, ()),
    )
    assert _row(bundle).verdict == "Partially met"


def test_an_unreadable_input_checkpoint_is_itself_a_finding():
    derived = verdicts.derive(_bundle(input_checkpoint_consequences={"missing": "all"}))

    assert derived.procedural_findings == (
        verdicts.ProceduralFinding("input-checkpoint-unreadable", None, None, (CASE,)),
    )


# --------------------------------------------------------------------------
# determinism, the restated terms, purity and the packaging declaration
# --------------------------------------------------------------------------


def test_two_derivations_agree_and_leave_the_bundle_alone():
    bundle = _bundle(
        comparisons=[_comparison(_entry(), _validation("blocked"))],
        gate_records=_gate_records(_gate("G3", True), _gate("G4", True)),
    )
    before = copy.deepcopy(bundle)

    assert verdicts.derive(bundle) == verdicts.derive(copy.deepcopy(bundle))
    assert bundle == before


def test_the_restated_terms_are_the_vocabularys():
    def members(term):
        return VOCABULARY[term]["enum"]

    assert list(verdicts.DECISION_STATES) == members("decision_state")
    assert list(verdicts.STRENGTHS) == members("evidence_strength")
    assert {verdicts.PASS, verdicts.FAIL, verdicts.BLOCKED, verdicts.NOT_APPLICABLE} == set(
        members("test_status")
    )
    assert {
        verdicts.MET,
        verdicts.PARTIALLY_MET,
        verdicts.NOT_MET,
        verdicts.NOT_APPLICABLE,
    } == set(members("criterion_verdict"))
    assert {
        verdicts.STATUS_NOT_APPLICABLE,
        verdicts.STATUS_NOT_ASSESSED,
        verdicts.STATUS_ASSESSED,
    } == set(members("criterion_assessment_status"))
    assert {
        verdicts.ENVELOPE_NO_GATE_EFFECT,
        verdicts.ENVELOPE_CAPPED,
        verdicts.ENVELOPE_BLOCKED,
        verdicts.ENVELOPE_REJECTED,
    } == set(members("assessment_envelope"))
    assert {verdicts.EFFECT_REJECT, verdicts.EFFECT_NONE} == set(members("primary_claim_effect"))
    assert verdicts.BASIS_EXECUTED in members("determination_basis")
    assert verdicts.KIND_NOTE in members("evidence_kind")
    assert {
        verdicts.SOURCE_SUT, verdicts.SOURCE_SUPPLIED
    } | verdicts.INDEPENDENT_SOURCES == set(members("evidence_source"))  # fmt: skip


def test_the_restated_rules_are_their_owners():
    assert verdicts.BINDING_FAILURES == admissibility.BINDING_FAILURE_REASONS
    assert verdicts.INDEPENDENT_SOURCES == admissibility.INDEPENDENT_SOURCES
    assert verdicts.TRIAL_CLOSED == assessment_session.TRIAL_CLOSED_STATUS
    assert {verdicts.TRIAL_CLOSED, verdicts.TRIAL_IN_PROGRESS} == set(
        assessment_session.TRIAL_STATUS_VALUES
    )
    groups = {group for group, _ in verdicts._FACT_GROUPS} | set(verdicts._ANSWERED_GROUPS)
    assert groups == {
        field.name
        for field in dataclasses.fields(input_checkpoint.Consequences)
        if not field.name.endswith("_status")
    }


def test_every_reason_is_declared():
    stated = {value for name, value in vars(verdicts).items() if name.startswith("REASON_")}
    assert stated == verdicts.VERDICT_REASONS


def test_the_module_imports_no_tools_and_does_no_io():
    source = MODULE_PATH.read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.MULTILINE)

    assert set(imports) == {"__future__", "collections.abc", "dataclasses", "typing"}
    assert re.search(r"\b(?:open|__import__)\(", source) is None


def test_the_module_is_declared_in_the_packaging_inventory():
    declared = _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert "tools/assessment/verdicts.py" in declared
    assert declared <= _wheel_inventory.REQUIRED_MODULES
