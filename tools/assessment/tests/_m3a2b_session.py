"""The recorded session and the CLI helpers that the `test_m3a2b_acceptance*.py` files share.

`conftest.py` imports the fixtures, so a test takes them by name. They are built once per process,
and a test reads them only: `_left_alone` fails the run if one changes a file. A test that has to
change a session builds its own.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Iterator

import pytest
import yaml

from tools.assessment.tests import _epb_reference_input, _epb_selection
from tools.assessment.tests._report_session import _left_alone
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    bound_plan,
    input_checkpoint_service,
    session_manifest,
)
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main

#: Who runs the *building* half -- `workspace init` through `session open --confirm`. Distinct from
#: the actor below so "each audit entry names the actor that ran its verb" is a claim with teeth
#: rather than one string repeated thirty times.
SETUP_ACTOR = "assessor@example.test"

#: Who runs the *recording* half: the nine verbs this plan added, and the trial and evidence verbs
#: M3A-2a added that they build on. An actor string, not a participant id.
OPERATOR_ACTOR = "alex.operator@example.test"

#: The participant ids the records attribute to. `op-1` performs and is held to the `operator` role;
#: `rev-1` reviews, records and resolves, and holds no `operator` role on purpose -- resolving a
#: conflict is held to no role, and a review by a second participant is what makes the recorded
#: classification the independent one.
PERFORMER = "op-1"
REVIEWER = "rev-1"

#: The use case the `g0-chat-only` SUT profile declares, and therefore the one a gate determination
#: made in this session is scoped to. Named here rather than read from the bound plan because the
#: plan of record carries no use-case list of its own -- what it carries is test case ids built from
#: it, which is what `test_the_gate_records_are_scoped_to_the_use_case_the_profile_declares` checks
#: this constant against, so a fixture profile renamed out from under this suite fails loudly.
USE_CASE = "uc-chat-only"

#: The digest of the SUT artifact the checkpoint's claim is *about*, and the one the strong item
#: binds. `RIVAL_DIGEST` is the second state of the same artifact the conflicting item describes:
#: two equally authoritative admissible items binding different digests is the whole definition of
#: the conflict `precedence` declines to settle.
SUBJECT_DIGEST = "sha256:" + "ab" * 32
RIVAL_DIGEST = "sha256:" + "cd" * 32

_OPERATOR = {
    "id": PERFORMER,
    "name": "Alex Operator",
    "organization": "Independent Assessors Ltd",
    "roles": ["operator"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}

_REVIEWER = {
    "id": REVIEWER,
    "name": "Robin Reviewer",
    "organization": "Independent Assessors Ltd",
    "roles": ["reviewer"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "none",
    },
}

#: The name `add-participant` recorded before the correction, and the one `correct-participant`
#: replaced it with. A typo is the whole reason the verb exists, and correcting it before `open` is
#: the only correction there is.
MISTYPED_NAME = "Alex Opeartor"


def _cli(*argv: str) -> int:
    return cli_main.main(list(argv))


def _run(*argv: str) -> tuple[int, dict]:
    """Run one CLI command with `--format json` and return its exit code and parsed payload.

    Captured with `redirect_stdout` rather than through `capsys`, because the whole sequence runs
    once in a session-scoped fixture and pytest's capture fixtures are function-scoped. What is read
    back is exactly what a caller piping the CLI into `jq` would get.
    """
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        exit_code = cli_main.main(list(argv) + ["--format", "json"])
    return exit_code, json.loads(stream.getvalue())


def _ok(*argv: str) -> dict:
    exit_code, payload = _run(*argv)
    assert exit_code == 0, json.dumps(payload, indent=2)
    return payload["data"]


def _layout(session_root: Path):
    return session_manifest._load_layout(session_root)


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


@pytest.fixture(scope="session")
def source_docs_dir(tmp_path_factory) -> Iterator[Path]:
    """The raw-mode `--source-docs-dir` tree for the committed EPB reference.

    Built here rather than imported, for `test_m3a1_acceptance.py`'s stated reason: reaching into
    another acceptance suite's fixtures would couple two suites that are meant to be able to fail
    independently. The documents are loaded here, because `epb_source_docs` is module-scoped and a
    session-scoped fixture cannot take it.
    """
    source_docs = _epb_reference_input.load_source_docs()
    directory = tmp_path_factory.mktemp("m3a2b-source-docs")
    for source_path, document in source_docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({name: name for name in source_docs}, indent=2), encoding="utf-8"
    )
    yield from _left_alone(directory, directory)


def _freeze_a_plan_of_record(workspace_root: Path, source_docs_dir: Path) -> None:
    """`workspace init` through `plan freeze --confirm` against the **real** EPB reference."""
    profile = _epb_selection.SUT_PROFILES_DIR / "g0-chat-only.yaml"
    assert _cli("workspace", "init", "-w", str(workspace_root), "--actor", SETUP_ACTOR) == 0
    assert (
        _cli(
            "intake",
            "import-profile",
            "-w",
            str(workspace_root),
            "--profile",
            str(profile),
            "--actor",
            SETUP_ACTOR,
        )
        == 0
    )
    assert (
        _cli(
            "intake",
            "import-reference",
            "-w",
            str(workspace_root),
            "--fact-manifest",
            str(_epb_selection.MANIFEST_PATH),
            "--rpc",
            str(_epb_selection.RPC_PATH),
            "--source-docs-dir",
            str(source_docs_dir),
            "--actor",
            SETUP_ACTOR,
        )
        == 0
    )
    assert _cli("plan", "build", "-w", str(workspace_root), "--actor", SETUP_ACTOR) == 0
    for verb in ("review", "freeze"):
        assert (
            _cli("plan", verb, "-w", str(workspace_root), "--actor", SETUP_ACTOR, "--confirm") == 0
        ), verb


@pytest.fixture(scope="session")
def recorded_session(tmp_path_factory, source_docs_dir) -> Iterator[dict]:
    """The whole documented sequence, run once through the CLI, and what it produced.

    The returned mapping carries the two roots, the ids the tests' assertions name, the payloads of
    the writing verbs, the refusals captured *mid-sequence* against the real session (with whether
    each wrote anything), and every file the assessor authored and handed over by `--file`.
    """
    base = tmp_path_factory.mktemp("m3a2b-acceptance")
    workspace_root = base / "ws"
    session_root = base / "session"
    supplied = base / "supplied"
    supplied.mkdir()
    refusals: dict[str, dict] = {}
    wrote_nothing: dict[str, bool] = {}

    def refused(code: str, *argv: str) -> None:
        """Run a command that must refuse, mid-sequence, against the **real** session.

        "Nothing was written" is a claim about the session at the moment an assessor would actually
        make the mistake, which is why every one of these runs here rather than in a test of its
        own -- `test_m3a2a_acceptance.py`'s treatment of the unconfirmed `trial-close`.
        """
        before = _fingerprint(session_root)
        exit_code, payload = _run(*argv)
        assert exit_code == cli_main.EXIT_ISSUE, json.dumps(payload, indent=2)
        assert code in _codes(payload), json.dumps(payload, indent=2)
        refusals[code] = payload
        wrote_nothing[code] = _fingerprint(session_root) == before

    _freeze_a_plan_of_record(workspace_root, source_docs_dir)

    # -- the session, up to `open --confirm` -------------------------------------------------
    assert (
        _cli(
            "session",
            "init",
            "-w",
            str(session_root),
            "--from-frozen",
            str(workspace_root),
            "--actor",
            SETUP_ACTOR,
        )
        == 0
    )
    for participant in (_OPERATOR, _REVIEWER):
        # The operator's name is entered wrong on purpose: `correct-participant` is the contract
        # M3A-1 deferred and M3A-2a inherited, and it is only demonstrated by a session that
        # actually had something to correct.
        name = MISTYPED_NAME if participant["id"] == PERFORMER else participant["name"]
        assert (
            _cli(
                "session",
                "add-participant",
                "-w",
                str(session_root),
                "--actor",
                SETUP_ACTOR,
                "--id",
                participant["id"],
                "--name",
                name,
                "--organization",
                participant["organization"],
                "--role",
                participant["roles"][0],
                "--independent-of-vendor",
                "--relationship-to-sut",
                participant["declared_independence"]["relationship_to_sut"],
            )
            == 0
        ), participant["id"]

    session = ["session", "-w", str(session_root)]
    refused(
        "participant-correction-empty",
        *session,
        "correct-participant",
        "--id",
        PERFORMER,
        "--actor",
        SETUP_ACTOR,
    )
    correction = _ok(
        *session,
        "correct-participant",
        "--id",
        PERFORMER,
        "--name",
        _OPERATOR["name"],
        "--actor",
        SETUP_ACTOR,
    )

    baseline = supplied / "configuration-baseline.json"
    baseline.write_text('{"toolchain": "epb-fixture"}', encoding="utf-8")
    assert (
        _cli(
            "session",
            "declare",
            "-w",
            str(session_root),
            "--kind",
            "configuration-baseline",
            "--file",
            str(baseline),
            "--actor",
            SETUP_ACTOR,
        )
        == 0
    )

    # One instruction set per ref the **real** plan's test cases name, read from the bound plan of
    # record rather than hard-coded -- `test_m3a1_acceptance.py`'s reason, and the same coupling
    # between a scope-resolved EPB plan and `session open`'s completeness check.
    required = bound_plan.required_instruction_refs(_layout(session_root))
    assert required, "the EPB plan of record names no developer instructions to declare"
    instruction_files = []
    for index, ref in enumerate(required, 1):
        instructions = supplied / f"developer-instructions-{index}.md"
        instructions.write_text(f"# instructions answering {ref}\n", encoding="utf-8")
        instruction_files.append(instructions)
        assert (
            _cli(
                "session",
                "declare",
                "-w",
                str(session_root),
                "--kind",
                "developer-instructions",
                "--ref",
                ref,
                "--file",
                str(instructions),
                "--actor",
                SETUP_ACTOR,
            )
            == 0
        ), ref

    assert (
        _cli("session", "open", "-w", str(session_root), "--actor", SETUP_ACTOR, "--confirm") == 0
    )

    # -- the input checkpoint: the manifest decides what must be answered ---------------------
    started = _ok(
        *session, "input-checkpoint-start", "--performed-by", PERFORMER, "--actor", OPERATOR_ACTOR
    )

    # One note intake, taken in before the trial exists, so it is session-level: the methodology
    # makes an evidence reference an unconditional part of every recorded fact, and this is also the
    # item G0's determination -- which is about the SUT's operator-invocable surface rather than
    # about any test case -- rests on.
    inspection_note = supplied / "input-checkpoint-inspection.md"
    inspection_note.write_text(
        "# input checkpoint\n\nEach selected fact was read back through the SUT's model browser.\n",
        encoding="utf-8",
    )
    note_intake = _ok(
        *session,
        "evidence-add",
        "--kind",
        "note",
        "--file",
        str(inspection_note),
        "--source",
        "operator",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["intake_id"]

    manifest = bound_plan.read_bound_artifact(
        _layout(session_root), input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
    )
    canonical_ids = [fact["canonical_id"] for fact in manifest["selected_facts"]]
    assert len(canonical_ids) > 2, "the EPB manifest selects too few facts to answer three ways"
    # Three of M1's four frozen states, so the derived consequences are both non-trivial: a
    # `missing` fact is a preparation `Fail` and an `uninspectable` one leaves dependent tests
    # `Blocked`. `accepted-lossy` is unreachable here and deliberately so -- it requires a
    # limitation the bundle declared before scope freeze, and the real EPB bundle declares none;
    # `test_an_accepted_lossy_fact_requires_a_limitation_the_frozen_bundle_declared` reaches it
    # against a bundle that does.
    states = {canonical_ids[0]: "missing", canonical_ids[1]: "uninspectable"}
    for canonical_id in canonical_ids:
        assert (
            _cli(
                "session",
                "-w",
                str(session_root),
                "input-fact",
                "--canonical-id",
                canonical_id,
                "--state",
                states.get(canonical_id, "exact"),
                "--expected-sut-id",
                "/SUT/" + canonical_id.replace(":", "/"),
                "--inspection-method",
                "read back through the SUT's model browser",
                "--evidence",
                note_intake,
                "--recorded-by",
                PERFORMER,
                "--actor",
                OPERATOR_ACTOR,
            )
            == 0
        ), canonical_id
    input_closed = _ok(*session, "input-checkpoint-close", "--actor", OPERATOR_ACTOR)

    # -- the trial ---------------------------------------------------------------------------
    plan_of_record = bound_plan.read_bound_artifact(_layout(session_root), "assessment_plan")
    test_case = plan_of_record["test_cases"][0]
    test_case_ref = test_case["id"]
    control_points = list(test_case["control_points"])
    assert len(control_points) >= 2, "the EPB test case declares too few control points"

    trial_id = _ok(
        *session,
        "trial-start",
        "--test-case",
        test_case_ref,
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["trial_id"]

    _ok(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        "open the seeded-invalid project in the SUT",
        "--response",
        "project loaded, one diagnostic in the console",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )

    # Two equally authoritative items, independently obtained, bound to the same trial, naming two
    # different digests for the artifact the claim is about: the conflict the rules record and
    # decline to settle.
    conflicting = []
    for name, digest in (("validator-a.json", SUBJECT_DIGEST), ("validator-b.json", RIVAL_DIGEST)):
        report = supplied / name
        report.write_text(f'{{"validator": "{name}"}}\n', encoding="utf-8")
        conflicting.append(
            _ok(
                *session,
                "evidence-add",
                "--kind",
                "report",
                "--file",
                str(report),
                "--source",
                "independent-tool",
                "--collected-by",
                PERFORMER,
                "--actor",
                OPERATOR_ACTOR,
                "--trial",
                trial_id,
                "--artifact-digest",
                digest,
            )["intake_id"]
        )
    subject_intake, rival_intake = conflicting

    _ok(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        "invoke the documented chat-generate path and capture the diagnostic",
        "--response",
        "the path terminated with a diagnostic and produced no artifact",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        subject_intake,
        "--evidence",
        rival_intake,
    )

    trial_closed = _ok(
        *session,
        "trial-close",
        "--trial",
        trial_id,
        "--final-state",
        "no artifact was produced; the workspace is unchanged",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--deviation",
        "step 3 of the instructions names a menu item this build does not carry",
        "--reviewed-by",
        REVIEWER,
        "--execution-independent",
        "--confirm",
    )

    # -- the control-point outcome, the conflict, and the re-record ---------------------------
    blocked_argv = [
        *session,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "0",
        "--claim-type",
        "artifact-correctness",
        "--subject-artifact-digest",
        SUBJECT_DIGEST,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        subject_intake,
        "--evidence",
        rival_intake,
    ]
    refused("checkpoint-conflict-unresolved", *blocked_argv, "--status", "Pass")
    blocked = _ok(
        *blocked_argv,
        "--status",
        "Blocked",
        "--note",
        "two independent validators disagree about the artifact under test",
    )
    blocked_id = blocked["checkpoint_record_id"]

    resolution = _ok(
        *session,
        "evidence-resolve",
        "--checkpoint",
        blocked_id,
        "--conflict-first",
        subject_intake,
        "--conflict-second",
        rival_intake,
        "--basis",
        "subject-mismatch",
        "--governing",
        subject_intake,
        "--rationale",
        "the two reports describe two states of the artifact; the claim is about the first",
        "--resolved-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )

    # Evidence collected **against the recorded checkpoint** -- the one flow
    # `binding.checkpoint_ref` exists for, and the reason the re-record can cite it: the `chk-` id
    # is minted at record time and cannot be named before it exists.
    recheck = supplied / "recheck.json"
    recheck.write_text('{"validator": "recheck", "subject": "first state"}\n', encoding="utf-8")
    recheck_intake = _ok(
        *session,
        "evidence-add",
        "--kind",
        "report",
        "--file",
        str(recheck),
        "--source",
        "independent-tool",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--trial",
        trial_id,
        "--checkpoint",
        blocked_id,
    )["intake_id"]

    passed = _ok(
        *blocked_argv,
        "--status",
        "Pass",
        "--evidence",
        recheck_intake,
        "--resolution",
        resolution["resolution_id"],
        "--supersedes",
        blocked_id,
    )

    second_point = _ok(
        *session,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "1",
        "--status",
        "Fail",
        "--claim-type",
        "operation-executed",
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
        "--note",
        "the path terminated without producing an artifact, as the control point expects",
    )

    # -- the gate determinations -------------------------------------------------------------
    g0 = _ok(
        *session,
        "gate-record",
        "--gate",
        "G0",
        "--not-triggered",
        "--scope",
        USE_CASE + "/behavior/generate",
        "--reason",
        "the documented no-LLM path was invoked with the assistant services unavailable",
        "--evidence",
        note_intake,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )
    g4 = _ok(
        *session,
        "gate-record",
        "--gate",
        "G4",
        "--triggered",
        "--scope",
        USE_CASE + "/behavior/generate",
        "--reason",
        "the SUT offers no export of the generated behavior model for inspection",
        "--evidence",
        subject_intake,
        "--checkpoint",
        passed["checkpoint_record_id"],
        "--dependent-test",
        test_case_ref,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
        "--reviewed-by",
        REVIEWER,
        "--execution-independent",
    )

    # -- the close ---------------------------------------------------------------------------
    refused("confirmation-required", *session, "close", "--actor", OPERATOR_ACTOR)
    # Only G0 and G4 were recorded, so a bare --confirm is told which gates are still owed.
    refused("gates-outstanding", *session, "close", "--actor", OPERATOR_ACTOR, "--confirm")
    closed = _ok(
        *session, "close", "--actor", OPERATOR_ACTOR, "--confirm", "--accept-outstanding-gates"
    )

    # And `closed` is terminal in the one direction that matters: every recording verb refuses.
    refused(
        "session-closed",
        *session,
        "trial-start",
        "--test-case",
        test_case_ref,
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )

    recorded = {
        "workspace_root": workspace_root,
        "session_root": session_root,
        "required": required,
        "canonical_ids": canonical_ids,
        "states": states,
        "test_case_ref": test_case_ref,
        "control_points": control_points,
        "trial_id": trial_id,
        "note_intake": note_intake,
        "subject_intake": subject_intake,
        "rival_intake": rival_intake,
        "recheck_intake": recheck_intake,
        "input_checkpoint_id": started["input_checkpoint_id"],
        "blocked_id": blocked_id,
        "passed_id": passed["checkpoint_record_id"],
        "second_point_id": second_point["checkpoint_record_id"],
        "resolution_id": resolution["resolution_id"],
        "gate_records": (g0["gate_record_id"], g4["gate_record_id"]),
        "writes": (
            correction,
            started,
            input_closed,
            trial_closed,
            blocked,
            resolution,
            passed,
            second_point,
            g0,
            g4,
            closed,
        ),
        "input_closed": input_closed,
        "blocked": blocked,
        "passed": passed,
        "resolution": resolution,
        "g0": g0,
        "g4": g4,
        "closed": closed,
        "refusals": refusals,
        "wrote_nothing": wrote_nothing,
        "supplied": (
            baseline,
            inspection_note,
            supplied / "validator-a.json",
            supplied / "validator-b.json",
            recheck,
        )
        + tuple(instruction_files),
    }
    yield from _left_alone(recorded, base)
