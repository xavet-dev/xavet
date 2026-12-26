"""Tests for tools.harness.schema (Task 3: structural JSON-Schema validation
for the six canonical YAML layers).

For each of the six schemas this exercises:
* a minimal valid fixture that passes structural validation, and
* at least one structurally malformed fixture (missing required field, wrong
  type, or an enum literal outside the allowed set) that fails with a clear,
  actionable error message.

None of this touches cross-file reference resolution or ARXML-derived enum
membership -- that is Task 13's resolver.py, deliberately out of scope here.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.harness import schema

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: Decision D4: the EPB reference schemas are identified by RFC 4151 `tag:` URIs minted from a
#: domain the project owner controls. This replaces `https://a3se.dev/schema/epb/<name>.schema.json`,
#: which implied a resolvability promise over a domain the project does not hold. `$id` is pure
#: identity here -- `tools/harness/schema.py` still loads these documents by filename via
#: `SCHEMA_NAMES` and never by `$id`.
EPB_SCHEMA_ID_PREFIX = "tag:tarandevich.org,2026:xavet:reference:epb:"

#: Lowercase fragments that must never reappear, matched case-insensitively against the raw file
#: text. `a3se` is the bare old project name in any position and any casing -- deliberately broader
#: than the retired `urn:a3se:`/`a3se.dev` schemes it subsumes, because the residue this class of
#: guard actually misses is a human-readable `title`, not a scheme-shaped identifier. `urn:xavet:`
#: is the scheme D4 rejected outright: `xavet` is not an IANA-registered URN namespace (RFC 8141),
#: so `urn:xavet:` would carry the old defect forward under the new name.
FORBIDDEN_ID_FRAGMENTS = ("a3se", "urn:xavet:")


# --------------------------------------------------------------------------
# Schema loading
# --------------------------------------------------------------------------


def test_all_six_schema_names_load_and_are_valid_json_schema_documents():
    for name in schema.SCHEMA_NAMES:
        loaded = schema.load_schema(name)
        assert loaded["$schema"]
        assert loaded["$id"] == f"{EPB_SCHEMA_ID_PREFIX}{name}:v1"


@pytest.mark.parametrize("name", schema.SCHEMA_NAMES)
def test_no_epb_schema_retains_the_old_name_or_a_rejected_scheme(name):
    """Negative counterpart to the exact-`$id` assertion above. Scans raw file text so a stale name
    is caught anywhere it hides -- `$id`, `$comment`, `title`, `description`, an example value --
    not only in the one key the assertion above reads. Parametrized rather than looped so a run
    reports *every* offending schema, matching the assessment-side counterpart in
    `tools/assessment/tests/test_schema_conventions.py`."""
    text = schema.schema_path(name).read_text(encoding="utf-8").lower()
    offending = [fragment for fragment in FORBIDDEN_ID_FRAGMENTS if fragment in text]
    assert offending == [], (
        f"{name}.schema.json still contains the retired project name or a rejected identifier "
        f"scheme {offending!r} -- every owned identifier must use "
        f"{EPB_SCHEMA_ID_PREFIX}<name>:v1"
    )


def test_load_schema_unknown_name_raises_schema_not_found_error():
    with pytest.raises(schema.SchemaNotFoundError):
        schema.load_schema("does_not_exist")


def test_all_six_schema_files_actually_exist_on_disk():
    for name in schema.SCHEMA_NAMES:
        path = schema.schema_path(name)
        assert path.is_file(), f"missing schema file: {path}"


# --------------------------------------------------------------------------
# requirements.schema.json
# --------------------------------------------------------------------------


VALID_REQUIREMENTS = {
    "requirements": [
        {
            "id": "REQ-EPB-001",
            "statement": "The EPB shall apply the parking brake actuator on a valid apply request.",
            "source": {
                "document": "AUTOSAR_EXP_AIChassis",
                "feature": "Epb / EpbActrMod",
            },
            "tags": ["EpbActrMod", "EpbSwitchRaw"],
        }
    ]
}


def test_requirements_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_REQUIREMENTS, "requirements")
    assert result.ok, result.format_report()


def test_requirements_missing_source_fails_with_clear_error():
    malformed = {
        "requirements": [
            {
                "id": "REQ-EPB-001",
                "statement": "Missing a source citation.",
                "tags": ["EpbActrMod"],
            }
        ]
    }
    result = schema.validate_data(malformed, "requirements")
    assert not result.ok
    assert any(
        issue.validator == "required" and "source" in issue.message for issue in result.issues
    ), result.format_report()
    assert "requirements[0]" in result.format_report()


# --------------------------------------------------------------------------
# behavior.schema.json
# --------------------------------------------------------------------------


VALID_BEHAVIOR = {
    "states": ["Reld", "DurgApply", "Appld", "DurgRels"],
    "initial_state": "Reld",
    "transitions": [
        {
            "id": "T1-apply-request",
            "from": "Reld",
            "to": "DurgApply",
            "trigger": "EpbSwitchRaw.apply",
            "guard": "not fault and manual_apply_requested",
        }
    ],
}


VALID_BEHAVIOR_WITH_POLICY_ELEMENTS = {
    **VALID_BEHAVIOR,
    "policy_elements": [
        {
            "id": "fault_freeze",
            "kind": "cross-cutting-inhibitor",
            "condition": "EpbActrDiagRaw == Fault",
            "applies_to": "all_states",
            "semantics_ref": "fault_recovery.policy",
        }
    ],
}


def test_behavior_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_BEHAVIOR, "behavior")
    assert result.ok, result.format_report()


def test_behavior_with_policy_elements_entry_passes():
    result = schema.validate_data(VALID_BEHAVIOR_WITH_POLICY_ELEMENTS, "behavior")
    assert result.ok, result.format_report()


def test_behavior_policy_elements_entry_missing_condition_fails_with_clear_error():
    malformed = {
        **VALID_BEHAVIOR,
        "policy_elements": [
            {
                "id": "fault_freeze",
                "kind": "cross-cutting-inhibitor",
                # "condition" deliberately omitted
                "applies_to": "all_states",
                "semantics_ref": "fault_recovery.policy",
            }
        ],
    }
    result = schema.validate_data(malformed, "behavior")
    assert not result.ok
    assert any(
        issue.validator == "required" and "condition" in issue.message for issue in result.issues
    ), result.format_report()
    assert "policy_elements[0]" in result.format_report()


def test_behavior_bad_enum_state_literal_fails_with_clear_error():
    malformed = {
        "states": ["Reld", "DurgApply"],
        "initial_state": "Reld",
        "transitions": [
            {
                "id": "T1",
                "from": "Reld",
                "to": "NotARealState",  # not in BrkActrMod1
                "trigger": "x",
                "guard": "y",
            }
        ],
    }
    result = schema.validate_data(malformed, "behavior")
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()
    assert "transitions[0].to" in result.format_report()


# --------------------------------------------------------------------------
# behavior_semantics.schema.json
# --------------------------------------------------------------------------


VALID_BEHAVIOR_SEMANTICS = {
    "tick_model": {
        "unit": "tick",
        "description": "Discrete ticks; guards evaluated by fixed priority each tick.",
    },
    "guard_priority": ["fault", "auto-apply", "manual-request"],
    "transient_states": [
        {"state": "DurgApply", "completion": {"type": "duration", "ticks": 3}},
        {"state": "DurgRels", "completion": {"type": "duration", "ticks": 2}},
    ],
    "oper_mod": {
        "literals": {
            "PrepIdle": "ignition-off-eligible",
            "IgnOn": "ignition-on",
            "EngRunng": "ignition-on",
        }
    },
    "fault_recovery": {
        "condition": "BrkActrOvrheatd == Norm for N ticks",
        "outputs": {"EpbActrFltSt": "NoFlt"},
    },
}


def test_behavior_semantics_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_BEHAVIOR_SEMANTICS, "behavior_semantics")
    assert result.ok, result.format_report()


def test_behavior_semantics_fault_recovery_without_target_state_validates_cleanly():
    """Correction 1 (round-2 remediation): `target_state` is a dead field left
    over from the retired fail-locked-to-Appld policy and must no longer be
    required (or even defined) by the schema -- the whole `fault_recovery`
    block (its `outputs` sub-key together with its `policy` sub-key) is now
    the sole machine-readable source of fault semantics. A fault_recovery
    block with no `target_state` key at all must validate cleanly."""
    fixture = dict(VALID_BEHAVIOR_SEMANTICS)
    fixture["fault_recovery"] = {
        "condition": "EpbActrDiagRaw == Fault",
        "outputs": {"EpbActrFltSt": "Flt"},
        "policy": {"on_fault": "freeze"},
    }
    assert "target_state" not in fixture["fault_recovery"]
    result = schema.validate_data(fixture, "behavior_semantics")
    assert result.ok, result.format_report()


def test_behavior_semantics_guard_priority_wrong_type_fails_with_clear_error():
    malformed = dict(VALID_BEHAVIOR_SEMANTICS)
    malformed["guard_priority"] = "fault-first"  # should be an array, not a string
    result = schema.validate_data(malformed, "behavior_semantics")
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()
    assert "guard_priority" in result.format_report()


def test_behavior_semantics_guard_priority_not_total_fails():
    """Only 2 of the 3 required guard categories -- not a total permutation."""
    malformed = dict(VALID_BEHAVIOR_SEMANTICS)
    malformed["guard_priority"] = ["fault", "auto-apply"]
    result = schema.validate_data(malformed, "behavior_semantics")
    assert not result.ok


# --------------------------------------------------------------------------
# traceability.schema.json
# --------------------------------------------------------------------------


VALID_TRACEABILITY = {
    "chains": [
        {
            "id": "TR-001",
            "requirement_id": "REQ-EPB-001",
            "architecture_element": "Epb/EpbActrMod",
            "behavior_element": "T1-apply-request",
            "impl_symbol": None,
            "test_vector_id": None,
            "status": "partial",
        }
    ]
}


def test_traceability_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_TRACEABILITY, "traceability")
    assert result.ok, result.format_report()


def test_traceability_partial_placeholder_chain_is_valid():
    """Task 7 authors placeholder chains before impl symbols/vectors exist;
    the schema must accept this, not just fully-resolved chains."""
    placeholder = {
        "chains": [
            {
                "id": "TR-002",
                "requirement_id": "REQ-EPB-002",
                "status": "placeholder",
            }
        ]
    }
    result = schema.validate_data(placeholder, "traceability")
    assert result.ok, result.format_report()


def test_traceability_missing_requirement_id_fails_with_clear_error():
    malformed = {
        "chains": [
            {
                "id": "TR-003",
                "status": "placeholder",
            }
        ]
    }
    result = schema.validate_data(malformed, "traceability")
    assert not result.ok
    assert any(
        issue.validator == "required" and "requirement_id" in issue.message
        for issue in result.issues
    ), result.format_report()


# --------------------------------------------------------------------------
# contracts.schema.json
# --------------------------------------------------------------------------


VALID_CONTRACTS = {
    "contracts": [
        {
            "symbol": "Epb_ApplyRequest",
            "signature": "void Epb_ApplyRequest(const Epb_Inputs *in, Epb_Outputs *out)",
            "preconditions": ["in->fault == false"],
            "postconditions": ["out->actr_mod == DurgApply"],
            "behavior_ref": "T1-apply-request",
        }
    ]
}


def test_contracts_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_CONTRACTS, "contracts")
    assert result.ok, result.format_report()


def test_contracts_wrong_type_signature_fails_with_clear_error():
    malformed = {
        "contracts": [
            {
                "symbol": "Epb_ApplyRequest",
                "signature": 12345,  # should be a string
                "preconditions": [],
                "postconditions": ["out->actr_mod == DurgApply"],
                "port_ref": "EpbActrMod",
            }
        ]
    }
    result = schema.validate_data(malformed, "contracts")
    assert not result.ok
    assert any(issue.validator == "type" for issue in result.issues), result.format_report()
    assert "contracts[0].signature" in result.format_report()


def test_contracts_missing_both_behavior_and_port_ref_fails():
    malformed = {
        "contracts": [
            {
                "symbol": "Epb_ApplyRequest",
                "signature": "void Epb_ApplyRequest(void)",
                "preconditions": [],
                "postconditions": ["something"],
            }
        ]
    }
    result = schema.validate_data(malformed, "contracts")
    assert not result.ok


# --------------------------------------------------------------------------
# test_vectors.schema.json
# --------------------------------------------------------------------------


VALID_TEST_VECTORS = {
    "vectors": [
        {
            "id": "TV-001",
            "requirement_id": "REQ-EPB-001",
            "ticks": [
                {
                    "tick": 0,
                    "state": "Reld",
                    "outputs": {
                        "EpbActrMod": "Reld",
                        "EpbActrFltSt": "NoFlt",
                        "EpbBtnCtrlSt": "NoReq",
                        "EpbDrvrActvnIndcn": "Off",
                    },
                },
                {
                    "tick": 1,
                    "state": "DurgApply",
                    "outputs": {
                        "EpbActrMod": "DurgApply",
                        "EpbActrFltSt": "NoFlt",
                        "EpbBtnCtrlSt": "ApplyReq",
                        "EpbDrvrActvnIndcn": "On",
                    },
                },
                {
                    "tick": 2,
                    "state": "Appld",
                    "outputs": {
                        "EpbActrMod": "Appld",
                        "EpbActrFltSt": "NoFlt",
                        "EpbBtnCtrlSt": "Actvd",
                        "EpbDrvrActvnIndcn": "On",
                    },
                },
            ],
        }
    ]
}


def test_test_vectors_minimal_valid_fixture_passes():
    result = schema.validate_data(VALID_TEST_VECTORS, "test_vectors")
    assert result.ok, result.format_report()


def test_test_vectors_bad_enum_state_fails_with_clear_error():
    malformed = {
        "vectors": [
            {
                "id": "TV-002",
                "requirement_id": "REQ-EPB-001",
                "ticks": [
                    {"tick": 0, "state": "Bogus", "outputs": {}},
                ],
            }
        ]
    }
    result = schema.validate_data(malformed, "test_vectors")
    assert not result.ok
    assert any(issue.validator == "enum" for issue in result.issues), result.format_report()
    assert "vectors[0].ticks[0].state" in result.format_report()


def test_test_vectors_missing_id_fails_with_clear_error():
    malformed = {
        "vectors": [
            {
                "requirement_id": "REQ-EPB-001",
                "ticks": [{"tick": 0, "state": "Reld", "outputs": {}}],
            }
        ]
    }
    result = schema.validate_data(malformed, "test_vectors")
    assert not result.ok
    assert any(
        issue.validator == "required" and "id" in issue.message for issue in result.issues
    ), result.format_report()


# --------------------------------------------------------------------------
# validate_yaml_file: end-to-end through a real YAML file on disk
# --------------------------------------------------------------------------


def test_validate_yaml_file_valid_document_passes(tmp_path):
    yaml_path = tmp_path / "requirements.yaml"
    yaml_path.write_text(yaml.safe_dump(VALID_REQUIREMENTS), encoding="utf-8")

    result = schema.validate_yaml_file(yaml_path, "requirements")
    assert result.ok, result.format_report()
    assert str(yaml_path) == result.source_label


def test_validate_yaml_file_missing_file_reports_clear_error():
    result = schema.validate_yaml_file(Path("/nonexistent/requirements.yaml"), "requirements")
    assert not result.ok
    assert "not found" in result.format_report()


def test_validate_yaml_file_bad_yaml_reports_clear_error(tmp_path):
    yaml_path = tmp_path / "broken.yaml"
    yaml_path.write_text("requirements: [unterminated", encoding="utf-8")

    result = schema.validate_yaml_file(yaml_path, "requirements")
    assert not result.ok
    assert any(issue.validator == "yaml-parse" for issue in result.issues)


def test_validation_issue_str_includes_location_and_message():
    result = schema.validate_data(
        {
            "requirements": [
                {"statement": "x", "tags": ["a"], "source": {"document": "d", "feature": "f"}}
            ]
        },
        "requirements",
    )
    assert not result.ok
    issue = result.issues[0]
    text = str(issue)
    assert issue.location in text
    assert issue.message in text
