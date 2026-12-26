"""Application services over one evidence-intake record (M3A-2a).

`session_service.py` takes a session from `new` to `open`; `trial_service.py` records what an open
session's operator *did*; this module records what that session **holds**. Three modules rather than
one because they own three lifecycles, and every public function here keeps the package's service
contract unchanged: it takes a `root`, returns a
:class:`~tools.assessment.workbench.errors.Result` and **does not raise**, so the CLI handler above
it makes one call and returns what it returned.

**The import direction is downward and acyclic.** This module imports `assessment_session` -- the
object-naming rules --, `session_declarations` -- the declaration readers --, `session_comparisons`
-- the intake reader and the current comparisons --, `participant_register` -- the attribution
resolver --, `session_manifest` -- the phase probes -- and `trial_records`, whose `load_trial` is
the one reader a trial is resolved through. It imports none of the session services, because
`session_diagnostics` must stay free to import *this* module so `session show` and `session
validate` can report the evidence a session holds. The repo has no service cycle (`plan_service ->
intake_service`, `scope_service -> intake_service`, never the reverse) and this is how it stays that
way.

**Intake wraps M1's frozen reference; it does not extend it.** `evidence-reference.schema.json` is
frozen and `unevaluatedProperties: false`, and holds `{id, kind, locator, hash, collected_by,
collected_at}` -- enough to point at an artifact reproducibly and deliberately not enough to decide
admissibility, which turns on source independence, integrity, completeness and binding. So the
reference is carried whole under `reference` and everything admissibility needs is recorded beside
it. **One id, not two**: `intake_id` is minted here and written into `reference.id` as well, so a
later citation cannot end up naming whichever half was nearest.

**The bytes are copied in, from one read.** `storage.read_source_bytes` -> `storage.bytes_digest` ->
`storage.write_bytes_object` is the three-call spelling `session declare` already takes, and it is
taken here for the identical reason: hashing a path and then handing the same path to a storing
call would be two reads of a file this project does not own, and a source edited between them would
put a digest in `reference.hash` naming bytes the store does not hold -- a divergence nothing could
later detect, because each digest verifies against its own read.

**Intake never refuses an item for being weak.** Stale, unbound, SUT-produced or
provenance-incomplete evidence is recorded *with what it is*, and the derived admissibility says so.
A session records; it does not curate. What refuses are the mechanical conditions -- an unreadable
file, an unknown trial, an unknown superseded intake, a `log` with no completeness qualifier, a
collector who is not a registered participant, a session that is not open -- never a judgement.

**Admissibility is derived on every read and stored nowhere.** Nothing this module writes carries a
verdict -- `evidence-intake-record.schema.json` is `unevaluatedProperties: false` and declares no
place for one -- and the `admissibility` this module *reports* is recomputed from the committed
record each time, through the pure :mod:`tools.assessment.admissibility`. The facts it rests on keep
changing after intake: a trial closes, a superseding record lands, the stored bytes stop verifying.
A stored verdict would name a conclusion nothing recomputes and nothing compares.

**The read side takes no lock and writes nothing.** :func:`get_evidence_view` is a pure read, as
`session_view_service.validate_session` and `get_session_view` are, and for their reason: a view
that mutated what it inspected could not be run against a session an operation is holding. It
reports what could be read and one issue per document that could not, rather than replacing the
whole answer with the first failure -- an assessor looking at a damaged session needs to see the
parts that survived. :func:`evidence_summaries` is the same projection at the granularity `session
show` and `session validate` report over, and like the readers it takes a **loaded layout** rather
than a root, because its callers already hold one.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union, cast

from tools.assessment import admissibility
from tools.assessment.workbench import (
    assessment_session,
    commit,
    lock,
    participant_register,
    session_comparisons,
    session_declarations,
    session_manifest,
    storage,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: The `evidence_kind` whose intake must carry a completeness qualifier. Not the whole closed set --
#: that lives in `catalog/vocabulary.yaml` and is `$ref`ed by both schemas -- only the one member
#: `evidence-intake-record.schema.json`'s own conditional names, so the service refusal and the
#: schema's `const` say the same thing about the same kind.
COMPLETENESS_REQUIRED_KIND = admissibility.LOG_KIND


def evidence_kinds() -> tuple[str, ...]:
    """The closed set of evidence kinds, read from `catalog/vocabulary.yaml`.

    `session evidence-add`'s `--kind` choices, and `session_service.declaration_kinds`' sibling in
    every respect that matters: derived rather than restated, because the repo-wide rule is that a
    closed set lives in the vocabulary and is `$ref`ed -- here by both
    `evidence-reference.schema.json` and the intake record that wraps it -- never spelled a second
    time; and a *function*, lazy, because `cli/main.py` imports this module unconditionally and a
    module-scope read would parse the vocabulary on every `xavet` invocation, `--help` included,
    with a corrupt one raising during import where `main()`'s exit-3 guard cannot see it.
    """
    return assessment_session._vocabulary_terms("evidence_kind")


def evidence_sources() -> tuple[str, ...]:
    """The closed set of evidence sources, read from `catalog/vocabulary.yaml`.

    `--source`'s choices. The fact claim-relative precedence turns on -- `evidence_kind` says what
    an item *is* and this says how independent of the SUT its production was -- so it is offered as
    `choices` for the same reason `--kind` is: the set is closed, the schema `$ref`s it, and a value
    outside it could only ever be `evidence-invalid`.
    """
    return assessment_session._vocabulary_terms("evidence_source")


def evidence_completeness_values() -> tuple[str, ...]:
    """The closed set of completeness qualifiers, read from `catalog/vocabulary.yaml`.

    `--completeness`'s choices. Named `..._values` rather than `..._completeness` because the term
    is a noun already: a function called `evidence_completeness()` returning three of them would
    read as one item's qualifier rather than as the set of them.

    Optional at the parser level even though a `log` requires one:
    :func:`_completeness_issues` refuses that pairing with `evidence-completeness-missing`, and a
    cross-argument rule expressed in `argparse` as well would be a rule with two spellings -- only
    one of them reachable from a caller that never sees the CLI.
    """
    return assessment_session._vocabulary_terms("evidence_completeness")


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`. Delegates so a session issue has one spelling."""
    return assessment_session._issue(code, message, location)


def _completeness_issues(kind: str, completeness: Optional[str]) -> list[Issue]:
    """`evidence-completeness-missing` for a `log` handed over without a qualifier.

    Checked here, ahead of the lock and of every read, for the reason
    `_declaration_argument_issues` is: this is a relation between two arguments and needs no session
    to answer, so answering it first means a mistyped invocation never takes a lock.

    The schema pins the same rule with an `if`/`then` + `const`, and both spellings are wanted. The
    schema's is what makes a record read out of an archive tellable well-formed from malformed
    without the service that wrote it; this one is what gives the assessor the code the plan names
    instead of a schema report about a document they never asked to see.

    There is deliberately no converse: a non-`log` intake *may* carry a completeness qualifier. The
    rule the roadmap states is that an unqualified **log** does not govern an `operation-executed`
    claim, not that completeness is meaningless elsewhere -- which is why the schema's conditional
    has no `else` either.
    """
    if kind != COMPLETENESS_REQUIRED_KIND or completeness is not None:
        return []
    return [
        _issue(
            "evidence-completeness-missing",
            f"an evidence item of kind {COMPLETENESS_REQUIRED_KIND!r} must be recorded with a "
            "completeness qualifier: the precedence rule is specifically that a "
            "*completeness-qualified* execution log governs whether an operation ran, and an "
            "unqualified one does not, so a log taken in without one could never be told from a "
            "log nobody checked",
            location="completeness",
        )
    ]


def _configuration_baseline_declaration(layout: session_manifest.SessionLayout) -> str:
    """The `declaration_id` of the baseline every item taken into this session is bound to.

    The refusal itself is `session_declarations.configuration_baseline_declaration`'s, which
    `trial_service._frozen_initial_state` also asks: both services bind their record to the one
    baseline a session has, and the same condition answered by two hand-written refusals is one
    condition with two spellings. That function's docstring carries the reason the branch is kept at
    all -- it is unreachable by any supported command sequence on an open session, and is the same
    fail-closed boundary every service puts over its own commit point.
    """
    return session_declarations.configuration_baseline_declaration(
        session_declarations.load_declarations(layout),
        consequence=(
            "an evidence item taken in here could not say what configuration it was collected under"
        ),
    )["declaration_id"]


def _check_supersedes(layout: session_manifest.SessionLayout, supersedes: str) -> None:
    """Refuse a `supersedes` this session records no intake for.

    Asked of the **manifest**, not of the superseded document, and deliberately: the question is
    whether this session holds the slot that id names, which is the same question
    `trial_service._check_evidence_refs` asks of a cited `--evidence` id and gets the same code for.
    Reading and re-validating the earlier record instead would make correcting a damaged item
    impossible for exactly the reason it needs correcting, and superseding is this project's only
    way to correct evidence -- nothing is ever deleted. What that settles is damage to the item's
    stored **bytes** (:func:`_replaced_intakes`); an unreadable *record* stays in the way, because
    what it was bound to is written nowhere else.

    Asked through `session_manifest._tracks_evidence`, which is where the distinction between an
    intake *record*'s slot and the slot of its copied bytes lives: composing the name here and
    testing membership would accept `<intake_id>_bytes`, whose composed name is the bytes slot's
    own, and answer `evidence-invalid` from the schema pattern where the one-condition-one-code rule
    says `evidence-unknown`.

    Raises :class:`WorkbenchError` (`evidence-unknown`).
    """
    if session_manifest._tracks_evidence(layout, supersedes):
        return
    raise WorkbenchError(
        code="evidence-unknown",
        message=(
            f"this session records no evidence intake with the id {supersedes!r}, so there is "
            "nothing here for this item to supersede. A superseding record is how evidence is "
            "corrected -- both records stay on disk, because an earlier audit entry names the one "
            "that was superseded -- and it can only correct an item this session actually holds"
        ),
        location="supersedes",
    )


def _check_not_compared(layout: session_manifest.SessionLayout, supersedes: str) -> None:
    """Refuse a `supersedes` naming an intake that a trial's **current** comparison filed.

    The comparison would stand over an export, a validation record or a result that the session says
    was the wrong one. `session compare --supersedes` replaces them together. Not asked by that verb,
    and an intake of a comparison already superseded proves nothing that still stands.

    Raises :class:`WorkbenchError` (`evidence-held-by-comparison`, or `comparison-record-invalid`
    and its kin when which comparison is current cannot be read).
    """
    if assessment_session._evidence_object_name(supersedes) not in layout.history.compared:
        return
    for trial_ref, record in session_comparisons.current_comparisons(layout).items():
        if supersedes in record["evidence_refs"].values():
            raise WorkbenchError(
                code="evidence-held-by-comparison",
                message=(
                    f"the intake {supersedes!r} was filed by {record['comparison_id']!r}, the "
                    f"current comparison of the trial {trial_ref!r}, which would go on answering for "
                    "what this item replaces. Run `xavet session compare --supersedes "
                    f"{record['comparison_id']}` with the right files: it supersedes the comparison "
                    "and its three intakes together"
                ),
                location="supersedes",
            )


def _check_checkpoint_ref(layout: session_manifest.SessionLayout, checkpoint_ref: str) -> None:
    """Refuse a `binding.checkpoint_ref` this session records no procedural checkpoint for.

    The existence check M3A-2a deferred with *"Nothing this milestone can write populates it"*: the
    record a reference here resolves against is `checkpoint-record.schema.json`, which arrived with
    M3A-2b, so the field became writable and checkable in the same milestone.

    Asked of the **manifest** through `session_manifest._tracks_checkpoint`, exactly as
    :func:`_check_supersedes` asks about an intake and for the same two reasons. The first is
    layering: this module must not import `checkpoint_service`, because `checkpoint_service` imports
    *this* one through `checkpoint_rules` and the direction is already spoken for -- the question is
    about a **name**, namely whether this session tracks the slot the id would be recorded under,
    which `assessment_session` owns for both services. The second is that the predicate composes the
    `chk-` identifier prefix with the object prefix, so an `icp-` input-checkpoint id -- the other
    record kind filed under the same `checkpoints/` directory -- is not merely rejected by the
    schema pattern here, it is unaddressable, and a raw membership test over a composed name would
    not have that property.

    Raises :class:`WorkbenchError` (`checkpoint-unknown`).
    """
    if session_manifest._tracks_checkpoint(layout, checkpoint_ref):
        return
    raise WorkbenchError(
        code="checkpoint-unknown",
        message=(
            f"this session records no procedural checkpoint with the id {checkpoint_ref!r}, so "
            "there is nothing here for this item to be bound to. A checkpoint record is written by "
            "`session checkpoint`, which mints the id every later citation names it by; only a "
            "checkpoint this session actually holds may be bound to"
        ),
        location="checkpoint_ref",
    )


def _integrity_verified(layout: session_manifest.SessionLayout, intake: Mapping[str, Any]) -> bool:
    """Do this intake's stored bytes still hash to the digest its own record names?

    The fact `admissibility.classify_admissibility` takes as a parameter rather than computing,
    because computing it needs the store and that module has no I/O. Two checks, not one:
    `storage.read_file_object` re-hashes the bytes against the digest in their **filename** and
    never returns unverified bytes, and the digest of what comes back is then compared with
    `reference.hash`, which is what the *record* claims. An object replaced out of band fails the
    first; a record whose recorded digest was edited to name other bytes fails the second.

    Answers `False` rather than raising for every failure. This runs inside a read path over
    untrusted root content, and a session holding one unreadable object must still be able to report
    what it holds -- an item whose integrity cannot be established is an item with an integrity
    reason, not a session that cannot be read.
    """
    name = intake.get("object")
    if not isinstance(name, str) or not name:
        return False
    reference = intake.get("reference")
    recorded = reference.get("hash") if isinstance(reference, Mapping) else None
    if not isinstance(recorded, str) or not recorded:
        return False
    try:
        payload = storage.read_file_object(layout.path_for(name))
    except WorkbenchError:
        return False
    return storage.bytes_digest(payload) == recorded


def _collector_registered(register: Mapping[str, Any], intake: Mapping[str, Any]) -> bool:
    """Does this intake's `reference.collected_by` name a participant in the frozen register?

    The second fact `classify_admissibility` takes rather than computes, for the same reason: the
    register is a tracked object and that module reads nothing. Recorded-and-demoted rather than
    refused at intake -- anyone may hand over an artifact, including the SUT developer, which is
    what `source: sut` is *for* -- so this is a fact about an item and never a refusal.
    """
    reference = intake.get("reference")
    collected_by = reference.get("collected_by") if isinstance(reference, Mapping) else None
    if not isinstance(collected_by, str) or not collected_by:
        return False
    return participant_register.participant_by_id(register, collected_by) is not None


def _admissibility_data(verdict: admissibility.Admissibility) -> dict:
    """One `Admissibility` as a plain JSON object.

    Projected rather than handed over, exactly as `trial_service._independence_data` projects a
    classification: `Result.data` is JSON-serializable by construction because it crosses M2Db's
    process boundary, and a frozen dataclass is neither `json.dumps`-able nor transportable. All
    three facts are carried -- `admissible` says whether the item may be relied on at all,
    `authority` how strongly on M1's frozen `evidence_strength` scale, and `reasons` why -- because
    no one of them substitutes for another.
    """
    return {
        "admissible": verdict.admissible,
        "authority": verdict.authority,
        "reasons": list(verdict.reasons),
    }


def _derive_admissibility(
    layout: session_manifest.SessionLayout,
    intake: Mapping[str, Any],
    *,
    trial: Optional[Mapping[str, Any]],
    register: Mapping[str, Any],
    checkpoint_ref: Any = None,
) -> admissibility.Admissibility:
    """One intake's admissibility, derived from the facts as they stand at this read.

    The service half of the split the pure module documents: `integrity_verified` needs the stored
    object's bytes and `collector_registered` needs the frozen register, neither reachable from a
    module with no I/O and no workbench import, so both are computed here and handed over. Nothing
    is stored, here or anywhere: the next read derives it again, from whatever is true then.

    `checkpoint_ref` (M3A-2b, Task 9) is the roadmap's fourth binding dimension, passed straight
    through: one `chk-` id or an iterable of them -- a deriving checkpoint's own id together with its
    `supersedes` chain -- or `None`, which means the dimension is **not consulted** and is what keeps
    every existing caller's answer byte-identical. Only `checkpoint_service.record_checkpoint` passes
    it, because it is the only caller holding a checkpoint to judge against; the read paths here pass
    nothing and are unchanged. It is a pass-through on this function rather than a second call to
    `classify_admissibility` beside it, for the reason this function exists at all: integrity
    verification and collector registration are its computations, and a caller that reached past it
    to add one argument would have to re-do both.
    """
    return admissibility.classify_admissibility(
        intake,
        trial=trial,
        session_id=layout.session_id,
        integrity_verified=_integrity_verified(layout, intake),
        collector_registered=_collector_registered(register, intake),
        checkpoint_ref=checkpoint_ref,
    )


@dataclass(frozen=True)
class _PreparedIntake:
    """One intake record and the bytes it describes, built and not yet written."""

    document: dict
    payload: bytes

    @property
    def intake_id(self) -> str:
        return self.document["intake_id"]

    @property
    def document_object(self) -> str:
        return assessment_session._evidence_object_name(self.intake_id)

    @property
    def bytes_object(self) -> str:
        return self.document["object"]


def _prepare_intake(
    layout: session_manifest.SessionLayout,
    *,
    payload: bytes,
    kind: str,
    source: str,
    locator: str,
    collected_by: str,
    recorded_by: str,
    recorded_at: str,
    baseline_declaration: str,
    trial_ref: Optional[str] = None,
    checkpoint_ref: Optional[str] = None,
    artifact_digest: Optional[str] = None,
    completeness: Optional[str] = None,
    supersedes: Optional[str] = None,
) -> _PreparedIntake:
    """Build one intake record over `payload`, writing nothing.

    Takes **bytes**, never a path: the caller has already read the artifact, and the digest recorded
    here is over what the caller holds. Split out of :func:`add_evidence` so
    `comparison_service.run_comparison` can file three intakes and its own record in one commit.
    """
    intake_id = assessment_session.EVIDENCE_ID_PREFIX + uuid.uuid4().hex

    binding = {"configuration_baseline_declaration": baseline_declaration}
    if trial_ref is not None:
        binding["trial_ref"] = trial_ref
    if checkpoint_ref is not None:
        binding["checkpoint_ref"] = checkpoint_ref
    if artifact_digest is not None:
        binding["artifact_digest"] = artifact_digest

    intake = {
        "intake_id": intake_id,
        # The session this record belongs to, so an intake copied whole into another session is
        # refused on the read rather than resolving there (`evidence-session-mismatch`).
        "session_id": layout.session_id,
        "reference": {
            # M1's frozen reference carries the *same* identifier as the intake wrapping it: two ids
            # for one recorded act would mean a later citation naming whichever half was nearest.
            "id": intake_id,
            "kind": kind,
            "locator": locator,
            "hash": storage.bytes_digest(payload),
            "collected_by": collected_by,
            "collected_at": recorded_at,
        },
        "object": assessment_session._bytes_object_name(
            assessment_session._evidence_object_name(intake_id)
        ),
        "source": source,
        "binding": binding,
        "recorded_by": recorded_by,
        "recorded_at": recorded_at,
    }
    if completeness is not None:
        intake["completeness"] = completeness
    if supersedes is not None:
        intake["supersedes"] = supersedes
    return _PreparedIntake(document=intake, payload=payload)


def _intake_schema_refusal(intake: Mapping[str, Any]) -> Optional[Issue]:
    """`evidence-invalid` for an intake that is not schema-valid, or `None`.

    Reachable for a `kind`, `source`, `completeness` or `artifact_digest` outside what the
    vocabulary and the patterns allow, and the same fail-closed boundary every other service puts
    over its own commit point besides: nothing reaches disk unvalidated.
    """
    validation = validate_tree(
        intake,
        assessment_session.EVIDENCE_INTAKE_SCHEMA_NAME,
        source_label="<evidence intake record>",
    )
    if validation.ok:
        return None
    return _issue(
        "evidence-invalid",
        "refusing to record an evidence intake that is not schema-valid: "
        + validation.format_report(),
        location="evidence",
    )


def _store_intake(root: Path, prepared: _PreparedIntake) -> dict[str, Path]:
    """Write one prepared intake's two objects; returns the `updated_objects` a commit takes."""
    directory = root / assessment_session.EVIDENCE_CATEGORY
    stored = storage.write_bytes_object(directory, prepared.bytes_object, prepared.payload)
    document_path = storage.write_content_addressed_object(
        directory, prepared.document_object, prepared.document
    )
    return {prepared.document_object: document_path, prepared.bytes_object: stored}


def add_evidence(
    root: Union[str, Path],
    *,
    kind: str,
    file: Union[str, Path],
    source: str,
    collected_by: str,
    actor: str,
    trial_ref: Optional[str] = None,
    completeness: Optional[str] = None,
    artifact_digest: Optional[str] = None,
    checkpoint_ref: Optional[str] = None,
    supersedes: Optional[str] = None,
) -> Result:
    """Take one artifact into the session as evidence, bytes and all.

    Copies the file's bytes into `evidence/` through the raw-bytes store and writes an intake record
    beside them carrying M1's frozen reference whole, the provenance and completeness facts
    admissibility turns on, and the binding to the trial, the configuration baseline and the SUT
    artifact digest. One commit, one new tracked slot per item: an intake is never rewritten, and a
    correction is a *new* intake naming the earlier one in `supersedes`.

    `trial_ref` is **optional**. G0-G5 gate observations are session-level rather than per-trial and
    `gate-observation.schema.json` requires non-empty `evidence_refs` on every one of them, so gate
    evidence must be recordable against no trial. An item with no `trial_ref` is unbound to any
    trial, which the derived admissibility says in its reasons rather than treating as an error.

    `artifact_digest` is the digest of **the SUT artifact the claim is about**, which is a different
    fact from `reference.hash`, the digest of the evidence file itself: a validator's report *about*
    `out.arxml` is evidence whose own bytes hash one way and whose subject hashes another. It is
    recorded as given and checked against nothing -- there is nothing in the session it could be
    checked against until a checkpoint names the artifact (M3A-2b) -- and its `sha256:` shape is
    pinned by the schema.

    `checkpoint_ref` is the roadmap's fourth binding dimension, and it is **for one flow**: evidence
    collected against an *already-recorded* checkpoint, typically for the re-record that supersedes
    a `Blocked` one after a resolution. The normal first-record flow never carries it, because the
    `chk-` id is minted at record time and cannot be cited before it exists -- so an item with no
    `checkpoint_ref` is the common case and is unbound to any checkpoint, which the derived
    admissibility says in its reasons rather than treating as an error, exactly as `trial_ref`'s
    absence is treated. Optional, and **existence-checked** when given
    (`checkpoint-unknown`): M3A-2a left the field shape-constrained and unchecked because the record
    it resolves against did not exist, and it does now.

    `recorded_by` is `actor`, who ran the command; `reference.collected_by` is a participant id
    resolved against the frozen register. The same split `declaration.declared_by` and
    `performed_by` already carry: who ran the command and who is answerable for the artifact are
    different facts, and only the second resolves into the register. No role rule applies to the
    second -- anyone may hand over an artifact, including the SUT developer, and refusing that would
    make the weakest evidence class unrecordable rather than weak.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`,
    `evidence-completeness-missing`, `trial-unknown`, `checkpoint-unknown`, `evidence-unknown` (an
    unknown `supersedes`), `evidence-held-by-comparison` (one that the trial's current comparison
    filed), `declaration-missing` (the fail-closed boundary above),
    `participant-unknown`, `evidence-file-unreadable`, `evidence-invalid` for a record that is
    somehow not schema-valid, and whatever the commit protocol refuses with. Commits with the
    session's status unchanged: recording does not move a session's lifecycle, and `open` is where
    it already is.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    issues = _completeness_issues(kind, completeness)
    if issues:
        return Result.failure(issues)

    artifact = Path(file)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            not_open = session_manifest._session_not_open_issue(
                layout, "recording an evidence item"
            )
            if not_open is not None:
                return Result.failure(not_open)

            # `record_action`'s order, over this verb's own questions: what the item is bound to
            # (the trial, the earlier intake it corrects, the declared baseline), by whom (the
            # register), and only then the artifact itself -- all of it before the first write, so
            # every refusal below leaves the store untouched.
            trial = None
            if trial_ref is not None:
                trial = trial_records.load_trial(layout, trial_ref)

            if checkpoint_ref is not None:
                _check_checkpoint_ref(layout, checkpoint_ref)

            if supersedes is not None:
                _check_supersedes(layout, supersedes)
                _check_not_compared(layout, supersedes)

            baseline_declaration = _configuration_baseline_declaration(layout)

            register = participant_register.load_participant_register(layout)
            participant_register.resolve_attribution(register, performed_by=collected_by)

            # Read **once**, and the same bytes are both hashed and stored, as in `declare`: a
            # second read could return other bytes than the ones the digest names. Read before
            # anything is written, so an unreadable artifact is refused while the store is still
            # untouched.
            try:
                payload = storage.read_source_bytes(artifact)
            except WorkbenchError as exc:
                if exc.issue.code == "object-unreadable":
                    return Result.failure(
                        _issue(
                            "evidence-file-unreadable",
                            f"cannot read the evidence file {artifact}: {exc.issue.message}",
                            location="evidence",
                        )
                    )
                raise

            # One timestamp for both facts. They are separate fields because they are separate
            # facts -- when the artifact was collected, and when it was taken in -- and no verb in
            # this milestone can carry a collection time the assessor observed, so the honest answer
            # for both is the one moment this session can attest to. A `collected_at` invented
            # earlier than the intake would be a claim about the past nothing here witnessed.
            prepared = _prepare_intake(
                layout,
                payload=payload,
                kind=kind,
                source=source,
                # The original path, verbatim -- provenance belongs here, while the copied bytes are
                # addressed by their own digest under `object`.
                locator=str(artifact),
                collected_by=collected_by,
                recorded_by=actor,
                recorded_at=commit._now_utc_iso(),
                baseline_declaration=baseline_declaration,
                trial_ref=trial_ref,
                checkpoint_ref=checkpoint_ref,
                artifact_digest=artifact_digest,
                completeness=completeness,
                supersedes=supersedes,
            )
            intake = prepared.document
            intake_id = prepared.intake_id
            document_object = prepared.document_object
            bytes_object = prepared.bytes_object
            digest = intake["reference"]["hash"]

            # Hashed, then the operation minted, then validated, then written -- `declare`'s
            # ordering, kept so an unusable `actor` is `operation-invalid` rather than surfacing
            # further down as a *document* that is not schema-valid.
            content_hash = storage.content_digest(intake)

            operation = commit.prepare_operation(
                operation_type=assessment_session.EVIDENCE_ADDED_OPERATION_TYPE,
                actor=actor,
                detail={
                    "intake_id": intake_id,
                    "kind": kind,
                    "source": source,
                    "collected_by": collected_by,
                    "trial_ref": trial_ref,
                    # Present and `None` when this item is bound to no checkpoint, beside
                    # `trial_ref` and for its reason: a binding fact that could not be seen in the
                    # audit trail would be an edit, and those are forbidden.
                    "checkpoint_ref": checkpoint_ref,
                    "supersedes": supersedes,
                    "hash": digest,
                    "content_hash": content_hash,
                },
            )

            invalid = _intake_schema_refusal(intake)
            if invalid is not None:
                return Result.failure(invalid)

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                prepared_operation=operation,
                updated_objects=_store_intake(root, prepared),
            )
            if not result.ok:
                return result

            # Re-read from disk rather than reporting the in-memory assumption that produced the
            # manifest -- and the admissibility below is derived from *that* read, through the same
            # reader every later view uses, so what is reported here is what the next read will say
            # rather than a verdict over the tree this call happened to hold.
            committed_layout = session_manifest._load_layout(root)
            recorded = _load_intake(committed_layout, intake_id)
            verdict = _derive_admissibility(
                committed_layout, recorded, trial=trial, register=register
            )

            return Result.success(
                {
                    "session": session_manifest.session_descriptor(committed_layout),
                    "intake_id": intake_id,
                    "reference": dict(recorded["reference"]),
                    "object": document_object,
                    "path": result.data["objects"][document_object],
                    "content_hash": content_hash,
                    "bytes_object": bytes_object,
                    "bytes_path": result.data["objects"][bytes_object],
                    "binding": dict(recorded["binding"]),
                    # Present and `None` when this item corrects nothing, so the key that carries a
                    # correction is the same key on every intake rather than one that appears only
                    # on some of them.
                    "supersedes": supersedes,
                    # Derived, never stored: no field of the committed document carries it, and the
                    # next read recomputes it from whatever is true then.
                    "admissibility": _admissibility_data(verdict),
                }
            )
    except WorkbenchError as exc:
        return exc.as_result()


def _load_intake(layout: session_manifest.SessionLayout, intake_id: str) -> dict:
    """One evidence-intake record of this session, by its `intake_id`.

    Private, unlike :func:`load_intakes`: an intake is cited from a trial and shown in a set, and
    nothing outside this module resolves one on its own -- `trial_service` answers `evidence-unknown`
    from the manifest rather than by reading the record, precisely so it need not import a sibling
    service. Kept as the single-record spelling both `add_evidence` and :func:`load_intakes` read
    through, so "what does this session say about this item" has one answer.

    Raises :class:`WorkbenchError`: `evidence-unknown` when this session tracks no such intake, and
    `evidence-invalid` / `evidence-session-mismatch` per
    :func:`session_comparisons._read_intake_document`.
    """
    if not session_manifest._tracks_evidence(layout, intake_id):
        raise WorkbenchError(
            code="evidence-unknown",
            message=(
                f"this session records no evidence intake with the id {intake_id!r}. Evidence is "
                "recorded by `session evidence-add`, which mints the id every later citation names "
                "it by"
            ),
            location="intake_id",
        )
    return session_comparisons._read_intake_document(
        layout, assessment_session._evidence_object_name(intake_id)
    )


def _intakes_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every intake that could be read, and one refusal per record that could not, or that the session
    recorded and no longer tracks.

    The collecting spelling underneath :func:`load_intakes`, and the exact counterpart of
    `trial_records.load_trials_with_failures` and
    `session_declarations._declarations_with_failures`. It exists because a read **view** promises
    an assessor the parts of a damaged session that survived: reporting one unreadable record
    instead of the eleven intact ones beside it would hide the evidence the session actually holds.

    Failures come back in tracked-object order, each carrying whatever
    :func:`session_comparisons._read_intake_document` raised -- `evidence-invalid`,
    `evidence-session-mismatch`, `content-hash-mismatch`, `object-unreadable` and `unknown-object` -- so no view has to invent a
    code for a condition the reader already names. Not `missing-tracked-object`: that code is minted
    only by `session_inspection._tracked_object_issues`, which walks the tracked names rather than
    reading a document.
    """
    intakes: list[dict] = []
    failures: list[WorkbenchError] = []
    for name in sorted(layout.objects):
        if not assessment_session._is_evidence_object_name(name):
            continue
        try:
            intakes.append(session_comparisons._read_intake_document(layout, name))
        except WorkbenchError as exc:
            failures.append(exc)
    failures.extend(
        session_manifest._lost_records(
            layout, assessment_session._is_evidence_object_name, code="evidence-invalid"
        )
    )
    return intakes, failures


def load_intakes(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every evidence-intake record this session tracks, in tracked-object order.

    Each one read through :func:`session_comparisons._read_intake_document`, so the set is
    re-validated and session-checked exactly as one intake is: a reader over many documents that trusted them because
    it read them in bulk would be a second, weaker rule for the same content.

    Takes a loaded layout rather than a root, like `trial_records.load_trials` and
    `intake_service.load_profile`: its callers already hold one, loaded inside whatever lock they
    took, and a reader that re-loaded would be reading a session its caller has not locked.

    Ordered by tracked-object name, which is `evidence-` + the minted id -- arbitrary but *stable*,
    so two reads of an unchanged session report the same sequence. Intakes carry `recorded_at` and a
    caller wanting chronology sorts by it; this reader imposes none, because a timestamp read out of
    untrusted content is not an ordering key a reader may rely on. The copied bytes are tracked
    under the same category and prefix and are excluded by
    :func:`assessment_session._is_evidence_object_name`, which is where that distinction lives.

    **Nothing in this milestone calls it.** Every production path through here reports a view, and a
    view goes through :func:`_intakes_with_failures` so a damaged session still shows the items that
    survived. This is the public, all-or-nothing surface a *resolver* takes -- M3A-2b's checkpoint
    reader, which resolves a claim's cited evidence and for which a set silently missing the one
    record it needed would be worse than a refusal -- and it is declared and pinned by name now, in
    the milestone that mints the records, exactly as `trial_records.load_trials` is.

    Raises :class:`WorkbenchError` on the first document it cannot read, naming that document, and
    is built on :func:`_intakes_with_failures` so both answers come from one traversal rather than
    from two readers that could drift.
    """
    intakes, failures = _intakes_with_failures(layout)
    if failures:
        raise failures[0]
    return intakes


def _superseding_map(intakes: Sequence[Mapping[str, Any]]) -> dict[str, Optional[str]]:
    """`{intake_id: the id of the record that supersedes it, or None}`, over the whole session.

    Derived and never stored, for the reason the module docstring gives about every derived fact
    here: supersession is a statement one record makes about *another*, so the superseded record
    cannot carry it -- it was written before the correction existed, and nothing rewrites an intake.

    Computed over **every** intake this session holds rather than over whatever subset a view is
    reporting: `evidence-show --trial` narrows what is shown, and an item shown as current because
    the record correcting it was filtered out would be the one reading that must never happen.

    The **first** superseding record in tracked-object order wins when two name the same target.
    Two corrections of one item is not a state any supported sequence produces -- an assessor
    correcting a correction supersedes the correction -- and picking arbitrarily but *stably* keeps
    two reads of an unchanged session identical, which reporting a set here would not.
    """
    superseded: dict[str, Optional[str]] = {intake["intake_id"]: None for intake in intakes}
    for intake in intakes:
        target = intake.get("supersedes")
        if target in superseded and superseded[target] is None:
            superseded[target] = intake["intake_id"]
    return superseded


def _replaced_intakes(intakes: Sequence[Mapping[str, Any]], *, verified: set[str]) -> set[str]:
    """The ids of every one of `intakes` that one whose stored bytes are `verified` supersedes,
    directly or through other corrections. `intakes` are records or their summaries.

    Damage to such an item hides nothing: it is corrected, and its correction can be read. An item
    superseded only by damaged ones is not here, since nothing readable stands in its place.
    """
    targets = {intake["intake_id"]: intake.get("supersedes") for intake in intakes}
    replaced: set[str] = set()
    for intake_id in verified:
        target = targets.get(intake_id)
        while target in targets and target not in replaced:
            replaced.add(cast(str, target))  # a key of `targets`
            target = targets[target]
    return replaced


def _corrected_files(
    layout: session_manifest.SessionLayout, evidence: Sequence[Mapping[str, Any]]
) -> set[str]:
    """The slots of the stored files that may be damaged or missing, because a verified item
    supersedes the one of `evidence` (summaries) they belong to.

    Not those of an intake a comparison filed: it still has to prove that comparison.
    """
    unverified = admissibility.REASON_INTEGRITY_UNVERIFIED
    replaced = _replaced_intakes(
        evidence,
        verified={
            item["intake_id"]
            for item in evidence
            if unverified not in item["admissibility"]["reasons"]
        },
    )
    return {
        item["object"]
        for item in evidence
        if item["intake_id"] in replaced
        and assessment_session._evidence_object_name(item["intake_id"])
        not in layout.history.compared
    }


def _file_remedy(layout: session_manifest.SessionLayout, name: str) -> str:
    """What can be done about the damaged or missing stored file tracked as `name`."""
    slot = name.removesuffix(assessment_session._BYTES_OBJECT_SUFFIX)
    restore = "Put the original file back, or assess in a new session against the same frozen plan"
    if not assessment_session._is_evidence_object_name(slot):
        return restore
    if slot in layout.history.compared:
        return f"This file proves a comparison, so superseding the item is no remedy. {restore}"
    if layout.status != assessment_session.OPEN_STATUS:
        return restore
    intake_id = slot.removeprefix(assessment_session._EVIDENCE_OBJECT_PREFIX)
    return (
        "Put the original file back or, before the session is closed, run `xavet session "
        f"evidence-add --supersedes {intake_id}` with a good copy and record again each checkpoint "
        "that cites the item"
    )


def _stored_file_issue(
    layout: session_manifest.SessionLayout, name: str, recorded: Optional[str]
) -> Optional[Issue]:
    """Why the stored file tracked as `name` is not the bytes its record names (`recorded`, `None`
    when no readable record names it), with what can be done about it."""
    try:
        found = storage.bytes_digest(storage.read_file_object(layout.path_for(name)))
    except WorkbenchError as exc:
        code, message, location = exc.code, exc.issue.message, exc.issue.location
    else:
        if recorded in (None, found):
            return None
        code, location = "content-hash-mismatch", f"objects.{name}"
        message = (
            f"the file tracked as {name!r} hashes to {found}, and the record it was stored for names "
            f"{recorded}: the session was changed outside the workbench"
        )
    return _issue(code, f"{message}. {_file_remedy(layout, name)}", location)


def _classified_intakes(
    layout: session_manifest.SessionLayout,
    *,
    trials: Sequence[Mapping[str, Any]],
) -> tuple[list[admissibility.EvidenceItem], dict[str, Optional[str]], list[WorkbenchError]]:
    """Every readable intake, each with the admissibility derived for it *at this read*.

    The one place the two service-computed facts are gathered: `integrity_verified` re-hashes the
    stored bytes through `storage.read_file_object`, which never returns unverified bytes, and
    `collector_registered` asks the frozen register. Neither is reachable from the pure module, and
    neither is stored anywhere -- which is the whole point: the next read derives the verdict again,
    from whatever is true then.

    `trials` is handed in rather than read here so a caller reporting trial-read failures reports
    them **once**. An item whose `binding.trial_ref` names a trial not in that sequence is
    classified with `trial=None`, which the pure module turns into a `trial-unresolved` reason -- a
    demotion and an exclusion from the claim, never an exception.

    A register this session cannot produce is treated as an empty one **and reported**. Not raised
    over: a read-only view must be able to report a damaged session, and the two verbs that reach
    this reader are the ones an assessor runs *because* something is wrong. But every collector is
    then `collector-unregistered`, and a view that showed only that would restate one session-level
    failure as a false per-item fact about each of them -- so the refusal joins `failures`, and
    joins it **once**, because the register is one document and not one per item.

    It is read at all only when there is an item to classify. The register is read here for exactly
    one purpose -- `collector_registered` -- so a session holding no evidence has nothing this read
    could have got wrong, and reporting its register would be this reader answering a question
    nobody asked it (`get_session_view` reads and reports the register itself).
    """
    intakes, failures = _intakes_with_failures(layout)
    superseded = _superseding_map(intakes)

    by_id = {
        trial["trial_id"]: trial
        for trial in trials
        if isinstance(trial, Mapping) and isinstance(trial.get("trial_id"), str)
    }

    register: Mapping[str, Any] = {}
    if intakes:
        try:
            register = participant_register.load_participant_register(layout)
        except WorkbenchError as exc:
            failures.append(exc)

    entries = [
        admissibility.EvidenceItem(
            intake_id=intake["intake_id"],
            intake=intake,
            admissibility=_derive_admissibility(
                layout,
                intake,
                trial=by_id.get(intake["binding"].get("trial_ref")),
                register=register,
            ),
        )
        for intake in intakes
    ]
    return entries, superseded, failures


def _intake_summary(entry: admissibility.EvidenceItem, superseded_by: Optional[str]) -> dict:
    """One intake as the read views report it: the recorded facts, plus the two derived ones.

    Projected rather than handed over whole for `trial_records._trial_summary`'s reason, and flat
    for one more: `session validate`'s `evidence_admissible` and `evidence-show`'s items are the
    same facts at two granularities, and two shapes for one record would be two things to keep in
    agreement.

    `admissibility` and `superseded_by` are the derived pair. Neither is a field of the committed
    document -- the schema declares no place for either -- and both are recomputed here from the
    session as it stands.
    """
    intake = entry.intake
    reference = intake["reference"]
    return {
        "intake_id": entry.intake_id,
        "kind": reference["kind"],
        "source": intake["source"],
        # Present and `None` on an item that carries none, so the key that says how complete an
        # item is does not appear only on the items that answered.
        "completeness": intake.get("completeness"),
        "locator": reference["locator"],
        "hash": reference["hash"],
        "collected_by": reference["collected_by"],
        "collected_at": reference["collected_at"],
        "object": intake["object"],
        "binding": dict(intake["binding"]),
        "recorded_by": intake["recorded_by"],
        "recorded_at": intake["recorded_at"],
        "supersedes": intake.get("supersedes"),
        "superseded_by": superseded_by,
        "admissibility": _admissibility_data(entry.admissibility),
    }


def evidence_summaries(
    layout: session_manifest.SessionLayout,
    *,
    trials: Sequence[Mapping[str, Any]],
) -> tuple[list[dict], list[WorkbenchError]]:
    """Every intake this session holds, summarized with its derived admissibility, beside one
    refusal per document that could not be read -- each unreadable intake record, and the frozen
    register when that is what failed, since without it every collector is demoted to
    `collector-unregistered` for a reason that is the session's and not the collector's.

    What `session show` and `session validate` report over (Task 14) and what
    :func:`get_evidence_view` reports beside its conflicts. Takes a loaded layout and the trials
    already read, like every other reader in this package: its callers hold both, and a reader that
    re-loaded would be reading a session its caller has not locked -- or reading the trials twice
    and reporting one damaged trial as two issues.
    """
    entries, superseded, failures = _classified_intakes(layout, trials=trials)
    return (
        [_intake_summary(entry, superseded[entry.intake_id]) for entry in entries],
        failures,
    )


def _conflicts(
    entries: Sequence[admissibility.EvidenceItem],
    superseded: Mapping[str, Optional[str]],
) -> list[dict]:
    """The unresolved conflicts the precedence rules find, one entry per `(trial_ref, claim_type)`.

    Grouped by trial because precedence is claim-relative *within* a binding: items bound to
    different trials are statements about different attempts, and the roadmap's second cross-cutting
    rule -- binding is a precondition, not a tiebreak -- means they never contradict one another.
    Trial-less items (gate evidence, and artifacts handed over outside any trial) form their own
    group under a `trial_ref` of `None`, for the same reason.

    Superseded items are dropped before the grouping. `precedence` drops them too, from the set it
    is handed -- but a correction may itself be trial-less while the item it corrects is bound, and
    then the two are in different groups and only the session-wide map above knows.

    Only `unresolved` groups are reported. A group with a governing item has an answer, and
    `evidence-show` reports admissibility per item; what an assessor cannot get from anywhere else
    is *where the rules decline to choose*, which is what M3A-2b turns into a `Blocked` checkpoint
    and a recorded resolution.

    **This is the rules-only answer, and it stays the rules-only answer** -- `admissibility.
    precedence`, never `precedence_with_resolutions`. `checkpoint-show` reports the resolution-aware
    one, and the two therefore differ on a pair some checkpoint has settled: that divergence is the
    design, not a gap, and M3A-2b's plan states the opposite by mistake (see its amendment of
    2026-09-05). A recorded resolution is not a free-floating ruling about two intakes. It names one
    checkpoint, and `record_resolution` verifies a `subject-mismatch` basis against **that
    checkpoint's** `subject_artifact_digest` -- exactly one of the pair must bind the state that
    checkpoint's claim is about. `checkpoint_rules` refuses a citation from any other checkpoint
    (`resolution-checkpoint-mismatch`) for precisely that reason. This sweep has no checkpoint and
    no claim subject: it walks every intake of every trial. Applying a resolution here would carry
    a verdict about one claim's subject onto every claim over the same two items -- the transplant
    that refusal exists to forbid, made session-wide.

    So the two views answer two different questions, and each answers its own honestly:
    `evidence-show` says *the rules find these two items in conflict*, `checkpoint-show` says *this
    recorded outcome rests on a base with these conflicts still standing*. One rule, one pure
    spelling of it (`admissibility._precedence`), two callers supplying two different sets of facts
    -- which is the same shape as the item sets differing, not a second implementation.
    """
    groups: dict[Optional[str], list[admissibility.EvidenceItem]] = {}
    for entry in entries:
        if superseded.get(entry.intake_id) is not None:
            continue
        trial_ref = entry.intake["binding"].get("trial_ref")
        groups.setdefault(trial_ref, []).append(entry)

    conflicts: list[dict] = []
    for trial_ref, group in groups.items():
        for claim_type in sorted(admissibility.CLAIM_TYPES):
            verdict = admissibility.precedence(claim_type=claim_type, items=group)
            if not verdict.unresolved:
                continue
            conflicts.append(
                {
                    "trial_ref": trial_ref,
                    "claim_type": claim_type,
                    # Pairs rather than a flat set: which two items disagree is the fact an
                    # assessor resolves, and a set of four ids over two independent disagreements
                    # would be one conflict where there are two.
                    "unresolved": [list(pair) for pair in verdict.unresolved],
                }
            )
    return conflicts


def get_evidence_view(root: Union[str, Path], *, trial_ref: Optional[str] = None) -> Result:
    """What this session holds as evidence, with admissibility derived and conflicts named.

    **A pure read.** Takes no lock and writes nothing -- not even the transient lock file -- exactly
    as `session_view_service.validate_session` and `get_session_view` do, and for their reason: a
    view that mutated what it inspected could not be run against a session an operation is holding,
    and would be the one tool an assessor could not reach for when something is wrong.

    `data` is `{session, evidence, conflicts}`. Each evidence item carries its **derived**
    admissibility and its `superseded_by` (or `None`); `conflicts` carries one entry per
    `(trial_ref, claim_type)` whose precedence result is unresolved, naming the intake ids that
    disagree. **Nothing here decides anything**, and this milestone is the one that makes the
    distinction real rather than vacuous: a claim belongs to a checkpoint, checkpoints now exist,
    and it is `checkpoint_service.record_checkpoint` that judges one -- over the evidence *that
    record* cites, for *its* claim type, with *its* resolutions, and refusing `Pass` over a standing
    conflict. This view cites no checkpoint and applies no resolution (`_covering_loser` matches on
    basis, claim type and pair, and a `subject-mismatch` ruling means what it means only against one
    checkpoint's `subject_artifact_digest`), so what it shows is what the rules say about the
    session's intakes as a set -- never a verdict about any control point.

    `trial_ref` narrows the items to one trial's. An id this session tracks no trial for is
    `trial-unknown` rather than an empty list, because an assessor who mistyped an id and was shown
    nothing would read it as "this trial has no evidence". The question is asked of the manifest, as
    `trial_service._check_evidence_refs` asks it: a trial whose *document* is damaged still filters,
    and its damage is reported as an issue beside the answer.

    A trial or an intake that cannot be read is reported as an issue **beside** whatever could be,
    never instead of it -- `get_session_view`'s rule, per document rather than per set. So is the
    frozen register: the items are still classified against an empty one, and the single issue
    saying why is what keeps `collector-unregistered` on every item from reading as a fact about
    every collector.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        layout = session_manifest._load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()

    if trial_ref is not None:
        if not session_manifest._tracks_trial(layout, trial_ref):
            return Result.failure(
                _issue(
                    "trial-unknown",
                    f"this session tracks no trial with the id {trial_ref!r}, so there is no "
                    "trial to show the evidence of. A trial is recorded by `session trial-start`, "
                    "which mints the id every later verb and filter names it by",
                    location="trial_id",
                )
            )

    issues: list[Issue] = []

    try:
        trials, trial_failures = trial_records.load_trials_with_failures(layout)
    except WorkbenchError as exc:  # pragma: no cover - the reader collects per document
        # Kept although `load_trials_with_failures` collects per document and cannot currently
        # propagate: this module's contract is that every public function returns a `Result` and
        # does not raise, and the three lines that keep that true are cheaper than the exit-3
        # traceback a refusal added one layer down would otherwise produce. `validate_session`
        # keeps the same guard around `verify_plan_binding`, for the same reason.
        trials, trial_failures = [], [exc]
    issues.extend(failure.issue for failure in trial_failures)

    entries, superseded, failures = _classified_intakes(layout, trials=trials)
    issues.extend(failure.issue for failure in failures)

    if trial_ref is not None:
        entries = [
            entry for entry in entries if entry.intake["binding"].get("trial_ref") == trial_ref
        ]

    return Result(
        data={
            "session": session_manifest.session_descriptor(layout),
            "evidence": [_intake_summary(entry, superseded[entry.intake_id]) for entry in entries],
            "conflicts": _conflicts(entries, superseded),
        },
        issues=tuple(issues),
    )
