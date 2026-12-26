"""The six `session` verbs of M3A-2b Task 17 end to end, and their refusals."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._cli_session import (
    ACTOR,
    GATE,
    INSTRUCTION_REF,
    PERFORMER,
    PLACEHOLDER_TRIAL,
    SCOPE,
    TASK17_VERBS,
    TEST_CASE,
    _checkpoint_argv,
    _file,
    _issue_codes,
    _note_intake,
    _open_session,
    _open_session_with_trial,
    _ready,
    _session,
    _stdout,
    _task17_argv,
)
from tools.assessment.workbench import (
    checkpoint_records,
    checkpoint_view_service,
    evidence_service,
    participant_register,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.cli import main as cli_main


def _open_session_with_second_participant(tmp_path: Path) -> Path:
    """An open session whose register also carries `RECORDER`.

    Opt-in, through `make_open_session`'s own `participants=` override, so no test naming none is
    affected: `_open_session`'s register stays the one-participant register it has always been.
    """
    return _workbench_fixtures.make_open_session(
        tmp_path,
        actor=ACTOR,
        instruction_refs=(INSTRUCTION_REF,),
        participants=(
            _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT,
            _workbench_fixtures.SECOND_SESSION_PARTICIPANT,
        ),
    )


def _open_session_with_trial_and_second_participant(tmp_path: Path):
    """`_open_session_with_trial`'s counterpart whose register also carries `RECORDER`."""
    root = _open_session_with_second_participant(tmp_path)
    result = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=PERFORMER, actor=ACTOR
    )
    assert result.ok, result.to_json()
    return root, result.data["trial_id"]


def _conflicting_evidence(root: Path, tmp_path: Path):
    """Two equally authoritative `independent-tool` items binding **different** artifact digests --
    the pair `admissibility.precedence` reports `unresolved`, `test_evidence_resolution.py`'s
    `_conflicting_pair` reached here through the service rather than `session evidence-add` for
    `_note_intake`'s reason: what is under test where this is used is `checkpoint` and
    `evidence-resolve`, not evidence intake.
    """
    first = evidence_service.add_evidence(
        root,
        kind="report",
        file=str(_file(tmp_path, "tool-a.txt")),
        source="independent-tool",
        collected_by=PERFORMER,
        actor=ACTOR,
        artifact_digest=DIGEST_A,
    )
    assert first.ok, first.to_json()
    second = evidence_service.add_evidence(
        root,
        kind="report",
        file=str(_file(tmp_path, "tool-b.txt")),
        source="independent-tool",
        collected_by=PERFORMER,
        actor=ACTOR,
        artifact_digest=DIGEST_B,
    )
    assert second.ok, second.to_json()
    return first.data["intake_id"], second.data["intake_id"]


#: A second registered participant, distinct from `PERFORMER`. Every other Task 17 test records
#: `--performed-by` and `--recorded-by` as the *same* id, which cannot tell a correct record from
#: one that silently sourced one field from the other -- so the tests that must tell the two apart
#: name this one as `--recorded-by` instead. It holds no `operator` role on purpose: `checkpoint`'s
#: `performed_by` is the one field `resolve_attribution` gates on that role, and this id standing in
#: for it would be `role-not-held` rather than the swap these tests exist to catch.
RECORDER = _workbench_fixtures.SECOND_SESSION_PARTICIPANT["id"]

#: A `sha256:` digest pair for a subject a checkpoint's claim is about, and the two conflicting
#: `independent-tool` items `_conflicting_evidence` binds one each to --
#: `test_evidence_resolution.py`'s `_conflicting_pair`, reached here through the CLI rather than
#: the service.
DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


def _open_session_with_checkpoint(tmp_path: Path, **kwargs) -> Path:
    """An open session that has recorded one procedural checkpoint, through the shared fixture."""
    return _workbench_fixtures.make_session_with_checkpoint(
        tmp_path,
        actor=ACTOR,
        instruction_refs=(INSTRUCTION_REF,),
        test_case_ref=TEST_CASE,
        **kwargs,
    )


def _recorded_checkpoint_id(root: Path) -> str:
    layout = _workbench_fixtures.session_layout(root)
    records = checkpoint_records.load_checkpoints(layout)
    assert len(records) == 1, records
    return records[0]["checkpoint_record_id"]


# --------------------------------------------------------------------------
# The verbs end to end, and their refusals
# --------------------------------------------------------------------------


def test_checkpoint_records_the_control_point_outcome(tmp_path, capsys):
    """The verb end to end through the CLI. What is asserted is the committed record and the
    trial's own back-reference, rather than the printed summary."""
    root, trial_id = _open_session_with_trial(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _task17_argv("checkpoint", root, trial_id=trial_id, control_point="1")
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_checkpoints(layout)[0]
    assert record["trial_ref"] == trial_id
    assert record["control_point_index"] == 1
    assert record["control_point"] == _workbench_fixtures.FIXTURE_CONTROL_POINTS[1]
    assert record["checkpoint"]["status"] == "Fail"
    assert trial_records.load_trial(layout, trial_id)["checkpoint_refs"] == [
        record["checkpoint_record_id"]
    ]


def test_checkpoint_show_reports_what_the_session_has_judged(tmp_path, capsys):
    root = _open_session_with_checkpoint(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(["session", "checkpoint-show", "-w", str(root), "--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    printed = json.loads(_stdout(capsys))
    assert printed == checkpoint_view_service.get_checkpoint_view(root).to_json()
    assert len(printed["data"]["checkpoints"]) == 1


def test_checkpoint_show_refuses_a_trial_the_session_does_not_track(tmp_path, capsys):
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "checkpoint-show",
            "-w",
            str(root),
            "--trial",
            PLACEHOLDER_TRIAL,
            "--format",
            "json",
        ]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["trial-unknown"]


def test_gate_record_records_the_determination(tmp_path, capsys):
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("gate-record", root, evidence_id=intake))

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_gate_records(layout)[0]
    assert record["observation"]["gate_id"] == GATE
    # `_task17_argv`'s default is `--not-triggered`: asserted here, not only against the stub
    # `--triggered` is asserted against below, so a parser that recorded the wrong polarity for
    # either flag is caught by the one end-to-end record each produces.
    assert record["observation"]["triggered"] is False
    assert record["observation"]["determination_basis"] == "executed"
    assert record["observation"]["affected_scope"] == [
        {"use_case_id": "uc-1", "layer": "architecture", "operation": "export"}
    ]
    assert record["checkpoint_refs"] == []


def test_gate_record_records_the_triggered_polarity_too(tmp_path, capsys):
    """`--triggered`'s own end-to-end path. `test_gate_record_records_the_determination` above
    covers `--not-triggered`; between the two, both of the parser's mutually exclusive flags are
    checked against the *recorded* value rather than only against a spy's stub."""
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)
    argv = _task17_argv("gate-record", root, evidence_id=intake)
    index = argv.index("--not-triggered")
    capsys.readouterr()

    exit_code = cli_main.main(argv[:index] + ["--triggered"] + argv[index + 1 :])

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_gate_records(layout)[0]
    assert record["observation"]["triggered"] is True


def test_checkpoint_records_an_independent_execution_review(tmp_path, capsys):
    """`--execution-independent`'s own end-to-end path. Every existing test of this flag on
    `checkpoint` is a spy that asserts only the value handed to the service
    (`test_checkpoint_hands_over_every_option_it_was_given` exercises the *other* polarity,
    `--not-execution-independent`), so a parser that silently swapped this flag's action would
    reach a real record with nothing here to notice."""
    root, trial_id = _open_session_with_trial(tmp_path)
    argv = _task17_argv("checkpoint", root, trial_id=trial_id, control_point="1") + [
        "--reviewed-by",
        PERFORMER,
        "--execution-independent",
    ]
    capsys.readouterr()

    exit_code = cli_main.main(argv)

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_checkpoints(layout)[0]
    assert record["checkpoint"]["review"] == {
        "reviewed_by": PERFORMER,
        "execution_independent": True,
    }


def test_gate_record_records_a_non_independent_execution_review(tmp_path, capsys):
    """`gate-record`'s `--not-execution-independent`'s own end-to-end path, `checkpoint`'s
    `test_checkpoint_records_an_independent_execution_review` above covering `gate-record`'s own
    parser instance's sibling flag."""
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)
    argv = _task17_argv("gate-record", root, evidence_id=intake) + [
        "--reviewed-by",
        PERFORMER,
        "--not-execution-independent",
    ]
    capsys.readouterr()

    exit_code = cli_main.main(argv)

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_gate_records(layout)[0]
    assert record["observation"]["review"] == {
        "reviewed_by": PERFORMER,
        "execution_independent": False,
    }


def test_correct_participant_corrects_the_declared_independence_to_independent(tmp_path, capsys):
    """`--independent-of-vendor`'s own end-to-end path. `test_correct_participant_hands_over_every_
    option_it_was_given` is a spy and exercises only `--not-independent-of-vendor`, so a parser that
    silently swapped this flag's action would let an assessor correct a participant into a false
    independence claim with nothing here to notice."""
    root = _session(tmp_path)
    cli_main.main(
        [
            "session",
            "add-participant",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--id",
            "op-1",
            "--name",
            "Alex Operator",
            "--organization",
            "Independent Assessors Ltd",
            "--role",
            "operator",
            "--not-independent-of-vendor",
            "--relationship-to-sut",
            "seconded from the SUT vendor for the duration",
        ]
    )
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "correct-participant",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--id",
            "op-1",
            "--independent-of-vendor",
            "--relationship-to-sut",
            "no commercial or employment relationship with the SUT vendor",
        ]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    register = participant_register.load_participant_register(layout)
    participant = participant_register.participant_by_id(register, "op-1")
    assert participant["declared_independence"] == {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    }


def test_checkpoint_records_performed_by_and_recorded_by_separately(tmp_path, capsys):
    """Every other `checkpoint` test in this module names the *same* participant as
    `--performed-by` and `--recorded-by` -- `PERFORMER` for both -- which cannot tell a correctly
    attributed record from one that quietly sourced one field from the other. `RECORDER` holds no
    `operator` role, which is fine for `--recorded-by`: `resolve_attribution` holds the recorder to
    no role at all, only `performed_by`."""
    root, trial_id = _open_session_with_trial_and_second_participant(tmp_path)
    argv = _task17_argv("checkpoint", root, trial_id=trial_id, control_point="1")
    index = argv.index("--recorded-by")
    argv = argv[: index + 1] + [RECORDER] + argv[index + 2 :]
    capsys.readouterr()

    exit_code = cli_main.main(argv)

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_checkpoints(layout)[0]
    assert record["checkpoint"]["performed_by"] == PERFORMER
    assert record["recorded_by"] == RECORDER


def test_gate_record_records_performed_by_and_recorded_by_separately(tmp_path, capsys):
    """`gate-record`'s counterpart to `test_checkpoint_records_performed_by_and_recorded_by_
    separately` above -- both of its participants are held to no role at all, so `RECORDER` could
    equally have stood in for `--performed-by`; it is named `--recorded-by` only to match its
    sibling test."""
    root = _open_session_with_second_participant(tmp_path)
    intake = _note_intake(root, tmp_path)
    argv = _task17_argv("gate-record", root, evidence_id=intake)
    index = argv.index("--recorded-by")
    argv = argv[: index + 1] + [RECORDER] + argv[index + 2 :]
    capsys.readouterr()

    exit_code = cli_main.main(argv)

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    record = checkpoint_records.load_gate_records(layout)[0]
    assert record["observation"]["performed_by"] == PERFORMER
    assert record["recorded_by"] == RECORDER


def test_evidence_resolve_and_a_citing_checkpoint_succeed_end_to_end(tmp_path, capsys):
    """`evidence-resolve` never once succeeds end to end anywhere else in this module -- every
    other test of it is a refusal -- and `checkpoint` never once records anything but `Fail`, so
    `--evidence`, `--claim-type` and `--resolution` never reach the real service through the CLI
    along a path that writes a record. Reached here through the real three-step sequence a
    resolution actually requires (`resolution_service.record_resolution`'s own docstring): record
    the checkpoint `Blocked` citing two conflicting intakes, `evidence-resolve` against that same
    record, then re-record citing the resolution and `--supersedes` the checkpoint it resolved --
    which is also the one CLI path that must satisfy the rule that a cited resolution's own
    `checkpoint_ref` be this record or a member of its `--supersedes` chain."""
    root, trial_id = _open_session_with_trial(tmp_path)
    first, second = _conflicting_evidence(root, tmp_path)
    capsys.readouterr()

    blocked_exit = cli_main.main(
        _checkpoint_argv(
            root,
            trial_id=trial_id,
            control_point=0,
            status="Blocked",
            evidence_ids=(first, second),
            subject_artifact_digest=DIGEST_A,
        )
        + ["--format", "json"]
    )
    assert blocked_exit == cli_main.EXIT_SUCCESS, _stdout(capsys)
    blocked_id = json.loads(_stdout(capsys))["data"]["checkpoint_record_id"]
    capsys.readouterr()

    resolve_exit = cli_main.main(
        [
            "session",
            "evidence-resolve",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--checkpoint",
            blocked_id,
            "--conflict-first",
            first,
            "--conflict-second",
            second,
            "--basis",
            "subject-mismatch",
            "--rationale",
            "tool-a binds the checkpoint's subject digest and tool-b binds a different one",
            "--resolved-by",
            PERFORMER,
            "--format",
            "json",
        ]
    )
    assert resolve_exit == cli_main.EXIT_SUCCESS, _stdout(capsys)
    resolved = json.loads(_stdout(capsys))["data"]
    assert resolved["governing"] == first
    resolution_id = resolved["resolution_id"]
    capsys.readouterr()

    pass_exit = cli_main.main(
        _checkpoint_argv(
            root,
            trial_id=trial_id,
            control_point=0,
            status="Pass",
            evidence_ids=(first, second),
            resolution_refs=(resolution_id,),
            subject_artifact_digest=DIGEST_A,
            supersedes=blocked_id,
        )
    )

    assert pass_exit == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    records = checkpoint_records.load_checkpoints(layout)
    passed = next(r for r in records if r["checkpoint_record_id"] != blocked_id)
    assert passed["checkpoint"]["status"] == "Pass"
    assert passed["resolution_refs"] == [resolution_id]
    assert passed["supersedes"] == blocked_id


def test_a_gate_record_with_no_evidence_is_a_service_refusal(tmp_path, capsys):
    """`to_observation`'s own requirement -- a passed gate must prove what scope was checked and on
    what basis -- translated to `gate-invalid`. Reachable from the CLI precisely because
    `--evidence` is optional at the parser."""
    root = _open_session(tmp_path)
    capsys.readouterr()
    argv = _task17_argv("gate-record", root)
    index = argv.index("--evidence")

    exit_code = cli_main.main(argv[:index] + argv[index + 2 :] + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["gate-invalid"]


def test_a_scope_entry_with_no_use_case_id_is_a_service_refusal(tmp_path, capsys):
    """The scope entry is assembled here and validated *there*: `gates.py` requires a non-empty
    `use_case_id`, and nothing about `--scope /architecture/export` is wrong as a command line."""
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()
    argv = _task17_argv("gate-record", root, evidence_id=intake)
    index = argv.index(SCOPE)

    exit_code = cli_main.main(
        argv[:index] + ["/architecture/export"] + argv[index + 1 :] + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["gate-invalid"]


def test_evidence_resolve_refuses_a_conflict_the_rules_do_not_report(tmp_path, capsys):
    """`conflict-not-unresolved`: the pair is re-derived over the cited checkpoint's own evidence
    and an assessor may not resolve a conflict the rules never had."""
    root = _open_session_with_checkpoint(tmp_path)
    checkpoint_ref = _recorded_checkpoint_id(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _task17_argv("evidence-resolve", root, checkpoint_ref=checkpoint_ref) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["conflict-not-unresolved"]


def test_evidence_resolve_refuses_a_checkpoint_the_session_does_not_track(tmp_path, capsys):
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("evidence-resolve", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["checkpoint-unknown"]


def test_correct_participant_corrects_the_register_before_open(tmp_path, capsys):
    root = _ready(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "correct-participant",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--id",
            "op-1",
            "--name",
            "Alexandra Operator",
            "--format",
            "json",
        ]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = _workbench_fixtures.session_layout(root)
    register = participant_register.load_participant_register(layout)
    assert participant_register.participant_by_id(register, "op-1")["name"] == "Alexandra Operator"


def test_correct_participant_after_open_is_a_refusal(tmp_path, capsys):
    """The register's frozen-ness is what every attribution rests on, and the code is the one the
    service's own helper produces -- `session-open` -- never a second spelling in the parser."""
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv("correct-participant", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["session-open"]


def test_correct_participant_naming_nothing_but_the_id_is_a_service_refusal(tmp_path, capsys):
    """`participant-correction-empty` (exit 1), not a usage error: a command naming only an id is
    well-formed, and "at least one field must actually change" is a fact about the register."""
    root = _ready(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "correct-participant",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--id",
            "op-1",
            "--format",
            "json",
        ]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["participant-correction-empty"]


#: Every option each Task 17 verb declares `required=True` for, beside `--actor`. Named per verb
#: rather than derived, so a `required=True` dropped from the parser fails here rather than being
#: quietly re-derived from the parser that lost it.
TASK17_REQUIRED_OPTIONS = {
    "correct-participant": ("--actor", "--id"),
    "checkpoint": (
        "--actor",
        "--trial",
        "--control-point",
        "--status",
        "--claim-type",
        "--performed-by",
        "--recorded-by",
    ),
    "evidence-resolve": (
        "--actor",
        "--checkpoint",
        "--conflict-first",
        "--conflict-second",
        "--basis",
        "--rationale",
        "--resolved-by",
    ),
    "gate-record": ("--actor", "--gate", "--reason", "--performed-by", "--recorded-by"),
    "checkpoint-show": (),
    "close": ("--actor",),
}


@pytest.mark.parametrize("verb", TASK17_VERBS)
def test_a_missing_required_task17_option_is_a_usage_error(verb, tmp_path):
    """**One option at a time**, `test_a_missing_required_option_is_a_usage_error`'s spelling:
    dropping several at once proves only that `argparse` reports the first of them."""
    root = _open_session(tmp_path)
    argv = _task17_argv(verb, root)

    for option in TASK17_REQUIRED_OPTIONS[verb]:
        index = argv.index(option)
        assert cli_main.main(argv[:index] + argv[index + 2 :]) == cli_main.EXIT_USAGE, option


def test_the_triggered_pair_is_required_and_mutually_exclusive(tmp_path):
    """Whether the gate triggered is the determination; there is no default and no third state, so
    the pair is a required mutually exclusive group exactly as `add-participant`'s is."""
    root = _open_session(tmp_path)
    argv = _task17_argv("gate-record", root)
    index = argv.index("--not-triggered")

    assert cli_main.main(argv[:index] + argv[index + 1 :]) == cli_main.EXIT_USAGE
    assert cli_main.main(argv + ["--triggered"]) == cli_main.EXIT_USAGE


@pytest.mark.parametrize("verb", TASK17_VERBS)
def test_no_task17_verb_reaches_exit_three(verb, tmp_path):
    """Exit 3 is "a genuine programming bug". Every state these verbs meet in this suite -- an id
    the session does not hold, a session in the wrong phase, a determination the gate rules refuse
    -- is a refusal (1) or a success (0)."""
    root = _open_session(tmp_path)

    assert cli_main.main(_task17_argv(verb, root)) in (
        cli_main.EXIT_SUCCESS,
        cli_main.EXIT_ISSUE,
    )


def test_the_module_docstring_names_the_six_task17_verbs():
    """The docstring is the group's own contract statement, and Task 17's count is twenty-one. A
    docstring still claiming fifteen after six verbs landed would be exactly the stale prose the
    repo's documentation rule forbids."""
    from tools.assessment.workbench.cli import session_commands

    docstring = session_commands.__doc__
    for verb in TASK17_VERBS:
        assert f"`{verb}`" in docstring, verb
    assert "Fifteen verbs" not in docstring
    assert "fifteen flat" not in session_commands.register.__doc__
