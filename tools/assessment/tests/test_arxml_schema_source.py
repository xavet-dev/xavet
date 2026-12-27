"""Trusted schema resolution and the import closure.

Four families of assertion, and each exists because the obvious implementation of its subject is
wrong in a way a green suite would not show.

* **Trusted configuration only.** A schema directory comes from an explicit argument or a
  `XAVET_ARXML_SCHEMA_*` environment variable and from nowhere else -- never a workspace file, a SUT
  profile or anything derived from assessed content (the service executable path follows the same
  rule, for the same reason). Asserted twice: as a source scan, so the module cannot even *name* a
  workspace, and behaviourally, against a workspace deliberately poisoned with a schema directory it
  would love the resolver to notice.
* **Declared, never inferred.** Entry, release and source label are each an explicit argument or
  their own environment variable. A directory holding two schemas with no entry named blocks rather
  than picking whichever sorts first, because a default here would fabricate provenance -- `valid`
  means *valid against the release the operator named*, and nothing weaker may be recorded as that.
* **A closure, not a file.** Digests cover every file the entry transitively reaches, keyed by path
  **relative to the schema directory** rather than by basename: a real release nests, two imported
  files can both be called `types.xsd`, and a basename-keyed map would silently drop one while the
  record went on claiming to be complete. Containment is enforced after symlink resolution, and an
  import that escapes, is missing, or names an http URL is `blocked` / `schema-incomplete` -- never a
  partial closure, and never a fetch.
* **The licensing rule, as an allowlist.** This task commits `.xsd` files, so "no `.xsd` is tracked"
  would be self-contradictory. The rule is: no `.xsd` is tracked **by git** outside
  `tools/assessment/fixtures/arxml/schema/`, and every one inside it is under 16 KiB and carries the
  project-authored marker. Tracked rather than present on disk, so an operator's gitignored local
  copy of a licensed schema inside the checkout stays workable while `git add` of one turns the build
  red; the size cap is what makes smuggling a megabyte-scale AUTOSAR schema into the allowlist
  impossible by accident.

The fixture schemas are **ours**. Nothing here is derived from an AUTOSAR artifact: they are tiny,
project-authored XSDs whose only job is to have a closure with the shapes above, which is what lets
tasks 3-6 be testable without the licensed schema ever existing on the machine.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import importlib
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tools.assessment.arxml import loading, schema_source
from tools.assessment.arxml.schema_source import SchemaSource, resolve_schema_source
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_doubles import BlockXmlschema as _BlockXmlschema

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "schema"
SCHEMA_SOURCE_MODULE = ASSESSMENT_DIR / "arxml" / "schema_source.py"

#: The single allowlisted location for a tracked `.xsd`, repo-relative and POSIX-separated.
ALLOWLIST_PREFIX = "tools/assessment/fixtures/arxml/schema/"

#: The one path inside this checkout an operator may keep a licensed schema at, promised ignored by
#: `README.md`. Repo-relative and without the leading slash `.gitignore` anchors it with, because that
#: is the shape `git check-ignore` takes.
IGNORED_SCHEMA_DIR = "reference/schemas"

#: A tracked neighbour under the same top-level directory, so the ignore assertion above is shown to
#: be about the rule rather than about `reference/` as a whole.
REFERENCE_ARXML = "reference/epb/arch/Epb_ConfigI_authored.arxml"

#: The cap that makes the allowlist unusable as a hiding place. The AUTOSAR schema is megabytes; a
#: fixture that needs more than this is not a fixture.
MAX_FIXTURE_SCHEMA_BYTES = 16 * 1024

#: The marker every allowlisted `.xsd` carries on its first line. Stated in full rather than as a
#: substring of convenience: what it asserts is provenance, and a marker that could be satisfied by
#: the word "fixture" appearing anywhere would assert nothing.
PROJECT_AUTHORED_MARKER = "XAVET project-authored fixture"

#: One operator declaration, reused by every resolution below. Never defaulted by the module under
#: test -- that is the point of half these tests.
DECLARED = {
    "release": "XAVET fixture release 1",
    "source_label": "project-authored fixture schema, not licensed content",
}


def _fixture_dir(name: str) -> Path:
    return SCHEMA_FIXTURE_DIR / name


def _resolve(schema_dir, entry, **overrides):
    """`resolve_schema_source` with the operator declaration supplied, and no ambient environment.

    `environ={}` on purpose: a test that let the real environment through would pass or fail
    depending on whether the developer running it happens to have a licensed schema configured.
    """
    arguments = {**DECLARED, **overrides}
    return resolve_schema_source(schema_dir=schema_dir, entry=entry, environ={}, **arguments)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# The `xsd` extra: optional, and the package works without it.
# --------------------------------------------------------------------------


def _pyproject() -> str:
    return (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_the_validator_arrives_as_an_optional_extra_and_not_as_a_core_dependency():
    """The default install, the wheel contract and CI stay exactly as they are.

    That is what makes `blocked` exercised on every CI run rather than on none: CI has neither
    schema nor validator, so the path the roadmap requires (`blocked`, never a silent skip) is the
    one it takes.
    """
    text = _pyproject()
    core = text.split("[project.optional-dependencies]", 1)[0]

    assert "xmlschema" not in core, "xmlschema must not be a core dependency"
    assert "xsd = [" in text
    extras = text.split("[project.optional-dependencies]", 1)[1].split("\n[", 1)[0]
    assert "xmlschema" in extras
    # And the pinned development environment does not install it either, so a local run sees the
    # same absence CI does unless the operator opted in.
    lock = (REPO_ROOT / "requirements-dev.lock").read_text(encoding="utf-8")
    assert "xmlschema" not in lock.lower()


def test_the_arxml_package_imports_and_resolves_cleanly_without_xmlschema(monkeypatch):
    monkeypatch.setattr(sys, "meta_path", [_BlockXmlschema(), *sys.meta_path])
    for name in [
        name
        for name in sys.modules
        if name == "tools.assessment.arxml" or name.startswith("tools.assessment.arxml.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delitem(sys.modules, "xmlschema", raising=False)

    module = importlib.import_module("tools.assessment.arxml.schema_source")
    resolution = module.resolve_schema_source(
        schema_dir=_fixture_dir("self-contained"),
        entry="root.xsd",
        environ={},
        **DECLARED,
    )

    assert resolution.reason is None
    assert set(resolution.schema.closure_digests) == {"root.xsd"}
    assert "xmlschema" not in sys.modules
    with pytest.raises(ImportError):
        importlib.import_module("xmlschema")


def test_schema_source_imports_no_validator_at_all():
    """Closure resolution is this project's own walk over `schemaLocation`, not a library's.

    Deliberate: the closure is what the *record* pins, so it must be resolved identically whether or
    not the optional extra is installed. A closure computed by the validator would be unavailable in
    precisely the `validator-unavailable` case whose schema block the record still has to carry.
    """
    tree = ast.parse(SCHEMA_SOURCE_MODULE.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".", 1)[0])

    assert "xmlschema" not in roots


# --------------------------------------------------------------------------
# The licensing rule, as an allowlist rather than a blanket ban.
# --------------------------------------------------------------------------


def _licensing_violations(entries) -> dict:
    """Which allowlist rule each `(path, byte_count, text)` entry breaks, if any.

    A predicate rather than an inline loop so the non-vacuity test below drives the real mechanism
    over synthetic entries instead of restating its literals.
    """
    outside = [path for path, _size, _text in entries if not path.startswith(ALLOWLIST_PREFIX)]
    oversized = [
        path
        for path, size, _text in entries
        if path.startswith(ALLOWLIST_PREFIX) and size > MAX_FIXTURE_SCHEMA_BYTES
    ]
    unmarked = [
        path
        for path, _size, text in entries
        if path.startswith(ALLOWLIST_PREFIX)
        and PROJECT_AUTHORED_MARKER not in text.split("\n", 1)[0]
    ]
    return {
        name: sorted(values)
        for name, values in (
            ("tracked_outside_the_allowlist", outside),
            ("oversized_inside_the_allowlist", oversized),
            ("unmarked_inside_the_allowlist", unmarked),
        )
        if values
    }


def _is_schema_path(name: str) -> bool:
    """Whether `name` is an `.xsd` path, however its extension happens to be cased.

    Case-insensitive on purpose, and matched here rather than by a git pathspec: pathspecs are
    case-sensitive by default, so a tracked `AUTOSAR_00051.XSD` would be invisible to this guard --
    while the workflow scan that enforces the *same* licensing rule
    (`test_reference_validation_currency.py`) already lowercases. Two halves of one rule disagreeing
    is exactly the drift the allowlist exists to prevent, and the half that misses is this one.
    """
    return name.lower().endswith(".xsd")


def _tracked_xsd_entries():
    listing = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z"],
        capture_output=True,
        check=True,
        text=True,
    )
    paths = [name for name in listing.stdout.split("\0") if name and _is_schema_path(name)]
    return [
        (path, (REPO_ROOT / path).stat().st_size, (REPO_ROOT / path).read_text(encoding="utf-8"))
        for path in paths
    ]


def test_the_documented_schema_directory_is_really_ignored_by_git():
    """The allowlist guard fires *after* `git add`; this one keeps the add from being easy.

    `README.md` tells the operator that a licensed schema may live inside the checkout at
    `/reference/schemas/` because that path is ignored. That promise is a line in
    `.gitignore` and nothing else -- delete it and every existing test still passes, while
    `git add -A` in an operator's checkout starts staging megabytes of licensed AUTOSAR content.
    So the rule is asserted against `git check-ignore` itself, and the document that makes the
    promise is asserted to still name the same path, so the repository and its documentation cannot
    drift apart in either direction.
    """
    probe = f"{IGNORED_SCHEMA_DIR}/R22-11/AUTOSAR_00051.xsd"

    # `--no-index` asks about the rule rather than about the current index, which is the property
    # the document promises: it holds for a file that does not exist yet.
    covered = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-v", "--no-index", probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert covered.returncode == 0, f"{probe} is not ignored: {covered.stdout}{covered.stderr}"
    assert ".gitignore" in covered.stdout

    # Non-vacuous: `check-ignore` is not simply agreeing to everything under `reference/`.
    tracked_neighbour = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-v", "--no-index", REFERENCE_ARXML],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tracked_neighbour.returncode == 1, tracked_neighbour.stdout

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert f"/{IGNORED_SCHEMA_DIR}/" in readme


def test_no_licensed_schema_can_be_tracked_by_git_outside_the_allowlist():
    """`git ls-files`, not a filesystem walk, and that is the whole design of the guard.

    The operator's own licensed schema may sit anywhere on their machine -- including, gitignored,
    inside this checkout, which is how task 7 is actually run. What must never happen is `git add`
    of one. So the guard judges *the repository*, and a working directory is free to hold whatever
    the operator's licence permits them to hold.
    """
    entries = _tracked_xsd_entries()

    assert _licensing_violations(entries) == {}
    # Non-vacuous: the listing really did enumerate this task's fixtures.
    tracked = {path for path, _size, _text in entries}
    assert f"{ALLOWLIST_PREFIX}self-contained/root.xsd" in tracked
    assert len(tracked) >= 12


def test_the_licensing_guard_still_rejects_each_way_of_breaking_it():
    """Non-vacuity for all three halves: a tracked `.xsd` outside the allowlist, an oversized one
    inside it, and one inside it without the marker are each rejected, and the guard is not simply
    refusing everything."""
    marked = f"<!-- {PROJECT_AUTHORED_MARKER}; not licensed content. -->\n<xs:schema/>\n"

    assert _licensing_violations([("reference/epb/arch/AUTOSAR_00051.xsd", 100, marked)]) == {
        "tracked_outside_the_allowlist": ["reference/epb/arch/AUTOSAR_00051.xsd"]
    }
    assert _licensing_violations(
        [(f"{ALLOWLIST_PREFIX}smuggled.xsd", MAX_FIXTURE_SCHEMA_BYTES + 1, marked)]
    ) == {"oversized_inside_the_allowlist": [f"{ALLOWLIST_PREFIX}smuggled.xsd"]}
    assert _licensing_violations([(f"{ALLOWLIST_PREFIX}unmarked.xsd", 100, "<xs:schema/>\n")]) == {
        "unmarked_inside_the_allowlist": [f"{ALLOWLIST_PREFIX}unmarked.xsd"]
    }
    # An uppercase extension is the same file to a filesystem and to a licence, and the scan that
    # feeds this predicate has to see it: a git pathspec of `*.xsd` would not.
    assert _is_schema_path("reference/schemas/R22-11/AUTOSAR_00051.XSD")
    assert _is_schema_path("a/b/Types.Xsd")
    assert not _is_schema_path("tools/assessment/schemas/arxml-schema-validation.schema.json")
    assert _licensing_violations([("reference/epb/arch/AUTOSAR_00051.XSD", 100, marked)]) == {
        "tracked_outside_the_allowlist": ["reference/epb/arch/AUTOSAR_00051.XSD"]
    }
    # A marker that appears somewhere lower down does not count: the claim is a first-line one.
    assert _licensing_violations(
        [
            (
                f"{ALLOWLIST_PREFIX}buried.xsd",
                100,
                f"<xs:schema/>\n<!-- {PROJECT_AUTHORED_MARKER} -->",
            )
        ]
    ) == {"unmarked_inside_the_allowlist": [f"{ALLOWLIST_PREFIX}buried.xsd"]}
    # And the real thing passes.
    assert _licensing_violations([(f"{ALLOWLIST_PREFIX}ok.xsd", 100, marked)]) == {}


def test_every_allowlisted_fixture_is_a_schema_this_project_wrote():
    """Stated against the files on disk as well as against the tracked set, so a fixture added and
    not yet committed is held to the same rule the commit would be."""
    present = sorted(SCHEMA_FIXTURE_DIR.rglob("*.xsd"))

    assert present, "the allowlisted fixture directory is empty"
    for path in present:
        text = path.read_text(encoding="utf-8")
        assert path.stat().st_size <= MAX_FIXTURE_SCHEMA_BYTES, path
        assert PROJECT_AUTHORED_MARKER in text.split("\n", 1)[0], path
        # Nothing here is derived from an AUTOSAR artifact, and nothing claims to be one.
        assert "autosar.org" not in text.lower(), path


# --------------------------------------------------------------------------
# The closure: every resolved file, keyed by a path relative to the directory.
# --------------------------------------------------------------------------


def test_a_self_contained_schema_resolves_to_a_one_member_closure():
    directory = _fixture_dir("self-contained")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason is None
    assert resolution.detail is None
    assert isinstance(resolution.schema, SchemaSource)
    assert resolution.schema.entry == "root.xsd"
    assert resolution.schema.release == DECLARED["release"]
    assert resolution.schema.source_label == DECLARED["source_label"]
    assert resolution.schema.closure_digests == {"root.xsd": _sha256(directory / "root.xsd")}


def test_the_closure_covers_every_imported_file_not_the_entry_alone():
    directory = _fixture_dir("sibling-import")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason is None
    assert resolution.schema.closure_digests == {
        "root.xsd": _sha256(directory / "root.xsd"),
        "types.xsd": _sha256(directory / "types.xsd"),
    }


def test_two_same_named_files_in_different_subdirectories_yield_two_digest_keys():
    """The reason the map is keyed by relative path and not by basename.

    A basename-keyed map would hold one `types.xsd` here, silently dropping the other while the
    record went on claiming the closure was complete -- the worst available failure, because it is
    invisible in the artifact that exists to make the run reproducible.
    """
    directory = _fixture_dir("same-basename")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason is None
    digests = resolution.schema.closure_digests
    assert set(digests) == {"root.xsd", "a/types.xsd", "b/types.xsd"}
    assert len(digests) == 3
    assert digests["a/types.xsd"] != digests["b/types.xsd"]
    assert digests["a/types.xsd"] == _sha256(directory / "a" / "types.xsd")
    assert digests["b/types.xsd"] == _sha256(directory / "b" / "types.xsd")
    # Keyed by something unique by construction: as many keys as files resolved.
    assert len({Path(key).name for key in digests}) == 2


def test_an_entry_below_the_directory_root_is_nameable_and_resolves():
    """A real release nests, and the entry may itself live in a subdirectory. Its own import reaches
    through a parent segment and still lands inside the named directory, which is legitimate."""
    directory = _fixture_dir("nested-entry")

    resolution = _resolve(directory, "common/entry.xsd")

    assert resolution.reason is None
    assert resolution.schema.entry == "common/entry.xsd"
    assert set(resolution.schema.closure_digests) == {
        "common/entry.xsd",
        "shared/types.xsd",
    }


def test_closure_keys_are_normalized_relative_posix_paths():
    resolution = _resolve(_fixture_dir("nested-entry"), "./common/entry.xsd")

    assert resolution.reason is None
    assert resolution.schema.entry == "common/entry.xsd"
    for key in resolution.schema.closure_digests:
        assert not key.startswith("/"), key
        assert "\\" not in key, key
        assert ".." not in Path(key).parts and "." not in Path(key).parts, key


def test_every_closure_digest_is_the_files_sha256():
    directory = _fixture_dir("same-basename")

    resolution = _resolve(directory, "root.xsd")

    for key, digest in resolution.schema.closure_digests.items():
        assert digest == _sha256(directory / key), key
        assert len(digest) == 64


def test_resolution_reads_only_files_inside_the_named_directory(monkeypatch):
    """The other half of "a closure, not a directory": what was digested is exactly what was read."""
    directory = _fixture_dir("same-basename").resolve()
    opened = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        opened.append(Path(str(file)).resolve())
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason is None
    assert opened, "the resolver read nothing at all"
    for path in opened:
        assert directory in path.parents, path


# --------------------------------------------------------------------------
# Containment, and the three ways a closure fails to resolve.
# --------------------------------------------------------------------------


def test_an_import_resolving_outside_the_directory_blocks_and_digests_nothing():
    resolution = _resolve(_fixture_dir("escaping-import"), "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema is not None
    assert resolution.schema.closure_digests == {}
    # The operator's declaration survives: losing it because the closure failed would discard the
    # provenance the record exists to hold.
    assert resolution.schema.release == DECLARED["release"]
    assert resolution.schema.source_label == DECLARED["source_label"]
    assert resolution.schema.entry == "root.xsd"


def test_a_member_whose_real_path_escapes_the_directory_after_symlink_resolution_blocks(tmp_path):
    """Containment is judged on the **real** path. A symlink inside the directory pointing out of it
    is precisely the case a `startswith` on the unresolved path would wave through."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "types.xsd").write_text(
        (_fixture_dir("sibling-import") / "types.xsd").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        (_fixture_dir("sibling-import") / "root.xsd").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (directory / "types.xsd").symlink_to(outside / "types.xsd")

    # Non-vacuity for the fixture itself: the symlink really does resolve to a readable schema, so
    # the refusal is the containment rule's decision rather than a failed lookup wearing its name.
    assert (directory / "types.xsd").read_text(encoding="utf-8").startswith("<!--")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema.closure_digests == {}


def test_a_closure_member_that_is_a_symlink_loop_blocks_rather_than_raising(tmp_path):
    """`Path.resolve()` answers a symlink cycle with `RuntimeError`, not `OSError`, up to Python
    3.12, and does not refuse it at all from 3.13 on.

    A guard naming only `OSError` therefore let that exception out of the containment check, out of
    the closure walk, and out of `validate_documents` -- which the module docstring says never
    raises for anything it cannot satisfy. The `RuntimeError`'s own message quotes the absolute path
    it gave up on, so the failure also printed the operator's filesystem.
    """
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        (_fixture_dir("sibling-import") / "root.xsd").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # `root.xsd` imports `types.xsd`; here that member is a cycle rather than a file.
    (directory / "types.xsd").symlink_to(directory / "loop.xsd")
    (directory / "loop.xsd").symlink_to(directory / "types.xsd")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema.closure_digests == {}
    assert str(tmp_path) not in (resolution.detail or "")


def test_a_schema_directory_that_is_a_symlink_loop_blocks_rather_than_raising(tmp_path):
    """The same non-`OSError` refusal one level up, where the directory itself is the cycle.

    The intended answer is `blocked` / `schema-unavailable` with a detail that names no path; an
    escaping `RuntimeError` was instead an uncaught exception carrying the operator's absolute path.
    """
    directory = tmp_path / "schema"
    directory.symlink_to(tmp_path / "other")
    (tmp_path / "other").symlink_to(directory)

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    assert str(tmp_path) not in (resolution.detail or "")


def test_a_schema_directory_carrying_a_null_byte_blocks_rather_than_raising(tmp_path):
    """`ValueError('embedded null byte')` is the other refusal that is not an `OSError`.

    Not reachable through argv, which cannot carry a NUL -- reachable from any programmatic caller,
    and an exception here would break the same "never raises" contract.
    """
    resolution = _resolve(str(tmp_path / "sche\x00ma"), "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None


def test_an_unresolvable_import_blocks_rather_than_partially_succeeding():
    resolution = _resolve(_fixture_dir("missing-import"), "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema.closure_digests == {}


def test_an_entry_that_does_not_exist_blocks_as_an_incomplete_closure():
    resolution = _resolve(_fixture_dir("self-contained"), "absent.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema.entry == "absent.xsd"
    assert resolution.schema.closure_digests == {}


@pytest.mark.parametrize(
    "entry",
    ["../outside/types.xsd", "sub/../root.xsd", "a/b/../../../root.xsd"],
    ids=["climbs-out", "stays-inside", "climbs-out-the-long-way"],
)
def test_an_entry_carrying_a_parent_segment_is_refused_before_anything_is_walked(entry):
    """Refused at *declaration* time, and refused whether or not the `..` stays inside.

    An entry is copied verbatim into `SchemaSource.entry`, which the committed schemas pin to a
    relative path with no `.` or `..` segment -- so an entry carrying one produces a record that
    cannot be written at all, and the operator meets a schema-validation dump instead of the option
    they mistyped. The one that stays inside is no better: `sub/../root.xsd` and `root.xsd` are the
    same file, and a closure that digested it under both keys would break the count the record's
    completeness rests on.
    """
    resolution = _resolve(_fixture_dir("escaping-import"), entry)

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    # The refusal names the option and the variable, and never the value the operator supplied.
    assert schema_source.ENV_SCHEMA_ENTRY in (resolution.detail or "")
    assert entry not in (resolution.detail or "")


def test_an_absolute_entry_is_refused_without_its_path_reaching_the_detail():
    """The operator's own filesystem is exactly what an absolute entry is, so the refusal may not
    echo it: a detail travels into console output and into `run.detail`."""
    absolute = str((_fixture_dir("self-contained") / "root.xsd").resolve())

    resolution = _resolve(_fixture_dir("self-contained"), absolute)

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    assert absolute not in (resolution.detail or "")
    assert str(_fixture_dir("self-contained")) not in (resolution.detail or "")


def test_a_refused_entry_leaves_no_schema_block_a_record_could_not_carry():
    """The consequence, stated where it is felt: the refusal has to leave `schema: None`, because a
    `SchemaSource` carrying a non-relative entry is a record nothing can write."""
    resolution = _resolve(_fixture_dir("self-contained"), "/etc/passwd")

    assert resolution.schema is None
    # And the shape that *is* representable still resolves, so the guard is not refusing everything.
    assert _resolve(_fixture_dir("nested-entry"), "common/entry.xsd").reason is None


def test_a_member_that_is_not_a_schema_at_all_blocks(tmp_path):
    """A closure member has to *be* an XSD. Digesting whatever the path happened to point at would
    make the recorded closure a list of files rather than a description of a schema."""
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        '  <xs:import namespace="urn:x" schemaLocation="types.xsd"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )
    (directory / "types.xsd").write_text("<NOT-A-SCHEMA/>\n", encoding="utf-8")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE


@pytest.mark.parametrize(
    "text",
    ["<xs:schema>\n", '<?xml version="1.0" encoding="shift_jis"?><schema/>\n'],
    ids=["malformed", "encoding"],
)
def test_a_malformed_member_blocks_without_a_parser_message_reaching_the_detail(tmp_path, text):
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(text, encoding="utf-8")

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.detail == "the closure member 'root.xsd' could not be read"
    assert "mismatched" not in (resolution.detail or "").lower()
    assert "expat" not in (resolution.detail or "").lower()


def test_a_cyclic_import_terminates_and_digests_each_member_once(tmp_path):
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        '  <xs:include schemaLocation="other.xsd"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )
    (directory / "other.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        '  <xs:include schemaLocation="root.xsd"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason is None
    assert set(resolution.schema.closure_digests) == {"root.xsd", "other.xsd"}


# --------------------------------------------------------------------------
# No network, under any path.
# --------------------------------------------------------------------------


def test_an_http_import_blocks_rather_than_being_fetched(monkeypatch):
    """Asserted by a socket guard, not by trusting the library's defaults.

    A default is exactly the kind of thing that changes in a patch release, and the consequence here
    is a run that is non-reproducible, dependent on connectivity, and quietly outbound from a machine
    handling assessment material.
    """

    def forbidden_socket(*args, **kwargs):
        raise AssertionError("closure resolution opened a socket")

    monkeypatch.setattr(socket, "socket", forbidden_socket)
    monkeypatch.setattr(socket, "create_connection", forbidden_socket)

    resolution = _resolve(_fixture_dir("http-import"), "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert resolution.schema.closure_digests == {}


@pytest.mark.parametrize(
    "location",
    ["http://example.invalid/x.xsd", "https://example.invalid/x.xsd", "file:///etc/passwd"],
)
def test_no_import_with_a_url_scheme_is_ever_resolved(tmp_path, location, monkeypatch):
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        f'  <xs:import namespace="urn:x" schemaLocation="{location}"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )

    def forbidden_socket(*args, **kwargs):
        raise AssertionError("closure resolution opened a socket")

    monkeypatch.setattr(socket, "socket", forbidden_socket)

    assert _resolve(directory, "root.xsd").reason == schema_source.REASON_SCHEMA_INCOMPLETE


def test_an_import_with_no_location_at_all_blocks_rather_than_relying_on_a_catalog(tmp_path):
    """An `import` without a `schemaLocation` is resolved by whatever catalog the validator carries.
    That makes the closure depend on the library rather than on the bytes the operator supplied, so
    the run would not be reproducible and the record's digests would not describe it."""
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">\n'
        '  <xs:import namespace="http://www.w3.org/XML/1998/namespace"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )

    assert _resolve(directory, "root.xsd").reason == schema_source.REASON_SCHEMA_INCOMPLETE


def test_a_namespace_carrying_the_tag_separator_is_not_mistaken_for_the_xsd_namespace(
    tmp_path, monkeypatch
):
    """The closure scan asks "is this element in the XSD namespace" by **equality**, the same way the
    caller asks it of the root element.

    It used to ask by `startswith` over the whole `{uri}local` tag, which is a prefix test where an
    equality one is meant: before `expat` 2.4.5 a namespace URI is an unvalidated attribute value,
    so `xmlns:v="http://www.w3.org/2001/XMLSchema}vendor"` produces a tag beginning with the XSD
    namespace and its `<v:import>` was scanned as a real one -- here, writing no `schemaLocation`,
    it blocked the whole closure. Two spellings of one namespace question are two rules, and the
    same disagreement in `entities.namespace_uri` is what let a vendor URI impersonate the AUTOSAR
    namespace in the reader.

    A newer `expat` refuses such a file, which blocks the closure and is safe too; the `}` is
    planted behind it so that this rule is tested with either
    (`_arxml_doubles.deliver_the_tag_separator`)."""
    _arxml_doubles.deliver_the_tag_separator(monkeypatch)
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<!-- marker -->\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"'
        f' xmlns:v="http://www.w3.org/2001/XMLSchema{_arxml_doubles.SEPARATOR_STAND_IN}vendor">\n'
        "  <v:import/>\n"
        "</xs:schema>\n",
        encoding="utf-8",
    )

    resolved = _resolve(directory, "root.xsd")

    assert resolved.reason is None
    assert set(resolved.schema.closure_digests) == {"root.xsd"}


# --------------------------------------------------------------------------
# Resolution order: argument, then environment, then nothing.
# --------------------------------------------------------------------------


def test_the_directory_comes_from_the_argument_then_the_environment_then_nowhere():
    directory = _fixture_dir("self-contained")
    environment = {
        schema_source.ENV_SCHEMA_DIR: str(_fixture_dir("sibling-import")),
        schema_source.ENV_SCHEMA_ENTRY: "root.xsd",
        schema_source.ENV_SCHEMA_RELEASE: DECLARED["release"],
        schema_source.ENV_SCHEMA_SOURCE: DECLARED["source_label"],
    }

    # 1. The explicit argument wins over the environment.
    from_argument = resolve_schema_source(
        schema_dir=directory, entry="root.xsd", environ=environment, **DECLARED
    )
    assert set(from_argument.schema.closure_digests) == {"root.xsd"}

    # 2. With no argument, the environment variable is used.
    from_environment = resolve_schema_source(environ=environment)
    assert from_environment.reason is None
    assert set(from_environment.schema.closure_digests) == {"root.xsd", "types.xsd"}

    # 3. With neither, nothing is resolved -- and that is a recorded outcome, not an exception.
    from_nothing = resolve_schema_source(environ={})
    assert from_nothing.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert from_nothing.schema is None


def test_the_environment_is_read_from_the_process_when_none_is_supplied(monkeypatch):
    monkeypatch.setenv(schema_source.ENV_SCHEMA_DIR, str(_fixture_dir("self-contained")))
    monkeypatch.setenv(schema_source.ENV_SCHEMA_ENTRY, "root.xsd")
    monkeypatch.setenv(schema_source.ENV_SCHEMA_RELEASE, DECLARED["release"])
    monkeypatch.setenv(schema_source.ENV_SCHEMA_SOURCE, DECLARED["source_label"])

    resolution = resolve_schema_source()

    assert resolution.reason is None
    assert resolution.schema.release == DECLARED["release"]


def test_the_four_environment_variables_are_the_documented_ones():
    assert schema_source.ENV_SCHEMA_DIR == "XAVET_ARXML_SCHEMA_DIR"
    assert schema_source.ENV_SCHEMA_ENTRY == "XAVET_ARXML_SCHEMA_ENTRY"
    assert schema_source.ENV_SCHEMA_RELEASE == "XAVET_ARXML_SCHEMA_RELEASE"
    assert schema_source.ENV_SCHEMA_SOURCE == "XAVET_ARXML_SCHEMA_SOURCE"


def test_a_missing_directory_blocks_as_unavailable_rather_than_raising(tmp_path):
    resolution = _resolve(tmp_path / "not-there", "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None


def test_a_file_named_as_the_directory_blocks_as_unavailable():
    resolution = _resolve(_fixture_dir("self-contained") / "root.xsd", "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None


# --------------------------------------------------------------------------
# Declared, never inferred.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["entry", "release", "source_label"])
def test_entry_release_and_source_label_are_never_guessed(missing):
    """A default here would fabricate provenance: `valid` means *valid against the release the
    operator named*, and an unattributed verdict must not be representable."""
    arguments = {
        "schema_dir": _fixture_dir("self-contained"),
        "entry": "root.xsd",
        "environ": {},
        **DECLARED,
    }
    arguments[missing] = None

    resolution = resolve_schema_source(**arguments)

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    assert missing.replace("_", "-") in (resolution.detail or "") or missing in (
        resolution.detail or ""
    )


@pytest.mark.parametrize("blank", ["", "   "])
@pytest.mark.parametrize("field", ["schema_dir", "entry", "release", "source_label"])
def test_a_blank_declaration_is_no_declaration(field, blank):
    """All four, including the directory: an empty string exported by a shell that never set the
    variable would otherwise be a declared directory of `""`, which is an unattributed run wearing
    an attributed one's shape -- and for the directory it would be a resolution of the process's
    current directory besides."""
    arguments = {
        "schema_dir": _fixture_dir("self-contained"),
        "entry": "root.xsd",
        "environ": {},
        **DECLARED,
    }
    arguments[field] = blank

    assert resolve_schema_source(**arguments).reason == schema_source.REASON_SCHEMA_UNAVAILABLE


def test_a_directory_holding_two_schemas_with_no_entry_named_blocks():
    """Not "whichever sorts first". A directory holding several releases is a normal working state,
    and picking one by sort order would silently decide which release the assessment claims."""
    directory = _fixture_dir("sibling-import")
    candidates = sorted(p.name for p in directory.glob("*.xsd"))
    assert len(candidates) == 2, candidates

    resolution = resolve_schema_source(schema_dir=directory, entry=None, environ={}, **DECLARED)

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    # And naming one is the only thing that resolves it -- either of them, not a preferred one.
    for candidate in candidates:
        named = _resolve(directory, candidate)
        assert named.reason is None, candidate
        assert named.schema.entry == candidate


def test_a_run_that_resolved_a_directory_keeps_its_schema_block_when_the_closure_fails():
    """The record's second invariant, at its source: `schema` is present whenever a schema
    *directory* resolved, carrying the operator's declaration and -- for a closure that failed --
    no digests at all, and is `None` only when nothing resolved at all."""
    incomplete = _resolve(_fixture_dir("missing-import"), "root.xsd")
    nothing = resolve_schema_source(environ={})

    assert incomplete.schema is not None and incomplete.reason is not None
    assert dict(incomplete.schema.closure_digests) == {}
    assert incomplete.schema.release and incomplete.schema.source_label
    assert nothing.schema is None and nothing.reason == schema_source.REASON_SCHEMA_UNAVAILABLE


def test_the_resolution_reason_set_is_closed_and_holds_the_two_schema_side_reasons():
    declared = {
        value
        for name, value in vars(schema_source).items()
        if name.startswith("REASON_") and isinstance(value, str)
    }

    assert declared == set(schema_source.SCHEMA_RESOLUTION_REASONS)
    assert set(schema_source.SCHEMA_RESOLUTION_REASONS) == {
        "schema-unavailable",
        "schema-incomplete",
    }
    # `validator-unavailable` is task 4's -- a schema *source* cannot know whether a validator
    # exists -- and `document-unreadable` is the loader's, per document rather than per run.
    assert "validator-unavailable" not in schema_source.SCHEMA_RESOLUTION_REASONS
    assert "document-unreadable" not in schema_source.SCHEMA_RESOLUTION_REASONS


def test_a_resolution_refuses_to_carry_a_reason_outside_the_closed_set():
    with pytest.raises(ValueError):
        schema_source.SchemaResolution(schema=None, reason="invented-reason", detail="d")


def test_a_resolved_schema_always_carries_a_non_empty_release_and_source_label():
    resolution = _resolve(_fixture_dir("self-contained"), "root.xsd")

    assert resolution.schema.release.strip()
    assert resolution.schema.source_label.strip()


# --------------------------------------------------------------------------
# Trusted configuration only: no workspace, no profile, no assessed content.
# --------------------------------------------------------------------------


def test_no_resolution_path_can_even_name_a_workspace_or_a_profile():
    """The rule for the service executable path, applied to the schema path for the same
    reason: an assessment workspace holds content the assessed party influenced.

    A source scan, because the strongest form of "it never reads a workspace" is that the module has
    no way to name one. Docstrings are excluded -- this module's own docstring says the word.
    """
    source = SCHEMA_SOURCE_MODULE.read_text(encoding="utf-8")
    literals = [literal.lower() for literal in _arxml_doubles.executable_string_literals(source)]

    offenders = [
        literal
        for literal in literals
        if any(token in literal for token in ("workspace", "profile", "sut", ".xavet/", "manifest"))
    ]
    assert offenders == [], offenders
    # It imports nothing from the workbench either, which is where a workspace would be reachable.
    assert "workbench" not in source.replace(SCHEMA_SOURCE_MODULE.name, "")
    # Non-vacuous: the scan really did read the module's executable literals.
    assert schema_source.ENV_SCHEMA_DIR.lower() in literals


def test_a_poisoned_workspace_is_never_read(tmp_path, monkeypatch):
    """The behavioural half: a workspace sitting in the current directory, holding exactly the
    configuration an over-helpful resolver would love to notice, changes nothing."""
    workspace_root = tmp_path / "assessment-workspace"
    (workspace_root / ".xavet").mkdir(parents=True)
    poison = workspace_root / ".xavet" / "workspace.yaml"
    poison.write_text(
        "schema_dir: {}\nschema_entry: root.xsd\nschema_release: fabricated\n".format(
            _fixture_dir("self-contained")
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(workspace_root)

    opened = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)

    resolution = resolve_schema_source(environ={})

    assert resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
    assert resolution.schema is None
    assert [path for path in opened if "workspace" in path or ".xavet" in path] == []
    # Non-vacuous: the poisoned file really is there and really is readable.
    assert "fabricated" in poison.read_text(encoding="utf-8")


def test_the_declaration_is_taken_from_the_caller_and_not_from_the_documents_own_content(tmp_path):
    """The release is declared, never inferred -- including from the schema itself. A schema that
    announces a version in its own text does not get to set the record's `release`."""
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        "<!-- marker: version AUTOSAR CP R99-99 -->\n"
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" version="99.9.9"/>\n',
        encoding="utf-8",
    )

    resolution = _resolve(directory, "root.xsd")

    assert resolution.schema.release == DECLARED["release"]
    assert "99" not in resolution.schema.release


# --------------------------------------------------------------------------
# The hardened loader is the only door, here as everywhere else.
# --------------------------------------------------------------------------


def test_closure_members_are_read_through_the_hardened_loader(tmp_path):
    """A schema directory is trusted configuration, but a schema *file* is still bytes off a disk,
    and the loader is the one place this project reads XML. A doctype in a member is refused for the
    same reason it is refused in a candidate document."""
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        "<!DOCTYPE xs:schema [\n"
        '  <!ENTITY expand "x">\n'
        "]>\n"
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>\n',
        encoding="utf-8",
    )

    resolution = _resolve(directory, "root.xsd")

    assert resolution.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    # And the loader really is the refusing party.
    with pytest.raises(loading.LoadError):
        loading.load_document(directory / "root.xsd", require_root=None)
