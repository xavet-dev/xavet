"""Tests for tools/harness/validate.py's Task 13 aggregate self-consistency
run: schema + source(offline) + arxml + behavior + trace(full) + contracts +
vectors + expected + resolver, wired into one entrypoint.

Two things are asserted:

* on the real, committed reference/epb tree, `validate.main()` reports
  `.ok == True`, with all 9 wired check categories represented in the
  result (none silently skipped) and zero failing checks.
* a seeded defect -- a typo'd enum literal in behavior.yaml's guard text
  that is not a member of the real ARXML VehHldSt1 enum literal set --
  applied to a TEMPORARY COPY of the reference tree (never the committed
  one) surfaces a finding whose message names the specific root cause: the
  invalid literal and which file/field it came from. Per the plan's
  explicit guidance, an exact total finding count is deliberately NOT
  asserted -- one root cause can legitimately cascade into related
  downstream findings.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tools.harness import validate
from tools.harness.tests._built_files import needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: The 9 check categories tools/harness/validate.py's main() wires in.
EXPECTED_CHECK_NAMES = {
    "schema",
    "source",
    "arxml",
    "behavior",
    "trace",
    "contracts",
    "vectors",
    "expected",
    "resolver",
}


# --------------------------------------------------------------------------
# Normal run: the real reference tree
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real_result():
    return validate.main(str(REFERENCE_PATH))


def test_validate_main_runs_exactly_the_nine_wired_checks(real_result):
    check_names = {c.name for c in real_result.checks}
    assert check_names == EXPECTED_CHECK_NAMES, (
        f"expected exactly the 9 Task 13 checks, got {sorted(check_names)} "
        "-- a check category is missing or an unexpected extra one appeared"
    )


@needs_derived_subset
def test_validate_main_on_real_reference_reports_zero_failing_checks(real_result):
    failing = [c for c in real_result.checks if not c.passed]
    assert not failing, "\n".join(f"{c.name}: {c.details}" for c in failing)


@needs_derived_subset
def test_validate_main_on_real_reference_is_ok(real_result):
    assert real_result.ok is True


def test_every_check_reports_nonempty_evidence(real_result):
    # Every CheckResult must carry an evidence-bearing `details` string, not
    # a silent no-op -- confirms every one of the 9 checks actually ran
    # (rather than short-circuiting to an empty pass).
    for check in real_result.checks:
        assert check.details, f"check {check.name!r} reported no evidence/details"


def test_reference_path_is_recorded():
    result = validate.main(str(REFERENCE_PATH))
    assert result.reference_path == REFERENCE_PATH


# --------------------------------------------------------------------------
# Seeded defect: a typo'd enum literal in behavior.yaml's guard text, not a
# member of the real ARXML VehHldSt1 enum literal set ({NoVehHld,
# VehHldByEsc, VehHldByEpb}). behavior.schema.json cannot catch this --
# `guard` is just a non-empty string structurally -- only the resolver's
# ARXML-derived enum-membership check can. Applied to a TEMPORARY COPY of
# the reference tree (tmp_path), never the committed one.
# --------------------------------------------------------------------------


@pytest.fixture()
def seeded_defect_reference(tmp_path) -> Path:
    dest = tmp_path / "epb_seeded"
    shutil.copytree(REFERENCE_PATH, dest)

    behavior_path = dest / "canonical" / "behavior.yaml"
    text = behavior_path.read_text(encoding="utf-8")
    # Anchor on " AND" so this matches only the live auto_apply guard clause
    # (Resolution 3's narrowed ESC-to-EPB hold-handoff condition) and not the
    # header comment's identical-looking prose mention of the same literal
    # (behavior.yaml line ~43, "the specific value VehHldSt == VehHldByEsc
    # (a genuine, ..." -- no trailing " AND" there), which is not executable
    # guard text the resolver's enum-membership scan would ever see.
    needle = "VehHldSt == VehHldByEsc AND"
    count = text.count(needle)
    assert count == 1, (
        "fixture assumption broken: expected exactly one occurrence of the "
        f"real auto_apply guard text {needle!r} in behavior.yaml (found "
        f"{count}) -- has the guard wording changed?"
    )
    mutated = text.replace(needle, "VehHldSt == VehHldByEscTypo AND", 1)
    behavior_path.write_text(mutated, encoding="utf-8")

    return dest


def test_seeded_invalid_enum_literal_fails_validation(seeded_defect_reference):
    result = validate.main(str(seeded_defect_reference))
    assert result.ok is False


@needs_derived_subset
def test_seeded_invalid_enum_literal_surfaces_root_cause_diagnostic(seeded_defect_reference):
    result = validate.main(str(seeded_defect_reference))

    resolver_check = next(c for c in result.checks if c.name == "resolver")
    assert not resolver_check.passed, "expected the resolver check to fail on the seeded defect"

    # The root-cause diagnostic: which file, which literal, which enum.
    assert "VehHldByEscTypo" in resolver_check.details
    assert "behavior.yaml" in resolver_check.details
    assert "VehHldSt" in resolver_check.details


@needs_derived_subset
def test_seeded_defect_does_not_break_unrelated_checks(seeded_defect_reference):
    # Sanity: the seeded mutation only edits the free-text prose inside one
    # `guard` string in behavior.yaml -- `behavior.py` never parses guard
    # text as a boolean formula (see its module docstring; it only inspects
    # structured `category`/`guard_priority`/`oper_mod.literals` metadata),
    # and no other layer's structural shape, ARXML graph, contracts,
    # traceability chains, or compiled C behavior is touched. Only the
    # resolver's ARXML-derived enum-membership check (which does read guard
    # text) should fail -- every other check remains unaffected by this one
    # typo, demonstrating the root cause is precisely localized.
    result = validate.main(str(seeded_defect_reference))
    unaffected = EXPECTED_CHECK_NAMES - {"resolver"}
    still_passing = {c.name for c in result.checks if c.passed}
    assert unaffected <= still_passing, (
        f"expected {unaffected} to remain unaffected by the seeded "
        f"behavior.yaml guard-text typo, but only {still_passing} passed"
    )
