"""`tools/assessment/workbench/errors.py` unit tests.

`errors.py` is the workbench application service's whole error/result vocabulary: every public
service function returns a `Result` instead of raising ("Result, never raise, at
the public application-service boundary"), every problem inside one is an `Issue`, and the three
documented raising primitives (`_load_layout`, `WorkspaceLayout.path_for`,
`storage.read_content_addressed_object`) raise `WorkbenchError`, which every public function catches
at its own boundary and converts back into a `Result`.

Two invariants this suite pins down, because the rest of M2Da (and M2Db's stdio protocol, which
serializes these DTOs verbatim) depends on both:

1. **`ok == (issues == ())` in both directions** -- `ok` is *derived*, never an independently
   settable field, so a "successful" result carrying issues (or a failed one carrying none) is
   unconstructible rather than merely discouraged.
2. **`Result` round-trips through plain JSON** -- `to_json()` produces a plain tree
   (`json.dumps`-able with no custom encoder) and `from_json()` reconstructs an equal object, which
   is what makes the CLI's `--format json` "emit exactly the underlying `Result`'s JSON" contract
   (Overview point 4) a re-parse, not a re-format.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import re
import sys
from collections.abc import Mapping

import pytest

from tools.assessment.workbench.errors import (
    MAX_NESTING_DEPTH,
    RECURSION_DEPTH_VALIDATOR,
    Issue,
    NestingTooDeep,
    Result,
    WorkbenchError,
    json_tree_defect,
    parse_json,
    refuse_deep_tree,
    validate_tree,
)

# --------------------------------------------------------------------------
# Issue shape
# --------------------------------------------------------------------------


def test_issue_carries_code_message_and_optional_location():
    issue = Issue(code="unaudited-prior-operation", message="prior operation has no audit entry")
    assert issue.code == "unaudited-prior-operation"
    assert issue.message == "prior operation has no audit entry"
    assert issue.location == ""

    located = Issue(code="path-escape", message="escapes the workspace", location="objects.profile")
    assert located.location == "objects.profile"


def test_issue_is_frozen_and_value_comparable():
    issue = Issue(code="c", message="m")
    assert issue == Issue(code="c", message="m")
    assert issue != Issue(code="c", message="other")
    with pytest.raises(dataclasses.FrozenInstanceError):
        issue.code = "changed"  # type: ignore[misc]


def test_issue_json_round_trip():
    issue = Issue(code="audit-log-unreadable", message="line 3 is not JSON", location="audit/log")
    payload = issue.to_json()
    assert payload == {
        "code": "audit-log-unreadable",
        "message": "line 3 is not JSON",
        "location": "audit/log",
    }
    assert Issue.from_json(json.loads(json.dumps(payload))) == issue


def test_issue_from_json_defaults_location_to_empty_string():
    assert Issue.from_json({"code": "c", "message": "m"}).location == ""


def test_issue_requires_a_non_empty_code_and_message():
    with pytest.raises(ValueError):
        Issue(code="", message="m")
    with pytest.raises(ValueError):
        Issue(code="c", message="")


# --------------------------------------------------------------------------
# Result.success / Result.failure
# --------------------------------------------------------------------------


def test_result_success_is_ok_and_carries_no_issues():
    result = Result.success({"status": "new"})
    assert result.ok is True
    assert result.issues == ()
    assert result.data == {"status": "new"}


def test_result_success_defaults_data_to_none():
    result = Result.success()
    assert result.ok is True
    assert result.data is None


def test_result_failure_is_not_ok_and_carries_its_issues():
    issues = [Issue(code="a", message="first"), Issue(code="b", message="second")]
    result = Result.failure(issues)
    assert result.ok is False
    assert result.issues == tuple(issues)
    assert result.data is None


def test_result_failure_accepts_a_single_issue_without_wrapping():
    issue = Issue(code="a", message="first")
    assert Result.failure(issue).issues == (issue,)


def test_result_failure_may_still_carry_data():
    # `validate_workspace` reports issues *and* a descriptor of what it inspected; a failed result
    # is therefore allowed to carry data, unlike a successful one which is never allowed issues.
    result = Result.failure(Issue(code="a", message="first"), data={"checked": 3})
    assert result.ok is False
    assert result.data == {"checked": 3}


def test_result_failure_rejects_an_empty_issue_list():
    with pytest.raises(ValueError):
        Result.failure([])


def test_result_failure_rejects_non_issue_members():
    with pytest.raises(TypeError):
        Result.failure(["not-an-issue"])  # type: ignore[list-item]


# --------------------------------------------------------------------------
# ok == (issues == ()) -- both directions, including the direct constructor
# --------------------------------------------------------------------------


def test_ok_is_true_exactly_when_there_are_no_issues():
    assert Result(data={"any": "thing"}).ok is True
    assert Result(data=None, issues=(Issue(code="a", message="m"),)).ok is False


def test_ok_is_not_an_independently_settable_field():
    # `ok` is derived from `issues`, so there is no field to set inconsistently -- neither via the
    # constructor nor by assignment on the frozen instance.
    assert "ok" not in {f.name for f in dataclasses.fields(Result)}
    with pytest.raises(TypeError):
        Result(data=None, issues=(), ok=True)  # type: ignore[call-arg]
    with pytest.raises((dataclasses.FrozenInstanceError, AttributeError)):
        Result.success().ok = False  # type: ignore[misc]


def test_result_is_frozen_and_value_comparable():
    assert Result.success({"a": 1}) == Result.success({"a": 1})
    assert Result.success({"a": 1}) != Result.success({"a": 2})
    with pytest.raises(dataclasses.FrozenInstanceError):
        Result.success().data = {"changed": True}  # type: ignore[misc]


def test_result_normalizes_an_issue_list_to_a_tuple():
    result = Result(data=None, issues=[Issue(code="a", message="m")])  # type: ignore[arg-type]
    assert isinstance(result.issues, tuple)


# --------------------------------------------------------------------------
# JSON round-trip
# --------------------------------------------------------------------------


def test_successful_result_json_round_trip():
    result = Result.success({"workspace_version": 1, "status": "new", "objects": {}})
    payload = result.to_json()
    assert payload == {
        "ok": True,
        "data": {"workspace_version": 1, "status": "new", "objects": {}},
        "issues": [],
    }
    assert Result.from_json(json.loads(json.dumps(payload))) == result


def test_failed_result_json_round_trip():
    result = Result.failure(
        [
            Issue(code="unaudited-prior-operation", message="run workspace repair", location="."),
            Issue(code="stale-status", message="frozen/ published but status is reviewed"),
        ],
        data={"root": "/tmp/ws"},
    )
    payload = result.to_json()
    assert payload["ok"] is False
    assert payload["data"] == {"root": "/tmp/ws"}
    assert [issue["code"] for issue in payload["issues"]] == [
        "unaudited-prior-operation",
        "stale-status",
    ]
    assert Result.from_json(json.loads(json.dumps(payload))) == result


def test_result_to_json_is_a_plain_json_tree():
    # No custom encoder, no dataclass leakage: `json.dumps` must accept the payload as-is, which is
    # what the CLI's `--format json` contract rests on.
    payload = Result.failure(Issue(code="a", message="m"), data={"n": [1, 2, 3]}).to_json()
    assert json.loads(json.dumps(payload)) == payload


def test_result_from_json_reconstructs_ok_from_the_issue_list_not_the_ok_key():
    # A hostile/garbled payload claiming `ok: true` while carrying issues must not produce an
    # inconsistent object -- `ok` is always re-derived.
    result = Result.from_json({"ok": True, "data": None, "issues": [{"code": "a", "message": "m"}]})
    assert result.ok is False
    assert result.issues == (Issue(code="a", message="m"),)


def test_result_from_json_tolerates_missing_optional_keys():
    assert Result.from_json({}) == Result.success()


# --------------------------------------------------------------------------
# WorkbenchError shape
# --------------------------------------------------------------------------


def test_workbench_error_is_an_exception_carrying_one_issue():
    error = WorkbenchError(
        code="content-hash-mismatch", message="digest differs", location="p.json"
    )
    assert isinstance(error, Exception)
    assert error.issue == Issue(
        code="content-hash-mismatch", message="digest differs", location="p.json"
    )
    assert error.code == "content-hash-mismatch"
    assert str(error) == "digest differs"


def test_workbench_error_converts_itself_into_a_failed_result():
    # This is the conversion every public service function performs at its own boundary before
    # returning, so that only the CLI's top-level guard ever sees an uncaught `WorkbenchError`.
    error = WorkbenchError(code="malformed-manifest", message="workspace.yaml is not a mapping")
    result = error.as_result()
    assert result.ok is False
    assert result.issues == (error.issue,)


def test_workbench_error_accepts_a_prebuilt_issue():
    issue = Issue(code="path-escape", message="escapes root", location="objects.plan")
    assert WorkbenchError(issue=issue).issue == issue


def test_workbench_error_requires_exactly_one_of_issue_or_code_message():
    with pytest.raises(ValueError):
        WorkbenchError()
    with pytest.raises(ValueError):
        WorkbenchError(issue=Issue(code="c", message="m"), code="c", message="m")


# --------------------------------------------------------------------------
# json_tree_defect -- the one definition of "plain JSON tree" the workbench shares
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        0,
        -17,
        10**40,
        0.5,
        "",
        "text",
        [],
        {},
        {"a": [1, 2.5, None, {"b": "c"}], "d": True},
        ({"tuples": ("are", "arrays", "to", "json.dumps")}),
    ],
)
def test_json_tree_defect_accepts_every_plain_json_value(value):
    assert json_tree_defect(value) is None


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_json_tree_defect_rejects_non_finite_numbers(number):
    # The whole reason this function exists rather than a `json.dumps` round trip: `json.dumps`
    # defaults to `allow_nan=True` and writes the bare tokens `NaN`/`Infinity`, which are not JSON,
    # and `json.loads` reads them straight back -- so a Python-to-Python round trip proves nothing
    # about what a strict reader on the far side of M2Db's stdio protocol would accept.
    assert json.dumps({"n": number})  # serializes today, and is still not JSON
    with pytest.raises(ValueError):
        json.dumps({"n": number}, allow_nan=False)

    defect = json_tree_defect({"last_operation": {"detail": {"n": number}}})

    assert defect is not None
    assert "$.last_operation.detail.n" in defect


@pytest.mark.parametrize("key", [1, 2.5, True, None])
def test_json_tree_defect_rejects_non_string_object_keys(key):
    # `json.dumps` does not fail on these -- it silently *stringifies* them, so what a consumer
    # reads back is not what was stored, and nothing at the point of the change says so.
    assert json.loads(json.dumps({key: "x"})) != {key: "x"}

    defect = json_tree_defect({"detail": {key: "x"}})

    assert defect is not None
    assert repr(key) in defect


@pytest.mark.parametrize(
    "value",
    [b"\x01", datetime.date(2026, 1, 1), {"s"}, object()],
)
def test_json_tree_defect_rejects_values_json_cannot_represent(value):
    assert json_tree_defect({"detail": {"v": value}}) is not None


def test_json_tree_defect_reports_a_cycle_instead_of_looping_forever():
    # A YAML anchor/alias pair produces exactly this, and the manifest loader may hand it over.
    detail: dict = {}
    detail["self"] = detail

    defect = json_tree_defect({"detail": detail})

    assert defect is not None
    assert "circular reference" in defect


def test_json_tree_defect_accepts_a_shared_but_acyclic_subtree():
    # Sharing is not a cycle: an anchor referenced twice from disjoint branches is a plain tree once
    # serialized, so the cycle guard must track the *current path*, not every container ever seen.
    shared = {"a": 1}

    assert json_tree_defect({"first": shared, "second": shared}) is None


def test_json_tree_defect_returns_cleanly_for_a_tree_nested_past_the_recursion_limit():
    # Iterative by construction: this check is applied to untrusted workspace content,
    # so it must not itself be the `RecursionError` that crosses a service boundary untranslated.
    nested: list = []
    innermost = nested
    for _ in range(sys.getrecursionlimit() * 3):
        deeper: list = []
        innermost.append(deeper)
        innermost = deeper

    assert json_tree_defect(nested) is None


def test_json_tree_defect_returns_cleanly_for_a_deeply_nested_tree_carrying_a_defect():
    # The companion to the clean case above: the *defect* has to be reachable past the recursion
    # limit too, or a hostile tree could hide a `NaN` below the depth the walk can reach.
    innermost: dict = {"n": float("nan")}
    nested = innermost
    for _ in range(sys.getrecursionlimit() * 3):
        nested = {"deeper": nested}

    defect = json_tree_defect(nested)

    assert defect is not None
    assert "non-finite" in defect


def test_json_tree_defect_stops_at_the_first_defective_child_of_a_wide_container():
    # Children are pulled from an *iterator*, one at a time, rather than materialized into a frame
    # per element before any of them is visited. That is what bounds this walk's cost at O(depth)
    # instead of O(size) for the case it exists to survive: a single very wide container of
    # untrusted content whose first value is already invalid.
    class _CountingMapping(Mapping):
        def __init__(self, data):
            self._data = data
            self.reads = 0

        def __getitem__(self, key):
            self.reads += 1
            return self._data[key]

        def __iter__(self):
            return iter(self._data)

        def __len__(self):
            return len(self._data)

    wide = _CountingMapping({"aaa": float("nan"), **{f"k{i}": i for i in range(5000)}})

    assert json_tree_defect(wide) is not None
    assert wide.reads == 1


def test_json_tree_defect_stops_at_the_first_defective_element_of_a_wide_array():
    class _CountingList(list):
        def __init__(self, items):
            super().__init__(items)
            self.reads = 0

        def __iter__(self):
            for item in super().__iter__():
                self.reads += 1
                yield item

    wide = _CountingList([float("nan"), *range(5000)])

    assert json_tree_defect(wide) is not None
    assert wide.reads == 1


# --------------------------------------------------------------------------
# Importability / documentation (the workbench package's first module)
# --------------------------------------------------------------------------


def test_workbench_package_and_error_dtos_are_documented():
    from tools.assessment import workbench
    from tools.assessment.workbench import errors

    for obj in (workbench, errors, Issue, Result, WorkbenchError):
        assert obj.__doc__ and obj.__doc__.strip(), f"{obj!r} has no docstring"


# --------------------------------------------------------------------------
# validate_tree -- the one translation of the schema validator's RecursionError
# --------------------------------------------------------------------------
#
# `json_tree_defect` above answers "can JSON *represent* this tree?". It is iterative, so it returns
# cleanly at any depth -- which is exactly why it is not, and cannot be, the whole guard. Every other
# stage a workbench boundary runs over an outside tree *recurses*, and each gives out at its own
# depth, or at `MAX_NESTING_DEPTH` where it would otherwise go deeper on a newer Python. The
# validator is the stage repeated at ~15 call sites, and this suite pins that its `RecursionError`
# has exactly one translation and that no site re-implements it.


def _nested(depth: int, leaf=None):
    """A `depth`-deep chain of single-key objects, built iteratively (never by recursion)."""
    root: dict = {}
    node = root
    for _ in range(depth):
        child: dict = {}
        node["c"] = child
        node = child
    if leaf is not None:
        node.update(leaf)
    return root


#: Around the nesting limit. `_nested(depth)` has `depth + 1` levels.
_VALIDATOR_SWEEP = range(MAX_NESTING_DEPTH - 20, MAX_NESTING_DEPTH + 20)

#: One document the validator accepts, so "ok stays ok" is asserted against a real schema rather
#: than against the absence of issues on a document no schema would have accepted anyway.
_VALID_MANIFEST = {
    "workspace_version": 1,
    "status": "new",
    "objects": {},
    "last_operation": {
        "operation_id": "op-0000000000000001",
        "operation_type": "workspace-init",
        "actor": "assessor@example.com",
        "occurred_at": "2026-07-28T09:00:00Z",
        "detail": {},
    },
}


def test_validate_tree_reports_a_shallow_documents_real_schema_issues():
    # The ordinary path is `schema.validate_data`'s, unchanged: same issues, same `schema_name`,
    # same `source_label`, same `format_report()`. Nothing about the guard alters what a document
    # the validator *can* walk is told about itself.
    from tools.assessment import schema

    document = {"not": "a profile"}
    direct = schema.validate_data(document, "sut-profile", source_label="<x>")
    through = validate_tree(document, "sut-profile", source_label="<x>")

    assert not through.ok
    assert through.schema_name == direct.schema_name == "sut-profile"
    assert through.source_label == direct.source_label == "<x>"
    assert [(i.location, i.message, i.validator) for i in through.issues] == [
        (i.location, i.message, i.validator) for i in direct.issues
    ]


def test_validate_tree_reports_a_valid_document_as_ok():
    from tools.assessment import schema

    assert validate_tree(_VALID_MANIFEST, "assessment-workspace", source_label="<x>").ok
    assert schema.validate_data(_VALID_MANIFEST, "assessment-workspace", source_label="<x>").ok


def test_validate_tree_never_raises_recursion_error_at_any_depth():
    # The whole point. `jsonschema` walks the instance recursively and raises `RecursionError` --
    # a `RuntimeError`, so it crosses every `except (TypeError, ValueError)` and every
    # `except WorkbenchError` in the workbench -- rather than reporting, for a document nested past
    # the depth `iter_errors` can reach. Here it comes back as an ordinary not-ok result at every
    # depth in the band, so each call site's existing `if not validation.ok:` branch owns it. The
    # reason changes at the nesting limit, on every Python version.
    for depth in _VALIDATOR_SWEEP:
        result = validate_tree(_nested(depth), "sut-profile", source_label="<x>")

        assert not result.ok, depth
        assert result.schema_name == "sut-profile", depth
        assert result.source_label == "<x>", depth
        refused_for_depth = [i.validator for i in result.issues] == [RECURSION_DEPTH_VALIDATOR]
        assert refused_for_depth == (depth + 1 > MAX_NESTING_DEPTH), depth


def test_validate_tree_translates_a_recursion_error_of_the_validator_itself(monkeypatch):
    # The nesting limit does not make the handler dead: a caller that is itself deep in the stack
    # can leave the validator less of it than a document within the limit needs.
    from tools.assessment import schema

    def _out_of_stack(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(schema, "validate_data", _out_of_stack)

    result = validate_tree(_VALID_MANIFEST, "assessment-workspace", source_label="<x>")

    assert [issue.validator for issue in result.issues] == [RECURSION_DEPTH_VALIDATOR]


def test_validate_tree_names_depth_as_the_reason_rather_than_inventing_a_schema_finding():
    # A depth failure establishes *nothing* about the document's shape, so it must not be reported
    # under a shape validator (`type`, `required`, ...) that a reader would take as a real finding.
    depth = sys.getrecursionlimit() * 3
    result = validate_tree(_nested(depth), "sut-profile", source_label="<deep>")

    assert not result.ok
    assert [issue.validator for issue in result.issues] == [RECURSION_DEPTH_VALIDATOR]
    assert "nested too deeply" in result.issues[0].message
    # `format_report()` is what every call site embeds in its own message, so the reason has to
    # survive into it rather than only into the structured issue.
    assert "nested too deeply" in result.format_report()


def test_validate_tree_still_works_after_a_caught_depth_failure():
    # `schema.validate_data` builds a fresh validator per call, over one registry shared by the whole
    # process, so a document that exhausted the stack cannot leave a poisoned validator behind for the
    # next caller. Pinned because the guard is only worth having if the operation *after* a refusal
    # is still correct.
    validate_tree(_nested(sys.getrecursionlimit() * 3), "sut-profile", source_label="<deep>")

    assert validate_tree(_VALID_MANIFEST, "assessment-workspace", source_label="<x>").ok


def test_no_workbench_module_calls_the_schema_validator_directly():
    # The rule that makes this family closed rather than sampled. Three review rounds each found the
    # same class one level wider precisely because the guard was a snippet repeated per site: a
    # site added later simply did not have it. `validate_tree` is the only implementation, so a new
    # boundary is protected by the only call it can make -- and this test is what stops the direct
    # call from coming back.
    from pathlib import Path

    from tools.assessment import workbench

    package = Path(workbench.__file__).parent
    offenders = []
    for module in sorted(package.rglob("*.py")):
        source = module.read_text(encoding="utf-8")
        if module.name == "errors.py":
            # The one legitimate call: `validate_tree`'s own body.
            assert source.count("schema.validate_data(") == 1
            continue
        for number, line in enumerate(source.splitlines(), start=1):
            if "schema.validate_data(" in line and not line.lstrip().startswith("#"):
                offenders.append(f"{module.relative_to(package)}:{number}")

    assert offenders == [], (
        "these workbench sites call the schema validator directly instead of "
        f"errors.validate_tree, so they carry no RecursionError translation: {offenders}"
    )


# --------------------------------------------------------------------------
# MAX_NESTING_DEPTH -- one limit, whatever the interpreter's own is
# --------------------------------------------------------------------------


def test_the_limit_leaves_python_3_11_room_to_walk_what_it_admits():
    # The value is a promise to every recursive stage behind it. On Python 3.11 the JSON codec's C
    # code counts against the same limit as Python frames do, so the document and the call stack
    # that handles it have to fit together.
    assert sys.getrecursionlimit() - MAX_NESTING_DEPTH >= 400
    deepest = "[" * MAX_NESTING_DEPTH + "]" * MAX_NESTING_DEPTH
    assert json.dumps(parse_json(deepest)) == deepest


def test_the_limit_is_the_one_the_xml_loader_has():
    from tools.assessment.arxml import loading

    assert loading.MAX_NESTING_DEPTH == MAX_NESTING_DEPTH


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("[", "]"), ('{"k":', "}"), ('[{"k":', "}]")],
    ids=["array", "object", "mixed"],
)
def test_parse_json_refuses_a_text_one_level_past_the_limit(opening, closing):
    levels = opening.count("[") + opening.count("{")
    repeats = MAX_NESTING_DEPTH // levels

    parse_json(opening * repeats + "1" + closing * repeats)
    with pytest.raises(NestingTooDeep):
        parse_json("[" + opening * repeats + "1" + closing * repeats + "]")


def test_a_refusal_for_depth_is_a_recursion_error_that_names_the_limit():
    # A subclass, so every boundary's own handler and code apply to it.
    with pytest.raises(RecursionError, match=str(MAX_NESTING_DEPTH)):
        parse_json("[" * 100_000 + "]" * 100_000)


@pytest.mark.parametrize(
    "text",
    [
        json.dumps(["[" * 2000]),
        json.dumps(["{" * 2000, "}" * 2000]),
        json.dumps(['\\"' + "[" * 2000]),
        json.dumps({"\\": "[" * 2000, '"': "\\\\"}),
        json.dumps([[]] * 2000),
        json.dumps([{"k": [{}]}] * 2000),
    ],
    ids=["string", "braces", "escaped-quote", "escaped-backslash", "wide", "wide-and-nested"],
)
def test_parse_json_counts_levels_and_not_brackets(text):
    # Every text here has more brackets than the limit, and none is nested.
    assert text.count("[") + text.count("{") > MAX_NESTING_DEPTH
    assert parse_json(text) == json.loads(text)


@pytest.mark.parametrize(
    "text", ["", "[", "{]", '"', "[" * 600 + '"\\', "]" * 600 + "[" * 600, '"' + "[" * 600]
)
def test_parse_json_raises_only_what_its_callers_catch(text):
    with pytest.raises((ValueError, RecursionError)):
        parse_json(text)


def test_parse_json_reads_a_hostile_string_in_linear_time():
    # An unterminated string of escaped quotes: a pattern that starts over at each quote would need
    # hours for it.
    with pytest.raises(ValueError):
        parse_json("[]" * 600 + '"' + '\\"' * 1_000_000)


def test_parse_json_hands_over_the_callers_constant_hook():
    seen = []
    assert parse_json("[NaN, -Infinity]", parse_constant=seen.append) == [None, None]
    assert seen == ["NaN", "-Infinity"]


def test_refuse_deep_tree_judges_the_same_depth_as_the_parser():
    for depth in (1, MAX_NESTING_DEPTH - 1, MAX_NESTING_DEPTH):
        refuse_deep_tree(json.loads("[" * depth + "]" * depth))
    # Built rather than parsed: `parse_json` refuses this one, and `json.loads` need not read it.
    with pytest.raises(NestingTooDeep):
        refuse_deep_tree(_nested(MAX_NESTING_DEPTH))
    with pytest.raises(NestingTooDeep):
        refuse_deep_tree([1, ("x", _nested(MAX_NESTING_DEPTH - 2, {"n": [1]})), 2])
    for leaf in (None, 1, "[" * 2000, b"x"):
        refuse_deep_tree(leaf)


def test_refuse_deep_tree_measures_a_shared_subtree_where_it_stands_deepest():
    # Met first near the root and then below a chain: what is remembered about it is its height, not
    # the depth it was first seen at.
    shared = _nested(299)
    refuse_deep_tree([shared, shared])
    chain = _nested(299, {"shared": shared})
    with pytest.raises(NestingTooDeep):
        refuse_deep_tree([shared, chain])
    with pytest.raises(NestingTooDeep):
        refuse_deep_tree([chain, shared])


def test_refuse_deep_tree_survives_repeated_references_and_cycles():
    # Doubling references 100 times makes 2**100 paths, so a walk along each would never return.
    doubled: list = []
    for _ in range(100):
        doubled = [doubled, doubled]
    refuse_deep_tree(doubled)

    # A cycle has no depth. `json_tree_defect` is what names it.
    cycle: dict = {}
    cycle["again"] = [cycle]
    refuse_deep_tree(cycle)
    assert "circular" in json_tree_defect(cycle)


#: The modules that may call `json.loads` themselves, and why.
_OWN_JSON = {
    # `parse_json`.
    "errors.py",
    # The bytes this very call encoded.
    "comparison_service.py",
    # Schemas shipped as package data.
    "protocol/session.py",
}


def test_no_workbench_module_parses_outside_json_by_itself():
    # `json.loads` accepts a document on one Python version and refuses it on another, so a reader
    # that called it directly would answer differently from its neighbours.
    from pathlib import Path

    from tools.assessment import workbench

    package = Path(workbench.__file__).parent
    calling = {
        module.relative_to(package).as_posix()
        for module in package.rglob("*.py")
        for line in module.read_text(encoding="utf-8").splitlines()
        if re.search(r"(?<!`)\bjson\.loads?\(", line)
    }

    assert calling == _OWN_JSON
