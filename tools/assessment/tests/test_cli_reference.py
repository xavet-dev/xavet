"""`docs/assessor-workbench-cli.md` says what the program has: no command, option, value, exit code or
issue code more, and none less.

The tables of the document are read and compared with the real parser, the constants of the program
and its source; `_issue_codes.py` follows the codes through the source. The tests run no command. They
do not check the keys of `data` or what the text says about an option. `test_open_documents.py` checks
the links, the files and the commands that the text names.

`differences(text)` names everything in which a text and the program differ, so that the tests at the
end of this file can ask it about a text with a planted fault.
"""

from __future__ import annotations

import argparse
import ast
import re
from functools import cache
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

from tools.assessment.tests._documented_commands import OUTPUT_LANGUAGE, PROGRAM, blocks, verbs
from tools.assessment.tests._issue_codes import raised_codes
from tools.assessment.tests._wheel_inventory import REPO_ROOT
from tools.assessment.workbench.cli import main as cli_main

REFERENCE = "docs/assessor-workbench-cli.md"

#: The sections that other files cite by number, and a word that each title must keep. The files that
#: cite 4.2 and 4.6 are pinned: nobody can follow a new number there.
CITED_SECTIONS = {
    "4.2": "`data`",
    "4.4": "`xavet arxml validate`",
    "4.5": "`xavet arxml read`",
    "4.6": "`xavet arxml compare`",
}

PINNED_CITATIONS = {
    "reference/epb/PROVENANCE.md": "4.6",
    "tools/assessment/workbench/protocol/schemas/protocol-service-result.schema.json": "4.2",
}

#: Every command accepts these. Section 4.1 describes them, and the table of commands leaves them out.
GLOBAL_OPTIONS = {"--workspace", "--format", "--help"}

#: The parser keeps every value of these and then refuses a second one.
GIVEN_ONCE = {
    ("arxml read", "--file"),
    ("session evidence-add", "--checkpoint"),
    ("session evidence-resolve", "--checkpoint"),
}

#: What the table of exit codes calls each constant of `cli/main.py`.
EXIT_CODES = {
    "EXIT_SUCCESS": "Success",
    "EXIT_ISSUE": "issue",
    "EXIT_USAGE": "wrong command line",
    "EXIT_INTERNAL": "defect",
}

#: The code arguments whose value the source does not tell, and why each adds no code of its own.
UNTOLD_CODES = {
    "workbench/bound_plan.py: _unverified_issues: entry['status']": (
        "the code of an issue made elsewhere, kept as the status of an artifact of the plan"
    ),
    "workbench/report_assembly.py: assemble_bundle: entry['status']": (
        "the same status of `bound_plan.verify_plan_binding`"
    ),
    "workbench/plan_service.py: _plan_integrity_issues: finding['issue_type']": (
        "the family that section 5.3 names and does not list: a finding of the plan's integrity check"
    ),
}

_SLUG = re.compile(r"`([a-z][a-z0-9]*(?:-[a-z0-9]+)+)`")


class Option(NamedTuple):
    required: bool
    repeatable: bool


class RaisedCodes(NamedTuple):
    codes: frozenset[str]
    untold: tuple[str, ...]


# --------------------------------------------------------------------------
# Reading the document
# --------------------------------------------------------------------------


def _sections(text: str) -> dict[str, tuple[str, str]]:
    """Number -> title and body of every numbered section; a body ends at the next numbered title."""
    found = list(re.finditer(r"(?m)^#{2,3} (\d+(?:\.\d+)?)\.? (.+)$", text))
    ends = [match.start() for match in found[1:]] + [len(text)]
    return {m.group(1): (m.group(2), text[m.end() : end]) for m, end in zip(found, ends)}


def _tables(text: str, *header: str) -> list[list[str]]:
    """The cells of every row below a table header that begins with `header`."""
    rows: list[list[str]] = []
    reading = False
    for line in text.splitlines():
        if not line.startswith("|"):
            reading = False
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[: len(header)] == list(header):
            reading = True
        elif reading and set(cells[0]) != {"-"}:
            rows.append(cells)
    return rows


def _command_table(text: str) -> dict[str, tuple[dict[str, Option], str]]:
    """Command -> its options and the `Writes` cell."""
    commands = {}
    for name, options, writes in _tables(text, "Command", "Options", "Writes"):
        stated = {}
        for part in re.findall(r"\[[^\]]+\]|[^,\[\]]+", options):
            for option, repeatable in re.findall(r"`(--[a-z-]+)`( …)?", part):
                stated[option] = Option(not part.startswith("["), bool(repeatable))
        assert name.strip("`") not in commands, f"{name} has two rows"
        commands[name.strip("`")] = (stated, writes)
    return commands


def _issue_codes(text: str) -> list[str]:
    return [code for row in _tables(text, "Code", "Meaning") for code in _SLUG.findall(row[0])]


# --------------------------------------------------------------------------
# Asking the program
# --------------------------------------------------------------------------


def _long_name(action: argparse.Action) -> str:
    return action.option_strings[-1]


def _program_options(command: str, parser: argparse.ArgumentParser) -> dict[str, Option]:
    alternatives = {
        _long_name(action): group.required
        for group in parser._mutually_exclusive_groups
        for action in group._group_actions
    }
    return {
        name: Option(
            alternatives.get(name, action.required),
            isinstance(action, argparse._AppendAction) and (command, name) not in GIVEN_ONCE,
        )
        for action in parser._actions
        if (name := _long_name(action)) not in GLOBAL_OPTIONS
    }


def _program_commands() -> dict[str, dict[str, Option]]:
    return {
        f"{group} {verb}": _program_options(f"{group} {verb}", parser)
        for (group, verb), parser in verbs().items()
    }


def _program_values() -> dict[str, set[str]]:
    """Option -> its closed set of values, by the name that the table of values uses."""
    values: dict[str, set[str]] = {}
    for (_, verb), parser in verbs().items():
        for action in parser._actions:
            name = _long_name(action)
            if action.choices and name not in GLOBAL_OPTIONS:
                key = f"{verb} {name}" if name == "--kind" else name
                values.setdefault(key, set()).update(map(str, action.choices))
    vocabulary = yaml.safe_load(
        (REPO_ROOT / "tools/assessment/catalog/vocabulary.yaml").read_text(encoding="utf-8")
    )
    return {**values, "--role": set(vocabulary["$defs"]["participant_role"]["enum"])}


def _source_files(folder: str) -> list[Path]:
    root = REPO_ROOT / "tools" / "assessment"
    return [path for path in (root / folder).rglob("*.py") if root / "tests" not in path.parents]


@cache
def _raised_codes() -> RaisedCodes:
    """The codes that the program writes, and the arguments whose value cannot be told. The protocol
    has codes of its own."""
    files = [path for path in _source_files(".") if "protocol" not in path.parts]
    codes, untold = raised_codes(REPO_ROOT / "tools" / "assessment", files)
    return RaisedCodes(frozenset(codes), tuple(untold))


def _literals() -> set[str]:
    return {
        node.value
        for path in _source_files(".")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


# --------------------------------------------------------------------------
# The comparison
# --------------------------------------------------------------------------


def _missing_and_invented(what: str, documented: set, real: set) -> list[str]:
    return [f"{what} {name}: not in the document" for name in sorted(real - documented)] + [
        f"{what} {name}: not in the program" for name in sorted(documented - real)
    ]


def differences(text: str) -> list[str]:
    """Every command, option, value, exit code and issue code in which `text` and the program
    differ."""
    documented, real = _command_table(text), _program_commands()
    found = _missing_and_invented("command", set(documented), set(real))
    for command in sorted(set(documented) & set(real)):
        stated, options = documented[command][0], real[command]
        found += _missing_and_invented(f"{command}: option", set(stated), set(options))
        found += [
            f"{command}: option {name}: documented as {stated[name]}, is {options[name]}"
            for name in sorted(set(stated) & set(options))
            if stated[name] != options[name]
        ]

    named = {row[0].strip("`"): row[1] for row in _tables(text, "Option", "Values")}
    values = _program_values()
    found += _missing_and_invented("values of", set(named), set(values))
    for option in sorted(set(named) & set(values)):
        stated_values = set(re.findall(r"`([^`]+)`", named[option]))
        found += _missing_and_invented(f"value of {option}:", stated_values, values[option])

    exits = {row[0].strip("*"): row[1] for row in _tables(text, "Exit code", "Meaning")}
    constants = {str(getattr(cli_main, name)): word for name, word in EXIT_CODES.items()}
    found += _missing_and_invented("exit code", set(exits), set(constants))
    found += [
        f"exit code {code}: does not say {constants[code]!r}"
        for code in sorted(set(exits) & set(constants))
        if constants[code] not in exits[code]
    ]
    found += _missing_and_invented(
        "issue code", set(_issue_codes(text)), set(_raised_codes().codes)
    )
    return found


@pytest.fixture(scope="module")
def reference() -> str:
    return (REPO_ROOT / REFERENCE).read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------


def test_the_document_and_the_program_agree(reference):
    assert differences(reference) == []


def test_every_exit_code_of_the_program_is_known_here():
    assert set(EXIT_CODES) == {name for name in vars(cli_main) if name.startswith("EXIT_")}


def test_the_writes_column_follows_the_options(reference):
    """Every command that changes a workspace or a session takes `--actor`, and no other one does."""
    for command, (options, writes) in _command_table(reference).items():
        assert ("--actor" in options) == (not writes.startswith("no")), command
        if "--confirm" in options:
            assert "`--confirm`" in writes or "`--publish`" in writes, command
        else:
            assert "`--confirm`" not in writes, command


def test_every_command_has_its_data_keys(reference):
    rows = _tables(_sections(reference)["4.2"][1], "Command", "Keys of `data`")
    named = {name for row in rows for name in re.findall(r"`([^`]+)`", row[0])}
    assert {" ".join(name.split()[:2]) for name in named} == set(_program_commands())


def test_the_issue_codes_are_those_of_the_program(reference):
    """`differences` compares the two sets. Here: every code is a literal of the source, and every
    argument whose value the reading cannot tell is known and adds no code."""
    codes = _issue_codes(reference)
    assert sorted(codes) == sorted(set(codes)), "a code has two rows"
    assert len(codes) > 150
    assert set(codes) - _literals() == set()
    assert list(_raised_codes().untold) == sorted(UNTOLD_CODES)


def test_the_cited_sections_keep_their_numbers_and_subjects(reference):
    sections = _sections(reference)
    for number, subject in CITED_SECTIONS.items():
        assert subject in sections[number][0], number
    assert "parity contract" in sections["4.2"][1]
    comparison = " ".join(sections["4.6"][1].split())
    assert "neither EPB document alone compares clean" in comparison
    assert "The document to compare, exactly one." in comparison


@pytest.mark.parametrize(("path", "number"), PINNED_CITATIONS.items())
def test_the_pinned_files_cite_these_sections(path, number):
    """The reason why the numbers are fixed. A citation that goes away frees its number."""
    cited = re.findall(
        rf"{re.escape(REFERENCE)}`?\s+(?:§|section )(\d+(?:\.\d+)?)",
        (REPO_ROOT / path).read_text(encoding="utf-8"),
    )
    assert cited == [number]


def test_every_section_the_document_refers_to_exists(reference):
    sections = _sections(reference)
    own = re.sub(r"[Ss]ection \d+ of (?:the user guide|every report)", "", reference)
    cited = {
        number
        for group in re.findall(r"[Ss]ections? (\d[\d.]*\d|\d)((?:(?:,| and) \d[\d.]*)*)", own)
        for number in re.findall(r"\d+(?:\.\d+)?", " ".join(group))
    }
    assert cited
    assert cited <= set(sections), sorted(cited - set(sections))


def test_the_blocks_hold_no_command(reference):
    """The guide shows commands, and its test parses them. One in this document would be read by none."""
    assert {block.language for block in blocks(reference)} <= {OUTPUT_LANGUAGE, "json", "yaml"}
    assert not [
        block for block in blocks(reference) if re.search(rf"(?m)^\s*\$? ?{PROGRAM} ", block.text)
    ]


# --------------------------------------------------------------------------
# The check itself: a planted fault is reported by name
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "report"),
    [
        pytest.param(
            "| `scope show` | none | no |\n",
            "",
            "command scope show: not in the document",
            id="a command is missing",
        ),
        pytest.param(
            "| `scope show` | none | no |\n",
            "| `scope show` | none | no |\n| `scope edit` | none | no |\n",
            "command scope edit: not in the program",
            id="a command is invented",
        ),
        pytest.param(
            "[`--accept-outstanding-gates`], ",
            "",
            "session close: option --accept-outstanding-gates: not in the document",
            id="an option is missing",
        ),
        pytest.param(
            "| `arxml read` | `--file`, ",
            "| `arxml read` | `--file`, [`--quiet`], ",
            "arxml read: option --quiet: not in the program",
            id="an option is invented",
        ),
        pytest.param(
            "| `session init` | `--from-frozen`,",
            "| `session init` | [`--from-frozen`],",
            "session init: option --from-frozen: documented as Option(required=False, "
            "repeatable=False), is Option(required=True, repeatable=False)",
            id="a required option is shown as optional",
        ),
        pytest.param(
            "| `--gate` | `G0`, ",
            "| `--gate` | ",
            "value of --gate: G0: not in the document",
            id="a value is missing",
        ),
        pytest.param(
            "| **3** | A defect",
            "| **4** | A defect",
            "exit code 3: not in the document",
            id="an exit code is missing",
        ),
        pytest.param(
            "| **1** | At least one issue.",
            "| **1** | A wrong command line.",
            "exit code 1: does not say 'issue'",
            id="an exit code has another meaning",
        ),
        pytest.param(
            "| `plan-assessment-failed` | The profile and the reference give no plan. |\n",
            "",
            "issue code plan-assessment-failed: not in the document",
            id="an issue code given through a helper is missing",
        ),
        pytest.param(
            "| `record-unreadable`, `basis-unresolved` |",
            "| `record-unreadable` |",
            "issue code basis-unresolved: not in the document",
            id="an issue code given through a constant is missing",
        ),
        pytest.param(
            "| `plan-assessment-failed` |",
            "| `plan-assessment-failed`, `plan-assessment-lost` |",
            "issue code plan-assessment-lost: not in the program",
            id="an issue code is invented",
        ),
    ],
)
def test_a_fault_is_reported_by_name(reference, old, new, report):
    assert reference.count(old) == 1
    assert report in differences(reference.replace(old, new))
