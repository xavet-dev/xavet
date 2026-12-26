"""The workspace write lock.

Every mutating workbench service -- profile intake, reference intake, plan generation, review,
freeze, repair -- runs its whole read-modify-commit cycle inside this lock, and acquires it
**before** loading the workspace: lock, then load, inside the lock, never load-then-lock. Loading
first and locking second would decide what to write from a manifest another writer may have replaced
in the meantime; the commit protocol's `last_operation` check (`commit.py`, Task 5) would not catch
that, because the manifest the loser overwrites is perfectly audited -- it is simply no longer
current.

The mechanism is the classic one, and each part earns its place:

- **`O_CREAT | O_EXCL` is the mutual-exclusion point.** A single `os.open` either creates the lock
  file or fails; the kernel arbitrates, so two processes cannot both believe they created it. No
  check-then-create window exists anywhere in this module, which is why every retry path loops back
  to that same call rather than to an `exists()` test.
- **The lock file records who holds it** -- pid, hostname, and the instant of acquisition -- so an
  abandoned lock is diagnosable rather than merely present, and so the refusal message names the
  process an assessor has to look at.
- **A stale lock is reclaimed, via `os.kill(pid, 0)`.** A crashed or killed process leaves its lock
  file behind, and a local single-assessor tool that required manual `rm` after every crash would
  train its user to delete lock files reflexively -- the one habit that makes locking pointless.
  `os.kill(pid, 0)` sends no signal; it only asks whether the pid can be signalled.
  `ProcessLookupError` means the holder is gone (reclaim), `PermissionError` means it exists under
  another uid (do not reclaim).

Three deliberate refusals to guess, each documented because each is a place where being clever would
be unsafe:

- **A lock file this module cannot read is never reclaimed** (`workspace-lock-unreadable`). An empty
  or truncated lock file is a real possibility -- a crash between the `O_EXCL` create and the write
  produces exactly that -- but so is a live holder whose file was damaged out of band, and treating
  an unverifiable holder as dead is how two writers end up in the same workspace. This is the same
  fail-closed rule `commit.py` applies to an unreadable audit log: do not act against data you
  cannot read. The refusal message names the file to remove.
- **A lock held by a different hostname is never reclaimed** (`workspace-locked`). Pids are
  meaningless across hosts, so `os.kill` on a foreign pid answers a question nobody asked. A
  multi-host/networked lock is explicitly out of scope for this plan; refusing is the honest
  behaviour for a workspace on a shared filesystem, not a substitute for one.
- **A lock already held by *this* process is refused immediately, without waiting**
  (`workspace-locked`). Waiting cannot help -- the holder is the waiter -- so a nested acquisition
  is a programming error surfaced at once rather than a `timeout_seconds`-long stall.

Release removes the lock file **only if its bytes are still the ones this acquisition wrote**. After
a reclaim, the file at that path may already belong to somebody else; unlinking it unconditionally
would release a lock this process does not hold.

Like `storage.py`'s and `audit.py`'s write helpers, this module raises
:class:`~tools.assessment.workbench.errors.WorkbenchError` rather than returning a `Result` -- a
context manager cannot report a failure any other way, and every public service function converts it
at its own boundary::

    try:
        with acquire_workspace_lock(root):
            layout = _load_layout(root)          # load *inside* the lock
            ...
            return commit_workspace_change(root, layout=layout, ...)
    except WorkbenchError as exc:
        return exc.as_result()

Because acquisition happens in `__enter__`, `acquire_workspace_lock(root)` on its own acquires
nothing and raises nothing; the `with` statement is what takes the lock.

Scope, stated plainly: this is a cooperative, single-host, single-writer advisory lock for a local
tool. It serializes this workbench's own writers on one machine. It is not a networked lock, and it
does not defend a workspace against a process that never asks for it.
"""

from __future__ import annotations

import contextlib
import os
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional, Union

from tools.assessment import _filesystem
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench.errors import WorkbenchError, json_tree_defect, parse_json

#: The lock file's name inside a workspace root. Dot-prefixed because it is transient runtime state,
#: not workspace content: it is never a tracked object, never referenced by `workspace.yaml.objects`,
#: and never part of a frozen bundle.
WORKSPACE_LOCK_NAME = ".workspace.lock"

#: How long a waiting acquirer sleeps between attempts. Short enough that a handover feels
#: immediate, long enough that a several-second wait is not a spin loop.
LOCK_POLL_INTERVAL_SECONDS = 0.05

#: How many times one acquisition will reclaim a stale lock (or retry a lock that vanished between
#: the failed create and the holder read) before giving up. A bound, not a tuning knob: repeated
#: contention here means another process is recreating lock files as fast as this one clears them,
#: and looping forever would hide that.
MAX_RECLAIM_ATTEMPTS = 3

#: The fields a lock file carries. `pid`/`hostname` decide reclaimability; `acquired_at` is for the
#: human reading a refusal message.
_LOCK_FIELDS = ("pid", "hostname", "acquired_at")


def workspace_lock_path(root: Union[str, Path]) -> Path:
    """The absolute path of `root`'s lock file (which exists only while the lock is held)."""
    return Path(root) / WORKSPACE_LOCK_NAME


def _unreadable(path: Path, reason: str) -> WorkbenchError:
    """The fail-closed error for a lock file whose holder cannot be established."""
    return WorkbenchError(
        code="workspace-lock-unreadable",
        message=(
            f"the workspace lock file {path} exists but its holder cannot be determined "
            f"({reason}); refusing to reclaim a lock that may still be held. If no workbench "
            f"process is running against this workspace, remove {path} and retry."
        ),
        location=WORKSPACE_LOCK_NAME,
    )


def _locked(path: Path, holder: Optional[dict], reason: str) -> WorkbenchError:
    """The refusal for a lock that is held (or is not this host's to reclaim)."""
    described = (
        ""
        if holder is None
        else (
            f" (held by pid {holder['pid']} on {holder['hostname']} since {holder['acquired_at']})"
        )
    )
    return WorkbenchError(
        code="workspace-locked",
        message=(
            f"another workbench operation holds the lock on this workspace{described}: {reason}"
        ),
        location=WORKSPACE_LOCK_NAME,
    )


def _lock_payload() -> bytes:
    """This acquisition's lock-file bytes: pid, hostname, and the instant of the attempt.

    Canonical JSON, like every other serialized workbench value, so the bytes are a deterministic
    function of the content -- which is what lets :func:`_release` recognize its *own* lock file by
    an exact byte comparison rather than by re-parsing and field-matching.
    """
    return canonical_json_bytes(
        {
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            "acquired_at": datetime.now(timezone.utc)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z"),
        }
    )


def _read_lock_file(path: Path) -> bytes:
    """The bytes of the lock file, or `PathEscape` when it is a link that leads out of its root.

    What a lock file holds is reported, so a link would show a file from elsewhere as a holder.
    """
    return _filesystem.read_bytes(_filesystem.resolve_inside(path.parent, path))


def _read_holder(path: Path) -> Optional[tuple[dict, bytes]]:
    """The lock file's holder record **and its raw bytes**, or `None` if the lock vanished.

    The bytes are returned alongside the parsed record because :func:`_reclaim` compares them
    verbatim: re-serializing the parsed holder would compare against bytes this module might never
    have written (a lock file formatted differently by an older workbench, or by hand), and a
    comparison that can never match would turn every reclaim into a silent no-op.

    Raises :class:`WorkbenchError` (`workspace-lock-unreadable`) for a lock file that exists but is
    unreadable, unparseable, or not a well-formed holder record -- see the module docstring on why
    an unverifiable holder is never assumed dead.
    """
    try:
        raw = _read_lock_file(path)
    except FileNotFoundError:
        # The holder released between our failed create and this read; the caller retries.
        return None
    except (OSError, _filesystem.PathEscape) as exc:
        raise _unreadable(path, f"it cannot be read: {exc}") from exc

    try:
        holder = parse_json(raw.decode("utf-8"))
    # `RecursionError` is what `parse_json` raises past the nesting limit, and an unreadable
    # holder is exactly what this is -- see `storage.read_content_addressed_object` on why no
    # exception but `WorkbenchError` may leave a reader of untrusted workspace content.
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _unreadable(path, f"it is not parseable JSON: {exc}") from exc

    if not isinstance(holder, dict):
        raise _unreadable(path, f"it is not a JSON object but a {type(holder).__name__}")
    missing = [field for field in _LOCK_FIELDS if field not in holder]
    if missing:
        raise _unreadable(path, "it is missing field(s): " + ", ".join(missing))

    pid = holder["pid"]
    # `bool` is an `int` subclass, and pid 0 means "this process group" to `os.kill` -- neither is a
    # holder record this module ever wrote.
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise _unreadable(path, f"its pid is not a positive integer ({pid!r})")
    if not isinstance(holder["hostname"], str) or not holder["hostname"]:
        raise _unreadable(path, f"its hostname is not a non-empty string ({holder['hostname']!r})")

    # `pid` and `hostname` are the two fields this module *interprets*, but the whole record is what
    # leaves here: `lock_holder` returns it and `workspace.validate_workspace` echoes `dict(holder)`
    # straight into `Result.data`. `json.loads` accepts the bare `NaN`/`Infinity` tokens no strict
    # reader takes, so a hand-written lock file could put a non-transportable value in `acquired_at`
    # -- or in any extra property, since nothing constrains the record's shape beyond its three
    # known fields. A holder that cannot be reported is a holder that cannot be established, which
    # is exactly what this function's fail-closed contract already covers.
    defect = json_tree_defect(holder)
    if defect is not None:
        raise _unreadable(path, f"it is not a plain JSON tree: {defect}")
    return holder, raw


def _holder_state(path: Path, holder: dict) -> str:
    """Classify a holder as `"alive"`, `"stale"`, `"self"`, or `"foreign"`.

    `"stale"` -- and only `"stale"` -- authorizes a reclaim. `"foreign"` (another hostname, where a
    pid says nothing) and `"self"` (this very process) are separated from `"alive"` because each
    warrants its own refusal message, not because they are treated less conservatively.
    """
    if holder["hostname"] != socket.gethostname():
        return "foreign"
    pid = holder["pid"]
    if pid == os.getpid():
        return "self"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "stale"
    except PermissionError:
        # The process exists; it simply belongs to another user. Never reclaimable.
        return "alive"
    # `OverflowError`: a number that no pid can be.
    except (OSError, OverflowError) as exc:
        raise _unreadable(path, f"its pid {pid} cannot be probed: {exc}") from exc
    return "alive"


def _reclaim(path: Path, holder_bytes: bytes) -> None:
    """Remove a lock file whose holder is gone, if it still holds the bytes that were classified.

    Re-reading immediately before the unlink keeps a reclaim from deleting a *different*, freshly
    created lock file -- the case where the stale holder's successor acquired the lock between this
    acquisition's classification and its unlink. The remaining window (between this re-read and the
    unlink itself) cannot be closed without an atomic compare-and-unlink the filesystem does not
    offer; for a single-assessor local tool contending only with its own crashed processes, that
    residual race is accepted rather than papered over with a scheme that merely hides it.
    """
    try:
        if _read_lock_file(path) != holder_bytes:
            return
        path.unlink()
    except FileNotFoundError:
        return
    except (OSError, _filesystem.PathEscape) as exc:
        raise WorkbenchError(
            code="workspace-lock-unwritable",
            message=f"cannot reclaim the stale workspace lock file {path}: {exc}",
            location=WORKSPACE_LOCK_NAME,
        ) from exc


def _create_lock_file(path: Path, payload: bytes) -> bool:
    """Try once to create the lock file exclusively; `False` if somebody else already holds it.

    The `O_CREAT | O_EXCL` open is this module's entire mutual-exclusion mechanism. The payload is
    written and `fsync`ed before the descriptor closes so a concurrent acquirer that opens the file
    a moment later sees a complete holder record rather than an empty one.
    """
    try:
        descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    except OSError as exc:
        raise WorkbenchError(
            code="workspace-lock-unwritable",
            message=f"cannot create the workspace lock file {path}: {exc}",
            location=WORKSPACE_LOCK_NAME,
        ) from exc

    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException as exc:
        # Never leave a lock file this acquisition could not finish writing: an empty one is exactly
        # the unreadable-holder state that then has to be cleared by hand.
        with contextlib.suppress(OSError):
            path.unlink()
        if isinstance(exc, OSError):
            raise WorkbenchError(
                code="workspace-lock-unwritable",
                message=f"cannot write the workspace lock file {path}: {exc}",
                location=WORKSPACE_LOCK_NAME,
            ) from exc
        raise
    return True


def _acquire(path: Path, payload: bytes, timeout_seconds: float) -> None:
    """Take the lock, waiting up to `timeout_seconds`, or raise :class:`WorkbenchError`."""
    deadline = time.monotonic() + max(float(timeout_seconds), 0.0)
    reclaims = 0

    while True:
        if _create_lock_file(path, payload):
            return

        found = _read_holder(path)
        if found is None:
            # Released while we looked; retry the create rather than report a lock nobody holds.
            reclaims += 1
            if reclaims > MAX_RECLAIM_ATTEMPTS:
                raise _locked(path, None, "it is being repeatedly created by another process")
            continue
        holder, holder_bytes = found

        state = _holder_state(path, holder)
        if state == "stale":
            reclaims += 1
            if reclaims > MAX_RECLAIM_ATTEMPTS:
                raise _locked(
                    path,
                    holder,
                    f"a stale lock was reclaimed {MAX_RECLAIM_ATTEMPTS} times and immediately "
                    "retaken; another process is contending for this workspace",
                )
            _reclaim(path, holder_bytes)
            continue
        if state == "self":
            raise _locked(
                path,
                holder,
                "it is held by this very process, so waiting cannot release it -- a workbench "
                "operation acquired the workspace lock while already holding it",
            )
        if state == "foreign":
            raise _locked(
                path,
                holder,
                "it was taken on a different host, whose process ids cannot be checked from here; "
                "remove the lock file by hand once that host is known to be finished",
            )

        if time.monotonic() >= deadline:
            raise _locked(path, holder, "that process is still running")
        time.sleep(min(LOCK_POLL_INTERVAL_SECONDS, max(deadline - time.monotonic(), 0.0)))


def _release(path: Path, payload: bytes) -> None:
    """Remove the lock file, but only while it still carries this acquisition's own bytes.

    Best-effort by design: a release that cannot remove the file must not mask whatever the locked
    body was doing (including an exception on its way out). What it must never do is remove somebody
    else's lock, which the byte comparison prevents.
    """
    try:
        if _read_lock_file(path) == payload:
            path.unlink()
    except (OSError, _filesystem.PathEscape):
        return


@contextlib.contextmanager
def acquire_workspace_lock(
    root: Union[str, Path], *, timeout_seconds: float = 0.0
) -> Iterator[Path]:
    """Hold `root`'s workspace write lock for the duration of the `with` block.

    Acquisition happens on `__enter__`, so this call by itself takes nothing::

        with acquire_workspace_lock(root):
            layout = _load_layout(root)   # load *inside* the lock -- never before it

    `timeout_seconds` is how long to wait for a *live* holder to finish; the default `0` means one
    attempt and an immediate refusal. Waiting never applies to a stale lock (reclaimed at once), to
    this process's own lock, or to a lock from another host -- none of those become acquirable by
    waiting.

    Yields the lock file's path (useful in tests and diagnostics). On exit -- normal or exceptional
    -- the lock file is removed if it still carries this acquisition's bytes, so an exception inside
    the block never leaves a workspace locked.

    Raises :class:`WorkbenchError`: `workspace-locked` (a live, self-held, or foreign holder, or
    repeated contention), `workspace-lock-unreadable` (a lock file whose holder cannot be
    established -- never reclaimed, see the module docstring), or `workspace-lock-unwritable` (the
    lock file cannot be created or removed at all, e.g. a missing or read-only workspace root).
    """
    path = workspace_lock_path(root)
    payload = _lock_payload()
    _acquire(path, payload, timeout_seconds)
    try:
        yield path
    finally:
        _release(path, payload)


def lock_holder(root: Union[str, Path]) -> Optional[dict[str, Any]]:
    """The current holder record of `root`'s lock, or `None` if the workspace is not locked.

    The read-only diagnostic behind the `lock_holder` field of `validate_workspace` and of
    `session_view_service.validate_session`: a repair refused under `workspace-locked` is only
    actionable if the assessor can find out who holds the lock. Same fail-closed contract as
    everything else here -- an unreadable lock file raises `workspace-lock-unreadable` rather than
    being reported as "unlocked" -- and **both** callers catch that, reporting an unknown holder and
    adding no issue, because whether a root is consistent must not depend on the transient runtime
    file beside it.

    Reads only: it creates nothing, so both diagnostics stay write-free by calling it.
    """
    path = workspace_lock_path(root)
    try:
        if not _filesystem.exists(path):
            return None
    except OSError as exc:
        raise _unreadable(path, f"it cannot be inspected: {exc}") from exc
    found = _read_holder(path)
    return None if found is None else found[0]
