"""M3A-2a's exit conditions, driven end to end through the CLI against the committed EPB reference.

Every other module in this milestone tests one unit against fixtures it built itself. This one runs
the whole documented sequence -- `workspace init` through `plan freeze --confirm`, `session init`
through `session open --confirm`, and then the five verbs this plan added:

```text
trial-start -> trial-action -> evidence-add (bound) -> trial-action --evidence
            -> evidence-add (trial-less) -> trial-close --confirm -> evidence-show
```

against the **real** EPB reference over a temporary root, and asserts the five claims the milestone
actually makes:

1. **The trial record is what the verbs built, and nothing else.** It is schema-valid as committed,
   its action sequences are dense and 1-based however the commands were issued, it cites the
   trial-bound intake and not the trial-less one, it opens on the declarations `session open` froze,
   it carries the review pair with the classification M1's own classifier derived -- and the version
   the manifest points at is the last one written, the three earlier ones orphaned rather than
   deleted.
2. **The audit trail is a complete, ordered account of the recording phase too.** One entry per
   mutating verb, in order, each naming the actor that ran *that* verb -- which is why the setup
   half and the recording half are driven by two different `--actor` strings, and why the
   unconfirmed `trial-close` in the middle of the sequence adds no entry.
3. **Admissibility is derived on every read and stored nowhere.** No committed intake document
   carries a verdict anywhere in it, and `evidence-add`, `evidence-show`, `session show` and
   `session validate` all report one -- the same one, recomputed four times.
4. **`session validate` exits 0 on the finished session** and reports one derived verdict per
   intake, never short-circuited: the strong item and the weak one are both reported, with what each
   one is.
5. **The rules of the command line hold end to end.** No supported step required hand-editing a
   machine-readable artifact: the only files the assessor authored are the plain inputs handed over
   by `--file`, all of them outside the session, and every artifact inside it is content-addressed
   by the digest of what it holds. `trial-close` refuses without `--confirm`, writing nothing. And
   every consequential act is in the audit trail, matched by operation id.

The one thing this sequence deliberately does **not** produce is a `closed` session: a session
closes on a checkpoint, there are none in this milestone, and the last assertion of the first test
is that the status is still `open` after everything above.

`make_open_session` builds the sessions the two auxiliary tests need, per its own docstring's
reason; the acceptance sequence itself is driven through the CLI from `workspace init`, because what
is under test here is the whole documented command sequence and a fixture that assembled the middle
of it would be asserting against a state no operator ever reaches by typing.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
from pathlib import Path

import pytest
import yaml

from tools.assessment import review as review_module
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    evidence_service,
    session_manifest,
    storage,
    trial_records,
)
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import validate_tree

#: Who runs the *building* half -- `workspace init` through `session open --confirm`. Distinct from
#: the actor below so "each audit entry names the actor that ran its verb" is a claim with teeth
#: rather than one string repeated twelve times.
SETUP_ACTOR = "assessor@example.test"

#: Who runs the *recording* half: the five verbs this plan added. An actor string, not a participant
#: id -- the two are different facts and the trial carries both.
OPERATOR_ACTOR = "alex.operator@example.test"

#: The participant ids the records attribute to. `op-1` performs; `rev-1` reviews, and holds no
#: `operator` role on purpose: only `performed_by` is role-checked, and a review by a second
#: participant is what makes the recorded classification the independent one.
PERFORMER = "op-1"
REVIEWER = "rev-1"

#: The session operations the building half performs, in order, before the per-ref
#: `developer-instructions` declarations the plan of record turns out to require. Those are counted
#: from the plan rather than listed here -- see the `recorded_session` fixture.
SETUP_FLOW_PREFIX = (
    "session-init",
    "participant-added",
    "participant-added",
    "declaration-recorded",
)

#: The operations the recording half performs, in order. The unconfirmed `trial-close` run between
#: the second `evidence-added` and the confirmed one is deliberately absent: it wrote nothing, so it
#: audited nothing.
RECORDING_FLOW = (
    "trial-started",
    "trial-action-recorded",
    "evidence-added",
    "trial-action-recorded",
    "evidence-added",
    "trial-closed",
)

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

#: The digest of the SUT artifact the bound evidence item is *about* -- a different fact from the
#: digest of the evidence file itself, recorded as given and checked against nothing until a
#: checkpoint names the artifact (M3A-2b).
SUBJECT_DIGEST = "sha256:" + "ab" * 32

#: A second subject digest, used only by the conflict test below: two independently obtained items
#: that name *different* artifact states are the disagreement the rules decline to settle.
RIVAL_DIGEST = "sha256:" + "cd" * 32

#: `<base_name>-<64 hex>.<ext>`: how every tracked object in a session root is named.
_CONTENT_ADDRESS = re.compile(r"-([0-9a-f]{64})$")


def _cli(*argv: str) -> int:
    return cli_main.main(list(argv))


def _run(*argv: str) -> tuple[int, dict]:
    """Run one CLI command with `--format json` and return its exit code and parsed payload.

    Captured with `redirect_stdout` rather than through `capsys`, because the whole sequence runs
    once in a module-scoped fixture and pytest's capture fixtures are function-scoped. What is read
    back is exactly what a caller piping the CLI into `jq` would get.
    """
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        exit_code = cli_main.main(list(argv) + ["--format", "json"])
    return exit_code, json.loads(stream.getvalue())


def _layout(session_root: Path):
    return session_manifest._load_layout(session_root)


@pytest.fixture(scope="module")
def source_docs_dir(tmp_path_factory, epb_source_docs) -> Path:
    """The raw-mode `--source-docs-dir` tree for the committed EPB reference.

    Built here rather than imported, for `test_m3a1_acceptance.py`'s stated reason: reaching into
    another acceptance suite's fixtures would couple two suites that are meant to be able to fail
    independently.
    """
    directory = tmp_path_factory.mktemp("m3a2a-source-docs")
    for source_path, document in epb_source_docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({name: name for name in epb_source_docs}, indent=2), encoding="utf-8"
    )
    return directory


@pytest.fixture(scope="module")
def recorded_session(tmp_path_factory, source_docs_dir) -> dict:
    """The whole documented sequence, run once through the CLI, and what it produced.

    The returned mapping carries: `session_root` and `workspace_root`; `required`, the instruction
    refs the *real* plan of record turns out to name; `test_case_ref` and `trial_id`; the two
    `intake_id`s (`bound_intake` and `unbound_intake`); `writes`, the six writing verbs' payloads in
    order; `unconfirmed_close`, the payload of the `trial-close` run without `--confirm`;
    `unconfirmed_close_wrote_nothing`, the fingerprint comparison across it; and `supplied`, every
    file the assessor authored and handed over by `--file`.
    """
    base = tmp_path_factory.mktemp("m3a2a-acceptance")
    workspace_root = base / "ws"
    session_root = base / "session"
    supplied = base / "supplied"
    supplied.mkdir()
    profile = _epb_selection.SUT_PROFILES_DIR / "g0-chat-only.yaml"

    # -- the plan of record ------------------------------------------------------------------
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
                participant["name"],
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

    # -- the recording phase, the five verbs this plan added ----------------------------------
    session = ["session", "-w", str(session_root)]
    plan_of_record = bound_plan.read_bound_artifact(_layout(session_root), "assessment_plan")
    test_case_ref = plan_of_record["test_cases"][0]["id"]

    code, start = _run(
        *session,
        "trial-start",
        "--test-case",
        test_case_ref,
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert code == 0, json.dumps(start)
    trial_id = start["data"]["trial_id"]

    code, action_one = _run(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        "open the reference project in the IDE",
        "--response",
        "project loaded, 0 warnings",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert code == 0, json.dumps(action_one)

    # The strong item: independently obtained by the operator, integrity re-checkable because the
    # bytes are copied in, bound to the trial and to the declared baseline, and -- being a `log` --
    # completeness-qualified, which is what the `operation-executed` rule requires.
    export_log = supplied / "export.log"
    export_log.write_text("18:04:11 export started\n18:04:12 export complete\n", encoding="utf-8")
    code, bound_intake = _run(
        *session,
        "evidence-add",
        "--kind",
        "log",
        "--file",
        str(export_log),
        "--source",
        "operator",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--trial",
        trial_id,
        "--completeness",
        "complete",
        "--artifact-digest",
        SUBJECT_DIGEST,
    )
    assert code == 0, json.dumps(bound_intake)
    bound_intake_id = bound_intake["data"]["intake_id"]

    code, action_two = _run(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        "export the ARXML through the documented menu path",
        "--response",
        "written to build/out.arxml",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--evidence",
        bound_intake_id,
    )
    assert code == 0, json.dumps(action_two)

    # The weak item, recorded rather than refused: SUT-produced, bound to no trial, and with no
    # completeness qualifier because its kind does not require one. A session records; it does not
    # curate.
    sut_report = supplied / "sut-self-report.json"
    sut_report.write_text('{"self_check": "passed"}', encoding="utf-8")
    code, unbound_intake = _run(
        *session,
        "evidence-add",
        "--kind",
        "report",
        "--file",
        str(sut_report),
        "--source",
        "sut",
        "--collected-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert code == 0, json.dumps(unbound_intake)
    unbound_intake_id = unbound_intake["data"]["intake_id"]

    close_argv = [
        "trial-close",
        "--trial",
        trial_id,
        "--final-state",
        "project closed, workspace clean",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--deviation",
        "step 4 skipped: the documented menu item is absent in this build",
    ]

    # Run mid-sequence rather than in a test of its own, because "nothing was written" is a claim
    # about the *real* session at the moment an operator would forget the flag.
    before = _fingerprint(session_root)
    unconfirmed_code, unconfirmed_close = _run(*session, *close_argv)
    unconfirmed_close_wrote_nothing = _fingerprint(session_root) == before

    code, close = _run(
        *session,
        *close_argv,
        "--reviewed-by",
        REVIEWER,
        "--execution-independent",
        "--confirm",
    )
    assert code == 0, json.dumps(close)

    return {
        "workspace_root": workspace_root,
        "session_root": session_root,
        "required": required,
        "test_case_ref": test_case_ref,
        "trial_id": trial_id,
        "bound_intake": bound_intake_id,
        "unbound_intake": unbound_intake_id,
        "writes": (start, action_one, bound_intake, action_two, unbound_intake, close),
        "unconfirmed_close_code": unconfirmed_code,
        "unconfirmed_close": unconfirmed_close,
        "unconfirmed_close_wrote_nothing": unconfirmed_close_wrote_nothing,
        "supplied": (baseline, export_log, sut_report) + tuple(instruction_files),
    }


def _session_argv(recorded_session: dict) -> list[str]:
    return ["session", "-w", str(recorded_session["session_root"])]


def _committed_trial(recorded_session: dict) -> dict:
    """The trial document the manifest currently points at, read straight off disk.

    Read through `storage.read_content_addressed_object` rather than through
    `trial_records.load_trial`, so what is asserted below is the *committed document* and not what a
    reader that re-validates it hands back.
    """
    root = recorded_session["session_root"]
    layout = _layout(root)
    name = assessment_session._trial_object_name(recorded_session["trial_id"])
    return storage.read_content_addressed_object(root / layout.objects[name])


def _committed_intake(recorded_session: dict, intake_id: str) -> dict:
    root = recorded_session["session_root"]
    layout = _layout(root)
    name = assessment_session._evidence_object_name(intake_id)
    return storage.read_content_addressed_object(root / layout.objects[name])


def _every_key(node) -> list[str]:
    """Every property name anywhere in a JSON document, at any depth."""
    if isinstance(node, dict):
        return [key for name, value in node.items() for key in [name] + _every_key(value)]
    if isinstance(node, list):
        return [key for value in node for key in _every_key(value)]
    return []


# --------------------------------------------------------------------------
# 1. The sequence runs, and leaves the session open
# --------------------------------------------------------------------------


def test_the_whole_documented_sequence_runs_against_the_real_plan_of_record(recorded_session):
    exit_code, view = _run(*_session_argv(recorded_session), "show")

    assert exit_code == 0, json.dumps(view)
    # Still `open`: a session closes on a checkpoint, and this milestone deliberately adds none.
    assert view["data"]["session"]["status"] == "open"
    assert [trial["trial_id"] for trial in view["data"]["trials"]] == [recorded_session["trial_id"]]
    # Sorted, because the read views report intakes in **tracked-object** order and an `intake_id`
    # is a minted UUID: asserting the order they were recorded in would be asserting that two
    # random hex strings happened to sort that way.
    assert sorted(item["intake_id"] for item in view["data"]["evidence"]) == sorted(
        (recorded_session["bound_intake"], recorded_session["unbound_intake"])
    )


def test_the_trial_is_an_attempt_at_a_test_case_the_frozen_plan_names(recorded_session):
    plan = bound_plan.read_bound_artifact(
        _layout(recorded_session["session_root"]), "assessment_plan"
    )

    trial = _committed_trial(recorded_session)

    assert trial["test_case_ref"] == recorded_session["test_case_ref"]
    assert trial["test_case_ref"] in [case["id"] for case in plan["test_cases"]]


# --------------------------------------------------------------------------
# 2. The committed trial record is what the verbs built
# --------------------------------------------------------------------------


def test_the_committed_trial_record_is_schema_valid(recorded_session):
    trial = _committed_trial(recorded_session)

    validation = validate_tree(
        trial,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<committed trial execution record>",
    )

    assert validation.ok, validation.format_report()
    assert trial["status"] == assessment_session.TRIAL_CLOSED_STATUS
    assert trial["status"] in assessment_session.TRIAL_STATUS_VALUES
    assert trial["session_id"] == _layout(recorded_session["session_root"]).session_id


def test_the_trial_records_dense_one_based_action_sequences(recorded_session):
    trial = _committed_trial(recorded_session)

    assert [entry["sequence"] for entry in trial["actions"]] == [1, 2]
    assert [entry["performed_by"] for entry in trial["actions"]] == [PERFORMER, PERFORMER]
    assert [entry["action"] for entry in trial["actions"]] == [
        "open the reference project in the IDE",
        "export the ARXML through the documented menu path",
    ]
    assert [entry["response"] for entry in trial["actions"]] == [
        "project loaded, 0 warnings",
        "written to build/out.arxml",
    ]


def test_the_trial_cites_the_trial_bound_intake_and_not_the_trial_less_one(recorded_session):
    trial = _committed_trial(recorded_session)

    assert trial["evidence_refs"] == [recorded_session["bound_intake"]]
    assert trial["actions"][0]["evidence_refs"] == []
    assert trial["actions"][1]["evidence_refs"] == [recorded_session["bound_intake"]]
    assert recorded_session["unbound_intake"] not in trial["evidence_refs"]

    # And the binding runs the other way too: the intake names the trial, the trial-less one names
    # no trial at all, and both name the baseline the trial opened on.
    bound = _committed_intake(recorded_session, recorded_session["bound_intake"])
    unbound = _committed_intake(recorded_session, recorded_session["unbound_intake"])
    assert bound["binding"]["trial_ref"] == recorded_session["trial_id"]
    assert "trial_ref" not in unbound["binding"]
    for intake in (bound, unbound):
        assert (
            intake["binding"]["configuration_baseline_declaration"]
            == (trial["initial_state"]["configuration_baseline_declaration"])
        )


def test_the_trial_opens_on_the_declarations_session_open_froze(recorded_session):
    exit_code, view = _run(*_session_argv(recorded_session), "show")
    assert exit_code == 0, json.dumps(view)
    declarations = view["data"]["declarations"]

    initial_state = _committed_trial(recorded_session)["initial_state"]

    ref = initial_state["developer_instructions_ref"]
    assert ref in recorded_session["required"]
    assert (
        initial_state["configuration_baseline_declaration"]
        == (declarations["configuration-baseline"]["declaration_id"])
    )
    assert (
        initial_state["developer_instructions_declaration"]
        == (declarations["developer-instructions"][ref]["declaration_id"])
    )


def test_the_trial_carries_the_review_pair_and_the_classification_it_produced(recorded_session):
    close = recorded_session["writes"][-1]["data"]

    trial = _committed_trial(recorded_session)

    # The pair as recorded, on the record itself...
    assert trial["review"] == {"reviewed_by": REVIEWER, "execution_independent": True}
    assert trial["final_state"]["observed"] == "project closed, workspace clean"
    assert [entry["description"] for entry in trial["deviations"]] == [
        "step 4 skipped: the documented menu item is absent in this build"
    ]
    # ...and the classification `trial-close` reported for it, derived by M1's own classifier rather
    # than by anything this milestone invented.
    expected = review_module.classify_independence(
        performed_by=PERFORMER,
        reviewed_by=REVIEWER,
        execution_independent=True,
        organizationally_independent=True,
    )
    assert close["independence"] == {
        "separate_reviewer": expected.separate_reviewer,
        "execution_independent": expected.execution_independent,
        "organizationally_independent": expected.organizationally_independent,
        "independent": expected.independent,
    }
    assert close["independence"]["independent"] is True


def test_the_manifest_points_at_the_final_version_and_orphans_the_earlier_ones(recorded_session):
    root = recorded_session["session_root"]
    layout = _layout(root)
    name = assessment_session._trial_object_name(recorded_session["trial_id"])

    tracked = root / layout.objects[name]

    # Four verbs wrote the trial -- start, two actions, close -- so four versions are on disk, and
    # the manifest points at the last one. The other three are orphaned rather than deleted, which
    # is what `add-participant` already does to the register: deleting them would remove content an
    # earlier audit entry names.
    versions = sorted((root / assessment_session.TRIALS_CATEGORY).glob(f"{name}-*.json"))
    assert len(versions) == 4
    assert tracked in versions
    written = [payload["data"]["content_hash"] for payload in recorded_session["writes"]]
    assert tracked.name.endswith(written[-1].split(":", 1)[1] + ".json")
    assert storage.read_content_addressed_object(tracked)["status"] == "closed"


def test_the_evidence_intakes_are_schema_valid_and_hold_the_bytes_that_were_handed_over(
    recorded_session,
):
    baseline, export_log, sut_report = recorded_session["supplied"][:3]
    root = recorded_session["session_root"]
    layout = _layout(root)

    for intake_id, source_file in (
        (recorded_session["bound_intake"], export_log),
        (recorded_session["unbound_intake"], sut_report),
    ):
        intake = _committed_intake(recorded_session, intake_id)
        validation = validate_tree(
            intake,
            assessment_session.EVIDENCE_INTAKE_SCHEMA_NAME,
            source_label=f"<committed evidence intake {intake_id}>",
        )
        assert validation.ok, validation.format_report()

        # One id, not two: `intake_id` and M1's frozen `reference.id` are the same value.
        assert intake["reference"]["id"] == intake_id == intake["intake_id"]
        # The locator keeps the original path -- provenance -- and the bytes are copied in, so what
        # was relied on stays re-checkable after the machine it came from is gone.
        assert intake["reference"]["locator"] == str(source_file)
        stored = storage.read_file_object(root / layout.objects[intake["object"]])
        assert stored == source_file.read_bytes()
        assert intake["reference"]["hash"] == storage.bytes_digest(stored)
        assert intake["reference"]["collected_by"] == PERFORMER
        assert intake["recorded_by"] == OPERATOR_ACTOR

    assert baseline.read_text(encoding="utf-8") == '{"toolchain": "epb-fixture"}'


# --------------------------------------------------------------------------
# 3. The audit trail is a complete, ordered account of the recording phase
# --------------------------------------------------------------------------


def test_the_audit_trail_records_one_entry_per_mutating_verb_in_order(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"])

    assert events.ok, events.to_json()
    expected = list(SETUP_FLOW_PREFIX)
    expected += ["declaration-recorded"] * len(recorded_session["required"])
    expected.append("session-opened")
    expected += list(RECORDING_FLOW)
    assert [event["event_type"] for event in events.data] == expected


def test_each_audit_entry_names_the_actor_that_ran_its_verb(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"]).data

    building, recording = events[: -len(RECORDING_FLOW)], events[-len(RECORDING_FLOW) :]

    assert {event["actor"] for event in building} == {SETUP_ACTOR}
    assert {event["actor"] for event in recording} == {OPERATOR_ACTOR}


def test_every_consequential_act_is_in_the_audit_trail_by_its_own_operation_id(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"]).data

    recorded = [
        payload["data"]["session"]["last_operation"] for payload in recorded_session["writes"]
    ]

    assert [operation["operation_id"] for operation in recorded] == [
        event["event_id"] for event in events[-len(RECORDING_FLOW) :]
    ]
    assert [operation["operation_type"] for operation in recorded] == list(RECORDING_FLOW)


def test_the_final_audit_entry_is_a_faithful_copy_of_last_operation(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"]).data
    operation = _layout(recorded_session["session_root"]).last_operation

    final = events[-1]
    assert final["event_id"] == operation["operation_id"]
    assert final["event_type"] == operation["operation_type"] == "trial-closed"
    for field in ("actor", "occurred_at", "detail"):
        assert final[field] == operation[field]


# --------------------------------------------------------------------------
# 4. Admissibility is derived on every read, and `validate` reports every verdict
# --------------------------------------------------------------------------


def test_no_committed_intake_document_carries_an_admissibility_verdict(recorded_session):
    for intake_id in (recorded_session["bound_intake"], recorded_session["unbound_intake"]):
        intake = _committed_intake(recorded_session, intake_id)

        keys = _every_key(intake)

        assert "admissibility" not in keys
        assert "authority" not in keys
        assert "admissible" not in keys


def test_the_same_verdict_is_derived_by_every_read_that_reports_one(recorded_session):
    session = _session_argv(recorded_session)
    at_intake = {
        payload["data"]["intake_id"]: payload["data"]["admissibility"]
        for payload in recorded_session["writes"]
        if "intake_id" in payload["data"]
    }

    _, shown = _run(*session, "evidence-show")
    _, view = _run(*session, "show")
    _, diagnosis = _run(*session, "validate")

    from_show = {item["intake_id"]: item["admissibility"] for item in shown["data"]["evidence"]}
    from_view = {item["intake_id"]: item["admissibility"] for item in view["data"]["evidence"]}
    assert from_show == at_intake
    assert from_view == at_intake
    assert diagnosis["data"]["evidence_admissible"] == at_intake


def test_evidence_show_derives_the_strong_and_the_weak_verdict_and_names_no_conflict(
    recorded_session,
):
    exit_code, shown = _run(*_session_argv(recorded_session), "evidence-show")

    assert exit_code == 0, json.dumps(shown)
    by_id = {item["intake_id"]: item for item in shown["data"]["evidence"]}

    strong = by_id[recorded_session["bound_intake"]]
    assert strong["admissibility"]["admissible"] is True
    assert strong["admissibility"]["authority"] == "Demonstrated"
    assert strong["completeness"] == "complete"
    assert strong["binding"]["artifact_digest"] == SUBJECT_DIGEST
    assert strong["superseded_by"] is None

    # Recorded with what it is, not refused for being weak: a SUT-produced item is corroborating
    # only, and an item bound to no trial says so in its reasons.
    weak = by_id[recorded_session["unbound_intake"]]
    assert weak["admissibility"]["admissible"] is True
    assert weak["admissibility"]["authority"] == "Asserted"
    assert "source-is-sut" in weak["admissibility"]["reasons"]
    assert "unbound-to-trial" in weak["admissibility"]["reasons"]

    # Two items about different things do not disagree, and reporting them as a conflict would block
    # a claim nothing disputes.
    assert shown["data"]["conflicts"] == []


def test_evidence_show_filters_to_one_trials_evidence(recorded_session):
    exit_code, shown = _run(
        *_session_argv(recorded_session), "evidence-show", "--trial", recorded_session["trial_id"]
    )

    assert exit_code == 0, json.dumps(shown)
    assert [item["intake_id"] for item in shown["data"]["evidence"]] == [
        recorded_session["bound_intake"]
    ]


def test_validate_exits_zero_and_reports_every_intakes_derived_admissibility(recorded_session):
    exit_code, diagnosis = _run(*_session_argv(recorded_session), "validate")

    assert exit_code == 0, json.dumps(diagnosis)
    assert diagnosis["issues"] == []
    assert diagnosis["data"]["plan_binding_verified"]["verified"] is True
    assert diagnosis["data"]["repairs_available"] == []
    # One verdict per intake, never short-circuited: the strong item and the weak one are both
    # reported, with what each of them is.
    assert sorted(diagnosis["data"]["evidence_admissible"]) == sorted(
        (recorded_session["bound_intake"], recorded_session["unbound_intake"])
    )
    assert {
        verdict["authority"] for verdict in diagnosis["data"]["evidence_admissible"].values()
    } == {"Demonstrated", "Asserted"}
    # And every object the session tracks -- the trial and both evidence pairs included -- resolves.
    assert {entry["status"] for entry in diagnosis["data"]["tracked_objects"].values()} == {
        "present"
    }


# --------------------------------------------------------------------------
# 5. The rules of the command line, end to end
# --------------------------------------------------------------------------


def test_trial_close_refuses_without_confirm_and_writes_nothing(recorded_session):
    # Run mid-sequence against the real session; `open` and `repair`'s convention exactly.
    assert recorded_session["unconfirmed_close_code"] == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in recorded_session["unconfirmed_close"]["issues"]] == [
        "confirmation-required"
    ]
    summary = recorded_session["unconfirmed_close"]["data"]
    assert summary == {
        "trial_id": recorded_session["trial_id"],
        "status": "in-progress",
        "action_count": 2,
        "deviation_count": 1,
    }
    assert recorded_session["unconfirmed_close_wrote_nothing"]


def test_no_supported_step_required_hand_editing_a_machine_readable_artifact(recorded_session):
    root = recorded_session["session_root"]

    # Every file the assessor authored is a plain input handed over by `--file`, and every one of
    # them lives outside the session: the baseline, the instruction sets and the two evidence files.
    for path in recorded_session["supplied"]:
        assert root not in path.parents, path

    # And every machine-readable artifact inside the session was written by a verb, which is what
    # its own name proves: a content-addressed object holds the bytes its digest was taken over, so
    # one edited by hand stops verifying against the path it sits at.
    addressed = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if relative.as_posix() in (
            assessment_session.SESSION_MANIFEST_NAME,
            audit.AUDIT_LOG_RELATIVE_PATH,
        ):
            continue
        match = _CONTENT_ADDRESS.search(path.stem)
        assert match is not None, f"{relative} is not content-addressed"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == match.group(1), relative
        addressed += 1
    assert addressed, "the session holds no tracked objects at all"


def test_the_recorded_state_is_reachable_by_reading_and_never_by_writing(recorded_session):
    # `evidence-show`, `show` and `validate` are the three read verbs, and none of them may change
    # a byte -- not even the transient lock file, which is why the fingerprint is taken over the
    # whole root.
    root = recorded_session["session_root"]
    before = _fingerprint(root)

    for verb in ("evidence-show", "show", "validate"):
        exit_code, payload = _run(*_session_argv(recorded_session), verb)
        assert exit_code == 0, json.dumps(payload)

    assert _fingerprint(root) == before


# --------------------------------------------------------------------------
# The two claims that need a session this sequence cannot reach
# --------------------------------------------------------------------------


def test_a_trial_verb_against_a_session_that_is_not_open_refuses_and_writes_nothing(tmp_path):
    # Built fresh through `make_open_session`'s own building blocks rather than against the
    # module-scoped fixture, because the claim is about a session in a state that sequence has
    # already left behind: recording is refused *until* `session open --confirm`.
    workspace_root = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=SETUP_ACTOR, status="frozen"
    )
    _workbench_fixtures.publish_frozen_bundle(
        workspace_root,
        artifact_contents={
            "assessment_plan": {
                "test_cases": [{"id": "tc-1", "developer_instructions_ref": "docs/dev/a.md"}]
            }
        },
    )
    session_root = tmp_path / "session"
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
    before = _fingerprint(session_root)

    exit_code, payload = _run(
        "session",
        "-w",
        str(session_root),
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )

    assert exit_code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in payload["issues"]] == ["session-not-open"]
    assert _fingerprint(session_root) == before


def test_a_second_attempt_at_the_same_test_case_is_a_new_trial(tmp_path):
    # The deliverable says one record per test-case *attempt*, so two trials naming one test case is
    # a normal state. Reached through `make_open_session` per its docstring: a session assembled any
    # other way asserts against a state no supported command sequence produces.
    session_root = _workbench_fixtures.make_open_session(
        tmp_path,
        actor=SETUP_ACTOR,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    session = ["session", "-w", str(session_root)]
    start = [
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    ]

    first_code, first = _run(*session, *start)
    second_code, second = _run(*session, *start)

    assert (first_code, second_code) == (0, 0), json.dumps([first, second])
    assert first["data"]["trial_id"] != second["data"]["trial_id"]
    layout = _layout(session_root)
    trials = trial_records.load_trials(layout)
    assert [trial["test_case_ref"] for trial in trials] == ["tc-1", "tc-1"]
    assert {trial["status"] for trial in trials} == {"in-progress"}
    assert len(evidence_service.load_intakes(layout)) == 0


def test_a_trial_with_no_actions_at_all_closes_into_a_valid_closed_record(tmp_path):
    # A trial that went nowhere is closed with its deviations recorded -- there is no `abandoned`
    # status, and the record it leaves must still be a well-formed `closed` one. The sequence above
    # cannot make this claim: its trial has two actions by the time it closes.
    session_root = _workbench_fixtures.make_open_session(
        tmp_path,
        actor=SETUP_ACTOR,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    session = ["session", "-w", str(session_root)]

    start_code, start = _run(
        *session,
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert start_code == 0, json.dumps(start)
    trial_id = start["data"]["trial_id"]

    close_code, close = _run(
        *session,
        "trial-close",
        "--trial",
        trial_id,
        "--final-state",
        "nothing was attempted: the build under test would not launch",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
        "--deviation",
        "the whole test case was skipped: the SUT would not start",
        "--confirm",
    )

    assert close_code == 0, json.dumps(close)
    assert close["data"]["action_count"] == 0

    layout = _layout(session_root)
    document = storage.read_content_addressed_object(
        session_root / layout.objects[assessment_session._trial_object_name(trial_id)]
    )
    validation = validate_tree(
        document,
        assessment_session.TRIAL_RECORD_SCHEMA_NAME,
        source_label="<committed trial execution record>",
    )
    assert validation.ok, validation.format_report()
    assert document["status"] == assessment_session.TRIAL_CLOSED_STATUS
    assert document["actions"] == []
    assert document["evidence_refs"] == []
    assert document["final_state"]["observed"] == (
        "nothing was attempted: the build under test would not launch"
    )
    assert document["final_state"]["observed_at"] == document["closed_at"]
    assert [entry["description"] for entry in document["deviations"]] == [
        "the whole test case was skipped: the SUT would not start"
    ]

    # And closing is terminal here exactly as it is for a trial that recorded something.
    refused_code, refused = _run(
        *session,
        "trial-action",
        "--trial",
        trial_id,
        "--action",
        "retry the launch",
        "--response",
        "still will not start",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert refused_code == cli_main.EXIT_ISSUE
    assert [issue["code"] for issue in refused["issues"]] == ["trial-closed"]


def test_evidence_show_names_the_conflict_the_rules_decline_to_settle(tmp_path):
    # The roadmap's "conflict-resolution rules" deliverable is only *visible* if a real recorded
    # session can reach a non-empty `conflicts` through the CLI. The sequence above deliberately
    # seeds items that do not disagree, so the other half is asserted here: two equally
    # authoritative items, independently obtained, bound to the same trial, naming two different
    # digests for the artifact the claim is about.
    session_root = _workbench_fixtures.make_open_session(
        tmp_path,
        actor=SETUP_ACTOR,
        instruction_refs=("docs/dev/create-arxml.md",),
        participants=(_OPERATOR, _REVIEWER),
    )
    session = ["session", "-w", str(session_root)]
    supplied = tmp_path / "collected"
    supplied.mkdir()

    start_code, start = _run(
        *session,
        "trial-start",
        "--test-case",
        "tc-1",
        "--performed-by",
        PERFORMER,
        "--actor",
        OPERATOR_ACTOR,
    )
    assert start_code == 0, json.dumps(start)
    trial_id = start["data"]["trial_id"]

    intake_ids = []
    for name, digest in (("check-1.txt", SUBJECT_DIGEST), ("check-2.txt", RIVAL_DIGEST)):
        report = supplied / name
        report.write_text("independent validator report " + name + "\n", encoding="utf-8")
        code, added = _run(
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
        )
        assert code == 0, json.dumps(added)
        intake_ids.append(added["data"]["intake_id"])

    exit_code, shown = _run(*session, "evidence-show")

    assert exit_code == 0, json.dumps(shown)
    # In the view's own stable order -- tracked-object order, not the order two minted ids happened
    # to be recorded in.
    pair = sorted(intake_ids, key=assessment_session._evidence_object_name)
    assert shown["data"]["conflicts"] == [
        {"trial_ref": trial_id, "claim_type": "artifact-correctness", "unresolved": [pair]},
        {"trial_ref": trial_id, "claim_type": "state", "unresolved": [pair]},
    ]
    # Neither item is demoted for the disagreement: an unresolved conflict is recorded, never
    # settled by assertion.
    by_id = {item["intake_id"]: item for item in shown["data"]["evidence"]}
    for intake_id in intake_ids:
        assert by_id[intake_id]["admissibility"]["admissible"] is True
