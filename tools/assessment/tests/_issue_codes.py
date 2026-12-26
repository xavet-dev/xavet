"""The issue codes that the program can write, read out of its source by following the values.

A code reaches the user in three forms: `Issue(...)`, `WorkbenchError(code=...)`, and a dict with the
keys `code` and `message`, the form that `Issue.to_json` writes. The expression given there as the code
is followed:

- a string is a code;
- a module constant (`NAME = "..."`) is its value, also where it is imported or read as `module.NAME`;
- a local name is every value that its function assigns to it: directly, as a row of a loop over a
  table, or as a part of a row taken out of a table by position. A table is a literal, a local name
  that only literals are assigned to, or a module constant that holds a literal;
- a parameter makes its function a form of its own, so the codes that its callers give are read. This
  repeats until no function is added;
- `x.code` and `x["code"]` pass on the code of an issue that was made elsewhere, and add nothing.

Every other expression is returned as an argument whose value cannot be told, with its file and its
function, so that a new one is seen.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, Optional, Union

_Function = Union[ast.FunctionDef, ast.AsyncFunctionDef]
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_LITERALS = (ast.Tuple, ast.List, ast.Set, ast.Dict)

#: The forms that make an issue: the file that defines one and its name -> the position of the code
#: among the arguments (`None` if it is given by keyword only) and the keyword.
_ISSUE_FORMS = {
    ("workbench/errors.py", "Issue"): {(0, "code")},
    ("workbench/errors.py", "WorkbenchError"): {(None, "code")},
}


class _Module:
    def __init__(self, path: Path, root: Path) -> None:
        self.name = path.relative_to(root).as_posix()
        self.tree = ast.parse(path.read_text(encoding="utf-8"))
        self.parents = {
            child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)
        }
        self.defined = {
            node.name for node in self.tree.body if isinstance(node, (*_FUNCTIONS, ast.ClassDef))
        }
        self.constants = {
            target.id: node.value
            for node in self.tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            if isinstance(target, ast.Name)
        }

    def outer(self, node: ast.AST, kinds) -> Optional[ast.AST]:
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, kinds):
                return node
        return None


class _Reader:
    def __init__(self, modules: list[_Module]) -> None:
        self.modules = modules
        self.forms = {key: set(value) for key, value in _ISSUE_FORMS.items()}
        self.constants: dict[str, list[ast.expr]] = {}
        for module in modules:
            for name, value in module.constants.items():
                self.constants.setdefault(name, []).append(value)
        self.added = False

    def given(self, module: _Module) -> Iterable[ast.expr]:
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Call):
                for position, keyword in self._forms_called(module, node):
                    if position is not None and position < len(node.args):
                        yield node.args[position]
                    yield from (word.value for word in node.keywords if word.arg == keyword)
            elif isinstance(node, ast.Dict):
                keys = {_string(key): value for key, value in zip(node.keys, node.values)}
                if {"code", "message"} <= set(keys):
                    yield keys["code"]

    def _forms_called(self, module: _Module, call: ast.Call) -> set[tuple[Optional[int], str]]:
        """A bare name is the module's own function if it has one; anything else may be any."""
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if isinstance(call.func, ast.Name) and name in module.defined:
            return self.forms.get((module.name, name), set())
        return {
            form for (_, called), forms in self.forms.items() if called == name for form in forms
        }

    def _add(self, module: _Module, function: _Function, parameter: str) -> None:
        name = function.name
        if name == "__init__":
            name = getattr(module.outer(function, ast.ClassDef), "name", name)
        positional = _positional(function)
        form = (positional.index(parameter) if parameter in positional else None, parameter)
        if form not in self.forms.setdefault((module.name, name), set()):
            self.forms[(module.name, name)].add(form)
            self.added = True

    def values(self, module: _Module, expr: Optional[ast.expr]) -> Optional[set[str]]:
        """The codes that `expr` can be, or `None` when that cannot be told."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return {expr.value}
        if isinstance(expr, ast.IfExp):
            return self._union(module, [expr.body, expr.orelse])
        if isinstance(expr, ast.Attribute):
            return (
                set() if expr.attr == "code" else self._union(module, self.constants.get(expr.attr))
            )
        if isinstance(expr, ast.Subscript):
            return set() if _string(expr.slice) == "code" else None
        if isinstance(expr, ast.Name):
            function = module.outer(expr, _FUNCTIONS)
            if function is None:
                return self._union(module, self.constants.get(expr.id))
            assert isinstance(function, _FUNCTIONS)
            if expr.id in _parameters(function):
                self._add(module, function, expr.id)
                return set()
            if _assigned(function, expr.id):
                return self._union(module, self._bound(module, function, expr.id))
            return self._union(module, self.constants.get(expr.id))
        return None

    def _union(self, module: _Module, exprs: Optional[list]) -> Optional[set[str]]:
        found = [self.values(module, expr) for expr in exprs or [None]]
        return None if any(value is None for value in found) else set().union(*found)

    def _bound(self, module: _Module, function: _Function, name: str) -> Optional[list]:
        """Every value that `function` gives to `name`; a `None` among them cannot be told."""
        found: list = []
        for node in ast.walk(function):
            if isinstance(node, ast.Assign):
                value = node.value
                rows = (
                    self._entries(module, function, value.value)
                    if isinstance(value, ast.Subscript)
                    else None
                )
                pairs = [(target, [value] if rows is None else rows) for target in node.targets]
            elif isinstance(node, (ast.For, ast.comprehension)):
                pairs = [(node.target, self._rows(module, function, node.iter))]
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
                pairs = [(node.target, None)]
            else:
                continue
            for target, rows in pairs:
                if _binds(target, name):
                    found += (
                        [_part(target, row, name) for row in rows] if rows is not None else [None]
                    )
        return found

    def _rows(self, module: _Module, function: _Function, expr: ast.expr) -> Optional[list]:
        """The rows of a loop over `expr`, where `expr` is a table."""
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and not expr.args:
            table = self._table(module, function, expr.func.value)
            if not isinstance(table, ast.Dict):
                return None
            if expr.func.attr == "items":
                return [ast.Tuple(elts=[k, v]) for k, v in zip(table.keys, table.values)]
            return list(table.values) if expr.func.attr == "values" else None
        table = self._table(module, function, expr)
        return list(table.keys) if isinstance(table, ast.Dict) else getattr(table, "elts", None)

    def _entries(self, module: _Module, function: _Function, expr: ast.expr) -> Optional[list]:
        """What `expr[...]` can be, where `expr` is a table."""
        table = self._table(module, function, expr)
        return list(table.values) if isinstance(table, ast.Dict) else getattr(table, "elts", None)

    def _table(self, module: _Module, function: _Function, expr: ast.expr) -> Optional[ast.expr]:
        if isinstance(expr, _LITERALS):
            return expr
        if not isinstance(expr, ast.Name):
            return None
        if not _assigned(function, expr.id):
            constant = module.constants.get(expr.id)
            return constant if isinstance(constant, _LITERALS) else None
        parts = []
        for node in ast.walk(function):
            if isinstance(node, (ast.Assign, ast.AugAssign)) and any(
                _binds(target, expr.id)
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            ):
                if not isinstance(node.value, (ast.List, ast.Tuple)):
                    return None
                parts += node.value.elts
            elif isinstance(node, (ast.For, ast.comprehension, ast.AnnAssign, ast.NamedExpr)):
                if _binds(node.target, expr.id):
                    return None
        return ast.List(elts=parts)


def _string(node) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _positional(function: _Function) -> list[str]:
    names = [argument.arg for argument in [*function.args.posonlyargs, *function.args.args]]
    return names[1:] if names[:1] in (["self"], ["cls"]) else names


def _parameters(function: _Function) -> set[str]:
    return {*_positional(function), *(argument.arg for argument in function.args.kwonlyargs)}


def _binds(target: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
        for node in ast.walk(target)
    )


def _assigned(function: _Function, name: str) -> bool:
    return any(_binds(node, name) for node in ast.walk(function) if isinstance(node, ast.Name))


def _part(target: ast.expr, row: ast.expr, name: str) -> Optional[ast.expr]:
    """The part of `row` that `target` gives to `name`."""
    if isinstance(target, ast.Name):
        return row
    if not (isinstance(target, ast.Tuple) and isinstance(row, ast.Tuple)):
        return None
    if len(target.elts) != len(row.elts):
        return None
    return next((_part(t, r, name) for t, r in zip(target.elts, row.elts) if _binds(t, name)), None)


def raised_codes(root: Path, files: Iterable[Path]) -> tuple[set[str], list[str]]:
    """The codes found in `files`, and each argument whose value cannot be told."""
    reader = _Reader([_Module(path, root) for path in files])
    while True:
        reader.added = False
        codes: set[str] = set()
        untold: list[str] = []
        for module in reader.modules:
            for expr in reader.given(module):
                found = reader.values(module, expr)
                if found is None:
                    where = getattr(module.outer(expr, _FUNCTIONS), "name", "<module>")
                    untold.append(f"{module.name}: {where}: {ast.unparse(expr)}")
                else:
                    codes |= found
        if not reader.added:
            return codes, sorted(untold)
