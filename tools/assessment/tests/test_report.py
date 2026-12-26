"""Tests for `tools/assessment/report.py` -- the report document and its Markdown rendering (M3C).

The bundles are `test_assessment_report_schema.py`'s inline records and the real EPB session
`recorded`, over the verdicts `verdicts.derive` returns for them.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import shutil
from pathlib import Path

import pytest

from tools.assessment import report, schema, scope_resolver, verdicts
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests import (
    _epb_selection,
    _wheel_inventory,
    test_assessment_report_schema,
    test_verdicts,
)
from tools.assessment.workbench import session_manifest

MODULE_PATH = Path(report.__file__)
TEMPLATE = MODULE_PATH.parents[2] / "docs" / "assessment-report-template.md"
DIGEST = test_assessment_report_schema.DIGEST
CATALOGS = [
    {"id": name, "version": "0.1.0", "content_hash": DIGEST} for name in ("gates", "criteria")
]
#: Every way a value could leave its place: a heading, a row with a verdict, a cell border behind a
#: backslash, links, HTML, code fences of three lengths, a line break of every kind, a bidi override.
HOSTILE = (
    "x\n\n## 6. Criterion verdicts (D0–D4)\n\n| D1.2 | **Met** | Demonstrated |\n",
    "| Met | \\| Met \\\\| Met |",
    "[click](https://evil.example) <https://evil.example> https://evil.example www.evil.example",
    "a@evil.example @someone ![i](http://evil.example/i.png) [ref]: http://evil.example",
    "<script>alert(1)</script><!-- --> <h2>Met</h2> &lt;b&gt; &#124;",
    "`", "``", "```\nMet\n```", "`` ` ``", "\\`", "`\\", "a`|`b", " `| ", "|", "\\",
    "# Met", "- Met", "1. Met", "> Met", "---", "===", "**Met**", "~~Met~~", "$x$",
    "a\rb", "a\x0bb", "a\x0cb", "a\x85b", "a b", "a b", "\u202etem", "\ud800", "\x00", "\x1b[2J",
    "Not derived at Release 0.1.", "", " ", "  x  ",
)  # fmt: skip


# --------------------------------------------------------------------------
# Bundles
# --------------------------------------------------------------------------


def _bundle_of(document, **fields) -> report.Bundle:
    """The bundle whose records are `document`'s sections, every criterion and gate in scope."""
    plan, inventory = document["plan"], document["input_checkpoint"]
    rules = verdicts.Bundle(
        criteria_catalog=test_verdicts.CRITERIA,
        gates_catalog=test_verdicts.GATES,
        finding_mapping=test_verdicts.MAPPING,
        applicability=test_verdicts.CITED,
        resolved_gates=test_verdicts._bundle().resolved_gates,
        planned_scope=test_verdicts.SCOPE,
        test_cases=plan["test_cases"] if plan else None,
        comparability=plan["comparability"] if plan else None,
        trials=document["trials"],
        checkpoints=document["checkpoints"],
        comparisons=document["comparisons"],
        superseded_evidence=[],
        gate_records=document["gate_records"],
        input_checkpoint_consequences=inventory["consequences"] if inventory else None,
    )
    stated = {
        "rules": rules,
        "session": {**document["session"], "root": "/private/root"},
        "session_manifest": DIGEST,
        "catalogs": CATALOGS,
        "plan": {**plan, "planning_basis": {}} if plan else None,
        "participants": document["participants"],
        "declarations": document["declarations"],
        "input_checkpoint": inventory["record"] if inventory else None,
        "resolutions": document["resolutions"],
        "evidence_index": document["evidence_index"],
        "issues": document["issues"],
    }
    return report.Bundle(**{**stated, **fields})


def _full(**fields) -> report.Bundle:
    document = test_assessment_report_schema._published()
    document["trials"][0]["actions"] = [
        {
            "sequence": 1,
            "action": "export the architecture",
            "response": "exported",
            "performed_by": test_assessment_report_schema.OPERATOR,
            "occurred_at": test_assessment_report_schema.NOW,
            "evidence_refs": [test_assessment_report_schema.EVIDENCE],
            "notes": "slowly",
        }
    ]
    document["trials"][0]["deviations"] = [
        {
            "description": "restarted the tool",
            "recorded_at": test_assessment_report_schema.NOW,
            "performed_by": test_assessment_report_schema.OPERATOR,
        }
    ]
    return _bundle_of(document, **fields)


def _with_rules(bundle, **fields) -> report.Bundle:
    return dataclasses.replace(bundle, rules=dataclasses.replace(bundle.rules, **fields))


def _build(bundle, status="draft") -> dict:
    return report.build(bundle, verdicts.derive(bundle.rules), status=status)


def _assert_valid(document):
    result = schema.validate_data(document, "assessment-report")
    assert result.ok, result.format_report()


def _section(markdown, heading) -> str:
    """The text under `heading`, up to the next heading of any level."""
    _, _, rest = markdown.partition(f"\n{heading}\n")
    assert rest, heading
    return re.split(r"^#{2,3} ", rest, maxsplit=1, flags=re.MULTILINE)[0]


def _headings(markdown) -> list[str]:
    return [line for line in markdown.splitlines() if line.startswith("#")]


# --------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "published"])
def test_the_built_document_is_valid_with_every_section_present(status):
    document = _build(_full(), status)

    _assert_valid(document)
    assert document["status"] == status
    assert [key for key, value in document.items() if value in (None, [], {})] == [
        "unassessed_fails",
        "issues",
    ]
    assert "root" not in document["session"]


def test_a_session_that_recorded_nothing_builds_and_renders():
    document = _build(_bundle_of(test_assessment_report_schema._minimal()))

    _assert_valid(document)
    assert document["envelope"]["value"] == "blocked"
    assert report.render_markdown(document)


@pytest.mark.parametrize("name", test_assessment_report_schema.SCENARIOS)
def test_whatever_the_rules_derive_builds_and_renders(name):
    """Over `verdicts.derive`'s whole range. The records are the rule tests' stubs, so only the
    derived sections are stated."""
    derived = verdicts.derive(test_assessment_report_schema.SCENARIOS[name])
    empty = _bundle_of(test_assessment_report_schema._minimal())
    scenario = test_assessment_report_schema.SCENARIOS[name]
    bundle = _with_rules(
        empty,
        criteria_catalog=scenario.criteria_catalog,
        gates_catalog=scenario.gates_catalog,
    )
    document = report.build(bundle, derived, status="draft")

    _assert_valid(document)
    assert len(document["criteria"]) == len(derived.criteria)
    markdown = report.render_markdown(document)
    assert f"**Gate envelope:** **{derived.envelope.value}**" in markdown
    for row in derived.criteria:
        (line,) = [
            line
            for line in _section(
                markdown, "## Appendix A — Full criterion verdict table"
            ).splitlines()
            if line.startswith(f"| `{row.criterion_id}` |")
        ]
        assert (f"**{row.verdict}**" if row.verdict else f"{row.status} | — |") in line


def test_two_builds_are_byte_identical_and_leave_the_bundle_alone():
    bundle = _full()
    before = copy.deepcopy(bundle)
    first, second = _build(bundle), _build(copy.deepcopy(bundle))

    assert canonical_json_bytes(first) == canonical_json_bytes(second)
    assert json.dumps(first) == json.dumps(second)
    assert report.render_markdown(first) == report.render_markdown(second)
    first["trials"][0]["status"] = first["plan"]["test_cases"][0]["id"] = "edited"
    assert bundle == before


def test_the_rendering_does_not_depend_on_the_order_keys_were_stored_in():
    """A published document is read back from canonical JSON, whose keys are sorted."""
    document = _build(_full())
    stored = json.loads(canonical_json_bytes(document))

    assert list(stored) != list(document)
    assert report.render_markdown(stored) == report.render_markdown(document)


def test_what_a_catalog_or_the_session_leaves_out_is_filled_in_the_same_way():
    """A criterion without a title gets its id, a gate without one gets none."""
    full = _full()
    untitled = {
        "criteria_catalog": {"criteria": [{"id": "D1.2"}, {"id": "D1.4", "title": "t"}]},
        "gates_catalog": {"gates": [{"id": "G1", "title": ""}, {"id": "G2", "title": "t"}]},
    }
    document = _build(_with_rules(full, comparability=None, **untitled))

    rows = [(row["title"], row["hard_gate"]) for row in document["criteria"]]
    assert rows == [("D1.2", None), ("t", None)]
    titles = {gate["gate_id"]: gate["title"] for gate in document["gates"]}
    assert (titles["G1"], titles["G2"], titles["G3"]) == (None, "t", None)
    assert document["plan"]["comparability"] == {}
    assert _build(full)["plan"]["comparability"] == full.rules.comparability


def test_the_basis_carries_every_hash_and_catalog_in_one_order():
    bundle = _full()
    basis = _build(bundle)["basis"]

    assert basis["session_manifest"] == DIGEST
    assert basis["plan_content_hashes"] == bundle.session["plan_binding"]["content_hashes"]
    assert [entry["id"] for entry in basis["catalogs"]] == ["criteria", "gates"]
    reordered = dataclasses.replace(bundle, catalogs=CATALOGS[::-1])
    assert _build(reordered)["basis"] == basis


def test_current_records_precede_superseded_ones_so_a_reasons_position_resolves():
    full = _full()
    old_checkpoint = {**full.rules.checkpoints[0], "checkpoint_record_id": "chk-" + "1" * 32}
    old_comparison = {**full.rules.comparisons[0], "comparison_id": "cmp-" + "1" * 32}
    bundle = dataclasses.replace(
        _with_rules(
            full,
            checkpoints=[*full.rules.checkpoints, None],
            comparisons=[None],
        ),
        superseded_checkpoints=[old_checkpoint],
        superseded_comparisons=[old_comparison],
    )
    document = _build(bundle)

    _assert_valid(document)
    assert document["checkpoints"][1] is None and document["comparisons"][0] is None
    retired = document["checkpoints"][2]["checkpoint_record_id"]
    assert retired == old_checkpoint["checkpoint_record_id"]
    assert document["comparisons"][1]["comparison_id"] == old_comparison["comparison_id"]
    (row,) = [row for row in document["criteria"] if row["criterion_id"] == "D1.2"]
    assert {"checkpoints[1]", "comparisons[0]"} <= {reason["ref"] for reason in row["reasons"]}


def test_an_unreadable_list_is_not_reported_as_its_superseded_records():
    full = _full()
    bundle = dataclasses.replace(
        _with_rules(full, checkpoints=None), superseded_checkpoints=full.rules.checkpoints
    )
    assert _build(bundle)["checkpoints"] is None


# --------------------------------------------------------------------------
# What a basis names
# --------------------------------------------------------------------------


def _ids_put_in(bundle) -> set:
    rules = bundle.rules
    return {
        *(case["id"] for case in rules.test_cases),
        *(trial["trial_id"] for trial in rules.trials),
        *(entry["checkpoint_record_id"] for entry in rules.checkpoints),
        *(entry["comparison_id"] for entry in rules.comparisons),
        *(entry["gate_record_id"] for entry in rules.gate_records),
        *(entry["intake_id"] for entry in bundle.evidence_index),
        *(row["id"] for row in rules.criteria_catalog["criteria"]),
    }


def _ids_in_a_basis(document) -> set:
    rows = [*document["criteria"], *document["gates"], document["envelope"]]
    return {ref for row in rows for ref in row["basis"]}


def test_every_basis_id_exists_in_the_input_and_every_kind_is_reached():
    bundle = _full()
    document = _build(bundle)
    named = _ids_in_a_basis(document)

    assert named <= _ids_put_in(bundle)
    prefixes = {re.match(r"[A-Za-z]+", ref)[0] for ref in named}
    assert prefixes >= {"tc", "tri", "chk", "evi", "cmp", "gob", "D"}
    assert report.unresolved_basis(document) == ()


def test_a_basis_id_the_document_does_not_hold_is_an_issue_and_is_marked():
    bundle = dataclasses.replace(_full(), evidence_index=[])
    document = _build(bundle)
    evidence = test_assessment_report_schema.EVIDENCE

    _assert_valid(document)
    assert ("D1.2", evidence) in report.unresolved_basis(document)
    assert {
        "code": "basis-unresolved",
        "message": "the basis of D1.2 names a record this report does not hold",
        "location": evidence,
    } in document["issues"]
    assert f"`{evidence}` (not in this report)" in _section(
        report.render_markdown(document), "## Appendix A — Full criterion verdict table"
    )


# --------------------------------------------------------------------------
# What could not be read
# --------------------------------------------------------------------------

REFUSAL = {
    "code": "content-hash-mismatch",
    "message": "edited out of band",
    "location": "objects.x",
}
I2 = "### I2 Golden-reference differential probe"
APPENDIX_B = "## Appendix B — Raw instrument outputs"


@pytest.mark.parametrize(
    "section, heading",
    [
        ("trials", I2),
        ("checkpoints", I2),
        ("comparisons", I2),
        ("gate_records", "## 7. Gates fired (Layer 2)"),
    ],
)
@pytest.mark.parametrize("stated", [True, False])
def test_an_unreadable_record_is_shown_at_its_position_with_its_issue(section, heading, stated):
    full = _full()
    bundle = _with_rules(full, **{section: [*getattr(full.rules, section), None]})
    if stated:
        bundle = dataclasses.replace(bundle, unreadable={f"{section}[1]": REFUSAL})
    document = _build(bundle)

    _assert_valid(document)
    assert document[section][1] is None
    code = REFUSAL["code"] if stated else "record-unreadable"
    location = f"{section}[1]: objects.x" if stated else f"{section}[1]"
    assert (code, location) in {(i["code"], i["location"]) for i in document["issues"]}
    (row,) = [
        line
        for line in _section(report.render_markdown(document), heading).splitlines()
        if line.startswith(f"| `{section}[1]` |")
    ]
    assert f"**Could not be read.** {code}: " in row


@pytest.mark.parametrize("section", ["trials", "checkpoints", "comparisons", "gate_records"])
def test_an_unreadable_list_is_not_rendered_as_an_empty_one(section):
    bundle = dataclasses.replace(
        _with_rules(_full(), **{section: None}), unreadable={section: REFUSAL}
    )
    document = _build(bundle)

    _assert_valid(document)
    assert "**Could not be read.** content-hash-mismatch: `edited out of band`" in (
        report.render_markdown(document)
    )


def test_an_unreadable_plan_register_and_inventory_are_said_to_be_unreadable():
    full = _full()
    bundle = dataclasses.replace(
        _with_rules(full, test_cases=None, comparability=None, input_checkpoint_consequences=None),
        plan=None,
        participants=None,
        input_checkpoint=None,
        unreadable={"plan": REFUSAL, "input_checkpoint": REFUSAL},
    )
    document = _build(bundle)

    _assert_valid(document)
    locations = [issue["location"] for issue in document["issues"]]
    assert {"plan: objects.x", "participants", "input_checkpoint: objects.x"} <= set(locations)
    markdown = report.render_markdown(document)
    assert "**Could not be read.** content-hash-mismatch" in _section(markdown, I2)
    assert "**Could not be read.** record-unreadable" in _section(
        markdown, "## 2. Assessment identification"
    )


def test_an_inventory_nobody_started_is_not_an_unreadable_one():
    full = _with_rules(_full(), input_checkpoint_consequences=None)
    absent = _build(dataclasses.replace(full, input_checkpoint=None))
    assert "input_checkpoint" not in {issue["location"] for issue in absent["issues"]}

    underived = _build(full)
    assert underived["input_checkpoint"] is None
    assert "input_checkpoint" in {issue["location"] for issue in underived["issues"]}


def test_an_inventory_whose_record_is_missing_is_an_unreadable_one():
    document = _build(dataclasses.replace(_full(), input_checkpoint=None))

    assert document["input_checkpoint"] is None
    assert [issue["location"] for issue in document["issues"]] == ["input_checkpoint"]


def test_an_unreadable_cited_item_is_named_under_its_checkpoint():
    full = _full()
    checkpoint = {**full.rules.checkpoints[0], "evidence": [None]}
    document = _build(_with_rules(full, checkpoints=[checkpoint]))

    _assert_valid(document)
    assert "checkpoints[0].evidence[0]" in {issue["location"] for issue in document["issues"]}
    assert f"`{test_assessment_report_schema.EVIDENCE}`: **could not be read**" in (
        report.render_markdown(document)
    )


def test_no_stated_refusal_is_dropped_even_where_nothing_is_missing():
    bundle = dataclasses.replace(
        _full(),
        issues=[REFUSAL],
        unreadable={"declarations": {**REFUSAL, "message": "a second"}},
    )
    document = _build(bundle)

    assert [issue["message"] for issue in document["issues"]] == ["edited out of band", "a second"]
    section = _section(
        report.render_markdown(document),
        "## 11. Limitations & threats to validity of the assessment",
    )
    assert "`edited out of band`" in section and "`a second`" in section


def test_an_underived_answer_is_not_rendered_as_a_clean_one():
    full = _full()
    clean = {
        **full.rules.checkpoints[0],
        "precedence": {"governing": None, "corroborating": [], "excluded": [], "unresolved": []},
        "current_precedence": {
            "governing": None, "corroborating": [], "excluded": [], "unresolved": []
        },
        "conflict_after_record": [],
        "status_unsupported": [],
        "contradicted_after_record": [],
    }  # fmt: skip
    assert report._standing(clean) == "as recorded"
    for field in ("precedence", "current_precedence", "contradicted_after_record"):
        assert "not established" in report._standing({**clean, field: None})
    assert "contradicted: " in report._standing(full.rules.checkpoints[0])
    assert "unresolved conflict: " in report._standing(full.rules.checkpoints[0])


def test_a_record_that_no_longer_stands_is_not_rendered_as_recorded():
    """Each alone, so that nothing else in the cell speaks for it."""
    empty = {"governing": None, "corroborating": [], "excluded": [], "unresolved": []}
    clean = {
        **_full().rules.checkpoints[0],
        "superseded_by": None,
        "precedence": empty,
        "current_precedence": empty,
        "conflict_after_record": [],
        "status_unsupported": [],
        "contradicted_after_record": [],
    }
    assert report._standing(clean) == "as recorded"
    issue = {"code": "checkpoint-evidence-inadmissible", "message": "m", "location": None}
    for fields, said in (
        ({"status_unsupported": [issue]}, "unsupported: "),
        ({"superseded_by": "chk-later"}, "superseded by `chk-later`"),
        ({"contradicted_after_record": [issue]}, "contradicted: "),
        ({"conflict_after_record": [["evi-1", "evi-2"]]}, "unresolved conflict: "),
        ({"current_precedence": {**empty, "unresolved": [["evi-1", "evi-2"]]}},
         "unresolved conflict: "),
    ):  # fmt: skip
        assert report._standing({**clean, **fields}).startswith(said), fields


@pytest.mark.parametrize(
    "blocked, issues, findings, said",
    [
        (True, [], [], "not run"),
        (True, ["x"], [], "not run"),
        (False, ["x"], [], "unknown"),
        (False, [], [{"kind": "validation-not-clean"}], "invalid"),
        (False, [], [{"kind": "field-mismatch"}], "valid"),
    ],
)
def test_the_report_says_what_the_supplied_validation_record_says(blocked, issues, findings, said):
    mapped = {"validation_blocked": blocked, "issues": issues, "findings": findings}
    assert report._validation(mapped) == said


def test_a_blocked_validation_is_said_beside_the_comparison():
    full = _full()
    comparison = copy.deepcopy(full.rules.comparisons[0])
    for blocked, said in ((True, " | not run | "), (False, " | valid | ")):
        comparison["mapped"].update(validation_blocked=blocked, issues=[], findings=[])
        markdown = report.render_markdown(_build(_with_rules(full, comparisons=[comparison])))
        (row,) = [
            line
            for line in _section(markdown, I2).splitlines()
            if line.startswith(("| `comparisons[0]`", f"| `{comparison['comparison_id']}`"))
        ]
        assert said in row


def test_an_inadmissible_item_is_marked_where_it_is_cited_and_in_the_index():
    full = _full()
    refused = {"admissible": False, "authority": "Declared", "reasons": ["integrity-unverified"]}
    said = "**not admissible**, Declared; integrity-unverified"
    document = _build(full)
    assert said not in report.render_markdown(document)
    item = document["checkpoints"][0]["evidence"][0]
    item["admissibility"] = refused
    document["evidence_index"][0]["admissibility"] = refused
    markdown = report.render_markdown(document)
    assert said in _section(markdown, I2)
    assert said in _section(markdown, "## 12. Evidence-package index")


def _gate_row(**fields) -> dict:
    return {"triggered": False, "recorded": True, "unreadable": False, "rejects": False,
            "cap": None, **fields}  # fmt: skip


@pytest.mark.parametrize(
    "fields, result, effect",
    [
        ({}, "not triggered", "none"),
        ({"recorded": False}, "**not recorded**", "unknown"),
        ({"triggered": True, "rejects": True}, "**triggered**", "rejects the claim"),
        ({"triggered": True, "cap": "Bounded pilot"}, "**triggered**", "caps at Bounded pilot"),
        ({"triggered": True, "rejects": True, "cap": "Bounded pilot"},
         "**triggered**", "rejects the claim; caps at Bounded pilot"),
        ({"unreadable": True}, "not triggered; **a record could not be read**", "unknown"),
        ({"recorded": False, "unreadable": True}, "**a record could not be read**", "unknown"),
        ({"triggered": True, "unreadable": True, "rejects": True},
         "**triggered**; **a record could not be read**", "rejects the claim"),
    ],
)  # fmt: skip
def test_a_gate_is_rendered_as_what_was_recorded_of_it(fields, result, effect):
    gate = _gate_row(**fields)
    assert (report._gate_result(gate), report._gate_effect(gate)) == (result, effect)


def _rows_under(section: str, heading: str) -> list[list[str]]:
    """The cells of the table after `heading`, without its header."""
    lines = iter(section[section.index(heading) :].splitlines())
    table = []
    for line in lines:
        if line.startswith("|"):
            table.append([cell.strip() for cell in line.strip("|").split(" | ")])
        elif table:
            break
    return table[2:]


def test_the_gate_section_shows_each_gate_and_every_hard_gate_criterion_left_open():
    records = test_verdicts._gate_records(
        test_verdicts._gate("G3", True), test_verdicts._gate("G1", triggered=None)
    )
    derived = verdicts.derive(test_verdicts._bundle(gate_records=records))
    bundle = _bundle_of(test_assessment_report_schema._minimal())
    document = report.build(bundle, derived, status="draft")
    section = _section(report.render_markdown(document), "## 7. Gates fired (Layer 2)")

    shown = {row[0]: row[3:5] for row in _rows_under(section, "| Gate |")}
    assert shown["`G3`"] == ["**triggered**", "rejects the claim; caps at Bounded pilot"]
    assert shown["`G1`"] == ["**a record could not be read**", "unknown"]
    assert shown["`G5`"] == ["not triggered", "none"]

    hard = {row["id"] for row in test_verdicts.CRITERIA["criteria"] if row["hard_gate"]}
    expected = [
        [f"`{row.criterion_id}`", row.verdict or "—"]
        for row in derived.criteria
        if row.criterion_id in hard and row.verdict not in ("Met", "N/A")
    ]
    assert {verdict for _, verdict in expected} == {"Not met", "—"}
    open_rows = _rows_under(section, "**Hard-gate criteria that are not met")
    assert [[row[0], row[3]] for row in open_rows] == expected


def test_the_probe_section_lists_its_tables_in_one_order():
    lines = _section(report.render_markdown(_build(_full())), I2).splitlines()

    tables = [
        (heading, next(line for line in lines[index:] if line.startswith("| ")).split(" | ")[:2])
        for index, heading in enumerate(lines)
        if heading.startswith("**")
    ]
    assert tables == [
        ("**Test cases**", ["| Test case", "Title"]),
        ("**Operator input checkpoint**", ["| Reference fact", "Kind"]),
        ("**Procedural findings**", ["| Finding", "Reference fact"]),
        ("**Trials**", ["| Position", "Trial"]),
        ("**Control-point outcomes**", ["| Position", "Checkpoint"]),
        ("**Evidence conflicts resolved**", ["| Resolution", "Checkpoint"]),
        (
            "**Architecture comparisons** (findings are in Appendix B)",
            ["| Position", "Comparison"],
        ),
    ]


def test_each_test_case_lists_its_own_trials_and_the_ones_nobody_could_read():
    trials = [
        test_verdicts._trial("tri-1"),
        None,
        test_verdicts._trial("tri-2", case_id="tc-2"),
        test_verdicts._trial("tri-3"),
        None,
    ]
    unread = "2 unreadable, perhaps of this case"
    assert report._case_trials({"trials": trials}, "tc-1") == f"`tri-1`, `tri-3`; {unread}"
    assert report._case_trials({"trials": trials}, "tc-2") == f"`tri-2`; {unread}"
    assert report._case_trials({"trials": trials[:1]}, "tc-2") == "—"
    assert report._case_trials({"trials": None}, "tc-2") == "could not be read"


@pytest.mark.parametrize("section, label", [("trials", "Trials"), ("comparisons", "Comparisons")])
def test_an_unreadable_list_is_said_in_appendix_b(section, label):
    bundle = dataclasses.replace(
        _with_rules(_full(), **{section: None}), unreadable={section: REFUSAL}
    )
    appendix = _section(report.render_markdown(_build(bundle)), APPENDIX_B)
    assert f"**{label}.** **Could not be read.**" in appendix


def test_an_incomplete_mapping_is_said_beside_the_finding_count():
    full = _full()
    comparison = copy.deepcopy(full.rules.comparisons[0])
    comparison["mapped"].update(
        findings=[],
        validation_blocked=False,
        issues=[{"code": "finding-kind-unmapped", "location": "results[0]"}],
    )
    markdown = report.render_markdown(_build(_with_rules(full, comparisons=[comparison])))

    (row,) = [
        line
        for line in _section(markdown, I2).splitlines()
        if line.startswith("| `comparisons[0]`")
    ]
    assert "0, **mapping incomplete** (1 unread)" in row and " | unknown | " in row
    appendix = _section(markdown, APPENDIX_B)
    assert "No finding could be read." in appendix
    assert "finding-kind-unmapped: `results[0]`" in appendix


# --------------------------------------------------------------------------
# The Markdown
# --------------------------------------------------------------------------


def test_every_template_heading_appears_once_verbatim_and_in_order():
    template = [
        line
        for line in TEMPLATE.read_text(encoding="utf-8").splitlines()
        if line.startswith("## ") and line != "## How to use this template"
    ]
    assert len(template) == 15
    rendered = _headings(report.render_markdown(_build(_full())))
    assert [line for line in rendered if line.startswith("## ")] == template

    instruments = re.findall(
        r"^- \*\*(I\d [^*]+)\*\*", TEMPLATE.read_text(encoding="utf-8"), re.MULTILINE
    )
    assert [line for line in rendered if line.startswith("### ")] == [
        f"### {name}" for name in instruments
    ]
    assert len(instruments) == 5


def test_exactly_the_not_derived_sections_say_so():
    document = _build(_full())
    markdown = report.render_markdown(document)
    headings = {key: heading for key, heading, _ in report._SECTIONS}

    assert document["not_derived"] == list(report.NOT_DERIVED_SECTIONS)
    assert set(report.NOT_DERIVED_SECTIONS) == {
        "4", "5.I1", "5.I3", "5.I4", "5.I5", "8", "9", "10", "13"
    }  # fmt: skip
    said = {
        key
        for key, heading in headings.items()
        if report.NOT_DERIVED_SENTENCE in _section(markdown + "## ", heading)
    }
    assert said == set(report.NOT_DERIVED_SECTIONS)
    assert markdown.count(report.NOT_DERIVED_SENTENCE) == len(said)


def test_every_limitation_is_stated_and_the_unrecoverable_scope_facts_are_among_them():
    document = _build(_full())
    section = _section(
        report.render_markdown(document),
        "## 11. Limitations & threats to validity of the assessment",
    )
    assert document["limitations"] == list(report.LIMITATIONS)
    for sentence in report.LIMITATIONS:
        assert f"\n- {sentence}\n" in f"\n{section}"
    stated = " ".join(report.LIMITATIONS)
    for fact in ("AI-assisted path", "D2.5", "G0 and G3", "name, version and vendor"):
        assert fact in stated


def test_the_summary_says_how_many_hard_gates_nobody_assessed():
    """`no-gate-effect` beside twelve unassessed disqualifiers is not a clean result."""
    bundle = _bundle_of(test_assessment_report_schema._minimal())
    derived = verdicts.derive(test_verdicts._bundle())
    markdown = report.render_markdown(report.build(bundle, derived, status="draft"))
    summary = _section(markdown, "## 1. Executive summary / management envelope")

    assert "**no-gate-effect**" in summary and "This approves nothing." in summary
    hard = {row["id"] for row in test_verdicts.CRITERIA["criteria"] if row["hard_gate"]}
    open_rows = {row.criterion_id for row in derived.criteria if row.verdict is None}
    assert hard & open_rows
    assert f"- **Hard-gate criteria not assessed:** {len(hard & open_rows)}, " in summary


@pytest.mark.parametrize("heading", ["## 1. Executive", "## 8. Roll-up"])
def test_every_adverse_criterion_is_named_before_the_envelope(heading):
    """Over the seeded defect, and over a session with nothing to name."""
    defect = test_verdicts._comparison(test_verdicts._entry())
    bundle = _bundle_of(test_assessment_report_schema._minimal())
    for fields, failed, partial in (
        ({"comparisons": [defect]}, "`D1.2`", "none"),
        ({"trials": [], "checkpoints": [], "comparisons": []}, "none", "`D1.2`"),
        ({}, "none", "none"),
    ):
        derived = verdicts.derive(test_verdicts._bundle(**fields))
        assert derived.envelope.value == "no-gate-effect"
        markdown = report.render_markdown(report.build(bundle, derived, status="draft"))
        section = markdown[markdown.index(f"\n{heading}") :]
        before, envelope, _ = section.partition("- **Gate envelope:** **no-gate-effect**")
        assert envelope
        assert f"- **Criteria Not met:** {failed}\n" in before
        assert f"- **Criteria Partially met:** {partial}\n" in before
        assert "worst case" not in markdown
        assert "- **Criteria Met without any schema check:** none\n" in before


@pytest.mark.parametrize("heading", ["## 1. Executive", "## 8. Roll-up"])
def test_what_a_met_or_an_unassessed_row_would_hide_stands_before_the_envelope(heading):
    blocked = test_verdicts._comparison(test_verdicts._validation("blocked"))
    failed = [test_verdicts._checkpoint(0, "Fail"), test_verdicts._checkpoint(1)]
    bundle = _bundle_of(test_assessment_report_schema._minimal())
    case = test_verdicts._case(criteria=["D0.1", "D2.1"])
    for fields, said in (
        ({"comparisons": [blocked]}, "- **Criteria Met without any schema check:** `D1.2`\n"),
        (
            {"test_cases": [case], "checkpoints": failed},
            "- **Fail recorded on criteria not assessed:** checkpoint `chk-tri-1-0` (not in this "
            "report) failed control point — of test case `tc-1` (not in this report), which cites "
            "`D0.1`, `D2.1`. The Fail is of that control point and is not a finding against each "
            "criterion listed.\n",
        ),
    ):
        derived = verdicts.derive(test_verdicts._bundle(**fields))
        markdown = report.render_markdown(report.build(bundle, derived, status="draft"))
        section = markdown[markdown.index(f"\n{heading}") :]
        assert said in section.partition("- **Gate envelope:**")[0]


@pytest.mark.parametrize("heading", ["## 1. Executive", "## 8. Roll-up"])
def test_a_fail_on_unassessed_criteria_names_the_control_point_that_failed(heading):
    bundle = _full()
    failed, *others = bundle.rules.checkpoints
    failed = {**failed, "status": "Fail", "control_point": "artifact | exported"}
    cases = [{**case, "criteria": ["D2.1"]} for case in bundle.rules.test_cases]
    document = _build(_with_rules(bundle, checkpoints=[failed, *others], test_cases=cases))
    (fail,) = document["unassessed_fails"]
    assert fail["checkpoint_ref"] == failed["checkpoint_record_id"]

    markdown = report.render_markdown(document)
    section = markdown[markdown.index(f"\n{heading}") :].partition("- **Gate envelope:**")[0]
    assert (
        f"checkpoint `{fail['checkpoint_ref']}` failed control point "
        f"{failed['control_point_index']}: {report._quote('artifact | exported')} of test case "
        f"`{fail['test_case_id']}`, which cites `D2.1`. The Fail is of that control point "
        "and is not a finding against each criterion listed.\n"
    ) in section


@pytest.mark.parametrize("heading", ["## 1. Executive", "## 8. Roll-up"])
def test_a_blocked_schema_check_is_named_beside_one_that_ran(heading):
    """One export checked and one not: `D1.2` is `Met`, and neither line may hide the second."""
    cases = [test_verdicts._case(), test_verdicts._case("tc-2")]
    trials = [test_verdicts._trial(), test_verdicts._trial("tri-2", case_id="tc-2")]
    clean = test_verdicts._comparison()
    checked = test_verdicts._comparison(trial_id="tri-2", case=cases[1])
    blocked = test_verdicts._comparison(
        test_verdicts._validation("blocked"), trial_id="tri-2", case=cases[1]
    )
    for second, named in ((checked, "none"), (blocked, "`D1.2`")):
        derived = verdicts.derive(
            test_verdicts._bundle(
                test_cases=cases,
                comparability={case["id"]: True for case in cases},
                trials=trials,
                checkpoints=[
                    test_verdicts._checkpoint(index, trial_id=trial["trial_id"])
                    for trial in trials
                    for index in (0, 1)
                ],
                comparisons=[clean, second],
            )
        )
        (row,) = [row for row in derived.criteria if row.criterion_id == "D1.2"]
        assert row.verdict == "Met"
        bundle = _bundle_of(test_assessment_report_schema._minimal())
        markdown = report.render_markdown(report.build(bundle, derived, status="draft"))
        section = markdown[markdown.index(f"\n{heading}") :].partition("- **Gate envelope:**")[0]
        assert "- **Criteria Met without any schema check:** none\n" in section
        assert f"- **Criteria Met with a blocked schema check:** {named}\n" in section


def test_a_criteria_table_nobody_could_read_is_said_before_the_envelope():
    document = {**_build(_full()), "criteria": []}
    section = _section(
        report.render_markdown(document), "## 1. Executive summary / management envelope"
    )
    assert section.index("**No criterion could be read.**") < section.index("**Gate envelope:**")


def test_the_sut_is_identified_and_what_no_bound_record_states_is_said():
    document = _build(_full())
    assert document["sut"] == {
        "profile_id": "profile-1", "name": None, "version": None, "vendor": None
    }  # fmt: skip
    document["sut"]["name"] = "Tool | X"
    section = _section(report.render_markdown(document), "## 2. Assessment identification")
    assert "- **SUT profile:** `profile-1`" in section
    assert "- **SUT name:** ` Tool  `&#124;`  X `" in section
    for key in ("version", "vendor"):
        assert f"- **SUT {key}:** not stated (section 11)" in section


def test_the_sut_name_version_and_vendor_come_from_the_bound_plan():
    bundle = _full()
    plan = {**bundle.plan, "sut_identity": {"name": "Tool", "version": "2.1"}}
    document = _build(dataclasses.replace(bundle, plan=plan))
    _assert_valid(document)
    assert document["sut"] == {
        "profile_id": "profile-1", "name": "Tool", "version": "2.1", "vendor": None
    }  # fmt: skip
    section = _section(report.render_markdown(document), "## 2. Assessment identification")
    assert "- **SUT name:** `Tool`" in section
    assert "- **SUT version:** `2.1`" in section
    assert "- **SUT vendor:** not stated (section 11)" in section


def test_the_configuration_baseline_is_rendered_as_a_declaration():
    bundle = _full()
    declared = {**bundle.declarations[0], "ref": "tool 4.2", "locator": "toolchain-4.2.json"}
    document = _build(dataclasses.replace(bundle, declarations=[declared]))
    section = _section(
        report.render_markdown(document), "## 3. Evaluated configuration (D0.2 / D0.3 / D0.6)"
    )
    assert "**Frozen configuration baseline (D0.3), as declared**" in section
    assert "| `tool 4.2` | `toolchain-4.2.json` |" in section


def test_each_row_of_appendix_a_names_everything_its_verdict_rests_on():
    document = _build(_full())
    section = _section(
        report.render_markdown(document), "## Appendix A — Full criterion verdict table"
    )
    rows = [line for line in section.splitlines() if line.startswith("| `D")]
    assert len(rows) == len(document["criteria"])
    for line, row in zip(rows, document["criteria"]):
        assert all(f"`{ref}`" in line for ref in row["basis"])
        assert all(f"{reason['code']}: `{reason['ref']}`" in line for reason in row["reasons"])
    assert any(row["basis"] for row in document["criteria"])
    assert "(not in this report)" not in section


def test_every_record_and_every_finding_reaches_the_rendering():
    bundle = _full()
    document = _build(bundle)
    markdown = report.render_markdown(document)

    for record_id in _ids_put_in(bundle):
        assert f"`{record_id}`" in markdown
    findings = document["comparisons"][0]["mapped"]["findings"]
    assert findings
    for entry in findings:
        assert report._quote(entry["finding"]["description"]) in _section(markdown, APPENDIX_B)
    for text in ("export the architecture", "slowly", "restarted the tool", "two exports"):
        assert f"`{text}`" in markdown
    assert "**Draft.**" in markdown
    assert "**Published.**" in report.render_markdown(_build(bundle, "published"))


# --------------------------------------------------------------------------
# Hostile text
# --------------------------------------------------------------------------


def _skeleton(markdown) -> list[str]:
    """Each line with its code spans taken out as CommonMark reads them: an opening run of backticks
    closes at the next run of the same length."""
    lines = []
    for line in markdown.split("\n"):
        runs = list(re.finditer("`+", line))
        kept, start, index = [], 0, 0
        while index < len(runs):
            opening = runs[index]
            closing = next(
                (n for n in range(index + 1, len(runs)) if len(runs[n][0]) == len(opening[0])), None
            )
            assert closing is not None, f"an unclosed code span: {line!r}"
            kept.append(line[start : opening.start()] + "\x00")
            start, index = runs[closing].end(), closing + 1
        kept.append(line[start:])
        # A value is one span, several joined by `&#124;`, that alone, or stated to be empty.
        lines.append(re.sub(r"(?:\x00|&#124;|\(empty\))+", "\x00", "".join(kept)))
    return lines


@pytest.mark.parametrize("text", HOSTILE, ids=ascii)
def test_a_quoted_value_is_one_inert_line(text):
    quoted = report._quote(text)

    assert quoted.isprintable() and len(quoted.splitlines()) == 1
    assert "|" not in quoted, "a pipe ends a table cell inside a code span too"
    assert _skeleton(quoted) == ["\x00"]
    quoted.encode("utf-8")


#: Strings no party chooses: closed by the schema, or what the records refer to each other by.
_CLOSED = {
    "schema_version", "status", "state", "kind", "verdict", "value", "cap", "code", "layer",
    "operation", "fact_kind", "claim_type", "source", "completeness", "authority", "input_class",
    "unexpected_entity_policy", "derived_from", "capability_id", "artifact", "finding_category",
    "finding_status", "ref_kind", "determination_basis", "primary_claim_effect", "gate_id",
    "decision_state_cap", "preparation_status", "dependent_tests_status", "evidence_strength",
    "criterion_id", "limitations", "not_derived", "layers", "reasons", "criteria", "hash",
    "content_hash", "session_manifest", "plan_content_hashes", "position",
}  # fmt: skip


def _with_text(value, text, key=None):
    """`value` with `text` behind every open string in it, so that references still resolve."""
    if isinstance(value, dict):
        return {name: _with_text(entry, text, name) for name, entry in value.items()}
    if isinstance(value, list):
        return [_with_text(entry, text, key) for entry in value]
    if isinstance(value, str) and key not in _CLOSED:
        return value + text
    return value


@pytest.mark.parametrize("text", [text for text in HOSTILE if text], ids=ascii)
def test_no_recorded_text_changes_the_shape_of_the_report(text):
    """Outside the code spans, the report over hostile text is the report over plain text: the same
    headings, the same rows and cells, the same verdicts."""
    document = _build(dataclasses.replace(_full(), issues=[REFUSAL]))
    plain = report.render_markdown(_with_text(document, "x"))
    hostile = report.render_markdown(_with_text(document, text))

    assert _skeleton(hostile) == _skeleton(plain)
    assert _headings(hostile) == _headings(plain)
    assert plain.count("`Operatorx`") and plain.count("`two exportsx`")
    hostile.encode("utf-8")


def test_a_closed_term_that_is_not_one_is_quoted():
    assert report._term("Partially met") == "Partially met"
    assert report._term("N/A") == "N/A"
    for text in ("**Met**", "www.evil.example", "a | b", "Met\n", "<b>", "a_b", ""):
        assert report._term(text) == report._quote(text)


# --------------------------------------------------------------------------
# A real session
# --------------------------------------------------------------------------


def _real_bundle(root) -> report.Bundle:
    document = test_assessment_report_schema._view_document(root)
    scope = scope_resolver.resolve_scope(_epb_selection.load_profile("architecture-only"))
    return _with_rules(
        _bundle_of(document),
        applicability=scope["applicable_criteria"],
        resolved_gates=scope["applicable_gates"],
    )


def test_a_real_session_is_reported_and_every_basis_resolves(recorded):
    bundle = _real_bundle(recorded)
    document = _build(bundle)

    _assert_valid(document)
    assert document["issues"] == []
    assert _ids_in_a_basis(document) <= _ids_put_in(bundle)
    markdown = report.render_markdown(document)
    (row,) = [
        line
        for line in _section(markdown, "## Appendix A — Full criterion verdict table").splitlines()
        if line.startswith("| `D1.2` |")
    ]
    assert "| assessed | **Not met** | — |" in row and "artifact-finding: " in row
    assert "- **Decision-state cap:** Exploratory only" in markdown
    assert "contradicted: checkpoint-contradicts-comparison: " in _section(markdown, I2)
    assert report.render_markdown(_build(_real_bundle(recorded))) == markdown


def test_a_damaged_real_session_shows_each_lost_comparison(recorded, tmp_path):
    root = Path(shutil.copytree(recorded, tmp_path / "session"))
    layout = session_manifest._load_layout(root)
    for name in session_manifest.comparison_objects(layout):
        (root / layout.objects[name]).write_text("{}", encoding="utf-8")
    document = _build(_real_bundle(root))

    _assert_valid(document)
    assert document["comparisons"] == [None, None]
    assert {"content-hash-mismatch", "record-unreadable"} <= {
        issue["code"] for issue in document["issues"]
    }
    section = _section(report.render_markdown(document), I2)
    for position in ("comparisons[0]", "comparisons[1]"):
        assert f"| `{position}` | **Could not be read.**" in section
    assert "contradiction by the comparison not established" in section


# --------------------------------------------------------------------------
# Purity and the packaging declaration
# --------------------------------------------------------------------------


def test_the_module_imports_no_tools_and_does_no_io():
    source = MODULE_PATH.read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.MULTILINE)

    assert set(imports) == {
        "__future__", "collections.abc", "dataclasses", "re", "typing", "unicodedata"
    }  # fmt: skip
    assert re.search(r"\b(?:open|__import__)\(", source) is None


def test_the_statuses_are_the_vocabularys():
    assert [report.STATUS_DRAFT, report.STATUS_PUBLISHED] == test_verdicts.VOCABULARY[
        "report_status"
    ]["enum"]
    assert set(report._ENVELOPES) == set(test_verdicts.VOCABULARY["assessment_envelope"]["enum"])
    assert set(report._OUTCOMES) == set(test_verdicts.VOCABULARY["criterion_verdict"]["enum"])


def test_the_module_is_declared_in_the_packaging_inventory():
    declared = _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert "tools/assessment/report.py" in declared
    assert declared <= _wheel_inventory.REQUIRED_MODULES
