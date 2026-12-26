"""`session show` and `session validate` over the records of an open session.

M3A-2a Task 14 grew both read verbs over what an **open** session records, and the first section
asserts the three properties that growth turns on: `session show` carries one summary per trial and
per evidence intake, `session validate` carries one **derived** admissibility verdict per intake and
never short-circuits over them, and neither verb gained a repair or started writing.

The second section covers what the four record kinds of M3A-2b add to the diagnosis: damage,
dangling references, conflicts that arrived later, and statuses the evidence no longer supports.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_diagnostics import (
    _codes_at,
    _declaring,
    _open,
    _snapshot,
)
from tools.assessment.tests._session_records import ACTOR, INSTRUCTIONS_REF, _session, _track
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_service,
    checkpoint_view_service,
    evidence_service,
    gate_service,
    lock,
    resolution_service,
    session_diagnostics,
    session_inspection,
    session_manifest,
    session_repair_service,
    session_view_service,
    storage,
    trial_records,
    trial_service,
)

# --------------------------------------------------------------------------
# What an open session has recorded: `show`'s trials and evidence, and
# `validate`'s derived admissibility
# --------------------------------------------------------------------------

#: The one test case the fixture's generated plan carries: the recording sessions below are opened
#: with one instruction ref, `INSTRUCTIONS_REF`.
TEST_CASE = "tc-1"
OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]


def _recording(tmp_path: Path) -> Path:
    """An open session with a bound test case, reached through the one shared fixture.

    Never assembled by hand, for the reason `make_open_session`'s docstring gives: a session built
    any other way asserts against a state no supported command sequence can reach. It is opened
    with an `instruction_refs` because the default `()` produces a plan with no test cases, against
    which `trial-start` would always be `test-case-unknown`.
    """
    return _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )


def _artifact(tmp_path: Path, name: str = "out.arxml", payload: bytes = b"<AUTOSAR/>\n") -> Path:
    collected = tmp_path / "collected"
    collected.mkdir(parents=True, exist_ok=True)
    path = collected / name
    path.write_bytes(payload)
    return path


def _trial(root: Path) -> str:
    result = trial_service.start_trial(
        root, test_case_ref=TEST_CASE, performed_by=OPERATOR, actor=ACTOR
    )
    assert result.ok, result.to_json()
    return result.data["trial_id"]


def _evidence(root: Path, file: Path, **overrides) -> str:
    kwargs = {
        "kind": "exported-artifact",
        "file": file,
        "source": "independent-tool",
        "collected_by": OPERATOR,
        "actor": ACTOR,
    }
    kwargs.update(overrides)
    result = evidence_service.add_evidence(root, **kwargs)
    assert result.ok, result.to_json()
    return result.data["intake_id"]


@pytest.mark.parametrize("phase", ["new", "declaring", "open"])
def test_show_reports_no_trials_and_no_evidence_on_a_session_that_recorded_nothing(tmp_path, phase):
    # Empty rather than absent, and empty rather than an error. A session M3A-1's code created has
    # no `trials/` or `evidence/` directory at all, and a session that has recorded nothing has
    # neither category of tracked object -- neither is a fault, and a view that refused over one
    # would make the three phases before recording unreadable.
    root = {"new": _session, "declaring": _declaring, "open": _open}[phase](tmp_path)

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["trials"] == []
    assert result.data["evidence"] == []


def test_show_carries_every_trial_by_its_facts(tmp_path):
    root = _recording(tmp_path)
    trial_id = _trial(root)
    intake_id = _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    action = trial_service.record_action(
        root,
        trial_id=trial_id,
        action="export ARXML",
        response="written to build/out.arxml",
        performed_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(intake_id,),
    )
    assert action.ok, action.to_json()
    closed = trial_service.close_trial(
        root,
        trial_id=trial_id,
        final_state="project closed, workspace clean",
        performed_by=OPERATOR,
        actor=ACTOR,
        deviations=("step 4 skipped: menu item absent",),
        reviewed_by=OPERATOR,
        execution_independent=False,
        confirmed=True,
    )
    assert closed.ok, closed.to_json()

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    (trial,) = result.data["trials"]
    assert trial["trial_id"] == trial_id
    assert trial["test_case_ref"] == TEST_CASE
    assert trial["status"] == "closed"
    assert trial["performed_by"] == OPERATOR
    assert trial["action_count"] == 1
    assert trial["deviation_count"] == 1
    assert trial["evidence_count"] == 1
    assert trial["evidence_refs"] == [intake_id]
    assert trial["review"] == {"reviewed_by": OPERATOR, "execution_independent": False}


def test_show_carries_every_intake_with_its_derived_admissibility(tmp_path):
    root = _recording(tmp_path)
    trial_id = _trial(root)
    bound = _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    loose = _evidence(
        root,
        _artifact(tmp_path, "gate.txt", b"gate log\n"),
        kind="log",
        completeness="complete",
        source="operator",
    )

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    by_id = {item["intake_id"]: item for item in result.data["evidence"]}
    assert set(by_id) == {bound, loose}
    # The verdict is derived at this read and stored nowhere: no committed intake document carries
    # an admissibility field for either item.
    layout = session_manifest._load_layout(root)
    documents = [
        storage.read_content_addressed_object(layout.path_for(name))
        for name in sorted(layout.objects)
        if assessment_session._is_evidence_object_name(name)
    ]
    assert len(documents) == 2
    assert not any("admissibility" in document for document in documents)
    assert by_id[bound]["admissibility"]["authority"] == "Demonstrated"
    # The trial-less item is admissible and *demoted*, never refused: gate evidence is recorded
    # against no trial by design, and the reasons say so rather than the verdict hiding it.
    assert by_id[loose]["admissibility"]["admissible"] is True
    assert by_id[loose]["admissibility"]["authority"] == "Documented"
    assert admissibility.REASON_UNBOUND_TO_TRIAL in by_id[loose]["admissibility"]["reasons"]
    assert by_id[loose]["superseded_by"] is None


def test_show_reports_a_damaged_trial_beside_the_evidence_that_survived(tmp_path):
    # One broken record must not make the whole session unreadable, and it must be reported
    # **once**: `session show` reads the trials one time and hands the documents to both
    # summarizers, so a damaged document is one issue and not two.
    root = _recording(tmp_path)
    trial_id = _trial(root)
    intake_id = _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    layout = session_manifest._load_layout(root)
    layout.path_for(assessment_session._trial_object_name(trial_id)).write_text(
        "{}", encoding="utf-8"
    )

    result = session_view_service.get_session_view(root)

    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]
    assert result.data["trials"] == []
    assert [item["intake_id"] for item in result.data["evidence"]] == [intake_id]
    # The trial it was bound to no longer resolves, so the item is demoted rather than dropped.
    assert (
        admissibility.REASON_TRIAL_UNRESOLVED
        in result.data["evidence"][0]["admissibility"]["reasons"]
    )


def test_validate_reports_one_admissibility_verdict_per_intake_and_never_short_circuits(tmp_path):
    # `plan_binding_verified`'s rule applied to the evidence: one artifact wrong and the whole set
    # wrong are different facts. An item whose stored bytes were replaced out of band is
    # inadmissible, and every other item still gets its own verdict beside it.
    root = _recording(tmp_path)
    trial_id = _trial(root)
    intact = _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    broken = _evidence(root, _artifact(tmp_path, "second.arxml", b"<A/>\n"), trial_ref=trial_id)
    layout = session_manifest._load_layout(root)
    document = storage.read_content_addressed_object(
        layout.path_for(assessment_session._evidence_object_name(broken))
    )
    layout.path_for(document["object"]).write_bytes(b"replaced out of band\n")

    result = session_view_service.validate_session(root)

    verdicts = result.data["evidence_admissible"]
    assert set(verdicts) == {intact, broken}
    assert verdicts[intact]["admissible"] is True
    assert verdicts[broken]["admissible"] is False
    assert admissibility.REASON_INTEGRITY_UNVERIFIED in verdicts[broken]["reasons"]


def test_validate_reports_no_admissibility_on_a_session_that_recorded_nothing(tmp_path):
    result = session_view_service.validate_session(_declaring(tmp_path))

    assert result.ok, result.to_json()
    assert result.data["evidence_admissible"] == {}


def test_validate_offers_no_second_repair_for_a_session_that_has_recorded(tmp_path):
    # A record is written by one commit, so neither window a repair exists for is open here. Over
    # a session carrying a trial, an intake and a *damaged* trial, which is where a repair would be
    # invented if one were going to be.
    root = _recording(tmp_path)
    trial_id = _trial(root)
    _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    damaged = _trial(root)
    layout = session_manifest._load_layout(root)
    layout.path_for(assessment_session._trial_object_name(damaged)).write_text(
        "{}", encoding="utf-8"
    )

    result = session_view_service.validate_session(root)

    assert result.data["repairs_available"] == []
    assert [issue.code for issue in result.issues] == ["content-hash-mismatch"]


def test_the_read_verbs_write_nothing_over_a_session_that_has_recorded(tmp_path):
    # The promise to write nothing, re-asserted now that both verbs read two more categories of
    # object: no lock, no repair, not even the transient lock file. The tree is compared byte for
    # byte.
    root = _recording(tmp_path)
    trial_id = _trial(root)
    _evidence(root, _artifact(tmp_path), trial_ref=trial_id)
    before = _snapshot(root)

    show = session_view_service.get_session_view(root)
    validate = session_view_service.validate_session(root)

    assert show.ok, show.to_json()
    assert validate.ok, validate.to_json()
    assert _snapshot(root) == before
    assert not (root / lock.WORKSPACE_LOCK_NAME).exists()


def test_show_and_validate_agree_with_the_evidence_view(tmp_path):
    # One projection, three surfaces. `session show`'s items, `evidence-show`'s items and
    # `session validate`'s verdicts are the same facts at three granularities, and two shapes for
    # one record would be two things to keep in agreement.
    root = _recording(tmp_path)
    trial_id = _trial(root)
    _evidence(root, _artifact(tmp_path), trial_ref=trial_id)

    show = session_view_service.get_session_view(root)
    view = evidence_service.get_evidence_view(root)
    validate = session_view_service.validate_session(root)

    assert show.data["evidence"] == view.data["evidence"]
    assert validate.data["evidence_admissible"] == {
        item["intake_id"]: item["admissibility"] for item in view.data["evidence"]
    }


def test_one_damaged_trial_object_is_one_issue_and_not_two(tmp_path):
    """`validate` walks every tracked name *and* re-reads the trial and intake documents, so a
    deleted trial object is a condition two passes both find. It is reported once.

    The walk's diagnosis is the one kept, because it names what is actually wrong -- the manifest
    tracks a slot nothing is at -- while the read's is the same fact seen from further down. Two
    issues for one condition give an assessor an issue count that overstates the damage, in the verb
    they are running *because* something is wrong.
    """
    root = _recording(tmp_path)
    trial_id = _trial(root)
    layout = session_manifest._load_layout(root)
    object_name = assessment_session._trial_object_name(trial_id)
    layout.path_for(object_name).unlink()

    result = session_view_service.validate_session(root)

    # Exactly one issue about this object, whichever of the two spellings names it: the walk reports
    # at `objects.<slot>`, a read that reached `storage` reports at the file's own name.
    about_it = [issue for issue in result.issues if object_name in (issue.location or "")]
    assert [issue.code for issue in about_it] == ["missing-tracked-object"]
    assert result.data["tracked_objects"][object_name]["status"] == "missing-tracked-object"


def test_a_trial_whose_content_is_wrong_is_still_reported_by_validate(tmp_path):
    """The other side of the de-duplication above: an object that *is* present carries no walk
    diagnosis at all, so the read's content verdict is the only thing that can report it and must
    not be filtered away with the rest."""
    root = _recording(tmp_path)
    trial_id = _trial(root)
    layout = session_manifest._load_layout(root)
    object_name = assessment_session._trial_object_name(trial_id)
    layout.path_for(object_name).write_text("{}", encoding="utf-8")

    result = session_view_service.validate_session(root)

    about_it = [issue for issue in result.issues if object_name in (issue.location or "")]
    assert [issue.code for issue in about_it] == ["content-hash-mismatch"]
    assert result.data["tracked_objects"][object_name]["status"] == "present"


# --------------------------------------------------------------------------
# What M3A-2b's four record kinds add to the diagnosis
# --------------------------------------------------------------------------

#: The observed factual basis the gate determinations here rest on. `layer` and `operation` are real
#: vocabulary members, because `gate-observation.schema.json`'s `scope_entry` `$ref`s both.
SCOPE = [{"use_case_id": "uc-1", "layer": "architecture", "operation": "export"}]

GATE_REASON = "the frozen no-LLM procedure was followed and every mandatory operation had a path"

RATIONALE = "the two reports describe two different exports of the same model"

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64

#: Ids of the right shape that this session tracks nothing under -- what a *dangling* reference is.
#: Spelled out rather than minted, so the value in the record and the value the assertion looks for
#: are the same literal.
MISSING_CHECKPOINT = "chk-" + "0" * 32
MISSING_EVIDENCE = "evi-" + "1" * 32
MISSING_RESOLUTION = "res-" + "2" * 32
MISSING_TRIAL = "tri-" + "3" * 32


def _judging(tmp_path: Path) -> tuple[Path, dict]:
    """An open session carrying one record of **every** M3A-2b kind, through the real verbs.

    A closed input checkpoint, one trial, one `Blocked` checkpoint over a standing conflict, the
    resolution that settles it, and one gate determination resting on that checkpoint -- the state
    `validate` has to diagnose now that four record kinds it never read exist.
    """
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(INSTRUCTIONS_REF,)
    )
    trial_id = _trial(root)
    first = _evidence(
        root,
        _artifact(tmp_path, "tool-a.txt", b"observed: tool-a\n"),
        kind="report",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    second = _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=trial_id,
        artifact_digest=DIGEST_B,
    )

    blocked = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_id,
        control_point_index=0,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first, second),
        subject_artifact_digest=DIGEST_A,
    )
    assert blocked.ok, blocked.to_json()
    checkpoint_ref = blocked.data["checkpoint_record_id"]

    resolved = resolution_service.record_resolution(
        root,
        checkpoint_ref=checkpoint_ref,
        conflict_first=first,
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        rationale=RATIONALE,
        resolved_by=OPERATOR,
        actor=ACTOR,
    )
    assert resolved.ok, resolved.to_json()

    gate = gate_service.record_gate(
        root,
        gate_id="G1",
        triggered=False,
        affected_scope=SCOPE,
        reason=GATE_REASON,
        evidence_refs=(first,),
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        checkpoint_refs=(checkpoint_ref,),
    )
    assert gate.ok, gate.to_json()

    layout = session_manifest._load_layout(root)
    return root, {
        "trial": trial_id,
        "input_checkpoint": checkpoint_records.current_input_checkpoint(layout)[
            "input_checkpoint_id"
        ],
        "checkpoint": checkpoint_ref,
        "resolution": resolved.data["resolution_id"],
        "gate": gate.data["gate_record_id"],
        "first": first,
        "second": second,
    }


#: `(kind, category, object-name builder, the code its reader refuses a foreign record with)` --
#: the four record kinds M3A-2b adds, named once so a test parametrizes over the set rather than
#: restating it four times.
NEW_RECORD_KINDS = (
    (
        "input_checkpoint",
        assessment_session.CHECKPOINTS_CATEGORY,
        assessment_session._input_checkpoint_object_name,
        "input-checkpoint-session-mismatch",
    ),
    (
        "checkpoint",
        assessment_session.CHECKPOINTS_CATEGORY,
        assessment_session._checkpoint_object_name,
        "checkpoint-session-mismatch",
    ),
    (
        "resolution",
        assessment_session.RESOLUTIONS_CATEGORY,
        assessment_session._resolution_object_name,
        "resolution-session-mismatch",
    ),
    (
        "gate",
        assessment_session.GATES_CATEGORY,
        assessment_session._gate_record_object_name,
        "gate-record-session-mismatch",
    ),
)

_KIND_IDS = [row[0] for row in NEW_RECORD_KINDS]


def test_validate_reports_a_session_that_has_judged_as_clean(tmp_path):
    # Four record kinds `validate` never read before, every reference resolving, and nothing to
    # say about any of them: the verb an assessor runs *because* something is wrong must first be
    # silent when nothing is.
    root, _ids = _judging(tmp_path)

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert {entry["status"] for entry in result.data["tracked_objects"].values()} == {"present"}
    assert result.data["repairs_available"] == []


def test_the_read_verbs_write_nothing_over_a_session_that_has_judged(tmp_path):
    # The same promise, re-asserted now that both verbs read four more categories of object -- and
    # over the one verb that re-derives a conflict answer on every read, which is the derivation
    # that would be tempting to cache.
    root, _ids = _judging(tmp_path)
    before = _snapshot(root)

    show = session_view_service.get_session_view(root)
    validate = session_view_service.validate_session(root)

    assert show.ok, show.to_json()
    assert validate.ok, validate.to_json()
    assert _snapshot(root) == before
    assert not (root / lock.WORKSPACE_LOCK_NAME).exists()


@pytest.mark.parametrize("kind,category,object_name,_mismatch", NEW_RECORD_KINDS, ids=_KIND_IDS)
def test_validate_diagnoses_a_tampered_record_of_every_new_kind(
    tmp_path, kind, category, object_name, _mismatch
):
    # Content-address verification, over each of the four kinds. The bytes at a record's slot no
    # longer hash to the name they are tracked under, which is exactly what a record edited out of
    # band looks like, and the diagnosis names the object rather than failing the whole read.
    root, ids = _judging(tmp_path)
    name = object_name(ids[kind])
    layout = session_manifest._load_layout(root)
    layout.path_for(name).write_text("{}", encoding="utf-8")

    result = session_view_service.validate_session(root)

    about_it = [issue for issue in result.issues if name in (issue.location or "")]
    assert [issue.code for issue in about_it] == ["content-hash-mismatch"]
    assert result.data["tracked_objects"][name]["status"] == "present"


@pytest.mark.parametrize("kind,category,object_name,mismatch", NEW_RECORD_KINDS, ids=_KIND_IDS)
def test_validate_diagnoses_a_record_of_every_new_kind_copied_from_another_session(
    tmp_path, kind, category, object_name, mismatch
):
    # The one thing content addressing cannot check: a record that hashes to its own name perfectly
    # and was recorded somewhere else. Each kind answers with its **own** code, so the runbook says
    # which document to go and look at.
    root, ids = _judging(tmp_path)
    name = object_name(ids[kind])
    document = _workbench_fixtures.read_session_object(root, name)
    document["session_id"] = "ses-" + "f" * 32
    _track(root, category, name, document)

    result = session_view_service.validate_session(root)

    assert mismatch in [issue.code for issue in result.issues]


def test_validate_offers_no_repair_for_a_damaged_record_of_a_new_kind(tmp_path):
    # A record is written by one commit, so a damaged one is in no window a repair exists for.
    root, ids = _judging(tmp_path)
    layout = session_manifest._load_layout(root)
    layout.path_for(assessment_session._checkpoint_object_name(ids["checkpoint"])).write_text(
        "{}", encoding="utf-8"
    )

    result = session_view_service.validate_session(root)

    assert result.data["repairs_available"] == []


def test_repair_still_finishes_an_interrupted_commit_over_a_session_that_has_judged(
    tmp_path, monkeypatch
):
    # The repair gains nothing and loses nothing: the crash window is the commit protocol's, and a
    # session carrying every new record kind recovers from it exactly as one carrying none does.
    root, ids = _judging(tmp_path)
    _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(RuntimeError):
        gate_service.record_gate(
            root,
            gate_id="G2",
            triggered=True,
            affected_scope=SCOPE,
            reason=GATE_REASON,
            evidence_refs=(ids["first"],),
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
    monkeypatch.undo()

    diagnosis = session_view_service.validate_session(root)
    assert diagnosis.data["repairs_available"] == [session_inspection.REPAIR_MISSING_AUDIT_ENTRY]

    repaired = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)

    assert repaired.ok, repaired.to_json()
    assert session_view_service.validate_session(root).data["repairs_available"] == []


# ---- dangling references ------------------------------------------------


def test_validate_reports_a_trials_dangling_checkpoint_back_reference(tmp_path):
    # Read off the trial summary's own `unknown_checkpoint_refs` (Task 12), never re-derived: the
    # back-reference is system-maintained, so an entry resolving to nothing means the session was
    # changed out of band.
    root, ids = _judging(tmp_path)
    manifest = _workbench_fixtures.read_session_manifest(root)
    del manifest["objects"][assessment_session._checkpoint_object_name(ids["checkpoint"])]
    _workbench_fixtures.write_session_manifest(root, manifest)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"trials.{ids['trial']}.checkpoint_refs") == ["checkpoint-unknown"]
    assert ids["checkpoint"] in "".join(issue.message for issue in result.issues)


def test_validate_reports_a_checkpoints_dangling_trial_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._checkpoint_object_name(ids["checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["trial_ref"] = MISSING_TRIAL
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"checkpoints.{ids['checkpoint']}.trial_ref") == ["trial-unknown"]


def test_validate_reports_a_control_point_index_outside_the_bound_plan(tmp_path):
    # The one reference resolved against the **plan of record** rather than against the session's
    # own objects: how many control points an attempted test case has is the frozen plan's answer.
    root, ids = _judging(tmp_path)
    name = assessment_session._checkpoint_object_name(ids["checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["control_point_index"] = 99
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"checkpoints.{ids['checkpoint']}.control_point_index") == [
        "control-point-unknown"
    ]


def test_validate_reports_a_checkpoints_dangling_evidence_ref(tmp_path):
    # Reported by the very derivation that could not be made: the conflict answer is derived over
    # the cited intakes, so an intake that resolves to nothing is `evidence-unknown` **and** leaves
    # that one summary's derived keys empty, rather than raising out of the verb.
    root, ids = _judging(tmp_path)
    name = assessment_session._checkpoint_object_name(ids["checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["evidence_refs"] = [ids["first"], MISSING_EVIDENCE]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert "evidence-unknown" in [issue.code for issue in result.issues]
    view = checkpoint_view_service.get_checkpoint_view(root)
    (summary,) = view.data["checkpoints"]
    assert summary["precedence"] is None


def test_validate_reports_a_checkpoints_dangling_resolution_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._checkpoint_object_name(ids["checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["resolution_refs"] = [MISSING_RESOLUTION]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert "resolution-unknown" in [issue.code for issue in result.issues]


def test_validate_reports_a_resolutions_dangling_checkpoint_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._resolution_object_name(ids["resolution"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["checkpoint_ref"] = MISSING_CHECKPOINT
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"resolutions.{ids['resolution']}.checkpoint_ref") == [
        "checkpoint-unknown"
    ]


def test_validate_reports_a_resolutions_dangling_conflict_member(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._resolution_object_name(ids["resolution"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["conflict"] = {"first": ids["first"], "second": MISSING_EVIDENCE}
    document["governing"] = ids["first"]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"resolutions.{ids['resolution']}.conflict") == ["evidence-unknown"]


def test_validate_reports_a_gate_records_dangling_checkpoint_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._gate_record_object_name(ids["gate"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["checkpoint_refs"] = [ids["checkpoint"], MISSING_CHECKPOINT]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"gate_records.{ids['gate']}.checkpoint_refs") == [
        "checkpoint-unknown"
    ]
    assert MISSING_CHECKPOINT in "".join(issue.message for issue in result.issues)


def test_validate_reports_a_gate_records_dangling_evidence_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._gate_record_object_name(ids["gate"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["observation"]["evidence_refs"] = [MISSING_EVIDENCE]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"gate_records.{ids['gate']}.observation.evidence_refs") == [
        "evidence-unknown"
    ]


def test_validate_reports_an_input_checkpoint_facts_dangling_evidence_ref(tmp_path):
    root, ids = _judging(tmp_path)
    name = assessment_session._input_checkpoint_object_name(ids["input_checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    canonical_id = document["facts"][0]["canonical_id"]
    document["facts"][0]["evidence_refs"] = [MISSING_EVIDENCE]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"input_checkpoint.facts.{canonical_id}.evidence_refs") == [
        "evidence-unknown"
    ]


def test_a_dangling_reference_is_a_diagnostic_and_never_a_raise(tmp_path):
    # Two references broken at once. `validate` is the verb an assessor runs *because* something is
    # wrong, so it must come back with a diagnosis carrying its whole data payload rather than with
    # one refusal -- or worse, an exit-3 traceback.
    root, ids = _judging(tmp_path)
    name = assessment_session._gate_record_object_name(ids["gate"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["checkpoint_refs"] = [MISSING_CHECKPOINT]
    document["observation"]["evidence_refs"] = [MISSING_EVIDENCE]
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert not result.ok
    assert sorted(
        code
        for code in (issue.code for issue in result.issues)
        if code in {"checkpoint-unknown", "evidence-unknown"}
    ) == ["checkpoint-unknown", "evidence-unknown"]
    assert result.data["tracked_objects"]
    assert result.data["plan_binding_verified"]["verified"] is True
    assert result.data["repairs_available"] == []


def test_validate_reports_an_input_checkpoint_bound_to_another_manifest(tmp_path):
    # The inventory is an inventory *of specific bytes*: a record naming a content hash the plan
    # binding no longer carries is meaningless against the manifest this session is bound to, and
    # `plan-binding-drift` is the code every other artifact whose bytes moved already gets.
    root, ids = _judging(tmp_path)
    name = assessment_session._input_checkpoint_object_name(ids["input_checkpoint"])
    document = _workbench_fixtures.read_session_object(root, name)
    document["manifest_ref"]["content_hash"] = "sha256:" + "e" * 64
    _workbench_fixtures.retrack_as_recorded(root, name, document)

    result = session_view_service.validate_session(root)

    assert "plan-binding-drift" in [issue.code for issue in result.issues]
    # The bundle itself still verifies -- this is the *record's* claim about which bytes it answers,
    # not a bundle edited after the freeze, and the two are different diagnoses.
    assert result.data["plan_binding_verified"]["verified"] is True


def _reference_diagnoses(root: Path) -> list[tuple]:
    """What `_reference_issues` alone says of the session, as `(code, location)` in report order."""
    layout = session_manifest._load_layout(root)
    trials, _, _, _ = session_diagnostics._recorded_summaries(layout)
    trial_view, _ = trial_records.trial_summaries(layout, trials=trials)
    view = checkpoint_view_service.get_checkpoint_view(root, trials=trials, layout=layout).data
    issues = session_diagnostics._reference_issues(
        layout, trials=trials, trial_view=trial_view, checkpoint_view=view
    )
    return [(issue.code, issue.location) for issue in issues]


def _with_two_checkpoints(tmp_path: Path) -> tuple[Path, dict]:
    """:func:`_judging`'s session with a second checkpoint: one record cannot both name an unknown
    trial and a control point its trial's test case does not have."""
    root, ids = _judging(tmp_path)
    second = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=1,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"], ids["second"]),
        subject_artifact_digest=DIGEST_A,
    )
    assert second.ok, second.to_json()
    # The records are read in the order of their names.
    ids["checkpoints"] = sorted([ids["checkpoint"], second.data["checkpoint_record_id"]])
    return root, ids


def test_every_kind_of_dangling_reference_is_reported_at_once_and_in_order(tmp_path):
    root, ids = _with_two_checkpoints(tmp_path)
    of_no_trial, of_no_control_point = ids["checkpoints"]

    def edit(name: str, change) -> None:
        document = _workbench_fixtures.read_session_object(root, name)
        change(document)
        _workbench_fixtures.retrack_as_recorded(root, name, document)

    facts = []

    def edit_input_checkpoint(document: dict) -> None:
        document["manifest_ref"]["content_hash"] = "sha256:" + "e" * 64
        document["facts"][0]["evidence_refs"] = [MISSING_EVIDENCE]
        facts.append(document["facts"][0]["canonical_id"])

    def edit_gate(document: dict) -> None:
        document["checkpoint_refs"] = [MISSING_CHECKPOINT]
        document["observation"]["evidence_refs"] = [MISSING_EVIDENCE]

    def edit_resolution(document: dict) -> None:
        document["checkpoint_ref"] = MISSING_CHECKPOINT
        document["conflict"] = {"first": ids["first"], "second": MISSING_EVIDENCE}
        document["governing"] = ids["first"]

    edit(
        assessment_session._trial_object_name(ids["trial"]),
        lambda document: document["checkpoint_refs"].append(MISSING_CHECKPOINT),
    )
    edit(
        assessment_session._input_checkpoint_object_name(ids["input_checkpoint"]),
        edit_input_checkpoint,
    )
    edit(
        assessment_session._checkpoint_object_name(of_no_trial),
        lambda document: document.update(trial_ref=MISSING_TRIAL),
    )
    edit(
        assessment_session._checkpoint_object_name(of_no_control_point),
        lambda document: document.update(control_point_index=99),
    )
    edit(assessment_session._resolution_object_name(ids["resolution"]), edit_resolution)
    edit(assessment_session._gate_record_object_name(ids["gate"]), edit_gate)

    expected = [
        ("checkpoint-unknown", f"trials.{ids['trial']}.checkpoint_refs"),
        ("plan-binding-drift", "input_checkpoint.manifest_ref"),
        ("evidence-unknown", f"input_checkpoint.facts.{facts[0]}.evidence_refs"),
        ("trial-unknown", f"checkpoints.{of_no_trial}.trial_ref"),
        ("control-point-unknown", f"checkpoints.{of_no_control_point}.control_point_index"),
        ("checkpoint-unknown", f"resolutions.{ids['resolution']}.checkpoint_ref"),
        ("evidence-unknown", f"resolutions.{ids['resolution']}.conflict"),
        ("checkpoint-unknown", f"gate_records.{ids['gate']}.checkpoint_refs"),
        ("evidence-unknown", f"gate_records.{ids['gate']}.observation.evidence_refs"),
    ]
    assert _reference_diagnoses(root) == expected
    reported = [
        (issue.code, issue.location) for issue in session_view_service.validate_session(root).issues
    ]
    assert [entry for entry in reported if entry in expected] == expected


def test_a_session_whose_references_all_resolve_reports_no_dangling_one(tmp_path):
    root, _ids = _with_two_checkpoints(tmp_path)

    assert _reference_diagnoses(root) == []
    result = session_view_service.validate_session(root)
    assert result.ok, result.to_json()


# ---- a conflict that arrives after the record ----------------------------


def _passing(tmp_path: Path) -> tuple[Path, dict]:
    """A session whose one checkpoint passed over a single governing item, cited and trial-bound."""
    root = _recording(tmp_path)
    trial_id = _trial(root)
    first = _evidence(
        root,
        _artifact(tmp_path, "tool-a.txt", b"observed: tool-a\n"),
        kind="report",
        trial_ref=trial_id,
        artifact_digest=DIGEST_A,
    )
    passed = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial_id,
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(first,),
    )
    assert passed.ok, passed.to_json()
    return root, {
        "trial": trial_id,
        "checkpoint": passed.data["checkpoint_record_id"],
        "first": first,
    }


def test_validate_reports_a_control_point_two_current_records_answer(tmp_path):
    """The read-side counterpart of `checkpoint-exists` (review round 4).

    `record_checkpoint` refuses the second record, so no supported command sequence reaches this --
    which is exactly why the diagnosis is needed: hand-edited, the session showed two contradictory
    unsuperseded outcomes for one control point, `validate` reported nothing, and `close` accepted
    it. `current_input_checkpoint` already refuses to pick between two current inventories; the
    procedural checkpoint had no such reader at all.
    """
    root, ids = _passing(tmp_path)
    document = dict(
        checkpoint_records.load_checkpoint(session_manifest._load_layout(root), ids["checkpoint"])
    )
    twin_id = assessment_session.CHECKPOINT_ID_PREFIX + uuid.uuid4().hex
    document["checkpoint_record_id"] = twin_id
    document["checkpoint"] = dict(document["checkpoint"], checkpoint_id=twin_id, status="Fail")
    _workbench_fixtures.retrack_as_recorded(
        root,
        assessment_session._checkpoint_object_name(twin_id),
        document,
        like=assessment_session._checkpoint_object_name(ids["checkpoint"]),
    )

    result = session_view_service.validate_session(root)

    duplicates = [issue for issue in result.issues if issue.code == "checkpoint-exists"]
    assert len(duplicates) == 1
    assert duplicates[0].location == f"checkpoints.{ids['trial']}.0"
    assert ids["checkpoint"] in duplicates[0].message
    assert twin_id in duplicates[0].message


def test_validate_does_not_call_a_correction_a_duplicate(tmp_path):
    """A chain of corrections is one current outcome however long it is: the superseded record is
    history, and a diagnostic that fired on every re-record would make the ordinary correction
    sequence look like damage."""
    root, ids = _passing(tmp_path)
    corrected = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Fail",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"],),
        supersedes=ids["checkpoint"],
    )
    assert corrected.ok, corrected.to_json()

    result = session_view_service.validate_session(root)

    assert [issue.code for issue in result.issues if issue.code == "checkpoint-exists"] == []


def test_validate_flags_a_conflict_that_arrived_after_the_record(tmp_path):
    # The owner decision of 2026-08-24 made mechanical: the record **stands**, and the system says
    # so. Evidence bound to the same trial arriving later can put the recorded base into conflict;
    # `validate` re-derives over the current trial-bound evidence and reports the pairs.
    root, ids = _passing(tmp_path)
    second = _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"checkpoints.{ids['checkpoint']}") == ["conflict-after-record"]
    message = "".join(issue.message for issue in result.issues)
    assert ids["first"] in message and second in message


def test_the_flagged_record_is_left_byte_identical(tmp_path):
    # No auto-invalidation and no edited bytes: the flag is derived on every read and stored
    # nowhere, and the recorded document still says exactly what the assessor recorded.
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )
    before = _snapshot(root)

    result = session_view_service.validate_session(root)

    assert [issue.code for issue in result.issues] == ["conflict-after-record"]
    assert _snapshot(root) == before
    document = _workbench_fixtures.read_session_object(
        root, assessment_session._checkpoint_object_name(ids["checkpoint"])
    )
    assert document["checkpoint"]["status"] == "Pass"
    assert "conflict_after_record" not in document


def test_validate_and_the_checkpoint_view_cannot_disagree_about_what_arrived(tmp_path):
    # One rule, two callers, one spelling: `validate`'s flag is exactly the pairs
    # `get_checkpoint_view` reports, because both reach the answer through the same
    # `precedence_with_resolutions` over the same item set.
    root, ids = _passing(tmp_path)
    second = _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )

    view = checkpoint_view_service.get_checkpoint_view(root)
    result = session_view_service.validate_session(root)

    (summary,) = view.data["checkpoints"]
    assert summary["conflict_after_record"] == [[ids["first"], second]]
    flagged = [issue for issue in result.issues if issue.code == "conflict-after-record"]
    assert len(flagged) == 1
    assert str(summary["conflict_after_record"]) in flagged[0].message


def test_performing_the_prescribed_correction_clears_the_flag(tmp_path):
    """The diagnostic must be one an assessor can act on, and this is the whole of acting on it.

    Until review round 3 the flag was pinned to the record it named for the life of the session: the
    reader walked every checkpoint summary and ignored `superseded_by`, the record's bytes are
    immutable and the flag is derived, so **no action cleared it** -- `session validate` returned
    `conflict-after-record` against the superseded original for ever. The reader now follows the
    rule `_unrecorded_control_points` states: the superseded record is history, and history is not
    an answer.

    The sequence below is the plan's own, and it is also the one the refusal message now spells:
    re-record `Blocked` citing **both** items (the pair stands over those citations, which is
    exactly why resolving against the *flagged* record is refused `conflict-not-unresolved`),
    resolve against that record, then re-record `Pass` citing the resolution."""
    root, ids = _passing(tmp_path)
    second = _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )
    flagged = session_view_service.validate_session(root)
    assert [issue.code for issue in flagged.issues] == ["conflict-after-record"]

    # Resolving against the flagged record itself is refused -- the remedy the old message read as.
    refused = resolution_service.record_resolution(
        root,
        checkpoint_ref=ids["checkpoint"],
        conflict_first=ids["first"],
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        rationale="the two reports describe two different exports of the same model",
        resolved_by=OPERATOR,
        actor=ACTOR,
    )
    assert [issue.code for issue in refused.issues] == ["conflict-not-unresolved"]

    blocked = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Blocked",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"], second),
        subject_artifact_digest=DIGEST_A,
        supersedes=ids["checkpoint"],
    )
    assert blocked.ok, blocked.to_json()
    resolution = resolution_service.record_resolution(
        root,
        checkpoint_ref=blocked.data["checkpoint_record_id"],
        conflict_first=ids["first"],
        conflict_second=second,
        basis=admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH,
        rationale="the two reports describe two different exports of the same model",
        resolved_by=OPERATOR,
        actor=ACTOR,
    )
    assert resolution.ok, resolution.to_json()
    corrected = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Pass",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(ids["first"], second),
        resolution_refs=(resolution.data["resolution_id"],),
        subject_artifact_digest=DIGEST_A,
        supersedes=blocked.data["checkpoint_record_id"],
    )
    assert corrected.ok, corrected.to_json()

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert list(result.issues) == []


def test_the_message_names_the_three_step_correction_rather_than_a_two_step_one(tmp_path):
    """The remedy a refusal prescribes has to be one the service accepts.

    "Record a resolution and re-record the checkpoint citing it to supersede this one" -- the old
    text -- is refused `conflict-not-unresolved` if followed literally, because the flagged record's
    own `evidence_refs` do not name the item that arrived, so no pair stands over its citations."""
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )

    result = session_view_service.validate_session(root)

    (message,) = [issue.message for issue in result.issues if issue.code == "conflict-after-record"]
    assert f"--supersedes {ids['checkpoint']}" in message
    assert "evidence-resolve" in message
    assert "conflict-not-unresolved" in message


# ---- a recorded status the evidence base no longer supports ---------------


def test_validate_reports_a_pass_whose_governing_item_was_superseded(tmp_path):
    """Review round 6. `evidence-add --checkpoint <chk> --supersedes <governing-item>` is a legal
    later command, and a replacement that governs nothing takes the `Pass`'s support away without
    producing a conflicting pair -- so `conflict-after-record`, which reports **pairs**, had nothing
    to report and `validate` came back clean over a pass resting on nothing.

    The rule that catches it is not a new one: it is `record_checkpoint`'s own
    `checkpoint-ungoverned`, re-asked over the evidence base as it stands. Before this, the read
    paths applied a strict subset of what the writer applied, which is the shape of every defect the
    six review rounds of this milestone found."""
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "note.txt", b"observed: an operator note\n"),
        kind="note",
        source="operator",
        checkpoint_ref=ids["checkpoint"],
        supersedes=ids["first"],
    )

    result = session_view_service.validate_session(root)

    assert _codes_at(result, f"checkpoints.{ids['checkpoint']}") == ["checkpoint-ungoverned"]
    (message,) = [issue.message for issue in result.issues if issue.code == "checkpoint-ungoverned"]
    # The record stands and the correction is the one every correction here is: a new record.
    assert f"--supersedes {ids['checkpoint']}" in message
    assert "'Pass'" in message


def test_validate_and_the_checkpoint_view_cannot_disagree_about_what_is_supportable(tmp_path):
    # One rule, three callers, one spelling: the writer refuses on it, the view derives it, and
    # `validate` reports what the view derived rather than deriving it again.
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "note.txt", b"observed: an operator note\n"),
        kind="note",
        source="operator",
        checkpoint_ref=ids["checkpoint"],
        supersedes=ids["first"],
    )

    view = checkpoint_view_service.get_checkpoint_view(root)
    result = session_view_service.validate_session(root)

    (summary,) = view.data["checkpoints"]
    assert [entry["code"] for entry in summary["status_unsupported"]] == ["checkpoint-ungoverned"]
    reported = [issue for issue in result.issues if issue.code == "checkpoint-ungoverned"]
    assert len(reported) == 1
    assert summary["status_unsupported"][0]["message"] in reported[0].message


def test_the_record_the_diagnosis_names_is_left_byte_identical(tmp_path):
    # The owner decision of 2026-08-24 governs this diagnosis as it governs the conflict flag: the
    # record stands, nothing is auto-invalidated, and no reason is stored on it.
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "note.txt", b"observed: an operator note\n"),
        kind="note",
        source="operator",
        checkpoint_ref=ids["checkpoint"],
        supersedes=ids["first"],
    )
    before = _snapshot(root)

    result = session_view_service.validate_session(root)

    assert [issue.code for issue in result.issues] == ["checkpoint-ungoverned"]
    assert _snapshot(root) == before
    document = _workbench_fixtures.read_session_object(
        root, assessment_session._checkpoint_object_name(ids["checkpoint"])
    )
    assert document["checkpoint"]["status"] == "Pass"
    assert "status_unsupported" not in document


def test_a_flagged_conflict_is_not_also_reported_as_the_pass_it_undermines(tmp_path):
    """One condition, one issue. A `Pass` whose base has come into conflict is *both* flagged and
    unsupportable, and `conflict-after-record` is the one that names the pairs and prescribes the
    three-record correction -- reporting the pair rule twice would give an assessor two issues and
    an issue count overstating the damage."""
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "tool-b.txt", b"observed: tool-b\n"),
        kind="report",
        trial_ref=ids["trial"],
        artifact_digest=DIGEST_B,
    )

    result = session_view_service.validate_session(root)

    assert [issue.code for issue in result.issues] == ["conflict-after-record"]


def test_a_correction_of_the_unsupported_record_clears_the_diagnosis(tmp_path):
    # A diagnosis has to be one an assessor can act on: the superseded record is history, and the
    # record that replaces it rests on what is actually there.
    root, ids = _passing(tmp_path)
    _evidence(
        root,
        _artifact(tmp_path, "note.txt", b"observed: an operator note\n"),
        kind="note",
        source="operator",
        checkpoint_ref=ids["checkpoint"],
        supersedes=ids["first"],
    )

    corrected = checkpoint_service.record_checkpoint(
        root,
        trial_ref=ids["trial"],
        control_point_index=0,
        status="Fail",
        claim_type=admissibility.CLAIM_ARTIFACT_CORRECTNESS,
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
        supersedes=ids["checkpoint"],
    )
    assert corrected.ok, corrected.to_json()

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert list(result.issues) == []


def test_a_conflict_that_already_stood_is_not_flagged_as_arriving_after(tmp_path):
    # It arrived *with* the record, and the record already says so -- it was recorded `Blocked` over
    # exactly that pair. Flagging it would point an assessor at a document that already tells them.
    root, _ids = _judging(tmp_path)

    result = session_view_service.validate_session(root)

    assert result.ok, result.to_json()
    assert "conflict-after-record" not in [issue.code for issue in result.issues]
