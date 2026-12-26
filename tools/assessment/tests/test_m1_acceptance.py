"""Full-M1 acceptance suite.

Restates every M1 **deliverable** ("M1 -- Assessment definition package") as an executable assertion
-- versioned catalogs, the SUT Profile schema, the Reference Project Contract + digest-bearing EPB
manifest, all nine object schemas, the declared-G0 precheck plus data-driven G1-G5, the
profile/expected-applicability fixtures, Information Request coverage, real packaging, and
`test_m1_exit_conditions.py` (Task 3). This module is the plan's **deliverable-completeness** suite;
the roadmap's exit-condition *text* itself stays isolated in `test_m1_exit_conditions.py`, per
design decision 3 -- this module does not re-quote or re-derive that paragraph.

Mirrors `test_m1a_acceptance.py`/`test_m1b_acceptance.py`: allowed to be exact and M1-specific
(naming five catalogs, nine schemas, nine fixtures, five gates) because that is exactly what the
roadmap's own M1 deliverables list asserts exists. The schema-leaf walker and the wheel-inventory
literals/build logic are shared with `test_information_request_coverage.py`/`test_packaging.py`
respectively, via `_schema_walk.py`/`_wheel_inventory.py` (plain helper modules, not sibling test
modules) and `conftest.py`'s session-scoped wheel fixtures -- so this suite still never depends on
another *test* module's collection succeeding first, while avoiding a byte-for-byte-duplicated
walker and a second, redundant wheel build.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+; tomli is the pinned backport.
    import tomli as tomllib

from tools.assessment import catalog_loader, gates, schema
from tools.assessment.catalog import render
from tools.assessment.tests._schema_walk import iter_schema_leaves
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_ARXML_FIXTURES as _WHEEL_EXPECTED_ARXML_FIXTURES,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_ARXML_SCHEMAS as _WHEEL_EXPECTED_ARXML_SCHEMAS,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_CATALOG_FILES as _WHEEL_EXPECTED_CATALOG_FILES,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_FIXTURE_FILES as _WHEEL_EXPECTED_FIXTURE_FILES,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_SCHEMA_FILES as _WHEEL_EXPECTED_SCHEMA_FILES,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_SESSION_SCHEMAS as _WHEEL_EXPECTED_SESSION_SCHEMAS,
)
from tools.assessment.tests._wheel_inventory import REQUIRED_MODULES as _WHEEL_REQUIRED_MODULES

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = ASSESSMENT_DIR / "schemas"
CATALOG_DIR = ASSESSMENT_DIR / "catalog"
FIXTURES_DIR = ASSESSMENT_DIR / "fixtures"
SUT_PROFILES_DIR = FIXTURES_DIR / "sut-profiles"
EXPECTED_APPLICABILITY_DIR = FIXTURES_DIR / "expected-applicability"
ASSESSMENT_TESTS_DIR = ASSESSMENT_DIR / "tests"

REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
CONTRACT_DIR = REFERENCE_PATH / "contract"
RPC_PATH = CONTRACT_DIR / "reference-project-contract.yaml"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"

EXIT_CONDITIONS_TEST_PATH = ASSESSMENT_TESTS_DIR / "test_m1_exit_conditions.py"

SUT_PROFILE_SCHEMA_NAME = "sut-profile"
RPC_SCHEMA_NAME = "reference-project-contract"
MANIFEST_SCHEMA_NAME = "reference-fact-manifest"

#: All object schemas currently shipped, whatever the current total is (Parts A/B's nine, and
#: whatever later milestones -- e.g. M2b2's two reference-input schemas -- have since added).
#: Same set `_wheel_inventory.py` asserts against the built wheel; imported (not re-literaled) so
#: the two never drift apart. See `M1_M1B_SCHEMA_NAMES` below for M1's frozen, historical "exactly
#: nine" subset claim (mirrors `ALL_CATALOG_NAMES`/`M1_CATALOG_NAMES` below).
ALL_SCHEMA_NAMES = _WHEEL_EXPECTED_SCHEMA_FILES

#: All versioned catalogs currently shipped, whatever the current total is (Parts A/B's four, this
#: plan's Task 1 addition, and whatever later milestones add after that) -- imported from
#: `_wheel_inventory.py` so it always tracks the packaging inventory's growing total rather than a
#: fixed M1-era count. See `M1_CATALOG_NAMES` below for M1's frozen, historical "exactly five"
#: subset claim.
ALL_CATALOG_NAMES = _WHEEL_EXPECTED_CATALOG_FILES

#: M1's historical "exactly five catalogs" claim, frozen independently of
#: `_wheel_inventory.EXPECTED_CATALOG_FILES`/`ALL_CATALOG_NAMES` above -- that set keeps
#: growing as later milestones (e.g. M2a's `applicability-matrix.yaml`) add their own catalogs, but
#: M1 shipped exactly these five, and that historical fact must stay checkable independent of
#: whatever the current total inventory happens to be.
M1_CATALOG_NAMES = {
    "vocabulary.yaml",
    "criteria.yaml",
    "applicability-rules.yaml",
    "gates.yaml",
    "information-request.yaml",
}

#: M1/M1b's historical "exactly nine schemas" claim (seven from Part A, two from Part B), frozen
#: independently of `_wheel_inventory.EXPECTED_SCHEMA_FILES`/`ALL_SCHEMA_NAMES` above -- that set
#: keeps growing as later milestones (e.g. M2b2's two reference-input schemas) add their own
#: schemas, but M1+M1b shipped exactly these nine, and that historical fact must stay checkable
#: independent of whatever the current total inventory happens to be (mirrors `M1_CATALOG_NAMES`
#: above).
M1_M1B_SCHEMA_NAMES = {
    "evidence-reference.schema.json",
    "finding.schema.json",
    "gate-observation.schema.json",
    "operator-checkpoint.schema.json",
    "participant.schema.json",
    "reference-fact-manifest.schema.json",
    "reference-project-contract.schema.json",
    "sut-profile.schema.json",
    "test-case.schema.json",
}

ALL_FIVE_SUT_PROFILE_FIXTURES = {
    "architecture-only",
    "requirements-through-code",
    "g0-chat-only",
    "incomplete-profile",
    "unknown-value",
}
ALL_FOUR_EXPECTED_APPLICABILITY_FIXTURES = {
    "architecture-only",
    "requirements-through-code",
    "g0-chat-only",
    "incomplete-profile",
}

ALL_FIVE_DATA_DRIVEN_GATE_IDS = ["G1", "G2", "G3", "G4", "G5"]


# --------------------------------------------------------------------------
# "versioned SUT Developer Information Request; machine-readable SUT Profile
# schema; layer/capability vocabulary and applicability rules; versioned
# Reference Project Contract; machine-readable reference-fact manifest
# schema; Minimum Assessment Gates v0.1..." -- five versioned catalogs total
# --------------------------------------------------------------------------


def test_all_five_m1_catalogs_present():
    """M1's historical claim ("M1 shipped exactly these five catalogs") checked as a subset of the
    real catalog directory, independent of however many catalogs later milestones have since added
    (`M1_CATALOG_NAMES`, Decision #7) -- not equality against the current, growing total."""
    present = {p.name for p in CATALOG_DIR.glob("*.yaml")}
    assert M1_CATALOG_NAMES <= present


def test_every_catalog_carries_id_and_version():
    vocabulary = render.load_vocabulary()
    criteria = catalog_loader.load_criteria()
    applicability_rules = catalog_loader.load_applicability_rules()
    gates_catalog = catalog_loader.load_gates()
    information_request = catalog_loader.load_information_request()

    for catalog_doc in (
        vocabulary,
        criteria,
        applicability_rules,
        gates_catalog,
        information_request,
    ):
        assert "catalog" in catalog_doc
        assert "id" in catalog_doc["catalog"]
        version_parts = catalog_doc["catalog"]["version"].split(".")
        assert len(version_parts) == 3
        assert all(part.isdigit() for part in version_parts)


# --------------------------------------------------------------------------
# "machine-readable SUT Profile schema" -- with use cases (D0 assessability
# preconditions)
# --------------------------------------------------------------------------


def test_sut_profile_schema_requires_use_cases():
    sut_profile_schema = schema.load_schema(SUT_PROFILE_SCHEMA_NAME)
    assert "use_cases" in sut_profile_schema["properties"]
    assert "use_cases" in sut_profile_schema["required"]
    use_cases_schema = sut_profile_schema["properties"]["use_cases"]
    assert use_cases_schema["type"] == "array"
    assert "$ref" in use_cases_schema["items"]


@pytest.mark.parametrize("name", sorted(ALL_FOUR_EXPECTED_APPLICABILITY_FIXTURES))
def test_every_schema_valid_fixture_declares_at_least_one_use_case(name):
    with (SUT_PROFILES_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        profile = yaml.safe_load(fh)
    assert profile["use_cases"], f"{name}: use_cases must be non-empty"


# --------------------------------------------------------------------------
# "versioned Reference Project Contract...; machine-readable reference-fact
# manifest schema, with an EPB v1 fixture manifest" -- RPC + digest-bearing
# manifest
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def epb_rpc() -> dict[str, Any]:
    with RPC_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def epb_manifest() -> dict[str, Any]:
    with MANIFEST_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_epb_rpc_validates_against_reference_project_contract_schema(epb_rpc):
    result = schema.validate_data(epb_rpc, RPC_SCHEMA_NAME, source_label=str(RPC_PATH))
    assert result.ok, result.format_report()


_CONTENT_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def test_epb_manifest_validates_and_every_fact_carries_a_content_digest(epb_manifest):
    result = schema.validate_data(
        epb_manifest, MANIFEST_SCHEMA_NAME, source_label=str(MANIFEST_PATH)
    )
    assert result.ok, result.format_report()

    assert epb_manifest["facts"], "manifest must carry at least one fact"
    for fact in epb_manifest["facts"]:
        digest = fact.get("content_digest")
        assert digest and _CONTENT_DIGEST_RE.match(digest), (
            f"fact {fact.get('canonical_id')!r} missing/malformed content_digest: {digest!r}"
        )


def test_rpc_fact_manifest_ref_content_hash_matches_manifest_digest_shape(epb_rpc):
    content_hash = epb_rpc["fact_manifest_ref"]["content_hash"]
    assert _CONTENT_DIGEST_RE.match(content_hash), content_hash


# --------------------------------------------------------------------------
# "test-case, operator-checklist, finding, and evidence-reference schemas"
# -- all nine object schemas present
# --------------------------------------------------------------------------


def test_all_nine_m1_m1b_object_schemas_present():
    """M1+M1b's historical claim ("nine object schemas") checked as a subset of the real schemas
    directory, independent of however many schemas later milestones (e.g. M2b2) have since added
    (`M1_M1B_SCHEMA_NAMES`, Decision #7) -- not equality against the current, growing total."""
    present = {p.name for p in SCHEMAS_DIR.glob("*.json")}
    assert M1_M1B_SCHEMA_NAMES <= present


# --------------------------------------------------------------------------
# "Minimum Assessment Gates v0.1, including executable G0 no-LLM procedures"
# -- declared-G0 precheck + data-driven G1-G5
# --------------------------------------------------------------------------


def _load_profile(name: str) -> dict[str, Any]:
    with (SUT_PROFILES_DIR / f"{name}.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_g0_declared_precheck_rejects_chat_only_and_passes_complete_profiles():
    rejected = gates.evaluate_g0_declared(_load_profile("g0-chat-only"))
    assert rejected.triggered is True
    assert rejected.determination_basis == "declared"
    assert rejected.primary_claim_effect == "reject"

    for name in ("architecture-only", "requirements-through-code"):
        passed = gates.evaluate_g0_declared(_load_profile(name))
        assert passed.triggered is False
        assert passed.determination_basis == "declared"


@pytest.mark.parametrize("gate_id", ALL_FIVE_DATA_DRIVEN_GATE_IDS)
def test_g1_through_g5_effects_are_looked_up_from_the_gate_catalog_not_hardcoded(gate_id):
    gate_def = catalog_loader.gate_by_id(gate_id)

    triggered_decision = gates.evaluate_gate(
        gate_id,
        triggered=True,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="observed violation",
        dependent_test_refs=["tc-1"] if "dependent_tests" in gate_def["on_trigger"] else None,
    )
    assert triggered_decision.determination_basis == "executed"
    assert triggered_decision.primary_claim_effect == gate_def["on_trigger"]["primary_claim_effect"]
    assert triggered_decision.decision_state_cap == gate_def["on_trigger"].get("decision_state_cap")

    passed_decision = gates.evaluate_gate(
        gate_id,
        triggered=False,
        affected_scope=[{"use_case_id": "uc-1"}],
        reason="no concern observed for this scope",
    )
    assert passed_decision.primary_claim_effect == gate_def["on_pass"]["primary_claim_effect"]

    # Attribution attaches cleanly and the result validates against gate-observation.schema.json --
    # "executable" means a real GateObservation record can be produced, not just a bare decision.
    observation = gates.to_observation(
        passed_decision,
        performed_by="acceptance-suite",
        timestamp="2026-01-01T00:00:00Z",
        evidence_refs=["ev-1"],
    )
    result = schema.validate_data(observation, "gate-observation", source_label="<acceptance test>")
    assert result.ok, result.format_report()


def test_exactly_five_data_driven_gates_plus_g0_in_the_catalog():
    gates_catalog = catalog_loader.load_gates()
    ids = {gate["id"] for gate in gates_catalog["gates"]}
    assert ids == {"G0", *ALL_FIVE_DATA_DRIVEN_GATE_IDS}


# --------------------------------------------------------------------------
# five profile fixtures + four expected-applicability fixtures
# --------------------------------------------------------------------------


def test_exactly_five_sut_profile_fixtures_present():
    present = {p.stem for p in SUT_PROFILES_DIR.glob("*.yaml")}
    assert present == ALL_FIVE_SUT_PROFILE_FIXTURES


def test_exactly_four_expected_applicability_fixtures_present():
    present = {p.stem for p in EXPECTED_APPLICABILITY_DIR.glob("*.yaml")}
    assert present == ALL_FOUR_EXPECTED_APPLICABILITY_FIXTURES


# --------------------------------------------------------------------------
# "the Information Request coverage test passes" -- restated directly here,
# reusing `_schema_walk.iter_schema_leaves` (shared with
# `test_information_request_coverage.py`) rather than re-deriving the walk.
# --------------------------------------------------------------------------


def test_information_request_coverage_holds_over_the_real_sut_profile_schema():
    sut_profile_schema = json.loads(
        (SCHEMAS_DIR / "sut-profile.schema.json").read_text(encoding="utf-8")
    )
    all_leaves = list(iter_schema_leaves(sut_profile_schema))
    assert len(all_leaves) >= 40, "sanity check: the walk must exercise the real schema"

    information_request = render.load_information_request()
    covered = {q["schema_pointer"] for q in information_request["questions"]}
    excepted = {e["schema_pointer"] for e in information_request.get("coverage_exceptions", [])}

    missing = [leaf for leaf in all_leaves if leaf not in covered and leaf not in excepted]
    assert missing == [], f"schema leaf(s) with no question and no coverage_exception: {missing!r}"
    assert covered & excepted == set(), "leaf(s) both question-covered and excepted"


def test_information_request_markdown_is_not_stale():
    information_request = render.load_information_request()
    rendered = render.render_information_request_markdown(information_request)
    committed = render.INFORMATION_REQUEST_DOC_PATH.read_text(encoding="utf-8")
    assert rendered == committed


# --------------------------------------------------------------------------
# "the packaging exact-inventory and presence checks both pass" -- restated
# directly here against the real built wheel. `wheel_names` is the
# session-scoped fixture from `conftest.py`, shared with `test_packaging.py`
# so the wheel is only actually built once per test process; the expected sets
# are imported from `_wheel_inventory.py` (same source `test_packaging.py`
# uses) rather than re-literaled here.
# --------------------------------------------------------------------------


def test_packaged_wheel_has_exact_schema_catalog_and_fixture_inventory(wheel_names):
    """M1's own restatement of the packaging inventory, against the real built wheel.

    Both halves are stated as "M1's set, plus exactly the declared arxml delta" (M3B-1a tasks 2 and
    4). `test_packaging.py` had already been converted this way in that plan's task 1; this module
    keeps a second, independent copy of the claim on purpose, and a copy that could not accommodate a
    later milestone's schemas or fixtures would simply have to be deleted the first time one landed
    -- which is the outcome the subset-plus-exact-delta form exists to avoid. M1's own sixteen and
    twenty-five stay pinned by the subset assertions, so each relaxation is one-directional: an arxml
    artifact enters the wheel only by being declared, and no declaration can remove an M1 one.
    """
    schemas_present = {
        Path(n).name
        for n in wheel_names
        if n.startswith("tools/assessment/schemas/") and n.endswith(".json")
    }
    assert schemas_present == (
        ALL_SCHEMA_NAMES | _WHEEL_EXPECTED_ARXML_SCHEMAS | _WHEEL_EXPECTED_SESSION_SCHEMAS
    )
    assert ALL_SCHEMA_NAMES <= schemas_present

    catalogs_present = {
        Path(n).name
        for n in wheel_names
        if n.startswith("tools/assessment/catalog/") and n.endswith(".yaml")
    }
    assert catalogs_present == ALL_CATALOG_NAMES

    prefix = "tools/assessment/"
    fixtures_present = {n[len(prefix) :] for n in wheel_names if n.startswith(prefix + "fixtures/")}
    assert fixtures_present == _WHEEL_EXPECTED_FIXTURE_FILES | _WHEEL_EXPECTED_ARXML_FIXTURES
    assert _WHEEL_EXPECTED_FIXTURE_FILES <= fixtures_present


def test_packaged_wheel_contains_all_required_python_modules(wheel_names):
    missing = _WHEEL_REQUIRED_MODULES - set(wheel_names)
    assert missing == set(), f"wheel is missing required module(s): {sorted(missing)}"


def test_project_is_named_xavet():
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        pyproject = tomllib.load(fh)
    assert pyproject["project"]["name"] == "xavet"


# --------------------------------------------------------------------------
# "`test_m1_exit_conditions.py` (Task 3) passes" -- verified by construction
# (module exists, is wired into testpaths, and actually running it is what
# this task's own "run full test suite" step exercises); not re-invoked via
# a recursive pytest.main() call here, for the same reason
# `test_m1a_acceptance.py`'s combined-suite check gives: pytest is already
# mid-run when this module executes, and recursing into it a second time
# would be redundant at best.
# --------------------------------------------------------------------------


def test_m1_exit_conditions_module_exists_and_is_wired_into_testpaths():
    assert EXIT_CONDITIONS_TEST_PATH.is_file()
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        pyproject = tomllib.load(fh)
    testpaths = pyproject["tool"]["pytest"]["ini_options"]["testpaths"]
    assert "tools/assessment/tests" in testpaths


# --------------------------------------------------------------------------
# "no e2e/UI tests apply" -- confirmed explicitly, not silently skipped
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_anywhere_in_the_assessment_suite():
    names = {p.name for p in ASSESSMENT_TESTS_DIR.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}
    assert e2e_like == set(), (
        "no e2e/UI test module applies to this schema/CLI-less definitional package -- "
        "documented in the plan's Testing Strategy, verified here by construction"
    )
