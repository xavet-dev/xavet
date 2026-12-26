"""`tools/assessment/workbench/lock.py` unit tests.

The workspace lock is what makes "lock, then load, inside the lock" enforceable, so this suite pins
down the three behaviours every later mutating service (Tasks 8-15) inherits from it, plus the
refusals that keep the reclaim mechanism from being a foot-gun:

1. **Mutual exclusion against a live holder.** A second acquirer is refused (`workspace-locked`),
   and refused *immediately* unless it asked to wait.
2. **Reclaim of a stale holder.** A crashed process's lock file must not wedge the workspace, or the
   tool teaches its user to delete lock files by reflex.
3. **Release on exception.** A failure inside the critical section leaves no lock behind.

The stale-holder tests deserve a note, because a careless version of them passes for the wrong
reason -- a "stale" pid that is actually unused-but-unreclaimed, or a lock file that was never
created, both make an acquisition succeed without any reclaim happening. Every stale test here does
three things instead: it asserts (via :func:`_dead_pid`) that `os.kill(pid, 0)` genuinely raises
`ProcessLookupError` for the pid it planted, it asserts the lock file with that pid existed
immediately before the acquisition, and it asserts the lock file afterwards records *this* process.
Only a real reclaim satisfies all three. :func:`_dead_pid` gets its pid by spawning a child, waiting
for it to exit, and reaping it -- so the pid is one the OS confirmed dead, not one guessed to be
unused.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import pytest

from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import lock
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor-1"

#: Kept well under a second: these tests assert *that* waiting happens, never how fast a machine is.
SHORT_TIMEOUT = 0.3


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A hand-built workspace root (the lock predates `init_workspace`, which arrives in Task 7)."""
    return _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)


def _lock_path(root: Path) -> Path:
    return lock.workspace_lock_path(root)


def _holder(root: Path) -> dict:
    return json.loads(_lock_path(root).read_text(encoding="utf-8"))


def _plant_lock(
    root: Path,
    *,
    pid: int,
    hostname: Optional[str] = None,
    acquired_at: str = "2026-07-28T09:00:00.000000Z",
) -> bytes:
    """Write a lock file naming an arbitrary holder, and return its exact bytes.

    Written canonically, exactly as `lock.py` writes its own, so a test that plants a lock is
    planting the same shape the module would have left behind.
    """
    payload = canonical_json_bytes(
        {
            "pid": pid,
            "hostname": socket.gethostname() if hostname is None else hostname,
            "acquired_at": acquired_at,
        }
    )
    _lock_path(root).write_bytes(payload)
    return payload


def _dead_pid() -> int:
    """A pid the operating system has confirmed is not running.

    A child is spawned, waited for, and reaped, so its pid is released and `os.kill(pid, 0)` raises
    `ProcessLookupError`. The assertion below is the whole point of this helper: it fails the test
    if the pid is somehow still signalable (a pid the kernel recycled that fast, an unreaped
    zombie), rather than letting a stale-reclaim test pass without a reclaim ever happening.
    """
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait(timeout=30)
    with pytest.raises(ProcessLookupError):
        os.kill(process.pid, 0)
    return process.pid


@pytest.fixture()
def live_pid():
    """The pid of a real, running, *other* process, terminated when the test ends."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        os.kill(process.pid, 0)  # a live holder, established rather than assumed
        yield process.pid
    finally:
        process.kill()
        process.wait(timeout=30)


# --------------------------------------------------------------------------
# acquisition and release
# --------------------------------------------------------------------------


def test_acquisition_creates_a_lock_file_naming_this_process(workspace: Path) -> None:
    with lock.acquire_workspace_lock(workspace) as path:
        assert path == _lock_path(workspace)
        assert path.exists()
        holder = _holder(workspace)
        assert holder["pid"] == os.getpid()
        assert holder["hostname"] == socket.gethostname()
        assert holder["acquired_at"].endswith("Z")


def test_the_lock_file_is_removed_on_normal_exit(workspace: Path) -> None:
    with lock.acquire_workspace_lock(workspace):
        pass
    assert not _lock_path(workspace).exists()
    # ...and the workspace is immediately lockable again.
    with lock.acquire_workspace_lock(workspace):
        pass


def test_the_lock_is_released_when_the_body_raises(workspace: Path) -> None:
    class Boom(RuntimeError):
        pass

    with pytest.raises(Boom):
        with lock.acquire_workspace_lock(workspace):
            assert _lock_path(workspace).exists()
            raise Boom("the locked operation failed")

    assert not _lock_path(workspace).exists()
    with lock.acquire_workspace_lock(workspace) as path:
        assert path.exists()


def test_calling_acquire_without_entering_takes_nothing(workspace: Path) -> None:
    """Acquisition happens in `__enter__`; the bare call is inert (module docstring)."""
    manager = lock.acquire_workspace_lock(workspace)
    assert not _lock_path(workspace).exists()
    with manager:
        assert _lock_path(workspace).exists()


def test_locking_does_not_touch_the_workspace_manifest(workspace: Path) -> None:
    """The lock is transient runtime state beside the workspace, never part of its content."""
    before = (workspace / "workspace.yaml").read_bytes()
    with lock.acquire_workspace_lock(workspace):
        pass
    assert (workspace / "workspace.yaml").read_bytes() == before


# --------------------------------------------------------------------------
# a live holder is refused
# --------------------------------------------------------------------------


def test_a_live_holder_is_refused(workspace: Path, live_pid: int) -> None:
    planted = _plant_lock(workspace, pid=live_pid)

    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace):
            pytest.fail("the lock must not be granted while another process holds it")

    assert caught.value.code == "workspace-locked"
    assert str(live_pid) in str(caught.value)
    # A refused acquisition leaves the holder's lock file exactly as it found it.
    assert _lock_path(workspace).read_bytes() == planted


def test_a_live_holder_refusal_is_immediate_by_default(workspace: Path, live_pid: int) -> None:
    _plant_lock(workspace, pid=live_pid)

    started = time.monotonic()
    with pytest.raises(WorkbenchError):
        with lock.acquire_workspace_lock(workspace):
            pass
    assert time.monotonic() - started < SHORT_TIMEOUT


def test_a_timeout_waits_for_a_live_holder_before_refusing(workspace: Path, live_pid: int) -> None:
    _plant_lock(workspace, pid=live_pid)

    started = time.monotonic()
    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace, timeout_seconds=SHORT_TIMEOUT):
            pass
    assert caught.value.code == "workspace-locked"
    assert time.monotonic() - started >= SHORT_TIMEOUT


def test_a_timeout_acquires_the_lock_once_the_holder_releases(
    workspace: Path, live_pid: int
) -> None:
    _plant_lock(workspace, pid=live_pid)
    releaser = threading.Timer(SHORT_TIMEOUT / 3, _lock_path(workspace).unlink)
    releaser.start()
    try:
        with lock.acquire_workspace_lock(workspace, timeout_seconds=30):
            assert _holder(workspace)["pid"] == os.getpid()
    finally:
        releaser.cancel()


def test_a_lock_held_by_this_process_is_refused_without_waiting(workspace: Path) -> None:
    """A nested acquisition can never succeed by waiting, so it must not stall for the timeout."""
    with lock.acquire_workspace_lock(workspace):
        started = time.monotonic()
        with pytest.raises(WorkbenchError) as caught:
            with lock.acquire_workspace_lock(workspace, timeout_seconds=30):
                pytest.fail("a nested acquisition must not be granted")
        elapsed = time.monotonic() - started

    assert caught.value.code == "workspace-locked"
    assert "this very process" in str(caught.value)
    assert elapsed < SHORT_TIMEOUT


# --------------------------------------------------------------------------
# a stale holder is reclaimed
# --------------------------------------------------------------------------


def test_a_stale_holder_is_reclaimed(workspace: Path) -> None:
    dead = _dead_pid()
    planted = _plant_lock(workspace, pid=dead)
    assert _lock_path(workspace).read_bytes() == planted  # the stale lock is really there

    with lock.acquire_workspace_lock(workspace):
        holder = _holder(workspace)

    assert holder["pid"] == os.getpid()  # the stale record was replaced, not merely tolerated
    assert holder["pid"] != dead
    assert not _lock_path(workspace).exists()


def test_a_stale_holder_is_reclaimed_without_waiting(workspace: Path) -> None:
    """A reclaim is immediate: nothing about a dead process becomes truer after `timeout_seconds`."""
    _plant_lock(workspace, pid=_dead_pid())

    started = time.monotonic()
    with lock.acquire_workspace_lock(workspace, timeout_seconds=30):
        pass
    assert time.monotonic() - started < SHORT_TIMEOUT


def test_reclaim_probes_the_holder_with_a_signal_zero_os_kill(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The liveness decision comes from a signal-0 `os.kill`, not from the record's age or shape.

    Shown by observation rather than by reading the source: the planted holder is a *live* pid that
    is not this process, so the acquisition below can only succeed because the probe -- called with
    exactly that pid and signal 0 -- reported the process gone.
    """
    probed: list[tuple[int, int]] = []
    planted_pid = os.getppid()

    def fake_kill(pid: int, signal_number: int) -> None:
        probed.append((pid, signal_number))
        raise ProcessLookupError(3, "No such process")

    _plant_lock(workspace, pid=planted_pid)
    monkeypatch.setattr(lock.os, "kill", fake_kill)

    with lock.acquire_workspace_lock(workspace):
        assert _holder(workspace)["pid"] == os.getpid()

    assert probed == [(planted_pid, 0)]


def test_a_stale_lock_from_another_host_is_never_reclaimed(workspace: Path) -> None:
    """Pids mean nothing across hosts, so a foreign lock is refused even with a dead-looking pid."""
    planted = _plant_lock(workspace, pid=_dead_pid(), hostname="some-other-host")

    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace, timeout_seconds=SHORT_TIMEOUT):
            pytest.fail("a foreign-host lock must not be reclaimed")

    assert caught.value.code == "workspace-locked"
    assert "different host" in str(caught.value)
    assert _lock_path(workspace).read_bytes() == planted


def test_a_stale_lock_written_non_canonically_is_still_reclaimed(workspace: Path) -> None:
    """Reclaim compares the file's own bytes, not a re-serialization of the parsed record."""
    dead = _dead_pid()
    _lock_path(workspace).write_text(
        json.dumps(
            {
                "hostname": socket.gethostname(),
                "pid": dead,
                "acquired_at": "2026-07-28T09:00:00.000000Z",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    with lock.acquire_workspace_lock(workspace):
        assert _holder(workspace)["pid"] == os.getpid()


# --------------------------------------------------------------------------
# a lock whose holder cannot be established is never reclaimed
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"", id="empty-crashed-between-create-and-write"),
        pytest.param(b"{not json", id="unparseable"),
        # `json.loads` raises `RecursionError`, not a `ValueError`, past the interpreter's limit;
        # uncaught it would leave this module as something other than a `WorkbenchError`.
        pytest.param(
            b"[" * (sys.getrecursionlimit() * 3) + b"]" * (sys.getrecursionlimit() * 3),
            id="nested-past-the-recursion-limit",
        ),
        pytest.param(b'["not", "an", "object"]', id="not-an-object"),
        pytest.param(b'{"hostname": "h", "acquired_at": "t"}', id="missing-pid"),
        pytest.param(b'{"pid": 1234, "hostname": "h"}', id="missing-acquired-at"),
        pytest.param(b'{"pid": "1234", "hostname": "h", "acquired_at": "t"}', id="pid-not-int"),
        pytest.param(b'{"pid": true, "hostname": "h", "acquired_at": "t"}', id="pid-bool"),
        pytest.param(b'{"pid": 0, "hostname": "h", "acquired_at": "t"}', id="pid-zero"),
        pytest.param(b'{"pid": -5, "hostname": "h", "acquired_at": "t"}', id="pid-negative"),
        pytest.param(b'{"pid": 1234, "hostname": "", "acquired_at": "t"}', id="hostname-empty"),
    ],
)
def test_an_unreadable_lock_file_is_refused_and_left_alone(workspace: Path, body: bytes) -> None:
    _lock_path(workspace).write_bytes(body)

    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace, timeout_seconds=SHORT_TIMEOUT):
            pytest.fail("a lock whose holder is unknown must never be reclaimed")

    assert caught.value.code == "workspace-lock-unreadable"
    assert str(_lock_path(workspace)) in str(caught.value)
    # Fail closed *and* leave the evidence: the assessor is told which file to remove by hand.
    assert _lock_path(workspace).read_bytes() == body


# --------------------------------------------------------------------------
# release never removes somebody else's lock
# --------------------------------------------------------------------------


def test_release_leaves_a_lock_file_that_is_no_longer_ours(workspace: Path) -> None:
    successor = canonical_json_bytes(
        {"pid": os.getpid() + 1, "hostname": socket.gethostname(), "acquired_at": "2026-07-28Z"}
    )
    with lock.acquire_workspace_lock(workspace):
        # Simulates the post-reclaim case: by the time we release, the file at this path belongs to
        # another acquisition.
        _lock_path(workspace).write_bytes(successor)

    assert _lock_path(workspace).read_bytes() == successor


def test_release_tolerates_a_lock_file_that_already_vanished(workspace: Path) -> None:
    with lock.acquire_workspace_lock(workspace):
        _lock_path(workspace).unlink()
    assert not _lock_path(workspace).exists()


# --------------------------------------------------------------------------
# unwritable locks
# --------------------------------------------------------------------------


def test_a_missing_workspace_root_is_reported_as_unwritable(tmp_path: Path) -> None:
    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(tmp_path / "no-such-workspace"):
            pytest.fail("a workspace that does not exist cannot be locked")
    assert caught.value.code == "workspace-lock-unwritable"


def test_a_failed_lock_write_leaves_no_half_written_lock_file(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash while writing the lock must not leave the unreadable-holder state behind."""

    def boom(descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(lock.os, "fsync", boom)

    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace):
            pass

    assert caught.value.code == "workspace-lock-unwritable"
    assert not _lock_path(workspace).exists()


# --------------------------------------------------------------------------
# lock_holder (read-only diagnostic)
# --------------------------------------------------------------------------


def test_lock_holder_reports_none_when_unlocked_and_the_record_when_locked(
    workspace: Path,
) -> None:
    assert lock.lock_holder(workspace) is None
    with lock.acquire_workspace_lock(workspace):
        holder = lock.lock_holder(workspace)
    assert holder is not None
    assert holder["pid"] == os.getpid()
    assert lock.lock_holder(workspace) is None


def test_lock_holder_fails_closed_on_a_lock_it_cannot_ask_about(workspace: Path) -> None:
    _lock_path(workspace).symlink_to("a" * 300)

    with pytest.raises(WorkbenchError) as caught:
        lock.lock_holder(workspace)

    assert caught.value.code == "workspace-lock-unreadable"


@pytest.mark.parametrize("pid", [2**31, 2**63, 10**30])
def test_a_pid_no_process_can_have_is_an_unknown_holder(workspace: Path, pid: int) -> None:
    body = _plant_lock(workspace, pid=pid)

    with pytest.raises(WorkbenchError) as caught:
        with lock.acquire_workspace_lock(workspace, timeout_seconds=SHORT_TIMEOUT):
            pytest.fail("a lock whose holder is unknown must never be reclaimed")

    assert caught.value.code == "workspace-lock-unreadable"
    assert _lock_path(workspace).read_bytes() == body


def test_lock_holder_fails_closed_on_an_unreadable_lock_file(workspace: Path) -> None:
    _lock_path(workspace).write_bytes(b"not a lock file")
    with pytest.raises(WorkbenchError) as caught:
        lock.lock_holder(workspace)
    assert caught.value.code == "workspace-lock-unreadable"


@pytest.mark.parametrize(
    "body",
    [
        '{"pid": %d, "hostname": "%s", "acquired_at": NaN}',
        '{"pid": %d, "hostname": "%s", "acquired_at": "2026-01-01T00:00:00Z", "extra": Infinity}',
    ],
    ids=["non-finite-acquired-at", "non-finite-extra-property"],
)
def test_lock_holder_fails_closed_on_a_holder_that_is_not_a_plain_json_tree(
    workspace: Path, body: str
) -> None:
    # `pid` and `hostname` are the two fields this module interprets, but the *whole* record leaves
    # `_read_holder` and `workspace.validate_workspace` echoes it into `Result.data`. `json.loads`
    # accepts the bare `NaN`/`Infinity` tokens no strict reader takes, and nothing constrains the
    # record beyond its three known fields -- so a hand-written lock file could otherwise put a
    # non-transportable value into a successful result. An unverifiable holder is never assumed
    # dead, which is precisely this function's existing fail-closed contract.
    _lock_path(workspace).write_text(body % (os.getpid(), socket.gethostname()), encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        lock.lock_holder(workspace)

    assert caught.value.code == "workspace-lock-unreadable"
