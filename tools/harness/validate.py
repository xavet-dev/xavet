"""Reference self-validation entrypoint.

Usage:
    python -m tools.harness.validate reference/epb

This is the single, deterministic (no-LLM) entrypoint. Its CLI (``_cli``,
invoked via ``python -m tools.harness.validate``) runs, in order:

  (A) every self-consistency check the harness has accumulated,
      aggregated into one :class:`ValidationResult` (via :func:`main`) --
      described below; then
  (B) the Task 14 suite classification (:mod:`tools.harness.suite`) over the
      same reference tree's ``suite/{normal,negative,mutation}/manifest.yaml``
      -- every declared variant's actual outcome checked against its
      declared oracle.

Both are folded by :func:`run_full` into one :class:`FullValidationResult`;
the process exits non-zero if EITHER (A) has a failing check OR (B) has an
unmet oracle anywhere. See the ``run_full``/``FullValidationResult``
docstrings below for the Task 15 details. :func:`main` itself is unchanged
from Task 13 and still performs only part (A), aggregated into one
:class:`ValidationResult`:

  1. **schema**   -- structural JSON-Schema validation of all 6 canonical
     YAML layers (``tools.harness.schema``, Task 3).
  2. **source**   -- **offline-only** checksum verification of the committed
     derived ARXML subset against ``PROVENANCE.md`` (``tools.harness.source``
     default mode, Task 2). Deliberately never ``--verify-upstream``: this
     entrypoint must succeed on a clean checkout with no upstream archive
     present.
  3. **arxml**    -- both ARXML files parse and lift into one canonical
     typed graph (``tools.harness.arxml``, Task 4).
  4. **behavior** -- reachability + determinism + guard-totality over
     ``behavior.yaml``/``behavior_semantics.yaml`` (``tools.harness.behavior``,
     Task 6).
  5. **trace**    -- dangling-ref + skeleton + full-chain completeness over
     ``traceability.yaml`` (``tools.harness.trace``, Tasks 7 + 11).
  6. **contracts** -- every contract's ``symbol``/``behavior_ref``/``port_ref``
     resolves (the Task 8 cross-check, exposed as
     ``tools.harness.resolver.check_contracts_cross_check``).
  7. **vectors**  -- the executable oracle: compiles and RUNS the real
     reference ``epb.c``/``epb.h`` against every vector in
     ``test_vectors.yaml`` (``tools.harness.vectors``, Task 10). This is the
     one check that invokes the host C compiler.
  8. **expected** -- the real graph/symbols/traceability compared against
     themselves (``tools.harness.expected``, Task 12); zero findings is the
     self-consistency baseline.
  9. **resolver** -- the cross-layer semantic resolver: dangling-ref
     resolution plus ARXML-derived enum-membership checks across every
     canonical layer (``tools.harness.resolver``, Task 13).

Each check produces exactly one :class:`CheckResult` with a pass/fail
verdict and an evidence-bearing ``details`` string (which file/field/value,
never just "something is wrong"). ``ValidationResult``/``CheckResult``/
``.ok`` preserve the exact shape Task 1 established -- this module only adds
checks, it never changes that shape.

Task 15 finalizes the **single entrypoint**: ``python -m tools.harness.validate
<reference_path>`` now runs BOTH of the following, and exits non-zero if
EITHER fails:

  A. the 9-check self-validation above (:func:`main`), run once directly on
     ``<reference_path>`` (normally the real, committed ``reference/epb``);
  B. the **suite classification** (:mod:`tools.harness.suite`, Task 14) --
     every declared variant in all three ``normal``/``negative``/``mutation``
     manifests under ``<reference_path>/suite/`` is materialized and checked
     against its declared oracle. An unmet oracle -- a negative/mutation
     variant whose declared check unexpectedly PASSES, or a normal variant
     whose declared check unexpectedly FAILS -- counts as a failure here,
     exactly like a failing check in (A).

:func:`run_full` is the orchestration function that performs both and folds
them into one :class:`FullValidationResult`; the CLI (``_cli``) calls it and
returns ``0`` iff ``result.ok`` is ``True``. ``main()``/``ValidationResult``
themselves are UNCHANGED by Task 15 -- they still perform exactly the 9-check
normal-tree self-validation described above (existing callers, including
``tools.harness.suite``'s own per-variant runs and
``tools/harness/tests/test_validate_normal.py``, keep working unmodified).
``suite`` is imported lazily inside :func:`run_full` (not at module scope)
because :mod:`tools.harness.suite` itself imports this module -- a top-level
``import tools.harness.suite`` here would be circular.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from tools.harness import arxml as arxml_module
from tools.harness import behavior as behavior_module
from tools.harness import expected as expected_module
from tools.harness import resolver as resolver_module
from tools.harness import schema as schema_module
from tools.harness import source as source_module
from tools.harness import trace as trace_module
from tools.harness import vectors as vectors_module
from tools.harness.source_files import require_derived_subset


@dataclass
class CheckResult:
    """Outcome of a single named check performed against the reference tree."""

    name: str
    passed: bool
    details: str = ""


@dataclass
class ValidationResult:
    """Structured, aggregated result of a full reference validation run."""

    reference_path: Path
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if every check so far has passed (vacuously true when empty)."""
        return all(check.passed for check in self.checks)


#: The 6 canonical YAML layers schema.py structurally validates.
_SCHEMA_LAYERS = (
    "requirements",
    "behavior",
    "behavior_semantics",
    "traceability",
    "contracts",
    "test_vectors",
)


# --------------------------------------------------------------------------
# Individual checks -- each returns exactly one CheckResult with a clear,
# evidence-bearing `details` string.
# --------------------------------------------------------------------------


def _check_schema(reference_path: Path) -> CheckResult:
    problems = []
    for layer in _SCHEMA_LAYERS:
        result = schema_module.validate_canonical_layer(layer, reference_path)
        if not result.ok:
            problems.append(result.format_report())
    if problems:
        return CheckResult("schema", False, "\n".join(problems))
    return CheckResult(
        "schema", True, f"all {len(_SCHEMA_LAYERS)} canonical layers structurally valid"
    )


def _check_source(reference_path: Path) -> CheckResult:
    """Offline-only: verify the committed derived ARXML subset's checksum
    against PROVENANCE.md. Deliberately never --verify-upstream (see module
    docstring) -- this must succeed on a clean checkout with no upstream
    archive present."""
    result = source_module.verify_offline(reference_path)
    return CheckResult("source", result.ok, result.message)


def _check_arxml(reference_path: Path) -> CheckResult:
    extracted = reference_path / "arch" / "Epb_ConfigI.arxml"
    authored = reference_path / "arch" / "Epb_ConfigI_authored.arxml"
    try:
        graph = arxml_module.load_canonical_graph(extracted, authored)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("arxml", False, f"failed to load canonical ARXML graph: {exc}")
    details = (
        f"both ARXML files parsed and lifted into one canonical graph: "
        f"{len(graph.components)} components, {len(graph.ports)} ports, "
        f"{len(graph.interfaces)} interfaces, {len(graph.data_types)} data types, "
        f"{len(graph.compu_methods)} compu-methods, {len(graph.connectors)} connectors, "
        f"{len(graph.runnables)} runnables, {len(graph.events)} events"
    )
    return CheckResult("arxml", True, details)


def _check_behavior(reference_path: Path) -> CheckResult:
    try:
        result = behavior_module.analyze(reference_path=reference_path)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("behavior", False, f"failed to load/analyze behavior layer: {exc}")
    if not result.ok:
        return CheckResult("behavior", False, "; ".join(str(f) for f in result.findings))
    return CheckResult("behavior", True, "reachability + determinism + guard-totality: 0 findings")


def _check_trace(reference_path: Path) -> CheckResult:
    try:
        result = trace_module.analyze(reference_path=reference_path)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("trace", False, f"failed to load/analyze traceability layer: {exc}")
    if not result.ok:
        return CheckResult("trace", False, "; ".join(str(f) for f in result.findings))
    return CheckResult(
        "trace", True, "dangling-ref + skeleton + full-chain completeness: 0 findings"
    )


def _check_contracts(reference_path: Path) -> CheckResult:
    """Task 8's contract cross-check (symbol/behavior_ref/port_ref
    resolution), reusing tools.harness.resolver.check_contracts_cross_check
    rather than a second implementation."""
    try:
        registry = resolver_module.load_registry(reference_path)
        behavior_ids = trace_module.load_behavior_element_ids(reference_path)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("contracts", False, f"failed to load registry: {exc}")

    port_names = {p.name for p in registry.graph.ports}
    known_symbols = {r.symbol for r in registry.graph.runnables if r.symbol}
    known_symbols.add("Epb_Init")

    findings = resolver_module.check_contracts_cross_check(
        registry.contracts, behavior_ids, port_names, known_symbols
    )
    if findings:
        return CheckResult("contracts", False, "; ".join(str(f) for f in findings))
    return CheckResult(
        "contracts",
        True,
        f"every contract's symbol/behavior_ref/port_ref resolves "
        f"({len(registry.contracts.get('contracts') or [])} contracts checked)",
    )


def _check_vectors(reference_path: Path) -> CheckResult:
    """The executable oracle: compiles and RUNS the real reference epb.c/
    epb.h against every vector in test_vectors.yaml. This is part of what
    "the reference passes its own self-validation" must mean -- not merely
    static YAML checks."""
    src_dir = reference_path / "src"
    vectors_path = reference_path / "canonical" / "test_vectors.yaml"
    driver_c = src_dir / "epb_driver.c"
    try:
        result = vectors_module.run_vectors(src_dir, vectors_path, driver_c=driver_c)
    except vectors_module.VectorsError as exc:
        return CheckResult("vectors", False, f"executable oracle infrastructure failure: {exc}")

    if not result.ok:
        failing = [r.format_report() for r in result.results if not r.ok]
        return CheckResult("vectors", False, "\n".join(failing))

    total = len(result.results)
    return CheckResult(
        "vectors", True, f"{total}/{total} vectors passed against the real reference epb.c"
    )


def _check_expected(reference_path: Path) -> CheckResult:
    """The real graph/symbols/traceability compared against themselves --
    zero findings is the self-consistency baseline (Task 12)."""
    try:
        graph = expected_module.load_arxml_graph(reference_path)
        contracts_doc = expected_module.load_contracts_doc(reference_path)
        traceability_doc = expected_module.load_traceability_doc(reference_path)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("expected", False, f"failed to load sources for self-comparison: {exc}")

    findings: list = []

    graph_result = expected_module.compare_graph(graph, reference_path=reference_path)
    findings.extend(graph_result.findings)

    symbols_doc = expected_module.derive_expected_symbols_doc(contracts_doc)
    candidate_symbols = {
        row["symbol"]: row["signature"] for row in symbols_doc.get("symbols") or []
    }
    symbols_result = expected_module.compare_symbols(
        candidate_symbols, reference_path=reference_path
    )
    findings.extend(symbols_result.findings)

    candidate_chains = expected_module.derive_expected_traceability_doc(traceability_doc)["chains"]
    trace_result = expected_module.compare_traceability(
        candidate_chains, reference_path=reference_path
    )
    findings.extend(trace_result.findings)

    errors = [f for f in findings if f.severity == expected_module.ERROR]
    if errors:
        return CheckResult("expected", False, "; ".join(str(f) for f in errors))
    return CheckResult(
        "expected",
        True,
        f"graph/symbols/traceability self-comparison: 0 errors "
        f"({len(findings)} total findings incl. warnings)",
    )


def _check_resolver(reference_path: Path) -> CheckResult:
    """The Task 13 cross-layer resolver: dangling-ref resolution +
    ARXML-derived enum-membership checks across every canonical layer."""
    try:
        result = resolver_module.analyze(reference_path)
    except Exception as exc:  # noqa: BLE001 - surfaced as a check failure
        return CheckResult("resolver", False, f"failed to load registry: {exc}")

    if not result.ok:
        return CheckResult("resolver", False, "; ".join(str(f) for f in result.findings))
    return CheckResult(
        "resolver",
        True,
        "cross-layer dangling-ref resolution + ARXML-derived enum-membership "
        "checks across all 6 canonical layers: 0 findings",
    )


@dataclass
class FullValidationResult:
    """The Task 15 single-entrypoint result: the 9-check self-validation
    (:func:`main`) PLUS the suite classification (all declared
    normal/negative/mutation variants checked against their declared
    oracle). ``.ok`` is the overall pass/fail the CLI's exit code reflects."""

    reference_path: Path
    normal_result: ValidationResult
    suite_results: list = field(default_factory=list)  # list[suite.SuiteRunResult]

    @property
    def ok(self) -> bool:
        """True iff every one of the 9 normal checks passed AND every
        declared oracle across all three suite manifests was met (a
        negative/mutation variant unexpectedly passing, or the normal
        variant unexpectedly failing, makes this False)."""
        return self.normal_result.ok and all(s.ok for s in self.suite_results)

    def format_report(self) -> str:
        lines = [f"== self-validation: {self.reference_path} =="]
        for check in self.normal_result.checks:
            status = "PASS" if check.passed else "FAIL"
            lines.append(f"[{status}] {check.name}: {check.details}")
        lines.append("")
        lines.append("== suite classification (normal/negative/mutation) ==")
        for suite_result in self.suite_results:
            lines.append(suite_result.format_report())
        lines.append("")
        lines.append(f"OVERALL: {'PASS' if self.ok else 'FAIL'}")
        return "\n".join(lines)


def run_full(path: str) -> FullValidationResult:
    """The Task 15 single entrypoint: run the 9-check self-validation
    (:func:`main`) over ``path``, then classify every declared suite variant
    (normal/negative/mutation, from ``<path>/suite/*/manifest.yaml``) against
    its declared oracle. Both parts must succeed for the overall result to be
    ``.ok`` -- see :class:`FullValidationResult`."""
    # Local import: tools.harness.suite imports tools.harness.validate (to run
    # validate.main() over each materialized variant), so a top-level import
    # here would be circular. By the time this function is actually called,
    # both modules are fully loaded.
    from tools.harness import suite as suite_module

    reference_path = Path(path)
    normal_result = main(path)
    suite_results = [
        suite_module.run_manifest(suite_class, reference_path=reference_path)
        for suite_class in suite_module.SUITE_CLASSES
    ]
    return FullValidationResult(
        reference_path=reference_path,
        normal_result=normal_result,
        suite_results=suite_results,
    )


def main(path: str) -> ValidationResult:
    """Run the 9-check reference self-validation over the tree rooted at
    ``path``: schema + source(offline) + arxml + behavior + trace(full) +
    contracts + vectors + expected + resolver, one CheckResult each. Never
    invokes ``--verify-upstream`` -- succeeds on a clean checkout with no
    upstream archive present. This is part (A) of the CLI's full run; see
    :func:`run_full` for part (B), the suite classification."""
    reference_path = Path(path)
    checks = [
        _check_schema(reference_path),
        _check_source(reference_path),
        _check_arxml(reference_path),
        _check_behavior(reference_path),
        _check_trace(reference_path),
        _check_contracts(reference_path),
        _check_vectors(reference_path),
        _check_expected(reference_path),
        _check_resolver(reference_path),
    ]
    return ValidationResult(reference_path=reference_path, checks=checks)


def _cli(argv: list[str]) -> int:
    """The single entrypoint (Task 15): full self-validation (the 9 checks)
    PLUS suite classification (normal/negative/mutation), folded into one
    exit code -- 0 iff both parts are fully ok, 1 otherwise (any of the 9
    checks failing, any suite variant's declared oracle unmet, or a reference
    without the derived subset or a path that is no reference, which are each
    answered with one message)."""
    if len(argv) != 2:
        print("usage: python -m tools.harness.validate <reference_path>", file=sys.stderr)
        return 2

    require_derived_subset(argv[1])
    result = run_full(argv[1])
    print(result.format_report())

    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
