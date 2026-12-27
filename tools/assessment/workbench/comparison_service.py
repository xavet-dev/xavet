"""The architecture oracle inside a session (M3C).

`tools/assessment/compare` decides whether one exported document holds what the reference contract
selected, and knows nothing about sessions. This module runs it, unchanged, for one trial, and files
what it did: the candidate's bytes, the validation record and the result as three evidence intakes,
and one comparison record naming them, in **one** commit.

**The candidate, its validation record and the identity map may come from the assessed party.** Three
consequences:

* *What was compared is what is filed.* The comparator takes paths and states the digest of the bytes
  it consumed. This module files bytes it read itself and refuses unless they hash to that statement,
  so no edit between the two reads can put one document in evidence and another one's findings beside
  it. The contract it checked and the policy it derived are held to the same equality.
* *The policy is derived from the bound test case and never supplied*, and the contract must be the
  one the plan was frozen against.
* *A refusal writes nothing*, and a failure between the first object and the commit removes what it
  wrote.

**Nothing recorded here is a mapping or a verdict.** Which criteria a finding bears on is derived on
every read by :mod:`tools.assessment.finding_mapping`.

Imports run downward: `checkpoint_service`, `checkpoint_view_service` and the session's view and
close read comparisons through `session_comparisons`, and none of them is imported here.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional, Union

from tools.assessment import _filesystem, catalog_loader
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.arxml import loading
from tools.assessment.compare import comparison, reading
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    commit,
    evidence_service,
    lock,
    participant_register,
    session_comparisons,
    session_manifest,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError, validate_tree

#: Running the comparison is an operator act exactly as a trial's actions are.
COMPARISON_PERFORMER_ROLE = trial_service.TRIAL_PERFORMER_ROLE

_REFERENCE_INPUT_MANIFEST_ARTIFACT = "reference_input_manifest"
_CONTRACT_SCHEMA_NAME = "reference-project-contract"
_STAGING_PREFIX = ".comparison-staging-"
_POLICY_FILE_NAME = "policy.json"

#: The identity map's two reading refusals. The record's is a provenance refusal instead, because
#: the comparator has one reason for a record it cannot read and one it cannot use.
_MAP_READING_REASONS = frozenset({comparison.REASON_MAP_UNREADABLE, comparison.REASON_MAP_NOT_YAML})


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`. Delegates so a session issue has one spelling."""
    return assessment_session._issue(code, message, location)


def _refusal(code: str, message: str, location: str) -> WorkbenchError:
    return WorkbenchError(code=code, message=message, location=location)


@dataclass(frozen=True)
class _Request:
    """What :func:`run_comparison` was asked for, its paths as `Path` and nothing checked yet."""

    trial_ref: str
    candidate: Path
    validation_record: Path
    identity_map: Path
    contract: Path
    performed_by: str
    actor: str
    recorded_by: Optional[str]
    supersedes: Optional[str]


# --------------------------------------------------------------------------
# What a comparison is made against
# --------------------------------------------------------------------------


def _compared_test_case(layout: session_manifest.SessionLayout, trial_ref: str) -> dict:
    """The bound test case that the trial `trial_ref` names runs.

    Whether the oracle can decide that test case is asked by the caller.
    """
    if not session_manifest._tracks_trial(layout, trial_ref):
        raise _refusal(
            "comparison-trial-unknown",
            f"this session tracks no trial with the id {trial_ref!r}. A comparison is of what one "
            "trial exported, and `session trial-start` mints the id it is named by",
            "trial_ref",
        )
    trial = trial_records.load_trial(layout, trial_ref)
    return trial_service._test_case_by_ref(layout, trial["test_case_ref"])


def _bound_reference(layout: session_manifest.SessionLayout) -> tuple[Any, Any, str]:
    """The bound bundle's `(reference_id, version, fact-manifest digest)`."""
    manifest = bound_plan.read_bound_artifact(layout, _REFERENCE_INPUT_MANIFEST_ARTIFACT)
    document = manifest if isinstance(manifest, Mapping) else {}
    rpc_ref, source_ref = document.get("rpc_ref"), document.get("source_manifest_ref")
    bound: tuple[Any, Any, Any] = (
        rpc_ref.get("reference_id") if isinstance(rpc_ref, Mapping) else None,
        rpc_ref.get("version") if isinstance(rpc_ref, Mapping) else None,
        source_ref.get("content_hash") if isinstance(source_ref, Mapping) else None,
    )
    if not all(isinstance(value, str) and value for value in bound):
        raise bound_plan._binding_issue(
            "plan-binding-unreachable",
            f"the bound {_REFERENCE_INPUT_MANIFEST_ARTIFACT} does not state the reference project "
            "and the fact manifest it was built from, so no contract can be shown to be the one "
            "this plan was frozen against",
            _REFERENCE_INPUT_MANIFEST_ARTIFACT,
        )
    return bound


def _resolved_contract(path: Path) -> Path:
    """`path` resolved; the comparator's own refusal when it cannot be."""
    try:
        return _filesystem.resolve(path)
    except (OSError, ValueError):
        raise comparison.ComparisonError(
            comparison.REASON_CONTRACT_UNREADABLE, "the contract's path could not be resolved"
        ) from None


def _check_contract(layout: session_manifest.SessionLayout, contract: Path) -> tuple[dict, str]:
    """`contract` bound to the frozen bundle: the record's `contract_ref`, and the digest of the
    contract bytes that were checked.

    Three facts must agree: the reference's id and version, the fact-manifest digest the contract
    states, and the digest of the manifest file it names. The last is taken over raw bytes, as
    `source_manifest_ref.content_hash` is.
    """
    reference_id, version, manifest_hash = _bound_reference(layout)
    data, document = reading.read_yaml_document(
        contract,
        error=comparison.ComparisonError,
        unreadable=comparison.REASON_CONTRACT_UNREADABLE,
        not_yaml=comparison.REASON_CONTRACT_NOT_YAML,
        label="reference project contract",
    )
    validation = validate_tree(
        document, _CONTRACT_SCHEMA_NAME, source_label="<reference project contract>"
    )
    if not validation.ok:
        raise comparison.ComparisonError(
            comparison.REASON_CONTRACT_INVALID,
            f"the document is not a valid {_CONTRACT_SCHEMA_NAME}: " + validation.format_report(),
        )

    def _drift(what: str, stated: Any, bound: Any, location: str) -> WorkbenchError:
        return _refusal(
            "comparison-contract-drift",
            f"{what} is {stated!r}, and the plan of record was frozen against {bound!r}: a "
            "comparison against another reference says nothing about this plan's test case",
            location,
        )

    if document["reference_id"] != reference_id:
        raise _drift(
            "the contract's reference_id", document["reference_id"], reference_id, "reference_id"
        )
    if document["version"] != version:
        raise _drift("the contract's version", document["version"], version, "version")
    manifest_ref = document["fact_manifest_ref"]
    if manifest_ref["content_hash"] != manifest_hash:
        raise _drift(
            "the contract's fact_manifest_ref.content_hash",
            manifest_ref["content_hash"],
            manifest_hash,
            "fact_manifest_ref.content_hash",
        )
    try:
        manifest_bytes = loading.read_bounded_bytes(contract.parent.parent / manifest_ref["path"])
    except loading.LoadError as exc:
        raise comparison.ComparisonError(
            comparison.REASON_MANIFEST_UNREADABLE,
            f"the fact manifest the contract names could not be read: {exc.reason} -- {exc.detail}",
        ) from None
    actual = storage.bytes_digest(manifest_bytes)
    if actual != manifest_hash:
        raise _drift(
            "the digest of the fact manifest the contract names",
            actual,
            manifest_hash,
            "fact_manifest_ref.path",
        )
    return (
        {
            "reference_id": reference_id,
            "version": version,
            "fact_manifest_content_hash": manifest_hash,
        },
        storage.bytes_digest(data),
    )


def _check_people(layout: session_manifest.SessionLayout, request: _Request) -> None:
    """Hold `performed_by` to the operator role, and `recorded_by`, when given, to the register."""
    register = participant_register.load_participant_register(layout)
    participant_register.resolve_attribution(
        register, performed_by=request.performed_by, required_role=COMPARISON_PERFORMER_ROLE
    )
    if request.recorded_by is not None:
        participant_register.resolve_attribution(register, performed_by=request.recorded_by)


def _superseded_record(
    layout: session_manifest.SessionLayout, trial_ref: str, supersedes: Optional[str]
) -> Optional[dict]:
    """The trial's current comparison, which a second one must name, or `None` for a first.

    Only the **current** record may be superseded: naming an earlier one would leave the trial with
    two answers, and naming another trial's would retire an answer this comparison does not replace.
    """
    current = session_comparisons.current_comparisons(layout).get(trial_ref)
    current_id = None if current is None else current["comparison_id"]
    if supersedes == current_id:
        return current
    if supersedes is None:
        raise _refusal(
            "comparison-already-recorded",
            f"the trial {trial_ref!r} already has the comparison {current_id!r}. A second one is a "
            "correction of it and has to say so: name it in `supersedes`",
            "supersedes",
        )
    of_this_trial = {
        record["comparison_id"]
        for record in session_comparisons.load_comparison_records(layout)
        if record["trial_ref"] == trial_ref
    }
    if supersedes in of_this_trial:
        raise _refusal(
            "comparison-already-recorded",
            f"{supersedes!r} was already superseded; the trial's current comparison is "
            f"{current_id!r}, and only that one can be",
            "supersedes",
        )
    raise _refusal(
        "comparison-unknown",
        f"this session records no comparison {supersedes!r} for the trial {trial_ref!r}, so there "
        "is nothing here for this one to supersede",
        "supersedes",
    )


def _superseded_refs(
    layout: session_manifest.SessionLayout, request: _Request
) -> Mapping[str, str]:
    """The intakes of the comparison this one replaces, by input name; empty for a first one."""
    earlier = _superseded_record(layout, request.trial_ref, request.supersedes)
    earlier_refs = {} if earlier is None else earlier["evidence_refs"]
    for intake_id in earlier_refs.values():
        evidence_service._check_supersedes(layout, intake_id)
    return earlier_refs


# --------------------------------------------------------------------------
# Running the comparator
# --------------------------------------------------------------------------


def _canonical_bytes(content: Any) -> bytes:
    """`content` in canonical JSON, refusing (`object-not-serializable`) what JSON or UTF-8 cannot
    carry: the content came out of files somebody else wrote."""
    storage.content_digest(content)
    return canonical_json_bytes(content)


def _policy_bytes(test_case: Mapping[str, Any]) -> bytes:
    """The policy the bound test case implies, as the exact bytes the comparator is handed.

    No `allow_list` key, so under `allow-listed` nothing is suppressed. The test case's own value is
    required: the comparator reads an absent one as `forbid`, which would be a policy nobody stated.
    """
    case_id, stated = test_case.get("id"), test_case.get("unexpected_entity_policy")
    if not isinstance(stated, str) or not stated:
        raise bound_plan._binding_unusable(
            f"the bound assessment_plan's test case {case_id!r} carries an "
            f"unexpected_entity_policy of {stated!r}, so there is no policy to compare under"
        )
    return _canonical_bytes(
        {
            "schema_version": comparison.POLICY_SCHEMA_VERSION,
            "capability_id": comparison.CAPABILITY_ID,
            "test_case_id": case_id,
            "test_cases": {case_id: {"unexpected_entity_policy": stated}},
        }
    )


def _read_input(path: Path, *, label: str, max_bytes: int) -> bytes:
    """One document this session will file, read whole and bounded."""
    try:
        return loading.read_bounded_bytes(path, max_bytes=max_bytes)
    except loading.LoadError as exc:
        raise _refusal(
            "comparison-input-unreadable",
            f"the {label} {path.name!r} could not be read: {exc.reason} -- {exc.detail}",
            exc.reason,
        ) from None


def _read_inputs(request: _Request) -> dict[str, bytes]:
    """The two documents of the request that are filed, by input name, the candidate read first."""
    return {
        "candidate": _read_input(
            request.candidate, label="candidate document", max_bytes=loading.MAX_DOCUMENT_BYTES
        ),
        "validation_record": _read_input(
            request.validation_record,
            label="schema-validation record",
            max_bytes=loading.MAX_YAML_INPUT_BYTES,
        ),
    }


@contextlib.contextmanager
def _staged_policy(root: Path, payload: bytes) -> Iterator[Path]:
    """`payload` as a file inside the session root, for as long as the comparator runs.

    The comparator takes a path. Dot-prefixed and tracked by nothing; gone on every way out,
    an exception nobody anticipated included.
    """
    staging: Optional[Path] = None
    try:
        try:
            staging = Path(tempfile.mkdtemp(dir=str(root), prefix=_STAGING_PREFIX))
            path = staging / _POLICY_FILE_NAME
            path.write_bytes(payload)
        except OSError as exc:
            raise _refusal(
                storage.OBJECT_UNWRITABLE_CODE,
                f"cannot stage the derived comparison policy: {exc}",
                _POLICY_FILE_NAME,
            ) from exc
        yield path
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def _comparator_refusal(exc: comparison.ComparisonError) -> WorkbenchError:
    """The session's code for one comparator refusal, its reason carried as the location."""
    if exc.reason in comparison.PROVENANCE_REASONS:
        code = "comparison-unverified-candidate"
    elif exc.reason in _MAP_READING_REASONS:
        code = "comparison-input-unreadable"
    else:
        code = "comparison-refused"
    return _refusal(code, f"not compared: {exc.reason} -- {exc.detail}", exc.reason)


def _compare(
    root: Path, request: _Request, *, contract: Path, policy_bytes: bytes, recorded_at: str
) -> comparison.ComparisonRun:
    """Run the comparator over the request's documents, `policy_bytes` staged for it as a file.

    `contract` is the resolved path, never `request.contract`. A `ComparisonError` passes through:
    :func:`run_comparison` gives it the session's code.
    """
    with _staged_policy(root, policy_bytes) as policy_path:
        try:
            return comparison.compare_documents(
                candidate=request.candidate,
                contract=contract,
                identity_map=request.identity_map,
                validation_record=request.validation_record,
                policy=policy_path,
                detected_at=recorded_at,
            )
        except loading.LoadError as exc:
            raise _refusal(
                "comparison-input-unreadable",
                f"the candidate document {request.candidate.name!r} could not be read: "
                f"{exc.reason} -- {exc.detail}",
                exc.reason,
            ) from None
        except UnicodeEncodeError as exc:
            # The comparator digests each finding, and a finding quotes the document's own name.
            raise _refusal(
                "comparison-refused",
                f"the comparison produced text that UTF-8 cannot carry: {exc.reason}",
                "object-not-serializable",
            ) from None


def _check_consumed(result: Mapping[str, Any], held: Mapping[str, str]) -> None:
    """Refuse unless the comparator consumed exactly the bytes this module holds.

    `held` is `{input name: digest}`. The comparator digests what it read, not what a path named, so
    the equality closes the window between its read and this module's.
    """
    changed = sorted(
        name
        for name, digest in held.items()
        if storage.DIGEST_PREFIX + result["inputs"][name] != digest
    )
    if changed:
        raise _refusal(
            "comparison-unverified-candidate",
            f"these inputs changed while the comparison ran: {changed!r}. The bytes that were "
            "compared are not the bytes that would be filed, so neither is recorded",
            comparison.REASON_CANDIDATE_DIGEST_MISMATCH,
        )


# --------------------------------------------------------------------------
# The verb
# --------------------------------------------------------------------------


def run_comparison(
    root: Union[str, Path],
    *,
    trial_ref: str,
    candidate: Union[str, Path],
    validation_record: Union[str, Path],
    identity_map: Union[str, Path],
    contract: Union[str, Path],
    performed_by: str,
    actor: str,
    recorded_by: Optional[str] = None,
    supersedes: Optional[str] = None,
) -> Result:
    """Compare one trial's exported document against the reference, and record it.

    One commit (`comparison-recorded`) files four records: the candidate, its validation record and
    the result as evidence intakes bound to the trial and to the candidate's digest, and the
    comparison record naming them and embedding the result whole. The result intake is the one a
    checkpoint cites.

    A trial may be compared while it is in progress or after it closed. A second comparison must name
    the current one in `supersedes`, and its three intakes supersede that one's: left standing, the
    earlier export's results would conflict with this one's on every `artifact-correctness` claim.

    `performed_by` is held to the `operator` role; `recorded_by`, when somebody else recorded it, to
    none; `actor` ran the command.

    Refuses, **writing nothing**: `session-not-found`, `session-not-open`, `session-closed`,
    `plan-binding-*`, `comparison-trial-unknown`, `comparison-not-planned`,
    `comparison-not-supported`, `comparison-contract-drift`, `participant-unknown`, `role-not-held`,
    `comparison-already-recorded`, `comparison-unknown`, `comparison-record-invalid`,
    `comparison-input-unreadable`, `comparison-unverified-candidate`, `comparison-refused`, and
    whatever the commit protocol refuses with.
    """
    root = Path(root)
    missing = session_manifest._missing_session_issue(root)
    if missing is not None:
        return Result.failure(missing)

    try:
        with lock.acquire_workspace_lock(root):
            layout = session_manifest._load_layout(root)
            not_open = session_manifest._session_not_open_issue(layout, "comparing an export")
            if not_open is not None:
                return Result.failure(not_open)
            return _run_locked(
                root,
                layout,
                _Request(
                    trial_ref=trial_ref,
                    candidate=Path(candidate),
                    validation_record=Path(validation_record),
                    identity_map=Path(identity_map),
                    contract=Path(contract),
                    performed_by=performed_by,
                    actor=actor,
                    recorded_by=recorded_by,
                    supersedes=supersedes,
                ),
            )
    except comparison.ComparisonError as exc:
        return _comparator_refusal(exc).as_result()
    except WorkbenchError as exc:
        return exc.as_result()


def _run_locked(root: Path, layout: session_manifest.SessionLayout, request: _Request) -> Result:
    """The steps of :func:`run_comparison` inside the lock, over an open session.

    Their order decides which refusal an operator sees. Nothing is written before
    :func:`_file_comparison` but the staged policy, which is gone when the comparator is done.
    """
    binding = bound_plan.verify_plan_binding(layout)
    if not binding["verified"]:
        return Result.failure(bound_plan._unverified_issues(binding))

    test_case = _compared_test_case(layout, request.trial_ref)
    incomparable = session_comparisons._comparison_refusal(test_case)
    if incomparable is not None:
        return Result.failure(incomparable)

    # Resolved once, as the comparator does, so both take the manifest from one reference tree.
    contract = _resolved_contract(request.contract)
    contract_ref, contract_digest = _check_contract(layout, contract)
    _check_people(layout, request)
    earlier_refs = _superseded_refs(layout, request)
    baseline_declaration = evidence_service._configuration_baseline_declaration(layout)

    # Asked again by the commit, and here first because by then seven objects are on disk.
    unaudited = commit._precondition_issues(root, layout)
    if unaudited:
        return Result.failure(unaudited)

    inputs = _read_inputs(request)
    policy_bytes = _policy_bytes(test_case)
    held = {
        "candidate": storage.bytes_digest(inputs["candidate"]),
        "validation_record": storage.bytes_digest(inputs["validation_record"]),
        "contract": contract_digest,
        "policy": storage.bytes_digest(policy_bytes),
    }
    recorded_at = commit._now_utc_iso()
    run = _compare(
        root, request, contract=contract, policy_bytes=policy_bytes, recorded_at=recorded_at
    )
    _check_consumed(run.result, held)
    result_bytes = _canonical_bytes(dict(run.result))

    comparison_id = assessment_session.COMPARISON_ID_PREFIX + uuid.uuid4().hex
    intakes = _prepared_intakes(
        layout,
        request,
        comparison_id=comparison_id,
        payloads={**inputs, "result": result_bytes},
        candidate_digest=held["candidate"],
        recorded_at=recorded_at,
        baseline_declaration=baseline_declaration,
        earlier_refs=earlier_refs,
    )
    record = _comparison_record(
        layout,
        request,
        comparison_id=comparison_id,
        test_case=test_case,
        contract_ref=contract_ref,
        policy_bytes=policy_bytes,
        intakes=intakes,
        # Parsed back from the bytes that are filed, so the embedded copy cannot say anything else.
        result=json.loads(result_bytes),
        recorded_at=recorded_at,
    )
    content_hash = storage.content_digest(record)
    operation = _comparison_operation(request, record, intakes, earlier_refs, content_hash)
    invalid = _schema_refusal(intakes, record)
    if invalid is not None:
        return Result.failure(invalid)

    # Before the first write: reading the mapping catalog can fail.
    mapped = session_comparisons._mapped_comparison(
        record, test_case=test_case, mapping=catalog_loader.load_finding_mapping()
    )
    filed = _file_comparison(root, layout, intakes=intakes, record=record, operation=operation)
    if not filed.ok:
        return filed
    return Result.success(
        _comparison_data(root, record, filed.data["objects"], content_hash, run.summary, mapped)
    )


# --------------------------------------------------------------------------
# What a comparison files
# --------------------------------------------------------------------------


def _prepared_intakes(
    layout: session_manifest.SessionLayout,
    request: _Request,
    *,
    comparison_id: str,
    payloads: Mapping[str, bytes],
    candidate_digest: str,
    recorded_at: str,
    baseline_declaration: str,
    earlier_refs: Mapping[str, str],
) -> dict[str, evidence_service._PreparedIntake]:
    """The three intakes by input name, in the order they are written, and nothing written yet.

    Each supersedes the one of its name in `earlier_refs`.
    """

    def _intake(name: str, **facts: str) -> evidence_service._PreparedIntake:
        return evidence_service._prepare_intake(
            layout,
            payload=payloads[name],
            collected_by=request.performed_by,
            recorded_by=request.actor,
            recorded_at=recorded_at,
            baseline_declaration=baseline_declaration,
            trial_ref=request.trial_ref,
            artifact_digest=candidate_digest,
            supersedes=earlier_refs.get(name),
            **facts,
        )

    return {
        "candidate": _intake(
            "candidate",
            kind="exported-artifact",
            source="sut",
            locator=str(request.candidate),
        ),
        "validation_record": _intake(
            "validation_record",
            kind="report",
            source=assessment_session.SUPPLIED_EVIDENCE_SOURCE,
            locator=str(request.validation_record),
        ),
        # No path: the result was never a file. Its locator names the run that produced it.
        "result": _intake(
            "result",
            kind="report",
            source="independent-tool",
            locator=comparison_id,
        ),
    }


def _comparison_record(
    layout: session_manifest.SessionLayout,
    request: _Request,
    *,
    comparison_id: str,
    test_case: Mapping[str, Any],
    contract_ref: Mapping[str, Any],
    policy_bytes: bytes,
    intakes: Mapping[str, evidence_service._PreparedIntake],
    result: Mapping[str, Any],
    recorded_at: str,
) -> dict[str, Any]:
    """The comparison record, naming `intakes` and embedding `result` whole."""
    record = {
        "comparison_id": comparison_id,
        "session_id": layout.session_id,
        "trial_ref": request.trial_ref,
        "test_case_ref": test_case["id"],
        "capability_id": comparison.CAPABILITY_ID,
        "contract_ref": contract_ref,
        "policy": {
            "unexpected_entity_policy": test_case["unexpected_entity_policy"],
            "derived_from": "bound-test-case",
            "document": policy_bytes.decode("utf-8"),
            "content_hash": storage.bytes_digest(policy_bytes),
        },
        "evidence_refs": {name: intake.intake_id for name, intake in intakes.items()},
        "result": result,
        "performed_by": request.performed_by,
        "recorded_at": recorded_at,
    }
    if request.recorded_by is not None:
        record["recorded_by"] = request.recorded_by
    if request.supersedes is not None:
        record["supersedes"] = request.supersedes
    return record


def _comparison_operation(
    request: _Request,
    record: Mapping[str, Any],
    intakes: Mapping[str, evidence_service._PreparedIntake],
    earlier_refs: Mapping[str, str],
    content_hash: str,
) -> dict:
    """The audit record of the one commit. Refuses an `actor` the audit log cannot carry."""
    return commit.prepare_operation(
        operation_type=assessment_session.COMPARISON_RECORDED_OPERATION_TYPE,
        actor=request.actor,
        detail={
            "comparison_id": record["comparison_id"],
            "trial_ref": request.trial_ref,
            "test_case_ref": record["test_case_ref"],
            "performed_by": request.performed_by,
            "recorded_by": request.recorded_by,
            "supersedes": request.supersedes,
            # Everything `evidence-added` records per item that differs between the three.
            "evidence": {
                name: {
                    "intake_id": intake.intake_id,
                    "hash": intake.document["reference"]["hash"],
                    "content_hash": storage.content_digest(intake.document),
                    "supersedes": earlier_refs.get(name),
                }
                for name, intake in intakes.items()
            },
            "inputs": dict(record["result"]["inputs"]),
            "content_hash": content_hash,
        },
    )


def _schema_refusal(
    intakes: Mapping[str, evidence_service._PreparedIntake], record: Mapping[str, Any]
) -> Optional[Issue]:
    """The first of the intakes, and then the record, that is not schema-valid, or `None`."""
    for intake in intakes.values():
        invalid = evidence_service._intake_schema_refusal(intake.document)
        if invalid is not None:
            return invalid
    validation = validate_tree(
        record, assessment_session.COMPARISON_SCHEMA_NAME, source_label="<comparison record>"
    )
    if validation.ok:
        return None
    return _issue(
        "comparison-record-invalid",
        "refusing to record a comparison that is not schema-valid: " + validation.format_report(),
        "comparison",
    )


def _file_comparison(
    root: Path,
    layout: session_manifest.SessionLayout,
    *,
    intakes: Mapping[str, evidence_service._PreparedIntake],
    record: Mapping[str, Any],
    operation: Mapping[str, Any],
) -> Result:
    """Write the seven objects and commit them under `operation`; the commit's own answer.

    One `try`/`finally` holds everything from the first write to the commit, so on every way out,
    an exception nobody anticipated included, what the manifest does not track is removed.
    """
    comparison_object = assessment_session.comparison_object_name(record["comparison_id"])
    try:
        written: dict[str, Path] = {}
        for intake in intakes.values():
            written.update(evidence_service._store_intake(root, intake))
        written[comparison_object] = storage.write_content_addressed_object(
            root / assessment_session.COMPARISONS_CATEGORY, comparison_object, record
        )
        return commit.commit_workspace_change(
            root, layout=layout, prepared_operation=operation, updated_objects=written
        )
    finally:
        _discard_untracked(root, intakes.values(), comparison_object)


def _discard_untracked(
    root: Path,
    intakes: Iterable[evidence_service._PreparedIntake],
    comparison_object: str,
) -> None:
    """Remove this call's objects unless the manifest on disk tracks them.

    Asked of the manifest rather than of the commit's answer: a commit whose audit append failed
    *did* happen, and its objects are what `session repair` recovers. Their names were minted by this
    call, so nothing else can be matched. A manifest that cannot be read decides nothing.
    """
    try:
        if comparison_object in session_manifest._load_layout(root).objects:
            return
    except WorkbenchError:
        return
    places = [(assessment_session.COMPARISONS_CATEGORY, comparison_object)]
    for intake in intakes:
        places.append((assessment_session.EVIDENCE_CATEGORY, intake.document_object))
        places.append((assessment_session.EVIDENCE_CATEGORY, intake.bytes_object))
    for category, name in places:
        # Python 3.11 raises out of the search too, for a category it cannot ask about.
        with contextlib.suppress(OSError):
            for path in (root / category).glob(f"{name}-*"):
                with contextlib.suppress(OSError):
                    path.unlink()


def _comparison_data(
    root: Path,
    record: Mapping[str, Any],
    objects: Mapping[str, str],
    content_hash: str,
    summary: str,
    mapped: Mapping[str, Any],
) -> dict[str, Any]:
    """What the verb answers about the `record` it filed, the session read back from disk.

    `objects` is the commit's own map of the paths it tracked.
    """
    comparison_object = assessment_session.comparison_object_name(record["comparison_id"])
    return {
        "session": session_manifest.session_descriptor(session_manifest._load_layout(root)),
        "comparison_id": record["comparison_id"],
        "trial_ref": record["trial_ref"],
        "test_case_ref": record["test_case_ref"],
        "performed_by": record["performed_by"],
        "recorded_by": record.get("recorded_by"),
        "supersedes": record.get("supersedes"),
        "contract_ref": dict(record["contract_ref"]),
        "policy": dict(record["policy"]),
        "evidence_refs": dict(record["evidence_refs"]),
        "inputs": dict(record["result"]["inputs"]),
        "summary": summary,
        # Derived, never stored: the next read derives it again.
        "mapped": mapped,
        "object": comparison_object,
        "path": objects[comparison_object],
        "content_hash": content_hash,
    }
