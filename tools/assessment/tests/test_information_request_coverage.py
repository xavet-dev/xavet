"""Tests for `tools/assessment/catalog/information-request.yaml` and its rendered Markdown view
(Part C, Task 1).

Per the plan's Technical Details: questions carry `{field_id, prose, schema_pointer,
profile_path_template?, mandatory}`; `coverage_exceptions[]` carry `{schema_pointer,
justification}`. The central assertion is the **recursive leaf-field walk**: every leaf field of
`schemas/sut-profile.schema.json` (through `$defs` and array items) must be covered by exactly one
question's `schema_pointer`, or explicitly listed in `coverage_exceptions` with a written
justification -- nothing missing, nothing double-covered. Conditionally-mandatory fields flagged by
`catalog/applicability-rules.yaml` (Part A) are ordinary schema leaves and are covered the same way;
a dedicated test below cross-checks each rule against the leaf set regardless.

`schema_pointer` uses a slash-delimited path over the schema's *value* shape (not raw JSON Schema
keywords): `[]` marks "one entry of this array" (e.g. `/layers[]/operations[]/paths[]/path_id`).
The walker (`_schema_walk.iter_schema_leaves`, shared with `test_m1_acceptance.py`) is the single
source of truth for what counts as a "leaf" -- both the coverage test and the
schema_pointer-resolves-to-schema test use it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools.assessment import catalog_loader
from tools.assessment.catalog import render
from tools.assessment.tests._schema_walk import iter_schema_leaves

INFORMATION_REQUEST_PATH = render.INFORMATION_REQUEST_PATH
INFORMATION_REQUEST_DOC_PATH = render.INFORMATION_REQUEST_DOC_PATH
SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"
SUT_PROFILE_SCHEMA_PATH = SCHEMAS_DIR / "sut-profile.schema.json"


def _load_sut_profile_schema() -> dict[str, Any]:
    return json.loads(SUT_PROFILE_SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def sut_profile_schema() -> dict[str, Any]:
    return _load_sut_profile_schema()


@pytest.fixture(scope="module")
def all_leaves(sut_profile_schema: dict[str, Any]) -> list[str]:
    return list(iter_schema_leaves(sut_profile_schema))


@pytest.fixture(scope="module")
def information_request() -> dict[str, Any]:
    return render.load_information_request()


@pytest.fixture(scope="module")
def applicability_rules() -> dict[str, Any]:
    return catalog_loader.load_applicability_rules()


# --------------------------------------------------------------------------
# catalog.yaml structure
# --------------------------------------------------------------------------


def test_information_request_file_exists():
    assert INFORMATION_REQUEST_PATH.is_file()


def test_information_request_parses_as_yaml(information_request: dict[str, Any]):
    assert isinstance(information_request, dict)


def test_information_request_has_catalog_header(information_request: dict[str, Any]):
    assert "catalog" in information_request
    catalog = information_request["catalog"]
    assert catalog["id"] == "information-request"
    assert isinstance(catalog["version"], str)
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


def test_field_ids_are_unique(information_request: dict[str, Any]):
    field_ids = [q["field_id"] for q in information_request["questions"]]
    assert len(field_ids) == len(set(field_ids)), (
        "duplicate field_id(s) in information-request.yaml"
    )


def test_schema_pointers_are_unique_across_questions(information_request: dict[str, Any]):
    """Each `schema_pointer` must be targeted by at most one question -- the plan's "exactly one /
    nothing double-covered" requirement. The leaf-coverage checks below collapse `schema_pointer`s
    into a `set`, which would silently accept two questions pointing at the same leaf; this is the
    dedicated duplicate check that a set-based comparison can't provide."""
    schema_pointers = [q["schema_pointer"] for q in information_request["questions"]]
    duplicates = sorted(
        {pointer for pointer in schema_pointers if schema_pointers.count(pointer) > 1}
    )
    assert duplicates == [], (
        f"schema_pointer(s) targeted by more than one question in information-request.yaml: "
        f"{duplicates!r}"
    )


def test_every_question_has_required_keys(information_request: dict[str, Any]):
    for question in information_request["questions"]:
        assert question.get("field_id"), question
        assert question.get("prose"), question
        assert question.get("schema_pointer"), question
        assert "mandatory" in question and isinstance(question["mandatory"], bool), question


def test_every_schema_pointer_resolves_against_sut_profile_schema(
    information_request: dict[str, Any], all_leaves: list[str]
):
    leaf_set = set(all_leaves)
    offending = [
        q["schema_pointer"]
        for q in information_request["questions"]
        if q["schema_pointer"] not in leaf_set
    ]
    assert offending == [], (
        f"question schema_pointer(s) that are not leaf fields of sut-profile.schema.json: "
        f"{offending!r}"
    )


#: Shared well-formedness/overlap/leaf-membership checks for `coverage_exceptions[]`, factored out
#: so they can be exercised both against the real (permanently-empty) catalog below and against a
#: synthetic in-memory fixture that actually contains malformed entries (see "coverage_exceptions
#: validation logic, exercised against synthetic data" below) -- a committed `coverage_exceptions:
#: []` alone can never prove these checks reject anything.


def _malformed_coverage_exceptions(exceptions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the subset of `exceptions` that are not well-formed: missing `schema_pointer`, or a
    `justification` that is absent or blank."""
    return [
        e
        for e in exceptions
        if not e.get("schema_pointer") or not e.get("justification", "").strip()
    ]


def _overlapping_pointers(covered: set[str], excepted: set[str]) -> set[str]:
    """Return `schema_pointer`s that are both question-covered and excepted."""
    return covered & excepted


def _non_leaf_exception_pointers(exceptions: list[dict[str, Any]], leaf_set: set[str]) -> list[str]:
    """Return `coverage_exceptions[].schema_pointer` values that are not real leaves."""
    return [e["schema_pointer"] for e in exceptions if e["schema_pointer"] not in leaf_set]


def test_coverage_exceptions_are_well_formed(information_request: dict[str, Any]):
    malformed = _malformed_coverage_exceptions(information_request.get("coverage_exceptions", []))
    assert malformed == [], f"malformed coverage_exceptions entr(y/ies): {malformed!r}"


# --------------------------------------------------------------------------
# recursive leaf-field coverage: every leaf is question-covered or excepted,
# with no overlap and no double-counting
# --------------------------------------------------------------------------


def test_recursive_leaf_walk_finds_at_least_the_known_leaf_count(all_leaves: list[str]):
    # Sanity check that this walk is actually exercising the real schema, not silently vacuous.
    assert len(all_leaves) >= 40


def test_every_schema_leaf_is_question_covered_or_excepted(
    information_request: dict[str, Any], all_leaves: list[str]
):
    covered = {q["schema_pointer"] for q in information_request["questions"]}
    excepted = {e["schema_pointer"] for e in information_request.get("coverage_exceptions", [])}

    missing = [leaf for leaf in all_leaves if leaf not in covered and leaf not in excepted]
    assert missing == [], f"schema leaf(s) with no question and no coverage_exception: {missing!r}"


def test_no_leaf_is_both_covered_and_excepted(information_request: dict[str, Any]):
    covered = {q["schema_pointer"] for q in information_request["questions"]}
    excepted = {e["schema_pointer"] for e in information_request.get("coverage_exceptions", [])}
    overlap = _overlapping_pointers(covered, excepted)
    assert overlap == set(), f"schema_pointer(s) both question-covered and excepted: {overlap!r}"


def test_no_question_or_exception_targets_a_non_leaf_pointer(
    information_request: dict[str, Any], all_leaves: list[str]
):
    """Every `coverage_exceptions[].schema_pointer` must also be a real leaf (not a container
    node or a typo) -- otherwise an exception could silently "cover" nothing."""
    leaf_set = set(all_leaves)
    offending = _non_leaf_exception_pointers(
        information_request.get("coverage_exceptions", []), leaf_set
    )
    assert offending == [], (
        f"coverage_exceptions schema_pointer(s) that are not leaves: {offending!r}"
    )


# --------------------------------------------------------------------------
# coverage_exceptions validation logic, exercised against synthetic data
# --------------------------------------------------------------------------
#
# The real, committed `information-request.yaml` has an empty `coverage_exceptions: []` (every
# schema leaf is directly question-covered), so the three checks above only ever see an empty list
# there and would pass even if their logic were broken. These tests build a small synthetic
# in-memory fixture -- distinct from the committed catalog -- containing one well-formed and one
# malformed `coverage_exceptions` entry each, to prove the checks actually accept good entries and
# reject bad ones.

_SYNTHETIC_LEAF_SET = {"/alpha", "/beta", "/gamma"}
_SYNTHETIC_COVERED = {"/alpha", "/beta"}

_SYNTHETIC_WELL_FORMED_EXCEPTION = {
    "schema_pointer": "/gamma",
    "justification": "Not developer-facing: derived at ingest time from the manifest digest.",
}
_SYNTHETIC_MALFORMED_MISSING_JUSTIFICATION = {"schema_pointer": "/gamma", "justification": "   "}
_SYNTHETIC_MALFORMED_MISSING_POINTER = {
    "schema_pointer": "",
    "justification": "Missing its schema_pointer entirely.",
}
_SYNTHETIC_OVERLAPPING_EXCEPTION = {
    "schema_pointer": "/alpha",  # already question-covered
    "justification": "Deliberately overlaps a covered leaf for the overlap-detection test.",
}
_SYNTHETIC_NON_LEAF_EXCEPTION = {
    "schema_pointer": "/not-a-real-leaf",
    "justification": "Deliberately points at a pointer absent from the leaf set.",
}


def test_synthetic_well_formed_coverage_exception_is_accepted():
    malformed = _malformed_coverage_exceptions([_SYNTHETIC_WELL_FORMED_EXCEPTION])
    assert malformed == []


def test_synthetic_coverage_exception_missing_justification_is_rejected():
    malformed = _malformed_coverage_exceptions([_SYNTHETIC_MALFORMED_MISSING_JUSTIFICATION])
    assert malformed == [_SYNTHETIC_MALFORMED_MISSING_JUSTIFICATION]


def test_synthetic_coverage_exception_missing_schema_pointer_is_rejected():
    malformed = _malformed_coverage_exceptions([_SYNTHETIC_MALFORMED_MISSING_POINTER])
    assert malformed == [_SYNTHETIC_MALFORMED_MISSING_POINTER]


def test_synthetic_mixed_well_formed_and_malformed_list_flags_only_the_malformed_entry():
    malformed = _malformed_coverage_exceptions(
        [_SYNTHETIC_WELL_FORMED_EXCEPTION, _SYNTHETIC_MALFORMED_MISSING_JUSTIFICATION]
    )
    assert malformed == [_SYNTHETIC_MALFORMED_MISSING_JUSTIFICATION]


def test_synthetic_non_overlapping_exception_passes_the_overlap_check():
    excepted = {_SYNTHETIC_WELL_FORMED_EXCEPTION["schema_pointer"]}
    assert _overlapping_pointers(_SYNTHETIC_COVERED, excepted) == set()


def test_synthetic_overlapping_exception_is_detected():
    excepted = {_SYNTHETIC_OVERLAPPING_EXCEPTION["schema_pointer"]}
    overlap = _overlapping_pointers(_SYNTHETIC_COVERED, excepted)
    assert overlap == {"/alpha"}


def test_synthetic_leaf_pointer_exception_passes_the_leaf_membership_check():
    offending = _non_leaf_exception_pointers(
        [_SYNTHETIC_WELL_FORMED_EXCEPTION], _SYNTHETIC_LEAF_SET
    )
    assert offending == []


def test_synthetic_non_leaf_pointer_exception_is_detected():
    offending = _non_leaf_exception_pointers([_SYNTHETIC_NON_LEAF_EXCEPTION], _SYNTHETIC_LEAF_SET)
    assert offending == ["/not-a-real-leaf"]


# --------------------------------------------------------------------------
# conditionally-mandatory fields from applicability-rules.yaml (Part A) are covered
# --------------------------------------------------------------------------

#: Each applicability rule's `scope_fields` describe *which profile identifiers* it is scoped by
#: (e.g. `[layer, operation]`), not a schema_pointer -- so the mapping from rule to the
#: profile field it actually flags as missing/conditionally-mandatory is maintained here,
#: alongside the rules themselves, rather than derived structurally.
RULE_ID_TO_REQUIRED_SCHEMA_POINTER_PREFIX: dict[str, str] = {
    "empty-paths": "/layers[]/operations[]/paths",
    "missing-instructions-ref": "/layers[]/operations[]/instructions_ref",
    "missing-use-case-refs": "/layers[]/operations[]/use_case_refs",
    "missing-authority-entry": "/authority_map[]",
}


def test_applicability_rules_fixture_is_exactly_the_expected_rule_set(
    applicability_rules: dict[str, Any],
):
    # Guards RULE_ID_TO_REQUIRED_SCHEMA_POINTER_PREFIX against drifting silently if Part A's
    # applicability-rules.yaml ever changes -- this test module does not own that file.
    rule_ids = {rule["rule_id"] for rule in applicability_rules["rules"]}
    assert rule_ids == set(RULE_ID_TO_REQUIRED_SCHEMA_POINTER_PREFIX)


@pytest.mark.parametrize("rule_id", sorted(RULE_ID_TO_REQUIRED_SCHEMA_POINTER_PREFIX))
def test_every_conditionally_mandatory_field_is_covered(
    information_request: dict[str, Any], rule_id: str
):
    prefix = RULE_ID_TO_REQUIRED_SCHEMA_POINTER_PREFIX[rule_id]
    covered_pointers = {q["schema_pointer"] for q in information_request["questions"]}
    # `prefix` is a schema_pointer segment, not a directory path: a matching leaf either equals it
    # exactly (a scalar field, e.g. instructions_ref) or continues directly (e.g. "paths" matches
    # the leaf "paths[]/path_id" -- no separator is inserted between "paths" and "[]").
    matches = [p for p in covered_pointers if p.startswith(prefix)]
    assert matches, (
        f"applicability rule {rule_id!r} flags {prefix!r} as conditionally mandatory, but no "
        f"information-request question covers it"
    )


# --------------------------------------------------------------------------
# generated-artifact drift test
# --------------------------------------------------------------------------


def test_render_information_request_markdown_matches_committed_doc(
    information_request: dict[str, Any],
):
    rendered = render.render_information_request_markdown(information_request)
    committed = Path(INFORMATION_REQUEST_DOC_PATH).read_text(encoding="utf-8")
    assert rendered == committed


def test_rendered_markdown_embeds_catalog_version(information_request: dict[str, Any]):
    rendered = render.render_information_request_markdown(information_request)
    version = information_request["catalog"]["version"]
    assert version in rendered


def test_render_is_deterministic(information_request: dict[str, Any]):
    first = render.render_information_request_markdown(information_request)
    second = render.render_information_request_markdown(information_request)
    assert first == second


def test_information_request_doc_file_exists():
    assert INFORMATION_REQUEST_DOC_PATH.is_file()
