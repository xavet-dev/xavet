"""Tests for `tools/assessment/finding_mapping.py` -- the pure finding-to-criterion mapper (M3C).

The oracle's own constants and its own `validation-not-clean` sentence are read here rather than
restated, because the module under test may import neither.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from tools.assessment import catalog_loader, finding_mapping
from tools.assessment import schema as schema_module
from tools.assessment.catalog import render
from tools.assessment.compare import comparison, oracle
from tools.assessment.finding_mapping import (
    MappingIssue,
    map_result,
    validation_outcome,
)
from tools.assessment.tests import _wheel_inventory

MODULE_PATH = Path(finding_mapping.__file__)
ONE_OF_EVERY_KIND = (
    MODULE_PATH.parent / "fixtures" / "comparison-result" / "valid" / "one-of-every-kind.json"
)

MAPPING = catalog_loader.load_finding_mapping()
EVERY_CRITERION = sorted(catalog_loader.known_criterion_ids())
EVERY_GATE = ["G0", "G1", "G2", "G3", "G4", "G5"]
BLOCKED_REASONS = render.load_vocabulary()["$defs"]["arxml_blocked_reason"]["enum"]

#: The kinds whose row stops at D1.2.
D1_2_ONLY = {"unmapped-canonical-id", "candidate-repair", "validation-not-clean"}


def _case(*criteria, gates=EVERY_GATE) -> dict:
    return {"criteria": list(criteria), "gates": list(gates)}


def _every_kind() -> dict:
    return json.loads(ONE_OF_EVERY_KIND.read_text(encoding="utf-8"))


def _entry(kind="field-mismatch", *, finding_id="f-1", category=None, **fields) -> dict:
    finding = {
        "id": finding_id,
        "finding_category": category or oracle.FINDING_CATEGORIES.get(kind, "artifact"),
        "description": "a description",
        **fields,
    }
    return {"kind": kind, "finding": finding}


def _validation_entry(outcome, *, key="export.arxml", reason=None, violations=0) -> dict:
    """The entry the real oracle and the real stamping produce for this outcome."""
    drafts = oracle._validation_not_clean(
        oracle.ValidationOutcome(
            document_key=key, outcome=outcome, reason=reason, violation_count=violations
        ),
        oracle.ComparisonPolicy(test_case_id="tc-1"),
    )
    (entry,) = comparison.stamp(drafts, detected_at="2026-12-13T00:00:00Z")
    return entry


def _map(*entries, case=None, mapping=MAPPING):
    return map_result(
        {"results": list(entries)},
        test_case=_case("D1.2", "D1.4") if case is None else case,
        mapping=mapping,
    )


def _assert_counts(mapped):
    """Its one finding counts against the artifact, in every form of the answer."""
    (entry,) = mapped.findings
    ids = (entry["finding"]["id"],)
    assert mapped.artifact_findings == mapped.by_criterion
    assert mapped.artifact_findings["D1.2"] == mapped.against_artifact == ids


def _kinds(entries) -> list:
    return [entry["kind"] for entry in entries]


# --------------------------------------------------------------------------
# attribution: the row intersected with the test case
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "criteria, reached",
    [
        (EVERY_CRITERION, {"D1.2", "D1.4"}),
        (["D1.2"], {"D1.2"}),
        (["D1.4"], {"D1.4"}),
        (["D0.1", "D3.2"], set()),
    ],
    ids=["all-criteria", "only-D1.2", "only-D1.4", "none-of-the-row"],
)
def test_every_kind_is_attributed_to_its_row_within_the_test_case(criteria, reached):
    result = _every_kind()
    mapped = map_result(result, test_case=_case(*criteria), mapping=MAPPING)

    assert _kinds(mapped.findings) == list(oracle.FINDING_KINDS)
    expected_by_criterion: dict = {}
    expected_unattributed = []
    for entry in mapped.findings:
        row = {"D1.2"} if entry["kind"] in D1_2_ONLY else {"D1.2", "D1.4"}
        assert entry["finding"]["criterion_refs"] == sorted(row & reached), entry["kind"]
        assert entry["finding"]["gate_refs"] == []
        for criterion in row & reached:
            expected_by_criterion.setdefault(criterion, []).append(entry["finding"]["id"])
        if not row & reached:
            expected_unattributed.append(entry["finding"]["id"])

    assert mapped.by_criterion == {
        criterion: tuple(ids) for criterion, ids in expected_by_criterion.items()
    }
    assert mapped.unattributed == tuple(expected_unattributed)
    assert mapped.issues == ()


def test_refs_are_sorted_and_gates_follow_the_same_rule():
    """No committed row names a gate, so the gate column is driven by a row that does."""
    mapping = {
        "field-mismatch": {"criterion_ids": ["D1.4", "D1.2"], "gate_ids": ["G4", "G2", "G0"]}
    }
    mapped = _map(_entry(), case=_case("D1.4", "D1.2", gates=["G4", "G2"]), mapping=mapping)

    assert mapped.findings[0]["finding"]["criterion_refs"] == ["D1.2", "D1.4"]
    assert mapped.findings[0]["finding"]["gate_refs"] == ["G2", "G4"]


def test_a_finding_that_reaches_only_a_gate_is_still_unattributed():
    mapping = {"field-mismatch": {"criterion_ids": [], "gate_ids": ["G2"]}}
    mapped = _map(_entry(), mapping=mapping)

    assert mapped.findings[0]["finding"]["gate_refs"] == ["G2"]
    assert mapped.unattributed == ("f-1",)


def test_the_findings_are_copies_and_prior_refs_are_replaced():
    entry = _entry(criterion_refs=["D4.4"], gate_refs=["G5"], evidence_refs=["evi-1"])
    before = copy.deepcopy(entry)
    mapped = _map(entry)

    assert entry == before
    assert mapped.findings[0]["finding"] == {
        **before["finding"],
        "criterion_refs": ["D1.2", "D1.4"],
        "gate_refs": [],
    }


def test_the_mapped_findings_still_satisfy_the_result_schema():
    result = _every_kind()
    mapped = map_result(result, test_case=_case(*EVERY_CRITERION), mapping=MAPPING)
    document = {**result, "results": list(mapped.findings)}

    validated = schema_module.validate_data(document, "architecture-comparison-result")
    assert validated.issues == []


def test_two_calls_agree_to_the_byte():
    result = _every_kind()
    first, second = (
        map_result(result, test_case=_case(*order), mapping=MAPPING)
        for order in (EVERY_CRITERION, EVERY_CRITERION[::-1])
    )

    assert first == second
    assert json.dumps([first.findings, first.by_criterion]) == json.dumps(
        [second.findings, second.by_criterion]
    )


# --------------------------------------------------------------------------
# the two selections
# --------------------------------------------------------------------------


def test_the_selections_split_the_attributed_findings():
    """The fixture's `validation-not-clean` is `blocked`, so neither selection holds it."""
    mapped = map_result(_every_kind(), test_case=_case(*EVERY_CRITERION), mapping=MAPPING)
    ids = {entry["kind"]: entry["finding"]["id"] for entry in mapped.findings}
    artifact = [
        ids[kind]
        for kind in oracle.FINDING_KINDS
        if kind not in {"unmapped-canonical-id", "validation-not-clean"}
    ]

    assert mapped.artifact_findings == {
        "D1.2": tuple(artifact),
        "D1.4": tuple(item for item in artifact if item != ids["candidate-repair"]),
    }
    assert mapped.assessability_findings == {"D1.2": (ids["unmapped-canonical-id"],)}
    assert mapped.against_artifact == tuple(artifact)


def test_an_unattributed_finding_is_in_neither_selection():
    mapped = _map(_entry(), _entry("unmapped-canonical-id", finding_id="f-2"), case=_case("D0.1"))

    assert mapped.unattributed == ("f-1", "f-2")
    assert mapped.artifact_findings == mapped.assessability_findings == {}
    assert mapped.against_artifact == ()


@pytest.mark.parametrize("reason", BLOCKED_REASONS)
def test_a_blocked_validation_does_not_count_against_the_artifact(reason):
    mapped = _map(_validation_entry("blocked", reason=reason))

    assert validation_outcome(mapped.findings[0]) == "blocked"
    assert mapped.by_criterion == {"D1.2": (mapped.findings[0]["finding"]["id"],)}
    assert mapped.artifact_findings == {}
    assert mapped.against_artifact == ()
    assert mapped.issues == ()


def test_an_invalid_validation_counts_against_the_artifact():
    mapped = _map(_validation_entry("invalid", violations=3))

    assert validation_outcome(mapped.findings[0]) == "invalid"
    _assert_counts(mapped)
    assert mapped.issues == ()


def test_a_document_key_cannot_forge_the_blocked_outcome():
    """The sentence opens with a name the assessed party may choose."""
    forged = _validation_entry("blocked", reason="validator-unavailable")["finding"]["description"]
    for key in (forged, forged + "\n", forged + " x"):
        mapped = _map(_validation_entry("invalid", key=key, violations=1))

        assert validation_outcome(mapped.findings[0]) == "invalid"
        _assert_counts(mapped)


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda text: text + " ",
        lambda text: text + "\n",
        lambda text: text.replace("'blocked'", "'Blocked'"),
        lambda text: text.replace("reason: validator-unavailable", "violations: 2"),
        lambda text: "",
        lambda text: None,
    ],
    ids=["trailing-space", "trailing-newline", "case", "blocked-with-violations", "empty", "null"],
)
def test_an_unreadable_validation_outcome_is_reported_and_counts(rewrite):
    entry = _validation_entry("blocked", reason="validator-unavailable")
    entry["finding"]["description"] = rewrite(entry["finding"]["description"])
    mapped = _map(entry)

    assert validation_outcome(mapped.findings[0]) is None
    _assert_counts(mapped)
    assert mapped.issues == (MappingIssue("validation-outcome-unreadable", "results[0]"),)


def test_only_a_validation_finding_has_an_outcome():
    """Another kind quoting the sentence is excused by nothing."""
    blocked = _validation_entry("blocked", reason="validator-unavailable")
    entry = _entry(description=blocked["finding"]["description"])
    mapped = _map(entry)

    assert validation_outcome(entry) is None
    _assert_counts(mapped)


@pytest.mark.parametrize("category", ["assessability", "procedural", 7, ["artifact"]])
def test_an_artifact_kind_cannot_be_recategorized_out_of_the_selection(category):
    mapped = _map(_entry(category=category))

    _assert_counts(mapped)
    assert mapped.assessability_findings == {}
    assert mapped.issues == (MappingIssue("finding-category-unexpected", "results[0]"),)


@pytest.mark.parametrize("category", ["artifact", "a-new-category", 7])
def test_the_assessability_kind_is_excused_only_by_its_own_category(category):
    mapped = _map(_entry("unmapped-canonical-id", category=category))

    _assert_counts(mapped)
    assert mapped.assessability_findings == {}
    assert mapped.issues == (MappingIssue("finding-category-unexpected", "results[0]"),)


# --------------------------------------------------------------------------
# malformed input: issues, never a raise, never a silent drop
# --------------------------------------------------------------------------


@pytest.mark.parametrize("result", [None, [], "x", 3, {}, {"results": None}, {"results": {"a": 1}}])
def test_an_unreadable_result_is_an_issue(result):
    mapped = map_result(result, test_case=_case("D1.2"), mapping=MAPPING)

    assert mapped.findings == ()
    assert mapped.issues == (MappingIssue("results-unreadable", "results"),)


@pytest.mark.parametrize("entry", [None, "x", 3, [], {}, {"kind": "field-mismatch", "finding": []}])
def test_an_unreadable_entry_is_named_and_its_neighbours_survive(entry):
    mapped = _map(_entry(), entry, _entry(finding_id="f-3"))

    assert [item["finding"]["id"] for item in mapped.findings] == ["f-1", "f-3"]
    assert mapped.issues == (MappingIssue("finding-unreadable", "results[1]"),)


@pytest.mark.parametrize("kind", ["no-such-kind", "", None, 3, ["field-mismatch"], {}])
def test_an_unknown_kind_is_unattributed_and_reported(kind):
    mapped = _map({**_entry(), "kind": kind})

    assert mapped.unattributed == ("f-1",)
    assert mapped.findings[0]["finding"]["criterion_refs"] == []
    assert mapped.issues == (MappingIssue("finding-kind-unmapped", "results[0]"),)


@pytest.mark.parametrize("finding_id", [None, "", 3, ["f"]])
def test_a_finding_without_an_id_is_named_by_its_position(finding_id):
    mapped = _map(_entry(finding_id=finding_id))

    assert mapped.by_criterion == {"D1.2": ("results[0]",), "D1.4": ("results[0]",)}
    assert mapped.against_artifact == ("results[0]",)
    assert mapped.issues == (MappingIssue("finding-id-missing", "results[0]"),)


def test_a_repeated_id_keeps_both_findings():
    mapped = _map(_entry(), _entry("candidate-repair"))

    assert _kinds(mapped.findings) == ["field-mismatch", "candidate-repair"]
    assert mapped.by_criterion["D1.2"] == ("f-1", "f-1")
    assert mapped.issues == (MappingIssue("finding-id-duplicate", "results[1]"),)


@pytest.mark.parametrize(
    "case, location",
    [
        (None, "test_case.criteria"),
        ([], "test_case.criteria"),
        ({}, "test_case.criteria"),
        ({"criteria": "D1.2"}, "test_case.criteria"),
        ({"criteria": {"D1.2": 1}}, "test_case.criteria"),
        ({"criteria": [["D1.2"]]}, "test_case.criteria"),
        ({"criteria": ["D0.1"], "gates": "G0"}, "test_case.gates"),
        ({"criteria": ["D0.1"], "gates": None}, "test_case.gates"),
    ],
)
def test_an_unreadable_test_case_attributes_nothing_and_says_so(case, location):
    mapped = map_result({"results": [_entry()]}, test_case=case, mapping=MAPPING)

    assert mapped.unattributed == ("f-1",)
    assert mapped.issues == (MappingIssue("test-case-unreadable", location),)


def test_a_test_case_without_gates_is_well_formed():
    assert _map(_entry(), case={"criteria": ["D1.2"]}).issues == ()


@pytest.mark.parametrize("mapping", [None, [], {}, {"field-mismatch": None}])
def test_a_mapping_without_the_row_reports_the_kind(mapping):
    mapped = _map(_entry(), mapping=mapping)

    assert mapped.unattributed == ("f-1",)
    assert mapped.issues == (MappingIssue("finding-kind-unmapped", "results[0]"),)


def test_deeply_nested_content_does_not_exhaust_the_stack():
    nested: list = []
    for _ in range(100_000):
        nested = [nested]
    mapped = _map(_entry(evidence_refs=nested))

    assert mapped.unattributed == ()
    assert mapped.issues == ()


# --------------------------------------------------------------------------
# the restated constants, purity, and the packaging declaration
# --------------------------------------------------------------------------


def test_the_restated_terms_are_the_oracles():
    assert finding_mapping.KIND_UNMAPPED_CANONICAL_ID == oracle.KIND_UNMAPPED_CANONICAL_ID
    assert finding_mapping.KIND_VALIDATION_NOT_CLEAN == oracle.KIND_VALIDATION_NOT_CLEAN
    assert finding_mapping.CATEGORY_ARTIFACT == oracle.CATEGORY_ARTIFACT
    assert finding_mapping.CATEGORY_ASSESSABILITY == oracle.CATEGORY_ASSESSABILITY
    assert {
        kind
        for kind, category in oracle.FINDING_CATEGORIES.items()
        if category != oracle.CATEGORY_ARTIFACT
    } == {finding_mapping.KIND_UNMAPPED_CANONICAL_ID}


def test_every_issue_code_is_declared():
    declared = {value for name, value in vars(finding_mapping).items() if name.startswith("ISSUE_")}
    assert finding_mapping.MAPPING_ISSUES == declared


def test_the_module_imports_no_tools_and_does_no_io():
    source = MODULE_PATH.read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.MULTILINE)

    assert set(imports) == {"__future__", "re", "collections.abc", "dataclasses", "typing"}
    assert re.search(r"\b(?:open|__import__)\(", source) is None


def test_the_module_is_declared_in_the_packaging_inventory():
    declared = _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert "tools/assessment/finding_mapping.py" in declared
    assert declared <= _wheel_inventory.REQUIRED_MODULES
