"""Freezing a reviewed plan, the workspace's terminal transition (split from `plan_service.py`).

`plan_service` builds, shows and reviews the bundle; this module publishes it. It imports
`plan_service` and judges the bundle with the same `plan_service._inspect_plan` the review ran;
`plan_service` does not import this module.

**Freezing publishes, and the order of its state machine is the design** (Task 15).
:func:`freeze_plan` is the workspace's terminal transition, and three of its properties were each
written to close a specific hole an earlier review round found:

1. **`status == "frozen"` is checked first** -- before `confirmed`, before `status == "reviewed"`,
   and before the workspace's current bundle is even read. A frozen workspace's status is *never*
   `reviewed`, so any ordering that asked "is this reviewed?" or "did you confirm?" first would
   answer a re-freeze with `plan-not-reviewed`/`confirmation-required` and make the idempotent
   branch unreachable -- the plan's round-2 finding. Reading the bundle first is the same mistake
   one step earlier: `plan_service._inspect_plan` *raises* `plan-not-built`/`content-hash-mismatch`
   for a `generated/` that has been emptied or tampered with, which from the frozen state is drift
   to report as a `freeze-conflict`, not a diagnosis of a workspace that has not built yet. From the
   frozen state there are exactly two answers, and both are decided by comparing the *published*
   `content_hashes` against the workspace's current ones: unchanged is an **idempotent success**
   returning the very
   same freeze record, with no second commit and no second audit entry; changed is an explicit
   **conflict** (`freeze-conflict`) that leaves `frozen/` byte-for-byte untouched. A freeze is not a
   rewritable operation, so a workspace that moved on from what it published is a state to report,
   not to overwrite.
2. **One atomic rename publishes the complete bundle, `freeze-record.json` included.** The six
   artifacts *and* the record are assembled in a staging directory inside the workspace and
   published with a single :func:`os.rename` into `frozen/` -- a path `init_workspace` deliberately
   never creates, which is exactly what makes a single rename available. Nothing is ever written
   *into* a published `frozen/`: writing the record after the rename would leave a window in which a
   complete-looking bundle had no recorded provenance at all (the plan's round-4 finding), and that
   is the one state `repair_workspace` cannot recover from without inventing history. The check that
   confirms the rename completed is `frozen_bundle._frozen_bundle_record`, the same function Task 8's
   recovery adopts a bundle with -- so a freeze that published something repair would refuse is
   caught here, immediately, rather than discovered later by whoever has to recover it.
3. **The operation is prepared before publication and reused verbatim afterwards.**
   `commit.prepare_operation` mints it once; it is embedded in `freeze-record.json` as
   `freeze_operation` *before* the rename, and the concluding
   `commit.commit_workspace_change(prepared_operation=...)` commits that same record --  same
   `operation_id`, same `actor`, same `occurred_at`, same `detail`. A crash between the rename and
   the commit therefore leaves the original freeze provenance on disk, and `repair_workspace` reads
   it back rather than recording the repair invoker as the freezing assessor. The agreements Task 8
   checks before adopting a bundle (`freeze_operation.actor == actor`,
   `freeze_operation.occurred_at == frozen_at`, `operation_type == "plan-frozen"`, every
   `content_hashes` entry published at its content-addressed filename) are all established here, by
   construction, and re-verified before this function returns.

A failure *before* the rename leaves **no `frozen/` at all** -- the staging directory is removed and
the workspace is exactly as it was. (A crash hard enough to skip that cleanup leaves a dot-prefixed
staging directory, orphaned and referenced by nothing, the same harmless-by-construction residue an
interrupted content-addressed write leaves; the plan schedules no cleanup for either.) The transient
`.workspace.lock` is never staged, so it cannot enter a published bundle.

Once a freeze succeeds every other mutating operation refuses on `workspace-frozen` --
`import_profile`, `import_reference_material`, `build_plan` and `review_plan` all check the status
they now see -- and :func:`freeze_plan` itself becomes idempotent. That is the whole point of a
terminal state.

`commit`, `frozen_bundle`, `lock`, `plan_service`, `storage` and `workspace` are called through
their **module attributes**, never `from ... import` bindings, for the reason `commit.py` and
`intake_service.py` already document: the tests that prove lock-before-load ordering and
single-commit discipline patch those attributes, and a direct binding would silently defeat them.
`test_plan_service_freeze.py` asserts the call style in source.

Issue codes this module introduces: `freeze-conflict`, `frozen-bundle-missing`, `plan-not-reviewed`,
`review-not-recorded`, `stale-review`, `freeze-record-invalid` and `frozen-publish-failed` (Task
15). `workspace-not-found`, `review-record-invalid`, every code `plan_service._inspect_plan`
reports, `confirmation-required` (the code `repair_workspace` already established for a refused
consequential action), and `frozen-bundle-invalid`/`stale-frozen-status` (the codes
`validate_workspace` already established for a `frozen/` that must not be published over) are reused
verbatim rather than given freeze-flavoured synonyms.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Union, cast

from tools.assessment.workbench import commit, frozen_bundle, lock, plan_service, storage, workspace
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: Prefix of every minted freeze id -- opaque and unparsed, exactly like
#: :data:`plan_service.REVIEW_ID_PREFIX` and `commit.OPERATION_ID_PREFIX`. Distinct from the
#: freeze's `operation_id`, which identifies the *commit* that recorded the freeze rather than the
#: freeze itself.
FREEZE_ID_PREFIX = "frz-"

#: The staging directory's name prefix. Dot-prefixed and created **inside the workspace root**, both
#: deliberately: `os.rename` is only atomic within one filesystem, so the bundle must be assembled
#: on the workspace's own, and a dot prefix keeps a residue from a hard crash visually distinct from
#: the lifecycle directories. `tempfile.mkdtemp` appends its own random suffix, so two freezes can
#: never collide on it.
_FROZEN_STAGING_PREFIX = ".frozen-staging-"


def _published_artifact_entries(root: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    """Locate every artifact `record` claims, inside the published `frozen/` bundle.

    Resolved through `frozen_bundle.published_object_name` -- literally the same call
    `frozen_bundle._freeze_record_disagreements` makes to decide a bundle is complete, rather than a
    second prefix scan re-derived here: one rule for "which published file is this artifact", not
    two that could disagree about an extension.

    That call raises `OSError` for a bundle it cannot list, and converting it is the caller's job
    (`frozen_bundle.published_object_name`). Here the conversion is "report no path for this
    artifact": every reachable path has just listed the same directory successfully, so this only
    fires on a race, and the alternative -- a bare `OSError` escaping `freeze_plan`'s `except
    WorkbenchError` -- would turn a disappearing directory into exit 3, "a genuine programming bug".
    """
    frozen_dir = root / frozen_bundle.FROZEN_DIRECTORY_NAME
    entries: dict[str, Any] = {}
    for name, digest in record["content_hashes"].items():
        try:
            match = frozen_bundle.published_object_name(frozen_dir, name, digest)
        except OSError:
            continue
        if match is None:
            continue
        entries[name] = {
            "object": name,
            "path": f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/{match}",
            "content_hash": digest,
        }
    return entries


def _hash_disagreements(left: Mapping[str, str], right: Mapping[str, str]) -> list[str]:
    """The artifact names on which two `name -> content hash` maps disagree, sorted.

    A name missing from one side counts as a disagreement, which is why the union is walked rather
    than either side's keys. **One** rule for "which artifacts drifted", so the two questions that
    ask it -- :func:`_already_frozen_result` comparing a published bundle with the current content
    (`freeze-conflict`) and :func:`_matching_review` comparing a review with it
    (`stale-review`) -- cannot name different artifacts for the same pair of maps.
    """
    return sorted(name for name in set(left) | set(right) if left.get(name) != right.get(name))


def _freeze_data(
    root: Path, descriptor: Mapping[str, Any], record: Mapping[str, Any], *, idempotent: bool
) -> dict[str, Any]:
    """The plain JSON tree every :func:`freeze_plan` outcome carries.

    `idempotent` tells a caller (Task 20's CLI, most of all) whether this call *performed* the
    freeze or merely re-affirmed one that was already published -- both are successes, and both
    describe the same bundle, but only one of them wrote anything.

    Raises :class:`WorkbenchError` (`frozen-bundle-invalid`) for a published record too deeply
    nested to copy. `copy.deepcopy` recurses about *twice* per level and so gives out below
    `errors.MAX_NESTING_DEPTH`, the depth `frozen_bundle._frozen_bundle_record` admits. That leaves
    `freeze_operation.detail` depths that the reader takes for a perfectly valid bundle and that
    this copy then raises on, past every `except WorkbenchError` in `freeze_plan`.
    `frozen-bundle-invalid` is the code that boundary already uses for a published bundle whose
    provenance cannot be reported or transported (`errors` module docstring on why each recursive
    stage owns its own translation).
    """
    try:
        freeze = copy.deepcopy(dict(record))
    except RecursionError as exc:
        raise WorkbenchError(
            code="frozen-bundle-invalid",
            message=(
                f"the published freeze record in {frozen_bundle.FROZEN_DIRECTORY_NAME}/ is nested "
                f"too deeply to copy, so this freeze cannot be reported or transported: {exc}"
            ),
            location=frozen_bundle.FROZEN_DIRECTORY_NAME,
        ) from exc
    return {
        "workspace": dict(descriptor),
        "freeze": freeze,
        "frozen_bundle": {
            "path": frozen_bundle.FROZEN_DIRECTORY_NAME,
            "freeze_record": (
                f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/{frozen_bundle.FREEZE_RECORD_NAME}"
            ),
            "artifacts": _published_artifact_entries(root, record),
        },
        "idempotent": idempotent,
    }


def _already_frozen_result(
    root: Path,
    descriptor: Mapping[str, Any],
    current_hashes: Optional[Mapping[str, str]],
    *,
    unreadable: Optional[Issue] = None,
) -> Result:
    """The two answers a **frozen** workspace can give: idempotent success, or an explicit conflict.

    Checked *first* by :func:`freeze_plan` -- before `confirmed`, before `status == "reviewed"`, and
    before the workspace's *current* bundle is even read. See the module docstring on why any other
    ordering makes this branch unreachable: `plan_service._inspect_plan` **raises** for a workspace
    whose `generated/` content is missing or no longer hashes to its own filename, so inspecting
    first would answer a frozen workspace with `plan-not-built`/`content-hash-mismatch` -- a
    not-yet-frozen diagnosis -- instead of the two answers that actually apply. `current_hashes` is
    therefore `None`, with `unreadable` carrying that raised diagnosis, when the current bundle
    could not be read at all: from the frozen state that is drift like any other, and it surfaces as
    a conflict.

    Both answers are read-only. In particular a conflict does **not** republish, repair or delete
    anything: `frozen/` is left byte-for-byte as it was, because a published bundle is the plan of
    record and the disagreement is with the workspace's *current* content, not with it.
    """
    record, issues = frozen_bundle._frozen_bundle_record(root)
    if issues:
        return Result.failure(issues)
    if record is None:
        return Result.failure(
            Issue(
                code="frozen-bundle-missing",
                message=(
                    f"workspace.yaml says this workspace is frozen, but it has no "
                    f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ directory at all, so there is no "
                    "published bundle and no freeze provenance to re-affirm"
                ),
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        )

    published = dict(record["content_hashes"])
    if current_hashes is None:
        return Result.failure(
            Issue(
                code="freeze-conflict",
                message=(
                    f"this workspace is already frozen (freeze {record['freeze_id']!r}, frozen at "
                    f"{record['frozen_at']} by {record['actor']!r}), and its current generated "
                    "content can no longer be read, so it cannot be shown to still be what was "
                    f"published: {cast(Issue, unreadable).code}: "
                    f"{cast(Issue, unreadable).message}. The published "
                    f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ bundle is the plan of record and has "
                    "been left untouched."
                ),
                location=frozen_bundle.FROZEN_DIRECTORY_NAME,
            ),
            data=_freeze_data(root, descriptor, record, idempotent=False),
        )

    current = dict(current_hashes)
    if published != current:
        drifted = _hash_disagreements(published, current)
        return Result.failure(
            Issue(
                code="freeze-conflict",
                message=(
                    f"this workspace is already frozen (freeze {record['freeze_id']!r}, frozen at "
                    f"{record['frozen_at']} by {record['actor']!r}), and its current generated "
                    "content is no longer what was published: " + ", ".join(drifted) + ". The "
                    f"published {frozen_bundle.FROZEN_DIRECTORY_NAME}/ bundle is the plan of "
                    "record and has been left untouched; freezing again would silently replace it."
                ),
                location=frozen_bundle.FROZEN_DIRECTORY_NAME,
            ),
            data=_freeze_data(root, descriptor, record, idempotent=False),
        )

    return Result.success(_freeze_data(root, descriptor, record, idempotent=True))


def _rename_frozen_bundle(staging: Path, target: Path) -> None:
    """Publish the fully assembled `staging` directory as `target`, with **one** `os.rename`.

    Its own function for two reasons: it names the exact instant a freeze becomes visible (nothing
    before it is published, everything after it is), and it gives `test_plan_service_freeze.py` a
    single seam at which to inject a pre-publication failure and assert no `frozen/` appears.
    """
    os.rename(str(staging), str(target))


def _publish_frozen_bundle(
    root: Path, record: Mapping[str, Any], artifacts: Mapping[str, Any]
) -> None:
    """Assemble the complete bundle in a staging directory and publish it with one atomic rename.

    "Complete" is the operative word: every artifact `record["content_hashes"]` names **and**
    `freeze-record.json` itself are written into the staging directory *before* the rename, so the
    single rename publishes a bundle that is provenance-complete from its first visible instant.
    Nothing is ever added to `frozen/` afterwards (module docstring).

    Any failure before the rename removes the staging directory and leaves the workspace without a
    `frozen/` at all -- never a partial one. Raises `OSError` (the staging `mkdtemp`, the record's
    `write_text`, the rename) **or** `WorkbenchError` (`storage`'s own write path, which wraps its
    filesystem failures under `object-unwritable`) for the caller to convert; both mean the same
    thing here -- the bundle could not be assembled -- and the caller reports both as one code.
    """
    staging = Path(tempfile.mkdtemp(dir=str(root), prefix=_FROZEN_STAGING_PREFIX))
    try:
        for name in record["content_hashes"]:
            storage.write_content_addressed_object(staging, name, artifacts[name])
        (staging / frozen_bundle.FREEZE_RECORD_NAME).write_text(
            json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        _rename_frozen_bundle(staging, root / frozen_bundle.FROZEN_DIRECTORY_NAME)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _matching_review(
    root: Path, layout: workspace.WorkspaceLayout, inspection: plan_service._PlanInspection
) -> tuple[Optional[dict], list[Issue]]:
    """The tracked review record, if it confirms exactly the content `inspection` read.

    Steps 5 and 6 of :func:`_freeze_preconditions`. Returns `(review_record, [])`, or `None` and the
    issue that says why there is no such record. Raises :class:`WorkbenchError` for a record the
    verifying reader refuses.
    """
    if plan_service.REVIEW_RECORD_OBJECT_NAME not in layout.objects:
        return None, [
            Issue(
                code="review-not-recorded",
                message=(
                    f"this workspace tracks no {plan_service.REVIEW_RECORD_OBJECT_NAME!r} object, "
                    "so there is no confirmed review for a freeze to be checked against"
                ),
                location=f"objects.{plan_service.REVIEW_RECORD_OBJECT_NAME}",
            )
        ]

    review = storage.read_content_addressed_object(
        layout.path_for(plan_service.REVIEW_RECORD_OBJECT_NAME)
    )
    validation = validate_tree(
        review, plan_service.REVIEW_RECORD_SCHEMA_NAME, source_label=f"<persisted review of {root}>"
    )
    if not validation.ok:
        return None, [
            Issue(
                code="review-record-invalid",
                message=(
                    "this workspace's tracked review record is not valid against "
                    f"{plan_service.REVIEW_RECORD_SCHEMA_NAME}.schema.json: "
                    + validation.format_report()
                ),
                location=f"objects.{plan_service.REVIEW_RECORD_OBJECT_NAME}",
            )
        ]

    reviewed = dict(review["content_hashes"])
    current = dict(inspection.content_hashes)
    if reviewed != current:
        drifted = _hash_disagreements(reviewed, current)
        return None, [
            Issue(
                code="stale-review",
                message=(
                    f"review {review['review_id']!r} (by {review['actor']!r} at "
                    f"{review['reviewed_at']}) confirmed different content than this workspace now "
                    "holds: " + ", ".join(drifted) + ". The plan was rebuilt after it was "
                    "reviewed; review the current bundle before freezing it."
                ),
                location=f"objects.{plan_service.REVIEW_RECORD_OBJECT_NAME}",
            )
        ]
    return dict(review), []


def _freeze_preconditions(
    root: Path,
    layout: workspace.WorkspaceLayout,
    inspection: plan_service._PlanInspection,
    *,
    confirmed: bool,
) -> tuple[Optional[dict], list[Issue]]:
    """Everything a **not-yet-frozen** workspace must satisfy, or the issues saying it does not.

    Returns `(review_record, [])` when the freeze may proceed. The order is deliberate, and each
    step exists because the next one would otherwise be answered misleadingly:

    1. **The bundle's own integrity** (:attr:`plan_service._PlanInspection.issues`). A stale
       projection or a cross-document disagreement is a *bundle* problem; reporting it as a stale
       review would name the wrong thing.
    2. **No `frozen/` may already exist** (`workspace.published_bundle_issues`, the shared guard
       every mutating service applies). A workspace whose status is not `frozen` but which already
       carries a published bundle is the interrupted-freeze state `validate_workspace` diagnoses --
       reported under the very codes it uses (`frozen-bundle-invalid`, `stale-frozen-status`) and
       pointed at `repair_workspace`. Publishing over it would destroy the provenance repair needs.
    3. **The concluding commit must be able to run** (`commit._precondition_issues`:
       `audit-log-unreadable`, `audit-log-corrupt`, `unaudited-prior-operation`). Checked *here*,
       before publication, and not only where `commit_workspace_change` re-checks it afterwards --
       because publication is a one-way door. A freeze refused after the rename leaves a workspace
       carrying an immutable, published plan of record that `workspace.yaml` does not know about,
       and for the two fail-closed audit codes `repair_workspace` refuses that state too: the
       refused command would have made the workspace strictly worse than it found it. The commit
       protocol keeps its own copy of this check (nothing may commit past it); this one exists so
       the freeze *declines to publish* rather than publishing and then declining.
    4. **`status == "reviewed"`** (`plan-not-reviewed`). A rebuild puts the workspace back to
       `plan-generated`, which is precisely what stops a review of one bundle authorizing the freeze
       of another.
    5. **A tracked, readable, schema-valid review record** (`review-not-recorded`,
       `review-record-invalid`), read back through the verifying reader like every other tracked
       object.
    6. **The reviewed hashes still match the current content** (`stale-review`). Task 14 records
       that `build_plan` does not clear the `review_record` pointer, so a rebuilt workspace is
       refused by *both* step 4 and this one -- two independent statements of the same refusal,
       neither relying on the other.
    7. **`confirmed is True`**, last -- so a caller who confirmed an unfreezable bundle is told what
       is wrong with it rather than that they forgot a flag, exactly as `review_plan` orders its own
       refusals. Not merely truthy: an unparsed CLI string must never authorize publication.
    """
    if inspection.issues:
        return None, list(inspection.issues)

    published = workspace.published_bundle_issues(root, layout)
    if published:
        return None, published

    uncommittable = commit._precondition_issues(root, layout)
    if uncommittable:
        return None, uncommittable

    if layout.status != plan_service.REVIEWED_STATUS:
        return None, [
            Issue(
                code="plan-not-reviewed",
                message=(
                    f"this workspace's status is {layout.status!r}, not "
                    f"{plan_service.REVIEWED_STATUS!r}: a freeze publishes only a bundle a named "
                    "assessor has explicitly confirmed. Run "
                    "`xavet plan review --actor NAME --confirm` first."
                ),
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]

    review, mismatch = _matching_review(root, layout, inspection)
    if mismatch:
        return None, mismatch

    if confirmed is not True:
        return None, [
            Issue(
                code="confirmation-required",
                message=(
                    "freezing publishes an immutable bundle and closes this workspace to every "
                    "further change; publish the six reviewed artifacts as they stand with "
                    "`xavet plan freeze --actor NAME --confirm`"
                ),
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]

    return review, []


def _frozen_answer(
    root: Path, layout: workspace.WorkspaceLayout, descriptor: Mapping[str, Any]
) -> Result:
    """What :func:`freeze_plan` answers for a workspace that is already frozen."""
    # The hash set the inspection produces is still read and judged once and shared by both branches
    # of `freeze_plan` -- what a re-freeze compares against the published bundle is the very thing a
    # first freeze would publish, not a separately computed opinion of the same content.
    try:
        frozen_inspection = plan_service._inspect_plan(layout)
    except WorkbenchError as exc:
        return _already_frozen_result(root, descriptor, None, unreadable=exc.issue)
    return _already_frozen_result(root, descriptor, frozen_inspection.content_hashes)


def _freeze_record(
    summary: Mapping[str, Any], review: Mapping[str, Any], actor: str
) -> dict[str, Any]:
    """The freeze record, embedding the freeze's operation, which is minted here."""
    bindings = {
        "freeze_id": FREEZE_ID_PREFIX + uuid.uuid4().hex,
        "profile_id": summary["profile_id"],
        "review_id": review["review_id"],
        "content_hashes": dict(summary["content_hashes"]),
    }
    operation = commit.prepare_operation(
        operation_type=frozen_bundle.FREEZE_OPERATION_TYPE, actor=actor, detail=bindings
    )
    return {
        "freeze_id": bindings["freeze_id"],
        # The outer provenance and the embedded operation's state the same two values on purpose:
        # Task 8 refuses to adopt a bundle in which they disagree.
        "frozen_at": operation["occurred_at"],
        "actor": operation["actor"],
        "profile_id": bindings["profile_id"],
        "review_id": bindings["review_id"],
        "content_hashes": dict(bindings["content_hashes"]),
        "freeze_operation": operation,
    }


def _publish_or_issue(
    root: Path, record: Mapping[str, Any], artifacts: Mapping[str, Any]
) -> Optional[Issue]:
    """Publish the bundle; return the issue that reports a failure, or `None` when it is out."""
    try:
        _publish_frozen_bundle(root, record, artifacts)
    # `WorkbenchError` as well as `OSError`: `storage`'s write path reports a read-only workspace or
    # a full disk as `object-unwritable`, and letting that reach `freeze_plan`'s outer handler would
    # drop the `data=summary` this refusal owes its caller.
    except (OSError, WorkbenchError) as exc:
        return Issue(
            code="frozen-publish-failed",
            message=(
                f"cannot publish the frozen bundle for {root}: {exc}. Nothing was "
                "published: this workspace has no "
                f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/."
            ),
            location=frozen_bundle.FROZEN_DIRECTORY_NAME,
        )
    return None


def _verified_publication(root: Path) -> tuple[Optional[dict], list[Issue]]:
    """Read the published freeze record back, or return `None` and what is wrong with the bundle."""
    # The one check that confirms the rename completed. It is Task 8's own adoption criterion, and
    # it passes only for a bundle that already carries `freeze-record.json` inside `frozen/` --
    # which is why the record is staged before the rename and never written after it (module
    # docstring).
    published, issues = frozen_bundle._frozen_bundle_record(root)
    if issues or published is None:
        return None, issues or [
            Issue(
                code="frozen-bundle-invalid",
                message=(
                    f"the atomic rename that publishes {root}/"
                    f"{frozen_bundle.FROZEN_DIRECTORY_NAME} did not complete"
                ),
                location=frozen_bundle.FROZEN_DIRECTORY_NAME,
            )
        ]
    return published, []


def freeze_plan(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Publish `root`'s reviewed bundle as the immutable plan of record, and close the workspace.

    **The terminal transition.** Lock, then load inside the lock, then take exactly one of two
    branches -- and `status == "frozen"` is tested **first**:

    - **Already frozen.** The published `frozen/freeze-record.json` is loaded, schema-validated and
      cross-checked (`frozen_bundle._frozen_bundle_record`), and its `content_hashes` are compared
      with the workspace's current ones. Unchanged is an idempotent success returning that same
      record, writing nothing -- no commit, no audit entry. Changed -- including a current bundle
      that can no longer be read at all -- is a `freeze-conflict` failure that leaves `frozen/`
      untouched.
      See the module docstring on why this branch comes first, and why it comes before the current
      bundle is read rather than after.
    - **Not yet frozen.** Every precondition in :func:`_freeze_preconditions` must hold: a bundle
      with zero integrity issues, no `frozen/` already on disk, a workspace the concluding commit
      would actually be allowed to write (the audit precondition, checked before the one-way
      publish), `status == "reviewed"`, a tracked and schema-valid review record whose hashes still
      match the current content, and
      `confirmed is True`. Then one `commit.prepare_operation(operation_type="plan-frozen")` record
      is minted, embedded in `freeze-record.json` as `freeze_operation`, published together with
      copies of all six :data:`plan_service.GENERATED_ARTIFACT_NAMES` artifacts by a **single atomic
      rename**, re-verified through the same function Task 8's recovery adopts a bundle with, and
      finally committed by one `commit.commit_workspace_change(prepared_operation=<that same
      record>, updated_status="frozen")`.

    `data` is a plain JSON tree: the workspace descriptor, the full freeze record, each published
    artifact's tracked name / bundle-relative path / content hash, and `idempotent` -- `True` when
    the call re-affirmed an existing freeze rather than performing one. A `freeze-conflict` failure
    carries the same tree (describing the *published* bundle) so a caller can see what it disagrees
    with; the other refusals carry the pre-freeze summary.

    Every failure is reported as issues, never raised: `freeze-conflict`, `frozen-bundle-missing`,
    `frozen-bundle-invalid`, `stale-frozen-status`, `plan-not-reviewed`, `review-not-recorded`,
    `review-record-invalid`, `stale-review`, `confirmation-required`, `freeze-record-invalid`,
    `frozen-publish-failed`, every `plan_service._inspect_plan` code, and every code the lock and
    the commit protocol define.
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is no plan to freeze in it")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)

            descriptor = workspace._workspace_descriptor(layout)

            # ---- the state machine, frozen first (module docstring) -----------------------
            # Frozen is decided *before* the current bundle is read, not merely before `confirmed`
            # and `status == "reviewed"`: `plan_service._inspect_plan` raises for a bundle that is
            # missing or no longer hashes to its own filename, and from the frozen state that is
            # drift to report as a conflict, not a `plan-not-built` diagnosis of a workspace that is
            # long past building.
            if layout.status == workspace.FROZEN_STATUS:
                return _frozen_answer(root, layout, descriptor)

            inspection = plan_service._inspect_plan(layout)
            summary = plan_service._inspection_summary(layout, inspection)
            review, issues = _freeze_preconditions(root, layout, inspection, confirmed=confirmed)
            if issues:
                return Result.failure(issues, data=summary)

            # Minted once. The operation in this record is what gets persisted before publication and
            # committed after it -- see the module docstring's point 3. (No issues, so there is a
            # review record.)
            record = _freeze_record(summary, cast(dict, review), actor)
            validation = validate_tree(
                record, frozen_bundle.FREEZE_RECORD_SCHEMA_NAME, source_label=f"<freeze of {root}>"
            )
            if not validation.ok:
                return Result.failure(
                    Issue(
                        code="freeze-record-invalid",
                        message=(
                            "refusing to publish a freeze record that is not schema-valid: "
                            + validation.format_report()
                        ),
                        location=frozen_bundle.FROZEN_DIRECTORY_NAME,
                    ),
                    data=summary,
                )

            unpublished = _publish_or_issue(root, record, inspection.artifacts)
            if unpublished is not None:
                return Result.failure(unpublished, data=summary)

            published, publish_issues = _verified_publication(root)
            if published is None:
                return Result.failure(publish_issues, data=summary)

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                prepared_operation=record["freeze_operation"],
                updated_status=workspace.FROZEN_STATUS,
            )
            if not result.ok:
                # The bundle is published and its provenance is on disk; `repair_workspace` finishes
                # the transition from `freeze-record.json.freeze_operation`, under this same actor
                # and instant.
                return Result.failure(
                    result.issues,
                    data=_freeze_data(root, descriptor, published, idempotent=False),
                )

            # Re-read, so the descriptor returned is the manifest now on disk.
            opened = workspace.open_workspace(root)
            if not opened.ok:
                return opened

            return Result.success(_freeze_data(root, opened.data, published, idempotent=False))
    except WorkbenchError as exc:
        return exc.as_result()
