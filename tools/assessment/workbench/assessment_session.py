"""The assessment session's vocabulary, and the names its records are filed under (M3A-1).

An M2Da workspace is where an assessment is **planned**, and it ends at `plan freeze`: a published
`frozen/` bundle, one atomic rename, a terminal status, and four mutating verbs that from then on
refuse with `workspace-frozen`. That terminality is the point -- it is what makes the plan of record
a plan of record. An assessment *session* is where the assessment is **conducted**, and it is
nothing but mutation: participants declared, instructions followed, trials attempted, evidence
collected, checkpoints recorded. The two cannot share a root without one of them losing the property
that justifies it, so a session is its own root, with a lifecycle of its own.

This module says what the words of that lifecycle are, and reads nothing from a session:

- **the constants**: the statuses, the schema names, the identifier prefixes, the directories, and
  the operation types the commits are tagged with;
- **the object names**: how the manifest entry of each record kind is composed, and how it is
  recognized again (`*_object_name` and `_is_*_object_name`);
- **the closed sets** that come from `catalog/vocabulary.yaml`, such as :func:`declaration_kinds`;
- **the session-level issue**: :func:`_issue` and :func:`_invalid`, which name the session's own
  manifest as the location.

It is the bottom of the session stack and imports no other session module. The readers sit above it,
one module per question: `session_manifest`, `bound_plan`, `participant_register`,
`session_declarations`, `session_comparisons` and `published_report`. The services sit above those.

**The module is named for its schema, not for the concept.** `workbench/protocol/session.py` already
exists and is M2Db-1's *stdio-protocol* session -- an entirely unrelated notion of "session" -- so a
`workbench/session.py` here would put two different meanings of the word one import apart.
"""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from tools.assessment.catalog import render
from tools.assessment.workbench.errors import (
    Issue,
    WorkbenchError,
)

#: The manifest that governs a session root.
SESSION_MANIFEST_NAME = "session.yaml"

#: The manifest format version this workbench *writes*.
SESSION_VERSION = 1

#: The manifest format versions this workbench can *read*. Kept separate from
#: :data:`SESSION_VERSION` for the reason `workspace.py` keeps its own pair separate: a later format
#: bump must be able to stay backward-compatible, and `SessionLayout.to_manifest` writes back the
#: version it was loaded under rather than this constant.
SUPPORTED_SESSION_VERSIONS = frozenset({SESSION_VERSION})

#: The `schemas/` document a session manifest is validated against.
SESSION_SCHEMA_NAME = "assessment-session"

#: A session's lifecycle, in order, and closed. Python-side rather than a schema `enum` (the
#: repo-wide convention forbids `enum` in `schemas/*.json`) and not a `vocabulary.yaml` concept
#: either: a *workbench* lifecycle status is not an assessment term.
#:
#: - `new` -- `session init` has bound a plan. Nothing is declared.
#: - `declaring` -- at least one participant or declaration is recorded; both verbs stay available.
#: - `open` -- `session open --confirm` succeeded. The participant register, the declarations and
#:   the plan binding are immutable from here, and recording (M3A-2) may begin.
#: - `closed` -- `session close --confirm` succeeded, which it refuses until the input checkpoint is
#:   closed, no trial is still `in-progress` and every control point of every attempted test case
#:   has a checkpoint record. Added by M3A-2b, exactly as M3A-1 said it would be: *"a session closes
#:   when its checkpoints are complete and no checkpoint exists yet, so declaring that status now
#:   would be a contract asserting a transition nothing can perform"*. The checkpoints exist now, so
#:   the transition does.
#:
#: `closed` is **terminal**, as `frozen` is for a workspace: every recording verb refuses it with
#: `session-closed`, `open` refuses it, and both declaring-phase verbs refuse it. There is no
#: re-opening -- the remedy for a session closed in error is a new session against the same frozen
#: plan, which is the same answer a mistakenly frozen workspace gets and for the same reason. Every
#: *read* surface keeps working: a closed session is a record to read, and `repair` in particular
#: must survive it, because a crash between the manifest replace and the audit append can happen on
#: the closing commit like any other.
INITIAL_STATUS = "new"
DECLARING_STATUS = "declaring"
OPEN_STATUS = "open"
CLOSED_STATUS = "closed"
STATUS_VALUES = frozenset({INITIAL_STATUS, DECLARING_STATUS, OPEN_STATUS, CLOSED_STATUS})

#: The same four in the order a session passes through them. It never goes back.
_PHASES = (INITIAL_STATUS, DECLARING_STATUS, OPEN_STATUS, CLOSED_STATUS)

#: One trial-execution record's lifecycle, and closed. Python-side rather than a schema `enum` for
#: the two reasons `trial-execution-record.schema.json`'s own `status` description gives: the
#: repo-wide convention forbids `enum` in `schemas/*.json`, and `assessment-session.schema.json`
#: already answered this exact question for a lifecycle status the same way. Enforced on every read
#: of a trial document, so a record that reached disk by any other route is `trial-invalid` rather
#: than readable.
#:
#: - `in-progress` -- `session trial-start` recorded the attempt; `trial-action` may append to it.
#: - `closed` -- `session trial-close --confirm` succeeded. Terminal for that trial: a further
#:   `trial-action` or a second `trial-close` is refused as `trial-closed`.
#:
#: There is deliberately no `abandoned`. A trial that went nowhere is closed with its deviations
#: recorded, which is a truer statement about an assessment than a status that erases it. And these
#: are not `test_status` values (`Pass`/`Fail`/`Blocked`/`N/A`): that vocabulary belongs to the
#: checkpoint a trial feeds (M3A-2b), and a trial record deliberately carries no verdict.
TRIAL_IN_PROGRESS_STATUS = "in-progress"
TRIAL_CLOSED_STATUS = "closed"
TRIAL_STATUS_VALUES = frozenset({TRIAL_IN_PROGRESS_STATUS, TRIAL_CLOSED_STATUS})

#: One input-checkpoint record's lifecycle, and closed. Python-side for the two reasons
#: :data:`TRIAL_STATUS_VALUES` and :data:`STATUS_VALUES` both give: the repo-wide convention forbids
#: `enum` in `schemas/*.json`, and a *workbench* lifecycle status is not an assessment term, so it
#: does not belong in `catalog/vocabulary.yaml` either. Enforced on every read of an
#: input-checkpoint document, so a record that reached disk by any other route is refused rather
#: than readable.
#:
#: - `in-progress` -- `session input-checkpoint-start` seeded one entry per selected fact of the
#:   bound `reference_input_manifest`; `input-fact` fills them one at a time.
#: - `closed` -- `session input-checkpoint-close` succeeded, which it refuses while any seeded fact
#:   is unrecorded. Terminal for that checkpoint: a further `input-fact` is refused as
#:   `input-checkpoint-closed`.
#:
#: There is deliberately no third state. A checkpoint that must be re-run is a **new** record
#: carrying `supersedes`, never a reopening of this one, because nothing here is ever deleted and an
#: earlier audit entry names the bytes of the record it supersedes -- the grain `evidence-add
#: --supersedes` and `declare` already follow. And these are not `input_checkpoint_state` values
#: (`exact`/`accepted-lossy`/`missing`/`uninspectable`): that vocabulary describes one *fact* of the
#: inventory, while this describes the inventory.
INPUT_CHECKPOINT_IN_PROGRESS_STATUS = "in-progress"
INPUT_CHECKPOINT_CLOSED_STATUS = "closed"
INPUT_CHECKPOINT_STATUS_VALUES = frozenset(
    {INPUT_CHECKPOINT_IN_PROGRESS_STATUS, INPUT_CHECKPOINT_CLOSED_STATUS}
)

#: The directories `session init` creates. No `frozen/` -- a session publishes no bundle -- and no
#: `generated/` -- a session generates nothing, it records.
#:
#: M3A-2a Task 8 added `trials/` and `evidence/`, the two categories the recording phase writes
#: under. A session created by M3A-1's code has neither, and that is deliberately **not** an issue:
#: a session that has recorded nothing needs neither directory, `storage.write_content_addressed_
#: object` creates the one it is handed, and `session validate` already reports a missing directory
#: the only way it can matter -- as `missing-tracked-object`, when a tracked object claims to live
#: in it.
#: M3A-2b Task 2 added the remaining three, all at once and here rather than in whichever service
#: happens to write each first: `checkpoints/` (both checkpoint kinds), `resolutions/` and `gates/`.
#: A category invented ad hoc in a service is a storage layout with as many spellings as it has
#: writers, and the four checkpoint services write into three of these while `session_view_service`
#: reads all of them. M3C adds `comparisons/` on the same rule. `audit` stays last, as it has since
#: M3A-1.
SESSION_SUBDIRECTORIES = (
    "participants",
    "declarations",
    "trials",
    "evidence",
    "checkpoints",
    "resolutions",
    "gates",
    "comparisons",
    "audit",
)

#: The category directories tracked objects are written under, by the service that writes them.
PARTICIPANTS_CATEGORY = "participants"
DECLARATIONS_CATEGORY = "declarations"
TRIALS_CATEGORY = "trials"
EVIDENCE_CATEGORY = "evidence"

#: The two checkpoint kinds share one category on purpose: both are checkpoints, and a reader
#: looking for "the checkpoints of this session" should find them in one directory rather than
#: having to know which of two the record they want was filed under. What tells them apart is the
#: identifier namespace their object names carry -- `icp-` for the session's one manifest-backed
#: input checkpoint, `chk-` for a procedural control-point outcome -- which the two prefixes already
#: make impossible to confuse.
#:
#: **One name for one directory.** M3A-2b's Task 2 declared a second constant beside this one
#: (`INPUT_CHECKPOINTS_CATEGORY`) so that a later split of the storage could find the callers that
#: meant the other kind. It has been removed: the two held the same string, so a call site that
#: picked the wrong one was undetectable by any test and by the type system alike -- a rule spelled
#: twice with nothing holding the two spellings equal, which is the failure mode the second name was
#: meant to prevent. If the storage is ever split, what finds the callers is the object-name prefix
#: each already composes (`_input_checkpoint_object_name` / `_checkpoint_object_name`), which is a
#: distinction the code can actually check.
CHECKPOINTS_CATEGORY = "checkpoints"

#: One evidence-resolution record's category, and one gate-execution record's.
RESOLUTIONS_CATEGORY = "resolutions"
GATES_CATEGORY = "gates"

#: One comparison record's category (M3C).
COMPARISONS_CATEGORY = "comparisons"

#: Prefix of every minted session id. The id is a UUID4 hex: unique, never ordered or parsed, the
#: same discipline `commit.OPERATION_ID_PREFIX` and `plan_service.REVIEW_ID_PREFIX` follow.
SESSION_ID_PREFIX = "ses-"

#: The tracked object holding the frozen participant register.
PARTICIPANT_REGISTER_OBJECT_NAME = "participant_register"

#: The schema that register is validated against, and the prefix of its identifier.
PARTICIPANT_REGISTER_SCHEMA_NAME = "participant-register"
REGISTER_ID_PREFIX = "reg-"

#: The schema one developer declaration is validated against, and the prefix of its identifier.
SESSION_DECLARATION_SCHEMA_NAME = "session-declaration"
DECLARATION_ID_PREFIX = "dec-"

#: The schema one trial-execution record is validated against, and the prefix of its identifier.
#: Validated on write *and* on every read, so a document that reached disk by any other route is
#: `trial-invalid` rather than readable.
TRIAL_RECORD_SCHEMA_NAME = "trial-execution-record"
TRIAL_ID_PREFIX = "tri-"

#: The schema one evidence-intake record is validated against, and the prefix of its identifier.
#: The identifier is minted once and written into *both* `intake_id` and the wrapped M1
#: `reference.id`: two identifiers for one record would mean a later citation naming whichever half
#: was nearest.
EVIDENCE_INTAKE_SCHEMA_NAME = "evidence-intake-record"
EVIDENCE_ID_PREFIX = "evi-"

#: The schema one input-checkpoint record is validated against, and the prefix of its identifier.
#: Validated on write *and* on every read, as the trial record is, so a document that reached disk
#: by any other route is refused rather than readable.
#:
#: `icp-` is its own namespace, deliberately not `chk-`: `chk-` is the prefix M3A-2a already pinned
#: in `trial-execution-record.schema.json`'s `checkpoint_refs` and
#: `evidence-intake-record.schema.json`'s `binding.checkpoint_ref`, and both mean *"the control-point
#: outcome this trial reached / this evidence was collected for"*. A trial pointing at the input
#: checkpoint would be meaningless -- there is one per session and it is about the manifest rather
#: than about any trial -- and sharing one namespace would make that meaningless reference
#: *representable*. Separate prefixes make it unrepresentable, which is the cheaper guarantee.
INPUT_CHECKPOINT_SCHEMA_NAME = "input-checkpoint-record"
INPUT_CHECKPOINT_ID_PREFIX = "icp-"

#: The schema one *procedural* checkpoint record is validated against -- the recorded operator
#: result for one control point of one test case of one trial -- and the prefix of its identifier.
#: Validated on write *and* on every read, as the trial and input-checkpoint records are.
#:
#: `chk-` is **inherited rather than chosen**: M3A-2a fixed exactly this prefix in
#: `trial-execution-record.schema.json`'s `checkpoint_refs` and
#: `evidence-intake-record.schema.json`'s `binding.checkpoint_ref`, both of which mean *"the
#: control-point outcome this trial reached / this evidence was collected for"*, and both of which
#: were written existence-unchecked precisely so this milestone would adopt the prefix instead of
#: minting a second one. Those two references become existence-checked against records of this kind
#: and nothing else, which is what :func:`session_manifest._tracks_checkpoint` answers.
CHECKPOINT_RECORD_SCHEMA_NAME = "checkpoint-record"
CHECKPOINT_ID_PREFIX = "chk-"

#: M1's frozen operator-checkpoint schema, which the record above carries **whole** under
#: `checkpoint`. Named here because the recording service validates the embedded document against it
#: *before* wrapping it -- so a wrapper that validates cannot hide a frozen half nobody checked --
#: and a service reaching for a schema by a bare string literal would be the second place that name
#: is written down.
OPERATOR_CHECKPOINT_SCHEMA_NAME = "operator-checkpoint"

#: The schema one evidence-resolution record is validated against, and the prefix of its identifier.
#: Validated on write *and* on every read, as every other record kind here is.
#:
#: `res-` is **inherited rather than chosen**, exactly as `chk-` was:
#: `checkpoint-record.schema.json` fixed this pattern in its `resolution_refs` one task before the
#: record itself was authored, because the citation is written before the record it resolves to
#: exists and narrowing the citation afterwards would be a change to a schema frozen at Release 0.1.
RESOLUTION_SCHEMA_NAME = "evidence-resolution-record"
RESOLUTION_ID_PREFIX = "res-"

#: The schema one gate-execution record is validated against, and the prefix of its identifier.
#: `gob-` is its own namespace beside `chk-`, `icp-` and `res-`: a gate determination is neither a
#: control-point outcome nor a conflict resolution, and no citation written for one record kind may
#: name another.
GATE_RECORD_SCHEMA_NAME = "gate-execution-record"
GATE_RECORD_ID_PREFIX = "gob-"

#: And M1's frozen gate-observation schema, which the record above carries **whole** under
#: `observation`. Named here for :data:`OPERATOR_CHECKPOINT_SCHEMA_NAME`'s reason and beside it: the
#: recording service validates what `gates.to_observation` emitted against this schema *before*
#: wrapping it, so a wrapper that validates cannot hide a frozen half nobody checked, and a service
#: reaching for a schema by a bare string literal would be the second place that name is written
#: down.
GATE_OBSERVATION_SCHEMA_NAME = "gate-observation"

#: The schema one comparison record is validated against, on write and on every read, and the prefix
#: of its identifier (M3C). The record carries the comparator's result document whole.
COMPARISON_SCHEMA_NAME = "comparison-record"
COMPARISON_ID_PREFIX = "cmp-"

#: The deterministic check a bound test case names when the architecture oracle decides it: the
#: comparator's own `CAPABILITY_ID`, restated so that loading a session does not load the comparator.
#: `test_comparison_service.py` holds the two equal.
COMPARISON_CAPABILITY_ID = "architecture-graph-diff"

#: The one kind of test case whose expected side is the reference itself. A `mutation` case changes
#: the expected graph, which the comparator re-derives from the reference and cannot mutate.
COMPARABLE_INPUT_CLASS = "normal"
TRANSFORMATION_PREFIX = "transformation: "
IDENTITY_TRANSFORMATION = "identity"

#: Where `session report --publish` puts the report, and what it puts there (M3C). **Not** one of
#: :data:`SESSION_SUBDIRECTORIES`: the bundle arrives by one `os.rename`, so nothing may create the
#: path first. The manifest tracks the record, which states the digests of the other two files;
#: these names carry none.
REPORT_DIRECTORY_NAME = "report"
REPORT_DOCUMENT_NAME = "assessment-report.json"
REPORT_MARKDOWN_NAME = "assessment-report.md"
REPORT_RECORD_NAME = "report-record.json"
REPORT_RECORD_OBJECT_NAME = "report_record"
REPORT_RECORD_PATH = f"{REPORT_DIRECTORY_NAME}/{REPORT_RECORD_NAME}"
REPORT_ID_PREFIX = "rpt-"
REPORT_SCHEMA_NAME = "assessment-report"
REPORT_RECORD_SCHEMA_NAME = "report-record"
REPORT_PUBLISHED_STATUS = "published"

#: The object-name prefix one trial document is tracked under. Composed once, here, for the reason
#: :data:`_KEYED_DECLARATION_OBJECT_PREFIX` is: a naming rule spelled twice is a rule that can be
#: changed in one place only. The whole `trial_id` is carried rather than a slug of it -- a minted
#: `tri-` + 32 hex identifier already satisfies `storage`'s object-name rule without hashing, so
#: nothing is gained by shortening it and a reader of the manifest can name the trial directly.
_TRIAL_OBJECT_PREFIX = "trial-"

#: And one evidence-intake record's, on the identical rule. Declared here beside the trial's rather
#: than in `evidence_service`, because **two** services read it: `evidence_service` writes the intake
#: under this name, and `trial_service.record_action` resolves an `--evidence` id by asking whether
#: this session tracks the slot -- which is the whole of `evidence-unknown`. A naming rule more than
#: one service reads belongs to the module both depend on, which is M3A-2a Task 1's rule, and it is
#: also what keeps `trial_service` from importing a sibling service to ask a question about a name.
_EVIDENCE_OBJECT_PREFIX = "evidence-"

#: And the object-name prefix of the `checkpoints/` category, shared by **both** checkpoint kinds on
#: the same rule. One prefix rather than two, because the identifier that follows it already carries
#: the distinction: `checkpoint-icp-...` is the session's one manifest-backed input checkpoint and
#: `checkpoint-chk-...` is one procedural control-point outcome, and each kind's recognizer composes
#: the prefix with its own :data:`INPUT_CHECKPOINT_ID_PREFIX` / checkpoint id prefix rather than
#: testing this one alone -- so a reader over input checkpoints is never handed a procedural record,
#: which is the failure the recognizers exist to prevent.
_CHECKPOINT_OBJECT_PREFIX = "checkpoint-"

#: And one evidence-resolution record's, and one gate-execution record's. Each kind gets its own
#: prefix here rather than a shared one, which is the *same* rule the checkpoints follow rather than
#: a different one: the object prefix names the category, and these two have a category each
#: (`resolutions/`, `gates/`) where the two checkpoint kinds share `checkpoints/`. Declared at the
#: bottom of the stack beside the trial's and the intake's for the reason `_EVIDENCE_OBJECT_PREFIX`
#: states -- a naming rule more than one service reads belongs to the module they all depend on, and
#: that is what keeps `evidence_service` from importing `checkpoint_service` to ask a question about
#: a name.
_RESOLUTION_OBJECT_PREFIX = "resolution-"
_GATE_RECORD_OBJECT_PREFIX = "gate-"

#: And one comparison record's, on the same rule.
_COMPARISON_OBJECT_PREFIX = "comparison-"

#: The operation types this milestone's session commits are tagged with. Free-form strings by the
#: manifest schema's own account, named here so one spelling reaches both the manifest and the audit
#: trail.
INIT_OPERATION_TYPE = "session-init"
PARTICIPANT_ADDED_OPERATION_TYPE = "participant-added"
DECLARATION_RECORDED_OPERATION_TYPE = "declaration-recorded"
OPEN_OPERATION_TYPE = "session-opened"
REPAIR_OPERATION_TYPE = "session-repaired"

#: And M3A-2b's terminal transition, on the family's past-tense rule. It shares its spelling with
#: the `session-closed` *issue code* the same way `trial-closed` already shares one with its own,
#: and for the same reason that is not a collision: an audit operation type and an issue code live
#: in different namespaces, and one act ought to read the same in both.
SESSION_CLOSED_OPERATION_TYPE = "session-closed"

#: And M3A-2b's correction of one register entry, on the same past-tense rule. It belongs to the
#: *declaring* phase rather than the recording one -- `correct_participant` refuses an opened
#: session -- but it is named here with the milestone that added it. `participant-corrected` rather
#: than `participant-updated`: what the entry records is that a register entry was corrected before
#: the register was frozen, and a correction that cannot be seen in the audit trail is an edit,
#: which is forbidden. Its `detail` carries **both** register content hashes, before and after,
#: for the same reason `checkpoint-recorded` carries the cited trial's two: one entry has to be
#: enough to say which version of the register the correction replaced.
PARTICIPANT_CORRECTED_OPERATION_TYPE = "participant-corrected"

#: And the recording phase's, added by M3A-2a. One per verb that writes, because the audit trail is
#: what an assessor reads to reconstruct an attempt and "something changed in this trial" is not
#: that. `trial-action-recorded` rather than `trial-action`, so every type in this family reads as
#: the past-tense act the entry records.
TRIAL_STARTED_OPERATION_TYPE = "trial-started"
TRIAL_ACTION_RECORDED_OPERATION_TYPE = "trial-action-recorded"
TRIAL_CLOSED_OPERATION_TYPE = "trial-closed"
EVIDENCE_ADDED_OPERATION_TYPE = "evidence-added"

#: And M3A-2b's, one per verb that writes, on the family's own rule above: the past-tense act the
#: entry records, never "something changed in this checkpoint". The input checkpoint's three, which
#: mirror the trial's three exactly -- one act opens the record, one appends an observation to it,
#: one closes it -- because they are the same lifecycle over a different subject.
INPUT_CHECKPOINT_STARTED_OPERATION_TYPE = "input-checkpoint-started"
INPUT_FACT_RECORDED_OPERATION_TYPE = "input-fact-recorded"
INPUT_CHECKPOINT_CLOSED_OPERATION_TYPE = "input-checkpoint-closed"

#: And the procedural checkpoint's one. A single type rather than a lifecycle of three, because a
#: control-point outcome is recorded in one act: there is nothing to append to it afterwards, and a
#: correction is a **new** record carrying `supersedes` -- which this same type records, with the
#: superseded id in its `detail`. Its `detail` also carries **both** of the cited trial's content
#: hashes, before and after, because this one verb writes a second document besides its own: the
#: trial's system-maintained `checkpoint_refs` back-reference.
CHECKPOINT_RECORDED_OPERATION_TYPE = "checkpoint-recorded"

#: And the recorded conflict resolution's one, on the same rule. `evidence-conflict-resolved` rather
#: than `evidence-resolved`, which is what the verb's name (`evidence-resolve`) would give
#: mechanically: what an assessor resolves is one *conflict* between two intakes, never the evidence
#: itself, and an audit trail is what somebody reads to reconstruct an assessment. One type rather
#: than a lifecycle, for `checkpoint-recorded`'s reason: a resolution is recorded in one act, and
#: the checkpoint that rests on it is a separate, later record of its own.
RESOLUTION_RECORDED_OPERATION_TYPE = "evidence-conflict-resolved"

#: And the G0-G5 execution record's one, on the family's rule again. `gate-recorded` rather than
#: `gate-evaluated`: what the entry records is the act of committing a determination to this
#: session, and the evaluation itself is `gates.py`'s pure function, which writes nothing and is
#: reached identically by a test. One type rather than a lifecycle, for `checkpoint-recorded`'s
#: reason: a gate determination is recorded in one act, and a later determination of the same gate
#: is a second record rather than an amendment of the first.
GATE_RECORDED_OPERATION_TYPE = "gate-recorded"

#: And M3C's `session compare`. One type for the one commit that writes three intakes and the
#: comparison record citing them; a re-run is the same act with the superseded id in its `detail`.
COMPARISON_RECORDED_OPERATION_TYPE = "comparison-recorded"

#: The `evidence_source` of the validation record handed to it. XAVET ran no validator and saw none
#: run, so whoever supplied the record, it is not independent evidence.
SUPPLIED_EVIDENCE_SOURCE = "supplied"

#: And `session report --publish`'s. Prepared before the bundle is renamed into place and embedded
#: in its record, so an interrupted publication still says who published it and when.
REPORT_PUBLISHED_OPERATION_TYPE = "report-published"

#: The manifest keys :meth:`session_manifest.SessionLayout.from_manifest` requires before it will
#: build a layout at all. The schema requires these and `last_operation`; the dataclass models
#: `last_operation` as optional for the one caller whose in-memory layout precedes the first
#: manifest (`init_session`), exactly as `WorkspaceLayout` does.
_REQUIRED_MANIFEST_KEYS = (
    "session_version",
    "session_id",
    "status",
    "plan_binding",
    "objects",
)


def _invalid(message: str, location: str = SESSION_MANIFEST_NAME) -> WorkbenchError:
    return WorkbenchError(code="workspace-manifest-invalid", message=message, location=location)


def _session_not_found_message(root: Any) -> str:
    """What `session-not-found` says, in one place.

    Two callers say it -- the loader, :func:`session_manifest._load_layout`, and
    :func:`session_manifest._missing_session_issue`, which answers the same question *before* a lock
    is taken so that acquiring one cannot leave a stray file in a directory that is not a session.
    One condition told two ways would be one of them going stale.
    """
    return (
        f"{root} is not an assessment session: it has no {SESSION_MANIFEST_NAME}. "
        "Run `xavet session init --from-frozen <workspace>` to create one."
    )


# --------------------------------------------------------------------------
# What more than one session service names
#
# M3A-2a Task 1 moved this half down out of `session_service.py`, together with the readers that are
# now in `session_declarations` and `bound_plan`. Service layering in this package is strictly
# acyclic and downward-only (`plan_service -> intake_service`, `scope_service -> intake_service`,
# never the reverse), and this module is the one every session service already depends on.
# --------------------------------------------------------------------------


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`, defaulting its `location` to the session manifest.

    The `Issue`-returning counterpart of :func:`_invalid`: the status guards of `session_manifest`
    run *before* a service has a layout to raise against, so they report rather than raise.
    The session services call it too, so one session issue has one spelling.
    """
    return Issue(code=code, message=message, location=location or SESSION_MANIFEST_NAME)


#: Memoized answers of :func:`_vocabulary_terms`, by `$defs` name. Read from the vocabulary on first
#: use and kept, because that file is a committed artifact of the installed package: there is nothing
#: to invalidate, and re-reading it per call would put a YAML parse under `--kind`'s every use.
_VOCABULARY_TERMS: dict[str, tuple[str, ...]] = {}


def _vocabulary_terms(term: str) -> tuple[str, ...]:
    """The members of one closed `catalog/vocabulary.yaml` term, in the order it declares them.

    One reader for every closed set the CLI offers as `choices`, rather than one memo per term:
    M3A-2a Task 13 added a third and a fourth caller (`--source`, `--completeness` and the evidence
    `--kind` on `session evidence-add`), and four copies of the same three lines would be four
    places a caching or a lookup rule could drift apart.

    Private, and the per-term accessors above it are the public surface: a caller that could name
    any `$defs` entry would be a second way to read the vocabulary, and the acceptance suite's
    hand-listed service surface exists so each closed set the CLI depends on is named.
    """
    cached = _VOCABULARY_TERMS.get(term)
    if cached is None:
        vocabulary = render.load_vocabulary()
        cached = tuple(vocabulary["$defs"][term]["enum"])
        _VOCABULARY_TERMS[term] = cached
    return cached


def declaration_kinds() -> tuple[str, ...]:
    """The closed set of declaration kinds, read from `catalog/vocabulary.yaml`.

    Derived rather than restated: the repo-wide rule is that a closed set lives in the vocabulary and
    is `$ref`ed, never spelled a second time, and a tuple written out here would be exactly the
    second spelling that rule exists to prevent -- one the CLI's `--kind` choices would then inherit.

    **A function, and lazy, rather than a constant computed at import.** `cli/main.py` imports this
    module unconditionally, so a module-scope read would parse the vocabulary on every `xavet`
    invocation -- `--help` included -- and a missing or corrupt one would raise during *import*,
    outside `main()`'s exit-3 guard, as a traceback with no exit code of its own. Called from
    `build_parser()`, which that guard does cover.
    """
    return _vocabulary_terms("session_declaration_kind")


#: The kind that is keyed by `ref` and may therefore be declared more than once per session.
KEYED_DECLARATION_KIND = "developer-instructions"

#: The object-name prefix every keyed declaration's document takes. Named once because
#: :func:`declaration_object_name` composes it and :func:`session_declarations.load_declarations`
#: has to recognize what it composed: a naming rule spelled twice is a rule that can be changed in
#: one place only.
_KEYED_DECLARATION_OBJECT_PREFIX = "developer_instructions_"

#: And the suffix the **raw bytes** a document records the digest of are tracked under, beside that
#: document. Not declaration-specific: a session declaration and an evidence intake both copy a
#: file's bytes into the store and both record the digest of that one read in the document filed
#: beside them (M3A-2a Task 10), so the suffix that tells the two slots apart is one rule with one
#: spelling rather than one per record kind.
_BYTES_OBJECT_SUFFIX = "_bytes"


def declaration_object_name(kind: str, ref: Optional[str]) -> str:
    """The tracked-object name one declaration's *document* is recorded under.

    A `configuration-baseline` occupies one slot per session and gets a fixed name. A
    `developer-instructions` declaration is keyed by `ref` -- a session carries one per operation
    claim -- so its slot has to be per-`ref`, and the `ref` is a developer-supplied string that may
    contain anything (`docs/dev/create-arxml.md`). It is therefore **hashed, not embedded**: an
    object name composes a path, and `storage`'s own slug rule exists precisely so untrusted text
    cannot. The hash is not an identifier anyone parses -- the `ref` itself is recorded, verbatim, in
    the declaration document, which is where a reader looks for it.

    The digest is carried **whole**. Truncating it would let two distinct `ref`s that collide on the
    kept prefix share one slot, one silently superseding the other, and the object name is composed
    once per declaration -- the shorter spelling buys nothing an assessor can see.
    """
    if kind != KEYED_DECLARATION_KIND:
        return kind.replace("-", "_")
    digest = hashlib.sha256((ref or "").encode("utf-8")).hexdigest()
    return _KEYED_DECLARATION_OBJECT_PREFIX + digest


def _bytes_object_name(document_object: str) -> str:
    """The object name a document's copied raw bytes are tracked under, beside that document.

    One rule for both callers that copy a file in: `session declare`, whose declaration document
    records the digest of the bytes stored under this name, and `session evidence-add`, whose intake
    record does the same for the artifact it took in. Composing the name here rather than in each
    service is what keeps the document and its bytes resolvable by one spelling from either side.
    """
    return document_object + _BYTES_OBJECT_SUFFIX


def _trial_object_name(trial_id: str) -> str:
    """The tracked-object name one trial-execution record is recorded under.

    One slot per trial, keyed by the identifier minted at `trial-start`, so each of the three verbs
    that build the record writes a new content-addressed version into the *same* slot and repoints
    the manifest entry at it -- the versioning the participant register already uses, orphaning the
    previous version rather than deleting it, because deleting it would remove content an earlier
    audit entry names.

    Private, unlike :func:`declaration_object_name`: no CLI surface builds anything from it, and its
    callers are this package's own services, which already reach `assessment_session` privates
    (`_issue`, `_bytes_object_name`) by the same spelling.
    """
    return _TRIAL_OBJECT_PREFIX + trial_id


def _is_trial_object_name(name: str) -> bool:
    """Is `name` the slot of a trial-execution record?

    Derived from :data:`_TRIAL_OBJECT_PREFIX` rather than from a second list of literals, for the
    reason :func:`session_declarations._is_declaration_document_name` is derived from
    :func:`declaration_object_name`: a naming rule and its recognizer that drift apart make a
    record writable and then invisible to every read over the set.

    The prefixes of this session's slots are disjoint by construction -- `participant_register`,
    the declaration kinds' underscored names, `trial-`, `evidence-` and `checkpoint-` -- so a prefix
    test is an exact test here and not an approximation of one. It stays exact for `trial-` even
    though `checkpoint-` (M3A-2b) is shared by two record kinds: what that sharing costs is paid in
    :func:`_is_input_checkpoint_object_name`, which composes the identifier prefix as well, and
    nothing about it reaches this recognizer.
    """
    return name.startswith(_TRIAL_OBJECT_PREFIX)


def _evidence_object_name(intake_id: str) -> str:
    """The tracked-object name one evidence-intake record is recorded under.

    One slot per intake, keyed by the identifier minted at `evidence-add`, exactly as
    :func:`_trial_object_name` keys one per trial. Private for the same reason: no CLI surface
    builds anything from it, and its callers are this package's own services.

    Declared here rather than in `evidence_service` because two services need it -- the one that
    writes an intake, and `trial_service`, which answers `evidence-unknown` by asking whether this
    session tracks the slot an `--evidence` id names. `assessment_session` holds the names more than
    one service reads (M3A-2a Task 1), and the alternative would be `trial_service` importing a
    sibling service to ask a question about a name.
    """
    return _EVIDENCE_OBJECT_PREFIX + intake_id


def _is_evidence_object_name(name: str) -> bool:
    """Is `name` the slot of an evidence-intake *record* (rather than of its copied bytes)?

    Derived from :func:`_evidence_object_name` and :data:`_BYTES_OBJECT_SUFFIX` rather than from a
    second list of literals, exactly as :func:`_is_trial_object_name` and
    :func:`session_declarations._is_declaration_document_name` are, and for their stated reason: a
    naming rule and its recognizer that drift apart make a record writable and then invisible to
    every read over the set.

    The bytes are excluded because they are tracked under the same category and the same prefix,
    with the suffix as the only thing telling the two slots apart -- so a recognizer that looked at
    the prefix alone would hand a reader over intake *records* an object that is not one.
    """
    if name.endswith(_BYTES_OBJECT_SUFFIX):
        return False
    return name.startswith(_EVIDENCE_OBJECT_PREFIX)


def _input_checkpoint_object_name(input_checkpoint_id: str) -> str:
    """The tracked-object name one input-checkpoint record is recorded under.

    One slot per input checkpoint, keyed by the identifier minted at `input-checkpoint-start`,
    exactly as :func:`_trial_object_name` keys one per trial -- so `input-fact` and
    `input-checkpoint-close` each write a new content-addressed version into the *same* slot and
    repoint the manifest entry at it, orphaning the previous version rather than deleting content an
    earlier audit entry names.

    Composed from :data:`_CHECKPOINT_OBJECT_PREFIX` and the whole `icp-` identifier, which is what
    keeps this kind and the procedural checkpoints tellable apart inside one shared category: the
    two slots differ in the identifier prefix the name carries, and nothing else has to be
    remembered about where each was filed.

    Private for the reason :func:`_trial_object_name` is: no CLI surface builds anything from it,
    and its callers are this package's own services.
    """
    return _CHECKPOINT_OBJECT_PREFIX + input_checkpoint_id


def _is_input_checkpoint_object_name(name: str) -> bool:
    """Is `name` the slot of an *input*-checkpoint record?

    Derived from :data:`_CHECKPOINT_OBJECT_PREFIX` and :data:`INPUT_CHECKPOINT_ID_PREFIX` together
    rather than from the object prefix alone, and never from a second list of literals. Both halves
    are load-bearing: the `checkpoints/` category holds procedural checkpoint records under the same
    object prefix, so a recognizer that tested the prefix alone would hand a reader over input
    checkpoints a record that is not one -- the identical failure
    :func:`_is_evidence_object_name` excludes an intake's copied bytes to prevent.
    """
    return name.startswith(_CHECKPOINT_OBJECT_PREFIX + INPUT_CHECKPOINT_ID_PREFIX)


def _checkpoint_object_name(checkpoint_record_id: str) -> str:
    """The tracked-object name one *procedural* checkpoint record is recorded under.

    One slot per record, keyed by the identifier minted at `session checkpoint`, exactly as
    :func:`_trial_object_name` keys one per trial. A correction is a **new** record carrying
    `supersedes` under its own slot rather than a rewrite of this one, so unlike a trial's slot this
    one is written once -- which changes nothing about the naming rule and is why it is the same
    rule.

    Composed from :data:`_CHECKPOINT_OBJECT_PREFIX` -- the one object prefix of the `checkpoints/`
    category, shared with the input checkpoint -- and the whole `chk-` identifier, which is what
    keeps the two kinds tellable apart inside that one category. No second prefix constant is
    declared for this kind, for the reason the shared one states: a naming rule spelled twice is a
    rule that can be changed in one place only, and the spelling that was not changed would keep
    writing records the recognizers no longer find.

    Private for the reason :func:`_trial_object_name` is: no CLI surface builds anything from it,
    and its callers are this package's own services.
    """
    return _CHECKPOINT_OBJECT_PREFIX + checkpoint_record_id


def _is_checkpoint_object_name(name: str) -> bool:
    """Is `name` the slot of a *procedural* checkpoint record?

    Derived from :data:`_CHECKPOINT_OBJECT_PREFIX` and :data:`CHECKPOINT_ID_PREFIX` together rather
    than from the object prefix alone, the mirror of :func:`_is_input_checkpoint_object_name` and
    for its stated reason: the `checkpoints/` category holds both kinds under the same object
    prefix, so a recognizer that tested the prefix alone would hand a reader over control-point
    outcomes the session's manifest-backed input inventory -- the identical failure
    :func:`_is_evidence_object_name` excludes an intake's copied bytes to prevent.
    """
    return name.startswith(_CHECKPOINT_OBJECT_PREFIX + CHECKPOINT_ID_PREFIX)


def _resolution_object_name(resolution_id: str) -> str:
    """The tracked-object name one evidence-resolution record is recorded under.

    One slot per record, keyed by the identifier minted at `session evidence-resolve`, exactly as
    :func:`_trial_object_name` keys one per trial. Like a procedural checkpoint's and unlike a
    trial's, this slot is written once: a resolution is never edited, and a checkpoint that must
    change its mind about one is **re-recorded** citing a different resolution.

    Composed from :data:`_RESOLUTION_OBJECT_PREFIX` and the whole `res-` identifier. Its own prefix
    rather than the checkpoints' shared one, which is that same rule rather than a different one:
    the object prefix names the category, and this kind has a category of its own.

    Private for the reason :func:`_trial_object_name` is: no CLI surface builds anything from it,
    and its callers are this package's own services.
    """
    return _RESOLUTION_OBJECT_PREFIX + resolution_id


def _is_resolution_object_name(name: str) -> bool:
    """Is `name` the slot of an evidence-resolution record?

    Derived from :data:`_RESOLUTION_OBJECT_PREFIX` and :data:`RESOLUTION_ID_PREFIX` together rather
    than from the object prefix alone, and never from a second list of literals. Both halves are
    load-bearing here for the reason they are in :func:`_is_checkpoint_object_name`, even though
    this category holds one kind today: a recognizer that trusted its category to stay single-kind
    would be the one guard that had to be revisited if it ever did not, and the composed test costs
    nothing.
    """
    return name.startswith(_RESOLUTION_OBJECT_PREFIX + RESOLUTION_ID_PREFIX)


def _gate_record_object_name(gate_record_id: str) -> str:
    """The tracked-object name one gate-execution record is recorded under.

    One slot per record, keyed by the identifier minted at `session gate`, written once: a gate
    determination made again on a changed evidence base is a **new** record, because nothing here is
    ever edited and an earlier audit entry names the bytes of what was written.

    Composed from :data:`_GATE_RECORD_OBJECT_PREFIX` and the whole `gob-` identifier, on the rule
    :func:`_resolution_object_name` states.

    Private for the reason :func:`_trial_object_name` is: no CLI surface builds anything from it,
    and its callers are this package's own services.
    """
    return _GATE_RECORD_OBJECT_PREFIX + gate_record_id


def _is_gate_record_object_name(name: str) -> bool:
    """Is `name` the slot of a gate-execution record?

    Derived from :data:`_GATE_RECORD_OBJECT_PREFIX` and :data:`GATE_RECORD_ID_PREFIX` together, on
    the rule :func:`_is_resolution_object_name` states -- and here the composition is doing visible
    work already: `gate-` is a prefix of nothing else in this session, but `gates/` is also the
    category name, and a recognizer that tested the object prefix alone would be one rename away
    from claiming a slot it does not own.
    """
    return name.startswith(_GATE_RECORD_OBJECT_PREFIX + GATE_RECORD_ID_PREFIX)


# The comparison record's naming rule (M3C). Its readers are in `session_comparisons`.


def comparison_object_name(comparison_id: str) -> str:
    """The tracked-object name one comparison record is recorded under. Written once: a re-run is a
    new record carrying `supersedes`."""
    return _COMPARISON_OBJECT_PREFIX + comparison_id


def _is_comparison_object_name(name: str) -> bool:
    """Is `name` the slot of a comparison record? Both prefixes, as
    :func:`_is_resolution_object_name` states."""
    return name.startswith(_COMPARISON_OBJECT_PREFIX + COMPARISON_ID_PREFIX)
