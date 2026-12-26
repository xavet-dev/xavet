"""`evidence_service` -- taking one artifact into a session as evidence.

Four properties carry this file:

1. **One read serves the recorded digest and the stored bytes.** `reference.hash` and the stored
   object's own filename are two statements that must be about the same bytes, and nothing anywhere
   compares them -- `read_file_object` verifies an object against its own name, which the store's
   read is what produced. So the service goes through `read_source_bytes` + `bytes_digest` +
   `write_bytes_object` rather than hashing a path and then handing that path to a storing call, and
   the test for it makes *every* read of the source return different bytes.

2. **One id, not two.** `intake_id` is minted and written into M1's required `reference.id` as well,
   so a trial's `evidence_refs`, an `--evidence` citation and M3C's `finding.source_refs` all
   resolve the same record rather than whichever half was nearest.

3. **Intake never refuses an item for being weak.** A SUT-sourced, completeness-`unknown`,
   digest-less item is *recorded with what it is*, and the derived admissibility says how weak it
   is. What refuses are the mechanical conditions only -- an unreadable file, an unknown trial, an
   unknown superseded intake, an unqualified `log`, an unregistered collector, a session that is not
   open -- and every one of them writes nothing.

4. **Admissibility is derived, never stored.** No field of a committed intake carries a verdict, and
   the one `add_evidence` reports is recomputed from the committed record through the pure
   `tools.assessment.admissibility`.

`test_evidence_intake_reading.py` covers the way back: `load_intakes` and `get_evidence_view`.

Every session here is reached through `_workbench_fixtures.make_open_session`, never assembled by
hand, for the reason its docstring gives: a session built any other way asserts against a state no
supported command sequence can reach.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tools.assessment import admissibility
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._evidence import (
    ACTOR,
    ARTIFACT,
    INSTRUCTIONS_REF,
    OPERATOR,
    _add,
    _artifact,
    _document,
    _every_key,
    _layout,
    _manifest,
    _open_session,
    _snapshot,
    _started,
    _write_manifest,
    _wrote_nothing,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    evidence_service,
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


def _operations(root: Path) -> list[dict]:
    """Every audit entry this session has recorded, oldest first."""
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]


def _session_with_checkpoint(tmp_path: Path) -> Path:
    """An open session that already holds one procedural checkpoint record.

    Reached through the shared fixture rather than by writing the record, for the reason every
    session here is: a state no supported command sequence produces is a state nothing this asserts
    about is true of.
    """
    return _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )


def _checkpoint_ref(root: Path) -> str:
    """The `chk-` id of the one checkpoint :func:`_session_with_checkpoint` recorded."""
    checkpoints = checkpoint_records.load_checkpoints(_layout(root))
    assert len(checkpoints) == 1, checkpoints
    return checkpoints[0]["checkpoint_record_id"]


def _trial_ref(root: Path) -> str:
    """The `tri-` id of the one trial :func:`_session_with_checkpoint` started."""
    trials = trial_records.load_trials(_layout(root))
    assert len(trials) == 1, trials
    return trials[0]["trial_id"]


#: `evidence-intake-record.schema.json`'s own `intake_ref` pattern, read from the schema rather
#: than restated here: the minted id and the pattern that accepts it are one rule, and a test that
#: spelled its own would let the two drift.
_INTAKE_ID_PATTERN = json.loads(
    (
        Path(assessment_session.__file__).resolve().parent.parent
        / "schemas"
        / "evidence-intake-record.schema.json"
    ).read_text(encoding="utf-8")
)["$defs"]["intake_ref"]["pattern"]


def _validate_intake_id(intake_id: str) -> bool:
    """Does `intake_id` satisfy the schema's own `intake_ref` pattern?"""
    return re.match(_INTAKE_ID_PATTERN, intake_id) is not None


# --------------------------------------------------------------------------
# The bytes, and the one read they and their digest come from
# --------------------------------------------------------------------------


def test_the_artifacts_bytes_are_copied_into_the_session_store(tmp_path):
    root = _open_session(tmp_path)
    source = _artifact(tmp_path)

    result = _add(root, source)

    assert result.ok, result.to_json()
    stored = root / result.data["bytes_path"]
    assert stored.parent == root / assessment_session.EVIDENCE_CATEGORY
    # `read_file_object` never returns unverified bytes: it re-hashes them against the digest in
    # their own filename, so this assertion is the verification as much as it is the content.
    assert storage.read_file_object(stored) == ARTIFACT
    assert result.data["bytes_object"] in _layout(root).objects


def test_the_recorded_reference_hash_is_the_digest_of_the_stored_bytes(tmp_path):
    root = _open_session(tmp_path)
    source = _artifact(tmp_path)

    result = _add(root, source)

    document = _document(root, result.data["object"])
    assert document["reference"]["hash"] == storage.bytes_digest(ARTIFACT)
    stored = root / result.data["bytes_path"]
    assert storage.file_content_hash(stored) == document["reference"]["hash"]


def test_the_recorded_hash_and_the_stored_bytes_come_from_one_read(tmp_path, monkeypatch):
    # `reference.hash` and the stored object's own name are two statements that must be about the
    # same bytes, and nothing ever compares them -- `read_file_object` verifies an object against
    # its own filename, which the *store's* read is what produced. Hashing the path and then handing
    # the path to the store would read the source twice, so a file edited in between (a build still
    # writing, a synced directory) would record a digest naming bytes the session does not hold.
    # Here every read of the source returns different bytes; one read is what makes them agree.
    root = _open_session(tmp_path)
    source = _artifact(tmp_path)
    reads = []
    read_bytes = Path.read_bytes

    def changing(self):
        payload = read_bytes(self)
        if Path(self) == source:
            reads.append(payload)
            source.write_bytes(b"changed-%d\n" % len(reads))
        return payload

    monkeypatch.setattr(Path, "read_bytes", changing)
    result = _add(root, source)
    monkeypatch.undo()

    assert result.ok, result.to_json()
    assert reads == [ARTIFACT]
    stored = root / result.data["bytes_path"]
    assert storage.read_file_object(stored) == ARTIFACT
    document = _document(root, result.data["object"])
    assert storage.file_content_hash(stored) == document["reference"]["hash"]


def test_the_locator_keeps_the_original_path(tmp_path):
    # Provenance belongs in the locator; the stored object's own name carries only what the store
    # guarantees about it, which is why its suffix is always `.bin`.
    root = _open_session(tmp_path)
    source = _artifact(tmp_path, "Makefile", b"all:\n\techo built\n")

    result = _add(root, source, kind="command-output")

    assert result.data["reference"]["locator"] == str(source)
    assert Path(result.data["bytes_path"]).name.endswith(".bin")


# --------------------------------------------------------------------------
# One id, and two attributions that are not the same fact
# --------------------------------------------------------------------------


def test_the_intake_id_and_the_reference_id_are_one_value(tmp_path):
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    intake_id = result.data["intake_id"]
    assert intake_id.startswith(assessment_session.EVIDENCE_ID_PREFIX)
    # 32 lowercase hex after the prefix -- what `evidence-intake-record.schema.json`'s own
    # `intake_ref` pattern pins, and the discipline every other minted identifier follows.
    assert re.fullmatch(r"[0-9a-f]{32}", intake_id[len(assessment_session.EVIDENCE_ID_PREFIX) :]), (
        intake_id
    )
    # And the schema's own `intake_ref` pattern agrees, so the two rules cannot drift apart.
    assert _validate_intake_id(intake_id)

    document = _document(root, result.data["object"])
    assert document["intake_id"] == intake_id
    assert document["reference"]["id"] == intake_id


def test_one_id_resolves_the_record_from_a_trial_and_from_the_service(tmp_path):
    # The whole point of one id: the same string a trial cites is the one the reader resolves.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake_id = _add(root, _artifact(tmp_path), trial_ref=trial_id).data["intake_id"]

    action = trial_service.record_action(
        root,
        trial_id=trial_id,
        action="export ARXML",
        response="written to out.arxml",
        performed_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(intake_id,),
    )

    assert action.ok, action.to_json()
    trial = trial_records.load_trial(_layout(root), trial_id)
    assert trial["evidence_refs"] == [intake_id]
    assert [item["intake_id"] for item in evidence_service.load_intakes(_layout(root))] == [
        intake_id
    ]


def test_recorded_by_is_the_actor_and_collected_by_a_participant_id(tmp_path):
    # The same split `declaration.declared_by` and `performed_by` already carry: who ran the command
    # and who is answerable for the artifact are different facts, and only the second resolves
    # against the frozen register.
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    document = _document(root, result.data["object"])
    assert document["recorded_by"] == ACTOR
    assert document["reference"]["collected_by"] == OPERATOR
    register = participant_register.load_participant_register(_layout(root))
    assert participant_register.participant_by_id(register, OPERATOR) is not None
    # And the actor is *not* looked for in the register: it never was a participant id.
    assert participant_register.participant_by_id(register, ACTOR) is None


def test_only_the_collector_is_resolved_against_the_register(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    seen = []
    real = participant_register.resolve_attribution

    def _spy(register, **kwargs):
        seen.append(kwargs)
        return real(register, **kwargs)

    monkeypatch.setattr(participant_register, "resolve_attribution", _spy)

    assert _add(root, _artifact(tmp_path)).ok

    assert seen == [{"performed_by": OPERATOR}]
    # No role is required of a collector: anyone may hand over an artifact, including the SUT
    # developer, which is what `source: sut` is for -- refusing it would make the weakest evidence
    # class unrecordable rather than weak.
    assert "required_role" not in seen[0]


# --------------------------------------------------------------------------
# The binding, and the item that is bound to no trial
# --------------------------------------------------------------------------


def test_the_binding_names_the_trial_the_baseline_and_the_artifact_digest(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    subject = "sha256:" + "ab" * 32
    baseline = session_declarations.load_declarations(_layout(root))["configuration-baseline"]

    result = _add(root, _artifact(tmp_path), trial_ref=trial_id, artifact_digest=subject)

    assert result.data["binding"] == {
        "configuration_baseline_declaration": baseline["declaration_id"],
        "trial_ref": trial_id,
        "artifact_digest": subject,
    }
    assert _document(root, result.data["object"])["binding"] == result.data["binding"]


def test_the_artifact_digest_is_a_different_fact_from_the_reference_hash(tmp_path):
    # A validator's report *about* `out.arxml` is evidence whose own bytes hash one way and whose
    # subject hashes another; an `artifact-correctness` claim binds on the subject.
    root = _open_session(tmp_path)
    subject = "sha256:" + "cd" * 32

    result = _add(
        root,
        _artifact(tmp_path, "report.txt", b"0 violations\n"),
        kind="report",
        artifact_digest=subject,
    )

    document = _document(root, result.data["object"])
    assert document["binding"]["artifact_digest"] == subject
    assert document["reference"]["hash"] == storage.bytes_digest(b"0 violations\n")
    assert document["reference"]["hash"] != subject


def test_an_item_bound_to_no_trial_is_recorded_with_no_trial_ref(tmp_path):
    # Gate-level evidence: G0-G5 observations are session-level rather than per-trial and
    # `gate-observation.schema.json` requires non-empty `evidence_refs` on every one, so evidence
    # must be recordable against no trial at all.
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    assert result.ok, result.to_json()
    document = _document(root, result.data["object"])
    assert "trial_ref" not in document["binding"]
    assert "configuration_baseline_declaration" in document["binding"]
    # And it is unbound rather than malformed: recorded, admissible, and demoted for saying so.
    assert result.data["admissibility"]["admissible"] is True
    assert admissibility.REASON_UNBOUND_TO_TRIAL in result.data["admissibility"]["reasons"]
    assert result.data["admissibility"]["authority"] == admissibility.AUTHORITY_DOCUMENTED


def test_no_checkpoint_ref_is_written_when_none_is_given(tmp_path):
    # The common case, and it stays the common case: the `chk-` id is minted at record time, so the
    # first record of a control point can never be cited by the evidence it rests on. An item with
    # no `--checkpoint` carries no `binding.checkpoint_ref` at all rather than a null one.
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    assert "checkpoint_ref" not in _document(root, result.data["object"])["binding"]


def test_a_checkpoint_binding_is_recorded_for_a_checkpoint_this_session_tracks(tmp_path):
    # M3A-2a left `binding.checkpoint_ref` shape-constrained and existence-unchecked because the
    # record it resolves against did not exist. It does now, and this is the flow it is *for*:
    # evidence collected against an already-recorded checkpoint, typically for the re-record after
    # a resolution.
    root = _session_with_checkpoint(tmp_path)
    checkpoint_ref = _checkpoint_ref(root)

    result = _add(root, _artifact(tmp_path), checkpoint_ref=checkpoint_ref)

    assert result.ok, result.to_json()
    assert result.data["binding"]["checkpoint_ref"] == checkpoint_ref
    assert _document(root, result.data["object"])["binding"]["checkpoint_ref"] == checkpoint_ref
    # And it is visible in the audit trail beside the other binding facts, for `trial_ref`'s reason:
    # a binding that could not be seen in the trail would be an edit.
    assert _operations(root)[-1]["detail"]["checkpoint_ref"] == checkpoint_ref


def test_an_unknown_checkpoint_binding_is_refused_and_writes_nothing(tmp_path):
    # The existence check M3A-2a deferred, asked of the manifest through
    # `session_manifest._tracks_checkpoint` -- the same question `_check_supersedes` asks about an
    # intake, and answered before the first byte is written.
    root = _session_with_checkpoint(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), checkpoint_ref="chk-" + "f" * 32)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    assert result.issues[0].location == "checkpoint_ref"
    _wrote_nothing(root, before)


def test_an_input_checkpoint_id_is_not_a_procedural_checkpoint(tmp_path):
    # The two kinds share the `checkpoints/` directory under separate identifier namespaces, and
    # `binding.checkpoint_ref` resolves against procedural records and nothing else -- so an `icp-`
    # id is not merely rejected by the schema pattern, it is unknown to this check as well.
    root = _session_with_checkpoint(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), checkpoint_ref="icp-" + "1" * 32)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["checkpoint-unknown"]
    _wrote_nothing(root, before)


def test_an_intake_with_no_checkpoint_ref_classifies_exactly_as_before(tmp_path):
    # The read path keeps `checkpoint_ref=None`: there is no target checkpoint here to judge
    # against, and the dimension is consulted only where one is in hand
    # (`checkpoint_service.record_checkpoint`). So an M3A-2a-era intake -- no
    # `binding.checkpoint_ref` at all -- classifies byte-identically to the way it always did, with
    # neither checkpoint reason anywhere in its verdict.
    root = _session_with_checkpoint(tmp_path)
    trial_id = _trial_ref(root)

    result = _add(root, _artifact(tmp_path), trial_ref=trial_id)

    assert result.ok, result.to_json()
    reasons = result.data["admissibility"]["reasons"]
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in reasons
    # And the same on every later read, through the view rather than through the recording call.
    view = evidence_service.get_evidence_view(root)
    assert view.ok, view.to_json()
    item = next(
        entry for entry in view.data["evidence"] if entry["intake_id"] == result.data["intake_id"]
    )
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in item["admissibility"]["reasons"]
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in item["admissibility"]["reasons"]


def test_an_intake_bound_to_a_checkpoint_still_classifies_unconsulted_on_the_read_path(tmp_path):
    # And so does one that *does* carry the binding: the read path has no checkpoint to judge
    # against either way, so the dimension is silent rather than reported as a mismatch.
    root = _session_with_checkpoint(tmp_path)

    result = _add(root, _artifact(tmp_path), checkpoint_ref=_checkpoint_ref(root))

    assert result.ok, result.to_json()
    reasons = result.data["admissibility"]["reasons"]
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in reasons


# --------------------------------------------------------------------------
# Supersession -- a correction is a new record, never an edit
# --------------------------------------------------------------------------


def test_supersedes_records_the_chain_without_touching_the_superseded_record(tmp_path):
    root = _open_session(tmp_path)
    first = _add(root, _artifact(tmp_path, "first.arxml", b"first\n"))
    first_object = first.data["object"]
    before = _document(root, first_object)
    before_path = _layout(root).path_for(first_object)

    second = _add(
        root,
        _artifact(tmp_path, "second.arxml", b"second\n"),
        supersedes=first.data["intake_id"],
    )

    assert second.ok, second.to_json()
    assert second.data["supersedes"] == first.data["intake_id"]
    assert _document(root, second.data["object"])["supersedes"] == first.data["intake_id"]
    # Both records stay on disk and in the manifest -- nothing is ever deleted, because an earlier
    # audit entry names the one that was superseded -- and the earlier one is byte-identical.
    assert _document(root, first_object) == before
    assert _layout(root).path_for(first_object) == before_path
    assert first_object in _layout(root).objects
    assert "supersedes" not in before


def test_a_chain_of_supersessions_is_allowed(tmp_path):
    root = _open_session(tmp_path)
    first = _add(root, _artifact(tmp_path, "a.txt", b"a\n"))
    second = _add(root, _artifact(tmp_path, "b.txt", b"b\n"), supersedes=first.data["intake_id"])

    third = _add(root, _artifact(tmp_path, "c.txt", b"c\n"), supersedes=second.data["intake_id"])

    assert third.ok, third.to_json()
    assert len(evidence_service.load_intakes(_layout(root))) == 3


def test_an_intake_carries_no_supersedes_when_it_corrects_nothing(tmp_path):
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    assert result.data["supersedes"] is None
    assert "supersedes" not in _document(root, result.data["object"])


# --------------------------------------------------------------------------
# Weak evidence is recorded, not refused
# --------------------------------------------------------------------------


def test_a_weak_item_is_committed_with_its_derived_admissibility(tmp_path):
    # The roadmap's own rule: evidence "does not gain authority from its kind alone", so stale,
    # unbound or SUT-produced evidence is recorded *with what it is*. A session records; it does not
    # curate. Nothing about this item is refused, and nothing about it is flattering either.
    root = _open_session(tmp_path)

    result = _add(
        root,
        _artifact(tmp_path, "sut-message.txt", b"export succeeded\n"),
        kind="note",
        source="sut",
        completeness="unknown",
    )

    assert result.ok, result.to_json()
    verdict = result.data["admissibility"]
    assert verdict["admissible"] is True
    assert verdict["authority"] == admissibility.AUTHORITY_ASSERTED
    assert admissibility.REASON_SOURCE_IS_SUT in verdict["reasons"]
    assert admissibility.REASON_COMPLETENESS_UNKNOWN in verdict["reasons"]
    document = _document(root, result.data["object"])
    assert document["source"] == "sut"
    assert document["completeness"] == "unknown"
    assert "artifact_digest" not in document["binding"]


def test_no_admissibility_verdict_reaches_the_committed_record(tmp_path):
    # Derived on every read and stored nowhere: the facts it rests on keep changing after intake --
    # a trial closes, a superseding record lands, the stored bytes stop verifying -- and a stored
    # verdict would name a conclusion nothing recomputes and nothing compares.
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _add(root, _artifact(tmp_path), trial_ref=trial_id)

    document = _document(root, result.data["object"])
    assert "admissibility" not in document
    assert "authority" not in document
    assert "admissible" not in document
    # Every key at every depth, not only the top level: a verdict written into `binding` or
    # `reference` would be just as much a second truth, and a top-level scan would not see it.
    assert not [key for key in _every_key(document) if "admissib" in key or "authority" in key]
    assert result.data["admissibility"]["authority"] == admissibility.AUTHORITY_DEMONSTRATED


def test_an_independently_obtained_bound_item_is_demonstrated(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)

    result = _add(root, _artifact(tmp_path), trial_ref=trial_id, source="operator")

    verdict = result.data["admissibility"]
    assert verdict["admissible"] is True
    assert verdict["authority"] == admissibility.AUTHORITY_DEMONSTRATED
    # The whole reason list, not a membership test: an item with nothing wrong with it must carry
    # exactly the one explanatory reason saying which authority row it took, and no shortfall.
    assert verdict["reasons"] == [admissibility.REASON_INDEPENDENTLY_OBTAINED]
    # And a second derivation over the same unchanged session returns the same tuple in the same
    # order, which is what makes two reads of one session byte-identical.
    layout = _layout(root)
    again = evidence_service._derive_admissibility(
        layout,
        evidence_service.load_intakes(layout)[0],
        trial=trial_records.load_trial(layout, trial_id),
        register=participant_register.load_participant_register(layout),
    )
    assert evidence_service._admissibility_data(again) == verdict


# --------------------------------------------------------------------------
# Refusals -- every one of them writes nothing
# --------------------------------------------------------------------------


def test_a_log_without_a_completeness_qualifier_is_refused(tmp_path):
    # The roadmap's rule is specifically that a *completeness-qualified* execution log governs
    # whether an operation ran; an unqualified one does not, and a log taken in without one could
    # never be told from a log nobody checked.
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path, "run.log", b"...\n"), kind="log")

    assert [issue.code for issue in result.issues] == ["evidence-completeness-missing"]
    _wrote_nothing(root, before)


def test_a_log_with_a_completeness_qualifier_is_recorded(tmp_path):
    root = _open_session(tmp_path)

    result = _add(
        root, _artifact(tmp_path, "run.log", b"...\n"), kind="log", completeness="complete"
    )

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["completeness"] == "complete"


def test_a_non_log_kind_may_carry_a_completeness_qualifier(tmp_path):
    # The schema's conditional has deliberately no `else`: the rule is that an unqualified *log*
    # does not govern an `operation-executed` claim, not that completeness is meaningless elsewhere.
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path), completeness="partial")

    assert result.ok, result.to_json()
    assert _document(root, result.data["object"])["completeness"] == "partial"


def test_an_unreadable_artifact_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, tmp_path / "collected" / "never-written.arxml")

    assert [issue.code for issue in result.issues] == ["evidence-file-unreadable"]
    _wrote_nothing(root, before)


def test_a_trial_this_session_does_not_track_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(
        root,
        _artifact(tmp_path),
        trial_ref=assessment_session.TRIAL_ID_PREFIX + "0" * 32,
    )

    assert [issue.code for issue in result.issues] == ["trial-unknown"]
    _wrote_nothing(root, before)


def test_a_supersedes_naming_no_intake_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(
        root, _artifact(tmp_path), supersedes=assessment_session.EVIDENCE_ID_PREFIX + "0" * 32
    )

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    _wrote_nothing(root, before)


def test_a_supersedes_naming_an_intakes_bytes_slot_is_evidence_unknown(tmp_path):
    # `<intake_id>_bytes` composes the name of the tracked *bytes* slot beside the record, so a
    # membership test over the composed name alone would clear it here and let the schema pattern
    # answer `evidence-invalid` -- a second code for one condition. The record/bytes distinction
    # lives in `assessment_session._is_evidence_object_name`, and this asks through it.
    root = _open_session(tmp_path)
    recorded = _add(root, _artifact(tmp_path)).data["intake_id"]
    impostor = recorded + assessment_session._BYTES_OBJECT_SUFFIX
    assert assessment_session._evidence_object_name(
        impostor
    ) == assessment_session._bytes_object_name(assessment_session._evidence_object_name(recorded))
    assert assessment_session._evidence_object_name(impostor) in _layout(root).objects
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path, "second.txt", b"second\n"), supersedes=impostor)

    assert [issue.code for issue in result.issues] == ["evidence-unknown"]
    _wrote_nothing(root, before)


def test_a_collector_who_is_not_a_registered_participant_is_refused(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), collected_by="nobody")

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    _wrote_nothing(root, before)


@pytest.mark.parametrize("status", ["new", "declaring"])
def test_a_session_that_is_not_open_yet_is_refused(tmp_path, status):
    # The inverse of M3A-1's `session-open`: an intake binds to the participant register and to the
    # configuration-baseline declaration, and those are frozen -- and therefore citable -- only by
    # `session open --confirm`.
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source, artifact_contents={"assessment_plan": {}})
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=source, actor=ACTOR).ok
    if status == "declaring":
        assert participant_service.add_participant(
            root,
            participant=dict(_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT),
            actor=ACTOR,
        ).ok
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path))

    assert [issue.code for issue in result.issues] == ["session-not-open"]
    assert status in result.issues[0].message
    _wrote_nothing(root, before)


def test_a_root_that_is_not_a_session_is_refused(tmp_path):
    missing = tmp_path / "nowhere"

    result = _add(missing, _artifact(tmp_path))

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert not missing.exists()


def test_an_unusable_actor_is_refused_before_the_store_is_touched(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), actor="")

    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    _wrote_nothing(root, before)


def test_a_kind_outside_the_vocabulary_is_refused_before_anything_is_written(tmp_path):
    # The fail-closed boundary every service puts over its own commit point. The CLI restricts
    # `--kind` to the vocabulary's members, so this is reachable only by a direct service call --
    # which is exactly the caller a protocol method would be.
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), kind="rumour")

    assert [issue.code for issue in result.issues] == ["evidence-invalid"]
    _wrote_nothing(root, before)


def test_a_malformed_artifact_digest_is_refused_before_anything_is_written(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path), artifact_digest="sha256:not-a-digest")

    assert [issue.code for issue in result.issues] == ["evidence-invalid"]
    _wrote_nothing(root, before)


def test_a_declaration_removed_out_of_band_refuses_the_intake(tmp_path):
    # Unreachable by any supported command sequence -- `session open --confirm` refuses a session
    # with no `configuration-baseline` -- and kept as the fail-closed boundary all the same: a
    # session whose declarations were removed must refuse to record evidence claiming a
    # configuration binding it does not have. Reached by hand-editing the manifest, which is the
    # only honest way to test a boundary no command can walk to.
    root = _open_session(tmp_path)
    manifest = _manifest(root)
    baseline_object = assessment_session.declaration_object_name("configuration-baseline", None)
    del manifest["objects"][baseline_object]
    _write_manifest(root, manifest)
    before = _snapshot(root)

    # The audit log still says that the session declared one.
    result = _add(root, _artifact(tmp_path))

    assert [issue.code for issue in result.issues] == ["declaration-invalid"]
    assert result.issues[0].location == f"objects.{baseline_object}"
    _wrote_nothing(root, before)

    _workbench_fixtures.forget_in_audit_log(
        root, assessment_session.DECLARATION_RECORDED_OPERATION_TYPE, kind="configuration-baseline"
    )
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path))

    assert [issue.code for issue in result.issues] == ["declaration-missing"]
    _wrote_nothing(root, before)


# --------------------------------------------------------------------------
# The lock, and the order this session's one remaining writer takes it in
# --------------------------------------------------------------------------


def test_add_evidence_locks_before_it_loads(tmp_path, monkeypatch):
    # A manifest read before the lock is a manifest another process may replace before the
    # read-modify-commit cycle closes over it. The shared spy asserts the lock is *held at the
    # instant the manifest is read* -- the property itself rather than a proxy for it -- and it is
    # installed on `session_manifest._load_layout`, the loader this service uses.
    # `trial_service` pins this over its three writers; `add_evidence` is the fourth and last
    # mutating verb of this milestone, and without this it would be the one that does not.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    result = _add(root, _artifact(tmp_path), trial_ref=trial_id)

    assert result.ok, result.to_json()
    assert order[:2] == ["lock", "load"]


def test_evidence_service_calls_the_lock_and_the_loader_through_module_attributes():
    # The ordering test above patches `lock.acquire_workspace_lock` and
    # `session_manifest._load_layout` on the module objects; a `from ... import` binding here
    # would silently defeat both patches and make that assertion vacuous. The same source-level
    # guard every sibling service's suite applies to its own module.
    source = Path(evidence_service.__file__).read_text(encoding="utf-8")

    assert "lock.acquire_workspace_lock(" in source
    assert "session_manifest._load_layout(" in source
    assert "import acquire_workspace_lock" not in source
    assert "import _load_layout" not in source


def test_a_locked_workspace_refuses_add_evidence(tmp_path):
    # `workspace-locked`, not a wait and not a crash: another process holding the lock is a fact
    # about the workspace, and every other mutating service in the package pins it.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    before = _snapshot(root)

    with lock.acquire_workspace_lock(root):
        result = _add(root, _artifact(tmp_path), trial_ref=trial_id)

    assert [issue.code for issue in result.issues] == ["workspace-locked"]
    _wrote_nothing(root, before)


def test_an_unaudited_prior_operation_refuses_add_evidence(tmp_path, monkeypatch):
    """The commit protocol's precondition, over this module's one writer.

    A manifest carrying a `last_operation` whose audit entry was never appended is the one state the
    recoverable protocol exists to survive, and no further operation may be committed until it is
    repaired. Produced by crashing a real intake between the manifest replace and the audit append
    -- the fixture the whole package uses for this -- rather than by hand-editing anything, so the
    state under test is one the protocol can actually reach.
    """
    root = _open_session(tmp_path)
    trial_id = _started(root)
    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)
    with pytest.raises(crash):
        _add(root, _artifact(tmp_path, "crashed.arxml"), trial_ref=trial_id)
    monkeypatch.undo()
    before = _snapshot(root)

    result = _add(root, _artifact(tmp_path, "after.arxml", b"after\n"), trial_ref=trial_id)

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    # The manifest and the audit trail, not the store: the precondition is checked inside
    # `commit_workspace_change`, which runs after the content-addressed objects are published, so
    # the refused write leaves orphans on disk that nothing names -- the protocol's own
    # orphan-rather-than-delete rule, not a partial commit. What must not move is what a reader
    # resolves through.
    assert _snapshot(root)[:2] == before[:2]
