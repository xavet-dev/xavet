"""`report_service`: the assessment report, rendered as a draft and published once (M3C).

Over one session bound to the real EPB plan: a comparable trial whose export was compared clean and
then, superseding that, as a mutant, and a `mutation` trial. A refusal is asserted by its code
**and** by every byte under the session root being where it was.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import threading
from pathlib import Path

import pytest

from tools.assessment import catalog_loader, report, schema, scope_resolver
from tools.assessment.tests import (
    _compare_doubles,
    _epb_candidate,
    _epb_selection,
    _epb_session,
    _session_outcomes,
    _wheel_inventory,
    _workbench_fixtures,
)
from tools.assessment.tests._report_session import (
    ACTOR,
    OPERATOR,
    _add,
    _codes,
    _Crash,
    _edit_manifest,
    _fingerprint,
    _layout,
    _ok,
    _publish,
    _raise,
    _replace_record,
    _row,
    _verdict,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_view_service,
    commit,
    comparison_service,
    gate_service,
    lock,
    published_report,
    report_assembly,
    report_service,
    session_close_service,
    session_comparisons,
    session_manifest,
    session_repair_service,
    session_view_service,
    storage,
)

JSON_NAME, MARKDOWN_NAME, RECORD_NAME = (
    "assessment-report.json",
    "assessment-report.md",
    "report-record.json",
)


def _refused(root: Path, *codes, **overrides):
    before = _fingerprint(root)
    result = _publish(root, **overrides)
    assert _codes(result) == list(codes), result.to_json()
    assert _fingerprint(root) == before
    return result


def _objects(root: Path, recognizes) -> list:
    return [name for name in sorted(_layout(root).objects) if recognizes(name)]


def _damage(root: Path, name: str) -> None:
    (root / _layout(root).objects[name]).write_bytes(b"{}")


def _restate_record(root: Path, name: str, **fields) -> None:
    """:func:`_replace_record`, with the audit log rewritten to agree."""
    record = {**_workbench_fixtures.read_session_object(root, name), **fields}
    _workbench_fixtures.retrack_as_recorded(root, name, record)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["new", "open", "closed"])
def test_a_session_in_any_status_renders_a_draft_and_is_left_alone(sessions, status, monkeypatch):
    root = getattr(sessions, status)
    before = _fingerprint(root)
    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    data = _ok(report_service.render_report(root))

    assert set(data) == {"document", "markdown", "status"}
    assert data["status"] == data["document"]["status"] == "draft"
    assert data["document"]["session"]["status"] == status
    assert schema.validate_data(data["document"], "assessment-report").ok
    assert data["markdown"] == report.render_markdown(data["document"])
    assert taken == [] and _fingerprint(root) == before
    json.dumps(data)


def test_the_document_states_the_records_and_what_follows_from_them(sessions):
    document = _ok(report_service.render_report(sessions.closed))["document"]

    row = _row(document)
    assert (row["status"], row["verdict"]) == ("assessed", "Not met")
    assert {"artifact-finding", "checkpoint-failed"} <= {r["code"] for r in row["reasons"]}
    assert len(document["trials"]) == 2 and len(document["gate_records"]) == 1
    # Current records first, the superseded ones after them.
    retired = [entry["superseded_by"] is not None for entry in document["comparisons"]]
    assert retired == [False, True]
    retired = [entry["superseded_by"] is not None for entry in document["checkpoints"]]
    assert retired == sorted(retired) and sum(retired) == 1
    (correction,) = [entry for entry in document["checkpoints"] if entry["supersedes"]]
    assert [item["admissibility"]["admissible"] for item in correction["evidence"]] == [True]
    attempted = {trial["test_case_ref"] for trial in document["trials"]}
    assert sorted(document["plan"]["comparability"][case] for case in attempted) == [False, True]
    assert document["declarations"][0]["kind"] == "configuration-baseline"
    assert len(document["declarations"]) > 1
    assert document["basis"]["session_manifest"] == storage.file_content_hash(
        sessions.closed / "session.yaml"
    )
    assert [entry["id"] for entry in document["basis"]["catalogs"]] == [
        "applicability-matrix", "criteria", "finding-mapping", "gates",
    ]  # fmt: skip


def test_two_renders_are_byte_identical_and_so_is_one_after_validate(sessions):
    first = _ok(report_service.render_report(sessions.closed))
    _ok(session_view_service.validate_session(sessions.closed))
    assert json.dumps(_ok(report_service.render_report(sessions.closed))) == json.dumps(first)


def test_the_verdicts_view_is_the_reports_derived_half(sessions):
    document = _ok(report_service.render_report(sessions.open))["document"]
    view = _ok(report_service.get_verdicts_view(sessions.open))
    assert view.pop("session")["session_id"] == document["session"]["session_id"]
    assert view == {
        key: document[key] for key in ("criteria", "gates", "envelope", "procedural_findings")
    }


def test_a_root_that_is_no_session_is_refused_by_all_three(tmp_path):
    for call in (report_service.render_report, report_service.get_verdicts_view, _publish):
        assert _codes(call(tmp_path)) == ["session-not-found"]
    assert list(tmp_path.iterdir()) == []


def test_a_document_that_fails_its_schema_is_surfaced(sessions, monkeypatch, tmp_path):
    real = report.build
    monkeypatch.setattr(
        report, "build", lambda *args, **kw: {**real(*args, **kw), "free_form": True}
    )
    out = tmp_path / "out"
    result = report_service.render_report(sessions.closed, out=out)
    assert _codes(result) == ["report-invalid"] and result.data is None
    assert not out.exists()
    assert _codes(report_service.get_verdicts_view(sessions.closed)) == ["report-invalid"]
    _refused(sessions.closed, "report-invalid")


@pytest.mark.parametrize("moment", ["before", "during"])
def test_a_session_that_changes_under_a_read_is_no_one_state(closed, monkeypatch, moment):
    layout = _layout(closed)

    def touch():
        with (closed / "session.yaml").open("a", encoding="utf-8") as handle:
            handle.write("# touched\n")

    if moment == "before":
        _edit_manifest(closed, lambda manifest: manifest.update(status="open"))
        with pytest.raises(report_service.WorkbenchError) as caught:
            report_assembly.assemble_bundle(layout)
        assert caught.value.code == "session-changed"
        return
    real = report_assembly._stored_bytes_issues
    monkeypatch.setattr(
        report_assembly, "_stored_bytes_issues", lambda *args: (touch(), real(*args))[1]
    )
    assert _codes(report_service.render_report(closed)) == ["session-changed"]


# --------------------------------------------------------------------------
# The scope, out of the plan
# --------------------------------------------------------------------------


def _scope(plan):
    return report_assembly._resolved_scope(
        plan,
        matrix=catalog_loader.load_applicability_matrix(),
        gates_catalog=catalog_loader.load_gates(),
    )


@pytest.fixture
def plan(sessions) -> dict:
    return _epb_session.bound_artifact(sessions.closed, "assessment_plan")


def test_the_scope_is_the_planners_own(plan):
    """Both its operations are mandatory, so the one assumption left changes nothing here."""
    criteria, gates = _scope(plan)
    resolved = scope_resolver.resolve_scope(_epb_selection.load_profile("architecture-only"))

    assert criteria == resolved["applicable_criteria"]
    assert [gate["gate_id"] for gate in gates] == ["G0", "G1", "G2", "G3", "G4", "G5"]
    links = {gate["gate_id"]: gate["criteria_links"] for gate in resolved["applicable_gates"]}
    assert {gate["gate_id"]: gate["criteria_links"] for gate in gates} == links


@pytest.mark.parametrize("name", _epb_selection.SUT_PROFILE_NAMES)
def test_each_committed_plan_gives_back_its_profiles_criteria(name):
    plan = _epb_selection.load_yaml(
        _epb_selection.ASSESSMENT_DIR / "fixtures" / "assessment-plan" / f"{name}.yaml"
    )
    resolved = scope_resolver.resolve_scope(_epb_selection.load_profile(name))
    assert _scope(plan)[0] == resolved["applicable_criteria"]


def _conditional_criteria() -> set[str]:
    matrix = catalog_loader.load_applicability_matrix()
    return {
        entry["criterion_id"]
        for entry in matrix["criterion_applicability"]
        if isinstance(entry["applies_to"], dict) and "condition" in entry["applies_to"]
    }


def test_a_conditional_criterion_applies_when_a_test_case_cites_it(plan):
    conditional = _conditional_criteria()
    assert conditional == {"D2.5"}
    uncited, gates = _scope(plan)
    assert conditional.isdisjoint(uncited)

    for case in plan["test_cases"]:
        case["criteria"] = sorted(conditional.union(case["criteria"]))
    assert _scope(plan) == (sorted(conditional.union(uncited)), gates)


def test_a_plan_with_no_test_cases_leaves_a_conditional_criterion_applicable(plan):
    uncited, gates = _scope(plan)
    plan["test_cases"] = []
    assert _scope(plan) == (sorted(_conditional_criteria().union(uncited)), gates)


def test_what_a_test_case_cites_is_in_scope_whatever_the_matrix_says(plan):
    plan["scope_ref"] = {**plan["scope_ref"], "layers": [], "per_layer_operations": {}}
    plan["test_cases"] = [{**plan["test_cases"][0], "criteria": ["D1.4"], "gates": ["G2"]}]

    criteria, gates = _scope(plan)

    assert "D1.4" in criteria and "D1.2" not in criteria
    assert gates == [{"gate_id": "G2", "criteria_links": ["D0.1", "D1.4", "D2.3"]}]


@pytest.mark.parametrize(
    "edit",
    [{"layers": ["architecture", "behavior"]}, {"layers": []}, {"per_layer_operations": {}}],
    ids=str,
)
def test_a_scope_that_contradicts_itself_is_refused(plan, edit):
    plan["scope_ref"].update(edit)
    with pytest.raises(report_service.WorkbenchError) as caught:
        _scope(plan)
    assert caught.value.code == "plan-binding-unreachable"


def test_another_applicability_matrix_makes_the_scope_unreadable(closed, monkeypatch):
    matrix = catalog_loader.load_applicability_matrix()
    matrix["criterion_applicability"] = matrix["criterion_applicability"][:-1]
    monkeypatch.setattr(catalog_loader, "load_applicability_matrix", lambda: matrix)

    rules = report_assembly.assemble_bundle(_layout(closed)).rules
    assert rules.applicability is None and rules.resolved_gates is None
    result = report_service.render_report(closed)
    assert _codes(result) == ["applicability-matrix-drift"]
    document = result.data["document"]
    assert "gate-scope-unreadable" in {reason["code"] for reason in document["envelope"]["reasons"]}
    assert "applicability-unreadable" in {
        reason["code"] for reason in _row(document, "D1.1")["reasons"]
    }
    _refused(closed, "applicability-matrix-drift")


# --------------------------------------------------------------------------
# Damage
# --------------------------------------------------------------------------

_KINDS = {
    "trials": assessment_session._is_trial_object_name,
    "checkpoints": assessment_session._is_checkpoint_object_name,
    "comparisons": assessment_session._is_comparison_object_name,
    "gate_records": assessment_session._is_gate_record_object_name,
}


@pytest.mark.parametrize("section", sorted(_KINDS))
def test_an_unreadable_record_is_a_none_where_it_stood(closed, section):
    """Each record of the kind in turn, the superseded ones included."""
    names = _objects(closed, _KINDS[section])
    assert names
    pristine = {name: (closed / _layout(closed).objects[name]).read_bytes() for name in names}
    for name in names:
        _damage(closed, name)

        bundle = report_assembly.assemble_bundle(_layout(closed))
        entries = getattr(bundle.rules, section)
        (index,) = [index for index, entry in enumerate(entries) if entry is None]
        assert bundle.unreadable[f"{section}[{index}]"]["code"] == "content-hash-mismatch"
        # Once: not among the other refusals as well.
        assert bundle.unreadable[f"{section}[{index}]"] not in bundle.issues
        retired = getattr(bundle, f"superseded_{section}", ())
        assert len(entries) + len(retired) == len(names)

        result = report_service.render_report(closed)
        assert f"{section}[{index}]" in {
            issue.location.partition(":")[0] for issue in result.issues
        }
        assert result.data["document"][section][index] is None
        assert _row(result.data["document"])["verdict"] in (None, "Not met")
        assert "content-hash-mismatch" in _codes(_publish(closed))
        assert not (closed / "report").exists()
        (closed / _layout(closed).objects[name]).write_bytes(pristine[name])
    assert report_service.render_report(closed).ok


def test_every_tracked_object_is_missed_when_it_is_damaged(closed):
    """Whatever the manifest tracks, its loss is an issue of the draft and stops the publication."""
    for name, relative in sorted(_layout(closed).objects.items()):
        path = closed / relative
        payload = path.read_bytes()
        path.write_bytes(b"{}")
        result = report_service.render_report(closed)
        assert result.data is not None, (name, result.to_json())
        assert "content-hash-mismatch" in _codes(result), name
        assert schema.validate_data(result.data["document"], "assessment-report").ok
        path.write_bytes(payload)
    assert report_service.render_report(closed).ok


def test_a_cited_item_nobody_can_read_is_a_none_under_its_checkpoint(closed):
    layout = _layout(closed)
    document = _ok(report_service.render_report(closed))["document"]
    (index,) = [i for i, entry in enumerate(document["checkpoints"]) if entry["evidence_refs"]]
    (ref,) = document["checkpoints"][index]["evidence_refs"]
    _damage(closed, assessment_session._evidence_object_name(ref))

    bundle = report_assembly.assemble_bundle(layout)

    assert bundle.rules.checkpoints[index]["evidence"] == [None]
    assert f"checkpoints[{index}].evidence[0]" in bundle.unreadable
    assert ref not in {item["intake_id"] for item in bundle.evidence_index}


def test_evidence_is_judged_against_the_checkpoint_that_cites_it(closed, sessions):
    """The index judges an item against its own trial, where it is admissible; cited for another
    trial, it is not."""
    layout = _layout(closed)
    item = next(
        item
        for item in report_assembly.assemble_bundle(layout).evidence_index
        if item["source"] == "operator" and item["binding"].get("trial_ref") == sessions.trial
    )
    name = next(
        name
        for name in _objects(closed, assessment_session._is_checkpoint_object_name)
        if _workbench_fixtures.read_session_object(closed, name)["trial_ref"] != sessions.trial
    )
    _restate_record(closed, name, evidence_refs=[item["intake_id"]])

    bundle = report_assembly.assemble_bundle(_layout(closed))

    (cited,) = [
        entry["evidence"][0]
        for entry in bundle.rules.checkpoints
        if entry["evidence"] and entry["trial_ref"] != sessions.trial
    ]
    assert "trial-mismatch" in cited["admissibility"]["reasons"]
    assert "trial-mismatch" not in item["admissibility"]["reasons"]


def test_an_unreadable_plan_leaves_nothing_to_derive_and_is_no_clean_report(closed):
    binding = _layout(closed).plan_binding
    _edit_manifest(
        closed,
        lambda manifest: manifest["plan_binding"].update(source_root=binding["source_root"] + "-x"),
    )
    result = report_service.render_report(closed)

    document = result.data["document"]
    assert document["plan"] is None
    assert document["envelope"]["value"] == "blocked"
    assert {row["verdict"] for row in document["criteria"]} == {None}
    # One per artifact: the five this report does not read are stated too.
    assert set(_codes(result)) == {"plan-binding-unreachable"}
    located = [issue.location for issue in result.issues]
    assert len(located) == len(set(located)) == 6
    assert "plan-binding-unreachable" in _codes(_publish(closed))


def test_an_unreadable_register_is_not_an_empty_one(closed):
    _damage(closed, assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME)
    result = report_service.render_report(closed)
    assert result.data["document"]["participants"] is None
    assert [issue.location.partition(":")[0] for issue in result.issues].count("participants") == 1


def test_a_lost_supersession_never_retires_a_record(closed, sessions):
    """Two checkpoints that supersede each other would both be gone, and the `Fail`s with them."""
    (later,) = [
        name
        for name in _objects(closed, assessment_session._is_checkpoint_object_name)
        if _workbench_fixtures.read_session_object(closed, name).get("supersedes")
    ]
    record = _workbench_fixtures.read_session_object(closed, later)
    _restate_record(
        closed,
        assessment_session._checkpoint_object_name(record["supersedes"]),
        supersedes=record["checkpoint_record_id"],
    )

    bundle = report_assembly.assemble_bundle(_layout(closed))

    assert bundle.superseded_checkpoints == []
    assert [issue["code"] for issue in bundle.issues] == ["checkpoint-invalid"]
    ids = {entry["checkpoint_record_id"] for entry in bundle.rules.checkpoints}
    assert {record["checkpoint_record_id"], record["supersedes"]} <= ids
    _refused(closed, "checkpoint-invalid")


def test_a_comparison_whose_chain_is_broken_stays_current(closed, monkeypatch):
    # The edited record is refused against its intakes first. This is the rule behind that one.
    monkeypatch.setattr(session_comparisons, "_check_comparison_evidence", lambda *_, **__: None)
    (later,) = [
        name
        for name in _objects(closed, assessment_session._is_comparison_object_name)
        if _workbench_fixtures.read_session_object(closed, name).get("supersedes")
    ]
    record = _workbench_fixtures.read_session_object(closed, later)
    _restate_record(
        closed,
        assessment_session.comparison_object_name(record["supersedes"]),
        supersedes=record["comparison_id"],
    )
    bundle = report_assembly.assemble_bundle(_layout(closed))
    assert len(bundle.rules.comparisons) == 2 and bundle.superseded_comparisons == []
    assert "comparison-record-invalid" in {issue["code"] for issue in bundle.issues}
    assert _row(report_service.render_report(closed).data["document"])["verdict"] == "Not met"


def test_an_inventory_chain_without_an_end_is_said_to_have_none(closed):
    (name,) = _objects(closed, assessment_session._is_input_checkpoint_object_name)
    record = _workbench_fixtures.read_session_object(closed, name)
    _restate_record(closed, name, supersedes=record["input_checkpoint_id"])

    bundle = report_assembly.assemble_bundle(_layout(closed))

    assert bundle.input_checkpoint is None
    assert bundle.unreadable["input_checkpoint"]["code"] == "input-checkpoint-invalid"


# --------------------------------------------------------------------------
# Writing a draft
# --------------------------------------------------------------------------


def test_out_writes_the_two_files_and_replaces_its_own_earlier_ones(closed, tmp_path):
    before = _fingerprint(closed)
    out = tmp_path / "made" / "here"
    first = _ok(report_service.render_report(closed, out=out))
    again = _ok(report_service.render_report(closed, out=out))

    assert first == again
    assert first["files"] == {
        name: str(Path(os.path.realpath(out)) / name) for name in (JSON_NAME, MARKDOWN_NAME)
    }
    assert sorted(path.name for path in out.iterdir()) == [JSON_NAME, MARKDOWN_NAME]
    assert json.loads((out / JSON_NAME).read_bytes()) == first["document"]
    assert (out / MARKDOWN_NAME).read_text(encoding="utf-8") == first["markdown"]
    assert _fingerprint(closed) == before


@pytest.mark.parametrize("where", ["", "report", "new/deeper", "evidence", "../session/report"])
def test_out_inside_the_session_is_refused(closed, where):
    before = _fingerprint(closed)
    result = report_service.render_report(closed, out=closed / where)
    assert _codes(result) == ["report-output-refused"]
    assert _fingerprint(closed) == before


def test_out_that_only_resolves_into_the_session_is_refused(closed, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(closed / "evidence", target_is_directory=True)
    before = _fingerprint(closed)
    for out in (link, link / "deeper", tmp_path / "x" / ".." / "session"):
        assert _codes(report_service.render_report(closed, out=out)) == ["report-output-refused"]
    assert _fingerprint(closed) == before


def test_out_whose_symlink_cannot_be_read_is_an_issue(closed, tmp_path, unreadable_links):
    # The kernel may follow it into the session, and nobody can say that it does not.
    link = tmp_path / "unreadable"
    link.symlink_to(closed / "evidence", target_is_directory=True)
    before = _fingerprint(closed)
    for out in (link, link / "deeper"):
        assert _codes(report_service.render_report(closed, out=out)) == ["object-unwritable"]
    assert _fingerprint(closed) == before


def test_out_under_another_spelling_of_the_session_is_refused(closed):
    other = closed.with_name(closed.name.upper())
    if not other.exists():
        pytest.skip("the filesystem is case-sensitive")
    before = _fingerprint(closed)
    result = report_service.render_report(closed, out=other / "report")
    assert _codes(result) == ["report-output-refused"]
    assert _fingerprint(closed) == before


@pytest.mark.parametrize("name", [JSON_NAME, MARKDOWN_NAME])
@pytest.mark.parametrize("dangling", [False, True])
def test_a_planted_link_is_neither_followed_nor_half_written(closed, tmp_path, name, dangling):
    out, victim = tmp_path / "out", tmp_path / "victim"
    out.mkdir()
    if not dangling:
        victim.write_text("mine", encoding="utf-8")
    (out / name).symlink_to(victim)

    result = report_service.render_report(closed, out=out)

    assert _codes(result) == ["report-output-refused"]
    assert [path.name for path in out.iterdir()] == [name]
    assert victim.exists() is not dangling
    if not dangling:
        assert victim.read_text(encoding="utf-8") == "mine"


def test_a_link_planted_after_the_check_is_replaced_not_followed(closed, tmp_path, monkeypatch):
    out, victim = tmp_path / "out", tmp_path / "victim"
    victim.write_text("mine", encoding="utf-8")
    real = report_service.atomic_write_bytes

    def plant(target, payload):
        target.symlink_to(victim)
        real(target, payload)

    monkeypatch.setattr(report_service, "atomic_write_bytes", plant)
    _ok(report_service.render_report(closed, out=out))
    assert victim.read_text(encoding="utf-8") == "mine"
    assert not (out / JSON_NAME).is_symlink()


def test_out_that_cannot_be_a_directory_is_an_issue(closed, tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    for out in (tmp_path / "file", tmp_path / "file" / "under", "nul\0"):
        assert _codes(report_service.render_report(closed, out=out)) == ["object-unwritable"]


# --------------------------------------------------------------------------
# Publishing
# --------------------------------------------------------------------------


def test_a_publication_is_the_bundle_its_record_describes(closed, tmp_path):
    draft = _ok(report_service.render_report(closed))["document"]
    events = len(_workbench_fixtures.read_audit_log_lines(closed))

    data = _ok(_publish(closed))

    bundle = closed / "report"
    assert sorted(path.name for path in bundle.iterdir()) == [
        JSON_NAME, MARKDOWN_NAME, RECORD_NAME,
    ]  # fmt: skip
    record = json.loads((bundle / RECORD_NAME).read_bytes())
    assert schema.validate_data(record, "report-record").ok
    assert record == data["record"]
    assert record["content_hashes"] == {
        name: storage.file_content_hash(bundle / name) for name in (JSON_NAME, MARKDOWN_NAME)
    }
    document = json.loads((bundle / JSON_NAME).read_bytes())
    assert document == {**draft, "status": "published"} == data["document"]
    assert record["basis"] == document["basis"]
    assert (bundle / MARKDOWN_NAME).read_text(encoding="utf-8") == data["markdown"]

    operation = record["operation"]
    assert (operation["operation_type"], operation["actor"]) == ("report-published", ACTOR)
    assert (record["published_by"], record["published_at"]) == (ACTOR, operation["occurred_at"])
    layout = _layout(closed)
    assert layout.objects["report_record"] == "report/report-record.json"
    assert layout.status == "closed" and layout.last_operation == operation
    lines = _workbench_fixtures.read_audit_log_lines(closed)
    assert len(lines) == events + 1
    assert json.loads(lines[-1])["event_id"] == operation["operation_id"]
    assert not list(closed.glob(".report-staging-*"))
    assert session_view_service.validate_session(closed).ok
    assert session_view_service.get_session_view(closed).ok

    # A second one is refused, confirmed or not, and so is one nobody confirms.
    _refused(closed, "report-already-published")
    _refused(closed, "report-already-published", confirmed=False)


def test_a_published_session_renders_what_was_published(closed, tmp_path):
    published = _ok(_publish(closed))
    out = tmp_path / "copy"
    data = _ok(report_service.render_report(closed, out=out))

    assert data["status"] == "published"
    assert (data["document"], data["markdown"]) == (published["document"], published["markdown"])
    for name in (JSON_NAME, MARKDOWN_NAME):
        assert (out / name).read_bytes() == (closed / "report" / name).read_bytes()
    assert _ok(report_service.get_verdicts_view(closed))["criteria"] == data["document"]["criteria"]


def _rewrite_record(root: Path, edit) -> None:
    path = root / "report" / RECORD_NAME
    record = json.loads(path.read_bytes())
    edit(record)
    path.write_text(json.dumps(record), encoding="utf-8")


def _link_away(root: Path, name: str) -> None:
    moved = root.parent / name
    (root / "report" / name).rename(moved)
    (root / "report" / name).symlink_to(moved)


def _restated(root: Path) -> None:
    """Another document, with a record that hashes it: the embedded operation still disagrees."""
    path = root / "report" / JSON_NAME
    path.write_bytes(path.read_bytes().replace(b"Not met", b"Met"))
    digest = storage.file_content_hash(path)
    _rewrite_record(root, lambda record: record["content_hashes"].update({JSON_NAME: digest}))


@pytest.mark.parametrize(
    "tamper, code",
    [
        (lambda r: (r / "report" / JSON_NAME).write_text("{}"), "report-invalid"),
        (lambda r: (r / "report" / MARKDOWN_NAME).write_text("# Met"), "report-invalid"),
        (lambda r: (r / "report" / MARKDOWN_NAME).unlink(), "report-invalid"),
        (lambda r: _link_away(r, JSON_NAME), "report-invalid"),
        (lambda r: _link_away(r, RECORD_NAME), "report-record-invalid"),
        (lambda r: (r / "report" / RECORD_NAME).unlink(), "report-record-invalid"),
        (lambda r: (r / "report" / RECORD_NAME).write_text("["), "report-record-invalid"),
        (lambda r: _rewrite_record(r, lambda e: e.pop("operation")), "report-record-invalid"),
        (lambda r: _rewrite_record(r, lambda e: e.update(session_id="ses-x")),
         "report-record-invalid"),
        (lambda r: _rewrite_record(r, lambda e: e.update(published_by="me")),
         "report-record-invalid"),
        (lambda r: _rewrite_record(r, lambda e: e["basis"]["catalogs"].pop()), "report-invalid"),
        (_restated, "report-record-invalid"),
        (lambda r: _edit_manifest(
            r, lambda m: m["objects"].update(report_record="report/assessment-report.json")),
         "report-record-invalid"),
    ],
)  # fmt: skip
def test_a_published_report_that_was_changed_is_refused_not_rendered_afresh(
    closed, tmp_path, tamper, code
):
    _ok(_publish(closed))
    tamper(closed)
    out = tmp_path / "out"
    result = report_service.render_report(closed, out=out)
    assert _codes(result) == [code] and result.data is None
    assert not out.exists()


# --------------------------------------------------------------------------
# What the close says before it makes the gates final
# --------------------------------------------------------------------------


def test_the_close_warns_about_the_gates_it_makes_final_and_stays_permitted(sessions, tmp_path):
    """G0 is recorded over the plan's scope, G1 over a mistyped use case, and the rest not at all."""
    root = Path(shutil.copytree(sessions.open, tmp_path / "session"))
    (recorded,) = _objects(root, assessment_session._is_gate_record_object_name)
    cited = _workbench_fixtures.read_session_object(root, recorded)["observation"]["evidence_refs"]
    _ok(
        gate_service.record_gate(
            root,
            gate_id="G1",
            triggered=False,
            affected_scope=[{"use_case_id": "uc-arch-edt"}],
            reason="the output was inspected",
            evidence_refs=cited,
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
    )

    readiness = _ok(session_view_service.get_session_view(root))["close_readiness"]
    stated = readiness["gate_envelope"]
    assert readiness["closable"] is True
    assert stated["value"] == "blocked" and stated["issue"] is None
    owed = [(entry["code"], entry["ref"]) for entry in stated["outstanding"]]
    assert [ref for code, ref in owed if code == "gate-unrecorded"] == ["G2", "G3", "G4", "G5"]
    uncovered = [ref for code, ref in owed if code == "gate-scope-uncovered"]
    assert uncovered and all(ref.startswith("G1: ") for ref in uncovered)
    assert len(owed) == 4 + len(uncovered)

    before = _fingerprint(root)
    refused = session_close_service.close_session(root, actor=ACTOR, confirmed=False)
    assert _codes(refused) == ["confirmation-required"]
    assert _fingerprint(root) == before
    assert refused.data["gate_envelope"] == stated
    assert "'blocked'" in refused.issues[0].message
    for code, ref in owed:
        assert f"{code} ({ref})" in refused.issues[0].message

    owed_refusal = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert _codes(owed_refusal) == ["gates-outstanding"]
    assert _fingerprint(root) == before
    assert owed_refusal.data["gate_envelope"] == stated
    for code, ref in owed:
        assert f"{code} ({ref})" in owed_refusal.issues[0].message

    _ok(
        session_close_service.close_session(
            root, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
        )
    )
    envelope = _ok(report_service.get_verdicts_view(root))["envelope"]
    assert envelope["value"] == stated["value"]
    assert [entry for entry in envelope["reasons"] if entry in stated["outstanding"]] == (
        stated["outstanding"]
    )


def test_an_envelope_that_cannot_be_derived_is_said_and_must_be_accepted_to_close(
    sessions, tmp_path, monkeypatch
):
    root = Path(shutil.copytree(sessions.open, tmp_path / "session"))

    def changed(layout):
        raise report_assembly._session_changed()

    monkeypatch.setattr(report_assembly, "assemble_bundle", changed)

    readiness = _ok(session_view_service.get_session_view(root))["close_readiness"]
    assert readiness["closable"] is True
    assert readiness["gate_envelope"]["value"] is None
    assert readiness["gate_envelope"]["issue"]["code"] == "session-changed"
    refused = session_close_service.close_session(root, actor=ACTOR, confirmed=False)
    assert "could not be derived (session-changed: " in refused.issues[0].message
    unaccepted = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert _codes(unaccepted) == ["gates-outstanding"]
    assert "could not be derived (session-changed: " in unaccepted.issues[0].message
    _ok(
        session_close_service.close_session(
            root, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
        )
    )


# --------------------------------------------------------------------------
# Refusing to publish. Each is asked unconfirmed too: `confirmation-required` comes last.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("confirmed", [True, False])
@pytest.mark.parametrize("status", ["new", "open"])
def test_only_a_closed_session_publishes(sessions, status, confirmed):
    _refused(getattr(sessions, status), "report-session-not-closed", confirmed=confirmed)


@pytest.mark.parametrize("confirmed", [False, None, "yes", 1])
def test_only_a_literal_true_confirms(closed, confirmed):
    _refused(closed, "confirmation-required", confirmed=confirmed)


@pytest.mark.parametrize("planted", ["empty", "full", "file", "dangling"])
def test_a_report_path_that_is_taken_is_a_conflict(closed, planted):
    """The empty directory above all: `os.rename` would replace it without a word."""
    target = closed / "report"
    if planted == "file":
        target.write_text("x", encoding="utf-8")
    elif planted == "dangling":
        target.symlink_to(closed.parent / "nowhere")
    else:
        target.mkdir()
        if planted == "full":
            (target / JSON_NAME).write_text("{}", encoding="utf-8")
    _refused(closed, "report-publish-conflict", confirmed=False)
    _refused(closed, "report-publish-conflict")


def test_a_commit_that_would_be_refused_publishes_nothing(closed):
    log = closed / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")
    _refused(closed, "unaudited-prior-operation", confirmed=False)


def test_an_actor_nobody_named_publishes_nothing(closed):
    _refused(closed, "operation-invalid", actor="")


def test_a_session_damaged_since_it_closed_is_not_published(closed):
    """Evidence bytes and declared bytes: no record is unreadable, and no verdict need change."""
    layout = _layout(closed)
    compared = {
        f"evidence-{ref}_bytes"
        for record in session_comparisons.load_comparison_records(layout)
        for ref in record["evidence_refs"].values()
    }
    stored = {name for name in layout.objects if name.endswith("_bytes")}
    evidence = {name for name in stored if name.startswith("evidence-")}
    for name, codes in (
        (min(evidence - compared), ["content-hash-mismatch"]),
        ("configuration_baseline_bytes", ["content-hash-mismatch"]),
        # An intake filed with a comparison takes the comparison with it.
        (min(compared), ["comparison-record-invalid", "content-hash-mismatch"]),
    ):
        path = closed / layout.objects[name]
        payload = path.read_bytes()
        path.write_bytes(payload + b" ")
        assert sorted(_codes(_publish(closed, confirmed=False))) == codes
        path.write_bytes(payload)
    _refused(closed, "confirmation-required", confirmed=False)


def test_what_session_validate_refuses_is_not_published(closed):
    """A second current outcome for one control point reads cleanly, record by record."""
    name = next(
        name
        for name in _objects(closed, assessment_session._is_trial_object_name)
        if _workbench_fixtures.read_session_object(closed, name)["checkpoint_refs"]
    )
    _restate_record(closed, name, checkpoint_refs=["chk-" + "0" * 32])
    expected = _codes(session_view_service.validate_session(closed))
    assert expected and report_service.render_report(closed).ok
    _refused(closed, *expected, confirmed=False)


# --------------------------------------------------------------------------
# No edit of the stored records improves the verdict (M3C review 1)
# --------------------------------------------------------------------------


def test_the_undamaged_session_is_met(met):
    # Non-vacuity for everything below.
    assert _verdict(met.root)[0] == "Met"
    assert session_view_service.validate_session(met.root).ok


def test_an_old_label_does_not_make_a_supplied_validation_independent(met, tmp_path, monkeypatch):
    """A session of the release that filed the record as `independent-tool`."""
    export = _epb_session.export(tmp_path)
    record = _compare_doubles.validation_record_document(
        documents={
            export.candidate.name: _compare_doubles.document_entry(
                _epb_candidate.sha256(export.candidate.read_bytes())
            )
        },
        validator={"name": "nobody", "version": "0"},
    )
    export.validation_record.write_text(json.dumps(record), encoding="utf-8")
    (current,) = session_comparisons.current_comparisons(_layout(met.root)).values()
    with monkeypatch.context() as patch:
        patch.setattr(assessment_session, "SUPPLIED_EVIDENCE_SOURCE", "independent-tool")
        compared = _ok(
            comparison_service.run_comparison(
                met.root,
                trial_ref=met.trial,
                **export._asdict(),
                performed_by=OPERATOR,
                actor=ACTOR,
                supersedes=current["comparison_id"],
            )
        )
    supplied = compared["evidence_refs"]["validation_record"]
    stored = _workbench_fixtures.read_session_object(met.root, f"evidence-{supplied}")
    assert stored["source"] == "independent-tool"

    document = _ok(report_service.render_report(met.root))["document"]
    (item,) = [item for item in document["evidence_index"] if item["intake_id"] == supplied]
    assert (item["source"], item["admissibility"]["authority"]) == ("supplied", "Documented")
    row = _row(document)
    assert (row["verdict"], row["evidence_strength"]) == ("Met", "Documented")
    assert {reason["code"] for reason in row["reasons"]} == {
        "test-cases-passed", "validation-supplied"
    }  # fmt: skip
    cited = document["checkpoints"][0]
    refused = _session_outcomes._outcome(
        met.root,
        met.trial,
        control_point_index=cited["control_point_index"],
        status="Pass",
        claim_type="artifact-correctness",
        evidence_refs=(supplied,),
        supersedes=cited["checkpoint_record_id"],
    )
    assert _codes(refused) == ["checkpoint-ungoverned"]


def _only_the_validation(result: dict) -> None:
    result["results"] = [
        entry for entry in result["results"] if entry["kind"] == "validation-not-clean"
    ]


def test_a_finding_removed_from_the_recorded_result_is_missed_by_every_reader(met, tmp_path):
    """The reviewers' attack: the result intake and the audit entry still hold the finding."""
    (current,) = session_comparisons.current_comparisons(_layout(met.root)).values()
    mutant = _epb_session.compare(
        tmp_path,
        met.root,
        met.trial,
        _epb_candidate.mutants()[0].document,
        supersedes=current["comparison_id"],
    )
    assert _verdict(met.root)[0] == "Not met"
    name = mutant["object"]
    record = _workbench_fixtures.read_session_object(met.root, name)
    _only_the_validation(record["result"])
    _replace_record(met.root, name, result=record["result"])
    code = "comparison-record-invalid"

    verdict, reasons = _verdict(met.root)
    assert verdict is None and "comparison-unreadable" in reasons
    assert code in _codes(session_view_service.validate_session(met.root))
    close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
    assert code in _codes(close)
    readiness = session_view_service.get_session_view(met.root)
    assert code in _codes(readiness)
    view = checkpoint_view_service.get_checkpoint_view(met.root)
    assert code in _codes(view)
    assert mutant["comparison_id"] not in {
        entry["comparison_id"] for entry in view.data["comparisons"]
    }
    assert {entry["contradicted_after_record"] is None for entry in view.data["checkpoints"]} == {
        True
    }
    refused = _session_outcomes._outcome(
        met.root,
        met.trial,
        status="Pass",
        evidence_refs=(mutant["evidence_refs"]["result"],),
        supersedes=next(
            entry["checkpoint_record_id"]
            for entry in view.data["checkpoints"]
            if entry["control_point_index"] == 0
        ),
    )
    assert code in _codes(refused)


def test_a_closed_session_edited_the_same_way_neither_publishes_nor_adopts(closed, monkeypatch):
    (name,) = [
        name
        for name in _objects(closed, assessment_session._is_comparison_object_name)
        if _workbench_fixtures.read_session_object(closed, name).get("supersedes")
    ]
    orphan = Path(shutil.copytree(closed, closed.parent / "orphan"))
    for root in (closed, orphan):
        record = _workbench_fixtures.read_session_object(root, name)
        _only_the_validation(record["result"])
        unedited = root / _layout(root).objects[name]
        _replace_record(root, name, result=record["result"])
        unedited.unlink()
    _refused(closed, "comparison-record-invalid")
    # Published past the check, as the report of an earlier state would be, then left uncommitted.
    with monkeypatch.context() as patch:
        patch.setattr(session_comparisons, "_check_comparison_evidence", lambda *_, **__: None)
        patch.setattr(session_manifest, "_check_recorded", lambda *_, **__: None)
        patch.setattr(commit, "commit_workspace_change", _raise(_Crash()))
        with pytest.raises(_Crash):
            _publish(orphan)
    before = _fingerprint(orphan)
    repair = session_repair_service.repair_session(orphan, actor=ACTOR, confirmed=True)
    (conflict,) = repair.issues
    assert conflict.code == "report-publish-conflict"
    assert "comparison-record-invalid" in conflict.message
    assert repair.data["repairs"] == [] and _fingerprint(orphan) == before


def test_a_conflicting_item_nobody_can_read_never_restores_met(met, tmp_path):
    conflicting = _add(
        met.root, tmp_path, met.trial, "violations: 3", artifact_digest="sha256:" + "b" * 64
    )
    assert "checkpoint-unsupported" in _verdict(met.root)[1]
    assert _verdict(met.root)[0] == "Partially met"
    for suffix in ("", "_bytes"):
        path = met.root / _layout(met.root).objects[f"evidence-{conflicting}{suffix}"]
        payload = path.read_bytes()
        for damage in (lambda *, path=path: path.write_bytes(b"x"), path.unlink):
            damage()
            verdict, reasons = _verdict(met.root)
            assert verdict is None and "checkpoint-underived" in reasons, (suffix, damage)
            assert session_close_service.close_session(met.root, actor=ACTOR, confirmed=True).issues
            path.write_bytes(payload)
    assert _verdict(met.root)[0] == "Partially met"


def test_a_superseding_item_nobody_can_read_never_restores_met(met, tmp_path):
    """It corrected what every `Pass` of the trial cites."""
    correction = _add(met.root, tmp_path, met.trial, "violations: 3", supersedes=met.cited)
    corrected = _verdict(met.root)
    assert corrected[0] != "Met"
    path = met.root / _layout(met.root).objects[f"evidence-{correction}"]
    path.write_bytes(b"x")
    verdict, reasons = _verdict(met.root)
    assert verdict is None and "checkpoint-underived" in reasons


def test_the_summary_names_what_the_envelope_does_not_reflect(met, tmp_path):
    """The seeded defect: D1.2 is no hard gate, so the envelope says nothing about it."""
    (current,) = session_comparisons.current_comparisons(_layout(met.root)).values()
    for gate in catalog_loader.load_gates()["gates"]:
        _ok(
            gate_service.record_gate(
                met.root,
                gate_id=gate["id"],
                triggered=False,
                affected_scope=[
                    {"use_case_id": "uc-arch-edit", "layer": "architecture", "operation": operation}
                    for operation in ("create", "edit")
                ],
                reason="the operator ran it",
                evidence_refs=(met.cited,),
                performed_by=OPERATOR,
                recorded_by=OPERATOR,
                actor=ACTOR,
            )
        )
    _epb_session.compare(
        tmp_path,
        met.root,
        met.trial,
        _epb_candidate.mutants()[0].document,
        supersedes=current["comparison_id"],
    )
    data = _ok(report_service.render_report(met.root))

    assert data["document"]["envelope"]["value"] == "no-gate-effect"
    assert _row(data["document"])["verdict"] == "Not met"
    for heading in ("\n## 1. ", "\n## 8. "):
        section = data["markdown"].split(heading, 1)[1].split("\n## ", 1)[0]
        named = section.index("- **Criteria Not met:** `D1.2`\n")
        assert named < section.index("no-gate-effect")
    assert "worst case" not in data["markdown"]


# --------------------------------------------------------------------------
# A failure at each step
# --------------------------------------------------------------------------


_STEPS = {
    "staging": (report_service.tempfile, "mkdtemp"),
    "writing": (report_service, "atomic_write_bytes"),
    "checking": (published_report, "_read_report_bundle"),
    "renaming": (report_service, "_rename_report"),
}


@pytest.mark.parametrize("step", sorted(_STEPS))
def test_a_failure_before_the_rename_leaves_no_report(closed, monkeypatch, step):
    before = _fingerprint(closed)
    with monkeypatch.context() as patch:
        patch.setattr(*_STEPS[step], _raise(OSError("the disk is full")))
        _refused(closed, "object-unwritable")
    with monkeypatch.context() as patch:
        patch.setattr(*_STEPS[step], _raise(_Crash()))
        with pytest.raises(_Crash):
            _publish(closed)
    assert _fingerprint(closed) == before
    _ok(_publish(closed))


def test_staged_bytes_that_are_not_the_recorded_ones_are_never_published(closed, monkeypatch):
    real = report_service.atomic_write_bytes
    monkeypatch.setattr(
        report_service,
        "atomic_write_bytes",
        lambda path, payload: real(path, payload + (b" " if path.name == JSON_NAME else b"")),
    )
    _refused(closed, "report-invalid")


@pytest.mark.parametrize("how", ["crash", "refusal"])
def test_a_failure_between_the_rename_and_the_commit_leaves_the_bundle_and_its_provenance(
    closed, monkeypatch, how
):
    manifest = (closed / "session.yaml").read_bytes()
    log = _workbench_fixtures.read_audit_log_lines(closed)
    with monkeypatch.context() as patch:
        if how == "crash":
            patch.setattr(commit, "commit_workspace_change", _raise(_Crash()))
            with pytest.raises(_Crash):
                _publish(closed)
        else:
            patch.setattr(
                storage,
                "atomic_replace_manifest",
                _raise(storage.WorkbenchError(code="workspace-manifest-unwritable", message="x")),
            )
            result = _publish(closed)
            assert _codes(result) == ["workspace-manifest-unwritable"]
            # The caller is told of the report that is there.
            assert result.data["path"] == "report"

    assert (closed / "session.yaml").read_bytes() == manifest
    assert _workbench_fixtures.read_audit_log_lines(closed) == log
    assert lock.lock_holder(closed) is None
    bundle = published_report._read_report_bundle(_layout(closed))
    assert bundle.record["operation"]["actor"] == ACTOR
    # Nothing publishes over it, and the session still renders, as a draft.
    _refused(closed, "report-publish-conflict")
    assert _ok(report_service.render_report(closed))["status"] == "draft"


def test_an_audit_refusal_after_the_commit_still_says_what_was_published(closed, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(
            commit.audit,
            "append_audit_event",
            _raise(storage.WorkbenchError(code="audit-log-unwritable", message="x")),
        )
        result = _publish(closed)
    assert _codes(result) == ["audit-log-unwritable"]
    assert result.data["session"]["objects"]["report_record"] == "report/report-record.json"
    assert result.data["record"] == json.loads((closed / "report" / RECORD_NAME).read_bytes())
    _refused(closed, "report-already-published")


def test_a_failed_audit_append_is_a_publication_to_repair(closed, monkeypatch):
    with monkeypatch.context() as patch:
        crash = _workbench_fixtures.inject_crash_after_manifest_replace(patch)
        with pytest.raises(crash):
            _publish(closed)

    assert _codes(session_view_service.validate_session(closed)) == ["unaudited-prior-operation"]
    assert _ok(report_service.render_report(closed))["status"] == "published"
    _refused(closed, "report-already-published")
    _ok(session_repair_service.repair_session(closed, actor="somebody-else", confirmed=True))
    events = [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(closed)[-2:]]
    assert [(event["event_type"], event["actor"]) for event in events] == [
        ("report-published", ACTOR),
        ("session-repaired", "somebody-else"),
    ]


# --------------------------------------------------------------------------
# Two publications at once
# --------------------------------------------------------------------------


def test_the_lock_is_held_from_the_first_check_to_the_commit(closed, monkeypatch):
    held = []
    for module, name in (
        (report_service, "_unpublishable"),
        (report_assembly, "assemble_bundle"),
        (report_service, "_rename_report"),
        (commit, "commit_workspace_change"),
    ):
        real = getattr(module, name)

        def spy(*args, _real=real, _name=name, **kwargs):
            held.append((_name, lock.lock_holder(closed) is not None))
            # A second publication started at this very step is turned away.
            assert _codes(_publish(closed)) == ["workspace-locked"]
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, name, spy)

    _ok(_publish(closed))

    assert held == [
        ("_unpublishable", True),
        ("assemble_bundle", True),
        ("_rename_report", True),
        ("commit_workspace_change", True),
    ]
    assert lock.lock_holder(closed) is None


def test_of_concurrent_publications_exactly_one_succeeds(closed):
    barrier = threading.Barrier(4)
    results = []

    def run():
        barrier.wait()
        results.append(_publish(closed))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    (winner,) = [result for result in results if result.ok]
    refused = {code for result in results if not result.ok for code in _codes(result)}
    # `workspace-lock-unreadable`: a loser that reads the lock file between its creation and the
    # write of its holder. The lock refuses then too.
    assert refused <= {
        "workspace-locked",
        "workspace-lock-unreadable",
        "report-already-published",
    }
    record = json.loads((closed / "report" / RECORD_NAME).read_bytes())
    assert record == winner.data["record"]
    events = [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(closed)]
    assert [event["event_type"] for event in events].count("report-published") == 1


# --------------------------------------------------------------------------
# Declarations
# --------------------------------------------------------------------------


def test_report_is_not_a_directory_a_session_is_created_with(sessions):
    assert assessment_session.REPORT_DIRECTORY_NAME not in assessment_session.SESSION_SUBDIRECTORIES
    assert not (sessions.new / "report").exists()


def test_the_names_restated_below_the_services_are_the_schemas_and_the_builders():
    assert assessment_session.REPORT_PUBLISHED_STATUS == report.STATUS_PUBLISHED
    record = json.loads(
        (Path(schema.__file__).parent / "schemas" / "report-record.schema.json").read_text("utf-8")
    )
    assert record["properties"]["content_hashes"]["required"] == [
        assessment_session.REPORT_DOCUMENT_NAME,
        assessment_session.REPORT_MARKDOWN_NAME,
    ]
    assert assessment_session.REPORT_ID_PREFIX in record["properties"]["report_id"]["pattern"]


def test_no_service_imports_this_one_and_it_is_declared():
    path = Path(report_service.__file__)
    for sibling in path.parent.glob("*.py"):
        if sibling == path:
            continue
        for node in ast.walk(ast.parse(sibling.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "report_service" not in {alias.name for alias in node.names}, sibling
    assert (
        "tools/assessment/workbench/report_service.py" in _wheel_inventory.EXPECTED_SESSION_MODULES
    )
    assert "tools/assessment/workbench/report_service.py" in _wheel_inventory.REQUIRED_MODULES


@pytest.mark.parametrize(
    "name, planned",
    [
        # `requirements/edit` is only in a coverage gap, and no document of the second plan says
        # which use case claims `edit` and `generate`.
        (
            "requirements-through-code",
            {
                ("uc-req-to-code", "implementation", "generate"),
                ("uc-req-to-code", "requirements", "edit"),
                ("uc-req-to-code", "traceability", "validate"),
                ("uc-req-to-code", "verification", "test"),
            },
        ),
        (
            "incomplete-profile",
            {
                ("uc-incomplete", "architecture", "validate"),
                (None, "architecture", "edit"),
                (None, "architecture", "generate"),
            },
        ),
    ],
)
def test_the_planned_scope_holds_what_the_plan_could_not_test(name, planned):
    plan = _epb_selection.load_yaml(
        _epb_selection.ASSESSMENT_DIR / "fixtures" / "assessment-plan" / f"{name}.yaml"
    )
    scope = report_assembly._planned_scope(plan)
    assert len(scope) == len(planned)
    assert {(e["use_case_id"], e["layer"], e["operation"]) for e in scope} == planned
