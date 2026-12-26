"""`assessment-report.schema.json` and `report-record.schema.json` (M3C).

The report schema is frozen at Release 0.1, so beside the inline documents it is held to what the
modules it projects really return: `verdicts.derive` over every unreadable and triggered input
`test_verdicts.py` knows, and the services' read views over a real EPB session, whole and damaged.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import shutil
from pathlib import Path

import pytest
import yaml

from tools.assessment import catalog_loader, finding_mapping, schema, scope_resolver, verdicts
from tools.assessment.tests import (
    _epb_selection,
    _wheel_inventory,
    test_verdicts,
)
from tools.assessment.workbench import (
    bound_plan,
    checkpoint_view_service,
    evidence_service,
    participant_register,
    report_assembly,
    session_comparisons,
    session_declarations,
    session_manifest,
    trial_records,
)

REPORT = "assessment-report"
RECORD = "report-record"
SCHEMAS_DIR = Path(schema.__file__).resolve().parent / "schemas"
COMPARISON_RESULT = SCHEMAS_DIR.parent / "fixtures/comparison-result/valid/one-of-every-kind.json"

HEX = "0" * 32
DIGEST = "sha256:" + "ab" * 32
NOW = "2026-12-13T05:00:00Z"
CHECKPOINT, EVIDENCE, COMPARISON, GATE_RECORD, RESOLUTION, INVENTORY = (
    prefix + HEX for prefix in ("chk-", "evi-", "cmp-", "gob-", "res-", "icp-")
)
OPERATOR = "par-operator-1"
CASE = "tc-1"
TRIAL = "tri-1"
FACT = "architecture:component:authored/EpbCtrl"


# --------------------------------------------------------------------------
# Inline documents
# --------------------------------------------------------------------------


def _basis() -> dict:
    return {
        "session_manifest": DIGEST,
        "plan_content_hashes": {"assessment_plan": DIGEST},
        "catalogs": [{"id": "criteria", "version": "0.1.0", "content_hash": DIGEST}],
    }


def _criterion(status="not-assessed", verdict=None, strength=None, **fields) -> dict:
    return {
        "criterion_id": "D1.2",
        "title": "Architecture",
        "hard_gate": False,
        "status": status,
        "verdict": verdict,
        "evidence_strength": strength,
        "basis": [CASE] if status == "assessed" else [],
        "reasons": [{"code": "test-case-unattempted", "ref": CASE}],
        **fields,
    }


def _minimal() -> dict:
    """A draft of a session that has recorded nothing."""
    return {
        "schema_version": "1",
        "status": "draft",
        "basis": _basis(),
        "session": {
            "session_id": "ses-1",
            "session_version": 1,
            "status": "new",
            "plan_binding": {
                "freeze_id": "frz-1",
                "frozen_at": NOW,
                "frozen_by": "kta",
                "profile_id": "profile-1",
                "review_id": "rev-1",
                "content_hashes": {"assessment_plan": DIGEST},
                "source_root": "/workspace",
                "bound_at": NOW,
                "bound_by": "kta",
            },
        },
        "sut": {"profile_id": "profile-1", "name": None, "version": None, "vendor": None},
        "plan": None,
        "participants": [],
        "declarations": [],
        "input_checkpoint": None,
        "trials": [],
        "checkpoints": [],
        "resolutions": [],
        "comparisons": [],
        "gate_records": [],
        "gates": [],
        "criteria": [_criterion()],
        "unassessed_fails": [],
        "envelope": {
            "value": "blocked",
            "cap": None,
            "basis": [],
            "reasons": [{"code": "gate-unrecorded", "ref": "G0"}],
        },
        "procedural_findings": [],
        "evidence_index": [],
        "issues": [],
        "limitations": ["No per-use-case decision state is derived."],
        "not_derived": ["8"],
    }


def _evidence_item() -> dict:
    return {
        "intake_id": EVIDENCE,
        "kind": "report",
        "source": "independent-tool",
        "completeness": None,
        "locator": COMPARISON,
        "hash": DIGEST,
        "collected_by": OPERATOR,
        "collected_at": NOW,
        "object": f"evidence-{EVIDENCE}-bytes",
        "binding": {"trial_ref": TRIAL, "configuration_baseline_declaration": "dec-1"},
        "recorded_by": "kta",
        "recorded_at": NOW,
        "supersedes": None,
        "superseded_by": None,
        "admissibility": {
            "admissible": True,
            "authority": "Demonstrated",
            "reasons": ["independently-obtained"],
        },
    }


def _test_case() -> dict:
    """The fixture plan's first comparable case, under this module's id."""
    plan = yaml.safe_load(
        (SCHEMAS_DIR.parent / "fixtures/assessment-plan/architecture-only.yaml").read_text("utf-8")
    )
    case = next(case for case in plan["test_cases"] if case["input_class"] == "normal")
    return {**case, "id": CASE}


def _mapped(mapping=None) -> dict:
    """The real projection of the comparator's own one-of-every-kind result."""
    return session_comparisons._mapped_comparison(
        {"result": json.loads(COMPARISON_RESULT.read_text(encoding="utf-8"))},
        test_case=_test_case(),
        mapping=catalog_loader.load_finding_mapping() if mapping is None else mapping,
    )


def _published() -> dict:
    """A published document with every section populated."""
    document = _minimal()
    document["status"] = "published"
    document["session"]["status"] = "closed"
    precedence = {
        "governing": EVIDENCE,
        "corroborating": [],
        "excluded": [],
        "unresolved": [[EVIDENCE, EVIDENCE]],
    }
    issue = {"code": "checkpoint-contradicts-comparison", "message": "a finding", "location": ""}
    case = _test_case()
    document.update(
        plan={
            "scope_ref": {
                "profile_id": "profile-1",
                "layers": ["architecture"],
                "per_layer_operations": {"architecture": ["create"]},
            },
            "reference_ref": {"reference_id": "epb", "version": "0.1.0"},
            "test_cases": [case],
            "comparability": {CASE: True},
            "assessability_findings": [],
            "coverage_gaps": [
                {
                    "kind": "no-reference-facts",
                    "detail": "none selected",
                    "layer": "architecture",
                    "operation": "create",
                }
            ],
        },
        participants=[
            {
                "id": OPERATOR,
                "name": "Operator",
                "organization": "Lab",
                "roles": ["operator"],
                "declared_independence": {
                    "organizationally_independent_of_sut_vendor": True,
                    "relationship_to_sut": "none",
                },
            }
        ],
        declarations=[
            {
                "declaration_id": "dec-1",
                "session_id": "ses-1",
                "kind": "configuration-baseline",
                "locator": "baseline.txt",
                "hash": DIGEST,
                "object": "declaration-dec-1-bytes",
                "declared_by": "kta",
                "declared_at": NOW,
            }
        ],
        input_checkpoint={
            "record": {
                "input_checkpoint_id": INVENTORY,
                "session_id": "ses-1",
                "manifest_ref": {
                    "artifact": "reference_input_manifest",
                    "content_hash": DIGEST,
                    "reference_id": "epb",
                },
                "status": "closed",
                "facts": [
                    {
                        "canonical_id": FACT,
                        "layer": "architecture",
                        "fact_kind": "component",
                        "content_digest": DIGEST,
                        "state": "missing",
                    }
                ],
                "performed_by": OPERATOR,
                "recorded_at": NOW,
                "closed_at": NOW,
            },
            "consequences": {
                "exact": [],
                "accepted_lossy": [],
                "missing": [FACT],
                "uninspectable": [],
                "unrecorded": [],
                "preparation_status": "Fail",
                "dependent_tests_status": None,
            },
        },
        trials=[
            {
                "trial_id": TRIAL,
                "session_id": "ses-1",
                "test_case_ref": CASE,
                "status": "closed",
                "initial_state": {
                    "configuration_baseline_declaration": "dec-1",
                    "developer_instructions_declaration": "dec-2",
                    "developer_instructions_ref": "instructions",
                },
                "actions": [],
                "final_state": {"observed": "exported", "observed_at": NOW},
                "deviations": [],
                "evidence_refs": [EVIDENCE],
                "checkpoint_refs": [CHECKPOINT],
                "performed_by": OPERATOR,
                "started_at": NOW,
                "closed_at": NOW,
            }
        ],
        checkpoints=[
            {
                "checkpoint_record_id": CHECKPOINT,
                "trial_ref": TRIAL,
                "control_point_index": 0,
                "control_point": "the export is correct",
                "claim_type": "artifact-correctness",
                "status": "Pass",
                "performed_by": OPERATOR,
                "review": {"reviewed_by": "par-reviewer-1", "execution_independent": True},
                "note": "",
                "recorded_by": OPERATOR,
                "recorded_at": NOW,
                "evidence_refs": [EVIDENCE],
                "resolution_refs": [RESOLUTION],
                "subject_artifact_digest": DIGEST,
                "supersedes": None,
                "superseded_by": None,
                "precedence": precedence,
                "current_precedence": precedence,
                "conflict_after_record": [[EVIDENCE, EVIDENCE]],
                "status_unsupported": [issue],
                "contradicted_after_record": [issue],
                "evidence": [_evidence_item()],
            }
        ],
        resolutions=[
            {
                "resolution_id": RESOLUTION,
                "session_id": "ses-1",
                "checkpoint_ref": CHECKPOINT,
                "claim_type": "artifact-correctness",
                "conflict": {"first": EVIDENCE, "second": EVIDENCE},
                "basis": "unresolvable",
                "rationale": "two exports",
                "resolved_by": OPERATOR,
                "resolved_at": NOW,
            }
        ],
        comparisons=[
            {
                "comparison_id": COMPARISON,
                "trial_ref": TRIAL,
                "test_case_ref": CASE,
                "capability_id": "architecture-graph-diff",
                "contract_ref": {
                    "reference_id": "epb",
                    "version": "0.1.0",
                    "fact_manifest_content_hash": DIGEST,
                },
                "policy": {
                    "unexpected_entity_policy": "forbid",
                    "derived_from": "bound-test-case",
                    "document": "{}",
                    "content_hash": DIGEST,
                },
                "evidence_refs": {
                    "candidate": EVIDENCE,
                    "validation_record": EVIDENCE,
                    "result": EVIDENCE,
                },
                "performed_by": OPERATOR,
                "recorded_by": None,
                "recorded_at": NOW,
                "supersedes": None,
                "superseded_by": None,
                "inputs": json.loads(COMPARISON_RESULT.read_text(encoding="utf-8"))["inputs"],
                "mapped": _mapped(),
            }
        ],
        gate_records=[
            {
                "gate_record_id": GATE_RECORD,
                "session_id": "ses-1",
                "observation": {
                    "gate_id": "G3",
                    "triggered": True,
                    "determination_basis": "executed",
                    "affected_scope": [{"use_case_id": "uc-1"}],
                    "primary_claim_effect": "reject",
                    "decision_state_cap": "Bounded pilot",
                    "reason": "not reproducible",
                    "evidence_refs": [EVIDENCE],
                    "performed_by": OPERATOR,
                    "timestamp": NOW,
                },
                "checkpoint_refs": [],
                "recorded_by": OPERATOR,
                "recorded_at": NOW,
            }
        ],
        gates=[
            {
                "gate_id": "G3",
                "title": "Clean-baseline reproducibility",
                "in_scope": True,
                "recorded": True,
                "triggered": True,
                "unreadable": False,
                "rejects": True,
                "cap": "Bounded pilot",
                "criteria_links": ["D0.1"],
                "dependent_tests": [],
                "basis": [GATE_RECORD],
                "reasons": [{"code": "gate-triggered", "ref": GATE_RECORD}],
            }
        ],
        criteria=[
            _criterion("assessed", "Not met"),
            _criterion("not-applicable", "N/A"),
            _criterion("not-assessed"),
        ],
        unassessed_fails=[
            {"checkpoint_ref": CHECKPOINT, "test_case_id": CASE, "criterion_ids": ["D0.1"]}
        ],
        envelope={
            "value": "rejected",
            "cap": "Bounded pilot",
            "basis": [GATE_RECORD],
            "reasons": [{"code": "gate-rejects", "ref": "G3"}],
        },
        procedural_findings=[
            {"code": "fact-missing", "fact": FACT, "status": "Fail", "test_case_ids": [CASE]}
        ],
        evidence_index=[_evidence_item()],
    )
    return document


def _record() -> dict:
    return {
        "report_id": "rpt-" + HEX,
        "session_id": "ses-1",
        "operation": {
            "operation_id": "op-1",
            "operation_type": "report-published",
            "actor": "kta",
            "occurred_at": NOW,
            "detail": {"report_id": "rpt-" + HEX},
        },
        "published_by": "kta",
        "published_at": NOW,
        "content_hashes": {"assessment-report.json": DIGEST, "assessment-report.md": DIGEST},
        "basis": _basis(),
    }


def _assert_valid(document, name=REPORT):
    result = schema.validate_data(json.loads(json.dumps(document)), name)
    assert result.ok, result.format_report()


def _assert_refused(document, validator, location=None, name=REPORT):
    result = schema.validate_data(document, name)
    found = {(issue.validator, issue.location) for issue in result.issues}
    assert validator in {kind for kind, _ in found}, result.format_report()
    if location is not None:
        assert (validator, location) in found, result.format_report()


def _schema(name) -> dict:
    return schema.load_schema(name)


# --------------------------------------------------------------------------
# The report document
# --------------------------------------------------------------------------


def test_a_minimal_draft_passes():
    _assert_valid(_minimal())


def test_a_published_document_with_every_section_passes():
    document = _published()
    empty = [key for key, value in document.items() if value in (None, [], {})]
    assert empty == ["issues"], "a section left empty proves nothing about its shape"
    _assert_valid(document)


@pytest.mark.parametrize("section", sorted(_minimal()))
def test_every_section_is_required(section):
    document = _minimal()
    del document[section]
    _assert_refused(document, "required")


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("basis",),
        ("session",),
        ("envelope",),
        ("criteria", 0),
        ("gates", 0),
        ("procedural_findings", 0),
        ("evidence_index", 0),
        ("evidence_index", 0, "admissibility"),
    ],
    ids=str,
)
def test_a_free_form_property_is_refused_at_every_level(path):
    document = _published()
    target = document
    for key in path:
        target = target[key]
    target["comment"] = "free text"
    _assert_refused(document, "unevaluatedProperties")


@pytest.mark.parametrize(
    "path",
    [
        ("plan",),
        ("input_checkpoint",),
        ("checkpoints", 0),
        ("comparisons", 0),
        ("comparisons", 0, "mapped"),
        ("trials", 0),
        ("gate_records", 0),
    ],
    ids=str,
)
def test_a_free_form_property_in_a_section_that_may_be_null_is_refused(path):
    document = _published()
    target = document
    for key in path:
        target = target[key]
    target["comment"] = "free text"
    _assert_refused(document, "oneOf")


@pytest.mark.parametrize(
    "row, field",
    [
        (_criterion("not-assessed", "Met", "Demonstrated"), "verdict"),
        (_criterion("not-assessed", "N/A"), "verdict"),
        (_criterion("not-assessed", None, "Asserted"), "evidence_strength"),
        (_criterion("not-applicable", None), "verdict"),
        (_criterion("not-applicable", "Met", "Demonstrated"), "verdict"),
        (_criterion("assessed", None), "verdict"),
        (_criterion("assessed", "N/A"), "verdict"),
        (_criterion("assessed", "Met", "Asserted"), "evidence_strength"),
        (_criterion("assessed", "Met", None), "evidence_strength"),
        (_criterion("assessed", "Not met", "Demonstrated"), "evidence_strength"),
        (_criterion("assessed", "Not met", basis=[]), "basis"),
        (_criterion(reasons=[]), "reasons"),
    ],
    ids=lambda value: (
        value
        if isinstance(value, str)
        else f"{value['status']}/{value['verdict']}/{value['evidence_strength']}"
    ),
)
def test_a_row_whose_parts_contradict_each_other_is_refused(row, field):
    result = schema.validate_data({**_minimal(), "criteria": [row]}, REPORT)
    assert f"criteria[0].{field}" in {issue.location for issue in result.issues}


@pytest.mark.parametrize(
    "row",
    [
        _criterion("assessed", "Met", "Demonstrated"),
        _criterion("assessed", "Met", "Documented"),
        _criterion("assessed", "Partially met", "Asserted"),
        _criterion("assessed", "Partially met", None),
        _criterion("assessed", "Not met"),
        _criterion("not-applicable", "N/A"),
    ],
    ids=lambda row: f"{row['verdict']}/{row['evidence_strength']}",
)
def test_every_row_the_verdict_table_holds_is_expressible(row):
    _assert_valid({**_minimal(), "criteria": [row]})


@pytest.mark.parametrize(
    "fields, validator, location",
    [
        ({"value": "approved"}, "enum", "envelope.value"),
        ({"value": "capped"}, "type", "envelope.cap"),
        (
            {"value": "no-gate-effect", "reasons": [], "cap": "Bounded pilot"},
            "type",
            "envelope.cap",
        ),
        ({"value": "no-gate-effect"}, "maxItems", "envelope.reasons"),
    ],
)
def test_an_envelope_nobody_can_derive_is_refused(fields, validator, location):
    document = _minimal()
    document["envelope"].update(fields)
    _assert_refused(document, validator, location)


def test_an_untriggered_gate_can_neither_reject_nor_cap():
    document = _published()
    document["gates"][0]["triggered"] = False
    _assert_refused(document, "const", "gates[0].rejects")
    _assert_refused(document, "type", "gates[0].cap")


def test_only_a_closed_session_is_published():
    document = _published()
    document["session"]["status"] = "open"
    _assert_refused(document, "const", "session.status")
    document["status"] = "draft"
    _assert_valid(document)


def test_the_document_has_no_place_for_a_time_of_its_own():
    for field in ("generated_at", "published_at", "rendered_at"):
        _assert_refused({**_minimal(), field: NOW}, "unevaluatedProperties")


# --------------------------------------------------------------------------
# What could not be read
# --------------------------------------------------------------------------


@pytest.mark.parametrize("section", ["trials", "checkpoints", "comparisons", "gate_records"])
def test_an_unreadable_record_keeps_its_place_and_an_unreadable_list_is_not_an_empty_one(section):
    document = _published()
    document[section].append(None)
    document["issues"] = [
        {"code": "content-hash-mismatch", "message": "edited", "location": "objects.x"}
    ]
    _assert_valid(document)
    document[section] = None
    _assert_valid(document)


def test_an_underived_answer_is_null_and_cannot_be_left_out():
    document = _published()
    checkpoint = document["checkpoints"][0]
    checkpoint.update(
        contradicted_after_record=None,
        precedence=None,
        current_precedence=None,
        conflict_after_record=[],
        status_unsupported=[],
        evidence=[None],
    )
    _assert_valid(document)
    del checkpoint["contradicted_after_record"]
    _assert_refused(document, "oneOf")


def test_the_mappers_issues_are_carried_and_cannot_be_left_out():
    """Over a catalog with a kind missing: the finding stays, unattributed, beside its issue."""
    mapping = catalog_loader.load_finding_mapping()
    del mapping["field-mismatch"]
    mapped = _mapped(mapping)
    assert "finding-kind-unmapped" in {issue["code"] for issue in mapped["issues"]}
    assert mapped["unattributed"]

    document = _published()
    document["comparisons"][0]["mapped"] = mapped
    _assert_valid(document)
    del mapped["issues"]
    _assert_refused(document, "oneOf")


def test_every_finding_kind_is_carried_with_its_attribution():
    mapped = _mapped()
    assert {entry["kind"] for entry in mapped["findings"]} == set(
        catalog_loader.load_finding_mapping()
    )
    assert mapped["artifact_findings"] and mapped["assessability_findings"]

    document = _published()
    document["comparisons"][0]["mapped"] = mapped
    _assert_valid(document)
    del mapped["findings"][0]["finding"]["criterion_refs"]
    _assert_refused(document, "oneOf")


# --------------------------------------------------------------------------
# What `verdicts.derive` returns
# --------------------------------------------------------------------------

TITLES = {
    row["id"]: {"title": row["title"], "hard_gate": row["hard_gate"]}
    for row in test_verdicts.CRITERIA["criteria"]
}
GATE_TITLES = {row["id"]: row["title"] for row in test_verdicts.GATES["gates"]}


def _derived_sections(derived: verdicts.Verdicts) -> dict:
    """`derive`'s answer whole, with the catalog's columns beside it and nothing taken out."""
    stated = dataclasses.asdict(derived)
    return {
        "criteria": [{**row, **TITLES[row["criterion_id"]]} for row in stated["criteria"]],
        "gates": [{**row, "title": GATE_TITLES[row["gate_id"]]} for row in stated["gates"]],
        "unassessed_fails": stated["unassessed_fails"],
        "envelope": stated["envelope"],
        "procedural_findings": stated["procedural_findings"],
    }


def _scenarios() -> dict:
    gate, records, bundle = (
        test_verdicts._gate,
        test_verdicts._gate_records,
        test_verdicts._bundle,
    )
    validation, comparison = test_verdicts._validation, test_verdicts._comparison
    return {
        "clean": bundle(),
        "validation-blocked": bundle(comparisons=[comparison(validation("blocked"))]),
        "validation-invalid": bundle(comparisons=[comparison(validation("invalid"))]),
        "artifact-finding": bundle(comparisons=[comparison(test_verdicts._entry())]),
        "nothing-to-compare": bundle(comparability={test_verdicts.CASE: False}, comparisons=[]),
        "failed-checkpoint": bundle(
            checkpoints=[test_verdicts._checkpoint(0, "Fail"), test_verdicts._checkpoint(1)]
        ),
        "nothing-recorded": bundle(
            trials=[],
            checkpoints=[],
            comparisons=[],
            gate_records=[],
            input_checkpoint_consequences=None,
        ),
        "facts": bundle(
            input_checkpoint_consequences=test_verdicts._consequences(
                exact=[],
                missing=[test_verdicts.FACT],
                uninspectable=["f-2"],
                unrecorded=["f-3"],
            )
        ),
        "gate-records-unreadable": bundle(gate_records=None),
        "gates-catalog-unreadable": bundle(gates_catalog=None),
        "criteria-catalog-unreadable": bundle(criteria_catalog=None),
        "scope-unreadable": bundle(resolved_gates=None),
        **{
            f"{gate_id}-triggered": bundle(gate_records=records(gate(gate_id, True)))
            for gate_id in test_verdicts.ALL_GATES
        },
        **{name: bundle(**fields) for name, (fields, _) in test_verdicts.UNREADABLE.items()},
    }


SCENARIOS = _scenarios()


@pytest.mark.parametrize("name", SCENARIOS)
def test_whatever_derive_returns_is_carried_whole(name):
    _assert_valid({**_minimal(), **_derived_sections(verdicts.derive(SCENARIOS[name]))})


def test_the_scenarios_reach_every_status_verdict_strength_and_envelope():
    """Non-vacuity of the test above."""
    derived = [verdicts.derive(bundle) for bundle in SCENARIOS.values()]
    rows = [row for answer in derived for row in answer.criteria]
    terms = test_verdicts.VOCABULARY
    assert {row.status for row in rows} == set(terms["criterion_assessment_status"]["enum"])
    assert {row.verdict for row in rows} == {None, *terms["criterion_verdict"]["enum"]}
    assert {row.evidence_strength for row in rows} >= {None, "Demonstrated", "Documented"}
    assert {answer.envelope.value for answer in derived} == set(
        terms["assessment_envelope"]["enum"]
    )
    assert {gate.criteria_links for answer in derived for gate in answer.gates} >= {
        ("D0.1", "D1.4", "D2.3")
    }
    assert any(answer.unassessed_fails for answer in derived)
    assert any(finding.fact is None for answer in derived for finding in answer.procedural_findings)


@pytest.mark.parametrize(
    "definition, producer, added",
    [
        ("criterion", verdicts.CriterionVerdict, {"title", "hard_gate"}),
        ("gate", verdicts.GateStatus, {"title"}),
        ("envelope", verdicts.Envelope, set()),
        ("unassessed_fail", verdicts.UnassessedFail, set()),
        ("procedural_finding", verdicts.ProceduralFinding, set()),
        ("reason", verdicts.Reason, set()),
        ("mapping_issue", finding_mapping.MappingIssue, set()),
    ],
)
def test_a_derived_shape_is_its_producers_field_for_field(definition, producer, added):
    stated = _schema(REPORT)["$defs"][definition]
    fields = {field.name for field in dataclasses.fields(producer)}
    assert set(stated["properties"]) == set(stated["required"]) == fields | added


def test_every_code_a_producer_declares_is_a_code():
    for code in verdicts.VERDICT_REASONS | finding_mapping.MAPPING_ISSUES:
        document = _minimal()
        document["envelope"]["reasons"] = [{"code": code, "ref": "x"}]
        _assert_valid(document)
    for code in ("", "Not A Code", "code\n"):
        document["envelope"]["reasons"] = [{"code": code, "ref": "x"}]
        _assert_refused(document, "pattern")


# --------------------------------------------------------------------------
# What the services return over a real session
# --------------------------------------------------------------------------


def _view_document(root: Path) -> dict:
    """The document over the services' own read views, each put in its section unedited. What
    Task 11's assembly does, except that a cited item keeps the index's admissibility."""
    layout = session_manifest._load_layout(root)
    issues = []
    trials, failures = trial_records.load_trials_with_failures(layout)
    issues.extend(failure.issue for failure in failures)
    evidence, failures = evidence_service.evidence_summaries(layout, trials=trials)
    issues.extend(failure.issue for failure in failures)
    view = checkpoint_view_service.get_checkpoint_view(root, trials=trials)
    issues.extend(view.issues)
    plan = bound_plan.read_bound_artifact(layout, "assessment_plan")
    comparisons = view.data["comparisons"]
    tracked = session_manifest.comparison_objects(layout)
    comparisons.extend([None] * (len(tracked) - len(comparisons)))
    items = {item["intake_id"]: item for item in evidence}
    checkpoints = [
        {**summary, "evidence": [items.get(ref) for ref in summary["evidence_refs"]]}
        for summary in view.data["checkpoints"]
    ]
    comparability = {
        case["id"]: session_comparisons._comparison_refusal(case) is None
        for case in plan["test_cases"]
    }
    scope = scope_resolver.resolve_scope(_epb_selection.load_profile("architecture-only"))
    derived = verdicts.derive(
        verdicts.Bundle(
            criteria_catalog=test_verdicts.CRITERIA,
            gates_catalog=test_verdicts.GATES,
            finding_mapping=test_verdicts.MAPPING,
            applicability=scope["applicable_criteria"],
            resolved_gates=scope["applicable_gates"],
            planned_scope=report_assembly._planned_scope(plan),
            test_cases=plan["test_cases"],
            comparability=comparability,
            trials=trials,
            checkpoints=checkpoints,
            comparisons=comparisons,
            superseded_evidence=sorted(layout.history.superseded),
            gate_records=view.data["gate_records"],
            input_checkpoint_consequences=view.data["input_checkpoint"]["consequences"],
        )
    )
    descriptor = session_manifest.session_descriptor(layout)
    declared = session_declarations.load_declarations(layout)
    return {
        **_minimal(),
        "session": {
            key: descriptor[key]
            for key in ("session_id", "session_version", "status", "plan_binding")
        },
        "plan": {
            "comparability": comparability,
            **{
                key: plan[key]
                for key in (
                    "scope_ref",
                    "reference_ref",
                    "test_cases",
                    "assessability_findings",
                    "coverage_gaps",
                )
            },
        },
        "participants": participant_register.load_participant_register(layout)["participants"],
        "declarations": [
            declared["configuration-baseline"],
            *declared["developer-instructions"].values(),
        ],
        "input_checkpoint": view.data["input_checkpoint"],
        "trials": trials,
        "checkpoints": checkpoints,
        "resolutions": view.data["resolutions"],
        "comparisons": comparisons,
        "gate_records": view.data["gate_records"],
        "evidence_index": evidence,
        "issues": [issue.to_json() for issue in issues],
        **_derived_sections(derived),
    }


def test_a_real_sessions_views_and_verdicts_are_carried_unedited(recorded):
    document = _view_document(recorded)
    _assert_valid(document)

    (checkpoint,) = document["checkpoints"]
    assert [entry["code"] for entry in checkpoint["contradicted_after_record"]] == [
        "checkpoint-contradicts-comparison"
    ]
    assert sorted(len(entry["mapped"]["findings"]) for entry in document["comparisons"]) == [1, 2]
    (row,) = [row for row in document["criteria"] if row["criterion_id"] == "D1.2"]
    assert (row["status"], row["verdict"]) == ("assessed", "Not met")
    assert document["envelope"]["value"] == "blocked"
    assert document["envelope"]["cap"] == "Exploratory only"
    assert document["input_checkpoint"]["consequences"]["unrecorded"]
    assert document["issues"] == []


def test_a_damaged_sessions_views_and_verdicts_are_carried_unedited(recorded, tmp_path):
    root = Path(shutil.copytree(recorded, tmp_path / "session"))
    layout = session_manifest._load_layout(root)
    for name in session_manifest.comparison_objects(layout):
        (root / layout.objects[name]).write_text("{}", encoding="utf-8")

    document = _view_document(root)
    _assert_valid(document)

    assert document["comparisons"] == [None, None]
    assert document["checkpoints"][0]["contradicted_after_record"] is None
    assert "content-hash-mismatch" in {issue["code"] for issue in document["issues"]}
    (row,) = [row for row in document["criteria"] if row["criterion_id"] == "D1.2"]
    assert (row["status"], row["verdict"]) == ("not-assessed", None)
    refs = {reason["ref"] for reason in row["reasons"]}
    assert {"comparisons[0]", "comparisons[1]"} <= refs


# --------------------------------------------------------------------------
# The report record
# --------------------------------------------------------------------------


def test_a_report_record_passes():
    _assert_valid(_record(), RECORD)


@pytest.mark.parametrize("field", sorted(_record()))
def test_every_field_of_the_record_is_required(field):
    """`operation` above all: without it an orphaned bundle has no provenance to be adopted under."""
    record = _record()
    del record[field]
    _assert_refused(record, "required", name=RECORD)


@pytest.mark.parametrize("name", ["assessment-report.json", "assessment-report.md"])
def test_the_record_hashes_both_files_and_no_other(name):
    record = _record()
    del record["content_hashes"][name]
    _assert_refused(record, "required", name=RECORD)
    record = _record()
    record["content_hashes"]["report-record.json"] = DIGEST
    _assert_refused(record, "unevaluatedProperties", name=RECORD)


@pytest.mark.parametrize(
    "path, value, validator",
    [
        (("report_id",), "cmp-" + HEX, "pattern"),
        (("report_id",), "rpt-" + HEX + "\n", "pattern"),
        (("published_at",), "yesterday", "format"),
        (("operation", "note"), "x", "unevaluatedProperties"),
        (("content_hashes", "assessment-report.md"), "ab" * 32, "pattern"),
        (("basis", "session_manifest"), None, "type"),
        (("status",), "published", "unevaluatedProperties"),
    ],
    ids=str,
)
def test_a_malformed_record_is_refused(path, value, validator):
    record = copy.deepcopy(_record())
    target = record
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    _assert_refused(record, validator, name=RECORD)


# --------------------------------------------------------------------------
# Declarations
# --------------------------------------------------------------------------


def test_the_record_copies_the_documents_basis():
    assert _schema(RECORD)["properties"]["basis"]["$ref"].endswith(
        "assessment-report:v1#/$defs/basis"
    )


@pytest.mark.parametrize("name", [REPORT, RECORD])
def test_the_schema_is_declared(name):
    declared = f"{name}.schema.json"
    assert declared in _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    assert declared not in _wheel_inventory.EXPECTED_SCHEMA_FILES
