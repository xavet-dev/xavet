"""Creating, reading and opening an assessment session (M3A-1).

:func:`init_session` creates the session root, :func:`read_session` describes it, and
:func:`open_session` ends the declaring phase. The other verbs over the same root have their own
modules: `participant_service` and `declaration_service` for what is declared before the opening,
`session_view_service`, `session_close_service` and `session_repair_service` for the rest.

The session's counterpart of `intake_service.py` / `plan_service.py`: every verb here takes a
`root`, returns a :class:`~tools.assessment.workbench.errors.Result` and **does not raise**, so the
CLI handler above it makes exactly one call and returns what it returned. Below this boundary the
ordinary convention holds -- helpers raise :class:`WorkbenchError` and each service catches it at
its own edge.

The CLI is the release-bearing interface for these workflows, and these rules bind: the work is
implemented once, here, over the shared domain services; the CLI contains no assessment logic;
consequential actions require explicit confirmation and enter the audit trail; and no supported
workflow requires hand-editing a machine-readable artifact. Each function is shaped so a later
`xavet/1` `session.*` method can dispatch onto exactly one of them, which is the rule M2Db-1's five
read-only methods already follow -- but no protocol method is added by this milestone.

**A session binds to a frozen plan, and only to a frozen plan.** `init_session` refuses a workspace
that has not published a bundle, because the plan of record is what a session's trials are
attributable to; there is no such thing here as a session against a draft. What it copies out of that
bundle is the *content hashes*, not the artifacts: the binding is by content, and `source_root` is a
resolution hint whose bytes are re-verified on every read (Task 6).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Union, cast

from tools.assessment import _filesystem
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    commit,
    frozen_bundle,
    lock,
    participant_register,
    session_declarations,
    session_manifest,
    workspace,
)
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
)

#: The two shared readers this module still publishes under its own name, re-exported from
#: `assessment_session` where M3A-2a Task 1 moved them. `session_setup_commands.py` builds
#: `--kind`'s choices through `session_service.declaration_kinds`, and the naming rule is part of
#: the same closed set -- so both keep the address every caller already knows while the definition
#: sits at the bottom of the stack, where `trial_service` and `evidence_service` can reach it
#: without importing a service above them.
declaration_kinds = assessment_session.declaration_kinds
declaration_object_name = assessment_session.declaration_object_name


def _initializable_issues(root: Path) -> list[Issue]:
    """Everything that stops `root` from becoming a session root, before anything is created.

    The session's copy of `workspace._initializable_issues`, in the session's own code vocabulary
    (`session-already-initialized`, `session-not-empty`, `session-root-invalid`) -- the four M2Da
    refusals applied to a different root. The lock filename is excepted from the emptiness check for
    the reason `workspace.py` excepts it: the lock is transient runtime state, never a tracked
    object, and a stale one left by a crashed process must not make an otherwise-empty directory
    permanently un-initializable. It is `.workspace.lock` here too -- the session reuses M2Da's lock
    module unchanged, name included, rather than threading a second name through six `Issue.location`
    values in a recovery-critical module to change a string no user types.
    """
    try:
        root_exists = _filesystem.exists(root)
        is_directory = _filesystem.is_dir(root)
        initialized = _filesystem.exists(root / assessment_session.SESSION_MANIFEST_NAME)
    except OSError as exc:
        # `exists` answers "no" for a missing path, not for every failure: a component too long for
        # the filesystem (`ENAMETOOLONG`) surfaces as an `OSError` here.
        # That is an unusable root the assessor typed, reported like any other rather than escaping
        # as the exit-3 programming bug it is not.
        return [
            assessment_session._issue(
                "session-root-invalid",
                f"cannot inspect {root} before initializing it: {exc}",
                location=str(root),
            )
        ]

    if not root_exists:
        return []

    if not is_directory:
        return [
            assessment_session._issue(
                "session-root-invalid",
                f"{root} exists and is not a directory, so it cannot become a session",
                location=str(root),
            )
        ]

    if initialized:
        return [
            assessment_session._issue(
                "session-already-initialized",
                f"{root} is already an assessment session (it has a "
                f"{assessment_session.SESSION_MANIFEST_NAME}); refusing to re-initialize it, which "
                "would discard its history",
            )
        ]

    try:
        entries = sorted(
            entry.name for entry in root.iterdir() if entry.name != lock.WORKSPACE_LOCK_NAME
        )
    except OSError as exc:
        return [
            assessment_session._issue(
                "session-root-invalid",
                f"cannot inspect {root} before initializing it: {exc}",
                location=str(root),
            )
        ]

    if entries:
        return [
            assessment_session._issue(
                "session-not-empty",
                f"{root} is not empty and is not an assessment session (it contains "
                + ", ".join(repr(name) for name in entries[:5])
                + (", ..." if len(entries) > 5 else "")
                + "); initialize a session in an empty or new directory instead",
                location=str(root),
            )
        ]
    return []


def _plan_binding(
    from_frozen: Union[str, Path], *, actor: str
) -> tuple[Optional[dict], list[Issue]]:
    """The `plan_binding` for a session against the workspace at `from_frozen`, or the issues.

    Reads only, and creates nothing. Three refusals and no fourth:

    - `workspace-not-frozen` -- the workspace exists and its status is not `frozen`. A session binds
      to the plan **of record**, and a plan that can still be rebuilt is not one.
    - `frozen-bundle-missing` -- the status says `frozen` and there is no `frozen/` at all, exactly
      the meaning `workspace.validate_workspace` already gives that code.
    - `frozen-bundle-invalid` -- whatever `frozen_bundle._frozen_bundle_record` reports about a bundle it
      will not adopt, passed through unchanged rather than restated. That function already owns the
      containment guard (a `frozen/` symlinked out of the workspace is not a plan of record) and the
      JSON-plainness check, and a second opinion here would be a second place for them to drift.

    Every failure `workspace._load_layout` raises reaches the caller as its own code
    (`workspace-not-found` for a path that is not a workspace at all, and the manifest family).
    """
    source = Path(from_frozen)
    try:
        source_layout = workspace._load_layout(source)
    except WorkbenchError as exc:
        return None, [exc.issue]

    if source_layout.status != workspace.FROZEN_STATUS:
        return None, [
            assessment_session._issue(
                "workspace-not-frozen",
                f"{source} has status {source_layout.status!r}, not "
                f"{workspace.FROZEN_STATUS!r}: a session is conducted against a published plan of "
                "record, and a plan that can still be rebuilt is not one. Run `xavet plan freeze "
                "--confirm` in that workspace first.",
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]

    record, issues = frozen_bundle._frozen_bundle_record(source)
    if issues:
        return None, issues
    if record is None:
        return None, [
            assessment_session._issue(
                "frozen-bundle-missing",
                f"{source} says it is frozen, but it has no "
                f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ directory at all: the published plan of record "
                "is gone, so there is nothing for a session to be bound to.",
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]

    binding = {
        "freeze_id": record["freeze_id"],
        "frozen_at": record["frozen_at"],
        # Who published the plan, carried here so the session can name that assessor without
        # reaching back into a workspace that may later be unreachable. Distinct from `bound_by`:
        # whoever conducts an assessment need not be whoever froze its plan.
        "frozen_by": record["actor"],
        "profile_id": record["profile_id"],
        "review_id": record["review_id"],
        "content_hashes": dict(record["content_hashes"]),
        # Absolute and fully resolved at bind time, and re-resolved identically on every read
        # (Task 6). A relative path or a symlinked one would make the recorded provenance depend on
        # where the CLI happened to be invoked from.
        "source_root": _filesystem.realpath(source),
        "bound_at": commit._now_utc_iso(),
        "bound_by": actor,
    }
    return binding, []


def init_session(root: Union[str, Path], *, from_frozen: Union[str, Path], actor: str) -> Result:
    """Create a session root bound to the frozen plan published by the workspace at `from_frozen`.

    Creates the nine session subdirectories (:data:`SESSION_SUBDIRECTORIES`) -- `participants/`,
    `declarations/`, `trials/`, `evidence/`, `checkpoints/`, `resolutions/`, `gates/`,
    `comparisons/` and `audit/`, of which `trials/` and `evidence/` were added by M3A-2a for the
    records an open session exists to produce, the three after them by M3A-2b for the checkpoint
    half, and `comparisons/` by M3C for the comparison records: `checkpoints/` holds
    both the session's one manifest-backed input checkpoint and every procedural control-point
    outcome (told apart by the `icp-`/`chk-` prefix of the object name, not by the directory),
    `resolutions/` holds a recorded resolution of an evidence conflict, and `gates/` the G0-G5
    execution records. All nine exist from `init` and most stay empty for the whole `new`/
    `declaring` phase, which is deliberate: a directory created up front is one the recovery
    protocol never has to create mid-commit, and an empty one is not a defect -- `session validate`
    reports a missing directory the only way it can matter, as `missing-tracked-object`, when a
    tracked object claims to live in it -- and commits the first
    `session.yaml` through the ordinary commit protocol, so the session carries a `session-init`
    `last_operation` and a matching audit entry from its first instant -- the same discipline
    `workspace.init_workspace` follows, and for the same reason: a root whose first write bypassed
    the protocol would have one unaudited operation forever.

    Refuses, **creating nothing**, for a root that cannot become a session
    (`session-already-initialized`, `session-not-empty`, `session-root-invalid`), a source that is
    not a frozen workspace (`workspace-not-frozen`, `frozen-bundle-missing`,
    `frozen-bundle-invalid`, or any `workspace._load_layout` code), and an unusable `actor`
    (`operation-invalid`). The operation record is minted after the binding is read but still before
    any directory is created, so every one of those leaves the filesystem untouched.
    """
    root = Path(root)

    issues = _initializable_issues(root)
    if issues:
        return Result.failure(issues)

    binding, issues = _plan_binding(from_frozen, actor=actor)
    if issues:
        return Result.failure(issues)

    session_id = assessment_session.SESSION_ID_PREFIX + uuid.uuid4().hex
    try:
        operation = commit.prepare_operation(
            operation_type=assessment_session.INIT_OPERATION_TYPE,
            actor=actor,
            detail={
                "session_id": session_id,
                "session_version": assessment_session.SESSION_VERSION,
                "created_directories": list(assessment_session.SESSION_SUBDIRECTORIES),
                # No issues, so there is a binding.
                "freeze_id": cast(dict, binding)["freeze_id"],
                "source_root": cast(dict, binding)["source_root"],
            },
        )
    except WorkbenchError as exc:
        return exc.as_result()

    try:
        for subdirectory in assessment_session.SESSION_SUBDIRECTORIES:
            (root / subdirectory).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return Result.failure(
            assessment_session._issue(
                "session-unwritable",
                f"cannot create the session directories under {root}: {exc}",
                location=str(root),
            )
        )

    # A layout with no `last_operation`: the one state in which the commit protocol's self-defending
    # precondition has nothing to check, because no prior operation exists to be unaudited.
    layout = session_manifest.SessionLayout(
        root=root,
        session_version=assessment_session.SESSION_VERSION,
        session_id=session_id,
        status=assessment_session.INITIAL_STATUS,
        plan_binding=cast(dict, binding),
        objects={},
        last_operation=None,
    )
    result = commit.commit_workspace_change(root, layout=layout, prepared_operation=operation)
    if not result.ok:
        return result

    # Re-read what was just written, so the descriptor returned is the manifest that is actually on
    # disk and loadable -- not the in-memory assumption that produced it.
    return read_session(root)


def read_session(root: Union[str, Path]) -> Result:
    """Load `root`'s session and return its descriptor as a plain JSON tree.

    A pure read: nothing is created, repaired or rewritten, and a session left inconsistent by an
    interrupted commit still opens (diagnosing that is `validate_session`'s job, Task 11). Every
    failure :func:`session_manifest._load_layout` raises is converted here into a failed
    :class:`Result`, because this is a public service boundary.

    Named `read_session` rather than `open_session` because the latter is the **verb**
    (:func:`open_session`, Task 9): a session's `open` lifecycle status and "open a file" are
    unrelated senses of one English word, and the transition is the one that has a claim on it.
    """
    try:
        layout = session_manifest._load_layout(root)
    except WorkbenchError as exc:
        return exc.as_result()
    return Result.success({"session": session_manifest.session_descriptor(layout)})


def _pre_transition_summary(layout: Any, declarations: Optional[dict]) -> dict:
    """What an assessor needs to see beside a refusal to act on it.

    Deliberately tolerant of a broken session: this is built *for* the failure path, so a register
    or a declaration that cannot be read contributes what it can rather than raising a second
    failure over the first one -- `declarations` is `None` when they could not be read at all, and
    is passed in rather than loaded here so one `open_session` reads every declaration document
    once instead of once per consumer.
    """
    participant_count: Optional[int] = None
    declared_kinds: list = []
    try:
        register = participant_register.load_participant_register(layout)
        participant_count = len(register["participants"])
    except WorkbenchError:
        participant_count = None
    if declarations is not None:
        if declarations["configuration-baseline"] is not None:
            declared_kinds.append("configuration-baseline")
        declared_kinds.extend(
            f"developer-instructions:{ref}"
            for ref in sorted(declarations["developer-instructions"])
        )

    return {
        "status": layout.status,
        "session_id": layout.session_id,
        "plan_binding": dict(layout.plan_binding),
        "participant_count": participant_count,
        "declared_kinds": declared_kinds,
    }


def _declaration_completeness_issues(layout: Any, declarations: dict) -> list[Issue]:
    """Whether the session declares everything the bound plan says its operator will need.

    Takes the already-loaded `declarations`: its one caller has them, and reading every declaration
    document a second time to answer a question the first read already answered would be one more
    chance for the two reads to disagree.
    """
    issues: list[Issue] = []
    if declarations["configuration-baseline"] is None:
        issues.append(
            assessment_session._issue(
                "declaration-missing",
                "no configuration-baseline has been declared: the trials of a session run against "
                "one baseline, and a record made without it could not say what it was made under. "
                "Run `xavet session declare --kind configuration-baseline --file <path>`.",
                location="declarations",
            )
        )

    try:
        required = bound_plan.required_instruction_refs(layout)
    except WorkbenchError as exc:
        return issues + [exc.issue]

    declared = set(declarations["developer-instructions"])
    missing = [ref for ref in required if ref not in declared]
    if missing:
        issues.append(
            assessment_session._issue(
                "declaration-missing",
                "the bound plan's test cases name developer instruction sets that have not been "
                f"declared: {missing}. A session cannot open without the instructions its operator "
                "will follow. Run `xavet session declare --kind developer-instructions --ref <ref> "
                "--file <path>` for each.",
                location="declarations",
            )
        )
    return issues


def _opening_refusal(
    root: Path,
    layout: Any,
    *,
    declarations: Optional[dict],
    unreadable_declarations: list[Issue],
    confirmed: bool,
) -> tuple[Optional[dict], list[Issue]]:
    """Checks 2-7 of :func:`open_session`, in its order: the participant register and no issue, or
    no register and what the first check that does not hold refuses with.

    `declarations` is `None` when they could not be read, and `unreadable_declarations` says why.
    """
    # 2. The plan binding.
    verdict = bound_plan.verify_plan_binding(layout)
    if not verdict["verified"]:
        return None, bound_plan._unverified_issues(verdict)

    # 3-4. The register.
    try:
        register = participant_register.load_participant_register(layout)
    except WorkbenchError as exc:
        return None, [exc.issue]

    if not register["participants"]:
        # Unreachable today: the register schema requires at least one participant, so an
        # emptied register is `participant-register-invalid` at step 3 above. Kept anyway --
        # see `open_session`'s docstring, and `declare`'s identical boundary over its own
        # commit point.
        return None, [
            assessment_session._issue(
                "register-incomplete",
                "the participant register declares no participants: every record made in "
                "this session must name who performed it, so a register that can attribute "
                "nothing is not one",
                location="participants",
            )
        ]

    # 5. The declarations.
    # Declarations that could be read are not `None`.
    issues = unreadable_declarations or _declaration_completeness_issues(
        layout, cast(dict, declarations)
    )
    if issues:
        return None, issues

    # 6. The commit precondition -- `commit`'s own function, called rather than restated.
    # It is the same question the commit will ask a moment later, and two spellings of "is
    # this session mid-recovery" would be two things to keep in agreement. Asked here only
    # so the refusal arrives with the pre-transition summary and ahead of the confirmation
    # check, which is what puts "what is actually wrong" in front of "you forgot a flag".
    precondition = commit._precondition_issues(root, layout)
    if precondition:
        return None, precondition

    # 7. Confirmation, last.
    if confirmed is not True:
        return None, [
            assessment_session._issue(
                "confirmation-required",
                "opening a session freezes its participant register, its developer "
                "declarations and its plan binding, and nothing after this point can "
                "change them. Re-run with --confirm to proceed.",
            )
        ]
    return register, []


def _commit_open(
    root: Path,
    layout: Any,
    *,
    register: Mapping[str, Any],
    declared_kinds: list,
    actor: str,
) -> Result:
    """Commit the status `open` with what it freezes, and report the session as it is on disk."""
    result = commit.commit_workspace_change(
        root,
        layout=layout,
        operation_type=assessment_session.OPEN_OPERATION_TYPE,
        actor=actor,
        detail={
            "register_id": register["register_id"],
            "participant_count": len(register["participants"]),
            "declared_kinds": declared_kinds,
            "freeze_id": layout.plan_binding["freeze_id"],
        },
        updated_status=assessment_session.OPEN_STATUS,
    )
    if not result.ok:
        return result

    # Re-read from disk rather than reporting the in-memory assumption that produced the
    # manifest. Through the layout loader directly, not through `read_session`: the calling verb
    # is already wrapped by `except WorkbenchError -> as_result()`, so wrapping the failure
    # in a `Result` here only to unwrap it again would be ceremony over a branch that
    # cannot be taken.
    descriptor = session_manifest.session_descriptor(session_manifest._load_layout(root))

    return Result.success(
        {
            "session": descriptor,
            "opened": True,
            "idempotent": False,
        }
    )


def open_session(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Freeze the session's declarations and let recording begin.

    The terminal declaring-phase transition, and the session's counterpart of `plan freeze`. Its
    checks run in this order, and the order is the design:

    1. **`status == "open"` first**, before every other condition -- an open session's status is
       never `declaring`, so any other ordering would make the idempotent branch unreachable, and a
       script that opens twice must not see a failure the second time. Returns the same success with
       `"idempotent": true`, no second commit and no second audit entry.
    2. the **plan binding verifies** -- a session cannot be opened against a plan of record it
       cannot prove it is still bound to.
    3. a **participant register** exists and re-hashes.
    4. the register holds **at least one participant**. That is the whole rule: no role is required,
       because no record yet exists whose role requirement could be stated, and the register is
       frozen here -- a requirement guessed now could not be relaxed later. Unreachable while
       `participant-register.schema.json` states the same rule as `minItems: 1`, which check 3
       applies one step earlier; kept as the fail-closed boundary this transition puts over itself,
       so a later schema relaxation cannot open a session with nobody in it.
    5. the **declarations are complete**: one `configuration-baseline`, and one
       `developer-instructions` declaration for every distinct `developer_instructions_ref` among
       the bound plan's test cases, read from the plan of record rather than assumed.
    6. the **commit precondition**, reused from `commit` rather than restated.
    7. **`--confirm` last**. An assessor who confirmed an unopenable session is told what is
       actually wrong with it, not that they forgot a flag -- the ordering `plan freeze` already
       uses, for the same reason.

    Unlike `plan freeze`, opening has no irreversible step between its checks and its commit: there
    is no atomic rename and nothing is published, so the precondition is checked once, where
    `commit_workspace_change` checks it, rather than hoisted.

    Every refusal carries the pre-transition summary in `data`, and writes nothing.

    A **closed** session is refused ahead of all seven, including the idempotent branch above: a
    closed session is not open, so it would otherwise fall through into the ordinary checks and
    "closing is terminal" would be documentation rather than behavior. That is the freeze-first
    ordering `plan freeze` uses over an already-frozen workspace, and it belongs above the
    idempotent branch because idempotence is about repeating *this* transition, not about undoing a
    later one.
    """
    root = Path(root)

    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)

            # 0. Closed is terminal, and terminal means this transition too.
            closed = session_manifest._session_closed_issue(layout, "opening it again")
            if closed is not None:
                return Result.failure(closed)

            # 1. Already open.
            if layout.status == assessment_session.OPEN_STATUS:
                return Result.success(
                    {
                        "session": session_manifest.session_descriptor(layout),
                        "opened": True,
                        "idempotent": True,
                    }
                )

            # Read once, here, and shared by the summary every refusal carries and by check 5.
            # A declaration that cannot be read at all is check 5's refusal, not the summary's
            # problem, so the failure is held rather than raised.
            try:
                declarations: Optional[dict] = session_declarations.load_declarations(layout)
                unreadable_declarations: list[Issue] = []
            except WorkbenchError as exc:
                declarations, unreadable_declarations = None, [exc.issue]

            summary = _pre_transition_summary(layout, declarations)

            # Checks 2-7.
            register, issues = _opening_refusal(
                root,
                layout,
                declarations=declarations,
                unreadable_declarations=unreadable_declarations,
                confirmed=confirmed,
            )
            if register is None:
                return Result.failure(issues, data=summary)

            return _commit_open(
                root,
                layout,
                register=register,
                declared_kinds=summary["declared_kinds"],
                actor=actor,
            )
    except WorkbenchError as exc:
        return exc.as_result()
