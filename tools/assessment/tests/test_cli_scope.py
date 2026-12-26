"""`tools/assessment/workbench/cli/scope_commands.py` unit tests.

`scope` is the workbench's one purely-informational command group -- a single read-only verb over
the smallest service there is -- so these tests are aimed at the three ways that smallness is lost
when a CLI is put in front of it:

1. **The resolver's four key names, and their nesting, survive the trip.** The plan's round-5 review
   caught a draft that had shortened `applicable_criteria`/`applicable_gates` to `criteria`/`gates`;
   Task 11 then recorded a second, independent contract: the scope lives at `data["scope"]`, not
   spread across the top level of `data`. Both are asserted here as **exact** equalities against
   `scope_service.SCOPE_KEYS` and against a live `scope_resolver.resolve_scope` call -- not as "some
   scope data is present", which is the assertion that lets a rename through.
2. **`--format json` is the service `Result`'s own JSON, byte for byte.** M2Db's extension will call
   `get_scope_view` directly and M2Dc's parity tests will compare the two callers; a CLI that
   reshaped, flattened or enriched the payload here would be comparing its own invention against the
   service layer. Asserted by equality with `get_scope_view(root).to_json()` and, separately, by a
   spy proving exactly one service call is made with `args.workspace` as its `root`.
3. **Read-only means read-only, and it means no `--actor`.** Task 17's convention makes `--actor` a
   required per-verb option on *mutating* verbs only; `scope show` writes nothing (asserted by a
   before/after fingerprint including the lock file, which a read must never create), so it takes
   neither `--actor` nor `--confirm`, and supplying either is an ordinary usage error.

A workspace with no profile yet is the fourth case: `profile-not-imported` (Task 9's code, reused
rather than duplicated under a synonym) reported as an ordinary issue with exit 1, never as an
exception and never as exit 3.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tools.assessment import scope_resolver
from tools.assessment.tests import _epb_selection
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
from tools.assessment.workbench import intake_service, scope_service
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.cli import scope_commands
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.scope_service import SCOPE_KEYS
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

EXPECTED_VERBS = ("show",)

_PROFILE_NAME = "g0-chat-only"
_OTHER_PROFILE_NAME = "incomplete-profile"


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


def _with_profile(tmp_path: Path, profile_name: str = _PROFILE_NAME, name: str = "ws") -> Path:
    root = _initialized(tmp_path, name=name)
    result = intake_service.import_profile(
        root, _epb_selection.load_profile(profile_name), actor=ACTOR
    )
    assert result.ok, result.to_json()
    return root


def _show_argv(root: Path) -> list[str]:
    return ["scope", "show", "--workspace", str(root)]


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _fingerprint(root: Path) -> tuple:
    """Everything a read must leave untouched: the manifest's bytes and mtime, and the tree."""
    manifest = root / WORKSPACE_MANIFEST_NAME
    return (manifest.read_bytes(), manifest.stat().st_mtime_ns, _listing(root))


def _verb_parsers() -> dict[str, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    scope_commands.register(
        cli_main.CommandRegistrar("scope", subparsers, [cli_main._shared_options_parser()])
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


def test_the_scope_group_is_wired_into_the_command_tree():
    group = {group.name: group for group in cli_main.COMMAND_GROUPS}["scope"]
    assert group.module is scope_commands


def test_registered_verbs_are_the_documented_ones():
    assert tuple(_verb_parsers()) == EXPECTED_VERBS


def test_no_verb_redeclares_a_shared_option_or_invents_its_own_root():
    for verb, verb_parser in _verb_parsers().items():
        dests = [action.dest for action in verb_parser._actions]
        assert dests.count("format") == 1, verb
        assert dests.count("workspace") == 1, verb
        options = [option for action in verb_parser._actions for option in action.option_strings]
        assert "--root" not in options, verb


def test_wheel_inventory_requires_the_scope_command_module():
    assert "tools/assessment/workbench/cli/scope_commands.py" in REQUIRED_MODULES


def test_every_verb_is_reachable_through_the_real_tree(capsys):
    for verb in EXPECTED_VERBS:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args(["scope", verb, "--help"])
        help_text = _stdout(capsys)
        assert "--format" in help_text, verb
        assert "--workspace" in help_text, verb


def test_a_pure_read_declares_neither_actor_nor_confirm():
    """Task 17's convention: `--actor` marks a verb that writes an attributable, audited operation.
    `get_scope_view` performs none, so demanding an identity here would make the flag meaningless
    as a signal everywhere else."""
    options = _all_option_strings()
    assert "--actor" not in options
    assert "--confirm" not in options


def test_supplying_actor_or_confirm_is_a_usage_error(tmp_path, capsys):
    root = _with_profile(tmp_path)
    before = _fingerprint(root)

    assert _usage_run(_show_argv(root) + ["--actor", ACTOR], capsys) == cli_main.EXIT_USAGE
    assert _usage_run(_show_argv(root) + ["--confirm"], capsys) == cli_main.EXIT_USAGE
    assert _fingerprint(root) == before


# --------------------------------------------------------------------------
# `scope show`: the resolver's keys, unmodified and correctly nested.
# --------------------------------------------------------------------------


def test_show_reports_the_resolvers_exact_key_set_under_scope(tmp_path, capsys):
    root = _with_profile(tmp_path)
    profile = _epb_selection.load_profile(_PROFILE_NAME)

    code, payload = _json_run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload["ok"] is True
    # Task 11's contract: the scope is nested under `scope`, beside `profile_id` -- not spread
    # across the top level of `data`.
    assert set(payload["data"]) == {"profile_id", "scope"}
    assert payload["data"]["profile_id"] == profile["profile_id"]
    scope = payload["data"]["scope"]
    # An exact set, not a superset and not "some scope data is present". Order is deliberately not
    # asserted *here*: `_output.render_json` serializes with `sort_keys=True`, so the rendered
    # document's key order is alphabetical by construction and says nothing about the service.
    assert set(scope) == set(SCOPE_KEYS)
    assert tuple(scope_service.get_scope_view(root).data["scope"]) == SCOPE_KEYS
    # Round 5's actual regression, made permanent: the two shortened synonyms are absent, and the
    # values are the frozen M2a resolver's own output, unfiltered and unsorted.
    assert "criteria" not in scope
    assert "gates" not in scope
    assert scope == json.loads(json.dumps(scope_resolver.resolve_scope(profile)))


def test_show_emits_exactly_the_services_own_json(tmp_path, capsys):
    """`--format json` is the `Result`'s serialization, not a CLI reshaping of it -- the property
    M2Dc's parity tests will depend on."""
    root = _with_profile(tmp_path)

    code, payload = _json_run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload == scope_service.get_scope_view(root).to_json()


def test_show_makes_exactly_one_service_call_with_the_workspace_as_root(
    tmp_path, monkeypatch, capsys
):
    """Caught only because the group calls `scope_service` through the module attribute."""
    spy = _ServiceSpy(Result.success({"probe": 1}))
    monkeypatch.setattr(scope_service, "get_scope_view", spy)

    code, payload = _json_run(["scope", "show", "--workspace", str(tmp_path)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert len(spy.calls) == 1
    args, kwargs = spy.calls[0]
    assert args == (tmp_path,)
    assert kwargs == {}
    assert payload == spy.result.to_json()


def test_show_renders_a_text_summary_naming_the_two_top_level_keys(tmp_path, capsys):
    root = _with_profile(tmp_path)

    code, out = _run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert out.splitlines()[0] == "ok"
    assert "profile_id:" in out
    assert "scope:" in out


def test_show_recomputes_after_a_different_profile_is_imported(tmp_path, capsys):
    """No cache: the profile behind a workspace is mutable, so a remembered scope is a wrong one."""
    root = _with_profile(tmp_path)
    _, first = _json_run(_show_argv(root), capsys)

    replaced = intake_service.import_profile(
        root, _epb_selection.load_profile(_OTHER_PROFILE_NAME), actor=ACTOR
    )
    assert replaced.ok, replaced.to_json()

    code, second = _json_run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert second["data"] != first["data"]
    assert second["data"]["scope"] == json.loads(
        json.dumps(scope_resolver.resolve_scope(_epb_selection.load_profile(_OTHER_PROFILE_NAME)))
    )


def test_show_writes_nothing_at_all(tmp_path, capsys):
    root = _with_profile(tmp_path)
    before = _fingerprint(root)

    code, _ = _json_run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert _fingerprint(root) == before
    # A read never takes the workspace lock, so its file must not even briefly have existed.
    assert not workspace_lock_path(root).exists()


# --------------------------------------------------------------------------
# Failure paths: ordinary issues, never exceptions.
# --------------------------------------------------------------------------


def test_show_without_an_imported_profile_is_an_explicit_issue(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    code, payload = _json_run(_show_argv(root), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert payload["ok"] is False
    assert _codes(payload) == ["profile-not-imported"]
    assert payload == scope_service.get_scope_view(root).to_json()
    assert _fingerprint(root) == before


def test_show_of_a_missing_workspace_is_an_issue_not_a_crash(tmp_path, capsys):
    code, payload = _json_run(["scope", "show", "--workspace", str(tmp_path / "nowhere")], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert payload["issues"], payload
    assert payload == scope_service.get_scope_view(tmp_path / "nowhere").to_json()
