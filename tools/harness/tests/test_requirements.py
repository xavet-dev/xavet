"""Tests for reference/epb/canonical/requirements.yaml (Task 5: requirements
layer traceable to AUTOSAR).

Covers:
* the authored requirements.yaml validates against requirements.schema.json
  (structural only, via tools.harness.schema -- see Task 3);
* every requirement carries a non-empty source citation (document + feature);
* requirement ids are unique;
* a negative fixture: a requirement missing its source citation is rejected
  by the schema validator with a clear, actionable error (mirrors the
  Task 3 negative-fixture pattern in test_schema.py, but scoped here to the
  requirements layer specifically, per the plan's Task 5 checklist).

Cross-file/ARXML semantic resolution (e.g. "does this tagged port actually
exist in the architecture?") is out of scope here -- that is Task 13's
resolver.py.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from tools.harness import schema

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
REQUIREMENTS_PATH = REFERENCE_PATH / "canonical" / "requirements.yaml"


def _load_requirements() -> dict:
    with REQUIREMENTS_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# --------------------------------------------------------------------------
# Schema validation of the real, authored requirements.yaml
# --------------------------------------------------------------------------


def test_requirements_yaml_exists():
    assert REQUIREMENTS_PATH.is_file(), f"missing {REQUIREMENTS_PATH}"


def test_requirements_yaml_validates_against_schema():
    result = schema.validate_yaml_file(REQUIREMENTS_PATH, "requirements", REFERENCE_PATH)
    assert result.ok, result.format_report()


def test_requirements_yaml_has_at_least_one_requirement_per_v1_topic():
    data = _load_requirements()
    statements = " ".join(r["statement"].lower() for r in data["requirements"])
    # static apply/release cycle
    assert "apply" in statements and "release" in statements
    # auto-apply
    assert "auto-apply" in statements or "auto-transition" in statements
    # actuator-fault handling
    assert "fault" in statements


# --------------------------------------------------------------------------
# Source citations
# --------------------------------------------------------------------------


def test_every_requirement_has_a_non_empty_source_citation():
    data = _load_requirements()
    for req in data["requirements"]:
        source = req.get("source")
        assert source, f"{req['id']}: missing source"
        assert source.get("document", "").strip(), f"{req['id']}: empty source.document"
        assert source.get("feature", "").strip(), f"{req['id']}: empty source.feature"


def test_source_documents_are_public_autosar_citations():
    """Every citation must reference a real, public AUTOSAR artifact -- not
    an internal opinion or a fabricated document name."""
    allowed_prefixes = ("AUTOSAR_EXP_AIChassis", "AUTOSAR_MOD_AISpecification")
    data = _load_requirements()
    for req in data["requirements"]:
        document = req["source"]["document"]
        assert document.startswith(allowed_prefixes), (
            f"{req['id']}: source.document {document!r} is not a recognized public AUTOSAR citation"
        )


# --------------------------------------------------------------------------
# Unique, stable ids
# --------------------------------------------------------------------------


def test_requirement_ids_are_unique():
    data = _load_requirements()
    ids = [r["id"] for r in data["requirements"]]
    assert len(ids) == len(set(ids)), f"duplicate requirement ids: {ids}"


def test_requirement_ids_match_stable_pattern():
    data = _load_requirements()
    for req in data["requirements"]:
        assert req["id"].startswith("REQ-EPB-"), req["id"]


# --------------------------------------------------------------------------
# Port/signal tagging (from the real, corroborated port set)
# --------------------------------------------------------------------------

#: The Task 2/4 corroborated port set (5 provided + 9 required) plus the
#: authored ports EpbSwitchPos (renamed from EpbSwitchRaw -- the decoded logical
#: position of the 3-position spring-return rocker switch) and
#: EpbActrDiagRaw. See PROVENANCE.md / COVERAGE.md.
CORROBORATED_PORTS = {
    # provided (5)
    "EpbActrFltSt",
    "EpbActrMod",
    "EpbActrTq",
    "EpbBtnCtrlSt",
    "EpbDrvrActvnIndcn",
    # required (9)
    "EpbActvn",
    "SsmReqTypToEpb",
    "SsmStToEpb",
    "VehBrkTqReqToEpb",
    "VehBrkTqGrdtReqToEpb",
    "OperMod",
    "VehHldSt",
    "PrkgBrkAppldIndcn",
    "BodyPitchAgAbsltEstimd",
    # authored
    "EpbSwitchPos",
    "EpbActrDiagRaw",
}


def test_every_requirement_has_at_least_one_tag():
    data = _load_requirements()
    for req in data["requirements"]:
        assert req.get("tags"), f"{req['id']}: no tags"


def test_all_tags_are_from_the_real_corroborated_port_set():
    """Regression guard for the VehMtnSt -> VehHldSt scope correction: no
    requirement may tag a port that was not actually corroborated by Task 2's
    mechanical extraction (e.g. the excluded VehMtnSt)."""
    data = _load_requirements()
    for req in data["requirements"]:
        for tag in req["tags"]:
            assert tag in CORROBORATED_PORTS, (
                f"{req['id']}: tag {tag!r} is not in the corroborated port set "
                f"(did you mean a real port? see PROVENANCE.md/COVERAGE.md)"
            )


def test_no_requirement_tags_the_excluded_veh_mtn_st():
    data = _load_requirements()
    for req in data["requirements"]:
        assert "VehMtnSt" not in req["tags"], (
            f"{req['id']}: VehMtnSt is not corroborated as wired to Epb "
            f"(see PROVENANCE.md) -- use VehHldSt instead"
        )


# --------------------------------------------------------------------------
# Negative fixture: missing source citation is rejected by the schema
# --------------------------------------------------------------------------


def test_requirement_missing_source_is_rejected_with_clear_error():
    malformed = {
        "requirements": [
            {
                "id": "REQ-EPB-999",
                "statement": "A requirement authored without a source citation.",
                "tags": ["EpbActrMod"],
                # "source" deliberately omitted
            }
        ]
    }
    result = schema.validate_data(malformed, "requirements", REFERENCE_PATH)
    assert not result.ok
    assert any(
        issue.validator == "required" and "source" in issue.message for issue in result.issues
    ), result.format_report()


def test_requirement_source_missing_feature_field_is_rejected():
    malformed = {
        "requirements": [
            {
                "id": "REQ-EPB-999",
                "statement": "A requirement whose source citation lacks a feature.",
                "source": {"document": "AUTOSAR_EXP_AIChassis"},
                "tags": ["EpbActrMod"],
            }
        ]
    }
    result = schema.validate_data(malformed, "requirements", REFERENCE_PATH)
    assert not result.ok
    assert any(
        issue.validator == "required" and "feature" in issue.message for issue in result.issues
    ), result.format_report()


def test_requirement_missing_id_is_rejected():
    malformed = {
        "requirements": [
            {
                "statement": "A requirement authored without an id.",
                "source": {"document": "AUTOSAR_EXP_AIChassis", "feature": "Epb"},
                "tags": ["EpbActrMod"],
            }
        ]
    }
    result = schema.validate_data(malformed, "requirements", REFERENCE_PATH)
    assert not result.ok
