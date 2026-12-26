"""What the workbench tells its user to do next.

The services are called by the command line, by Python code and over the protocol, and each of them
shows the message as it is. So a message that says what to do next names an `xavet` command, which is
right for all three, and never a Python function or its argument.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Iterator

from tools.assessment import workbench
from tools.assessment.tests._documented_commands import prose_faults

WORKBENCH_DIR = Path(workbench.__file__).resolve().parent

_KEYWORD_ARGUMENT = re.compile(r"\b[a-z_]+=(?:True|False)\b")

#: The two refusals of a register that no command can produce. They speak to the code that made it.
_TOLD_TO_THE_CALLER = {"load_participant_register"}


def _text(node: ast.AST) -> str:
    """A string expression as one text, with `...` for each part that only a run can fill in."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(map(_text, node.values))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text(node.left) + _text(node.right)
    return "..."


def _texts(tree: ast.AST) -> Iterator[str]:
    """Every string expression of a module that is a sentence, docstrings aside."""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) and " " in _text(node):
            yield _text(node)
        else:
            yield from _texts(node)


_TREES = {
    path.relative_to(WORKBENCH_DIR).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
    for path in sorted(WORKBENCH_DIR.rglob("*.py"))
}

#: The functions of the services and of the modules beside them, by names no sentence uses.
_FUNCTIONS = {
    node.name
    for tree in _TREES.values()
    for node in tree.body
    if isinstance(node, ast.FunctionDef) and "_" in node.name.strip("_")
}


def _python_in(text: str) -> set[str]:
    named = _FUNCTIONS.intersection(re.findall(r"\w+", text)) - _TOLD_TO_THE_CALLER
    return named.union(_KEYWORD_ARGUMENT.findall(text))


def test_no_message_names_a_python_call():
    named = {
        (module, name)
        for module, tree in _TREES.items()
        for text in _texts(tree)
        for name in _python_in(text)
    }

    assert named == set()


def test_every_command_a_message_names_exists():
    messages = [text for tree in _TREES.values() for text in _texts(tree) if "`xavet " in text]
    checks = [prose_faults(message, every_option=False) for message in messages]

    assert [check.faults for check in checks if check.faults] == []
    assert sum(check.commands_seen for check in checks) >= 10


def test_the_scan_sees_what_it_looks_for():
    source = (
        'def f():\n    "Run freeze_plan now."\n    g(f"Run {x} " + "freeze_plan(confirmed=True).")'
    )
    (text,) = _texts(ast.parse(source))

    assert text == "Run ... freeze_plan(confirmed=True)."
    assert _python_in(text) == {"freeze_plan", "confirmed=True"}
