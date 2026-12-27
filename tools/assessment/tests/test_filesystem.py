"""Tests for `tools/assessment/_filesystem.py`: one answer about a path on every Python version.

The expected answers are Python 3.9's, which the error codes were defined by. They are written out
rather than taken from `pathlib`, so that the suite asserts the same thing on each version.
The services' own suites assert the error codes that follow from them; the last section here covers
the ones no other suite does.
"""

from __future__ import annotations

import ast
import errno
import json
import os
import random
import subprocess
from pathlib import Path

import pytest

from tools.assessment import _filesystem
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._deadline import bounded
from tools.assessment.workbench import (
    audit,
    lock,
    session_manifest,
    session_service,
    storage,
    workspace,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor@example.com"

ASSESSMENT_DIR = Path(_filesystem.__file__).resolve().parent

PREDICATES = ("exists", "is_file", "is_dir", "is_symlink")

#: What each path of `tree` is: the predicates that answer yes.
ANSWERS = {
    "file": {"exists", "is_file"},
    "directory": {"exists", "is_dir"},
    "link-to-file": {"exists", "is_file", "is_symlink"},
    "link-to-directory": {"exists", "is_dir", "is_symlink"},
    "dangling": {"is_symlink"},
    "loop": {"is_symlink"},
    "absent": set(),
    "file/below": set(),
    "loop/below": set(),
    "nul\0name": set(),
    "lone\ud800surrogate": set(),
}


@pytest.fixture
def tree(tmp_path):
    root = Path(os.path.realpath(tmp_path)) / "tree"
    root.mkdir()
    (root / "file").write_text("x", encoding="utf-8")
    (root / "directory").mkdir()
    (root / "link-to-file").symlink_to("file")
    (root / "link-to-directory").symlink_to("directory")
    (root / "dangling").symlink_to("absent")
    (root / "loop").symlink_to("other")
    (root / "other").symlink_to("loop")
    return root


@pytest.fixture
def locked(tree):
    """A directory nobody may search, holding a file."""
    directory = tree / "locked"
    directory.mkdir()
    (directory / "file").write_text("x", encoding="utf-8")
    directory.chmod(0)
    yield directory
    directory.chmod(0o700)


# --------------------------------------------------------------------------
# What a path is
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ANSWERS, ids=ascii)
def test_a_path_that_can_be_asked_about_gets_an_answer(tree, name):
    path = f"{tree}/{name}"

    for spelling in (path, Path(path)):
        said_yes = {name for name in PREDICATES if getattr(_filesystem, name)(spelling)}
        assert said_yes == ANSWERS[name]


@pytest.mark.parametrize("predicate", PREDICATES)
def test_a_name_too_long_for_the_filesystem_is_an_error_and_not_a_no(tree, predicate):
    with pytest.raises(OSError) as caught:
        getattr(_filesystem, predicate)(tree / ("n" * 300))
    assert caught.value.errno == errno.ENAMETOOLONG


@pytest.mark.parametrize("predicate", PREDICATES)
def test_a_path_in_a_directory_that_may_not_be_searched_is_an_error_and_not_a_no(locked, predicate):
    with pytest.raises(PermissionError):
        getattr(_filesystem, predicate)(locked / "file")


# --------------------------------------------------------------------------
# Where a path leads
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "leads_to"),
    [
        ("file", "file"),
        ("link-to-file", "file"),
        ("link-to-directory/below", "directory/below"),
        ("link-to-directory/../file", "file"),
        ("dangling", "absent"),
        ("absent/below", "absent/below"),
        ("file/below", "file/below"),
        ("n" * 300, "n" * 300),
    ],
)
def test_a_path_resolves_whether_or_not_it_exists(tree, name, leads_to):
    assert _filesystem.resolve(tree / name) == tree / leads_to
    assert _filesystem.realpath(tree / name) == str(tree / leads_to)


def test_a_path_below_a_locked_directory_resolves(locked):
    assert _filesystem.resolve(locked / "file") == locked / "file"


@pytest.mark.parametrize(
    "name",
    [
        "loop",
        "loop/below",
        "loop/../file",
        "absent/../loop",
        "absent/../loop/../file",
        "into",
        "itself-through-absent",
        "itself-through-file",
    ],
)
def test_a_symlink_loop_does_not_resolve(tree, name):
    # `into` leads through the loop and out of it again, so its resolved path has no trace of it.
    (tree / "into").symlink_to("loop/../file")
    # To the kernel these two are a missing name and a file used as a directory, not a loop.
    (tree / "itself-through-absent").symlink_to("absent/../itself-through-absent")
    (tree / "itself-through-file").symlink_to("file/../itself-through-file")

    with pytest.raises(OSError) as caught:
        _filesystem.resolve(tree / name)
    assert caught.value.errno == errno.ELOOP


def test_a_long_chain_of_links_is_not_a_loop(tree):
    # Longer than the kernel follows (32 links on macOS, 40 on Linux), so `os.stat` answers `ELOOP`
    # for it as it does for a loop.
    target = "file"
    for number in range(50):
        (tree / f"chain-{number}").symlink_to(target)
        target = f"chain-{number}"
    with pytest.raises(OSError) as caught:
        os.stat(tree / target)
    assert caught.value.errno == errno.ELOOP

    assert _filesystem.resolve(tree / target) == tree / "file"


def test_a_relative_path_and_the_root_resolve(tree, monkeypatch):
    monkeypatch.chdir(tree / "directory")

    assert _filesystem.resolve("../link-to-file") == tree / "file"
    assert _filesystem.resolve("") == tree / "directory"
    assert _filesystem.resolve("/..") == Path("/")
    assert _filesystem.realpath("nul\0name") == f"{tree}/directory/nul\0name"


def test_a_name_no_file_can_have_does_not_resolve(tree):
    with pytest.raises(ValueError):
        _filesystem.resolve(tree / "nul\0name")


@pytest.mark.parametrize(
    ("name", "leads_to"),
    [
        ("nul\0name", "nul\0name"),
        ("link-to-directory/nul\0name", "directory/nul\0name"),
        ("nul\0name/below", "nul\0name/below"),
        ("nul\0name/../link-to-file", "file"),
        ("nul\0name/./", "nul\0name"),
    ],
    ids=ascii,
)
def test_realpath_keeps_a_name_no_file_can_have_below_its_resolved_parent(tree, name, leads_to):
    # A containment check runs on this answer, so every symlink before and after the name counts.
    assert _filesystem.realpath(f"{tree}/{name}") == f"{tree}/{leads_to}"


@pytest.mark.parametrize(
    ("name", "leads_to"),
    [
        ("loop", "loop"),
        ("loop/below", "loop/below"),
        ("loop/../link-to-file", "file"),
        ("through-loop", "file"),
        ("through-loop-and-a-directory", "directory/below"),
    ],
)
def test_realpath_follows_every_link_behind_a_loop(tree, name, leads_to):
    # Python 3.11's own stops at the loop and leaves the links behind it in its answer.
    (tree / "through-loop").symlink_to("loop/../link-to-file")
    (tree / "through-loop-and-a-directory").symlink_to("loop/../link-to-directory/below")

    assert _filesystem.realpath(tree / name) == f"{tree}/{leads_to}"


def test_realpath_walks_a_path_of_any_length(tree):
    # Deeper than the interpreter's stack, below the name and above it.
    names = "/".join(["d"] * 3000)

    path = f"{tree}/link-to-directory/{names}/nul\0name/{names}"
    assert _filesystem.realpath(path) == f"{tree}/directory/{names}/nul\0name/{names}"


# --------------------------------------------------------------------------
# Whether a path stays inside a directory
# --------------------------------------------------------------------------


def test_containment_counts_the_directory_itself(tree):
    assert _filesystem.contains(tree, tree)
    assert _filesystem.contains(tree, tree / "directory" / "below")
    assert not _filesystem.contains(tree / "directory", tree)
    # A prefix of the text is not a parent.
    assert not _filesystem.contains(tree / "direct", tree / "directory")


@pytest.mark.parametrize(
    ("name", "leads_to"),
    [
        ("", ""),
        ("file", "file"),
        ("link-to-file", "file"),
        ("link-to-directory/not-written-yet", "directory/not-written-yet"),
        ("dangling", "absent"),
        ("out-and-in", "file"),
        ("loop", "loop"),
        ("nul\0name", "nul\0name"),
    ],
    ids=ascii,
)
def test_what_stays_inside_is_resolved(tree, name, leads_to):
    (tree / "out-and-in").symlink_to("../tree/file")
    (tree.parent / "alias").symlink_to("tree")

    for base in (tree, tree.parent / "alias"):
        assert _filesystem.resolve_inside(base, f"{base}/{name}") == tree / leads_to


@pytest.mark.parametrize(
    "name",
    ["../outside", "leaves", "leaves/below", "loop/../leaves", "through-loop", "nul\0/../leaves"],
)
def test_what_leaves_is_refused(tree, name):
    (tree.parent / "outside").mkdir()
    (tree / "leaves").symlink_to("../outside")
    (tree / "through-loop").symlink_to("loop/../leaves")

    with pytest.raises(_filesystem.PathEscape, match="outside"):
        _filesystem.resolve_inside(tree, f"{tree}/{name}")


def test_a_base_behind_a_link_nobody_can_read_holds_what_is_below_it(tmp_path, unreadable_links):
    # Both paths go through the one link, so wherever it leads, they part below it.
    root = tmp_path / "real" / "root"
    (root / "directory").mkdir(parents=True)
    (tmp_path / "secret").write_text("", encoding="utf-8")
    base = tmp_path / "unreadable"
    base.symlink_to(root)
    (root / "within").symlink_to("directory")
    (root / "leaves").symlink_to("../secret")
    (root / "unreadable-too").symlink_to("../secret")
    # The kernel takes `..` from where the link leads, and the name below it is another file there.
    (root / "back").symlink_to("../unreadable/x")

    assert _filesystem.resolve_inside(base, base / "within" / "new") == base / "directory" / "new"
    for name in ("leaves", "unreadable-too", "back"):
        with pytest.raises(_filesystem.PathEscape):
            _filesystem.resolve_inside(base, base / name)


@pytest.mark.parametrize("name", ["file", "directory"])
def test_what_is_not_a_link_is_none_even_where_lstat_is_refused(tree, monkeypatch, name):
    # An ACL that denies `readattr` does that. `readlink` still answers that there is no link.
    lstat, status = os.lstat, os.stat

    def refuse(path):
        if os.path.basename(os.fspath(path)) == name:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(path))

    monkeypatch.setattr(os, "lstat", lambda path, **kwargs: refuse(path) or lstat(path, **kwargs))
    monkeypatch.setattr(os, "stat", lambda path, **kwargs: refuse(path) or status(path, **kwargs))

    assert _filesystem.resolve_inside(tree, tree / name) == tree / name
    assert _filesystem.resolve(tree / name) == tree / name


def test_a_directory_that_may_not_be_searched_is_no_escape(tmp_path, locked):
    # Nothing can be opened through it, and what is wrong with it is the reader's to report.
    assert _filesystem.resolve_inside(tmp_path, locked / "x") == locked / "x"


def test_a_link_nobody_can_read_is_not_taken_for_a_file(tree, unreadable_links):
    (tree.parent / "outside").write_text("x", encoding="utf-8")
    (tree / "unreadable").symlink_to("../outside")
    (tree / "to-unreadable").symlink_to("unreadable")

    for name in ("unreadable", "to-unreadable"):
        assert (tree / name).read_text(encoding="utf-8") == "x"
        with pytest.raises(_filesystem.PathEscape, match="unreadable"):
            _filesystem.resolve_inside(tree, tree / name)
        with pytest.raises(OSError) as caught:
            _filesystem.resolve(tree / name)
        assert caught.value.errno == errno.EACCES


@pytest.mark.parametrize("target", ["leaves", "seems-a-loop", "seems-inside"])
def test_a_file_behind_a_path_too_long_to_ask_about_is_refused(tree, target):
    # Every `next` leads one long name deeper, so the kernel arrives where no full path can be
    # asked about. A link there cannot be told from a directory by its path.
    (tree.parent / "outside").write_text("x", encoding="utf-8")
    room = os.pathconf(tree, "PC_PATH_MAX") - len(str(tree))
    length = next(length for length in range(150, 250) if room % (length + 1) > 20)
    depth = room // (length + 1) + 1
    directory = os.open(tree, os.O_RDONLY)
    for _ in range(depth):
        os.symlink("d" * length, "next", dir_fd=directory)
        os.mkdir("d" * length, dir_fd=directory)
        below = os.open("d" * length, os.O_RDONLY, dir_fd=directory)
        os.close(directory)
        directory = below
    # As deep below `short` as the walk is below `tree`, so `..` leads the two to different places.
    short = tree / "short"
    deep = short.joinpath(*["s"] * (depth + 1))
    deep.mkdir(parents=True)
    os.symlink(tree.parent / "outside", "leaves", dir_fd=directory)
    os.symlink(deep, "misread", dir_fd=directory)
    os.close(directory)
    (short / "seems-a-loop").symlink_to("../../outside")
    (short / "file").symlink_to("../../outside")
    way, back = "next/" * depth, "../" * (depth + 1)
    (tree / "leaves").symlink_to(way + "leaves")
    (tree / "seems-a-loop").symlink_to(f"{way}misread/{back}seems-a-loop")
    (tree / "seems-inside").symlink_to(f"{way}misread/{back}file")

    assert (tree / target).read_text(encoding="utf-8") == "x"
    with pytest.raises(_filesystem.PathEscape):
        _filesystem.resolve_inside(tree, tree / target)


def test_a_path_too_long_to_open_is_no_escape(tree):
    # Nothing can be opened through it, and the caller reports what the kernel says about it.
    for name in ("n" * 300, "n/" * 3000 + "file"):
        assert _filesystem.resolve_inside(tree, tree / name) == tree / name


def _names(chance: random.Random) -> str:
    return "/".join(chance.choice(["a", "b", "c", "d", "..", "."]) for _ in range(4))


def test_no_tree_of_links_leads_out_unseen(tmp_path):
    """Whatever the links are, an answer names what the kernel opens, and that is inside."""
    chance = random.Random(20261222)
    base = Path(os.path.realpath(tmp_path))
    answered = refused = 0
    for number in range(150):
        tree = base / str(number) / "root"
        for name in ("a", "b", "c"):
            (tree / name).mkdir(parents=True)
        for directory in (tree.parent, tree, tree / "a", tree / "b"):
            for name in ("a", "b", "c", "d"):
                if chance.random() < 0.6 and not os.path.lexists(directory / name):
                    (directory / name).symlink_to(_names(chance))
        for _ in range(20):
            path = f"{tree}/{_names(chance)}"
            try:
                answer = _filesystem.resolve_inside(tree, path)
            except _filesystem.PathEscape:
                refused += 1
                continue
            answered += 1
            assert answer == tree or tree in answer.parents
            if os.path.exists(answer):
                assert os.path.realpath(answer) == str(answer)
            if os.path.exists(path):
                assert os.path.samefile(path, answer)
    assert answered > 100 and refused > 100


# --------------------------------------------------------------------------
# What a file holds
# --------------------------------------------------------------------------


def test_reading_a_file_is_what_pathlib_reads(tree):
    (tree / "lines").write_bytes("a\r\nb\u00e9".encode())

    assert _filesystem.read_bytes(tree / "lines") == (tree / "lines").read_bytes()
    assert _filesystem.read_text(tree / "lines") == "a\nb\u00e9"


@pytest.mark.parametrize("name", ["nul\0name", "lone\ud800surrogate", "absent"], ids=ascii)
@pytest.mark.parametrize(
    "read", [_filesystem.read_bytes, _filesystem.read_text, _filesystem.read_named_bytes]
)
def test_a_name_no_file_can_have_is_a_file_that_is_not_there(tree, read, name):
    with pytest.raises(FileNotFoundError):
        read(tree / name)


def test_bytes_that_are_not_text_are_still_reported_as_such(tree):
    (tree / "file").write_bytes(b"\xff")

    with pytest.raises(UnicodeDecodeError):
        _filesystem.read_text(tree / "file")


def _append(path):
    with _filesystem.open_regular(path, "ab") as handle:
        handle.write(b"y")


_REGULAR_ONLY = [_filesystem.read_bytes, _filesystem.read_text, _append]


@pytest.mark.parametrize("name", ["pipe", "link-to-pipe", "/dev/null", "directory"])
@pytest.mark.parametrize("use", _REGULAR_ONLY)
def test_only_a_regular_file_is_opened(tree, use, name):
    os.mkfifo(tree / "pipe")
    (tree / "link-to-pipe").symlink_to("pipe")

    with bounded(), pytest.raises(OSError, match=r"not a regular file|Is a directory"):
        use(tree / name)


@pytest.mark.parametrize("use", _REGULAR_ONLY)
def test_a_pipe_that_takes_the_name_after_the_check_is_not_waited_on(tree, monkeypatch, use):
    # The check sees a file, and the pipe is there when the name is opened.
    os.mkfifo(tree / "pipe")
    status = os.stat

    def stale(path, **kwargs):
        return status(tree / "file" if str(path).endswith("pipe") else path, **kwargs)

    monkeypatch.setattr(os, "stat", stale)

    with bounded(), pytest.raises(OSError):
        use(tree / "pipe")


def test_a_regular_file_is_opened_as_open_does(tree):
    _append(tree / "new")
    _append(tree / "link-to-file")

    assert (tree / "new").read_bytes() == b"y" and (tree / "file").read_bytes() == b"xy"
    umask = os.umask(0)
    os.umask(umask)
    assert (tree / "new").stat().st_mode & 0o777 == 0o666 & ~umask
    with _filesystem.open_regular(tree / "file", "rb") as handle:
        assert os.get_blocking(handle.fileno())


def test_a_file_the_user_named_may_be_a_pipe(tree):
    # What `<(printf x)` gives a command.
    with subprocess.Popen(["printf", "x"], stdout=subprocess.PIPE) as writer:
        with bounded():
            assert _filesystem.read_named_bytes(f"/dev/fd/{writer.stdout.fileno()}") == b"x"

    assert _filesystem.read_named_bytes(tree / "file") == b"x"


# --------------------------------------------------------------------------
# Nobody asks `pathlib`
# --------------------------------------------------------------------------

#: The modules that ask about their own package data only.
_PACKAGE_DATA_READERS = {
    "catalog/render.py",
    "catalog_loader.py",
    "resolver.py",
    # `load_schema`, and `validate_yaml_file`, which no module of the program calls.
    "schema.py",
    "workbench/protocol/session.py",
    # `__file__` of the package itself.
    "arxml/schema_validation.py",
}


def _asks_pathlib(source: str) -> bool:
    """Whether `source` calls a predicate or `resolve` on anything but this module."""
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {*PREDICATES, "resolve"}
        and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "_filesystem")
        for node in ast.walk(ast.parse(source))
    )


def test_no_module_of_the_program_asks_pathlib_about_an_outside_path():
    asking = {
        path.relative_to(ASSESSMENT_DIR).as_posix()
        for path in ASSESSMENT_DIR.rglob("*.py")
        if "tests" not in path.relative_to(ASSESSMENT_DIR).parts
        and path.name != "_filesystem.py"
        and _asks_pathlib(path.read_text(encoding="utf-8"))
    }

    assert asking == _PACKAGE_DATA_READERS


@pytest.mark.parametrize(
    "module",
    [
        "workbench/cli/intake_commands.py",
        "workbench/commit.py",
        "workbench/frozen_bundle.py",
        "workbench/layout.py",
    ],
)
def test_containment_is_decided_by_one_check(module):
    """Every module with a directory to stay in calls the check, and none has a spelling of its own."""
    tree = ast.parse((ASSESSMENT_DIR / module).read_text(encoding="utf-8"))
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}

    assert "resolve_inside" in attributes
    assert "parents" not in attributes


#: What only this module calls: the interpreter's own answer to where a path leads, and the reads
#: that raise a bare `ValueError` for a name that no file can have.
_OWN_CALLS = {"realpath", "readlink", "read_bytes", "read_text"}


def _calls_past_the_module(source: str) -> bool:
    """Whether `source` calls one of :data:`_OWN_CALLS` on anything but this module."""
    return any(
        isinstance(node, (ast.Attribute, ast.alias))
        and (node.attr if isinstance(node, ast.Attribute) else node.name) in _OWN_CALLS
        and not (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "_filesystem"
        )
        for node in ast.walk(ast.parse(source))
    )


def test_no_module_of_the_program_resolves_or_reads_an_outside_path_itself():
    past = {
        path.relative_to(ASSESSMENT_DIR).as_posix()
        for path in ASSESSMENT_DIR.rglob("*.py")
        if "tests" not in path.relative_to(ASSESSMENT_DIR).parts
        and path.name != "_filesystem.py"
        and _calls_past_the_module(path.read_text(encoding="utf-8"))
    }

    # Each of the three reads its own package data.
    assert past == {"resolver.py", "schema.py", "workbench/protocol/session.py"}


def _opens_whatever_is_there(source: str) -> bool:
    """Whether `source` calls `open` without `_filesystem.regular_only`, `os.open` aside."""
    return any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "open")
            or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "open"
                and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "os")
            )
        )
        and not any(
            keyword.arg == "opener" and ast.unparse(keyword.value) == "_filesystem.regular_only"
            for keyword in node.keywords
        )
        for node in ast.walk(ast.parse(source))
    )


def test_no_module_of_the_program_opens_what_may_be_a_pipe():
    opening = {
        path.relative_to(ASSESSMENT_DIR).as_posix()
        for path in ASSESSMENT_DIR.rglob("*.py")
        if "tests" not in path.relative_to(ASSESSMENT_DIR).parts
        and path.name != "_filesystem.py"
        and _opens_whatever_is_there(path.read_text(encoding="utf-8"))
    }

    assert opening <= _PACKAGE_DATA_READERS


def test_the_scan_sees_what_it_looks_for():
    assert _opens_whatever_is_there("open(path)")
    assert _opens_whatever_is_there("path.open('ab')")
    assert not _opens_whatever_is_there("open(path, 'rb', opener=_filesystem.regular_only)")
    assert _asks_pathlib("Path(root).exists()")
    assert _asks_pathlib("(root / name).is_file()")
    assert not _asks_pathlib("_filesystem.exists(root)")
    assert _calls_past_the_module("os.path.realpath(root)")
    assert _calls_past_the_module("from os.path import realpath")
    assert _calls_past_the_module("path.read_bytes()")
    assert not _calls_past_the_module("_filesystem.realpath(root)")


# --------------------------------------------------------------------------
# The error codes that follow
# --------------------------------------------------------------------------


def _codes(result):
    return [issue.code for issue in result.issues]


def _track(root: Path, name: str, path: str) -> None:
    """Add an `objects` entry to `root`'s manifest by hand, as an edited file would have it."""
    import yaml

    manifest_path = root / workspace.WORKSPACE_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"][name] = path
    manifest_path.write_text(yaml.safe_dump(manifest), encoding="utf-8")


def test_a_tracked_path_holding_a_nul_is_a_missing_object(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    _track(root, "sut_profile", "intake/nul\0name.json")

    assert _codes(workspace.validate_workspace(root)) == ["missing-tracked-object"]


def test_a_tracked_path_holding_a_nul_is_still_checked_for_an_escape(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    (tmp_path / "elsewhere").mkdir()
    (root / "leaves").symlink_to(tmp_path / "elsewhere")
    _track(root, "sut_profile", "leaves/nul\0name.json")

    assert _codes(workspace.validate_workspace(root)) == ["workspace-path-escape"]


@pytest.mark.parametrize("command", ["intake", "scope"])
def test_a_content_address_holding_a_nul_is_an_unreadable_object(tmp_path, capsys, command):
    # `missing-tracked-object` is what `workspace validate` says; these two read the object.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)
    _track(root, "sut_profile", f"intake/nul\0name-{'0' * 64}.json")

    assert cli_main.main(["-w", str(root), "--format", "json", command, "show"]) == 1
    issues = json.loads(capsys.readouterr().out)["issues"]
    assert [issue["code"] for issue in issues] == ["object-unreadable"]


@pytest.mark.parametrize(
    "read",
    [
        storage.read_content_addressed_object,
        storage.read_file_object,
        storage.read_source_bytes,
    ],
)
def test_every_read_of_an_object_reports_a_name_no_file_can_have(tmp_path, read):
    for name in ("nul\0name", "lone\ud800surrogate"):
        with pytest.raises(WorkbenchError) as caught:
            read(tmp_path / f"{name}-{'0' * 64}.json")
        assert caught.value.code == "object-unreadable"


def test_a_root_no_file_can_be_named_by_is_not_a_workspace():
    with pytest.raises(WorkbenchError) as caught:
        workspace._load_layout("nul\0name")
    assert caught.value.code == "workspace-not-found"
    with pytest.raises(WorkbenchError) as caught:
        session_manifest._load_layout("nul\0name")
    assert caught.value.code == "session-not-found"


def test_a_root_in_a_directory_that_may_not_be_searched_is_invalid_and_not_missing(locked):
    root = locked / "workspace"

    assert workspace.missing_workspace_issue(root, purpose="").code == "workspace-root-invalid"
    assert _codes(workspace.init_workspace(root, actor=ACTOR)) == ["workspace-root-invalid"]
    assert _codes(session_service.open_session(root, actor=ACTOR, confirmed=True)) == [
        "session-root-invalid"
    ]


@pytest.mark.parametrize("kind", ["not searched", "a manifest it cannot ask about"])
def test_a_root_that_cannot_be_inspected_is_not_initialized(tree, locked, kind):
    root = locked
    if kind != "not searched":
        root = tree / "directory"
        for name in ("workspace.yaml", "session.yaml"):
            (root / name).symlink_to("a" * 300)

    assert _codes(workspace.init_workspace(root, actor=ACTOR)) == ["workspace-root-invalid"]
    session = session_service.init_session(root, from_frozen=tree, actor=ACTOR)
    assert _codes(session) == ["session-root-invalid"]


def test_a_log_and_a_lock_that_cannot_be_inspected_are_not_taken_for_absent(locked):
    # An empty log would say that nothing was ever recorded, and no lock that nobody writes here.
    assert _codes(audit.read_audit_log(locked)) == ["audit-log-unreadable"]
    with pytest.raises(WorkbenchError) as caught:
        lock.lock_holder(locked)
    assert caught.value.code == "workspace-lock-unreadable"
