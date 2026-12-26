"""`evidence_service` -- reading back what a session took in:
`load_intakes`, `get_evidence_view`, and the module's place in the package.

**Nothing is trusted because the last write produced it.** `load_intakes` re-hashes every object,
re-validates it against its schema, checks it is filed under the slot its own `intake_id` names, and
checks it belongs to this session -- on every read, exactly as the trial and declaration readers do.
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
    evidence_service,
    lock,
    participant_register,
    session_view_service,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.errors import WorkbenchError

# --------------------------------------------------------------------------
# `load_intakes` -- re-checked on every read
# --------------------------------------------------------------------------


def test_load_intakes_reports_every_tracked_intake_in_a_stable_order(tmp_path):
    root = _open_session(tmp_path)
    ids = [
        _add(root, _artifact(tmp_path, f"item-{index}.txt", b"payload-%d\n" % index)).data[
            "intake_id"
        ]
        for index in (1, 2, 3)
    ]

    first = evidence_service.load_intakes(_layout(root))
    second = evidence_service.load_intakes(_layout(root))

    assert [item["intake_id"] for item in first] == sorted(ids)
    assert first == second


def test_load_intakes_excludes_the_copied_bytes_tracked_beside_each_record(tmp_path):
    # The bytes live under the same category and the same object prefix, with the `_bytes` suffix as
    # the only thing telling the two slots apart -- so a reader over the prefix alone would hand
    # back an object that is not an intake record at all.
    root = _open_session(tmp_path)
    result = _add(root, _artifact(tmp_path))

    intakes = evidence_service.load_intakes(_layout(root))

    assert result.data["bytes_object"] in _layout(root).objects
    assert [item["intake_id"] for item in intakes] == [result.data["intake_id"]]


def test_load_intakes_is_empty_for_a_session_that_holds_nothing(tmp_path):
    root = _open_session(tmp_path)

    assert evidence_service.load_intakes(_layout(root)) == []


def _replace_intake_document(root: Path, object_name: str, document: dict) -> None:
    """Publish `document` into `object_name`'s slot content-addressed, and repoint the manifest.

    Content-addressed rather than written over the existing file, deliberately: an out-of-band edit
    in place is `content-hash-mismatch` and that is a *different* refusal. What these tests are
    about is a document that hashes to its own name perfectly well and is nonetheless not this
    session's intake.
    """
    path = storage.write_content_addressed_object(
        root / assessment_session.EVIDENCE_CATEGORY, object_name, document
    )
    manifest = _manifest(root)
    manifest["objects"][object_name] = str(Path(path).relative_to(root))
    _write_manifest(root, manifest)


def test_an_intake_that_is_not_schema_valid_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    result = _add(root, _artifact(tmp_path))
    document = _document(root, result.data["object"])
    del document["source"]
    _replace_intake_document(root, result.data["object"], document)

    with pytest.raises(WorkbenchError) as excinfo:
        evidence_service.load_intakes(_layout(root))

    assert excinfo.value.issue.code == "evidence-invalid"


def test_an_intake_filed_in_another_intakes_slot_is_refused_on_the_read(tmp_path):
    # A record moved into another intake's slot would answer every citation of an id it does not
    # carry -- the check `_read_declaration_document` makes for the same reason.
    root = _open_session(tmp_path)
    result = _add(root, _artifact(tmp_path))
    document = _document(root, result.data["object"])
    stranger = assessment_session._evidence_object_name(
        assessment_session.EVIDENCE_ID_PREFIX + "f" * 32
    )
    _replace_intake_document(root, stranger, document)

    with pytest.raises(WorkbenchError) as excinfo:
        evidence_service.load_intakes(_layout(root))

    assert excinfo.value.issue.code == "evidence-invalid"
    assert "another intake's slot" in excinfo.value.issue.message


def test_an_intake_whose_reference_names_a_sibling_is_refused_on_the_read(tmp_path):
    # "One id, not two", checked where it can be checked. JSON Schema cannot express
    # instance-to-instance equality -- `evidence-intake-record.schema.json`'s own description hands
    # this fact to the service -- so without this check a hand-edited record whose frozen reference
    # names a *sibling* intake reads perfectly cleanly, and M3C's `finding.source_refs` resolving
    # through the reference would name a different item from a citation resolving through
    # `intake_id`.
    root = _open_session(tmp_path)
    mine = _add(root, _artifact(tmp_path, "a.txt", b"a\n"))
    sibling = _add(root, _artifact(tmp_path, "b.txt", b"b\n"))
    document = _document(root, mine.data["object"])
    document["reference"]["id"] = sibling.data["intake_id"]
    _replace_intake_document(root, mine.data["object"], document)

    with pytest.raises(WorkbenchError) as excinfo:
        evidence_service.load_intakes(_layout(root))

    assert excinfo.value.issue.code == "evidence-invalid"
    assert sibling.data["intake_id"] in excinfo.value.issue.message


def test_another_sessions_intake_is_refused_on_the_read(tmp_path):
    # Content addressing cannot catch this by construction: another session's intake hashes to its
    # own name perfectly well, because it *is* a valid intake, of the wrong session.
    root = _open_session(tmp_path)
    result = _add(root, _artifact(tmp_path))
    document = _document(root, result.data["object"])
    document["session_id"] = "ses-" + "0" * 32
    _replace_intake_document(root, result.data["object"], document)

    with pytest.raises(WorkbenchError) as excinfo:
        evidence_service.load_intakes(_layout(root))

    assert excinfo.value.issue.code == "evidence-session-mismatch"


def test_an_intake_edited_in_place_is_content_hash_mismatch(tmp_path):
    root = _open_session(tmp_path)
    result = _add(root, _artifact(tmp_path))
    _layout(root).path_for(result.data["object"]).write_text("{}", encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        evidence_service.load_intakes(_layout(root))

    assert excinfo.value.issue.code == "content-hash-mismatch"


def test_stored_bytes_replaced_out_of_band_are_never_read_as_verified(tmp_path):
    # `read_file_object` never returns unverified bytes, so an object replaced in place is a
    # refusal on the read -- and the *derived* verdict over that item says integrity is unverified
    # rather than reporting the item as it was.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    result = _add(root, _artifact(tmp_path), trial_ref=trial_id)
    layout = _layout(root)
    layout.path_for(result.data["bytes_object"]).write_bytes(b"tampered\n")

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_file_object(layout.path_for(result.data["bytes_object"]))
    assert excinfo.value.issue.code == "content-hash-mismatch"

    intake = evidence_service.load_intakes(layout)[0]
    assert evidence_service._integrity_verified(layout, intake) is False
    verdict = admissibility.classify_admissibility(
        intake,
        trial=trial_records.load_trial(layout, trial_id),
        session_id=layout.session_id,
        integrity_verified=evidence_service._integrity_verified(layout, intake),
        collector_registered=True,
    )
    assert verdict.admissible is False
    assert admissibility.REASON_INTEGRITY_UNVERIFIED in verdict.reasons


def test_a_record_whose_recorded_digest_names_other_bytes_is_never_read_as_verified(tmp_path):
    """`_integrity_verified`'s **second** check, which nothing else in this suite reaches.

    The first check is `read_file_object` re-hashing the stored bytes against the digest in their own
    filename -- an object replaced out of band fails there. This is the other half: the object is
    intact and verifies perfectly, and the *record* has been edited to claim a different digest for
    it. Without the `bytes_digest(payload) == recorded` comparison an implementation that returned
    `True` after a successful read would pass every other test in this file, and a record could name
    bytes the session does not hold with nothing ever noticing.
    """
    root = _open_session(tmp_path)
    trial_id = _started(root)
    result = _add(root, _artifact(tmp_path), trial_ref=trial_id)
    document = _document(root, result.data["object"])
    document["reference"]["hash"] = storage.bytes_digest(b"other bytes entirely\n")
    # Republished content-addressed, so the record still hashes to its own name and is still
    # schema-valid: this is not `content-hash-mismatch` and not `evidence-invalid`. Everything the
    # reader checks is in order, the audit log included, and the digest still names bytes that are
    # not there.
    _workbench_fixtures.retrack_as_recorded(root, result.data["object"], document)
    layout = _layout(root)
    intake = evidence_service.load_intakes(layout)[0]

    # The stored bytes are untouched and verify against their own filename -- the first check passes.
    assert storage.read_file_object(layout.path_for(result.data["bytes_object"])) == ARTIFACT

    assert evidence_service._integrity_verified(layout, intake) is False
    verdict = _item(_view(root), result.data["intake_id"])["admissibility"]
    assert verdict["admissible"] is False
    assert admissibility.REASON_INTEGRITY_UNVERIFIED in verdict["reasons"]


def test_the_intake_summary_projects_every_recorded_fact_under_its_own_key(tmp_path):
    """The projection is one shape for one record -- `session validate`'s `evidence_admissible` and
    `evidence-show`'s items read the same keys -- so *which* fact each key carries has to be pinned.
    Only a handful were read out anywhere else, which left `kind` and `source` swappable and `hash`
    droppable with nothing failing."""
    root = _open_session(tmp_path)
    trial_id = _started(root)
    source = _artifact(tmp_path, "export.arxml", b"<AUTOSAR/>\n")
    superseded = _add(root, _artifact(tmp_path, "old.arxml", b"old\n")).data["intake_id"]
    added = _add(
        root,
        source,
        kind="log",
        source="operator",
        completeness="partial",
        trial_ref=trial_id,
        supersedes=superseded,
    )
    intake_id = added.data["intake_id"]
    document = _document(root, added.data["object"])

    item = _item(_view(root), intake_id)

    assert set(item) == {
        "intake_id",
        "kind",
        "source",
        "completeness",
        "locator",
        "hash",
        "collected_by",
        "collected_at",
        "object",
        "binding",
        "recorded_by",
        "recorded_at",
        "supersedes",
        "superseded_by",
        "admissibility",
    }
    assert item["intake_id"] == intake_id
    assert item["kind"] == "log"
    assert item["source"] == "operator"
    assert item["completeness"] == "partial"
    assert item["locator"] == document["reference"]["locator"]
    assert item["hash"] == storage.bytes_digest(b"<AUTOSAR/>\n")
    assert item["collected_by"] == OPERATOR
    assert item["collected_at"] == document["reference"]["collected_at"]
    assert item["object"] == document["object"]
    assert item["binding"] == document["binding"]
    assert item["recorded_by"] == document["recorded_by"]
    assert item["recorded_at"] == document["recorded_at"]
    assert item["supersedes"] == superseded
    assert item["superseded_by"] is None
    # And the superseded item's own projection carries the other half of the pair.
    assert _item(_view(root), superseded)["superseded_by"] == intake_id


def test_the_intake_audit_entry_names_the_record_it_is_about(tmp_path):
    """The audit trail is what an assessor reads to reconstruct what happened, and nothing else in
    this suite asserts what `evidence-added`'s detail actually says."""
    root = _open_session(tmp_path)
    trial_id = _started(root)
    superseded = _add(root, _artifact(tmp_path, "old.arxml", b"old\n")).data["intake_id"]

    result = _add(
        root,
        _artifact(tmp_path, "new.arxml", b"new\n"),
        kind="log",
        source="operator",
        completeness="complete",
        trial_ref=trial_id,
        supersedes=superseded,
        actor="someone-at-a-keyboard",
    )

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["actor"] == "someone-at-a-keyboard"
    detail = event["detail"]
    assert detail["intake_id"] == result.data["intake_id"]
    assert detail["kind"] == "log"
    assert detail["source"] == "operator"
    # Nine fields, named one by one -- the whole `evidence-added` detail, so a payload that named
    # the wrong record could not pass. `checkpoint_ref` joined them in M3A-2b, when the record it
    # binds to came to exist: a binding fact invisible in the trail would be an edit.
    assert set(detail) == {
        "intake_id",
        "kind",
        "source",
        "collected_by",
        "trial_ref",
        "checkpoint_ref",
        "supersedes",
        "hash",
        "content_hash",
    }
    assert detail["trial_ref"] == trial_id
    assert detail["hash"] == storage.bytes_digest(b"new\n")
    assert detail["collected_by"] == OPERATOR
    assert detail["supersedes"] == superseded
    assert detail["content_hash"] == result.data["content_hash"]
    assert detail["content_hash"] == storage.content_digest(_document(root, result.data["object"]))


def test_the_collection_and_recording_instants_come_from_one_clock_read(tmp_path):
    """Documented and asserted nowhere else: `reference.collected_at` and `recorded_at` are the same
    instant, because the workbench observes the artifact and records it in one act -- two clock reads
    would put a recorded time before a collection time it is the recording *of*."""
    root = _open_session(tmp_path)

    result = _add(root, _artifact(tmp_path))

    document = _document(root, result.data["object"])
    assert document["reference"]["collected_at"] == document["recorded_at"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", document["recorded_at"]), (
        document["recorded_at"]
    )


# --------------------------------------------------------------------------
# The module's place in the package
# --------------------------------------------------------------------------


def test_the_service_never_raises_and_the_module_imports_no_service_above_it(tmp_path):
    # The import direction Task 1 exists to establish: `evidence_service` reads what it needs from
    # the reader modules below it and resolves a trial through `trial_records`, so
    # `session_diagnostics` and the others made out of `session_service` stay free to import *this*
    # module for `session show`. A cycle would make one of them unimportable.
    imported = _workbench_fixtures.imported_names(Path(evidence_service.__file__))

    assert imported.isdisjoint(_workbench_fixtures.SESSION_SERVICE_FAMILY), sorted(imported)

    # And the "does not raise" half of the service contract, over the one input that is neither a
    # session nor a path anything could be read from.
    result = evidence_service.add_evidence(
        tmp_path / "missing",
        kind="note",
        file=tmp_path / "nothing",
        source="operator",
        collected_by=OPERATOR,
        actor=ACTOR,
    )
    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]


@pytest.mark.parametrize(
    "module", [trial_service, trial_records], ids=["trial_service", "trial_records"]
)
def test_trial_service_still_imports_no_evidence_service(module):
    # The other half of the same rule, asserted from this side too: `trial_service` answers
    # `evidence-unknown` from the manifest through `assessment_session._evidence_object_name`, and
    # must never reach for a sibling service to ask a question about a name. `trial_records` is
    # below both, and `evidence_service` imports it.
    imported = _workbench_fixtures.imported_names(Path(module.__file__))

    assert "evidence_service" not in imported, sorted(imported)


def test_a_recorded_intake_is_what_a_trial_resolves_an_evidence_citation_through(tmp_path):
    # `trial_service._check_evidence_refs` asks the manifest whether this session tracks the slot an
    # `--evidence` id names, and `add_evidence` writes under exactly that name. Two services, one
    # naming rule, declared on the module they both depend on.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake_id = _add(root, _artifact(tmp_path)).data["intake_id"]

    assert assessment_session._evidence_object_name(intake_id) in _layout(root).objects

    refused = trial_service.record_action(
        root,
        trial_id=trial_id,
        action="cite something that does not exist",
        response="-",
        performed_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(assessment_session.EVIDENCE_ID_PREFIX + "1" * 32,),
    )
    assert [issue.code for issue in refused.issues] == ["evidence-unknown"]

    accepted = trial_service.record_action(
        root,
        trial_id=trial_id,
        action="cite the item just taken in",
        response="-",
        performed_by=OPERATOR,
        actor=ACTOR,
        evidence_refs=(intake_id,),
    )
    assert accepted.ok, accepted.to_json()


def test_one_commit_and_one_audit_entry_per_intake(tmp_path):
    root = _open_session(tmp_path)
    audit_before = len(_workbench_fixtures.read_audit_log_lines(root))

    results = [
        _add(root, _artifact(tmp_path, f"item-{index}.txt", b"payload-%d\n" % index))
        for index in (1, 2, 3)
    ]

    assert all(result.ok for result in results), [r.to_json() for r in results]
    entries = _workbench_fixtures.read_audit_log_lines(root)
    assert len(entries) - audit_before == 3
    assert results[-1].data["session"]["last_operation"]["operation_type"] == (
        assessment_session.EVIDENCE_ADDED_OPERATION_TYPE
    )
    # A new slot per item, never a rewritten one: an intake is written once and corrected by a
    # superseding record, so three items are three tracked documents and three tracked byte objects.
    objects = _layout(root).objects
    for result in results:
        assert result.data["object"] in objects
        assert result.data["bytes_object"] in objects


# --------------------------------------------------------------------------
# `get_evidence_view` (Task 11): derived on every read, and conflicts named
# --------------------------------------------------------------------------

#: Two digests of *the same* SUT artifact in two states. Two items binding these are statements
#: about two different artifacts, and no rule in the roadmap picks between them -- which is the
#: whole of what an unresolved conflict is.
DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
DIGEST_C = "sha256:" + "c" * 64


def _view(root: Path, **kwargs):
    return evidence_service.get_evidence_view(root, **kwargs)


def _item(result, intake_id: str) -> dict:
    (found,) = [item for item in result.data["evidence"] if item["intake_id"] == intake_id]
    return found


def test_the_view_reports_every_intake_with_a_verdict_no_document_carries(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    bound = _add(root, _artifact(tmp_path, "bound.arxml"), trial_ref=trial_id)
    loose = _add(root, _artifact(tmp_path, "gate.txt", b"gate evidence\n"))

    result = _view(root)

    assert result.ok, result.to_json()
    assert list(result.data) == ["session", "evidence", "conflicts"]
    assert {item["intake_id"] for item in result.data["evidence"]} == {
        bound.data["intake_id"],
        loose.data["intake_id"],
    }
    for item in result.data["evidence"]:
        assert set(item["admissibility"]) == {"admissible", "authority", "reasons"}
        assert item["superseded_by"] is None
        # And the verdict is nowhere in the record it was derived from.
        document = _document(root, assessment_session._evidence_object_name(item["intake_id"]))
        assert not [key for key in _every_key(document) if "admissib" in key or "authority" in key]
    assert _item(result, bound.data["intake_id"])["admissibility"]["authority"] == (
        admissibility.AUTHORITY_DEMONSTRATED
    )
    # The trial-less item is *unbound to any trial*, which the reasons say rather than treat as an
    # error: gate evidence is session-level, and so is an artifact handed over outside any trial.
    trial_less = _item(result, loose.data["intake_id"])["admissibility"]
    assert admissibility.REASON_UNBOUND_TO_TRIAL in trial_less["reasons"]
    assert trial_less["admissible"] is True


def test_the_verdict_tracks_the_trial_as_it_stands_with_no_rewrite_of_the_intake(tmp_path):
    # The whole of "derived on every read": nothing rewrites the intake, and the verdict still
    # changes when a fact it rests on does.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake_id = _add(root, _artifact(tmp_path), trial_ref=trial_id).data["intake_id"]
    object_name = assessment_session._evidence_object_name(intake_id)
    recorded = _layout(root).path_for(object_name).read_bytes()

    assert _item(_view(root), intake_id)["admissibility"]["authority"] == (
        admissibility.AUTHORITY_DEMONSTRATED
    )

    # Closing the trial is not a fact the per-item rules turn on -- the record's binding is to the
    # trial's identity and baseline, neither of which closing changes -- so the verdict is
    # re-derived from the *closed* record and comes out the same. Asserted rather than assumed: a verdict that
    # moved here would mean the rules were reading a lifecycle they have no business in.
    assert trial_service.close_trial(
        root,
        trial_id=trial_id,
        final_state="project closed, workspace clean",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    ).ok
    assert _item(_view(root), intake_id)["admissibility"]["authority"] == (
        admissibility.AUTHORITY_DEMONSTRATED
    )

    # And when the trial itself stops resolving, the next read says so -- with the intake document
    # byte-identical to what intake wrote.
    manifest = _manifest(root)
    del manifest["objects"][assessment_session._trial_object_name(trial_id)]
    _write_manifest(root, manifest)

    verdict = _item(_view(root), intake_id)["admissibility"]
    assert verdict["authority"] == admissibility.AUTHORITY_DOCUMENTED
    assert admissibility.REASON_TRIAL_UNRESOLVED in verdict["reasons"]
    assert _layout(root).path_for(object_name).read_bytes() == recorded


def test_a_mutated_stored_object_is_never_read_as_an_unchanged_admissible_verdict(tmp_path):
    # The store never returns unverified bytes, so this is the property worth asserting: the same
    # unrewritten record reads as inadmissible once the bytes it names stop being the bytes on disk.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    added = _add(root, _artifact(tmp_path), trial_ref=trial_id)
    intake_id = added.data["intake_id"]
    document_object = assessment_session._evidence_object_name(intake_id)
    recorded = _layout(root).path_for(document_object).read_bytes()

    assert _item(_view(root), intake_id)["admissibility"]["admissible"] is True

    _layout(root).path_for(added.data["bytes_object"]).write_bytes(b"tampered\n")

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_file_object(_layout(root).path_for(added.data["bytes_object"]))
    assert excinfo.value.issue.code == "content-hash-mismatch"

    verdict = _item(_view(root), intake_id)["admissibility"]
    assert verdict["admissible"] is False
    assert admissibility.REASON_INTEGRITY_UNVERIFIED in verdict["reasons"]
    assert _layout(root).path_for(document_object).read_bytes() == recorded


def test_two_equally_authoritative_items_that_disagree_are_one_named_conflict(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    first = _add(
        root,
        _artifact(tmp_path, "check-1.txt", b"validator says v1 is correct\n"),
        trial_ref=trial_id,
        kind="report",
        artifact_digest=DIGEST_A,
    ).data["intake_id"]
    second = _add(
        root,
        _artifact(tmp_path, "check-2.txt", b"validator says v2 is correct\n"),
        trial_ref=trial_id,
        kind="report",
        artifact_digest=DIGEST_B,
    ).data["intake_id"]

    result = _view(root)

    assert result.ok, result.to_json()
    # In the view's own stable order, which is tracked-object order and not the order the items
    # happened to be recorded in: two reads of an unchanged session must produce the same output.
    pair = sorted([first, second], key=assessment_session._evidence_object_name)
    # One entry per `(trial_ref, claim_type)` the rules decline to choose in, and there are two:
    # an independently produced report that names which artifact state it checked governs
    # `artifact-correctness`, and an independently obtained item governs `state` -- so the same
    # disagreement is open under both. `operation-executed` has no candidate at all, because
    # neither item is a completeness-qualified log.
    assert result.data["conflicts"] == [
        {
            "trial_ref": trial_id,
            "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
            "unresolved": [pair],
        },
        {
            "trial_ref": trial_id,
            "claim_type": admissibility.CLAIM_STATE,
            "unresolved": [pair],
        },
    ]
    # Neither item is demoted for the disagreement: an unresolved conflict is recorded, never
    # settled by assertion, and both remain admissible items an assessor has to reconcile.
    for intake_id in (first, second):
        assert _item(result, intake_id)["admissibility"]["admissible"] is True


def test_two_trial_less_items_that_disagree_are_a_conflict_under_a_null_trial_ref(tmp_path):
    """The read path an assessor actually uses reaches the trial-less group, not just `precedence`.

    `binding.trial_ref` is optional -- session-level gate evidence belongs to no trial -- so
    `get_evidence_view` groups such items under a `trial_ref` of `None`. If a trial-less item were
    excluded from every claim, that group would be empty by construction and no conflict in it could
    ever surface here. This drives the whole read path to prove it is not.
    """
    root = _open_session(tmp_path)
    first = _add(
        root,
        _artifact(tmp_path, "gate-check-1.txt", b"validator says v1 is correct\n"),
        kind="report",
        artifact_digest=DIGEST_A,
    ).data["intake_id"]
    second = _add(
        root,
        _artifact(tmp_path, "gate-check-2.txt", b"validator says v2 is correct\n"),
        kind="report",
        artifact_digest=DIGEST_B,
    ).data["intake_id"]

    result = _view(root)

    assert result.ok, result.to_json()
    pair = sorted([first, second], key=assessment_session._evidence_object_name)
    assert result.data["conflicts"] == [
        {
            "trial_ref": None,
            "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
            "unresolved": [pair],
        },
        {
            "trial_ref": None,
            "claim_type": admissibility.CLAIM_STATE,
            "unresolved": [pair],
        },
    ]
    # Trial-less caps authority at `Documented` -- `Demonstrated` needs the trial and its baseline --
    # but that is a rank, not an exclusion, and both items stay admissible and in the running.
    for intake_id in (first, second):
        assert _item(result, intake_id)["admissibility"]["admissible"] is True


def test_four_items_over_three_artifact_states_name_every_disagreeing_pair(tmp_path):
    """Every pair that disagrees is reported, through the read path an assessor actually runs.

    Three independently obtained reports of three different artifact states are *three* open
    disagreements, not one -- which two items disagree is the fact an assessor reconciles, so a
    report naming only the first pair it found would leave two conflicts invisible. Every other
    conflict case here has exactly two items in the group, and at two items a complete scan and one
    that stops at the first pair are the same answer. The fourth item records no digest at all: it
    is silence rather than a third opinion, so it is in no pair, and it is what keeps this a test of
    *which* pairs come back rather than of how many items are in the group.
    """
    root = _open_session(tmp_path)
    trial_id = _started(root)
    recorded = {}
    for name, digest in (
        ("check-1.txt", DIGEST_A),
        ("check-2.txt", DIGEST_B),
        ("check-3.txt", DIGEST_C),
    ):
        recorded[name] = _add(
            root,
            _artifact(tmp_path, name, b"validator report for " + name.encode("ascii") + b"\n"),
            trial_ref=trial_id,
            kind="report",
            artifact_digest=digest,
        ).data["intake_id"]
    silent = _add(
        root,
        _artifact(tmp_path, "check-4.txt", b"a report that names no artifact state\n"),
        trial_ref=trial_id,
        kind="report",
    ).data["intake_id"]

    result = _view(root)

    assert result.ok, result.to_json()
    first, second, third = sorted(recorded.values(), key=assessment_session._evidence_object_name)
    pairs = [[first, second], [first, third], [second, third]]
    # One entry per `(trial_ref, claim_type)`, each carrying all three pairs -- the same
    # disagreement is open under `artifact-correctness` and under `state`, as it is for two items.
    assert result.data["conflicts"] == [
        {
            "trial_ref": trial_id,
            "claim_type": admissibility.CLAIM_ARTIFACT_CORRECTNESS,
            "unresolved": pairs,
        },
        {
            "trial_ref": trial_id,
            "claim_type": admissibility.CLAIM_STATE,
            "unresolved": pairs,
        },
    ]
    # The digest-less item is a candidate in the same group and is named in no pair.
    assert silent not in [intake_id for pair in pairs for intake_id in pair]
    # And none of the four is demoted for the disagreement.
    for intake_id in list(recorded.values()) + [silent]:
        assert _item(result, intake_id)["admissibility"]["admissible"] is True


def test_a_session_whose_items_agree_reports_no_conflict(tmp_path):
    # The non-vacuous half is the test above, which seeds one; this is the other half.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    for name in ("check-1.txt", "check-2.txt"):
        assert _add(
            root,
            _artifact(tmp_path, name, name.encode("utf-8")),
            trial_ref=trial_id,
            kind="report",
            artifact_digest=DIGEST_A,
        ).ok

    result = _view(root)

    assert result.ok, result.to_json()
    assert result.data["conflicts"] == []


def test_a_superseded_item_is_flagged_and_takes_no_part_in_a_conflict(tmp_path):
    root = _open_session(tmp_path)
    trial_id = _started(root)
    superseded = _add(
        root,
        _artifact(tmp_path, "check-1.txt", b"validator says v1 is correct\n"),
        trial_ref=trial_id,
        kind="report",
        artifact_digest=DIGEST_A,
    ).data["intake_id"]
    correction = _add(
        root,
        _artifact(tmp_path, "check-2.txt", b"validator says v2 is correct\n"),
        trial_ref=trial_id,
        kind="report",
        artifact_digest=DIGEST_B,
        supersedes=superseded,
    ).data["intake_id"]

    result = _view(root)

    assert result.ok, result.to_json()
    assert result.data["conflicts"] == []
    assert _item(result, superseded)["superseded_by"] == correction
    assert _item(result, correction)["superseded_by"] is None
    assert _item(result, correction)["supersedes"] == superseded
    # Nothing is deleted -- an earlier audit entry names it -- so the superseded item is still
    # reported, as superseded.
    assert len(result.data["evidence"]) == 2


def test_two_corrections_of_one_item_resolve_to_the_first_in_tracked_object_order(tmp_path):
    """`superseded_by` is a single id, so two records correcting the same item need a tie-break --
    and the one this reader documents is **first in tracked-object order**, not last written.

    Two corrections of one intake is not a state an assessor sets out to produce -- correcting a
    correction supersedes the correction -- but nothing refuses it: `_check_supersedes` asks only
    whether the named slot is tracked, so this is an ordinary accepted command sequence. What
    matters is that the answer is *stable*: the ids are minted at random, so a rule of "the last one
    seen wins" would still return one id, and two reads of the unchanged session would still agree
    -- but the item reported as the correction would depend on which record happened to be written
    second rather than on anything the session records. Asserted against the order
    `_evidence_object_name` imposes, which is the order `load_intakes` traverses in.
    """
    root = _open_session(tmp_path)
    original = _add(root, _artifact(tmp_path, "original.txt", b"original\n")).data["intake_id"]
    written_first = _add(
        root, _artifact(tmp_path, "fix-1.txt", b"fix one\n"), supersedes=original
    ).data["intake_id"]
    written_second = _add(
        root, _artifact(tmp_path, "fix-2.txt", b"fix two\n"), supersedes=original
    ).data["intake_id"]

    result = _view(root)

    assert result.ok, result.to_json()
    corrections = sorted(
        [written_first, written_second], key=assessment_session._evidence_object_name
    )
    # The first of the two in tracked-object order, whichever of them was written first: the ids are
    # random, so this is the assertion that separates the documented rule from "the last write wins"
    # -- the two answers are different ids in every run, never the same one by luck.
    assert _item(result, original)["superseded_by"] == corrections[0]
    assert corrections[0] != corrections[1]
    # Neither correction is itself superseded: each names the original, not the other.
    for correction in corrections:
        assert _item(result, correction)["superseded_by"] is None
        assert _item(result, correction)["supersedes"] == original
    # Nothing is deleted, so all three records are still reported.
    assert len(result.data["evidence"]) == 3


def test_a_correction_recorded_against_no_trial_still_supersedes_a_bound_item(tmp_path):
    # The reason `superseded_by` is derived over the whole session rather than over the group being
    # reported: the two records need not share a binding, and an item shown as current because its
    # correction was in another group would be the one reading that must never happen.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    superseded = _add(root, _artifact(tmp_path, "one.txt", b"one\n"), trial_ref=trial_id).data[
        "intake_id"
    ]
    correction = _add(root, _artifact(tmp_path, "two.txt", b"two\n"), supersedes=superseded).data[
        "intake_id"
    ]

    result = _view(root, trial_ref=trial_id)

    assert [item["intake_id"] for item in result.data["evidence"]] == [superseded]
    assert _item(result, superseded)["superseded_by"] == correction


def test_the_trial_filter_narrows_the_items_to_one_trials(tmp_path):
    root = _open_session(tmp_path)
    first_trial = _started(root)
    second_trial = _started(root)
    first = _add(root, _artifact(tmp_path, "a.txt", b"a\n"), trial_ref=first_trial).data[
        "intake_id"
    ]
    second = _add(root, _artifact(tmp_path, "b.txt", b"b\n"), trial_ref=second_trial).data[
        "intake_id"
    ]
    loose = _add(root, _artifact(tmp_path, "c.txt", b"c\n")).data["intake_id"]

    assert [item["intake_id"] for item in _view(root, trial_ref=first_trial).data["evidence"]] == [
        first
    ]
    assert [item["intake_id"] for item in _view(root, trial_ref=second_trial).data["evidence"]] == [
        second
    ]
    # Unfiltered: every trial's items and the trial-less ones, in one stable order.
    unfiltered = _view(root)
    assert {item["intake_id"] for item in unfiltered.data["evidence"]} == {
        first,
        second,
        loose,
    }
    assert [item["intake_id"] for item in unfiltered.data["evidence"]] == [
        item["intake_id"] for item in _view(root).data["evidence"]
    ]


def test_a_trial_filter_naming_no_trial_is_refused_rather_than_shown_as_empty(tmp_path):
    # An assessor who mistyped an id and was handed an empty list would read it as "this trial has
    # no evidence", which is a different statement about a different session.
    root = _open_session(tmp_path)
    _started(root)
    before = _snapshot(root)

    result = _view(root, trial_ref=assessment_session.TRIAL_ID_PREFIX + "0" * 32)

    assert [issue.code for issue in result.issues] == ["trial-unknown"]
    _wrote_nothing(root, before)


@pytest.mark.parametrize("damage", ["deleted", "edited"])
def test_a_trial_that_cannot_be_read_is_an_issue_beside_the_evidence(tmp_path, damage):
    # One broken trial must not make the whole session unreadable, and the item bound to it is
    # reported with what can still be said about it. Both damages, because they are different
    # conditions with different codes: the manifest still names the slot in each case, so neither is
    # `missing-tracked-object` -- that code is `session validate`'s walk over the tracked names.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intake_id = _add(root, _artifact(tmp_path), trial_ref=trial_id).data["intake_id"]
    path = _layout(root).path_for(assessment_session._trial_object_name(trial_id))
    if damage == "deleted":
        path.unlink()
        expected = "object-unreadable"
    else:
        path.write_text("{}", encoding="utf-8")
        expected = "content-hash-mismatch"

    result = _view(root)

    assert [issue.code for issue in result.issues] == [expected]
    verdict = _item(result, intake_id)["admissibility"]
    assert admissibility.REASON_TRIAL_UNRESOLVED in verdict["reasons"]
    assert verdict["authority"] == admissibility.AUTHORITY_DOCUMENTED


def test_an_unreadable_intake_is_one_issue_beside_the_intakes_that_survived(tmp_path):
    root = _open_session(tmp_path)
    broken = _add(root, _artifact(tmp_path, "a.txt", b"a\n"))
    intact = _add(root, _artifact(tmp_path, "b.txt", b"b\n"))
    document = _document(root, broken.data["object"])
    document["session_id"] = "ses-" + "0" * 32
    _replace_intake_document(root, broken.data["object"], document)

    result = _view(root)

    assert [issue.code for issue in result.issues] == ["evidence-session-mismatch"]
    assert [item["intake_id"] for item in result.data["evidence"]] == [intact.data["intake_id"]]


def _damage_register(root: Path) -> None:
    """Leave the frozen register tracked, present and hashing to its own name -- and unreadable.

    Content-addressed rather than edited in place, for `_replace_intake_document`'s reason: an edit
    in place is `content-hash-mismatch`, which `session validate`'s walk over the tracked names
    already reports. What these tests are about is damage only a *load* of the register can see.
    """
    layout = _layout(root)
    register = participant_register.load_participant_register(layout)
    register["participants"] = "not a list of participants"
    path = storage.write_content_addressed_object(
        root / assessment_session.PARTICIPANTS_CATEGORY,
        assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        register,
    )
    manifest = _manifest(root)
    manifest["objects"][assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME] = str(
        Path(path).relative_to(root)
    )
    _write_manifest(root, manifest)


def test_a_register_that_cannot_be_read_is_reported_beside_the_items_it_demoted(tmp_path):
    # The failure is the session's, not the collector's. Every item is demoted to
    # `collector-unregistered` when the register cannot be read, and a view that reported only that
    # would restate one session-level refusal as a false per-item fact about each collector -- in
    # the two verbs an assessor runs *because* something is wrong.
    root = _open_session(tmp_path)
    intake_id = _add(root, _artifact(tmp_path)).data["intake_id"]
    _damage_register(root)

    view = _view(root)
    validated = session_view_service.validate_session(root)

    assert [issue.code for issue in view.issues] == ["participant-register-invalid"]
    assert "participant-register-invalid" in [issue.code for issue in validated.issues]
    verdict = _item(view, intake_id)["admissibility"]
    assert admissibility.REASON_COLLECTOR_UNREGISTERED in verdict["reasons"]


def test_a_damaged_register_is_one_issue_per_session_and_not_one_per_item(tmp_path):
    # One document, one refusal. The register is a *session* object, so three demoted items are
    # still one thing that went wrong -- and `session show`, which reads the register itself to
    # report `participants`, must not report the same refusal twice either.
    root = _open_session(tmp_path)
    for name in ("a.txt", "b.txt", "c.txt"):
        _add(root, _artifact(tmp_path, name, name.encode("utf-8")))
    _damage_register(root)

    view = _view(root)
    shown = session_view_service.get_session_view(root)

    assert [issue.code for issue in view.issues] == ["participant-register-invalid"]
    assert [issue.code for issue in shown.issues] == ["participant-register-invalid"]
    assert shown.data["participants"] is None


def test_a_session_holding_no_evidence_does_not_read_the_register_to_classify_nothing(tmp_path):
    # The register is read here for exactly one purpose -- `collector_registered` -- so a session
    # with nothing to classify has nothing this reader could have got wrong, and `evidence-show`
    # answering about a register it had no use for would be a second, worse spelling of
    # `session show`'s own report.
    root = _open_session(tmp_path)
    _damage_register(root)

    result = _view(root)

    assert result.ok, result.to_json()
    assert list(result.issues) == []
    assert result.data["evidence"] == []


def test_the_evidence_view_takes_no_lock_and_writes_nothing(tmp_path, monkeypatch):
    # The view takes no lock and writes nothing: a read has to be runnable against a session
    # another operation is currently writing.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    _add(root, _artifact(tmp_path), trial_ref=trial_id)
    before = _snapshot(root)

    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    with lock.acquire_workspace_lock(root):
        result = _view(root)

    assert result.ok, result.to_json()
    assert len(result.data["evidence"]) == 1
    _wrote_nothing(root, before)
    # The acquisition itself, not the lock *file*: `lock.py` removes the file on release, so
    # `not workspace_lock_path(root).exists()` after the block is satisfied by every verb in the
    # package and would not catch a read that started locking. The one entry recorded is this
    # test's own `with`.
    assert taken == [str(root)]


def test_a_session_that_holds_no_evidence_views_as_an_empty_set(tmp_path):
    root = _open_session(tmp_path)

    result = _view(root)

    assert result.ok, result.to_json()
    assert result.data["evidence"] == []
    assert result.data["conflicts"] == []


def test_a_root_that_is_not_a_session_is_refused_by_the_view(tmp_path):
    result = _view(tmp_path / "missing")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_the_view_and_the_summaries_report_the_same_items(tmp_path):
    # `session show` and `session validate` read through `evidence_summaries` in Task 14, and
    # `evidence-show` reads through the same projection: one shape for one record, rather than two
    # to keep in agreement.
    root = _open_session(tmp_path)
    trial_id = _started(root)
    intact = _add(root, _artifact(tmp_path, "a.txt", b"a\n"), trial_ref=trial_id)
    # One damaged record beside the intact one, so both call sites have a failure to report and the
    # `failures == []` half is an observation rather than a property of a healthy session.
    broken = _add(root, _artifact(tmp_path, "b.txt", b"b\n"))
    document = _document(root, broken.data["object"])
    document["session_id"] = "ses-" + "0" * 32
    _replace_intake_document(root, broken.data["object"], document)
    layout = _layout(root)
    trials, _ = trial_records.load_trials_with_failures(layout)

    summaries, failures = evidence_service.evidence_summaries(layout, trials=trials)
    view = _view(root)

    assert [failure.issue.code for failure in failures] == ["evidence-session-mismatch"]
    assert [issue.code for issue in view.issues] == ["evidence-session-mismatch"]
    # Non-vacuity first: an equality between two empty lists would hold for any projection.
    assert [item["intake_id"] for item in summaries] == [intact.data["intake_id"]]
    assert summaries == view.data["evidence"]
