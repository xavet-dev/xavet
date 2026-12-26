"""The `session input-checkpoint-start`, `input-fact` and `input-checkpoint-close` verbs.

Each verb is held to what the docstring of `test_cli_session.py` says of the group: one service
call, no assessment logic, and `--format json` prints the service `Result`'s own JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment.catalog import render
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._cli_session import (
    ACTOR,
    CANONICAL_ID,
    FIXTURE_FACTS,
    INPUT_CHECKPOINT_VERBS,
    PERFORMER,
    _files,
    _input_checkpoint_argv,
    _input_fact_action,
    _issue_codes,
    _note_intake,
    _open_session,
    _open_session_with_input_checkpoint,
    _ready,
    _stdout,
)
from tools.assessment.workbench import (
    checkpoint_records,
    input_checkpoint_service,
    session_manifest,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import Result

#: A `layer/operation` pair the fixture bundle declares as a `coverage_gaps[]` entry before scope
#: freeze -- what `--tolerance-claim` names, and the only reference M2's frozen `coverage_gap` shape
#: can express. The fixture declares this one twice, so `tolerance_reasons` carries two entries.
TOLERANCE_CLAIM = "architecture/export"

#: A well-formed pair the frozen bundle does *not* declare. Its refusal is the service's
#: (`input-fact-tolerance-invalid`), never `argparse`'s: what the bundle declared is not readable
#: when the parser is built.
UNDECLARED_TOLERANCE_CLAIM = "requirements/generate"


# --------------------------------------------------------------------------
# The three `input-checkpoint-*` verbs (M3A-2b Task 16)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb,module,service_name",
    [
        ("input-checkpoint-start", input_checkpoint_service, "start_input_checkpoint"),
        ("input-fact", input_checkpoint_service, "record_input_fact"),
        ("input-checkpoint-close", input_checkpoint_service, "close_input_checkpoint"),
    ],
)
def test_an_input_checkpoint_verb_makes_exactly_one_service_call(
    verb, module, service_name, tmp_path, monkeypatch, capsys
):
    """One service call each, no assessment logic, and the payload printed is the service
    `Result`'s own -- the module docstring's claim, for the three verbs Task 16 adds.

    The spy goes on the `input_checkpoint_service` *module attribute*, so a handler that had bound
    the function with `from ... import record_input_fact` would call the real one and `calls` would
    come back empty, which is the whole point of the convention it enforces.
    """
    root = _open_session(tmp_path)
    calls = []
    sentinel = Result.success({"sentinel": True})

    def _spy(root_arg, *args, **kwargs):
        calls.append(Path(root_arg))
        return sentinel

    monkeypatch.setattr(module, service_name, _spy)
    capsys.readouterr()

    exit_code = cli_main.main(_input_checkpoint_argv(verb, root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_SUCCESS
    assert calls == [root]
    assert json.loads(_stdout(capsys)) == sentinel.to_json()


def test_input_checkpoint_start_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "start_input_checkpoint", _spy)
    superseded = "icp-" + "a" * 32

    exit_code = cli_main.main(
        [
            "session",
            "input-checkpoint-start",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--performed-by",
            PERFORMER,
            "--supersedes",
            superseded,
        ]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    assert seen == {"performed_by": PERFORMER, "actor": ACTOR, "supersedes": superseded}


def test_input_checkpoint_start_supersedes_reaches_the_service_as_none(tmp_path, monkeypatch):
    # Omitted rather than defaulted: `start_input_checkpoint` distinguishes "the first inventory"
    # from "a re-run of this one", and a CLI substituting an empty string would make the first
    # unreachable from the command line.
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "start_input_checkpoint", _spy)

    cli_main.main(_input_checkpoint_argv("input-checkpoint-start", root))

    assert seen["supersedes"] is None


def test_input_fact_hands_over_every_option_it_was_given(tmp_path, monkeypatch):
    """The other half of "exactly one call": the handler passes what it was given and adds nothing.

    `--tolerance-claim` is the one option whose value is *assembled* rather than passed through --
    `{layer, operation}` is the pair the frozen `coverage_gap` shape carries, and the service takes
    it as that pair. Assembling it here is `--independent-of-vendor`'s treatment of
    `declared_independence` exactly: the CLI builds the object and the service is what decides
    whether the pair names anything the frozen bundle declared.
    """
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "record_input_fact", _spy)

    exit_code = cli_main.main(
        [
            "session",
            "input-fact",
            "-w",
            str(root),
            "--actor",
            ACTOR,
            "--canonical-id",
            CANONICAL_ID,
            "--state",
            "accepted-lossy",
            "--inspection-method",
            "diffed the exported ARXML against the reference",
            "--expected-sut-id",
            "/SUT/ref-req-1",
            "--mapping-rule",
            "canonical id prefixed with /SUT/",
            "--tolerance-claim",
            TOLERANCE_CLAIM,
            "--evidence",
            "evi-" + "b" * 32,
            "--evidence",
            "evi-" + "c" * 32,
            "--recorded-by",
            PERFORMER,
            "--note",
            "the connectors are absent as declared",
        ]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    assert seen == {
        "canonical_id": CANONICAL_ID,
        "state": "accepted-lossy",
        "inspection_method": "diffed the exported ARXML against the reference",
        "expected_sut_id": "/SUT/ref-req-1",
        "mapping_rule": "canonical id prefixed with /SUT/",
        "tolerance_claim": {"layer": "architecture", "operation": "export"},
        "evidence_refs": ["evi-" + "b" * 32, "evi-" + "c" * 32],
        "recorded_by": PERFORMER,
        "actor": ACTOR,
        "note": "the connectors are absent as declared",
    }


def test_the_optional_input_fact_options_reach_the_service_as_none(tmp_path, monkeypatch):
    # `record_input_fact` distinguishes "no expected id" from "this expected id" and "no tolerance
    # claim" from "this one" -- the second pair is what `input-fact-tolerance-invalid` turns on --
    # so a CLI that substituted an empty string would make one half of each pair unreachable.
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "record_input_fact", _spy)

    cli_main.main(_input_checkpoint_argv("input-fact", root, canonical_id=CANONICAL_ID))

    assert seen["mapping_rule"] is None
    assert seen["tolerance_claim"] is None
    assert seen["note"] is None


def test_evidence_omitted_on_input_fact_is_an_empty_sequence_not_none(tmp_path, monkeypatch):
    """`--evidence` is repeatable and optional at the parser, and its absence reaches the service as
    an empty list -- so "at least one evidence reference" stays `fact_issues`' rule, reported as
    `input-fact-invalid`, rather than being spelled a second time in `argparse`."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "record_input_fact", _spy)

    argv = _input_checkpoint_argv("input-fact", root)
    cli_main.main(argv)
    assert seen["evidence_refs"] == []

    seen.clear()
    cli_main.main(argv + ["--evidence", "evi-" + "d" * 32])
    assert seen["evidence_refs"] == ["evi-" + "d" * 32]


def test_input_checkpoint_close_hands_over_only_the_actor(tmp_path, monkeypatch):
    """The close acts on the session's **current** input checkpoint and takes no id: there is one
    per session, and a re-run is a new record that becomes current the moment it is committed."""
    root = _open_session(tmp_path)
    seen = {}

    def _spy(root_arg, **kwargs):
        seen.update(kwargs)
        return Result.success({})

    monkeypatch.setattr(input_checkpoint_service, "close_input_checkpoint", _spy)

    cli_main.main(["session", "input-checkpoint-close", "-w", str(root), "--actor", ACTOR])

    assert seen == {"actor": ACTOR}


def test_no_input_checkpoint_verb_takes_a_confirm_flag():
    """`input-checkpoint-close` is terminal for that *record*, not for the session, and unlike a
    trial an input checkpoint is re-runnable by superseding it -- so nothing here becomes
    unrecordable and SS 9.8's confirmation rule does not reach it. `session close` is the
    consequential act this session builds towards, and it is Task 17's."""
    for verb in INPUT_CHECKPOINT_VERBS:
        with pytest.raises(StopIteration):
            _input_fact_action("confirm", verb)


def test_the_state_option_takes_its_choices_from_the_service_accessor():
    """Asserted against the accessor rather than against a list written out here, for
    `--kind`/`--source`/`--completeness`'s reason: a literal in this test would be exactly the
    second spelling the "a closed set lives in the vocabulary and is never spelled twice" rule
    exists to prevent, and it would keep passing after the vocabulary changed under it."""
    action = _input_fact_action("state")

    assert tuple(action.choices) == input_checkpoint_service.input_checkpoint_states()
    assert action.required is True


def test_the_input_checkpoint_state_accessor_reads_the_vocabulary_and_memoizes():
    # The `declaration_kinds` pattern: derived from the committed vocabulary, and read once --
    # `build_parser()` is on the path of every `xavet` invocation, `--help` included.
    vocabulary = render.load_vocabulary()["$defs"]

    values = input_checkpoint_service.input_checkpoint_states()

    assert values == tuple(vocabulary["input_checkpoint_state"]["enum"])
    assert input_checkpoint_service.input_checkpoint_states() is values


def test_the_state_accessor_and_the_pure_module_agree():
    """One closed set, two readers, and they must not drift: `input_checkpoint.py` holds the
    Python-side spelling the rules are written against, and this accessor is what the parser
    offers. A `--state` the rules do not recognize would be an `argparse` value no service can
    accept."""
    from tools.assessment import input_checkpoint

    assert set(input_checkpoint_service.input_checkpoint_states()) == set(
        input_checkpoint.INPUT_CHECKPOINT_STATES
    )


def test_a_state_outside_the_closed_set_is_a_usage_error(tmp_path):
    # Exit 2, like `declare --kind release-notes`: the set is closed, the record `$ref`s it, and
    # `argparse` is the cheapest place to say so.
    root = _open_session_with_input_checkpoint(tmp_path)
    argv = _input_checkpoint_argv("input-fact", root)

    assert (
        cli_main.main([("probably-fine" if arg == "exact" else arg) for arg in argv])
        == cli_main.EXIT_USAGE
    )


@pytest.mark.parametrize(
    "dest,verb",
    [
        ("performed_by", "input-checkpoint-start"),
        ("supersedes", "input-checkpoint-start"),
        ("canonical_id", "input-fact"),
        ("inspection_method", "input-fact"),
        ("expected_sut_id", "input-fact"),
        ("mapping_rule", "input-fact"),
        ("tolerance_claim", "input-fact"),
        ("evidence_refs", "input-fact"),
        ("recorded_by", "input-fact"),
    ],
)
def test_an_input_checkpoint_option_carries_no_argparse_choices(dest, verb):
    """The structural half of the refusals below. The register, the *manifest's* selected facts and
    the limitations the bundle declared before scope freeze are none of them readable when the
    parser is built -- so none of these can be `choices`, and every value outside them is a service
    refusal (exit 1) rather than a usage error."""
    assert _input_fact_action(dest, verb).choices is None


#: Every option each input-checkpoint verb declares `required=True` for, beside `--actor`. Named per
#: verb rather than derived, so a `required=True` dropped from the parser fails here rather than
#: being quietly re-derived from the parser that lost it. `input-checkpoint-close` takes nothing but
#: `--actor`: it acts on the session's current checkpoint and there is nothing else to name.
INPUT_CHECKPOINT_REQUIRED_OPTIONS = {
    "input-checkpoint-start": ("--actor", "--performed-by"),
    "input-fact": (
        "--actor",
        "--canonical-id",
        "--state",
        "--inspection-method",
        "--recorded-by",
    ),
    "input-checkpoint-close": ("--actor",),
}


@pytest.mark.parametrize("verb", INPUT_CHECKPOINT_VERBS)
def test_a_missing_required_input_checkpoint_option_is_a_usage_error(verb, tmp_path):
    """**One option at a time**, `test_a_missing_required_option_is_a_usage_error`'s spelling:
    dropping several at once proves only that `argparse` reports the first of them."""
    root = _open_session_with_input_checkpoint(tmp_path)
    argv = _input_checkpoint_argv(verb, root)

    for option in INPUT_CHECKPOINT_REQUIRED_OPTIONS[verb]:
        index = argv.index(option)
        assert cli_main.main(argv[:index] + argv[index + 2 :]) == cli_main.EXIT_USAGE, option


def test_the_input_checkpoint_verbs_record_the_whole_inventory(tmp_path, capsys):
    """The three verbs end to end through the CLI, against the inventory the *bound manifest*
    seeded: start, one `input-fact` per selected fact, close. What is asserted is the committed
    record rather than the printed summary."""
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)

    assert (
        cli_main.main(_input_checkpoint_argv("input-checkpoint-start", root))
        == cli_main.EXIT_SUCCESS
    )
    for canonical_id in FIXTURE_FACTS:
        assert (
            cli_main.main(
                _input_checkpoint_argv(
                    "input-fact", root, evidence_id=intake, canonical_id=canonical_id
                )
            )
            == cli_main.EXIT_SUCCESS
        ), canonical_id
    assert (
        cli_main.main(_input_checkpoint_argv("input-checkpoint-close", root))
        == cli_main.EXIT_SUCCESS
    )

    layout = session_manifest._load_layout(root)
    record = checkpoint_records.current_input_checkpoint(layout)
    assert record["status"] == "closed"
    assert tuple(fact["canonical_id"] for fact in record["facts"]) == FIXTURE_FACTS
    assert {fact["state"] for fact in record["facts"]} == {"exact"}
    assert all(fact["evidence_refs"] == [intake] for fact in record["facts"])


def test_a_tolerance_claim_is_split_into_the_pair_the_record_carries(tmp_path):
    """`--tolerance-claim architecture/export` reaches the record as the `{layer, operation}` pair,
    and the reasons come from **every** matching `coverage_gaps[]` entry of the frozen bundle --
    the fixture declares that pair twice on purpose."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake, state="accepted-lossy")
        + ["--tolerance-claim", TOLERANCE_CLAIM]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    layout = session_manifest._load_layout(root)
    fact = next(
        entry
        for entry in checkpoint_records.current_input_checkpoint(layout)["facts"]
        if entry["canonical_id"] == CANONICAL_ID
    )
    assert fact["tolerance_claim"] == {"layer": "architecture", "operation": "export"}
    assert fact["tolerance_reasons"] == [
        reason
        for layer, operation, reason in _workbench_fixtures.FIXTURE_COVERAGE_GAPS
        if f"{layer}/{operation}" == TOLERANCE_CLAIM
    ]


@pytest.mark.parametrize("claim", ["architecture", "architecture/", "/export", ""])
def test_a_malformed_tolerance_claim_is_a_service_refusal_not_a_usage_error(
    claim, tmp_path, capsys
):
    """A `--tolerance-claim` that does not name a pair is exit 1, never exit 2: nothing about the
    command line is wrong -- the *pair* is what the record cannot carry, and
    `input_checkpoint.fact_issues` is the one place that rule lives."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake, state="accepted-lossy")
        + ["--tolerance-claim", claim, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-tolerance-invalid"]


def test_a_tolerance_claim_the_frozen_bundle_never_declared_is_a_service_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake, state="accepted-lossy")
        + ["--tolerance-claim", UNDECLARED_TOLERANCE_CLAIM, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-tolerance-invalid"]


def test_an_accepted_lossy_state_with_no_tolerance_claim_is_a_service_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake, state="accepted-lossy")
        + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-tolerance-invalid"]


def test_a_tolerance_claim_on_a_state_that_takes_none_is_a_service_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake, state="exact")
        + ["--tolerance-claim", TOLERANCE_CLAIM, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-tolerance-invalid"]


def test_a_fact_with_neither_an_expected_id_nor_a_mapping_rule_is_a_service_refusal(
    tmp_path, capsys
):
    """The identity policy is the *service's*: a record may name the SUT-native id, or the rule that
    produces it, and must do one of the two -- and both together is not a contradiction. Neither is
    an `argparse` group, because the rule is about what the record carries."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    argv = _input_checkpoint_argv("input-fact", root, evidence_id=intake)
    index = argv.index("--expected-sut-id")
    capsys.readouterr()

    exit_code = cli_main.main(argv[:index] + argv[index + 2 :] + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-invalid"]


def test_an_expected_id_and_a_mapping_rule_together_are_accepted(tmp_path):
    """Not an exclusivity: a rule and the id it produced for this fact are different facts, and
    recording each is not a contradiction. Pinned here so no later task quietly tightens it into an
    `argparse` mutually exclusive group."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake)
        + ["--mapping-rule", "canonical id prefixed with /SUT/"]
    )

    assert exit_code == cli_main.EXIT_SUCCESS


def test_a_fact_with_no_evidence_reference_is_a_service_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_input_checkpoint_argv("input-fact", root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-invalid"]


def test_a_canonical_id_the_manifest_does_not_select_is_a_service_refusal(tmp_path, capsys):
    """**The manifest decides what must be answered**, and it is not readable when the parser is
    built -- so an id outside it is exit 1, never a usage error."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv(
            "input-fact", root, evidence_id=intake, canonical_id="ref-not-selected"
        )
        + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-fact-unknown"]


def test_recorded_by_is_resolved_by_the_service_not_by_argparse(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    argv = _input_checkpoint_argv("input-fact", root, evidence_id=intake)
    capsys.readouterr()

    exit_code = cli_main.main(
        [("nobody-1" if arg == PERFORMER else arg) for arg in argv] + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["participant-unknown"]


def test_an_unknown_evidence_reference_is_a_service_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id="evi-" + "0" * 32)
        + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["evidence-unknown"]


def test_input_fact_before_any_start_is_a_refusal_that_writes_nothing(tmp_path, capsys):
    root = _open_session(tmp_path)
    intake = _note_intake(root, tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-missing"]
    assert _files(root) == before


def test_a_second_start_without_supersedes_is_a_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-start", root) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-exists"]
    assert _files(root) == before


def test_a_start_superseding_an_untracked_record_is_a_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-start", root)
        + ["--supersedes", "icp-" + "0" * 32, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-missing"]


def test_a_re_run_through_supersedes_succeeds(tmp_path, capsys):
    """The inventory is re-runnable: a **new** record, seeded afresh, which becomes the session's
    current input checkpoint. Both stay tracked and on disk."""
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    layout = session_manifest._load_layout(root)
    first = checkpoint_records.current_input_checkpoint(layout)["input_checkpoint_id"]
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-start", root) + ["--supersedes", first]
    )

    assert exit_code == cli_main.EXIT_SUCCESS
    current = checkpoint_records.current_input_checkpoint(session_manifest._load_layout(root))
    assert current["input_checkpoint_id"] != first
    assert current["supersedes"] == first
    assert current["status"] == "in-progress"


def test_input_fact_against_a_closed_checkpoint_is_a_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    intake = _note_intake(root, tmp_path, "second.txt")
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-fact", root, evidence_id=intake) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-closed"]


def test_closing_an_incomplete_inventory_names_every_unanswered_fact(tmp_path, capsys):
    """The whole of what makes this a manifest-backed control rather than a generic checkbox: the
    operator cannot finish by answering the facts they remember."""
    root = _open_session_with_input_checkpoint(tmp_path)
    intake = _note_intake(root, tmp_path)
    assert (
        cli_main.main(_input_checkpoint_argv("input-fact", root, evidence_id=intake))
        == cli_main.EXIT_SUCCESS
    )
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-close", root) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    printed = json.loads(_stdout(capsys))
    assert [issue["code"] for issue in printed["issues"]] == ["input-checkpoint-incomplete"]
    message = printed["issues"][0]["message"]
    for canonical_id in FIXTURE_FACTS[1:]:
        assert canonical_id in message
    assert _files(root) == before


def test_closing_a_session_with_no_input_checkpoint_is_a_refusal(tmp_path, capsys):
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-close", root) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-missing"]


def test_a_second_close_is_a_refusal(tmp_path, capsys):
    root = _open_session_with_input_checkpoint(tmp_path, closed=True)
    capsys.readouterr()

    exit_code = cli_main.main(
        _input_checkpoint_argv("input-checkpoint-close", root) + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["input-checkpoint-closed"]


@pytest.mark.parametrize("verb", INPUT_CHECKPOINT_VERBS)
def test_an_input_checkpoint_verb_against_a_declaring_session_is_a_refusal(verb, tmp_path, capsys):
    # The state these verbs do not run in, and the code that says so. Exit 1, not 3: a session that
    # is not open is a fact about the session, not a programming bug.
    root = _ready(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_input_checkpoint_argv(verb, root) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["session-not-open"]


@pytest.mark.parametrize("verb", INPUT_CHECKPOINT_VERBS)
def test_no_input_checkpoint_verb_reaches_exit_three(verb, tmp_path, capsys):
    """Exit 3 is reserved for a genuine programming bug, and none of the states these three verbs
    are reachable in is one. Each variant runs against **its own** session, so a variant that
    happens to write does not turn the next one into a different condition."""
    variants = [
        lambda argv: argv,
        lambda argv: [("nobody-1" if a == PERFORMER else a) for a in argv],
    ]
    # Each verb's own way of naming something the session does not hold. Only the option the verb
    # actually declares is appended: an option it does not is an `argparse` usage error, which is
    # exit 2 and a different claim from the one under test.
    if verb == "input-fact":
        variants += [
            lambda argv: argv + ["--evidence", "evi-" + "0" * 32],
            lambda argv: [("ref-not-selected" if a == CANONICAL_ID else a) for a in argv],
        ]
    if verb == "input-checkpoint-start":
        variants.append(lambda argv: argv + ["--supersedes", "icp-" + "0" * 32])

    for index, build in enumerate(variants):
        case = tmp_path / f"case-{index}"
        root = _open_session_with_input_checkpoint(case)
        intake = _note_intake(root, case)
        argv = build(_input_checkpoint_argv(verb, root, evidence_id=intake))
        capsys.readouterr()

        assert cli_main.main(argv) in (cli_main.EXIT_SUCCESS, cli_main.EXIT_ISSUE), argv


def test_the_module_docstring_names_the_three_input_checkpoint_verbs():
    """The docstring is the group's own contract statement, and Task 16's count is fifteen. A
    docstring still claiming twelve after three verbs landed would be exactly the stale prose the
    repo's documentation rule forbids."""
    from tools.assessment.workbench.cli import session_commands

    docstring = session_commands.__doc__
    for verb in INPUT_CHECKPOINT_VERBS:
        assert f"`{verb}`" in docstring, verb
    assert "Twelve verbs" not in docstring
    assert "twelve flat" not in session_commands.register.__doc__
