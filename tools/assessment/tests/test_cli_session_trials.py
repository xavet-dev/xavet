"""The `session trial-*` and `evidence-*` verbs: what each hands to its service and records.

Each verb is held to what the docstring of `test_cli_session.py` says of the group: one service
call, no assessment logic, and `--format json` prints the service `Result`'s own JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment.tests._cli_session import (
    ACTOR,
    PERFORMER,
    TEST_CASE,
    TRIAL_VERBS,
    _evidence_argv,
    _file,
    _files,
    _issue_codes,
    _open_session,
    _open_session_with_trial,
    _ready,
    _stdout,
    _trial_argv,
)
from tools.assessment.workbench import (
    evidence_service,
    session_manifest,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result

# --------------------------------------------------------------------------
# The three `trial-*` verbs
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb,service_name",
    [
        ("trial-start", "start_trial"),
        ("trial-action", "record_action"),
        ("trial-close", "close_trial"),
    ],
)
def test_a_trial_verb_makes_exactly_one_service_call(
    verb, service_name, tmp_path, monkeypatch, capsys
):
    """The module docstring's claim, for the three verbs Task 12 adds: one service call each, no
    assessment logic, and the payload printed is the service `Result`'s own.

    The spy is installed on the `trial_service` *module attribute*, so a handler that had bound the
    function with `from ... import start_trial` would call the real one and the assertion on `calls`
    would fail -- which is the whole point of the convention it enforces.
    """
    root, trial_id = _open_session_with_trial(tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append((Path(root_arg), kwargs.get("actor")))
        return sentinel

    monkeypatch.setattr(trial_service, service_name, _spy)
    capsys.readouterr()

    exit_code = cli_main.main(_trial_argv(verb, root, trial_id) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    assert calls == [(root, ACTOR)]
    assert json.loads(_stdout(capsys)) == sentinel.to_json()


def test_the_trial_verbs_record_a_whole_trial(tmp_path):
    # The three verbs in sequence, through the CLI, against a session the shared fixture opened.
    root = _open_session(tmp_path)
    assert (
        cli_main.main(
            [
                "session",
                "trial-start",
                "-w",
                str(root),
                "--test-case",
                TEST_CASE,
                "--performed-by",
                PERFORMER,
                "--actor",
                ACTOR,
                "--note",
                "opened against the frozen baseline",
            ]
        )
        == cli_main.EXIT_SUCCESS
    )
    layout = session_manifest._load_layout(root)
    trial_id = trial_records.load_trials(layout)[0]["trial_id"]

    assert cli_main.main(_trial_argv("trial-action", root, trial_id)) == cli_main.EXIT_SUCCESS
    assert cli_main.main(_trial_argv("trial-close", root, trial_id)) == cli_main.EXIT_SUCCESS

    trial = trial_records.load_trial(session_manifest._load_layout(root), trial_id)
    assert trial["status"] == "closed"
    assert [action["sequence"] for action in trial["actions"]] == [1]
    assert trial["final_state"]["observed"] == "project closed, workspace clean"


def test_performed_by_is_resolved_by_the_service_not_by_argparse(tmp_path, capsys):
    # Exit 1, not 2: the register is not readable when the parser is built, and a rule expressed as
    # `choices` as well would be a rule with two spellings -- only one of them reachable from the
    # protocol.
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "trial-start",
            "-w",
            str(root),
            "--test-case",
            TEST_CASE,
            "--performed-by",
            "nobody-1",
            "--actor",
            ACTOR,
            "--format",
            "json",
        ]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["participant-unknown"]


def test_performed_by_carries_no_argparse_choices():
    # The structural half of the claim above: a `choices` list here would make the refusal above
    # unreachable, and the test above would still pass if it were reached at exit 2 by accident.
    parser = cli_main.build_parser()
    group_action = next(a for a in parser._subparsers._group_actions if a.choices)
    verb_action = next(
        a for a in group_action.choices["session"]._subparsers._group_actions if a.choices
    )

    for verb in TRIAL_VERBS:
        performed_by = next(
            action for action in verb_action.choices[verb]._actions if action.dest == "performed_by"
        )
        assert performed_by.choices is None
        assert performed_by.required is True


def test_evidence_is_repeatable(tmp_path, monkeypatch):
    # Through a spy rather than through real intakes: what is under test is that the CLI hands over
    # both ids in order, not what the service does with them -- `evidence-unknown` is the service's
    # own test, and `evidence-add` is not registered until Task 13.
    root, trial_id = _open_session_with_trial(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(trial_service, "record_action", _spy)

    exit_code = cli_main.main(
        _trial_argv("trial-action", root, trial_id)
        + ["--evidence", "evi-" + "a" * 32, "--evidence", "evi-" + "b" * 32]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    assert seen["evidence_refs"] == ["evi-" + "a" * 32, "evi-" + "b" * 32]


def test_evidence_omitted_is_an_empty_sequence_not_none(tmp_path, monkeypatch):
    root, trial_id = _open_session_with_trial(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(trial_service, "record_action", _spy)

    cli_main.main(_trial_argv("trial-action", root, trial_id))

    assert seen["evidence_refs"] == []


def test_deviation_is_repeatable(tmp_path, monkeypatch):
    root, trial_id = _open_session_with_trial(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(trial_service, "close_trial", _spy)

    exit_code = cli_main.main(
        _trial_argv("trial-close", root, trial_id)
        + ["--deviation", "step 4 skipped: menu item absent", "--deviation", "step 7 reordered"]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    assert seen["deviations"] == [
        "step 4 skipped: menu item absent",
        "step 7 reordered",
    ]


def test_deviations_reach_the_record_in_the_order_given(tmp_path):
    root, trial_id = _open_session_with_trial(tmp_path)

    assert (
        cli_main.main(
            _trial_argv("trial-close", root, trial_id)
            + ["--deviation", "first", "--deviation", "second"]
        )
        == cli_main.EXIT_SUCCESS
    )

    trial = trial_records.load_trial(session_manifest._load_layout(root), trial_id)
    assert [entry["description"] for entry in trial["deviations"]] == ["first", "second"]


def test_trial_close_without_confirm_is_a_refusal_that_writes_nothing(tmp_path, capsys):
    # `open` and `repair`'s convention exactly: exit 1, `confirmation-required`, the pre-transition
    # summary in `data`, and not one byte written.
    root, trial_id = _open_session_with_trial(tmp_path)
    before = _files(root)
    capsys.readouterr()

    argv = [arg for arg in _trial_argv("trial-close", root, trial_id) if arg != "--confirm"]
    exit_code = cli_main.main(argv + ["--format", "json"])

    printed = json.loads(_stdout(capsys))
    assert exit_code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in printed["issues"]] == ["confirmation-required"]
    assert printed["data"]["trial_id"] == trial_id
    assert printed["data"]["status"] == "in-progress"
    assert _files(root) == before


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(["--reviewed-by", PERFORMER], id="reviewer-without-a-flag"),
        pytest.param(["--execution-independent"], id="flag-without-a-reviewer"),
        pytest.param(["--not-execution-independent"], id="negative-flag-without-a-reviewer"),
    ],
)
def test_half_a_review_pair_is_a_service_refusal_not_a_usage_error(extra, tmp_path, capsys):
    # Exit 1, not 2: the pair is a cross-argument rule and it lives in the service, so a protocol
    # caller that never sees `argparse` gets the same answer. `--reviewed-by` is therefore not
    # declared as requiring the flags, and the flags are not declared as requiring it.
    root, trial_id = _open_session_with_trial(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _trial_argv("trial-close", root, trial_id) + extra + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["review-incomplete"]
    assert _files(root) == before


def test_the_positive_independence_flag_reaches_the_record(tmp_path):
    """The other half of the pair. Only `--not-execution-independent` was driven to a record, so a
    swapped `store_true`/`store_false` would have gone unnoticed -- both halves have to be observed
    at the record for the flag to mean anything."""
    root, trial_id = _open_session_with_trial(tmp_path)

    assert (
        cli_main.main(
            _trial_argv("trial-close", root, trial_id)
            + ["--reviewed-by", PERFORMER, "--execution-independent"]
        )
        == cli_main.EXIT_SUCCESS
    )

    trial = trial_records.load_trial(session_manifest._load_layout(root), trial_id)
    assert trial["review"] == {
        "reviewed_by": PERFORMER,
        "execution_independent": True,
    }


def test_a_trial_note_reaches_the_record_through_the_cli(tmp_path):
    """`--note` on `trial-start` and on `trial-action`: never asserted to reach the service, let
    alone the record, so a handler that dropped it would have passed."""
    root = _open_session(tmp_path)
    started = cli_main.main(
        ["session", "trial-start", "-w", str(root), "--actor", ACTOR]
        + ["--test-case", TEST_CASE, "--performed-by", PERFORMER]
        + ["--note", "the SUT was freshly installed"]
    )
    assert started == cli_main.EXIT_SUCCESS
    layout = session_manifest._load_layout(root)
    trial_id = trial_records.load_trials(layout)[0]["trial_id"]

    assert (
        cli_main.main(
            _trial_argv("trial-action", root, trial_id) + ["--note", "the dialog took a while"]
        )
        == cli_main.EXIT_SUCCESS
    )

    trial = trial_records.load_trial(session_manifest._load_layout(root), trial_id)
    assert trial["initial_state"]["notes"] == "the SUT was freshly installed"
    assert trial["actions"][0]["notes"] == "the dialog took a while"


def test_trial_action_against_a_closed_trial_is_refused_through_the_cli(tmp_path, capsys):
    """The condition `--confirm` on `trial-close` exists for, driven through the surface an operator
    actually types: closing is terminal, and the docstring of `session_trial_commands` rests that
    justification on this refusal."""
    root, trial_id = _open_session_with_trial(tmp_path)
    assert cli_main.main(_trial_argv("trial-close", root, trial_id)) == cli_main.EXIT_SUCCESS
    capsys.readouterr()

    exit_code = cli_main.main(_trial_argv("trial-action", root, trial_id) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["trial-closed"]


def test_evidence_add_supersedes_succeeds_through_the_cli(tmp_path, capsys):
    """`--supersedes`' *success* path never ran through the CLI -- only its refusal did, so the
    option could have been mis-wired and only the error message would have proved it existed."""
    root, trial_id = _open_session_with_trial(tmp_path)
    capsys.readouterr()
    assert (
        cli_main.main(
            _evidence_argv("evidence-add", root, tmp_path, trial_id) + ["--format", "json"]
        )
        == cli_main.EXIT_SUCCESS
    )
    first = json.loads(_stdout(capsys))["data"]["intake_id"]

    exit_code = cli_main.main(
        _evidence_argv("evidence-add", root, tmp_path, trial_id)
        + ["--supersedes", first, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    correction = json.loads(_stdout(capsys))["data"]
    assert correction["supersedes"] == first
    layout = session_manifest._load_layout(root)
    by_id = {intake["intake_id"]: intake for intake in evidence_service.load_intakes(layout)}
    # Both records are still on disk -- nothing is ever deleted, because an earlier audit entry
    # names the one that was superseded.
    assert set(by_id) == {first, correction["intake_id"]}
    assert by_id[correction["intake_id"]]["supersedes"] == first


def test_the_two_independence_flags_are_mutually_exclusive(tmp_path):
    root, trial_id = _open_session_with_trial(tmp_path)

    exit_code = cli_main.main(
        _trial_argv("trial-close", root, trial_id)
        + [
            "--reviewed-by",
            PERFORMER,
            "--execution-independent",
            "--not-execution-independent",
        ]
    )

    assert exit_code == cli_main.EXIT_USAGE


def test_a_whole_review_pair_reaches_the_record(tmp_path):
    root, trial_id = _open_session_with_trial(tmp_path)

    assert (
        cli_main.main(
            _trial_argv("trial-close", root, trial_id)
            + ["--reviewed-by", PERFORMER, "--not-execution-independent"]
        )
        == cli_main.EXIT_SUCCESS
    )

    trial = trial_records.load_trial(session_manifest._load_layout(root), trial_id)
    assert trial["review"] == {
        "reviewed_by": PERFORMER,
        "execution_independent": False,
    }


#: Every option each trial verb declares `required=True` for, beside `--actor`. Named per verb
#: rather than derived, so a `required=True` dropped from the parser fails here rather than being
#: quietly re-derived from the parser that lost it.
TRIAL_REQUIRED_OPTIONS = {
    "trial-start": ("--actor", "--test-case", "--performed-by"),
    "trial-action": ("--actor", "--trial", "--action", "--response", "--performed-by"),
    "trial-close": ("--actor", "--trial", "--final-state", "--performed-by"),
}


@pytest.mark.parametrize("verb", TRIAL_VERBS)
def test_a_missing_required_option_is_a_usage_error(verb, tmp_path):
    """**One option at a time.** Dropping several at once proves only that argparse reports the
    first of them, so `--action`, `--response` or `--performed-by` losing `required=True` would go
    unnoticed -- `test_evidence_add_requires_every_option_the_record_cannot_do_without` is the
    spelling this follows."""
    root, trial_id = _open_session_with_trial(tmp_path)
    argv = _trial_argv(verb, root, trial_id)

    for option in TRIAL_REQUIRED_OPTIONS[verb]:
        index = argv.index(option)
        assert cli_main.main(argv[:index] + argv[index + 2 :]) == cli_main.EXIT_USAGE, option


@pytest.mark.parametrize("verb", TRIAL_VERBS)
def test_a_trial_verb_against_a_declaring_session_is_a_refusal(verb, tmp_path, capsys):
    # The state these verbs do not run in, and the code that says so. Exit 1, not 3: a session that
    # is not open is a fact about the session, not a programming bug.
    root = _ready(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_trial_argv(verb, root, "tri-" + "0" * 32) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["session-not-open"]


@pytest.mark.parametrize("verb", TRIAL_VERBS)
def test_no_trial_verb_reaches_exit_three(verb, tmp_path, capsys):
    """Exit 3 is reserved for a genuine programming bug, and none of the states these verbs are
    reachable in is one. Each variant names something the session does not hold, and each runs
    against **its own** session: sharing one would let `trial-close`'s base line -- which carries
    `--confirm` and therefore closes the trial -- turn every variant after it into `trial-closed`,
    which is not the condition the variant was built to reach.

    The expected code is asserted per variant rather than as "0 or 1", so a variant that stopped
    reaching its condition is a failure rather than a silent pass."""
    absent_trial = "tri-" + "f" * 32
    variants = [
        (lambda argv, trial_id: argv, None),
        (
            lambda argv, trial_id: [absent_trial if a == trial_id else a for a in argv],
            None if verb == "trial-start" else "trial-unknown",
        ),
        (
            lambda argv, trial_id: ["nobody-1" if a == PERFORMER else a for a in argv],
            "participant-unknown",
        ),
        (
            lambda argv, trial_id: ["tc-404" if a == TEST_CASE else a for a in argv],
            "test-case-unknown" if verb == "trial-start" else None,
        ),
    ]

    for index, (build, expected) in enumerate(variants):
        root, trial_id = _open_session_with_trial(tmp_path / f"case-{index}")
        argv = build(_trial_argv(verb, root, trial_id), trial_id) + ["--format", "json"]
        capsys.readouterr()

        exit_code = cli_main.main(argv)

        if expected is None:
            assert exit_code == cli_main.EXIT_SUCCESS, argv
        else:
            assert exit_code == cli_main.EXIT_ISSUE, argv
            assert _issue_codes(capsys) == [expected], argv


# --------------------------------------------------------------------------
# The two `evidence-*` verbs
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb,service_name",
    [
        ("evidence-add", "add_evidence"),
        ("evidence-show", "get_evidence_view"),
    ],
)
def test_an_evidence_verb_makes_exactly_one_service_call(
    verb, service_name, tmp_path, monkeypatch, capsys
):
    """One service call each, no assessment logic, and the payload printed is the service
    `Result`'s own -- the module docstring's claim, for the two verbs Task 13 adds.

    The spy goes on the `evidence_service` *module attribute*, so a handler that had bound the
    function with `from ... import add_evidence` would call the real one and `calls` would come
    back empty, which is the whole point of the convention it enforces.
    """
    root, trial_id = _open_session_with_trial(tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append(Path(root_arg))
        return sentinel

    monkeypatch.setattr(evidence_service, service_name, _spy)
    capsys.readouterr()

    exit_code = cli_main.main(_evidence_argv(verb, root, tmp_path, trial_id) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    assert calls == [root]
    assert json.loads(_stdout(capsys)) == sentinel.to_json()


def test_evidence_add_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    # The other half of "exactly one call": the handler passes what it was given and adds nothing.
    # `--trial` reaches the service as `trial_ref`, which is the one place a CLI name and a service
    # name differ here -- `--trial` is what every other verb calls it, and `trial_ref` is what the
    # record's own `binding` calls it.
    root, trial_id = _open_session_with_trial(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(evidence_service, "add_evidence", _spy)
    digest = "sha256:" + "a" * 64
    artifact = _file(tmp_path, "run.log")

    exit_code = cli_main.main(
        [
            "session",
            "evidence-add",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--kind",
            "log",
            "--file",
            str(artifact),
            "--source",
            "operator",
            "--collected-by",
            PERFORMER,
            "--trial",
            trial_id,
            "--completeness",
            "complete",
            "--artifact-digest",
            digest,
            "--checkpoint",
            "chk-" + "c" * 32,
            "--supersedes",
            "evi-" + "b" * 32,
        ]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    assert seen == {
        "kind": "log",
        "file": str(artifact),
        "source": "operator",
        "collected_by": PERFORMER,
        "actor": ACTOR,
        "trial_ref": trial_id,
        "completeness": "complete",
        "artifact_digest": digest,
        "checkpoint_ref": "chk-" + "c" * 32,
        "supersedes": "evi-" + "b" * 32,
    }


def test_the_optional_evidence_options_reach_the_service_as_none(tmp_path, monkeypatch):
    # Omitted rather than defaulted here: `add_evidence` distinguishes "no trial" from "this trial"
    # and "no digest" from "this digest", and a CLI that substituted an empty string would make the
    # first of each pair unreachable from the command line.
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(evidence_service, "add_evidence", _spy)

    cli_main.main(_evidence_argv("evidence-add", root, tmp_path))

    assert seen["trial_ref"] is None
    assert seen["completeness"] is None
    assert seen["artifact_digest"] is None
    assert seen["checkpoint_ref"] is None
    assert seen["supersedes"] is None


def test_evidence_show_hands_over_the_trial_filter(tmp_path, monkeypatch):
    root, trial_id = _open_session_with_trial(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(evidence_service, "get_evidence_view", _spy)

    cli_main.main(["session", "evidence-show", "-w", str(root), "--trial", trial_id])
    assert seen == {"trial_ref": trial_id}

    seen.clear()
    cli_main.main(["session", "evidence-show", "-w", str(root)])
    assert seen == {"trial_ref": None}
