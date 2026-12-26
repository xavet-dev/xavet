"""`session close --confirm`, the terminal transition, and the `closed` status.

M3A-1 declared three statuses and said so in as many words: *"There is deliberately no `closed`: a
session closes when its checkpoints are complete and no checkpoint exists yet, so declaring that
status now would be a contract asserting a transition nothing can perform."* M3A-2b's Tasks 8-11
built the checkpoints, so the transition exists and the status arrives with it.

Most of this module is about **ordering**, because that is where the design lives. `close_session`
runs ten checks and refuses on the first failure, so every ordering claim is asserted against a
session that is broken in the *later* way as well -- against a session where everything else passes,
the claim is not exercised at all and the test would go on passing with the checks in any order.

1. `status == "closed"` -> **idempotent success**, no second commit and no second audit entry.
   Checked first, so a script that closes twice does not fail.
2. `status != "open"` -> `session-not-open`.
3. the plan binding verifies.
4. an input checkpoint exists and is `closed`.
5. no trial is `in-progress`.
6. every control point of every **attempted** test case has a checkpoint record.
7. no current recorded outcome rests on evidence that has since come into conflict
   (`conflict-after-record`, added review round 5). Tested in `test_session_close_supportable.py`.
8. the commit precondition -- `commit`'s own function, called rather than restated.
9. every closed trial the architecture oracle can decide has a comparison (M3C).
10. `--confirm` last, so an assessor who confirmed an unclosable session is told what is actually
   wrong with it.

The other half is what `closed` *means*: it is terminal, it refuses every recording verb with
`session-closed` -- checked **before** `_session_not_open_issue`, which would otherwise swallow it --
it refuses `open` and both declaring-phase verbs, and it leaves every read surface working, because a
closed session is a record to read and `repair` in particular must survive it.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import NamedTuple

import pytest

from tools.assessment.tests import _epb_candidate, _epb_session, _workbench_fixtures
from tools.assessment.tests._session_outcomes import (
    ACTOR,
    OPERATOR,
    REF,
    _answered_trial,
    _assert_unchanged,
    _attempted,
    _audit_lines,
    _closable,
    _close_trial,
    _last_operation,
    _outcome,
    _passed,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_service,
    declaration_service,
    evidence_service,
    gate_service,
    input_checkpoint_service,
    participant_service,
    resolution_service,
    session_close_checks,
    session_close_service,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    trial_records,
    trial_service,
)

# --------------------------------------------------------------------------
# Fixtures: the states each of the ten checks refuses from
# --------------------------------------------------------------------------


def _closed(tmp_path: Path, **kwargs) -> Path:
    """A session that has actually been through `close --confirm`."""
    root = _closable(tmp_path, **kwargs)
    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert result.ok, result.to_json()
    return root


def _checkpoint_every_control_point(root: Path, trial_id: str) -> None:
    for index in range(len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)):
        recorded = checkpoint_service.record_checkpoint(
            root,
            trial_ref=trial_id,
            control_point_index=index,
            status="Fail",
            claim_type="state",
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
        assert recorded.ok, recorded.to_json()


# --------------------------------------------------------------------------
# The status set itself
# --------------------------------------------------------------------------


def test_closed_joins_the_status_set_and_the_layout_accepts_it():
    assert assessment_session.CLOSED_STATUS == "closed"
    assert assessment_session.STATUS_VALUES == frozenset({"new", "declaring", "open", "closed"})
    assert session_manifest.SessionLayout.status_values == assessment_session.STATUS_VALUES


def test_the_closing_operation_type_is_the_past_tense_act():
    # The family's own rule: `session-opened`, `trial-closed`, `checkpoint-recorded` -- what the
    # entry records is the act, never "something changed in this session".
    assert assessment_session.SESSION_CLOSED_OPERATION_TYPE == "session-closed"


def test_the_manifest_schema_no_longer_glosses_only_three_statuses():
    """The description-only dated amendment this task is authorised to make.

    `assessment-session.schema.json`'s `status` description glossed exactly three statuses and is
    wrong the moment a fourth exists. The shape is byte-identical -- still
    `$ref: #/$defs/non_empty_string`, still no `enum` -- and only the prose changed.
    """
    schema = json.loads(
        (
            Path(assessment_session.__file__).parents[1]
            / "schemas"
            / "assessment-session.schema.json"
        ).read_text(encoding="utf-8")
    )
    status = schema["properties"]["status"]
    assert status["$ref"] == "#/$defs/non_empty_string"
    assert "enum" not in status
    assert "`closed`" in status["description"]
    assert "AMENDED" in status["description"]


# --------------------------------------------------------------------------
# Check 1: already closed is idempotent success
# --------------------------------------------------------------------------


def test_closing_a_closed_session_succeeds_without_a_second_commit(tmp_path):
    root = _closed(tmp_path)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["idempotent"] is True
    assert result.data["closed"] is True
    assert result.data["session"]["status"] == "closed"
    _assert_unchanged(root, operation, lines)


def test_the_idempotent_branch_does_not_need_confirmation(tmp_path):
    # Checked first, before `--confirm`: a script that closes twice must not fail the second time,
    # and a session already closed has nothing left to confirm.
    root = _closed(tmp_path)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert result.ok, result.to_json()
    assert result.data["idempotent"] is True


def test_the_idempotent_branch_is_reached_before_every_later_check(tmp_path):
    # Broken in the way check 3 refuses -- the bound plan of record edited out of band -- so the
    # ordering claim is exercised rather than assumed.
    root = _closed(tmp_path)
    published = next(
        path
        for path in (tmp_path / "workspace" / "frozen").iterdir()
        if path.name.startswith("assessment_plan-")
    )
    published.write_text('{"tampered": true}', encoding="utf-8")

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["idempotent"] is True


# --------------------------------------------------------------------------
# Check 2: a session that was never open has recorded nothing
# --------------------------------------------------------------------------


@pytest.mark.parametrize("declare_something", [False, True])
def test_a_session_that_never_opened_is_refused(tmp_path, declare_something):
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source)
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=source, actor=ACTOR).ok
    if declare_something:
        assert participant_service.add_participant(
            root,
            participant=copy.deepcopy(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT),
            actor=ACTOR,
        ).ok
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["session-not-open"]
    assert result.data["status"] == ("declaring" if declare_something else "new")
    _assert_unchanged(root, operation, lines)


# --------------------------------------------------------------------------
# Check 3: the plan binding
# --------------------------------------------------------------------------


def test_a_drifted_plan_binding_is_refused_before_the_input_checkpoint_is_looked_at(tmp_path):
    # Also broken in the way check 4 refuses: the input checkpoint is never started at all. Against
    # a session whose only fault is the binding, the ordering claim would not be exercised.
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR)
    published = next(
        path
        for path in (tmp_path / "workspace" / "frozen").iterdir()
        if path.name.startswith("assessment_plan-")
    )
    published.write_text('{"tampered": true}', encoding="utf-8")
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["plan-binding-drift"]
    _assert_unchanged(root, operation, lines)


def test_every_failing_check_is_reported_in_order_and_the_close_refuses_with_the_first(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))
    trial = _attempted(root)
    published = next(
        path
        for path in (tmp_path / "workspace" / "frozen").iterdir()
        if path.name.startswith("reference_input_payload-")
    )
    published.write_text('{"tampered": true}', encoding="utf-8")
    operation, lines = _last_operation(root), _audit_lines(root)
    layout = session_manifest._load_layout(root)
    inputs, _ = session_close_service._read_close_inputs(root, layout)

    entries = session_close_checks._close_checks(root, layout, inputs, confirmed=False)

    assert [entry.check for entry in entries] == list(range(1, 11))
    assert [entry.name for entry in entries] == list(session_close_checks.CLOSE_CHECKS)
    failing = [entry for entry in entries if entry.holds is False]
    assert [(entry.check, [issue.code for issue in entry.issues]) for entry in failing] == [
        (3, ["plan-binding-drift"]),
        (4, ["input-checkpoint-missing"]),
        (5, ["trial-in-progress"]),
        (6, ["checkpoint-missing"]),
        (10, ["confirmation-required"]),
    ]
    assert all(
        entry.holds is True and entry.issues == () for entry in entries if entry not in failing
    )
    assert trial in failing[2].issues[0].message

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert result.issues == failing[0].issues
    _assert_unchanged(root, operation, lines)


# --------------------------------------------------------------------------
# Check 4: the input checkpoint exists and is closed
# --------------------------------------------------------------------------


def test_a_session_with_no_input_checkpoint_is_refused(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))
    # And broken in check 5's way as well, so the ordering is exercised.
    _attempted(root)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-missing"]
    assert result.data["input_checkpoint"] is None
    _assert_unchanged(root, operation, lines)


def test_an_input_checkpoint_still_in_progress_is_refused_by_its_own_status_name(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(REF,)
    )
    _attempted(root)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    # `input-checkpoint-in-progress`, not `input-checkpoint-open`: one spelling per status.
    assert [issue.code for issue in result.issues] == ["input-checkpoint-in-progress"]
    assert result.data["input_checkpoint"]["status"] == "in-progress"
    assert result.issues[0].message.count("in-progress") >= 1
    _assert_unchanged(root, operation, lines)


# --------------------------------------------------------------------------
# Check 5: no trial is in-progress
# --------------------------------------------------------------------------


def test_an_in_progress_trial_is_refused_and_named(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    first = _attempted(root)
    second = _attempted(root)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["trial-in-progress"]
    assert first in result.issues[0].message
    assert second in result.issues[0].message
    assert sorted(result.data["trials_in_progress"]) == sorted([first, second])
    _assert_unchanged(root, operation, lines)


def test_an_in_progress_trial_is_refused_before_the_missing_checkpoints_are_counted(tmp_path):
    # The trial has no checkpoint at all, so check 6 would refuse too. Check 5 is the answer.
    root = _closable(tmp_path, instruction_refs=(REF,))
    _attempted(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["trial-in-progress"]


# --------------------------------------------------------------------------
# Check 6: every control point of every attempted test case
# --------------------------------------------------------------------------


def _record_for(root: Path, *, control_point_index: int) -> dict:
    """The one tracked checkpoint record answering `control_point_index`, read back."""
    layout = session_manifest._load_layout(root)
    return next(
        record
        for record in checkpoint_records.load_checkpoints(layout)
        if record["control_point_index"] == control_point_index
    )


def test_a_root_that_is_no_session_is_refused_before_the_lock(tmp_path):
    """`session-not-found`, and nothing created: `close` asks the same first question every verb in
    this package asks, and a path that is not a session must not have a lock file left in it -- the
    one thing an assessor pointing the verb at the wrong directory would otherwise be given."""
    root = tmp_path / "nowhere"

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert not root.exists()


def test_every_control_point_of_an_attempted_test_case_must_be_recorded(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _close_trial(root, trial)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-missing"]
    message = result.issues[0].message
    # The **triples**, matched whole. `"1" in message` would be satisfied by the `tc-1` in the test
    # case reference alone, so it would pass for a refusal naming the wrong control point -- or the
    # same one twice. What an assessor acts on is which control point of which attempt is
    # unanswered, and the trial is the first element because it is what they type back.
    assert f"[{trial!r}, 'tc-1', 0]" in message
    assert f"[{trial!r}, 'tc-1', 1]" in message
    _assert_unchanged(root, operation, lines)


def test_one_recorded_control_point_still_leaves_the_other_named(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial,
        control_point_index=0,
        status="Fail",
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )
    assert recorded.ok, recorded.to_json()
    _close_trial(root, trial)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-missing"]
    # Exactly the one that is missing, as a triple, and **not** the one that was recorded: a
    # substring test on `"1"` alone matches the `tc-1` every message carries.
    assert f"[{trial!r}, 'tc-1', 1]" in result.issues[0].message
    assert f"[{trial!r}, 'tc-1', 0]" not in result.issues[0].message


def test_a_single_control_point_test_case_closes_on_exactly_one_checkpoint(tmp_path):
    """The smallest legal plan a session can close over.

    `test-case.schema.json` sets `control_points` `minItems: 1`, so one is the boundary the shared
    fixture's two cannot reach: check 6 must ask for exactly one record, refuse while it is missing,
    and hold once it lands -- rather than counting from the fixture's array or from the operator.
    """
    root = _closable(tmp_path, instruction_refs=(REF,), control_points=("the only control point",))
    trial = _attempted(root)
    _close_trial(root, trial)
    operation, lines = _last_operation(root), _audit_lines(root)

    refused = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert [issue.code for issue in refused.issues] == ["checkpoint-missing"]
    assert f"[[{trial!r}, 'tc-1', 0]]" in refused.issues[0].message
    _assert_unchanged(root, operation, lines)

    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial,
        control_point_index=0,
        status="Fail",
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )
    assert recorded.ok, recorded.to_json()

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == assessment_session.CLOSED_STATUS


def test_the_verb_refuses_to_supersede_another_control_points_record(tmp_path):
    """The state the check below has to be hand-built to reach is one no command sequence produces.

    A record superseding one for a *different* control point erases that control point's answer:
    nothing answers it any more, and the only thing that would ever say so is this check, at close
    time, as an unexplained `checkpoint-missing` about a control point the operator did record.
    `record_checkpoint` refuses it outright (review round 3), which is why the check's own
    fail-closed behaviour now needs a hand-edited session to exercise.
    """
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _checkpoint_every_control_point(root, trial)
    first = _record_for(root, control_point_index=0)

    refused = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial,
        control_point_index=1,
        status="Fail",
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        supersedes=first["checkpoint_record_id"],
    )

    assert [issue.code for issue in refused.issues] == ["checkpoint-invalid"]
    assert refused.issues[0].location == "supersedes"


def test_a_superseded_checkpoint_does_not_answer_its_control_point(tmp_path):
    """A correction takes effect by supersession, so the superseded record is not the answer.

    Reached by hand, because the verb refuses to produce it (see the test above) -- and still worth
    holding: this is the state that tells "no record supersedes it" apart from "some record exists
    for this pair", and a session somebody edited must be diagnosed rather than closed over.
    """
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _checkpoint_every_control_point(root, trial)
    second = _record_for(root, control_point_index=1)

    # Control point 1's record made to supersede control point 0's, past the verb that refuses it.
    superseding = copy.deepcopy(second)
    superseding["supersedes"] = _record_for(root, control_point_index=0)["checkpoint_record_id"]
    name = assessment_session._checkpoint_object_name(superseding["checkpoint_record_id"])
    _workbench_fixtures.retrack_as_recorded(root, name, superseding)
    _close_trial(root, trial)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-missing"]
    # Control point 0's answer is gone, and control point 1's -- which did the superseding -- is
    # not, so the refusal names one triple and not the other.
    assert f"[[{trial!r}, 'tc-1', 0]]" in result.issues[0].message


def test_a_re_record_of_the_same_control_point_still_answers_it(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _checkpoint_every_control_point(root, trial)
    layout = session_manifest._load_layout(root)
    first = next(
        record
        for record in checkpoint_records.load_checkpoints(layout)
        if record["control_point_index"] == 0
    )
    again = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial,
        control_point_index=0,
        status="Blocked",
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        supersedes=first["checkpoint_record_id"],
    )
    assert again.ok, again.to_json()
    _close_trial(root, trial)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()


def test_a_second_attempt_owes_its_own_records_however_complete_the_first_was(tmp_path):
    """Completeness is owed **per attempt**, not per test case (review round 4).

    Two trials naming one `test_case_ref` is a normal state -- `start_trial` refuses nothing of the
    sort, and a re-attempt after a fix is the ordinary case -- and they are two attempts with two
    outcomes. Keyed on the test case, this check counted the first attempt's records as answering
    the second, so a session with a whole attempt that recorded **nothing at all** closed as
    complete: the one thing check 6 exists to say cannot happen.
    """
    root = _closable(tmp_path, instruction_refs=(REF,))
    first = _attempted(root)
    _checkpoint_every_control_point(root, first)
    _close_trial(root, first)
    second = _attempted(root)
    _close_trial(root, second)

    readiness = session_view_service.get_session_view(root).data["close_readiness"]
    check = next(entry for entry in readiness["checks"] if entry["check"] == 6)
    assert check["holds"] is False
    assert readiness["closable"] is False

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["checkpoint-missing"]
    message = result.issues[0].message
    # Both control points of the **second** attempt, and neither of the first: the first answered
    # its own, and naming them would send an assessor to records that exist.
    assert f"[{second!r}, 'tc-1', 0]" in message
    assert f"[{second!r}, 'tc-1', 1]" in message
    assert first not in message


def test_a_second_attempt_that_answers_its_own_control_points_closes(tmp_path):
    """The other half of the rule: per-attempt completeness is satisfiable, not a deadlock. Each
    trial answers its own control points and the session closes -- two current outcomes for one
    control point of the *test case*, which is what two attempts of it are."""
    root = _closable(tmp_path, instruction_refs=(REF,))
    first = _attempted(root)
    _checkpoint_every_control_point(root, first)
    _close_trial(root, first)
    second = _attempted(root)
    _checkpoint_every_control_point(root, second)
    _close_trial(root, second)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "closed"


def test_a_test_case_no_trial_attempted_is_not_asked_about(tmp_path):
    """ "Attempted" means a trial exists for it: the plan does not decide how much of itself an
    operator got through, only how many control points an attempted case has."""
    root = _closable(tmp_path, instruction_refs=(REF, "docs/dev/export-arxml.md"))
    trial = _attempted(root, test_case_ref="tc-1")
    _checkpoint_every_control_point(root, trial)
    _close_trial(root, trial)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["session"]["status"] == "closed"


def test_a_bound_test_case_whose_control_points_cannot_be_read_is_named_not_raised(tmp_path):
    """The `bound_test_cases` treatment: a plan somebody edited is a refusal, never an exit-3
    traceback."""
    root = _closable(tmp_path, instruction_refs=(REF,), control_points="not an array at all")
    trial = _attempted(root)
    _close_trial(root, trial)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]
    assert "tc-1" in result.issues[0].message
    _assert_unchanged(root, operation, lines)


# --------------------------------------------------------------------------
# Check 8: the commit precondition, and check 10: --confirm last
# --------------------------------------------------------------------------


def test_an_unaudited_prior_operation_is_refused_before_the_confirmation_check(tmp_path):
    root = _closable(tmp_path)
    log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")
    operation, remaining = _last_operation(root), _audit_lines(root)

    # Unconfirmed as well, so the ordering claim is exercised: check 8 must answer, not check 10.
    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    _assert_unchanged(root, operation, remaining)


def test_closing_without_confirmation_is_refused_and_writes_nothing(tmp_path):
    root = _closable(tmp_path)
    operation, lines = _last_operation(root), _audit_lines(root)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert [issue.code for issue in result.issues] == ["confirmation-required"]
    assert result.data["status"] == "open"
    _assert_unchanged(root, operation, lines)


@pytest.mark.parametrize("confirmed", [None, "yes", 1])
def test_only_a_literal_true_confirms(tmp_path, confirmed):
    root = _closable(tmp_path)

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=confirmed)

    assert [issue.code for issue in result.issues] == ["confirmation-required"]


# --------------------------------------------------------------------------
# Check 9: an export the oracle can decide was decided by it (M3C)
#
# Over the real EPB plan, the only committed one with a comparable test case. Its reference-input
# manifest is cut to one fact: answering all of them is check 4's subject, not this one's.
# --------------------------------------------------------------------------


class _Attempted(NamedTuple):
    root: Path
    comparable: str
    incomparable: str


@pytest.fixture(scope="module")
def epb_attempted(
    tmp_path_factory, epb_manifest, epb_rpc, epb_source_docs, epb_arxml_resolver
) -> _Attempted:
    """A session in which everything but check 9 holds: one closed trial of a comparable case and
    one of a `mutation` case, every control point answered `Fail`."""
    parent = tmp_path_factory.mktemp("close")
    workspace_root = _epb_session.freeze_architecture_plan(
        parent,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
    )

    def _one_fact(manifest: dict) -> None:
        manifest["selected_facts"] = manifest["selected_facts"][:1]

    root = _epb_session.republish(
        parent,
        _epb_session.open_session(parent, workspace_root),
        edit_manifest=_one_fact,
    )
    _workbench_fixtures.record_input_checkpoint(parent, root, actor=ACTOR)
    cases = _epb_session.bound_artifact(root, "assessment_plan")["test_cases"]
    trials = [
        _answered_trial(root, next(case for case in cases if case["input_class"] == input_class))
        for input_class in ("normal", "mutation")
    ]
    return _Attempted(root, *trials)


@pytest.fixture
def attempted(epb_attempted, tmp_path) -> _Attempted:
    """This test's own copy."""
    return epb_attempted._replace(
        root=Path(shutil.copytree(epb_attempted.root, tmp_path / "session"))
    )


def _check(root: Path, name: str) -> dict:
    readiness = session_view_service.get_session_view(root).data["close_readiness"]
    return next(entry for entry in readiness["checks"] if entry["name"] == name)


def test_a_closed_comparable_trial_without_a_comparison_holds_the_close(attempted, tmp_path):
    root = attempted.root
    operation, lines = _last_operation(root), _audit_lines(root)

    # Unconfirmed as well, so the ordering claim is exercised: check 9 must answer, not check 10.
    result = session_close_service.close_session(root, actor=ACTOR, confirmed=False)

    assert [issue.code for issue in result.issues] == ["comparison-missing"]
    assert attempted.comparable in result.issues[0].message
    # The `mutation` trial owes none: `session compare` would refuse to make one.
    assert attempted.incomparable not in result.issues[0].message
    _assert_unchanged(root, operation, lines)
    check = _check(root, "comparisons-recorded")
    assert (check["check"], check["holds"]) == (9, False)
    assert [issue["code"] for issue in check["issues"]] == ["comparison-missing"]
    # An outstanding comparison is work left, not damage.
    assert session_view_service.validate_session(root).ok

    _epb_session.compare(tmp_path, root, attempted.comparable)

    assert _check(root, "comparisons-recorded")["holds"] is True
    unconfirmed = session_close_service.close_session(root, actor=ACTOR, confirmed=False)
    assert [issue.code for issue in unconfirmed.issues] == ["confirmation-required"]
    # No gate was recorded, so a bare --confirm is refused with the envelope and writes nothing.
    operation, lines = _last_operation(root), _audit_lines(root)
    owed = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert [issue.code for issue in owed.issues] == ["gates-outstanding"]
    assert "gate-unrecorded" in owed.issues[0].message
    assert "--accept-outstanding-gates" in owed.issues[0].message
    assert owed.data["gate_envelope"]["outstanding"]
    _assert_unchanged(root, operation, lines)
    closed = session_close_service.close_session(
        root, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
    )
    assert closed.ok, closed.to_json()


def test_a_second_attempt_owes_its_own_comparison(attempted, tmp_path):
    root = attempted.root
    _epb_session.compare(tmp_path, root, attempted.comparable)
    second = _answered_trial(root, _epb_session.normal_test_cases(root)[0])

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["comparison-missing"]
    assert second in result.issues[0].message
    assert attempted.comparable not in result.issues[0].message


def test_an_open_trial_is_check_5s_business_and_owes_no_comparison_yet(attempted, tmp_path):
    root = attempted.root
    _epb_session.compare(tmp_path, root, attempted.comparable)
    _epb_session.start_trial(root, _epb_session.normal_test_cases(root)[0]["id"])

    assert _check(root, "comparisons-recorded")["holds"] is True
    assert _check(root, "trials-closed")["holds"] is False


def test_the_commit_precondition_answers_before_the_missing_comparison(attempted):
    log = attempted.root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")

    result = session_close_service.close_session(attempted.root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]


def test_a_pass_a_later_comparison_contradicts_holds_the_close_until_corrected(attempted, tmp_path):
    root, trial_id = attempted.root, attempted.comparable
    mutant = _epb_candidate.mutants()[0].document
    passed = _passed(root, tmp_path, trial_id, mutant)
    name = assessment_session._checkpoint_object_name(passed)
    recorded = _workbench_fixtures.read_session_object(root, name)

    _epb_session.compare(tmp_path, root, trial_id, mutant)

    # The record stands, flagged; nothing rewrote it.
    assert _workbench_fixtures.read_session_object(root, name) == recorded
    assert "contradicted_after_record" not in recorded
    diagnosed = session_view_service.validate_session(root)
    assert [issue.code for issue in diagnosed.issues] == ["checkpoint-contradicted"]
    assert diagnosed.issues[0].location == f"checkpoints.{passed}"
    check = _check(root, "outcomes-supportable")
    assert (check["check"], check["holds"]) == (7, False)
    assert [issue["code"] for issue in check["issues"]] == ["checkpoint-contradicted"]
    operation, lines = _last_operation(root), _audit_lines(root)
    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert [issue.code for issue in result.issues] == ["checkpoint-contradicted"]
    assert passed in result.issues[0].message
    _assert_unchanged(root, operation, lines)

    corrected = _outcome(root, trial_id, status="Fail", supersedes=passed)
    assert corrected.ok, corrected.to_json()

    assert session_view_service.validate_session(root).ok
    closed = session_close_service.close_session(
        root, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
    )
    assert closed.ok, closed.to_json()


def test_an_unreadable_comparison_holds_both_checks_that_judge_by_it(attempted, tmp_path):
    """Neither "nothing contradicts this `Pass`" nor "every trial was compared" may be concluded
    from a record nobody could read."""
    root, trial_id = attempted.root, attempted.comparable
    _passed(root, tmp_path, trial_id, _epb_candidate.export_bytes())
    recorded = _epb_session.compare(tmp_path, root, trial_id)
    (root / recorded["path"]).write_text("{}", encoding="utf-8")

    for name in ("outcomes-supportable", "comparisons-recorded"):
        check = _check(root, name)
        assert check["holds"] is False
        assert "content-hash-mismatch" in [issue["code"] for issue in check["issues"]]
    assert not session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok


# --------------------------------------------------------------------------
# The transition itself
# --------------------------------------------------------------------------


def test_closing_commits_the_status_and_writes_one_audit_entry(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _checkpoint_every_control_point(root, trial)
    _close_trial(root, trial)
    before = len(_audit_lines(root))

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    assert result.ok, result.to_json()
    assert result.data["closed"] is True
    assert result.data["idempotent"] is False
    assert result.data["session"]["status"] == "closed"
    assert _workbench_fixtures.read_session_manifest(root)["status"] == "closed"

    lines = _audit_lines(root)
    assert len(lines) == before + 1
    entry = json.loads(lines[-1])
    assert entry["event_type"] == assessment_session.SESSION_CLOSED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    detail = entry["detail"]
    assert detail["trial_count"] == 1
    assert detail["checkpoint_count"] == len(_workbench_fixtures.FIXTURE_CONTROL_POINTS)
    layout = session_manifest._load_layout(root)
    assert (
        detail["input_checkpoint_id"]
        == (checkpoint_records.current_input_checkpoint(layout)["input_checkpoint_id"])
    )


def test_a_closed_session_still_loads(tmp_path):
    root = _closed(tmp_path)

    layout = session_manifest._load_layout(root)

    assert layout.status == assessment_session.CLOSED_STATUS


# --------------------------------------------------------------------------
# `closed` is terminal: every recording verb refuses, and refuses with `session-closed`
# --------------------------------------------------------------------------


def _recording_calls(root: Path, artifact: Path) -> list[tuple[str, object]]:
    """One call per recording verb, each with arguments a *non-closed* session would get past.

    The point is the guard, not the arguments: the closed check is the first question every one of
    these verbs asks inside its lock, so a bogus reference below never gets looked at -- and a test
    that passed valid references would be asserting the same thing more slowly.
    """
    return [
        (
            "trial-start",
            lambda: trial_service.start_trial(
                root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
            ),
        ),
        (
            "trial-action",
            lambda: trial_service.record_action(
                root,
                trial_id="tri-" + "0" * 32,
                action="click",
                response="nothing",
                performed_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
        (
            "trial-close",
            lambda: trial_service.close_trial(
                root,
                trial_id="tri-" + "0" * 32,
                final_state="as found",
                performed_by=OPERATOR,
                actor=ACTOR,
                confirmed=True,
            ),
        ),
        (
            "evidence-add",
            lambda: evidence_service.add_evidence(
                root,
                kind="note",
                file=artifact,
                source="operator",
                collected_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
        (
            "input-checkpoint-start",
            lambda: input_checkpoint_service.start_input_checkpoint(
                root, performed_by=OPERATOR, actor=ACTOR
            ),
        ),
        (
            "input-fact",
            lambda: input_checkpoint_service.record_input_fact(
                root,
                canonical_id="ref-req-1",
                state="exact",
                expected_sut_id="/SUT/ref-req-1",
                inspection_method="read back",
                evidence_refs=("evi-" + "0" * 32,),
                recorded_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
        (
            "input-checkpoint-close",
            lambda: input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR),
        ),
        (
            "checkpoint",
            lambda: checkpoint_service.record_checkpoint(
                root,
                trial_ref="tri-" + "0" * 32,
                control_point_index=0,
                status="Fail",
                claim_type="state",
                performed_by=OPERATOR,
                recorded_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
        (
            "evidence-resolve",
            lambda: resolution_service.record_resolution(
                root,
                checkpoint_ref="chk-" + "0" * 32,
                conflict_first="evi-" + "0" * 32,
                conflict_second="evi-" + "1" * 32,
                basis="unresolvable",
                rationale="neither the rules nor the recorded facts settle it",
                resolved_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
        (
            "gate-record",
            lambda: gate_service.record_gate(
                root,
                gate_id="G1",
                triggered=False,
                affected_scope=[
                    {"use_case_id": "uc-1", "layer": "architecture", "operation": "export"}
                ],
                reason="the procedure was followed",
                evidence_refs=("evi-" + "0" * 32,),
                performed_by=OPERATOR,
                recorded_by=OPERATOR,
                actor=ACTOR,
            ),
        ),
    ]


def test_every_recording_verb_refuses_a_closed_session(tmp_path):
    root = _closed(tmp_path)
    artifact = tmp_path / "note.txt"
    artifact.write_text("collected after the session closed\n", encoding="utf-8")
    operation, lines = _last_operation(root), _audit_lines(root)

    refused = []
    for name, call in _recording_calls(root, artifact):
        result = call()
        refused.append((name, [issue.code for issue in result.issues]))

    assert refused == [(name, ["session-closed"]) for name, _ in _recording_calls(root, artifact)]
    _assert_unchanged(root, operation, lines)


def test_the_closed_check_comes_first_so_it_is_never_session_not_open(tmp_path):
    """A closed session is told it is closed, whichever of the two status questions is asked.

    `_session_not_open_issue` refuses **every** non-open status, so asking it first would tell a
    closed session its status is "not yet open" -- the opposite of what is true about it. Until
    review round 3 the ordering lived in each of ten recording verbs, as a closed check followed by
    a not-open check and a comment explaining the order; it now lives in the helper, which defers to
    `_session_closed_issue` before asking its own question exactly as `_session_open_issue` already
    did. So the two spellings answer alike here, and no caller can get the order wrong."""
    root = _closed(tmp_path)
    layout = session_manifest._load_layout(root)

    closed = session_manifest._session_closed_issue(layout, "starting a trial")
    not_open = session_manifest._session_not_open_issue(layout, "starting a trial")
    open_issue = session_manifest._session_open_issue(layout, "starting a trial")

    assert closed is not None and closed.code == "session-closed"
    assert not_open == closed
    assert open_issue == closed


def test_the_closed_issue_is_none_for_every_other_status(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR)
    layout = session_manifest._load_layout(root)

    assert session_manifest._session_closed_issue(layout, "starting a trial") is None


# --------------------------------------------------------------------------
# The declaring-phase verbs
#
# `open_session`'s own refusal of a closed session lives in `test_session_open.py`, beside the
# ordering it belongs to.
# --------------------------------------------------------------------------


def test_the_declaring_phase_verbs_refuse_a_closed_session(tmp_path):
    root = _closed(tmp_path)
    supplied = tmp_path / "baseline.json"
    supplied.write_text('{"toolchain": "later"}', encoding="utf-8")
    operation, lines = _last_operation(root), _audit_lines(root)

    added = participant_service.add_participant(
        root,
        participant={
            **copy.deepcopy(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT),
            "id": "op-2",
            "name": "Bailey Operator",
        },
        actor=ACTOR,
    )
    declared = declaration_service.declare(
        root, kind="configuration-baseline", file=supplied, actor=ACTOR
    )

    assert [issue.code for issue in added.issues] == ["session-closed"]
    assert [issue.code for issue in declared.issues] == ["session-closed"]
    _assert_unchanged(root, operation, lines)


# --------------------------------------------------------------------------
# A closed session is a record to read
# --------------------------------------------------------------------------


def test_show_evidence_show_validate_and_repair_all_still_work(tmp_path):
    root = _closed(tmp_path)

    view = session_view_service.get_session_view(root)
    evidence = evidence_service.get_evidence_view(root)
    validated = session_view_service.validate_session(root)
    repaired = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert view.ok, view.to_json()
    assert view.data["session"]["status"] == "closed"
    assert evidence.ok, evidence.to_json()
    assert validated.ok, validated.to_json()
    assert repaired.ok, repaired.to_json()
    assert repaired.data["repairs"] == []


def test_repair_survives_a_crash_on_the_closing_commit(tmp_path):
    """A crash between the manifest replace and the audit append can happen on the closing commit
    like any other, and `repair` is what finishes it."""
    root = _closable(tmp_path)
    log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH

    result = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert result.ok, result.to_json()
    # The crash the repair exists for: the manifest is committed, the audit entry never landed.
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")

    diagnosed = session_view_service.validate_session(root)
    assert "missing-audit-entry" in diagnosed.data["repairs_available"]

    repaired = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)
    assert repaired.ok, repaired.to_json()
    assert _workbench_fixtures.read_session_manifest(root)["status"] == "closed"


def test_the_read_views_over_the_checkpoint_records_survive_closing(tmp_path):
    root = _closable(tmp_path, instruction_refs=(REF,))
    trial = _attempted(root)
    _checkpoint_every_control_point(root, trial)
    _close_trial(root, trial)
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok

    layout = session_manifest._load_layout(root)

    assert len(checkpoint_records.load_checkpoints(layout)) == len(
        _workbench_fixtures.FIXTURE_CONTROL_POINTS
    )
    assert checkpoint_records.current_input_checkpoint(layout)["status"] == "closed"
    assert len(trial_records.load_trials(layout)) == 1
