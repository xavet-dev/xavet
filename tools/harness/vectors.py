"""Executable test-vector oracle (Task 10): a reusable, CANDIDATE-AGNOSTIC
runner for reference/epb/canonical/test_vectors.yaml.

This module takes:
  * a path to a candidate ``.c``/``.h`` pair implementing the C contract
    documented in ``reference/epb/canonical/contracts.yaml`` (``Epb_Init``,
    ``Epb_Tick``, ``Epb_State``/``Epb_TickInputs``/``Epb_TickOutputs``), and
  * a path (or already-loaded document) for ``test_vectors.yaml``,

compiles the candidate together with the fixed contract-adapter driver
(``reference/epb/src/epb_driver.c``) into a temporary executable, runs it
ONCE PER VECTOR feeding that vector's per-tick inputs, and compares the
FULL observed per-tick state+output sequence against the vector's expected
sequence -- reporting exactly which tick/field mismatched, not just
pass/fail.

Candidate-agnosticism is the whole point: ``epb_driver.c`` is written only
against the contract's documented type/function names, never against
``epb.c``'s internals, so it links against ANY conforming candidate. The
real reference implementation (``reference/epb/src/epb.c``) is simply the
FIRST candidate this runner is pointed at -- see
``tools/harness/tests/test_vectors.py``'s end-to-end test, which points it
there and asserts every vector PASSES. A future SUT-produced ``epb.c`` is
just another candidate run through this exact same mechanism.

Compiler flags note: unlike ``tools/harness/tests/test_c_build.py`` (Task 9),
which enforces ``-Werror`` on the *known-good, hand-authored reference
implementation* as a code-quality gate, this module compiles candidates
with ``-Wall -Wextra`` but WITHOUT ``-Werror``. Task 10's job is behavioral
truth (does the candidate's Epb_Tick produce the right state+output
sequence?), not style conformance -- a future SUT-produced candidate might
trigger a benign warning unrelated to correctness, and that must not be
conflated with (or mask) a genuine vector mismatch. Compiler diagnostics are
still captured and surfaced in the build-failure message for visibility;
only a nonzero exit status (a real compile error) fails the build.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
DEFAULT_SRC_DIR = DEFAULT_REFERENCE_PATH / "src"
DEFAULT_DRIVER_C = DEFAULT_SRC_DIR / "epb_driver.c"
DEFAULT_VECTORS_PATH = DEFAULT_REFERENCE_PATH / "canonical" / "test_vectors.yaml"

# See the module docstring's "Compiler flags note" for why -Werror is
# deliberately NOT included here (contrast with test_c_build.py's
# WARNING_FLAGS, which does include it for the reference implementation).
CANDIDATE_BUILD_FLAGS = ["-std=c11", "-Wall", "-Wextra"]

# The 5 Epb_TickInputs fields, in epb.h field-declaration order -- this is
# also the exact per-line token order epb_driver.c's input-file format
# requires.
_INPUT_FIELDS = ("EpbSwitchPos", "EpbActrDiagRaw", "EpbActvn", "VehHldSt", "OperMod")

# The 4 Epb_TickOutputs fields, in epb.h field-declaration order -- also the
# key names epb_driver.c prints on each output line.
_OUTPUT_FIELDS = ("EpbActrMod", "EpbActrFltSt", "EpbBtnCtrlSt", "EpbDrvrActvnIndcn")


class VectorsError(RuntimeError):
    """Raised for infrastructure failures (missing files, compile failure,
    a driver that crashes or emits unparseable output) -- distinct from a
    *mismatch*, which is a normal, expected outcome for a non-conforming
    candidate and is reported via `VectorResult`/`TickMismatch`, not raised."""


# --------------------------------------------------------------------------
# Result data structures
# --------------------------------------------------------------------------


@dataclass
class TickMismatch:
    """One concrete disagreement between the expected and observed sequence
    for a single vector, pinned to the exact tick and field that differed."""

    tick: int
    field: str
    expected: Any
    actual: Any

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"tick {self.tick}, field {self.field!r}: expected {self.expected!r}, got {self.actual!r}"


@dataclass
class VectorResult:
    """Outcome of replaying one vector against one candidate."""

    vector_id: str
    requirement_id: str | None
    mismatches: list[TickMismatch] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def format_report(self) -> str:
        if self.ok:
            return f"[PASS] {self.vector_id} (requirement_id={self.requirement_id})"
        lines = [
            f"[FAIL] {self.vector_id} (requirement_id={self.requirement_id}): "
            f"{len(self.mismatches)} mismatch(es)"
        ]
        lines.extend(f"  - {m}" for m in self.mismatches)
        return "\n".join(lines)


@dataclass
class VectorsRunResult:
    """Outcome of replaying every vector in a test_vectors.yaml document
    against one candidate."""

    candidate_label: str
    results: list[VectorResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def format_report(self) -> str:
        lines = [f"candidate: {self.candidate_label}"]
        lines.extend(r.format_report() for r in self.results)
        passed = sum(1 for r in self.results if r.ok)
        lines.append(f"{passed}/{len(self.results)} vectors passed")
        return "\n".join(lines)


# --------------------------------------------------------------------------
# Vectors-doc loading (accepts a path OR an already-loaded dict, so tests
# can mutate an in-memory fixture without round-tripping through a file)
# --------------------------------------------------------------------------


def _load_vectors_doc(vectors: Path | str | dict) -> dict:
    if isinstance(vectors, dict):
        return vectors
    path = Path(vectors)
    if not path.is_file():
        raise VectorsError(f"test vectors file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict) or "vectors" not in doc:
        raise VectorsError(
            f"{path}: does not look like a test_vectors.yaml document (no top-level 'vectors' key)"
        )
    return doc


# --------------------------------------------------------------------------
# Candidate resolution + build
# --------------------------------------------------------------------------


def _find_c_compiler() -> str:
    import os

    candidates = [
        os.environ.get("CC"),
        "/usr/bin/clang",
        "/usr/bin/gcc",
        shutil.which("cc"),
        shutil.which("clang"),
        shutil.which("gcc"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise VectorsError("no host C compiler found (checked $CC, /usr/bin/clang, /usr/bin/gcc, PATH)")


def resolve_candidate(candidate_path: Path, candidate_h: Path | None = None) -> tuple[Path, Path]:
    """Resolve a user-given candidate path into an explicit (c_file, h_file)
    pair.

    ``candidate_path`` may be:
      * a directory containing ``epb.c`` and ``epb.h``, or
      * an explicit path to the candidate's ``.c`` file (its ``.h`` is
        assumed to be ``epb.h`` in the same directory unless ``candidate_h``
        is given explicitly).
    """
    candidate_path = Path(candidate_path)

    if candidate_path.is_dir():
        c_file = candidate_path / "epb.c"
        h_file = candidate_h or (candidate_path / "epb.h")
    else:
        c_file = candidate_path
        h_file = candidate_h or (candidate_path.parent / "epb.h")

    if not c_file.is_file():
        raise VectorsError(f"candidate .c file not found: {c_file}")
    if not h_file.is_file():
        raise VectorsError(f"candidate .h file not found: {h_file}")

    return c_file, h_file


def build_candidate_executable(
    candidate_c: Path,
    candidate_h: Path,
    build_dir: Path,
    driver_c: Path = DEFAULT_DRIVER_C,
    cc: str | None = None,
) -> Path:
    """Compile+link ``driver_c`` (unmodified, candidate-agnostic) together
    with ``candidate_c`` into an executable under ``build_dir``. Raises
    `VectorsError` (with full compiler stdout/stderr) on a genuine
    compile/link failure.

    IMPORTANT include-resolution note: a plain-quoted ``#include "epb.h"``
    is resolved by the C standard (and by gcc/clang in practice) by first
    searching the directory of the file THAT CONTAINS THE DIRECTIVE, before
    consulting any ``-I`` search path. ``driver_c`` defaults to
    ``reference/epb/src/epb_driver.c``, which lives in the SAME directory
    as the REFERENCE's own ``epb.h`` -- so if the driver were compiled
    in-place with only ``-I <candidate header dir>`` tacked on, its
    ``#include "epb.h"`` would resolve to the reference header regardless
    of what ``-I`` path was passed, silently defeating candidate-agnosticism
    for any candidate whose header differs from the reference's (verified
    empirically: a candidate epb.h with a reordered enum, compiled the old
    way, produced systematic field-swapped mismatches against a candidate
    that was otherwise byte-for-byte behaviorally identical to the
    reference).

    To make header resolution genuinely candidate-scoped, this function
    compiles from an ISOLATED staging directory containing COPIES of
    ``candidate_c``, ``driver_c``, and ``candidate_h`` (always staged as
    ``epb.h``) -- so both ``driver_c``'s and ``candidate_c``'s
    same-directory quoted-include search finds the CANDIDATE's header,
    with no possibility of a same-directory reference-header shadow ever
    existing alongside it."""
    cc = cc or _find_c_compiler()
    if not driver_c.is_file():
        raise VectorsError(f"contract-adapter driver not found: {driver_c}")

    exe_path = build_dir / "epb_vectors_driver"

    stage_dir = build_dir / "_stage"
    stage_dir.mkdir(parents=True, exist_ok=True)

    # Fixed, collision-proof staged filenames -- NOT derived from
    # candidate_c.name / driver_c.name. resolve_candidate() explicitly
    # allows an arbitrarily-named explicit candidate .c path, so if the
    # staged names were derived from the originals, a candidate whose
    # basename happens to match the driver's (e.g. "epb_driver.c") would
    # collide with the staged driver copy: since the driver is written
    # second, it would silently overwrite the staged candidate, and the
    # same file would then be passed to the compiler twice (as both
    # driver and candidate), producing a spurious link failure (e.g.
    # duplicate `main`) for an otherwise-valid candidate.
    staged_h = stage_dir / "epb.h"
    staged_c = stage_dir / "candidate.c"
    staged_driver = stage_dir / "driver.c"

    staged_h.write_bytes(candidate_h.read_bytes())
    staged_c.write_bytes(candidate_c.read_bytes())
    staged_driver.write_bytes(driver_c.read_bytes())

    result = subprocess.run(
        [
            cc,
            *CANDIDATE_BUILD_FLAGS,
            "-I",
            str(stage_dir),
            str(staged_driver),
            str(staged_c),
            "-o",
            str(exe_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not exe_path.is_file():
        raise VectorsError(
            f"failed to compile/link candidate ({candidate_c}) with driver ({driver_c}):\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return exe_path


# --------------------------------------------------------------------------
# Per-vector input-file generation + driver invocation + output parsing
# --------------------------------------------------------------------------


def _tick_input_line(tick_inputs: dict) -> str:
    missing = [f for f in _INPUT_FIELDS if f not in tick_inputs]
    if missing:
        raise VectorsError(f"tick inputs missing field(s) {missing}: {tick_inputs}")
    return " ".join(str(tick_inputs[f]) for f in _INPUT_FIELDS)


def _write_driver_input_file(vector: dict, path: Path) -> None:
    lines = []
    for tick in vector["ticks"]:
        tick_inputs = tick.get("inputs")
        if not isinstance(tick_inputs, dict):
            raise VectorsError(
                f"vector {vector.get('id')!r} tick {tick.get('tick')!r} has no 'inputs' map "
                "(vectors.py needs a per-tick stimulus to feed the driver)"
            )
        lines.append(_tick_input_line(tick_inputs))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse_driver_output_line(line: str) -> dict:
    fields: dict[str, str] = {}
    for token in line.strip().split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        fields[key] = value
    return fields


def _safe_vector_id_for_filename(vector_id: Any) -> str:
    """Reject a vector ``id`` that could escape ``work_dir`` when used to
    build an output filename. ``test_vectors.schema.json`` only constrains
    ``id`` to be a non-empty string -- it permits ``/`` or an
    absolute-path-like value -- and ``pathlib.Path.__truediv__`` treats a
    joined component that looks absolute as REPLACING the left-hand path
    entirely (e.g. ``Path("/work") / "/etc/passwd_input.txt"`` ==
    ``Path("/etc/passwd_input.txt")``), so a corrupted/malicious vectors
    file could otherwise redirect a write outside ``work_dir``. Fails
    loudly rather than silently escaping."""
    if (
        not isinstance(vector_id, str)
        or not vector_id
        or "/" in vector_id
        or "\\" in vector_id
        or vector_id in (".", "..")
    ):
        raise VectorsError(
            f"unsafe vector id for use in a filename: {vector_id!r} "
            "(must be a non-empty string with no path separators or '.'/'..' )"
        )
    return vector_id


def run_driver(executable: Path, vector: dict, work_dir: Path) -> list[dict]:
    """Write the vector's per-tick inputs to a temp file, run the compiled
    candidate executable once against it, and parse its stdout into a list
    of ``{"tick": int, "state": str, "outputs": {field: str, ...}}`` dicts,
    one per observed tick, in output order."""
    safe_id = _safe_vector_id_for_filename(vector.get("id", "vector"))
    input_path = work_dir / f"{safe_id}_input.txt"
    _write_driver_input_file(vector, input_path)

    result = subprocess.run(
        [str(executable), str(input_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise VectorsError(
            f"driver exited {result.returncode} running vector {vector.get('id')!r}:\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )

    observed: list[dict] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parsed = _parse_driver_output_line(line)
        if "tick" not in parsed or "state" not in parsed:
            raise VectorsError(
                f"could not parse driver output line for vector {vector.get('id')!r}: {line!r}"
            )
        try:
            tick_num = int(parsed["tick"])
        except ValueError as exc:
            raise VectorsError(
                f"non-integer tick number in driver output for vector {vector.get('id')!r}: {line!r}"
            ) from exc
        outputs = {f: parsed.get(f) for f in _OUTPUT_FIELDS}
        observed.append({"tick": tick_num, "state": parsed["state"], "outputs": outputs})

    return observed


# --------------------------------------------------------------------------
# Comparison: full observed sequence vs. expected sequence
# --------------------------------------------------------------------------


def compare_vector(vector: dict, observed_ticks: list[dict]) -> list[TickMismatch]:
    """Compare the FULL observed per-tick sequence against `vector`'s
    expected `ticks` sequence, tick by tick, field by field. Returns every
    mismatch found (empty == exact match) -- deliberately does not stop at
    the first mismatch, so a caller gets the complete picture."""
    expected_ticks = vector["ticks"]
    mismatches: list[TickMismatch] = []

    if len(observed_ticks) != len(expected_ticks):
        mismatches.append(
            TickMismatch(
                tick=-1,
                field="sequence_length",
                expected=len(expected_ticks),
                actual=len(observed_ticks),
            )
        )

    for expected, observed in zip(expected_ticks, observed_ticks):
        tick_num = expected.get("tick")

        if observed.get("tick") != tick_num:
            mismatches.append(
                TickMismatch(
                    tick=tick_num, field="tick", expected=tick_num, actual=observed.get("tick")
                )
            )

        expected_state = expected.get("state")
        observed_state = observed.get("state")
        if str(expected_state) != str(observed_state):
            mismatches.append(
                TickMismatch(
                    tick=tick_num, field="state", expected=expected_state, actual=observed_state
                )
            )

        expected_outputs = expected.get("outputs") or {}
        observed_outputs = observed.get("outputs") or {}
        # Compare over the FULL fixed set of Epb_TickOutputs fields, not
        # just whatever keys `expected_outputs` happens to contain --
        # test_vectors.schema.json's `outputs` now `required`s all four
        # Epb_TickOutputs fields, but we still compare defensively over the
        # full fixed field set rather than trusting that every vector on
        # disk has been (re-)validated against the current schema. A field
        # missing on EITHER side is itself reported as a mismatch (sentinel
        # "<missing>"), not silently skipped.
        for out_field in _OUTPUT_FIELDS:
            has_expected = out_field in expected_outputs
            has_observed = out_field in observed_outputs
            expected_value = (
                expected_outputs.get(out_field, "<missing>") if has_expected else "<missing>"
            )
            actual_value = (
                observed_outputs.get(out_field, "<missing>") if has_observed else "<missing>"
            )
            if not has_expected or not has_observed or str(expected_value) != str(actual_value):
                mismatches.append(
                    TickMismatch(
                        tick=tick_num,
                        field=out_field,
                        expected=expected_value,
                        actual=actual_value,
                    )
                )

    return mismatches


# --------------------------------------------------------------------------
# Top-level entrypoint
# --------------------------------------------------------------------------


def run_vectors(
    candidate_path: Path,
    vectors: Path | str | dict,
    candidate_h: Path | None = None,
    driver_c: Path = DEFAULT_DRIVER_C,
    cc: str | None = None,
    build_dir: Path | None = None,
) -> VectorsRunResult:
    """Run every vector in ``vectors`` (a path to test_vectors.yaml, or an
    already-loaded/mutated document) against the candidate at
    ``candidate_path``, and return the full comparison result.

    This is THE candidate-agnostic entrypoint: ``candidate_path`` may point
    at the real reference implementation (``reference/epb/src``) or at any
    other directory/.c file implementing the same ``epb.h`` contract --
    the mechanism is identical either way.
    """
    candidate_c, resolved_h = resolve_candidate(candidate_path, candidate_h)
    vectors_doc = _load_vectors_doc(vectors)

    def _run(work_dir: Path) -> VectorsRunResult:
        executable = build_candidate_executable(
            candidate_c, resolved_h, work_dir, driver_c=driver_c, cc=cc
        )
        results: list[VectorResult] = []
        for vector in vectors_doc["vectors"]:
            observed = run_driver(executable, vector, work_dir)
            mismatches = compare_vector(vector, observed)
            results.append(
                VectorResult(
                    vector_id=vector.get("id", "<unnamed>"),
                    requirement_id=vector.get("requirement_id"),
                    mismatches=mismatches,
                )
            )
        return VectorsRunResult(candidate_label=str(candidate_c), results=results)

    if build_dir is not None:
        return _run(Path(build_dir))

    with tempfile.TemporaryDirectory(prefix="epb_vectors_") as tmp:
        return _run(Path(tmp))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.harness.vectors",
        description=(
            "Candidate-agnostic executable test-vector oracle: compiles a "
            "candidate epb.c/epb.h pair together with epb_driver.c and "
            "checks its per-tick state+output sequence against "
            "test_vectors.yaml."
        ),
    )
    parser.add_argument(
        "candidate_path",
        nargs="?",
        default=str(DEFAULT_SRC_DIR),
        help=f"candidate directory (containing epb.c/epb.h) or explicit .c file "
        f"(default: {DEFAULT_SRC_DIR}, the real reference implementation)",
    )
    parser.add_argument(
        "vectors_path",
        nargs="?",
        default=str(DEFAULT_VECTORS_PATH),
        help=f"path to test_vectors.yaml (default: {DEFAULT_VECTORS_PATH})",
    )
    parser.add_argument(
        "--header", help="explicit path to the candidate's epb.h (default: alongside the .c file)"
    )
    parser.add_argument("--cc", help="C compiler to use (default: $CC, then clang/gcc)")
    args = parser.parse_args(argv)

    try:
        result = run_vectors(
            Path(args.candidate_path),
            Path(args.vectors_path),
            candidate_h=Path(args.header) if args.header else None,
            cc=args.cc,
        )
    except VectorsError as error:
        raise SystemExit(str(error)) from error
    print(result.format_report())
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
