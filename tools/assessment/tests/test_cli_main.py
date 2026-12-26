"""`tools/assessment/workbench/cli/main.py` + `_output.py` unit tests.

The CLI foundation is plumbing, so these tests pin the two things plumbing can silently get wrong:

1. **The exit-code contract.** 0/1/2/3 are what scripts and (later) M2Db's protocol branch on, and
   exit 1 is reachable by **two distinct code paths** -- a `Result` that carries issues, and a
   `WorkbenchError` escaping a service function uncaught -- so both are exercised separately rather
   than through whichever one happens to be convenient. Exit 3 is asserted to keep the traceback
   (a programming bug surfaced, not flattened into an issue a caller might act on) and to leave
   stdout empty, so no consumer ever sees a half-rendered result alongside a crash.
2. **That `--format json` is the service result's own serialization.** Not "looks similar to" --
   the emitted document is asserted to parse back to exactly `result.to_json()` and to round-trip
   through `Result.from_json` into an equal `Result`, with no extra, renamed or dropped keys. This
   is deliberate groundwork for M2Dc's CLI/extension parity tests: the extension will call the same
   service functions directly, so a CLI that reshaped the payload here would leave those tests
   comparing an invention of this layer against the service layer instead of proving they agree.
   The text renderer is asserted to be derived from that same payload (it can name a `data` key or
   an issue only if the JSON has one), never a second, independent description of a result.

The dispatch tests run against a **stub** command group substituted into `main.COMMAND_GROUPS`:
Tasks 17-20 add the real groups, and testing the plumbing through a real one would make these tests
fail for reasons that have nothing to do with the plumbing. The four real group *names* and the
shared global options are asserted against the real tree.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

try:  # pragma: no cover -- interpreter-version branch, not a behaviour branch
    import tomllib
except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+; tomli is the pinned backport.
    import tomli as tomllib

from tools.assessment.tests._wheel_inventory import (
    EXPECTED_CONSOLE_SCRIPTS,
    REPO_ROOT,
    REQUIRED_MODULES,
)
from tools.assessment.workbench.cli import _output
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError

#: M2Da's four groups, in the order `--help` lists them, plus every group a later plan declared:
#: M3A-1 Task 12's `session`, which conducts an assessment against a workspace's frozen plan of
#: record from a root of its own, and M3B-1a Task 6's `arxml`, whose verbs check a document against
#: the official schema and touch no root at all -- which is why `arxml` stays last. Stated as
#: "M2Da's four, then the delta" rather than as one flat literal, so the assertions below keep
#: saying that M2Da's tree is intact -- which is what they were written for.
M2DA_GROUP_NAMES = ("workspace", "intake", "scope", "plan")
LATER_GROUP_NAMES = ("session", "arxml")
EXPECTED_GROUP_NAMES = M2DA_GROUP_NAMES + LATER_GROUP_NAMES


# --------------------------------------------------------------------------
# Test scaffolding: a stub command group, so the plumbing can be exercised
# before Tasks 17-20 add the real ones.
# --------------------------------------------------------------------------


class _StubGroupModule:
    """Stands in for a Task 17-20 command module: one verb, one recorded handler call."""

    def __init__(self, handler):
        self._handler = handler
        self.calls: list[argparse.Namespace] = []

    def register(self, registrar: cli_main.CommandRegistrar) -> None:
        parser = registrar.add(
            "run",
            help_text="Stub verb used by the CLI foundation tests.",
            handler=self._run,
        )
        parser.add_argument("--flag", action="store_true")

    def _run(self, args: argparse.Namespace) -> Result:
        self.calls.append(args)
        return self._handler(args)


@pytest.fixture
def stub_group(monkeypatch):
    """Substitute a single stub group into the tree and return a factory for its handler."""

    def install(handler) -> _StubGroupModule:
        module = _StubGroupModule(handler)
        monkeypatch.setattr(
            cli_main,
            "COMMAND_GROUPS",
            (cli_main.CommandGroup(name="stub", help_text="Stub group.", module=module),),
        )
        return module

    return install


def _stdout(capsys) -> str:
    return capsys.readouterr().out


# --------------------------------------------------------------------------
# The command tree: the four groups, and the shared global options.
# --------------------------------------------------------------------------


def test_command_groups_are_the_four_documented_groups():
    """M2Da's four, in order and at the front, plus exactly the groups later plans declared."""
    names = tuple(group.name for group in cli_main.COMMAND_GROUPS)

    assert names[: len(M2DA_GROUP_NAMES)] == M2DA_GROUP_NAMES
    assert names == EXPECTED_GROUP_NAMES


def test_help_lists_every_command_group_and_the_global_options(capsys):
    assert cli_main.main(["--help"]) == cli_main.EXIT_SUCCESS

    help_text = _stdout(capsys)
    for name in EXPECTED_GROUP_NAMES:
        assert name in help_text
    assert "--format" in help_text
    assert "--workspace" in help_text
    # The wording, not just the flag: `-w` names two kinds of root since M3A-1 added the session,
    # and a help text that still said "assessment workspace root" would send an assessor looking
    # for a second flag that does not exist. Unguarded until this assertion. Compared with
    # whitespace collapsed, because `argparse` wraps to the terminal width and an assertion that
    # depended on where the break landed would pass or fail by the size of the window.
    assert "an assessment session" in " ".join(help_text.split())


def test_the_program_identity_rendered_into_usage_and_help_is_xavet(capsys):
    """`PROGRAM_NAME` is what `argparse` echoes as `prog`, so it *is* the CLI's public identity.

    Asserted on both surfaces that render it -- `--help` on stdout and the exit-2 usage error on
    stderr -- because `argparse` produces them by different paths. Each carries the negative
    assertion too: the XAVET rename is a hard cutover (plan D1), so the old name must not survive
    anywhere the program names itself.
    """
    assert cli_main.PROGRAM_NAME == "xavet"

    assert cli_main.main(["--help"]) == cli_main.EXIT_SUCCESS
    help_text = _stdout(capsys)
    assert help_text.startswith("usage: xavet")
    assert "a3se" not in help_text

    assert cli_main.main(["nonsense"]) == cli_main.EXIT_USAGE
    usage_error = capsys.readouterr().err
    assert "usage: xavet" in usage_error
    assert "a3se" not in usage_error


def test_every_group_parser_accepts_the_shared_global_options(capsys):
    """Each group's own `--help` carries `--format`/`--workspace` -- declared once, attached to all."""
    for name in EXPECTED_GROUP_NAMES:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args([name, "--help"])
        help_text = _stdout(capsys)
        assert "--format" in help_text, name
        assert "--workspace" in help_text, name


def test_exit_codes_are_the_documented_four():
    assert (
        cli_main.EXIT_SUCCESS,
        cli_main.EXIT_ISSUE,
        cli_main.EXIT_USAGE,
        cli_main.EXIT_INTERNAL,
    ) == (0, 1, 2, 3)


# --------------------------------------------------------------------------
# Exit code 2: argparse usage errors.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param([], id="no-arguments"),
        pytest.param(["nonsense"], id="unknown-group"),
        pytest.param(["workspace"], id="group-without-a-command"),
        pytest.param(["workspace", "nonsense"], id="unknown-command"),
        pytest.param(["--format", "xml", "workspace"], id="unknown-format"),
    ],
)
def test_usage_errors_exit_two(argv, capsys):
    assert cli_main.main(argv) == cli_main.EXIT_USAGE
    capsys.readouterr()


def test_a_group_named_without_a_verb_is_a_usage_error_not_a_crash(capsys):
    """Naming a group and stopping is exit 2, for every group, because every group's verb
    subparser is `required=True`.

    The assertion is about the tree's *shape*, not about which verbs happen to be registered: it
    held when the groups were still empty and it holds now that all four are populated, and in
    neither case does it pass for the other reason.
    """
    for name in EXPECTED_GROUP_NAMES:
        assert cli_main.main([name]) == cli_main.EXIT_USAGE
        capsys.readouterr()


# --------------------------------------------------------------------------
# Exit code 0 and the JSON contract.
# --------------------------------------------------------------------------


def test_successful_result_exits_zero(stub_group, capsys):
    stub_group(lambda args: Result.success({"profile_id": "epb-g0"}))

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_SUCCESS
    assert "profile_id" in _stdout(capsys)


def test_json_format_emits_exactly_the_results_own_serialization(stub_group, capsys):
    result = Result.success({"profile_id": "epb-g0", "scope": {"layers_in_scope": ["L1", "L2"]}})
    stub_group(lambda args: result)

    assert cli_main.main(["stub", "run", "--format", "json"]) == cli_main.EXIT_SUCCESS

    emitted = json.loads(_stdout(capsys))
    assert emitted == result.to_json()
    assert set(emitted) == {"ok", "data", "issues"}
    assert Result.from_json(emitted) == result


def test_json_format_round_trips_a_failed_result_including_issue_fields(stub_group, capsys):
    result = Result.failure(
        [
            Issue(code="profile-not-imported", message="no profile yet", location="objects"),
            Issue(code="workspace-frozen", message="frozen"),
        ],
        data={"partial": True},
    )
    stub_group(lambda args: result)

    assert cli_main.main(["stub", "run", "--format", "json"]) == cli_main.EXIT_ISSUE

    emitted = json.loads(_stdout(capsys))
    assert emitted == result.to_json()
    assert Result.from_json(emitted) == result


def test_format_json_is_accepted_before_the_group_and_after_the_command(stub_group, capsys):
    """A suppressed default is what stops the verb parser overwriting an outer `--format json`."""
    result = Result.success({"key": "value"})
    stub_group(lambda args: result)

    for argv in (["--format", "json", "stub", "run"], ["stub", "run", "--format", "json"]):
        assert cli_main.main(argv) == cli_main.EXIT_SUCCESS
        assert json.loads(_stdout(capsys)) == result.to_json()


def test_default_format_is_text(stub_group, capsys):
    stub_group(lambda args: Result.success({"key": "value"}))

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_SUCCESS

    out = _stdout(capsys)
    assert out.splitlines()[0] == "ok"
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)


def test_format_text_given_explicitly_matches_the_default(stub_group, capsys):
    """`--format text` is a real accepted value, not just the name of what happens by default."""
    stub_group(lambda args: Result.success({"key": "value"}))

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_SUCCESS
    default_output = _stdout(capsys)

    assert cli_main.main(["stub", "run", "--format", "text"]) == cli_main.EXIT_SUCCESS
    assert _stdout(capsys) == default_output


# --------------------------------------------------------------------------
# Exit code 1, by both of its two distinct code paths.
# --------------------------------------------------------------------------


def test_result_with_issues_exits_one(stub_group, capsys):
    stub_group(
        lambda args: Result.failure(Issue(code="workspace-not-found", message="no workspace"))
    )

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_ISSUE

    out = _stdout(capsys)
    assert out.splitlines()[0] == "failed"
    assert "workspace-not-found" in out


def test_uncaught_workbench_error_exits_one_and_renders_its_issue(stub_group, capsys):
    """The second, separate path to exit 1: a `WorkbenchError` the service layer let escape."""

    def raise_workbench_error(args):
        raise WorkbenchError(
            code="content-hash-mismatch",
            message="object does not hash to its own filename",
            location="objects.sut_profile",
        )

    stub_group(raise_workbench_error)

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_ISSUE

    out = _stdout(capsys)
    assert "content-hash-mismatch" in out
    assert "objects.sut_profile" in out


def test_uncaught_workbench_error_is_rendered_as_an_ordinary_failed_result(stub_group, capsys):
    """A JSON consumer cannot tell the two exit-1 paths apart -- both are just a failed `Result`."""
    issue = Issue(code="workspace-path-escape", message="escapes the workspace", location="p")

    def raise_workbench_error(args):
        raise WorkbenchError(issue)

    stub_group(raise_workbench_error)

    assert cli_main.main(["stub", "run", "--format", "json"]) == cli_main.EXIT_ISSUE
    assert json.loads(_stdout(capsys)) == Result.failure(issue).to_json()


# --------------------------------------------------------------------------
# Exit code 3: a genuine programming bug, surfaced rather than swallowed.
# --------------------------------------------------------------------------


def test_unexpected_exception_exits_three_with_a_traceback_and_no_stdout(stub_group, capsys):
    def explode(args):
        raise ZeroDivisionError("deliberate bug")

    stub_group(explode)

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_INTERNAL

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ZeroDivisionError" in captured.err
    assert "deliberate bug" in captured.err
    assert "Traceback" in captured.err


def test_handler_returning_a_non_result_exits_three(stub_group, capsys):
    stub_group(lambda args: {"ok": True})

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_INTERNAL

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "TypeError" in captured.err


def test_a_group_module_that_fails_to_register_exits_three(monkeypatch, capsys):
    """Tree construction is inside the exit-3 guard, so a Task 17-20 wiring bug is a code, not a
    crash escaping a function typed `-> int`."""

    class _BrokenGroupModule:
        def register(self, registrar: cli_main.CommandRegistrar) -> None:
            raise RuntimeError("group module is wired wrong")

    monkeypatch.setattr(
        cli_main,
        "COMMAND_GROUPS",
        (
            cli_main.CommandGroup(
                name="broken", help_text="Broken group.", module=_BrokenGroupModule()
            ),
        ),
    )

    assert cli_main.main(["broken", "run"]) == cli_main.EXIT_INTERNAL

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "group module is wired wrong" in captured.err
    assert "Traceback" in captured.err


def test_an_unrenderable_result_exits_three_rather_than_printing_half_a_document(
    stub_group, capsys
):
    stub_group(lambda args: Result.success({"not-json": object()}))

    assert cli_main.main(["stub", "run", "--format", "json"]) == cli_main.EXIT_INTERNAL

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback" in captured.err


# --------------------------------------------------------------------------
# Dispatch: exactly one handler call, receiving the parsed namespace.
# --------------------------------------------------------------------------


def test_handler_is_called_once_with_the_parsed_namespace(stub_group, tmp_path):
    module = stub_group(lambda args: Result.success(None))

    assert (
        cli_main.main(["stub", "run", "--flag", "--workspace", str(tmp_path)])
        == cli_main.EXIT_SUCCESS
    )

    assert len(module.calls) == 1
    namespace = module.calls[0]
    assert namespace.flag is True
    assert namespace.workspace == tmp_path
    assert namespace.format == _output.TEXT_FORMAT


def test_workspace_option_is_accepted_before_the_group_and_after_the_command(stub_group, tmp_path):
    """The same position-independence as `--format`, and the same trap if a default were declared."""
    module = stub_group(lambda args: Result.success(None))

    for argv in (
        ["--workspace", str(tmp_path), "stub", "run"],
        ["stub", "run", "--workspace", str(tmp_path)],
    ):
        assert cli_main.main(argv) == cli_main.EXIT_SUCCESS
        assert module.calls[-1].workspace == tmp_path


def test_shared_options_declare_no_argparse_default(stub_group):
    """A per-parser default would be copied over an outer value by the subparser namespace copy,
    and `set_defaults` would mutate the parent's shared `Action` objects -- so neither is used."""
    shared = cli_main._shared_options_parser()
    for action in shared._actions:
        assert action.default is argparse.SUPPRESS, action.dest


def test_workspace_option_defaults_to_the_current_directory(stub_group, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = stub_group(lambda args: Result.success(None))

    assert cli_main.main(["stub", "run"]) == cli_main.EXIT_SUCCESS
    assert module.calls[0].workspace == Path.cwd()


def test_a_relative_workspace_option_reaches_the_handler_resolved(
    stub_group, tmp_path, monkeypatch
):
    """Every service below the CLI sees one unambiguous root, whatever the assessor typed.

    Defence in depth rather than the fix for anything -- `storage` returns absolute object paths, so
    `commit` records root-relative manifest entries either way -- but it also keeps every path a
    diagnostic prints a place the assessor can act on.
    """
    (tmp_path / "my-assessment").mkdir()
    monkeypatch.chdir(tmp_path)
    module = stub_group(lambda args: Result.success(None))

    assert cli_main.main(["stub", "run", "-w", "./my-assessment"]) == cli_main.EXIT_SUCCESS

    handed_over = module.calls[0].workspace
    assert handed_over.is_absolute()
    assert handed_over == (tmp_path / "my-assessment").resolve()


@pytest.mark.parametrize("suffix", ["", "/nested"])
def test_a_workspace_the_os_cannot_resolve_still_reaches_the_handler(stub_group, tmp_path, suffix):
    """Resolution is a convenience, never a gate: an unresolvable root is still the command's input.

    A symlink cycle cannot be resolved, and the resolution runs inside
    `main`'s outer exit-3 guard, so an untrusted workspace path used to answer "a genuine
    programming bug" with a traceback. The cycle can sit in an *ancestor*, hence the nested case.
    """
    (tmp_path / "loop-a").symlink_to(tmp_path / "loop-b")
    (tmp_path / "loop-b").symlink_to(tmp_path / "loop-a")
    module = stub_group(lambda args: Result.success(None))

    given = f"{tmp_path / 'loop-a'}{suffix}"
    assert cli_main.main(["stub", "run", "-w", given]) == cli_main.EXIT_SUCCESS
    assert module.calls[0].workspace == Path(given)


def test_a_workspace_the_os_cannot_resolve_is_reported_as_a_workspace_issue(tmp_path, capsys):
    # End to end through a real command: the outcome an assessor sees is exit 1 and a named issue,
    # the same as for any other unusable root -- not exit 3.
    (tmp_path / "loop-a").symlink_to(tmp_path / "loop-b")
    (tmp_path / "loop-b").symlink_to(tmp_path / "loop-a")

    exit_code = cli_main.main(
        ["workspace", "validate", "-w", str(tmp_path / "loop-a"), "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["issues"]


def test_registrar_attaches_the_shared_options_and_the_handler():
    """The registration convention Tasks 17-20 depend on, asserted directly."""
    module = _StubGroupModule(lambda args: Result.success(None))
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    module.register(
        cli_main.CommandRegistrar("stub", subparsers, [cli_main._shared_options_parser()])
    )

    args = parser.parse_args(["run", "--format", "json"])
    assert args.format == "json"
    assert callable(args.handler)


# --------------------------------------------------------------------------
# `_output`: one payload, two renderings, no divergent code path.
# --------------------------------------------------------------------------


def test_output_formats_are_text_and_json():
    assert _output.OUTPUT_FORMATS == ("text", "json")
    assert _output.TEXT_FORMAT == "text"
    assert _output.JSON_FORMAT == "json"


def test_render_rejects_an_unknown_format():
    with pytest.raises(ValueError):
        _output.render(Result.success(None), "yaml")


def test_render_json_is_the_result_payload_verbatim():
    result = Result.success({"b": 1, "a": [1, 2, 3]})
    assert json.loads(_output.render(result, "json")) == result.to_json()


def test_render_text_names_only_what_the_json_payload_contains():
    result = Result.failure(
        Issue(code="stale-review", message="review no longer matches", location="reviews"),
        data={"profile_id": "epb-g0", "status": "reviewed", "objects": {"a": "x", "b": "y"}},
    )

    text = _output.render(result, "text")
    payload = result.to_json()

    assert text.splitlines()[0] == "failed"
    for key in payload["data"]:
        assert key in text
    assert "epb-g0" in text
    assert "stale-review" in text
    assert "review no longer matches" in text
    assert "reviews" in text


def test_render_text_spells_out_what_utf8_cannot_carry():
    """A document can hold half of a surrogate pair, and an issue quotes what it refuses. Printing
    it raises `UnicodeEncodeError`, outside the guard that turns an exception into exit 3."""
    result = Result.failure(
        Issue(code="input-file-invalid", message="no \ud800", location="a\udfff.yaml"),
        data={"key\ud800": "value\ud800", "document": "text"},
    )

    text = _output.render(result, "text")
    _, notes = _output.render_document(result, "document")

    assert "issue [input-file-invalid] no \\ud800 (at a\\udfff.yaml)" in text
    assert "key\\ud800" in text
    assert text.encode("utf-8") and notes.encode("utf-8")


def test_render_text_omits_the_location_clause_when_the_issue_has_none():
    """`location` is optional in the JSON, so the text line must not invent an empty `(at )`."""
    text = _output.render(
        Result.failure(Issue(code="workspace-frozen", message="workspace is frozen")), "text"
    )

    assert "(at" not in text
    assert "issue [workspace-frozen] workspace is frozen" in text


def test_render_text_of_a_successful_dataless_result_is_one_line():
    assert _output.render(Result.success(None), "text") == "ok"


def test_render_text_summarises_containers_rather_than_dumping_them():
    result = Result.success({"items": [1, 2, 3], "one": ["x"], "empty": {}, "nested": {"k": "v"}})
    text = _output.render(result, "text")

    assert "[3 items]" in text
    assert "[1 item]" in text
    assert "{}" in text
    assert "{k}" in text


def test_render_text_elides_a_very_long_string_value():
    result = Result.success({"note": "x" * 500})
    line = [ln for ln in _output.render(result, "text").splitlines() if "note" in ln][0]

    assert line.endswith("...")
    assert len(line) < 200


def test_render_text_renders_scalars_as_json_spells_them():
    result = Result.success({"frozen": True, "count": 2, "missing": None, "ratio": 0.5})
    text = _output.render(result, "text")

    assert "frozen: true" in text
    assert "count: 2" in text
    assert "missing: null" in text
    assert "ratio: 0.5" in text


# --------------------------------------------------------------------------
# Packaging: the console entry point and the CLI package (this task's
# `pyproject.toml`/inventory changes; `test_packaging.py` builds the wheel).
# --------------------------------------------------------------------------


def _pyproject() -> dict:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


def test_pyproject_registers_exactly_the_declared_console_entry_points():
    # Compared for equality, not membership: hard cutover (plan D1) means no console script this
    # project did not deliberately declare is installed -- not an `a3se` alias, and not anything
    # else. `scripts["xavet"] == ...` would still pass with an alias declared next to it.
    #
    # M2Db-1 task 8 added the second entry, `xavet-service`. The expectation is shared with
    # `test_packaging.py` (`_wheel_inventory.EXPECTED_CONSOLE_SCRIPTS`) rather than restated: this
    # test reads the *declaration* in `pyproject.toml` and that one reads what the built wheel
    # actually installs, and two literals would let a half-applied change pass both.
    scripts = _pyproject()["project"]["scripts"]
    assert scripts == EXPECTED_CONSOLE_SCRIPTS
    # Non-vacuous about the entry this module is actually about.
    assert scripts["xavet"] == "tools.assessment.workbench.cli.main:main"


def test_pyproject_packages_include_the_cli_package():
    packages = _pyproject()["tool"]["setuptools"]["packages"]
    assert "tools.assessment.workbench" in packages
    assert "tools.assessment.workbench.cli" in packages


def test_wheel_inventory_requires_the_cli_modules():
    assert "tools/assessment/workbench/cli/main.py" in REQUIRED_MODULES
    assert "tools/assessment/workbench/cli/_output.py" in REQUIRED_MODULES
