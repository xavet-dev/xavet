"""Suite variant generation + oracle verification.

v1's suite has three classes, one manifest each:

* ``reference/epb/suite/normal/manifest.yaml``   -- the real reference
  itself (a no-op "identity" transformation).
* ``reference/epb/suite/negative/manifest.yaml`` -- out-of-enum literals /
  an unresolved cross-layer reference; oracle = controlled rejection/flag.
* ``reference/epb/suite/mutation/manifest.yaml``  -- seeded authoring
  defects; oracle = root-cause detection before acceptance.

(The **adversarial** class required by ``docs/assessment-methodology.md`` is
**deferred to v2** -- see ``reference/epb/suite/README.md``. This module and
its three manifests are a **partial** probe for instrument I2 / criterion
D2.3, not full coverage.)

Every variant is a **declared, reproducible transformation** applied to a
FRESH COPY of the real, committed ``reference/epb`` tree -- never the
committed tree itself (:func:`materialize_variant` always ``shutil.copytree``s
into a caller-given destination first). A transformation is a small,
data-only dict (``{"kind": ..., ...params}``) so that applying it is a pure
function of the source tree + the manifest entry: the same variant applied
twice produces byte-identical output (see
``tools/harness/tests/test_suite.py``'s reproducibility test).

Two transformation kinds are implemented:

* ``identity``     -- no-op (the normal-class baseline).
* ``text_replace`` -- read ``target_file`` (relative to the reference root),
  require its ``find`` string to appear **exactly once** (ambiguity would
  make the edit non-deterministic/unintended), replace it with ``replace``,
  write back. This one primitive is enough to express every v1 negative/
  mutation variant: a guard-text literal injection, a dangling cross-layer
  reference, or a corrupted committed expected-output field -- each variant
  differs only in *which* file/substring, not in mechanism.

Each variant also declares its **oracle**: which named
``tools.harness.validate`` check (one of the 9
``schema``/``source``/``arxml``/``behavior``/``trace``/``contracts``/
``vectors``/``expected``/``resolver`` checks) is expected to catch it, the
expected result (``"pass"`` for normal, ``"fail"`` for negative/mutation),
and -- for ``"fail"`` -- a list of substrings the check's failure ``details``
message must contain (the root-cause diagnostic, not just "some check
failed"). :func:`evaluate_variant`/:func:`run_variant` run
``tools.harness.validate.main()`` over the materialized variant and confirm
the ACTUAL outcome matches every DECLARED oracle check exactly.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tools.harness import validate as validate_module
from tools.harness.source_files import require_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: The three v1 suite classes, one manifest.yaml each. Deliberately does NOT
#: include "adversarial" -- see the module docstring's scope note.
SUITE_CLASSES = ("normal", "negative", "mutation")

_VALID_EXPECTED_RESULTS = ("pass", "fail")


class SuiteError(ValueError):
    """Raised for a malformed manifest, an unknown transformation/suite-class
    name, or a transformation that cannot be applied exactly as declared
    (e.g. its ``find`` text is not present exactly once in the target file --
    an ambiguous or already-inapplicable edit). Distinct from a variant's
    *oracle outcome*, which is a normal, expected result (including a
    negative/mutation variant's declared checks failing) and is reported via
    :class:`OracleCheckOutcome`/:class:`VariantOutcome`, never raised."""


# --------------------------------------------------------------------------
# Manifest loading
# --------------------------------------------------------------------------


def manifest_path(suite_class: str, reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> Path:
    if suite_class not in SUITE_CLASSES:
        raise SuiteError(f"unknown suite class {suite_class!r} (expected one of {SUITE_CLASSES})")
    return Path(reference_path) / "suite" / suite_class / "manifest.yaml"


def load_manifest(suite_class: str, reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    """Load one suite-class manifest (a top-level ``variants`` list) and
    run the full per-variant structural check (:func:`check_manifest_shape`)
    over it, raising `SuiteError` if anything is malformed -- e.g. a variant
    with a missing/empty ``oracle.checks`` list, which would otherwise
    produce ZERO check outcomes and have :attr:`VariantOutcome.ok` vacuously
    report ``True`` (``all(...)`` over an empty sequence), letting a
    genuinely unchecked variant silently "pass" the suite."""
    path = manifest_path(suite_class, reference_path)
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict) or "variants" not in doc:
        raise SuiteError(
            f"{path}: does not look like a suite manifest (no top-level 'variants' key)"
        )
    problems = check_manifest_shape(doc)
    if problems:
        formatted = "\n".join(f"  - {p}" for p in problems)
        raise SuiteError(f"{path}: manifest failed shape check:\n{formatted}")
    return doc


def check_manifest_shape(doc: dict) -> list[str]:
    """Return every structural problem found in a loaded manifest doc: each
    variant must declare an ``id``, a ``transformation`` (with a known
    ``kind``), and an ``oracle`` whose ``checks`` list has >=1 entry, each
    naming a ``check`` and a valid ``expected_result`` (``"pass"``/``"fail"``),
    with ``root_cause_contains`` (when present) a list of strings. Empty
    return == well-formed. This is deliberately independent of any
    particular reference tree -- it only inspects the manifest's own shape,
    not whether the declared ``check`` name is one validate.py actually
    produces (that cross-check happens per-run in :func:`evaluate_variant`,
    where a real :class:`~tools.harness.validate.ValidationResult` is
    available to check against)."""
    problems: list[str] = []
    variants = doc.get("variants")
    if not isinstance(variants, list) or not variants:
        return ["manifest has no non-empty top-level 'variants' list"]

    seen_ids: set[str] = set()
    for i, variant in enumerate(variants):
        label = f"variants[{i}]"
        if not isinstance(variant, dict):
            problems.append(f"{label}: not a mapping")
            continue

        vid = variant.get("id")
        if not vid or not isinstance(vid, str):
            problems.append(f"{label}: missing/empty 'id'")
        elif vid in seen_ids:
            problems.append(f"{label}: duplicate variant id {vid!r}")
        else:
            seen_ids.add(vid)
        label = vid or label

        if not variant.get("description"):
            problems.append(f"variant {label!r}: missing/empty 'description'")

        transformation = variant.get("transformation")
        if not isinstance(transformation, dict) or not transformation.get("kind"):
            problems.append(
                f"variant {label!r}: missing/malformed 'transformation' (needs a 'kind')"
            )
        elif transformation["kind"] not in _TRANSFORMATION_APPLIERS:
            problems.append(
                f"variant {label!r}: transformation kind {transformation['kind']!r} "
                f"is not one suite.py implements (known: {sorted(_TRANSFORMATION_APPLIERS)})"
            )

        oracle = variant.get("oracle")
        checks = (oracle or {}).get("checks") if isinstance(oracle, dict) else None
        if not isinstance(checks, list) or not checks:
            problems.append(f"variant {label!r}: missing/empty 'oracle.checks'")
            continue

        for j, entry in enumerate(checks):
            check_label = f"variant {label!r} oracle.checks[{j}]"
            if not isinstance(entry, dict):
                problems.append(f"{check_label}: not a mapping")
                continue
            if not entry.get("check"):
                problems.append(f"{check_label}: missing 'check' name")
            expected_result = entry.get("expected_result")
            if expected_result not in _VALID_EXPECTED_RESULTS:
                problems.append(
                    f"{check_label}: 'expected_result' must be one of "
                    f"{_VALID_EXPECTED_RESULTS}, got {expected_result!r}"
                )
            root_cause_contains = entry.get("root_cause_contains")
            if root_cause_contains is not None and not (
                isinstance(root_cause_contains, list)
                and all(isinstance(s, str) for s in root_cause_contains)
            ):
                problems.append(f"{check_label}: 'root_cause_contains' must be a list of strings")
            if expected_result == "fail" and not root_cause_contains:
                problems.append(
                    f"{check_label}: expected_result 'fail' must declare a non-empty "
                    f"'root_cause_contains' (the specific root cause, not just 'it fails')"
                )

    return problems


# --------------------------------------------------------------------------
# Transformation application -- deterministic, reproducible, applied ONLY to
# a fresh copy (see materialize_variant), never the committed tree.
# --------------------------------------------------------------------------


def _apply_identity(dest: Path, transformation: dict) -> None:
    """The normal-class baseline: no edit at all."""


def _apply_text_replace(dest: Path, transformation: dict) -> None:
    target_file = transformation.get("target_file")
    find = transformation.get("find")
    replace = transformation.get("replace")
    if not target_file or find is None or replace is None:
        raise SuiteError(
            f"text_replace transformation missing target_file/find/replace: {transformation}"
        )

    target_path = dest / target_file
    if not target_path.is_file():
        raise SuiteError(f"text_replace transformation's target_file does not exist: {target_path}")

    text = target_path.read_text(encoding="utf-8")
    count = text.count(find)
    if count != 1:
        raise SuiteError(
            f"text_replace transformation's `find` text must appear exactly once in "
            f"{target_file} for a deterministic, unambiguous edit -- found {count} "
            f"occurrence(s): {find!r}"
        )
    target_path.write_text(text.replace(find, replace, 1), encoding="utf-8")


#: Registry of implemented transformation kinds. Extend here, not by adding
#: ad hoc special-casing elsewhere, if a future variant needs a new kind.
_TRANSFORMATION_APPLIERS = {
    "identity": _apply_identity,
    "text_replace": _apply_text_replace,
}


def apply_transformation(dest: Path, transformation: dict) -> None:
    """Apply one declared transformation in place, to the tree already
    copied into ``dest`` (see :func:`materialize_variant` -- this function
    itself never copies)."""
    kind: Any = transformation.get("kind")
    applier = _TRANSFORMATION_APPLIERS.get(kind)
    if applier is None:
        raise SuiteError(
            f"unknown transformation kind {kind!r} (known: {sorted(_TRANSFORMATION_APPLIERS)})"
        )
    applier(dest, transformation)


def materialize_variant(
    variant: dict,
    dest: Path,
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
) -> Path:
    """Copy the real ``reference_path`` tree into ``dest`` and deterministically
    apply ``variant``'s declared transformation on top of that copy.

    ``dest`` must not already exist -- every call produces a fresh,
    isolated copy; the committed ``reference_path`` tree is never modified
    (only ever the source of a ``copytree``). Callers materialize into a
    ``tmp_path``/``tempfile`` location (see :func:`run_variant`), never into
    a path under the real repository tree.
    """
    reference_path = Path(reference_path)
    dest = Path(dest)
    if dest.exists():
        raise SuiteError(f"materialize_variant destination already exists: {dest}")

    shutil.copytree(reference_path, dest)
    apply_transformation(dest, variant.get("transformation") or {})
    return dest


# --------------------------------------------------------------------------
# Oracle verification: run tools.harness.validate over the materialized
# variant and compare the ACTUAL per-check outcome to the DECLARED oracle.
# --------------------------------------------------------------------------


@dataclass
class OracleCheckOutcome:
    """One declared oracle-check entry's actual-vs-declared comparison."""

    check_name: str
    expected_result: str  # "pass" | "fail"
    actual_passed: bool
    details: str
    root_cause_missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True iff the ACTUAL outcome matches the DECLARED oracle exactly:
        for ``expected_result == "pass"``, the named check must have
        actually passed; for ``"fail"``, the named check must have actually
        failed AND every declared ``root_cause_contains`` substring must be
        present in its ``details`` -- so a variant that merely fails for
        some unrelated reason (or a false pass) does not silently count as
        a match."""
        if self.expected_result == "pass":
            return self.actual_passed
        return (not self.actual_passed) and not self.root_cause_missing

    def format_report(self) -> str:
        status = "OK" if self.ok else "MISMATCH"
        actual = "pass" if self.actual_passed else "fail"
        line = (
            f"  [{status}] check={self.check_name} expected={self.expected_result} actual={actual}"
        )
        if self.root_cause_missing:
            line += f" missing_root_cause={self.root_cause_missing}"
        return line


@dataclass
class VariantOutcome:
    """Every declared oracle-check outcome for one variant."""

    variant_id: str
    suite_class: str
    check_outcomes: list[OracleCheckOutcome] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.check_outcomes)

    def format_report(self) -> str:
        status = "OK" if self.ok else "MISMATCH"
        lines = [f"variant {self.variant_id} ({self.suite_class}): {status}"]
        lines.extend(c.format_report() for c in self.check_outcomes)
        return "\n".join(lines)


def evaluate_variant(
    variant: dict,
    materialized_path: Path,
    suite_class: str,
) -> VariantOutcome:
    """Run ``tools.harness.validate.main()`` over the already-materialized
    variant tree at ``materialized_path`` and compare every declared
    ``oracle.checks`` entry's actual outcome against what it declares."""
    result = validate_module.main(str(materialized_path))
    checks_by_name = {c.name: c for c in result.checks}

    outcomes: list[OracleCheckOutcome] = []
    for entry in (variant.get("oracle") or {}).get("checks") or []:
        check_name = entry["check"]
        expected_result = entry["expected_result"]
        root_cause_contains = entry.get("root_cause_contains") or []

        check_result = checks_by_name.get(check_name)
        if check_result is None:
            raise SuiteError(
                f"variant {variant.get('id')!r} declares an oracle check "
                f"{check_name!r} that tools.harness.validate.main() does not "
                f"produce (known: {sorted(checks_by_name)})"
            )

        missing = [s for s in root_cause_contains if s not in check_result.details]
        outcomes.append(
            OracleCheckOutcome(
                check_name=check_name,
                expected_result=expected_result,
                actual_passed=check_result.passed,
                details=check_result.details,
                root_cause_missing=missing,
            )
        )

    return VariantOutcome(
        variant_id=variant.get("id", "<unnamed>"), suite_class=suite_class, check_outcomes=outcomes
    )


def run_variant(
    variant: dict,
    suite_class: str,
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
    work_dir: Path | None = None,
) -> VariantOutcome:
    """Materialize ``variant`` (under ``work_dir`` if given, else a fresh
    ``tempfile.TemporaryDirectory`` cleaned up automatically) and run the
    full oracle-verification described in :func:`evaluate_variant`."""
    reference_path = Path(reference_path)

    def _run(dest_root: Path) -> VariantOutcome:
        dest = dest_root / (variant.get("id") or "variant")
        materialize_variant(variant, dest, reference_path=reference_path)
        return evaluate_variant(variant, dest, suite_class)

    if work_dir is not None:
        return _run(Path(work_dir))

    with tempfile.TemporaryDirectory(prefix="epb_suite_") as tmp:
        return _run(Path(tmp))


@dataclass
class SuiteRunResult:
    """Every variant's outcome for one suite-class manifest run."""

    suite_class: str
    variant_outcomes: list[VariantOutcome] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(v.ok for v in self.variant_outcomes)

    def format_report(self) -> str:
        lines = [f"suite class: {self.suite_class}"]
        lines.extend(v.format_report() for v in self.variant_outcomes)
        return "\n".join(lines)


def run_manifest(
    suite_class: str,
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
    work_dir: Path | None = None,
) -> SuiteRunResult:
    """Load ``suite_class``'s manifest and run every declared variant's
    oracle verification (see :func:`run_variant`)."""
    manifest = load_manifest(suite_class, reference_path)
    outcomes = [
        run_variant(variant, suite_class, reference_path=reference_path, work_dir=work_dir)
        for variant in manifest["variants"]
    ]
    return SuiteRunResult(suite_class=suite_class, variant_outcomes=outcomes)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.harness.suite",
        description=(
            "Materialize each declared suite variant (normal/negative/"
            "mutation) and confirm tools.harness.validate's actual per-check "
            "outcome matches the variant's declared oracle."
        ),
    )
    parser.add_argument(
        "suite_class",
        nargs="?",
        choices=[*SUITE_CLASSES, "all"],
        default="all",
        help="which suite class to run (default: all three)",
    )
    parser.add_argument(
        "--reference-path",
        default=str(DEFAULT_REFERENCE_PATH),
        help=f"path to the real reference/epb tree to derive variants from (default: {DEFAULT_REFERENCE_PATH})",
    )
    args = parser.parse_args(argv)

    require_derived_subset(args.reference_path)
    classes = SUITE_CLASSES if args.suite_class == "all" else (args.suite_class,)
    overall_ok = True
    for suite_class in classes:
        result = run_manifest(suite_class, reference_path=args.reference_path)
        print(result.format_report())
        overall_ok = overall_ok and result.ok

    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
