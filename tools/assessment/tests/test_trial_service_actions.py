"""`trial_service.record_action` and `close_trial` (M3A-2a): what each commits, the review a close
can carry, and what both refuse."""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import REVIEWER
from tools.assessment.tests._trials import (
    ACTOR,
    OPERATOR,
    TEST_CASE,
    _action,
    _close,
    _document,
    _drop_declaration,
    _layout,
    _manifest,
    _open_session,
    _repoint,
    _snapshot,
    _start,
    _started,
    _write_manifest,
    _wrote_nothing,
)
from tools.assessment.workbench import (
    assessment_session,
    participant_register,
    session_manifest,
    storage,
    trial_service,
)

#: A second *operator*, so an action may be attributed to somebody other than the participant who
#: started the trial -- the methodology's "the work may be split between several people".
SECOND_OPERATOR = {
    "id": "op-2",
    "name": "Sam Operator",
    "organization": "Independent Assessors Ltd",
    "roles": ["operator"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}

#: A registered operator who is *not* organizationally independent of the SUT vendor, so a review
#: attested `execution_independent` still classifies as not independent overall (M1 Decision #9: no
#: single flag is sufficient).
EMBEDDED_OPERATOR = {
    "id": "op-vendor",
    "name": "Val Vendor",
    "organization": "SUT Vendor GmbH",
    "roles": ["operator"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": False,
        "relationship_to_sut": "employed by the SUT vendor",
    },
}


def _track_evidence(root: Path, intake_id: str) -> str:
    """Track one evidence-intake slot by hand, standing in for `evidence-add`.

    `trial_service` must never import `evidence_service`, which stands above it in the import order.
    What `record_action` actually asks is whether this session tracks the slot the id names
    (`assessment_session._evidence_object_name`), so tracking the slot is exactly the precondition
    under test and not an approximation of it.
    """
    name = assessment_session._evidence_object_name(intake_id)
    path = storage.write_content_addressed_object(
        root / assessment_session.EVIDENCE_CATEGORY, name, {"intake_id": intake_id}
    )
    _repoint(root, name, path)
    return intake_id


# --------------------------------------------------------------------------
# `record_action` -- one commit per action, dense 1-based sequences
# --------------------------------------------------------------------------


def test_three_actions_produce_dense_one_based_sequences_and_three_commits(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    audit_before = len(_workbench_fixtures.read_audit_log_lines(root))

    results = [
        _action(root, trial_id, action=f"step {index}", response=f"response {index}")
        for index in (1, 2, 3)
    ]

    assert all(result.ok for result in results), [r.to_json() for r in results]
    assert [result.data["sequence"] for result in results] == [1, 2, 3]
    assert [result.data["action_count"] for result in results] == [1, 2, 3]

    document = _document(root, results[-1].data["object"])
    assert [entry["sequence"] for entry in document["actions"]] == [1, 2, 3]
    assert [entry["action"] for entry in document["actions"]] == [
        "step 1",
        "step 2",
        "step 3",
    ]
    assert [entry["response"] for entry in document["actions"]] == [
        "response 1",
        "response 2",
        "response 3",
    ]

    # One commit per action: three new audit entries and three distinct content hashes.
    events = _workbench_fixtures.read_audit_log_lines(root)[audit_before:]
    assert len(events) == 3
    assert [json.loads(line)["event_type"] for line in events] == (
        [assessment_session.TRIAL_ACTION_RECORDED_OPERATION_TYPE] * 3
    )
    assert len({result.data["content_hash"] for result in results}) == 3


def test_each_action_writes_a_new_version_and_orphans_the_previous_one(tmp_path):
    # The participant register's own versioning rule: a new content-addressed object per version,
    # the manifest entry repointed, and the previous object left on disk because deleting it would
    # remove content an earlier audit entry names.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    trial_object = assessment_session._trial_object_name(trial_id)

    paths = [_action(root, trial_id, action=f"step {i}").data["path"] for i in (1, 2, 3)]

    assert len(set(paths)) == 3
    # Four objects in `trials/`: the started record plus one per action, none of them removed.
    on_disk = sorted(path.name for path in (root / assessment_session.TRIALS_CATEGORY).iterdir())
    assert len(on_disk) == 4
    # And exactly one of them is what the manifest now names -- one slot, four versions.
    assert _layout(root).objects[trial_object] == paths[-1]
    for path in paths:
        assert (root / path).exists()


def test_an_action_records_its_note_and_its_evidence_and_omits_an_absent_note(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "0" * 32)

    with_note = _action(root, trial_id, note="the dialog took a while", evidence_refs=[intake])
    without = _action(root, trial_id)

    document = _document(root, without.data["object"])
    assert document["actions"][0]["notes"] == "the dialog took a while"
    assert document["actions"][0]["evidence_refs"] == [intake]
    assert "notes" not in document["actions"][1]
    # An action that cited none cites none -- present and empty, never absent.
    assert document["actions"][1]["evidence_refs"] == []
    assert with_note.data["evidence_refs"] == [intake]
    assert without.data["evidence_refs"] == []


def test_cited_evidence_is_folded_into_the_trials_own_refs_once(tmp_path):
    # The trial names every item cited from it, in first-citation order and without repeats: that
    # is what makes `evidence_refs` reachable by a verb at all, rather than a frozen field only
    # hand-editing could populate -- and no supported workflow requires that.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    # Cited **out of** sorted order on purpose: two ids whose lexicographic order is the reverse of
    # their citation order, so a fold that sorted instead of preserving first-citation order fails
    # here rather than passing by coincidence.
    first = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "9" * 32)
    second = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "1" * 32)
    assert sorted([first, second]) == [second, first]

    _action(root, trial_id, evidence_refs=[first])
    result = _action(root, trial_id, evidence_refs=[second, first])

    document = _document(root, result.data["object"])
    assert document["evidence_refs"] == [first, second]
    assert document["actions"][1]["evidence_refs"] == [second, first]


def _in_progress_trial() -> dict:
    """A trial with one action, one deviation and one cited item, as `load_trial` returns it."""
    return {
        "trial_id": "tri-1",
        "performed_by": OPERATOR,
        "status": assessment_session.TRIAL_IN_PROGRESS_STATUS,
        "actions": [{"sequence": 1, "evidence_refs": ["evi-9"]}],
        "deviations": [{"description": "the menu is missing"}],
        "evidence_refs": ["evi-9"],
        "checkpoint_refs": [],
    }


def test_appending_an_action_leaves_the_trial_it_was_given_unchanged():
    trial = _in_progress_trial()

    updated = trial_service._with_action(
        trial,
        action="export",
        response="exported",
        performed_by=OPERATOR,
        # One item cited before, and one cited twice by this action.
        evidence_refs=("evi-5", "evi-9", "evi-5"),
        note=None,
    )

    assert trial == _in_progress_trial()
    assert updated["evidence_refs"] == ["evi-9", "evi-5"]
    assert updated["actions"][:-1] == trial["actions"]
    # The action itself says what was cited, as it was cited.
    assert updated["actions"][-1]["sequence"] == 2
    assert updated["actions"][-1]["evidence_refs"] == ["evi-5", "evi-9", "evi-5"]


def test_closing_leaves_the_trial_and_the_review_it_was_given_unchanged():
    trial = trial_service._with_action(
        _in_progress_trial(),
        action="export",
        response="exported",
        performed_by=OPERATOR,
        evidence_refs=("evi-9", "evi-5"),
        note=None,
    )
    before = copy.deepcopy(trial)
    review = {"reviewed_by": REVIEWER["id"], "execution_independent": True}

    updated = trial_service._closed(
        trial,
        final_state="project closed",
        performed_by=SECOND_OPERATOR["id"],
        deviations=("the export dialog blocked",),
        review=review,
    )

    assert trial == before
    assert updated["status"] == assessment_session.TRIAL_CLOSED_STATUS
    # An item two actions cite stays one item of the closed trial.
    assert updated["evidence_refs"] == ["evi-9", "evi-5"]
    assert updated["actions"] == trial["actions"]
    assert [entry["description"] for entry in updated["deviations"]] == [
        "the menu is missing",
        "the export dialog blocked",
    ]
    # Recorded by who closes the trial, not by who started it.
    assert updated["performed_by"] == OPERATOR
    assert updated["deviations"][-1]["performed_by"] == SECOND_OPERATOR["id"]
    assert updated["review"] == review
    assert updated["review"] is not review


def test_the_returned_action_data_carries_the_documented_shape(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _action(root, trial_id)

    assert set(result.data) == {
        "session",
        "trial_id",
        "sequence",
        "action_count",
        "evidence_refs",
        "object",
        "path",
        "content_hash",
    }
    assert result.data["session"] == session_manifest.session_descriptor(_layout(root))
    assert json.loads(json.dumps(result.data))["trial_id"] == trial_id


def test_the_action_audit_entry_names_the_step_and_the_actor(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    cited = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "9" * 32)

    result = _action(root, trial_id, actor="someone-at-a-keyboard", evidence_refs=[cited])

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == assessment_session.TRIAL_ACTION_RECORDED_OPERATION_TYPE
    assert event["actor"] == "someone-at-a-keyboard"
    assert event["detail"]["trial_id"] == trial_id
    assert event["detail"]["sequence"] == result.data["sequence"]
    assert event["detail"]["performed_by"] == OPERATOR
    assert event["detail"]["evidence_refs"] == [cited]


def test_an_action_may_name_a_different_operator_than_the_trial(tmp_path):
    # "The work may be split between several people", and the protocol records who performed every
    # action -- so `actions[].performed_by` need not equal the record's own.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, SECOND_OPERATOR),
    )
    trial_id = _started(root)

    result = _action(root, trial_id, performed_by=SECOND_OPERATOR["id"])

    document = _document(root, result.data["object"])
    assert document["performed_by"] == OPERATOR
    assert document["actions"][0]["performed_by"] == SECOND_OPERATOR["id"]


def test_each_action_performer_is_independently_held_to_the_operator_role(tmp_path):
    # The trial's own performer holding `operator` does not carry a step performed by somebody who
    # does not: both are checked, and the check is against the frozen register.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    before = _snapshot(root)

    result = _action(root, trial_id, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    assert REVIEWER["id"] in result.issues[0].message
    _wrote_nothing(root, before)


# --------------------------------------------------------------------------
# `close_trial` -- terminal, and therefore confirmed
# --------------------------------------------------------------------------


# Not merely truthy: `review_plan`, `freeze_plan` and `repair_workspace` have the same cases.
@pytest.mark.parametrize("confirmed", [False, "no", 1])
def test_closing_without_confirmation_refuses_and_writes_nothing(tmp_path, confirmed):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _action(root, trial_id)
    _action(root, trial_id)
    before = _snapshot(root)

    result = _close(
        root, trial_id, confirmed=confirmed, deviations=("step 4 skipped: menu item absent",)
    )

    assert [issue.code for issue in result.issues] == ["confirmation-required"]
    _wrote_nothing(root, before)
    # The pre-transition summary, in `data` -- the `open_session`/`repair_session` shape, so the
    # operator sees what closing would freeze rather than only that a flag was missing.
    assert result.data == {
        "trial_id": trial_id,
        "status": assessment_session.TRIAL_IN_PROGRESS_STATUS,
        "action_count": 2,
        "deviation_count": 1,
    }
    # And the trial is still open afterwards: a refusal is not half a transition.
    assert _document(root, assessment_session._trial_object_name(trial_id))["status"] == (
        assessment_session.TRIAL_IN_PROGRESS_STATUS
    )


def test_confirmed_is_keyword_only_and_has_no_default():
    # A consequential operation whose confirmation could be supplied positionally by accident, or
    # defaulted to `True`, would not be one.
    parameter = inspect.signature(trial_service.close_trial).parameters["confirmed"]
    assert parameter.kind == inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty


def test_closing_with_confirmation_records_the_final_state_and_the_deviations(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _action(root, trial_id)

    result = _close(
        root,
        trial_id,
        final_state="project closed, workspace clean",
        deviations=("step 4 skipped: menu item absent", "step 6 needed a restart"),
    )

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert document["status"] == assessment_session.TRIAL_CLOSED_STATUS
    assert document["final_state"]["observed"] == "project closed, workspace clean"
    assert document["final_state"]["observed_at"] == document["closed_at"]
    assert [entry["description"] for entry in document["deviations"]] == [
        "step 4 skipped: menu item absent",
        "step 6 needed a restart",
    ]
    # The deviations are attributed to the operator who recorded them, as the final state is.
    assert {entry["performed_by"] for entry in document["deviations"]} == {OPERATOR}
    # And the record carries no review, because none was given.
    assert "review" not in document

    assert set(result.data) == {
        "session",
        "trial_id",
        "status",
        "final_state",
        "deviations",
        "action_count",
        "review",
        "independence",
        "object",
        "path",
        "content_hash",
    }
    assert result.data["review"] is None
    assert result.data["independence"] is None
    assert result.data["action_count"] == 1
    assert json.loads(json.dumps(result.data))["trial_id"] == trial_id

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == assessment_session.TRIAL_CLOSED_OPERATION_TYPE
    assert event["detail"]["trial_id"] == trial_id
    assert event["detail"]["deviation_count"] == 2


def test_a_trial_closed_with_no_deviations_records_an_empty_list(tmp_path):
    # Empty is a claim, not an omission: the operator recorded no deviation.
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _close(root, trial_id)

    assert _document(root, result.data["object"])["deviations"] == []
    assert result.data["deviations"] == []


# --------------------------------------------------------------------------
# The review pair on `trial-close`
# --------------------------------------------------------------------------


def test_a_review_pair_lands_on_the_closed_record_with_its_classification(tmp_path):
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)

    result = _close(root, trial_id, reviewed_by=REVIEWER["id"], execution_independent=True)

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert document["review"] == {
        "reviewed_by": REVIEWER["id"],
        "execution_independent": True,
    }
    assert result.data["review"] == document["review"]
    # All three explicit flags reported beside the verdict: no one of them substitutes for another
    # (M1 Decision #9), so a reader given only `independent` could not tell which held.
    assert result.data["independence"] == {
        "separate_reviewer": True,
        "execution_independent": True,
        "organizationally_independent": True,
        "independent": True,
    }


def test_the_review_resolves_through_resolve_attribution(tmp_path, monkeypatch):
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    seen = {}
    real = participant_register.resolve_attribution

    def _spy(register, **kwargs):
        seen.update(kwargs)
        return real(register, **kwargs)

    monkeypatch.setattr(participant_register, "resolve_attribution", _spy)

    assert _close(root, trial_id, reviewed_by=REVIEWER["id"], execution_independent=False).ok

    # The pair unchanged, and the same role rule -- one attribution entry point, not a second one.
    assert seen["review"] == {
        "reviewed_by": REVIEWER["id"],
        "execution_independent": False,
    }
    assert seen["required_role"] == "operator"


def test_a_self_review_is_recorded_as_non_independent_rather_than_refused(tmp_path):
    # M1 Decision #9's branch, kept reachable: refusing a self-review here would make it
    # unreachable by a second route, and deciding what one is worth is M3C's job.
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _close(root, trial_id, reviewed_by=OPERATOR, execution_independent=True)

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["review"]["reviewed_by"] == OPERATOR
    assert result.data["independence"]["separate_reviewer"] is False
    assert result.data["independence"]["independent"] is False


def test_a_reviewer_who_is_not_organizationally_independent_is_recorded_too(tmp_path):
    root = _open_session(
        tmp_path,
        participants=(
            _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT,
            EMBEDDED_OPERATOR,
        ),
    )
    trial_id = _started(root)

    result = _close(root, trial_id, reviewed_by=EMBEDDED_OPERATOR["id"], execution_independent=True)

    assert result.ok, result.to_json()
    assert result.data["independence"] == {
        "separate_reviewer": True,
        "execution_independent": True,
        "organizationally_independent": False,
        "independent": False,
    }


@pytest.mark.parametrize(
    "half",
    [
        pytest.param({"reviewed_by": "rev-1"}, id="reviewer-without-the-claim"),
        pytest.param({"execution_independent": True}, id="claim-without-a-reviewer"),
        pytest.param({"execution_independent": False}, id="false-claim-without-a-reviewer"),
    ],
)
def test_half_a_review_is_refused_and_writes_nothing(tmp_path, half):
    # The pair is required together and optional as a whole -- the shape M1's frozen checkpoint and
    # gate records carry. Checked in the service so the rule has one home, and a protocol caller
    # that never sees `argparse` gets the same answer.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    before = _snapshot(root)

    result = _close(root, trial_id, **half)

    assert [issue.code for issue in result.issues] == ["review-incomplete"]
    _wrote_nothing(root, before)


def test_the_review_refusal_precedes_the_confirmation_check(tmp_path):
    # "What is actually wrong" ahead of "you forgot a flag" -- `open_session`'s stated ordering.
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _close(root, trial_id, confirmed=False, reviewed_by=OPERATOR)

    assert [issue.code for issue in result.issues] == ["review-incomplete"]


def test_a_reviewer_the_register_does_not_carry_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)

    result = _close(root, trial_id, reviewed_by="nobody", execution_independent=True)

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    _wrote_nothing(root, before)


def test_the_reviewer_is_not_held_to_the_operator_role(tmp_path):
    # `required_role` constrains the *performer* only: a role rule over the reviewer would make
    # Decision #9's self-review branch unreachable by a second route, and a reviewer is precisely
    # who a `reviewer` participant is.
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)

    assert _close(root, trial_id, reviewed_by=REVIEWER["id"], execution_independent=True).ok


# --------------------------------------------------------------------------
# Refusals shared by both verbs
# --------------------------------------------------------------------------


def test_an_unknown_trial_is_refused_by_both_verbs(tmp_path):
    root = _open_session(tmp_path)
    _started(root)
    before = _snapshot(root)
    unknown = assessment_session.TRIAL_ID_PREFIX + "f" * 32

    for result in (_action(root, unknown), _close(root, unknown)):
        assert [issue.code for issue in result.issues] == ["trial-unknown"]
        assert unknown in result.issues[0].message
    _wrote_nothing(root, before)


def test_a_closed_trial_refuses_a_further_action_and_a_second_close(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    assert _close(root, trial_id).ok
    before = _snapshot(root)

    for result in (_action(root, trial_id), _close(root, trial_id)):
        assert [issue.code for issue in result.issues] == ["trial-closed"]
        assert trial_id in result.issues[0].message
    _wrote_nothing(root, before)


def test_an_evidence_id_no_intake_carries_is_refused(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)
    unknown = assessment_session.EVIDENCE_ID_PREFIX + "a" * 32

    result = _action(root, trial_id, evidence_refs=[unknown])

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    assert unknown in result.issues[0].message
    _wrote_nothing(root, before)


def test_every_unknown_evidence_id_is_named_rather_than_only_the_first(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    known = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "3" * 32)
    first = assessment_session.EVIDENCE_ID_PREFIX + "b" * 32
    second = assessment_session.EVIDENCE_ID_PREFIX + "c" * 32

    result = _action(root, trial_id, evidence_refs=[first, known, second])

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    assert first in result.issues[0].message
    assert second in result.issues[0].message


def test_an_id_naming_an_intakes_bytes_slot_is_not_an_intake(tmp_path):
    # The copied bytes of an intake are tracked beside its record, under
    # `_bytes_object_name(_evidence_object_name(id))` -- so the id `<intake_id>_bytes` *composes*
    # the bytes slot's name exactly. A membership test over the composed name alone would accept
    # it, and the trial would then cite a reference that resolves to no record on any read, which
    # is the one failure this check exists to prevent.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake = _track_evidence(root, assessment_session.EVIDENCE_ID_PREFIX + "4" * 32)
    bytes_name = assessment_session._bytes_object_name(
        assessment_session._evidence_object_name(intake)
    )
    path = storage.write_content_addressed_object(
        root / assessment_session.EVIDENCE_CATEGORY, bytes_name, {"not": "a record"}
    )
    _repoint(root, bytes_name, path)
    impostor = intake + assessment_session._BYTES_OBJECT_SUFFIX
    # The composition really does name the tracked bytes slot -- otherwise this test would pass
    # for the wrong reason.
    assert assessment_session._evidence_object_name(impostor) == bytes_name
    assert bytes_name in _layout(root).objects
    before = _snapshot(root)

    result = _action(root, trial_id, evidence_refs=[impostor])

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    assert impostor in result.issues[0].message
    _wrote_nothing(root, before)


@pytest.mark.parametrize("performer", ["record_action", "close_trial"])
def test_a_performer_without_the_operator_role_is_refused_by_both_verbs(tmp_path, performer):
    root = _open_session(
        tmp_path,
        participants=(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    )
    trial_id = _started(root)
    before = _snapshot(root)

    call = _action if performer == "record_action" else _close
    result = call(root, trial_id, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    _wrote_nothing(root, before)


def test_a_session_that_is_no_longer_open_refuses_both_verbs(tmp_path):
    # A hand-mutated status, and deliberately: `session open --confirm` is one-way, so no supported
    # command sequence walks an open session back. What the check is worth is that both verbs
    # refuse to record against a session whose register and declarations are not frozen. The log
    # says this one was opened, so since M3C the refusal names the edit and not a phase.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    manifest = _manifest(root)
    manifest["status"] = "declaring"
    _write_manifest(root, manifest)
    before = _snapshot(root)

    for result in (_action(root, trial_id), _close(root, trial_id)):
        assert [(issue.code, issue.location) for issue in result.issues] == [
            ("workspace-manifest-invalid", "status")
        ]
    _wrote_nothing(root, before)


def test_a_root_that_is_not_a_session_is_refused_by_both_verbs(tmp_path):
    missing = tmp_path / "nowhere"
    trial_id = assessment_session.TRIAL_ID_PREFIX + "0" * 32

    for result in (_action(missing, trial_id), _close(missing, trial_id)):
        assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert not missing.exists()


def test_an_unusable_actor_is_refused_before_either_verb_touches_the_store(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)

    for result in (_action(root, trial_id, actor=""), _close(root, trial_id, actor="")):
        assert [issue.code for issue in result.issues] == ["operation-invalid"]
    _wrote_nothing(root, before)


# Everything is wrong at once in the next three tests, and is put right one thing at a time: each
# step shows that its refusal stands in front of all the later ones.


def _refused_in_order(call, arguments: dict, steps) -> None:
    """Call with the faulty `arguments`; after each expected code, correct what `steps` names."""
    for code, correction in steps:
        result = call(**arguments)
        assert [issue.code for issue in result.issues] == [code]
        arguments = {**arguments, **correction}


def test_the_refusals_of_a_start_come_in_one_fixed_order(tmp_path):
    root = _open_session(tmp_path)
    _drop_declaration(root, lambda name: name.startswith("configuration_baseline"))
    before = _snapshot(root)

    _refused_in_order(
        lambda **arguments: _start(root, **arguments),
        {"test_case_ref": "tc-does-not-exist", "performed_by": "nobody", "actor": ""},
        [("test-case-unknown", {"test_case_ref": TEST_CASE}), ("declaration-invalid", {})],
    )
    _wrote_nothing(root, before)


def test_the_refusals_of_an_action_come_in_one_fixed_order(tmp_path):
    root = _open_session(tmp_path)
    closed, trial_id = _started(root), _started(root)
    assert _close(root, closed).ok
    before = _snapshot(root)

    _refused_in_order(
        lambda **arguments: _action(root, **arguments),
        {
            "trial_id": closed,
            "evidence_refs": [assessment_session.EVIDENCE_ID_PREFIX + "a" * 32],
            "performed_by": "nobody",
            "action": "\udcff",
            "actor": "",
        },
        [
            ("trial-closed", {"trial_id": trial_id}),
            ("evidence-unknown", {"evidence_refs": []}),
            ("participant-unknown", {"performed_by": OPERATOR}),
            ("object-not-serializable", {"action": ""}),
            ("operation-invalid", {"actor": ACTOR}),
            ("trial-invalid", {}),
        ],
    )
    _wrote_nothing(root, before)


def test_the_refusals_of_a_close_come_in_one_fixed_order(tmp_path):
    root = _open_session(tmp_path)
    closed, trial_id = _started(root), _started(root)
    assert _close(root, closed).ok
    before = _snapshot(root)

    _refused_in_order(
        lambda **arguments: _close(root, **arguments),
        {
            "trial_id": closed,
            "reviewed_by": OPERATOR,
            "performed_by": "nobody",
            "confirmed": False,
            "final_state": "\udcff",
            "actor": "",
        },
        [
            ("trial-closed", {"trial_id": trial_id}),
            ("review-incomplete", {"reviewed_by": None}),
            ("participant-unknown", {"performed_by": OPERATOR}),
            ("confirmation-required", {"confirmed": True}),
            ("object-not-serializable", {"final_state": ""}),
            ("operation-invalid", {"actor": ACTOR}),
            ("trial-invalid", {}),
        ],
    )
    _wrote_nothing(root, before)
