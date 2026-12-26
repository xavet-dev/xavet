"""Tests for reference/epb/src/epb.h + epb.c (Task 9: C reference
implementation).

Covers:
* the host compiler compiles epb.c cleanly with warnings-as-errors
  (-Wall -Wextra -Werror -Wswitch-enum) -- no implicit int, no unused
  variables, no missing-enum-case warnings;
* a minimal C test driver (generated in a temp dir; nothing checked in --
  Task 10 owns the real contract-adapter driver, epb_driver.c) that
  #includes epb.h, calls Epb_Init, then Epb_Tick at least once, links
  successfully against epb.c, and runs to completion with exit code 0;
* the compiled object exports EXACTLY the two symbols named in
  contracts.yaml (Epb_Init, Epb_Tick) -- verified with `nm -g` on the
  object file, filtered to defined ("T") symbols and with the platform's
  leading-underscore C-symbol-mangling convention (Mach-O) stripped so the
  comparison is name-only. Local/static helper symbols (e.g. the internal
  OperMod classifier) must NOT appear as globals -- `nm -g` only lists
  external symbols, so a `static` helper is already excluded by
  construction; this module additionally asserts the known internal helper
  name is absent from the global set, as a belt-and-suspenders check.

All compiler invocations write their outputs (.o files, executables) to a
pytest tmp_path, never into reference/epb/src/ or tools/harness/tests/, so
no build artifacts are ever created inside the tracked tree.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
SRC_DIR = REFERENCE_PATH / "src"
EPB_C = SRC_DIR / "epb.c"
EPB_H = SRC_DIR / "epb.h"

# Warnings-as-errors flags. -Wswitch-enum additionally catches a `switch`
# over an enum that omits a literal even when a `default:` case is present
# (epb.c deliberately has no `default:` in its enum switches, but this flag
# is kept for defense in depth against a future refactor that adds one).
WARNING_FLAGS = ["-Wall", "-Wextra", "-Werror", "-Wswitch-enum"]

# The exact symbol set contracts.yaml names for v1 (Epb_Init, Epb_Tick).
CONTRACT_SYMBOLS = {"Epb_Init", "Epb_Tick"}

# Internal helper defined `static` in epb.c; must never be a global symbol.
_INTERNAL_HELPER_NAME = "oper_mod_is_ignition_off_eligible"


def _find_c_compiler() -> str:
    """Locate a usable host C compiler. Prefers $CC, then the compilers
    confirmed available in this environment, falling back to whatever `cc`/
    `clang`/`gcc` is first on PATH."""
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
    pytest.skip("no host C compiler found (checked $CC, /usr/bin/clang, /usr/bin/gcc, PATH)")


def _find_nm() -> str:
    nm = shutil.which("nm")
    if not nm:
        pytest.skip("`nm` not found on PATH -- cannot inspect exported symbols")
    return nm


def test_epb_h_and_epb_c_exist():
    assert EPB_H.is_file(), f"missing {EPB_H}"
    assert EPB_C.is_file(), f"missing {EPB_C}"


def test_compile_epb_c_with_warnings_as_errors(tmp_path):
    cc = _find_c_compiler()
    obj_path = tmp_path / "epb.o"

    result = subprocess.run(
        [cc, "-std=c11", *WARNING_FLAGS, "-I", str(SRC_DIR), "-c", str(EPB_C), "-o", str(obj_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, (
        f"epb.c failed to compile cleanly with {' '.join(WARNING_FLAGS)}:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "warning" not in result.stderr.lower(), f"unexpected warning:\n{result.stderr}"
    assert obj_path.is_file(), "compiler exited 0 but did not produce the object file"


def test_link_and_run_minimal_driver(tmp_path):
    """A minimal, self-contained driver (generated here, not checked in --
    Task 10 owns the real candidate-agnostic epb_driver.c): #includes
    epb.h, calls Epb_Init, calls Epb_Tick once with a plausible input, and
    exits 0 if the observed output is within its declared enum domain."""
    cc = _find_c_compiler()

    driver_src = tmp_path / "epb_min_driver.c"
    driver_src.write_text(
        """
#include "epb.h"

int main(void) {
    Epb_State state;
    Epb_Init(&state);
    if (state.current_state != Reld || state.ticks_in_state != 0) {
        return 1;
    }

    Epb_TickInputs inputs;
    inputs.EpbSwitchPos = Neutral;
    inputs.EpbActrDiagRaw = Nominal;
    inputs.EpbActvn = On;
    inputs.VehHldSt = NoVehHld;
    inputs.OperMod = Idle;

    Epb_TickOutputs outputs;
    Epb_Tick(&state, &inputs, &outputs);

    /* No guard is true for this input (switch at rest, no ESC hold, no
     * fault) -- the machine should hold Reld and emit Reld's outputs. */
    if (state.current_state != Reld) {
        return 2;
    }
    if (outputs.EpbActrMod != Reld || outputs.EpbActrFltSt != NoFlt ||
        outputs.EpbBtnCtrlSt != NoReq || outputs.EpbDrvrActvnIndcn != Off) {
        return 3;
    }

    return 0;
}
""",
        encoding="utf-8",
    )

    driver_bin = tmp_path / "epb_min_driver"
    link_result = subprocess.run(
        [
            cc,
            "-std=c11",
            *WARNING_FLAGS,
            "-I",
            str(SRC_DIR),
            str(driver_src),
            str(EPB_C),
            "-o",
            str(driver_bin),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert link_result.returncode == 0, (
        f"driver failed to compile/link cleanly:\n"
        f"stdout:\n{link_result.stdout}\nstderr:\n{link_result.stderr}"
    )
    assert driver_bin.is_file(), "link step exited 0 but produced no executable"

    run_result = subprocess.run([str(driver_bin)], capture_output=True, text=True, check=False)
    assert run_result.returncode == 0, (
        f"driver executable did not run to completion cleanly "
        f"(exit={run_result.returncode}); stdout:\n{run_result.stdout}\nstderr:\n{run_result.stderr}"
    )


def test_compiled_object_exports_exactly_the_contract_symbols(tmp_path):
    cc = _find_c_compiler()
    nm = _find_nm()

    obj_path = tmp_path / "epb_for_nm.o"
    compile_result = subprocess.run(
        [cc, "-std=c11", *WARNING_FLAGS, "-I", str(SRC_DIR), "-c", str(EPB_C), "-o", str(obj_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert compile_result.returncode == 0, compile_result.stderr

    nm_result = subprocess.run(
        [nm, "-g", str(obj_path)], capture_output=True, text=True, check=False
    )
    assert nm_result.returncode == 0, f"nm failed:\n{nm_result.stderr}"

    exported = set()
    for line in nm_result.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        # Defined global symbol lines: "<addr> <type> <name>".
        # Undefined symbol lines (no address): "<type> <name>".
        if len(parts) == 3:
            _addr, sym_type, name = parts
        elif len(parts) == 2:
            sym_type, name = parts
        else:
            continue

        if sym_type != "T":
            # Only defined (not undefined "U"), external/global, text-section
            # symbols are runtime-exported functions; epb.c calls no
            # external functions, so no "U" entries are expected here, but
            # this filter documents the intent regardless of platform nm
            # output variations.
            continue

        # Strip exactly one leading underscore: the Mach-O (macOS)
        # C-symbol-mangling convention prepends "_" to every C-linkage
        # global. ELF (Linux) nm output has no such prefix, so this is a
        # no-op there.
        if name.startswith("_"):
            name = name[1:]
        exported.add(name)

    assert exported == CONTRACT_SYMBOLS, (
        f"expected exactly the contracts.yaml symbols {CONTRACT_SYMBOLS}, "
        f"got {exported} (nm -g output:\n{nm_result.stdout})"
    )
    assert _INTERNAL_HELPER_NAME not in exported, (
        f"internal static helper {_INTERNAL_HELPER_NAME!r} must not be a global symbol"
    )


def test_epb_h_declares_epb_init_and_epb_tick_prototypes():
    header_text = EPB_H.read_text(encoding="utf-8")
    assert "void Epb_Init(Epb_State *state);" in header_text
    assert (
        "void Epb_Tick(Epb_State *state, const Epb_TickInputs *inputs, Epb_TickOutputs *outputs);"
        in header_text
    )
