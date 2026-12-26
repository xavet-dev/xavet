"""Tests for `tools/assessment/scope_resolver.py`.

Task 3 covers `claimed_layers`, `_has_ai_assisted_path`, and the criteria-resolution portion of
`resolve_scope(...)` -- the four `applies_to` shapes documented in `applicability-matrix.yaml`
(Decision #1-#3). Task 4 covers `_operations_in_scope`, `_gate_scope_basis`, gate resolution
(`applicable_gates`), and `per_layer_operations` -- the mandatory/applicable two-bucket gate split
(Decision #4).

Per the plan's Technical Details and the `applicability.py` precedent it cites, all tests here use
minimal *synthetic* profile/matrix dicts (not committed fixture files) to isolate resolver logic
from real-catalog content; fixture-conformance tests against the real committed catalog and real
SUT Profile fixtures are Task 5's job.
"""

from __future__ import annotations

import copy

import pytest

from tools.assessment import scope_resolver

# --------------------------------------------------------------------------
# Synthetic profile builders
# --------------------------------------------------------------------------


def _operation_claim(
    operation: str,
    *,
    applicable: bool = True,
    mandatory: bool = False,
    paths: list[dict] | None = None,
) -> dict:
    return {
        "operation": operation,
        "applicable": applicable,
        "mandatory": mandatory,
        "use_case_refs": [],
        "paths": paths if paths is not None else [],
    }


def _path(path_class: str, path_id: str = "p1") -> dict:
    return {
        "path_id": path_id,
        "path_class": path_class,
        "entrypoint": "some entrypoint",
        "tool_ref": "some tool",
    }


def _profile(layers: list[dict]) -> dict:
    return {"profile_id": "synthetic-profile", "layers": layers}


# --------------------------------------------------------------------------
# claimed_layers
# --------------------------------------------------------------------------


def test_claimed_layers_empty_when_only_operation_is_inapplicable():
    # Real schema-valid empty-scope case (Decision #8): one layer, one operation,
    # applicable: false.
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=False)],
            }
        ]
    )
    assert scope_resolver.claimed_layers(profile) == set()


def test_claimed_layers_excludes_layer_with_zero_applicable_operations():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=False)],
            },
            {
                "layer": "behavior",
                "operations": [_operation_claim("generate", applicable=True)],
            },
        ]
    )
    assert scope_resolver.claimed_layers(profile) == {"behavior"}


def test_claimed_layers_single_claimed_layer():
    profile = _profile(
        [
            {
                "layer": "requirements",
                "operations": [_operation_claim("edit", applicable=True)],
            }
        ]
    )
    assert scope_resolver.claimed_layers(profile) == {"requirements"}


def test_claimed_layers_multiple_claimed_layers():
    profile = _profile(
        [
            {
                "layer": "requirements",
                "operations": [_operation_claim("edit", applicable=True)],
            },
            {
                "layer": "implementation",
                "operations": [_operation_claim("generate", applicable=True)],
            },
        ]
    )
    assert scope_resolver.claimed_layers(profile) == {"requirements", "implementation"}


# --------------------------------------------------------------------------
# _has_ai_assisted_path
# --------------------------------------------------------------------------


def test_has_ai_assisted_path_false_when_every_path_is_mandatory_no_llm():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True, paths=[_path("mandatory-no-llm")])
                ],
            }
        ]
    )
    assert scope_resolver._has_ai_assisted_path(profile) is False


def test_has_ai_assisted_path_true_for_optional_ai_assisted():
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate", applicable=True, paths=[_path("optional-ai-assisted")]
                    )
                ],
            }
        ]
    )
    assert scope_resolver._has_ai_assisted_path(profile) is True


def test_has_ai_assisted_path_true_for_interactive_convenience():
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate",
                        applicable=True,
                        paths=[_path("interactive-convenience")],
                    )
                ],
            }
        ]
    )
    assert scope_resolver._has_ai_assisted_path(profile) is True


def test_has_ai_assisted_path_true_for_experimental_ai_dependent():
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate",
                        applicable=True,
                        paths=[_path("experimental-ai-dependent")],
                    )
                ],
            }
        ]
    )
    assert scope_resolver._has_ai_assisted_path(profile) is True


def test_has_ai_assisted_path_false_when_non_mandatory_no_llm_path_only_on_inapplicable_claim():
    # Decision #3's negative test: the schema allows an `applicable: false` claim to still carry
    # non-empty `paths`; an unfiltered scan must NOT false-trigger on that leftover path data.
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate",
                        applicable=False,
                        paths=[_path("optional-ai-assisted")],
                    )
                ],
            }
        ]
    )
    assert scope_resolver._has_ai_assisted_path(profile) is False


# --------------------------------------------------------------------------
# resolve_scope: criteria-resolution portion (Task 3)
# --------------------------------------------------------------------------

#: Minimal synthetic matrix exercising all four documented `applies_to` shapes (Decision #1-#3),
#: distinct from the real committed `applicability-matrix.yaml` -- see module docstring.
SYNTHETIC_MATRIX = {
    "catalog": {"id": "applicability-matrix", "version": "0.0.0-test"},
    "criterion_applicability": [
        {"criterion_id": "GLOBAL-1", "applies_to": "global"},
        {"criterion_id": "LAYER-ARCH", "applies_to": {"layers": ["architecture"]}},
        {
            "criterion_id": "LAYER-OP-GEN",
            "applies_to": {
                "layers": ["architecture", "behavior", "implementation"],
                "operations": ["generate", "open-load"],
            },
        },
        {"criterion_id": "AI-COND", "applies_to": {"condition": "ai-assisted-path-present"}},
    ],
    "gate_applicability": [],
}


def _resolve(profile: dict, matrix: dict = SYNTHETIC_MATRIX) -> dict:
    return scope_resolver.resolve_scope(
        profile, matrix=copy.deepcopy(matrix), gates_catalog={"gates": []}
    )


def test_resolve_scope_empty_profile_resolves_only_global_criteria():
    profile = _profile([])
    result = _resolve(profile)
    assert result["applicable_criteria"] == ["GLOBAL-1"]


def test_resolve_scope_empty_scope_profile_resolves_only_global_criteria():
    # Real schema-valid empty-scope case: a claimed layer whose sole operation is inapplicable.
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=False)],
            }
        ]
    )
    result = _resolve(profile)
    assert result["applicable_criteria"] == ["GLOBAL-1"]


def test_resolve_scope_layer_claimed_with_non_d1_4_operation_excludes_layer_op_entry():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=True)],
            }
        ]
    )
    result = _resolve(profile)
    assert "LAYER-ARCH" in result["applicable_criteria"]
    assert "LAYER-OP-GEN" not in result["applicable_criteria"]


def test_resolve_scope_layer_claimed_with_generate_includes_layer_op_entry():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("generate", applicable=True)],
            }
        ]
    )
    result = _resolve(profile)
    assert "LAYER-OP-GEN" in result["applicable_criteria"]


def test_resolve_scope_layer_claimed_with_open_load_includes_layer_op_entry():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("open-load", applicable=True)],
            }
        ]
    )
    result = _resolve(profile)
    assert "LAYER-OP-GEN" in result["applicable_criteria"]


def test_resolve_scope_generate_on_layer_outside_d1_4_set_excludes_layer_op_entry():
    # Negative test for the layer half of the layer+operation filter: `generate` is a
    # D1.4-qualifying operation, but `requirements` is NOT one of LAYER-OP-GEN's `layers`
    # (`architecture`/`behavior`/`implementation` in SYNTHETIC_MATRIX, mirroring D1.4's real
    # layer set). Without this test, dropping the layer check entirely would still pass every
    # other test in this file (they all exercise the operation filter on an in-set layer).
    profile = _profile(
        [
            {
                "layer": "requirements",
                "operations": [_operation_claim("generate", applicable=True)],
            }
        ]
    )
    result = _resolve(profile)
    assert "LAYER-OP-GEN" not in result["applicable_criteria"]


def test_resolve_scope_open_load_triggers_d1_4_against_real_committed_catalog():
    # End-to-end: a real, fixture-shaped synthetic profile claiming `open-load` (D1.4's second
    # trigger operation), resolved against the REAL committed applicability-matrix.yaml (via
    # default catalog loading, not SYNTHETIC_MATRIX). No committed SUT Profile fixture claims
    # `open-load`, so this is the only place the real catalog's D1.4 entry is exercised with
    # that operation.
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("open-load", applicable=True)],
            }
        ]
    )
    result = scope_resolver.resolve_scope(profile)
    assert "D1.4" in result["applicable_criteria"]


def test_resolve_scope_applicable_claim_with_ai_touching_path_includes_condition_entry():
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate", applicable=True, paths=[_path("optional-ai-assisted")]
                    )
                ],
            }
        ]
    )
    result = _resolve(profile)
    assert "AI-COND" in result["applicable_criteria"]


def test_resolve_scope_same_path_on_inapplicable_claim_excludes_condition_entry():
    profile = _profile(
        [
            {
                "layer": "behavior",
                "operations": [
                    _operation_claim(
                        "generate", applicable=False, paths=[_path("optional-ai-assisted")]
                    )
                ],
            }
        ]
    )
    result = _resolve(profile)
    assert "AI-COND" not in result["applicable_criteria"]


def test_criterion_applies_raises_assertion_error_for_unrecognized_applies_to_shape():
    with pytest.raises(AssertionError):
        scope_resolver._criterion_applies(
            123,  # not "global", not a dict
            profile=_profile([]),
            layers=set(),
            has_ai_assisted_path=False,
        )


def test_resolve_scope_applicable_criteria_is_sorted():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim(
                        "generate", applicable=True, paths=[_path("optional-ai-assisted")]
                    )
                ],
            }
        ]
    )
    result = _resolve(profile)
    assert result["applicable_criteria"] == sorted(result["applicable_criteria"])


def test_resolve_scope_layers_in_scope_matches_claimed_layers():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("generate", applicable=True)],
            },
            {
                "layer": "behavior",
                "operations": [_operation_claim("edit", applicable=False)],
            },
        ]
    )
    result = _resolve(profile)
    assert result["layers_in_scope"] == sorted(scope_resolver.claimed_layers(profile))
    assert result["layers_in_scope"] == ["architecture"]


def test_resolve_scope_defaults_to_loading_real_catalogs_when_matrix_omitted():
    # No `matrix`/`gates_catalog` override -- exercises the `catalog_loader.
    # load_applicability_matrix()` default-loading path against the real committed catalog.
    profile = _profile([])
    result = scope_resolver.resolve_scope(profile)
    assert isinstance(result["applicable_criteria"], list)
    assert len(result["applicable_criteria"]) > 0


# --------------------------------------------------------------------------
# Task 4: _operations_in_scope, _gate_scope_basis, gate resolution, per_layer_operations
# --------------------------------------------------------------------------

#: Synthetic gate catalog mirroring `gates.yaml`'s shape (`{id, criteria_links}` per gate), all six
#: real gate ids so `_gate_scope_basis`/gate resolution can be exercised without depending on the
#: real committed `gates.yaml` content.
SYNTHETIC_GATES_CATALOG = {
    "gates": [
        {"id": "G0", "criteria_links": ["D0.1", "D3.1"]},
        {"id": "G1", "criteria_links": ["D0.1", "D0.2"]},
        {"id": "G2", "criteria_links": ["D0.1", "D1.4", "D2.3"]},
        {"id": "G3", "criteria_links": ["D0.1", "D3.2", "D3.3"]},
        {"id": "G4", "criteria_links": ["D0.2", "D1.5", "D2.1", "D3.2"]},
        {"id": "G5", "criteria_links": ["D2.4"]},
    ]
}

#: Synthetic matrix with the real `gate_applicability` two-bucket split (Decision #4), reusing
#: `SYNTHETIC_MATRIX`'s `criterion_applicability`.
SYNTHETIC_MATRIX_WITH_GATES = {
    **SYNTHETIC_MATRIX,
    "gate_applicability": [
        {"gate_id": "G0", "scope_basis": "mandatory"},
        {"gate_id": "G1", "scope_basis": "applicable"},
        {"gate_id": "G2", "scope_basis": "applicable"},
        {"gate_id": "G3", "scope_basis": "mandatory"},
        {"gate_id": "G4", "scope_basis": "applicable"},
        {"gate_id": "G5", "scope_basis": "applicable"},
    ],
}


def _resolve_with_gates(profile: dict) -> dict:
    return scope_resolver.resolve_scope(
        profile,
        matrix=copy.deepcopy(SYNTHETIC_MATRIX_WITH_GATES),
        gates_catalog=copy.deepcopy(SYNTHETIC_GATES_CATALOG),
    )


def test_operations_in_scope_mandatory_only_true_includes_only_mandatory_applicable():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True, mandatory=True),
                    _operation_claim("create", applicable=True, mandatory=False),
                ],
            }
        ]
    )
    result = scope_resolver._operations_in_scope(profile, mandatory_only=True)
    operations = {entry["operation"] for entry in result}
    assert operations == {"edit"}


def test_operations_in_scope_mandatory_only_false_includes_all_applicable():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True, mandatory=True),
                    _operation_claim("create", applicable=True, mandatory=False),
                ],
            }
        ]
    )
    result = scope_resolver._operations_in_scope(profile, mandatory_only=False)
    operations = {entry["operation"] for entry in result}
    assert operations == {"edit", "create"}


def test_operations_in_scope_excludes_inapplicable_in_both_modes():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=False, mandatory=True),
                ],
            }
        ]
    )
    assert scope_resolver._operations_in_scope(profile, mandatory_only=True) == []
    assert scope_resolver._operations_in_scope(profile, mandatory_only=False) == []


def test_operations_in_scope_entries_carry_layer_operation_use_case_refs():
    profile = _profile(
        [
            {
                "layer": "requirements",
                "operations": [
                    {
                        "operation": "edit",
                        "applicable": True,
                        "mandatory": True,
                        "use_case_refs": ["UC-1"],
                        "paths": [],
                    }
                ],
            }
        ]
    )
    result = scope_resolver._operations_in_scope(profile, mandatory_only=True)
    assert result == [{"layer": "requirements", "operation": "edit", "use_case_refs": ["UC-1"]}]


def test_gate_scope_basis_reads_from_matrix():
    assert scope_resolver._gate_scope_basis("G0", SYNTHETIC_MATRIX_WITH_GATES) == "mandatory"
    assert scope_resolver._gate_scope_basis("G1", SYNTHETIC_MATRIX_WITH_GATES) == "applicable"


def test_gate_scope_basis_raises_keyerror_for_unknown_gate_id():
    with pytest.raises(KeyError):
        scope_resolver._gate_scope_basis("G99", SYNTHETIC_MATRIX_WITH_GATES)


def test_resolve_scope_incomplete_profile_scenario_excludes_mandatory_gates():
    # Mirrors the real `incomplete-profile.yaml` fixture: three `applicable: true, mandatory:
    # false` operations, zero mandatory ones.
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("generate", applicable=True, mandatory=False),
                    _operation_claim("edit", applicable=True, mandatory=False),
                    _operation_claim("validate", applicable=True, mandatory=False),
                ],
            }
        ]
    )
    result = _resolve_with_gates(profile)
    gate_ids = {gate["gate_id"] for gate in result["applicable_gates"]}
    assert gate_ids == {"G1", "G2", "G4", "G5"}
    for gate in result["applicable_gates"]:
        assert gate["scope_basis"] == "applicable"
        assert gate["operations_in_scope"] != []


def test_resolve_scope_all_mandatory_operations_includes_all_six_gates():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True, mandatory=True),
                ],
            }
        ]
    )
    result = _resolve_with_gates(profile)
    gates_by_id = {gate["gate_id"]: gate for gate in result["applicable_gates"]}
    assert set(gates_by_id) == {"G0", "G1", "G2", "G3", "G4", "G5"}
    assert gates_by_id["G0"]["scope_basis"] == "mandatory"
    assert gates_by_id["G3"]["scope_basis"] == "mandatory"
    for gate_id in ("G1", "G2", "G4", "G5"):
        assert gates_by_id[gate_id]["scope_basis"] == "applicable"


def test_resolve_scope_zero_applicable_operations_yields_empty_applicable_gates():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=False)],
            }
        ]
    )
    result = _resolve_with_gates(profile)
    assert result["applicable_gates"] == []


def test_resolve_scope_gate_record_carries_criteria_links_from_gates_catalog():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [_operation_claim("edit", applicable=True, mandatory=True)],
            }
        ]
    )
    result = _resolve_with_gates(profile)
    gates_by_id = {gate["gate_id"]: gate for gate in result["applicable_gates"]}
    assert gates_by_id["G0"]["criteria_links"] == ["D0.1", "D3.1"]


def test_resolve_scope_per_layer_operations_reports_applicable_operations_sorted():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True),
                    _operation_claim("create", applicable=True),
                    _operation_claim("delete", applicable=False),
                ],
            },
            {
                "layer": "behavior",
                "operations": [_operation_claim("edit", applicable=False)],
            },
        ]
    )
    result = _resolve_with_gates(profile)
    assert result["per_layer_operations"] == {"architecture": ["create", "edit"]}


def test_resolve_scope_full_return_shape():
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("generate", applicable=True, mandatory=True),
                ],
            }
        ]
    )
    result = _resolve_with_gates(profile)

    assert set(result.keys()) == {
        "layers_in_scope",
        "per_layer_operations",
        "applicable_criteria",
        "applicable_gates",
    }
    assert result["layers_in_scope"] == ["architecture"]
    assert result["per_layer_operations"] == {"architecture": ["generate"]}
    assert isinstance(result["applicable_criteria"], list)
    assert isinstance(result["applicable_gates"], list)
    for gate in result["applicable_gates"]:
        assert set(gate.keys()) == {
            "gate_id",
            "criteria_links",
            "scope_basis",
            "operations_in_scope",
        }
        assert isinstance(gate["operations_in_scope"], list)
        for entry in gate["operations_in_scope"]:
            assert set(entry.keys()) == {"layer", "operation", "use_case_refs"}


def test_resolve_scope_gate_records_do_not_alias_operations_in_scope_list():
    # Regression guard: gates sharing a `scope_basis` must NOT share the same list object for
    # `operations_in_scope` -- mutating one gate's list must never be observable on another's.
    profile = _profile(
        [
            {
                "layer": "architecture",
                "operations": [
                    _operation_claim("edit", applicable=True, mandatory=True),
                ],
            }
        ]
    )
    result = _resolve_with_gates(profile)
    gates_by_id = {gate["gate_id"]: gate for gate in result["applicable_gates"]}
    # G0 and G3 both have scope_basis "mandatory" in SYNTHETIC_MATRIX_WITH_GATES.
    assert gates_by_id["G0"]["operations_in_scope"] is not gates_by_id["G3"]["operations_in_scope"]
    gates_by_id["G0"]["operations_in_scope"].append({"sentinel": True})
    assert gates_by_id["G3"]["operations_in_scope"] == [
        {"layer": "architecture", "operation": "edit", "use_case_refs": []}
    ]
