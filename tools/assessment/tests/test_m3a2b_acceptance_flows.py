"""M3A-2b acceptance suite: one record contract for a manual and a driver-style flow, and every
issue code the plan adds, reached from the CLI -- claims 5 and 6 of `test_m3a2b_acceptance.py`.

`make_open_session` and its two M3A-2b counterparts build the sessions these tests need, per their
own docstrings' reason; the refusals of the documented sequence itself come from `recorded_session`.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._m3a2b_session import (
    _OPERATOR,
    _REVIEWER,
    OPERATOR_ACTOR,
    PERFORMER,
    REVIEWER,
    RIVAL_DIGEST,
    SETUP_ACTOR,
    SUBJECT_DIGEST,
    USE_CASE,
    _codes,
    _ok,
    _run,
)
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    evidence_service,
    session_manifest,
    trial_records,
)
from tools.assessment.workbench.cli import main as cli_main

#: Every issue code this milestone adds. The `*-invalid` / `*-session-mismatch` pairs the four
#: record readers mint (`input-checkpoint-invalid`, `checkpoint-session-mismatch`, ...) are **not**
#: here: each is a fail-closed guard over a document edited out of band, and no supported workflow
#: hand-edits a machine-readable artifact -- so no command sequence produces one, and each is
#: asserted by the service suites that build the damaged document on purpose.
PLAN_ISSUE_CODES = (
    "input-checkpoint-missing",
    "input-checkpoint-exists",
    "input-checkpoint-closed",
    "input-checkpoint-in-progress",
    "input-checkpoint-incomplete",
    "input-fact-unknown",
    "input-fact-invalid",
    "input-fact-tolerance-invalid",
    "checkpoint-unknown",
    "control-point-unknown",
    "checkpoint-conflict-unresolved",
    "checkpoint-ungoverned",
    "checkpoint-blocked-by-resolution",
    "checkpoint-subject-mismatch",
    "checkpoint-missing",
    "checkpoint-exists",
    "resolution-unknown",
    "resolution-checkpoint-mismatch",
    "resolution-subject-mismatch",
    "conflict-not-unresolved",
    "resolution-basis-unsupported",
    "gate-invalid",
    "trial-in-progress",
    "session-closed",
    "participant-correction-empty",
)

#: What `_structural` erases so two runs of one command sequence can be compared. Ids are minted per
#: run, content hashes are taken over documents carrying those ids, timestamps are wall-clock, and a
#: locator is the path an artifact was handed over from -- none of the four is part of the *record
#: contract*, and all four differ between any two runs of anything.
#: Bounded by lookarounds rather than by `\b`, because a minted id appears *inside* a tracked
#: object's name as often as it appears alone -- `evidence-evi-<32 hex>_bytes` has a word character
#: on each side of the part that is minted, and a `\b` would leave exactly those unnormalized.
_MINTED_ID = re.compile(r"(?<![0-9A-Za-z_])[a-z]{2,4}-[0-9a-f]{32}(?![0-9a-f])")
_DIGEST = re.compile(r"\bsha256:[0-9a-f]{64}\b")
_INSTANT = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def _unknown(prefix: str) -> str:
    """An id of the right shape that no session tracks.

    The *shape* is the schema's rule and the *existence* is the service's, which is exactly what a
    citation of one has to reach: a malformed id would be refused for being malformed and would
    never get as far as the question this suite is asking.
    """
    return prefix + uuid.uuid4().hex


# --------------------------------------------------------------------------
# One record contract, a manual flow and a driver-style one
# --------------------------------------------------------------------------


def _structural(node, run_root: Path):
    """One committed document with everything that cannot be equal between two runs erased.

    Ids are minted per run, content hashes are taken over documents carrying those ids, timestamps
    are wall-clock and a locator is the path an artifact was handed over from. None of the four is
    part of the **record contract**; what is left is the shape, the field names, and every value an
    assessor actually stated.
    """
    if isinstance(node, dict):
        return {key: _structural(value, run_root) for key, value in sorted(node.items())}
    if isinstance(node, list):
        return [_structural(value, run_root) for value in node]
    if isinstance(node, str):
        text = node.replace(str(run_root), "<run>")
        text = _DIGEST.sub("<digest>", text)
        text = _MINTED_ID.sub("<id>", text)
        return _INSTANT.sub("<instant>", text)
    return node


def _without_action_text(documents):
    """The same documents with the recorded action and response replaced by a placeholder.

    Named rather than dropped: a contract that stopped carrying what the operator did would be a
    different contract, so what the comparison allows for is that the *text* differs and nothing
    else -- which is exactly the difference between a manual and a driver-style flow.
    """
    return [
        {
            key: (
                [
                    {
                        field: ("<text>" if field in ("action", "response") else value)
                        for field, value in entry.items()
                    }
                    for entry in item
                ]
                if key == "actions"
                else item
            )
            for key, item in document.items()
        }
        for document in documents
    ]


def _drive_one_flow(parent: Path, *, action: str, response: str) -> list[dict]:
    """One complete session, driven through the CLI, as the structural shape of what it committed.

    The command sequence is identical between callers; only `action` and `response` differ, which is
    exactly the difference between an operator working the SUT by hand and one driving it through a
    harness. The methodology's own claim is that one record contract carries both, and the way to
    assert it is to run both and compare what each left behind.
    """
    parent.mkdir(parents=True, exist_ok=True)
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        parent,
        actor=SETUP_ACTOR,
        closed=True,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    session = ["session", "-w", str(root)]
    supplied = parent / "supplied"
    supplied.mkdir(exist_ok=True)
    artifact = supplied / "result.json"
    artifact.write_text('{"result": "recorded"}\n', encoding="utf-8")

    trial_id = _ok(
        *session,
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["trial_id"]
    intake_id = _ok(
        *session,
        "evidence-add",
        "--kind",
        "report",
        "--file",
        str(artifact),
        "--source",
        "independent-tool",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--trial",
        trial_id,
        "--artifact-digest",
        SUBJECT_DIGEST,
    )["intake_id"]
    _ok(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        action,
        "--response",
        response,
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        intake_id,
    )
    _ok(
        *session,
        "trial-close",
        "--trial",
        trial_id,
        "--final-state",
        "the run finished and the workspace is clean",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--confirm",
    )
    for index in range(len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)):
        _ok(
            *session,
            "checkpoint",
            "--trial",
            trial_id,
            "--control-point",
            str(index),
            "--status",
            "Pass",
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
            intake_id,
        )
    _ok(
        *session,
        "gate-record",
        "--gate",
        "G1",
        "--not-triggered",
        "--scope",
        USE_CASE + "/architecture/export",
        "--reason",
        "every authoritative fact was read from the versioned project",
        "--evidence",
        intake_id,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )
    _ok(*session, "close", "--actor", OPERATOR_ACTOR, "--confirm")

    layout = session_manifest._load_layout(root)
    documents = (
        list(checkpoint_records.load_input_checkpoints(layout))
        + list(trial_records.load_trials(layout))
        + list(checkpoint_records.load_checkpoints(layout))
        + list(checkpoint_records.load_gate_records(layout))
        + list(evidence_service.load_intakes(layout))
    )
    # Normalized against `parent` rather than against the session root: an intake's locator is the
    # path the artifact was handed over from, which is always outside the session.
    shaped = [_structural(document, parent) for document in documents]
    return sorted(shaped, key=lambda document: json.dumps(document, sort_keys=True))


def test_one_record_contract_represents_a_manual_and_a_driver_style_flow(tmp_path):
    manual = _drive_one_flow(
        tmp_path / "manual",
        action="click Export in the File menu and accept the default path",
        response="a dialog reported the export completed",
    )
    driver = _drive_one_flow(
        tmp_path / "driver",
        action="invoke exportModel() through the automation API with the default path",
        response="the API returned exit status 0",
    )

    assert _without_action_text(manual) == _without_action_text(driver)
    # And non-vacuously: the two runs really did record different action text, so the equality above
    # is a claim about the record contract rather than about two identical command lines.
    assert manual != driver


# --------------------------------------------------------------------------
# Every issue code this plan adds is reachable from the CLI
# --------------------------------------------------------------------------


def test_an_accepted_lossy_fact_requires_a_limitation_the_frozen_bundle_declared(tmp_path):
    """The one input-checkpoint state the EPB sequence of `recorded_session` cannot reach.

    `accepted-lossy` is valid only when the loss and tolerance were declared before scope freeze,
    and the real EPB bundle declares no `coverage_gaps` at all -- which is a fact about that
    reference, not a gap in the rule. The fixture bundle declares three, two of them sharing one
    claim pair on purpose, so this is where the rule is exercised: the pair is verified against the
    frozen manifest, and **every** matching gap's reason is copied into the record verbatim.
    """
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path,
        actor=SETUP_ACTOR,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    session = ["session", "-w", str(root)]
    note = tmp_path / "note.md"
    note.write_text("# inspected\n", encoding="utf-8")
    intake_id = _ok(
        *session,
        "evidence-add",
        "--kind",
        "note",
        "--file",
        str(note),
        "--source",
        "operator",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["intake_id"]
    canonical_id = _workbench_fixtures.FIXTURE_REFERENCE_FACTS[1][0]
    layer, operation = _workbench_fixtures.FIXTURE_COVERAGE_GAPS[0][:2]

    fact = _ok(
        *session,
        "input-fact",
        "--canonical-id",
        canonical_id,
        "--state",
        "accepted-lossy",
        "--tolerance-claim",
        f"{layer}/{operation}",
        "--mapping-rule",
        "canonical-with-developer-mapping",
        "--inspection-method",
        "compared the exported model against the reference",
        "--evidence",
        intake_id,
        "--recorded-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["fact"]

    assert fact["tolerance_claim"] == {"layer": layer, "operation": operation}
    # Both gaps sharing the pair, verbatim and in manifest order: the frozen `coverage_gap` shape
    # carries no id, so a reader has to be shown the ambiguity rather than a precision the contract
    # cannot express.
    assert fact["tolerance_reasons"] == [
        reason
        for gap_layer, gap_operation, reason in _workbench_fixtures.FIXTURE_COVERAGE_GAPS
        if (gap_layer, gap_operation) == (layer, operation)
    ]
    assert len(fact["tolerance_reasons"]) == 2


def test_every_issue_code_this_plan_adds_is_reachable_from_the_cli(tmp_path, recorded_session):
    """Each of the new codes, produced by a real command line.

    A code nothing can reach is a contract that does not exist, and one that writes on the way out
    is not a refusal -- so every case below asserts the store is byte-identical across it. Three of
    the codes come from the EPB sequence itself: they are refusals of the *documented* flow, and
    re-staging them here would assert them against a session no operator reaches by typing.
    """
    reached: dict[str, dict] = {
        code: recorded_session["refusals"][code]
        for code in (
            "checkpoint-conflict-unresolved",
            "session-closed",
            "participant-correction-empty",
        )
    }
    for code in reached:
        assert recorded_session["wrote_nothing"][code], code

    def refuse(root: Path, code: str, *argv: str) -> dict:
        before = _fingerprint(root)
        exit_code, payload = _run(*argv)
        assert exit_code == cli_main.EXIT_ISSUE, json.dumps(payload, indent=2)
        assert code in _codes(payload), json.dumps(payload, indent=2)
        assert _fingerprint(root) == before, code
        reached[code] = payload
        return payload

    fixture_facts = [entry[0] for entry in _workbench_fixtures.FIXTURE_REFERENCE_FACTS]
    common = dict(
        actor=SETUP_ACTOR,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    supplied = tmp_path / "supplied"
    supplied.mkdir()
    note = supplied / "note.md"
    note.write_text("# inspected\n", encoding="utf-8")

    # -- a session with no input checkpoint yet ----------------------------------------------
    fresh = _workbench_fixtures.make_open_session(tmp_path / "fresh", **common)
    fresh_session = ["session", "-w", str(fresh)]
    fact_argv = [
        "--canonical-id",
        fixture_facts[0],
        "--state",
        "exact",
        "--inspection-method",
        "read back through the model browser",
        "--expected-sut-id",
        "/SUT/one",
        "--recorded-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    ]
    refuse(fresh, "input-checkpoint-missing", *fresh_session, "input-fact", *fact_argv)
    _ok(
        *fresh_session,
        "input-checkpoint-start",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    refuse(
        fresh,
        "input-checkpoint-exists",
        *fresh_session,
        "input-checkpoint-start",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    refuse(
        fresh,
        "input-checkpoint-incomplete",
        *fresh_session,
        "input-checkpoint-close",
        "--actor",
        OPERATOR_ACTOR,
    )
    fresh_intake = _ok(
        *fresh_session,
        "evidence-add",
        "--kind",
        "note",
        "--file",
        str(note),
        "--source",
        "operator",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["intake_id"]
    refuse(
        fresh,
        "input-fact-unknown",
        *fresh_session,
        "input-fact",
        "--canonical-id",
        "no-such-fact",
        "--state",
        "exact",
        "--inspection-method",
        "looked",
        "--expected-sut-id",
        "/SUT/x",
        "--evidence",
        fresh_intake,
        "--recorded-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    # No `--evidence`: the methodology makes an evidence reference an unconditional part of the
    # record, `exact` included.
    refuse(fresh, "input-fact-invalid", *fresh_session, "input-fact", *fact_argv)
    refuse(
        fresh,
        "input-fact-tolerance-invalid",
        *fresh_session,
        "input-fact",
        "--canonical-id",
        fixture_facts[0],
        "--state",
        "accepted-lossy",
        "--inspection-method",
        "compared against the reference",
        "--expected-sut-id",
        "/SUT/one",
        "--evidence",
        fresh_intake,
        "--recorded-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    refuse(
        fresh,
        "input-checkpoint-in-progress",
        *fresh_session,
        "close",
        "--actor",
        OPERATOR_ACTOR,
        "--confirm",
    )

    # -- a session whose inventory is closed, with a trial to open and close ------------------
    open_trial = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path / "open-trial", closed=True, **common
    )
    open_session = ["session", "-w", str(open_trial)]
    refuse(
        open_trial,
        "input-checkpoint-closed",
        *open_session,
        "input-fact",
        "--canonical-id",
        fixture_facts[0],
        "--state",
        "exact",
        "--inspection-method",
        "looked",
        "--expected-sut-id",
        "/SUT/one",
        "--evidence",
        _ok(*open_session, "evidence-show")["evidence"][0]["intake_id"],
        "--recorded-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    open_trial_id = _ok(
        *open_session,
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["trial_id"]
    refuse(
        open_trial,
        "trial-in-progress",
        *open_session,
        "close",
        "--actor",
        OPERATOR_ACTOR,
        "--confirm",
    )
    _ok(
        *open_session,
        "trial-close",
        "--trial",
        open_trial_id,
        "--final-state",
        "nothing was attempted",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--confirm",
    )
    refuse(
        open_trial,
        "checkpoint-missing",
        *open_session,
        "close",
        "--actor",
        OPERATOR_ACTOR,
        "--confirm",
    )

    # -- a session carrying a seeded conflict ------------------------------------------------
    conflict_root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path / "conflict", closed=True, **common
    )
    conflict = ["session", "-w", str(conflict_root)]
    trial_id = _ok(
        *conflict,
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )["trial_id"]
    intakes = []
    for name, digest in (("first.json", SUBJECT_DIGEST), ("second.json", RIVAL_DIGEST)):
        report = supplied / name
        report.write_text(f'{{"report": "{name}"}}\n', encoding="utf-8")
        intakes.append(
            _ok(
                *conflict,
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
    first, second = intakes
    checkpoint_argv = [
        *conflict,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "0",
        "--claim-type",
        "artifact-correctness",
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    ]
    refuse(
        conflict_root,
        "control-point-unknown",
        *conflict,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "99",
        "--status",
        "Fail",
        "--claim-type",
        "state",
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )
    refuse(
        conflict_root,
        "checkpoint-unknown",
        *conflict,
        "evidence-add",
        "--kind",
        "note",
        "--file",
        str(note),
        "--source",
        "operator",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--checkpoint",
        _unknown(assessment_session.CHECKPOINT_ID_PREFIX),
    )
    refuse(
        conflict_root,
        "resolution-unknown",
        *checkpoint_argv,
        "--status",
        "Fail",
        "--resolution",
        _unknown(assessment_session.RESOLUTION_ID_PREFIX),
    )
    # A pass no admissible evidence governs is a pass by assertion with extra steps.
    refuse(conflict_root, "checkpoint-ungoverned", *checkpoint_argv, "--status", "Pass")
    refuse(
        conflict_root,
        "gate-invalid",
        *conflict,
        "gate-record",
        "--gate",
        "G1",
        "--not-triggered",
        "--reason",
        "nothing was checked",
        "--evidence",
        first,
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )

    blocked = _ok(
        *checkpoint_argv,
        "--status",
        "Blocked",
        "--subject-artifact-digest",
        SUBJECT_DIGEST,
        "--evidence",
        first,
        "--evidence",
        second,
    )["checkpoint_record_id"]
    refuse(
        conflict_root,
        "conflict-not-unresolved",
        *conflict,
        "evidence-resolve",
        "--checkpoint",
        blocked,
        "--conflict-first",
        first,
        "--conflict-second",
        first,
        "--basis",
        "unresolvable",
        "--rationale",
        "nothing settles it",
        "--resolved-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )

    # A second record, of the *other* control point, carrying no subject digest -- so a
    # `subject-mismatch` resolution against it has nothing on the record to be checked against.
    subjectless = _ok(
        *conflict,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "1",
        "--status",
        "Blocked",
        "--claim-type",
        "artifact-correctness",
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        first,
        "--evidence",
        second,
    )["checkpoint_record_id"]
    refuse(
        conflict_root,
        "resolution-basis-unsupported",
        *conflict,
        "evidence-resolve",
        "--checkpoint",
        subjectless,
        "--conflict-first",
        first,
        "--conflict-second",
        second,
        "--basis",
        "subject-mismatch",
        "--governing",
        first,
        "--rationale",
        "the claim is about the first state",
        "--resolved-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )

    unresolvable = _ok(
        *conflict,
        "evidence-resolve",
        "--checkpoint",
        blocked,
        "--conflict-first",
        first,
        "--conflict-second",
        second,
        "--basis",
        "unresolvable",
        "--rationale",
        "neither the rules nor the recorded facts settle which state is the subject",
        "--resolved-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )["resolution_id"]
    refuse(
        conflict_root,
        "checkpoint-blocked-by-resolution",
        *checkpoint_argv,
        "--status",
        "Fail",
        "--subject-artifact-digest",
        SUBJECT_DIGEST,
        "--evidence",
        first,
        "--evidence",
        second,
        "--resolution",
        unresolvable,
        "--supersedes",
        blocked,
    )

    # -- one control point, one current outcome, and a ruling that travels no further ---------
    #
    # `blocked` still stands over control point 0 and nothing supersedes it, so a second answer to
    # it is the state `checkpoint-exists` exists for.
    refuse(conflict_root, "checkpoint-exists", *checkpoint_argv, "--status", "Fail")

    # `unresolvable` was recorded against `blocked`. A correction of the **other** control point
    # neither is it nor supersedes it, so citing that ruling there is the transplant across
    # outcomes.
    refuse(
        conflict_root,
        "resolution-checkpoint-mismatch",
        *conflict,
        "checkpoint",
        "--trial",
        trial_id,
        "--control-point",
        "1",
        "--status",
        "Blocked",
        "--claim-type",
        "artifact-correctness",
        "--performed-by",
        PERFORMER,
        "--recorded-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        first,
        "--evidence",
        second,
        "--resolution",
        unresolvable,
        "--supersedes",
        subjectless,
    )

    # And the transplant *within* one outcome: a `subject-mismatch` ruling verified against
    # `blocked`'s own subject digest, cited by a correction of that same control point which
    # declares its claim is about the rival state instead.
    mismatch = _ok(
        *conflict,
        "evidence-resolve",
        "--checkpoint",
        blocked,
        "--conflict-first",
        first,
        "--conflict-second",
        second,
        "--basis",
        "subject-mismatch",
        "--governing",
        first,
        "--rationale",
        "the claim is about the state the first report describes",
        "--resolved-by",
        REVIEWER,
        "--actor",
        OPERATOR_ACTOR,
    )["resolution_id"]
    refuse(
        conflict_root,
        "resolution-subject-mismatch",
        *checkpoint_argv,
        "--status",
        "Pass",
        "--subject-artifact-digest",
        RIVAL_DIGEST,
        "--evidence",
        first,
        "--evidence",
        second,
        "--resolution",
        mismatch,
        "--supersedes",
        blocked,
    )

    # And the same transplant one level down, where the *evidence* is the thing about another
    # state: a pass that says its claim is about the rival digest, resting on the item bound to the
    # subject one. Nothing conflicts -- a single item cannot conflict with itself -- so only the
    # binding of evidence to the record's own subject catches it.
    refuse(
        conflict_root,
        "checkpoint-subject-mismatch",
        *checkpoint_argv,
        "--status",
        "Pass",
        "--subject-artifact-digest",
        RIVAL_DIGEST,
        "--evidence",
        first,
        "--supersedes",
        blocked,
    )

    assert sorted(reached) == sorted(PLAN_ISSUE_CODES)
    # Each is a **service** refusal (exit 1) rather than an `argparse` usage error, which is what
    # makes it reachable by the protocol and by any later front end and not only by a command line.
    for code, payload in reached.items():
        assert code in _codes(payload), code
