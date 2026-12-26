"""Smoke test for Task 1: the harness skeleton imports and exposes `main(path)`.

This is the first, TDD-style test in the harness test suite: it only asserts
the module shape (import + callable signature + structured return value), not
any real validation logic — that lands in later tasks.
"""

import inspect
from pathlib import Path

from tools.harness import validate


def test_validate_module_imports():
    assert validate is not None


def test_validate_exposes_main_callable():
    assert hasattr(validate, "main")
    assert callable(validate.main)


def test_main_accepts_a_single_path_argument():
    signature = inspect.signature(validate.main)
    params = list(signature.parameters.values())
    assert len(params) == 1
    assert params[0].name == "path"


def test_main_returns_a_structured_result(tmp_path):
    # Task 1 established this shape when zero checks were wired in yet ("a
    # currently empty structured result"); Task 13 wires in all 9 checks
    # (schema/source/arxml/behavior/trace/contracts/vectors/expected/
    # resolver), so a reference-less tmp_path now reports 9 failing checks
    # instead of an empty, vacuously-ok list -- the shape below (path + list
    # of CheckResult, `.ok` derived from them) is exactly what Task 1 fixed
    # and every later task has preserved. The real reference tree's ok==True
    # case is covered by tools/harness/tests/test_validate_normal.py.
    result = validate.main(str(tmp_path))

    # Structured: has a path and a list of checks, not a bare bool/dict.
    assert isinstance(result.reference_path, Path)
    assert isinstance(result.checks, list)
    assert all(isinstance(c, validate.CheckResult) for c in result.checks)

    # All 9 Task 13 checks run (and fail gracefully, never crash) even
    # against a reference tree that doesn't exist.
    assert len(result.checks) == 9
    assert result.ok is False
