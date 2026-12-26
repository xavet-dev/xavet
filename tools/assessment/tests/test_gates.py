"""Tests for `tools/assessment/catalog/gates.yaml`, its rendered Markdown view, and
`tools/assessment/gates.py`'s two-stage evaluator (Task 11).

Per the plan's Technical Details / Decisions #4-#6: `gates.yaml` stores each gate's *complete*
structured effect (including G3's `decision_state_cap: Bounded pilot` and G4's
`dependent_tests: {status: Blocked}`); `evaluate_g0_declared` is a declared-path precheck over the
two complete fixtures (passes) and `g0-chat-only.yaml` (fails, since its one mandatory operation's
only path is `optional-ai-assisted`); `evaluate_gate` requires an explicit `reason` and looks up
only the *effect* from the catalog for G1-G5; `to_observation` requires non-empty `evidence_refs`
and produces schema-valid records.

M3A-2b adds the third constructor, `evaluate_g0_executed`: the operator-executed G0 observation
(`determination_basis: "executed"`), which had no entry point -- `evaluate_gate` refuses G0 by
design (Decision #5) and `evaluate_g0_declared` produces the `declared` basis. Its validation and
catalog lookup are shared with `evaluate_gate` by extraction, and the tests below assert both that
the shared rules hold for G0 and that `evaluate_gate`'s own behavior is unchanged by the sharing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tools.assessment import gates, schema
from tools.assessment.catalog import render

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "sut-profiles"
GATES_PATH = render.GATES_PATH
GATES_DOC_PATH = render.GATES_DOC_PATH
METHODOLOGY_PATH = render.DOCS_DIR / "assessment-methodology.md"
GATE_OBSERVATION_SCHEMA_NAME = "gate-observation"


def _load_profile(name: str) -> dict:
    with (FIXTURES_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _validate_observation(observation: dict):
    return schema.validate_data(
        observation, GATE_OBSERVATION_SCHEMA_NAME, source_label="<test gate observation>"
    )


@pytest.fixture(scope="module")
def gates_catalog() -> dict:
    return render.load_gates()


# --------------------------------------------------------------------------
# gates.yaml: catalog header, complete effects (from YAML, not Python)
# --------------------------------------------------------------------------


def test_gates_file_exists():
    assert GATES_PATH.is_file()


def test_gates_parses_as_yaml(gates_catalog: dict):
    assert isinstance(gates_catalog, dict)


def test_gates_has_catalog_header(gates_catalog: dict):
    assert "catalog" in gates_catalog
    catalog = gates_catalog["catalog"]
    assert catalog["id"] == "gates"
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


def test_all_six_gates_present(gates_catalog: dict):
    ids = {entry["id"] for entry in gates_catalog["gates"]}
    assert ids == {"G0", "G1", "G2", "G3", "G4", "G5"}


def _gate(gates_catalog: dict, gate_id: str) -> dict:
    return next(entry for entry in gates_catalog["gates"] if entry["id"] == gate_id)


def test_g3_on_trigger_caps_bounded_pilot(gates_catalog: dict):
    g3 = _gate(gates_catalog, "G3")
    assert g3["on_trigger"]["primary_claim_effect"] == "reject"
    assert g3["on_trigger"]["decision_state_cap"] == "Bounded pilot"


def test_g4_on_trigger_has_dependent_tests_blocked(gates_catalog: dict):
    g4 = _gate(gates_catalog, "G4")
    assert g4["on_trigger"]["primary_claim_effect"] == "none"
    assert g4["on_trigger"]["decision_state_cap"] == "Exploratory only"
    assert g4["on_trigger"]["dependent_tests"]["status"] == "Blocked"


@pytest.mark.parametrize("gate_id", ["G0", "G1", "G2", "G5"])
def test_reject_only_gates_have_no_cap_and_no_dependent_tests(gates_catalog: dict, gate_id: str):
    on_trigger = _gate(gates_catalog, gate_id)["on_trigger"]
    assert on_trigger["primary_claim_effect"] == "reject"
    assert "decision_state_cap" not in on_trigger
    assert "dependent_tests" not in on_trigger


def test_every_gate_on_pass_is_none(gates_catalog: dict):
    for entry in gates_catalog["gates"]:
        assert entry["on_pass"]["primary_claim_effect"] == "none"


def test_g0_note_labels_declared_path_precheck(gates_catalog: dict):
    g0 = _gate(gates_catalog, "G0")
    note = g0.get("note", "")
    assert "declared-path precheck" in note
    assert "operator-executed" in note
    assert "M3A" in note


def test_the_methodologys_gate_table_has_the_catalogs_criteria_and_triggers(gates_catalog: dict):
    """The table of the section "Mandatory gates" is authoritative, and `gates.yaml` carries its
    wording."""
    text = METHODOLOGY_PATH.read_text(encoding="utf-8")
    section = text.split("\n## Mandatory gates\n")[1].split("\n## ")[0]
    rows = re.findall(r"^\| (G\d) \| (.+?) \| (.+?) \| .+ \|$", section, re.MULTILINE)

    expected = []
    for entry in gates_catalog["gates"]:
        trigger = entry["trigger_description"].strip().rstrip(".")
        expected.append(
            (entry["id"], ", ".join(entry["criteria_links"]), trigger[0].lower() + trigger[1:])
        )
    assert rows == expected


def test_gate_by_id_lookup():
    assert gates.__name__  # sanity: module imports
    from tools.assessment import catalog_loader

    g0 = catalog_loader.gate_by_id("G0")
    assert g0["id"] == "G0"
    with pytest.raises(KeyError):
        catalog_loader.gate_by_id("G9")


# --------------------------------------------------------------------------
# drift test: docs/assessment-gates-v0.1.md byte-equals a fresh render
# --------------------------------------------------------------------------


def test_render_gates_markdown_matches_committed_doc(gates_catalog: dict):
    rendered = render.render_gates_markdown(gates_catalog)
    committed = Path(GATES_DOC_PATH).read_text(encoding="utf-8")
    assert rendered == committed


def test_rendered_gates_markdown_embeds_catalog_version(gates_catalog: dict):
    rendered = render.render_gates_markdown(gates_catalog)
    assert gates_catalog["catalog"]["version"] in rendered


def test_rendered_gates_markdown_labels_g0_declared_path_precheck(gates_catalog: dict):
    rendered = render.render_gates_markdown(gates_catalog)
    assert "declared-path precheck" in rendered
    assert "operator-executed" in rendered
    assert "M3A" in rendered


def test_render_gates_markdown_is_deterministic(gates_catalog: dict):
    assert render.render_gates_markdown(gates_catalog) == render.render_gates_markdown(
        gates_catalog
    )


# --------------------------------------------------------------------------
# evaluate_g0_declared: declared-path precheck over the fixtures
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["architecture-only", "requirements-through-code"])
def test_evaluate_g0_declared_passes_complete_fixtures(name: str):
    profile = _load_profile(name)
    decision = gates.evaluate_g0_declared(profile)
    assert decision.gate_id == "G0"
    assert decision.triggered is False
    assert decision.determination_basis == "declared"
    assert decision.primary_claim_effect == "none"
    assert decision.affected_scope  # non-empty: proves what was checked
    assert decision.reason


def test_evaluate_g0_declared_rejects_g0_chat_only():
    profile = _load_profile("g0-chat-only")
    decision = gates.evaluate_g0_declared(profile)
    assert decision.triggered is True
    assert decision.determination_basis == "declared"
    assert decision.primary_claim_effect == "reject"
    assert decision.decision_state_cap is None
    assert decision.dependent_tests is None
    assert decision.reason
    assert decision.affected_scope == [
        {"use_case_id": "uc-chat-only", "layer": "behavior", "operation": "generate"}
    ]


def test_evaluate_g0_declared_skips_inapplicable_operations():
    profile = {
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": False,
                        "mandatory": True,
                        "use_case_refs": ["uc-1"],
                        "paths": [],
                    }
                ],
            }
        ]
    }
    decision = gates.evaluate_g0_declared(profile)
    assert decision.triggered is False
    assert decision.affected_scope == []


def test_evaluate_g0_declared_skips_non_mandatory_operations():
    profile = {
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": True,
                        "mandatory": False,
                        "use_case_refs": ["uc-1"],
                        "paths": [
                            {"path_id": "p1", "path_class": "optional-ai-assisted"},
                        ],
                    }
                ],
            }
        ]
    }
    decision = gates.evaluate_g0_declared(profile)
    assert decision.triggered is False
    assert decision.affected_scope == []


# --------------------------------------------------------------------------
# evaluate_gate: explicit reason required; effects looked up, not supplied
# --------------------------------------------------------------------------


def test_evaluate_gate_requires_reason():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="",
        )


def test_evaluate_gate_requires_affected_scope():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[],
            reason="chat-only authoritative source",
        )


def test_evaluate_gate_rejects_g0():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G0",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="not applicable",
        )


@pytest.mark.parametrize("gate_id", ["G1", "G2", "G5"])
def test_triggered_reject_only_gates_have_no_cap(gate_id: str):
    decision = gates.evaluate_gate(
        gate_id,
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="observed violation",
    )
    assert decision.determination_basis == "executed"
    assert decision.primary_claim_effect == "reject"
    assert decision.decision_state_cap is None
    assert decision.dependent_tests is None


def test_g3_triggered_rejects_and_caps_bounded_pilot():
    decision = gates.evaluate_gate(
        "G3",
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="baseline not reproducible within tolerance",
    )
    assert decision.primary_claim_effect == "reject"
    assert decision.decision_state_cap == "Bounded pilot"
    assert decision.dependent_tests is None


def test_g4_triggered_caps_exploratory_and_blocks_dependent_tests():
    decision = gates.evaluate_gate(
        "G4",
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="evidence not exportable",
        dependent_test_refs=["tc-1", "tc-2"],
    )
    assert decision.primary_claim_effect == "none"
    assert decision.decision_state_cap == "Exploratory only"
    assert decision.dependent_tests == {"refs": ["tc-1", "tc-2"], "status": "Blocked"}


def test_g4_triggered_without_dependent_test_refs_raises():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G4",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="evidence not exportable",
        )


@pytest.mark.parametrize("gate_id", ["G1", "G2", "G3", "G4", "G5"])
def test_not_triggered_gate_effect_is_none_and_uncapped(gate_id: str):
    decision = gates.evaluate_gate(
        gate_id,
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="no concern observed for this scope",
    )
    assert decision.primary_claim_effect == "none"
    assert decision.decision_state_cap is None
    assert decision.dependent_tests is None


# --------------------------------------------------------------------------
# to_observation: attribution, evidence_refs required, schema-valid output
# --------------------------------------------------------------------------


def test_to_observation_requires_non_empty_evidence_refs():
    decision = gates.evaluate_gate(
        "G1",
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="no concern observed",
    )
    with pytest.raises(ValueError):
        gates.to_observation(
            decision,
            performed_by="participant-1",
            timestamp="2026-07-21T12:00:00Z",
            evidence_refs=[],
        )


def test_to_observation_produces_schema_valid_record_g1_not_triggered():
    decision = gates.evaluate_gate(
        "G1",
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1", "layer": "architecture", "operation": "create"}],
        reason="requirements are versioned and checked in",
    )
    observation = gates.to_observation(
        decision,
        performed_by="participant-1",
        timestamp="2026-07-21T12:00:00Z",
        evidence_refs=["evidence-1"],
    )
    result = _validate_observation(observation)
    assert result.ok, result.format_report()
    assert "decision_state_cap" not in observation
    assert "dependent_tests" not in observation


def test_to_observation_produces_schema_valid_record_g4_triggered_with_review():
    decision = gates.evaluate_gate(
        "G4",
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1", "layer": "verification", "operation": "test"}],
        reason="test report not exportable",
        dependent_test_refs=["tc-1"],
    )
    observation = gates.to_observation(
        decision,
        performed_by="participant-1",
        timestamp="2026-07-21T12:00:00Z",
        evidence_refs=["evidence-1"],
        review={"reviewed_by": "participant-2", "execution_independent": True},
    )
    result = _validate_observation(observation)
    assert result.ok, result.format_report()
    assert observation["decision_state_cap"] == "Exploratory only"
    assert observation["dependent_tests"] == {"refs": ["tc-1"], "status": "Blocked"}
    assert observation["review"]["reviewed_by"] == "participant-2"


def test_to_observation_from_evaluate_g0_declared_is_schema_valid():
    profile = _load_profile("g0-chat-only")
    decision = gates.evaluate_g0_declared(profile)
    observation = gates.to_observation(
        decision,
        performed_by="participant-1",
        timestamp="2026-07-21T12:00:00Z",
        evidence_refs=["evidence-1"],
    )
    result = _validate_observation(observation)
    assert result.ok, result.format_report()
    assert observation["determination_basis"] == "declared"
    assert observation["triggered"] is True


# --------------------------------------------------------------------------
# to_observation: affected_scope must be non-empty too (regression -- a
# GateDecision with affected_scope == [] must never reach gate-observation.
# schema.json, which requires minItems: 1 regardless of `triggered`)
# --------------------------------------------------------------------------


def test_to_observation_rejects_empty_affected_scope_from_no_qualifying_claims():
    # Mirrors test_evaluate_g0_declared_skips_inapplicable_operations: a profile with zero
    # applicable+mandatory operation claims yields a GateDecision with affected_scope == []
    # (nothing was checked). Piping that straight through to_observation must raise, not
    # silently produce a record that fails gate-observation.schema.json's minItems: 1.
    profile = {
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": False,
                        "mandatory": True,
                        "use_case_refs": ["uc-1"],
                        "paths": [],
                    }
                ],
            }
        ]
    }
    decision = gates.evaluate_g0_declared(profile)
    assert decision.affected_scope == []
    with pytest.raises(ValueError):
        gates.to_observation(
            decision,
            performed_by="participant-1",
            timestamp="2026-07-21T12:00:00Z",
            evidence_refs=["evidence-1"],
        )


def test_to_observation_rejects_empty_affected_scope_from_non_mandatory_profile():
    # Mirrors test_evaluate_g0_declared_skips_non_mandatory_operations: same shape of gap, via
    # a claim that is applicable but not mandatory.
    profile = {
        "layers": [
            {
                "layer": "architecture",
                "operations": [
                    {
                        "operation": "generate",
                        "applicable": True,
                        "mandatory": False,
                        "use_case_refs": ["uc-1"],
                        "paths": [
                            {"path_id": "p1", "path_class": "optional-ai-assisted"},
                        ],
                    }
                ],
            }
        ]
    }
    decision = gates.evaluate_g0_declared(profile)
    assert decision.affected_scope == []
    with pytest.raises(ValueError):
        gates.to_observation(
            decision,
            performed_by="participant-1",
            timestamp="2026-07-21T12:00:00Z",
            evidence_refs=["evidence-1"],
        )


def test_to_observation_rejects_empty_affected_scope_directly():
    # Construct a GateDecision with affected_scope == [] directly (bypassing both
    # evaluate_g0_declared and evaluate_gate, neither of which is the only possible producer of
    # a GateDecision) to prove to_observation's guard is unconditional, not merely incidental to
    # one caller's shape.
    decision = gates.GateDecision(
        gate_id="G1",
        triggered=False,
        determination_basis="executed",
        affected_scope=[],
        primary_claim_effect="none",
        reason="nothing checked",
    )
    with pytest.raises(ValueError):
        gates.to_observation(
            decision,
            performed_by="participant-1",
            timestamp="2026-07-21T12:00:00Z",
            evidence_refs=["evidence-1"],
        )


# --------------------------------------------------------------------------
# evaluate_gate/evaluate_g0_declared: unrecognized gate_id raises ValueError,
# never a raw KeyError (consistent with this module's other validation checks)
# --------------------------------------------------------------------------


def test_evaluate_gate_raises_value_error_for_unknown_gate_id():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G9",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="observed violation",
        )


# --------------------------------------------------------------------------
# evaluate_gate: affected_scope entries must each carry a non-empty
# use_case_id (regression -- a non-empty list with a malformed entry, e.g.
# {}, must be rejected at evaluate_gate, not sail through to a schema-invalid
# gate-observation record built later by to_observation)
# --------------------------------------------------------------------------


def test_evaluate_gate_rejects_affected_scope_entry_with_no_use_case_id():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[{}],
            reason="observed violation",
        )


def test_evaluate_gate_rejects_affected_scope_entry_with_blank_use_case_id():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[{"use_case_id": "   "}],
            reason="observed violation",
        )


def test_evaluate_gate_rejects_affected_scope_entry_with_layer_operation_but_no_use_case_id():
    # gate-observation.schema.json's scope_entry requires use_case_id specifically (unlike
    # finding.schema.json's anyOf of use_case_id/layer/operation) -- layer/operation alone is
    # not enough.
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[{"layer": "architecture", "operation": "generate"}],
            reason="observed violation",
        )


def test_evaluate_gate_accepts_affected_scope_with_valid_and_then_invalid_entry():
    # The first entry is well-formed; the second is not -- the whole call must still be rejected,
    # not just silently drop the bad entry.
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G1",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}, {}],
            reason="observed violation",
        )


# --------------------------------------------------------------------------
# evaluate_gate: G4 dependent_test_refs entries must be non-empty,
# non-whitespace-only strings (regression -- ["", "  "] passed list
# truthiness but would violate gate-observation.schema.json's dependent_tests
# .refs items minLength:1 in spirit -- reject empty/whitespace refs outright,
# consistent with how `reason` is already validated)
# --------------------------------------------------------------------------


def test_evaluate_gate_rejects_blank_dependent_test_refs():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G4",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="evidence not exportable",
            dependent_test_refs=["", "  "],
        )


def test_evaluate_gate_rejects_dependent_test_refs_with_one_blank_entry():
    with pytest.raises(ValueError):
        gates.evaluate_gate(
            "G4",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="evidence not exportable",
            dependent_test_refs=["tc-1", "   "],
        )


# --------------------------------------------------------------------------
# evaluate_g0_executed (M3A-2b): the third constructor. An executed G0 --
# an operator following the frozen no-LLM procedure and observing whether
# every applicable mandatory operation has an operator-invocable path -- had
# no entry point: `evaluate_gate` refuses G0 by design (Decision #5) and
# `evaluate_g0_declared` produces `determination_basis: "declared"` from a
# SUT profile. This function takes the same explicit caller-supplied factual
# basis `evaluate_gate` takes and looks up only the *effect* from gates.yaml.
# --------------------------------------------------------------------------


def _g0_effect(gates_catalog: dict, key: str) -> dict:
    """The G0 effect block straight from gates.yaml -- the oracle for `evaluate_g0_executed`'s
    'looked up, never supplied' rule, read from the catalog rather than restated in Python."""
    for gate in gates_catalog["gates"]:
        if gate["id"] == "G0":
            return gate[key]
    raise AssertionError("gates.yaml carries no G0")


def test_evaluate_g0_executed_triggered_looks_up_the_on_trigger_effect(gates_catalog: dict):
    decision = gates.evaluate_g0_executed(
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1", "layer": "architecture", "operation": "generate"}],
        reason="no operator-invocable path with agent services unavailable",
    )
    effect = _g0_effect(gates_catalog, "on_trigger")
    assert decision.gate_id == "G0"
    assert decision.triggered is True
    assert decision.determination_basis == "executed"
    assert decision.primary_claim_effect == effect["primary_claim_effect"]
    assert decision.decision_state_cap == effect.get("decision_state_cap")
    assert decision.dependent_tests is None
    assert decision.reason == "no operator-invocable path with agent services unavailable"


def test_evaluate_g0_executed_not_triggered_looks_up_the_on_pass_effect(gates_catalog: dict):
    decision = gates.evaluate_g0_executed(
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="every applicable mandatory operation ran with no generative model available",
    )
    effect = _g0_effect(gates_catalog, "on_pass")
    assert decision.gate_id == "G0"
    assert decision.triggered is False
    assert decision.determination_basis == "executed"
    assert decision.primary_claim_effect == effect["primary_claim_effect"]
    assert decision.decision_state_cap == effect.get("decision_state_cap")
    assert decision.dependent_tests is None


@pytest.mark.parametrize("triggered", [True, False])
def test_evaluate_g0_executed_determination_basis_is_always_executed(triggered: bool):
    decision = gates.evaluate_g0_executed(
        triggered=triggered,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="observed with generative-model services unavailable",
    )
    assert decision.determination_basis == "executed"


def test_evaluate_g0_executed_copies_affected_scope_entries():
    # The caller's dicts must not be aliased into the decision -- the same defensive copy
    # evaluate_gate makes.
    entry = {"use_case_id": "uc-1"}
    decision = gates.evaluate_g0_executed(
        triggered=False,
        affected_scope=[entry],
        reason="observed",
    )
    entry["use_case_id"] = "uc-mutated"
    assert decision.affected_scope == [{"use_case_id": "uc-1"}]


def test_evaluate_g0_executed_requires_reason():
    with pytest.raises(gates.GateEvaluationError, match=re.escape("G0: reason is required")):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="",
        )


def test_evaluate_g0_executed_requires_non_whitespace_reason():
    with pytest.raises(gates.GateEvaluationError, match=re.escape("G0: reason is required")):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="   ",
        )


def test_evaluate_g0_executed_requires_affected_scope():
    message = "G0: affected_scope must be non-empty"
    with pytest.raises(gates.GateEvaluationError, match=re.escape(message)):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[],
            reason="observed violation",
        )


def test_evaluate_g0_executed_rejects_affected_scope_entry_with_no_use_case_id():
    message = "G0: affected_scope[0] must have a non-empty use_case_id"
    with pytest.raises(gates.GateEvaluationError, match=re.escape(message)):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[{}],
            reason="observed violation",
        )


def test_evaluate_g0_executed_rejects_affected_scope_entry_with_blank_use_case_id():
    message = "G0: affected_scope[0] must have a non-empty use_case_id"
    with pytest.raises(gates.GateEvaluationError, match=re.escape(message)):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[{"use_case_id": "   "}],
            reason="observed violation",
        )


def test_evaluate_g0_executed_rejects_valid_then_invalid_affected_scope_entry():
    message = "G0: affected_scope[1] must have a non-empty use_case_id"
    with pytest.raises(gates.GateEvaluationError, match=re.escape(message)):
        gates.evaluate_g0_executed(
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}, {}],
            reason="observed violation",
        )


@pytest.mark.parametrize("refs", [["tc-1"], ["tc-1", "   "], []])
def test_evaluate_g0_executed_never_consults_dependent_test_refs(refs: list):
    # G0's on_trigger effect carries no dependent_tests, so the refs are never consulted --
    # exactly as they are not for G1/G2/G3/G5 in evaluate_gate, whose effects carry none
    # either. The shared body's dependent_tests branch is reached only for a gate whose
    # looked-up effect includes it (G4), which is the pre-existing rule, unchanged.
    decision = gates.evaluate_g0_executed(
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="observed violation",
        dependent_test_refs=refs,
    )
    assert decision.dependent_tests is None


def test_evaluate_gate_blank_dependent_test_refs_still_ignored_for_a_gate_without_the_effect():
    # Regression guard for the extraction: sharing evaluate_gate's body with
    # evaluate_g0_executed must not widen evaluate_gate's own validation. G1's effect carries no
    # dependent_tests, so blank refs were accepted before the extraction and must still be --
    # nothing frozen by M1 changes.
    decision = gates.evaluate_gate(
        "G1",
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="observed violation",
        dependent_test_refs=["", "   "],
    )
    assert decision.dependent_tests is None


@pytest.mark.parametrize("triggered", [True, False])
def test_to_observation_from_evaluate_g0_executed_is_schema_valid(triggered: bool):
    decision = gates.evaluate_g0_executed(
        triggered=triggered,
        affected_scope=[{"use_case_id": "uc-1", "layer": "architecture", "operation": "generate"}],
        reason="operator ran the frozen no-LLM procedure for every applicable mandatory operation",
    )
    observation = gates.to_observation(
        decision,
        performed_by="participant-1",
        timestamp="2026-08-24T12:00:00Z",
        evidence_refs=["evidence-1"],
    )
    result = _validate_observation(observation)
    assert result.ok, result.format_report()
    assert observation["gate_id"] == "G0"
    assert observation["determination_basis"] == "executed"
    assert observation["triggered"] is triggered


# --------------------------------------------------------------------------
# The third constructor changes neither of the other two, and the two texts
# it makes stale are updated (the module docstring's "Two constructors
# produce one", and evaluate_gate's G0 refusal message).
# --------------------------------------------------------------------------


def test_evaluate_gate_still_refuses_g0_and_names_both_g0_entry_points():
    with pytest.raises(gates.GateEvaluationError) as excinfo:
        gates.evaluate_gate(
            "G0",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-1"}],
            reason="observed violation",
        )
    message = str(excinfo.value)
    assert "evaluate_g0_declared" in message
    assert "evaluate_g0_executed" in message


def test_evaluate_g0_declared_still_produces_the_declared_basis():
    decision = gates.evaluate_g0_declared(_load_profile("g0-chat-only"))
    assert decision.determination_basis == "declared"
    assert decision.triggered is True


def test_module_docstring_names_all_three_constructors():
    doc = gates.__doc__ or ""
    assert "Three constructors produce one" in doc
    assert "evaluate_g0_executed" in doc
    assert "Two constructors produce one" not in doc
