"""Part-B acceptance suite.

Restates this plan's own "Exit condition" section as executable assertions,
one section per exit-condition clause. This is deliberately **not** the
roadmap's full M1 exit-condition suite -- that still needs Part C (the
Information Request, exact packaging test, and the roadmap-completion doc
updates) and is Part C's job, even though Parts A+B together already make the
roadmap's stated M1 exit-condition *text* true (see this plan's Overview).

Mirrors `test_m1a_acceptance.py`'s approach: this module is allowed to be
Part-B-specific and exact (naming the two new schemas, the EPB reference id,
the granularity-table counts) because that is exactly what Part B's own exit
condition asserts exists -- it does not attempt to stay generic the way
`test_schema_conventions.py` deliberately does.
"""

from __future__ import annotations

import copy
import io
from pathlib import Path

import pytest
import yaml

from tools.assessment import manifest_conformance, schema
from tools.assessment.catalog import render
from tools.harness import epb_manifest_builder as builder
from tools.harness.tests._built_files import needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = ASSESSMENT_DIR / "schemas"
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
CONTRACT_DIR = REFERENCE_PATH / "contract"
RPC_PATH = CONTRACT_DIR / "reference-project-contract.yaml"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"

RPC_SCHEMA_NAME = "reference-project-contract"
MANIFEST_SCHEMA_NAME = "reference-fact-manifest"

#: Part A's seven schemas plus Part B's two new ones -- "all nine schemas" per this plan's exit
#: condition text.
PART_A_SCHEMA_NAMES = {
    "evidence-reference.schema.json",
    "finding.schema.json",
    "gate-observation.schema.json",
    "operator-checkpoint.schema.json",
    "participant.schema.json",
    "sut-profile.schema.json",
    "test-case.schema.json",
}
PART_B_SCHEMA_NAMES = {
    "reference-fact-manifest.schema.json",
    "reference-project-contract.schema.json",
}
ALL_NINE_SCHEMA_NAMES = PART_A_SCHEMA_NAMES | PART_B_SCHEMA_NAMES

VALID_DIGEST = "sha256:" + "a" * 64


@pytest.fixture(scope="module")
def epb_rpc() -> dict:
    with RPC_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def epb_manifest_bytes() -> bytes:
    return MANIFEST_PATH.read_bytes()


@pytest.fixture(scope="module")
def epb_manifest(epb_manifest_bytes: bytes) -> dict:
    return yaml.safe_load(epb_manifest_bytes)


# --------------------------------------------------------------------------
# "the extended vocabulary passes Part A's drift test with the three new
# concepts present and correctly documented"
# --------------------------------------------------------------------------


def test_vocabulary_drift_test_passes_with_part_b_concepts():
    vocabulary = render.load_vocabulary()
    rendered = render.render_vocabulary_markdown(vocabulary)
    committed = render.VOCABULARY_DOC_PATH.read_text(encoding="utf-8")
    assert rendered == committed


def test_vocabulary_carries_the_three_part_b_concepts_with_complete_x_values():
    vocabulary = render.load_vocabulary()
    defs = vocabulary["$defs"]
    for name in ("fact_role", "fact_kind", "variant_expected_outcome"):
        assert name in defs, f"missing Part B concept: {name}"
        entry = defs[name]
        assert entry.get("description")
        assert set(entry["x-values"].keys()) == set(entry["enum"])


# --------------------------------------------------------------------------
# "the reference-fact-manifest schema rejects every malformed-shape case
# listed in Task 2"
# --------------------------------------------------------------------------


def _minimal_valid_fact_manifest() -> dict:
    return {
        "reference_id": "epb",
        "version": "1.0.0",
        "facts": [
            {
                "canonical_id": "requirements:requirement:REQ-EPB-001",
                "layer": "requirements",
                "fact_kind": "requirement",
                "fact_role": "input",
                "source": {
                    "path": "reference/epb/canonical/requirements.yaml",
                    "selectors": ["/requirements/0"],
                },
                "content_digest": VALID_DIGEST,
                "selectable": True,
            }
        ],
        "suite_variants": [
            {
                "variant_id": "normal-1",
                "input_class": "normal",
                "source": {
                    "path": "reference/epb/suite/normal/manifest.yaml",
                    "selectors": ["/variants/0"],
                },
                "transformation": "none",
                "expected_outcome": "semantic-equivalence",
                "related_facts": ["requirements:requirement:REQ-EPB-001"],
            }
        ],
    }


def test_manifest_schema_accepts_a_minimal_valid_manifest():
    result = schema.validate_data(
        _minimal_valid_fact_manifest(), MANIFEST_SCHEMA_NAME, source_label="<acceptance test>"
    )
    assert result.ok, result.format_report()


@pytest.mark.parametrize(
    "mutate,expected_validator",
    [
        (lambda m: m["facts"][0].__setitem__("fact_role", "not-a-real-role"), "enum"),
        (lambda m: m["facts"][0].__setitem__("fact_kind", "not-a-real-kind"), "enum"),
        (
            lambda m: m["suite_variants"][0].__setitem__("expected_outcome", "not-a-real-outcome"),
            "enum",
        ),
        (
            lambda m: m["facts"][0].__setitem__("content_digest", "md5:" + "a" * 32),
            "pattern",
        ),
        (lambda m: m["facts"][0].__setitem__("bogus", "nope"), None),
        (lambda m: m["facts"][0]["source"].__setitem__("selectors", []), "minItems"),
        (lambda m: m["facts"][0]["source"].__delitem__("selectors"), None),
    ],
)
def test_manifest_schema_rejects_every_malformed_shape_case(mutate, expected_validator):
    manifest = copy.deepcopy(_minimal_valid_fact_manifest())
    mutate(manifest)
    result = schema.validate_data(manifest, MANIFEST_SCHEMA_NAME, source_label="<acceptance test>")
    assert not result.ok
    if expected_validator is not None:
        assert any(issue.validator == expected_validator for issue in result.issues), (
            result.format_report()
        )


# --------------------------------------------------------------------------
# "the EPB manifest matches the granularity table's exact counts, every
# content_digest recomputes correctly, every canonical id follows the grammar
# with no collisions, and the committed manifest is byte-identical to a fresh
# build"
# --------------------------------------------------------------------------


def _count(manifest, layer, fact_kind, fact_role=None):
    return sum(
        1
        for f in manifest["facts"]
        if f["layer"] == layer
        and f["fact_kind"] == fact_kind
        and (fact_role is None or f["fact_role"] == fact_role)
    )


def test_epb_manifest_granularity_table_counts(epb_manifest):
    manifest = epb_manifest
    assert _count(manifest, "requirements", "requirement") == 6
    assert _count(manifest, "behavior", "behavior-state") == 4
    assert _count(manifest, "behavior", "behavior-transition") == 5
    assert _count(manifest, "behavior", "behavior-policy") == 3
    assert _count(manifest, "implementation", "contract") == 14
    assert _count(manifest, "traceability", "trace-link", "input") == 18
    assert _count(manifest, "traceability", "trace-link", "expected-output") == 18
    assert _count(manifest, "verification", "vector-stimulus", "input") == 15
    assert _count(manifest, "verification", "vector-expectation", "expected-output") == 15
    assert _count(manifest, "implementation", "symbol", "expected-output") == 2

    arxml_kinds = (
        "component",
        "port",
        "interface",
        "data-type",
        "compu-method",
        "connector",
        "runnable",
        "timing-event",
    )
    input_total = sum(_count(manifest, "architecture", kind, "input") for kind in arxml_kinds)
    assert input_total == 91  # re-measured after the 2026-08 ARXML remediation (was 76)
    assert _count(manifest, "architecture", "arxml-graph-entity", "expected-output") == 91

    assert len(manifest["facts"]) == 282  # was 252 at contract version 2.0.0
    assert len(manifest["suite_variants"]) == 6


@needs_derived_subset
def test_epb_manifest_content_digests_all_recompute_correctly():
    fresh = builder.build(REFERENCE_PATH)
    for fresh_fact in fresh["facts"]:
        # Recomputing the digest independently for every fact, from its own selectors resolved
        # against its own declared source, proves correctness generically rather than trusting
        # build()'s own internal bookkeeping.
        with (REFERENCE_PATH / fresh_fact["source"]["path"]).open("r", encoding="utf-8") as fh:
            # ARXML sources are not YAML/JSON and are exempt from this generic recomputation
            # (see epb_manifest_builder's module docstring) -- only re-derive for non-ARXML facts.
            if fresh_fact["source"]["path"].endswith(".arxml"):
                continue
            source_doc = yaml.safe_load(fh)
        nodes = [
            builder.resolve_json_pointer(source_doc, selector)
            for selector in fresh_fact["source"]["selectors"]
        ]
        assert fresh_fact["content_digest"] == builder.compute_content_digest(nodes)


def test_epb_manifest_canonical_ids_follow_grammar_with_no_collisions(epb_manifest):
    ids = [fact["canonical_id"] for fact in epb_manifest["facts"]]
    for canonical_id in ids:
        builder.check_canonical_id_grammar(canonical_id)
    assert len(ids) == len(set(ids))


@needs_derived_subset
def test_committed_epb_manifest_is_byte_identical_to_a_fresh_build(epb_manifest_bytes):
    fresh = builder.build(REFERENCE_PATH)
    buf = io.StringIO()
    buf.write(builder._MANIFEST_HEADER)
    yaml.safe_dump(fresh, buf, sort_keys=False, default_flow_style=False)
    assert buf.getvalue().encode("utf-8") == epb_manifest_bytes


# --------------------------------------------------------------------------
# "the EPB RPC instance validates against the reference-project-contract
# schema"
# --------------------------------------------------------------------------


def test_epb_rpc_instance_validates_against_schema(epb_rpc):
    result = schema.validate_data(epb_rpc, RPC_SCHEMA_NAME, source_label=str(RPC_PATH))
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# "manifest_conformance.check passes the EPB pair and reports each of the
# seven listed violation types when injected"
# --------------------------------------------------------------------------


def test_manifest_conformance_check_passes_for_the_real_epb_pair(
    epb_rpc, epb_manifest, epb_manifest_bytes
):
    issues = manifest_conformance.check(epb_rpc, epb_manifest, epb_manifest_bytes)
    assert issues == [], [str(issue) for issue in issues]


def test_reference_id_mismatch_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    contract = copy.deepcopy(epb_rpc)
    contract["reference_id"] = "not-epb"
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "reference-identity-mismatch" for issue in issues)


def test_version_mismatch_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    contract = copy.deepcopy(epb_rpc)
    contract["version"] = "9.9.9"
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "reference-identity-mismatch" for issue in issues)


def test_stale_content_hash_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    contract = copy.deepcopy(epb_rpc)
    contract["fact_manifest_ref"]["content_hash"] = VALID_DIGEST
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "stale-content-hash" for issue in issues)


def test_fact_layer_not_supported_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    contract = copy.deepcopy(epb_rpc)
    contract["supported_layers"] = []
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "layer-not-supported" for issue in issues)


def test_variant_input_class_not_supported_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    contract = copy.deepcopy(epb_rpc)
    contract["supported_input_classes"] = []
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "input-class-not-supported" for issue in issues)


def test_dangling_dependency_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    manifest = copy.deepcopy(epb_manifest)
    for fact in manifest["facts"]:
        if fact.get("dependencies"):
            fact["dependencies"] = ["nonexistent:trace-link:NOPE"]
            break
    issues = manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    assert any(issue.validator == "dangling-reference" for issue in issues)


def test_dangling_related_facts_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    manifest = copy.deepcopy(epb_manifest)
    manifest["suite_variants"][0]["related_facts"] = ["nonexistent:trace-link:NOPE"]
    issues = manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    assert any(issue.validator == "dangling-reference" for issue in issues)


def test_oracle_capability_missing_for_expected_output_detected(
    epb_rpc, epb_manifest, epb_manifest_bytes
):
    contract = copy.deepcopy(epb_rpc)
    contract["oracle_capabilities"] = []
    issues = manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    assert any(issue.validator == "oracle-capability-missing" for issue in issues)


def test_canonical_id_grammar_violation_detected(epb_rpc, epb_manifest, epb_manifest_bytes):
    manifest = copy.deepcopy(epb_manifest)
    manifest["facts"][0]["canonical_id"] = "has:extra:colons:here"
    issues = manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    assert any(issue.validator == "canonical-id-grammar-violation" for issue in issues)


def test_all_seven_violation_types_are_individually_distinguishable_validators(
    epb_rpc, epb_manifest, epb_manifest_bytes
):
    # Sanity check on the exit condition's own wording ("each of the seven listed violation
    # types") -- collected directly from manifest_conformance.check()'s actual output for each of
    # the seven mutations above, rather than a hardcoded literal that could drift from the
    # production validator names.
    seen_validators: set[str] = set()

    contract = copy.deepcopy(epb_rpc)
    contract["reference_id"] = "not-epb"
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    contract = copy.deepcopy(epb_rpc)
    contract["version"] = "9.9.9"
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    contract = copy.deepcopy(epb_rpc)
    contract["fact_manifest_ref"]["content_hash"] = VALID_DIGEST
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    contract = copy.deepcopy(epb_rpc)
    contract["supported_layers"] = []
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    contract = copy.deepcopy(epb_rpc)
    contract["supported_input_classes"] = []
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    manifest = copy.deepcopy(epb_manifest)
    for fact in manifest["facts"]:
        if fact.get("dependencies"):
            fact["dependencies"] = ["nonexistent:trace-link:NOPE"]
            break
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    )

    manifest = copy.deepcopy(epb_manifest)
    manifest["suite_variants"][0]["related_facts"] = ["nonexistent:trace-link:NOPE"]
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    )

    contract = copy.deepcopy(epb_rpc)
    contract["oracle_capabilities"] = []
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(contract, epb_manifest, epb_manifest_bytes)
    )

    manifest = copy.deepcopy(epb_manifest)
    manifest["facts"][0]["canonical_id"] = "has:extra:colons:here"
    seen_validators.update(
        issue.validator
        for issue in manifest_conformance.check(epb_rpc, manifest, epb_manifest_bytes)
    )

    # "dangling-reference" covers both dangling dependencies and dangling related_facts, and
    # "reference-identity-mismatch" covers both reference_id and version mismatch -- so nine
    # mutations collapse to exactly seven distinct validator labels.
    assert len(seen_validators) == 7, seen_validators


# --------------------------------------------------------------------------
# "Part A's schema-conventions meta-test still passes over all nine schemas"
# --------------------------------------------------------------------------


def test_exactly_nine_schemas_present():
    """Part B's own historical claim ("all nine schemas") checked as a subset of the real schemas
    directory, independent of however many schemas later milestones (e.g. M2b2) have since added --
    not equality against the current, growing total (mirrors `test_m1_acceptance.py`'s
    `M1_M1B_SCHEMA_NAMES` subset check, plan Decision #7)."""
    present = {p.name for p in SCHEMAS_DIR.glob("*.json")}
    assert ALL_NINE_SCHEMA_NAMES <= present


def test_part_b_schemas_have_no_local_enum_and_close_over_unevaluated_properties():
    import json

    for name in PART_B_SCHEMA_NAMES:
        doc = json.loads((SCHEMAS_DIR / name).read_text(encoding="utf-8"))

        def _iter_dicts(node):
            if isinstance(node, dict):
                yield node
                for value in node.values():
                    yield from _iter_dicts(value)
            elif isinstance(node, list):
                for item in node:
                    yield from _iter_dicts(item)

        offending_enum = [n for n in _iter_dicts(doc) if "enum" in n]
        assert offending_enum == [], f"{name} declares 'enum' locally: {offending_enum!r}"

        offending_unevaluated = [
            n
            for n in _iter_dicts(doc)
            if n.get("type") == "object" and n.get("unevaluatedProperties") is not False
        ]
        assert offending_unevaluated == [], (
            f"{name} has an object subschema without unevaluatedProperties: false: "
            f"{offending_unevaluated!r}"
        )


# --------------------------------------------------------------------------
# "the combined test suite is green in CI" -- verified the same way Part A's
# acceptance suite verifies it (both suite directories wired into testpaths
# and non-empty), not by re-invoking pytest recursively from inside itself.
# --------------------------------------------------------------------------


def test_pyproject_testpaths_still_cover_both_suites():
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+.
        import tomli as tomllib

    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        pyproject = tomllib.load(fh)
    testpaths = pyproject["tool"]["pytest"]["ini_options"]["testpaths"]
    assert "tools/harness/tests" in testpaths
    assert "tools/assessment/tests" in testpaths


def test_no_e2e_or_packaging_wheel_or_full_m1_exit_condition_test_exists_in_part_b():
    """Documented, not silently skipped: the plan's Testing Strategy states no e2e/UI test
    applies and no packaging/wheel or full-M1-exit-condition test is added here -- both remain
    Part C's job. Part C's Task 2 has since added exactly one named packaging module,
    `test_packaging.py`, Part C's Task 3 has since added exactly one named M1-exit-condition module,
    `test_m1_exit_conditions.py`, and Part C's Task 4 has since added exactly one named
    full-M1-acceptance module, `test_m1_acceptance.py` -- all three allowed here by name, not by
    relaxing the "packaging"/"wheel"/"m1" family checks themselves, so Part B's own scope stays
    otherwise as documented (no e2e module, no other m1-named module)."""
    assessment_tests = REPO_ROOT / "tools" / "assessment" / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    allowed_extra = {"test_packaging.py", "test_m1_exit_conditions.py", "test_m1_acceptance.py"}
    disallowed = {
        name
        for name in names
        if name not in allowed_extra
        and (
            "e2e" in name
            or "wheel" in name
            or "packaging" in name
            or ("m1" in name and "m1b" not in name and "m1a" not in name)
        )
    }
    assert disallowed == set()
