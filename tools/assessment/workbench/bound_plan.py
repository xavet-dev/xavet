"""The frozen plan an assessment session is bound to, read and verified.

This module answers two questions: **is the published bundle still the plan of record this session
was bound to**, and **what does that plan say**.

**The binding is by content; the path is only a hint.** `plan_binding.content_hashes` is copied out
of the bound bundle's own `freeze-record.json` and is the authority on what the plan says.
`source_root` records where that workspace was, absolute and fully resolved, and is re-resolved on
every read; it is provenance, never an authority. A binding that does not hold is refused in exactly
two ways, `plan-binding-unreachable` and `plan-binding-drift`, and there is no third outcome.

:func:`read_bound_artifact` returns one artifact after its bytes verify, and
:func:`verify_plan_binding` gives the verdict on every one of them. :func:`bound_test_cases`,
:func:`bound_control_points` and :func:`required_instruction_refs` read the plan itself and check
its shape before anything indexes it: the bundle lives in a root the session never writes.

The module is `bound_plan` and not `plan_binding`, because `plan_binding` is the manifest field and
a local variable throughout the package.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping, Optional

from tools.assessment import _filesystem
from tools.assessment.workbench import (
    assessment_session,
    frozen_bundle,
    session_manifest,
    storage,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError, parse_json


def _binding_issue(code: str, message: str, name: str) -> WorkbenchError:
    return WorkbenchError(code=code, message=message, location=f"plan_binding.{name}")


def _bound_frozen_dir(layout: session_manifest.SessionLayout, name: str) -> Path:
    """The published bundle directory this session is bound to, re-resolved and checked.

    `source_root` was recorded absolute and fully resolved at `session init`; it is re-resolved here
    and compared against that recording, because a path is only a *hint* -- the authority is
    `content_hashes`. A root that has been moved, replaced by a different directory, or turned into
    a symlink pointing somewhere else no longer resolves to what was recorded, and that is
    `plan-binding-unreachable` rather than a silent read of whatever is there now.

    There is deliberately **no containment guard** on `source_root`, unlike every other path this
    workbench resolves: the bound workspace is by construction *outside* the session root, so there
    is no base to contain it in. What replaces it is the resolved-path equality above plus the byte
    digest below -- neither of which a substituted directory can satisfy. What the workspace
    publishes does have a base: `frozen/`, and each artifact in it, has to stay inside.
    """
    recorded = layout.plan_binding.get("source_root")
    if not isinstance(recorded, str) or not recorded:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the session's plan binding records no usable source_root ({recorded!r}), so the "
            "bound bundle cannot be located at all",
            name,
        )

    source = Path(recorded)
    try:
        resolved = _filesystem.realpath(source)
        is_dir = _filesystem.is_dir(source)
    except OSError as exc:
        # An `OSError` escaping here would cross the service boundary untranslated -- an
        # over-long component or a directory that may not be searched, in a path this project did
        # not write is an ordinary property of an unreachable binding, not a programming bug.
        raise _binding_issue(
            "plan-binding-unreachable",
            f"cannot inspect the bound workspace {recorded}: {exc}",
            name,
        ) from exc

    if not is_dir:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound workspace {recorded} is gone or is no longer a directory, so the plan of "
            "record this session was conducted against cannot be read",
            name,
        )
    if resolved != recorded:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound workspace {recorded} now resolves to {resolved}: the path recorded at "
            "session init no longer names the same directory, and a session never reads a plan of "
            "record it cannot prove it is bound to",
            name,
        )

    frozen_dir = Path(resolved) / frozen_bundle.FROZEN_DIRECTORY_NAME
    try:
        _filesystem.resolve_inside(source, frozen_dir)
        published = _filesystem.is_dir(frozen_dir)
    except (OSError, _filesystem.PathEscape) as exc:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"cannot use {frozen_dir}, the bundle this session is bound to: {exc}",
            name,
        ) from exc
    if not published:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound workspace {recorded} has no "
            f"{frozen_bundle.FROZEN_DIRECTORY_NAME}/ directory: its published plan of record is gone",
            name,
        )
    stated = layout.history.binding
    for key in ("freeze_id", "source_root"):
        if key in stated and stated[key] != layout.plan_binding.get(key):
            raise _binding_issue(
                "plan-binding-drift",
                f"the session is bound to the {key} {layout.plan_binding.get(key)!r}, and it was "
                f"initialized against {stated[key]!r}: the binding was changed outside the "
                "workbench",
                name,
            )
    return frozen_dir


def bound_artifact_path(layout: session_manifest.SessionLayout, name: str) -> Path:
    """Where the bound bundle's `name` artifact is published, or raise `plan-binding-unreachable`.

    Located by :func:`frozen_bundle.published_object_name` -- the one rule this repo has for "which
    published file is this artifact" -- rather than by re-deriving a filename, which would have to
    guess an extension.
    """
    digest = layout.plan_binding.get("content_hashes", {}).get(name)
    if not isinstance(digest, str) or not digest:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the session's plan binding records no content hash for {name!r}, so there is nothing "
            f"to verify it against (bound artifacts: "
            f"{sorted(layout.plan_binding.get('content_hashes', {}))})",
            name,
        )

    frozen_dir = _bound_frozen_dir(layout, name)
    try:
        published = frozen_bundle.published_object_name(frozen_dir, name, digest)
    except OSError as exc:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"cannot list the bound bundle {frozen_dir}: {exc}",
            name,
        ) from exc

    if published is None:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound bundle {frozen_dir} publishes no artifact named {name!r} at the digest "
            f"this session recorded ({digest}); the published bundle is not the one this session "
            "was bound to",
            name,
        )
    try:
        _filesystem.resolve_inside(frozen_dir, frozen_dir / published)
    except _filesystem.PathEscape as exc:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound artifact {frozen_dir / published} is outside the published bundle: it {exc}",
            name,
        ) from exc
    return frozen_dir / published


def read_bound_artifact(layout: session_manifest.SessionLayout, name: str) -> Any:
    """One artifact of the bound plan of record, returned only after its bytes verify.

    **The bytes**, not the parsed tree. The two digests coincide for a bundle nothing has touched --
    a published artifact holds exactly `canonical_json_bytes(content)`, and `content_hashes` is the
    digest of that serialization -- so the byte check is never *weaker*, and it is strictly stronger
    in the one case that matters here: a published artifact re-indented in place still parses to the
    same tree, so `storage.read_content_addressed_object` accepts it, while this refuses it as
    `plan-binding-drift`. That difference is the whole point. A workspace's own reader is asking
    "is this still the same document"; a session is asking "is this still the exact plan of record I
    was bound to", and an assessment whose trials cite a plan that was edited after the freeze is
    not reproducible whether or not the edit changed its meaning.

    Two refusals and no third: `plan-binding-unreachable` (the root is gone, no longer resolves to
    what was recorded, holds no `frozen/`, or does not publish this artifact) and
    `plan-binding-drift` (it resolves and the bytes disagree). Neither can be produced by XAVET
    itself -- from `frozen`, `plan freeze` is idempotent-or-conflict and `plan build` refuses -- so
    both mean the published bundle was changed out of band, which is exactly why
    workspace content is never trusted.
    """
    return _read_bound_artifact_at(layout, bound_artifact_path(layout, name), name)


def _read_bound_artifact_at(layout: session_manifest.SessionLayout, path: Path, name: str) -> Any:
    """:func:`read_bound_artifact` once the artifact has already been located.

    Split out so :func:`verify_plan_binding` -- which needs the *path* for its report and the
    verdict for its answer -- resolves each artifact once instead of re-resolving `source_root` and
    re-listing the whole bundle a second time per artifact.
    """
    expected = layout.plan_binding["content_hashes"][name]

    try:
        raw = _filesystem.read_bytes(path)
    except OSError as exc:
        raise _binding_issue(
            "plan-binding-unreachable",
            f"cannot read the bound artifact {path}: {exc}",
            name,
        ) from exc

    actual = storage.DIGEST_PREFIX + hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise _binding_issue(
            "plan-binding-drift",
            f"the bound artifact {path} hashes to {actual}, but this session was bound to "
            f"{expected}: the published plan of record was changed out of band after this session "
            "was created, so nothing here can be attributed to the plan it claims",
            name,
        )

    try:
        return parse_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        # Reached only for a bundle whose bytes verify and yet are not JSON -- that is, one this
        # project never published, carrying a digest it nonetheless matches. Reported as an
        # unreachable binding rather than crashing, because the artifact is unusable either way.
        raise _binding_issue(
            "plan-binding-unreachable",
            f"the bound artifact {path} verifies against its recorded digest but is not parseable "
            f"JSON: {exc}",
            name,
        ) from exc


def verify_plan_binding(layout: session_manifest.SessionLayout) -> dict:
    """Every bound artifact's verdict, in one pass, without loading any of them into the result.

    Reports **all** of them rather than stopping at the first failure: a diagnostic that
    short-circuits tells an assessor about one broken artifact and hides the other five, and the
    difference between "one file was edited" and "the whole bundle was replaced" is exactly what
    they need to see.

    **Every artifact a plan of record consists of is asked about, not merely every artifact the
    binding happens to name.** The names come from `frozen_bundle._FROZEN_ARTIFACT_NAMES` unioned with
    the binding's own keys, because `all()` over an empty mapping is `True`: a manifest edited to
    drop its `content_hashes` -- or to keep only the ones that still verify -- would otherwise be
    reported as a *verified* binding by the one tool an assessor reaches for to check exactly that.
    This is the hole `frozen_bundle._FROZEN_ARTIFACT_NAMES` exists to close on the publishing side
    ("complete" cannot mean "every key the record happens to name"), closed here on the reading side.
    A name the binding does not carry is reported as `plan-binding-unreachable`, which is what it is:
    there is nothing to verify that artifact against.

    Returns a plain JSON tree -- `{"verified": bool, "artifacts": {name: {...}}}` -- because it is
    reported through `session validate`'s `Result.data`. Each artifact carries its own `status`
    (`verified`, or the issue code that refused it), the `path` where it was found when it was found
    at all -- a drifted artifact *was* found, and reporting `null` there would hide the one file the
    assessor has to look at -- and the message. Contents are never included: this answers whether
    the binding holds, not what the plan says.
    """
    recorded = layout.plan_binding.get("content_hashes")
    names = set(frozen_bundle._FROZEN_ARTIFACT_NAMES)
    if isinstance(recorded, Mapping):
        names |= set(recorded)

    artifacts: dict = {}
    for name in sorted(names):
        path: Optional[Path] = None
        try:
            path = bound_artifact_path(layout, name)
            _read_bound_artifact_at(layout, path, name)
        except WorkbenchError as exc:
            artifacts[name] = {
                "status": exc.issue.code,
                "path": None if path is None else str(path),
                "message": exc.issue.message,
            }
            continue
        artifacts[name] = {"status": "verified", "path": str(path), "message": None}

    return {
        "verified": all(entry["status"] == "verified" for entry in artifacts.values()),
        "artifacts": artifacts,
    }


def _unverified_issues(verdict: Mapping[str, Any]) -> list[Issue]:
    """One issue for each artifact that a :func:`verify_plan_binding` verdict does not verify, in
    the order of their names; none for a binding that holds."""
    return [
        assessment_session._issue(
            entry["status"],
            f"the bound plan of record cannot be verified: {entry['message']}",
            location=f"plan_binding.{name}",
        )
        for name, entry in sorted(verdict["artifacts"].items())
        if entry["status"] != "verified"
    ]


def _binding_unusable(message: str) -> WorkbenchError:
    """The refusal :func:`required_instruction_refs` raises for a bound plan it cannot read.

    `plan-binding-unreachable` rather than a new code: `read_bound_artifact`
    already reports an artifact that verifies against its digest and is nonetheless unusable that
    way, and one condition answered by two codes would make an assessor's runbook ambiguous.
    """
    return WorkbenchError(
        code="plan-binding-unreachable",
        message=message,
        location="plan_binding.assessment_plan",
    )


def bound_test_cases(
    layout: session_manifest.SessionLayout, *, purpose: str
) -> list[Mapping[str, Any]]:
    """The bound plan's `test_cases`, shape-checked before anything indexes them.

    The one place the four-stage guard over a bound plan lives, because two services need it and
    this module holds what more than one service reads of the plan:
    :func:`required_instruction_refs` asks for the instruction refs the test cases name, and
    `trial_service._test_case_by_ref` asks for the one test case a trial is an attempt at. Written
    twice it drifted -- the two copies' messages already differed -- and a shape guard that two
    modules keep separately is a guard one of them can lose.

    Read through :func:`read_bound_artifact`, so the answer comes from the **plan of record**,
    verified against the digest this session was bound to, rather than from a copy that could have
    drifted.

    **The shape is checked before anything is indexed.** `read_bound_artifact` promises only that
    the bytes verify against the recorded digest and parse as JSON -- deliberately, because a
    session cannot schema-check every artifact of a bundle it does not own -- so a plan that is a
    JSON array, string or number reaches here as one. It lives in a *different* root this session
    never writes, which must be assumed untrusted, and an `AttributeError` escaping
    this reader would cross its caller's `except WorkbenchError` and reach the CLI as exit 3, "a
    genuine programming bug", for a published bundle somebody edited.

    A `test_cases` *element* that is not a mapping is refused rather than skipped: skipping it would
    drop whatever the element was meant to carry -- an instruction ref `open_session` requires a
    declaration for, or the very test case a trial is an attempt at -- and a caller reading a
    silently shortened plan would attribute its work to a plan of record that does not say what this
    session read.

    A plan with no `test_cases` at all is an empty list and not an error: a scope that resolved to
    nothing applicable is a real state, and what the *caller* makes of an empty plan differs (no
    instruction sets required; no such test case).

    `purpose` completes each refusal's sentence -- "…, so it carries no test cases <purpose>" -- so
    the message says what the caller could not do, while the guard itself has one spelling.

    Raises :class:`WorkbenchError` (`plan-binding-unreachable`) via :func:`_binding_unusable`.
    """
    plan = read_bound_artifact(layout, "assessment_plan")
    if not isinstance(plan, Mapping):
        raise _binding_unusable(
            f"the bound assessment_plan is a {type(plan).__name__}, not a JSON object, so it "
            f"carries no test cases {purpose}"
        )

    test_cases = plan.get("test_cases")
    if test_cases is None:
        test_cases = []
    if not isinstance(test_cases, list):
        raise _binding_unusable(
            f"the bound assessment_plan's test_cases is a {type(test_cases).__name__}, not a "
            f"list, so it carries no test cases {purpose}"
        )

    for index, test_case in enumerate(test_cases):
        if not isinstance(test_case, Mapping):
            raise _binding_unusable(
                f"the bound assessment_plan's test_cases[{index}] is a "
                f"{type(test_case).__name__}, not a JSON object; a test case that cannot be read "
                "may be the very one this session needs"
            )
    return list(test_cases)


def bound_control_points(test_case: Mapping[str, Any]) -> tuple[str, ...]:
    """One bound test case's `control_points`, shape-checked before anything indexes them.

    The counterpart of :func:`bound_test_cases` one level down, and here for its stated reason: two
    modules ask this question -- `checkpoint_rules._control_point` resolves the text of the one
    control point a checkpoint answers, and `session_close_service.close_session`'s check 6 asks how
    many a test case has before it can say which are unrecorded -- and a shape guard two modules
    keep separately is a guard one of them can lose.

    Pure over the already-resolved test case rather than a reader taking a `test_case_ref`, because
    finding the test case is `trial_service._test_case_by_ref`'s question and this module sits
    *below* that service: the guard belongs where both callers can reach it, the lookup stays where
    it already lives.

    An unusable `control_points` -- absent, not a list, or carrying anything but non-empty strings --
    is `plan-binding-unreachable`, the code every other unusable bound artifact gets, naming the
    test case. The bundle lives in a root the session never writes and that content is
    untrusted, so a `TypeError` escaping here would reach the CLI as exit 3, "a genuine programming
    bug", for a published bundle somebody edited.

    An **empty** array is not refused here: it is perfectly readable, and it says the true thing --
    this plan gives the operator nothing to check at this test case. What a caller makes of that
    differs (`_control_point` reports every index as outside it; check 6 asks about nothing).

    Raises :class:`WorkbenchError` (`plan-binding-unreachable`).
    """
    points = test_case.get("control_points")
    if not isinstance(points, list) or any(
        not isinstance(point, str) or not point for point in points
    ):
        raise _binding_unusable(
            f"the bound assessment_plan's test case {test_case.get('id')!r} carries a "
            f"control_points of {points!r}, which is not an array of non-empty strings: a "
            "checkpoint identifies the control point it answers by index into that array, and "
            "there is nothing here to index"
        )
    return tuple(points)


def required_instruction_refs(layout: session_manifest.SessionLayout) -> list[str]:
    """Every distinct `developer_instructions_ref` the bound plan's test cases name, sorted.

    Read through `read_bound_artifact`, so the set comes from the **plan of record** -- verified
    against the digest this session was bound to -- rather than from the operator's memory or from a
    copy that could have drifted. A plan with no test cases requires no instruction sets, which is a
    real state (a scope that resolved to nothing applicable) and not an error here.

    **The shape is checked before anything is indexed**, by :func:`bound_test_cases`, which holds
    that guard for both of its callers and states the reason in full. A plan whose shape cannot
    carry test cases is refused as `plan-binding-unreachable`, the code every other unusable bound
    artifact already gets: the binding resolves, and what it resolves to is not a plan.
    """
    refs = set()
    for index, test_case in enumerate(
        bound_test_cases(layout, purpose="to read instruction references from")
    ):
        ref = test_case.get("developer_instructions_ref")
        if ref is None or ref == "":
            continue
        if not isinstance(ref, str):
            # `sorted` over a set mixing strings with anything else raises `TypeError`, which is
            # the same exit-3 escape by another name -- and a reference that is not a string names
            # no declaration an assessor could ever satisfy.
            raise _binding_unusable(
                f"the bound assessment_plan's test_cases[{index}].developer_instructions_ref is a "
                f"{type(ref).__name__}, not a string, so no declaration could answer it"
            )
        refs.add(ref)
    return sorted(refs)
