"""`tools/assessment/workbench/cli/intake_commands.py` unit tests.

Intake is the one command group that reads *files the assessor names* rather than only a workspace,
so these tests pin down four things the plan's review rounds each argued over, and each of which is
easy to get quietly wrong:

1. **`--fact-manifest` is read exactly once, and its bytes and its parsed content are the same
   read.** `manifest_conformance.check` exists precisely to bind a fact manifest's *raw bytes* to
   the RPC's declared hash; a CLI that took the bytes from one flag and the dict from another (the
   split round 1 rejected) would reopen the seam that check closes -- verified here by counting
   `Path.read_bytes` calls for that path, asserting the parsed manifest is `yaml.safe_load` of the
   very bytes handed to the service, and asserting **no `--source-manifest` option exists anywhere
   in the group**.
2. **The two intake modes are mutually exclusive at the `argparse` level.** Raw
   (`--source-docs-dir`) and materialized (`--reference-manifest` + `--reference-payload`) together
   is a usage error (exit 2), before any file is opened and before the workspace is touched. What
   `argparse` cannot express -- a *half*-supplied materialized pair, or a stray `--reference-payload`
   alongside raw mode -- is passed to the service verbatim and refused there
   (`reference-mode-invalid`, exit 1), never silently ignored.
3. **`--source-docs-dir`'s `index.json` is path-escape-checked, and cross-validated against nothing.**
   The escape check is a real security boundary (the material an assessor points at is
   untrusted), asserted for all three escapes -- absolute, `..` and symlink. The *absence* of a
   `fact_manifest` cross-check is equally load-bearing and equally asserted: a **strict subset** of
   `source_docs` is imported through the CLI and asserted to succeed, mirroring at this layer what
   `test_intake_service_reference.py` proves at the service layer (`source_docs` is a fixed,
   profile-independent set, so per-profile sufficiency is not computable at intake time).
4. **Materialized mode reaches an ARXML-dependent profile with no resolver flag.** The committed
   `incomplete-profile` M2b2 fixture pair -- an architecture-scope, ARXML-derived package -- is
   imported end-to-end through the CLI, and **no `--arxml-resolver` option exists anywhere in the
   group**: loading a resolver implementation named on a command line would mean importing
   caller-supplied code, which is never done. Materialized mode is what makes the flag
   unnecessary rather than merely unavailable.
"""

from __future__ import annotations

import argparse
import builtins
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.assessment import _filesystem
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._cli_runs import (
    ACTOR,
    _initialized,
    _json_run,
    _run,
    _ServiceSpy,
    _stdout,
    _usage_run,
)
from tools.assessment.tests._wheel_inventory import REQUIRED_MODULES
from tools.assessment.workbench import intake_service, storage, workspace
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Issue, Result
from tools.assessment.workbench.intake_service import (
    MATERIALIZED_MODE,
    RAW_MODE,
    REFERENCE_OBJECT_NAME,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

EXPECTED_VERBS = ("import-profile", "import-reference", "show")

_PROFILE_PATH = _epb_selection.SUT_PROFILES_DIR / "g0-chat-only.yaml"
_ARXML_PROFILE_PATH = _epb_selection.SUT_PROFILES_DIR / "incomplete-profile.yaml"
_REFERENCE_INPUT_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"
_MATERIALIZED_MANIFEST_PATH = _REFERENCE_INPUT_DIR / "incomplete-profile.manifest.yaml"
_MATERIALIZED_PAYLOAD_PATH = _REFERENCE_INPUT_DIR / "incomplete-profile.payload.yaml"


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


def _with_profile(tmp_path: Path, profile_path: Path = _PROFILE_PATH, name: str = "ws") -> Path:
    """A workspace with a profile already imported -- reference intake's precondition."""
    root = _initialized(tmp_path, name=name)
    result = intake_service.import_profile(
        root, _epb_selection.load_yaml(profile_path), actor=ACTOR
    )
    assert result.ok, result.to_json()
    return root


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _fingerprint(root: Path) -> tuple:
    manifest = root / WORKSPACE_MANIFEST_NAME
    return (manifest.read_bytes(), manifest.stat().st_mtime_ns, _listing(root))


def _stored_reference(root: Path) -> dict:
    """The `reference_material` object the workspace now tracks, read back through storage."""
    layout = workspace._load_layout(root)
    return storage.read_content_addressed_object(layout.path_for(REFERENCE_OBJECT_NAME))


def _write_source_docs_dir(
    directory: Path, docs: dict[str, Any], *, index: dict[str, str] | None = None
) -> Path:
    """Materialize `docs` as a `--source-docs-dir` tree: one YAML file each plus `index.json`.

    `index` overrides the generated identity mapping, so the escape tests can point an entry at a
    path the directory does not contain.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for source_path, document in docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    mapping = {name: name for name in docs} if index is None else index
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps(mapping, indent=2), encoding="utf-8"
    )
    return directory


def _reference_argv(root: Path, *mode_args: str) -> list[str]:
    return [
        "intake",
        "import-reference",
        "--workspace",
        str(root),
        "--actor",
        ACTOR,
        "--fact-manifest",
        str(_epb_selection.MANIFEST_PATH),
        "--rpc",
        str(_epb_selection.RPC_PATH),
        *mode_args,
    ]


def _materialized_args() -> list[str]:
    return [
        "--reference-manifest",
        str(_MATERIALIZED_MANIFEST_PATH),
        "--reference-payload",
        str(_MATERIALIZED_PAYLOAD_PATH),
    ]


def _spy(monkeypatch, name: str, result: Result) -> _ServiceSpy:
    """Replace `intake_service.<name>` with a spy -- caught only because the group calls it as a
    module attribute, which is exactly the property this pins down."""
    spy = _ServiceSpy(result)
    monkeypatch.setattr(intake_service, name, spy)
    return spy


def _verb_parsers() -> dict[str, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    intake_commands.register(
        cli_main.CommandRegistrar("intake", subparsers, [cli_main._shared_options_parser()])
    )
    return dict(subparsers.choices)


def _all_option_strings() -> set[str]:
    return {
        option
        for verb_parser in _verb_parsers().values()
        for action in verb_parser._actions
        for option in action.option_strings
    }


# --------------------------------------------------------------------------
# Registration: the two-line `main.py` wiring and the shared-option convention.
# --------------------------------------------------------------------------


def test_the_intake_group_is_wired_into_the_command_tree():
    group = {group.name: group for group in cli_main.COMMAND_GROUPS}["intake"]
    assert group.module is intake_commands


def test_registered_verbs_are_the_documented_ones():
    assert tuple(_verb_parsers()) == EXPECTED_VERBS


def test_no_verb_redeclares_a_shared_option_or_invents_its_own_root():
    for verb, verb_parser in _verb_parsers().items():
        dests = [action.dest for action in verb_parser._actions]
        assert dests.count("format") == 1, verb
        assert dests.count("workspace") == 1, verb
        options = [option for action in verb_parser._actions for option in action.option_strings]
        assert "--root" not in options, verb


def test_wheel_inventory_requires_the_intake_command_module():
    assert "tools/assessment/workbench/cli/intake_commands.py" in REQUIRED_MODULES


def test_every_verb_is_reachable_through_the_real_tree(capsys):
    for verb in EXPECTED_VERBS:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args(["intake", verb, "--help"])
        help_text = _stdout(capsys)
        assert "--format" in help_text, verb
        assert "--workspace" in help_text, verb


def test_there_is_no_separate_source_manifest_option():
    """Round 1's finding, made permanent: separate bytes/dict flags would reopen exactly the
    verified-bytes-versus-used-dict seam `manifest_conformance.check` exists to close."""
    assert "--source-manifest" not in _all_option_strings()


def test_there_is_no_arxml_resolver_option():
    """A resolver named on the command line would be caller-supplied code the workbench
    imports. Materialized mode is what makes the flag unnecessary, not merely absent."""
    assert "--arxml-resolver" not in _all_option_strings()


# --------------------------------------------------------------------------
# `intake import-profile`
# --------------------------------------------------------------------------


def test_import_profile_imports_the_named_profile_and_exits_zero(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(root),
            "--profile",
            str(_PROFILE_PATH),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["profile_id"] == _epb_selection.load_yaml(_PROFILE_PATH)["profile_id"]
    assert workspace._load_layout(root).status == intake_service.PROFILE_IMPORTED_STATUS
    # The imported profile is the file's own content, byte-identically addressed.
    view = intake_service.get_profile_view(root)
    assert view.ok, view.to_json()
    assert view.data["profile"] == _epb_selection.load_yaml(_PROFILE_PATH)
    assert view.data["content_hash"] == payload["data"]["content_hash"]


def test_import_profile_calls_the_service_once_with_the_parsed_profile(
    tmp_path, monkeypatch, capsys
):
    spy = _spy(monkeypatch, "import_profile", Result.success({"probe": 1}))

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(tmp_path),
            "--profile",
            str(_PROFILE_PATH),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    assert len(spy.calls) == 1
    args, kwargs = spy.calls[0]
    assert args == (tmp_path, _epb_selection.load_yaml(_PROFILE_PATH))
    assert kwargs == {"actor": ACTOR}
    assert payload == spy.result.to_json()


def test_import_profile_without_an_actor_is_a_usage_error(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    assert (
        _usage_run(
            ["intake", "import-profile", "--workspace", str(root), "--profile", str(_PROFILE_PATH)],
            capsys,
        )
        == cli_main.EXIT_USAGE
    )
    assert _fingerprint(root) == before


def test_import_profile_of_a_missing_file_is_an_ordinary_issue(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(root),
            "--profile",
            str(tmp_path / "nowhere.yaml"),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-unreadable"]
    assert _fingerprint(root) == before


def test_import_profile_of_an_unparseable_file_is_an_ordinary_issue(tmp_path, capsys):
    root = _initialized(tmp_path)
    broken = tmp_path / "broken.yaml"
    broken.write_text("profile_id: [unterminated\n", encoding="utf-8")

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(root),
            "--profile",
            str(broken),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-invalid"]


def test_import_profile_of_a_file_nested_past_the_recursion_limit_is_an_ordinary_issue(
    tmp_path, capsys
):
    # `yaml.safe_load` raises `RecursionError` -- not a `YAMLError` -- past the interpreter's limit.
    # Every file this parser sees is one the assessor merely *named*, so an unguarded `RecursionError`
    # meant a raw traceback and exit 3 ("a genuine programming bug") for a nesting depth reachable
    # without crafting anything. This is the same guard `workspace._load_layout` already carries.
    root = _initialized(tmp_path)
    depth = 5000
    deep = tmp_path / "deep.json"
    deep.write_text("[" * depth + "]" * depth, encoding="utf-8")

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(root),
            "--profile",
            str(deep),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-invalid"]


def test_import_profile_into_a_relatively_named_workspace_leaves_it_readable(
    tmp_path, monkeypatch, capsys
):
    # A workspace named by a relative path, as in `-w ./my-assessment`. The import used to
    # report success while writing a manifest entry relative to the *process's* directory, which
    # every later read then joined against the root a second time -- so the very next command failed
    # with `object-unreadable` and `workspace validate` with `missing-tracked-object`, on a workspace
    # no repair could fix.
    working = tmp_path / "cwd"
    working.mkdir()
    monkeypatch.chdir(working)

    assert _run(["workspace", "init", "-w", "./my-assessment", "--actor", ACTOR], capsys)[0] == 0
    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "-w",
            "./my-assessment",
            "--profile",
            str(_PROFILE_PATH),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    profile = _epb_selection.load_yaml(_PROFILE_PATH)
    relative = f"intake/sut_profile-{storage.content_hash_hex(profile)}.json"
    assert payload["data"]["path"] == relative
    assert (
        yaml.safe_load(
            (working / "my-assessment" / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8")
        )["objects"]["sut_profile"]
        == relative
    )
    # The two commands the assessor runs next, which used to fail on a workspace just written.
    assert _run(["scope", "show", "-w", "./my-assessment"], capsys)[0] == cli_main.EXIT_SUCCESS
    assert (
        _run(["workspace", "validate", "-w", "./my-assessment"], capsys)[0] == cli_main.EXIT_SUCCESS
    )


def test_import_profile_reports_a_schema_invalid_profile_through_its_service(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, payload = _json_run(
        [
            "intake",
            "import-profile",
            "--workspace",
            str(root),
            "--profile",
            str(_epb_selection.SUT_PROFILES_DIR / "unknown-value.yaml"),
            "--actor",
            ACTOR,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["profile-invalid"]


# --------------------------------------------------------------------------
# `intake import-reference` -- raw mode
# --------------------------------------------------------------------------


def test_raw_mode_imports_source_docs_and_exits_zero(tmp_path, capsys, epb_source_docs):
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["mode"] == RAW_MODE
    assert _stored_reference(root)["source_docs"] == epb_source_docs


def test_raw_mode_matches_the_service_called_directly(
    tmp_path, capsys, epb_source_docs, epb_manifest, epb_rpc, epb_manifest_bytes
):
    """CLI and service are two callers of one implementation: the content hash of what each stores
    is the same value, so nothing was reshaped on the way through the command layer."""
    cli_root = _with_profile(tmp_path, name="cli")
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    service_root = _with_profile(tmp_path, name="service")

    code, payload = _json_run(_reference_argv(cli_root, "--source-docs-dir", str(docs_dir)), capsys)
    direct = intake_service.import_reference_material(
        service_root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        actor=ACTOR,
    )

    assert code == cli_main.EXIT_SUCCESS
    assert direct.ok, direct.to_json()
    assert payload["data"]["content_hash"] == direct.data["content_hash"]


def test_raw_mode_does_not_cross_validate_source_docs_against_the_fact_manifest(
    tmp_path, capsys, epb_source_docs
):
    """The plan's round-3 correction, made executable at the CLI layer (mirroring what Task 10
    proved at the service layer): `source_docs` is a fixed, whole-reference, profile-independent
    set, so no per-profile sufficiency check exists at intake time. A CLI that "helpfully" checked
    the index against `fact_manifest` would fail here immediately."""
    root = _with_profile(tmp_path)
    subset = dict(list(epb_source_docs.items())[:2])
    assert 0 < len(subset) < len(epb_source_docs)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", subset)

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS, payload
    assert _stored_reference(root)["source_docs"] == subset


def test_raw_mode_accepts_an_empty_index(tmp_path, capsys):
    """The limit case of the same rule: an empty set is not this layer's error to detect."""
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", {})

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS, payload
    assert _stored_reference(root)["source_docs"] == {}


def test_raw_mode_reports_a_missing_index(tmp_path, capsys):
    root = _with_profile(tmp_path)
    (tmp_path / "docs").mkdir()

    code, payload = _json_run(
        _reference_argv(root, "--source-docs-dir", str(tmp_path / "docs")), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-unreadable"]


def test_raw_mode_reports_an_index_that_is_not_a_path_mapping(tmp_path, capsys):
    root = _with_profile(tmp_path)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps(["canonical/behavior.yaml"]), encoding="utf-8"
    )

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["source-docs-index-invalid"]


# --------------------------------------------------------------------------
# raw mode: the `index.json` path-escape boundary (all three escapes)
# --------------------------------------------------------------------------


def _escaping_index_dir(tmp_path: Path, kind: str) -> Path:
    """A `--source-docs-dir` whose single `index.json` entry escapes it in the way `kind` says."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.yaml").write_text("stolen: true\n", encoding="utf-8")

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    if kind == "absolute":
        entry = str(outside / "secret.yaml")
    elif kind == "parent":
        entry = "../outside/secret.yaml"
    elif kind == "symlink behind a loop":
        _workbench_fixtures.link_through_a_loop(docs_dir / "link.yaml", "../outside/secret.yaml")
        entry = "link.yaml"
    elif kind == "unreadable symlink":
        (docs_dir / "unreadable.yaml").symlink_to("../outside/secret.yaml")
        entry = "unreadable.yaml"
    else:
        os.symlink(outside / "secret.yaml", docs_dir / "link.yaml")
        entry = "link.yaml"
    (docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({"canonical/behavior.yaml": entry}), encoding="utf-8"
    )
    return docs_dir


@pytest.mark.parametrize(
    "kind", ["absolute", "parent", "symlink", "symlink behind a loop", "unreadable symlink"]
)
def test_raw_mode_rejects_every_index_entry_that_leaves_the_source_docs_directory(
    tmp_path, capsys, unreadable_links, kind
):
    root = _with_profile(tmp_path)
    docs_dir = _escaping_index_dir(tmp_path, kind)
    before = _fingerprint(root)

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["source-docs-path-escape"]
    # Rejected *before* anything is imported: the workspace is byte-for-byte untouched.
    assert _fingerprint(root) == before
    assert REFERENCE_OBJECT_NAME not in workspace._load_layout(root).objects


def test_the_source_docs_directory_is_inside_itself(tmp_path):
    """As for a workspace's own root: the one case in which two spellings of the check once
    disagreed. What reading a directory as a document gives is another refusal."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    base = Path(os.path.realpath(docs_dir))

    location = f"{intake_commands.SOURCE_DOCS_INDEX_NAME}['canonical/a.yaml']"
    assert intake_commands._resolve_inside(docs_dir, ".", location) == base


@pytest.mark.parametrize("name", ["nul\0name.yaml", "lone\ud800surrogate.yaml"], ids=ascii)
def test_an_index_entry_no_file_can_be_named_by_is_an_unreadable_input(tmp_path, capsys, name):
    root = _with_profile(tmp_path)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({"canonical/a.yaml": name}), encoding="utf-8"
    )

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-unreadable"]


def test_one_escaping_entry_stops_the_whole_index_before_any_document_is_read(
    tmp_path, monkeypatch, capsys
):
    """The guard runs over every entry before the first document is opened, so a directory holding
    one escaping entry never has the rest of its contents pulled in on the way to the refusal."""
    root = _with_profile(tmp_path)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "good.yaml").write_text("a: 1\n", encoding="utf-8")
    (docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({"canonical/a.yaml": "good.yaml", "canonical/b.yaml": "../outside/secret.yaml"}),
        encoding="utf-8",
    )
    good_real = os.path.realpath(docs_dir / "good.yaml")
    reads: list[str] = []
    real_read_bytes = _filesystem.read_bytes

    def _counting_read_bytes(path):
        reads.append(os.path.realpath(path))
        return real_read_bytes(path)

    monkeypatch.setattr(_filesystem, "read_bytes", _counting_read_bytes)

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["source-docs-path-escape"]
    assert os.path.realpath(docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME) in reads
    assert good_real not in reads


def test_raw_mode_accepts_a_nested_entry_inside_the_directory(tmp_path, capsys):
    """The escape guard rejects *leaving* the directory, not nesting inside it."""
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", {"canonical/behavior.yaml": {"a": 1}})

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS, payload
    assert _stored_reference(root)["source_docs"] == {"canonical/behavior.yaml": {"a": 1}}


# --------------------------------------------------------------------------
# `--fact-manifest` is read once, for both the bytes and the parsed document
# --------------------------------------------------------------------------


def test_the_fact_manifest_is_read_exactly_once(tmp_path, monkeypatch, capsys, epb_source_docs):
    """Counted across every way this module could open a file -- `Path.read_bytes`,
    `Path.read_text` and the builtin `open` -- so an implementation that took the bytes from one
    read and the parsed document from a second (the split round 1 rejected, reachable again by
    accident through a different API) fails here rather than passing on an unchanged file."""
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    manifest_real = os.path.realpath(_epb_selection.MANIFEST_PATH)
    reads: list[str] = []

    def _counting(real):
        def wrapper(target, *args, **kwargs):
            try:
                reads.append(os.path.realpath(target))
            except TypeError:  # an already-open descriptor, never a path this test cares about
                pass
            return real(target, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(Path, "read_bytes", _counting(Path.read_bytes))
    monkeypatch.setattr(Path, "read_text", _counting(Path.read_text))
    monkeypatch.setattr(builtins, "open", _counting(builtins.open))

    code, _ = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert reads.count(manifest_real) == 1


def test_the_parsed_fact_manifest_is_exactly_the_bytes_handed_to_the_service(
    tmp_path, monkeypatch, capsys, epb_source_docs
):
    """One read, one truth: the dict the service reasons about and the bytes
    `manifest_conformance.check` hashes cannot have drifted, because they are the same read."""
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    spy = _spy(monkeypatch, "import_reference_material", Result.success({"probe": 1}))

    code, _ = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS
    _, kwargs = spy.calls[0]
    raw = kwargs["source_manifest_bytes"]
    assert isinstance(raw, bytes)
    assert raw == _epb_selection.MANIFEST_PATH.read_bytes()
    assert kwargs["fact_manifest"] == yaml.safe_load(raw)


def test_raw_mode_hands_the_service_exactly_the_indexed_documents(
    tmp_path, monkeypatch, capsys, epb_source_docs
):
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    spy = _spy(monkeypatch, "import_reference_material", Result.success({"probe": 1}))

    code, _ = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_SUCCESS
    args, kwargs = spy.calls[0]
    assert args == (root,)
    assert kwargs["source_docs"] == epb_source_docs
    assert kwargs["actor"] == ACTOR
    assert "materialized_manifest" not in kwargs
    assert "materialized_payload" not in kwargs


# --------------------------------------------------------------------------
# `intake import-reference` -- materialized mode
# --------------------------------------------------------------------------


def test_materialized_mode_imports_the_committed_m2b2_fixture_pair(tmp_path, capsys):
    """An ARXML-dependent, architecture-scope profile, imported entirely through the CLI, with no
    resolver flag anywhere -- the plan's Overview #6 made executable at the command layer."""
    root = _with_profile(tmp_path, profile_path=_ARXML_PROFILE_PATH)

    code, payload = _json_run(_reference_argv(root, *_materialized_args()), capsys)

    assert code == cli_main.EXIT_SUCCESS, payload
    assert payload["data"]["mode"] == MATERIALIZED_MODE
    stored = _stored_reference(root)
    assert stored["materialized_manifest"] == _epb_selection.load_yaml(_MATERIALIZED_MANIFEST_PATH)
    assert stored["materialized_payload"] == _epb_selection.load_yaml(_MATERIALIZED_PAYLOAD_PATH)


def test_materialized_mode_matches_the_service_called_directly(
    tmp_path, capsys, epb_manifest, epb_rpc, epb_manifest_bytes
):
    cli_root = _with_profile(tmp_path, profile_path=_ARXML_PROFILE_PATH, name="cli")
    service_root = _with_profile(tmp_path, profile_path=_ARXML_PROFILE_PATH, name="service")

    code, payload = _json_run(_reference_argv(cli_root, *_materialized_args()), capsys)
    direct = intake_service.import_reference_material(
        service_root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        materialized_manifest=_epb_selection.load_yaml(_MATERIALIZED_MANIFEST_PATH),
        materialized_payload=_epb_selection.load_yaml(_MATERIALIZED_PAYLOAD_PATH),
        actor=ACTOR,
    )

    assert code == cli_main.EXIT_SUCCESS, payload
    assert direct.ok, direct.to_json()
    assert payload["data"]["content_hash"] == direct.data["content_hash"]


def test_materialized_mode_hands_the_service_only_the_package_pair(tmp_path, monkeypatch, capsys):
    root = _with_profile(tmp_path, profile_path=_ARXML_PROFILE_PATH)
    spy = _spy(monkeypatch, "import_reference_material", Result.success({"probe": 1}))

    code, _ = _json_run(_reference_argv(root, *_materialized_args()), capsys)

    assert code == cli_main.EXIT_SUCCESS
    _, kwargs = spy.calls[0]
    assert kwargs["materialized_manifest"] == _epb_selection.load_yaml(_MATERIALIZED_MANIFEST_PATH)
    assert kwargs["materialized_payload"] == _epb_selection.load_yaml(_MATERIALIZED_PAYLOAD_PATH)
    assert "source_docs" not in kwargs


# --------------------------------------------------------------------------
# the two modes are mutually exclusive
# --------------------------------------------------------------------------


def test_supplying_both_modes_is_a_usage_error(tmp_path, capsys, epb_source_docs):
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    before = _fingerprint(root)

    code = _usage_run(
        _reference_argv(root, "--source-docs-dir", str(docs_dir), *_materialized_args()), capsys
    )

    assert code == cli_main.EXIT_USAGE
    # Rejected by `argparse`, before a single file was opened or the workspace touched.
    assert _fingerprint(root) == before


def test_supplying_neither_mode_is_a_usage_error(tmp_path, capsys):
    root = _with_profile(tmp_path)
    before = _fingerprint(root)

    code = _usage_run(_reference_argv(root), capsys)

    assert code == cli_main.EXIT_USAGE
    assert _fingerprint(root) == before


def test_a_half_supplied_materialized_pair_is_refused_by_the_service(tmp_path, capsys):
    """`argparse` cannot express "these two go together"; the service can, and does -- so the
    incomplete pair is passed on and refused explicitly rather than half-used."""
    root = _with_profile(tmp_path, profile_path=_ARXML_PROFILE_PATH)

    code, payload = _json_run(
        _reference_argv(root, "--reference-manifest", str(_MATERIALIZED_MANIFEST_PATH)), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["reference-mode-invalid"]
    assert "materialized_payload is missing" in payload["issues"][0]["message"]


def test_a_stray_reference_payload_alongside_raw_mode_is_refused_not_ignored(
    tmp_path, capsys, epb_source_docs
):
    """The one mixed combination `argparse`'s group cannot catch: it is handed over verbatim, so
    the service refuses "both modes" rather than the CLI quietly dropping half the input."""
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)

    code, payload = _json_run(
        _reference_argv(
            root,
            "--source-docs-dir",
            str(docs_dir),
            "--reference-payload",
            str(_MATERIALIZED_PAYLOAD_PATH),
        ),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["reference-mode-invalid"]
    assert "not both" in payload["issues"][0]["message"]


def test_import_reference_without_an_actor_is_a_usage_error(tmp_path, capsys, epb_source_docs):
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    before = _fingerprint(root)

    argv = [
        "intake",
        "import-reference",
        "--workspace",
        str(root),
        "--fact-manifest",
        str(_epb_selection.MANIFEST_PATH),
        "--rpc",
        str(_epb_selection.RPC_PATH),
        "--source-docs-dir",
        str(docs_dir),
    ]

    assert _usage_run(argv, capsys) == cli_main.EXIT_USAGE
    assert _fingerprint(root) == before


def test_import_reference_reports_a_missing_rpc_file_as_an_ordinary_issue(
    tmp_path, capsys, epb_source_docs
):
    root = _with_profile(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)
    before = _fingerprint(root)

    argv = [
        "intake",
        "import-reference",
        "--workspace",
        str(root),
        "--actor",
        ACTOR,
        "--fact-manifest",
        str(_epb_selection.MANIFEST_PATH),
        "--rpc",
        str(tmp_path / "nowhere.yaml"),
        "--source-docs-dir",
        str(docs_dir),
    ]

    code, payload = _json_run(argv, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["input-file-unreadable"]
    assert _fingerprint(root) == before


def test_import_reference_into_a_workspace_with_no_profile_reports_the_services_issue(
    tmp_path, capsys, epb_source_docs
):
    root = _initialized(tmp_path)
    docs_dir = _write_source_docs_dir(tmp_path / "docs", epb_source_docs)

    code, payload = _json_run(_reference_argv(root, "--source-docs-dir", str(docs_dir)), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["profile-not-imported"]


# --------------------------------------------------------------------------
# `intake show`
# --------------------------------------------------------------------------


def test_show_emits_exactly_the_get_profile_view_result(tmp_path, capsys):
    root = _with_profile(tmp_path)

    code, payload = _json_run(["intake", "show", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload == intake_service.get_profile_view(root).to_json()


def test_show_of_a_workspace_with_no_profile_exits_one(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, payload = _json_run(["intake", "show", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["profile-not-imported"]


def test_show_changes_nothing(tmp_path, capsys):
    root = _with_profile(tmp_path)
    before = _fingerprint(root)

    assert _run(["intake", "show", "--workspace", str(root)], capsys)[0] == (cli_main.EXIT_SUCCESS)

    assert _fingerprint(root) == before


def test_show_takes_no_actor(tmp_path, capsys):
    """A pure read attributes nothing, so it must not even offer the option."""
    root = _with_profile(tmp_path)

    assert (
        _usage_run(["intake", "show", "--workspace", str(root), "--actor", ACTOR], capsys)
        == cli_main.EXIT_USAGE
    )


# --------------------------------------------------------------------------
# Cross-cutting: the wrapper adds nothing of its own.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb, service_name, argv_tail",
    [
        pytest.param(
            "import-profile",
            "import_profile",
            ["--profile", str(_PROFILE_PATH), "--actor", ACTOR],
            id="import-profile",
        ),
        pytest.param(
            "import-reference",
            "import_reference_material",
            [
                "--actor",
                ACTOR,
                "--fact-manifest",
                str(_epb_selection.MANIFEST_PATH),
                "--rpc",
                str(_epb_selection.RPC_PATH),
                "--reference-manifest",
                str(_MATERIALIZED_MANIFEST_PATH),
                "--reference-payload",
                str(_MATERIALIZED_PAYLOAD_PATH),
            ],
            id="import-reference",
        ),
        pytest.param("show", "get_profile_view", [], id="show"),
    ],
)
def test_each_verb_returns_its_services_result_unchanged(
    tmp_path, monkeypatch, capsys, verb, service_name, argv_tail
):
    result = Result.failure(
        Issue(code="fabricated-issue", message="only the service decides", location="objects"),
        data={"probe": [1, 2, 3]},
    )
    spy = _spy(monkeypatch, service_name, result)

    code, payload = _json_run(["intake", verb, "--workspace", str(tmp_path)] + argv_tail, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert len(spy.calls) == 1
    assert payload == result.to_json()
    assert Result.from_json(payload) == result


def test_text_format_summarises_the_same_result(tmp_path, capsys):
    root = _with_profile(tmp_path)

    code, out = _run(["intake", "show", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert out.splitlines()[0] == "ok"
    assert "profile_id" in out
