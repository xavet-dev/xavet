"""The options of `session evidence-add`: which are closed sets of the vocabulary and which the
service resolves, and both `evidence-*` verbs against a real session."""

from __future__ import annotations

import json

import pytest

from tools.assessment.catalog import render
from tools.assessment.tests._cli_session import (
    ACTOR,
    PERFORMER,
    TEST_CASE,
    _evidence_argv,
    _files,
    _issue_codes,
    _open_session,
    _open_session_with_trial,
    _ready,
    _stdout,
)
from tools.assessment.workbench import (
    evidence_service,
    session_manifest,
    trial_service,
)
from tools.assessment.workbench.cli import main as cli_main

# --------------------------------------------------------------------------
# The closed sets come from the vocabulary; the ids come from the session
# --------------------------------------------------------------------------


def _evidence_add_action(dest: str):
    """One `argparse` action on the registered `evidence-add` parser, by `dest`."""
    parser = cli_main.build_parser()
    group_action = next(a for a in parser._subparsers._group_actions if a.choices)
    verb_action = next(
        a for a in group_action.choices["session"]._subparsers._group_actions if a.choices
    )
    return next(
        action for action in verb_action.choices["evidence-add"]._actions if action.dest == dest
    )


@pytest.mark.parametrize(
    "dest,accessor,required",
    [
        ("kind", "evidence_kinds", True),
        ("source", "evidence_sources", True),
        ("completeness", "evidence_completeness_values", False),
    ],
)
def test_a_closed_set_option_takes_its_choices_from_the_service_accessor(dest, accessor, required):
    """Asserted against the accessor rather than against a list written out here: a literal in this
    test would be exactly the second spelling the "a closed set lives in the vocabulary and is
    never spelled twice" rule exists to prevent, and it would keep passing after the vocabulary
    changed under it.

    `--completeness` is optional at the parser level although the schema requires one of a `log`:
    that is a relation between two arguments, and the service answers it as
    `evidence-completeness-missing` so the rule has one home.
    """
    action = _evidence_add_action(dest)

    assert tuple(action.choices) == getattr(evidence_service, accessor)()
    assert action.required is required


def test_the_evidence_accessors_read_the_vocabulary_and_memoize():
    # The `declaration_kinds` pattern: derived from the committed vocabulary, and read once --
    # `build_parser()` is on the path of every `xavet` invocation, `--help` included.
    vocabulary = render.load_vocabulary()["$defs"]

    for accessor, term in (
        ("evidence_kinds", "evidence_kind"),
        ("evidence_sources", "evidence_source"),
        ("evidence_completeness_values", "evidence_completeness"),
    ):
        values = getattr(evidence_service, accessor)()
        assert values == tuple(vocabulary[term]["enum"])
        assert getattr(evidence_service, accessor)() is values


def test_a_value_outside_a_closed_set_is_a_usage_error(tmp_path):
    # Exit 2, like `declare --kind release-notes`: the set is closed, both schemas `$ref` it, and
    # `argparse` is the cheapest place to say so.
    root = _open_session(tmp_path)
    argv = _evidence_argv("evidence-add", root, tmp_path)

    assert (
        cli_main.main([("rumour" if arg == "exported-artifact" else arg) for arg in argv])
        == cli_main.EXIT_USAGE
    )
    assert (
        cli_main.main([("hearsay" if arg == "independent-tool" else arg) for arg in argv])
        == cli_main.EXIT_USAGE
    )
    assert cli_main.main(argv + ["--completeness", "probably"]) == cli_main.EXIT_USAGE


@pytest.mark.parametrize(
    "dest", ["collected_by", "trial", "supersedes", "artifact_digest", "checkpoint"]
)
def test_a_session_scoped_option_carries_no_argparse_choices(dest):
    # The structural half of the refusals below. The register, the trials, the earlier intakes and
    # the recorded checkpoints are not readable when the parser is built, and a digest is checked
    # against nothing at all until a checkpoint names the artifact -- so none of these five can be
    # `choices`.
    action = _evidence_add_action(dest)

    assert action.choices is None
    assert action.required is (dest == "collected_by")


def test_collected_by_is_resolved_by_the_service_not_by_argparse(tmp_path, capsys):
    root = _open_session(tmp_path)
    argv = _evidence_argv("evidence-add", root, tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [("nobody-1" if arg == PERFORMER else arg) for arg in argv] + ["--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["participant-unknown"]


def test_supersedes_is_resolved_by_the_service(tmp_path, capsys):
    root = _open_session(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _evidence_argv("evidence-add", root, tmp_path)
        + ["--supersedes", "evi-" + "0" * 32, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["evidence-unknown"]
    assert _files(root) == before


def test_an_unknown_trial_is_a_service_refusal_on_both_verbs(tmp_path, capsys):
    # One condition, one code, on the writing verb and on the read alike. An assessor who mistyped
    # an id and was handed an empty list would read it as "this trial has no evidence".
    root = _open_session(tmp_path)
    absent = "tri-" + "f" * 32
    capsys.readouterr()

    assert (
        cli_main.main(
            _evidence_argv("evidence-add", root, tmp_path) + ["--trial", absent, "--format", "json"]
        )
        == cli_main.EXIT_ISSUE
    )
    assert _issue_codes(capsys) == ["trial-unknown"]

    assert (
        cli_main.main(
            ["session", "evidence-show", "-w", str(root), "--trial", absent, "--format", "json"]
        )
        == cli_main.EXIT_ISSUE
    )
    assert _issue_codes(capsys) == ["trial-unknown"]


def test_a_log_without_a_completeness_qualifier_is_a_service_refusal(tmp_path, capsys):
    # Exit 1, not 2: the pairing is a cross-argument rule and it lives in the service, so a caller
    # that never sees `argparse` gets the same answer.
    root = _open_session(tmp_path)
    before = _files(root)
    argv = [
        ("log" if arg == "exported-artifact" else arg)
        for arg in _evidence_argv("evidence-add", root, tmp_path)
    ]
    capsys.readouterr()

    exit_code = cli_main.main(argv + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["evidence-completeness-missing"]
    assert _files(root) == before


def test_a_malformed_artifact_digest_is_shape_checked_by_the_service(tmp_path, capsys):
    # `--artifact-digest` is passed through untouched, so the `sha256:` shape is the schema's
    # answer at the service's own commit boundary -- exit 1, and nothing written.
    root = _open_session(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _evidence_argv("evidence-add", root, tmp_path)
        + ["--artifact-digest", "sha256:not-a-digest", "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["evidence-invalid"]
    assert _files(root) == before


def test_a_well_formed_artifact_digest_is_recorded_as_given(tmp_path):
    root, trial_id = _open_session_with_trial(tmp_path)
    digest = "sha256:" + "9" * 64

    assert (
        cli_main.main(
            _evidence_argv("evidence-add", root, tmp_path, trial_id) + ["--artifact-digest", digest]
        )
        == cli_main.EXIT_SUCCESS
    )

    layout = session_manifest._load_layout(root)
    binding = evidence_service.load_intakes(layout)[0]["binding"]
    assert binding["artifact_digest"] == digest
    assert binding["trial_ref"] == trial_id


def test_an_unknown_checkpoint_binding_is_resolved_by_the_service(tmp_path, capsys):
    # `--checkpoint` carries no `choices` for the reason above and is existence-checked by the
    # service, never by argparse: a cross-record rule expressed in two places is a rule with two
    # spellings, and the service's is the one the protocol and any later front end reach.
    root = _open_session(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _evidence_argv("evidence-add", root, tmp_path)
        + ["--checkpoint", "chk-" + "e" * 32, "--format", "json"]
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["checkpoint-unknown"]
    assert _files(root) == before


def test_a_second_checkpoint_binding_is_a_usage_error_rather_than_a_silent_discard(
    tmp_path, capsys
):
    """Added review round 5. `--checkpoint` took `action="store"` here while the same option name on
    `gate-record` is repeatable, so `--checkpoint a --checkpoint b` kept `b` and discarded `a`
    silently -- an intake bound to the wrong recorded outcome, with nothing in the record to say so.
    `argparse` has no "exactly once", so this takes `arxml read --file`'s route: repeatable at the
    parser, refused in the handler, reported as the ordinary exit 2 before anything is opened."""
    root = _open_session(tmp_path)
    before = _files(root)
    capsys.readouterr()

    exit_code = cli_main.main(
        _evidence_argv("evidence-add", root, tmp_path)
        + ["--checkpoint", "chk-" + "a" * 32, "--checkpoint", "chk-" + "b" * 32]
    )

    assert exit_code == cli_main.EXIT_USAGE
    assert "--checkpoint may be given once here" in capsys.readouterr().err
    assert _files(root) == before


def test_evidence_resolve_refuses_a_second_checkpoint_too(tmp_path, capsys):
    # The other scalar `--checkpoint`: a resolution settles one checkpoint's conflict, and the
    # claim it resolves is copied from that record.
    root = _open_session(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(
        [
            "session",
            "evidence-resolve",
            "-w",
            str(root),
            "--checkpoint",
            "chk-" + "a" * 32,
            "--checkpoint",
            "chk-" + "b" * 32,
            "--conflict-first",
            "evi-" + "c" * 32,
            "--conflict-second",
            "evi-" + "d" * 32,
            "--basis",
            "unresolvable",
            "--rationale",
            "neither the rules nor the recorded facts settle it",
            "--resolved-by",
            PERFORMER,
            "--actor",
            ACTOR,
        ]
    )

    assert exit_code == cli_main.EXIT_USAGE
    assert "--checkpoint may be given once here" in capsys.readouterr().err


# --------------------------------------------------------------------------
# The two verbs against a real session
# --------------------------------------------------------------------------


def test_evidence_add_records_an_item_and_evidence_show_reports_it(tmp_path, capsys):
    root, trial_id = _open_session_with_trial(tmp_path)

    assert (
        cli_main.main(_evidence_argv("evidence-add", root, tmp_path, trial_id))
        == cli_main.EXIT_SUCCESS
    )
    capsys.readouterr()

    assert (
        cli_main.main(["session", "evidence-show", "-w", str(root), "--format", "json"])
        == cli_main.EXIT_SUCCESS
    )

    printed = json.loads(_stdout(capsys))
    assert printed == evidence_service.get_evidence_view(root).to_json()
    assert len(printed["data"]["evidence"]) == 1
    item = printed["data"]["evidence"][0]
    assert item["binding"]["trial_ref"] == trial_id
    assert item["superseded_by"] is None
    # Derived at read time and stored nowhere: this view is where the rules become visible.
    assert item["admissibility"]["admissible"] is True
    assert printed["data"]["conflicts"] == []


def test_the_trial_filter_narrows_what_evidence_show_reports(tmp_path, capsys):
    root, trial_id = _open_session_with_trial(tmp_path)
    other = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=PERFORMER, actor=ACTOR
    ).data["trial_id"]
    cli_main.main(_evidence_argv("evidence-add", root, tmp_path, trial_id))
    cli_main.main(_evidence_argv("evidence-add", root, tmp_path, other))
    capsys.readouterr()

    cli_main.main(
        ["session", "evidence-show", "-w", str(root), "--trial", other, "--format", "json"]
    )

    reported = json.loads(_stdout(capsys))["data"]["evidence"]
    assert [item["binding"]["trial_ref"] for item in reported] == [other]


def test_evidence_add_against_a_declaring_session_is_a_refusal(tmp_path, capsys):
    # Exit 1, not 3: a session that is not open is a fact about the session, not a programming bug.
    root = _ready(tmp_path)
    capsys.readouterr()

    exit_code = cli_main.main(_evidence_argv("evidence-add", root, tmp_path) + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["session-not-open"]


def test_evidence_show_against_a_session_holding_nothing_is_not_an_error(tmp_path, capsys):
    root = _open_session(tmp_path)
    capsys.readouterr()

    assert (
        cli_main.main(["session", "evidence-show", "-w", str(root), "--format", "json"])
        == cli_main.EXIT_SUCCESS
    )

    printed = json.loads(_stdout(capsys))
    assert printed["data"]["evidence"] == []
    assert printed["data"]["conflicts"] == []


def test_a_missing_evidence_file_is_exit_one_not_a_usage_error(tmp_path, capsys):
    # Nothing about the command line was wrong -- `declare`'s rule, for its reason.
    root = _open_session(tmp_path)
    argv = [
        (str(tmp_path / "nowhere.bin") if arg.endswith("out.arxml") else arg)
        for arg in _evidence_argv("evidence-add", root, tmp_path)
    ]
    capsys.readouterr()

    exit_code = cli_main.main(argv + ["--format", "json"])

    assert exit_code == cli_main.EXIT_ISSUE
    assert _issue_codes(capsys) == ["evidence-file-unreadable"]


def test_no_evidence_verb_reaches_exit_three(tmp_path):
    """Exit 3 is reserved for a genuine programming bug, and none of the states these two verbs are
    reachable in is one. Well-formed command lines naming something the session does not hold, and
    every one of them must land on 0 or 1."""
    root, trial_id = _open_session_with_trial(tmp_path)
    add = _evidence_argv("evidence-add", root, tmp_path, trial_id)
    absent = "tri-" + "f" * 32
    variants = [
        add,
        [(absent if arg == trial_id else arg) for arg in add],
        [("nobody-1" if arg == PERFORMER else arg) for arg in add],
        add + ["--supersedes", "evi-" + "0" * 32],
        ["session", "evidence-show", "-w", str(root)],
        ["session", "evidence-show", "-w", str(root), "--trial", trial_id],
        ["session", "evidence-show", "-w", str(root), "--trial", absent],
    ]

    for variant in variants:
        assert cli_main.main(variant) in (cli_main.EXIT_SUCCESS, cli_main.EXIT_ISSUE)


def test_evidence_add_requires_every_option_the_record_cannot_do_without(tmp_path):
    root = _open_session(tmp_path)
    argv = _evidence_argv("evidence-add", root, tmp_path)

    for option in ("--kind", "--file", "--source", "--collected-by"):
        index = argv.index(option)
        assert cli_main.main(argv[:index] + argv[index + 2 :]) == cli_main.EXIT_USAGE
