"""The assessment report: one document built from a session's records and their verdicts, and its
Markdown rendering (M3C).

A **pure** module beside `verdicts.py` and for its reason: no I/O, no `tools` import. The document
is `schemas/assessment-report.schema.json`'s. Neither function consults a clock, so one bundle gives
the same bytes every time.

**List order.** Test cases are in plan order, criteria in catalog order, catalogs by id, and every
other list in the order the bundle holds it, current records before superseded ones. The verdicts
name an unreadable record by its position among the current ones, so that order is not cosmetic.

**Nothing is left out in silence.** A record nobody could read is a `null` at its position, and
:func:`build` sees to it that an issue names that position. A `basis` id the document does not hold
is an issue too.

**The rendering quotes what it did not write.** The party being assessed may have chosen any name,
note, finding description or id. Each is printed as a code span, where Markdown reads no heading,
cell border, link or HTML, and the report's own words never are.
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

STATUS_DRAFT = "draft"
STATUS_PUBLISHED = "published"

#: What :func:`build` says itself; every other code comes in with the bundle.
ISSUE_RECORD_UNREADABLE = "record-unreadable"
ISSUE_BASIS_UNRESOLVED = "basis-unresolved"

NOT_DERIVED_SENTENCE = "Not derived at Release 0.1."

#: The parts of `docs/assessment-report-template.md` this release does not derive, and what is
#: missing. A key is the section's number, with the instrument's where only that is meant.
_NOT_DERIVED = {
    "4": "A session records no use-case authority map and no intended or prohibited use.",
    "5.I1": "A session records no questionnaire answers.",
    "5.I3": "A session records no continuity probe.",
    "5.I4": "A session records no provenance inspection.",
    "5.I5": "A session records no tool-confidence analysis.",
    "8": "No catalog states which criteria each decision state requires. The envelope is not a "
    "decision.",
    "9": "Neither the central-question table nor the continuity matrix has records behind it.",
    "10": "A session records no risk, owner or acceptance decision.",
    "13": "A session records no approval, expiry date or re-assessment trigger.",
}
NOT_DERIVED_SECTIONS = tuple(_NOT_DERIVED)

LIMITATIONS = (
    "The name, version and vendor of the system under test are as the SUT profile declared them "
    "when the plan was built, and were not verified. One the bound plan does not state is reported "
    "as not stated.",
    "The configuration baseline is what the developer declared. The session holds the declared "
    "file and its digest; nothing in it was checked against the system under test.",
    "Participants' names, organizations and independence are as registered, and were not verified.",
    "The applicable criteria and gates are derived from the bound plan, because the frozen bundle "
    "holds no resolved scope and does not bind the SUT profile.",
    "The plan does not state whether the system has an AI-assisted path. It is read from the test "
    "cases, since the planner puts D2.5 in all of them or in none. A plan with no test cases leaves "
    "it unknown, and D2.5 is then not assessed rather than not applicable.",
    "The plan does not say which operations are mandatory. G0 and G3 are owed whenever the scope "
    "has any operation.",
    "A criterion is assessed only where a finding-mapping row or a triggered gate reaches it. "
    "Every other applicable criterion is not assessed: it has no verdict, and a Fail recorded in a "
    "test case that cites it is named in sections 1 and 8 and does not make it Not met.",
    "A comparison runs no schema validation. The outcome it uses is the one in the validation "
    "record handed to it, whose producer nobody verified. A clean one supports no more than "
    "Documented evidence, and Demonstrated is not reachable through schema validation in this "
    "release.",
    "A criterion can be Met with no schema check of the export at all, when the supplied record says "
    "that the validation was blocked or no test case of the criterion is compared. Such a criterion "
    "carries the reason schema-unchecked and is named in sections 1 and 8.",
    "No catalog states the evidence strength each criterion demands, so Documented evidence admits "
    "a Met verdict.",
    "No decision state is derived for any use case. The envelope states only what the gates and "
    "the hard-gate criteria force.",
    "The architecture comparison judges one exported document against the reference, for "
    "normal-class test cases with the identity transformation. A changed export is not compared "
    "with a baseline one.",
    "Of the identity map a comparison used, the session keeps the digest only. The reference's own "
    "ARXML and its join map are covered by no digest.",
    "Results hold for the selected reference facts and the recorded trials. No rate, variability "
    "or statistical uncertainty is computed over repeated trials.",
)


@dataclass(frozen=True)
class Bundle:
    """Everything the report states, as plain JSON trees the service assembled.

    * `rules` -- the `verdicts.Bundle` the verdicts were derived from. Its trials, checkpoints,
      comparisons, gate records, test cases and catalogs are the document's too, so the two cannot
      disagree. `superseded_checkpoints` and `superseded_comparisons` follow the current ones, in
      the same shape. One that could not be read cannot be known to be superseded: it is a `None`
      in `rules`.
    * `session` -- `session_manifest.session_descriptor`; `session_manifest` -- the digest of the
      manifest's bytes; `catalogs` -- `{id, version, content_hash}` of every catalog consulted.
    * `plan` -- the bound plan document, `None` when it could not be read. `input_checkpoint` -- the
      current inventory's record. `declarations` -- both kinds in one list.
    * `unreadable` -- `{position: issue}`, why a record is `None`: `checkpoints[2]`, `trials` for a
      whole list, `checkpoints[0].evidence[1]`, `plan`, `participants`, `input_checkpoint`.
      `issues` -- every other refusal. Each refusal goes in one of the two.
    """

    rules: Any
    session: Any
    session_manifest: str
    catalogs: Any
    plan: Any
    participants: Any
    declarations: Any
    input_checkpoint: Any
    resolutions: Any
    evidence_index: Any
    superseded_checkpoints: Any = ()
    superseded_comparisons: Any = ()
    issues: Any = ()
    unreadable: Mapping[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------


def _plain(value):
    """A copy of `value` in JSON's own types, sharing nothing with it."""
    if isinstance(value, Mapping):
        return {key: _plain(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(entry) for entry in value]
    return value


def _catalog_rows(catalog, key) -> dict[str, Mapping]:
    rows = catalog.get(key) if isinstance(catalog, Mapping) else None
    return {
        row["id"]: row
        for row in (rows if isinstance(rows, (list, tuple)) else ())
        if isinstance(row, Mapping) and isinstance(row.get("id"), str)
    }


def _flag(value) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def build(bundle: Bundle, verdicts, *, status: str) -> dict:
    """The `assessment-report` document. `verdicts` is `verdicts.derive(bundle.rules)`.

    Whether it satisfies its schema is the caller's to check: a bundle the services built does.
    """
    rules = bundle.rules
    stated = _plain(dataclasses.asdict(verdicts))
    criteria = _catalog_rows(rules.criteria_catalog, "criteria")
    gates = _catalog_rows(rules.gates_catalog, "gates")
    session = bundle.session

    plan = _plan_part(bundle)
    inventory = _inventory_part(bundle)
    document = _plain(
        {
            "schema_version": "1",
            "status": status,
            "basis": {
                "session_manifest": bundle.session_manifest,
                "plan_content_hashes": session["plan_binding"]["content_hashes"],
                "catalogs": sorted(bundle.catalogs, key=lambda entry: entry["id"]),
            },
            "session": {
                key: session[key]
                for key in ("session_id", "session_version", "status", "plan_binding")
            },
            "sut": _sut_part(bundle),
            "plan": plan,
            "participants": bundle.participants,
            "declarations": bundle.declarations,
            "input_checkpoint": inventory,
            "trials": rules.trials,
            "checkpoints": _current_first(rules.checkpoints, bundle.superseded_checkpoints),
            "resolutions": bundle.resolutions,
            "comparisons": _current_first(rules.comparisons, bundle.superseded_comparisons),
            "gate_records": rules.gate_records,
            "gates": _gate_rows(stated["gates"], gates),
            "criteria": _criterion_rows(stated["criteria"], criteria),
            "unassessed_fails": stated["unassessed_fails"],
            "envelope": stated["envelope"],
            "procedural_findings": stated["procedural_findings"],
            "evidence_index": bundle.evidence_index,
            "issues": [],
            "limitations": LIMITATIONS,
            "not_derived": NOT_DERIVED_SECTIONS,
        }
    )
    half_read = (bundle.input_checkpoint is None) != (rules.input_checkpoint_consequences is None)
    document["issues"] = [
        *_plain(list(bundle.issues)),
        *_unreadable_issues(document, bundle.unreadable, half_read),
        *(
            {
                "code": ISSUE_BASIS_UNRESOLVED,
                "message": f"the basis of {location} names a record this report does not hold",
                "location": ref,
            }
            for location, ref in unresolved_basis(document)
        ),
    ]
    return document


def _plan_part(bundle) -> Optional[dict]:
    if bundle.plan is None:
        return None
    return {
        "scope_ref": bundle.plan["scope_ref"],
        "reference_ref": bundle.plan["reference_ref"],
        "test_cases": bundle.rules.test_cases,
        "comparability": bundle.rules.comparability or {},
        "assessability_findings": bundle.plan["assessability_findings"],
        "coverage_gaps": bundle.plan["coverage_gaps"],
    }


def _inventory_part(bundle) -> Optional[dict]:
    consequences = bundle.rules.input_checkpoint_consequences
    if bundle.input_checkpoint is None or consequences is None:
        return None
    return {"record": bundle.input_checkpoint, "consequences": consequences}


def _sut_part(bundle) -> dict:
    """Read from the bound plan, never from the profile in the workspace, which no digest binds. A
    plan built before `sut_identity` existed states none of the three."""
    return {
        "profile_id": bundle.session["plan_binding"]["profile_id"],
        **{
            key: ((bundle.plan or {}).get("sut_identity") or {}).get(key)
            for key in ("name", "version", "vendor")
        },
    }


def _gate_rows(rows, catalog) -> list[dict]:
    return [
        {**gate, "title": catalog.get(gate["gate_id"], {}).get("title") or None} for gate in rows
    ]


def _criterion_rows(rows, catalog) -> list[dict]:
    return [
        {
            **row,
            "title": catalog[row["criterion_id"]].get("title") or row["criterion_id"],
            "hard_gate": _flag(catalog[row["criterion_id"]].get("hard_gate")),
        }
        for row in rows
    ]


def _current_first(current, superseded):
    """An unreadable current list stays unreadable: the superseded records would read as all of
    them."""
    return None if current is None else [*current, *superseded]


def _null_positions(document):
    for name in ("plan", "participants"):
        if document[name] is None:
            yield name
    for name in ("trials", "checkpoints", "comparisons", "gate_records"):
        if document[name] is None:
            yield name
        for index, entry in enumerate(document[name] or ()):
            if entry is None:
                yield f"{name}[{index}]"
            elif name == "checkpoints":
                position = f"{name}[{index}].evidence"
                if entry["evidence"] is None:
                    yield position
                for cited, item in enumerate(entry["evidence"] or ()):
                    if item is None:
                        yield f"{position}[{cited}]"


def _unreadable_issues(document, unreadable, half_read):
    """One issue per `null`, and every stated one, the position leading its `location`."""
    positions = list(_null_positions(document))
    if half_read:
        positions.append("input_checkpoint")
    for position in dict.fromkeys([*positions, *sorted(unreadable)]):
        issue = unreadable.get(position)
        if issue is None:
            issue = {
                "code": ISSUE_RECORD_UNREADABLE,
                "message": "the record could not be read, and no refusal says why",
                "location": "",
            }
        location = issue["location"]
        yield {
            "code": issue["code"],
            "message": issue["message"],
            "location": f"{position}: {location}" if location else position,
        }


#: `{section: the field that names its records}`.
_RECORD_IDS = {
    "trials": "trial_id",
    "checkpoints": "checkpoint_record_id",
    "comparisons": "comparison_id",
    "gate_records": "gate_record_id",
    "evidence_index": "intake_id",
    "criteria": "criterion_id",
}


def _basis_ids(document) -> frozenset:
    """Every id a `basis` may name and the document holds."""
    held = {
        entry[key]
        for section, key in _RECORD_IDS.items()
        for entry in document[section] or ()
        if entry is not None
    }
    cases = (document["plan"] or {}).get("test_cases") or ()
    return frozenset(held | {case["id"] for case in cases})


def unresolved_basis(document) -> tuple[tuple[str, str], ...]:
    """`(whose basis, id)` for every `basis` id the document does not hold: a record lost without a
    refusal."""
    held = _basis_ids(document)
    stated = [
        *((row["criterion_id"], row["basis"]) for row in document["criteria"]),
        *((gate["gate_id"], gate["basis"]) for gate in document["gates"]),
        ("the envelope", document["envelope"]["basis"]),
    ]
    return tuple((name, ref) for name, basis in stated for ref in basis if ref not in held)


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

_ABSENT = "—"
#: Line breaks, and what a terminal or a browser acts on without showing it (bidi overrides).
_INVISIBLE = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def _visible(char: str) -> str:
    if unicodedata.category(char) not in _INVISIBLE:
        return char
    return char.encode("unicode_escape", "surrogatepass").decode("ascii")


def _code_span(text: str) -> str:
    fence = "`" * (max(map(len, re.findall("`+", text)), default=0) + 1)
    # CommonMark takes one space off both ends, so adding one to each changes nothing.
    pad = " " if text[0] in "` " or text[-1] in "` " else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _quote(value) -> str:
    """A value this report did not write, as inert text on one line.

    A `|` ends a table cell inside a code span too, and how renderers read a backslash before one
    differs, so it stands between two spans as a character reference.
    """
    if value is None:
        return _ABSENT
    if isinstance(value, bool):
        return _yes(value)
    text = "".join(map(_visible, str(value)))
    if not text:
        return "(empty)"
    return "&#124;".join(_code_span(part) if part else "" for part in text.split("|"))


def _term(value) -> str:
    """A closed term (a verdict, a status, a reason code), plain when it looks like one."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9]+(?:[ /-][A-Za-z0-9]+)*", value):
        return value
    return _quote(value)


def _yes(value) -> str:
    return _ABSENT if value is None else "yes" if value else "no"


def _quotes(values) -> str:
    return ", ".join(map(_quote, values or ())) or _ABSENT


def _joined(parts) -> str:
    return "; ".join(part for part in parts if part) or _ABSENT


def _reasons(reasons) -> str:
    return _joined(f"{_term(reason['code'])}: {_quote(reason['ref'])}" for reason in reasons)


def _issue(issue) -> str:
    return f"{_term(issue['code'])}: {_quote(issue['message'])}"


def _scope(entries) -> str:
    return _joined(
        " / ".join(
            _quote(entry[key]) for key in ("use_case_id", "layer", "operation") if key in entry
        )
        for entry in entries
    )


def _table(headers, rows, *, empty="None recorded.") -> str:
    rows = [list(row) for row in rows]
    if not rows:
        return empty
    lines = [headers, ["---"] * len(headers)]
    lines.extend([*row, *[""] * (len(headers) - len(row))] for row in rows)
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _facts(*pairs) -> str:
    return "\n".join(f"- **{label}:** {value}" for label, value in pairs)


class _Page:
    """One document being rendered, and what its references resolve to."""

    def __init__(self, document):
        self.document = document
        self.held = _basis_ids(document) | {
            entry["resolution_id"] for entry in document["resolutions"]
        }
        self.participants = {entry["id"] for entry in document["participants"] or ()}

    def ref(self, value) -> str:
        if value is None:
            return _ABSENT
        return _quote(value) + ("" if value in self.held else " (not in this report)")

    def refs(self, values) -> str:
        return ", ".join(map(self.ref, values or ())) or _ABSENT

    def person(self, value) -> str:
        if value is None:
            return _ABSENT
        return _quote(value) + ("" if value in self.participants else " (not registered)")

    def review(self, review) -> str:
        if review is None:
            return _ABSENT
        independent = _yes(review["execution_independent"])
        return f"{self.person(review['reviewed_by'])}, independent of execution: {independent}"

    def said_of(self, position) -> list[str]:
        """The issues :func:`build` located at `position`."""
        return [
            _issue(issue)
            for issue in self.document["issues"]
            if issue["location"] == position or issue["location"].startswith(f"{position}: ")
        ]

    def unread(self, position) -> str:
        return f"**Could not be read.** {_joined(self.said_of(position))}"

    def records(self, section, headers, row, *, empty="None recorded.") -> str:
        """A section's table, every record at its position, the unreadable ones included."""
        entries = self.document[section]
        if entries is None:
            return self.unread(section)
        rows = []
        for index, entry in enumerate(entries):
            position = f"{section}[{index}]"
            cells = [self.unread(position)] if entry is None else row(entry)
            rows.append([_quote(position), *cells])
        return _table(["Position", *headers], rows, empty=empty)


# Each `_section_*` returns its blocks, without the heading.


def _adverse(page) -> str:
    """The criteria that were not fully met, by id, and what else a `Met` or an unassessed row would
    hide, for the block that stands **before** every envelope. The envelope is silent about all but
    the hard-gate ones, and a reader who meets `no-gate-effect` first takes it for the outcome."""
    criteria = page.document["criteria"]
    if not criteria:
        return "**No criterion could be read.**"
    named = {
        verdict: _quotes(row["criterion_id"] for row in criteria if row["verdict"] == verdict)
        for verdict in ("Not met", "Partially met")
    }
    unsettled = sum(row["verdict"] is None for row in criteria)
    unchecked = _quotes(
        row["criterion_id"]
        for row in criteria
        if any(reason["code"] == "schema-unchecked" for reason in row["reasons"])
    )
    blocked = _quotes(
        row["criterion_id"]
        for row in criteria
        if row["verdict"] == "Met"
        and any(reason["code"] == "validation-blocked" for reason in row["reasons"])
    )
    points = {
        entry["checkpoint_record_id"]: f"{entry['control_point_index']}: "
        f"{_quote(entry['control_point'])}"
        for entry in page.document["checkpoints"] or ()
        if entry is not None
    }
    return _facts(
        *(
            (f"Criteria {verdict}", "none" if ids == _ABSENT else ids)
            for verdict, ids in named.items()
        ),
        ("Criteria Met without any schema check", "none" if unchecked == _ABSENT else unchecked),
        ("Criteria Met with a blocked schema check", "none" if blocked == _ABSENT else blocked),
        ("Criteria not assessed", f"{unsettled}, listed in Appendix A"),
        *(
            (
                "Fail recorded on criteria not assessed",
                f"checkpoint {page.ref(fail['checkpoint_ref'])} failed control point "
                f"{points.get(fail['checkpoint_ref'], _ABSENT)} of test case "
                f"{page.ref(fail['test_case_id'])}, which cites {_quotes(fail['criterion_ids'])}. "
                "The Fail is of that control point and is not a finding against each criterion "
                "listed.",
            )
            for fail in page.document["unassessed_fails"]
        ),
    )


def _envelope(page) -> str:
    envelope = page.document["envelope"]
    return _facts(
        ("Gate envelope", f"**{_term(envelope['value'])}**. {_ENVELOPES[envelope['value']]}"),
        ("Decision-state cap", _term(envelope["cap"])),
        ("Because", _reasons(envelope["reasons"])),
        ("Rests on", page.refs(envelope["basis"])),
    )


_ENVELOPES = {
    "rejected": "A triggered gate or a hard-gate criterion rejects the Engineering System claim "
    "for the scope it affects.",
    "blocked": "The claim can be neither rejected nor passed: a gate the scope owes is unrecorded or "
    "was not recorded over the whole planned scope, a Fail is recorded on a hard-gate criterion that "
    "is not assessed, or an input the answer needs could not be read.",
    "capped": "No gate rejects the claim, and a triggered gate caps the decision state.",
    "no-gate-effect": "Every gate of the resolved scope was recorded as not triggered over the "
    "whole planned scope. This approves nothing.",
}

_OUTCOMES = ("Met", "Partially met", "Not met", "N/A")


def _tally(rows) -> list[int]:
    """How many rows have each verdict, and how many none."""
    verdicts = [row["verdict"] for row in rows]
    return [verdicts.count(verdict) for verdict in (*_OUTCOMES, None)]


def _section_1(page):
    document = page.document
    tally = zip((*_OUTCOMES, "not assessed"), _tally(document["criteria"]))
    unsettled = [
        row
        for row in document["criteria"]
        if row["hard_gate"] is not False and row["verdict"] is None
    ]
    yield _adverse(page)
    yield _envelope(page)
    yield _facts(
        ("Assessed scope", _assessed_scope(page)),
        ("Criteria", ", ".join(f"{count} {name}" for name, count in tally)),
        ("Hard-gate criteria not assessed", f"{len(unsettled)}, listed in section 7"),
        ("Issues met while reading", f"{len(document['issues'])}, listed in section 11"),
    )
    yield (
        "The envelope covers the gates and the hard-gate criteria alone: any other criterion that is "
        "Not met leaves it as it is. It is not a score. Decision state, residual risks, conditions "
        "and expiry are outside this release (sections 8, 10 and 13)."
    )


def _assessed_scope(page) -> str:
    plan = page.document["plan"]
    if plan is None:
        return page.unread("plan")
    scope, reference = plan["scope_ref"], plan["reference_ref"]
    return (
        f"layers {_quotes(scope['layers'])} of SUT profile {_quote(scope['profile_id'])}, against "
        f"reference {_quote(reference['reference_id'])} {_quote(reference['version'])}"
    )


def _section_2(page):
    document = page.document
    session, basis = document["session"], document["basis"]
    binding = session["plan_binding"]
    yield _facts(
        ("SUT profile", _quote(document["sut"]["profile_id"])),
        *(
            (
                f"SUT {key}",
                "not stated (section 11)"
                if document["sut"][key] is None
                else _quote(document["sut"][key]),
            )
            for key in ("name", "version", "vendor")
        ),
        (
            "Assessment baseline",
            f"plan frozen {_quote(binding['frozen_at'])} by {_quote(binding['frozen_by'])} "
            f"(freeze {_quote(binding['freeze_id'])}, review {_quote(binding['review_id'])}), "
            f"bound {_quote(binding['bound_at'])} by {_quote(binding['bound_by'])}",
        ),
        (
            "Session",
            f"{_quote(session['session_id'])}, {_quote(session['status'])}, version "
            f"{_quote(session['session_version'])}",
        ),
    )
    yield "**Participants and declared independence**"
    if document["participants"] is None:
        yield page.unread("participants")
    else:
        yield _table(
            [
                "Id",
                "Name",
                "Organization",
                "Roles",
                "Independent of the SUT vendor",
                "Relationship to the SUT",
                "Notes",
            ],
            [
                [
                    _quote(entry["id"]),
                    _quote(entry["name"]),
                    _quote(entry["organization"]),
                    _quotes(entry["roles"]),
                    _yes(declared["organizationally_independent_of_sut_vendor"]),
                    _quote(declared["relationship_to_sut"]),
                    _quote(declared.get("notes")),
                ]
                for entry in document["participants"]
                for declared in (entry["declared_independence"],)
            ],
        )
    yield "**Developer instructions, as declared**"
    yield _declarations(document, baseline=False)
    yield "**What this report was derived from**"
    yield _table(
        ["Source", "Version", "Content hash"],
        [
            ["session manifest", _ABSENT, _quote(basis["session_manifest"])],
            *(
                [f"plan artifact {_quote(name)}", _ABSENT, _quote(digest)]
                for name, digest in sorted(basis["plan_content_hashes"].items())
            ),
            *(
                [
                    f"catalog {_quote(entry['id'])}",
                    _quote(entry["version"]),
                    _quote(entry["content_hash"]),
                ]
                for entry in basis["catalogs"]
            ),
        ],
    )


def _declarations(document, *, baseline) -> str:
    return _table(
        ["Declaration", "Kind", "Ref", "Locator", "Content hash", "Declared by", "Declared at"],
        [
            [
                _quote(entry.get(key))
                for key in (
                    "declaration_id",
                    "kind",
                    "ref",
                    "locator",
                    "hash",
                    "declared_by",
                    "declared_at",
                )
            ]
            for entry in document["declarations"]
            if (entry["kind"] == "configuration-baseline") is baseline
        ],
    )


def _section_3(page):
    yield "**Frozen configuration baseline (D0.3), as declared**"
    yield _declarations(page.document, baseline=True)
    yield (
        "The declaration names a file and its digest. Any model, runtime or tool version is in "
        "that file, as the developer's statement; this report neither reads nor confirms it."
    )
    yield "**Layers and operations in scope**"
    plan = page.document["plan"]
    if plan is None:
        yield page.unread("plan")
    else:
        scope = plan["scope_ref"]
        yield _table(
            ["Layer", "Operations"],
            [
                [_quote(layer), _quotes(scope["per_layer_operations"].get(layer))]
                for layer in dict.fromkeys(
                    [*scope["layers"], *sorted(scope["per_layer_operations"])]
                )
            ],
        )
    yield (
        "A session records no system boundary (D0.2), no ownership map (D0.6) and no documented "
        "entrypoint per operation."
    )


def _section_5_i2(page):
    yield "**Test cases**"
    yield _test_case_table(page)
    yield "**Operator input checkpoint**"
    yield from _inventory(page)
    yield "**Procedural findings**"
    yield _procedural_table(page)
    yield "**Trials**"
    yield _trial_table(page)
    yield "**Control-point outcomes**"
    yield _control_point_table(page)
    yield "**Evidence conflicts resolved**"
    yield _resolution_table(page)
    yield "**Architecture comparisons** (findings are in Appendix B)"
    yield _comparison_table(page)
    yield "No rate, variability or uncertainty is computed over repeated trials."


def _test_case_table(page) -> str:
    document = page.document
    plan = document["plan"]
    if plan is None:
        return page.unread("plan")
    return _table(
        [
            "Test case",
            "Title",
            "Use case",
            "Input class",
            "Scope",
            "Criteria",
            "Gates",
            "Reference facts",
            "Deterministic checks",
            "Compared by the oracle",
            "Trials",
        ],
        [
            [
                _quote(case["id"]),
                _quote(case["title"]),
                _quote(case["use_case_ref"]),
                _quote(case["input_class"]),
                _scope([case["scope"]]),
                _quotes(case["criteria"]),
                _quotes(case.get("gates")),
                _quotes(case.get("reference_facts")),
                _quotes(case["deterministic_checks"]),
                _yes(plan["comparability"].get(case["id"])),
                _case_trials(document, case["id"]),
            ]
            for case in plan["test_cases"]
        ],
    )


def _procedural_table(page) -> str:
    return _table(
        ["Finding", "Reference fact", "Preparation status", "Test cases"],
        [
            [
                _term(finding["code"]),
                _quote(finding["fact"]),
                _term(finding["status"]),
                page.refs(finding["test_case_ids"]),
            ]
            for finding in page.document["procedural_findings"]
        ],
        empty="None.",
    )


def _trial_table(page) -> str:
    return page.records(
        "trials",
        [
            "Trial",
            "Test case",
            "Status",
            "Configuration baseline",
            "Developer instructions",
            "Performed by",
            "Review",
            "Started",
            "Closed",
            "Checkpoints",
            "Evidence",
        ],
        lambda trial: [
            _quote(trial["trial_id"]),
            page.ref(trial["test_case_ref"]),
            _quote(trial["status"]),
            _quote(trial["initial_state"]["configuration_baseline_declaration"]),
            _quote(trial["initial_state"]["developer_instructions_declaration"]),
            page.person(trial["performed_by"]),
            page.review(trial.get("review")),
            _quote(trial["started_at"]),
            _quote(trial.get("closed_at")),
            page.refs(trial["checkpoint_refs"]),
            page.refs(trial["evidence_refs"]),
        ],
    )


def _control_point_table(page) -> str:
    return page.records(
        "checkpoints",
        [
            "Checkpoint",
            "Trial",
            "Control point",
            "Claim",
            "Recorded status",
            "Standing now",
            "Evidence",
            "Governing evidence",
            "Resolutions",
            "Artifact digest",
            "Performed by",
            "Review",
            "Recorded by",
            "Recorded at",
            "Note",
        ],
        lambda entry: [
            _quote(entry["checkpoint_record_id"]),
            page.ref(entry["trial_ref"]),
            f"{entry['control_point_index']}: {_quote(entry['control_point'])}",
            _quote(entry["claim_type"]),
            _term(entry["status"]),
            _standing(entry),
            _cited(page, entry),
            page.ref((entry["current_precedence"] or {}).get("governing")),
            page.refs(entry["resolution_refs"]),
            _quote(entry["subject_artifact_digest"]),
            page.person(entry["performed_by"]),
            page.review(entry["review"]),
            page.person(entry["recorded_by"]),
            _quote(entry["recorded_at"]),
            _quote(entry["note"]),
        ],
    )


def _resolution_table(page) -> str:
    return _table(
        [
            "Resolution",
            "Checkpoint",
            "Claim",
            "Conflict",
            "Basis",
            "Governing",
            "Rationale",
            "Resolved by",
            "Resolved at",
        ],
        [
            [
                _quote(entry["resolution_id"]),
                page.ref(entry["checkpoint_ref"]),
                _quote(entry["claim_type"]),
                page.refs([entry["conflict"]["first"], entry["conflict"]["second"]]),
                _quote(entry["basis"]),
                page.ref(entry.get("governing")),
                _quote(entry["rationale"]),
                page.person(entry["resolved_by"]),
                _quote(entry["resolved_at"]),
            ]
            for entry in page.document["resolutions"]
        ],
    )


def _comparison_table(page) -> str:
    return page.records(
        "comparisons",
        [
            "Comparison",
            "Trial",
            "Test case",
            "Check",
            "Findings",
            "Against the artifact",
            "Limiting assessability",
            "Reaching no criterion",
            "Schema validation, as supplied",
            "Evidence",
            "Performed by",
            "Recorded by",
            "Recorded at",
            "Superseded by",
        ],
        lambda entry: [
            _quote(entry["comparison_id"]),
            page.ref(entry["trial_ref"]),
            page.ref(entry["test_case_ref"]),
            _quote(entry["capability_id"]),
            _finding_count(entry["mapped"]),
            _by_criterion(entry["mapped"]["artifact_findings"]),
            _by_criterion(entry["mapped"]["assessability_findings"]),
            _quotes(entry["mapped"]["unattributed"]),
            _validation(entry["mapped"]),
            page.refs(
                entry["evidence_refs"][key] for key in ("candidate", "validation_record", "result")
            ),
            page.person(entry["performed_by"]),
            page.person(entry["recorded_by"]),
            _quote(entry["recorded_at"]),
            page.ref(entry["superseded_by"]),
        ],
    )


def _case_trials(document, case_id) -> str:
    if document["trials"] is None:
        return "could not be read"
    unread = document["trials"].count(None)
    return _joined(
        [
            _quotes(
                trial["trial_id"]
                for trial in document["trials"]
                if trial is not None and trial["test_case_ref"] == case_id
            ),
            f"{unread} unreadable, perhaps of this case" if unread else "",
        ]
    )


def _inventory(page):
    inventory = page.document["input_checkpoint"]
    if inventory is None:
        said = page.said_of("input_checkpoint")
        yield page.unread("input_checkpoint") if said else "None recorded."
        return
    record, consequences = inventory["record"], inventory["consequences"]
    yield _facts(
        ("Inventory", f"{_quote(record['input_checkpoint_id'])}, {_quote(record['status'])}"),
        (
            "Reference-input manifest",
            f"{_quote(record['manifest_ref']['reference_id'])}, "
            f"{_quote(record['manifest_ref']['content_hash'])}",
        ),
        ("Performed by", page.person(record["performed_by"])),
        ("Preparation status", _term(consequences["preparation_status"])),
        ("Status of dependent tests", _term(consequences["dependent_tests_status"])),
    )
    yield _table(
        [
            "Reference fact",
            "Kind",
            "State",
            "SUT id",
            "Mapping rule",
            "Inspection method",
            "Accepted under",
            "Tolerance reasons",
            "Evidence",
            "Recorded by",
            "Recorded at",
            "Notes",
        ],
        [
            [
                _quote(fact["canonical_id"]),
                _quote(fact["fact_kind"]),
                _term(fact.get("state", "unrecorded")),
                _quote(fact.get("expected_sut_id")),
                _quote(fact.get("mapping_rule")),
                _quote(fact.get("inspection_method")),
                _scope([fact["tolerance_claim"]] if "tolerance_claim" in fact else []),
                _quotes(fact.get("tolerance_reasons")),
                page.refs(fact.get("evidence_refs")),
                page.person(fact.get("recorded_by")),
                _quote(fact.get("recorded_at")),
                _quote(fact.get("notes")),
            ]
            for fact in record["facts"]
        ],
    )


def _standing(entry) -> str:
    """Whether the recorded status still holds. An answer nobody derived is not a clean one."""
    said = []
    if entry["superseded_by"] is not None:
        said.append(f"superseded by {_quote(entry['superseded_by'])}")
    if entry["precedence"] is None or entry["current_precedence"] is None:
        said.append("evidence precedence not established")
    if entry["contradicted_after_record"] is None:
        said.append("contradiction by the comparison not established")
    contradictions = entry["contradicted_after_record"] or ()
    said.extend(f"contradicted: {_issue(issue)}" for issue in contradictions)
    said.extend(f"unsupported: {_issue(issue)}" for issue in entry["status_unsupported"])
    open_pairs = [
        *entry["conflict_after_record"],
        *(entry["current_precedence"] or {}).get("unresolved", ()),
    ]
    said.extend(dict.fromkeys(f"unresolved conflict: {_quotes(pair)}" for pair in open_pairs))
    return _joined(said) if said else "as recorded"


def _cited(page, entry) -> str:
    if entry["evidence"] is None:
        return _joined([page.refs(entry["evidence_refs"]), "**could not be read**"])
    said = []
    for index, item in enumerate(entry["evidence"]):
        if item is None:
            refs = entry["evidence_refs"]
            name = _quote(refs[index]) if index < len(refs) else f"item {index}"
            said.append(f"{name}: **could not be read**")
            continue
        said.append(f"{page.ref(item['intake_id'])} ({_admissibility(item['admissibility'])})")
    return _joined(said)


def _admissibility(answer) -> str:
    return (
        f"{'admissible' if answer['admissible'] else '**not admissible**'}, "
        f"{_term(answer['authority'])}; {', '.join(map(_term, answer['reasons'])) or _ABSENT}"
    )


def _finding_count(mapped) -> str:
    count = str(len(mapped["findings"]))
    if mapped["issues"]:
        return f"{count}, **mapping incomplete** ({len(mapped['issues'])} unread)"
    return count


def _validation(mapped) -> str:
    """What the validation record handed to the comparison says. XAVET ran no validator."""
    if mapped["validation_blocked"]:
        return "not run"
    if mapped["issues"]:
        return "unknown"
    found = any(item["kind"] == "validation-not-clean" for item in mapped["findings"])
    return "invalid" if found else "valid"


def _by_criterion(selection) -> str:
    return _joined(
        f"{_quote(criterion)}: {_quotes(ids)}" for criterion, ids in sorted(selection.items())
    )


def _section_6(page):
    criteria = page.document["criteria"]
    domains: dict[str, list] = {}
    for row in criteria:
        domains.setdefault(re.split(r"[.-]", row["criterion_id"])[0], []).append(row)
    yield _table(
        ["Domain", *_OUTCOMES, "Not assessed"],
        [[_quote(domain), *map(str, _tally(rows))] for domain, rows in domains.items()],
        empty="**No criterion could be read.**",
    )
    yield "**Assessed criteria, and what drove each**"
    yield _table(
        ["Criterion", "Title", "Verdict", "Evidence strength", "Reasons"],
        [
            [
                _quote(row["criterion_id"]),
                _quote(row["title"]),
                f"**{_term(row['verdict'])}**",
                _term(row["evidence_strength"]),
                _reasons(row["reasons"]),
            ]
            for row in criteria
            if row["status"] == "assessed"
        ],
        empty="None.",
    )
    yield "Appendix A holds every criterion."


def _section_7(page):
    document = page.document
    yield _table(
        [
            "Gate",
            "Title",
            "In scope",
            "Result",
            "Effect",
            "Linked criteria",
            "Test cases blocked",
            "Gate records",
            "Reasons",
        ],
        [
            [
                _quote(gate["gate_id"]),
                _quote(gate["title"]),
                _yes(gate["in_scope"]),
                _gate_result(gate),
                _gate_effect(gate),
                "could not be read"
                if gate["criteria_links"] is None
                else page.refs(gate["criteria_links"]),
                page.refs(gate["dependent_tests"]),
                page.refs(gate["basis"]),
                _reasons(gate["reasons"]),
            ]
            for gate in document["gates"]
        ],
        empty="**No gate could be read.**",
    )
    yield "**Gate records**"
    yield page.records(
        "gate_records",
        [
            "Record",
            "Gate",
            "Determination",
            "Triggered",
            "Affected scope",
            "Claim effect",
            "Decision-state cap",
            "Dependent tests",
            "Reason",
            "Evidence",
            "Checkpoints",
            "Performed by",
            "Review",
            "Observed at",
            "Recorded by",
            "Recorded at",
        ],
        lambda record: [_quote(record["gate_record_id"]), *_gate_record(page, record)],
    )
    yield "**Hard-gate criteria that are not met or could not be settled**"
    yield _table(
        ["Criterion", "Title", "Status", "Verdict", "Reasons"],
        [
            [
                _quote(row["criterion_id"]),
                _quote(row["title"]),
                _term(row["status"]),
                _term(row["verdict"]),
                _reasons(row["reasons"]),
            ]
            for row in document["criteria"]
            if row["hard_gate"] is not False and row["verdict"] not in ("Met", "N/A")
        ],
        empty="None.",
    )
    yield "A session records no exception to a gate."


def _gate_result(gate) -> str:
    said = []
    if gate["triggered"]:
        said.append("**triggered**")
    elif gate["recorded"]:
        said.append("not triggered")
    if gate["unreadable"]:
        said.append("**a record could not be read**")
    return _joined(said) if said else "**not recorded**"


def _gate_effect(gate) -> str:
    if not gate["triggered"]:
        return "none" if gate["recorded"] and not gate["unreadable"] else "unknown"
    return _joined(
        [
            "rejects the claim" if gate["rejects"] else "",
            f"caps at {_term(gate['cap'])}" if gate["cap"] is not None else "",
        ]
    )


def _gate_record(page, record):
    seen = record["observation"]
    dependents = seen.get("dependent_tests")
    return [
        _quote(seen["gate_id"]),
        _term(seen["determination_basis"]),
        _yes(seen["triggered"]),
        _scope(seen["affected_scope"]),
        _term(seen["primary_claim_effect"]),
        _term(seen.get("decision_state_cap")),
        _ABSENT
        if dependents is None
        else f"{page.refs(dependents['refs'])}: {_term(dependents['status'])}",
        _quote(seen["reason"]),
        page.refs(seen["evidence_refs"]),
        page.refs(record["checkpoint_refs"]),
        page.person(seen["performed_by"]),
        page.review(seen.get("review")),
        _quote(seen["timestamp"]),
        page.person(record["recorded_by"]),
        _quote(record["recorded_at"]),
    ]


def _section_8(page):
    yield "Restated from section 1:"
    yield _adverse(page)
    yield _envelope(page)


def _section_11(page):
    document = page.document
    yield "\n".join(
        f"- {entry if entry in LIMITATIONS else _quote(entry)}" for entry in document["limitations"]
    )
    yield "**Issues met while reading the session**"
    yield _table(
        ["Code", "Message", "Location"],
        [
            [_term(issue["code"]), _quote(issue["message"]), _quote(issue["location"])]
            for issue in document["issues"]
        ],
        empty="None.",
    )
    yield "**Not covered by the plan, and found before any trial**"
    plan = document["plan"]
    if plan is None:
        yield page.unread("plan")
    else:
        yield _table(
            ["Coverage gap", "Detail", "Where"],
            [
                [
                    _term(gap["kind"]),
                    _quote(gap["detail"]),
                    _quotes(
                        gap[key]
                        for key in (
                            "layer",
                            "operation",
                            "use_case_ref",
                            "variant_ref",
                            "input_class",
                            "path_ref",
                        )
                        if key in gap
                    ),
                ]
                for gap in plan["coverage_gaps"]
            ],
            empty="No coverage gap.",
        )
        yield _findings(
            page,
            [(None, finding) for finding in plan["assessability_findings"]],
            empty="No assessability finding.",
        )
    yield "**Policy of each architecture comparison**"
    yield page.records(
        "comparisons",
        [
            "Comparison",
            "Identity map digest",
            "Unexpected-entity policy",
            "Policy document",
            "Reference contract",
            "Fact manifest",
        ],
        lambda entry: [
            _quote(entry["comparison_id"]),
            _quote(entry["inputs"]["identity_map"]),
            _term(entry["policy"]["unexpected_entity_policy"]),
            _quote(entry["policy"]["document"]),
            f"{_quote(entry['contract_ref']['reference_id'])} "
            f"{_quote(entry['contract_ref']['version'])}",
            _quote(entry["contract_ref"]["fact_manifest_content_hash"]),
        ],
    )


def _findings(page, entries, *, empty) -> str:
    return _table(
        [
            "Finding",
            "Kind",
            "Category",
            "Status",
            "Criteria",
            "Gates",
            "Affected scope",
            "Description",
            "Sources",
            "Evidence",
            "Detected by",
            "Detected at",
        ],
        [
            [
                _quote(finding["id"]),
                _term(kind),
                _term(finding["finding_category"]),
                _term(finding["finding_status"]),
                _quotes(finding.get("criterion_refs")),
                _quotes(finding.get("gate_refs")),
                _scope(finding["affected_scope"]),
                _quote(finding["description"]),
                _joined(
                    f"{_term(source['ref_kind'])}: {_quote(source['ref'])}"
                    for source in finding["source_refs"]
                ),
                _quotes(finding.get("evidence_refs")),
                _quote(finding["detected_by"]),
                _quote(finding["detected_at"]),
            ]
            for kind, finding in entries
        ],
        empty=empty,
    )


def _section_12(page):
    yield _table(
        [
            "Evidence",
            "Kind",
            "Source",
            "Completeness",
            "Locator",
            "Stored as",
            "Content hash",
            "Bound to",
            "Admissibility",
            "Collected by",
            "Collected at",
            "Recorded by",
            "Recorded at",
            "Supersedes",
            "Superseded by",
        ],
        [
            [
                _quote(item["intake_id"]),
                _term(item["kind"]),
                _term(item["source"]),
                _term(item["completeness"]),
                _quote(item["locator"]),
                _quote(item["object"]),
                _quote(item["hash"]),
                _joined(
                    f"{label} {_quote(item['binding'][key])}"
                    for key, label in (
                        ("trial_ref", "trial"),
                        ("checkpoint_ref", "checkpoint"),
                        ("configuration_baseline_declaration", "baseline"),
                        ("artifact_digest", "artifact"),
                    )
                    if key in item["binding"]
                ),
                _admissibility(item["admissibility"]),
                page.person(item["collected_by"]),
                _quote(item["collected_at"]),
                page.person(item["recorded_by"]),
                _quote(item["recorded_at"]),
                page.ref(item["supersedes"]),
                page.ref(item["superseded_by"]),
            ]
            for item in page.document["evidence_index"]
        ],
    )
    yield "An intake that could not be read is not in this table; section 11 lists its issue."


def _appendix_a(page):
    yield _table(
        [
            "Criterion",
            "Title",
            "Hard gate",
            "Status",
            "Verdict",
            "Evidence strength",
            "Evidence reference",
            "Notes",
        ],
        [
            [
                _quote(row["criterion_id"]),
                _quote(row["title"]),
                _yes(row["hard_gate"]) if row["hard_gate"] is not None else "not stated: counted",
                _term(row["status"]),
                _ABSENT if row["verdict"] is None else f"**{_term(row['verdict'])}**",
                _term(row["evidence_strength"]),
                page.refs(row["basis"]),
                _reasons(row["reasons"]),
            ]
            for row in page.document["criteria"]
        ],
        empty="**No criterion could be read.**",
    )


def _appendix_b(page):
    document = page.document
    yield "The evidence files themselves are retained in the session under the names in section 12."
    if document["trials"] is None:
        yield f"**Trials.** {page.unread('trials')}"
    for index, trial in enumerate(document["trials"] or ()):
        if trial is None:
            yield f"**Trial {_quote(f'trials[{index}]')}.** {page.unread(f'trials[{index}]')}"
            continue
        yield f"**Trial {_quote(trial['trial_id'])}: operator log**"
        yield _table(
            ["Step", "Action", "Response", "Performed by", "At", "Evidence", "Notes"],
            [
                [
                    _quote(action["sequence"]),
                    _quote(action["action"]),
                    _quote(action["response"]),
                    page.person(action["performed_by"]),
                    _quote(action["occurred_at"]),
                    page.refs(action["evidence_refs"]),
                    _quote(action.get("notes")),
                ]
                for action in trial["actions"]
            ],
            empty="No action recorded.",
        )
        yield _table(
            ["Deviation", "At step", "Performed by", "Recorded at"],
            [
                [
                    _quote(deviation["description"]),
                    _quote(deviation.get("sequence")),
                    page.person(deviation["performed_by"]),
                    _quote(deviation["recorded_at"]),
                ]
                for deviation in trial["deviations"]
            ],
            empty="No deviation recorded.",
        )
        final = trial.get("final_state") or {}
        yield _facts(
            ("Initial-state notes", _quote(trial["initial_state"].get("notes"))),
            ("Final state", _quote(final.get("observed"))),
            ("Observed at", _quote(final.get("observed_at"))),
        )
    if document["comparisons"] is None:
        yield f"**Comparisons.** {page.unread('comparisons')}"
    for index, entry in enumerate(document["comparisons"] or ()):
        if entry is None:
            position = f"comparisons[{index}]"
            yield f"**Comparison {_quote(position)}.** {page.unread(position)}"
            continue
        mapped = entry["mapped"]
        yield f"**Comparison {_quote(entry['comparison_id'])}: inputs and findings**"
        yield _facts(
            *(
                (f"Digest of the {name.replace('_', ' ')}", _quote(digest))
                for name, digest in sorted(entry["inputs"].items())
            )
        )
        yield _findings(
            page,
            [(item["kind"], item["finding"]) for item in mapped["findings"]],
            empty="No finding could be read." if mapped["issues"] else "No finding.",
        )
        if mapped["issues"]:
            yield (
                "**The mapping is incomplete**, so a finding's absence means nothing: "
                + _joined(
                    f"{_term(issue['code'])}: {_quote(issue['location'])}"
                    for issue in mapped["issues"]
                )
            )


#: `(key, heading, renderer)` in the template's order and words. Level-3 entries are section 5's
#: instruments.
_SECTIONS = (
    ("1", "## 1. Executive summary / management envelope", _section_1),
    ("2", "## 2. Assessment identification", _section_2),
    ("3", "## 3. Evaluated configuration (D0.2 / D0.3 / D0.6)", _section_3),
    ("4", "## 4. Intended & prohibited use + authority map (D0.4 / D0.5)", None),
    ("5", "## 5. Instrument results (I1–I5)", None),
    ("5.I1", "### I1 Questionnaire & boundary reconstruction", None),
    ("5.I2", "### I2 Golden-reference differential probe", _section_5_i2),
    ("5.I3", "### I3 Continuity probe", None),
    ("5.I4", "### I4 Provenance & audit inspection", None),
    ("5.I5", "### I5 Tool-confidence analysis", None),
    ("6", "## 6. Criterion verdicts (D0–D4)", _section_6),
    ("7", "## 7. Gates fired (Layer 2)", _section_7),
    ("8", "## 8. Roll-up & decision (Layer 3)", _section_8),
    ("9", "## 9. Required-answer tables", None),
    ("10", "## 10. Residual-risk register", None),
    ("11", "## 11. Limitations & threats to validity of the assessment", _section_11),
    ("12", "## 12. Evidence-package index", _section_12),
    ("13", "## 13. Decision, expiry & re-assessment triggers", None),
    ("A", "## Appendix A — Full criterion verdict table", _appendix_a),
    ("B", "## Appendix B — Raw instrument outputs", _appendix_b),
)

_STATUS_LINES = {
    STATUS_DRAFT: "**Draft.** Rendered from the session as it stands; it signs nothing off.",
    STATUS_PUBLISHED: "**Published.** `report-record.json` beside it says who published it and when.",
}


def render_markdown(document) -> str:
    """The document in `docs/assessment-report-template.md`'s sections. It reads nothing else, and
    expects a document that satisfies its schema.

    A value printed in code style was recorded by someone; everything else is the report's own.
    """
    page = _Page(document)
    blocks = [
        "# Assessment Report",
        _STATUS_LINES[document["status"]],
        "Text in `code style` is quoted from the session's records and catalogs. An unprintable "
        "character in it is shown as an escape.",
    ]
    for key, heading, body in _SECTIONS:
        blocks.append(heading)
        if key in document["not_derived"]:
            blocks.append(NOT_DERIVED_SENTENCE)
            blocks.append(_NOT_DERIVED[key])
        if body is not None:
            blocks.extend(body(page))
    return "\n\n".join(blocks) + "\n"
