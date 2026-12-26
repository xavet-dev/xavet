"""Plan application service: where the workbench calls the frozen M2c2 deterministic core.

:func:`build_plan` is the operation every earlier module exists to make possible -- and it is still
the same shape as `import_profile`: lock, load inside the lock, refuse what must be refused, call
the deterministic core, persist what it returned, commit once. **No assessment logic lives here.**
Every normative computation -- scope resolution, fact selection, applicability, test-case
generation, the three projections -- is performed by `assessment_planner`/
`assessment_package_builder` and merely *called* from here, never re-derived.

**Two modes, one branch, decided by what intake recorded.** The workspace's tracked
`reference_material` object carries a `mode` field (Task 10), read back through
`intake_service.load_reference_material` -- never re-derived here from the presence or absence of
some other field, which would be a second, drifting definition of a decision intake already made:

- **Raw mode** calls `assessment_package_builder.build_assessment_package_from_profile(...)`, M2c2's
  primary documented entry point, end to end. It builds the developer package from `source_docs`
  itself, so this is the mode for a profile whose selected facts need no ARXML resolution.
- **Materialized mode** calls `assessment_planner.plan_assessment(...)` and then the lower-level
  `assessment_package_builder.build_assessment_plan(..., developer_package_manifest=<the imported
  manifest>, developer_package_payload=<the imported payload>)`. This seam exists precisely because
  `plan_assessment` never reads `source_docs`/`arxml_resolver` -- its body opens with `del
  source_docs, arxml_resolver  # accepted for interface parity; unused` -- so an ARXML-dependent,
  architecture-scope profile (M3's primary scenario) is buildable with an already-materialized
  package in hand and **without the workbench ever loading caller-supplied resolver code**
  (SUT-controlled code is never executed).

**`finding_attribution` is derived here, and the derivation is reference-neutral.**
`build_assessment_plan` requires an attribution entry for every `assessability_finding_draft`, keyed
by `applicability.finding_draft_key(draft)`, and that key's digest depends on the draft's exact
content -- so it cannot be a literal, and the drafts must be known *before* the plan is built. A
preliminary `plan_assessment` call produces them (`plan_assessment` is pure and deterministic, so
the drafts it sees are exactly the ones the build sees). Each entry is then:

    key = applicability.finding_draft_key(draft)
    finding_attribution[key] = {"finding_id": key, "detected_by": actor,
                                "detected_at": detected_at, "evidence_refs": ()}

`finding_id` **reuses the key directly**: it is already unique and stable per draft, so a second
id-minting scheme would add a way to be wrong without adding anything. `detected_at` is captured
**once per call** -- from the caller's parameter, or the current UTC instant when omitted -- and
shared by every draft in that call, which is what makes two calls with the same explicit
`detected_at` byte-identical. That byte-identity is a tested invariant, and so is its converse: two
calls with *different* `detected_at` values must differ, or the parameter would be decorative.
`test_assessment_package_builder_epb.py`'s `_finding_attribution_for` is deliberately **not** reused
-- it is EPB-specific test code keyed off a hard-coded `finding_id` map, and copying it would put a
reference-specific identifier inside `workbench/`.

The preliminary `plan_assessment` result is reused as the materialized mode's `planning_result`
rather than being recomputed: it was produced from the same profile and reference material by a
function documented (and tested, in M2c1) as pure and deterministic, so a second call could only
return the same value. In raw mode it really is disposable -- `build_assessment_package_from_profile`
owns the only `plan_assessment` call in its own pipeline and never accepts an externally-supplied
`PlanningResult`.

**All three deterministic-core exception classes are caught and converted.** An insufficient
`source_docs` set (`ReferenceInputBuildError`), a profile that violates an invariant intake
deliberately did not judge (`PlanAssessmentError`), a materialized package that is not bound to
this profile's planning result (`AssessmentPackageBuildError`) are all *ordinary reference-material
problems*, and each surfaces as an explicit issue on a failed `Result` -- never as an uncaught
traceback out of a public application-service function.

**Six artifacts, one commit.** :data:`GENERATED_ARTIFACT_NAMES` names the whole bundle; every entry
is persisted content-addressed under `generated/` and tracked under that same name in
`workspace.yaml.objects`, then recorded by exactly one `commit.commit_workspace_change`
(`operation_type: "plan-built"`, `status: "plan-generated"`). Tasks 13-15 (`get_plan_review_view`,
`review_plan`, `freeze_plan`) read, hash and publish exactly this set, under exactly these names.

**Review re-derives; it does not merely hash** (Task 13, plan Overview #3).
:func:`get_plan_review_view` re-runs :func:`render_projections` **fresh** from the persisted
`assessment_plan` and compares the result against the persisted projections, rather than reporting
the hashes the build recorded. The difference is the whole point: a hash-only review confirms that
the bundle is the bundle whose hashes were written down, which a tampered-after-build projection
satisfies trivially -- it would sail through review, get hashed into the review record, and freeze.
Re-derivation asks the only question that matters at review time, "are these three documents still
what this plan projects to?", and it is answered by running the same renderers the build ran, not by
trusting anything already on disk. That check is **independent of** `storage`'s content-address
verification, and each catches exactly what the other cannot:

- a projection edited in place (its bytes no longer hashing to its own filename) is caught by
  `storage.read_content_addressed_object` and is invisible to a re-derivation that never gets to
  run;
- a projection replaced by a *different, internally consistent* object -- correctly written under
  its own hash-suffixed name, with `objects` repointed at it out of band -- passes the storage check
  by construction and is caught only by re-derivation.

`get_plan_review_view` also runs `assessment_plan_integrity.validate_assessment_plan_integrity`
(cross-document agreement between the plan and the profile/reference material it claims to have been
built from) and surfaces each of its findings under that finding's own `issue_type` as the issue
code. It **mutates nothing**: no lock, no write, not even the transient lock file, for the same
reason `get_profile_view`/`get_scope_view`/`validate_workspace` take none -- a review that writes is
a review that can change what it reports on.

**Confirming is a separate operation from looking** (Task 14). :func:`review_plan` is a real,
lock-protected, audited state transition -- not something :func:`get_plan_review_view` does as a side
effect of being called. The distinction is the roadmap's explicit-confirmation requirement made
operational: `freeze_plan` (Task 15) publishes only a bundle a *named* assessor confirmed and whose
content still matches what they confirmed, so a review has to leave evidence, and a read-only view
that quietly counted as approval would let a freshly built, never-examined bundle be frozen (the hole
the plan's round-1 review found). :func:`review_plan` re-runs the very same :func:`_inspect_plan` the
view returned, inside its own lock over the layout it loaded there, and refuses -- writing nothing --
on any issue at all or on anything other than `confirmed is True`. What it then persists is one
review record under `reviews/`, **outside `generated/`**, hashing exactly the six
:data:`GENERATED_ARTIFACT_NAMES` and nothing else: a record living among the files it hashes would
have to either hash itself or carve out an exception, and that exception would be precisely the
difference that made every later freeze see a stale review (the plan's round-2 finding).

**Freezing the reviewed bundle is in `plan_freeze_service.py`** (Task 15). It imports this module
and judges the bundle with the same :func:`_inspect_plan` the view and the review run.

`applicability`, `assessment_planner`, `assessment_package_builder`, `assessment_plan_integrity`,
`catalog_loader`, `intake_service`, `lock`, `workspace`, `storage` and `commit` are all called
through their **module attributes**, never `from ... import` bindings, for the reason `commit.py`
and `intake_service.py` already document: the tests that prove lock-before-load ordering,
single-commit discipline and one-call-per-renderer patch those attributes, and a direct binding
would silently defeat them.
`test_plan_service.py`, `test_plan_service_review_view.py` and `test_plan_service_review.py` assert
the call style in source.

Issue codes this module introduces: `plan-assessment-failed`, `reference-input-build-failed`,
`assessment-package-build-failed` (Task 12), `plan-not-built`, `projection-mismatch`,
`reference-input-manifest-invalid`, `reference-input-payload-invalid` (Task 13), and
`review-record-invalid` (Task 14). Plus every `issue_type` `validate_assessment_plan_integrity`
reports, carried through under its own name rather than flattened into one catch-all code.
`workspace-frozen`, `workspace-not-found`, `profile-not-imported`, `reference-not-imported`,
`confirmation-required` (the code `repair_workspace` already established for a refused consequential
action), and `frozen-bundle-invalid`/`stale-frozen-status` (the codes `validate_workspace` already
established for a published `frozen/`) are reused verbatim rather than given plan-flavoured
synonyms.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Union

from tools.assessment import (
    applicability,
    assessment_package_builder,
    assessment_plan_integrity,
    assessment_planner,
    catalog_loader,
    reference_input_builder,
)
from tools.assessment.workbench import (
    commit,
    intake_service,
    lock,
    storage,
    workspace,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: The complete generated bundle, in the order it is documented and persisted. **The contract Tasks
#: 13-15 read**: `get_plan_review_view` re-derives the last three from the first, `review_plan`
#: hashes exactly these six and nothing else, and `freeze_plan` publishes exactly these six. Each
#: entry is simultaneously the tracked-object name in `workspace.yaml.objects` and the base name of
#: its content-addressed file under `generated/`, so there is one name per artifact, not two to
#: keep in sync.
GENERATED_ARTIFACT_NAMES = (
    "assessment_plan",
    "reference_input_manifest",
    "reference_input_payload",
    "operator_test_sheet",
    "control_point_list",
    "evidence_request",
)

#: The subset of :data:`GENERATED_ARTIFACT_NAMES` that are pure projections of `assessment_plan`
#: rather than independent documents -- exactly what :func:`render_projections` produces, and
#: exactly what Task 13's `get_plan_review_view` re-derives to compare against what was persisted.
PROJECTION_ARTIFACT_NAMES = (
    "operator_test_sheet",
    "control_point_list",
    "evidence_request",
)

#: The workspace subdirectory generated (as opposed to imported) artifacts land in.
GENERATED_CATEGORY = "generated"

#: The `operation_type` a plan build commits under.
PLAN_BUILD_OPERATION_TYPE = "plan-built"

#: The lifecycle status a workspace carries once a plan has been built. Applied on **every** build,
#: including a rebuild over an existing bundle, for the same reason `import_profile` re-applies its
#: own status: a rebuilt bundle has not been reviewed, whatever the workspace's status said before.
PLAN_GENERATED_STATUS = "plan-generated"

#: The workspace subdirectory review records land in. **Deliberately not
#: :data:`GENERATED_CATEGORY`**: a review record written inside `generated/` would sit among the
#: very files it hashes, forcing either a self-referential hash or a special case excluding itself
#: -- and if `freeze_plan` later re-derived "the hashes of everything in `generated/`", that special
#: case would be the one difference guaranteeing a stale-review mismatch. Outside the directory,
#: "what this record covers" and ":data:`GENERATED_ARTIFACT_NAMES`" are the same set with no
#: exceptions.
REVIEWS_CATEGORY = "reviews"

#: The tracked-object name a workspace's **latest** review record is recorded under, and therefore
#: the pointer `freeze_plan` (Task 15) follows to find the review it must match. One name, replaced
#: by each new review, rather than a directory listing sorted by some convention: `objects` is
#: already the workspace's single answer to "where is X", and every other tracked object is found
#: the same way.
REVIEW_RECORD_OBJECT_NAME = "review_record"

#: The schema every review record is validated against before it is written.
REVIEW_RECORD_SCHEMA_NAME = "review-record"

#: Prefix of every minted review id. The id is a UUID4 hex, opaque and unparsed, exactly like
#: `commit.OPERATION_ID_PREFIX`'s operation ids.
REVIEW_ID_PREFIX = "rev-"

#: The `operation_type` a confirmed review commits under.
REVIEW_OPERATION_TYPE = "plan-reviewed"

#: The lifecycle status a workspace carries once its plan has been reviewed -- the status
#: `freeze_plan` requires. A rebuild puts the workspace back to :data:`PLAN_GENERATED_STATUS`, which
#: is what stops a review of one bundle from authorizing a freeze of another.
REVIEWED_STATUS = "reviewed"

#: The one artifact every other generated artifact is derived from or bound to -- the input the
#: three projections are re-derived from and the document `validate_assessment_plan_integrity`
#: judges.
PLAN_ARTIFACT_NAME = "assessment_plan"

#: The two persisted reference-input documents `validate_assessment_plan_integrity` consumes as the
#: "developer package", mapped to the schema each is checked against before it is fed there. The
#: check is not redundant with the content-address verification that precedes it, for the reason
#: `intake_service.load_profile` states about its own pair: the hash proves the file was not edited
#: after it was written, the schema proves the object `objects` now points at is still the kind of
#: document it claims to be. It matters here specifically because the integrity check *assumes*
#: well-formed inputs and indexes into them directly, so a malformed one would raise out of a public
#: service boundary instead of being reported as a `Result`.
_REFERENCE_INPUT_SCHEMAS = {
    "reference_input_manifest": (
        intake_service.MATERIALIZED_MANIFEST_SCHEMA_NAME,
        "reference-input-manifest-invalid",
    ),
    "reference_input_payload": (
        intake_service.MATERIALIZED_PAYLOAD_SCHEMA_NAME,
        "reference-input-payload-invalid",
    ),
}


def _core_failure(code: str, exc: Exception) -> Issue:
    """Convert one deterministic-core exception into the issue that reports it.

    The core's message is carried through verbatim: it already names the failing step and the
    offending value (a missing source document and the selector that needed it, a binding
    disagreement and its exact fields), and paraphrasing it here would lose the only diagnosis that
    exists while adding a second one to keep in sync.
    """
    return Issue(
        code=code,
        message=f"{type(exc).__name__}: {exc}",
        location=GENERATED_CATEGORY,
    )


def derive_finding_attribution(
    planning_result: Mapping[str, Any], *, actor: str, detected_at: str
) -> dict[str, dict[str, Any]]:
    """The `finding_attribution` map `build_assessment_plan` requires, derived deterministically.

    One entry per `assessability_finding_drafts` entry, keyed by `applicability.finding_draft_key`
    (the same key the builder itself computes to look each entry up), with `finding_id` **equal to
    that key**, `detected_by` the caller's `actor`, and `detected_at` the single value
    :func:`build_plan` captured once for the whole call -- shared by every draft, never re-taken per
    draft, which is what makes the derivation reproducible.

    Reference-neutral by construction: nothing here reads a rule id, a layer, an operation or any
    other reference-specific value: it maps every draft the core produced, whatever they are.
    """
    attribution: dict[str, dict[str, Any]] = {}
    for draft in planning_result.get("assessability_finding_drafts") or []:
        key = applicability.finding_draft_key(draft)
        attribution[key] = {
            "finding_id": key,
            "detected_by": actor,
            "detected_at": detected_at,
            "evidence_refs": (),
        }
    return attribution


def render_projections(assessment_plan: dict[str, Any]) -> dict[str, Any]:
    """Run the three renderer projections over `assessment_plan` and return them by artifact name.

    Each renderer schema-validates its input first and raises `AssessmentPackageBuildError` on a
    violation, so this function raises for a plan that is not schema-valid; every caller converts
    that at its own boundary (:func:`build_plan` here, `get_plan_review_view`/`review_plan` in
    Tasks 13/14, which re-derive these same three projections to compare against what was
    persisted).
    """
    return {
        "operator_test_sheet": assessment_package_builder.render_operator_test_sheet(
            assessment_plan
        ),
        "control_point_list": assessment_package_builder.render_control_point_list(assessment_plan),
        "evidence_request": assessment_package_builder.render_evidence_request(assessment_plan),
    }


def _build_artifacts(
    profile: dict[str, Any],
    material: Mapping[str, Any],
    *,
    actor: str,
    detected_at: str,
    arxml_resolver: Optional[Callable[[str, str], Any]],
) -> dict[str, Any]:
    """Call the deterministic core for `material`'s mode and return all six artifacts by name.

    Raises whatever the core raises -- `PlanAssessmentError`, `ReferenceInputBuildError`,
    `AssessmentPackageBuildError`; :func:`build_plan` converts each at its boundary.
    """
    rules = catalog_loader.load_reference_selection_rules()

    # The preliminary planning call. In raw mode it is a disposable preview whose only purpose is
    # to produce the finding drafts `finding_attribution` must be keyed by; in materialized mode it
    # is *also* the `planning_result` the lower-level builder is fed, which is sound because
    # `plan_assessment` is pure and deterministic (M2c1), so a second call on these same inputs
    # could only return this same value. `source_docs`/`arxml_resolver` are passed for interface
    # parity and are never read by `plan_assessment` itself.
    planning_result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=material["fact_manifest"],
        rpc=material["rpc"],
        source_manifest_bytes=material["source_manifest_bytes"],
        source_docs=material.get("source_docs") or {},
        rules=rules,
        generation_rules=None,
        arxml_resolver=arxml_resolver,
    )

    finding_attribution = derive_finding_attribution(
        planning_result, actor=actor, detected_at=detected_at
    )

    if material["mode"] == intake_service.RAW_MODE:
        bundle = assessment_package_builder.build_assessment_package_from_profile(
            profile,
            fact_manifest=material["fact_manifest"],
            rpc=material["rpc"],
            source_manifest_bytes=material["source_manifest_bytes"],
            source_docs=material["source_docs"],
            rules=rules,
            generation_rules=None,
            arxml_resolver=arxml_resolver,
            finding_attribution=finding_attribution,
        )
        artifacts = {
            "assessment_plan": bundle["assessment_plan"],
            "reference_input_manifest": bundle["reference_input_manifest"],
            "reference_input_payload": bundle["reference_input_payload"],
        }
    else:
        assessment_plan = assessment_package_builder.build_assessment_plan(
            planning_result,
            profile=profile,
            fact_manifest=material["fact_manifest"],
            rpc=material["rpc"],
            finding_attribution=finding_attribution,
            developer_package_manifest=material["materialized_manifest"],
            developer_package_payload=material["materialized_payload"],
            generation_rules=None,
        )
        # The reference-input package is what was imported, carried through unchanged: the
        # materialized mode's whole premise is that this package was built elsewhere, and rebuilding
        # it here is exactly what the mode exists to avoid.
        artifacts = {
            "assessment_plan": assessment_plan,
            "reference_input_manifest": material["materialized_manifest"],
            "reference_input_payload": material["materialized_payload"],
        }

    artifacts.update(render_projections(artifacts["assessment_plan"]))
    return artifacts


def _closed_workspace_issues(
    root: Path, layout: workspace.WorkspaceLayout, message: str
) -> list[Issue]:
    """Why this workspace takes no more changes to its plan, or an empty list if it still does.

    `message` is the calling verb's own text for a workspace whose status is `frozen`.
    """
    if layout.status == workspace.FROZEN_STATUS:
        return [
            Issue(
                code="workspace-frozen",
                message=message,
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]

    # The status alone does not decide it: an interrupted freeze leaves a published bundle behind a
    # status that never caught up, and rebuilding over it would move the workspace away from the
    # content its published plan of record was frozen from.
    return workspace.published_bundle_issues(root, layout)


def _artifacts_or_issue(
    profile: dict[str, Any],
    material: Mapping[str, Any],
    *,
    actor: str,
    detected_at: str,
    arxml_resolver: Optional[Callable[[str, str], Any]],
) -> Union[dict[str, Any], Issue]:
    """What :func:`_build_artifacts` returns, or the issue that reports the core's refusal."""
    try:
        return _build_artifacts(
            profile,
            material,
            actor=actor,
            detected_at=detected_at,
            arxml_resolver=arxml_resolver,
        )
    except assessment_planner.PlanAssessmentError as exc:
        return _core_failure("plan-assessment-failed", exc)
    except reference_input_builder.ReferenceInputBuildError as exc:
        return _core_failure("reference-input-build-failed", exc)
    except assessment_package_builder.AssessmentPackageBuildError as exc:
        return _core_failure("assessment-package-build-failed", exc)
    # The core recurses over every input it was given -- `copy.deepcopy` of a resolved fact or a
    # test case's scope, `canonical_json_bytes` for a finding-draft key, each renderer's own schema
    # validation -- and `copy.deepcopy` in particular gives out below `errors.MAX_NESTING_DEPTH`,
    # the depth that the checks which admitted those inputs allow. So a `source_docs` entry (which
    # no schema covers at all) or a profile nested in that band reaches here and exhausts the stack.
    # That is a property of the reference material, and is reported as one under the code the core's
    # own build failures already use, rather than crossing this boundary as the `RuntimeError`
    # nothing else catches (`errors` module docstring).
    except RecursionError as exc:
        return _core_failure("assessment-package-build-failed", exc)


def _store_artifacts(
    root: Path, artifacts: Mapping[str, Any]
) -> tuple[dict[str, str], dict[str, Path]]:
    """Write the six artifacts under `generated/`; return the content hash and the path of each."""
    # Hashed before anything is written, so an artifact the canonical-JSON encoder cannot represent
    # is refused before the bundle is half-persisted.
    content_hashes = {
        name: storage.content_digest(artifacts[name]) for name in GENERATED_ARTIFACT_NAMES
    }
    paths = {
        name: storage.write_content_addressed_object(
            root / GENERATED_CATEGORY, name, artifacts[name]
        )
        for name in GENERATED_ARTIFACT_NAMES
    }
    return content_hashes, paths


def _build_data(
    descriptor: Mapping[str, Any], detail: Mapping[str, Any], objects: Mapping[str, Any]
) -> dict[str, Any]:
    """The plain JSON tree a successful :func:`build_plan` carries.

    `detail` is what the commit recorded about the build, `objects` the paths it tracked.
    """
    return {
        "workspace": descriptor,
        "mode": detail["mode"],
        "profile_id": detail["profile_id"],
        "reference_id": detail["reference_id"],
        "detected_at": detail["detected_at"],
        "artifacts": {
            name: {
                "object": name,
                "path": objects[name],
                "content_hash": detail["content_hashes"][name],
            }
            for name in GENERATED_ARTIFACT_NAMES
        },
    }


def build_plan(
    root: Union[str, Path],
    *,
    actor: str,
    detected_at: Optional[str] = None,
    arxml_resolver: Optional[Callable[[str, str], Any]] = None,
) -> Result:
    """Build the six-artifact assessment bundle for `root`'s workspace and persist it.

    Lock, then load inside the lock, then: refuse a frozen workspace (`workspace-frozen`), read the
    profile and the reference material through the shared readers, call the deterministic core for
    whichever mode intake recorded, persist all six :data:`GENERATED_ARTIFACT_NAMES` artifacts
    content-addressed under `generated/`, and record them with exactly one
    `commit.commit_workspace_change` (`operation_type: "plan-built"`, `status: "plan-generated"`).

    `detected_at` fixes the `detected_at` every derived `finding_attribution` entry carries. Supply
    it -- an RFC 3339 UTC timestamp -- to make the build reproducible: two calls with the same
    `detected_at`, against the same profile and reference material, produce byte-identical
    artifacts. Omit it and the current instant is captured once, at the start of the build, and
    shared by every finding.

    `arxml_resolver` is forwarded to the core in raw mode for a reference whose selected facts use
    non-JSON-Pointer selectors. It is **never** loaded from workspace content or from a CLI-supplied
    path; the materialized mode exists so that an ARXML-dependent profile needs no
    resolver at all.

    `data` is a plain JSON tree: the workspace descriptor, the intake mode, the profile/reference
    ids, the `detected_at` actually used, and each artifact's tracked name, workspace-relative path
    and content hash. Every failure is reported as issues, never raised -- including all three
    deterministic-core exceptions (`plan-assessment-failed`, `reference-input-build-failed`,
    `assessment-package-build-failed`).
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is no plan to build in it")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)

            closed = _closed_workspace_issues(
                root,
                layout,
                "this workspace is frozen: its published bundle is the plan of record, "
                "so rebuilding over it is refused",
            )
            if closed:
                return Result.failure(closed)

            profile = intake_service.load_profile(layout)
            material = intake_service.load_reference_material(layout)

            # Captured once, here, for the whole call -- see the module docstring on why every
            # finding in one build shares one instant.
            timestamp = detected_at if detected_at is not None else commit._now_utc_iso()

            artifacts = _artifacts_or_issue(
                profile,
                material,
                actor=actor,
                detected_at=timestamp,
                arxml_resolver=arxml_resolver,
            )
            if isinstance(artifacts, Issue):
                return Result.failure(artifacts)

            content_hashes, paths = _store_artifacts(root, artifacts)

            detail = {
                "mode": material["mode"],
                "profile_id": profile["profile_id"],
                "reference_id": material["fact_manifest"]["reference_id"],
                "detected_at": timestamp,
                "content_hashes": dict(content_hashes),
            }
            result = commit.commit_workspace_change(
                root,
                layout=layout,
                operation_type=PLAN_BUILD_OPERATION_TYPE,
                actor=actor,
                detail=detail,
                updated_objects=dict(paths),
                updated_status=PLAN_GENERATED_STATUS,
            )
            if not result.ok:
                return result

            # Re-read, so the descriptor returned is the manifest now on disk rather than the
            # in-memory assumption that produced it.
            opened = workspace.open_workspace(root)
            if not opened.ok:
                return opened

            return Result.success(_build_data(opened.data, detail, result.data["objects"]))
    except WorkbenchError as exc:
        return exc.as_result()


@dataclass(frozen=True)
class _PlanInspection:
    """One read-only pass over a built bundle: what is persisted, and what is wrong with it.

    Shared by :func:`get_plan_review_view` and (Task 14) `review_plan`, so the review an assessor
    confirms is the review that was shown to them -- the same artifacts, the same hashes, the same
    issues, produced by one code path rather than by two that could disagree about freshness.
    """

    artifacts: dict
    content_hashes: dict
    profile: dict
    material: dict
    issues: tuple


def _reference_input_package_issues(artifacts: Mapping[str, Any]) -> list[Issue]:
    """Every way the persisted reference-input pair is not the kind of document it claims to be.

    Run before `validate_assessment_plan_integrity`, never after: that function assumes well-formed
    inputs and indexes straight into `selected_facts[].canonical_id`/`entries[].canonical_id`, so a
    document tampered into a different shape would raise there rather than be reported. (Its
    *content* disagreeing with the plan is a different matter, and one the integrity check itself
    catches through `reference_input_ref`'s recorded hashes.)
    """
    issues: list[Issue] = []
    for name, (schema_name, code) in _REFERENCE_INPUT_SCHEMAS.items():
        validation = validate_tree(artifacts[name], schema_name, source_label=f"<persisted {name}>")
        if not validation.ok:
            issues.append(
                Issue(
                    code=code,
                    message=(
                        f"the persisted {name} is not valid against {schema_name}.schema.json: "
                        + validation.format_report()
                    ),
                    location=f"objects.{name}",
                )
            )
    return issues


def _plan_integrity_issues(
    artifacts: Mapping[str, Any], *, profile: dict[str, Any], material: Mapping[str, Any]
) -> list[Issue]:
    """The frozen M2c2 cross-document integrity check, run over what is actually persisted.

    Each finding is carried through under **its own** `issue_type` as the issue code -- a plan whose
    `scope_ref` no longer matches its profile and a plan naming a fact its bound package dropped are
    different problems and stay distinguishable -- with the finding's full detail rendered into the
    message rather than paraphrased away.
    """
    findings = assessment_plan_integrity.validate_assessment_plan_integrity(
        artifacts[PLAN_ARTIFACT_NAME],
        profile=profile,
        fact_manifest=material["fact_manifest"],
        rpc=material["rpc"],
        developer_package_manifest=artifacts["reference_input_manifest"],
        developer_package_payload=artifacts["reference_input_payload"],
        generation_rules=None,
    )
    return [
        Issue(
            code=finding["issue_type"],
            message=(
                "the persisted assessment plan disagrees with the inputs it claims to have been "
                "built from: " + json.dumps(finding, sort_keys=True, ensure_ascii=False)
            ),
            location=f"objects.{PLAN_ARTIFACT_NAME}",
        )
        for finding in findings
    ]


def _inspect_plan(layout: workspace.WorkspaceLayout) -> _PlanInspection:
    """Read and judge the persisted bundle `layout` tracks. Raises :class:`WorkbenchError`.

    Raises -- rather than reporting -- for the states in which there is nothing to review at all: no
    bundle (`plan-not-built`), an object that escapes the workspace (`workspace-path-escape`), an
    object whose bytes no longer hash to its own filename (`content-hash-mismatch`), or a profile /
    reference material that cannot be read. Each is converted at the public boundary, exactly like
    the shared readers this composes.

    Everything it *can* read is judged, and those findings come back as issues:

    1. the three projections, **re-derived fresh** from the persisted `assessment_plan` and compared
       by content hash (a hash of a freshly rendered value, not a hash read off disk), so a
       persisted projection that no longer follows from the plan is named individually;
    2. `AssessmentPackageBuildError`, which every renderer raises on a schema-invalid
       `assessment_plan` -- converted here, not only at `build_plan`'s boundary, since a persisted
       plan can be schema-invalid however valid the one that was built was;
    3. `validate_assessment_plan_integrity`'s cross-document findings.

    Checks 1 and 3 are skipped -- not silently, they are unreachable -- when the plan will not
    render: a document the renderers refuse is a document the integrity check may not index into
    either, and reporting one diagnosis of a broken plan is better than stacking a second, derived
    one on top of it.
    """
    missing = [name for name in GENERATED_ARTIFACT_NAMES if name not in layout.objects]
    if missing:
        raise WorkbenchError(
            code="plan-not-built",
            message=(
                "this workspace has no plan to review: it tracks no "
                + ", ".join(missing)
                + " object(s). Run `xavet plan build` first."
            ),
            location=f"objects.{missing[0]}",
        )

    # Every read goes through the verifying reader, so nothing below reasons about content that has
    # not already been checked against its own content address.
    artifacts = {
        name: storage.read_content_addressed_object(layout.path_for(name))
        for name in GENERATED_ARTIFACT_NAMES
    }
    profile = intake_service.load_profile(layout)
    material = intake_service.load_reference_material(layout)

    content_hashes = {
        name: storage.content_digest(artifacts[name]) for name in GENERATED_ARTIFACT_NAMES
    }

    issues: list[Issue] = []
    try:
        fresh = render_projections(artifacts[PLAN_ARTIFACT_NAME])
    except assessment_package_builder.AssessmentPackageBuildError as exc:
        issues.append(_core_failure("assessment-package-build-failed", exc))
    # Its own clause rather than a tuple with the line above, so the class name stays greppable at
    # both of this module's boundaries (`test_plan_service_review_view.py` counts it). Each renderer
    # schema-validates its input, and `jsonschema` raises `RecursionError` -- a `RuntimeError` no
    # caller catches -- rather than reporting, for a persisted plan nested past the depth it can
    # walk. That plan is untrusted workspace content whose content address proves only
    # that nobody edited it after it was written, so "too deep to render" is a property of the
    # bundle, reported under the code every other renderer refusal already uses instead of being
    # raised out of `get_plan_review_view`/`review_plan`/`freeze_plan`.
    except RecursionError as exc:
        issues.append(_core_failure("assessment-package-build-failed", exc))
    else:
        for name in PROJECTION_ARTIFACT_NAMES:
            rederived = storage.content_digest(fresh[name])
            if rederived != content_hashes[name]:
                issues.append(
                    Issue(
                        code="projection-mismatch",
                        message=(
                            f"the persisted {name} ({content_hashes[name]}) is not what this "
                            f"workspace's assessment_plan projects to ({rederived}): it is stale, "
                            "or it was replaced out of band. Rebuild the plan before reviewing it."
                        ),
                        location=f"objects.{name}",
                    )
                )
        package_issues = _reference_input_package_issues(artifacts)
        issues.extend(package_issues)
        if not package_issues:
            try:
                issues.extend(_plan_integrity_issues(artifacts, profile=profile, material=material))
            # `validate_assessment_plan_integrity` walks and cross-indexes five untrusted documents
            # and its findings are rendered through `json.dumps` -- both recursive, and neither is
            # bounded by the validator limits the readers above enforce. A bundle it cannot walk is
            # the same kind of finding as one the renderers refuse, and reported under the same
            # code, rather than being the one exception that leaves a public service (`errors`
            # module docstring).
            except RecursionError as exc:
                issues.append(_core_failure("assessment-package-build-failed", exc))

    return _PlanInspection(
        artifacts=artifacts,
        content_hashes=content_hashes,
        profile=profile,
        material=material,
        issues=tuple(issues),
    )


def get_plan_review_view(root: Union[str, Path]) -> Result:
    """Return the built bundle `root`'s workspace tracks, with every problem found in it.

    **A pure read.** Takes no lock, writes nothing -- not even the transient lock file -- and
    re-derives rather than remembers: the three projections are rendered **fresh** from the
    persisted `assessment_plan` on every call and compared against what is stored (module docstring
    on why a hash-only review is not a review), the plan's cross-document integrity is re-checked
    through `validate_assessment_plan_integrity`, and every content-addressed object is verified
    against its own filename on the way in.

    `data` is a plain JSON tree: the workspace's `status`, the `profile_id`/`reference_id` the
    bundle is bound to, and each of the six :data:`GENERATED_ARTIFACT_NAMES` artifacts with its
    tracked name, workspace-relative path, content hash and full content -- an assessor cannot
    confirm what they cannot read, so the documents themselves are carried, exactly as
    `get_profile_view` carries the profile.

    `data` is returned **alongside** any issues, not instead of them (the shape
    `validate_workspace` established): a review view whose whole purpose is to show what is wrong
    would be useless if finding something wrong emptied it. Issues are `projection-mismatch`,
    `assessment-package-build-failed` (a schema-invalid persisted plan, from a renderer's own
    refusal), `reference-input-manifest-invalid`/`reference-input-payload-invalid`, and every
    `validate_assessment_plan_integrity` finding under its own `issue_type`. `plan-not-built`,
    `content-hash-mismatch`, `workspace-path-escape`, `profile-not-imported`,
    `reference-not-imported`, `workspace-not-found` and the rest arrive as a failed `Result`
    carrying no data, since there is then no bundle to show.
    """
    try:
        layout = workspace._load_layout(root)
        inspection = _inspect_plan(layout)
    except WorkbenchError as exc:
        return exc.as_result()

    data = {
        "status": layout.status,
        "profile_id": inspection.profile["profile_id"],
        "reference_id": inspection.material["fact_manifest"]["reference_id"],
        "artifacts": {
            name: {
                "object": name,
                "path": str(layout.objects[name]),
                "content_hash": inspection.content_hashes[name],
                "content": inspection.artifacts[name],
            }
            for name in GENERATED_ARTIFACT_NAMES
        },
    }
    return Result(data=data, issues=inspection.issues)


def _inspection_summary(
    layout: workspace.WorkspaceLayout, inspection: _PlanInspection
) -> dict[str, Any]:
    """What a refused review or freeze says about the bundle it judged."""
    return {
        "status": layout.status,
        "profile_id": inspection.profile["profile_id"],
        "reference_id": inspection.material["fact_manifest"]["reference_id"],
        "content_hashes": dict(inspection.content_hashes),
    }


def _review_refusal(inspection: _PlanInspection, confirmed: bool) -> list[Issue]:
    """Why the inspected bundle cannot be recorded as reviewed, or an empty list if it can."""
    # Issues before confirmation, so a caller who asked to confirm a broken bundle is told *what* is
    # broken rather than that they forgot a flag.
    if inspection.issues:
        return list(inspection.issues)

    if confirmed is not True:
        return [
            Issue(
                code="confirmation-required",
                message=(
                    "reviewing a plan records an explicit assessor confirmation and is what "
                    "permits a later freeze; confirm the six generated artifacts as they stand with "
                    "`xavet plan review --actor NAME --confirm`"
                ),
                location=workspace.WORKSPACE_MANIFEST_NAME,
            )
        ]
    return []


def _review_record(inspection: _PlanInspection, actor: str) -> dict[str, Any]:
    """A new review record: `actor` confirms, now, the content `inspection` judged."""
    return {
        "review_id": REVIEW_ID_PREFIX + uuid.uuid4().hex,
        "reviewed_at": commit._now_utc_iso(),
        "actor": actor,
        # Exactly the six, taken from the inspection that judged them -- never "everything under
        # generated/", and never this record itself (see REVIEWS_CATEGORY).
        "content_hashes": {
            name: inspection.content_hashes[name] for name in GENERATED_ARTIFACT_NAMES
        },
    }


def _review_data(
    descriptor: Mapping[str, Any],
    summary: Mapping[str, Any],
    record: Mapping[str, Any],
    objects: Mapping[str, Any],
) -> dict[str, Any]:
    """The plain JSON tree a successful :func:`review_plan` carries."""
    return {
        "workspace": descriptor,
        "profile_id": summary["profile_id"],
        "reference_id": summary["reference_id"],
        "review": dict(record),
        "review_record": {
            "object": REVIEW_RECORD_OBJECT_NAME,
            "path": objects[REVIEW_RECORD_OBJECT_NAME],
            "content_hash": storage.content_digest(record),
        },
    }


def review_plan(root: Union[str, Path], *, actor: str, confirmed: bool) -> Result:
    """Record `actor`'s explicit confirmation of the bundle `root`'s workspace has built.

    **A real state transition, not a side effect of looking.** :func:`get_plan_review_view` shows an
    assessor the bundle and everything wrong with it and changes nothing; this function is the
    separate, confirmable step that says "I have looked, and I accept this content". The roadmap
    requires consequential actions to be explicitly confirmed, and Task 15's `freeze_plan` requires a
    prior *matching* review -- so without this transition a freshly built, never-examined bundle
    could be frozen, which is exactly the hole the plan's round-1 review found and closed.

    Lock, then load inside the lock, then refuse -- **changing nothing at all** -- unless all of:

    - the workspace is not already frozen (`workspace-frozen`);
    - :func:`_inspect_plan` reports **zero** issues. That is deliberately the *same* inspection
      :func:`get_plan_review_view` returned, run again here inside the lock over the layout loaded
      here, so what is confirmed is what was shown and nothing could have moved in between. Zero
      issues means: every artifact still hashes to its own filename, the three projections still
      re-derive from the persisted plan, both reference-input documents are still well formed, and
      `validate_assessment_plan_integrity` still finds the plan consistent with the profile and
      reference material it names. A schema-invalid persisted plan arrives here as the caught
      `AssessmentPackageBuildError` the inspection converts, so it blocks the review like any other
      issue rather than escaping as a traceback;
    - `confirmed` is exactly `True`. Not merely truthy: a confirmation flag that arrived as a
      non-empty string (`"no"`, an unparsed CLI value) must not authorize a consequential action.

    On success one review record -- `review_id`, `reviewed_at`, `actor`, and the content hash of
    each of the six :data:`GENERATED_ARTIFACT_NAMES` **and nothing else** -- is persisted under
    :data:`REVIEWS_CATEGORY`, tracked as :data:`REVIEW_RECORD_OBJECT_NAME`, and recorded by exactly
    one `commit.commit_workspace_change` (`operation_type: "plan-reviewed"`, `status: "reviewed"`).
    The hashes are :attr:`_PlanInspection.content_hashes`, already computed over the verified content
    the inspection read, rather than recomputed from a second read that could see something else.

    The record is written content-addressed like every other tracked object, so Task 15 reads it
    back through `storage.read_content_addressed_object` and a record edited after the fact is
    refused rather than trusted -- `reviews/<review_id>-<content hash>.json`. It is **not** written
    under `generated/`; see :data:`REVIEWS_CATEGORY`.

    Nothing about a review is idempotent-by-content: each confirmation is its own act by its own
    actor at its own instant, so a second confirmed call always mints a new record. After a
    `build_plan` re-run the content has changed, the status is back to `plan-generated`, and the new
    record carries the new hashes -- the old one stays on disk, referenced by nothing.
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is no plan to review in it")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)

            # See `_closed_workspace_issues`: a published-but-uncommitted freeze is refused on the
            # bundle's existence, so a review cannot be recorded against a workspace already closed.
            closed = _closed_workspace_issues(
                root,
                layout,
                "this workspace is frozen: its published bundle is the plan of record, "
                "and re-reviewing it would change nothing that is still changeable",
            )
            if closed:
                return Result.failure(closed)

            inspection = _inspect_plan(layout)
            summary = _inspection_summary(layout, inspection)

            refusal = _review_refusal(inspection, confirmed)
            if refusal:
                return Result.failure(refusal, data=summary)

            record = _review_record(inspection, actor)
            validation = validate_tree(
                record, REVIEW_RECORD_SCHEMA_NAME, source_label=f"<review of {root}>"
            )
            if not validation.ok:
                return Result.failure(
                    Issue(
                        code="review-record-invalid",
                        message=(
                            "refusing to record a review that is not schema-valid: "
                            + validation.format_report()
                        ),
                        location=REVIEWS_CATEGORY,
                    ),
                    data=summary,
                )

            path = storage.write_content_addressed_object(
                root / REVIEWS_CATEGORY, record["review_id"], record
            )

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                operation_type=REVIEW_OPERATION_TYPE,
                actor=actor,
                detail={
                    "review_id": record["review_id"],
                    "reviewed_at": record["reviewed_at"],
                    "profile_id": summary["profile_id"],
                    "reference_id": summary["reference_id"],
                    "content_hashes": dict(record["content_hashes"]),
                },
                updated_objects={REVIEW_RECORD_OBJECT_NAME: path},
                updated_status=REVIEWED_STATUS,
            )
            if not result.ok:
                return result

            # Re-read, so the descriptor returned is the manifest now on disk.
            opened = workspace.open_workspace(root)
            if not opened.ok:
                return opened

            return Result.success(
                _review_data(opened.data, summary, record, result.data["objects"])
            )
    except WorkbenchError as exc:
        return exc.as_result()
