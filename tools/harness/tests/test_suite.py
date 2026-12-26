"""Tests for tools/harness/suite.py: negative and mutation suite
variants, each a declared, reproducible transformation + a declared oracle
(which tools.harness.validate check is expected to catch it, and how).

Covers:

* loading each of the 3 manifests (normal/negative/mutation) succeeds and
  every variant entry has a well-formed transformation + oracle declaration
  (:func:`tools.harness.suite.check_manifest_shape`);
* running suite.py on the NORMAL manifest: the variant's oracle (all 9
  checks pass) is confirmed true;
* running suite.py on EACH negative variant: the declared oracle check
  actually fails with the expected root cause (not a different, unrelated
  failure, not a false pass);
* running suite.py on EACH mutation variant: same, for the mutation class;
* a reproducibility test: applying the same transformation twice produces
  byte-identical variant content and an identical oracle-check outcome
  (deterministic);
* a handful of safety/negative-path tests on suite.py's own mechanics
  (unknown suite class, unknown transformation kind, a non-unique `find`
  string) -- these are infrastructure-failure guards, distinct from a
  variant's *declared* oracle outcome.

Every variant is materialized under pytest's `tmp_path` -- never into the
committed reference/epb tree itself; a dedicated test also asserts the real
tree is untouched after a full suite run.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools.harness import suite
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

SUITE_CLASSES = ("normal", "negative", "mutation")


# --------------------------------------------------------------------------
# Manifest loading + shape
# --------------------------------------------------------------------------


@pytest.mark.parametrize("suite_class", SUITE_CLASSES)
def test_load_manifest_succeeds_for_each_class(suite_class):
    doc = suite.load_manifest(suite_class, REFERENCE_PATH)
    assert isinstance(doc.get("variants"), list) and doc["variants"]


@pytest.mark.parametrize("suite_class", SUITE_CLASSES)
def test_manifest_shape_is_well_formed(suite_class):
    doc = suite.load_manifest(suite_class, REFERENCE_PATH)
    problems = suite.check_manifest_shape(doc)
    assert problems == [], problems


def test_load_manifest_rejects_unknown_suite_class():
    with pytest.raises(suite.SuiteError):
        suite.load_manifest("adversarial", REFERENCE_PATH)


def test_negative_manifest_has_at_least_three_variants():
    doc = suite.load_manifest("negative", REFERENCE_PATH)
    assert len(doc["variants"]) >= 3


def test_negative_manifest_covers_brkreqtyp1_and_vehhldst1_and_dangling_ref():
    doc = suite.load_manifest("negative", REFERENCE_PATH)
    ids = {v["id"] for v in doc["variants"]}
    assert any("brkreqtyp1" in vid for vid in ids), ids
    assert any("vehhldst1" in vid for vid in ids), ids
    assert any("unresolved" in vid or "dangling" in vid for vid in ids), ids


def test_mutation_manifest_has_at_least_two_variants():
    doc = suite.load_manifest("mutation", REFERENCE_PATH)
    assert len(doc["variants"]) >= 2


def test_normal_manifest_declares_all_nine_checks_as_pass():
    doc = suite.load_manifest("normal", REFERENCE_PATH)
    [variant] = doc["variants"]
    checks = variant["oracle"]["checks"]
    check_names = {c["check"] for c in checks}
    assert check_names == {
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
    assert all(c["expected_result"] == "pass" for c in checks)


# --------------------------------------------------------------------------
# check_manifest_shape's own negative-path behavior (a unit test on the
# validator itself, not on the real manifests)
# --------------------------------------------------------------------------


def test_check_manifest_shape_flags_missing_id():
    problems = suite.check_manifest_shape(
        {
            "variants": [
                {
                    "description": "x",
                    "transformation": {"kind": "identity"},
                    "oracle": {"checks": [{"check": "schema", "expected_result": "pass"}]},
                }
            ]
        }
    )
    assert any("id" in p for p in problems)


def test_check_manifest_shape_flags_fail_without_root_cause():
    problems = suite.check_manifest_shape(
        {
            "variants": [
                {
                    "id": "v",
                    "description": "x",
                    "transformation": {"kind": "identity"},
                    "oracle": {"checks": [{"check": "schema", "expected_result": "fail"}]},
                }
            ]
        }
    )
    assert any("root_cause_contains" in p for p in problems)


def test_check_manifest_shape_flags_unknown_transformation_kind():
    problems = suite.check_manifest_shape(
        {
            "variants": [
                {
                    "id": "v",
                    "description": "x",
                    "transformation": {"kind": "nonsense"},
                    "oracle": {"checks": [{"check": "schema", "expected_result": "pass"}]},
                }
            ]
        }
    )
    assert any("nonsense" in p for p in problems)


# --------------------------------------------------------------------------
# Normal variant: all 9 checks pass
# --------------------------------------------------------------------------


@needs_derived_subset
def test_normal_variant_oracle_confirmed(tmp_path):
    doc = suite.load_manifest("normal", REFERENCE_PATH)
    [variant] = doc["variants"]
    outcome = suite.run_variant(variant, "normal", reference_path=REFERENCE_PATH, work_dir=tmp_path)
    assert outcome.ok, outcome.format_report()
    assert len(outcome.check_outcomes) == 9
    assert all(c.actual_passed for c in outcome.check_outcomes), outcome.format_report()


@needs_derived_subset
def test_run_manifest_normal_is_ok(tmp_path):
    result = suite.run_manifest("normal", reference_path=REFERENCE_PATH, work_dir=tmp_path)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Negative variants: each declared oracle check fails with the expected
# root cause
# --------------------------------------------------------------------------


#: The checks that do not read the architecture of the reference.
CHECKS_WITHOUT_ARCHITECTURE = {"schema", "behavior", "vectors"}


def _need_what_it_reads(variant) -> None:
    """Skip the test of a variant whose oracle reads the derived subset, where that is absent."""
    if not {entry["check"] for entry in variant["oracle"]["checks"]} <= CHECKS_WITHOUT_ARCHITECTURE:
        built_file(DERIVED_SUBSET)


def _negative_variants():
    doc = suite.load_manifest("negative", REFERENCE_PATH)
    return doc["variants"]


@pytest.mark.parametrize("variant", _negative_variants(), ids=lambda v: v["id"])
def test_each_negative_variant_declared_oracle_confirmed(variant, tmp_path):
    _need_what_it_reads(variant)
    outcome = suite.run_variant(
        variant, "negative", reference_path=REFERENCE_PATH, work_dir=tmp_path
    )
    assert outcome.ok, outcome.format_report()
    # Every declared check for a negative variant must actually have FAILED
    # (never a false pass) -- the .ok property already enforces this, but
    # assert it explicitly for a clearer failure message if it regresses.
    for check_outcome in outcome.check_outcomes:
        assert check_outcome.expected_result == "fail"
        assert not check_outcome.actual_passed, (
            f"variant {variant['id']!r}: check {check_outcome.check_name!r} "
            f"was declared to fail but actually passed"
        )
        assert not check_outcome.root_cause_missing, check_outcome.details


@needs_derived_subset
def test_run_manifest_negative_is_ok(tmp_path):
    result = suite.run_manifest("negative", reference_path=REFERENCE_PATH, work_dir=tmp_path)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Mutation variants: each declared oracle check fails with the expected
# root cause
# --------------------------------------------------------------------------


def _mutation_variants():
    doc = suite.load_manifest("mutation", REFERENCE_PATH)
    return doc["variants"]


@pytest.mark.parametrize("variant", _mutation_variants(), ids=lambda v: v["id"])
def test_each_mutation_variant_declared_oracle_confirmed(variant, tmp_path):
    _need_what_it_reads(variant)
    outcome = suite.run_variant(
        variant, "mutation", reference_path=REFERENCE_PATH, work_dir=tmp_path
    )
    assert outcome.ok, outcome.format_report()
    for check_outcome in outcome.check_outcomes:
        assert check_outcome.expected_result == "fail"
        assert not check_outcome.actual_passed, (
            f"variant {variant['id']!r}: check {check_outcome.check_name!r} "
            f"was declared to fail but actually passed"
        )
        assert not check_outcome.root_cause_missing, check_outcome.details


@needs_derived_subset
def test_run_manifest_mutation_is_ok(tmp_path):
    result = suite.run_manifest("mutation", reference_path=REFERENCE_PATH, work_dir=tmp_path)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Reproducibility: the same transformation applied twice is deterministic
# --------------------------------------------------------------------------


def _sha256_of_tree(path: Path) -> dict[str, str]:
    """A {relative_path: sha256} map for every regular file under `path`,
    used to compare two materialized variant trees for byte-identical
    content without depending on filesystem mtimes/permissions."""
    digests: dict[str, str] = {}
    for file_path in sorted(path.rglob("*")):
        if file_path.is_file():
            digests[str(file_path.relative_to(path))] = hashlib.sha256(
                file_path.read_bytes()
            ).hexdigest()
    return digests


@pytest.mark.parametrize(
    "suite_class,variant",
    [("negative", v) for v in _negative_variants()]
    + [("mutation", v) for v in _mutation_variants()],
    ids=lambda x: x if isinstance(x, str) else x.get("id", "variant"),
)
def test_transformation_is_reproducible(suite_class, variant, tmp_path):
    _need_what_it_reads(variant)
    dest_a = tmp_path / "a"
    dest_b = tmp_path / "b"
    suite.materialize_variant(variant, dest_a, reference_path=REFERENCE_PATH)
    suite.materialize_variant(variant, dest_b, reference_path=REFERENCE_PATH)

    digests_a = _sha256_of_tree(dest_a)
    digests_b = _sha256_of_tree(dest_b)
    assert digests_a == digests_b, (
        f"variant {variant['id']!r}: materializing the same transformation "
        f"twice produced different content"
    )

    outcome_a = suite.evaluate_variant(variant, dest_a, suite_class)
    outcome_b = suite.evaluate_variant(variant, dest_b, suite_class)
    assert [(c.check_name, c.actual_passed, c.details) for c in outcome_a.check_outcomes] == [
        (c.check_name, c.actual_passed, c.details) for c in outcome_b.check_outcomes
    ]


# --------------------------------------------------------------------------
# materialize_variant's own safety mechanics
# --------------------------------------------------------------------------


def test_materialize_variant_never_touches_the_committed_reference_tree(tmp_path):
    real_digests_before = _sha256_of_tree(REFERENCE_PATH)

    doc = suite.load_manifest("mutation", REFERENCE_PATH)
    for variant in doc["variants"]:
        suite.materialize_variant(variant, tmp_path / variant["id"], reference_path=REFERENCE_PATH)

    real_digests_after = _sha256_of_tree(REFERENCE_PATH)
    assert real_digests_before == real_digests_after, (
        "materializing suite variants must never modify the committed reference/epb tree"
    )


def test_materialize_variant_rejects_an_existing_destination(tmp_path):
    dest = tmp_path / "already_here"
    dest.mkdir()
    doc = suite.load_manifest("normal", REFERENCE_PATH)
    with pytest.raises(suite.SuiteError):
        suite.materialize_variant(doc["variants"][0], dest, reference_path=REFERENCE_PATH)


def test_apply_transformation_rejects_unknown_kind(tmp_path):
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(suite.SuiteError):
        suite.apply_transformation(dest, {"kind": "not_a_real_kind"})


def test_text_replace_rejects_a_non_unique_find_string(tmp_path):
    dest = tmp_path / "copy"
    dest.mkdir()
    target = dest / "f.txt"
    target.write_text("abc abc\n", encoding="utf-8")
    with pytest.raises(suite.SuiteError):
        suite.apply_transformation(
            dest, {"kind": "text_replace", "target_file": "f.txt", "find": "abc", "replace": "xyz"}
        )


def test_text_replace_rejects_a_missing_target_file(tmp_path):
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(suite.SuiteError):
        suite.apply_transformation(
            dest,
            {
                "kind": "text_replace",
                "target_file": "does_not_exist.txt",
                "find": "a",
                "replace": "b",
            },
        )


def test_evaluate_variant_rejects_an_unknown_oracle_check_name(tmp_path):
    dest = tmp_path / "copy"
    suite.materialize_variant(
        {"id": "v", "transformation": {"kind": "identity"}}, dest, reference_path=REFERENCE_PATH
    )
    variant = {
        "id": "v",
        "oracle": {"checks": [{"check": "not_a_real_check", "expected_result": "pass"}]},
    }
    with pytest.raises(suite.SuiteError):
        suite.evaluate_variant(variant, dest, "normal")
