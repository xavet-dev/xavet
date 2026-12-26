"""EPB integration tests for `build_reference_input_package`: real-EPB provenance/no-leak/drift
verification, and the committed per-scope `fixtures/reference-input/*.{manifest,payload}.yaml`
fixtures' drift test.

Unlike `test_reference_input_builder.py` (synthetic sources, per the
reference-neutrality discipline `reference_input_builder.py` itself
follows), this module runs the full, real atomic pipeline --
`build_reference_input_package(profile, fact_manifest=..., rpc=...,
source_manifest_bytes=..., source_docs=..., rules=..., arxml_resolver=...)`
-- against the real, committed EPB `fact-manifest.yaml`/
`reference-project-contract.yaml` and each of the four schema-valid SUT
profile fixtures under `tools/assessment/fixtures/sut-profiles/`
(`unknown-value.yaml` is excluded: schema-invalid by design, per M2a's
established convention -- it never reaches the pipeline's own
`validate_data` step). `_epb_selection.py` supplies the shared EPB
manifest/RPC/profile-loading scaffolding M2b1's EPB tests already
established; `_epb_reference_input.py` (new, this task) supplies the
additional real inputs the pipeline needs beyond those: the manifest's raw
bytes, the `source_docs` JSON-Pointer-selector documents, the
`arxml_resolver` callback for the ARXML-selector architecture facts, and the
real `reference-selection-rules.yaml` catalog.

`requirements-through-code` is the one fixture that claims `verification:
test`, the only claim reaching `canonical/test_vectors.yaml` -- the file
whose `vector-stimulus` (input) and `vector-expectation` (oracle) selectors
interleave in the same document (the plan's Context section's concrete
oracle-leak risk). `test_no_oracle_pointed_content_leaks_for_the_test_vectors_scope`
below is the explicit, non-vacuous no-leak check the plan's Testing Strategy
calls for on that scope.

The eight committed fixtures under `tools/assessment/fixtures/reference-input/`
are **generated snapshots**, exactly like `reference/epb/contract/
fact-manifest.yaml`: their correctness comes from the invariant properties
this module tests (no leak, provenance verified, schema-valid,
byte-reproducible), not from hand-authoring their content (Decision #8 /
Testing Strategy of the plan). `test_committed_*_matches_a_fresh_build`
below is the drift test that freezes them; `_epb_reference_input.py`'s
`_FIXTURE_HEADER`/`serialize_fixture` document how to regenerate them.

The `epb_manifest_bytes`/`epb_source_docs`/`epb_arxml_resolver`/`epb_rules`
fixtures live in `conftest.py`, alongside `epb_rpc`/`epb_manifest`; the
`build_package` helper and `serialize_fixture` live in
`_epb_reference_input.py`. Both are the single source of truth for this
scaffolding, also used by `test_m2b2_acceptance.py` (avoiding the
verbatim-duplication `_epb_selection.py`'s own docstring documents as
already found-and-fixed for M2b1).
"""

from __future__ import annotations

import pytest
import yaml

from tools.assessment import reference_input_builder as rib
from tools.assessment import schema as assessment_schema
from tools.assessment.tests import _epb_selection
from tools.assessment.tests._epb_reference_input import build_package, serialize_fixture
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES

FIXTURES_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"


# --------------------------------------------------------------------------
# "the pipeline succeeds against the real EPB reference, for every profile,
# and both artifacts are schema-valid"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_pipeline_succeeds_and_both_artifacts_are_schema_valid(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    manifest_result = assessment_schema.validate_data(
        manifest, "reference-input-manifest", source_label=f"<{name} manifest>"
    )
    assert manifest_result.ok, manifest_result.format_report()

    payload_result = assessment_schema.validate_data(
        payload, "reference-input-payload", source_label=f"<{name} payload>"
    )
    assert payload_result.ok, payload_result.format_report()


# --------------------------------------------------------------------------
# "no oracle leak" -- no held-back `expected-output` fact's canonical_id or
# content ever appears in the payload/manifest, cross-checked directly
# against the real fact-manifest's own `fact_role`.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_no_oracle_leak_every_selected_fact_is_role_input_in_the_real_manifest(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    facts_by_id = {fact["canonical_id"]: fact for fact in epb_manifest["facts"]}

    for selected in manifest["selected_facts"]:
        origin = facts_by_id[selected["canonical_id"]]
        assert origin["fact_role"] == "input", selected["canonical_id"]

    payload_ids = {entry["canonical_id"] for entry in payload["entries"]}
    selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
    assert payload_ids == selected_ids


def test_no_oracle_pointed_content_leaks_for_the_test_vectors_scope(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    """`requirements-through-code` is the one fixture claiming `verification:
    test`, the only claim reaching `canonical/test_vectors.yaml` -- the
    document whose `vector-stimulus`/`vector-expectation` selectors
    interleave (the plan's concrete oracle-leak risk). Assert the payload
    contains every `vector-stimulus` fact and zero `vector-expectation`
    facts/content."""
    manifest, payload = build_package(
        "requirements-through-code",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )

    vector_stimulus_ids = {
        fact["canonical_id"]
        for fact in epb_manifest["facts"]
        if fact["source"]["path"] == "canonical/test_vectors.yaml" and fact["fact_role"] == "input"
    }
    vector_expectation_ids = {
        fact["canonical_id"]
        for fact in epb_manifest["facts"]
        if fact["source"]["path"] == "canonical/test_vectors.yaml"
        and fact["fact_role"] == "expected-output"
    }
    assert vector_stimulus_ids and vector_expectation_ids  # sanity: the scenario is non-vacuous

    payload_ids = {entry["canonical_id"] for entry in payload["entries"]}
    assert vector_stimulus_ids <= payload_ids
    assert payload_ids.isdisjoint(vector_expectation_ids)

    selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
    assert selected_ids.isdisjoint(vector_expectation_ids)

    # No expectation selector's resolved content (tick `state`/`outputs`) appears in any
    # stimulus entry's nodes -- the stimulus/expectation selectors point at disjoint JSON
    # Pointer paths within the same document, so the stimulus entries' nodes are exactly the
    # `inputs` sub-trees, never the `state`/`outputs` sub-trees the oracle facts point at.
    test_vectors_doc = epb_source_docs["canonical/test_vectors.yaml"]
    oracle_fact_by_id = {fact["canonical_id"]: fact for fact in epb_manifest["facts"]}
    for oracle_id in vector_expectation_ids:
        oracle_selectors = oracle_fact_by_id[oracle_id]["source"]["selectors"]
        oracle_nodes = [
            rib._resolve_json_pointer(test_vectors_doc, sel) for sel in oracle_selectors
        ]
        for entry in payload["entries"]:
            if entry["canonical_id"] in vector_stimulus_ids:
                assert all(node not in entry["nodes"] for node in oracle_nodes)


# --------------------------------------------------------------------------
# "provenance verified" -- scope_ref.profile_id matches the profile, and the
# manifest/payload identity/digest fields agree.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_scope_ref_profile_id_matches_the_profile(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, _payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    profile = _epb_selection.load_profile(name)
    assert manifest["scope_ref"]["profile_id"] == profile["profile_id"]


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_digests_are_consistent(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert manifest["reference_id"] == payload["reference_id"] == epb_manifest["reference_id"]
    assert manifest["version"] == payload["version"] == epb_manifest["version"]

    payload_entries_by_id = {entry["canonical_id"]: entry for entry in payload["entries"]}
    for selected in manifest["selected_facts"]:
        entry = payload_entries_by_id[selected["payload_ref"]]
        assert entry["content_digest"] == selected["content_digest"]
    for mirror in manifest["payload_entries"]:
        entry = payload_entries_by_id[mirror["canonical_id"]]
        assert entry["content_digest"] == mirror["content_digest"]


# --------------------------------------------------------------------------
# "byte-reproducible" -- two runs against the same real inputs produce
# identical dicts.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_build_is_byte_reproducible_across_two_runs(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    first = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    second = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert first == second


# --------------------------------------------------------------------------
# Drift: the committed `fixtures/reference-input/*.{manifest,payload}.yaml`
# byte-equal a fresh build (the `fact-manifest.yaml` generated-snapshot
# pattern -- see `_FIXTURE_HEADER`/`_serialize` above and Decision #8 of the
# plan: correctness of these committed fixtures is the invariant set this
# whole module tests, not hand-authored content).
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_committed_manifest_fixture_matches_a_fresh_build(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, _payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    fixture_path = FIXTURES_DIR / f"{name}.manifest.yaml"
    assert fixture_path.is_file(), f"missing committed fixture: {fixture_path}"
    assert serialize_fixture(manifest) == fixture_path.read_bytes()


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_committed_payload_fixture_matches_a_fresh_build(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    _manifest, payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    fixture_path = FIXTURES_DIR / f"{name}.payload.yaml"
    assert fixture_path.is_file(), f"missing committed fixture: {fixture_path}"
    assert serialize_fixture(payload) == fixture_path.read_bytes()


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_committed_fixtures_parse_and_validate_against_schema(name):
    """The committed fixtures themselves (not a fresh build) must parse as YAML and validate --
    guards against a hand-edit that happens to be byte-identical to nothing (i.e. a corrupt
    commit) slipping past the drift test above."""
    manifest_path = FIXTURES_DIR / f"{name}.manifest.yaml"
    payload_path = FIXTURES_DIR / f"{name}.payload.yaml"

    with manifest_path.open("r", encoding="utf-8") as fh:
        manifest = yaml.safe_load(fh)
    with payload_path.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)

    manifest_result = assessment_schema.validate_data(
        manifest, "reference-input-manifest", source_label=str(manifest_path)
    )
    assert manifest_result.ok, manifest_result.format_report()

    payload_result = assessment_schema.validate_data(
        payload, "reference-input-payload", source_label=str(payload_path)
    )
    assert payload_result.ok, payload_result.format_report()


# --------------------------------------------------------------------------
# Boundary note (Decision #9 / plan Overview problem 5): the base manifest
# carries no suite-variant data -- there is no `suite_variants`/similar key
# on the manifest schema at all, and none of the real fact-manifest's
# `suite_variants` entries' ids ever appear as a `selected_facts`/
# `payload_entries` canonical_id (variant ids and fact canonical_ids are
# disjoint id spaces by construction, checked directly here for the real
# EPB data).
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_base_manifest_carries_no_suite_variant_data(
    name, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules, epb_arxml_resolver
):
    manifest, _payload = build_package(
        name,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        epb_source_docs,
        epb_rules,
        epb_arxml_resolver,
    )
    assert "suite_variants" not in manifest
    variant_ids = {variant["variant_id"] for variant in epb_manifest.get("suite_variants") or []}
    selected_ids = {fact["canonical_id"] for fact in manifest["selected_facts"]}
    assert selected_ids.isdisjoint(variant_ids)
