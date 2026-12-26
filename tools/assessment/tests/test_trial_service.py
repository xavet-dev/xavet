"""`trial_service` -- one operator attempt at one test case, built up by three verbs.

This file covers `start_trial`, and what the three verbs have in common: the schema check before a
write, the audit entries, the lock. The rest of Task 9 has its own files:

- `test_trial_service_actions.py`: `record_action` and `close_trial`;
- `test_trial_service_reading.py`: the two shared readers of `trial_records` -- `load_trial` and
  `load_trials` -- that every verb and every later view resolves a trial through, and the views.

Three properties carry this module:

1. **The plan of record answers what may be attempted.** `test_case_ref` is checked against the
   frozen bundle this session was bound to by content hash, read through `read_bound_artifact`, and
   not against anything the operator supplied. A test case the plan does not name is
   `test-case-unknown`; a bound plan whose *shape* cannot carry test cases at all is
   `plan-binding-unreachable`, which is the code every other unusable bound artifact already gets.

2. **Every refusal writes nothing.** The plan, the declarations and the register are all read before
   the first byte is written, so `session-not-open`, `test-case-unknown`, `participant-unknown` and
   `role-not-held` alike leave the manifest, the audit trail and the store exactly as they were.
   `role-not-held` is the one M3A-2a Task 7 deferred the caller-level assertion of to this task:
   `resolve_attribution` cannot itself write, and the claim worth making is that its *caller* does
   not either.

3. **The record is normalized.** All four of its lists -- `actions`, `deviations`, `evidence_refs`
   and `checkpoint_refs` -- are written as empty arrays rather than omitted, `checkpoint_refs`
   included even though no verb in this milestone ever populates it, so "nothing recorded yet" has
   one spelling. A non-`closed` record carries no `final_state`, no `closed_at` and no `review`,
   which the schema pins and this module asserts of what the service actually wrote.

Every session here is reached through `_workbench_fixtures.make_open_session`, never assembled by
hand -- its docstring gives the reason: a session built any other way asserts against a state no
supported command sequence can reach. Callers pass a non-empty `instruction_refs`, because the
fixture's default `()` produces a plan with no test cases and every trial against it would be
`test-case-unknown`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import REVIEWER
from tools.assessment.tests._trials import (
    ACTOR,
    INSTRUCTIONS_REF,
    OPERATOR,
    TEST_CASE,
    _action,
    _close,
    _document,
    _drop_declaration,
    _layout,
    _manifest,
    _open_session,
    _snapshot,
    _start,
    _started,
    _wrote_nothing,
)
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    lock,
    participant_register,
    participant_service,
    session_declarations,
    session_manifest,
    session_service,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.errors import WorkbenchError

# --------------------------------------------------------------------------
# The record a started trial leaves
# --------------------------------------------------------------------------


def test_a_trial_is_committed_and_tracked_under_its_own_object(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    assert result.ok, result.to_json()
    trial_id = result.data["trial_id"]
    assert trial_id.startswith(assessment_session.TRIAL_ID_PREFIX)
    # 32 lowercase hex after the prefix -- the `uuid4().hex` discipline every other minted
    # identifier in this package follows, and what the schema's own `evi-`/`chk-` siblings pin.
    # `re.fullmatch` over the *lowercase* hex class, not `int(..., 16) >= 0`: that predicate is true
    # for uppercase hex, for a leading `+`, and for whitespace around the digits, and the schema
    # carries `trial_id` as a plain `non_empty_string` -- so nothing else would catch it either.
    assert re.fullmatch(r"[0-9a-f]{32}", trial_id[len(assessment_session.TRIAL_ID_PREFIX) :]), (
        trial_id
    )

    expected_object = f"trial-{trial_id}"
    assert result.data["object"] == expected_object
    assert expected_object in _layout(root).objects


def test_the_committed_document_is_the_normalized_in_progress_record(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root, note="the IDE was already open")

    document = storage.read_content_addressed_object(_layout(root).path_for(result.data["object"]))
    assert document["status"] == assessment_session.TRIAL_IN_PROGRESS_STATUS
    assert document["test_case_ref"] == TEST_CASE
    assert document["session_id"] == _layout(root).session_id
    assert document["performed_by"] == _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
    # All four lists present and empty -- `checkpoint_refs` included, though nothing in this
    # milestone ever populates it: an absent list and an empty one would be two spellings of
    # "nothing recorded yet".
    assert document["actions"] == []
    assert document["deviations"] == []
    assert document["evidence_refs"] == []
    assert document["checkpoint_refs"] == []
    # And a non-`closed` record carries none of the three the schema pins to `closed`.
    assert "final_state" not in document
    assert "closed_at" not in document
    assert "review" not in document


def test_the_initial_state_names_the_declarations_the_session_was_opened_on(tmp_path):
    root = _open_session(tmp_path)
    declarations = session_declarations.load_declarations(_layout(root))

    result = _start(root, note="clean workspace")

    initial_state = result.data["initial_state"]
    assert initial_state == {
        "configuration_baseline_declaration": declarations["configuration-baseline"][
            "declaration_id"
        ],
        "developer_instructions_declaration": declarations["developer-instructions"][
            INSTRUCTIONS_REF
        ]["declaration_id"],
        "developer_instructions_ref": INSTRUCTIONS_REF,
        "notes": "clean workspace",
    }
    document = storage.read_content_addressed_object(_layout(root).path_for(result.data["object"]))
    assert document["initial_state"] == initial_state


def test_no_note_records_no_notes_key(tmp_path):
    # An empty note and no note are different facts, and only one of them is a statement the
    # operator made -- so the absent one is absent rather than "".
    root = _open_session(tmp_path)

    result = _start(root)

    assert "notes" not in result.data["initial_state"]


def test_the_returned_data_carries_the_documented_shape(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    assert set(result.data) == {
        "session",
        "trial_id",
        "test_case_ref",
        "status",
        "initial_state",
        "object",
        "path",
        "content_hash",
        "performed_by",
        "independence",
    }
    assert result.data["status"] == assessment_session.TRIAL_IN_PROGRESS_STATUS
    # No review is recorded at `trial-start`, so there is no classification to report -- and the key
    # is present all the same, so the three verbs report one shape rather than three.
    assert result.data["independence"] is None
    # And every value in it is a plain JSON tree, because `Result.data` crosses M2Db's process
    # boundary and a dataclass or a `Path` in here would be neither serializable nor transportable.
    assert json.loads(json.dumps(result.data))["trial_id"] == result.data["trial_id"]


def test_the_reported_session_is_re_read_from_disk(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    # Not the in-memory assumption that produced the manifest: the descriptor must equal what a
    # fresh load of `session.yaml` yields, `last_operation` and the new object included.
    assert result.data["session"] == session_manifest.session_descriptor(_layout(root))
    assert result.data["session"]["last_operation"]["operation_type"] == (
        assessment_session.TRIAL_STARTED_OPERATION_TYPE
    )
    assert result.data["session"]["objects"][result.data["object"]] == result.data["path"]
    # And recording does not move the session's lifecycle: `open` is where it already is.
    assert result.data["session"]["status"] == assessment_session.OPEN_STATUS


def test_the_audit_trail_gains_a_trial_started_entry(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root, actor="assessor-recorder")

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == assessment_session.TRIAL_STARTED_OPERATION_TYPE
    assert event["actor"] == "assessor-recorder"
    assert event["detail"]["trial_id"] == result.data["trial_id"]
    assert event["detail"]["test_case_ref"] == TEST_CASE
    assert (
        event["detail"]["performed_by"] == (_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"])
    )
    assert event["detail"]["developer_instructions_ref"] == INSTRUCTIONS_REF


def test_the_actor_and_the_performer_are_different_facts(tmp_path):
    # `--actor` is who ran the command and is what the audit trail records; `--performed-by` is a
    # participant id resolved against the frozen register. M3A-1 already carries the split.
    root = _open_session(tmp_path)

    result = _start(root, actor="someone-at-a-keyboard")

    document = storage.read_content_addressed_object(_layout(root).path_for(result.data["object"]))
    assert document["performed_by"] == "op-1"
    assert "someone-at-a-keyboard" not in json.dumps(document)
    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["actor"] == "someone-at-a-keyboard"


def test_a_re_attempt_is_a_new_trial_and_not_an_edit_of_the_old_one(tmp_path):
    # "One record per test-case *attempt*": two trials naming one test case is a normal state.
    root = _open_session(tmp_path)

    first = _start(root)
    second = _start(root)

    assert first.data["trial_id"] != second.data["trial_id"]
    assert first.data["object"] != second.data["object"]
    objects = _layout(root).objects
    assert first.data["object"] in objects and second.data["object"] in objects
    for result in (first, second):
        document = storage.read_content_addressed_object(
            _layout(root).path_for(result.data["object"])
        )
        assert document["test_case_ref"] == TEST_CASE


def test_the_trial_directory_is_created_by_session_init(tmp_path):
    # `trials/` and `evidence/` are two of the nine subdirectories `session init` creates, so a
    # trial lands in a directory that already exists rather than in one the writer invented.
    root = _open_session(tmp_path)

    assert (root / assessment_session.TRIALS_CATEGORY).is_dir()
    assert (root / assessment_session.EVIDENCE_CATEGORY).is_dir()

    result = _start(root)

    assert Path(result.data["path"]).parts[0] == assessment_session.TRIALS_CATEGORY


# --------------------------------------------------------------------------
# Refusals -- each writing nothing
# --------------------------------------------------------------------------


def test_a_root_that_is_not_a_session_is_refused(tmp_path):
    result = trial_service.start_trial(
        tmp_path / "nowhere", test_case_ref=TEST_CASE, performed_by="op-1", actor=ACTOR
    )

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    # And no lock file was left behind in a directory that is not a session.
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("status", ["new", "declaring"])
def test_a_session_that_is_not_open_yet_is_refused(tmp_path, status):
    # The inverse of M3A-1's `session-open`: recording attributes to a register, declarations and a
    # plan binding that are frozen -- and therefore citable -- only by `session open --confirm`.
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(
        source,
        artifact_contents={
            "assessment_plan": {
                "test_cases": [{"id": TEST_CASE, "developer_instructions_ref": INSTRUCTIONS_REF}]
            }
        },
    )
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=source, actor=ACTOR).ok
    if status == "declaring":
        assert participant_service.add_participant(
            root,
            participant=dict(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT),
            actor=ACTOR,
        ).ok
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["session-not-open"]
    assert status in result.issues[0].message
    _wrote_nothing(root, before)


def test_a_test_case_the_bound_plan_does_not_name_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, test_case_ref="tc-does-not-exist")

    assert [issue.code for issue in result.issues] == ["test-case-unknown"]
    _wrote_nothing(root, before)


def test_a_participant_the_register_does_not_carry_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, performed_by="nobody")

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    _wrote_nothing(root, before)


def test_a_participant_who_does_not_hold_the_operator_role_is_refused(tmp_path):
    # The whole of this milestone's role policy, and the caller-level half of it Task 7 deferred
    # here: the refusal is the *service's*, and it precedes every write the service makes.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    before = _snapshot(root)

    result = _start(root, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    assert REVIEWER["id"] in result.issues[0].message
    assert trial_service.TRIAL_PERFORMER_ROLE in result.issues[0].message
    _wrote_nothing(root, before)


def test_the_role_refusal_precedes_every_write_the_service_makes(tmp_path, monkeypatch):
    # Stronger than "nothing changed on disk": the writing primitives are never *reached*. Task 7
    # asserted `resolve_attribution` itself cannot write; the claim left for its first caller is
    # that the caller has not written either by the time the refusal is raised.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )

    def _forbidden(*args, **kwargs):
        raise AssertionError("start_trial wrote before it checked the role policy")

    monkeypatch.setattr(storage, "write_content_addressed_object", _forbidden)
    monkeypatch.setattr(storage, "atomic_replace_manifest", _forbidden)

    result = _start(root, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]


def test_an_operator_who_holds_other_roles_too_is_accepted(tmp_path):
    # The rule is that the `operator` role is *held*, not that it is the only one held.
    both = dict(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, roles=["reviewer", "operator"])
    root = _open_session(tmp_path, participants=(both,))

    assert _start(root, performed_by=both["id"]).ok


# --------------------------------------------------------------------------
# The bound plan is read from the plan of record, and its shape is checked
# --------------------------------------------------------------------------


def test_the_test_case_comes_from_the_bound_artifact_and_not_from_a_copy(tmp_path, monkeypatch):
    """The **outcome**, not the call. An implementation that went through `read_bound_artifact` and
    then resolved the id against some other copy would satisfy a spy perfectly, so the bundle is
    republished carrying a test case that exists nowhere else and the fixture's own `tc-1` is
    removed: the trial can only start against the first, and can only refuse the second, if the
    answer came from the plan of record."""
    root = _open_session(tmp_path)
    only_in_the_bundle = "tc-only-in-the-bundle"
    _rewrite_bound_plan(
        root,
        {
            "test_cases": [
                {
                    "id": only_in_the_bundle,
                    "developer_instructions_ref": INSTRUCTIONS_REF,
                }
            ]
        },
    )
    read = []
    real = bound_plan.read_bound_artifact

    def _spy(layout, name):
        read.append(name)
        return real(layout, name)

    monkeypatch.setattr(bound_plan, "read_bound_artifact", _spy)

    result = _start(root, test_case_ref=only_in_the_bundle)

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert document["test_case_ref"] == only_in_the_bundle
    # And the instruction ref the record froze came from that same test case.
    assert document["initial_state"]["developer_instructions_ref"] == INSTRUCTIONS_REF
    # The id the fixture's plan used to carry is gone from the plan of record, so it no longer
    # resolves -- which is what makes the assertion above a statement about *where* the answer came
    # from rather than about the id being spelled correctly.
    assert [issue.code for issue in _start(root).issues] == ["test-case-unknown"]
    # Through `read_bound_artifact`, which verifies the bytes against the digest this session was
    # bound to -- so the answer is the frozen plan's and not a drifted copy's.
    assert "assessment_plan" in read


def _rewrite_bound_plan(root: Path, plan) -> None:
    """Replace the bound bundle's `assessment_plan` **and** the digest the session recorded for it.

    Both, because `read_bound_artifact` refuses a drifted artifact as `plan-binding-drift` long
    before anything indexes it -- and drift is not what these tests are about. What they are about
    is a bundle that verifies perfectly and is nonetheless not a plan: untrusted root content,
    reaching a reader that must diagnose it rather than raise `AttributeError` at it.
    """
    layout = _layout(root)
    frozen = Path(layout.plan_binding["source_root"]) / "frozen"
    digest = "sha256:" + storage.content_hash_hex(plan)
    # Published content-addressed, exactly as `publish_frozen_bundle` publishes it: the bundle's own
    # naming rule is what `frozen_bundle.published_object_name` scans for, and a hand-named file would
    # simply not be found.
    for stale in frozen.glob("assessment_plan-*"):
        stale.unlink()
    storage.write_content_addressed_object(frozen, "assessment_plan", plan)

    manifest = _manifest(root)
    manifest["plan_binding"]["content_hashes"]["assessment_plan"] = digest
    (root / assessment_session.SESSION_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )


@pytest.mark.parametrize(
    "plan",
    [
        pytest.param(["not", "an", "object"], id="plan-is-an-array"),
        pytest.param({"test_cases": "tc-1"}, id="test-cases-is-a-string"),
        pytest.param({"test_cases": ["tc-1"]}, id="a-test-case-is-a-string"),
    ],
)
def test_a_bound_plan_whose_shape_cannot_carry_test_cases_is_refused(tmp_path, plan):
    root = _open_session(tmp_path)
    _rewrite_bound_plan(root, plan)
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]
    _wrote_nothing(root, before)


def test_a_test_case_naming_no_instruction_set_is_refused(tmp_path):
    # The test case exists and does not say which instructions its operator is to follow, which is a
    # different fact from "the plan has no such test case" and gets the different code.
    root = _open_session(tmp_path)
    _rewrite_bound_plan(root, {"test_cases": [{"id": TEST_CASE}]})
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]
    _wrote_nothing(root, before)


def test_a_plan_with_no_test_cases_at_all_refuses_the_trial_rather_than_raising(tmp_path):
    root = _open_session(tmp_path)
    _rewrite_bound_plan(root, {})
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["test-case-unknown"]
    _wrote_nothing(root, before)


# --------------------------------------------------------------------------
# The fail-closed declaration boundary, which no supported command sequence reaches
# --------------------------------------------------------------------------


def test_a_session_whose_baseline_was_removed_out_of_band_refuses_the_trial(tmp_path):
    root = _open_session(tmp_path)
    _drop_declaration(root, lambda name: name.startswith("configuration_baseline"))
    before = _snapshot(root)

    # The audit log still says that it was declared.
    assert [issue.code for issue in _start(root).issues] == ["declaration-invalid"]
    _wrote_nothing(root, before)

    _workbench_fixtures.forget_in_audit_log(
        root, assessment_session.DECLARATION_RECORDED_OPERATION_TYPE, kind="configuration-baseline"
    )
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    assert "configuration-baseline" in result.issues[0].message
    _wrote_nothing(root, before)


def test_a_session_whose_instruction_set_was_removed_out_of_band_refuses_the_trial(tmp_path):
    root = _open_session(tmp_path)
    _drop_declaration(root, lambda name: name.startswith("developer_instructions_"))
    before = _snapshot(root)

    # The audit log still says that it was declared.
    assert [issue.code for issue in _start(root).issues] == ["declaration-invalid"]
    _wrote_nothing(root, before)

    _workbench_fixtures.forget_in_audit_log(
        root, assessment_session.DECLARATION_RECORDED_OPERATION_TYPE, kind="developer-instructions"
    )
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    assert INSTRUCTIONS_REF in result.issues[0].message
    _wrote_nothing(root, before)


# --------------------------------------------------------------------------
# The pre-write schema check, and the deliberate asymmetry in what it returns
# --------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["action", "response"])
def test_an_action_that_would_leave_the_record_invalid_is_refused(tmp_path, field):
    """Reachable, not defensive: `--action ""` and `--response ""` are well-formed command lines the
    schema's `minLength: 1` refuses, so this branch is what an operator who typed an empty string
    actually gets. Validated *before* the write, so nothing reaches the store."""
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)

    result = _action(root, trial_id, **{field: ""})

    assert [issue.code for issue in result.issues] == ["trial-invalid"]
    assert result.issues[0].location == "trials"
    message = result.issues[0].message
    assert message.startswith("refusing to record a trial action that would leave the record not ")
    assert f"actions[0].{field}" in message
    # No pre-transition summary: `record_action` is additive and takes no `--confirm`, so it has no
    # summary to carry -- the asymmetry with `close_trial` below is deliberate.
    assert result.data is None
    _wrote_nothing(root, before)


@pytest.mark.parametrize(
    "kwargs, field",
    [
        ({"final_state": ""}, "final_state.observed"),
        ({"deviations": ("",)}, "deviations[0].description"),
    ],
)
def test_a_close_that_would_leave_the_record_invalid_is_refused(tmp_path, kwargs, field):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _action(root, trial_id)
    before = _snapshot(root)

    result = _close(root, trial_id, **kwargs)

    assert [issue.code for issue in result.issues] == ["trial-invalid"]
    assert result.issues[0].location == "trials"
    message = result.issues[0].message
    assert message.startswith("refusing to close a trial into a record that is not schema-valid: ")
    assert field in message
    # And it *does* carry the pre-transition summary, exactly as its `confirmation-required` path
    # does: every refusal from the confirmation point on reports the record as it stands.
    assert result.data == {
        "trial_id": trial_id,
        "status": assessment_session.TRIAL_IN_PROGRESS_STATUS,
        "action_count": 1,
        "deviation_count": len(kwargs.get("deviations", ())),
    }
    _wrote_nothing(root, before)
    # The trial is still open, so the refusal cost the operator nothing but the command.
    assert _close(root, trial_id).ok


# --------------------------------------------------------------------------
# What the record and the audit entry actually say
# --------------------------------------------------------------------------


def test_every_reported_content_hash_is_the_digest_of_the_document_it_names(tmp_path):
    """`content_hash` travels in `data` and in the audit `detail`, and nothing else compares it with
    the record. A hash taken over the wrong value would be a citation of a document that does not
    exist, and no other test recomputes it."""
    root = _open_session(tmp_path)
    started = _start(root)
    trial_id = started.data["trial_id"]
    acted = _action(root, trial_id)
    closed = _close(root, trial_id)

    for result in (started, acted, closed):
        # By `path`, not by the slot: all three write into one slot and the manifest names only the
        # last version, while each `content_hash` is about the version its own call produced.
        document = storage.read_content_addressed_object(root / result.data["path"])
        assert result.data["content_hash"] == storage.content_digest(document)

    # And the audit entry names the same digest as the result that produced it, so the trail cites
    # the version it is about rather than whichever was nearest.
    events = [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)[-3:]]
    assert [event["detail"]["content_hash"] for event in events] == [
        started.data["content_hash"],
        acted.data["content_hash"],
        closed.data["content_hash"],
    ]


def test_the_close_audit_entry_names_the_reviewer_and_the_counts(tmp_path):
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    _action(root, trial_id)
    _action(root, trial_id)

    _close(
        root,
        trial_id,
        deviations=("the menu is missing", "the export dialog blocked"),
        reviewed_by=REVIEWER["id"],
        execution_independent=True,
    )

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == assessment_session.TRIAL_CLOSED_OPERATION_TYPE
    assert event["detail"]["trial_id"] == trial_id
    assert event["detail"]["performed_by"] == OPERATOR
    assert event["detail"]["reviewed_by"] == REVIEWER["id"]
    assert event["detail"]["action_count"] == 2
    assert event["detail"]["deviation_count"] == 2


def test_a_close_with_no_review_records_a_null_reviewer_rather_than_omitting_the_key(tmp_path):
    # The absence of a review is not a review that failed, and the trail has to be able to tell
    # those apart.
    root = _open_session(tmp_path)
    trial_id = _started(root)

    _close(root, trial_id)

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert "reviewed_by" in event["detail"]
    assert event["detail"]["reviewed_by"] is None


def test_the_recorded_timestamps_are_utc_and_one_close_reads_the_clock_once(tmp_path):
    """`closed_at`, `final_state.observed_at` and every `deviations[].recorded_at` come from **one**
    clock read, so a record cannot say a deviation was noted before the state it was noted with was
    observed. Asserted nowhere else."""
    root = _open_session(tmp_path)
    trial_id = _started(root)
    action = _action(root, trial_id)

    closed = _close(root, trial_id, deviations=("a", "b"))

    document = _document(root, closed.data["object"])
    closed_at = document["closed_at"]
    assert document["final_state"]["observed_at"] == closed_at
    assert [entry["recorded_at"] for entry in document["deviations"]] == [closed_at, closed_at]
    # UTC, `Z`-suffixed and `date-time`-shaped -- the form the schema's `format: date-time` accepts
    # and the one every other record in this package carries.
    for stamp in (document["started_at"], document["actions"][0]["occurred_at"], closed_at):
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", stamp), stamp
    assert action.ok


# --------------------------------------------------------------------------
# The lock, and the order every mutating service takes it in
# --------------------------------------------------------------------------


@pytest.mark.parametrize("verb", ["start_trial", "record_action", "close_trial"])
def test_every_writing_trial_verb_locks_before_it_loads(tmp_path, monkeypatch, verb):
    # A manifest read before the lock is a manifest another process may replace before the
    # read-modify-commit cycle closes over it. The shared spy asserts the lock is *held at the
    # instant the manifest is read* -- the property itself rather than a proxy for it -- and it is
    # installed on `session_manifest._load_layout`, the loader these services use. Every sibling
    # service pins this; without it `trial_service` would be the one that does not.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    calls = {
        "start_trial": lambda: _start(root),
        "record_action": lambda: _action(root, trial_id),
        "close_trial": lambda: _close(root, trial_id),
    }
    result = calls[verb]()

    assert result.ok, result.to_json()
    assert order[:2] == ["lock", "load"]


def test_trial_service_calls_the_lock_and_the_loader_through_module_attributes():
    # The ordering test above patches `lock.acquire_workspace_lock` and
    # `session_manifest._load_layout` on the module objects; a `from ... import` binding here
    # would silently defeat both patches and make that assertion vacuous. The same source-level
    # guard every sibling service's suite applies to its own module.
    source = Path(trial_service.__file__).read_text(encoding="utf-8")

    assert "lock.acquire_workspace_lock(" in source
    assert "session_manifest._load_layout(" in source
    # The readers take no lock and load nothing, which `test_trial_service_reading.py`
    # shows with a patch on `lock`.
    for module in (trial_service, trial_records):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "import acquire_workspace_lock" not in source
        assert "import _load_layout" not in source


@pytest.mark.parametrize("verb", ["start_trial", "record_action", "close_trial"])
def test_a_locked_workspace_refuses_every_writing_trial_verb(tmp_path, verb):
    # `workspace-locked`, not a wait and not a crash: another process holding the lock is a fact
    # about the workspace, and every other mutating service in the package pins it.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)

    calls = {
        "start_trial": lambda: _start(root),
        "record_action": lambda: _action(root, trial_id),
        "close_trial": lambda: _close(root, trial_id),
    }
    with lock.acquire_workspace_lock(root):
        result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["workspace-locked"]
    _wrote_nothing(root, before)


@pytest.mark.parametrize("verb", ["start_trial", "record_action", "close_trial"])
def test_an_unaudited_prior_operation_refuses_every_writing_trial_verb(tmp_path, verb):
    # The commit protocol's precondition, over this module's three writers: a manifest carrying a
    # `last_operation` whose audit entry was never appended is the one state the recoverable
    # protocol exists to survive, and no further operation may be committed until it is repaired.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    log = root / "audit" / "audit-log.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    before = _snapshot(root)

    calls = {
        "start_trial": lambda: _start(root),
        "record_action": lambda: _action(root, trial_id),
        "close_trial": lambda: _close(root, trial_id),
    }
    result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    # The manifest and the audit trail, not the store: the precondition is checked inside
    # `commit_workspace_change`, which runs after the content-addressed object is published, so the
    # refused write leaves an orphan on disk that nothing names -- which is the protocol's own
    # orphan-rather-than-delete rule and not a partial commit. What must not move is what a reader
    # resolves through.
    assert _snapshot(root)[:2] == before[:2]


# --------------------------------------------------------------------------
# The module's place in the package
# --------------------------------------------------------------------------


def test_the_service_never_raises_and_the_module_imports_no_service_above_it(tmp_path):
    # The import direction Task 1 exists to establish: `trial_service` reads what it needs from
    # the reader modules below it, `trial_records` among them, so `session_view_service` and the
    # others made out of `session_service` stay free to import both for `session show`. A cycle
    # would make one of them unimportable.
    for module in (trial_service, trial_records):
        imported = _workbench_fixtures.imported_names(Path(module.__file__))

        assert imported.isdisjoint(_workbench_fixtures.SESSION_SERVICE_FAMILY), sorted(imported)
        assert "evidence_service" not in imported, sorted(imported)

    # And the "does not raise" half of the service contract, over the one input that is neither a
    # session nor a path anything could be read from.
    result = trial_service.start_trial(
        tmp_path / "missing", test_case_ref=TEST_CASE, performed_by="op-1", actor=ACTOR
    )
    assert not result.ok
    assert isinstance(result.issues[0].code, str)


def test_an_unusable_actor_is_refused_before_the_store_is_touched(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, actor="")

    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    _wrote_nothing(root, before)


def test_resolve_attribution_is_asked_for_the_operator_role(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = {}
    real = participant_register.resolve_attribution

    def _spy(register, **kwargs):
        seen.update(kwargs)
        return real(register, **kwargs)

    monkeypatch.setattr(participant_register, "resolve_attribution", _spy)

    assert _start(root).ok

    assert seen["required_role"] == "operator"
    assert seen["performed_by"] == _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]


def test_a_register_edited_out_of_band_is_diagnosed_rather_than_crashing(tmp_path):
    # Root content is untrusted. A register whose bytes no longer hash to the name they
    # are filed under must reach the CLI as a diagnosis, never as exit 3 out of a reader.
    root = _open_session(tmp_path)
    _layout(root).path_for(assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME).write_text(
        "{}", encoding="utf-8"
    )
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    _wrote_nothing(root, before)
    with pytest.raises(WorkbenchError):
        participant_register.load_participant_register(_layout(root))
