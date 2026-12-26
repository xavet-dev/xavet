"""`session validate` and `session repair --confirm` over `comparisons/` and `report/`.

M3C Task 12 added `comparisons/` and `report/`, and the second repair: a `report/` renamed into place
and never committed is adopted under the operation its record carries, and only when it is, byte for
byte, what this session's own publication would have written.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_diagnostics import _codes_at
from tools.assessment.tests._session_records import ACTOR, _session, _track
from tools.assessment.tests._workbench_fixtures import _events
from tools.assessment.workbench import (
    assessment_session,
    commit,
    report_service,
    session_diagnostics,
    session_manifest,
    session_repair_service,
    session_view_service,
    storage,
)

# --------------------------------------------------------------------------
# M3C Task 12: `comparisons/` and `report/`
# --------------------------------------------------------------------------

REPORT_JSON = assessment_session.REPORT_DOCUMENT_NAME
REPORT_MARKDOWN = assessment_session.REPORT_MARKDOWN_NAME
REPORT_RECORD = assessment_session.REPORT_RECORD_NAME


class _Interrupted(RuntimeError):
    """The process that published, killed between its rename and its commit."""


def _kill(*args, **kwargs):
    raise _Interrupted


@pytest.fixture(scope="module")
def _published_roots(sessions, tmp_path_factory):
    """One session whose publication was committed and one whose was not, each made once."""
    parent = tmp_path_factory.mktemp("published")
    roots = {}
    for name in ("committed", "uncommitted"):
        roots[name] = Path(shutil.copytree(sessions.closed, parent / name))
    result = report_service.publish_report(roots["committed"], actor=ACTOR, confirmed=True)
    assert result.ok, result.to_json()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(commit, "commit_workspace_change", _kill)
        with pytest.raises(_Interrupted):
            report_service.publish_report(roots["uncommitted"], actor=ACTOR, confirmed=True)
    return roots


@pytest.fixture
def published(_published_roots, tmp_path) -> Path:
    return Path(shutil.copytree(_published_roots["committed"], tmp_path / "published"))


@pytest.fixture
def orphaned(_published_roots, tmp_path) -> Path:
    """A closed session with a `report/` its manifest does not track."""
    return Path(shutil.copytree(_published_roots["uncommitted"], tmp_path / "orphaned"))


def _codes(result) -> list[str]:
    return [issue.code for issue in result.issues]


def _tree(root: Path) -> dict:
    """Every path under `root`, with a link's target and a file's bytes."""
    return {
        str(path.relative_to(root)): (
            os.readlink(path)
            if path.is_symlink()
            else path.read_bytes()
            if path.is_file()
            else None
        )
        for path in sorted(root.rglob("*"))
    }


def _repair(root: Path, **overrides):
    return session_repair_service.repair_session(
        root, **{"actor": "assessor-repairer", "confirmed": True, **overrides}
    )


def _refused_as(root: Path, *codes: str) -> None:
    """Both verbs give exactly these diagnoses, no repair is offered and not a byte moves."""
    before = _tree(root)
    diagnosis = session_view_service.validate_session(root)
    assert _codes(diagnosis) == list(codes), diagnosis.to_json()
    assert diagnosis.data["repairs_available"] == []
    repair = _repair(root)
    assert not repair.ok and repair.data["repairs"] == []
    assert set(_codes(repair)) <= set(codes)
    assert _tree(root) == before


def _comparison(root: Path, *, superseded: bool) -> tuple[str, dict]:
    layout = session_manifest._load_layout(root)
    for name in session_manifest.comparison_objects(layout):
        record = _workbench_fixtures.read_session_object(root, name)
        if superseded != ("supersedes" in record):
            return name, record
    raise AssertionError("the fixture holds a superseded comparison and a current one")


def test_a_session_that_compared_and_published_is_clean(closed, published):
    for root in (closed, published):
        before = _tree(root)
        result = session_view_service.validate_session(root)
        assert result.ok, result.to_json()
        assert _repair(root).data["repairs"] == []
        assert _tree(root) == before


@pytest.mark.parametrize("superseded", [True, False])
def test_validate_diagnoses_a_damaged_comparison(closed, superseded):
    # The superseded one above all: no `Pass` depends on it, so no other read would ask.
    name, record = _comparison(closed, superseded=superseded)
    path = closed / session_manifest._load_layout(closed).objects[name]
    payload = path.read_bytes()

    path.write_bytes(b"{}")
    assert "content-hash-mismatch" in _codes(session_view_service.validate_session(closed))
    path.unlink()
    found = session_view_service.validate_session(closed)
    assert _codes_at(found, f"objects.{name}") == ["missing-tracked-object"]
    assert _codes_at(found, path.name) == []
    path.write_bytes(payload)

    for changes, code in (
        ({"performed_by": ""}, "comparison-record-invalid"),
        ({"session_id": "ses-" + "0" * 32}, "comparison-session-mismatch"),
    ):
        _track(closed, "comparisons", name, {**record, **changes})
        found = session_view_service.validate_session(closed)
        assert _codes_at(found, f"objects.{name}") == [code], found.to_json()


def test_validate_diagnoses_two_current_comparisons_of_one_trial(closed):
    name, record = _comparison(closed, superseded=False)
    record.pop("supersedes")
    _track(closed, "comparisons", name, record)
    assert "comparison-record-invalid" in _codes(session_view_service.validate_session(closed))


def test_validate_diagnoses_what_a_comparison_cites_and_the_session_does_not_hold(
    closed,
):
    name, record = _comparison(closed, superseded=True)
    where = f"comparisons.{record['comparison_id']}"
    refs = {**record["evidence_refs"], "result": "evi-" + "0" * 32}
    _track(closed, "comparisons", name, {**record, "evidence_refs": refs})
    found = session_view_service.validate_session(closed)
    assert _codes_at(found, f"{where}.evidence_refs") == ["evidence-unknown"]

    absent = {"trial_ref": "trl-" + "0" * 32}
    for superseded in (True, False):
        slot, entry = _comparison(closed, superseded=superseded)
        _track(closed, "comparisons", slot, {**entry, **absent})
    found = session_view_service.validate_session(closed)
    assert _codes_at(found, f"{where}.trial_ref") == ["trial-unknown"]


def test_a_comparison_the_manifest_lost_is_reported_and_blocks_the_publication(
    closed,
):
    # The finding is still on disk and in no answer. Nothing adopts it, because its record carries no
    # operation; nothing deletes it, because it may be what somebody wanted gone.
    name, _ = _comparison(closed, superseded=False)
    manifest = _workbench_fixtures.read_session_manifest(closed)
    location = manifest["objects"].pop(name)
    _workbench_fixtures.write_session_manifest(closed, manifest)

    found = session_view_service.validate_session(closed)
    assert _codes_at(found, location) == ["untracked-object"]
    # And the log still names it, so the comparison it superseded does not become current again.
    assert _codes_at(found, f"objects.{name}") == ["comparison-record-invalid"]
    assert found.data["repairs_available"] == []
    before = _tree(closed)
    assert "untracked-object" in _codes(_repair(closed))
    publication = report_service.publish_report(closed, actor=ACTOR, confirmed=True)
    assert "comparison-record-invalid" in _codes(publication)
    assert _tree(closed) == before


def test_a_directory_that_cannot_be_listed_is_an_issue(tmp_path):
    root = _session(tmp_path)
    (root / "comparisons").rmdir()
    assert session_view_service.validate_session(root).ok
    (root / "comparisons").write_text("", encoding="utf-8")
    assert _codes(session_view_service.validate_session(root)) == ["object-unreadable"]


def test_a_directory_outside_the_session_is_not_listed(tmp_path):
    root = _session(tmp_path)
    private = tmp_path / "private"
    private.mkdir()
    (private / "salary.pdf").write_text("", encoding="utf-8")
    (root / "comparisons").rmdir()
    (root / "comparisons").symlink_to(private)

    result = session_view_service.validate_session(root)

    assert _codes(result) == ["workspace-path-escape"]
    assert "salary" not in json.dumps(result.to_json())


@pytest.mark.parametrize(
    "tamper, codes",
    [
        (lambda r: (r / REPORT_JSON).write_text("{}"), ["report-invalid"]),
        (lambda r: (r / REPORT_MARKDOWN).write_text("# Met"), ["report-invalid"]),
        (lambda r: (r / REPORT_MARKDOWN).unlink(), ["report-invalid"]),
        (lambda r: (r / REPORT_RECORD).write_text("{}"), ["report-record-invalid"]),
        (lambda r: (r / REPORT_RECORD).unlink(), ["missing-tracked-object"]),
        (lambda r: shutil.rmtree(r), ["missing-tracked-object"]),
        (lambda r: (r / "note.txt").write_text("x"), ["untracked-object"]),
    ],
)  # fmt: skip
def test_validate_diagnoses_a_changed_published_report(published, tamper, codes):
    tamper(published / "report")
    _refused_as(published, *codes)


def test_a_report_record_tracked_elsewhere_is_not_the_publication(published):
    manifest = _workbench_fixtures.read_session_manifest(published)
    manifest["objects"]["report_record"] = f"report/{REPORT_JSON}"
    _workbench_fixtures.write_session_manifest(published, manifest)
    _refused_as(published, "report-record-invalid")


def test_an_interrupted_publication_is_adopted_under_its_own_operation(orphaned):
    files = _tree(orphaned / "report")
    operation = json.loads(files[REPORT_RECORD])["operation"]
    log = _events(orphaned)

    diagnosis = session_view_service.validate_session(orphaned)
    assert _codes(diagnosis) == ["report-publish-conflict"]
    assert diagnosis.data["repairs_available"] == ["uncommitted-report"]

    before = _tree(orphaned)
    for confirmed in (False, None, "yes", 1):
        refused = _repair(orphaned, confirmed=confirmed)
        assert _codes(refused) == ["confirmation-required"]
        assert refused.data["repairs"] == ["uncommitted-report"]
    assert _codes(_repair(orphaned, actor="")) == ["operation-invalid"]
    assert _tree(orphaned) == before

    repaired = _repair(orphaned)

    assert repaired.ok, repaired.to_json()
    assert repaired.data["repairs"] == ["uncommitted-report"]
    assert repaired.data["recovered_operation_ids"] == [operation["operation_id"]]
    assert repaired.data["session"]["objects"]["report_record"] == f"report/{REPORT_RECORD}"
    assert repaired.data["session"]["status"] == "closed"
    assert _tree(orphaned / "report") == files
    *earlier, adopted, concluding = _events(orphaned)
    assert earlier == log
    assert adopted == {
        "event_id": operation["operation_id"],
        "event_type": "report-published",
        "actor": ACTOR,
        "occurred_at": operation["occurred_at"],
        "detail": operation["detail"],
    }
    assert (concluding["event_type"], concluding["actor"]) == (
        "session-repaired",
        "assessor-repairer",
    )
    assert session_view_service.validate_session(orphaned).ok
    assert report_service.render_report(orphaned).data["status"] == "published"
    again = report_service.publish_report(orphaned, actor=ACTOR, confirmed=True)
    assert _codes(again) == ["report-already-published"]
    assert _repair(orphaned).data["repairs"] == []


def test_one_validate_diagnoses_the_records_once(published, orphaned, monkeypatch):
    real, calls = session_diagnostics._diagnose_records, []
    monkeypatch.setattr(
        session_diagnostics, "_diagnose_records", lambda *args: calls.append(args[0]) or real(*args)
    )
    for root in (published, orphaned):
        session_view_service.validate_session(root)
    assert calls == [published, orphaned]


def test_an_adoption_that_was_itself_interrupted_is_finished_once(orphaned, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(commit, "commit_workspace_change", _kill)
        with pytest.raises(_Interrupted):
            _repair(orphaned)
    assert _events(orphaned)[-1]["event_type"] == "report-published"

    repaired = _repair(orphaned)

    assert repaired.ok, repaired.to_json()
    assert repaired.data["recovered_operation_ids"] == []
    assert [event["event_type"] for event in _events(orphaned)].count("report-published") == 1
    assert session_view_service.validate_session(orphaned).ok


def test_one_repair_catches_up_the_log_and_adopts_the_report(orphaned):
    # Separately they would not both succeed: the first commit changes the manifest the report's
    # basis names.
    log = orphaned / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")
    assert session_view_service.validate_session(orphaned).data["repairs_available"] == [
        "missing-audit-entry",
        "uncommitted-report",
    ]

    repaired = _repair(orphaned)

    assert repaired.ok, repaired.to_json()
    assert [event["event_type"] for event in _events(orphaned)[-3:]] == [
        "session-closed",
        "report-published",
        "session-repaired",
    ]


def _replant(root: Path, *, document=None, markdown=None, record=None) -> None:
    """Rewrite the bundle and then everything that states it, so that it agrees with itself."""
    directory = root / "report"
    tree = json.loads((directory / REPORT_JSON).read_bytes())
    entry = json.loads((directory / REPORT_RECORD).read_bytes())
    if document is not None:
        document(tree)
        (directory / REPORT_JSON).write_bytes(canonical_json_bytes(tree))
    if markdown is not None:
        path = directory / REPORT_MARKDOWN
        path.write_text(markdown(path.read_text(encoding="utf-8")), encoding="utf-8")
    entry["basis"] = tree["basis"]
    entry["content_hashes"] = {
        name: storage.file_content_hash(directory / name) for name in (REPORT_JSON, REPORT_MARKDOWN)
    }
    entry["operation"]["detail"].update(
        content_hashes=copy.deepcopy(entry["content_hashes"]),
        session_manifest=tree["basis"]["session_manifest"],
    )
    if record is not None:
        record(entry)
    (directory / REPORT_RECORD).write_bytes(canonical_json_bytes(entry))


def _pass_everything(tree: dict) -> None:
    for row in tree["criteria"]:
        if row["verdict"] == "Not met":
            row["verdict"] = "Met"
            row["evidence_strength"] = "Demonstrated"


def _operation(**fields):
    return lambda entry: entry["operation"].update(fields)


def _published_at(instant: str):
    def edit(entry: dict) -> None:
        entry["published_at"] = entry["operation"]["occurred_at"] = instant

    return edit


def _by(actor: str):
    def edit(entry: dict) -> None:
        entry["published_by"] = entry["operation"]["actor"] = actor

    return edit


@pytest.mark.parametrize(
    "edits, code",
    [
        ({"document": _pass_everything}, "report-invalid"),
        ({"document": lambda t: t["limitations"].pop()}, "report-invalid"),
        ({"document": lambda t: t["basis"].update(session_manifest="sha256:" + "0" * 64)},
         "report-invalid"),
        ({"markdown": lambda text: text.replace("Not met", "Met")}, "report-invalid"),
        ({"record": lambda e: e.update(session_id="ses-x")}, "report-record-invalid"),
        ({"record": _operation(operation_type="session-closed")}, "report-record-invalid"),
        ({"record": _operation(operation_id="op-1")}, "report-record-invalid"),
        ({"record": _operation(actor="somebody-else")}, "report-record-invalid"),
        ({"record": lambda e: e["operation"]["detail"].update(note="approved")},
         "report-record-invalid"),
        ({"record": lambda e: e["operation"]["detail"].pop("session_manifest")},
         "report-record-invalid"),
        ({"record": _by("a\u2028b")}, "report-record-invalid"),
        ({"record": _published_at("2020-01-01T00:00:00.000000Z")}, "report-record-invalid"),
        ({"record": _published_at("2999-01-01T00:00:00+00:00")}, "report-record-invalid"),
    ],
)  # fmt: skip
def test_a_planted_report_that_agrees_with_itself_is_not_adopted(orphaned, edits, code):
    _replant(orphaned, **edits)
    _refused_as(orphaned, "report-publish-conflict", code)


@pytest.mark.parametrize("route", ["published", "repaired", "adopted"])
@pytest.mark.parametrize("edit", [_pass_everything, None], ids=["document", "markdown"])
def test_a_published_report_rewritten_to_agree_with_itself_is_refused(
    published, orphaned, route, edit
):
    """The three files agree and neither the manifest nor the log was touched. After a repair the
    last operation is not the publication any more, and only the log still holds it."""
    root = published
    if route == "adopted":
        root = orphaned
        assert _repair(root).data["repairs"] == ["uncommitted-report"]
    elif route == "repaired":
        log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
        lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
        log.write_text("".join(lines[:-1]), encoding="utf-8")
        assert _repair(root).data["repairs"] == ["missing-audit-entry"]
    last = session_manifest._load_layout(root).last_operation["operation_type"]
    assert last == ("report-published" if route == "published" else "session-repaired")
    assert report_service.render_report(root).data["status"] == "published"

    if edit is None:
        _replant(root, markdown=lambda text: text.replace("Not met", "Met"))
    else:
        _replant(root, document=edit)

    _refused_as(root, "report-record-invalid")
    result = report_service.render_report(root)
    assert _codes(result) == ["report-record-invalid"] and result.data is None


def test_a_tracked_report_no_operation_published_is_refused(orphaned):
    """Tracked by a hand edit of the manifest alone."""
    manifest = _workbench_fixtures.read_session_manifest(orphaned)
    manifest["objects"]["report_record"] = f"report/{REPORT_RECORD}"
    _workbench_fixtures.write_session_manifest(orphaned, manifest)
    _refused_as(orphaned, "report-record-invalid")


def test_the_replanting_itself_is_not_what_is_refused(orphaned):
    # Non-vacuity for the cases above.
    before = _tree(orphaned)
    _replant(orphaned)
    assert _tree(orphaned) == before
    assert _repair(orphaned).ok


def test_a_planted_record_cannot_borrow_an_operation_the_session_already_has(orphaned):
    # Its append would be skipped as already made, or the session's own last operation recorded
    # twice: the id of a logged operation, and of the one operation the log has lost.
    last = session_manifest._load_layout(orphaned).last_operation["operation_id"]
    for operation_id in (_events(orphaned)[0]["event_id"], last):
        _replant(orphaned, record=_operation(operation_id=operation_id))
        _refused_as(orphaned, "report-publish-conflict", "report-record-invalid")

    log = orphaned / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")
    diagnosis = session_view_service.validate_session(orphaned)
    assert diagnosis.data["repairs_available"] == ["missing-audit-entry"]
    assert "report-record-invalid" in _codes(diagnosis)


def test_a_session_whose_log_holds_another_publication_adopts_none(published, orphaned):
    # Two copies of one session. The manifest was rolled back to before the publication the log
    # records, and a different report put in place.
    log = _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    shutil.copyfile(published / log, orphaned / log)
    _refused_as(orphaned, "report-publish-conflict", "report-record-invalid")


@pytest.mark.parametrize("shape", ["empty", "file", "dangling", "linked", "extra", "spaced"])
def test_a_report_path_holding_no_bundle_of_ours_is_left_alone(orphaned, shape):
    report = orphaned / "report"
    code = "report-record-invalid"
    if shape == "extra":
        (report / "approval.txt").write_text("approved", encoding="utf-8")
        code = "report-invalid"
    elif shape == "spaced":
        # The same record in other bytes.
        record = json.loads((report / REPORT_RECORD).read_bytes())
        (report / REPORT_RECORD).write_text(json.dumps(record, indent=3), encoding="utf-8")
    else:
        elsewhere = orphaned.parent / "elsewhere"
        report.rename(elsewhere)
        if shape == "empty":
            report.mkdir()
        elif shape == "file":
            report.write_text("x", encoding="utf-8")
        elif shape == "linked":
            report.symlink_to(elsewhere)
        else:
            report.symlink_to(orphaned.parent / "nowhere")
    _refused_as(orphaned, "report-publish-conflict", code)


def test_an_open_session_adopts_no_report(sessions, orphaned, tmp_path):
    root = Path(shutil.copytree(sessions.open, tmp_path / "open"))
    shutil.copytree(orphaned / "report", root / "report")
    _refused_as(root, "report-publish-conflict", "report-session-not-closed")


def test_records_changed_since_the_publication_are_not_signed_off_by_it(orphaned):
    with (orphaned / "session.yaml").open("a", encoding="utf-8") as handle:
        handle.write("# touched\n")
    _refused_as(orphaned, "report-publish-conflict", "report-invalid")


def test_a_damaged_session_adopts_no_report(orphaned):
    layout = session_manifest._load_layout(orphaned)
    # Declared bytes, which only the report's own reads ask about.
    baseline = orphaned / layout.objects["configuration_baseline_bytes"]
    payload = baseline.read_bytes()
    baseline.write_bytes(payload + b" ")
    _refused_as(orphaned, "report-publish-conflict", "content-hash-mismatch")
    baseline.write_bytes(payload)

    # A trial, which every read asks about: the conflict says what stands in the way.
    trial = next(name for name in layout.objects if assessment_session._is_trial_object_name(name))
    (orphaned / layout.objects[trial]).write_bytes(b"{}")
    diagnosis = session_view_service.validate_session(orphaned)
    assert diagnosis.data["repairs_available"] == []
    (conflict,) = [i for i in diagnosis.issues if i.code == "report-publish-conflict"]
    assert "content-hash-mismatch" in conflict.message
    before = _tree(orphaned)
    assert _codes(_repair(orphaned)) == ["report-publish-conflict"]
    assert _tree(orphaned) == before


def test_a_log_that_cannot_be_trusted_adopts_no_report(orphaned):
    log = orphaned / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    log.write_text(log.read_text(encoding="utf-8") + "{not an event\n", encoding="utf-8")
    diagnosis = session_view_service.validate_session(orphaned)
    assert _codes(diagnosis) == ["audit-log-corrupt", "report-publish-conflict"]
    assert diagnosis.data["repairs_available"] == []
    assert _codes(_repair(orphaned)) == ["audit-log-corrupt"]


def test_a_staging_directory_a_killed_publication_left_is_inert(closed, orphaned):
    """As a workspace treats its `.frozen-staging-*`: no diagnosis, not removed, in the way of neither
    the publication nor the adoption. Even a complete bundle in it is never adopted from there."""
    bundle = _tree(orphaned / "report")
    for root in (closed, orphaned):
        shutil.copytree(orphaned / "report", root / ".report-staging-abc")
    assert session_view_service.validate_session(closed).ok
    assert _repair(closed).data["repairs"] == []
    assert report_service.publish_report(closed, actor=ACTOR, confirmed=True).ok
    assert _repair(orphaned).data["repairs"] == ["uncommitted-report"]
    for root in (closed, orphaned):
        assert session_view_service.validate_session(root).ok
        assert _tree(root / ".report-staging-abc") == bundle
