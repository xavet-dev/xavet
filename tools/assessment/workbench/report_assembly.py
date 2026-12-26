"""The assessment report's read side: one session's records gathered into the document they derive
(M3C).

It has callers on two sides. `report_service` renders and publishes what is built here. The
session's own checks read it too: `session_inspection` asks :func:`adoptable_publication` whether a
`report/` the manifest does not track is what that publication left behind, and
`session_diagnostics` and `session_close_checks` ask what a report would say. It sits below all of
them, because `report_service` imports `session_view_service`.

**Nothing unreadable is skipped.** :func:`assemble_bundle` walks the manifest's object names, so a
record nobody could read is a `None` where it would have stood, with its refusal beside it. A record
that cannot be *shown* to be superseded counts as current: otherwise the `Fail` it holds would leave
with it.

**The scope is derived from the bound plan.** The frozen bundle holds no resolved scope and does not
bind the SUT profile, so the profile is not read again. See :func:`_resolved_scope`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, cast

from tools.assessment import catalog_loader, report, scope_resolver, verdicts
from tools.assessment._canonical_json import canonical_json_bytes, canonical_json_digest
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    checkpoint_records,
    checkpoint_rules,
    checkpoint_view_service,
    commit,
    evidence_service,
    participant_register,
    published_report,
    session_comparisons,
    session_declarations,
    session_manifest,
    storage,
    trial_records,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError, unique_issues, validate_tree

_PLAN_ARTIFACT = "assessment_plan"
_PLAN_SCHEMA_NAME = "assessment-plan"


def _issue(code: str, message: str, location: Optional[str] = None) -> Issue:
    """One session-level :class:`Issue`. Delegates so a session issue has one spelling."""
    return assessment_session._issue(code, message, location)


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Read:
    """One tracked record: the document, or why there is none."""

    document: Optional[dict]
    issue: Optional[Issue]


def _read_each(
    layout: session_manifest.SessionLayout,
    recognizes: Callable[[str], bool],
    read: Callable[[session_manifest.SessionLayout, str], dict],
    *,
    code: str,
) -> list[_Read]:
    """Every tracked record of one kind, in tracked-object order, the unreadable ones in place and
    then (`code`) the ones the session recorded and no longer tracks. The services' own collecting
    readers return the failures apart, without their positions."""
    entries = []
    for name in sorted(layout.objects):
        if recognizes(name):
            try:
                entries.append(_Read(read(layout, name), None))
            except WorkbenchError as exc:
                entries.append(_Read(None, exc.issue))
    entries.extend(
        _Read(None, lost.issue)
        for lost in session_manifest._lost_records(layout, recognizes, code=code)
    )
    return entries


def _readable(entries: Iterable[_Read]) -> list[dict]:
    return [entry.document for entry in entries if entry.document is not None]


def _superseded_ids(
    records: Iterable[Mapping[str, Any]], *, id_key: str, subject: tuple[str, ...]
) -> tuple[set[str], list[tuple]]:
    """The ids shown to be superseded, and the subjects for which nothing is shown.

    `subject` names the fields that say what a record is about. Only a subject whose records form
    one supersession chain has superseded ones; otherwise every record of it stays current, and
    two current answers are no clean one.
    """
    groups: dict[tuple, dict[str, Mapping[str, Any]]] = {}
    for record in records:
        groups.setdefault(tuple(record[key] for key in subject), {})[record[id_key]] = record
    superseded: set[str] = set()
    broken = []
    for key, group in groups.items():
        head = session_comparisons._chain_head(group)
        if head is None:
            broken.append(key)
        else:
            superseded.update(set(group) - {head})
    return superseded, broken


def _in_order(
    entries: Sequence[_Read],
    summaries: Mapping[Any, dict],
    superseded: set[str],
    *,
    id_key: str,
    label: str,
    unreadable: dict[str, Issue],
) -> tuple[list[Optional[dict]], list[dict]]:
    """`(current, superseded)` summaries, an unreadable record a `None` among the current ones and
    its refusal in `unreadable` under that position."""
    current: list[Optional[dict]] = []
    retired: list[dict] = []
    for entry in entries:
        record_id = None if entry.document is None else entry.document[id_key]
        # `None` too when a record was readable here and not when the view read it.
        summary = summaries.get(record_id)
        if summary is not None and record_id in superseded:
            retired.append(summary)
            continue
        if entry.issue is not None:
            unreadable[f"{label}[{len(current)}]"] = entry.issue
        current.append(summary)
    return current, retired


def _bound_plan(layout: session_manifest.SessionLayout) -> dict:
    """The plan of record, verified against the binding and schema-checked: the report embeds it."""
    plan = bound_plan.read_bound_artifact(layout, _PLAN_ARTIFACT)
    validation = validate_tree(plan, _PLAN_SCHEMA_NAME, source_label=f"<bound {_PLAN_ARTIFACT}>")
    if not validation.ok:
        raise bound_plan._binding_unusable(
            f"the bound {_PLAN_ARTIFACT} is not schema-valid: " + validation.format_report()
        )
    return plan


def _resolved_scope(
    plan: Mapping[str, Any], *, matrix: Mapping[str, Any], gates_catalog: Mapping[str, Any]
) -> tuple[list[str], list[dict]]:
    """`(applicable criteria, applicable gates)` of the bound plan.

    Its `scope_ref` evaluated by the planner's own `scope_resolver`, together with every criterion
    and gate a test case cites. Two facts the resolver reads off a profile are not stated in a plan:

    * whether an AI-assisted path exists, which the matrix's `{condition: ...}` criteria turn on.
      The test cases answer it: `assessment_planner._criteria_for_claim` puts such a criterion in
      every one of them when the profile satisfies the condition, and in none otherwise. So it
      applies when cited. Only a plan with no test cases leaves it unknown, and then it applies.
    * whether an operation is mandatory. A mandatory one may have no test case, so nothing in the
      plan answers it, and each is assumed to be: G0 and G3 are owed.

    Raises :class:`WorkbenchError`: `applicability-matrix-drift` when the installed matrix is not
    the one the plan was made with, `plan-binding-unreachable` for a layer without operations or
    operations without their layer, which no planner writes.
    """
    planned = plan["planning_basis"]["applicability_matrix"]["content_hash"]
    installed = canonical_json_digest(matrix)
    if planned != installed:
        raise WorkbenchError(
            code="applicability-matrix-drift",
            message=(
                f"the installed applicability matrix hashes to {installed}, and the bound plan was "
                f"made with {planned}: which criteria and gates the plan owes cannot be derived "
                "with another matrix. Use the XAVET release that made the plan"
            ),
            location="planning_basis.applicability_matrix",
        )
    operations = plan["scope_ref"]["per_layer_operations"]
    if {layer for layer, named in operations.items() if named} != set(plan["scope_ref"]["layers"]):
        raise bound_plan._binding_unusable(
            f"the bound {_PLAN_ARTIFACT}'s scope_ref names the layers "
            f"{sorted(plan['scope_ref']['layers'])!r} and operations of {sorted(operations)!r}, so "
            "what is in scope has no one answer"
        )
    # No path leaves every condition unmet; the citations below then add what does apply.
    paths = [] if plan["test_cases"] else [{"path_class": "optional-ai-assisted"}]
    assumed = {"applicable": True, "mandatory": True, "paths": paths}
    scope = scope_resolver.resolve_scope(
        {
            "layers": [
                {
                    "layer": layer,
                    "operations": [{"operation": operation, **assumed} for operation in named],
                }
                for layer, named in operations.items()
            ]
        },
        matrix=matrix,
        gates_catalog=gates_catalog,
    )
    cited_criteria = {entry for case in plan["test_cases"] for entry in case["criteria"]}
    cited_gates = {entry for case in plan["test_cases"] for entry in case.get("gates", ())}
    gates = list(scope["applicable_gates"])
    links = {gate["id"]: gate.get("criteria_links") for gate in gates_catalog["gates"]}
    gates.extend(
        {"gate_id": gate_id, "criteria_links": links.get(gate_id)}
        for gate_id in sorted(cited_gates - {gate["gate_id"] for gate in gates})
    )
    return sorted(cited_criteria.union(scope["applicable_criteria"])), gates


def _planned_scope(plan: Mapping[str, Any]) -> list[dict]:
    """What each gate has to be recorded over: every `{use_case_id, layer, operation}` the plan names.

    A test case names all three, and so does a coverage gap about one use case: what the plan could
    not test is still in scope. An operation of `scope_ref` that neither names stands with no use
    case, because no bound record says which one claims it.
    """
    named = {
        (entry["use_case_ref"], where["layer"], where["operation"])
        for entry, where in (
            *((case, case["scope"]) for case in plan["test_cases"]),
            *((gap, gap) for gap in plan["coverage_gaps"] if "use_case_ref" in gap),
        )
    }
    answered = {(layer, operation) for _, layer, operation in named}
    unnamed = [
        (None, layer, operation)
        for layer, operations in sorted(plan["scope_ref"]["per_layer_operations"].items())
        for operation in operations
        if (layer, operation) not in answered
    ]
    return [
        dict(zip(("use_case_id", "layer", "operation"), cell))
        for cell in (*sorted(named), *unnamed)
    ]


def _catalog_ref(document: Mapping[str, Any]) -> dict:
    return {
        "id": document["catalog"]["id"],
        "version": document["catalog"]["version"],
        "content_hash": canonical_json_digest(document),
    }


def _cited_evidence(
    layout: session_manifest.SessionLayout,
    summary: Mapping[str, Any],
    *,
    register: Mapping[str, Any],
    trials: Sequence[Mapping[str, Any]],
    superseded_by: Mapping[str, Optional[str]],
    position: str,
    unreadable: dict[str, Issue],
) -> Optional[list[Optional[dict]]]:
    """What one checkpoint cites, each item judged against **that checkpoint's** trial and
    correction chain. `None` when the chain cannot be read, since every answer depends on it."""
    try:
        chain = checkpoint_records._supersedes_chain(layout, summary["supersedes"])
    except WorkbenchError as exc:
        unreadable[position] = exc.issue
        return None
    items: list[Optional[dict]] = []
    for index, ref in enumerate(summary["evidence_refs"]):
        try:
            (item,) = checkpoint_rules._cited_items(
                layout,
                evidence_refs=(ref,),
                register=register,
                trials=trials,
                trial_ref=summary["trial_ref"],
                checkpoint_refs=(summary["checkpoint_record_id"], *chain),
            )
        except WorkbenchError as exc:
            unreadable[f"{position}[{index}]"] = exc.issue
            items.append(None)
        else:
            items.append(evidence_service._intake_summary(item, superseded_by.get(ref)))
    return items


def _stored_bytes_issues(
    layout: session_manifest.SessionLayout,
    evidence: Sequence[Mapping[str, Any]],
    declarations: Sequence[Mapping[str, Any]],
) -> list[Issue]:
    """Every stored file, evidence or declared, that is not the bytes its record names, or that the
    manifest no longer tracks. The evidence rules only demote such an item, and no rule asks about a
    declared file. A record that cannot be read is reported as such, and names no bytes here.

    Not one of `evidence` that a verified item supersedes: its summary says that it is unverified,
    and refusing the report over it would leave a corrected session no way to publish. The one
    answer `validate`, the close, the draft and the publication share, so that none of them passes
    over what another refuses.
    """
    named = {item["object"]: item["hash"] for item in (*evidence, *declarations)}
    tracked = {
        name for name in layout.objects if name.endswith(assessment_session._BYTES_OBJECT_SUFFIX)
    }
    names = {*tracked, *named} - evidence_service._corrected_files(layout, evidence)
    found = (
        evidence_service._stored_file_issue(layout, name, named.get(name)) for name in sorted(names)
    )
    return [issue for issue in found if issue is not None]


def _declared_documents(declared: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """`session_declarations._declarations_with_failures`' grouping, as one list."""
    keyed = assessment_session.KEYED_DECLARATION_KIND
    return [
        *(entry for kind, entry in declared.items() if kind != keyed and entry is not None),
        *declared[keyed].values(),
    ]


def _manifest_digest(layout: session_manifest.SessionLayout) -> str:
    return storage.file_content_hash(layout.root / layout.manifest_name)


def _session_changed() -> WorkbenchError:
    return WorkbenchError(
        code="session-changed",
        message=(
            "another command changed this session while it was being read, so what was read is no "
            "one state of it. Run the command again"
        ),
        location=assessment_session.SESSION_MANIFEST_NAME,
    )


def assemble_bundle(layout: session_manifest.SessionLayout) -> report.Bundle:
    """Everything the verdict rules and the report read, gathered from one state of the session.

    A damaged record, plan or register never raises: it is a `None` at its position with its refusal
    in `unreadable`, and every other refusal is in `issues`. Raises :class:`WorkbenchError` only
    when there is no one state to read: the manifest cannot be loaded, or (`session-changed`) it is
    not `layout`'s any more, before or after the reads. Takes no lock, so a render needs the check.
    """
    digest = _manifest_digest(layout)
    if session_manifest._load_layout(layout.root) != layout:
        raise _session_changed()

    unreadable: dict[str, Issue] = {}
    issues: list[Issue] = []

    criteria = catalog_loader.load_criteria()
    gates_catalog = catalog_loader.load_gates()
    matrix = catalog_loader.load_applicability_matrix()
    mapping = catalog_loader.load_finding_mapping_catalog()

    plan = test_cases = comparability = applicability = resolved_gates = planned_scope = None
    try:
        plan = _bound_plan(layout)
    except WorkbenchError as exc:
        unreadable["plan"] = exc.issue
    else:
        test_cases = plan["test_cases"]
        planned_scope = _planned_scope(plan)
        comparability = {
            case["id"]: session_comparisons._comparison_refusal(case) is None for case in test_cases
        }
        try:
            applicability, resolved_gates = _resolved_scope(
                plan, matrix=matrix, gates_catalog=gates_catalog
            )
        except WorkbenchError as exc:
            issues.append(exc.issue)
    # The document states the digests of the whole bundle, so the rest of it is asked about too.
    issues.extend(
        Issue(code=entry["status"], message=entry["message"], location=f"plan_binding.{name}")
        for name, entry in bound_plan.verify_plan_binding(layout)["artifacts"].items()
        if entry["status"] != "verified"
    )

    status = session_manifest._status_issue(layout)
    if status is not None:
        issues.append(status)

    register: Mapping[str, Any] = {}
    participants: Optional[list] = []
    try:
        register = participant_register.load_participant_register(layout)
        participants = register["participants"]
    except WorkbenchError as exc:
        if exc.code != "register-not-recorded":
            participants = None
            unreadable["participants"] = exc.issue

    declared, failures = session_declarations._declarations_with_failures(layout)
    issues.extend(failure.issue for failure in failures)
    declarations = _declared_documents(declared)

    trial_reads = _read_each(
        layout,
        assessment_session._is_trial_object_name,
        trial_records._read_trial_document,
        code="trial-invalid",
    )
    gate_reads = _read_each(
        layout,
        assessment_session._is_gate_record_object_name,
        checkpoint_records._read_gate_record_document,
        code="gate-record-invalid",
    )
    for label, entries in (("trials", trial_reads), ("gate_records", gate_reads)):
        for index, entry in enumerate(entries):
            if entry.issue is not None:
                unreadable[f"{label}[{index}]"] = entry.issue
    trials = _readable(trial_reads)

    evidence, failures = evidence_service.evidence_summaries(layout, trials=trials)
    issues.extend(failure.issue for failure in failures)

    checkpoint_reads = _read_each(
        layout,
        assessment_session._is_checkpoint_object_name,
        checkpoint_records._read_checkpoint_document,
        code="checkpoint-invalid",
    )
    view = checkpoint_view_service.get_checkpoint_view(layout.root, trials=trials, layout=layout)
    if view.data is None:
        raise WorkbenchError(view.issues[0])
    issues.extend(view.issues)
    superseded, broken = _superseded_ids(
        _readable(checkpoint_reads),
        id_key="checkpoint_record_id",
        subject=("trial_ref", "control_point_index"),
    )
    if broken and all(entry.issue is None for entry in checkpoint_reads):
        issues.extend(
            _issue(
                "checkpoint-invalid",
                f"the records that answer control point {index} of the trial {trial_ref!r} do not "
                "form one supersession chain, so which of them is current has no one answer. No "
                "command sequence produces that, so this session was changed outside the workbench",
                f"checkpoints.{trial_ref}.{index}",
            )
            for trial_ref, index in broken
        )
    checkpoints, superseded_checkpoints = _in_order(
        checkpoint_reads,
        {entry["checkpoint_record_id"]: entry for entry in view.data["checkpoints"]},
        superseded,
        id_key="checkpoint_record_id",
        label="checkpoints",
        unreadable=unreadable,
    )
    corrections = {item["intake_id"]: item["superseded_by"] for item in evidence}
    # Positions run over the document's one list, the superseded records after the current ones.
    with_evidence = [
        entry
        and {
            **entry,
            "evidence": _cited_evidence(
                layout,
                entry,
                register=register,
                trials=trials,
                superseded_by=corrections,
                position=f"checkpoints[{index}].evidence",
                unreadable=unreadable,
            ),
        }
        for index, entry in enumerate([*checkpoints, *superseded_checkpoints])
    ]

    # The view holds every mapped comparison, and its refusals; this read gives each its position.
    comparison_reads = _read_each(
        layout,
        assessment_session._is_comparison_object_name,
        session_comparisons._read_comparison_document,
        code="comparison-record-invalid",
    )
    superseded, _ = _superseded_ids(
        _readable(comparison_reads), id_key="comparison_id", subject=("trial_ref",)
    )
    comparisons, superseded_comparisons = _in_order(
        comparison_reads,
        {entry["comparison_id"]: entry for entry in view.data["comparisons"]},
        superseded,
        id_key="comparison_id",
        label="comparisons",
        unreadable=unreadable,
    )

    inventory = view.data["input_checkpoint"]
    if inventory is None:
        _, failures = checkpoint_records.current_input_checkpoint_with_failures(layout)
        if failures:
            unreadable["input_checkpoint"] = failures[0].issue
        elif any(map(assessment_session._is_input_checkpoint_object_name, layout.objects)):
            unreadable["input_checkpoint"] = _issue(
                "input-checkpoint-invalid",
                "every input checkpoint of this session is superseded by another, so none is "
                "current. No command sequence produces that, so this session was changed outside "
                "the workbench",
                "objects",
            )

    issues.extend(_stored_bytes_issues(layout, evidence, declarations))

    if _manifest_digest(layout) != digest:
        raise _session_changed()

    placed = list(unreadable.values())
    return report.Bundle(
        rules=verdicts.Bundle(
            criteria_catalog=criteria,
            gates_catalog=gates_catalog,
            finding_mapping=catalog_loader.finding_mapping_rows(mapping),
            applicability=applicability,
            resolved_gates=resolved_gates,
            planned_scope=planned_scope,
            test_cases=test_cases,
            comparability=comparability,
            trials=[entry.document for entry in trial_reads],
            checkpoints=with_evidence[: len(checkpoints)],
            comparisons=comparisons,
            superseded_evidence=(
                None if layout.history.refusal is not None else sorted(layout.history.superseded)
            ),
            gate_records=[entry.document for entry in gate_reads],
            input_checkpoint_consequences=inventory and inventory["consequences"],
        ),
        session=session_manifest.session_descriptor(layout),
        session_manifest=digest,
        catalogs=[_catalog_ref(entry) for entry in (criteria, gates_catalog, matrix, mapping)],
        plan=plan,
        participants=participants,
        declarations=declarations,
        input_checkpoint=inventory and inventory["record"],
        resolutions=view.data["resolutions"],
        evidence_index=evidence,
        superseded_checkpoints=with_evidence[len(checkpoints) :],
        superseded_comparisons=superseded_comparisons,
        issues=[issue.to_json() for issue in unique_issues(issues) if issue not in placed],
        unreadable={position: issue.to_json() for position, issue in unreadable.items()},
    )


def _build_document(layout: session_manifest.SessionLayout, *, status: str) -> dict:
    """The session's report document, or `report-invalid`: the records were valid, so a document
    that is not is this package's defect and never the session's."""
    bundle = assemble_bundle(layout)
    document = report.build(bundle, verdicts.derive(bundle.rules), status=status)
    validation = validate_tree(
        document, assessment_session.REPORT_SCHEMA_NAME, source_label="<assessment report>"
    )
    if not validation.ok:
        raise WorkbenchError(
            code="report-invalid",
            message="the report built for this session is not schema-valid, which is a defect in "
            "XAVET: " + validation.format_report(),
            location=assessment_session.REPORT_DOCUMENT_NAME,
        )
    return document


def _report_files(document: Mapping[str, Any], markdown: str) -> dict[str, bytes]:
    """The two files' bytes. Refuses (`object-not-serializable`) what JSON or UTF-8 cannot carry."""
    storage.content_digest(document)
    return {
        assessment_session.REPORT_DOCUMENT_NAME: canonical_json_bytes(document),
        assessment_session.REPORT_MARKDOWN_NAME: markdown.encode("utf-8"),
    }


# --------------------------------------------------------------------------
# A publication whose commit never happened
# --------------------------------------------------------------------------

_OPERATION_ID = re.compile(re.escape(commit.OPERATION_ID_PREFIX) + r"[0-9a-f]{32}\Z")


def publication_detail(
    *, report_id: str, content_hashes: Mapping[str, str], basis: Mapping[str, Any]
) -> dict:
    """The `detail` of a publish operation: what is minted, and what an adoption accepts."""
    return {
        "report_id": report_id,
        "content_hashes": dict(content_hashes),
        "session_manifest": basis["session_manifest"],
    }


def _instant(value: Any) -> Optional[datetime]:
    """An instant in the one form `commit` writes, or `None`."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except (TypeError, ValueError):
        return None


def _foreign_operation(
    layout: session_manifest.SessionLayout,
    bundle: published_report._ReportBundle,
    events: Sequence[Mapping[str, Any]],
) -> Optional[str]:
    """Why this session's publication did not write `bundle`'s record, or `None`."""
    record = bundle.record
    operation = record["operation"]
    entry = audit.audit_event_for_operation(operation)
    storage.content_digest(record)  # refuses what the encoder below would raise on
    if bundle.record_bytes != canonical_json_bytes(record):
        return "its bytes are not the ones a publication writes"
    if not _OPERATION_ID.match(operation["operation_id"]):
        return f"its operation id {operation['operation_id']!r} is not one this package mints"
    if operation["detail"] != publication_detail(
        report_id=record["report_id"],
        content_hashes=record["content_hashes"],
        basis=record["basis"],
    ):
        return "the detail of its operation is not what a publication states"
    defects = commit._operation_issues(operation)
    if defects:
        return defects[0].message
    published, closed = (
        _instant(instant)
        for instant in (record["published_at"], (layout.last_operation or {}).get("occurred_at"))
    )
    if entry not in events and (published is None or closed is None or published < closed):
        return (
            f"it was published at {record['published_at']!r}, which is not after the session's "
            "last operation"
        )
    # An entry identical to this operation is a repair that was itself interrupted. Any other use of
    # its id, and any other publication, is a history this bundle does not belong to. The session's
    # last operation is asked as well: the same repair may be about to append it. A loaded session
    # always has one, because its schema requires it.
    for event in (*events, audit.audit_event_for_operation(cast(dict, layout.last_operation))):
        if event != entry and (
            event["event_id"] == entry["event_id"] or event["event_type"] == entry["event_type"]
        ):
            return f"the session's history already holds another operation, {event['event_id']!r}"
    return None


def adoptable_publication(
    layout: session_manifest.SessionLayout, *, events: Sequence[Mapping[str, Any]]
) -> dict:
    """The publish operation of a `report/` the manifest does not track, or a refusal unless that
    directory is what this session's own publication would have left there.

    Whoever can write the session directory can put a `report/` in it, and adopting one signs it off
    under the name it carries. That the bundle agrees with itself is therefore not enough: both files
    must be, byte for byte, what the records derive **now**. A closed session's records do not
    change, so a genuine bundle still is. `events` is the audit log, read by the caller. When it
    holds this very operation, the session already published these bytes, by their digests, and
    nothing is derived: the manifest has changed since, and perhaps XAVET too.

    Two things cannot be told from here. A bundle copied exactly from the derivation, under another
    actor's name, is indistinguishable from that actor's publication. And one published by a XAVET
    release that renders differently is refused.

    Raises :class:`WorkbenchError`; reads only.
    """
    if layout.status != assessment_session.CLOSED_STATUS:
        raise WorkbenchError(
            _issue(
                "report-session-not-closed",
                f"this session's status is {layout.status!r}, and only a closed session publishes a "
                "report, so this one is not its own",
                assessment_session.REPORT_DIRECTORY_NAME,
            )
        )
    bundle = published_report._read_report_bundle(layout)
    extra = published_report._unexpected_report_entries(layout)
    if extra:
        raise WorkbenchError(
            _issue(
                "report-invalid",
                f"{assessment_session.REPORT_DIRECTORY_NAME}/ also holds {extra!r}, which no "
                "publication writes",
                assessment_session.REPORT_DIRECTORY_NAME,
            )
        )
    foreign = _foreign_operation(layout, bundle, events)
    if foreign is not None:
        raise WorkbenchError(
            _issue(
                "report-record-invalid",
                f"the report record is not one this session's publication wrote: {foreign}",
                assessment_session.REPORT_RECORD_PATH,
            )
        )

    if audit.audit_event_for_operation(bundle.record["operation"]) in events:
        return dict(bundle.record["operation"])
    document = _build_document(layout, status=report.STATUS_PUBLISHED)
    if document["issues"]:
        raise WorkbenchError(Issue.from_json(document["issues"][0]))
    derived = _report_files(document, report.render_markdown(document))
    for name, found in (
        (assessment_session.REPORT_DOCUMENT_NAME, bundle.document_bytes),
        (assessment_session.REPORT_MARKDOWN_NAME, bundle.markdown_bytes),
    ):
        if found != derived[name]:
            raise WorkbenchError(
                _issue(
                    "report-invalid",
                    f"{name} is not the report this session's records derive",
                    f"{assessment_session.REPORT_DIRECTORY_NAME}/{name}",
                )
            )
    return dict(bundle.record["operation"])
