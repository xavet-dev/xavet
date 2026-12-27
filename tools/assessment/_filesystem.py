"""Shared path questions for `tools.assessment`-internal modules, with one answer on every Python.

`pathlib` changed its answers between the Python versions this project supports, and the workbench
branches on them:

- `Path.exists()`, `is_file()`, `is_dir()` and `is_symlink()` raise `OSError` up to Python 3.13 for
  a path the filesystem cannot be asked about -- a component that is too long, a directory that may
  not be searched. Python 3.14 answers `False`, which is also the answer for a path that is not
  there, so a root that cannot be inspected would be reported as a missing one.
- `Path.resolve()` raises `RuntimeError` for a symlink loop up to Python 3.12. From 3.13 on it
  returns the path of the loop, as if it named a file.
- `os.path.realpath()` returned a path holding a NUL as it stands up to Python 3.9, and raises
  `ValueError` on 3.11 and 3.14. An `objects` entry of a hand-edited manifest can hold one.
- `os.path.realpath()` gives up at a symlink loop on Python 3.11, and no longer on 3.14: the links
  behind the loop stay in its answer, so a containment check on that answer passes a link that
  leads out.

The functions here give the answers of Python 3.9, except for that last one: it was the oldest
supported version when the error codes were defined. They ask the operating system themselves,
because its answers did not change. Program code uses them for every path that is not package data,
which `test_filesystem.py` enforces. `resolve_inside` is the one containment check.

`read_bytes` and `read_text` are how a file is read that somebody else may have put there, and they
read regular files only: a named pipe would keep the command waiting for a writer that never comes.
`read_named_bytes` is for a file the user named, which may well be the pipe of a `<(...)`.

A leaf helper of the kind `_atomic_write.py` is, and for its reason: `arxml/`, `compare/` and
`workbench/` need the same rule, and none of them may import another for it. The exception is the
caller's to translate, into its own error code.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import IO, Any, Optional, Union

PathLike = Union[str, Path]

#: The errors that mean "nothing is there": no such name, a file where a directory is needed, and a
#: symlink loop, which leads nowhere. Every other error means that the question was not answered.
#: `pathlib` has `EBADF` here too on Python 3.11, but no call on a path can produce it.
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})


def _status(path: PathLike, *, follow_symlinks: bool = True) -> Optional[os.stat_result]:
    """What `path` is, or `None` when nothing is there. Raises `OSError` when that is unknown."""
    try:
        return os.stat(path, follow_symlinks=follow_symlinks)
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS:
            return None
        raise
    except ValueError:
        # A NUL, or a character the filesystem's encoding has no bytes for: no file has such a name.
        return None


def exists(path: PathLike) -> bool:
    """Whether anything is at `path`, symlinks followed. Raises `OSError` when that is unknown."""
    return _status(path) is not None


def is_file(path: PathLike) -> bool:
    """Whether `path` is a regular file, links followed. Raises `OSError` when that is unknown."""
    status = _status(path)
    return status is not None and stat.S_ISREG(status.st_mode)


def is_dir(path: PathLike) -> bool:
    """Whether `path` is a directory, symlinks followed. Raises `OSError` when that is unknown."""
    status = _status(path)
    return status is not None and stat.S_ISDIR(status.st_mode)


def is_symlink(path: PathLike) -> bool:
    """Whether `path` itself is a symlink. Raises `OSError` when that is unknown."""
    status = _status(path, follow_symlinks=False)
    return status is not None and stat.S_ISLNK(status.st_mode)


def _follow(path: PathLike) -> tuple[str, list[Exception]]:
    """Where `path` leads, and each reason why that is not certain, in the order they were met.

    The walk is this module's own, for the reasons in its docstring. It goes on after a reason: a
    link that leads back to itself, one that cannot be read, and a name that no file can have each
    stand for themselves. Every other part of the answer was asked about and is not a link.

    The kernel walks from link to link and never needs the whole path, so it can open a file whose
    path is too long for this module to ask about. That is a reason too.
    """
    text = str(path)
    current = "" if text.startswith(os.sep) else os.getcwd().rstrip(os.sep)
    # The names still to walk, the next one last. A `Path` stands for the end of a link's target.
    pending: list[Union[str, Path]] = list(reversed(text.split(os.sep)))
    # Where each link met so far leads, and `None` while its target is still being walked.
    links: dict[str, Optional[str]] = {}
    unread: set[str] = set()
    doubts: list[Exception] = []
    too_long: Optional[str] = None
    while pending:
        name = pending.pop()
        if isinstance(name, Path):
            links[str(name)] = current
            continue
        if name in ("", os.curdir):
            continue
        if name == os.pardir:
            if current in unread:
                # The parent of what the link leads to, which is not the parent of the link.
                doubts.append(_unread(current + os.sep + name))
            current = current.rpartition(os.sep)[0]
            continue
        entry = current + os.sep + name
        if entry in links:
            known = links[entry]
            if known is None:
                doubts.append(OSError(errno.ELOOP, os.strerror(errno.ELOOP), entry))
            current = entry if known is None else known
            continue
        try:
            target = os.readlink(entry)
        except (OSError, ValueError) as exc:
            # Not a link, not there, or not a name: it stands for itself.
            if isinstance(exc, ValueError):
                doubts.append(exc)
            elif exc.errno == errno.ENAMETOOLONG:
                too_long = too_long or entry
            elif exc.errno != errno.EINVAL and _may_be_a_link(entry):
                doubts.append(_unread(entry))
                unread.add(entry)
            current = entry
            continue
        links[entry] = None
        pending.append(Path(entry))
        pending.extend(reversed(target.split(os.sep)))
        if target.startswith(os.sep):
            current = ""
    if too_long is not None and _can_be_opened(text):
        doubts.append(OSError(errno.ENAMETOOLONG, os.strerror(errno.ENAMETOOLONG), too_long))
    return current or os.sep, doubts


def _unread(entry: str) -> OSError:
    """The error for an `entry` that the kernel may follow and this module cannot."""
    return OSError(errno.EACCES, "cannot tell where a path leads", entry)


def _may_be_a_link(entry: str) -> bool:
    """Whether an `entry` that could not be read as a link may still be one.

    An ACL can hide from `lstat` too what the kernel goes on following. Then only the directory
    counts: where it may not be searched, the kernel does not get past the entry either.
    """
    try:
        return is_symlink(entry)
    except OSError:
        return os.access(os.path.dirname(entry), os.X_OK)


def _can_be_opened(path: str) -> bool:
    try:
        return _status(path) is not None
    except OSError:
        return False


def resolve(path: PathLike) -> Path:
    """`path` made absolute with every symlink followed. It does not have to exist.

    Raises `OSError` for a symlink loop (`ELOOP`) and for a link that the kernel follows and nobody
    can read (`EACCES`), and `ValueError` for a path holding a NUL.

    `Path.resolve` does not report a loop from Python 3.13 on, and nothing it returns shows one
    reliably: a link that leads back to itself through a missing name is `ENOENT` to the kernel.
    """
    resolved, doubts = _follow(path)
    if doubts:
        raise doubts[0]
    return Path(resolved)


def realpath(path: PathLike) -> str:
    """`resolve` for a path that is compared or shown: what cannot be followed stands for itself.

    That is a link in a loop, a link that cannot be read, and a name that no file can have. Whether
    a path stays inside a directory is :func:`resolve_inside`'s to answer.
    """
    return _follow(path)[0]


class PathEscape(ValueError):
    """A path that leaves the directory it has to stay in. The text goes after the path's name."""


def contains(base: Path, path: Path) -> bool:
    """Whether `path` is `base` or below it. Both are resolved already: this follows nothing."""
    return path == base or base in path.parents


def resolve_inside(base: PathLike, path: PathLike) -> Path:
    """`path` resolved, which is the directory `base` or below it, or :class:`PathEscape`.

    **The one containment check.** Nothing has to exist, and a loop is no escape, because nothing
    can be opened through one. A link that cannot be read is refused: the kernel may follow it, and
    nobody can say where to. The exception is one that `base` itself goes through: wherever that
    leads, what is below it for `path` is below it for `base`. So a `base` that is itself part of
    what is checked, like `frozen/`, has to be held against the root first.
    """
    base_real = Path(realpath(base))
    text, doubts = _follow(path)
    for doubt in doubts:
        if isinstance(doubt, OSError) and doubt.errno != errno.ELOOP:
            if doubt.errno == errno.EACCES and contains(Path(doubt.filename), base_real):
                continue
            raise PathEscape(
                f"passes {doubt.filename}, and where that leads cannot be read, so it cannot be "
                f"shown to stay inside {base_real}"
            )
    resolved = Path(text)
    if not contains(base_real, resolved):
        raise PathEscape(f"resolves to {resolved}, outside {base_real}")
    return resolved


def regular_only(path: str, flags: int) -> int:
    """An `opener` for `open()` that refuses, with an `OSError`, all but a regular file.

    It never waits. The kind is asked about first, because opening a device can already do something,
    and once more about what was opened, because another file can have taken the name in between.
    That is why the open itself must not block: a pipe without a writer blocks right there.
    """
    try:
        status = os.stat(path)
    except OSError:
        pass  # The open says what is wrong, or the second look does.
    else:
        _refuse_irregular(status, path)
    descriptor = os.open(path, flags | os.O_NONBLOCK | os.O_NOCTTY, 0o666)
    try:
        _refuse_irregular(os.fstat(descriptor), path)
        os.set_blocking(descriptor, True)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _refuse_irregular(status: os.stat_result, path: str) -> None:
    if stat.S_ISDIR(status.st_mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), path)
    if not stat.S_ISREG(status.st_mode):
        raise OSError(errno.EINVAL, "not a regular file", path)


def open_regular(path: PathLike, mode: str, *, encoding: Optional[str] = None) -> IO[Any]:
    """`open()` for a regular file. A name that no file can have is a file that is not there."""
    try:
        return open(path, mode, encoding=encoding, opener=regular_only)
    except ValueError as exc:
        raise _not_there(path) from exc


def read_bytes(path: PathLike) -> bytes:
    """The bytes of the regular file at `path`."""
    with open_regular(path, "rb") as handle:
        return handle.read()


def read_text(path: PathLike) -> str:
    """The text of the regular file at `path`, as `Path.read_text` reads UTF-8."""
    with open_regular(path, "r", encoding="utf-8") as handle:
        return handle.read()


def read_named_bytes(path: PathLike) -> bytes:
    """The bytes of a file the user named on the command line, which may be a pipe.

    For nothing that a workspace, a session or a directory of documents holds: see
    :func:`read_bytes`.
    """
    try:
        return Path(path).read_bytes()
    except ValueError as exc:
        raise _not_there(path) from exc


def _not_there(path: PathLike) -> FileNotFoundError:
    return FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
