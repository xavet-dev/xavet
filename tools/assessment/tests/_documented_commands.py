"""Reads the `xavet` commands out of a Markdown document, and asks the real parser about them.

:func:`commands_in` reads a small, stated part of the shell language, and raises
:class:`UnreadableBlock` on everything else. A block that it cannot read is a failure, never a block
that is skipped:

- a line that ends with a backslash continues on the next line; a comment is dropped;
- `;`, `&&`, `||`, `|` and parentheses, `$(...)` included, separate commands; `<` and `>` take the next
  word away;
- `NAME=value` and `export NAME=value` set a variable, and a later `$NAME` is replaced by that value.
  Where the value is the output of a command, or is read by `read`, `$NAME` stays as it is written. A
  variable that nothing has set is an error, except `$HOME`;
- `for NAME in a b c` gives every command of its body once for each value. A command with two words
  that take the values of a loop is an error;
- a prompt (`$ ` or `> `) is an error: the blocks are made to be copied. So are a `~~~` fence, an
  indented block, the program called by its path or through a variable, and a command inside quotes.

:func:`prose_faults` looks up the commands and options that the code spans of the text name.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import shlex
from typing import Iterable, Iterator, NamedTuple, Optional

from tools.assessment.workbench.cli import main as cli_main

PROGRAM = cli_main.PROGRAM_NAME

#: The languages a fenced block may have. A command in a block of another language would be read by
#: nobody, so a document has no other one.
COMMAND_LANGUAGE = "sh"
OUTPUT_LANGUAGE = "text"

_SEPARATORS = {";", "&&", "||", "|", "(", ")", "$("}
_REDIRECTIONS = {"<", ">"}
_KEYWORDS = {"do", "done"}
_ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
_VARIABLE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


class UnreadableBlock(ValueError):
    """A document holds something that :func:`commands_in` does not read."""


class Command(NamedTuple):
    line: int
    argv: tuple[str, ...]


class Block(NamedTuple):
    line: int  # the number of its first line inside the fence
    language: str
    text: str


class ProseCheck(NamedTuple):
    commands_seen: int
    faults: list[str]


# --------------------------------------------------------------------------
# Reading a document
# --------------------------------------------------------------------------


def blocks(markdown: str) -> list[Block]:
    """The fenced blocks of `markdown`, in order."""
    found: list[Block] = []
    opened: Optional[tuple[int, str]] = None
    body: list[str] = []
    previous = ""
    for number, line in enumerate(markdown.splitlines(), 1):
        if opened is None and line.lstrip().startswith("~~~"):
            raise UnreadableBlock(f"line {number}: a block fenced with ~~~")
        if opened is None and not previous.strip() and re.match(r" {4,}\S|\t", line):
            raise UnreadableBlock(f"line {number}: an indented block")
        previous = line
        if not line.lstrip().startswith("```"):
            body.append(line)
        elif opened is None:
            opened, body = (number + 1, line.strip()[3:]), []
        elif line.strip() == "```":
            found.append(Block(*opened, "\n".join(body)))
            opened = None
        else:
            raise UnreadableBlock(f"line {number}: a fence opens inside a block")
    if opened is not None:
        raise UnreadableBlock(f"line {opened[0] - 1}: the block is never closed")
    return found


def logical_lines(block: Block) -> Iterator[tuple[int, str]]:
    """The lines of a block, continued ones joined, each with the number it starts at."""
    start, parts = block.line, []
    for number, line in enumerate(block.text.splitlines(), block.line):
        if not parts:
            start = number
        if line.endswith("\\"):
            parts.append(line[:-1])
            continue
        yield start, "".join([*parts, line])
        parts = []
    if parts:
        raise UnreadableBlock(f"line {start}: the last line of the block is continued")


def _words(number: int, line: str) -> list[str]:
    """`line` as words and operators, quotes removed and comments dropped."""

    def refuse(what: str) -> UnreadableBlock:
        return UnreadableBlock(f"line {number}: {what}: {line.strip()}")

    if re.match(r"\s*[$>]\s", line):
        raise refuse("a prompt")
    if "`" in line or "<<" in line:
        raise refuse("a backquote or a here-document")
    if re.search(r"[^\s(;|&]#", line):
        raise refuse("a # inside a word")
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        raw = list(lexer)
    except ValueError as exc:
        raise refuse(str(exc)) from exc
    groups = "|".join(group.name for group in cli_main.COMMAND_GROUPS)
    words: list[str] = []
    for word in raw:
        if re.search(rf"{PROGRAM}\s", word) and (
            "$(" in word or re.search(rf"(?<![\w-]){PROGRAM}\s+(?:{groups})\b", word)
        ):
            raise refuse("a command inside quotes")
        if word.endswith(f"/{PROGRAM}"):
            raise refuse("the program called by its path")
        if word and set(word) <= set("();<>|&"):
            operators = re.findall(r"&&|\|\||[();<>|&]", word)
            if any(operator == "&" for operator in operators) or ">>" in word or "&>" in word:
                raise refuse(f"the operator {word}")
            words.extend(operators)
        else:
            words.append(word)
    return words


def without_blocks(markdown: str) -> str:
    return re.sub(r"(?ms)^ *```.*?^ *```$", "", markdown)


def inline_code(markdown: str) -> list[list[str]]:
    """The words of every `code span` outside the blocks. A span may run over the end of a line."""
    prose = without_blocks(markdown)
    if prose.count("`") % 2:
        raise UnreadableBlock("the text holds a code span that is never closed")
    return [span.split() for span in re.findall(r"`([^`]+)`", prose)]


class _Reader:
    """Reads the `sh` blocks of a document in turn, so that a variable set in one is known later."""

    def __init__(self) -> None:
        self.variables: dict[str, list[str]] = {"HOME": ["$HOME"]}
        self.commands: list[Command] = []

    def read(self, number: int, words: list[str]) -> None:
        command: list[str] = []
        skip_next = False
        for position, word in enumerate(words):
            if skip_next:
                skip_next = False
            elif word in _REDIRECTIONS:
                if command and command[-1].isdigit():
                    raise UnreadableBlock(f"line {number}: a redirection of a numbered stream")
                skip_next = True
            elif word in _SEPARATORS:
                opens_substitution = word == "(" and command and command[-1].endswith("$")
                if opens_substitution and not _ASSIGNMENT.fullmatch(command[-1]):
                    raise UnreadableBlock(f"line {number}: a command's output used as a word")
                self._finish(number, command, output=bool(opens_substitution))
                command = []
            else:
                command.append(word)
            if skip_next and position == len(words) - 1:
                raise UnreadableBlock(f"line {number}: a redirection to nothing")
        self._finish(number, command, output=False)

    def _finish(self, number: int, words: list[str], *, output: bool) -> None:
        """One simple command. With `output`, its last word is `NAME=$`, the start of `NAME=$(`."""
        while words and words[0] in _KEYWORDS:
            words = words[1:]
        if words and words[0] == "export":
            words = words[1:]
            if not all(_ASSIGNMENT.fullmatch(word) for word in words):
                raise UnreadableBlock(f"line {number}: an export without a value")
        if words[:1] == ["for"]:
            if len(words) < 4 or words[2] != "in":
                raise UnreadableBlock(f"line {number}: a loop of another form")
            self.variables[words[1]] = [
                value for word in words[3:] for value in self._values(number, word)
            ]
            return
        if words[:2] == ["while", "read"]:
            if len(words) != 4 or words[2] != "-r":
                raise UnreadableBlock(f"line {number}: a loop of another form")
            self.variables[words[3]] = [f"${words[3]}"]
            return
        while words and (assignment := _ASSIGNMENT.fullmatch(words[0])):
            name, value = assignment.groups()
            if len(words) > 1 and not _ASSIGNMENT.fullmatch(words[1]):
                raise UnreadableBlock(f"line {number}: a variable set for one command")
            last = len(words) == 1
            self.variables[name] = (
                [f"${name}"] if output and last and value == "$" else self._values(number, value)
            )
            words = words[1:]
        if words[:1] and words[0].startswith("$"):
            raise UnreadableBlock(f"line {number}: a command named by a variable")
        if words[:1] == [PROGRAM]:
            expanded = [self._values(number, word) for word in words[1:]]
            if sum(len(values) > 1 for values in expanded) > 1:
                raise UnreadableBlock(f"line {number}: two words that take the values of a loop")
            for index in range(max(map(len, expanded), default=1)):
                self.commands.append(
                    Command(number, tuple(v[index] if len(v) > 1 else v[0] for v in expanded))
                )
        elif PROGRAM in words:
            raise UnreadableBlock(f"line {number}: {PROGRAM} is not the first word of its command")

    def _values(self, number: int, word: str) -> list[str]:
        """`word` with its variables replaced: one value, or one for each value of a loop."""
        values = [word]
        for match in _VARIABLE.finditer(word):
            name = match.group(1) or match.group(2)
            if name not in self.variables:
                raise UnreadableBlock(f"line {number}: nothing has set ${name}")
            choices = self.variables[name]
            if len(values) > 1 and len(choices) > 1:
                raise UnreadableBlock(f"line {number}: a word with two loop variables")
            values = [
                value.replace(match.group(0), choice) for value in values for choice in choices
            ]
        return values


def commands_in(markdown: str) -> list[Command]:
    """Every `xavet` command in the `sh` blocks of `markdown`, its variables replaced."""
    reader = _Reader()
    for block in blocks(markdown):
        if block.language == OUTPUT_LANGUAGE:
            for number, line in enumerate(block.text.splitlines(), block.line):
                if re.match(rf"\s*(?:[$>]\s+)?{PROGRAM}\s", line):
                    raise UnreadableBlock(f"line {number}: a command in a block of output")
        elif block.language == COMMAND_LANGUAGE:
            for number, line in logical_lines(block):
                reader.read(number, _words(number, line))
        else:
            raise UnreadableBlock(
                f"line {block.line - 1}: a block of language {block.language!r}; "
                f"a document has {COMMAND_LANGUAGE!r} and {OUTPUT_LANGUAGE!r} only"
            )
    return reader.commands


def command_lines(markdown: str) -> list[int]:
    """The lines of the `sh` blocks that hold the word `xavet`: the commands counted a second way."""
    return [
        number
        for block in blocks(markdown)
        if block.language == COMMAND_LANGUAGE
        for number, line in logical_lines(block)
        if re.search(rf"(?<![\w$-]){PROGRAM}\s", line)
    ]


# --------------------------------------------------------------------------
# Asking the real parser
# --------------------------------------------------------------------------


def _choices(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def verbs() -> dict[tuple[str, str], argparse.ArgumentParser]:
    return {
        (group, verb): parser
        for group, group_parser in _choices(cli_main.build_parser()).items()
        for verb, parser in _choices(group_parser).items()
    }


def options_in(words) -> list[str]:
    return [word.split("=", 1)[0] for word in words if re.match(r"--?[A-Za-z]", word)]


def problem_with(argv) -> Optional[str]:
    """Why the program refuses `argv` as a command line, or `None`.

    `argparse` also accepts the beginning of an option's name, so each option is looked up too: a
    document writes the whole name.
    """
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
        try:
            args = cli_main.build_parser().parse_args(list(argv))
        except SystemExit as stopped:
            if stopped.code == 0:
                return None
            said = stderr.getvalue().strip().splitlines()
            return said[-1] if said else f"refused with exit code {stopped.code} and no message"
    known = verbs()[(args.group, args.command)]._option_string_actions
    shortened = [option for option in options_in(argv) if option not in known]
    return f"not the whole name of an option: {shortened}" if shortened else None


def problems_in(commands: Iterable[Command], path: str) -> list[str]:
    """What the program refuses among the `commands` of the document at `path`."""
    return [
        f"{path}:{command.line}: {' '.join(command.argv)}: {problem}"
        for command in commands
        if (problem := problem_with(command.argv)) is not None
    ]


def prose_faults(markdown: str, *, every_option: bool) -> ProseCheck:
    """How many commands the code spans of `markdown` name, and the spans that the program refuses.

    A span `xavet group verb ...` or `group verb ...` is a command, and its options must be its own.
    `xavet` followed by anything but a group is a fault. With `every_option`, an option in any other
    span must be an option of some command. A span that begins with `python` names another program.
    """
    known = verbs()
    groups = {group.name for group in cli_main.COMMAND_GROUPS}
    any_option = {option for parser in known.values() for option in parser._option_string_actions}
    seen, wrong = 0, []
    for words in inline_code(markdown):
        if words[0] == "python":
            continue
        named = words[1:] if words[0] == PROGRAM else words
        if words[0] == PROGRAM and named and named[0] not in groups:
            wrong.append(" ".join(words))
            continue
        parser = None
        if len(named) > 1 and named[0] in groups:
            seen += 1
            parser = known.get((named[0], named[1]))
            if parser is None:
                wrong.append(" ".join(words))
                continue
        if parser is None and not every_option:
            continue
        options = any_option if parser is None else set(parser._option_string_actions)
        wrong += [" ".join(words) for option in options_in(words) if option not in options]
    return ProseCheck(seen, wrong)
