"""Intake application services: the SUT profile and the reference material enter a workspace here.

This is the first *service* module -- the first place the workbench's primitives (lock, layout,
content-addressed storage, commit protocol) are composed into an operation an assessor invokes. It
adds no assessment logic whatsoever: a profile is validated against the frozen
`sut-profile.schema.json` contract, persisted verbatim, and recorded. Every normative judgement
about that profile (`profile_invariants.check_invariants`, applicability, scope) is made later, by
the deterministic core, when `build_plan` calls it -- intake deliberately does not anticipate any of
it.

Four properties, each load-bearing for a later task:

- **Lock, then load, inside the lock.** :func:`import_profile` takes a `root`, never a caller-held
  :class:`~tools.assessment.workbench.workspace.WorkspaceLayout`, so there is no signature through
  which a layout loaded *outside* the lock could reach it. Deciding what to write from a manifest
  another writer may already have replaced is precisely what the commit protocol's
  `last_operation` check cannot catch: the manifest the loser overwrites is perfectly audited, it is
  simply no longer current (`lock.py`).
- **Validate before writing anything.** The profile is schema-validated, and its content hash
  computed, before a single byte is written -- so a rejected profile leaves the workspace
  byte-for-byte untouched, including its `intake/` directory listing, rather than leaving an
  orphaned object behind for an assessor to explain.
- **One write, one commit.** The profile is persisted by
  `storage.write_content_addressed_object` and recorded by exactly one
  `commit.commit_workspace_change`, which performs the manifest replace and the audit append as one
  operation-tagged, self-defending sequence. That sequence is never hand-rolled here (`commit.py`).
- **A frozen workspace is immutable.** Intake refuses at `status == "frozen"`
  (`workspace-frozen`): a frozen plan's bindings name the exact profile it was assessed against, and
  replacing that profile underneath a published bundle would make the bundle describe a SUT it never
  saw.

:func:`import_reference_material` is the second half of intake, and the one place M2Da's two
**reference-intake modes** are decided:

- **Raw mode** (`source_docs`) hands over the reference's own source documents, and is what a
  profile needing no ARXML resolution is imported through. It performs **no cross-validation of
  `source_docs` against `fact_manifest`**, deliberately: `source_docs` is a fixed, whole-reference,
  *profile-independent* set of `fact_role: input` documents (verified directly against the real EPB
  test scaffolding, which excludes `expected/*.yaml` and the two ARXML paths), so which subset a
  *particular* profile needs is not derivable at intake time -- there is no correct check to make
  here. An insufficient set is a real error, and it surfaces where it can actually be computed: as
  an explicit build-time failure `build_plan` already catches.
- **Materialized mode** (`materialized_manifest` + `materialized_payload`) hands over an
  already-built reference-input package, schema-validated against
  `reference-input-manifest.schema.json`/`reference-input-payload.schema.json` before it is
  persisted. This is what makes an ARXML-dependent, architecture-scope profile -- M3's primary
  scenario -- buildable through the CLI, since `build_plan` can reach M2c2's lower-level
  `build_assessment_plan` with the package already in hand and never needs to load a
  caller-supplied ARXML resolver (SUT-controlled code is never executed).

Exactly one mode must be supplied; both, or neither, is an explicit `reference-mode-invalid` issue
rather than a silent preference for one. **Both** modes schema-validate `fact_manifest`/`rpc` and
run `manifest_conformance.check(rpc, fact_manifest, source_manifest_bytes)`, refusing without
writing anything: that binding is what proves the RPC and the fact manifest describe the same
reference at the same version, and it is independent of how the facts were materialized.

All of it is persisted as **one** tracked object, `reference_material`, whose `mode` field is the
single downstream record of which mode was used. One object rather than five is a correctness
choice, not a compaction: `commit_workspace_change`'s `updated_objects` merges and never removes,
so a per-piece scheme would leave the previous mode's objects tracked after a re-import in the other
mode, and "which mode is this workspace in" would become a guess over a stale object set. The pieces
are also imported, validated and consumed strictly together -- the conformance binding is *between*
them -- so there is no operation that would want one without the others.

:func:`get_profile_view` is a pure read and takes no lock -- it creates no file, and a diagnosis
that writes is one that can change what it reports on (the same rule `validate_workspace` follows).
It reports a workspace with no profile as an explicit `profile-not-imported` issue rather than
raising: "not yet imported" is an ordinary lifecycle state the CLI and M2Db's protocol both render,
not an exceptional one.

`lock`, `workspace`, `storage` and `commit` are all called through their **module attributes**
(`lock.acquire_workspace_lock`, `workspace._load_layout`, ...), never through `from ... import`
bindings, for the same reason `commit.py` calls `audit.append_audit_event` that way: the tests that
prove lock-before-load ordering and single-commit discipline patch those attributes, and a direct
binding would silently defeat them and make those tests vacuous.
`test_intake_service.py` asserts the call style in source.

Every document validated here -- a caller-supplied profile, a caller-supplied fact manifest/RPC or
materialized pair, and every one of those read back out of the workspace -- goes through
`errors.validate_tree`, never `schema.validate_data` directly. Both are outside trees (a direct
service caller's argument, and untrusted workspace content), and `jsonschema` raises
`RecursionError` rather than reporting for one nested past the depth it can walk; that exception is
a `RuntimeError`, so it crosses this module's `except WorkbenchError` boundary untranslated. The
shared helper turns it into an ordinary not-ok validation result, which each site below reports
under the code it already owns (`profile-invalid`, `fact-manifest-invalid`, ...) -- one
implementation for the whole workbench rather than one guard per call site (`errors` module
docstring).

Issue codes this module introduces (kebab-case slugs, per module, as `errors.py` documents):
`profile-invalid` (a profile -- supplied, or read back out of the workspace -- that is not
schema-valid), `profile-not-imported` (no profile tracked yet), `workspace-frozen` (a mutating
intake against a frozen workspace), `reference-mode-invalid` (neither or both intake modes
supplied, or an incomplete materialized pair), `source-manifest-bytes-invalid`,
`source-docs-invalid`, `fact-manifest-invalid`, `reference-project-contract-invalid`,
`manifest-conformance-failed`, `materialized-manifest-invalid`, `materialized-payload-invalid`,
`reference-not-imported`, `reference-material-invalid`. `workspace-not-found` is reused verbatim
from `workspace.py`, and every `WorkbenchError` the primitives raise (`_load_layout`, `path_for`,
`read_content_addressed_object`, the lock, the storage writer) is converted to a `Result` at this
module's own boundary.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from pathlib import Path
from typing import Any, Mapping, Optional, Union, cast

from tools.assessment import manifest_conformance
from tools.assessment.workbench import commit, lock, storage, workspace
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: The name `workspace.yaml.objects` tracks the imported SUT profile under -- the one name every
#: later service (`scope_service`, `plan_service`) resolves a profile through, and the example
#: `assessment-workspace.schema.json`'s own description gives.
PROFILE_OBJECT_NAME = "sut_profile"

#: The workspace subdirectory imported (as opposed to generated) material lands in.
PROFILE_CATEGORY = "intake"

#: The frozen M1 contract a profile is validated against. Structural validation only -- see the
#: module docstring on what intake deliberately does *not* judge.
PROFILE_SCHEMA_NAME = "sut-profile"

#: The `operation_type` a profile import commits under.
PROFILE_IMPORT_OPERATION_TYPE = "profile-imported"

#: The lifecycle status a workspace carries once a profile has been imported. Applied on **every**
#: import, including a re-import over an existing profile: a different profile invalidates every
#: downstream derivation (scope, plan, review), so the workspace returns to the point in its
#: lifecycle from which those are re-derived rather than keeping a status describing artifacts built
#: against a profile that is no longer the one on record.
PROFILE_IMPORTED_STATUS = "intake-complete"

#: The name `workspace.yaml.objects` tracks the imported reference material under. **One** object,
#: not one per piece -- see the module docstring on why `updated_objects`' merge-only semantics make
#: a per-piece scheme ambiguous after a mode-switching re-import.
REFERENCE_OBJECT_NAME = "reference_material"

#: The workspace subdirectory reference material lands in.
REFERENCE_CATEGORY = "reference"

#: The frozen M1/M2 contracts each supplied document is validated against.
FACT_MANIFEST_SCHEMA_NAME = "reference-fact-manifest"
RPC_SCHEMA_NAME = "reference-project-contract"
MATERIALIZED_MANIFEST_SCHEMA_NAME = "reference-input-manifest"
MATERIALIZED_PAYLOAD_SCHEMA_NAME = "reference-input-payload"

#: The two reference-intake modes, recorded verbatim as `reference_material.mode` -- the one place a
#: later service reads to decide which deterministic-core entry point a plan is built through.
RAW_MODE = "raw"
MATERIALIZED_MODE = "materialized"
REFERENCE_MODES = (RAW_MODE, MATERIALIZED_MODE)

#: The `operation_type` a reference-material import commits under.
REFERENCE_IMPORT_OPERATION_TYPE = "reference-imported"

#: The lifecycle status a workspace carries once reference material has been imported. Applied on
#: **every** import, for the same reason `PROFILE_IMPORTED_STATUS` is: replacing the reference
#: material invalidates every artifact derived from the previous one.
REFERENCE_IMPORTED_STATUS = "reference-complete"

#: `source_manifest_bytes` is the only piece of reference material that is *bytes*, not a JSON
#: tree -- `manifest_conformance.check` hashes the manifest's raw bytes rather than re-deriving a
#: hash from the parsed dict, precisely so a dict that has drifted from the bytes it was parsed from
#: is still detectable. Base64 is used unconditionally (rather than UTF-8 text when it happens to
#: decode) so there is exactly one encoding path and no input for which the round trip is lossy.
_BYTES_ENCODING = "base64"


def _profile_schema_issue(validation: Any, location: str) -> Issue:
    """The `profile-invalid` issue for a profile that fails `sut-profile.schema.json`."""
    return Issue(
        code="profile-invalid",
        message=(
            "profile is not valid against sut-profile.schema.json: " + validation.format_report()
        ),
        location=location,
    )


def load_profile(layout: workspace.WorkspaceLayout) -> dict[str, Any]:
    """Read the profile `layout` tracks, verified against its own content hash *and* its schema.

    The single reader every later service goes through (`scope_service`, `plan_service`), so the
    guarantees a profile arrives with are stated once, here, rather than re-implemented per caller:

    - the object exists in `objects` (`profile-not-imported`),
    - its path stays inside the workspace (`workspace-path-escape`, `WorkspaceLayout.path_for`),
    - its bytes still hash to the value its own filename claims (`content-hash-mismatch`,
      `storage.read_content_addressed_object`),
    - and what those bytes decode to is still a schema-valid profile (`profile-invalid`).

    The last check is not redundant with the hash check, and the two catch different things: the
    hash proves the file was not altered *after* it was written, while the schema check proves the
    object the manifest now points at is a profile at all. An out-of-band edit that writes a
    self-consistent, correctly-hash-named object and repoints `objects.sut_profile` at it passes the
    first and fails the second (workspace content is untrusted).

    Raises :class:`WorkbenchError`, like the primitives it composes -- it sits below the service
    boundary, and each public function here converts the error at its own boundary.
    """
    if PROFILE_OBJECT_NAME not in layout.objects:
        raise WorkbenchError(
            code="profile-not-imported",
            message=(
                "this workspace tracks no SUT profile yet; import one with "
                "`xavet intake import-profile` before resolving scope or building a plan"
            ),
            location=f"objects.{PROFILE_OBJECT_NAME}",
        )

    path = layout.path_for(PROFILE_OBJECT_NAME)
    profile = storage.read_content_addressed_object(path)

    location = str(layout.objects[PROFILE_OBJECT_NAME])
    validation = validate_tree(profile, PROFILE_SCHEMA_NAME, source_label=str(path))
    if not validation.ok:
        raise WorkbenchError(_profile_schema_issue(validation, location))
    return profile


def _profile_view(layout: workspace.WorkspaceLayout, profile: Any) -> dict[str, Any]:
    """The plain JSON tree every profile-carrying `Result` returns."""
    return {
        "profile_id": profile["profile_id"],
        "object": PROFILE_OBJECT_NAME,
        "path": str(layout.objects[PROFILE_OBJECT_NAME]),
        "content_hash": storage.content_digest(profile),
        "profile": profile,
    }


def import_profile(root: Union[str, Path], profile: Any, *, actor: str) -> Result:
    """Import `profile` into `root`'s workspace as its SUT profile of record.

    Lock, then load inside the lock, then: refuse a frozen workspace, validate `profile` against
    `sut-profile.schema.json`, persist it content-addressed under `intake/`, and record it with one
    `commit.commit_workspace_change` (`operation_type: "profile-imported"`, `status:
    "intake-complete"`). Nothing is written until validation has passed -- see the module docstring.

    A re-import of the *identical* profile still commits. The write itself is a no-op (identical
    content is the same content-addressed path), but the import is a consequential assessor action
    and the roadmap requires every one of those in the audit trail; suppressing the entry would make
    "the profile was re-imported" unrecordable.

    `data` is a plain JSON tree: the workspace descriptor plus the imported profile's id, tracked
    name, workspace-relative path and content hash. Failures are reported as issues, never raised:
    `workspace-not-found`, `workspace-locked` / `workspace-lock-unreadable`, `workspace-frozen`,
    `profile-invalid`, `object-not-serializable`, and whatever the commit protocol refuses with
    (`unaudited-prior-operation`, `audit-log-unreadable`, ...).
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is nothing to import into")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)

            if layout.status == workspace.FROZEN_STATUS:
                return Result.failure(
                    Issue(
                        code="workspace-frozen",
                        message=(
                            "this workspace is frozen: its published plan is bound to the profile "
                            "it was assessed against, so importing another profile is refused"
                        ),
                        location=workspace.WORKSPACE_MANIFEST_NAME,
                    )
                )

            # The status alone does not decide it: an interrupted freeze leaves a published bundle
            # behind a status that never caught up, and importing over it would rebind the plan of
            # record to a profile the bundle was never assessed against.
            published = workspace.published_bundle_issues(root, layout)
            if published:
                return Result.failure(published)

            validation = validate_tree(
                profile, PROFILE_SCHEMA_NAME, source_label="<imported profile>"
            )
            if not validation.ok:
                return Result.failure(_profile_schema_issue(validation, PROFILE_CATEGORY))

            # Hashed before it is written, so a profile the canonical-JSON encoder cannot represent
            # is refused with the rest of the pre-write checks rather than part-way through them.
            content_hash = storage.content_digest(profile)
            path = storage.write_content_addressed_object(
                root / PROFILE_CATEGORY, PROFILE_OBJECT_NAME, profile
            )

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                operation_type=PROFILE_IMPORT_OPERATION_TYPE,
                actor=actor,
                detail={
                    "object": PROFILE_OBJECT_NAME,
                    "profile_id": profile["profile_id"],
                    "content_hash": content_hash,
                },
                updated_objects={PROFILE_OBJECT_NAME: path},
                updated_status=PROFILE_IMPORTED_STATUS,
            )
            if not result.ok:
                return result

            # Re-read, so the descriptor returned is the manifest now on disk rather than the
            # in-memory assumption that produced it.
            opened = workspace.open_workspace(root)
            if not opened.ok:
                return opened

            return Result.success(
                {
                    "workspace": opened.data,
                    "profile_id": profile["profile_id"],
                    "object": PROFILE_OBJECT_NAME,
                    "path": result.data["objects"][PROFILE_OBJECT_NAME],
                    "content_hash": content_hash,
                }
            )
    except WorkbenchError as exc:
        return exc.as_result()


def get_profile_view(root: Union[str, Path]) -> Result:
    """Return the profile `root`'s workspace tracks, as a plain JSON tree. **A pure read.**

    Takes no lock and writes nothing -- not even the transient lock file -- so it is safe to call
    against a workspace another operation is writing, and can never be the thing that changes what
    it reports.

    `data` carries the profile's id, tracked name, workspace-relative path, content hash and the
    profile itself. Every failure is an issue, never an exception: `profile-not-imported` for a
    workspace whose profile has not been imported yet (an ordinary lifecycle state), plus whatever
    :func:`load_profile` and `_load_layout` diagnose -- `content-hash-mismatch`, `profile-invalid`,
    `workspace-path-escape`, `workspace-not-found`, ...
    """
    try:
        layout = workspace._load_layout(root)
        profile = load_profile(layout)
    except WorkbenchError as exc:
        return exc.as_result()
    return Result.success(_profile_view(layout, profile))


# --------------------------------------------------------------------------
# reference material (Task 10): the raw and materialized intake modes
# --------------------------------------------------------------------------


def _encode_manifest_bytes(raw: bytes) -> dict[str, Any]:
    """Wrap the fact manifest's raw bytes as a JSON tree, hash included.

    The recorded `content_hash` is the digest *of the raw bytes*, which is the value
    `manifest_conformance` checks the RPC's `fact_manifest_ref.content_hash` against -- not the
    digest of this wrapper (that one addresses the whole `reference_material` object).
    """
    return {
        "encoding": _BYTES_ENCODING,
        "content_hash": storage.DIGEST_PREFIX + hashlib.sha256(raw).hexdigest(),
        "data": base64.b64encode(raw).decode("ascii"),
    }


def _decode_manifest_bytes(wrapper: Any) -> bytes:
    """Reverse :func:`_encode_manifest_bytes`, verifying the recorded hash.

    Raises :class:`WorkbenchError` (`reference-material-invalid`) rather than returning bytes whose
    digest does not match what the object records -- the object's own content hash proves the file
    was not edited after it was written, and this proves the wrapper is internally consistent.
    """
    if not isinstance(wrapper, Mapping) or wrapper.get("encoding") != _BYTES_ENCODING:
        raise _reference_material_invalid(
            f"source_manifest_bytes must be a {_BYTES_ENCODING}-encoded wrapper, got {wrapper!r}",
            "source_manifest_bytes",
        )
    try:
        raw = base64.b64decode(wrapper.get("data", ""), validate=True)
    except (binascii.Error, TypeError, ValueError) as exc:
        raise _reference_material_invalid(
            f"source_manifest_bytes.data is not valid base64: {exc}",
            "source_manifest_bytes.data",
        ) from exc

    actual = storage.DIGEST_PREFIX + hashlib.sha256(raw).hexdigest()
    if wrapper.get("content_hash") != actual:
        raise _reference_material_invalid(
            f"source_manifest_bytes.content_hash is {wrapper.get('content_hash')!r} but the "
            f"decoded bytes hash to {actual!r}",
            "source_manifest_bytes.content_hash",
        )
    return raw


def _reference_material_invalid(message: str, location: str) -> WorkbenchError:
    return WorkbenchError(
        code="reference-material-invalid",
        message=message,
        location=f"{REFERENCE_OBJECT_NAME}.{location}",
    )


def _mode_issue(message: str) -> Issue:
    return Issue(
        code="reference-mode-invalid",
        message=message,
        location=REFERENCE_CATEGORY,
    )


def _schema_issue(validation: Any, code: str, location: str) -> Issue:
    return Issue(
        code=code,
        message=(
            f"{location} is not valid against {validation.schema_name}.schema.json: "
            + validation.format_report()
        ),
        location=location,
    )


def _mode_argument_issues(
    source_manifest_bytes: Any,
    source_docs: Any,
    materialized_manifest: Any,
    materialized_payload: Any,
) -> list[Issue]:
    """Decide -- explicitly, never by preference -- which single intake mode was asked for.

    "Both supplied" is refused rather than resolved in favour of one, because the two modes carry
    genuinely different reference material and silently ignoring one half would build a plan from
    inputs the assessor did not think they had given.
    """
    issues: list[Issue] = []

    raw_supplied = source_docs is not None
    materialized_supplied = materialized_manifest is not None or materialized_payload is not None

    if raw_supplied and materialized_supplied:
        issues.append(
            _mode_issue(
                "supply exactly one intake mode: source_docs (raw) or "
                "materialized_manifest + materialized_payload (materialized), not both"
            )
        )
    elif not raw_supplied and not materialized_supplied:
        issues.append(
            _mode_issue(
                "supply exactly one intake mode: source_docs (raw) or "
                "materialized_manifest + materialized_payload (materialized); neither was given"
            )
        )
    elif materialized_supplied and (materialized_manifest is None or materialized_payload is None):
        missing = (
            "materialized_payload" if materialized_payload is None else "materialized_manifest"
        )
        issues.append(
            _mode_issue(
                f"materialized intake needs both materialized_manifest and materialized_payload; "
                f"{missing} is missing"
            )
        )

    if not isinstance(source_manifest_bytes, bytes):
        issues.append(
            Issue(
                code="source-manifest-bytes-invalid",
                message=(
                    "source_manifest_bytes must be the fact manifest's raw bytes, got "
                    f"{type(source_manifest_bytes).__name__}"
                ),
                location="source_manifest_bytes",
            )
        )

    if raw_supplied and not isinstance(source_docs, Mapping):
        issues.append(
            Issue(
                code="source-docs-invalid",
                message=(
                    "source_docs must be a mapping of source path to already-loaded document, got "
                    f"{type(source_docs).__name__}"
                ),
                location="source_docs",
            )
        )
    elif raw_supplied and not all(isinstance(key, str) for key in source_docs):
        issues.append(
            Issue(
                code="source-docs-invalid",
                message="every source_docs key must be a source path string",
                location="source_docs",
            )
        )

    return issues


def _reference_binding_issues(
    fact_manifest: Any, rpc: Any, source_manifest_bytes: bytes
) -> list[Issue]:
    """Schema-validate the RPC/fact-manifest pair and check their deep conformance.

    Run in **both** modes. The conformance check is what proves the two documents describe the same
    reference at the same version and that the RPC's declared `fact_manifest_ref.content_hash` is
    not stale -- a binding that says nothing about how the facts were materialized, so it is
    required no matter which mode supplied them.
    """
    issues: list[Issue] = []
    for document, schema_name, code, location in (
        (fact_manifest, FACT_MANIFEST_SCHEMA_NAME, "fact-manifest-invalid", "fact_manifest"),
        (rpc, RPC_SCHEMA_NAME, "reference-project-contract-invalid", "rpc"),
    ):
        validation = validate_tree(document, schema_name, source_label=f"<{location}>")
        if not validation.ok:
            issues.append(_schema_issue(validation, code, location))
    if issues:
        return issues

    conformance = manifest_conformance.check(rpc, fact_manifest, source_manifest_bytes)
    return [
        Issue(
            code="manifest-conformance-failed",
            message=f"rpc and fact_manifest are not conformant: {entry.message}",
            location=entry.location,
        )
        for entry in conformance
    ]


def _materialized_pair_issues(materialized_manifest: Any, materialized_payload: Any) -> list[Issue]:
    """Schema-validate an already-built reference-input package before it is persisted."""
    issues: list[Issue] = []
    for document, schema_name, code, location in (
        (
            materialized_manifest,
            MATERIALIZED_MANIFEST_SCHEMA_NAME,
            "materialized-manifest-invalid",
            "materialized_manifest",
        ),
        (
            materialized_payload,
            MATERIALIZED_PAYLOAD_SCHEMA_NAME,
            "materialized-payload-invalid",
            "materialized_payload",
        ),
    ):
        validation = validate_tree(document, schema_name, source_label=f"<{location}>")
        if not validation.ok:
            issues.append(_schema_issue(validation, code, location))
    return issues


def import_reference_material(
    root: Union[str, Path],
    *,
    fact_manifest: Any,
    rpc: Any,
    source_manifest_bytes: Any,
    source_docs: Optional[Mapping[str, Any]] = None,
    materialized_manifest: Optional[Mapping[str, Any]] = None,
    materialized_payload: Optional[Mapping[str, Any]] = None,
    actor: str,
) -> Result:
    """Import the reference material a plan will be built against, in one of two modes.

    Supply **exactly one** of `source_docs` (raw mode) or `materialized_manifest` +
    `materialized_payload` (materialized mode); both, or neither, is a `reference-mode-invalid`
    issue. Whichever mode is used, `fact_manifest` and `rpc` are schema-validated and checked for
    deep conformance against `source_manifest_bytes` before a single byte is written.

    **Raw mode performs no cross-validation of `source_docs` against `fact_manifest`.** That is
    deliberate and load-bearing, not an omission: `source_docs` is the reference's fixed,
    profile-independent input-document set, so no per-profile sufficiency check exists at intake
    time. An insufficient set is caught by `build_plan`, where the selection that decides which
    documents are actually needed is computed (module docstring).

    Lock, then load inside the lock, then: refuse a frozen workspace (`workspace-frozen`), refuse a
    workspace with no profile yet (`profile-not-imported` -- reference material is imported *for* a
    profile), validate, persist one content-addressed `reference_material` object under
    `reference/`, and record it with exactly one `commit.commit_workspace_change`
    (`operation_type: "reference-imported"`, `status: "reference-complete"`).

    `data` is a plain JSON tree: the workspace descriptor plus the mode, reference id, tracked
    name, workspace-relative path and content hash of what was imported.
    """
    root = Path(root)

    missing = workspace.missing_workspace_issue(root, purpose="so there is nothing to import into")
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = workspace._load_layout(root)

            if layout.status == workspace.FROZEN_STATUS:
                return Result.failure(
                    Issue(
                        code="workspace-frozen",
                        message=(
                            "this workspace is frozen: its published plan is bound to the "
                            "reference material it was built from, so importing other reference "
                            "material is refused"
                        ),
                        location=workspace.WORKSPACE_MANIFEST_NAME,
                    )
                )

            # See `import_profile`: a published-but-uncommitted freeze is refused on the bundle's
            # existence, not on a status that an interrupted freeze never got to update.
            published = workspace.published_bundle_issues(root, layout)
            if published:
                return Result.failure(published)

            if PROFILE_OBJECT_NAME not in layout.objects:
                return Result.failure(
                    Issue(
                        code="profile-not-imported",
                        message=(
                            "this workspace tracks no SUT profile yet; import one with "
                            "`xavet intake import-profile` before importing reference material "
                            "for it"
                        ),
                        location=f"objects.{PROFILE_OBJECT_NAME}",
                    )
                )

            issues = _mode_argument_issues(
                source_manifest_bytes, source_docs, materialized_manifest, materialized_payload
            )
            if issues:
                return Result.failure(issues)

            issues = _reference_binding_issues(fact_manifest, rpc, source_manifest_bytes)
            if issues:
                return Result.failure(issues)

            mode = RAW_MODE if source_docs is not None else MATERIALIZED_MODE
            material: dict[str, Any] = {
                "mode": mode,
                "fact_manifest": fact_manifest,
                "rpc": rpc,
                "source_manifest_bytes": _encode_manifest_bytes(source_manifest_bytes),
            }
            if mode == RAW_MODE:
                # Raw mode is the one with `source_docs`.
                material["source_docs"] = dict(cast(Mapping[str, Any], source_docs))
            else:
                issues = _materialized_pair_issues(materialized_manifest, materialized_payload)
                if issues:
                    return Result.failure(issues)
                material["materialized_manifest"] = materialized_manifest
                material["materialized_payload"] = materialized_payload

            # Hashed before it is written, so material the canonical-JSON encoder cannot represent
            # is refused with the rest of the pre-write checks rather than part-way through them.
            content_hash = storage.content_digest(material)
            path = storage.write_content_addressed_object(
                root / REFERENCE_CATEGORY, REFERENCE_OBJECT_NAME, material
            )

            result = commit.commit_workspace_change(
                root,
                layout=layout,
                operation_type=REFERENCE_IMPORT_OPERATION_TYPE,
                actor=actor,
                detail={
                    "object": REFERENCE_OBJECT_NAME,
                    "mode": mode,
                    "reference_id": fact_manifest["reference_id"],
                    "content_hash": content_hash,
                },
                updated_objects={REFERENCE_OBJECT_NAME: path},
                updated_status=REFERENCE_IMPORTED_STATUS,
            )
            if not result.ok:
                return result

            opened = workspace.open_workspace(root)
            if not opened.ok:
                return opened

            return Result.success(
                {
                    "workspace": opened.data,
                    "mode": mode,
                    "reference_id": fact_manifest["reference_id"],
                    "object": REFERENCE_OBJECT_NAME,
                    "path": result.data["objects"][REFERENCE_OBJECT_NAME],
                    "content_hash": content_hash,
                }
            )
    except WorkbenchError as exc:
        return exc.as_result()


def load_reference_material(layout: workspace.WorkspaceLayout) -> dict[str, Any]:
    """Read the reference material `layout` tracks, verified and decoded. **The shared reader.**

    The counterpart to :func:`load_profile`, and the single place a later service (`plan_service`)
    resolves reference material through, so the guarantees it arrives with are stated once:

    - the object exists (`reference-not-imported`), stays inside the workspace
      (`workspace-path-escape`) and still hashes to what its own filename claims
      (`content-hash-mismatch`),
    - it declares one of the two known modes and carries exactly that mode's pieces
      (`reference-material-invalid`),
    - `source_manifest_bytes` decodes to bytes matching its own recorded hash, and
    - `fact_manifest`/`rpc` (and, in materialized mode, the package pair) are still schema-valid --
      the same non-redundant check :func:`load_profile` documents: the content hash proves the file
      was not edited after it was written, this proves the object the manifest now points at is
      still what it claims to be (workspace content is untrusted).

    Returns a dict with `mode`, `fact_manifest`, `rpc`, `source_manifest_bytes` (**decoded bytes**,
    ready for `manifest_conformance`/`plan_assessment`) and, per mode, either `source_docs` or
    `materialized_manifest`/`materialized_payload`. Raises :class:`WorkbenchError`, like
    :func:`load_profile` -- it sits below the service boundary.
    """
    if REFERENCE_OBJECT_NAME not in layout.objects:
        raise WorkbenchError(
            code="reference-not-imported",
            message=(
                "this workspace tracks no reference material yet; import some with "
                "`xavet intake import-reference` before building a plan"
            ),
            location=f"objects.{REFERENCE_OBJECT_NAME}",
        )

    path = layout.path_for(REFERENCE_OBJECT_NAME)
    material = storage.read_content_addressed_object(path)

    if not isinstance(material, Mapping):
        raise _reference_material_invalid(
            f"tracked reference material must be a mapping, got {type(material).__name__}",
            "<root>",
        )

    mode = material.get("mode")
    if mode not in REFERENCE_MODES:
        raise _reference_material_invalid(
            f"mode must be one of {list(REFERENCE_MODES)}, got {mode!r}", "mode"
        )

    expected_keys = {"mode", "fact_manifest", "rpc", "source_manifest_bytes"}
    expected_keys |= (
        {"source_docs"} if mode == RAW_MODE else {"materialized_manifest", "materialized_payload"}
    )
    if set(material) != expected_keys:
        raise _reference_material_invalid(
            f"{mode} reference material must carry exactly {sorted(expected_keys)}, "
            f"got {sorted(material)}",
            "<root>",
        )

    loaded: dict[str, Any] = {
        "mode": mode,
        "fact_manifest": material["fact_manifest"],
        "rpc": material["rpc"],
        "source_manifest_bytes": _decode_manifest_bytes(material["source_manifest_bytes"]),
    }

    checks = [
        (
            material["fact_manifest"],
            FACT_MANIFEST_SCHEMA_NAME,
            "fact-manifest-invalid",
            "fact_manifest",
        ),
        (material["rpc"], RPC_SCHEMA_NAME, "reference-project-contract-invalid", "rpc"),
    ]
    if mode == RAW_MODE:
        if not isinstance(material["source_docs"], Mapping):
            raise _reference_material_invalid(
                "source_docs must be a mapping of source path to document, got "
                f"{type(material['source_docs']).__name__}",
                "source_docs",
            )
        loaded["source_docs"] = dict(material["source_docs"])
    else:
        checks += [
            (
                material["materialized_manifest"],
                MATERIALIZED_MANIFEST_SCHEMA_NAME,
                "materialized-manifest-invalid",
                "materialized_manifest",
            ),
            (
                material["materialized_payload"],
                MATERIALIZED_PAYLOAD_SCHEMA_NAME,
                "materialized-payload-invalid",
                "materialized_payload",
            ),
        ]
        loaded["materialized_manifest"] = material["materialized_manifest"]
        loaded["materialized_payload"] = material["materialized_payload"]

    for document, schema_name, code, location in checks:
        validation = validate_tree(document, schema_name, source_label=f"{path}#{location}")
        if not validation.ok:
            raise WorkbenchError(
                _schema_issue(validation, code, f"{REFERENCE_OBJECT_NAME}.{location}")
            )

    return loaded
