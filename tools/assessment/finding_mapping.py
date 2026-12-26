"""Which criteria and gates a comparison's findings bear on, derived on every read (M3C).

A **pure** module beside `admissibility.py` and for its reason: no I/O, no `tools` import, recorded
facts in and an answer out. Nothing here is stored. `comparison-record` embeds the comparator's
result whole and says nothing about criteria, so a corrected catalog row reaches every reader on the
next read and contradicts no record.

A finding is attributed to its kind's catalog row **intersected** with what the bound test case
lists: the row says how far a kind can reach, the plan says what was in scope. An empty intersection
is reported in `unattributed`, never widened to a guess and never dropped.

**It never raises for content.** The result sits in an untrusted root, so what cannot
be read becomes a :class:`MappingIssue`. A mapping that carries issues is *incomplete*: an entry of
an unknown kind reaches no criterion and so appears in neither selection, and a caller that
concludes from an empty selection must look at `issues` first.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

#: The two `architecture_finding_kind` members a rule here turns on, and the `finding_category`
#: values a comparison finding carries. Restated because this module reads no file;
#: `test_finding_mapping.py` holds them equal to the oracle's own.
KIND_UNMAPPED_CANONICAL_ID = "unmapped-canonical-id"
KIND_VALIDATION_NOT_CLEAN = "validation-not-clean"
CATEGORY_ARTIFACT = "artifact"
CATEGORY_ASSESSABILITY = "assessability"

#: The two outcomes a `validation-not-clean` finding reports.
OUTCOME_INVALID = "invalid"
OUTCOME_BLOCKED = "blocked"

ISSUE_RESULTS_UNREADABLE = "results-unreadable"
ISSUE_TEST_CASE_UNREADABLE = "test-case-unreadable"
ISSUE_FINDING_UNREADABLE = "finding-unreadable"
ISSUE_FINDING_ID_MISSING = "finding-id-missing"
ISSUE_FINDING_ID_DUPLICATE = "finding-id-duplicate"
ISSUE_FINDING_KIND_UNMAPPED = "finding-kind-unmapped"
ISSUE_FINDING_CATEGORY_UNEXPECTED = "finding-category-unexpected"
ISSUE_VALIDATION_OUTCOME_UNREADABLE = "validation-outcome-unreadable"

#: Every code `map_result` can produce.
MAPPING_ISSUES = frozenset(
    {
        ISSUE_RESULTS_UNREADABLE,
        ISSUE_TEST_CASE_UNREADABLE,
        ISSUE_FINDING_UNREADABLE,
        ISSUE_FINDING_ID_MISSING,
        ISSUE_FINDING_ID_DUPLICATE,
        ISSUE_FINDING_KIND_UNMAPPED,
        ISSUE_FINDING_CATEGORY_UNEXPECTED,
        ISSUE_VALIDATION_OUTCOME_UNREADABLE,
    }
)

#: Stands in for the id of a finding that carries none, so that it is still named.
UNIDENTIFIED_FINDING_LABEL = "results[{index}]"

#: The end of the sentence the oracle writes for a `validation-not-clean`, which is the only place a
#: result document states the outcome. Anchored at the **end**: the sentence opens with the document
#: key, a file name the assessed party may have chosen, and an unanchored search would let a file
#: named after the `blocked` sentence excuse an `invalid` document.
_OUTCOME_SENTENCE = re.compile(
    r": the schema-validation record reports outcome "
    r"(?:'(?P<blocked>blocked)' \(reason: [a-z-]+\)|'(?P<invalid>invalid)' \(violations: [0-9]+\))"
    r", so the document's validity is not established\.\Z"
)


@dataclass(frozen=True)
class MappingIssue:
    """One thing that could not be read: a member of `MAPPING_ISSUES`, and where."""

    code: str
    location: str


@dataclass(frozen=True)
class MappedResult:
    """One comparison result with its findings attributed.

    `findings` keeps the result document's own `{kind, finding}` entries in emission order: the kind
    has no home inside a finding, whose schema is closed. Each `finding` is a copy with
    `criterion_refs` and `gate_refs` set. `unattributed` holds the ids that reached no criterion,
    and `by_criterion` the ids that reached each one that was reached.

    `by_criterion` splits three ways. `artifact_findings` count **against the artifact**, and
    `assessability_findings` limit what can be concluded. In neither is a `blocked`
    `validation-not-clean`: no validator ran, which lowers the evidence's strength and says nothing
    against the document. An `invalid` one counts against it, and so does one whose outcome cannot
    be read, since only a stated `blocked` excuses.

    `against_artifact` is `artifact_findings` without the criteria: each finding once, in emission
    order. The verdict rules ask per criterion, the checkpoint rule asks about any.
    """

    findings: tuple[dict[str, Any], ...]
    unattributed: tuple[str, ...]
    by_criterion: dict[str, tuple[str, ...]]
    artifact_findings: dict[str, tuple[str, ...]]
    assessability_findings: dict[str, tuple[str, ...]]
    against_artifact: tuple[str, ...]
    issues: tuple[MappingIssue, ...]


def _text(value) -> Optional[str]:
    """`value` if it is a non-empty string, else `None`."""
    return value if isinstance(value, str) and value else None


def _ids(value) -> frozenset:
    """The ids `value` lists. A bare string is not a list of its characters."""
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(entry for entry in value if _text(entry) is not None)


def _is_id_list(value) -> bool:
    return isinstance(value, (list, tuple)) and all(_text(entry) is not None for entry in value)


def _is_assessability(entry) -> bool:
    """Whether an entry is about what can be concluded rather than about the artifact.

    Kind and category must agree. An entry whose category was edited to `assessability`, or to
    something unknown, stays an artifact finding: the milder reading is never the default.
    """
    return (
        entry["kind"] == KIND_UNMAPPED_CANONICAL_ID
        and entry["finding"].get("finding_category") == CATEGORY_ASSESSABILITY
    )


def validation_outcome(entry) -> Optional[str]:
    """`invalid` or `blocked` for a `validation-not-clean` entry; `None` for any other kind and for
    a description that does not end in the oracle's sentence."""
    if not isinstance(entry, Mapping) or entry.get("kind") != KIND_VALIDATION_NOT_CLEAN:
        return None
    finding = entry.get("finding")
    description = _text(finding.get("description")) if isinstance(finding, Mapping) else None
    found = _OUTCOME_SENTENCE.search(description) if description is not None else None
    if found is None:
        return None
    return found["blocked"] or found["invalid"]


def map_result(result, *, test_case, mapping) -> MappedResult:
    """Attribute every finding of one `architecture-comparison-result` document.

    `test_case` is the bound test case, `mapping` what `catalog_loader.load_finding_mapping()`
    returned. Refs already on a finding are replaced: the comparator writes none, so any found there
    are somebody else's claim.
    """
    issues: list[MappingIssue] = []

    case = test_case if isinstance(test_case, Mapping) else {}
    # `gates` is optional in `test-case.schema.json`; `criteria` is not.
    if not _is_id_list(case.get("criteria")):
        issues.append(MappingIssue(ISSUE_TEST_CASE_UNREADABLE, "test_case.criteria"))
    if "gates" in case and not _is_id_list(case["gates"]):
        issues.append(MappingIssue(ISSUE_TEST_CASE_UNREADABLE, "test_case.gates"))
    case_criteria, case_gates = _ids(case.get("criteria")), _ids(case.get("gates"))
    rows = mapping if isinstance(mapping, Mapping) else {}

    entries = result.get("results") if isinstance(result, Mapping) else None
    if not isinstance(entries, (list, tuple)):
        issues.append(MappingIssue(ISSUE_RESULTS_UNREADABLE, "results"))
        entries = ()

    findings: list[dict[str, Any]] = []
    unattributed: list[str] = []
    by_criterion: dict[str, list[str]] = {}
    artifact: dict[str, list[str]] = {}
    assessability: dict[str, list[str]] = {}
    against_artifact: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        location = UNIDENTIFIED_FINDING_LABEL.format(index=index)
        source = entry.get("finding") if isinstance(entry, Mapping) else None
        if not isinstance(source, Mapping):
            issues.append(MappingIssue(ISSUE_FINDING_UNREADABLE, location))
            continue

        kind = _text(entry.get("kind"))
        row = rows.get(kind) if kind is not None else None
        if not isinstance(row, Mapping):
            issues.append(MappingIssue(ISSUE_FINDING_KIND_UNMAPPED, location))
            row = {}
        criterion_refs = sorted(_ids(row.get("criterion_ids")) & case_criteria)
        gate_refs = sorted(_ids(row.get("gate_ids")) & case_gates)
        # One level deep: a recursive copy of untrusted nesting could exhaust the stack.
        mapped = {
            "kind": kind,
            "finding": {**source, "criterion_refs": criterion_refs, "gate_refs": gate_refs},
        }
        findings.append(mapped)

        expected_category = (
            CATEGORY_ASSESSABILITY if kind == KIND_UNMAPPED_CANONICAL_ID else CATEGORY_ARTIFACT
        )
        if source.get("finding_category") != expected_category:
            issues.append(MappingIssue(ISSUE_FINDING_CATEGORY_UNEXPECTED, location))
        outcome = validation_outcome(mapped)
        if kind == KIND_VALIDATION_NOT_CLEAN and outcome is None:
            issues.append(MappingIssue(ISSUE_VALIDATION_OUTCOME_UNREADABLE, location))

        finding_id = _text(source.get("id"))
        if finding_id is None:
            issues.append(MappingIssue(ISSUE_FINDING_ID_MISSING, location))
            finding_id = location
        elif finding_id in seen:
            issues.append(MappingIssue(ISSUE_FINDING_ID_DUPLICATE, location))
        seen.add(finding_id)

        selections = [by_criterion]
        if _is_assessability(mapped):
            selections.append(assessability)
        elif outcome != OUTCOME_BLOCKED:
            selections.append(artifact)
            if criterion_refs:
                against_artifact.append(finding_id)
        if not criterion_refs:
            unattributed.append(finding_id)
        for criterion_id in criterion_refs:
            for selection in selections:
                selection.setdefault(criterion_id, []).append(finding_id)

    def ordered(selection: dict[str, list[str]]) -> dict[str, tuple[str, ...]]:
        return {key: tuple(selection[key]) for key in sorted(selection)}

    return MappedResult(
        findings=tuple(findings),
        unattributed=tuple(unattributed),
        by_criterion=ordered(by_criterion),
        artifact_findings=ordered(artifact),
        assessability_findings=ordered(assessability),
        against_artifact=tuple(against_artifact),
        issues=tuple(issues),
    )
