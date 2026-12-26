"""The assessment session root: its manifest, its loaded layout, and its recorded history.

An assessment session is a root of its own, governed by `session.yaml`. This module answers three
questions about one:

- **What does the manifest hold?** :func:`_load_layout` reads and validates it, and
  :class:`SessionLayout` is the validated result. A malformed manifest is refused with M2Da's own
  codes (`workspace-manifest-invalid`, `unsupported-workspace-version`, `unknown-workspace-status`):
  a session is a manifest-governed, content-addressed, audited root like a workspace, and one
  condition does not answer to two codes. The message and the `location` name the session's own
  manifest. The `_tracks_*` helpers say whether that manifest tracks a record of a given id.
- **What do the committed operations say it should hold?** :class:`_History` is the audit log read
  against the manifest: which digest was stated for each record, which status was reached, what was
  published. :func:`_check_recorded` and the `_lost_*` readers refuse a record that was replaced or
  dropped by hand.
- **Does the session's status admit this verb?** The status guards answer that, from the manifest
  and from the history.

The layout and the history share one module because each calls the other:
:attr:`SessionLayout.history` reads the history, and :func:`_replaced_since` loads the layout again.

The session root is governed by the same commit protocol (`commit.py`), the same content-addressed
store (`storage.py`), the same lock and the same audit-log format as a workspace. They work on
:class:`~tools.assessment.workbench.layout.ManifestLayout`; what is here is the half that differs.
The vocabulary and the object names are in `assessment_session`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union

import yaml

from tools.assessment import _filesystem, _yaml_loading
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench import assessment_session, audit, storage
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    json_tree_defect,
    validate_tree,
)
from tools.assessment.workbench.layout import ManifestLayout


def _manifest_version(version: Any) -> int:
    """The manifest's `session_version`, refused unless this workbench reads it."""
    # `bool` is an `int` subclass; a `True` version is a malformed manifest, not version 1.
    if isinstance(version, bool) or not isinstance(version, int):
        raise assessment_session._invalid(
            f"session_version must be an integer, got {type(version).__name__}"
        )
    if version not in assessment_session.SUPPORTED_SESSION_VERSIONS:
        raise WorkbenchError(
            code="unsupported-workspace-version",
            message=(
                f"session_version {version} is not supported by this workbench "
                f"(supported: {sorted(assessment_session.SUPPORTED_SESSION_VERSIONS)})"
            ),
            location=assessment_session.SESSION_MANIFEST_NAME,
        )
    return version


def _manifest_status(status: Any) -> str:
    """The manifest's `status`, refused unless it is a known one."""
    if not isinstance(status, str) or status not in assessment_session.STATUS_VALUES:
        raise WorkbenchError(
            code="unknown-workspace-status",
            message=(
                f"session status {status!r} is not one of the known statuses "
                f"({sorted(assessment_session.STATUS_VALUES)})"
            ),
            location=assessment_session.SESSION_MANIFEST_NAME,
        )
    return status


@dataclass(frozen=True)
class SessionLayout(ManifestLayout):
    """One loaded `session.yaml`, validated against this module's Python-side invariants.

    Immutable and read-only by construction: nothing here writes, and `objects`/`plan_binding` are
    copied out of the caller's mapping so a later mutation of the parsed manifest cannot
    retroactively change what an already-loaded layout resolves. Build one with
    :meth:`from_manifest` (which performs the validation); the constructor stays available for tests
    and for callers that already hold validated values.
    """

    #: Which manifest governs this root, which schema validates it, its closed status set, and how
    #: an interrupted commit against it is finished -- the facts the shared commit protocol asks of
    #: a layout. `repair_command` is one of them because the protocol's `unaudited-prior-operation`
    #: refusal *instructs the assessor*, and instructing the holder of a session to run the
    #: workspace's repair verb would send them to a command that does not apply to their root.
    manifest_name = assessment_session.SESSION_MANIFEST_NAME
    schema_name = assessment_session.SESSION_SCHEMA_NAME
    status_values = assessment_session.STATUS_VALUES
    repair_command = "xavet session repair --confirm"
    root_noun = "session"

    root: Path
    session_version: int
    session_id: str
    status: str
    plan_binding: Mapping[str, Any]
    objects: Mapping[str, str]
    last_operation: Optional[dict] = None

    @property
    def history(self) -> _History:
        """What the committed operations say this session holds: :func:`_read_history`.

        Read once per loaded manifest, when first asked for, and never again: every record a command
        reads is checked against it. No field, so two layouts of one manifest stay equal.
        """
        kept = self.__dict__
        if "_history" not in kept:
            kept["_history"] = _read_history(self)
        return kept["_history"]

    @classmethod
    def from_manifest(cls, root: Any, manifest: Any) -> SessionLayout:
        """Build a layout from a session root and an already-parsed manifest mapping.

        Raises :class:`WorkbenchError` -- never returns a partially understood layout -- for a
        non-mapping manifest, a missing required key, a `session_version` this workbench cannot read
        (`unsupported-workspace-version`), or a `status` outside
        :data:`assessment_session.STATUS_VALUES` (`unknown-workspace-status`).
        """
        if not isinstance(manifest, Mapping):
            raise assessment_session._invalid(
                f"session manifest must be a mapping, got {type(manifest).__name__}"
            )

        missing = [key for key in assessment_session._REQUIRED_MANIFEST_KEYS if key not in manifest]
        if missing:
            raise assessment_session._invalid(
                "session manifest is missing required field(s): " + ", ".join(missing)
            )

        version = _manifest_version(manifest["session_version"])
        session_id = manifest["session_id"]
        if not isinstance(session_id, str) or not session_id:
            raise assessment_session._invalid(
                f"session_id must be a non-empty string, got {session_id!r}"
            )

        status = _manifest_status(manifest["status"])
        plan_binding = manifest["plan_binding"]
        if not isinstance(plan_binding, Mapping):
            raise assessment_session._invalid(
                f"plan_binding must be a mapping, got {type(plan_binding).__name__}"
            )

        # The same guard `objects` gets below, on the *other* free-keyed map a session manifest
        # carries. `verify_plan_binding` unions these keys with `frozen_bundle._FROZEN_ARTIFACT_NAMES`
        # -- six strings -- and `sorted()`s the union, so a single non-string key raises `TypeError`
        # ("'<' not supported between instances of 'str' and 'int'") and reaches the CLI as exit 3
        # for a manifest an assessor edited. Refused here, once, rather than at each of
        # `verify_plan_binding`, `bound_artifact_path` and the
        # `sorted(binding["artifacts"].items())` sites of the services above.
        content_hashes = plan_binding.get("content_hashes")
        if content_hashes is not None and not isinstance(content_hashes, Mapping):
            # The same refusal `objects` gets below. Absent is tolerated -- the schema requires it
            # on disk, and `verify_plan_binding` already reports a binding that records no hash for
            # an artifact as `plan-binding-unreachable` -- but present-and-not-a-mapping is not:
            # `bound_artifact_path` calls `.get(name)` on it and would raise `AttributeError`, exit
            # 3, for a layout built from a manifest tree that never came off disk.
            raise assessment_session._invalid(
                "plan_binding.content_hashes must be a mapping, got "
                f"{type(content_hashes).__name__}"
            )
        if isinstance(content_hashes, Mapping):
            cls.require_string_keys(
                content_hashes,
                "plan_binding.content_hashes",
                "naming a bound plan artifact",
                "An artifact name is sorted against the frozen artifact names and looked up in the "
                "published bundle on every binding check, so a key that is not a string is not a "
                "name this workbench can verify a binding against.",
            )

        objects = manifest["objects"]
        if not isinstance(objects, Mapping):
            raise assessment_session._invalid(
                f"session objects must be a mapping, got {type(objects).__name__}"
            )
        cls.require_object_names(objects)

        last_operation = manifest.get("last_operation")
        if last_operation is not None and not isinstance(last_operation, Mapping):
            raise assessment_session._invalid(
                f"last_operation must be a mapping, got {type(last_operation).__name__}"
            )

        return cls(
            root=Path(root),
            session_version=version,
            session_id=session_id,
            status=status,
            plan_binding=dict(plan_binding),
            objects=dict(objects),
            last_operation=None if last_operation is None else dict(last_operation),
        )

    def to_manifest(
        self,
        status: str,
        object_entries: Mapping[str, str],
        last_operation: Optional[Mapping[str, Any]],
    ) -> dict:
        """The complete `session.yaml` tree to write back -- all six keys
        `assessment-session.schema.json` requires, assembled from this layout.

        `session_id` and `plan_binding` are carried through from the instance, which is the reason
        this method is abstract on :class:`ManifestLayout` rather than shared: a builder that knew
        only the four keys a workspace has would drop a session's binding on every commit, and the
        schema check that sits directly above the commit point would then refuse it.
        `session_version` is **this instance's loaded value**, never
        :data:`assessment_session.SESSION_VERSION`, for the reason
        :data:`assessment_session.SUPPORTED_SESSION_VERSIONS` exists. `object_entries` is merged
        *over* the loaded `objects`, so a re-written object replaces its predecessor and every other
        tracked object survives. Nothing here mutates the layout.
        """
        return {
            "session_version": self.session_version,
            "session_id": self.session_id,
            "status": status,
            "plan_binding": dict(self.plan_binding),
            "objects": {**dict(self.objects), **dict(object_entries)},
            "last_operation": None if last_operation is None else dict(last_operation),
        }


def session_descriptor(layout: SessionLayout) -> dict:
    """One loaded session as a plain JSON tree -- the shape every session-level `Result` carries.

    A dict, never the :class:`SessionLayout` itself: `Result.data` is JSON-serializable by
    construction, and a dataclass carrying a `Path` is neither `json.dumps`-able nor transportable
    across M2Db's process boundary. `root` is stringified for the same reason. Public, unlike
    `workspace._workspace_descriptor`, because M3A-1's session verbs nest it under `session` in
    several services rather than in one.
    """
    return {
        "root": str(layout.root),
        "session_version": layout.session_version,
        "session_id": layout.session_id,
        "status": layout.status,
        "plan_binding": dict(layout.plan_binding),
        "objects": dict(layout.objects),
        "last_operation": (None if layout.last_operation is None else dict(layout.last_operation)),
    }


def _load_layout(root: Union[str, Path]) -> SessionLayout:
    """Load `root/session.yaml` into a :class:`SessionLayout`, or raise :class:`WorkbenchError`.

    Every session operation begins here (mutating ones *inside* their lock), so this is where a
    manifest stops being untrusted bytes and becomes a value the rest of the workbench may reason
    about. It raises rather than returning a `Result`, like `workspace._load_layout`, because a
    caller cannot proceed without a layout at all and every public service function converts the
    error at its own boundary.

    Checked in widening-to-narrowing order, so each failure gets the most specific diagnosis
    available: readable (`session-not-found` / `workspace-manifest-unreadable`), parseable and a
    mapping, schema-valid, a plain JSON tree (`workspace-manifest-invalid` -- both halves of that
    last one, and *after* the schema for the reason the comment at the check itself gives), and valid
    against this module's Python-side invariants -- an unloadable `session_version`
    (`unsupported-workspace-version`) or a `status` outside :data:`assessment_session.STATUS_VALUES`
    (`unknown-workspace-status`), neither of which the schema can express.
    """
    path = Path(root) / assessment_session.SESSION_MANIFEST_NAME
    try:
        # Contained for the reason `workspace._read_manifest` gives.
        text = _filesystem.read_text(_filesystem.resolve_inside(root, path))
    except FileNotFoundError as exc:
        raise WorkbenchError(
            code="session-not-found",
            message=assessment_session._session_not_found_message(root),
            location=assessment_session.SESSION_MANIFEST_NAME,
        ) from exc
    except (OSError, UnicodeDecodeError, _filesystem.PathEscape) as exc:
        raise WorkbenchError(
            code="workspace-manifest-unreadable",
            message=f"cannot read the session manifest {path}: {exc}",
            location=assessment_session.SESSION_MANIFEST_NAME,
        ) from exc

    try:
        manifest = _yaml_loading.safe_load(text)
    # `RecursionError` (not a `YAMLError`) is what input nested past the interpreter's recursion
    # limit raises; from here it is unparseable like any other malformed manifest, and catching it
    # keeps this function's contract -- `WorkbenchError` and nothing else -- true for
    # untrusted content.
    except (yaml.YAMLError, RecursionError) as exc:
        raise assessment_session._invalid(
            f"session manifest {path} is not parseable YAML: {exc}"
        ) from exc

    if not isinstance(manifest, Mapping):
        raise assessment_session._invalid(
            f"session manifest {path} must be a mapping, got {type(manifest).__name__}"
        )

    validation = validate_tree(
        manifest, assessment_session.SESSION_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise assessment_session._invalid(
            f"session manifest {path} is not schema-valid: " + validation.format_report()
        )

    try:
        canonical_json_bytes(manifest)
    # Schema-valid is not the same as JSON. YAML is a **superset**: `!!binary` yields `bytes`, a bare
    # date yields `datetime.date`, and an anchor/alias pair yields a cycle -- none of which JSON can
    # represent, and none of which the schema rejects underneath `last_operation.detail`, which is
    # deliberately open. Without this check a session view answers `ok` and the resulting
    # `Result.data` then fails to serialize, breaking the "every `Result.data` is a plain JSON tree"
    # contract M2Db's stdio protocol is built on.
    except (TypeError, ValueError, RecursionError) as exc:
        raise assessment_session._invalid(
            f"session manifest {path} is not a plain JSON tree and cannot be reported or "
            f"transported: {exc}. YAML accepts values JSON does not (binary scalars, dates, "
            "anchors that form a cycle); a session manifest may use only what JSON can carry."
        ) from exc

    # ...and "it serialized" is not the same as "it is JSON" either, which is why the check above is
    # only half the guard (`workspace._load_layout` carries the same pair, for the same reasons).
    # `json.dumps` runs with its own defaults here: `allow_nan=True` turns YAML's `.nan`/`.inf` into
    # the bare tokens `NaN`/`Infinity`, which no strict JSON reader accepts, and non-string object
    # keys (YAML's unquoted integer keys) are silently stringified, so a consumer reads back
    # something the manifest never held. Both survive the schema for the same reason the cases above
    # do -- `last_operation.detail` is open -- and both would otherwise leave `session show`,
    # `session validate` and `session read` answering `ok` for a manifest whose descriptor is *not*
    # the plain JSON tree M2Db's stdio protocol is promised. Run *last*, as on the workspace side and
    # for the same reason: `yaml.safe_load` gives out at a shallower depth than the schema validator
    # and the JSON encoder, so every manifest reaching this line is one both already walked, and
    # running it after the two messages above keeps them naming the specific YAML-only value that
    # produced them.
    defect = json_tree_defect(manifest)
    if defect is not None:
        raise assessment_session._invalid(
            f"session manifest {path} is not a plain JSON tree and cannot be reported or "
            f"transported: {defect}. A session manifest may use only what JSON itself can "
            "carry -- finite numbers and string-keyed objects."
        )

    return SessionLayout.from_manifest(root, manifest)


def _missing_session_issue(root: Path) -> Optional[Issue]:
    """`session-not-found` when `root` is not a session at all, before any lock is taken.

    The counterpart of `workspace.missing_workspace_issue`, and it exists for the same reason: the
    lock file is created *in* the root, so acquiring a lock on a path that is not a session would
    create a stray file in whatever directory the assessor named.

    Anything but a directory counts as a manifest, a named pipe too: that it cannot be read is
    :func:`_load_layout`'s to say, with the code `session show` gives it.

    It answers *two* questions, for the same reason its workspace twin does. `_filesystem.exists`
    answers "no" for a missing path, not for every failure: a component too long for the filesystem
    (`ENAMETOOLONG`) or a directory that may not be searched (`EACCES`) surfaces as an `OSError`,
    and every caller of this probe runs it *outside* the `except WorkbenchError` its lock block
    carries -- so an unusable root path an assessor typed would escape `add_participant`, `declare`,
    `open_session`, `validate_session` and `repair_session` as the exit-3 programming bug it is not
    (the root path is untrusted input). `session-root-invalid` is the code `_initializable_issues`
    already gives that condition on the way in; one root is one condition, so it is not given a
    second name on the way back.
    """
    manifest = root / assessment_session.SESSION_MANIFEST_NAME
    try:
        present = _filesystem.exists(manifest) and not _filesystem.is_dir(manifest)
    except OSError as exc:
        return assessment_session._issue(
            "session-root-invalid",
            f"cannot inspect {root} to see whether it is an assessment session: {exc}",
            location=str(root),
        )

    if present:
        return None
    return assessment_session._issue(
        "session-not-found", assessment_session._session_not_found_message(root)
    )


def _status_issue(layout: SessionLayout) -> Optional[Issue]:
    """Why the session's status cannot be relied on, or `None`.

    `operation-out-of-order` when an operation was made in a status that does not accept it. Asked
    first, whatever the manifest says: setting the status right would leave that record standing.
    `workspace-manifest-invalid` when the status is not the one the operations reached.

    The status is one word of an unsigned file. Behind the operations, it would let a closed session
    take another record, or an open one change the register its records attribute to. Ahead of them,
    it claims a transition nobody made. Says nothing over a log that cannot be read: every commit and
    every read already refuses that.
    """
    if layout.history.refusal is not None:
        return None
    if layout.history.misplaced is not None:
        return _misplaced_issue(layout, *layout.history.misplaced)
    reached = layout.history.phase
    if reached in (None, layout.status):
        return None
    said = (
        f"{layout.manifest_name} says this session is {layout.status!r}, and the operations "
        f"recorded in it left it {reached!r}: "
    )
    if _status_is_behind(layout):
        said += (
            "an earlier copy of the manifest was put back, or its status was edited. No session goes "
            f"back to an earlier status. `{layout.repair_command}` sets it to {reached!r} again"
        )
    else:
        said += (
            "the session was changed outside the workbench. There is no repair for that: put back "
            f"the {layout.manifest_name} the last command wrote"
        )
    return assessment_session._issue("workspace-manifest-invalid", said, "status")


def _misplaced_issue(
    layout: SessionLayout, event: Mapping[str, Any], phase: Optional[str]
) -> Issue:
    logged = any(entry["event_id"] == event["event_id"] for entry in layout.history.log.data or ())
    return assessment_session._issue(
        "operation-out-of-order",
        f"the operation {event['event_id']!r} ({event['event_type']}, by {event['actor']!r} at "
        f"{event['occurred_at']}) was made when the operations before it had left this session "
        f"{phase or 'not yet created'!r}, and no command makes it then: {layout.manifest_name} had "
        "been put back to an earlier status, or the session was changed outside the workbench. "
        + (
            "Nothing recorded can be taken back, so there is no repair for that: assess in a new "
            "session against the same frozen plan"
            if logged
            # Only the manifest holds it: an old copy, from before the operations that are logged.
            else "The audit log does not hold it. There is no repair for that: put back the "
            f"{layout.manifest_name} the last command wrote"
        ),
        location=str(event["event_id"]),
    )


def _status_is_behind(layout: SessionLayout) -> bool:
    """Whether the operations say what to set the status to. Not over one made out of order."""
    reached = layout.history.phase
    if layout.history.misplaced is not None:
        return False
    return reached is not None and assessment_session._PHASES.index(
        layout.status
    ) < assessment_session._PHASES.index(reached)


def _session_closed_issue(layout: SessionLayout, verb: str) -> Optional[Issue]:
    """`session-closed` when `layout`'s session may not be written to at all any more.

    The recording phase's terminal refusal, and the exact inverse of `session-not-open`: one code
    per direction, the pairing `session-open` / `session-not-open` already establishes. `closed` is
    terminal -- nothing is appended to a session whose record is complete, and nothing re-opens it.

    **Asked first, ahead of every other status guard**, and that ordering is load-bearing rather
    than stylistic: :func:`_session_not_open_issue` refuses *every* non-open status with
    `session-not-open`, so a closed check placed after it would be dead code and a closed session
    would be told its status is "not yet open" -- the opposite of what is true about it. Both of the
    other two status helpers therefore **delegate here before asking their own question**, which is
    what makes the ordering a property of the helpers rather than of each caller's discipline:
    :func:`_session_open_issue` because a closed session is more frozen than an open one, not less,
    and answering `session-open` about it would misstate its status; :func:`_session_not_open_issue`
    for the reason above. A verb needs only the one guard its own phase is about.
    """
    if layout.status != assessment_session.CLOSED_STATUS:
        # Closed, for all its manifest shows. Every guard comes through here, so this is the one
        # place where a session put back to an earlier status is stopped.
        return _status_issue(layout)
    return assessment_session._issue(
        "session-closed",
        f"this session is closed, so {verb} is refused: `session close --confirm` recorded that "
        "its input checkpoint, its trials and its control-point outcomes are complete, and nothing "
        "is added to a session after that. Closing is terminal -- the remedy for a session closed "
        "in error is a new session against the same frozen plan.",
    )


def _session_open_issue(layout: SessionLayout, verb: str) -> Optional[Issue]:
    """`session-open` when `layout`'s session may no longer be declared into.

    One place for the rule every declaring-phase verb shares: an opened session is immutable in
    exactly the way a frozen workspace is, and for the same reason -- the participant register, the
    declarations and the plan binding are what every later record attributes to, so they stop being
    changeable at the moment recording may begin. This is the session's analogue of M2Da's
    `workspace-frozen`.

    A **closed** session is refused here too, and with its own code rather than this one: it is the
    open session's frozen-ness plus a completed record, and telling an assessor "this session is
    open" about a session that is not would be the one thing a status message must never do. See
    :func:`_session_closed_issue`, which this defers to before asking its own question.
    """
    closed = _session_closed_issue(layout, verb)
    if closed is not None:
        return closed
    if layout.status != assessment_session.OPEN_STATUS:
        return None
    return assessment_session._issue(
        "session-open",
        f"this session is open, so {verb} is refused: its participant register, its developer "
        "declarations and its plan binding are frozen, and every record made from here attributes "
        "to them. Open a new session against the same plan if the declarations need to change.",
    )


def _session_not_open_issue(layout: SessionLayout, verb: str) -> Optional[Issue]:
    """`session-not-open` when `layout`'s session may not be recorded against yet.

    The exact inverse of :func:`_session_open_issue`, and the recording phase's counterpart of it.
    Every record M3A-2 defines attributes to the participant register, to the developer declarations
    and to the plan binding, and those three become immutable only at `session open --confirm` -- so
    a trial started while the register can still change would attribute to a register that is not
    yet the one the record cites. One place for the rule, for the reason its inverse has one: a
    condition expressed once per verb is a condition with one spelling per verb.

    **A closed session is refused here too, with its own code**, by deferring to
    :func:`_session_closed_issue` first -- exactly as :func:`_session_open_issue` does, and for the
    same reason: this function refuses *every* non-open status, so a closed session asked only this
    question would be told its status is "not yet open", which is the opposite of what is true about
    it. The deferral belongs here rather than in the callers. Every one of the ten recording verbs
    used to open with the closed check and then this one, in that order, each carrying the same
    comment explaining why the order mattered; that is a property of this helper written down ten
    times, and the tenth copy would be the one that got the order wrong.
    """
    closed = _session_closed_issue(layout, verb)
    if closed is not None:
        return closed
    if layout.status == assessment_session.OPEN_STATUS:
        return None
    return assessment_session._issue(
        "session-not-open",
        f"this session's status is {layout.status!r}, so {verb} is refused: recording attributes "
        "to the participant register, the developer declarations and the plan binding, and those "
        "three are frozen -- and therefore citable -- only by `session open --confirm`.",
    )


def _tracks_trial(layout: SessionLayout, trial_id: str) -> bool:
    """Does this session track a trial-execution record with the id `trial_id`?

    The one question `trial_records.load_trial` and `evidence_service.get_evidence_view`'s `--trial`
    filter ask of an operator-supplied trial id, asked here rather than in each of them: two
    modules answering `trial-unknown` from two hand-written membership tests is one condition with
    two spellings, and the two already drift in their prose.

    Asked through :func:`assessment_session._is_trial_object_name`, exactly as
    :func:`_tracks_evidence` is asked through its own recognizer -- the naming rule and the
    recognizer stay one pair even where, as here, no second slot shares the prefix.
    """
    name = assessment_session._trial_object_name(trial_id)
    return assessment_session._is_trial_object_name(name) and name in layout.objects


def _tracks_evidence(layout: SessionLayout, intake_id: str) -> bool:
    """Does this session track an evidence-intake **record** with the id `intake_id`?

    The one question `trial_service._check_evidence_refs` and `evidence_service._check_supersedes`
    ask of an operator-supplied intake id, asked here rather than in each of them, and asked through
    :func:`assessment_session._is_evidence_object_name` rather than by testing
    `_evidence_object_name(id) in layout.objects` alone. That composition alone is not the question:
    the copied bytes of an intake are tracked under
    `_bytes_object_name(_evidence_object_name(id))`, which is ``"evidence-" + id + "_bytes"`` -- so
    the id ``<intake_id>_bytes`` composes the *bytes* slot's name exactly, and a raw membership test
    would accept it as if it named a record. A trial could then cite, and an intake supersede, a
    reference that resolves to no record on any read, which is the one failure both checks exist to
    prevent.

    The recognizer is asked because it is where the record/bytes distinction already lives -- the
    reason it exists at all -- rather than because a second prefix rule is spelled here.
    """
    name = assessment_session._evidence_object_name(intake_id)
    return assessment_session._is_evidence_object_name(name) and name in layout.objects


def _tracks_input_checkpoint(layout: SessionLayout, input_checkpoint_id: str) -> bool:
    """Does this session track an input-checkpoint record with the id `input_checkpoint_id`?

    The one question every verb that cites an `icp-` id asks of it, asked here rather than in each
    of them, and asked through :func:`assessment_session._is_input_checkpoint_object_name` rather
    than by testing `_input_checkpoint_object_name(id) in layout.objects` alone -- the composition
    alone is not the question, for the reason :func:`_tracks_evidence` states about its own: a
    `chk-` id handed to this lookup composes a name the session may genuinely track, and a raw
    membership test would accept a procedural checkpoint as if it were the input checkpoint.
    """
    name = assessment_session._input_checkpoint_object_name(input_checkpoint_id)
    return assessment_session._is_input_checkpoint_object_name(name) and name in layout.objects


def _tracks_checkpoint(layout: SessionLayout, checkpoint_record_id: str) -> bool:
    """Does this session track a procedural checkpoint record with the id `checkpoint_record_id`?

    The one question every verb citing a `chk-` id asks of it -- `checkpoint --supersedes`,
    `evidence-add --checkpoint`, the resolution verb's `checkpoint_ref`, a gate record's
    `checkpoint_refs`, and the read paths that resolve a trial's `checkpoint_refs` -- asked here
    rather than in each of them, and here at the bottom of the stack rather than in
    `checkpoint_service`: `evidence_service` must existence-check `binding.checkpoint_ref` and must
    **not** import `checkpoint_service`, which sits above it. A naming rule more than one service
    reads belongs to the module they both depend on (M3A-2a Task 1), and that is what keeps the two
    services acyclic.

    Asked through :func:`assessment_session._is_checkpoint_object_name` rather than by testing
    `_checkpoint_object_name(id) in layout.objects` alone, for the reason :func:`_tracks_evidence`
    states about its own: the composition alone is not the question, because an `icp-` id composes a
    name the session may genuinely track and a raw membership test would accept the input checkpoint
    as if it were a control-point outcome.
    """
    name = assessment_session._checkpoint_object_name(checkpoint_record_id)
    return assessment_session._is_checkpoint_object_name(name) and name in layout.objects


def _tracks_resolution(layout: SessionLayout, resolution_id: str) -> bool:
    """Does this session track an evidence-resolution record with the id `resolution_id`?

    The one question every verb citing a `res-` id asks of it -- `checkpoint --resolution` and the
    read paths that resolve a checkpoint's `resolution_refs` -- asked here rather than in each of
    them, and here at the bottom of the stack for the reason :func:`_tracks_checkpoint` gives.
    Asked through :func:`assessment_session._is_resolution_object_name` rather than by testing
    `_resolution_object_name(id) in layout.objects` alone, so an identifier from another namespace
    resolves to nothing whatever the session happens to track.
    """
    name = assessment_session._resolution_object_name(resolution_id)
    return assessment_session._is_resolution_object_name(name) and name in layout.objects


def comparison_objects(layout: SessionLayout) -> tuple[str, ...]:
    """The object names of every comparison record this session's manifest tracks, sorted."""
    return tuple(
        sorted(
            name for name in layout.objects if assessment_session._is_comparison_object_name(name)
        )
    )


# The records against the operations that wrote them (M3C). `session.yaml` says which file holds each
# record, and content addressing says that the file is the one it names: between them, whoever edits
# the manifest can replace a record or drop it. Every verb that writes one states its digest in its
# operation, so the audit log says what the manifest should hold.

#: `{operation type: ((the detail's id key, the slot of that id, the detail's digest key), ...)}`,
#: for every operation that writes a record and states its digest. `comparison-recorded` also files
#: three intakes and `declaration-recorded` states no digest of its document: see :func:`_statements`
#: and :func:`session_declarations._check_declared`. The other operations (init, open, close,
#: repair) write no record.
_STATEMENTS = {
    assessment_session.PARTICIPANT_ADDED_OPERATION_TYPE: (
        (
            "register_id",
            lambda _: assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
            "content_hash",
        ),
    ),
    assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE: (
        (
            "register_id",
            lambda _: assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
            "content_hash_after",
        ),
    ),
    assessment_session.TRIAL_STARTED_OPERATION_TYPE: (
        ("trial_id", assessment_session._trial_object_name, "content_hash"),
    ),
    assessment_session.TRIAL_ACTION_RECORDED_OPERATION_TYPE: (
        ("trial_id", assessment_session._trial_object_name, "content_hash"),
    ),
    assessment_session.TRIAL_CLOSED_OPERATION_TYPE: (
        ("trial_id", assessment_session._trial_object_name, "content_hash"),
    ),
    assessment_session.EVIDENCE_ADDED_OPERATION_TYPE: (
        ("intake_id", assessment_session._evidence_object_name, "content_hash"),
    ),
    assessment_session.INPUT_CHECKPOINT_STARTED_OPERATION_TYPE: (
        ("input_checkpoint_id", assessment_session._input_checkpoint_object_name, "content_hash"),
    ),
    assessment_session.INPUT_FACT_RECORDED_OPERATION_TYPE: (
        ("input_checkpoint_id", assessment_session._input_checkpoint_object_name, "content_hash"),
    ),
    assessment_session.INPUT_CHECKPOINT_CLOSED_OPERATION_TYPE: (
        ("input_checkpoint_id", assessment_session._input_checkpoint_object_name, "content_hash"),
    ),
    assessment_session.CHECKPOINT_RECORDED_OPERATION_TYPE: (
        ("checkpoint_record_id", assessment_session._checkpoint_object_name, "content_hash"),
        ("trial_ref", assessment_session._trial_object_name, "trial_content_hash_after"),
    ),
    assessment_session.RESOLUTION_RECORDED_OPERATION_TYPE: (
        ("resolution_id", assessment_session._resolution_object_name, "content_hash"),
    ),
    assessment_session.GATE_RECORDED_OPERATION_TYPE: (
        ("gate_record_id", assessment_session._gate_record_object_name, "content_hash"),
    ),
    assessment_session.COMPARISON_RECORDED_OPERATION_TYPE: (
        ("comparison_id", assessment_session.comparison_object_name, "content_hash"),
    ),
}


#: `{operation type: the status a session has once that operation is committed}`. A repair is the one
#: that says nothing: it happens in any status. Every recording verb requires an open session.
_PHASE_REACHED = {
    **dict.fromkeys(_STATEMENTS, assessment_session.OPEN_STATUS),
    assessment_session.INIT_OPERATION_TYPE: assessment_session.INITIAL_STATUS,
    assessment_session.PARTICIPANT_ADDED_OPERATION_TYPE: assessment_session.DECLARING_STATUS,
    assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE: assessment_session.DECLARING_STATUS,
    assessment_session.DECLARATION_RECORDED_OPERATION_TYPE: assessment_session.DECLARING_STATUS,
    assessment_session.OPEN_OPERATION_TYPE: assessment_session.OPEN_STATUS,
    assessment_session.SESSION_CLOSED_OPERATION_TYPE: assessment_session.CLOSED_STATUS,
    assessment_session.REPORT_PUBLISHED_OPERATION_TYPE: assessment_session.CLOSED_STATUS,
}

#: `{operation type: the statuses its verb accepts}`, `None` before there is a session. This release
#: refuses the rest, but an earlier one took the status from the manifest alone, and what it recorded
#: after the status was put back is in the log, out of order. A repair is again the one that says
#: nothing.
_PHASES_ACCEPTED: dict[str, tuple[Optional[str], ...]] = {
    **dict.fromkeys(_STATEMENTS, (assessment_session.OPEN_STATUS,)),
    assessment_session.INIT_OPERATION_TYPE: (None,),
    assessment_session.PARTICIPANT_ADDED_OPERATION_TYPE: (
        assessment_session.INITIAL_STATUS,
        assessment_session.DECLARING_STATUS,
    ),
    assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE: (assessment_session.DECLARING_STATUS,),
    assessment_session.DECLARATION_RECORDED_OPERATION_TYPE: (
        assessment_session.INITIAL_STATUS,
        assessment_session.DECLARING_STATUS,
    ),
    assessment_session.OPEN_OPERATION_TYPE: (assessment_session.DECLARING_STATUS,),
    assessment_session.SESSION_CLOSED_OPERATION_TYPE: (assessment_session.OPEN_STATUS,),
    assessment_session.REPORT_PUBLISHED_OPERATION_TYPE: (assessment_session.CLOSED_STATUS,),
}


@dataclass(frozen=True)
class _History:
    """The operations one loaded manifest came from, and what they state."""

    #: The whole audit log as `audit.read_audit_log` answered it.
    log: Result
    #: Why the log proves nothing, or `None`.
    refusal: Optional[WorkbenchError]
    #: `{object name: every digest stated for it, oldest first}`.
    stated: Mapping[str, tuple[Any, ...]]
    #: `{object name: the last event that declared it}`.
    declared: Mapping[str, Mapping[str, Any]]
    #: The slots of the intakes that a comparison filed.
    compared: frozenset[str]
    #: Those of them that hold the validation record it was given.
    supplied: frozenset[str]
    #: `{intake id: the id of the intake that superseded it}`, the first where two did.
    superseded: Mapping[str, str]
    publications: tuple[Mapping[str, Any], ...]
    #: The `detail` of `session-init`, which states where the plan of record is.
    binding: Mapping[str, Any]
    #: The furthest status any operation reached, or `None` when none of them says.
    phase: Optional[str]
    #: The first operation made in a status that does not accept it, and that status.
    misplaced: Optional[tuple[Mapping[str, Any], Optional[str]]]


def _read_history(layout: SessionLayout) -> _History:
    """:attr:`SessionLayout.history`, read from the log and the manifest's last operation."""
    log = audit.read_audit_log(layout.root)
    refusal = None
    if not log.ok:
        refusal = WorkbenchError(
            audit.log_refusal_issue(
                layout.root, log, consequence="nothing shows that this session's records are whole"
            )
        )
    events = _committed_events(layout, log.data)
    stated: dict[str, tuple[Any, ...]] = {}
    declared: dict[str, Mapping[str, Any]] = {}
    compared: set[str] = set()
    supplied: set[str] = set()
    superseded: dict[str, str] = {}
    phase: Optional[str] = None
    misplaced = None
    for event in events:
        reached = _PHASE_REACHED.get(event["event_type"])
        if reached is not None:
            if misplaced is None and phase not in _PHASES_ACCEPTED[event["event_type"]]:
                misplaced = (event, phase)
            if phase is None or assessment_session._PHASES.index(
                reached
            ) > assessment_session._PHASES.index(phase):
                phase = reached
        for earlier, later in _supersessions(event):
            superseded.setdefault(earlier, later)
        for name, digest in _statements(event):
            stated[name] = (*stated.get(name, ()), digest)
            if event["event_type"] == assessment_session.COMPARISON_RECORDED_OPERATION_TYPE:
                compared.add(name)
        if event["event_type"] == assessment_session.COMPARISON_RECORDED_OPERATION_TYPE:
            filed = event["detail"].get("evidence")
            record = filed.get("validation_record") if isinstance(filed, Mapping) else None
            intake_id = record.get("intake_id") if isinstance(record, Mapping) else None
            if isinstance(intake_id, str):
                supplied.add(assessment_session._evidence_object_name(intake_id))
        if event["event_type"] == assessment_session.DECLARATION_RECORDED_OPERATION_TYPE:
            kind, ref = event["detail"].get("kind"), event["detail"].get("ref")
            if isinstance(kind, str) and (ref is None or isinstance(ref, str)):
                declared[assessment_session.declaration_object_name(kind, ref)] = event

    def of_type(operation_type: str) -> tuple[Mapping[str, Any], ...]:
        return tuple(event for event in events if event["event_type"] == operation_type)

    return _History(
        log=log,
        refusal=refusal,
        stated=stated,
        declared=declared,
        compared=frozenset(filter(assessment_session._is_evidence_object_name, compared)),
        supplied=frozenset(supplied),
        superseded=superseded,
        publications=of_type(assessment_session.REPORT_PUBLISHED_OPERATION_TYPE),
        binding=next(
            (event["detail"] for event in of_type(assessment_session.INIT_OPERATION_TYPE)), {}
        ),
        phase=phase,
        misplaced=misplaced,
    )


def _committed_events(
    layout: SessionLayout, logged: Sequence[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """Every operation committed up to the manifest `layout` was loaded from.

    The manifest is replaced before its operation is logged, so a crash leaves that one operation
    in the manifest alone. An operation with an entry is read from the log: the manifest's copy is
    as easily edited as the rest of the manifest.

    Entries **after** the manifest's last operation are either another command's, committed since
    this unlocked read loaded the manifest, or the trace of a manifest put back to an earlier state.
    The manifest as it is now tells the two apart. Only an interrupted repair also leaves one, the
    publication it was adopting.
    """
    events = list(logged)
    if layout.last_operation is None:
        return events
    last = audit.audit_event_for_operation(layout.last_operation)
    ids = [event["event_id"] for event in events]
    if last["event_id"] not in ids:
        return [*events, last]
    position = ids.index(last["event_id"]) + 1
    if position < len(events) and _replaced_since(layout):
        return events[:position]
    return events


def _replaced_since(layout: SessionLayout) -> bool:
    """Has another command replaced the manifest since `layout` was loaded from it?"""
    try:
        return _load_layout(layout.root) != layout
    except WorkbenchError:
        return True


def _statements(event: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """`[(object name, the digest stated for it)]` of one operation. A `detail` has no schema."""
    detail = event["detail"]
    entries = [
        (detail.get(key), slot, detail.get(digest))
        for key, slot, digest in _STATEMENTS.get(event["event_type"], ())
    ]
    filed = detail.get("evidence")
    if event["event_type"] == assessment_session.COMPARISON_RECORDED_OPERATION_TYPE and isinstance(
        filed, Mapping
    ):
        entries.extend(
            (
                entry.get("intake_id"),
                assessment_session._evidence_object_name,
                entry.get("content_hash"),
            )
            for entry in filed.values()
            if isinstance(entry, Mapping)
        )
    return [(slot(key), digest) for key, slot, digest in entries if isinstance(key, str)]


def _supersessions(event: Mapping[str, Any]) -> list[tuple[str, str]]:
    """`[(superseded intake id, superseding intake id)]` of one operation."""
    detail = event["detail"]
    entries: list[Any] = []
    if event["event_type"] == assessment_session.EVIDENCE_ADDED_OPERATION_TYPE:
        entries = [detail]
    elif event["event_type"] == assessment_session.COMPARISON_RECORDED_OPERATION_TYPE:
        filed = detail.get("evidence")
        entries = list(filed.values()) if isinstance(filed, Mapping) else []
    return [
        (entry["supersedes"], entry["intake_id"])
        for entry in entries
        if isinstance(entry, Mapping)
        and isinstance(entry.get("supersedes"), str)
        and isinstance(entry.get("intake_id"), str)
    ]


def _is_rewritten_object_name(name: str) -> bool:
    """Is `name` the slot of a record that a later operation writes again?"""
    return (
        name == assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME
        or assessment_session._is_trial_object_name(name)
        or assessment_session._is_input_checkpoint_object_name(name)
    )


def _check_recorded(
    layout: SessionLayout, name: str, document: Mapping[str, Any], *, code: str
) -> None:
    """Refuse (`code`) a record that is not the one the session's operations state.

    For a record written once, every operation that names it must state this one. For one written
    again, the last that did. Says nothing over a log that cannot be read: :func:`_lost_records`
    reports that once for the kind, and each record would only repeat it.
    """
    history = layout.history
    if history.refusal is not None:
        return
    stated = history.stated.get(name, ())
    if _is_rewritten_object_name(name):
        stated = stated[-1:]
    if not stated or set(map(str, stated)) != {storage.content_digest(document)}:
        raise _unrecorded(name, code=code, stated=bool(stated))


def _unrecorded(name: str, *, code: str, stated: bool) -> WorkbenchError:
    return WorkbenchError(
        code=code,
        message=(
            f"the record tracked as {name!r} "
            + (
                "is not what the operation that recorded it states"
                if stated
                else "is in no operation this session's audit log holds"
            )
            + ": the session was changed outside the workbench"
        ),
        location=f"objects.{name}",
    )


def _lost_records(
    layout: SessionLayout, recognizes: Callable[[str], bool], *, code: str
) -> list[WorkbenchError]:
    """A refusal (`code`) for every record of one kind that the session recorded and no longer
    tracks, or the log's own when it cannot be read.

    No command drops a record, and what a dropped one said is gone with it: the conflict it raised,
    the gate it triggered, or that it superseded another, which would then be current again. So each
    reader of a kind counts these among the records it could not read.
    """
    history = layout.history
    if history.refusal is not None:
        return [history.refusal]
    return [
        WorkbenchError(
            code=code,
            message=(
                f"the audit log says the record {name!r} was recorded, and this session does not "
                "track it: the session was changed outside the workbench"
            ),
            location=f"objects.{name}",
        )
        for name in sorted({*history.stated, *history.declared})
        if recognizes(name) and name not in layout.objects
    ]


def _lost_register(layout: SessionLayout) -> list[WorkbenchError]:
    return _lost_records(
        layout,
        lambda name: name == assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        code="participant-register-invalid",
    )


def _lost_publication(layout: SessionLayout) -> Optional[Issue]:
    """`report-record-invalid` when the session published a report and does not track it."""
    if (
        assessment_session.REPORT_RECORD_OBJECT_NAME in layout.objects
        or not layout.history.publications
    ):
        return None
    return assessment_session._issue(
        "report-record-invalid",
        "this session published its report, as the operation "
        f"{layout.history.publications[-1]['event_id']!r} says, and {layout.manifest_name} does "
        "not track one. A session publishes once, so it is not published again. With the original "
        f"{assessment_session.REPORT_DIRECTORY_NAME}/ in place, `{layout.repair_command}` tracks "
        "it again; without it, the remedy is a new session against the same frozen plan",
        f"objects.{assessment_session.REPORT_RECORD_OBJECT_NAME}",
    )
