"""A `Pass` against the architecture oracle: what contradicts it, and what the view shows."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import NamedTuple

import pytest

from tools.assessment import admissibility, catalog_loader
from tools.assessment.tests import _epb_candidate, _epb_session
from tools.assessment.tests._checkpoints import (
    DIGEST_A,
    _audit,
    _conflicting_pair,
    _evidence,
    _gate_for,
    _layout,
    _record,
    _resolution_for,
    _snapshot,
    _write_resolution,
)
from tools.assessment.tests._session_records import ACTOR
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_rules,
    checkpoint_view_service,
    input_checkpoint_service,
    storage,
)
from tools.assessment.workbench.errors import WorkbenchError

# --------------------------------------------------------------------------
# A `Pass` cannot contradict the architecture oracle (M3C)
# --------------------------------------------------------------------------


class _Compared(NamedTuple):
    root: Path
    trial: str
    other_trial: str


@pytest.fixture(scope="module")
def epb_trials(
    tmp_path_factory, epb_manifest, epb_rpc, epb_source_docs, epb_arxml_resolver
) -> _Compared:
    parent = tmp_path_factory.mktemp("contradiction")
    workspace_root = _epb_session.freeze_architecture_plan(
        parent,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
    )
    root = _epb_session.open_session(parent, workspace_root)
    trials = [
        _epb_session.start_trial(root, case["id"])
        for case in _epb_session.normal_test_cases(root)[:2]
    ]
    return _Compared(root, *trials)


@pytest.fixture
def epb(epb_trials, tmp_path) -> _Compared:
    """This test's own copy."""
    return epb_trials._replace(root=Path(shutil.copytree(epb_trials.root, tmp_path / "session")))


def _mutant() -> bytes:
    return _epb_candidate.mutants()[0].document


def _epb_record(epb: _Compared, **overrides):
    arguments = {
        "trial_ref": epb.trial,
        "status": "Pass",
        "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        "performed_by": _epb_session.OPERATOR,
        "recorded_by": _epb_session.OPERATOR,
        **overrides,
    }
    return _record(epb.root, **arguments)


def _epb_report(epb: _Compared, tmp_path: Path, document: bytes, **binding) -> str:
    return _evidence(
        epb.root,
        tmp_path,
        name="validator",
        kind="report",
        source="independent-tool",
        artifact_digest=storage.bytes_digest(document),
        **binding,
    )


def _contradicted(epb: _Compared, record_id: str):
    view = checkpoint_view_service.get_checkpoint_view(epb.root)
    (summary,) = [
        summary
        for summary in view.data["checkpoints"]
        if summary["checkpoint_record_id"] == record_id
    ]
    return summary["contradicted_after_record"], view


def test_a_pass_over_a_comparison_with_an_artifact_finding_is_refused(epb, tmp_path):
    compared = _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    (finding,) = [
        entry["finding"]["id"]
        for entry in compared["mapped"]["findings"]
        if entry["kind"] == "field-mismatch"
    ]
    cited = (compared["evidence_refs"]["result"],)
    before, audited = _snapshot(epb.root), _audit(epb.root)

    result = _epb_record(epb, evidence_refs=cited)

    assert [issue.code for issue in result.issues] == ["checkpoint-contradicts-comparison"]
    assert result.issues[0].location == "status"
    assert finding in result.issues[0].message
    assert compared["comparison_id"] in result.issues[0].message
    assert _snapshot(epb.root) == before
    assert _audit(epb.root) == audited


def test_the_comparison_contradicts_a_pass_that_does_not_cite_it(epb, tmp_path):
    _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    report = _epb_report(epb, tmp_path, _mutant())

    result = _epb_record(epb, evidence_refs=(report,))

    assert [issue.code for issue in result.issues] == ["checkpoint-contradicts-comparison"]


@pytest.mark.parametrize("status", ["Fail", "Blocked", "N/A"])
def test_every_other_status_is_recordable_over_the_same_comparison(epb, tmp_path, status):
    _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())

    result = _epb_record(epb, status=status)

    assert result.ok, result.to_json()
    assert _contradicted(epb, result.data["checkpoint_record_id"])[0] == []


def test_a_pass_of_another_claim_is_not_the_comparisons_business(epb, tmp_path):
    _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    observed = _evidence(epb.root, tmp_path, trial_ref=epb.trial)

    result = _epb_record(epb, claim_type=admissibility.CLAIM_STATE, evidence_refs=(observed,))

    assert result.ok, result.to_json()
    assert _contradicted(epb, result.data["checkpoint_record_id"])[0] == []


def test_a_blocked_schema_validation_alone_does_not_contradict(epb, tmp_path):
    # The known-good's one finding: no validator ran, which says nothing against the document.
    compared = _epb_session.compare(tmp_path, epb.root, epb.trial)
    assert [entry["kind"] for entry in compared["mapped"]["findings"]] == ["validation-not-clean"]

    result = _epb_record(epb, evidence_refs=(compared["evidence_refs"]["result"],))

    assert result.ok, result.to_json()
    assert _contradicted(epb, result.data["checkpoint_record_id"])[0] == []


def test_another_trials_comparison_contradicts_nothing_here(epb, tmp_path):
    _epb_session.compare(tmp_path, epb.root, epb.other_trial, _mutant())
    report = _epb_report(epb, tmp_path, _mutant(), trial_ref=epb.trial)

    assert _epb_record(epb, evidence_refs=(report,)).ok


def test_the_earliest_broken_rule_is_the_one_refused_with(epb, tmp_path, monkeypatch):
    """Every rule broken at once, one more per step and from the last to the first. Nothing a step
    broke is repaired, so a refusal that is not the newest one means that two questions changed
    places. The session has a comparison with a finding against the artifact, which is what only a
    `Pass` is held to."""
    _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    report = _epb_report(epb, tmp_path, _mutant())
    other = _epb_record(epb, status="Blocked", control_point_index=1, evidence_refs=(report,))
    assert other.ok, other.to_json()
    stranger = _write_resolution(
        epb.root,
        checkpoint_ref=other.data["checkpoint_record_id"],
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        first=report,
        second="evi-" + "1" * 32,
        basis=admissibility.RESOLUTION_BASIS_UNRESOLVABLE,
    )
    # No argument reaches the final schema check, so the text it is asked about is made empty.
    resolved = checkpoint_rules._control_point
    monkeypatch.setattr(checkpoint_rules, "_control_point", lambda *args: resolved(*args) and "")

    arguments = {"status": "Fail", "evidence_refs": (report,)}
    derived = {"governing", "corroborating", "excluded", "unresolved"}
    steps = [
        ({}, "checkpoint-invalid", "schema-valid", True),
        ({"actor": ""}, "operation-invalid", "actor", False),
        ({"status": "Pass"}, "checkpoint-contradicts-comparison", "refusing to record", True),
        (
            {"subject_artifact_digest": DIGEST_A},
            "checkpoint-subject-mismatch",
            "refusing to record",
            True,
        ),
        ({"status": "passed"}, "checkpoint-invalid", "operator-checkpoint.schema.json", False),
        ({"recorded_by": "nobody"}, "participant-unknown", "'nobody'", False),
        ({"performed_by": _epb_session.ASSESSOR}, "role-not-held", "operator", False),
        ({"reviewed_by": _epb_session.ASSESSOR}, "review-incomplete", "reviewed_by", False),
        ({"resolution_refs": (stranger,)}, "resolution-checkpoint-mismatch", stranger, False),
        (
            {"resolution_refs": (stranger, "res-" + "0" * 32)},
            "resolution-unknown",
            "res-" + "0" * 32,
            False,
        ),
        (
            {"evidence_refs": (report, "evi-" + "0" * 32)},
            "evidence-unknown",
            "evi-" + "0" * 32,
            False,
        ),
        ({"control_point_index": 1}, "checkpoint-exists", "already", False),
        ({"supersedes": "chk-" + "0" * 32}, "checkpoint-unknown", "chk-" + "0" * 32, False),
        ({"subject_artifact_digest": "deadbeef"}, "checkpoint-invalid", "deadbeef", False),
        ({"claim_type": "opinion"}, "checkpoint-invalid", "'opinion'", False),
        ({"control_point_index": 99}, "control-point-unknown", "99", False),
        ({"trial_ref": "tri-" + "0" * 32}, "trial-unknown", "tri-" + "0" * 32, False),
    ]
    before, audited = _snapshot(epb.root), _audit(epb.root)

    for broken, code, named, carries_the_precedence in steps:
        arguments.update(broken)
        result = _epb_record(epb, **arguments)

        assert [issue.code for issue in result.issues] == [code], (broken, result.to_json())
        assert named in result.issues[0].message, broken
        assert set(result.data or {}) == (derived if carries_the_precedence else set()), broken

    assert _snapshot(epb.root) == before
    assert _audit(epb.root) == audited


def test_the_flag_follows_the_trials_current_comparison(epb, tmp_path):
    report = _epb_report(epb, tmp_path, _mutant(), trial_ref=epb.trial)
    passed = _epb_record(epb, evidence_refs=(report,))
    assert passed.ok, passed.to_json()
    record_id = passed.data["checkpoint_record_id"]
    assert _contradicted(epb, record_id)[0] == []

    first = _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    flag, view = _contradicted(epb, record_id)
    assert [entry["code"] for entry in flag] == ["checkpoint-contradicts-comparison"]
    assert first["comparison_id"] in flag[0]["message"]
    # A flag is data of the view, never an issue of it.
    assert view.ok, view.to_json()

    _epb_session.compare(tmp_path, epb.root, epb.trial, supersedes=first["comparison_id"])
    assert _contradicted(epb, record_id)[0] == []


def test_a_finding_that_cannot_be_attributed_never_lets_a_pass_through(epb, tmp_path, monkeypatch):
    """The finding is then in neither of the mapper's selections, so a rule that looked only there
    would read the export as clean."""
    compared = _epb_session.compare(tmp_path, epb.root, epb.trial)
    cited = (compared["evidence_refs"]["result"],)
    passed = _epb_record(epb, evidence_refs=cited)
    assert passed.ok, passed.to_json()
    mapping = {
        kind: row
        for kind, row in catalog_loader.load_finding_mapping().items()
        if kind != "validation-not-clean"
    }
    monkeypatch.setattr(catalog_loader, "load_finding_mapping", lambda: mapping)

    result = _epb_record(epb, control_point_index=1, evidence_refs=cited)

    assert [issue.code for issue in result.issues] == ["checkpoint-contradicts-comparison"]
    assert "finding-kind-unmapped" in result.issues[0].message
    flag, _view = _contradicted(epb, passed.data["checkpoint_record_id"])
    assert [entry["code"] for entry in flag] == ["checkpoint-contradicts-comparison"]


def test_an_unreadable_comparison_refuses_a_pass_and_leaves_the_flag_underived(epb, tmp_path):
    compared = _epb_session.compare(tmp_path, epb.root, epb.trial)
    cited = (compared["evidence_refs"]["result"],)
    passed = _epb_record(epb, evidence_refs=cited)
    assert passed.ok, passed.to_json()
    (epb.root / compared["path"]).write_text("{}", encoding="utf-8")

    refused = _epb_record(epb, control_point_index=1, evidence_refs=cited)

    assert [issue.code for issue in refused.issues] == ["content-hash-mismatch"]
    flag, view = _contradicted(epb, passed.data["checkpoint_record_id"])
    assert flag is None
    assert [issue.code for issue in view.issues] == ["content-hash-mismatch"]
    # What the comparison has no say in stays recordable.
    assert _epb_record(epb, control_point_index=1, status="Fail").ok


def test_the_issues_of_a_damaged_session_come_in_the_order_the_records_are_read(epb, tmp_path):
    root = epb.root
    started = input_checkpoint_service.start_input_checkpoint(
        root, performed_by=_epb_session.OPERATOR, actor=ACTOR
    )
    assert started.ok, started.to_json()
    first, second = _conflicting_pair(root, tmp_path)
    recorded = _epb_record(
        epb, status="Blocked", evidence_refs=(first, second), subject_artifact_digest=DIGEST_A
    )
    assert recorded.ok, recorded.to_json()
    blocked = recorded.data["checkpoint_record_id"]
    resolution = _resolution_for(root, checkpoint_ref=blocked, first=first, second=second)
    gate = _gate_for(root, tmp_path)
    compared = _epb_session.compare(tmp_path, root, epb.trial)
    # The checkpoint that stays readable: without one the register is not read.
    kept = _epb_record(epb, status="Fail", trial_ref=epb.other_trial)
    assert kept.ok, kept.to_json()
    damaged = [
        started.data["object"],
        assessment_session._checkpoint_object_name(blocked),
        assessment_session._resolution_object_name(resolution),
        assessment_session._gate_record_object_name(gate),
        assessment_session._evidence_object_name(first),
        assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        assessment_session.comparison_object_name(compared["comparison_id"]),
    ]
    layout = _layout(root)
    files = [layout.path_for(name) for name in damaged]
    for path in files:
        path.write_text("{}", encoding="utf-8")

    result = checkpoint_view_service.get_checkpoint_view(root)

    assert {issue.code for issue in result.issues} == {"content-hash-mismatch"}
    assert [issue.location for issue in result.issues] == [path.name for path in files]
    (summary,) = result.data["checkpoints"]
    assert summary["checkpoint_record_id"] == kept.data["checkpoint_record_id"]


def test_the_view_shows_each_trials_comparisons_with_their_findings_mapped(epb, tmp_path):
    assert checkpoint_view_service.get_checkpoint_view(epb.root).data["comparisons"] == []
    first = _epb_session.compare(tmp_path, epb.root, epb.trial)
    second = _epb_session.compare(
        tmp_path, epb.root, epb.trial, _mutant(), supersedes=first["comparison_id"]
    )
    other = _epb_session.compare(tmp_path, epb.root, epb.other_trial)

    view = checkpoint_view_service.get_checkpoint_view(epb.root)

    assert view.ok, view.to_json()
    shown = {entry["comparison_id"]: entry for entry in view.data["comparisons"]}
    assert set(shown) == {entry["comparison_id"] for entry in (first, second, other)}
    for recorded in (first, second, other):
        assert shown[recorded["comparison_id"]]["mapped"] == recorded["mapped"]
    assert shown[first["comparison_id"]]["superseded_by"] == second["comparison_id"]
    (mismatch,) = [
        entry["finding"]
        for entry in shown[second["comparison_id"]]["mapped"]["findings"]
        if entry["kind"] == "field-mismatch"
    ]
    assert mismatch["criterion_refs"]

    for trial, expected in (
        (epb.trial, [first, second]),
        (epb.other_trial, [other]),
    ):
        narrowed = checkpoint_view_service.get_checkpoint_view(epb.root, trial_ref=trial)
        assert {entry["comparison_id"] for entry in narrowed.data["comparisons"]} == {
            entry["comparison_id"] for entry in expected
        }


def test_the_view_lists_a_finding_that_reaches_no_criterion_as_unattributed(
    epb, tmp_path, monkeypatch
):
    _epb_session.compare(tmp_path, epb.root, epb.trial)
    mapping = {
        kind: row
        for kind, row in catalog_loader.load_finding_mapping().items()
        if kind != "validation-not-clean"
    }
    monkeypatch.setattr(catalog_loader, "load_finding_mapping", lambda: mapping)

    (shown,) = checkpoint_view_service.get_checkpoint_view(epb.root).data["comparisons"]

    (finding,) = shown["mapped"]["findings"]
    assert finding["kind"] == "validation-not-clean"
    assert shown["mapped"]["unattributed"] == [finding["finding"]["id"]]
    assert [issue["code"] for issue in shown["mapped"]["issues"]] == ["finding-kind-unmapped"]


def test_a_damaged_comparison_stays_visible_beside_the_rest_under_any_filter(epb, tmp_path):
    damaged = _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())
    kept = _epb_session.compare(tmp_path, epb.root, epb.other_trial)
    (epb.root / damaged["path"]).write_text("{}", encoding="utf-8")

    # No `Pass` is recorded, so the contradiction rule asks for no comparison here.
    for trial, expected in (
        (None, [kept["comparison_id"]]),
        (epb.trial, []),
        (epb.other_trial, [kept["comparison_id"]]),
    ):
        view = checkpoint_view_service.get_checkpoint_view(epb.root, trial_ref=trial)
        assert [issue.code for issue in view.issues] == ["content-hash-mismatch"]
        assert [entry["comparison_id"] for entry in view.data["comparisons"]] == expected


def test_comparisons_whose_plan_cannot_be_read_are_shown_unattributed(epb, tmp_path, monkeypatch):
    _epb_session.compare(tmp_path, epb.root, epb.trial, _mutant())

    def unreadable(layout, *, purpose):
        raise WorkbenchError(code="plan-binding-unreachable", message=purpose)

    monkeypatch.setattr(bound_plan, "bound_test_cases", unreadable)

    view = checkpoint_view_service.get_checkpoint_view(epb.root)

    assert [issue.code for issue in view.issues] == ["plan-binding-unreachable"]
    (shown,) = view.data["comparisons"]
    mapped = shown["mapped"]
    assert len(mapped["findings"]) == 2
    assert mapped["unattributed"] == [entry["finding"]["id"] for entry in mapped["findings"]]
    assert [issue["code"] for issue in mapped["issues"]] == ["test-case-unreadable"]


def test_a_contradiction_names_a_finding_without_an_id_by_its_position():
    issue = checkpoint_rules._comparison_contradiction(
        {
            "comparison_id": "cmp-" + "0" * 32,
            "result": {
                "results": [{"kind": "field-mismatch", "finding": {"finding_category": "artifact"}}]
            },
        },
        test_case={"criteria": ["D1.2"]},
        mapping=catalog_loader.load_finding_mapping(),
    )
    assert "results[0]" in issue.message and "None" not in issue.message


def test_a_contradiction_names_the_first_findings_and_counts_the_rest():
    # The export decides how many findings there are.
    findings = [
        {
            "kind": "field-mismatch",
            "finding": {"id": f"finding-{index}", "finding_category": "artifact"},
        }
        for index in range(7)
    ]

    issue = checkpoint_rules._comparison_contradiction(
        {"comparison_id": "cmp-" + "0" * 32, "result": {"results": findings}},
        test_case={"criteria": ["D1.2"]},
        mapping=catalog_loader.load_finding_mapping(),
    )

    assert "7 finding(s)" in issue.message
    assert "'finding-4'" in issue.message and "finding-5" not in issue.message
    assert "and 2 more" in issue.message
