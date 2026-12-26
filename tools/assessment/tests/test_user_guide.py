"""The commands that `docs/user-guide.md` shows are commands the program accepts.

Every `xavet` command in an `sh` block is read out of the guide and parsed by the real parser. The files
that the commands name are looked up too. The tests run no command, and they do not check what the text
says about one. `_documented_commands.py` states what the reader of the blocks accepts; its tests are at
the end of this file. `test_open_documents.py` checks the commands, options, links and paths in the text.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.assessment.tests._documented_commands import (
    Command,
    UnreadableBlock,
    command_lines,
    commands_in,
    problem_with,
    problems_in,
)
from tools.assessment.tests._wheel_inventory import REPO_ROOT
from tools.assessment.workbench.cli import main as cli_main

GUIDE = "docs/user-guide.md"


@pytest.fixture(scope="module")
def guide() -> str:
    return (REPO_ROOT / GUIDE).read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# The guide
# --------------------------------------------------------------------------


def test_the_parser_accepts_every_command_of_the_guide(guide):
    assert problems_in(commands_in(guide), GUIDE) == []


def test_the_guide_shows_a_command_of_every_group(guide):
    """An extraction that finds nothing would pass the test above."""
    shown = {command.argv[0] for command in commands_in(guide)}
    assert {group.name for group in cli_main.COMMAND_GROUPS} <= shown


def test_the_extraction_finds_every_command_of_the_blocks(guide):
    """Counted a second way: the lines of the `sh` blocks that hold the word `xavet`. No line of the
    guide holds two, and the loop over the gates gives six commands for one line.
    `test_open_documents.py` counts the other documents so."""
    lines = command_lines(guide)
    assert lines
    assert sorted({command.line for command in commands_in(guide)}) == lines


def test_every_file_of_the_repository_the_commands_name_exists(guide):
    """After their variables are replaced; `test_open_documents.py` checks the text. `docs/dev/` is a
    folder of the example's SUT."""
    named = {
        word.strip("/")
        for command in commands_in(guide)
        for word in command.argv
        if word.startswith(("tools/", "reference/", "docs/")) and not word.startswith("docs/dev/")
    }
    assert len(named) > 5
    missing = sorted(name for name in named if not Path(REPO_ROOT, name).exists())
    assert missing == []


# --------------------------------------------------------------------------
# The check itself: what it refuses, and what it reads
# --------------------------------------------------------------------------


def _sh(text: str) -> str:
    return f"```sh\n{text}\n```\n"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("--control-point 0", "--controlpoint 0", id="a misspelled option"),
        pytest.param("--performed-by op-1", "--performed op-1", id="a shortened option"),
        pytest.param("xavet session trial-start", "xavet session begin-trial", id="a renamed verb"),
        pytest.param("xavet scope show", "xavet scopes show", id="an unknown group"),
        pytest.param("--kind log", "--kind logfile", id="a value outside a closed set"),
        pytest.param("G0 G1 G2 G3 G4 G5", "G0 G1 G2 G3 G4 G6", id="a wrong value in a loop"),
        pytest.param(' --actor "$ME" --confirm', " --confirm", id="a missing required option"),
    ],
)
def test_a_wrong_command_in_the_guide_is_reported(guide, old, new):
    assert old in guide
    assert problems_in(commands_in(guide.replace(old, new)), GUIDE)


def test_a_refusal_without_a_message_is_still_reported(monkeypatch):
    class Silent:
        def parse_args(self, argv):
            raise SystemExit(2)

    monkeypatch.setattr(cli_main, "build_parser", Silent)
    assert problem_with(["plan", "show"]) == "refused with exit code 2 and no message"


def test_a_command_is_read_through_continuations_comments_variables_and_loops():
    text = _sh(
        "# a comment: xavet nothing\n"
        'A="$HOME/a b"   # another\n'
        'ID=$(xavet scope show -w "$A" \\\n'
        "  --format json | jq -r .data.id)\n"
        "for G in G0 G1; do\n"
        '  xavet plan build -w "$A/$G" --actor "$ID" > /dev/null || echo "xavet failed"\n'
        "done\n"
        "(cd x && xavet arxml read --file y.arxml)"
    )
    assert commands_in(text) == [
        Command(4, ("scope", "show", "-w", "$HOME/a b", "--format", "json")),
        Command(7, ("plan", "build", "-w", "$HOME/a b/G0", "--actor", "$ID")),
        Command(7, ("plan", "build", "-w", "$HOME/a b/G1", "--actor", "$ID")),
        Command(9, ("arxml", "read", "--file", "y.arxml")),
    ]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_sh("$ xavet scope show"), id="a prompt"),
        pytest.param(_sh('xavet scope show -w "$NOWHERE"'), id="an unset variable"),
        pytest.param(_sh('echo "$(xavet scope show)"'), id="a command inside quotes"),
        pytest.param(_sh("echo `xavet scope show`"), id="backquotes"),
        pytest.param(_sh("cat <<EOF\nxavet scope show\nEOF"), id="a here-document"),
        pytest.param(_sh("xavet scope show \\"), id="a continuation into nothing"),
        pytest.param(_sh("xavet scope show -w 'a"), id="an open quote"),
        pytest.param(_sh("time xavet scope show"), id="a command behind another word"),
        pytest.param(_sh("X=1 xavet scope show"), id="a variable for one command"),
        pytest.param(_sh("xavet scope show &"), id="a command in the background"),
        pytest.param(_sh("xavet scope show 2> x"), id="a numbered stream"),
        pytest.param(_sh(".venv/bin/xavet scope show"), id="the program by its path"),
        pytest.param(_sh("bash -c 'xavet scope show'"), id="a command in a string"),
        pytest.param(_sh('eval "xavet scope show"'), id="a command for eval"),
        pytest.param(_sh('echo "$(xavet\tscope show)"'), id="a tab inside quotes"),
        pytest.param(_sh("X=xavet\n$X scope show"), id="the program by a variable"),
        pytest.param(
            _sh("for A in a b; do for B in x y; do xavet scope show -w $A --actor $B; done; done"),
            id="two words with the values of a loop",
        ),
        pytest.param("~~~sh\nxavet scope show\n~~~\n", id="a tilde fence"),
        pytest.param("text\n\n    xavet scope show\n", id="an indented block"),
        pytest.param("```bash\nxavet scope show\n```\n", id="another language"),
        pytest.param("```\nxavet scope show\n```\n", id="no language"),
        pytest.param("```text\nxavet scope show\n```\n", id="a command among output"),
        pytest.param("```sh\nxavet scope show\n", id="an open block"),
    ],
)
def test_a_block_that_cannot_be_read_is_an_error(text):
    with pytest.raises(UnreadableBlock):
        commands_in(text)
