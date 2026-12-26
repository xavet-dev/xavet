"""The verb lists, sessions and command lines that the `test_cli_session*.py` files share."""

from __future__ import annotations

import json
from pathlib import Path

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    evidence_service,
    trial_service,
)
from tools.assessment.workbench.cli import main as cli_main

ACTOR = "assessor@example.test"

EXPECTED_VERBS = (
    "init",
    "add-participant",
    "correct-participant",
    "declare",
    "open",
    "trial-start",
    "trial-action",
    "trial-close",
    "evidence-add",
    "evidence-show",
    "input-checkpoint-start",
    "input-fact",
    "input-checkpoint-close",
    "checkpoint",
    "evidence-resolve",
    "gate-record",
    "checkpoint-show",
    "compare",
    "verdicts",
    "report",
    "close",
    "show",
    "validate",
    "repair",
)

#: The verbs that write, and therefore must demand `--actor`.
MUTATING_VERBS = (
    "init",
    "add-participant",
    "correct-participant",
    "declare",
    "open",
    "trial-start",
    "trial-action",
    "trial-close",
    "evidence-add",
    "input-checkpoint-start",
    "input-fact",
    "input-checkpoint-close",
    "checkpoint",
    "evidence-resolve",
    "gate-record",
    "compare",
    "close",
    "repair",
)

#: The verbs M3A-2a Task 12 added, which record against an *open* session rather than build one.
TRIAL_VERBS = ("trial-start", "trial-action", "trial-close")

#: M3A-2b Task 16's three input-checkpoint verbs, which build the session's manifest-backed
#: inventory of the reference facts. All three write, and none takes `--confirm`: what
#: `input-checkpoint-close` closes is one record's own lifecycle, and unlike a trial an input
#: checkpoint is re-runnable by superseding it, so nothing it does becomes unrecordable.
INPUT_CHECKPOINT_VERBS = ("input-checkpoint-start", "input-fact", "input-checkpoint-close")

#: M3A-2b Task 17's six verbs: the three that record what the session's trials and evidence **mean**
#: (`checkpoint`, `evidence-resolve`, `gate-record`), the read surface over all four new record kinds
#: (`checkpoint-show`), the session's own terminal transition (`close`) and the declaring-phase
#: correction M3A-1 deferred (`correct-participant`).
TASK17_VERBS = (
    "correct-participant",
    "checkpoint",
    "evidence-resolve",
    "gate-record",
    "checkpoint-show",
    "close",
)

#: The verbs that only read, and therefore must not.
READ_ONLY_VERBS = ("evidence-show", "checkpoint-show", "verdicts", "show", "validate")


def _stdout(capsys) -> str:
    return capsys.readouterr().out


def _frozen_workspace(tmp_path: Path) -> Path:
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(root)
    return root


def _session(tmp_path: Path) -> Path:
    source = _frozen_workspace(tmp_path)
    root = tmp_path / "session"
    assert (
        cli_main.main(
            ["session", "init", "-w", str(root), "--from-frozen", str(source), "--actor", ACTOR]
        )
        == cli_main.EXIT_SUCCESS
    )
    return root


def _participant_args(identifier: str = "op-1") -> list:
    return [
        "--id",
        identifier,
        "--name",
        "Alex Operator",
        "--organization",
        "Independent Assessors Ltd",
        "--role",
        "operator",
        "--independent-of-vendor",
        "--relationship-to-sut",
        "no commercial relationship",
    ]


def _file(tmp_path: Path, name: str = "baseline.json") -> Path:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    path = incoming / name
    path.write_bytes(b'{"toolchain": "1.4.2"}')
    return path


def _ready(tmp_path: Path) -> Path:
    root = _session(tmp_path)
    cli_main.main(
        ["session", "add-participant", "-w", str(root), "--actor", ACTOR] + _participant_args()
    )
    cli_main.main(
        [
            "session",
            "declare",
            "-w",
            str(root),
            "--kind",
            "configuration-baseline",
            "--file",
            str(_file(tmp_path)),
            "--actor",
            ACTOR,
        ]
    )
    return root


#: The one instruction ref `make_open_session` builds a plan around, and therefore the one test case
#: (`tc-1`) a trial in these tests may name. The fixture's default `()` produces a plan with no test
#: cases at all, against which every `trial-start` would be `test-case-unknown`.
INSTRUCTION_REF = "ins-1"
TEST_CASE = "tc-1"
PERFORMER = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]


def _open_session(tmp_path: Path) -> Path:
    """An *open* session, reached through the shared fixture rather than assembled here.

    `_ready` above deliberately stops at `declaring`, because M3A-1's verbs are the ones that build
    a session; the trial verbs are the ones that record against a built one, and the two states are
    not interchangeable. The fixture's docstring gives the reason it is shared: a session assembled
    any other way asserts against a state no supported command sequence can reach.
    """
    return _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTION_REF,)
    )


def _open_session_with_trial(tmp_path: Path):
    """An open session carrying one `in-progress` trial, and that trial's id."""
    root = _open_session(tmp_path)
    result = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=PERFORMER, actor=ACTOR
    )
    assert result.ok, result.to_json()
    return root, result.data["trial_id"]


def _trial_argv(verb: str, root: Path, trial_id: str) -> list:
    """The shortest well-formed command line for one trial verb, `--actor` included."""
    if verb == "trial-start":
        rest = ["--test-case", TEST_CASE, "--performed-by", PERFORMER]
    elif verb == "trial-action":
        rest = [
            "--trial",
            trial_id,
            "--action",
            "open the project in the IDE",
            "--response",
            "project loaded, 0 warnings",
            "--performed-by",
            PERFORMER,
        ]
    else:
        rest = [
            "--trial",
            trial_id,
            "--final-state",
            "project closed, workspace clean",
            "--performed-by",
            PERFORMER,
            "--confirm",
        ]
    return ["session", verb, "-w", str(root), "--actor", ACTOR] + rest


def _evidence_argv(verb: str, root: Path, tmp_path: Path, trial_id=None) -> list:
    """The shortest well-formed command line for one evidence verb, `--actor` included.

    `--trial` is left off unless a trial is named, which is the point of the option being optional:
    gate evidence is session-level, and an item bound to no trial is a recordable state rather than
    an incomplete command line.
    """
    if verb == "evidence-show":
        return ["session", verb, "-w", str(root)]
    argv = [
        "session",
        verb,
        "-w",
        str(root),
        "--actor",
        ACTOR,
        "--kind",
        "exported-artifact",
        "--file",
        str(_file(tmp_path, "out.arxml")),
        "--source",
        "independent-tool",
        "--collected-by",
        PERFORMER,
    ]
    if trial_id is not None:
        argv += ["--trial", trial_id]
    return argv


#: The canonical ids the fixture bundle's `reference_input_manifest` selects, and therefore the
#: whole of what an input checkpoint in these tests must answer. Derived from the fixture rather
#: than written out: **the manifest decides what must be answered**, and a literal here would be a
#: second inventory that kept passing after the bundle changed under it.
FIXTURE_FACTS = tuple(
    canonical_id for canonical_id, _layer, _kind in _workbench_fixtures.FIXTURE_REFERENCE_FACTS
)
CANONICAL_ID = FIXTURE_FACTS[0]


def _open_session_with_input_checkpoint(tmp_path: Path, *, closed: bool = False) -> Path:
    """An open session whose input checkpoint has been started through the real verbs.

    `_open_session`'s counterpart one lifecycle further on, and shared through the same fixture for
    the same reason: a session assembled any other way asserts against a state no supported command
    sequence can reach.
    """
    return _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=closed, instruction_refs=(INSTRUCTION_REF,)
    )


def _note_intake(root: Path, tmp_path: Path, name: str = "observed.txt") -> str:
    """One `note` intake this session holds, for the evidence reference every recorded fact needs.

    Taken in through the service rather than through `session evidence-add`, because what is under
    test here is the input-checkpoint verbs and not the evidence one -- and the methodology makes an
    evidence reference an unconditional part of every recorded fact, so a fact cannot be answered
    without one.
    """
    result = evidence_service.add_evidence(
        root,
        kind="note",
        file=str(_file(tmp_path, name)),
        source="operator",
        collected_by=PERFORMER,
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return result.data["intake_id"]


def _checkpoint_argv(
    root: Path,
    *,
    trial_id: str,
    control_point,
    status: str,
    claim_type: str = "artifact-correctness",
    evidence_ids: tuple = (),
    resolution_refs: tuple = (),
    subject_artifact_digest=None,
    supersedes=None,
) -> list:
    """A well-formed `session checkpoint` command line naming exactly the citations given.

    `_task17_argv`'s `checkpoint` branch is deliberately the *shortest* well-formed line for that
    verb and carries neither `--evidence` nor `--resolution`; this is the one used where a test
    needs a checkpoint that actually cites something.
    """
    argv = [
        "session",
        "checkpoint",
        "-w",
        str(root),
        "--actor",
        ACTOR,
        "--trial",
        trial_id,
        "--control-point",
        str(control_point),
        "--status",
        status,
        "--claim-type",
        claim_type,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        PERFORMER,
    ]
    for evidence_id in evidence_ids:
        argv += ["--evidence", evidence_id]
    for resolution_ref in resolution_refs:
        argv += ["--resolution", resolution_ref]
    if subject_artifact_digest is not None:
        argv += ["--subject-artifact-digest", subject_artifact_digest]
    if supersedes is not None:
        argv += ["--supersedes", supersedes]
    return argv


def _input_checkpoint_argv(
    verb: str,
    root: Path,
    *,
    evidence_id=None,
    canonical_id: str = CANONICAL_ID,
    state: str = "exact",
) -> list:
    """The shortest well-formed command line for one input-checkpoint verb, `--actor` included.

    `--evidence` is left off when no intake is named, which is the point of the option being
    optional at the parser: "at least one evidence reference" is
    `input_checkpoint.fact_issues`' rule, reported as `input-fact-invalid`, and a parser that
    demanded one would be a second spelling of it.
    """
    argv = ["session", verb, "-w", str(root), "--actor", ACTOR]
    if verb == "input-checkpoint-start":
        return argv + ["--performed-by", PERFORMER]
    if verb == "input-checkpoint-close":
        return argv
    argv += [
        "--canonical-id",
        canonical_id,
        "--state",
        state,
        "--inspection-method",
        "read back through the SUT's model browser",
        "--expected-sut-id",
        "/SUT/" + canonical_id,
        "--recorded-by",
        PERFORMER,
    ]
    if evidence_id is not None:
        argv += ["--evidence", evidence_id]
    return argv


#: Ids of the shapes each schema pins, for a command line that must be *well-formed* while naming
#: nothing this session holds. A refusal about an id the session does not track is exit 1 and is the
#: point of these; a malformed id would be the same exit code for a different reason.
PLACEHOLDER_TRIAL = "tri-" + "0" * 32
PLACEHOLDER_CHECKPOINT = "chk-" + "0" * 32
PLACEHOLDER_INTAKE = "evi-" + "0" * 32
PLACEHOLDER_SECOND_INTAKE = "evi-" + "1" * 32

#: The gate `--gate` names in these tests, and a scope entry for it. `G1` rather than `G0` so the
#: ordinary `gates.evaluate_gate` path is what a bare command line reaches; G0's own constructor is
#: exercised where it is chosen on purpose.
GATE = "G1"
SCOPE = "uc-1/architecture/export"


def _task17_argv(
    verb: str,
    root: Path,
    *,
    trial_id: str = PLACEHOLDER_TRIAL,
    checkpoint_ref: str = PLACEHOLDER_CHECKPOINT,
    evidence_id: str = PLACEHOLDER_INTAKE,
    second_evidence_id: str = PLACEHOLDER_SECOND_INTAKE,
    control_point: str = "0",
    status: str = "Fail",
    claim_type: str = "state",
    basis: str = "unresolvable",
    confirm: bool = True,
) -> list:
    """The shortest well-formed command line for one Task 17 verb, `--actor` included.

    Well-formed and not necessarily *accepted*: every id above names something the session may not
    hold, because what this session tracks is not readable when the parser is built and every
    refusal about one is the service's (exit 1). The optional options are left off, which is the
    point of their being optional -- each one's absence is a recordable state rather than an
    incomplete command line.
    """
    argv = ["session", verb, "-w", str(root)]
    if verb == "checkpoint-show":
        return argv
    argv += ["--actor", ACTOR]
    if verb == "correct-participant":
        return argv + ["--id", PERFORMER, "--name", "Alexandra Operator"]
    if verb == "close":
        return argv + (["--confirm"] if confirm else [])
    if verb == "checkpoint":
        return argv + [
            "--trial",
            trial_id,
            "--control-point",
            control_point,
            "--status",
            status,
            "--claim-type",
            claim_type,
            "--performed-by",
            PERFORMER,
            "--recorded-by",
            PERFORMER,
        ]
    if verb == "evidence-resolve":
        return argv + [
            "--checkpoint",
            checkpoint_ref,
            "--conflict-first",
            evidence_id,
            "--conflict-second",
            second_evidence_id,
            "--basis",
            basis,
            "--rationale",
            "neither the rules nor the recorded facts settle which of the two governs",
            "--resolved-by",
            PERFORMER,
        ]
    return argv + [
        "--gate",
        GATE,
        "--not-triggered",
        "--scope",
        SCOPE,
        "--reason",
        "every checked claim rests on an authoritative source outside the conversation",
        "--evidence",
        evidence_id,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        PERFORMER,
    ]


def _compare_argv(root: Path, trial_id: str = PLACEHOLDER_TRIAL, export=None, **options) -> list:
    """A well-formed `session compare` command line: `export`'s documents, or four paths that name
    nothing. `options` replaces or adds options, and drops one given as `None`."""
    documents = {} if export is None else export._asdict()
    named = {
        "actor": ACTOR,
        "trial": trial_id,
        **{
            name: documents.get(name, f"absent-{name}")
            for name in ("candidate", "validation_record", "identity_map", "contract")
        },
        "performed_by": PERFORMER,
        **options,
    }
    argv = ["session", "compare", "-w", str(root)]
    for name, value in named.items():
        if value is not None:
            argv += ["--" + name.replace("_", "-"), str(value)]
    return argv


def _issue_codes(capsys) -> list:
    """The issue codes of the JSON payload just printed."""
    return [issue["code"] for issue in json.loads(_stdout(capsys))["issues"]]


def _files(root: Path) -> dict:
    """Every file under `root`, by relative path, for a wrote-nothing assertion."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _input_fact_action(dest: str, verb: str = "input-fact"):
    """One `argparse` action on a registered input-checkpoint parser, by `dest`."""
    parser = cli_main.build_parser()
    group_action = next(a for a in parser._subparsers._group_actions if a.choices)
    verb_action = next(
        a for a in group_action.choices["session"]._subparsers._group_actions if a.choices
    )
    return next(action for action in verb_action.choices[verb]._actions if action.dest == dest)


def _verb_action(dest: str, verb: str):
    """One `argparse` action on a registered `session` parser, by `dest`.

    `_input_fact_action`'s generalization -- same lookup, no default verb -- so the options of six
    more parsers can be inspected without a second spelling of the walk down the command tree.
    """
    return _input_fact_action(dest, verb)
