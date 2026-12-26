"""The four record kinds a session's checkpoints are kept in: how each is read, and the schema each
must satisfy before it is written.

The kinds are the manifest-backed input checkpoint, the procedural checkpoint, the evidence
resolution and the gate execution record. This module answers three questions about them:

- **Is this the record the session filed?** One `_read_*_document` per kind. It re-hashes the
  object, re-validates it against its schema, and checks that the record is filed under the slot its
  own id names, that it belongs to the session that tracks it, and that it is the version the last
  operation to write it states.
- **Which records does the session hold?** The `load_*` readers are all-or-nothing, for a caller
  that *resolves* something from the set; the `*_with_failures` readers return what could be read
  and one refusal per record that could not, for a read view. :func:`current_input_checkpoint` picks
  the one inventory nothing supersedes, and :func:`_supersedes_chain` walks one outcome under
  correction.
- **May this document be written?** :func:`_schema_refusal` is the boundary each recording verb asks
  before it commits, and :func:`_subject_digest_refusal` checks the shape of the one caller argument
  that later rules compare as a fact.

**Nothing is trusted because the last write produced it.** The `_read_*_document` readers are the
only way a record is read, and they make their checks on *every* read, for
`trial_records._read_trial_document`'s stated reason: a record that reached disk by any route other
than this workbench must be diagnosed rather than read. For the input checkpoint that includes
`status` against :data:`assessment_session.INPUT_CHECKPOINT_STATUS_VALUES` -- the closed membership
the schema deliberately cannot express, since no `schemas/*.json` document in this repo may declare
an `enum`.

What a recorded outcome may *say* is in `checkpoint_rules`, and the verbs are in the services above
both. This module imports no service, neither `trial_service` nor `evidence_service`.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

from tools.assessment import schema
from tools.assessment.workbench import assessment_session, session_manifest, storage
from tools.assessment.workbench.errors import Issue, WorkbenchError, validate_tree


def _read_input_checkpoint_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked input-checkpoint document, read content-addressed **and re-validated**.

    Read and checked exactly as `trial_records._read_trial_document` is, and for the reason it
    states: content addressing proves only that the bytes match the name they are filed under, so
    nothing here is trusted because the last write produced it.

    Six checks, in order:

    1. `storage.read_content_addressed_object` re-hashes the file against its own name, so an
       out-of-band edit is `content-hash-mismatch` rather than a checkpoint quietly read as edited;
    2. the schema (`input-checkpoint-invalid`), so a document that is not an input-checkpoint record
       is refused before anything indexes `facts` or `status`;
    3. that `status` is a member of
       :data:`assessment_session.INPUT_CHECKPOINT_STATUS_VALUES` (`input-checkpoint-invalid`). The
       schema carries `status` as a plain string -- no `schemas/*.json` document here may declare an
       `enum` -- so the closed membership is enforced on **every read** rather than only on the write
       that produced the object;
    4. that the document is filed under the slot its own `input_checkpoint_id` names
       (`input-checkpoint-invalid`), for the reason the declaration reader makes the same check: a
       record moved into another checkpoint's slot would supersede a checkpoint it is not;
    5. that it belongs to this session (`input-checkpoint-session-mismatch`), which content
       addressing cannot check by construction -- another session's checkpoint hashes to its own name
       perfectly well, because it *is* a valid checkpoint, of the wrong session;
    6. that it is the version the last operation to write it states (`input-checkpoint-invalid`):
       `session_manifest._check_recorded`.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.INPUT_CHECKPOINT_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="input-checkpoint-invalid",
            message=(
                f"the input-checkpoint record {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    if document["status"] not in assessment_session.INPUT_CHECKPOINT_STATUS_VALUES:
        raise WorkbenchError(
            code="input-checkpoint-invalid",
            message=(
                f"the input-checkpoint record {path} carries the status "
                f"{document['status']!r}, which is not one of "
                f"{sorted(assessment_session.INPUT_CHECKPOINT_STATUS_VALUES)!r}. The schema carries "
                "`status` as a plain string because no schema in this repository may declare an "
                "`enum`, so the closed membership is checked here -- on every read, not only on the "
                "write that produced the object"
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._input_checkpoint_object_name(document["input_checkpoint_id"])
    if expected != name:
        raise WorkbenchError(
            code="input-checkpoint-invalid",
            message=(
                f"the input-checkpoint record {path} is tracked as {name!r}, but the checkpoint "
                f"{document['input_checkpoint_id']!r} is recorded under {expected!r}: a record "
                "filed in another checkpoint's slot would supersede a checkpoint it is not"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="input-checkpoint-session-mismatch",
            message=(
                f"the input-checkpoint record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a checkpoint that "
                "hashes to its own name is still another session's record, and this session would "
                "report an inventory nobody answered in it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="input-checkpoint-invalid")
    return document


def _records_with_failures(
    layout: session_manifest.SessionLayout, *, recognizes, read, code: str
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every record of one kind that could be read, and one refusal per record that could not, or
    (`code`) that the session recorded and no longer tracks.

    The one traversal underneath **both** spellings of every reader in this module -- the
    all-or-nothing `load_*` a resolver takes, and the `load_*_with_failures` a read view takes --
    for `evidence_service._intakes_with_failures`' stated reason: two readers over one category
    could drift about which objects belong to it, and the recognizer is exactly the thing that must
    not be written down twice.

    `recognizes` is the kind's object-name predicate and `read` its content-addressed reader, so
    every check that reader makes is made here too: nothing is trusted because it was read in bulk.
    Records and failures both come back in tracked-object name order -- arbitrary but *stable*, so
    two reads of an unchanged session report the same sequence.
    """
    records: list[dict] = []
    failures: list[WorkbenchError] = []
    for name in sorted(layout.objects):
        if not recognizes(name):
            continue
        try:
            records.append(read(layout, name))
        except WorkbenchError as exc:
            failures.append(exc)
    failures.extend(session_manifest._lost_records(layout, recognizes, code=code))
    return records, failures


def load_input_checkpoints(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every input-checkpoint record this session tracks, in tracked-object order.

    Each read through :func:`_read_input_checkpoint_document`, so the set is re-validated and
    session-checked exactly as one record is: a reader over many documents that trusted them because
    it read them in bulk would be a second, weaker rule for the same content.

    Ordered by tracked-object name -- an arbitrary but *stable* order, so two reads of an unchanged
    session report the same sequence. A caller wanting chronology sorts by `recorded_at`; this reader
    imposes none.

    All-or-nothing: it raises on the first document it cannot read, because its callers are
    *resolvers* -- :func:`current_input_checkpoint` answers "which inventory is this session's", and
    a set silently missing the one record that supersedes the others would answer it wrongly rather
    than not at all.
    """
    records, failures = _records_with_failures(
        layout,
        recognizes=assessment_session._is_input_checkpoint_object_name,
        read=_read_input_checkpoint_document,
        code="input-checkpoint-invalid",
    )
    if failures:
        raise failures[0]
    return records


def current_input_checkpoint(
    layout: session_manifest.SessionLayout,
) -> Optional[dict]:
    """This session's **current** input checkpoint, or `None` when it has none.

    Current means *the one tracked `icp-` record no other record supersedes*. That definition is what
    lets `input-fact` and `input-checkpoint-close` take no id: a session has one input checkpoint --
    it is about the manifest rather than about any trial -- and a re-run is a new record carrying
    `supersedes`, which becomes current the moment it is committed. A superseded record is never
    written again.

    Raises `input-checkpoint-invalid` when more than one record is current. No supported command
    sequence produces that state -- :func:`input_checkpoint_service.start_input_checkpoint` refuses
    a second checkpoint without `--supersedes` and refuses to supersede anything but the current one
    -- so it means the session was edited out of band, and guessing between two inventories would
    answer a question this session no longer has one answer to.
    """
    records = load_input_checkpoints(layout)
    superseded = {
        record["supersedes"] for record in records if record.get("supersedes") is not None
    }
    current = [record for record in records if record["input_checkpoint_id"] not in superseded]
    if not current:
        return None
    if len(current) > 1:
        raise WorkbenchError(
            code="input-checkpoint-invalid",
            message=(
                "this session tracks more than one current input checkpoint "
                f"({sorted(record['input_checkpoint_id'] for record in current)!r}): a session has "
                "one input checkpoint, and a re-run supersedes the record it replaces. Two records "
                "nothing supersedes is a state no command sequence produces, so this session's "
                "manifest was changed outside the workbench"
            ),
            location="objects",
        )
    return current[0]


def current_input_checkpoint_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[Optional[dict], list[WorkbenchError]]:
    """This session's current input checkpoint, and one refusal per reason there is no answer.

    The `*_with_failures` reader this record kind was missing, beside
    :func:`load_checkpoints_with_failures` and `trial_records.load_trials_with_failures`, and added
    for their reason: a read **view** promises an assessor the parts of a damaged session that
    survived, so a raise here would take the whole view down over one unreadable record. Two callers
    had each hand-rolled the same five-line `try/except WorkbenchError` around
    :func:`current_input_checkpoint` -- `get_checkpoint_view` and
    `session_close_service.close_session` -- which is one reader written twice.

    The failure list is at most one long: this resolver is all-or-nothing by design
    (:func:`load_input_checkpoints` states why), and `input-checkpoint-invalid` for a session
    tracking two current inventories is the other reason there is no answer. Which one this session
    holds is a question with no answer then, and guessing between two inventories would be worse
    than reporting that the answer is missing.
    """
    try:
        return current_input_checkpoint(layout), []
    except WorkbenchError as exc:
        return None, [exc]


#: The four record kinds the checkpoint services write, each as `(schema name, source label, issue
#: code, issue location)` -- which is the whole of what the schema boundary below differs by between
#: them. One table rather than four near-identical functions, because :func:`_schema_refusal`'s own
#: argument applies across the kinds exactly as it applies across the three input-checkpoint verbs:
#: four copies of a boundary are four chances for one of them to be dropped, and the copy that grew
#: a fifth check would leave nothing structurally connecting it to the other three.
_SCHEMA_BOUNDARIES = {
    "input-checkpoint": (
        assessment_session.INPUT_CHECKPOINT_SCHEMA_NAME,
        "<input checkpoint record>",
        "input-checkpoint-invalid",
        "input_checkpoint",
    ),
    "checkpoint": (
        assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME,
        "<checkpoint record>",
        "checkpoint-invalid",
        "checkpoint",
    ),
    "resolution": (
        assessment_session.RESOLUTION_SCHEMA_NAME,
        "<evidence resolution record>",
        "resolution-invalid",
        "basis",
    ),
    "gate-record": (
        assessment_session.GATE_RECORD_SCHEMA_NAME,
        "<gate execution record>",
        "gate-record-invalid",
        "gate",
    ),
}


def _schema_refusal(kind: str, document: Mapping[str, Any], preamble: str) -> Optional[Issue]:
    """The refusal `document` earns from its own record schema, or `None` when it is valid.

    The fail-closed boundary every recording verb puts over what it is about to write. Unreachable
    for any argument that cleared the checks above it -- every field is assembled by the verb or
    copied out of a document already validated, so a failure means a defect rather than bad input
    -- and kept for exactly that reason: a record that cannot be read back is worse than one that
    was never written, and a field added later must not be able to reach disk unvalidated.

    One function for all four kinds, parametrized by :data:`_SCHEMA_BOUNDARIES`, which is where the
    four differ: a schema name, a source label, an issue code and an issue location.
    """
    schema_name, source_label, code, location = _SCHEMA_BOUNDARIES[kind]
    validation = validate_tree(document, schema_name, source_label=source_label)
    if validation.ok:
        return None
    return assessment_session._issue(code, preamble + validation.format_report(), location=location)


#: Memoized answer of :func:`_subject_digest_pattern`, keyed by the `$defs` name it came from. Read
#: from the schema on first use and kept, exactly as `assessment_session._VOCABULARY_TERMS` keeps a
#: closed set: `schemas/checkpoint-record.schema.json` is a committed artifact of the installed
#: package, so there is nothing to invalidate, and re-reading it would put a JSON parse under every
#: recorded checkpoint.
_SCHEMA_PATTERNS: dict[str, str] = {}


def _subject_digest_pattern() -> str:
    """The pattern `checkpoint-record.schema.json` fixes for `subject_artifact_digest`.

    **Read from the schema, never re-spelled here.** The record schema's `$defs/sha256_digest` is
    the one place this repo states what a digest looks like for this record, and it says why: the
    subject digest is *compared* against the `artifact_digest` an intake binds, and two spellings
    would make that comparison a comparison of spellings. A copy of the regex in Python would be
    exactly that second spelling -- and, worse, one that could drift into accepting a value the
    schema boundary below then rejects, which is the state :func:`_subject_digest_refusal` exists
    to make unreachable.
    """
    cached = _SCHEMA_PATTERNS.get("sha256_digest")
    if cached is None:
        document = schema.load_schema(assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME)
        cached = document["$defs"]["sha256_digest"]["pattern"]
        _SCHEMA_PATTERNS["sha256_digest"] = cached
    return cached


def _subject_digest_refusal(subject_artifact_digest: Optional[str]) -> Optional[Issue]:
    """The refusal a `subject_artifact_digest` that is not a digest earns, or `None`.

    **Shape before semantics, for the one caller argument two later rules read as a fact about the
    artifact.** `record_checkpoint` takes this value from the caller and hands it to
    :func:`checkpoint_rules._resolution_binding_refusal` (`resolution-subject-mismatch`) and to
    :func:`checkpoint_rules._status_support_issues` rule 4 (`checkpoint-subject-mismatch`), both of
    which *compare* it with a digest something else recorded. Nothing in either comparison can tell
    "a digest of other bytes" from "not a digest at all", so before this gate existed `deadbeef`
    came back as `checkpoint-subject-mismatch`: a semantic ruling that the operator's digest
    disagrees with the evidence, about a value no evidence could ever have agreed with. The write
    was refused either way; the code and the order were what was wrong.

    :func:`_schema_refusal` is not that gate and must not be made into one. It runs over the
    *assembled* record at the commit point, its own docstring calls it unreachable for any argument
    that cleared the checks above it, and its issue is located at `checkpoint` -- the whole document
    -- because a failure there means a defect rather than bad input. A caller able to fire it was
    the second half of this defect.

    So this is the `claim_type` treatment applied to the second argument that needed it: one check,
    at the field, before anything reads the value as a fact. `None` is not a shape error -- the
    field is optional and a record carrying none asserts nothing about which state its claim is
    about (rule 4's stated boundary).

    `re.search`, not `re.match`, because that is what `pattern` means in JSON Schema; the pattern
    itself is fully anchored, so the two agree here and the one that agrees with the schema is the
    one to write.
    """
    if subject_artifact_digest is None:
        return None
    if isinstance(subject_artifact_digest, str) and re.search(
        _subject_digest_pattern(), subject_artifact_digest
    ):
        return None
    return assessment_session._issue(
        "checkpoint-invalid",
        f"{subject_artifact_digest!r} is not a digest. `subject_artifact_digest` names the state "
        "of the SUT artifact this checkpoint's claim is about, in the one spelling "
        "`checkpoint-record.schema.json` fixes for it -- `sha256:` followed by 64 lowercase hex "
        "characters, whole and untruncated -- which is byte-identical to the spelling an evidence "
        "intake's `binding.artifact_digest` takes, because the service compares the two. Refused "
        "here, ahead of every rule that reads it: a value that is not a digest cannot disagree "
        "with the evidence about *which state* the claim is about, so reporting it as "
        "`checkpoint-subject-mismatch` would tell you your digest names other bytes when it names "
        "none.",
        location="subject_artifact_digest",
    )


# --------------------------------------------------------------------------
# The procedural checkpoint and the evidence resolution: how each is read, and what one cites
# --------------------------------------------------------------------------


def _read_checkpoint_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked procedural-checkpoint document, read content-addressed **and re-validated**.

    Checked exactly as :func:`_read_input_checkpoint_document` checks its own kind, and for that
    function's stated reason -- nothing is trusted because the last write produced it. Five checks
    rather than six: `status` lives inside the wrapped M1 `operator-checkpoint`, whose schema
    `$ref`s the frozen `test_status` vocabulary term, so its closed membership is enforced by the
    schema check itself and a second Python-side test would be one rule with two spellings. (The
    input checkpoint needs its own because *its* `status` is a workbench lifecycle word no frozen
    vocabulary defines.)

    `checkpoint-invalid` and `checkpoint-session-mismatch` are this record kind's **own** codes, not
    the input checkpoint's: one condition answered by a code named for another record kind would
    make an assessor's runbook ambiguous about which document to go and look at.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="checkpoint-invalid",
            message=(
                f"the checkpoint record {path} is not schema-valid: " + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._checkpoint_object_name(document["checkpoint_record_id"])
    if expected != name:
        raise WorkbenchError(
            code="checkpoint-invalid",
            message=(
                f"the checkpoint record {path} is tracked as {name!r}, but the checkpoint "
                f"{document['checkpoint_record_id']!r} is recorded under {expected!r}: a record "
                "filed in another checkpoint's slot would supersede a checkpoint it is not"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="checkpoint-session-mismatch",
            message=(
                f"the checkpoint record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a checkpoint that "
                "hashes to its own name is still another session's record, and this session would "
                "report an outcome nobody observed in it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="checkpoint-invalid")
    return document


def load_checkpoints(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every **procedural** checkpoint record this session tracks, in tracked-object order.

    Each read through :func:`_read_checkpoint_document`, for :func:`load_input_checkpoints`' stated
    reason. The two kinds share the `checkpoints/` directory and never each other's readers: the
    recognizer composes the object prefix with the `chk-` identifier prefix, so an `icp-` record is
    not merely skipped here, it is unaddressable.

    All-or-nothing, like :func:`load_input_checkpoints`: `session close` judges a session's
    completeness against this set, and a control point answered by a record this reader silently
    dropped would be reported as unanswered. :func:`load_checkpoints_with_failures` is the spelling
    a read **view** takes.
    """
    records, failures = load_checkpoints_with_failures(layout)
    if failures:
        raise failures[0]
    return records


def load_checkpoints_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every procedural checkpoint that could be read, and one refusal per record that could not.

    What a read **view** takes, and the counterpart of `trial_records.load_trials_with_failures`
    and `evidence_service._intakes_with_failures`: a view promises an assessor the parts of a
    damaged session that survived, so reporting one unreadable record instead of the intact ones
    beside it would hide the outcomes this session actually recorded.
    """
    return _records_with_failures(
        layout,
        recognizes=assessment_session._is_checkpoint_object_name,
        read=_read_checkpoint_document,
        code="checkpoint-invalid",
    )


def load_checkpoint(layout: session_manifest.SessionLayout, checkpoint_record_id: str) -> dict:
    """One procedural checkpoint record of this session, by its `checkpoint_record_id`.

    The single reader every verb citing a `chk-` id resolves through, so "what does this session say
    about this checkpoint" has one answer. Takes a loaded layout rather than a root, like
    `trial_records.load_trial`: its callers already hold one, loaded inside the lock they took.

    Raises :class:`WorkbenchError`: `checkpoint-unknown` when this session tracks no such record,
    `checkpoint-invalid` and `checkpoint-session-mismatch` per :func:`_read_checkpoint_document`.
    """
    if not session_manifest._tracks_checkpoint(layout, checkpoint_record_id):
        raise WorkbenchError(
            code="checkpoint-unknown",
            message=(
                f"this session tracks no checkpoint record with the id {checkpoint_record_id!r}. A "
                "control-point outcome is recorded by `session checkpoint`, which mints the id "
                "every later citation names it by"
            ),
            location="checkpoint_ref",
        )
    return _read_checkpoint_document(
        layout, assessment_session._checkpoint_object_name(checkpoint_record_id)
    )


def _read_resolution_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked evidence-resolution document, read content-addressed **and re-validated**.

    The same five checks :func:`_read_checkpoint_document` makes, with this kind's own codes
    (`resolution-invalid`, `resolution-session-mismatch`). `basis`'s closed membership is the
    schema's, which `$ref`s the frozen `conflict_resolution_basis` vocabulary term.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.RESOLUTION_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="resolution-invalid",
            message=(
                f"the evidence-resolution record {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._resolution_object_name(document["resolution_id"])
    if expected != name:
        raise WorkbenchError(
            code="resolution-invalid",
            message=(
                f"the evidence-resolution record {path} is tracked as {name!r}, but the resolution "
                f"{document['resolution_id']!r} is recorded under {expected!r}: a record filed in "
                "another resolution's slot would settle a conflict it is not about"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="resolution-session-mismatch",
            message=(
                f"the evidence-resolution record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a resolution that "
                "hashes to its own name is still another session's record, and this session would "
                "rest a checkpoint on a judgement nobody made in it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="resolution-invalid")
    return document


def load_resolution(layout: session_manifest.SessionLayout, resolution_id: str) -> dict:
    """One evidence-resolution record of this session, by its `resolution_id`.

    :func:`load_checkpoint`'s counterpart for the other citation a checkpoint carries.

    Raises :class:`WorkbenchError`: `resolution-unknown` when this session tracks no such record,
    `resolution-invalid` and `resolution-session-mismatch` per :func:`_read_resolution_document`.
    """
    if not session_manifest._tracks_resolution(layout, resolution_id):
        raise WorkbenchError(
            code="resolution-unknown",
            message=(
                f"this session tracks no evidence-resolution record with the id {resolution_id!r}. "
                "A conflict resolution is recorded by `session evidence-resolve`, which mints the "
                "id a checkpoint cites it by; a checkpoint may only rest on a resolution this "
                "session actually holds"
            ),
            location="resolution_refs",
        )
    return _read_resolution_document(
        layout, assessment_session._resolution_object_name(resolution_id)
    )


def load_resolutions_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every evidence-resolution record that could be read, and one refusal per one that could not.

    :func:`load_checkpoints_with_failures`' counterpart for the resolutions, and the only plural
    spelling this kind has: nothing *resolves* a set of resolutions -- a checkpoint cites the ones
    it rests on by id, through :func:`load_resolution` -- so an all-or-nothing sibling here would be
    a reader with no caller, which Task 11 already declined to write for the gate records.
    """
    return _records_with_failures(
        layout,
        recognizes=assessment_session._is_resolution_object_name,
        read=_read_resolution_document,
        code="resolution-invalid",
    )


def _supersedes_chain(
    layout: session_manifest.SessionLayout, supersedes: Optional[str]
) -> tuple[str, ...]:
    """Every id in the `supersedes` chain rooted at `supersedes`, nearest first.

    **The chain is one control-point outcome under correction, not a parade of strangers**, so
    evidence bound to any id in it binds to the record being written: a re-record after a resolution
    must not exclude the evidence collected against the id it supersedes.

    Each link is read through :func:`load_checkpoint`, so a `supersedes` this session does not track
    is `checkpoint-unknown` before anything is written and a damaged link is `checkpoint-invalid`.
    A cycle -- unreachable by any supported command sequence, since each link was tracked before the
    next was minted -- terminates the walk rather than looping: a hand-edited session must be
    diagnosable, and the ids gathered so far are still exactly the ones the chain names.
    """
    chain: list[str] = []
    seen = set()
    current = supersedes
    while isinstance(current, str) and current and current not in seen:
        seen.add(current)
        chain.append(current)
        current = load_checkpoint(layout, current).get("supersedes")
    return tuple(chain)


def _cited(refs: Sequence[str]) -> tuple[str, ...]:
    """One citation list, de-duplicated in first-cited order.

    `trial_records._cited_evidence_refs`' rule, applied to every citation list a checkpoint verb
    writes -- a checkpoint's evidence and resolutions, a gate record's checkpoints, an input fact's
    evidence -- and for its reason: an item named twice is one item the record rests on, not two,
    and a derivation over the doubled list would rank one document against itself. One spelling for
    all four, because a list that skipped it would be the one place a doubled id reached the store.
    """
    return tuple(dict.fromkeys(refs))


# --------------------------------------------------------------------------
# The G0-G5 execution records: how one is read, and all of them
# --------------------------------------------------------------------------


def _read_gate_record_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked gate-execution document, read content-addressed **and re-validated**.

    The same five checks :func:`_read_checkpoint_document` makes, with this kind's own codes
    (`gate-record-invalid`, `gate-record-session-mismatch`) rather than a code named for another
    record kind, which would make an assessor's runbook ambiguous about which document to go and
    look at. No Python-side membership test beside them: `gate_id`, `determination_basis`,
    `primary_claim_effect`, `decision_state_cap` and the `dependent_tests` -> `status: Blocked` pin
    all live inside the wrapped M1 `gate-observation`, whose schema `$ref`s the frozen vocabulary
    terms for each, so every closed set is enforced by the schema check itself.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.GATE_RECORD_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="gate-record-invalid",
            message=(
                f"the gate execution record {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._gate_record_object_name(document["gate_record_id"])
    if expected != name:
        raise WorkbenchError(
            code="gate-record-invalid",
            message=(
                f"the gate execution record {path} is tracked as {name!r}, but the gate record "
                f"{document['gate_record_id']!r} is recorded under {expected!r}: a record filed in "
                "another determination's slot would report a gate nobody determined"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="gate-record-session-mismatch",
            message=(
                f"the gate execution record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a gate record that "
                "hashes to its own name is still another session's determination, and this session "
                "would report a gate checked over a scope nobody checked in it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="gate-record-invalid")
    return document


def load_gate_records(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every gate-execution record this session tracks, in tracked-object order.

    Each read through :func:`_read_gate_record_document`, for :func:`load_input_checkpoints`' stated
    reason. There is deliberately **no** `load_gate_record` by id beside it, unlike the two record
    kinds above: nothing cites a `gob-` id -- a gate determination rests on checkpoints and evidence
    and is rested on by nothing -- so a by-id reader would exist only to mint a `gate-record-unknown`
    code the plan's issue table does not carry and no verb would ever raise.

    All-or-nothing; :func:`load_gate_records_with_failures` is what a read view takes.
    """
    records, failures = load_gate_records_with_failures(layout)
    if failures:
        raise failures[0]
    return records


def load_gate_records_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every gate-execution record that could be read, and one refusal per record that could not.

    :func:`load_checkpoints_with_failures`' counterpart for the gate records, and for its stated
    reason.
    """
    return _records_with_failures(
        layout,
        recognizes=assessment_session._is_gate_record_object_name,
        read=_read_gate_record_document,
        code="gate-record-invalid",
    )
