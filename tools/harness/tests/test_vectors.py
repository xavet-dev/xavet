"""Tests for the executable test-vector oracle (Task 10):
reference/epb/canonical/test_vectors.yaml, reference/epb/src/epb_driver.c,
and tools/harness/vectors.py.

Covers:
* test_vectors.yaml validates against test_vectors.schema.json (structural);
* every vector references a real requirement id (requirements.yaml);
* running vectors.py against the REAL reference implementation
  (reference/epb/src/epb.h + epb.c + epb_driver.c) PASSES all vectors --
  the key positive/end-to-end check: it actually compiles and executes C
  code and compares the full observed per-tick sequence:
* a wrong-expected-sequence fixture (mutate one output value) is reported
  as a MISMATCH, not a false pass;
* a wrong-INTERMEDIATE-tick fixture (mutate a non-final tick, leaving the
  final tick correct) is still caught -- defends against an implementation
  that free-runs to the right end state via a different path;
* a stub candidate (correct epb.h/epb.c signatures, fixed/no-op body) FAILS
  the vectors -- proving vectors.py actually checks behavior, not just
  linkability.

All compiler invocations write outputs to a pytest tmp_path; the stub
candidate's epb.c/epb.h pair is also written to tmp_path, never committed
to reference/epb/src/.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from tools.harness import schema, vectors

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
VECTORS_PATH = REFERENCE_PATH / "canonical" / "test_vectors.yaml"
REQUIREMENTS_PATH = REFERENCE_PATH / "canonical" / "requirements.yaml"
SRC_DIR = REFERENCE_PATH / "src"
EPB_C = SRC_DIR / "epb.c"
EPB_H = SRC_DIR / "epb.h"
DRIVER_C = SRC_DIR / "epb_driver.c"


def _load_vectors_doc() -> dict:
    with VECTORS_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def vectors_doc() -> dict:
    return _load_vectors_doc()


@pytest.fixture(scope="module")
def requirement_ids() -> set[str]:
    with REQUIREMENTS_PATH.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return {r["id"] for r in doc["requirements"]}


def _find_c_compiler_or_skip() -> None:
    try:
        vectors._find_c_compiler()
    except vectors.VectorsError:
        pytest.skip("no host C compiler found")


# --------------------------------------------------------------------------
# Files exist
# --------------------------------------------------------------------------


def test_test_vectors_yaml_exists():
    assert VECTORS_PATH.is_file(), f"missing {VECTORS_PATH}"


def test_epb_driver_c_exists():
    assert DRIVER_C.is_file(), f"missing {DRIVER_C}"


# --------------------------------------------------------------------------
# Structural: test_vectors.yaml validates against the schema
# --------------------------------------------------------------------------


def test_vectors_yaml_validates_against_schema():
    result = schema.validate_yaml_file(VECTORS_PATH, "test_vectors", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_vectors_yaml_has_at_least_one_vector(vectors_doc):
    assert len(vectors_doc["vectors"]) >= 1


def test_every_vector_has_a_multi_tick_ticks_array(vectors_doc):
    for v in vectors_doc["vectors"]:
        assert isinstance(v["ticks"], list) and len(v["ticks"]) >= 1, v["id"]
        for tick in v["ticks"]:
            assert "tick" in tick and "state" in tick and "outputs" in tick, v["id"]


# --------------------------------------------------------------------------
# Every vector references a real requirement id
# --------------------------------------------------------------------------


def test_every_vector_references_a_real_requirement_id(vectors_doc, requirement_ids):
    for v in vectors_doc["vectors"]:
        req = v.get("requirement_id")
        assert req in requirement_ids, (
            f"vector {v.get('id')!r}: requirement_id {req!r} does not exist in requirements.yaml "
            f"(known ids: {sorted(requirement_ids)})"
        )


def test_every_requirement_has_at_least_one_vector(vectors_doc, requirement_ids):
    covered = {v.get("requirement_id") for v in vectors_doc["vectors"]}
    missing = requirement_ids - covered
    assert not missing, f"requirement id(s) with no covering vector: {sorted(missing)}"


# --------------------------------------------------------------------------
# Coverage sanity: every v1 state and every behavior.yaml transition
# category implied by the plan's checklist appears somewhere in the real
# vectors (states via `state`, transient/guard-priority/auto-apply/fault
# via the presence of a Fault input or a VehHldSt-driven auto-apply tick).
# --------------------------------------------------------------------------


def test_every_v1_state_appears_in_some_vector(vectors_doc):
    seen_states = {tick["state"] for v in vectors_doc["vectors"] for tick in v["ticks"]}
    assert {"Reld", "DurgApply", "Appld", "DurgRels"} <= seen_states, seen_states


def test_a_fault_input_appears_in_some_vector(vectors_doc):
    fault_seen = any(
        tick["inputs"]["EpbActrDiagRaw"] == "Fault"
        for v in vectors_doc["vectors"]
        for tick in v["ticks"]
    )
    assert fault_seen, (
        "expected at least one tick with EpbActrDiagRaw=Fault (fault + recovery vector)"
    )


def test_an_auto_apply_input_appears_in_some_vector(vectors_doc):
    """Resolution 3 (narrowed auto-apply): the guard requires
    EpbSwitchPos == Neutral AND VehHldSt == VehHldByEsc (exactly -- never
    VehHldByEpb) AND OperMod ignition-off-eligible (PrepIdle/Idle)."""
    auto_apply_seen = any(
        tick["inputs"]["EpbSwitchPos"] == "Neutral"
        and tick["inputs"]["VehHldSt"] == "VehHldByEsc"
        and tick["inputs"]["OperMod"] in ("PrepIdle", "Idle")
        for v in vectors_doc["vectors"]
        for tick in v["ticks"]
    )
    assert auto_apply_seen, "expected at least one tick exercising the auto-apply guard"


def test_a_simultaneous_fault_and_manual_request_guard_conflict_appears(vectors_doc):
    """Guard-priority-conflict coverage: a tick where the fault guard and
    at least one lower-priority guard's *raw preconditions* are both
    present, and the expected state confirms fault won.

    Fail-FROZEN, not fail-LOCKED: a fault arriving from Reld with a manual_apply-eligible switch
    position must hold the CURRENTLY HELD state (Reld), not force Appld -- the pre-remediation
    fail-LOCKED policy (which forced Appld on any fault) is exactly what this rework
    replaced."""
    conflict_seen = any(
        tick["inputs"]["EpbActrDiagRaw"] == "Fault"
        and tick["inputs"]["EpbSwitchPos"] == "ApplyPull"
        and tick["state"] == "Reld"
        and tick["outputs"]["EpbActrFltSt"] == "Flt"
        for v in vectors_doc["vectors"]
        for tick in v["ticks"]
    )
    assert conflict_seen, (
        "expected at least one tick where fault and a manual-request-eligible input "
        "coincide and the fault guard is confirmed to have won (holding the frozen "
        "state, not fail-locking to Appld)"
    )


# --------------------------------------------------------------------------
# vec_fault_no_queued_apply_request: a dedicated regression vector proving a request arriving
# during a fault is discarded outright, never queued for firing once the
# fault clears -- distinct from the existing vec_fault_over_manual_apply,
# which keeps EpbSwitchPos at ApplyPull through the fault-clear tick and so
# cannot distinguish "queued" from "guard genuinely re-evaluated true".
# --------------------------------------------------------------------------


def _get_vector(doc: dict, vector_id: str) -> dict:
    return next(v for v in doc["vectors"] if v["id"] == vector_id)


def test_vec_fault_no_queued_apply_request_exists_and_references_req_epb_005(vectors_doc):
    vector = _get_vector(vectors_doc, "vec_fault_no_queued_apply_request")
    assert vector["requirement_id"] == "REQ-EPB-005"


def test_vec_fault_no_queued_apply_request_validates_against_schema():
    # The whole file already validates structurally (see
    # test_vectors_yaml_validates_against_schema above); this asserts the new
    # vector specifically carries the shape test_vectors.schema.json
    # requires (id/requirement_id/ticks, each tick's tick/state/outputs).
    doc = _load_vectors_doc()
    vector = _get_vector(doc, "vec_fault_no_queued_apply_request")
    assert vector["id"] and vector["requirement_id"] and vector["ticks"]
    for tick in vector["ticks"]:
        assert "tick" in tick and "state" in tick and "outputs" in tick
    result = schema.validate_yaml_file(VECTORS_PATH, "test_vectors", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_vec_fault_no_queued_apply_request_matches_the_hand_derived_sequence(vectors_doc):
    """Pins down the exact 4-tick sequence the spec's Correction 3 requires,
    so a future edit to this vector cannot silently drift away from the
    hand-derived scenario without this test failing:
      1. Fault + ApplyPull -> frozen at Reld.
      2. Fault + Neutral (switch released while still faulted) -> still Reld.
      3. Fault clears + Neutral (no auto_apply trigger either) -> still Reld
         -- the decisive tick proving nothing was queued.
      4. Fresh ApplyPull actuation -> normal Reld -> DurgApply fires.
    """
    vector = _get_vector(vectors_doc, "vec_fault_no_queued_apply_request")
    ticks = vector["ticks"]
    assert len(ticks) == 4

    assert ticks[0]["inputs"]["EpbSwitchPos"] == "ApplyPull"
    assert ticks[0]["inputs"]["EpbActrDiagRaw"] == "Fault"
    assert ticks[0]["state"] == "Reld"
    assert ticks[0]["outputs"]["EpbActrFltSt"] == "Flt"

    assert ticks[1]["inputs"]["EpbSwitchPos"] == "Neutral"
    assert ticks[1]["inputs"]["EpbActrDiagRaw"] == "Fault"
    assert ticks[1]["state"] == "Reld"
    assert ticks[1]["outputs"]["EpbActrFltSt"] == "Flt"

    # The decisive tick: fault clears, but the switch is at Neutral (NOT
    # ApplyPull) and VehHldSt/OperMod are deliberately non-triggering for
    # auto_apply -- so no guard is true, and the machine must still hold
    # Reld. If a request HAD been queued, this is the tick it would fire on.
    assert ticks[2]["inputs"]["EpbSwitchPos"] == "Neutral"
    assert ticks[2]["inputs"]["EpbActrDiagRaw"] == "Nominal"
    assert ticks[2]["inputs"]["VehHldSt"] != "VehHldByEsc"
    assert ticks[2]["state"] == "Reld"
    assert ticks[2]["outputs"]["EpbActrFltSt"] == "NoFlt"

    # A fresh, distinct ApplyPull actuation fires manual_apply normally.
    assert ticks[3]["inputs"]["EpbSwitchPos"] == "ApplyPull"
    assert ticks[3]["inputs"]["EpbActrDiagRaw"] == "Nominal"
    assert ticks[3]["state"] == "DurgApply"


def test_vec_fault_no_queued_apply_request_passes_against_the_real_reference_implementation(
    tmp_path,
):
    _find_c_compiler_or_skip()

    result = vectors.run_vectors(SRC_DIR, VECTORS_PATH, build_dir=tmp_path)
    target_result = next(
        r for r in result.results if r.vector_id == "vec_fault_no_queued_apply_request"
    )
    assert target_result.ok, target_result.format_report()


def test_a_simulated_queued_apply_request_at_tick_3_is_reported_as_mismatch(tmp_path):
    """Discriminating-power check (this is the point of the vector): mutate
    ONLY this vector's tick-3 expected state to DurgApply -- simulating what
    would be observed if a fault-time ApplyPull request HAD been queued and
    fired the instant the fault cleared, even with the switch back at
    Neutral. Against the real (correct, non-queuing) epb.c, this seeded
    expectation must be reported as a MISMATCH, proving the vector actually
    would catch a hypothetical queuing bug -- it does not merely happen to
    pass by construction."""
    _find_c_compiler_or_skip()

    seeded = copy.deepcopy(_load_vectors_doc())
    target_vector = _get_vector(seeded, "vec_fault_no_queued_apply_request")
    tick_3 = next(t for t in target_vector["ticks"] if t["tick"] == 3)
    assert tick_3["state"] == "Reld"
    tick_3["state"] = "DurgApply"
    # A real queuing bug would also flip the interpreted outputs to
    # DurgApply's values; seed those too so the mismatch is unambiguous.
    tick_3["outputs"] = {
        "EpbActrMod": "DurgApply",
        "EpbActrFltSt": "NoFlt",
        "EpbBtnCtrlSt": "ApplyReq",
        "EpbDrvrActvnIndcn": "On",
    }

    result = vectors.run_vectors(SRC_DIR, seeded, build_dir=tmp_path)
    assert not result.ok, (
        "a seeded 'queued request fired' expectation must not pass against the real epb.c"
    )

    target_result = next(r for r in result.results if r.vector_id == target_vector["id"])
    assert not target_result.ok
    assert any(
        m.tick == 3 and m.field == "state" and m.expected == "DurgApply"
        for m in target_result.mismatches
    ), target_result.format_report()

    # Every other vector must be unaffected by this seeded mutation.
    for r in result.results:
        if r.vector_id != target_vector["id"]:
            assert r.ok, (
                f"unrelated vector {r.vector_id!r} unexpectedly failed:\n{r.format_report()}"
            )


# --------------------------------------------------------------------------
# Positive / end-to-end: vectors.py against the REAL reference implementation
# --------------------------------------------------------------------------


def test_running_vectors_against_the_real_reference_implementation_passes(tmp_path):
    _find_c_compiler_or_skip()

    result = vectors.run_vectors(SRC_DIR, VECTORS_PATH, build_dir=tmp_path)
    assert result.ok, result.format_report()
    assert len(result.results) == len(_load_vectors_doc()["vectors"])


def test_running_vectors_against_explicit_c_and_h_paths_also_works(tmp_path):
    _find_c_compiler_or_skip()

    result = vectors.run_vectors(EPB_C, VECTORS_PATH, candidate_h=EPB_H, build_dir=tmp_path)
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# Negative fixture 1: wrong-expected-sequence (mutate the FINAL tick's
# expected output) -- must be reported as a mismatch, not a false pass.
# --------------------------------------------------------------------------


def test_wrong_expected_final_tick_output_is_reported_as_mismatch(tmp_path):
    _find_c_compiler_or_skip()

    seeded = copy.deepcopy(_load_vectors_doc())
    # Pick a vector with >=2 ticks so "final tick" is unambiguous, and
    # corrupt its LAST tick's expected EpbBtnCtrlSt to a wrong-but-valid
    # enum literal.
    target_vector = next(v for v in seeded["vectors"] if len(v["ticks"]) >= 2)
    last_tick = target_vector["ticks"][-1]
    original_value = last_tick["outputs"]["EpbBtnCtrlSt"]
    wrong_value = "Ukwn" if original_value != "Ukwn" else "NoReq"
    last_tick["outputs"]["EpbBtnCtrlSt"] = wrong_value

    result = vectors.run_vectors(SRC_DIR, seeded, build_dir=tmp_path)
    assert not result.ok, "expected a mismatch for a seeded wrong final-tick output value"

    target_result = next(r for r in result.results if r.vector_id == target_vector["id"])
    assert not target_result.ok
    assert any(
        m.tick == last_tick["tick"] and m.field == "EpbBtnCtrlSt" and m.expected == wrong_value
        for m in target_result.mismatches
    ), target_result.format_report()

    # Every OTHER vector must be unaffected by this seeded mutation.
    for r in result.results:
        if r.vector_id != target_vector["id"]:
            assert r.ok, (
                f"unrelated vector {r.vector_id!r} unexpectedly failed:\n{r.format_report()}"
            )


# --------------------------------------------------------------------------
# Negative fixture 2: wrong-INTERMEDIATE-tick (mutate a tick that is NOT
# the last one, leaving the final tick's expected state/outputs correct)
# -- must still be caught, defending against an SUT that free-runs to the
# right end state via a different path.
# --------------------------------------------------------------------------


def test_wrong_intermediate_tick_is_caught_even_though_final_tick_matches(tmp_path):
    _find_c_compiler_or_skip()

    seeded = copy.deepcopy(_load_vectors_doc())
    # Needs >= 3 ticks so there is a genuine intermediate tick (not first,
    # not last) to corrupt while the final tick stays untouched.
    target_vector = next(v for v in seeded["vectors"] if len(v["ticks"]) >= 3)
    intermediate_index = len(target_vector["ticks"]) // 2
    intermediate_tick = target_vector["ticks"][intermediate_index]
    final_tick = target_vector["ticks"][-1]

    original_state = intermediate_tick["state"]
    # Corrupt the intermediate tick's expected STATE to a different valid
    # BrkActrMod1 literal that isn't the tick's real observed state.
    wrong_state = "DurgRels" if original_state != "DurgRels" else "DurgApply"
    intermediate_tick["state"] = wrong_state

    # Sanity: the final tick's expectation is untouched.
    original_final_tick = _load_vectors_doc()["vectors"][
        next(
            i
            for i, v in enumerate(_load_vectors_doc()["vectors"])
            if v["id"] == target_vector["id"]
        )
    ]["ticks"][-1]
    assert final_tick == original_final_tick

    result = vectors.run_vectors(SRC_DIR, seeded, build_dir=tmp_path)
    assert not result.ok, (
        "expected a mismatch for a seeded wrong intermediate-tick state, even though "
        "the final tick's expectation is untouched"
    )

    target_result = next(r for r in result.results if r.vector_id == target_vector["id"])
    assert not target_result.ok
    assert any(
        m.tick == intermediate_tick["tick"] and m.field == "state" and m.expected == wrong_state
        for m in target_result.mismatches
    ), target_result.format_report()


# --------------------------------------------------------------------------
# Negative fixture 3: an empty/stub candidate with the CORRECT signatures
# (compiles and links against the same driver) but a no-op/fixed body --
# must FAIL the vectors, proving the runner checks behavior, not just
# linkability.
# --------------------------------------------------------------------------


_STUB_EPB_C = """
#include "epb.h"

/* Minimal stub candidate: correct Epb_Init/Epb_Tick signatures (linkable
 * against the same, unmodified epb_driver.c contract adapter as the real
 * reference implementation), but a no-op body that always reports the
 * same fixed state/outputs regardless of input -- this must FAIL every
 * vector that expects any transition at all. */

void Epb_Init(Epb_State *state)
{
    state->current_state = Reld;
    state->ticks_in_state = 0;
}

void Epb_Tick(Epb_State *state, const Epb_TickInputs *inputs, Epb_TickOutputs *outputs)
{
    (void)inputs; /* stub deliberately ignores every input */

    outputs->EpbActrMod = Reld;
    outputs->EpbActrFltSt = NoFlt;
    outputs->EpbBtnCtrlSt = NoReq;
    outputs->EpbDrvrActvnIndcn = Off;
    /* state is left unchanged (always Reld) -- no transition ever fires. */
}
"""


def test_stub_candidate_with_correct_signatures_fails_the_vectors(tmp_path):
    _find_c_compiler_or_skip()

    # Self-contained candidate pair in a temp location (never committed to
    # reference/epb/src/): the real epb.h (defines the correct contract
    # types/signatures) paired with a stub epb.c.
    stub_dir = tmp_path / "stub_candidate"
    stub_dir.mkdir()
    (stub_dir / "epb.h").write_text(EPB_H.read_text(encoding="utf-8"), encoding="utf-8")
    (stub_dir / "epb.c").write_text(_STUB_EPB_C, encoding="utf-8")

    build_dir = tmp_path / "build"
    build_dir.mkdir()

    # First confirm it actually compiles/links (linkability is not in
    # question -- behavior is).
    executable = vectors.build_candidate_executable(
        stub_dir / "epb.c", stub_dir / "epb.h", build_dir
    )
    assert executable.is_file()

    result = vectors.run_vectors(stub_dir, VECTORS_PATH, build_dir=build_dir)
    assert not result.ok, "a fixed/no-op stub candidate must not pass the real vectors"

    # At least the vectors that require ANY transition out of Reld must
    # fail (a stub that never transitions cannot satisfy them).
    failing_ids = {r.vector_id for r in result.results if not r.ok}
    assert "vec_manual_apply_request" in failing_ids
    assert "vec_auto_apply" in failing_ids


# --------------------------------------------------------------------------
# Header-resolution regression (codex review finding 1): epb_driver.c's
# `#include "epb.h"` must resolve to the CANDIDATE's own header, never
# silently fall back to the reference's -- even though epb_driver.c lives
# permanently at reference/epb/src/epb_driver.c, right next to the
# REFERENCE's own epb.h. A plain-quoted include is resolved by first
# searching the INCLUDING FILE's OWN DIRECTORY, ahead of any -I path -- so
# if the driver were compiled in-place with only `-I <candidate dir>`
# tacked on, its include would resolve to the reference header regardless
# of the candidate, defeating candidate-agnosticism for any candidate
# whose header differs from the reference's. Proven with a candidate whose
# epb.h reorders the BrkActrMod1 enum's literals (still contract-valid --
# same literal set, different declaration order, hence different
# underlying int encoding) paired with an epb.c that is otherwise BYTE
# IDENTICAL to the real reference implementation: if the driver is
# compiled against the WRONG (reference) header, the enum-value/name
# mapping used by the driver's printing code disagrees with the actual
# values epb.c produces (which were compiled against the reordered
# header), producing systematic state-name swaps (observed pre-fix:
# DurgApply/DurgRels swapped in every mismatch) -- 0/N vectors pass even
# though the candidate is behaviorally correct. If the driver is compiled
# against the CANDIDATE's own (reordered) header, as it must be, the
# candidate is indistinguishable from the reference and every vector
# passes.
# --------------------------------------------------------------------------


def _reordered_enum_candidate_dir(tmp_path: Path) -> Path:
    """A candidate epb.h/epb.c pair, in its own directory, where epb.c is
    byte-identical to the real reference implementation but epb.h reorders
    the BrkActrMod1 enum's literals (Reld, DurgApply, DurgRels, Appld,
    BrkgCtrlDyn instead of the reference's Reld, DurgRels, DurgApply,
    Appld, BrkgCtrlDyn) -- a still contract-valid header (same literal
    set) that differs from the reference only in declaration order, hence
    only in each literal's underlying int value."""
    original_h_text = EPB_H.read_text(encoding="utf-8")
    original_enum_block = (
        "typedef enum {\n"
        "    Reld,\n"
        "    DurgRels,\n"
        "    DurgApply,\n"
        "    Appld,\n"
        "    BrkgCtrlDyn\n"
        "} BrkActrMod1;"
    )
    reordered_enum_block = (
        "typedef enum {\n"
        "    Reld,\n"
        "    DurgApply,\n"
        "    DurgRels,\n"
        "    Appld,\n"
        "    BrkgCtrlDyn\n"
        "} BrkActrMod1;"
    )
    assert original_enum_block in original_h_text, (
        "reference epb.h's BrkActrMod1 enum block text has changed -- "
        "update this regression test's expected literal block to match"
    )
    reordered_h_text = original_h_text.replace(original_enum_block, reordered_enum_block, 1)

    candidate_dir = tmp_path / "reordered_enum_candidate"
    candidate_dir.mkdir()
    (candidate_dir / "epb.h").write_text(reordered_h_text, encoding="utf-8")
    (candidate_dir / "epb.c").write_text(EPB_C.read_text(encoding="utf-8"), encoding="utf-8")
    return candidate_dir


def test_driver_resolves_the_candidates_own_header_not_the_references(tmp_path):
    """The decisive regression test for codex review finding 1: a
    behaviorally-correct candidate whose ONLY difference from the
    reference is a reordered (but still contract-valid) BrkActrMod1 enum
    must pass every vector -- proving epb_driver.c was compiled against
    THIS candidate's header, not silently against the reference's own
    epb.h that happens to live in the driver's fixed source directory."""
    _find_c_compiler_or_skip()

    candidate_dir = _reordered_enum_candidate_dir(tmp_path)
    build_dir = tmp_path / "build"
    build_dir.mkdir()

    result = vectors.run_vectors(candidate_dir, VECTORS_PATH, build_dir=build_dir)
    assert result.ok, (
        "a candidate that is behaviorally identical to the reference (only its "
        "epb.h's enum declaration order differs) must pass every vector -- a "
        "failure here means epb_driver.c was compiled against the WRONG "
        "(reference, not candidate) epb.h:\n" + result.format_report()
    )


# --------------------------------------------------------------------------
# Staged-filename collision regression: resolve_candidate() explicitly
# supports an arbitrarily-named explicit candidate .c path (see
# test_resolve_candidate_accepts_an_explicit_c_file below), so a candidate
# .c file may legally happen to share its basename with DEFAULT_DRIVER_C
# ("epb_driver.c"). build_candidate_executable() used to stage the
# candidate and driver sources under their ORIGINAL basenames -- so in
# this case both staged as the identical path, with the driver copy
# (written second) silently clobbering the candidate copy, and that same
# staged file then passed to the compiler twice (as both "driver" and
# "candidate" arguments), producing a spurious link failure (duplicate
# `main`) for a perfectly valid candidate. Staged filenames are now fixed
# ("candidate.c" / "driver.c" / "epb.h"), independent of the original
# basenames, so no such collision is possible.
# --------------------------------------------------------------------------


def _candidate_named_like_the_driver_dir(tmp_path: Path, candidate_c_text: str) -> Path:
    """A candidate directory whose .c file is deliberately named
    ``epb_driver.c`` -- colliding with ``DEFAULT_DRIVER_C.name`` -- paired
    with an unmodified copy of the real reference epb.h."""
    candidate_dir = tmp_path / "candidate_named_like_driver"
    candidate_dir.mkdir()
    (candidate_dir / "epb.h").write_text(EPB_H.read_text(encoding="utf-8"), encoding="utf-8")
    (candidate_dir / "epb_driver.c").write_text(candidate_c_text, encoding="utf-8")
    return candidate_dir


def test_candidate_c_file_named_like_the_driver_still_builds_and_passes(tmp_path):
    """The decisive regression test for the staged-filename-collision
    finding: a behaviorally-correct candidate whose .c file is explicitly
    passed by path and happens to be named identically to the driver's
    default basename (``epb_driver.c``) must still build and pass every
    vector -- not fail with a spurious duplicate-`main` link error."""
    _find_c_compiler_or_skip()

    candidate_dir = _candidate_named_like_the_driver_dir(
        tmp_path, EPB_C.read_text(encoding="utf-8")
    )
    candidate_c_path = candidate_dir / "epb_driver.c"
    assert candidate_c_path.name == DRIVER_C.name

    build_dir = tmp_path / "build"
    build_dir.mkdir()

    # Explicit .c path (not a directory) is exactly the reachable case
    # resolve_candidate() supports for an arbitrarily-named candidate.
    c_file, h_file = vectors.resolve_candidate(candidate_c_path)
    assert c_file == candidate_c_path
    assert h_file == candidate_dir / "epb.h"

    result = vectors.run_vectors(candidate_c_path, VECTORS_PATH, build_dir=build_dir)
    assert result.ok, (
        "a behaviorally-correct candidate .c file named identically to the "
        "driver's basename must still pass every vector -- a failure here "
        "means the staged candidate and driver sources collided on disk:\n" + result.format_report()
    )


def test_candidate_c_file_named_like_the_driver_still_exercises_its_own_code(tmp_path):
    """Companion to the above: a STUB candidate (fixed/no-op body) named
    like the driver must still FAIL the vectors -- proving the candidate's
    actual staged content is what gets compiled and linked, not silently
    dropped/overwritten by the staged driver copy (which, pre-fix, would
    otherwise either clobber the candidate outright or, if it happened to
    link, exercise the DRIVER's own code path instead of the candidate's)."""
    _find_c_compiler_or_skip()

    candidate_dir = _candidate_named_like_the_driver_dir(tmp_path, _STUB_EPB_C)
    candidate_c_path = candidate_dir / "epb_driver.c"

    build_dir = tmp_path / "build"
    build_dir.mkdir()

    executable = vectors.build_candidate_executable(
        candidate_c_path, candidate_dir / "epb.h", build_dir
    )
    assert executable.is_file()

    result = vectors.run_vectors(candidate_c_path, VECTORS_PATH, build_dir=build_dir)
    assert not result.ok, "a fixed/no-op stub candidate must not pass the real vectors"

    failing_ids = {r.vector_id for r in result.results if not r.ok}
    assert "vec_manual_apply_request" in failing_ids
    assert "vec_auto_apply" in failing_ids


# --------------------------------------------------------------------------
# Unit-level coverage of vectors.py's own helper functions
# --------------------------------------------------------------------------


def test_resolve_candidate_accepts_a_directory():
    c_file, h_file = vectors.resolve_candidate(SRC_DIR)
    assert c_file == EPB_C
    assert h_file == EPB_H


def test_resolve_candidate_accepts_an_explicit_c_file():
    c_file, h_file = vectors.resolve_candidate(EPB_C)
    assert c_file == EPB_C
    assert h_file == EPB_H


def test_resolve_candidate_raises_for_missing_c_file(tmp_path):
    with pytest.raises(vectors.VectorsError):
        vectors.resolve_candidate(tmp_path)


_ALL_OUTPUT_FIELDS_RELD = {
    "EpbActrMod": "Reld",
    "EpbActrFltSt": "NoFlt",
    "EpbBtnCtrlSt": "NoReq",
    "EpbDrvrActvnIndcn": "Off",
}


def test_compare_vector_reports_no_mismatches_for_identical_sequences():
    vector = {
        "id": "v",
        "ticks": [
            {"tick": 1, "state": "Reld", "outputs": dict(_ALL_OUTPUT_FIELDS_RELD)},
        ],
    }
    observed = [{"tick": 1, "state": "Reld", "outputs": dict(_ALL_OUTPUT_FIELDS_RELD)}]
    assert vectors.compare_vector(vector, observed) == []


# --------------------------------------------------------------------------
# compare_vector output-completeness regression (codex review finding 2):
# test_vectors.schema.json's `outputs` did not require all four
# Epb_TickOutputs fields, and compare_vector() only iterated over whatever
# keys the EXPECTED side happened to declare -- so a weakened/corrupted
# vector that omitted a field could pass with an arbitrary candidate value
# for it. compare_vector() must now check the full fixed field set
# regardless of what the expected dict declares, and a field missing on
# either side must itself be reported as a mismatch.
# --------------------------------------------------------------------------


def test_compare_vector_flags_an_output_field_missing_from_expected():
    vector = {
        "id": "v",
        "ticks": [
            # `expected outputs` omits EpbBtnCtrlSt/EpbDrvrActvnIndcn entirely
            # (a weakened vector) -- the observed side has an arbitrary,
            # wrong value for EpbBtnCtrlSt that a naive "only check keys the
            # expected side declares" comparison would never catch.
            {
                "tick": 1,
                "state": "Reld",
                "outputs": {"EpbActrMod": "Reld", "EpbActrFltSt": "NoFlt"},
            },
        ],
    }
    observed = [
        {
            "tick": 1,
            "state": "Reld",
            "outputs": {
                "EpbActrMod": "Reld",
                "EpbActrFltSt": "NoFlt",
                "EpbBtnCtrlSt": "Actvd",  # arbitrary/wrong -- must be caught
                "EpbDrvrActvnIndcn": "On",
            },
        }
    ]
    mismatches = vectors.compare_vector(vector, observed)
    assert any(m.field == "EpbBtnCtrlSt" for m in mismatches), mismatches
    assert any(m.field == "EpbDrvrActvnIndcn" for m in mismatches), mismatches


def test_compare_vector_flags_an_output_field_missing_from_observed():
    vector = {
        "id": "v",
        "ticks": [{"tick": 1, "state": "Reld", "outputs": dict(_ALL_OUTPUT_FIELDS_RELD)}],
    }
    observed = [
        {
            "tick": 1,
            "state": "Reld",
            # Simulates a driver that failed to print one field.
            "outputs": {"EpbActrMod": "Reld", "EpbActrFltSt": "NoFlt", "EpbBtnCtrlSt": "NoReq"},
        }
    ]
    mismatches = vectors.compare_vector(vector, observed)
    assert any(m.field == "EpbDrvrActvnIndcn" for m in mismatches), mismatches


# --------------------------------------------------------------------------
# Vector-id filename safety regression (codex review finding 3):
# test_vectors.schema.json's `id` only requires a non-empty string -- it
# permits `/` or an absolute-path-like value -- and run_driver() used
# `vector["id"]` directly in an output filename joined onto `work_dir`.
# `pathlib.Path.__truediv__` treats a joined component that looks absolute
# as REPLACING the left operand entirely, so an id like "/etc/passwd"
# could redirect a write outside work_dir. run_driver() must now reject
# such an id with VectorsError instead of silently writing there.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    ["/etc/passwd", "../../escape", "a/b", "a\\b", "..", "."],
)
def test_run_driver_rejects_unsafe_vector_ids(tmp_path, bad_id):
    vector = {
        "id": bad_id,
        "ticks": [
            {
                "tick": 1,
                "inputs": {
                    "EpbSwitchPos": "Neutral",
                    "EpbActrDiagRaw": "Nominal",
                    "EpbActvn": "On",
                    "VehHldSt": "NoVehHld",
                    "OperMod": "Idle",
                },
                "state": "Reld",
                "outputs": dict(_ALL_OUTPUT_FIELDS_RELD),
            }
        ],
    }
    with pytest.raises(vectors.VectorsError):
        # executable path is irrelevant -- the id check must fail before
        # any subprocess is invoked.
        vectors.run_driver(Path("/nonexistent/executable"), vector, tmp_path)

    # No file must have escaped tmp_path (e.g. nothing written directly to
    # tmp_path's parent or to an absolute location derived from the id).
    assert list(tmp_path.iterdir()) == []


def test_compare_vector_reports_sequence_length_mismatch():
    vector = {
        "id": "v",
        "ticks": [
            {"tick": 1, "state": "Reld", "outputs": {}},
            {"tick": 2, "state": "Reld", "outputs": {}},
        ],
    }
    observed = [{"tick": 1, "state": "Reld", "outputs": {}}]
    mismatches = vectors.compare_vector(vector, observed)
    assert any(m.field == "sequence_length" for m in mismatches)
