"""Unit tests of `tools/assessment/workbench/cli/session_commands.py` and of the verb modules it
registers.

The group is the release-bearing interface for M3A-1, so these tests are aimed at the
four ways a CLI stops being a thin front end:

1. **`--format json` is the service `Result`'s own JSON, byte for byte.** A CLI that reshaped,
   flattened or enriched a payload here would be inventing a second contract beside the service one,
   and M3D's views are projections of the service's. Asserted by equality against the service call's
   own `to_json()`, and separately by a spy proving exactly one service call per handler.

2. **`--actor` is required on every mutating verb and absent from every read.** That is what makes
   the flag a signal rather than decoration: `show` and `validate` take none, because there is no
   operation to attribute.

3. **The kind/ref pairing is the *service's* rule.** `--ref` is optional to `argparse`, and the
   refusal for a `developer-instructions` without one is exit **1** (`declaration-ref-invalid`), not
   exit 2. A cross-argument rule expressed in the parser as well would be a rule with two spellings,
   and only one of them would be reachable from the protocol.

4. **The exit-code contract.** 0 for success, 1 for a refusal the service reports, 2 for a usage
   error `argparse` catches -- and a well-formed command naming a file that is not there is 1, not
   2, because nothing about the command line was wrong.

The three `trial-*` verbs M3A-2a Task 12 adds are held to all four, and to two more that are theirs:
`--performed-by` is a participant id the *service* resolves against the frozen register (so an
unregistered one is exit 1, never a usage error), and `trial-close` follows `open`/`repair`'s
confirmation convention exactly -- exit 1 with `confirmation-required` and not one byte written.

The two `evidence-*` verbs Task 13 adds are held to the same four and to the split point 3 states,
in the one place this group has two kinds of closed set at once: `--kind`, `--source` and
`--completeness` are vocabulary terms and are `argparse` `choices` read from the vocabulary itself
(exit 2 for a value outside them, and asserted *against the accessor* rather than against a list
written out here, which would be the second spelling the rule exists to prevent), while
`--collected-by`, `--trial` and `--supersedes` name things only the session holds and are resolved
by the service (exit 1). `--artifact-digest` is neither: it is passed through untouched and its
shape is the schema's answer at the service boundary.

M3C's three verbs are held to the same four. `report` is the one verb that is a read or a write by
its own flag, so it is in neither `MUTATING_VERBS` nor `READ_ONLY_VERBS` and has its own assertions,
and the one whose text output is a document.

This file covers what the whole group shares, the verbs that build a session, and `close`'s
`--confirm`. The other verbs have their own files:

- `test_cli_session_trials.py`: the `trial-*` and `evidence-*` verbs;
- `test_cli_session_closed_sets.py`: the closed sets and the ids of `evidence-add`;
- `test_cli_session_input_checkpoint.py`: the `input-checkpoint-*` verbs and `input-fact`;
- `test_cli_session_outcomes.py` and `test_cli_session_outcome_runs.py`: `correct-participant`,
  `checkpoint`, `evidence-resolve`, `gate-record`, `checkpoint-show` and `close`;
- `test_cli_session_report.py`: `compare`, `verdicts` and `report`, and every issue code M3C added.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._cli_session import (
    ACTOR,
    EXPECTED_VERBS,
    INPUT_CHECKPOINT_VERBS,
    MUTATING_VERBS,
    READ_ONLY_VERBS,
    TASK17_VERBS,
    TRIAL_VERBS,
    _compare_argv,
    _evidence_argv,
    _file,
    _files,
    _frozen_workspace,
    _input_checkpoint_argv,
    _issue_codes,
    _open_session,
    _open_session_with_input_checkpoint,
    _open_session_with_trial,
    _participant_args,
    _ready,
    _session,
    _stdout,
    _task17_argv,
    _trial_argv,
    _verb_action,
)
from tools.assessment.workbench import (
    declaration_service,
    participant_service,
    session_repair_service,
    session_service,
    session_view_service,
)
from tools.assessment.workbench.cli import (
    _session_options,
    session_evidence_commands,
    session_input_checkpoint_commands,
    session_lifecycle_commands,
    session_outcome_commands,
    session_report_commands,
    session_setup_commands,
    session_trial_commands,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.lock import workspace_lock_path

#: Each verb module of the group and the verbs it registers, in order.
SESSION_VERB_MODULES = (
    (
        session_setup_commands,
        ("init", "add-participant", "correct-participant", "declare", "open"),
    ),
    (session_trial_commands, ("trial-start", "trial-action", "trial-close")),
    (session_evidence_commands, ("evidence-add", "evidence-show")),
    (
        session_input_checkpoint_commands,
        ("input-checkpoint-start", "input-fact", "input-checkpoint-close"),
    ),
    (
        session_outcome_commands,
        ("checkpoint", "evidence-resolve", "gate-record", "checkpoint-show"),
    ),
    (session_report_commands, ("compare", "verdicts", "report")),
    (session_lifecycle_commands, ("close", "show", "validate", "repair")),
)

#: The verbs M3A-2a Task 13 added, which take an artifact into an *open* session and show what it
#: holds. `evidence-add` writes and `evidence-show` never does.
EVIDENCE_VERBS = ("evidence-add", "evidence-show")


# --------------------------------------------------------------------------
# Wiring
# --------------------------------------------------------------------------


def test_the_group_registers_exactly_the_declared_flat_verbs():
    parser = cli_main.build_parser()
    group_action = next(action for action in parser._subparsers._group_actions if action.choices)
    session_parser = group_action.choices["session"]
    verb_action = next(
        action for action in session_parser._subparsers._group_actions if action.choices
    )

    assert tuple(verb_action.choices) == EXPECTED_VERBS


@pytest.mark.parametrize(
    ("module", "verbs"),
    SESSION_VERB_MODULES,
    ids=[module.__name__.rpartition(".")[2] for module, _ in SESSION_VERB_MODULES],
)
def test_a_verb_module_registers_exactly_its_own_verbs_in_order(module, verbs):
    subparsers = argparse.ArgumentParser().add_subparsers()
    module.register(
        cli_main.CommandRegistrar("session", subparsers, [cli_main._shared_options_parser()])
    )

    assert tuple(subparsers.choices) == verbs


def test_the_verb_modules_together_hold_every_verb_of_the_group_in_order():
    assert tuple(verb for _, verbs in SESSION_VERB_MODULES for verb in verbs) == EXPECTED_VERBS


def test_close_documents_every_precondition_it_refuses_on():
    """The CLI surface is what an operator reads *before* running the verb, so a close that refuses
    for a reason its own description does not mention is a surprise the tool created.

    Added review round 6: the description named the input checkpoint, the trials and the control
    points, and was silent about check 7 -- which review round 5 had added and which refuses over a
    recorded outcome the evidence base no longer supports."""
    parser = cli_main.build_parser()
    group_action = next(action for action in parser._subparsers._group_actions if action.choices)
    verb_action = next(
        action
        for action in group_action.choices["session"]._subparsers._group_actions
        if action.choices
    )

    description = verb_action.choices["close"].description

    assert "input checkpoint must be closed" in description
    assert "trial may still be in progress" in description
    assert "control point" in description
    assert "supportable" in description
    assert "come into conflict" in description
    # M3C's two: check 9, and the contradiction check 7 gained.
    assert "must have its comparison" in description
    assert "comparison contradicts" in description


def test_the_module_is_declared_in_the_packaging_inventory():
    from tools.assessment.tests._wheel_inventory import REQUIRED_MODULES

    assert "tools/assessment/workbench/cli/session_commands.py" in REQUIRED_MODULES


@pytest.mark.parametrize("verb", MUTATING_VERBS)
def test_every_mutating_verb_requires_an_actor(verb, tmp_path, capsys):
    root = _session(tmp_path)
    argv = ["session", verb, "-w", str(root)]
    if verb == "init":
        argv += ["--from-frozen", str(tmp_path / "workspace")]
    if verb == "add-participant":
        argv += _participant_args()
    if verb == "declare":
        argv += ["--kind", "configuration-baseline", "--file", str(_file(tmp_path))]
    if verb in TRIAL_VERBS:
        # Every other required option supplied, so `--actor` is the only thing missing and exit 2
        # is about the flag under test rather than about the first omission `argparse` happens to
        # notice.
        argv += [
            arg
            for arg in _trial_argv(verb, root, "tri-" + "0" * 32)[4:]
            if arg not in ("--actor", ACTOR)
        ]
    if verb in EVIDENCE_VERBS:
        argv += [
            arg for arg in _evidence_argv(verb, root, tmp_path)[4:] if arg not in ("--actor", ACTOR)
        ]
    if verb in INPUT_CHECKPOINT_VERBS:
        argv += [
            arg for arg in _input_checkpoint_argv(verb, root)[4:] if arg not in ("--actor", ACTOR)
        ]
    if verb in TASK17_VERBS:
        argv += [arg for arg in _task17_argv(verb, root)[4:] if arg not in ("--actor", ACTOR)]
    if verb == "compare":
        argv += [arg for arg in _compare_argv(root)[4:] if arg not in ("--actor", ACTOR)]

    assert cli_main.main(argv) == cli_main.EXIT_USAGE


@pytest.mark.parametrize("verb", READ_ONLY_VERBS)
def test_no_read_only_verb_accepts_an_actor(verb, tmp_path):
    root = _session(tmp_path)

    assert (
        cli_main.main(["session", verb, "-w", str(root), "--actor", ACTOR]) == cli_main.EXIT_USAGE
    )


@pytest.mark.parametrize("verb", READ_ONLY_VERBS)
def test_a_read_only_verb_takes_no_lock(verb, tmp_path, monkeypatch):
    """A read has to be runnable against a session another operation is currently writing.

    Spied on the acquisition rather than asserted over the lock *file*: `lock.py` removes the file
    on release, so `not workspace_lock_path(root).exists()` is satisfied by every verb in the
    package -- `init`, `declare`, `open` included -- and a read verb that started taking the write
    lock would slip straight through it."""
    root = _session(tmp_path)
    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    cli_main.main(["session", verb, "-w", str(root)])

    assert taken == []
    assert not workspace_lock_path(root).exists()


def test_the_lock_acquisition_spy_sees_a_verb_that_does_take_the_lock(tmp_path, monkeypatch):
    """The control for the test above: a writing verb through the same spy records an acquisition,
    so an empty list there is an observation and not a spy that never fires."""
    root = _session(tmp_path)
    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    assert (
        cli_main.main(
            ["session", "add-participant", "-w", str(root), "--actor", ACTOR] + _participant_args()
        )
        == cli_main.EXIT_SUCCESS
    )

    assert taken == [str(root)]


# --------------------------------------------------------------------------
# The option helpers the `session` modules share
# --------------------------------------------------------------------------


@pytest.mark.parametrize("values", [None, []])
def test_one_checkpoint_is_none_when_the_option_was_not_given(values):
    assert _session_options.one_checkpoint(values) is None


def test_one_checkpoint_is_the_single_value_given():
    assert _session_options.one_checkpoint(["ckp-a"]) == "ckp-a"


def test_one_checkpoint_refuses_a_second_value():
    with pytest.raises(argparse.ArgumentError, match="may be given once here"):
        _session_options.one_checkpoint(["ckp-a", "ckp-b"])


def test_the_review_pair_names_its_subject_and_keeps_its_two_flags_exclusive(capsys):
    parser = argparse.ArgumentParser()
    _session_options.add_review_pair(parser, subject="determination")

    reviewed_by = next(a for a in parser._actions if a.option_strings == ["--reviewed-by"])
    assert "reviewed this determination" in reviewed_by.help

    absent = parser.parse_args([])
    assert (absent.reviewed_by, absent.execution_independent) == (None, None)
    assert parser.parse_args(["--execution-independent"]).execution_independent is True
    assert parser.parse_args(["--not-execution-independent"]).execution_independent is False

    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["--execution-independent", "--not-execution-independent"])
    assert refused.value.code == cli_main.EXIT_USAGE
    assert "not allowed with argument" in capsys.readouterr().err


# --------------------------------------------------------------------------
# One service call per handler, and the JSON is the service's own
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb,module,service_name,argv_extra",
    [
        ("show", session_view_service, "get_session_view", []),
        ("validate", session_view_service, "validate_session", []),
    ],
)
def test_a_read_verb_makes_exactly_one_service_call(
    verb, module, service_name, argv_extra, tmp_path, monkeypatch
):
    root = _session(tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append(Path(root_arg))
        return sentinel

    monkeypatch.setattr(module, service_name, _spy)

    assert cli_main.main(["session", verb, "-w", str(root)] + argv_extra) == (cli_main.EXIT_SUCCESS)
    assert calls == [root]


def test_show_json_is_exactly_the_service_result(tmp_path, capsys):
    root = _ready(tmp_path)
    capsys.readouterr()  # drop the setup commands' output; only this command's is under test

    assert cli_main.main(["session", "show", "-w", str(root), "--format", "json"]) == (
        cli_main.EXIT_SUCCESS
    )

    printed = json.loads(_stdout(capsys))
    assert printed == session_view_service.get_session_view(root).to_json()


def test_validate_json_is_exactly_the_service_result(tmp_path, capsys):
    root = _ready(tmp_path)
    capsys.readouterr()  # drop the setup commands' output; only this command's is under test

    assert cli_main.main(["session", "validate", "-w", str(root), "--format", "json"]) == (
        cli_main.EXIT_SUCCESS
    )

    printed = json.loads(_stdout(capsys))
    assert printed == session_view_service.validate_session(root).to_json()


def test_init_json_carries_the_plan_binding(tmp_path, capsys):
    source = _frozen_workspace(tmp_path)
    capsys.readouterr()

    assert (
        cli_main.main(
            [
                "session",
                "init",
                "-w",
                str(tmp_path / "session"),
                "--from-frozen",
                str(source),
                "--actor",
                ACTOR,
                "--format",
                "json",
            ]
        )
        == cli_main.EXIT_SUCCESS
    )

    printed = json.loads(_stdout(capsys))
    assert printed["data"]["session"]["plan_binding"]["freeze_id"]
    assert printed["issues"] == []


@pytest.mark.parametrize("verb", EXPECTED_VERBS)
def test_every_verb_renders_in_text_format(verb, tmp_path, capsys):
    # `--format text` is a strictly derived summary of the same payload; it can only ever say less,
    # never something different.
    #
    # An *open* session with a trial already on it, not `_ready`'s declaring one: three of these
    # verbs only exist against an open session, and a parametrization that reached them in a state
    # they refuse from would be asserting that a refusal renders rather than that the verb does.
    # The four declaring verbs are refused here instead, which is the same trade the other way --
    # and their success paths are covered by their own tests above.
    root, trial_id = _open_session_with_trial(tmp_path)
    argv = ["session", verb, "-w", str(root)]
    if verb == "init":
        argv = [
            "session",
            "init",
            "-w",
            str(tmp_path / "second"),
            "--from-frozen",
            str(tmp_path / "workspace"),
        ]
    if verb == "add-participant":
        argv += _participant_args("op-2")
    if verb == "declare":
        argv += ["--kind", "configuration-baseline", "--file", str(_file(tmp_path))]
    if verb in TRIAL_VERBS:
        argv = _trial_argv(verb, root, trial_id)
    elif verb in EVIDENCE_VERBS:
        argv = _evidence_argv(verb, root, tmp_path, trial_id)
    elif verb in INPUT_CHECKPOINT_VERBS:
        # `input-checkpoint-start` succeeds here and the other two are refused, for the same trade
        # the four declaring verbs are made on above: this session has no input checkpoint yet, and
        # what is under test is that the verb renders *something* in text format either way.
        argv = _input_checkpoint_argv(verb, root)
    elif verb in TASK17_VERBS:
        # `checkpoint` and `checkpoint-show` succeed against this session; the other four are
        # refused, on the same trade -- an open session has nothing to correct a participant on, no
        # recorded checkpoint to resolve a conflict against, no evidence for a gate to rest on and
        # no closed input checkpoint to close on. What is under test is that each renders.
        argv = _task17_argv(verb, root, trial_id=trial_id)
    elif verb == "compare":
        # Refused: this plan's test case is not one the comparison applies to.
        argv = _compare_argv(root, trial_id)
    elif verb in MUTATING_VERBS:
        argv += ["--actor", ACTOR]
    # The fixture and the trial above produce output of their own, so without this the assertion
    # below is satisfied by a thousand characters of setup whatever the verb under test prints --
    # including nothing. The two neighbouring JSON tests drain for the same reason.
    capsys.readouterr()

    cli_main.main(argv)

    printed = _stdout(capsys)
    assert printed.strip()
    if verb == "compare":
        assert printed.startswith("failed\n  issue [comparison-not-planned] ")
    elif verb == "verdicts":
        assert "\n  criteria: [" in printed and "\n  envelope: {" in printed
    elif verb == "report":
        assert printed.startswith("# ")


# --------------------------------------------------------------------------
# The independence pair and the roles list
# --------------------------------------------------------------------------


def test_the_independence_pair_is_required(tmp_path):
    root = _session(tmp_path)
    argv = [
        "session",
        "add-participant",
        "-w",
        str(root),
        "--actor",
        ACTOR,
        "--id",
        "op-1",
        "--name",
        "Alex",
        "--organization",
        "Org",
        "--role",
        "operator",
        "--relationship-to-sut",
        "none",
    ]

    assert cli_main.main(argv) == cli_main.EXIT_USAGE


def test_the_independence_halves_are_mutually_exclusive(tmp_path):
    root = _session(tmp_path)
    argv = (
        ["session", "add-participant", "-w", str(root), "--actor", ACTOR]
        + _participant_args()
        + ["--not-independent-of-vendor"]
    )

    assert cli_main.main(argv) == cli_main.EXIT_USAGE


def test_not_independent_records_a_false_declaration(tmp_path):
    root = _session(tmp_path)
    argv = [
        "session",
        "add-participant",
        "-w",
        str(root),
        "--actor",
        ACTOR,
        "--id",
        "dev-1",
        "--name",
        "Sam Developer",
        "--organization",
        "SUT Vendor GmbH",
        "--role",
        "developer",
        "--not-independent-of-vendor",
        "--relationship-to-sut",
        "employed by the SUT vendor",
        "--independence-notes",
        "declared under the charter",
    ]

    assert cli_main.main(argv) == cli_main.EXIT_SUCCESS

    view = session_view_service.get_session_view(root)
    declared = view.data["participants"]["participants"][0]["declared_independence"]
    assert declared["organizationally_independent_of_sut_vendor"] is False
    assert declared["relationship_to_sut"] == "employed by the SUT vendor"
    assert declared["notes"] == "declared under the charter"


def test_notes_are_omitted_rather_than_nulled_when_not_given(tmp_path):
    # `participant.schema.json` closes the object, so a null `notes` is not an absent one.
    root = _session(tmp_path)
    cli_main.main(
        ["session", "add-participant", "-w", str(root), "--actor", ACTOR] + _participant_args()
    )

    view = session_view_service.get_session_view(root)
    assert "notes" not in view.data["participants"]["participants"][0]["declared_independence"]


def test_roles_are_repeatable(tmp_path):
    root = _session(tmp_path)
    argv = (
        ["session", "add-participant", "-w", str(root), "--actor", ACTOR]
        + _participant_args()
        + ["--role", "reviewer"]
    )

    assert cli_main.main(argv) == cli_main.EXIT_SUCCESS

    view = session_view_service.get_session_view(root)
    assert view.data["participants"]["participants"][0]["roles"] == ["operator", "reviewer"]


def test_an_unknown_role_is_a_service_refusal_not_a_usage_error(tmp_path):
    # The closed set lives in `catalog/vocabulary.yaml` and is enforced by the frozen participant
    # schema; restating it as `argparse` `choices` would be a second spelling.
    root = _session(tmp_path)
    argv = [
        "session",
        "add-participant",
        "-w",
        str(root),
        "--actor",
        ACTOR,
        "--id",
        "x-1",
        "--name",
        "X",
        "--organization",
        "Org",
        "--role",
        "auditor",
        "--independent-of-vendor",
        "--relationship-to-sut",
        "none",
    ]

    assert cli_main.main(argv) == cli_main.EXIT_ISSUE


# --------------------------------------------------------------------------
# The kind/ref pairing, and the exit-code contract
# --------------------------------------------------------------------------


def test_an_unknown_kind_is_a_usage_error(tmp_path):
    # `--kind`'s choices come from the vocabulary term, so `argparse` catches this one at exit 2.
    root = _session(tmp_path)

    assert (
        cli_main.main(
            [
                "session",
                "declare",
                "-w",
                str(root),
                "--kind",
                "release-notes",
                "--file",
                str(_file(tmp_path)),
                "--actor",
                ACTOR,
            ]
        )
        == cli_main.EXIT_USAGE
    )


def test_developer_instructions_without_a_ref_is_a_service_refusal(tmp_path):
    # Exit 1, not 2: the pairing is a cross-argument rule, and it lives in the service so the
    # protocol and any later front end reach the same one.
    root = _session(tmp_path)

    assert (
        cli_main.main(
            [
                "session",
                "declare",
                "-w",
                str(root),
                "--kind",
                "developer-instructions",
                "--file",
                str(_file(tmp_path)),
                "--actor",
                ACTOR,
            ]
        )
        == cli_main.EXIT_ISSUE
    )


def test_a_missing_file_is_exit_one_not_a_usage_error(tmp_path):
    # Nothing about the command line was wrong.
    root = _session(tmp_path)

    assert (
        cli_main.main(
            [
                "session",
                "declare",
                "-w",
                str(root),
                "--kind",
                "configuration-baseline",
                "--file",
                str(tmp_path / "nowhere.json"),
                "--actor",
                ACTOR,
            ]
        )
        == cli_main.EXIT_ISSUE
    )


def test_an_unknown_verb_is_a_usage_error(tmp_path):
    assert cli_main.main(["session", "conclude"]) == cli_main.EXIT_USAGE


def test_the_group_named_with_no_verb_is_a_usage_error():
    assert cli_main.main(["session"]) == cli_main.EXIT_USAGE


def test_open_without_confirm_is_a_refusal(tmp_path):
    root = _ready(tmp_path)

    assert (
        cli_main.main(["session", "open", "-w", str(root), "--actor", ACTOR]) == cli_main.EXIT_ISSUE
    )


def test_open_with_confirm_succeeds(tmp_path):
    root = _ready(tmp_path)

    assert (
        cli_main.main(["session", "open", "-w", str(root), "--actor", ACTOR, "--confirm"])
        == cli_main.EXIT_SUCCESS
    )
    assert session_view_service.get_session_view(root).data["session"]["status"] == "open"


def test_repair_without_confirm_writes_nothing(tmp_path, monkeypatch):
    # Against a *repairable* session. On a clean one `repair_session` returns from its
    # nothing-to-repair branch without ever reaching the `confirmed is not True` check, so the
    # assertion would hold for a no-op and prove nothing about confirmation.
    root = _session(tmp_path)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    # Through the service, not the CLI: `main()` converts any escaping exception into exit 3, so a
    # crash injected behind a CLI call would never reach `pytest.raises` -- it would be swallowed
    # into an exit code and the interruption would still have happened.
    with pytest.raises(crash):
        participant_service.add_participant(
            root, participant=_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, actor=ACTOR
        )
    monkeypatch.undo()
    before = {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }

    exit_code = cli_main.main(["session", "repair", "-w", str(root), "--actor", ACTOR])

    assert exit_code == cli_main.EXIT_ISSUE
    assert {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    } == before


# --------------------------------------------------------------------------
# `-w` resolution
# --------------------------------------------------------------------------


def test_a_relative_root_is_resolved_before_any_service_sees_it(tmp_path, monkeypatch):
    root = _session(tmp_path)
    monkeypatch.chdir(tmp_path)
    seen = []

    def _spy(root_arg, *args, **kwargs):
        seen.append(Path(root_arg))
        return Result.success({})

    monkeypatch.setattr(session_view_service, "validate_session", _spy)

    cli_main.main(["session", "validate", "-w", "session"])

    assert seen == [root]
    assert seen[0].is_absolute()


def _mutating_argv(verb: str, root, tmp_path) -> list:
    """The shortest well-formed command line for `verb`, for the spy below."""
    if verb == "init":
        return [
            "session",
            "init",
            "-w",
            str(tmp_path / "second"),
            "--from-frozen",
            str(tmp_path / "workspace"),
            "--actor",
            ACTOR,
        ]
    if verb == "add-participant":
        return ["session", verb, "-w", str(root), "--actor", ACTOR] + _participant_args("op-9")
    if verb == "declare":
        return [
            "session",
            verb,
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--kind",
            "configuration-baseline",
            "--file",
            str(_file(tmp_path)),
        ]
    return ["session", verb, "-w", str(root), "--actor", ACTOR, "--confirm"]


@pytest.mark.parametrize(
    "verb,module,service_name",
    [
        ("init", session_service, "init_session"),
        ("add-participant", participant_service, "add_participant"),
        ("declare", declaration_service, "declare"),
        ("open", session_service, "open_session"),
        ("repair", session_repair_service, "repair_session"),
    ],
)
def test_a_mutating_verb_makes_exactly_one_service_call(
    verb, module, service_name, tmp_path, monkeypatch
):
    # The other half of the module docstring's claim: every handler is exactly one service call and
    # no assessment logic. A handler that pre-checked something itself, or that called a second
    # service to decide what to do, would show up here as a second call -- and the spy returns a
    # sentinel, so a handler doing anything with the result would show up too.
    root = _ready(tmp_path)
    argv = _mutating_argv(verb, root, tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append((Path(root_arg), kwargs.get("actor")))
        return sentinel

    monkeypatch.setattr(module, service_name, _spy)

    assert cli_main.main(argv) == cli_main.EXIT_SUCCESS
    assert len(calls) == 1
    assert calls[0][1] == ACTOR


# --------------------------------------------------------------------------
# `--confirm` is `close`'s alone
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb",
    ("checkpoint", "evidence-resolve", "gate-record", "correct-participant", "checkpoint-show"),
)
def test_no_task17_verb_but_close_takes_a_confirm_flag(verb):
    """Every one of these is correctable by recording another -- a checkpoint by superseding it, a
    resolution and a gate determination by recording a further one, a correction by correcting
    again while the session is still declaring -- so SS 9.8's confirmation rule does not reach
    them. `session close` is the consequential act, and it is the only one here that takes it."""
    with pytest.raises(StopIteration):
        _verb_action("confirm", verb)


def test_close_takes_a_confirm_flag():
    assert _verb_action("confirm", "close").const is True


def test_close_without_confirm_refuses_and_prints_the_pre_transition_summary(tmp_path, capsys):
    """`open`'s convention exactly: without the flag the session is inspected, nothing is written,
    and the refusal arrives with the summary an assessor needs to see beside it."""
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        ["session", "close", "-w", str(root), "--actor", ACTOR, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    printed = json.loads(_stdout(capsys))
    assert [issue["code"] for issue in printed["issues"]] == ["confirmation-required"]
    assert printed["data"]["input_checkpoint"]["status"] == "closed"
    assert printed["data"]["trial_count"] == 0
    assert printed["data"]["checkpoint_count"] == 0
    assert _files(root) == before


def test_a_close_refused_at_an_earlier_check_carries_the_summary_too(tmp_path, capsys):
    """ "On every refusal", not only on the confirmation one: an assessor who confirmed an
    unclosable session is told what is actually wrong with it, with the same summary beside it."""
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("close", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    printed = json.loads(_stdout(capsys))
    assert [issue["code"] for issue in printed["issues"]] == ["input-checkpoint-missing"]
    assert printed["data"]["input_checkpoint"] is None


def test_close_with_confirm_closes_the_session(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("close", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    printed = json.loads(_stdout(capsys))
    assert printed["data"]["closed"] is True
    assert printed["data"]["idempotent"] is False
    assert _workbench_fixtures.read_session_manifest(root)["status"] == "closed"


def test_a_second_close_is_an_idempotent_success(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    assert cli_main.main(_task17_argv("close", root)) == cli_main.EXIT_SUCCESS
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("close", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    assert json.loads(_stdout(capsys))["data"]["idempotent"] is True


def test_a_recording_verb_against_a_closed_session_is_a_refusal(tmp_path, capsys):
    """`session-closed`, the exact inverse of `session-not-open` -- and the service's, never
    re-spelled here: the closed question is asked by the one helper every recording verb calls."""
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    assert cli_main.main(_task17_argv("close", root)) == cli_main.EXIT_SUCCESS
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("gate-record", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["session-closed"]


def test_checkpoint_show_still_works_on_a_closed_session(tmp_path, capsys):
    """A closed session is a record to read: every read surface keeps working."""
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    assert cli_main.main(_task17_argv("close", root)) == cli_main.EXIT_SUCCESS
    capsys.readouterr()

    exit_code = cli_main.main(["session", "checkpoint-show", "-w", str(root), "--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    printed = json.loads(_stdout(capsys))
    assert printed["issues"] == []
    assert printed["data"]["input_checkpoint"]["record"]["status"] == "closed"
