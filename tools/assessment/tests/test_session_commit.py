"""The shared end of a recording verb: the documents are written, and one commit tracks them.

What each verb writes and refuses is tested with the verb. These tests cover
`session_commit.commit_documents` itself: the order of the writes, the status, the descriptor it
reports, and what is left behind when the commit is refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    audit,
    commit,
    session_commit,
    session_manifest,
    session_service,
    storage,
)
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor-1"

#: Two documents whose names sort against their order here, so that a writer that sorted them would
#: be seen. `commit_documents` does not know what it writes; a verb validates before it calls.
DOCUMENTS = {
    "second_by_name": ("trials", {"content": "written first"}),
    "first_by_name": ("evidence", {"content": "written second"}),
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source)
    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    assert result.ok, result.to_json()
    return tmp_path / "session"


def _operation() -> dict:
    return commit.prepare_operation(
        operation_type=assessment_session.PARTICIPANT_ADDED_OPERATION_TYPE,
        actor=ACTOR,
        detail={"recorded": "by a test"},
    )


def _layout(root: Path) -> session_manifest.SessionLayout:
    return session_manifest._load_layout(root)


def _commit(root: Path, documents=DOCUMENTS, **kwargs):
    kwargs.setdefault("operation", _operation())
    return session_commit.commit_documents(
        root, layout=_layout(root), documents=documents, **kwargs
    )


@pytest.mark.parametrize("count", [1, 2])
def test_the_documents_are_written_and_tracked_in_order(root, monkeypatch, count):
    documents = dict(list(DOCUMENTS.items())[:count])
    written = []
    write = storage.write_content_addressed_object

    def spied(category_dir, base_name, content):
        written.append((Path(category_dir), base_name))
        return write(category_dir, base_name, content)

    monkeypatch.setattr(storage, "write_content_addressed_object", spied)
    operation = _operation()

    result = _commit(root, documents, operation=operation)

    assert result.ok, result.to_json()
    assert written == [(root / category, name) for name, (category, _) in documents.items()]
    manifest = _workbench_fixtures.read_session_manifest(root)
    assert list(manifest["objects"]) == list(documents)
    assert result.data["objects"] == manifest["objects"]
    assert list(result.data["objects"]) == list(documents)
    for name, (category, document) in documents.items():
        assert Path(manifest["objects"][name]).parent == Path(category)
        assert _workbench_fixtures.read_session_object(root, name) == document
    # One operation for all of them, and it is the caller's.
    assert manifest["last_operation"] == operation
    events = audit.read_audit_log(root).data
    assert [event["event_id"] for event in events].count(operation["operation_id"]) == 1
    assert events[-1]["event_id"] == operation["operation_id"]


def test_only_the_committed_documents_are_reported(root):
    first, second = DOCUMENTS
    assert _commit(root, {first: DOCUMENTS[first]}).ok

    result = _commit(root, {second: DOCUMENTS[second]})

    assert list(result.data["objects"]) == [second]
    assert set(result.data["session"]["objects"]) == {first, second}


def test_the_status_moves_only_when_asked(root):
    before = _layout(root).status
    assert before != assessment_session.DECLARING_STATUS

    kept = _commit(root)
    assert kept.data["session"]["status"] == _layout(root).status == before

    moved = _commit(root, updated_status=assessment_session.DECLARING_STATUS)
    assert moved.data["session"]["status"] == assessment_session.DECLARING_STATUS
    assert _layout(root).status == assessment_session.DECLARING_STATUS


def test_the_reported_descriptor_is_the_one_on_disk(root, monkeypatch):
    # The manifest is edited between the commit and the report: a descriptor assembled from what the
    # commit returned, or from the layout the caller passed, would not show the edit.
    committing = commit.commit_workspace_change

    def then_edited(*args, **kwargs):
        result = committing(*args, **kwargs)
        manifest = _workbench_fixtures.read_session_manifest(root)
        manifest["objects"]["edited_on_disk"] = "trials/edited.json"
        _workbench_fixtures.write_session_manifest(root, manifest)
        return result

    monkeypatch.setattr(commit, "commit_workspace_change", then_edited)

    result = _commit(root)

    assert "edited_on_disk" in result.data["session"]["objects"]
    assert result.data["session"] == session_manifest.session_descriptor(_layout(root))
    assert list(result.data["objects"]) == list(DOCUMENTS)


def test_a_refused_commit_is_returned_as_it_is_and_tracks_nothing(root, monkeypatch):
    # The session's last operation is missing from its log, so the commit protocol refuses.
    audit.audit_log_path(root).write_bytes(b"")
    manifest = (root / assessment_session.SESSION_MANIFEST_NAME).read_bytes()
    refusals = []
    committing = commit.commit_workspace_change

    def spied(*args, **kwargs):
        refusals.append(committing(*args, **kwargs))
        return refusals[-1]

    monkeypatch.setattr(commit, "commit_workspace_change", spied)

    result = _commit(root, updated_status=assessment_session.DECLARING_STATUS)

    assert result is refusals[0]
    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    assert (root / assessment_session.SESSION_MANIFEST_NAME).read_bytes() == manifest
    assert _workbench_fixtures.read_audit_log_lines(root) == []


def test_a_commit_that_lost_its_audit_entry_keeps_the_manifest_it_reports(root, monkeypatch):
    # The other refusal: the manifest was replaced and the append failed. The commit then reports the
    # new manifest beside the issue, and neither half may be dropped here.
    def unwritable(*args, **kwargs):
        raise WorkbenchError(code="audit-log-unwritable", message="disk full", location="audit")

    monkeypatch.setattr(audit, "append_audit_event", unwritable)

    result = _commit(root)

    assert [issue.code for issue in result.issues] == ["audit-log-unwritable"]
    assert result.data == _workbench_fixtures.read_session_manifest(root)
    assert list(result.data["objects"]) == list(DOCUMENTS)


def test_a_document_that_cannot_be_written_is_raised_before_the_commit(root):
    manifest = (root / assessment_session.SESSION_MANIFEST_NAME).read_bytes()

    with pytest.raises(WorkbenchError):
        _commit(root, {"not a slug/": ("trials", {})})

    assert (root / assessment_session.SESSION_MANIFEST_NAME).read_bytes() == manifest
