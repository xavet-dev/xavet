"""The comparison records of an assessment session, and which of them count (M3C).

This module answers three questions:

- **Is this record the one `session compare` filed?** :func:`_read_comparison_document` checks it
  against its schema, its slot, its session, its operation, and the three evidence intakes filed
  with it. The reader of an intake, :func:`_read_intake_document`, is here for that reason.
- **Which comparison of a trial is current?** :func:`current_comparisons` requires the records of
  each trial to form one supersession chain, and refuses any other shape.
- **What do the findings bear on, and is this test case compared at all?**
  :func:`_comparison_view` maps the findings to criteria on every read and stores nothing.
  :func:`_comparison_refusal` is the one rule for what the oracle does not compare.

The verb that records a comparison is in `comparison_service`. The readers are below the services
because `checkpoint_service` and `session_close_checks` both judge by comparisons and neither
imports `comparison_service`: one reader below them keeps the services acyclic.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from tools.assessment import catalog_loader, finding_mapping
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    published_report,
    session_manifest,
    storage,
)
from tools.assessment.workbench.errors import Issue, WorkbenchError, validate_tree


# Here and not in `evidence_service` (M3C): a comparison is read together with the intakes filed
# beside it, and that service sits above this module.
def _read_intake_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked intake document, read content-addressed **and re-validated**, or a refusal.

    Read and checked exactly as :func:`trial_records._read_trial_document` and
    :func:`session_declarations._read_declaration_document` are, and for the reason they state:
    content addressing proves only that the bytes match the name they are filed under, so nothing
    here is trusted because the last write produced it. Root content is untrusted, and
    a `KeyError` or an `AttributeError` escaping this reader would reach the CLI as exit 3 -- "a
    genuine programming bug" -- for a file an assessor edited.

    Six checks, in order:

    1. `storage.read_content_addressed_object` re-hashes the file against its own name, so an
       out-of-band edit is `content-hash-mismatch` rather than an intake quietly read as edited;
    2. the schema (`evidence-invalid`), so a document that is not an intake record is refused before
       anything indexes `reference` or `binding` -- and on **every read**, not only on the write
       that produced the object, because a record that reached disk by any other route must not be
       readable;
    3. that the document is filed under the slot its own `intake_id` names (`evidence-invalid`),
       the check `_read_declaration_document` makes for its own reason: a record moved into another
       intake's slot would supersede an item it is not, and every citation of that id would resolve
       to it;
    4. that `reference.id` and `intake_id` are the **one** value this module mints them as
       (`evidence-invalid`). JSON Schema cannot express instance-to-instance equality -- the
       schema's own description hands this fact to the service -- so a hand-edited record whose
       frozen reference names a *sibling* intake would otherwise read cleanly, and M3C's
       `finding.source_refs` resolving through the reference would name a different item from a
       citation resolving through `intake_id`;
    5. that it belongs to this session (`evidence-session-mismatch`), which content addressing
       cannot check by construction -- another session's intake hashes to its own name perfectly
       well, because it *is* a valid intake, of the wrong session;
    6. that it is the record its operation states (`evidence-invalid`):
       :func:`session_manifest._check_recorded`.

    The validation record a comparison was given is answered as `supplied` whatever its stored
    `source` says, so that a session recorded before that source existed is judged like any other.

    There is no check over a closed status, as a trial has: an intake record carries no
    lifecycle at all. It is written once and never rewritten, and what would have been its status --
    superseded or not -- is a fact about a *sibling* record and therefore derived, never stored.
    """
    path = layout.path_for(name)
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.EVIDENCE_INTAKE_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="evidence-invalid",
            message=(
                f"the evidence-intake record {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{name}",
        )

    expected = assessment_session._evidence_object_name(document["intake_id"])
    if expected != name:
        raise WorkbenchError(
            code="evidence-invalid",
            message=(
                f"the evidence-intake record {path} is tracked as {name!r}, but the intake "
                f"{document['intake_id']!r} is recorded under {expected!r}: a record filed in "
                "another intake's slot would answer every citation of an id it does not carry"
            ),
            location=f"objects.{name}",
        )

    # Both fields are `required` in `evidence-intake-record.schema.json` -- `intake_id` at the top
    # level and `reference.id` in M1's frozen reference -- so indexing after the validation above is
    # safe, and the equality it cannot state is stated here.
    if document["reference"]["id"] != document["intake_id"]:
        raise WorkbenchError(
            code="evidence-invalid",
            message=(
                f"the evidence-intake record {path} is recorded as intake "
                f"{document['intake_id']!r} but carries a frozen reference identifying "
                f"{document['reference']['id']!r}: one recorded act has one id, and a citation "
                "resolving through the reference would name a different item from one resolving "
                "through the intake"
            ),
            location=f"objects.{name}",
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="evidence-session-mismatch",
            message=(
                f"the evidence-intake record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: an intake that hashes "
                "to its own name is still another session's record, and this session would report "
                "evidence nobody handed to it"
            ),
            location=f"objects.{name}",
        )
    session_manifest._check_recorded(layout, name, document, code="evidence-invalid")
    if name in layout.history.supplied:
        # `session compare` filed this label as `independent-tool` before 2026-12-13.
        document = {**document, "source": assessment_session.SUPPLIED_EVIDENCE_SOURCE}
    return document


def _comparison_invalid(message: str, location: str) -> WorkbenchError:
    return WorkbenchError(code="comparison-record-invalid", message=message, location=location)


def _check_comparison_evidence(
    layout: session_manifest.SessionLayout,
    record: Mapping[str, Any],
    *,
    location: str,
) -> None:
    """Refuse a comparison record that is not the one `session compare` filed with its three intakes.

    The embedded result is what every verdict reads, and the manifest only says which file holds it.
    What proves it is filed beside it: the result intake's bytes are that result, the other two are
    the documents it names as its inputs, and all three are bound to this trial and this export. So
    an intake nobody can read, its stored bytes included, leaves the comparison unreadable too.

    `trial-unknown` and `evidence-unknown` for what the session does not track, else
    `comparison-record-invalid`.
    """
    comparison_id, trial_ref = record["comparison_id"], record["trial_ref"]
    refs = record["evidence_refs"]
    if not session_manifest._tracks_trial(layout, trial_ref):
        raise WorkbenchError(
            code="trial-unknown",
            message=(
                f"the comparison {comparison_id!r} is of an export of the trial {trial_ref!r}, and "
                "this session tracks no such trial"
            ),
            location=f"comparisons.{comparison_id}.trial_ref",
        )
    unknown = sorted(
        ref for ref in refs.values() if not session_manifest._tracks_evidence(layout, ref)
    )
    if unknown:
        raise WorkbenchError(
            code="evidence-unknown",
            message=(
                f"the comparison {comparison_id!r} was filed with the evidence intake(s) "
                f"{unknown!r}, and this session records none of them"
            ),
            location=f"comparisons.{comparison_id}.evidence_refs",
        )

    inputs = record["result"]["inputs"]
    digests = {
        "candidate": storage.DIGEST_PREFIX + inputs["candidate"],
        "validation_record": storage.DIGEST_PREFIX + inputs["validation_record"],
        "result": storage.content_digest(record["result"]),
    }
    for role, digest in digests.items():
        try:
            intake = _read_intake_document(
                layout, assessment_session._evidence_object_name(refs[role])
            )
            held = storage.bytes_digest(storage.read_file_object(layout.path_for(intake["object"])))
        except WorkbenchError as exc:
            raise _comparison_invalid(
                f"the {role} intake {refs[role]!r} filed with the comparison {comparison_id!r} "
                f"cannot be read ({exc.code}: {exc.issue.message}), so nothing shows that this "
                "comparison says what the tool said",
                location,
            ) from None
        binding = intake["binding"]
        if not (
            held == intake["reference"]["hash"] == digest
            and binding.get("trial_ref") == trial_ref
            and binding.get("artifact_digest") == digests["candidate"]
        ):
            raise _comparison_invalid(
                f"the {role} intake {refs[role]!r} filed with the comparison {comparison_id!r} "
                f"holds {held}, bound to the trial {binding.get('trial_ref')!r} and the artifact "
                f"{binding.get('artifact_digest')!r}. The comparison states {digest}, {trial_ref!r} "
                f"and {digests['candidate']!r}: one of the two was changed outside the workbench",
                location,
            )


def _read_comparison_document(layout: session_manifest.SessionLayout, name: str) -> dict:
    """One tracked comparison record, read content-addressed **and re-validated**, or a refusal.

    The schema, the slot, the session and the operation that recorded it, as every record kind here is
    checked (`comparison-record-invalid`, `comparison-session-mismatch`), and two checks of its own. The
    policy text hashes to the digest recorded beside it and to the one the comparator stated, which
    is what makes `result.inputs.policy` resolve to something. And the record is the one filed with
    its intakes: :func:`_check_comparison_evidence`, which every reader gets by coming through here.
    """
    path = layout.path_for(name)
    location = f"objects.{name}"
    document = storage.read_content_addressed_object(path)

    validation = validate_tree(
        document, assessment_session.COMPARISON_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise _comparison_invalid(
            f"the comparison record {path} is not schema-valid: " + validation.format_report(),
            location,
        )

    expected = assessment_session.comparison_object_name(document["comparison_id"])
    if expected != name:
        raise _comparison_invalid(
            f"the comparison record {path} is tracked as {name!r}, but the comparison "
            f"{document['comparison_id']!r} is recorded under {expected!r}: a record filed in "
            "another comparison's slot would supersede a comparison it is not",
            location,
        )

    if document["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="comparison-session-mismatch",
            message=(
                f"the comparison record {path} was recorded in session "
                f"{document['session_id']!r}, not in {layout.session_id!r}: a comparison that "
                "hashes to its own name is still another session's record, and this session would "
                "report findings about an export nobody compared in it"
            ),
            location=location,
        )

    policy = document["policy"]
    # Cannot raise: the content-addressed read above already refused text UTF-8 cannot encode.
    derived = storage.bytes_digest(policy["document"].encode("utf-8"))
    stated = storage.DIGEST_PREFIX + document["result"]["inputs"]["policy"]
    if not derived == policy["content_hash"] == stated:
        raise _comparison_invalid(
            f"the comparison record {path} holds a policy that hashes to {derived}, records "
            f"{policy['content_hash']} for it, and embeds a result computed under {stated}: the "
            "three name one document, so this result was not produced under this policy",
            location,
        )
    _check_comparison_evidence(layout, document, location=location)
    session_manifest._check_recorded(layout, name, document, code="comparison-record-invalid")
    return document


def load_comparison_records(layout: session_manifest.SessionLayout) -> list[dict]:
    """Every comparison record this session tracks, superseded ones included, in tracked-object
    order. All-or-nothing: its callers judge a session by this set, and one silently missing the
    record that holds the findings would read as a clean export."""
    records = [
        _read_comparison_document(layout, name)
        for name in session_manifest.comparison_objects(layout)
    ]
    for lost in _lost_comparisons(layout):
        raise lost
    return records


def _lost_comparisons(layout: session_manifest.SessionLayout) -> list[WorkbenchError]:
    return session_manifest._lost_records(
        layout, assessment_session._is_comparison_object_name, code="comparison-record-invalid"
    )


def current_comparisons(layout: session_manifest.SessionLayout) -> dict[str, dict]:
    """`{trial_ref: its current comparison record}`; a trial never compared has no entry.

    Current means *the one no other record supersedes*. Raises `comparison-record-invalid` unless
    each trial's records form **one** supersession chain. `session compare` can produce nothing
    else, and every other shape hides a comparison: two heads leave two answers, a cycle leaves
    none -- which would read as "never compared" -- and a link to another trial's record, or to
    none, claims a correction that did not happen.
    """
    return _current_by_trial(load_comparison_records(layout))


def _current_by_trial(comparisons: Sequence[dict]) -> dict[str, dict]:
    """:func:`current_comparisons` over records already read."""
    by_trial: dict[str, dict[str, dict]] = {}
    for record in comparisons:
        by_trial.setdefault(record["trial_ref"], {})[record["comparison_id"]] = record

    current: dict[str, dict] = {}
    for trial_ref, records in by_trial.items():
        head = _chain_head(records)
        if head is None:
            raise _comparison_invalid(
                f"the comparison records of the trial {trial_ref!r} ({sorted(records)!r}) do not "
                "form one supersession chain, so which of them is current has no one answer. No "
                "command sequence produces that, so this session was changed outside the workbench",
                "objects",
            )
        current[trial_ref] = records[head]
    return current


def _chain_head(records: Mapping[str, Mapping[str, Any]]) -> Optional[str]:
    """The id of the one record of `records` (`{id: record}`) that is current, or `None` unless
    their `supersedes` links form **one** chain over exactly these records."""
    superseded = {record.get("supersedes") for record in records.values()}
    heads = [key for key in records if key not in superseded]
    if len(heads) != 1:
        return None
    chain: list[str] = []
    link: Optional[str] = heads[0]
    # Terminates: the head is superseded by nothing, so a walk that revisits a record can only do
    # so past the length of the set.
    while link is not None and len(chain) <= len(records):
        chain.append(link)
        link = records[link].get("supersedes") if link in records else None
    return heads[0] if sorted(chain) == sorted(records) else None


def _mapped_comparison(
    record: Mapping[str, Any], *, test_case: Optional[Mapping[str, Any]], mapping: Mapping[str, Any]
) -> dict:
    """One record's findings attributed, as a plain JSON tree.

    `issues` is part of the answer: while it is non-empty the mapping is incomplete, and nothing may
    be concluded from a finding's absence. The mapper's two selections and the blocked validation
    are carried as data because `verdicts.py`, which rules on them, imports nothing.
    """
    mapped = finding_mapping.map_result(record["result"], test_case=test_case, mapping=mapping)

    def listed(by_criterion: Mapping[str, Sequence[str]]) -> dict:
        return {key: list(ids) for key, ids in by_criterion.items()}

    return {
        "findings": list(mapped.findings),
        "unattributed": list(mapped.unattributed),
        "by_criterion": listed(mapped.by_criterion),
        "artifact_findings": listed(mapped.artifact_findings),
        "assessability_findings": listed(mapped.assessability_findings),
        "validation_blocked": any(
            finding_mapping.validation_outcome(entry) == finding_mapping.OUTCOME_BLOCKED
            for entry in mapped.findings
        ),
        "issues": [{"code": issue.code, "location": issue.location} for issue in mapped.issues],
    }


def _comparison_records_with_failures(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], dict[str, dict], list[WorkbenchError]]:
    """Every readable comparison record, each trial's current one, and one refusal per record that
    cannot be read or is gone.

    Over any failure **no** comparison is current: the record nobody could read may be the one that
    supersedes another. Two current records, or none, is a defect of the set that no single record
    shows, and a failure too.
    """
    records: list[dict] = []
    failures: list[WorkbenchError] = []
    for name in session_manifest.comparison_objects(layout):
        try:
            records.append(_read_comparison_document(layout, name))
        except WorkbenchError as exc:
            failures.append(exc)
    failures.extend(_lost_comparisons(layout))
    current: dict[str, dict] = {}
    if not failures:
        try:
            current = _current_by_trial(records)
        except WorkbenchError as exc:
            failures.append(exc)
    return records, current, failures


def _superseded_evidence_issues(
    layout: session_manifest.SessionLayout, current: Mapping[str, Mapping[str, Any]]
) -> list[Issue]:
    """`comparison-evidence-superseded` for every current comparison (`current`, by trial) one of
    whose own intakes was superseded: it judged an export, or rests on a file, that the session says
    was the wrong one. `session compare --supersedes` replaces the intakes together with the
    comparison; only `evidence-add` in an earlier release left the comparison standing.
    """
    issues = []
    for trial_ref, record in sorted(current.items()):
        replaced = {
            role: layout.history.superseded[intake_id]
            for role, intake_id in sorted(record["evidence_refs"].items())
            if intake_id in layout.history.superseded
        }
        if not replaced:
            continue
        comparison_id = record["comparison_id"]
        issues.append(
            assessment_session._issue(
                "comparison-evidence-superseded",
                f"the comparison {comparison_id!r} of the trial {trial_ref!r} rests on evidence that "
                "was superseded without it ("
                + ", ".join(f"{role} by {later!r}" for role, later in replaced.items())
                + "), so it answers nothing about what the trial exported. "
                + (
                    f"Run `xavet session compare --supersedes {comparison_id}` with the right files"
                    if layout.status == assessment_session.OPEN_STATUS
                    else "Nothing is compared in a session that is not open: assess in a new "
                    "session against the same frozen plan"
                ),
                location=f"comparisons.{comparison_id}",
            )
        )
    return issues


def _comparison_summaries(
    records: Sequence[Mapping[str, Any]], *, test_cases: Sequence[Mapping[str, Any]]
) -> list[dict]:
    """Every one of `records` with its findings mapped.

    `test_cases` are the bound plan's. A record whose case is not among them is still reported: its
    mapping says the case could not be read, which is not the same as having no findings.
    """
    superseded_by = {
        record["supersedes"]: record["comparison_id"]
        for record in records
        if "supersedes" in record
    }
    cases = {case["id"]: case for case in test_cases if isinstance(case.get("id"), str)}
    mapping = catalog_loader.load_finding_mapping() if records else {}
    return [
        {
            **{key: value for key, value in record.items() if key not in ("result", "session_id")},
            "recorded_by": record.get("recorded_by"),
            "supersedes": record.get("supersedes"),
            "superseded_by": superseded_by.get(record["comparison_id"]),
            "inputs": dict(record["result"]["inputs"]),
            "mapped": _mapped_comparison(
                record, test_case=cases.get(record["test_case_ref"]), mapping=mapping
            ),
        }
        for record in records
    ]


def _comparison_view(
    layout: session_manifest.SessionLayout,
) -> tuple[list[dict], Optional[dict[str, dict]], list[Issue]]:
    """`(summaries, {trial: its current record}, issues)`, the summaries over the bound plan's own
    test cases. The second is `None` when a comparison could not be read.

    A plan that cannot be read is an issue beside the comparisons: each is still shown, its findings
    unattributed. The plan is not asked for when there is nothing to map.
    """
    issues: list[Issue] = []
    test_cases: list[Mapping[str, Any]] = []
    if session_manifest.comparison_objects(layout):
        try:
            test_cases = bound_plan.bound_test_cases(
                layout, purpose="a comparison's findings could be mapped against"
            )
        except WorkbenchError as exc:
            issues.append(exc.issue)
    records, current, failures = _comparison_records_with_failures(layout)
    issues.extend(failure.issue for failure in failures)
    issues.extend(_superseded_evidence_issues(layout, current))
    return (
        _comparison_summaries(records, test_cases=test_cases),
        None if failures else current,
        issues,
    )


def _comparison_refusal(test_case: Mapping[str, Any]) -> Optional[Issue]:
    """Why the oracle does not compare a trial of this bound test case, or `None` when it does.

    One rule for two callers: `session compare` refuses with it, and `session close` asks for a
    comparison exactly where it answers `None`. Stated twice, a close could demand a comparison the
    verb refuses to make.

    **Every** `transformation:` entry must say `identity`: a case stating two has an expected side
    the reference is not.
    """
    case_id = test_case.get("id")
    if assessment_session.COMPARISON_CAPABILITY_ID not in published_report._strings(
        test_case.get("deterministic_checks")
    ):
        return assessment_session._issue(
            "comparison-not-planned",
            f"the bound test case {case_id!r} does not list "
            f"{assessment_session.COMPARISON_CAPABILITY_ID!r} among its "
            "deterministic checks, so the plan of record asks for no comparison here",
            "test_case.deterministic_checks",
        )
    if test_case.get("input_class") != assessment_session.COMPARABLE_INPUT_CLASS:
        return assessment_session._issue(
            "comparison-not-supported",
            f"the bound test case {case_id!r} is of input class {test_case.get('input_class')!r}, "
            f"and only a {assessment_session.COMPARABLE_INPUT_CLASS!r} case is compared against "
            "the reference as it stands",
            "test_case.input_class",
        )
    transformations = {
        entry[len(assessment_session.TRANSFORMATION_PREFIX) :]
        for entry in published_report._strings(test_case.get("expected_results"))
        if entry.startswith(assessment_session.TRANSFORMATION_PREFIX)
    }
    if transformations != {assessment_session.IDENTITY_TRANSFORMATION}:
        return assessment_session._issue(
            "comparison-not-supported",
            f"the bound test case {case_id!r} states the transformations "
            f"{sorted(transformations)!r}; the oracle compares an export against the unchanged "
            f"reference, so it needs exactly {assessment_session.IDENTITY_TRANSFORMATION!r}",
            "test_case.expected_results",
        )
    return None
