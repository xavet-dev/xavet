"""`tools/assessment/workbench/cli/workspace_commands.py` unit tests.

The first real command group, so these tests pin down two separate things, and deliberately keep
them separate:

1. **The group is a faithful wrapper and nothing more.** Each verb is asserted, through a spy on the
   service module attribute, to make exactly one call, to pass `args.workspace` as `root`, and to
   return that call's `Result` unchanged -- and, with `--format json`, to emit exactly that
   `Result`'s own JSON. A CLI that reshaped, re-ordered or "helpfully" summarised a service result
   here would leave M2Db's extension and M2Dc's parity tests comparing two different descriptions of
   the same workspace.
2. **`--confirm` is the authorization boundary, not a hint.** `repair_workspace`'s `confirmed`
   parameter is what stands between a diagnosis and a rewritten manifest, so the flag is asserted to
   arrive as a real `True`/`False` (identity, not truthiness -- an unparsed CLI string must never be
   able to authorize a consequential action, the strict style Task 14 established), and the
   no-`--confirm` run is asserted to change **nothing on disk**: manifest bytes, manifest mtime and
   audit-log bytes all compared before and after.

The inconsistency the repair tests act on is produced by really crashing a real commit
(`_workbench_fixtures.inject_crash_after_manifest_replace`), never by hand-editing a manifest, for
the same reason Task 8's own tests do it that way: what is repaired must be exactly what an
interruption leaves behind.

`validate` is exercised against a workspace with a real inconsistency *and* asserted to write
nothing, because the CLI is the easiest place to accidentally make a read-only diagnosis mutating --
a stray `--confirm`-shaped default, a repair call slipped in "while we are here" -- and the service
layer's own read-only guarantee is worth nothing if the wrapper breaks it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._cli_runs import ACTOR, _initialized, _ServiceSpy, _stdout
from tools.assessment.tests._wheel_inventory import REQUIRED_MODULES
from tools.assessment.workbench import audit, commit, workspace, workspace_repair
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.cli import workspace_commands
from tools.assessment.workbench.errors import Issue, Result
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.workspace import (
    WORKSPACE_MANIFEST_NAME,
    _load_layout,
    open_workspace,
    validate_workspace,
)

EXPECTED_VERBS = ("init", "show", "validate", "repair")

#: Captured at import, before any test patches it (`_unaudited` restores the real appender).
_real_append = audit.append_audit_event


def _run(argv, capsys) -> tuple[int, str]:
    """Run one `xavet` command line and return `(exit_code, stdout)`."""
    code = cli_main.main(argv)
    return code, _stdout(capsys)


def _json_run(argv, capsys) -> tuple[int, dict]:
    """Run one command line with `--format json` and return `(exit_code, parsed payload)`."""
    code, out = _run(list(argv) + ["--format", "json"], capsys)
    return code, json.loads(out)


def _unaudited(tmp_path: Path, monkeypatch, name: str = "ws") -> Path:
    """A workspace whose `last_operation` a crash left unaudited -- a real repairable state."""
    root = _initialized(tmp_path, name=name)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        commit.commit_workspace_change(
            root,
            layout=_load_layout(root),
            operation_type="profile-imported",
            actor=ACTOR,
            detail={"profile_id": "sut-profile-under-test"},
        )
    monkeypatch.setattr(audit, "append_audit_event", _real_append)
    return root


def _fingerprint(root: Path) -> tuple:
    """Everything a write would disturb: manifest bytes, manifest mtime, audit-log bytes."""
    manifest = root / WORKSPACE_MANIFEST_NAME
    log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    return (
        manifest.read_bytes(),
        manifest.stat().st_mtime_ns,
        log.read_bytes() if log.exists() else None,
    )


def _spy(monkeypatch, module, name: str, result: Result) -> _ServiceSpy:
    """Replace `<module>.<name>` with a spy -- caught only because the group calls it as a module
    attribute, which is exactly the property this pins down."""
    spy = _ServiceSpy(result)
    monkeypatch.setattr(module, name, spy)
    return spy


# --------------------------------------------------------------------------
# Registration: the two-line `main.py` wiring and the shared-option convention.
# --------------------------------------------------------------------------


def test_the_workspace_group_is_wired_into_the_command_tree():
    group = {group.name: group for group in cli_main.COMMAND_GROUPS}["workspace"]
    assert group.module is workspace_commands


def test_registered_verbs_are_the_documented_ones():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    workspace_commands.register(
        cli_main.CommandRegistrar("workspace", subparsers, [cli_main._shared_options_parser()])
    )

    assert tuple(subparsers.choices) == EXPECTED_VERBS


def test_no_verb_redeclares_a_shared_option_or_invents_its_own_root():
    """`--format`/`--workspace` come from the shared parent exactly once; `--root` never exists."""
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    workspace_commands.register(
        cli_main.CommandRegistrar("workspace", subparsers, [cli_main._shared_options_parser()])
    )

    for verb, verb_parser in subparsers.choices.items():
        dests = [action.dest for action in verb_parser._actions]
        assert dests.count("format") == 1, verb
        assert dests.count("workspace") == 1, verb
        options = [option for action in verb_parser._actions for option in action.option_strings]
        assert "--root" not in options, verb


def test_wheel_inventory_requires_the_workspace_command_module():
    assert "tools/assessment/workbench/cli/workspace_commands.py" in REQUIRED_MODULES


def test_every_verb_is_reachable_through_the_real_tree(capsys):
    for verb in EXPECTED_VERBS:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args(["workspace", verb, "--help"])
        help_text = _stdout(capsys)
        assert "--format" in help_text, verb
        assert "--workspace" in help_text, verb


# --------------------------------------------------------------------------
# `workspace init`
# --------------------------------------------------------------------------


def test_init_creates_a_workspace_and_exits_zero(tmp_path, capsys):
    root = tmp_path / "ws"

    code, _ = _run(["workspace", "init", "--workspace", str(root), "--actor", ACTOR], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert (root / WORKSPACE_MANIFEST_NAME).exists()
    assert not (root / "frozen").exists()


def test_init_json_output_is_exactly_the_services_own_result(tmp_path, capsys):
    """`init_workspace` returns the freshly-read descriptor, so the same descriptor read back
    afterwards is the byte-for-byte comparison this parity assertion needs."""
    root = tmp_path / "ws"

    code, payload = _json_run(
        ["workspace", "init", "--workspace", str(root), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload == open_workspace(root).to_json()
    assert payload["data"]["last_operation"]["actor"] == ACTOR
    assert payload["data"]["last_operation"]["operation_type"] == workspace.INIT_OPERATION_TYPE


def test_init_calls_the_service_once_with_the_workspace_option_as_root(
    tmp_path, monkeypatch, capsys
):
    spy = _spy(monkeypatch, workspace, "init_workspace", Result.success({"root": str(tmp_path)}))

    code, payload = _json_run(
        ["workspace", "init", "--workspace", str(tmp_path), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert len(spy.calls) == 1
    args, kwargs = spy.calls[0]
    assert args == (tmp_path,)
    assert kwargs == {"actor": ACTOR}
    assert payload == spy.result.to_json()


def test_init_without_an_actor_is_a_usage_error(tmp_path, capsys):
    """Every audited operation is attributed to a named assessor; there is no default identity."""
    root = tmp_path / "ws"

    assert cli_main.main(["workspace", "init", "--workspace", str(root)]) == cli_main.EXIT_USAGE
    capsys.readouterr()
    assert not root.exists()


def test_double_init_is_refused_with_the_services_own_issue(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    code, payload = _json_run(
        ["workspace", "init", "--workspace", str(root), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["workspace-already-initialized"]
    assert _fingerprint(root) == before


# --------------------------------------------------------------------------
# `workspace show`
# --------------------------------------------------------------------------


def test_show_emits_exactly_the_open_workspace_result(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, payload = _json_run(["workspace", "show", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload == open_workspace(root).to_json()


def test_show_of_a_directory_that_is_not_a_workspace_exits_one(tmp_path, capsys):
    code, payload = _json_run(["workspace", "show", "--workspace", str(tmp_path)], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["workspace-not-found"]


def test_show_changes_nothing(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    assert _run(["workspace", "show", "--workspace", str(root)], capsys)[0] == (
        cli_main.EXIT_SUCCESS
    )

    assert _fingerprint(root) == before


# --------------------------------------------------------------------------
# `workspace validate` -- read-only, and asserted to stay that way.
# --------------------------------------------------------------------------


def test_validate_of_a_healthy_workspace_exits_zero_and_matches_its_service(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, payload = _json_run(["workspace", "validate", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload == validate_workspace(root).to_json()
    assert payload["data"]["repairs_available"] == []


def test_validate_reports_a_real_inconsistency_and_exits_one(tmp_path, monkeypatch, capsys):
    root = _unaudited(tmp_path, monkeypatch)

    code, payload = _json_run(["workspace", "validate", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["unaudited-prior-operation"]
    assert payload["data"]["repairs_available"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert payload == validate_workspace(root).to_json()


def test_validate_writes_absolutely_nothing_even_when_it_finds_a_repairable_state(
    tmp_path, monkeypatch, capsys
):
    root = _unaudited(tmp_path, monkeypatch)
    before = _fingerprint(root)

    assert _run(["workspace", "validate", "--workspace", str(root)], capsys)[0] == (
        cli_main.EXIT_ISSUE
    )

    assert _fingerprint(root) == before
    assert not workspace_lock_path(root).exists()
    # Still repairable: the diagnosis did not quietly become the fix.
    assert validate_workspace(root).data["repairs_available"] == [
        workspace.REPAIR_MISSING_AUDIT_ENTRY
    ]


def test_validate_takes_no_confirm_flag(tmp_path, capsys):
    """A read-only verb must not even offer the authorization flag."""
    root = _initialized(tmp_path)

    assert (
        cli_main.main(["workspace", "validate", "--workspace", str(root), "--confirm"])
        == cli_main.EXIT_USAGE
    )
    capsys.readouterr()


# --------------------------------------------------------------------------
# `workspace repair` -- `--confirm` is the authorization boundary.
# --------------------------------------------------------------------------


def test_repair_without_confirm_changes_nothing_and_exits_one(tmp_path, monkeypatch, capsys):
    root = _unaudited(tmp_path, monkeypatch)
    before = _fingerprint(root)

    code, payload = _json_run(
        ["workspace", "repair", "--workspace", str(root), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["confirmation-required"]
    assert _fingerprint(root) == before
    assert validate_workspace(root).data["repairs_available"] == [
        workspace.REPAIR_MISSING_AUDIT_ENTRY
    ]


def test_repair_with_confirm_fixes_the_inconsistency_and_exits_zero(tmp_path, monkeypatch, capsys):
    root = _unaudited(tmp_path, monkeypatch)

    code, payload = _json_run(
        ["workspace", "repair", "--workspace", str(root), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["repairs"] == [workspace.REPAIR_MISSING_AUDIT_ENTRY]
    assert payload["data"]["recovered_operation_ids"]
    after = validate_workspace(root)
    assert after.ok, after.to_json()
    assert after.data["repairs_available"] == []


def test_repair_of_a_workspace_path_the_filesystem_rejects_exits_one(tmp_path, capsys):
    # The external reviewer's own repro. `repair`'s pre-lock probe used to call `Path.exists()`
    # bare, and a component longer than the filesystem allows raises `ENAMETOOLONG` out of it --
    # so the CLI answered exit 3 with a traceback, which its own contract reserves for "a genuine
    # programming bug". A path the assessor typed is untrusted input, not a bug.
    code, payload = _json_run(
        [
            "workspace",
            "repair",
            "--workspace",
            str(tmp_path / ("n" * 300)),
            "--actor",
            ACTOR,
            "--confirm",
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["workspace-root-invalid"]


def test_repair_of_a_healthy_workspace_is_an_idempotent_success(tmp_path, capsys):
    root = _initialized(tmp_path)
    before = _fingerprint(root)

    code, payload = _json_run(
        ["workspace", "repair", "--workspace", str(root), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["repairs"] == []
    assert _fingerprint(root) == before


@pytest.mark.parametrize(
    "argv_tail, expected",
    [
        pytest.param(["--confirm"], True, id="confirmed"),
        pytest.param([], False, id="not-confirmed"),
    ],
)
def test_repair_passes_confirmation_as_a_real_bool(
    tmp_path, monkeypatch, capsys, argv_tail, expected
):
    """`confirmed` is compared with `is True` in the service layer, so the flag has to arrive as an
    actual `bool` -- never the string `"--confirm"` or a truthy stand-in."""
    spy = _spy(monkeypatch, workspace_repair, "repair_workspace", Result.success({"repairs": []}))

    code, payload = _json_run(
        ["workspace", "repair", "--workspace", str(tmp_path), "--actor", ACTOR] + argv_tail,
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    args, kwargs = spy.calls[0]
    assert args == (tmp_path,)
    assert kwargs["actor"] == ACTOR
    assert kwargs["confirmed"] is expected
    assert payload == spy.result.to_json()


def test_repair_without_an_actor_is_a_usage_error(tmp_path, monkeypatch, capsys):
    root = _unaudited(tmp_path, monkeypatch)
    before = _fingerprint(root)

    assert (
        cli_main.main(["workspace", "repair", "--workspace", str(root), "--confirm"])
        == cli_main.EXIT_USAGE
    )
    capsys.readouterr()
    assert _fingerprint(root) == before


def test_repair_reports_a_missing_workspace_as_an_ordinary_issue(tmp_path, capsys):
    code, payload = _json_run(
        ["workspace", "repair", "--workspace", str(tmp_path), "--actor", ACTOR, "--confirm"],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["workspace-not-found"]


# --------------------------------------------------------------------------
# Cross-cutting: the wrapper adds nothing of its own.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb, service_module, service_name, argv_tail",
    [
        pytest.param("init", workspace, "init_workspace", ["--actor", ACTOR], id="init"),
        pytest.param("show", workspace, "open_workspace", [], id="show"),
        pytest.param("validate", workspace, "validate_workspace", [], id="validate"),
        pytest.param(
            "repair", workspace_repair, "repair_workspace", ["--actor", ACTOR], id="repair"
        ),
    ],
)
def test_each_verb_returns_its_services_result_unchanged(
    tmp_path, monkeypatch, capsys, verb, service_module, service_name, argv_tail
):
    result = Result.failure(
        Issue(code="fabricated-issue", message="only the service decides", location="objects"),
        data={"probe": [1, 2, 3]},
    )
    spy = _spy(monkeypatch, service_module, service_name, result)

    code, payload = _json_run(["workspace", verb, "--workspace", str(tmp_path)] + argv_tail, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert len(spy.calls) == 1
    assert payload == result.to_json()
    assert Result.from_json(payload) == result


def test_text_format_summarises_the_same_result(tmp_path, capsys):
    root = _initialized(tmp_path)

    code, out = _run(["workspace", "validate", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert out.splitlines()[0] == "ok"
    assert "repairs_available" in out


# --------------------------------------------------------------------------
# `--actor` text that no line-oriented reader can carry
# --------------------------------------------------------------------------

#: The three characters `commit._FORBIDDEN_OPERATION_CHARACTERS` refuses, through the surface an
#: assessor actually types them at. Named rather than inlined: as literals they are invisible.
LINE_SEPARATOR_CHARACTERS = {
    "U+2028": "\u2028",
    "U+2029": "\u2029",
    "U+0085": "\u0085",
}


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_init_refuses_an_actor_carrying_a_line_separator_instead_of_bricking_the_workspace(
    name, tmp_path, capsys
):
    # The whole defect, at the surface it arrived through. `--actor` is unconstrained assessor input
    # and these characters ride in with text pasted from a PDF or a web page; before the fix this
    # command exited 0, reported `ok: true`, and left a workspace whose first audit line read back
    # as two unparseable fragments -- terminally `audit-log-corrupt`, with `commit`, `validate` and
    # `repair` all failing closed and no sanctioned way out. It is now a clean refusal that writes
    # nothing at all.
    root = tmp_path / "ws"

    code, payload = _json_run(
        [
            "workspace",
            "init",
            "--workspace",
            str(root),
            "--actor",
            "Alice" + LINE_SEPARATOR_CHARACTERS[name] + "Smith",
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert payload["ok"] is False
    assert [issue["code"] for issue in payload["issues"]] == ["operation-invalid"]
    assert name in payload["issues"][0]["message"]
    # Nothing was created: no half-built workspace, no log to correct out of band.
    assert not root.exists()


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_a_workspace_whose_audit_log_carries_a_line_separator_stays_usable(name, tmp_path, capsys):
    # The reader/writer half, through the CLI: a log line legitimately carrying one of these
    # characters (appended here the way `repair_workspace`'s catch-up and any older workbench would)
    # must still validate, still report no repairs, and still accept the next command.
    root = _initialized(tmp_path)
    audit.append_audit_event(
        root,
        {
            "event_id": "op-" + "c" * 32,
            "event_type": "workspace-validated",
            "occurred_at": "2026-07-28T09:00:00Z",
            "actor": "Alice" + LINE_SEPARATOR_CHARACTERS[name] + "Smith",
            "detail": {"note": "pasted" + LINE_SEPARATOR_CHARACTERS[name] + "text"},
        },
    )

    code, payload = _json_run(["workspace", "validate", "--workspace", str(root)], capsys)

    assert code == cli_main.EXIT_SUCCESS, payload
    assert payload["ok"] is True
    assert payload["issues"] == []
    # And the workspace still accepts a mutating command afterwards.
    assert audit.read_audit_log(root).ok
    code, payload = _json_run(["workspace", "show", "--workspace", str(root)], capsys)
    assert code == cli_main.EXIT_SUCCESS, payload
