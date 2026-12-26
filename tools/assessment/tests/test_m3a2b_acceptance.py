"""M3A-2b's exit conditions -- and with them M3A's -- driven end to end through the CLI against the
committed EPB reference.

Every other module in this milestone tests one unit against fixtures it built itself. This one runs
the **whole** documented sequence over a temporary root -- `workspace init` through
`plan freeze --confirm`, `session init` through `session open --confirm`, and then all nine verbs
this plan added:

```text
correct-participant -> open -> input-checkpoint-start -> input-fact xN -> input-checkpoint-close
                    -> trial-start -> trial-action -> evidence-add x2 -> trial-action -> trial-close
                    -> checkpoint (Pass, REFUSED over the seeded conflict)
                    -> checkpoint (Blocked) -> evidence-resolve -> evidence-add --checkpoint
                    -> checkpoint (Pass, superseding, citing it) -> checkpoint (the second control
                       point) -> gate-record G0 -> gate-record G4 -> close --confirm
```

and asserts the claims the milestone actually makes -- the first four here, the last two in
`test_m3a2b_acceptance_flows.py`:

1. **The committed artifacts are what the verbs built.** Every tracked object is present,
   content-addressed and re-hashes to the name it sits at; every record of all four new kinds is
   schema-valid as committed; and the audit trail carries one entry per commit, in order, each
   naming the actor that ran *that* verb.
2. **The conflict path holds, and a `Pass` is never an assertion.** The `Pass` is refused while the
   pair stands (`checkpoint-conflict-unresolved`) with the store byte-identical across the refusal,
   and accepted only after a verified `subject-mismatch` resolution -- recorded as a *new* record
   superseding the `Blocked` one rather than as an edit of it.
3. **`binding.checkpoint_ref` is exercised non-vacuously.** The item collected *for* the recorded
   checkpoint is bound to the `chk-` id the re-record supersedes, is considered by the re-record
   because the chain matches, and is **excluded** from a checkpoint whose chain it is outside of --
   the fourth binding dimension, live in both directions.
4. **M3A's exit condition, end to end.** An identified operator created a session from a frozen
   fixture plan, followed the declared instructions, and produced a bundle whose records bind every
   material action, observation, artifact and evidence item to the attempted test case.
5. **One record contract represents a manual and a driver-style flow.** Two sessions driven through
   the same command sequence, differing only in the recorded action text, produce structurally
   identical records.
6. **Every issue code this plan adds is reachable from the CLI**, each refusal writing nothing.

The session this sequence leaves is `closed`, which is the difference from
`test_m3a2a_acceptance.py`'s last assertion: a session closes on its checkpoints, and this plan is
where there are checkpoints to close on.

The `recorded_session` fixture of `_m3a2b_session.py` drives the sequence once, through the CLI from
`workspace init`, because what is under test here is the whole documented command sequence and a
fixture that assembled the middle of it would be asserting against a state no operator ever reaches
by typing.
"""

from __future__ import annotations

import hashlib
import json
import re

import pytest

from tools.assessment.tests._m3a2b_session import (
    _OPERATOR,
    MISTYPED_NAME,
    OPERATOR_ACTOR,
    PERFORMER,
    SETUP_ACTOR,
    USE_CASE,
    _codes,
    _layout,
    _ok,
    _run,
)
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    checkpoint_records,
    evidence_service,
    input_checkpoint_service,
    storage,
)
from tools.assessment.workbench.errors import validate_tree

#: The session operations the building half performs, in order, before the per-ref
#: `developer-instructions` declarations the plan of record turns out to require. Those are counted
#: from the plan rather than listed here -- see the `recorded_session` fixture.
SETUP_FLOW_PREFIX = (
    "session-init",
    "participant-added",
    "participant-added",
    "participant-corrected",
    "declaration-recorded",
)

#: The operations the recording half performs, in order, around the `input-fact-recorded` run once
#: per selected fact -- that count comes from the bound manifest rather than from here, which is the
#: whole point of calling the input checkpoint manifest-backed. The four refusals run mid-sequence
#: (the empty correction, the `Pass` over a standing conflict, the unconfirmed close, the recording
#: verb after it) are deliberately absent: each wrote nothing, so each audited nothing.
RECORDING_FLOW_HEAD = (
    "input-checkpoint-started",
    "evidence-added",
)
RECORDING_FLOW_TAIL = (
    "input-checkpoint-closed",
    "trial-started",
    "trial-action-recorded",
    "evidence-added",
    "evidence-added",
    "trial-action-recorded",
    "trial-closed",
    "checkpoint-recorded",
    "evidence-conflict-resolved",
    "evidence-added",
    "checkpoint-recorded",
    "checkpoint-recorded",
    "gate-recorded",
    "gate-recorded",
    "session-closed",
)

#: `<base_name>-<64 hex>.<ext>`: how every tracked object in a session root is named.
_CONTENT_ADDRESS = re.compile(r"-([0-9a-f]{64})$")


def _every_key(node) -> list[str]:
    """Every property name anywhere in a JSON document, at any depth."""
    if isinstance(node, dict):
        return [key for name, value in node.items() for key in [name] + _every_key(value)]
    if isinstance(node, list):
        return [key for value in node for key in _every_key(value)]
    return []


def _session_argv(recorded_session: dict) -> list[str]:
    return ["session", "-w", str(recorded_session["session_root"])]


def _committed(recorded_session: dict, object_name: str) -> dict:
    """One tracked document read straight off disk.

    Through `storage.read_content_addressed_object` rather than through a service loader, so what is
    asserted is the *committed document* and not what a reader that re-validates it hands back.
    """
    root = recorded_session["session_root"]
    return storage.read_content_addressed_object(root / _layout(root).objects[object_name])


def _committed_checkpoint(recorded_session: dict, checkpoint_id: str) -> dict:
    return _committed(recorded_session, assessment_session._checkpoint_object_name(checkpoint_id))


def _checkpoint_view(recorded_session: dict) -> dict:
    return _ok(*_session_argv(recorded_session), "checkpoint-show")


def _summary(view: dict, checkpoint_id: str) -> dict:
    for entry in view["checkpoints"]:
        if entry["checkpoint_record_id"] == checkpoint_id:
            return entry
    raise AssertionError(f"{checkpoint_id} is not in the checkpoint view")


# --------------------------------------------------------------------------
# 1. The committed artifacts are what the verbs built
# --------------------------------------------------------------------------


def test_the_whole_documented_sequence_runs_and_leaves_the_session_closed(recorded_session):
    view = _ok(*_session_argv(recorded_session), "show")

    # `closed` at last, and this is the difference from M3A-2a's last assertion: a session closes on
    # its checkpoints, and this plan is where there are checkpoints to close on.
    assert view["session"]["status"] == assessment_session.CLOSED_STATUS
    assert view["counts"] == {
        "trials": 1,
        "evidence": 4,
        "checkpoints": 3,
        "resolutions": 1,
        "gate_records": 2,
        "comparisons": 0,
        "report": False,
    }
    assert view["close_readiness"]["idempotent"] is True
    assert recorded_session["closed"]["closed"] is True
    assert recorded_session["closed"]["idempotent"] is False


def test_every_tracked_object_is_present_content_addressed_and_re_hashes(recorded_session):
    root = recorded_session["session_root"]
    layout = _layout(root)

    diagnosis = _ok(*_session_argv(recorded_session), "validate")

    assert {entry["status"] for entry in diagnosis["tracked_objects"].values()} == {"present"}
    assert diagnosis["repairs_available"] == []
    assert diagnosis["plan_binding_verified"]["verified"] is True
    for name, relative in sorted(layout.objects.items()):
        path = root / relative
        match = _CONTENT_ADDRESS.search(path.stem)
        assert match is not None, f"{name} is not content-addressed"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == match.group(1), name


def test_validate_exits_zero_on_the_closed_session(recorded_session):
    exit_code, diagnosis = _run(*_session_argv(recorded_session), "validate")

    assert exit_code == 0, json.dumps(diagnosis, indent=2)
    assert diagnosis["issues"] == []


@pytest.mark.parametrize(
    "kind, schema_name",
    [
        ("input_checkpoint", assessment_session.INPUT_CHECKPOINT_SCHEMA_NAME),
        ("checkpoint", assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME),
        ("resolution", assessment_session.RESOLUTION_SCHEMA_NAME),
        ("gate_record", assessment_session.GATE_RECORD_SCHEMA_NAME),
    ],
)
def test_every_committed_record_of_each_new_kind_is_schema_valid(
    recorded_session, kind, schema_name
):
    names = {
        "input_checkpoint": [
            assessment_session._input_checkpoint_object_name(
                recorded_session["input_checkpoint_id"]
            )
        ],
        "checkpoint": [
            assessment_session._checkpoint_object_name(recorded_session[which])
            for which in ("blocked_id", "passed_id", "second_point_id")
        ],
        "resolution": [
            assessment_session._resolution_object_name(recorded_session["resolution_id"])
        ],
        "gate_record": [
            assessment_session._gate_record_object_name(gate_record_id)
            for gate_record_id in recorded_session["gate_records"]
        ],
    }[kind]

    for name in names:
        document = _committed(recorded_session, name)
        validation = validate_tree(document, schema_name, source_label=f"<committed {name}>")
        assert validation.ok, validation.format_report()
        # A record copied into another session is refused on the read, which is the one thing
        # content addressing cannot check.
        assert document["session_id"] == _layout(recorded_session["session_root"]).session_id


def test_the_audit_trail_records_one_entry_per_commit_in_order(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"])

    assert events.ok, events.to_json()
    expected = list(SETUP_FLOW_PREFIX)
    expected += ["declaration-recorded"] * len(recorded_session["required"])
    expected.append("session-opened")
    expected += list(RECORDING_FLOW_HEAD)
    expected += ["input-fact-recorded"] * len(recorded_session["canonical_ids"])
    expected += list(RECORDING_FLOW_TAIL)
    assert [event["event_type"] for event in events.data] == expected


def test_each_audit_entry_names_the_actor_that_ran_its_verb(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"]).data
    recording = (
        len(RECORDING_FLOW_HEAD) + len(RECORDING_FLOW_TAIL) + len(recorded_session["canonical_ids"])
    )

    building, recorded = events[:-recording], events[-recording:]

    assert {event["actor"] for event in building} == {SETUP_ACTOR}
    assert {event["actor"] for event in recorded} == {OPERATOR_ACTOR}


def test_every_write_this_plan_added_is_in_the_audit_trail_by_its_own_operation_id(
    recorded_session,
):
    events = {
        event["event_id"]: event
        for event in audit.read_audit_log(recorded_session["session_root"]).data
    }

    for payload in recorded_session["writes"]:
        operation = payload["session"]["last_operation"]
        assert operation["operation_id"] in events, operation["operation_type"]
        entry = events[operation["operation_id"]]
        assert entry["event_type"] == operation["operation_type"]
        for field in ("actor", "occurred_at", "detail"):
            assert entry[field] == operation[field], operation["operation_type"]


def test_the_correction_is_visible_in_the_audit_trail_by_both_content_hashes(recorded_session):
    events = audit.read_audit_log(recorded_session["session_root"]).data

    correction = [event for event in events if event["event_type"] == "participant-corrected"]

    # A correction that cannot be seen in the audit trail is an edit, and edits are forbidden.
    assert len(correction) == 1
    detail = correction[0]["detail"]
    assert detail["participant_id"] == PERFORMER
    assert detail["content_hash_before"] != detail["content_hash_after"]
    register = _ok(*_session_argv(recorded_session), "show")["participants"]
    entry = [item for item in register["participants"] if item["id"] == PERFORMER][0]
    assert entry["name"] == _OPERATOR["name"] != MISTYPED_NAME


# --------------------------------------------------------------------------
# 2. The input checkpoint is the manifest's question, not the operator's
# --------------------------------------------------------------------------


def test_the_input_checkpoint_answers_every_fact_the_bound_manifest_selects(recorded_session):
    layout = _layout(recorded_session["session_root"])
    manifest = bound_plan.read_bound_artifact(
        layout, input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
    )
    record = _committed(
        recorded_session,
        assessment_session._input_checkpoint_object_name(recorded_session["input_checkpoint_id"]),
    )

    assert record["status"] == assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS
    assert [fact["canonical_id"] for fact in record["facts"]] == [
        fact["canonical_id"] for fact in manifest["selected_facts"]
    ]
    # Copied verbatim from the frozen bundle, never re-derived: the inventory *is* the manifest.
    for fact, selected in zip(record["facts"], manifest["selected_facts"]):
        for field in ("layer", "fact_kind", "content_digest"):
            assert fact[field] == selected[field]
        assert fact["evidence_refs"] == [recorded_session["note_intake"]]
    assert (
        record["manifest_ref"]["content_hash"]
        == layout.plan_binding["content_hashes"][
            input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
        ]
    )


def test_the_input_checkpoints_consequences_are_derived_and_stored_nowhere(recorded_session):
    canonical_ids = recorded_session["canonical_ids"]

    at_close = recorded_session["input_closed"]["consequences"]
    on_read = _checkpoint_view(recorded_session)["input_checkpoint"]["consequences"]

    assert at_close == on_read
    assert at_close["missing"] == [canonical_ids[0]]
    assert at_close["uninspectable"] == [canonical_ids[1]]
    assert sorted(at_close["exact"]) == sorted(canonical_ids[2:])
    assert at_close["unrecorded"] == []
    # The only two statements `docs/assessment-methodology.md` derives from the observed states.
    assert at_close["preparation_status"] == "Fail"
    assert at_close["dependent_tests_status"] == "Blocked"

    # And none of it is on the record: a stored consequence is a second source of truth that a later
    # rule change silently contradicts.
    record = _committed(
        recorded_session,
        assessment_session._input_checkpoint_object_name(recorded_session["input_checkpoint_id"]),
    )
    keys = _every_key(record)
    assert "consequences" not in keys
    assert "preparation_status" not in keys
    assert "dependent_tests_status" not in keys


# --------------------------------------------------------------------------
# 3. The conflict path: a Pass refused before the resolution and accepted after
# --------------------------------------------------------------------------


def test_the_pass_is_refused_over_the_standing_conflict_and_writes_nothing(recorded_session):
    payload = recorded_session["refusals"]["checkpoint-conflict-unresolved"]

    assert _codes(payload) == ["checkpoint-conflict-unresolved"]
    pair = sorted((recorded_session["subject_intake"], recorded_session["rival_intake"]))
    assert [sorted(item) for item in payload["data"]["unresolved"]] == [pair]
    assert payload["data"]["governing"] is None
    # The store byte-identical across the refusal: a refusal that wrote would be a refusal that
    # changed the session it declined to change.
    assert recorded_session["wrote_nothing"]["checkpoint-conflict-unresolved"]


def test_the_blocked_record_names_the_pair_the_rules_decline_to_settle(recorded_session):
    blocked = recorded_session["blocked"]

    assert blocked["status"] == "Blocked"
    pair = sorted((recorded_session["subject_intake"], recorded_session["rival_intake"]))
    assert [sorted(item) for item in blocked["unresolved"]] == [pair]
    assert blocked["governing"] is None
    document = _committed_checkpoint(recorded_session, recorded_session["blocked_id"])
    # Nothing about a conflict is stored: the answer above was derived at record time and is derived
    # again on every read.
    assert "unresolved" not in _every_key(document)
    assert document["checkpoint"]["status"] == "Blocked"
    # One id, not two: M1's frozen `checkpoint_id` and this record's own are the same value.
    assert document["checkpoint"]["checkpoint_id"] == document["checkpoint_record_id"]


def test_the_resolution_verifies_its_basis_rather_than_accepting_it(recorded_session):
    resolution = recorded_session["resolution"]

    assert resolution["basis"] == "subject-mismatch"
    # Derived from the two digests on the record, never taken from the caller's nomination.
    assert resolution["governing"] == recorded_session["subject_intake"]
    assert resolution["checkpoint_ref"] == recorded_session["blocked_id"]
    # Copied from the checkpoint rather than supplied, so the two cannot drift.
    assert resolution["claim_type"] == "artifact-correctness"
    assert set(resolution["conflict"].values()) == {
        recorded_session["subject_intake"],
        recorded_session["rival_intake"],
    }


def test_the_pass_is_a_new_record_superseding_the_blocked_one_and_edits_no_bytes(recorded_session):
    passed = recorded_session["passed"]

    assert passed["status"] == "Pass"
    assert passed["supersedes"] == recorded_session["blocked_id"]
    assert passed["checkpoint_record_id"] != recorded_session["blocked_id"]
    assert passed["unresolved"] == []
    assert passed["governing"] == recorded_session["subject_intake"]
    # The item the resolution ruled against is excluded rather than demoted to corroborating: a
    # `subject-mismatch` says in so many words that it describes a different state of the artifact.
    assert recorded_session["rival_intake"] in passed["excluded"]
    assert recorded_session["recheck_intake"] in passed["corroborating"]

    # And the `Blocked` record still stands, byte for byte: corrections take effect by supersession,
    # never by editing bytes an audit entry already hashed.
    blocked = _committed_checkpoint(recorded_session, recorded_session["blocked_id"])
    assert blocked["checkpoint"]["status"] == "Blocked"
    view = _checkpoint_view(recorded_session)
    assert (
        _summary(view, recorded_session["blocked_id"])["superseded_by"]
        == passed["checkpoint_record_id"]
    )
    assert _summary(view, passed["checkpoint_record_id"])["superseded_by"] is None


def test_the_view_and_the_recording_verb_agree_about_what_stands(recorded_session):
    view = _checkpoint_view(recorded_session)

    for key, payload in (("blocked_id", "blocked"), ("passed_id", "passed")):
        summary = _summary(view, recorded_session[key])
        derived = recorded_session[payload]
        # One pure function, two callers: the writer that refused a `Pass` and the view of what it
        # recorded cannot disagree about what stands.
        assert summary["precedence"] == {
            field: derived[field]
            for field in ("governing", "corroborating", "excluded", "unresolved")
        }, key
        # No conflict arrived after either record was made, so the flag is not raised.
        assert summary["conflict_after_record"] == [], key


# --------------------------------------------------------------------------
# 4. The fourth binding dimension, live in both directions
# --------------------------------------------------------------------------


def test_the_re_record_considers_evidence_bound_to_the_checkpoint_it_supersedes(recorded_session):
    intake = _committed(
        recorded_session,
        assessment_session._evidence_object_name(recorded_session["recheck_intake"]),
    )

    # Bound to the `chk-` id the re-record supersedes -- the seam M3A-2a left with "nothing this
    # milestone can write populates it".
    assert intake["binding"]["checkpoint_ref"] == recorded_session["blocked_id"]
    # And considered by the re-record, because the whole `supersedes` chain is one control-point
    # outcome under correction rather than a parade of strangers.
    assert recorded_session["recheck_intake"] in recorded_session["passed"]["corroborating"]


def test_a_checkpoint_outside_that_chain_excludes_the_same_item(recorded_session):
    # The other half of the dimension, and what makes the assertion above non-vacuous: the same
    # intake, reaching a record whose chain it is *not* bound to, is not evidence for that claim.
    view = _checkpoint_view(recorded_session)

    summary = _summary(view, recorded_session["second_point_id"])

    assert summary["evidence_refs"] == []
    # It is bound to this trial, so it reaches the second control point's derivation over the
    # trial-bound evidence -- and is excluded there rather than corroborating.
    assert recorded_session["recheck_intake"] in summary["current_precedence"]["excluded"]
    assert summary["conflict_after_record"] == []


# --------------------------------------------------------------------------
# 5. The G0-G5 execution records
# --------------------------------------------------------------------------


def test_the_gate_records_carry_the_catalogs_effect_and_the_executed_basis(recorded_session):
    g0, g4 = recorded_session["g0"], recorded_session["g4"]

    # Both on the executed basis: the record kind is *the G0-G5 execution records*, and the service
    # asserts the basis rather than accepting one -- `evaluate_g0_executed` is what makes an
    # executed G0 reachable at all.
    assert g0["determination_basis"] == g4["determination_basis"] == "executed"
    assert (g0["gate_id"], g0["triggered"]) == ("G0", False)
    assert (g4["gate_id"], g4["triggered"]) == ("G4", True)
    # Looked up from the frozen gate catalog, supplied by no argument of the command line.
    assert g0["primary_claim_effect"] == "none"
    assert g0["decision_state_cap"] is None
    assert g4["decision_state_cap"] == "Exploratory only"
    assert g4["dependent_tests"] == {
        "status": "Blocked",
        "refs": [recorded_session["test_case_ref"]],
    }
    assert g4["checkpoint_refs"] == [recorded_session["passed_id"]]
    # G0's determination is about the SUT's operator-invocable surface rather than about any test
    # case, which is why a gate record bound to no checkpoint is a normal state and not a gap.
    assert g0["checkpoint_refs"] == []


def test_the_gate_records_are_scoped_to_the_use_case_the_profile_declares(recorded_session):
    plan_of_record = bound_plan.read_bound_artifact(
        _layout(recorded_session["session_root"]), "assessment_plan"
    )

    assert any(USE_CASE in case["id"] for case in plan_of_record["test_cases"]), (
        "the fixture SUT profile no longer declares " + USE_CASE
    )
    for payload in (recorded_session["g0"], recorded_session["g4"]):
        assert payload["affected_scope"] == [
            {"use_case_id": USE_CASE, "layer": "behavior", "operation": "generate"}
        ]


# --------------------------------------------------------------------------
# 6. M3A's exit condition, end to end
# --------------------------------------------------------------------------


def test_m3as_exit_condition_holds_over_the_committed_bundle(recorded_session):
    root = recorded_session["session_root"]
    layout = _layout(root)
    view = _ok(*_session_argv(recorded_session), "show")

    # "an identified operator" -- resolved through the register `session open` froze, and held to
    # the role the recording verbs require.
    register = view["participants"]
    operator = [entry for entry in register["participants"] if entry["id"] == PERFORMER][0]
    assert "operator" in operator["roles"]

    # "created a session from a frozen plan of record" -- bound by content hash to the freeze.
    freeze = json.loads(
        (recorded_session["workspace_root"] / "frozen" / "freeze-record.json").read_text("utf-8")
    )
    assert layout.plan_binding["freeze_id"] == freeze["freeze_id"]
    assert layout.plan_binding["content_hashes"] == freeze["content_hashes"]

    # "followed the declared instructions" -- the trial opened on what was frozen.
    trial = _committed(
        recorded_session, assessment_session._trial_object_name(recorded_session["trial_id"])
    )
    declarations = view["declarations"]
    ref = trial["initial_state"]["developer_instructions_ref"]
    assert ref in recorded_session["required"]
    assert (
        trial["initial_state"]["developer_instructions_declaration"]
        == (declarations["developer-instructions"][ref]["declaration_id"])
    )
    assert (
        trial["initial_state"]["configuration_baseline_declaration"]
        == (declarations["configuration-baseline"]["declaration_id"])
    )

    # "a bundle whose records bind every material action, observation, artifact and evidence item to
    # the attempted test case" -- every path back to it resolves, through the records rather than
    # through this test's memory.
    assert trial["test_case_ref"] == recorded_session["test_case_ref"]
    assert sorted(trial["checkpoint_refs"]) == sorted(
        (
            recorded_session["blocked_id"],
            recorded_session["passed_id"],
            recorded_session["second_point_id"],
        )
    )
    checkpoints = checkpoint_records.load_checkpoints(layout)
    assert {record["trial_ref"] for record in checkpoints} == {recorded_session["trial_id"]}
    assert {record["control_point_index"] for record in checkpoints} == {0, 1}
    for record in checkpoints:
        # The control point's text is copied verbatim, so the record is readable without resolving
        # the plan binding -- and it is the bound plan's text, not the operator's.
        assert (
            record["control_point"]
            == recorded_session["control_points"][record["control_point_index"]]
        )
    resolutions, _ = checkpoint_records.load_resolutions_with_failures(layout)
    assert [record["checkpoint_ref"] for record in resolutions] == [recorded_session["blocked_id"]]
    for intake in evidence_service.load_intakes(layout):
        if "trial_ref" in intake["binding"]:
            assert intake["binding"]["trial_ref"] == recorded_session["trial_id"]


def test_every_control_point_of_the_attempted_test_case_has_a_recorded_outcome(recorded_session):
    # What `session close` is judged against, restated as the claim the exit condition makes: the
    # bound plan decides how many control points an attempted test case has, not the operator.
    plan_of_record = bound_plan.read_bound_artifact(
        _layout(recorded_session["session_root"]), "assessment_plan"
    )
    attempted = [
        case
        for case in plan_of_record["test_cases"]
        if case["id"] == recorded_session["test_case_ref"]
    ][0]

    view = _checkpoint_view(recorded_session)

    recorded = {
        entry["control_point_index"]
        for entry in view["checkpoints"]
        if entry["superseded_by"] is None
    }
    assert recorded == set(range(len(attempted["control_points"])))


def test_no_supported_step_required_hand_editing_a_machine_readable_artifact(recorded_session):
    root = recorded_session["session_root"]

    # Every file the assessor authored is a plain input handed over by `--file`, and every one of
    # them lives outside the session.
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


def test_every_read_surface_still_works_on_the_closed_session_and_writes_nothing(recorded_session):
    root = recorded_session["session_root"]
    before = _fingerprint(root)

    for verb in ("show", "evidence-show", "checkpoint-show", "validate"):
        exit_code, payload = _run(*_session_argv(recorded_session), verb)
        assert exit_code == 0, json.dumps(payload, indent=2)

    assert _fingerprint(root) == before


def test_closing_a_closed_session_is_idempotent_success(recorded_session):
    root = recorded_session["session_root"]
    before = _fingerprint(root)

    exit_code, payload = _run(
        *_session_argv(recorded_session), "close", "--actor", OPERATOR_ACTOR, "--confirm"
    )

    assert exit_code == 0, json.dumps(payload, indent=2)
    assert payload["data"]["idempotent"] is True
    # No second commit and no second audit entry: a script that closes twice does not fail, and
    # does not write either.
    assert _fingerprint(root) == before


def test_a_recording_verb_against_the_closed_session_refuses_and_writes_nothing(recorded_session):
    payload = recorded_session["refusals"]["session-closed"]

    assert _codes(payload) == ["session-closed"]
    assert recorded_session["wrote_nothing"]["session-closed"]


def test_close_refuses_without_confirm_and_writes_nothing(recorded_session):
    payload = recorded_session["refusals"]["confirmation-required"]

    assert _codes(payload) == ["confirmation-required"]
    assert recorded_session["wrote_nothing"]["confirmation-required"]
    # The pre-transition summary comes back with the refusal, so an assessor sees the session they
    # declined to close rather than only that they forgot a flag -- and, `--confirm` being checked
    # last, it is the summary of a session that had nothing else wrong with it.
    summary = payload["data"]
    assert summary["status"] == "open"
    assert summary["trials_in_progress"] == []
    assert summary["checkpoint_count"] == 3
    assert summary["input_checkpoint"]["status"] == (
        assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS
    )
