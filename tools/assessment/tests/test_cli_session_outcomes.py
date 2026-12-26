"""The six `session` verbs of M3A-2b Task 17: what each hands to its service, and their closed sets.

Each verb is held to what the docstring of `test_cli_session.py` says of the group: one service
call, no assessment logic, and `--format json` prints the service `Result`'s own JSON.

`test_cli_session_outcome_runs.py` runs the same verbs end to end.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment.catalog import render
from tools.assessment.tests._cli_session import (
    ACTOR,
    PERFORMER,
    PLACEHOLDER_CHECKPOINT,
    PLACEHOLDER_INTAKE,
    PLACEHOLDER_SECOND_INTAKE,
    PLACEHOLDER_TRIAL,
    TEST_CASE,
    _issue_codes,
    _open_session,
    _open_session_with_trial,
    _ready,
    _stdout,
    _task17_argv,
    _verb_action,
)
from tools.assessment.workbench import (
    checkpoint_rules,
    checkpoint_service,
    checkpoint_view_service,
    gate_service,
    participant_service,
    resolution_service,
    session_close_service,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result

# --------------------------------------------------------------------------
# The six verbs M3A-2b Task 17 adds
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb,module,service_name",
    [
        ("correct-participant", participant_service, "correct_participant"),
        ("checkpoint", checkpoint_service, "record_checkpoint"),
        ("evidence-resolve", resolution_service, "record_resolution"),
        ("gate-record", gate_service, "record_gate"),
        ("checkpoint-show", checkpoint_view_service, "get_checkpoint_view"),
        ("close", session_close_service, "close_session"),
    ],
)
def test_a_task17_verb_makes_exactly_one_service_call(
    verb, module, service_name, tmp_path, monkeypatch, capsys
):
    """One service call each, no assessment logic, and the payload printed is the service
    `Result`'s own -- the module docstring's claim, for the six verbs Task 17 adds.

    The spy goes on the service *module attribute*, so a handler that had bound the function with
    `from ... import close_session` would call the real one and `calls` would come back empty.
    """
    root = _open_session(tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append(Path(root_arg))
        return sentinel

    monkeypatch.setattr(module, service_name, _spy)
    capsys.readouterr()

    exit_code = cli_main.main(_task17_argv(verb, root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    assert calls == [root]
    assert json.loads(_stdout(capsys)) == sentinel.to_json()


def test_checkpoint_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(checkpoint_service, "record_checkpoint", _spy)

    cli_main.main(
        [
            "session",
            "checkpoint",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--trial",
            PLACEHOLDER_TRIAL,
            "--control-point",
            "1",
            "--status",
            "Pass",
            "--claim-type",
            "artifact-correctness",
            "--performed-by",
            PERFORMER,
            "--recorded-by",
            PERFORMER,
            "--evidence",
            PLACEHOLDER_INTAKE,
            "--evidence",
            PLACEHOLDER_SECOND_INTAKE,
            "--resolution",
            "res-" + "0" * 32,
            "--subject-artifact-digest",
            "sha256:" + "a" * 64,
            "--reviewed-by",
            PERFORMER,
            "--not-execution-independent",
            "--supersedes",
            PLACEHOLDER_CHECKPOINT,
            "--note",
            "recorded from the operator's own reading",
        ]
    )

    assert seen == {
        "trial_ref": PLACEHOLDER_TRIAL,
        "control_point_index": 1,
        "status": "Pass",
        "claim_type": "artifact-correctness",
        "performed_by": PERFORMER,
        "recorded_by": PERFORMER,
        "actor": ACTOR,
        "evidence_refs": [PLACEHOLDER_INTAKE, PLACEHOLDER_SECOND_INTAKE],
        "resolution_refs": ["res-" + "0" * 32],
        "subject_artifact_digest": "sha256:" + "a" * 64,
        "reviewed_by": PERFORMER,
        "execution_independent": False,
        "supersedes": PLACEHOLDER_CHECKPOINT,
        "note": "recorded from the operator's own reading",
    }


def test_the_optional_checkpoint_options_reach_the_service_as_none_or_empty(tmp_path, monkeypatch):
    """`record_checkpoint` distinguishes "no subject digest" from "this one" and "cites nothing"
    from "cites these", so the two absences are spelled differently and neither is invented here:
    the citation arrays are empty lists and the single-valued options are `None`."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(checkpoint_service, "record_checkpoint", _spy)

    cli_main.main(_task17_argv("checkpoint", root))

    assert seen["evidence_refs"] == []
    assert seen["resolution_refs"] == []
    assert seen["subject_artifact_digest"] is None
    assert seen["reviewed_by"] is None
    assert seen["execution_independent"] is None
    assert seen["supersedes"] is None
    assert seen["note"] is None


def test_evidence_resolve_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(resolution_service, "record_resolution", _spy)

    cli_main.main(
        _task17_argv("evidence-resolve", root, basis="subject-mismatch")
        + ["--governing", PLACEHOLDER_INTAKE]
    )

    assert seen == {
        "checkpoint_ref": PLACEHOLDER_CHECKPOINT,
        "conflict_first": PLACEHOLDER_INTAKE,
        "conflict_second": PLACEHOLDER_SECOND_INTAKE,
        "basis": "subject-mismatch",
        "rationale": "neither the rules nor the recorded facts settle which of the two governs",
        "resolved_by": PERFORMER,
        "actor": ACTOR,
        "governing": PLACEHOLDER_INTAKE,
    }


def test_governing_omitted_reaches_the_service_as_none(tmp_path, monkeypatch):
    """`record_resolution` *verifies* a nomination against the digests and refuses one they do not
    bear out, so "not nominated" and "nominated as this" are different facts and the CLI must not
    invent the first as the second."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(resolution_service, "record_resolution", _spy)

    cli_main.main(_task17_argv("evidence-resolve", root))

    assert seen["governing"] is None


def test_gate_record_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(gate_service, "record_gate", _spy)

    cli_main.main(
        [
            "session",
            "gate-record",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--gate",
            "G4",
            "--triggered",
            "--scope",
            "uc-1/architecture/export",
            "--scope",
            "uc-2",
            "--reason",
            "the exported artifact is not reachable outside the conversation",
            "--evidence",
            PLACEHOLDER_INTAKE,
            "--performed-by",
            PERFORMER,
            "--recorded-by",
            PERFORMER,
            "--checkpoint",
            PLACEHOLDER_CHECKPOINT,
            "--dependent-test",
            TEST_CASE,
            "--reviewed-by",
            PERFORMER,
            "--execution-independent",
        ]
    )

    assert seen == {
        "gate_id": "G4",
        "triggered": True,
        "affected_scope": [
            {"use_case_id": "uc-1", "layer": "architecture", "operation": "export"},
            {"use_case_id": "uc-2"},
        ],
        "reason": "the exported artifact is not reachable outside the conversation",
        "evidence_refs": [PLACEHOLDER_INTAKE],
        "performed_by": PERFORMER,
        "recorded_by": PERFORMER,
        "actor": ACTOR,
        "checkpoint_refs": [PLACEHOLDER_CHECKPOINT],
        "dependent_test_refs": [TEST_CASE],
        "reviewed_by": PERFORMER,
        "execution_independent": True,
    }


def test_the_optional_gate_options_reach_the_service_as_none_or_empty(tmp_path, monkeypatch):
    """`checkpoint_refs` is required-and-possibly-empty on the record, so `[]` is a fact it can
    carry; `dependent_test_refs` is `None` when none were named, because `record_gate` hands it to
    `gates.py`, where the absence of the refs and an empty list of them are the caller's two
    different statements."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(gate_service, "record_gate", _spy)

    cli_main.main(_task17_argv("gate-record", root))

    assert seen["checkpoint_refs"] == []
    assert seen["dependent_test_refs"] is None
    assert seen["reviewed_by"] is None
    assert seen["execution_independent"] is None


def test_a_gate_record_with_no_scope_reaches_the_service_as_an_empty_list(tmp_path, monkeypatch):
    """`--scope` is optional at the parser and "a determination that checked nothing" is
    `gates.py`'s own factual-basis rule, reported as `gate-invalid`. A `required=True` here would
    be a second spelling of it and would make that reason unreachable from the CLI."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(gate_service, "record_gate", _spy)

    argv = _task17_argv("gate-record", root)
    index = argv.index("--scope")

    cli_main.main(argv[:index] + argv[index + 2 :])

    assert seen["affected_scope"] == []


def test_correct_participant_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    root = _ready(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(participant_service, "correct_participant", _spy)

    cli_main.main(
        [
            "session",
            "correct-participant",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--id",
            PERFORMER,
            "--name",
            "Alexandra Operator",
            "--organization",
            "Independent Assessors GmbH",
            "--role",
            "operator",
            "--role",
            "assessor",
            "--not-independent-of-vendor",
            "--relationship-to-sut",
            "seconded from the SUT vendor for the duration",
            "--independence-notes",
            "declared at the kickoff meeting",
        ]
    )

    assert seen == {
        "participant_id": PERFORMER,
        "actor": ACTOR,
        "name": "Alexandra Operator",
        "organization": "Independent Assessors GmbH",
        "roles": ["operator", "assessor"],
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": False,
            "relationship_to_sut": "seconded from the SUT vendor for the duration",
            "notes": "declared at the kickoff meeting",
        },
    }


def test_an_uncorrected_participant_field_reaches_the_service_as_none(tmp_path, monkeypatch):
    """`correct_participant` corrects only the fields it is *given*, so "leave this alone" and
    "set this to nothing" must not be the same argument -- and the independence object is not
    assembled at all unless one of its three flags was named."""
    root = _ready(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(participant_service, "correct_participant", _spy)

    cli_main.main(_task17_argv("correct-participant", root))

    assert seen["organization"] is None
    assert seen["roles"] is None
    assert seen["declared_independence"] is None
    assert seen["name"] == "Alexandra Operator"


def test_the_independence_notes_alone_still_assemble_the_object(tmp_path, monkeypatch):
    """Decision 4's treatment, kept: the CLI builds the object from whatever flags were named and
    `participant.schema.json` -- M1's, frozen -- is what decides whether the result is well-formed.
    An object with only `notes` is refused *there*, as `participant-invalid`, which is a fact about
    the corrected entry rather than about the command line."""
    root = _ready(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(participant_service, "correct_participant", _spy)

    cli_main.main(_task17_argv("correct-participant", root) + ["--independence-notes", "restated"])

    assert seen["declared_independence"] == {"notes": "restated"}


def test_checkpoint_show_hands_over_only_the_trial_filter(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(checkpoint_view_service, "get_checkpoint_view", _spy)

    cli_main.main(["session", "checkpoint-show", "-w", str(root), "--trial", PLACEHOLDER_TRIAL])

    assert seen == {"trial_ref": PLACEHOLDER_TRIAL}


def test_close_hands_over_the_actor_and_the_confirmation(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(session_close_service, "close_session", _spy)

    cli_main.main(_task17_argv("close", root, confirm=False))

    assert seen == {"actor": ACTOR, "confirmed": False, "accept_outstanding_gates": False}

    cli_main.main(_task17_argv("close", root) + ["--accept-outstanding-gates"])

    assert seen == {"actor": ACTOR, "confirmed": True, "accept_outstanding_gates": True}


# --------------------------------------------------------------------------
# The closed sets are the vocabulary's; everything the session holds is not
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dest,verb,module,accessor",
    [
        ("status", "checkpoint", checkpoint_service, "checkpoint_statuses"),
        ("claim_type", "checkpoint", checkpoint_service, "claim_types"),
        ("basis", "evidence-resolve", resolution_service, "resolution_bases"),
        ("gate", "gate-record", gate_service, "gate_ids"),
    ],
)
def test_a_task17_closed_set_option_takes_its_choices_from_the_service_accessor(
    dest, verb, module, accessor
):
    """Asserted against the accessor rather than against a list written out here, for
    `--kind`/`--source`/`--completeness`/`--state`'s reason: a literal in this test would be the
    second spelling the "a closed set lives in the vocabulary and is never spelled twice" rule
    exists to prevent, and it would keep passing after the vocabulary changed under it."""
    action = _verb_action(dest, verb)

    assert tuple(action.choices) == getattr(module, accessor)()
    assert action.required is True


@pytest.mark.parametrize(
    "module,accessor,term",
    [
        (checkpoint_service, "checkpoint_statuses", "test_status"),
        (checkpoint_service, "claim_types", "claim_type"),
        (resolution_service, "resolution_bases", "conflict_resolution_basis"),
        (gate_service, "gate_ids", "gate_id"),
    ],
)
def test_the_task17_vocabulary_accessors_read_the_vocabulary_and_memoize(module, accessor, term):
    # The `declaration_kinds` pattern: derived from the committed vocabulary, and read once --
    # `build_parser()` is on the path of every `xavet` invocation, `--help` included.
    vocabulary = render.load_vocabulary()["$defs"]

    values = getattr(module, accessor)()

    assert values == tuple(vocabulary[term]["enum"])
    assert getattr(module, accessor)() is values


def test_the_status_accessor_and_the_modules_own_two_members_agree():
    """`checkpoint_rules` spells `Pass` and `Blocked` because its *rules* turn on those two
    words. The accessor is what the parser offers, and a rule word outside the offered set would
    be a refusal no command line could ever reach."""
    statuses = checkpoint_service.checkpoint_statuses()

    assert checkpoint_rules.CHECKPOINT_PASS_STATUS in statuses
    assert checkpoint_rules.CHECKPOINT_BLOCKED_STATUS in statuses


def test_the_resolution_basis_accessor_and_the_pure_module_agree():
    """One closed set, two readers: `admissibility.py` holds the Python-side spelling the coverage
    rules are written against, and this accessor is what the parser offers."""
    from tools.assessment import admissibility

    assert set(resolution_service.resolution_bases()) == set(
        admissibility.CONFLICT_RESOLUTION_BASES
    )


@pytest.mark.parametrize(
    "verb,option,value",
    [
        ("checkpoint", "--status", "Passed"),
        ("checkpoint", "--claim-type", "artifact-correctness-ish"),
        ("evidence-resolve", "--basis", "superseded"),
        ("gate-record", "--gate", "G9"),
    ],
)
def test_a_task17_value_outside_a_closed_set_is_a_usage_error(verb, option, value, tmp_path):
    # Exit 2, like `declare --kind release-notes`: the set is closed, the record `$ref`s it, and
    # `argparse` is the cheapest place to say so.
    root = _open_session(tmp_path)
    argv = _task17_argv(verb, root)
    index = argv.index(option)

    assert cli_main.main(argv[: index + 1] + [value] + argv[index + 2 :]) == cli_main.EXIT_USAGE


@pytest.mark.parametrize(
    "dest,verb",
    [
        ("trial", "checkpoint"),
        ("evidence_refs", "checkpoint"),
        ("resolution_refs", "checkpoint"),
        ("subject_artifact_digest", "checkpoint"),
        ("performed_by", "checkpoint"),
        ("recorded_by", "checkpoint"),
        ("supersedes", "checkpoint"),
        ("checkpoint", "evidence-resolve"),
        ("conflict_first", "evidence-resolve"),
        ("conflict_second", "evidence-resolve"),
        ("governing", "evidence-resolve"),
        ("resolved_by", "evidence-resolve"),
        ("affected_scope", "gate-record"),
        ("evidence_refs", "gate-record"),
        ("checkpoint_refs", "gate-record"),
        ("dependent_test_refs", "gate-record"),
        ("trial", "checkpoint-show"),
        ("id", "correct-participant"),
        ("roles", "correct-participant"),
    ],
)
def test_a_task17_option_over_what_the_session_holds_carries_no_argparse_choices(dest, verb):
    """The structural half of the refusals below and in `test_cli_session_outcome_runs.py`. The
    register, this session's trials, its intakes, its recorded checkpoints and resolutions and the
    bound plan's own scope are none of them readable when the parser is built -- so none of these
    can be `choices`, and every value outside them is a service refusal (exit 1) rather than a usage
    error."""
    assert _verb_action(dest, verb).choices is None


def test_the_control_point_index_is_an_integer_at_the_parser(tmp_path):
    """A conversion, not a rule. *Which* indexes exist is the bound plan's answer and arrives as
    `control-point-unknown` (exit 1); a value that is not a number at all is a usage error, because
    something about that command line is genuinely wrong."""
    assert _verb_action("control_point", "checkpoint").type is int

    root, trial_id = _open_session_with_trial(tmp_path)
    argv = _task17_argv("checkpoint", root, trial_id=trial_id, control_point="the second one")

    assert cli_main.main(argv) == cli_main.EXIT_USAGE


def test_an_index_outside_the_bound_plans_control_points_is_a_service_refusal(tmp_path, capsys):
    root, trial_id = _open_session_with_trial(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _task17_argv("checkpoint", root, trial_id=trial_id, control_point="99")
        + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["control-point-unknown"]
