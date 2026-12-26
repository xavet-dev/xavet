"""`session compare`, `verdicts` and `report`, and every issue code M3C adds, from the CLI."""

from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

from tools.assessment import catalog_loader, report
from tools.assessment.tests import (
    _epb_candidate,
    _epb_session,
    _session_outcomes,
    _workbench_fixtures,
)
from tools.assessment.tests._cli_session import (
    ACTOR,
    EXPECTED_VERBS,
    MUTATING_VERBS,
    PERFORMER,
    PLACEHOLDER_TRIAL,
    READ_ONLY_VERBS,
    _checkpoint_argv,
    _compare_argv,
    _files,
    _stdout,
    _task17_argv,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_view_service,
    commit,
    comparison_service,
    evidence_service,
    report_assembly,
    report_service,
    session_comparisons,
    session_manifest,
    storage,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result

#: The verbs that read or write by their own flag: `report` publishes with `--publish`, and takes
#: `--actor` and the lock only then.
CONDITIONAL_VERBS = ("report",)


# --------------------------------------------------------------------------
# M3C: `compare`, `verdicts` and `report`
# --------------------------------------------------------------------------


class _Epb(NamedTuple):
    """This test's own copies of one session over the real EPB plan, open and closed. In both, the
    comparable trial's current comparison is of a mutant."""

    open: Path
    closed: Path
    trial: str
    work: Path


@pytest.fixture
def epb(sessions, tmp_path) -> _Epb:
    work = tmp_path / "work"
    work.mkdir()
    return _Epb(
        Path(shutil.copytree(sessions.open, tmp_path / "open")),
        Path(shutil.copytree(sessions.closed, tmp_path / "closed")),
        sessions.trial,
        work,
    )


def _report_argv(root: Path, *rest) -> list:
    return ["session", "report", "-w", str(root), *map(str, rest)]


def _publish_argv(root: Path) -> list:
    return _report_argv(root, "--publish", "--confirm", "--actor", ACTOR)


def _run_json(capsys, argv) -> tuple[int, dict]:
    capsys.readouterr()
    code = cli_main.main([*argv, "--format", "json"])
    return code, json.loads(_stdout(capsys))


def _fresh_trial(root: Path) -> str:
    """A new trial of a comparable test case, which no comparison has been made of."""
    return _epb_session.start_trial(root, _epb_session.normal_test_cases(root)[0]["id"])


def _current_comparison(root: Path, trial: str) -> str:
    layout = session_manifest._load_layout(root)
    return session_comparisons.current_comparisons(layout)[trial]["comparison_id"]


def _spy_on(monkeypatch, module, name: str) -> list:
    calls = []

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return Result.success({"sentinel": True})

    monkeypatch.setattr(module, name, spy)
    return calls


def _spies(monkeypatch) -> dict[str, list]:
    return {
        name: _spy_on(monkeypatch, report_service, name)
        for name in ("render_report", "publish_report", "get_verdicts_view")
    }


def test_every_verb_writes_reads_or_does_either_by_its_own_flag():
    partitions = MUTATING_VERBS + READ_ONLY_VERBS + CONDITIONAL_VERBS
    assert sorted(partitions) == sorted(EXPECTED_VERBS)


def test_the_module_docstring_names_the_three_m3c_verbs():
    from tools.assessment.workbench.cli import session_commands

    for verb in ("compare", "verdicts", "report"):
        assert f"- `{verb}` " in session_commands.__doc__
    assert "Twenty-four verbs" in session_commands.__doc__
    assert "twenty-four flat" in session_commands.register.__doc__


# -- what each hands to the service ----------------------------------------


def test_compare_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    calls = _spy_on(monkeypatch, comparison_service, "run_comparison")
    given = {
        "performed_by": "op-1",
        "recorded_by": "as-1",
        "supersedes": "cmp-" + "0" * 32,
    }
    assert cli_main.main(_compare_argv(tmp_path, **given)) == cli_main.EXIT_SUCCESS
    assert cli_main.main(_compare_argv(tmp_path)) == cli_main.EXIT_SUCCESS

    common = {
        "trial_ref": PLACEHOLDER_TRIAL,
        "candidate": "absent-candidate",
        "validation_record": "absent-validation_record",
        "identity_map": "absent-identity_map",
        "contract": "absent-contract",
        "actor": ACTOR,
    }
    root = (tmp_path.resolve(),)
    assert calls == [
        (root, {**common, **given}),
        (root, {**common, "performed_by": PERFORMER, "recorded_by": None, "supersedes": None}),
    ]


@pytest.mark.parametrize(
    "option",
    ["trial", "candidate", "validation_record", "identity_map", "contract", "performed_by"],
)
def test_a_missing_required_compare_option_is_a_usage_error(tmp_path, monkeypatch, capsys, option):
    calls = _spy_on(monkeypatch, comparison_service, "run_comparison")
    assert cli_main.main(_compare_argv(tmp_path, **{option: None})) == cli_main.EXIT_USAGE
    assert "--" + option.replace("_", "-") in capsys.readouterr().err
    assert calls == []


def test_compare_takes_no_confirmation_and_no_policy(tmp_path):
    for extra in (["--confirm"], ["--policy", "policy.yaml"]):
        assert cli_main.main(_compare_argv(tmp_path) + extra) == cli_main.EXIT_USAGE


@pytest.mark.parametrize(
    "rest, name, arguments",
    [
        ([], "render_report", {"out": None}),
        (["--out", "drafts"], "render_report", {"out": "drafts"}),
        (["--publish", "--actor", "a"], "publish_report", {"actor": "a", "confirmed": False}),
        (
            ["--publish", "--confirm", "--actor", "a"],
            "publish_report",
            {"actor": "a", "confirmed": True},
        ),
    ],
)
def test_report_makes_the_one_call_its_flags_ask_for(tmp_path, monkeypatch, rest, name, arguments):
    calls = _spies(monkeypatch)
    assert cli_main.main(_report_argv(tmp_path, *rest)) == cli_main.EXIT_SUCCESS
    assert calls.pop(name) == [((tmp_path.resolve(),), arguments)]
    assert not any(calls.values())


@pytest.mark.parametrize(
    "rest, named",
    [
        (["--actor", "a"], "--actor is only allowed with --publish"),
        (["--confirm"], "--confirm is only allowed with --publish"),
        (["--actor", "a", "--confirm"], "--actor is only allowed with --publish"),
        (["--actor", "a", "--out", "d"], "--actor is only allowed with --publish"),
        (["--confirm", "--out", "d"], "--confirm is only allowed with --publish"),
        (["--actor", ""], "--actor is only allowed with --publish"),
        (["--publish"], "--publish requires --actor"),
        (["--publish", "--confirm"], "--publish requires --actor"),
        (["--publish", "--out", "d"], "--publish requires --actor"),
        (["--publish", "--confirm", "--out", "d"], "--publish requires --actor"),
        (["--publish", "--actor", "a", "--out", "d"], "--out is not allowed with --publish"),
        (
            ["--publish", "--confirm", "--actor", "a", "--out", "d"],
            "--out is not allowed with --publish",
        ),
    ],
)
def test_report_refuses_every_other_combination_as_a_usage_error(
    tmp_path, monkeypatch, capsys, rest, named
):
    calls = _spies(monkeypatch)
    assert cli_main.main(_report_argv(tmp_path, *rest)) == cli_main.EXIT_USAGE
    captured = capsys.readouterr()
    assert named in captured.err and captured.out == ""
    assert not any(calls.values())


def test_report_takes_the_lock_only_to_publish(epb, monkeypatch):
    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)
    before = _files(epb.closed)
    assert cli_main.main(_report_argv(epb.closed)) == cli_main.EXIT_SUCCESS
    assert cli_main.main(_report_argv(epb.closed, "--out", epb.work)) == cli_main.EXIT_SUCCESS
    assert taken == [] and _files(epb.closed) == before
    assert cli_main.main(_publish_argv(epb.closed)) == cli_main.EXIT_SUCCESS
    assert taken == [str(epb.closed.resolve())]


# -- what each prints ------------------------------------------------------


def test_compare_records_the_comparison_and_prints_the_mapped_findings(epb, capsys):
    trial = _fresh_trial(epb.open)
    export = _epb_session.export(epb.work, _epb_candidate.mutants()[0].document)

    code, payload = _run_json(
        capsys, _compare_argv(epb.open, trial, export, recorded_by=_epb_session.ASSESSOR)
    )

    # An export with a defect is a comparison that succeeded.
    assert (code, payload["issues"]) == (cli_main.EXIT_SUCCESS, [])
    data = payload["data"]
    assert (data["trial_ref"], data["performed_by"]) == (trial, PERFORMER)
    assert data["recorded_by"] == _epb_session.ASSESSOR
    assert data["comparison_id"] == _current_comparison(epb.open, trial)
    (mismatch,) = [
        entry["finding"]
        for entry in data["mapped"]["findings"]
        if entry["kind"] == "field-mismatch"
    ]
    assert mismatch["criterion_refs"] == ["D1.2"]
    event = json.loads(_workbench_fixtures.read_audit_log_lines(epb.open)[-1])
    assert (event["event_type"], event["actor"]) == ("comparison-recorded", ACTOR)

    second = _compare_argv(
        epb.open, trial, _epb_session.export(epb.work), supersedes=data["comparison_id"]
    )
    code, payload = _run_json(capsys, second)
    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["supersedes"] == data["comparison_id"]


def test_verdicts_and_report_json_are_exactly_the_service_results(epb, capsys):
    code, payload = _run_json(capsys, ["session", "verdicts", "-w", str(epb.open)])
    assert code == cli_main.EXIT_SUCCESS
    assert payload == report_service.get_verdicts_view(epb.open).to_json()
    (row,) = [row for row in payload["data"]["criteria"] if row["criterion_id"] == "D1.2"]
    assert row["verdict"] == "Not met"

    code, payload = _run_json(capsys, _report_argv(epb.open))
    assert code == cli_main.EXIT_SUCCESS
    assert payload == report_service.render_report(epb.open).to_json()
    assert payload["data"]["document"]["status"] == "draft"


def test_report_text_is_the_markdown_file_byte_for_byte(epb, capsys):
    out = epb.work / "drafts"
    capsys.readouterr()
    assert cli_main.main(_report_argv(epb.closed, "--out", out)) == cli_main.EXIT_SUCCESS
    printed = capsys.readouterr()
    assert printed.out.encode("utf-8") == (out / "assessment-report.md").read_bytes()
    assert printed.err == ""
    assert json.loads((out / "assessment-report.json").read_bytes())["status"] == "draft"


def test_a_terminal_that_cannot_spell_the_document_does_not_undo_a_publication(epb, monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii", newline="\r\n"))
    assert cli_main.main(_publish_argv(epb.closed)) == cli_main.EXIT_SUCCESS
    held = (epb.closed / "report" / "assessment-report.md").read_bytes()
    assert not held.isascii() and raw.getvalue() == held


def test_a_published_report_is_printed_then_rendered_then_copied(epb, capsys):
    capsys.readouterr()
    assert cli_main.main(_publish_argv(epb.closed)) == cli_main.EXIT_SUCCESS
    published = capsys.readouterr()
    held = epb.closed / "report"
    assert published.out.encode("utf-8") == (held / "assessment-report.md").read_bytes()
    record = json.loads((held / "report-record.json").read_bytes())
    assert record["published_by"] == ACTOR

    out = epb.work / "copy"
    assert cli_main.main(_report_argv(epb.closed, "--out", out)) == cli_main.EXIT_SUCCESS
    assert capsys.readouterr() == published
    for name in ("assessment-report.json", "assessment-report.md"):
        assert (out / name).read_bytes() == (held / name).read_bytes()


def test_a_report_over_damage_prints_the_document_and_its_issues_apart(epb, capsys):
    _damage_comparison(epb.closed, epb.trial)
    expected = report_service.render_report(epb.closed)
    capsys.readouterr()
    assert cli_main.main(_report_argv(epb.closed)) == cli_main.EXIT_ISSUE
    printed = capsys.readouterr()
    assert printed.out == expected.data["markdown"]
    lines = printed.err.splitlines()
    assert len(lines) == len(expected.issues) > 0
    assert any(line.startswith("  issue [content-hash-mismatch] ") for line in lines)


def test_a_publication_whose_commit_failed_is_not_silent_in_text(epb, capsys, monkeypatch):
    def fail(*args, **kwargs):
        raise storage.WorkbenchError(code="workspace-manifest-unwritable", message="full")

    monkeypatch.setattr(storage, "atomic_replace_manifest", fail)
    capsys.readouterr()
    assert cli_main.main(_publish_argv(epb.closed)) == cli_main.EXIT_ISSUE
    printed = capsys.readouterr()
    assert printed.out.startswith("# ")
    assert "issue [workspace-manifest-unwritable]" in printed.err


def test_a_refused_report_prints_the_ordinary_summary(epb, capsys):
    capsys.readouterr()
    assert cli_main.main(_publish_argv(epb.open)) == cli_main.EXIT_ISSUE
    printed = capsys.readouterr()
    assert printed.out.startswith("failed\n  issue [report-session-not-closed] ")
    assert printed.err == ""


def test_publishing_unconfirmed_is_the_services_refusal_and_writes_nothing(epb, capsys):
    before = _files(epb.closed)
    argv = _report_argv(epb.closed, "--publish", "--actor", ACTOR)
    code, payload = _run_json(capsys, argv)
    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["confirmation-required"]
    assert _files(epb.closed) == before


# --------------------------------------------------------------------------
# Every issue code M3C adds, from a command line, writing nothing
#
# One staging function per code, returning the command lines that must all be refused with it. What
# is staged is what an assessor or an assessed party can bring about; the stagings that take a
# `monkeypatch` stand for another release of this package, or for a defect in it.
# --------------------------------------------------------------------------


def _validate_argv(root: Path) -> list:
    return ["session", "validate", "-w", str(root)]


def _close_argv(root: Path) -> list:
    return _task17_argv("close", root)


def _comparison_object(root: Path, trial: str) -> str:
    return assessment_session.comparison_object_name(_current_comparison(root, trial))


def _damage_comparison(root: Path, trial: str) -> None:
    name = _comparison_object(root, trial)
    (root / session_manifest._load_layout(root).objects[name]).write_bytes(b"{}")


def _retracked_comparison(epb: _Epb, **changes) -> None:
    """The closed session's current comparison, edited and filed under its own new address."""
    name = _comparison_object(epb.closed, epb.trial)
    record = {**_workbench_fixtures.read_session_object(epb.closed, name), **changes}
    path = storage.write_content_addressed_object(epb.closed / "comparisons", name, record)
    manifest = _workbench_fixtures.read_session_manifest(epb.closed)
    manifest["objects"][name] = f"comparisons/{path.name}"
    _workbench_fixtures.write_session_manifest(epb.closed, manifest)


def _published(epb: _Epb) -> Path:
    assert cli_main.main(_publish_argv(epb.closed)) == cli_main.EXIT_SUCCESS
    return epb.closed / "report"


def _comparison_trial_unknown(epb, monkeypatch):
    return [_compare_argv(epb.open, PLACEHOLDER_TRIAL, _epb_session.export(epb.work))]


def _comparison_not_planned(epb, monkeypatch):
    root = _epb_session.republish(
        epb.work, epb.open, edit_case=lambda case: case.update(deterministic_checks=["another"])
    )
    return [_compare_argv(root, _fresh_trial(root), _epb_session.export(epb.work))]


def _comparison_not_supported(epb, monkeypatch):
    plan = _epb_session.bound_artifact(epb.open, "assessment_plan")
    case = next(case for case in plan["test_cases"] if case["input_class"] == "mutation")
    trial = _epb_session.start_trial(epb.open, case["id"])
    return [_compare_argv(epb.open, trial, _epb_session.export(epb.work))]


def _comparison_contract_drift(epb, monkeypatch):
    source = _epb_candidate.CONTRACT_PATH
    contract = Path(shutil.copytree(source.parent, epb.work / source.parent.name)) / source.name
    manifest = contract.parent / "fact-manifest.yaml"
    manifest.write_bytes(manifest.read_bytes() + b"# edited\n")
    trial, export = _fresh_trial(epb.open), _epb_session.export(epb.work)
    return [_compare_argv(epb.open, trial, export, contract=contract)]


def _comparison_input_unreadable(epb, monkeypatch):
    trial, export = _fresh_trial(epb.open), _epb_session.export(epb.work)
    return [
        _compare_argv(epb.open, trial, export, **{name: epb.work / "absent"})
        for name in ("candidate", "validation_record", "identity_map")
    ]


def _comparison_unverified_candidate(epb, monkeypatch):
    export = _epb_session.export(epb.work)
    export.candidate.write_bytes(_epb_candidate.mutants()[0].document)
    return [_compare_argv(epb.open, _fresh_trial(epb.open), export)]


def _comparison_refused(epb, monkeypatch):
    export = _epb_session.export(epb.work)
    export.identity_map.write_text("{}\n", encoding="utf-8")
    return [_compare_argv(epb.open, _fresh_trial(epb.open), export)]


def _comparison_already_recorded(epb, monkeypatch):
    return [_compare_argv(epb.open, epb.trial, _epb_session.export(epb.work))]


def _comparison_unknown(epb, monkeypatch):
    export, absent = _epb_session.export(epb.work), "cmp-" + "0" * 32
    return [_compare_argv(epb.open, epb.trial, export, supersedes=absent)]


def _checkpoint_contradicts_comparison(epb, monkeypatch):
    """The `Pass` cites the comparison's own result, so nothing but the rule refuses it."""
    trial = _fresh_trial(epb.open)
    mutant = _epb_candidate.mutants()[0].document
    compared = _epb_session.compare(epb.work, epb.open, trial, mutant)
    cited = (compared["evidence_refs"]["result"],)
    return [
        _checkpoint_argv(
            epb.open, trial_id=trial, control_point=0, status="Pass", evidence_ids=cited
        )
    ]


def _checkpoint_contradicted(epb, monkeypatch):
    case = _epb_session.normal_test_cases(epb.open)[0]
    trial = _session_outcomes._answered_trial(epb.open, case)
    mutant = _epb_candidate.mutants()[0].document
    _session_outcomes._passed(epb.open, epb.work, trial, mutant)
    export = _epb_session.export(epb.work, mutant)
    assert cli_main.main(_compare_argv(epb.open, trial, export)) == cli_main.EXIT_SUCCESS
    return [_close_argv(epb.open), _validate_argv(epb.open)]


def _comparison_missing(epb, monkeypatch):
    _session_outcomes._answered_trial(epb.open, _epb_session.normal_test_cases(epb.open)[0])
    return [_close_argv(epb.open)]


def _report_session_not_closed(epb, monkeypatch):
    return [_publish_argv(epb.open)]


def _report_already_published(epb, monkeypatch):
    _published(epb)
    return [_publish_argv(epb.closed)]


def _report_publish_conflict(epb, monkeypatch):
    (epb.closed / "report").mkdir()
    return [_publish_argv(epb.closed), _validate_argv(epb.closed)]


def _report_invalid(epb, monkeypatch):
    (_published(epb) / "assessment-report.md").write_text("# Met\n", encoding="utf-8")
    return [_report_argv(epb.closed), _validate_argv(epb.closed)]


def _report_invalid_as_built(epb, monkeypatch):
    real = report.build
    monkeypatch.setattr(
        report, "build", lambda *args, **kwargs: {**real(*args, **kwargs), "free_form": True}
    )
    return [
        _report_argv(epb.closed, "--out", epb.closed.parent / "out"),
        ["session", "verdicts", "-w", str(epb.closed)],
        _publish_argv(epb.closed),
    ]


def _report_record_invalid(epb, monkeypatch):
    (_published(epb) / "report-record.json").write_text("{}", encoding="utf-8")
    return [_report_argv(epb.closed), _validate_argv(epb.closed)]


def _comparison_record_invalid(epb, monkeypatch):
    _retracked_comparison(epb, performed_by="")
    return [_validate_argv(epb.closed), _report_argv(epb.closed), _publish_argv(epb.closed)]


def _comparison_session_mismatch(epb, monkeypatch):
    _retracked_comparison(epb, session_id="ses-" + "0" * 32)
    return [_validate_argv(epb.closed), _report_argv(epb.closed), _publish_argv(epb.closed)]


def _untracked_object(epb, monkeypatch):
    (epb.closed / "comparisons" / "note.json").write_text("{}", encoding="utf-8")
    return [
        _validate_argv(epb.closed),
        _publish_argv(epb.closed),
        ["session", "repair", "-w", str(epb.closed), "--confirm", "--actor", ACTOR],
    ]


def _report_output_refused(epb, monkeypatch):
    return [_report_argv(epb.closed, "--out", epb.closed / "evidence")]


def _applicability_matrix_drift(epb, monkeypatch):
    matrix = catalog_loader.load_applicability_matrix()
    matrix["criterion_applicability"] = matrix["criterion_applicability"][:-1]
    monkeypatch.setattr(catalog_loader, "load_applicability_matrix", lambda: matrix)
    return [
        _report_argv(epb.closed),
        ["session", "verdicts", "-w", str(epb.closed)],
        _publish_argv(epb.closed),
    ]


def _basis_unresolved(epb, monkeypatch):
    """An injected cause: an index that drops the result intake D1.2 rests on, without a refusal. An
    intake nobody can read makes its comparison unreadable, so no verdict rests on it."""
    layout = session_manifest._load_layout(epb.closed)
    compared = session_comparisons.current_comparisons(layout)[epb.trial]
    real = evidence_service.evidence_summaries

    def dropped(*args, **kwargs):
        summaries, failures = real(*args, **kwargs)
        lost = compared["evidence_refs"]["result"]
        return [item for item in summaries if item["intake_id"] != lost], failures

    monkeypatch.setattr(evidence_service, "evidence_summaries", dropped)
    return [_report_argv(epb.closed), _publish_argv(epb.closed)]


#: Every issue code M3C added: the plan's table, then the ones its Tasks 5-12 found they needed.
_STAGED = {
    "comparison-trial-unknown": _comparison_trial_unknown,
    "comparison-not-planned": _comparison_not_planned,
    "comparison-not-supported": _comparison_not_supported,
    "comparison-contract-drift": _comparison_contract_drift,
    "comparison-input-unreadable": _comparison_input_unreadable,
    "comparison-unverified-candidate": _comparison_unverified_candidate,
    "comparison-refused": _comparison_refused,
    "comparison-already-recorded": _comparison_already_recorded,
    "comparison-unknown": _comparison_unknown,
    "checkpoint-contradicts-comparison": _checkpoint_contradicts_comparison,
    "checkpoint-contradicted": _checkpoint_contradicted,
    "comparison-missing": _comparison_missing,
    "report-session-not-closed": _report_session_not_closed,
    "report-already-published": _report_already_published,
    "report-publish-conflict": _report_publish_conflict,
    "report-invalid": _report_invalid,
    "comparison-record-invalid": _comparison_record_invalid,
    "report-record-invalid": _report_record_invalid,
    "comparison-session-mismatch": _comparison_session_mismatch,
    "untracked-object": _untracked_object,
    "report-output-refused": _report_output_refused,
    "applicability-matrix-drift": _applicability_matrix_drift,
    "basis-unresolved": _basis_unresolved,
}


@pytest.mark.parametrize(
    "code, stage", [*_STAGED.items(), ("report-invalid", _report_invalid_as_built)]
)
def test_an_m3c_issue_code_is_reached_from_the_command_line(epb, capsys, monkeypatch, code, stage):
    lines = stage(epb, monkeypatch)
    assert lines
    before = _files(epb.open.parent)
    for argv in lines:
        exit_code, payload = _run_json(capsys, argv)
        assert exit_code == cli_main.EXIT_ISSUE, argv
        assert code in [issue["code"] for issue in payload["issues"]], (argv, payload["issues"])
        assert _files(epb.open.parent) == before, argv


def test_show_names_both_outstanding_comparison_checks(epb, capsys):
    """`session show` carries the two codes in `close_readiness`, where nothing is refused."""
    _checkpoint_contradicted(epb, None)
    _session_outcomes._answered_trial(epb.open, _epb_session.normal_test_cases(epb.open)[0])
    code, payload = _run_json(capsys, ["session", "show", "-w", str(epb.open)])
    assert code == cli_main.EXIT_SUCCESS
    outstanding = {
        check["name"]: [issue["code"] for issue in check["issues"]]
        for check in payload["data"]["close_readiness"]["checks"]
        if check["holds"] is False
    }
    assert outstanding["outcomes-supportable"] == ["checkpoint-contradicted"]
    assert outstanding["comparisons-recorded"] == ["comparison-missing"]


def test_a_session_changed_under_a_read_is_refused_by_all_three_reads(epb, capsys, monkeypatch):
    """Apart from the table above, because here the session does change: another process commits."""
    real = report_assembly._stored_bytes_issues

    def meanwhile(layout, *rest):
        with (layout.root / "session.yaml").open("a", encoding="utf-8") as handle:
            handle.write("# touched\n")
        return real(layout, *rest)

    monkeypatch.setattr(report_assembly, "_stored_bytes_issues", meanwhile)
    for argv in (
        ["session", "verdicts", "-w", str(epb.closed)],
        _report_argv(epb.closed),
        _publish_argv(epb.closed),
    ):
        code, payload = _run_json(capsys, argv)
        assert code == cli_main.EXIT_ISSUE
        assert [issue["code"] for issue in payload["issues"]] == ["session-changed"]
    assert not (epb.closed / "report").exists()


def test_a_record_lost_between_two_reads_is_stated_and_never_published(epb, capsys, monkeypatch):
    """`record-unreadable` is the report's answer to a `null` nobody explained. The services explain
    every one they make, so it takes a view that drops a record without saying so."""
    real = checkpoint_view_service.get_checkpoint_view

    def forgetful(*args, **kwargs):
        view = real(*args, **kwargs)
        view.data["checkpoints"].pop()
        return view

    monkeypatch.setattr(checkpoint_view_service, "get_checkpoint_view", forgetful)
    for argv in (_report_argv(epb.closed), _publish_argv(epb.closed)):
        code, payload = _run_json(capsys, argv)
        assert code == cli_main.EXIT_ISSUE
        assert "record-unreadable" in [issue["code"] for issue in payload["issues"]]
    assert not (epb.closed / "report").exists()


def test_an_interrupted_publication_is_finished_by_session_repair(epb, capsys, monkeypatch):
    def killed(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(commit, "commit_workspace_change", killed)
        with pytest.raises(KeyboardInterrupt):
            cli_main.main(_publish_argv(epb.closed))

    code, payload = _run_json(capsys, _validate_argv(epb.closed))
    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["report-publish-conflict"]
    assert payload["data"]["repairs_available"] == ["uncommitted-report"]

    repair = ["session", "repair", "-w", str(epb.closed), "--confirm", "--actor", "repairer"]
    code, payload = _run_json(capsys, repair)
    assert (code, payload["data"]["repairs"]) == (cli_main.EXIT_SUCCESS, ["uncommitted-report"])
    code, payload = _run_json(capsys, _report_argv(epb.closed))
    assert (code, payload["data"]["status"]) == (cli_main.EXIT_SUCCESS, "published")
