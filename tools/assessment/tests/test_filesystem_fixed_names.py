"""The files a workspace, a session or a `--source-docs-dir` holds under a name of their own.

Whoever delivers such a directory decides what stands at `workspace.yaml`, `session.yaml`, the lock
file, the audit log, the freeze record and `index.json`. A named pipe there must not keep a command
waiting, and a link there must not show a file from outside: an error quotes what it cannot parse. The files that the user names on the command line are another matter: they may be a pipe.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess

import pytest

from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._deadline import bounded
from tools.assessment.workbench import (
    audit,
    frozen_bundle,
    lock,
    session_manifest,
    storage,
    workspace,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor@example.com"

_REFERENCE_INPUT_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"


@pytest.fixture
def root(tmp_path):
    """A directory that is a workspace and has a lock file and a published bundle, by name."""
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    _workbench_fixtures.publish_frozen_bundle(root)
    (root / "session.yaml").write_text("{}", encoding="utf-8")
    (root / ".workspace.lock").write_text("{}", encoding="utf-8")
    return root


def _codes(ask, root) -> list[str]:
    """The issue codes of `ask(root)`, whether it returns them or raises."""
    try:
        answer = ask(root)
    except WorkbenchError as exc:
        return [exc.code]
    issues = answer[1] if isinstance(answer, tuple) else answer.issues
    return [issue.code for issue in issues]


def _acquire(root):
    with lock.acquire_workspace_lock(root):
        raise AssertionError("the lock was taken from whoever holds it")


def _append(root):
    audit.append_audit_event(
        root,
        _workbench_fixtures.audit_event_for(_workbench_fixtures.make_operation(actor=ACTOR)),
    )


#: Each fixed name of a root, who reads or writes it, and the code of a file that cannot be used.
FIXED_NAMES = [
    ("workspace.yaml", workspace.open_workspace, "workspace-manifest-unreadable"),
    ("workspace.yaml", workspace.validate_workspace, "workspace-manifest-unreadable"),
    ("session.yaml", session_manifest._load_layout, "workspace-manifest-unreadable"),
    (".workspace.lock", lock.lock_holder, "workspace-lock-unreadable"),
    (".workspace.lock", _acquire, "workspace-lock-unreadable"),
    ("audit/audit-log.jsonl", audit.read_audit_log, "audit-log-unreadable"),
    ("audit/audit-log.jsonl", _append, "audit-log-unwritable"),
    ("frozen/freeze-record.json", frozen_bundle._frozen_bundle_record, "frozen-bundle-invalid"),
]

_fixed_names = pytest.mark.parametrize(
    ("name", "ask", "code"), FIXED_NAMES, ids=[f"{n}-{a.__name__}" for n, a, _ in FIXED_NAMES]
)


# --------------------------------------------------------------------------
# A named pipe
# --------------------------------------------------------------------------


@_fixed_names
def test_a_pipe_in_a_root_is_refused_and_not_waited_on(root, name, ask, code):
    (root / name).unlink()
    os.mkfifo(root / name)

    with bounded():
        assert _codes(ask, root) == [code]


#: Session commands that ask whether there is a session before they load it, and one that does not.
_SESSION_COMMANDS = {
    "show": [],
    "validate": [],
    "verdicts": [],
    "checkpoint-show": [],
    "evidence-show": [],
    "report": [],
    "open": ["--actor", ACTOR, "--confirm"],
    "repair": ["--actor", ACTOR, "--confirm"],
    "close": ["--actor", ACTOR, "--confirm"],
}


def _session_codes(session, command, capsys) -> list[str]:
    arguments = ["-w", str(session), "--format", "json", *_SESSION_COMMANDS[command]]
    with bounded():
        assert cli_main.main(["session", command, *arguments]) == 1
    return [issue["code"] for issue in json.loads(capsys.readouterr().out)["issues"]]


@pytest.mark.parametrize("command", _SESSION_COMMANDS)
@pytest.mark.parametrize("kind", ["pipe", "link to a pipe", "link to a device"])
def test_every_session_command_calls_a_manifest_that_is_no_file_unreadable(
    tmp_path, capsys, kind, command
):
    """Those that ask first said `session-not-found`, and `session show` did not."""
    session = tmp_path / "session"
    session.mkdir()
    if kind == "link to a device":
        (session / "session.yaml").symlink_to(os.devnull)
    elif kind == "link to a pipe":
        os.mkfifo(session / "pipe")
        (session / "session.yaml").symlink_to("pipe")
    else:
        os.mkfifo(session / "session.yaml")
    before = sorted(session.iterdir())

    assert _session_codes(session, command, capsys) == ["workspace-manifest-unreadable"]
    assert sorted(session.iterdir()) == before


@pytest.mark.parametrize("command", [name for name in _SESSION_COMMANDS if name != "show"])
@pytest.mark.parametrize("kind", ["nothing", "directory", "broken link", "loop"])
def test_a_directory_without_a_session_manifest_is_no_session(tmp_path, capsys, kind, command):
    session = tmp_path / "session"
    session.mkdir()
    if kind == "directory":
        (session / "session.yaml").mkdir()
    elif kind != "nothing":
        target = "session.yaml" if kind == "loop" else "nowhere"
        (session / "session.yaml").symlink_to(target)
    before = sorted(session.iterdir())

    assert _session_codes(session, command, capsys) == ["session-not-found"]
    assert sorted(session.iterdir()) == before


def test_a_pipe_in_place_of_a_tracked_object_is_refused_and_replaced(root):
    path = storage.write_content_addressed_object(root / "intake", "thing", {"a": 1})
    path.unlink()
    os.mkfifo(path)

    with bounded():
        with pytest.raises(WorkbenchError) as caught:
            storage.read_content_addressed_object(path)
        assert caught.value.code == "object-unreadable"
        assert storage.write_content_addressed_object(root / "intake", "thing", {"a": 1}) == path
    assert storage.read_content_addressed_object(path) == {"a": 1}


# --------------------------------------------------------------------------
# A link
# --------------------------------------------------------------------------

#: What each reader would quote, or report, of a file that is not the workspace's to show.
_SECRETS = {
    "workspace.yaml": "password: hunter2: oops\n",
    "session.yaml": "password: hunter2: oops\n",
    ".workspace.lock": '{"pid": 1, "hostname": "hunter2", "acquired_at": "hunter2"}',
    "audit/audit-log.jsonl": '{"hunter2": 1}\n',
    "frozen/freeze-record.json": '{"hunter2": 1}',
}


@pytest.mark.parametrize("kind", ["link", "unreadable link"])
@_fixed_names
def test_a_link_out_of_a_root_is_not_read(root, tmp_path, monkeypatch, name, ask, code, kind):
    secret = tmp_path / "private.txt"
    secret.write_text(_SECRETS[name], encoding="utf-8")
    link = root / name
    link.unlink()
    link.symlink_to(secret)
    if kind == "unreadable link":
        readlink = os.readlink

        def refuse(path, *args, **kwargs):
            if os.path.basename(path) == link.name:
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            return readlink(path, *args, **kwargs)

        monkeypatch.setattr(os, "readlink", refuse)

    try:
        answer = ask(root)
    except WorkbenchError as exc:
        answer = exc.issue
    assert "hunter2" not in str(answer)
    assert _codes(ask, root) == [code]
    assert secret.read_text(encoding="utf-8") == _SECRETS[name]


@pytest.mark.parametrize("command", ["show", "validate", "repair"])
def test_no_workspace_command_prints_a_file_that_a_link_leads_to(root, tmp_path, capsys, command):
    (tmp_path / "private.txt").write_text(_SECRETS["workspace.yaml"], encoding="utf-8")
    (root / "workspace.yaml").unlink()
    (root / "workspace.yaml").symlink_to("../private.txt")
    (root / ".workspace.lock").unlink()

    arguments = ["--actor", ACTOR, "--confirm"] if command == "repair" else []
    assert cli_main.main(["workspace", command, "-w", str(root), *arguments]) == 1
    printed = "".join(capsys.readouterr())
    assert "workspace-manifest-unreadable" in printed and "hunter2" not in printed


@pytest.mark.parametrize("name", ["workspace.yaml", "audit/audit-log.jsonl", ".workspace.lock"])
def test_a_link_inside_the_root_is_followed(root, tmp_path, name):
    (root / ".workspace.lock").write_text(
        json.dumps({"pid": 1, "hostname": "elsewhere", "acquired_at": "then"}), encoding="utf-8"
    )
    moved = root / "intake" / "moved"
    (root / name).rename(moved)
    (root / name).symlink_to(moved)
    alias = tmp_path / "alias"
    alias.symlink_to(root)

    for spelling in (root, alias):
        assert workspace.open_workspace(spelling).ok
        assert audit.read_audit_log(spelling).ok
        assert lock.lock_holder(spelling)["hostname"] == "elsewhere"


@pytest.mark.parametrize("name", ["index.json", "document.yaml"])
def test_a_link_out_of_a_directory_of_source_documents_is_not_read(tmp_path, capsys, name):
    (tmp_path / "private.txt").write_text(_SECRETS["workspace.yaml"], encoding="utf-8")
    directory = _source_documents(tmp_path)
    (directory / name).unlink()
    (directory / name).symlink_to("../private.txt")

    code, issues = _import_reference(tmp_path, capsys, "--source-docs-dir", directory)

    assert (code, [issue["code"] for issue in issues]) == (1, ["source-docs-path-escape"])
    assert "hunter2" not in str(issues)


def test_a_relative_directory_of_a_deleted_working_directory_is_unreadable(
    tmp_path, capsys, monkeypatch
):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()

    code, issues = _import_reference(tmp_path, capsys, "--source-docs-dir", "docs")

    assert (code, [issue["code"] for issue in issues]) == (1, ["input-file-unreadable"])


# --------------------------------------------------------------------------
# What the command line names
# --------------------------------------------------------------------------


def _source_documents(tmp_path):
    directory = tmp_path / "docs"
    directory.mkdir()
    (directory / "document.yaml").write_text("a: 1\n", encoding="utf-8")
    (directory / "index.json").write_text('{"a.yaml": "document.yaml"}', encoding="utf-8")
    return directory


def _import_reference(tmp_path, capsys, *mode, **named) -> tuple[int, list[dict]]:
    root = tmp_path / "importing"
    assert workspace.init_workspace(root, actor=ACTOR).ok
    files = {
        "--profile": _epb_selection.SUT_PROFILES_DIR / "requirements-through-code.yaml",
        "--fact-manifest": _epb_selection.MANIFEST_PATH,
        "--rpc": _epb_selection.RPC_PATH,
        **named,
    }
    common = ["-w", str(root), "--format", "json"]
    code = cli_main.main(
        ["intake", "import-profile", *common, "--actor", ACTOR]
        + ["--profile", str(files.pop("--profile"))]
    )
    assert code == 0, capsys.readouterr().out
    capsys.readouterr()
    arguments = [str(part) for option in files.items() for part in option]
    code = cli_main.main(
        ["intake", "import-reference", *common, "--actor", ACTOR, *arguments, *map(str, mode)]
    )
    return code, json.loads(capsys.readouterr().out)["issues"]


@pytest.mark.parametrize("name", ["index.json", "document.yaml"])
def test_a_pipe_in_a_directory_of_source_documents_is_refused(tmp_path, capsys, name):
    directory = _source_documents(tmp_path)
    (directory / name).unlink()
    os.mkfifo(directory / name)

    with bounded():
        code, issues = _import_reference(tmp_path, capsys, "--source-docs-dir", directory)
    assert (code, [issue["code"] for issue in issues]) == (1, ["input-file-unreadable"])


def test_every_file_named_on_the_command_line_may_be_a_pipe(tmp_path, capsys):
    """`xavet intake import-profile --profile <(...)`, and so on for each input of `intake`."""
    named = {
        "--profile": _epb_selection.SUT_PROFILES_DIR / "requirements-through-code.yaml",
        "--fact-manifest": _epb_selection.MANIFEST_PATH,
        "--rpc": _epb_selection.RPC_PATH,
        "--reference-manifest": _REFERENCE_INPUT_DIR / "requirements-through-code.manifest.yaml",
        "--reference-payload": _REFERENCE_INPUT_DIR / "requirements-through-code.payload.yaml",
    }
    writers = {
        option: subprocess.Popen(["cat", str(path)], stdout=subprocess.PIPE)
        for option, path in named.items()
    }
    pipes = {option: f"/dev/fd/{writer.stdout.fileno()}" for option, writer in writers.items()}
    try:
        with bounded(60):
            assert _import_reference(tmp_path, capsys, **pipes) == (0, [])
    finally:
        for writer in writers.values():
            writer.stdout.close()
            writer.wait()


def test_a_source_file_named_by_the_assessor_may_be_a_pipe(tmp_path):
    """`session declare --file` and `session evidence-add --file` read through this function."""
    with subprocess.Popen(["printf", "x"], stdout=subprocess.PIPE) as writer:
        with bounded():
            assert storage.read_source_bytes(f"/dev/fd/{writer.stdout.fileno()}") == b"x"
