"""Tests for `tools/harness/epb_manifest_builder.py` (Part B).

Covers, per the plan's Task 3 checklist:

* exact per-collection counts pinned to the granularity table (Technical
  Details), against the real, current `reference/epb` content -- never "at
  least one";
* two facts per test vector with disjoint selector sets, every selector
  resolving strictly under RFC 6901, and the expectation fact depending on
  its stimulus;
* all eight ARXML entity kinds present as selectable input facts;
* expected-graph/symbols/traceability facts as `expected-output` with
  `dependencies` into their input counterparts;
* one `suite_variants[]` entry per source `variants[]` entry across
  normal/negative/mutation, every `related_facts` entry resolved;
* canonical-id grammar holds for every id, collisions raise a build error,
  ids are unique, `dependencies` all resolve, every `content_digest`
  recomputes correctly, deterministic sort, schema validity, and the
  drift test (committed file byte-equals a fresh `build()`).
"""

from __future__ import annotations

import copy
import io
import re
from pathlib import Path

import pytest
import yaml

from tools.assessment import schema as assessment_schema
from tools.harness import arxml as harness_arxml
from tools.harness import epb_manifest_builder as builder
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
MANIFEST_PATH = REFERENCE_PATH / "contract" / "fact-manifest.yaml"


@pytest.fixture(scope="module")
def manifest() -> dict:
    built_file(DERIVED_SUBSET)
    return builder.build(REFERENCE_PATH)


@pytest.fixture(scope="module")
def facts_by_id(manifest) -> dict:
    return {f["canonical_id"]: f for f in manifest["facts"]}


# --------------------------------------------------------------------------
# Exact per-collection counts (granularity table)
# --------------------------------------------------------------------------


def _count(manifest, layer, fact_kind, fact_role=None):
    return sum(
        1
        for f in manifest["facts"]
        if f["layer"] == layer
        and f["fact_kind"] == fact_kind
        and (fact_role is None or f["fact_role"] == fact_role)
    )


def test_requirements_count(manifest):
    assert _count(manifest, "requirements", "requirement") == 6


def test_behavior_state_and_transition_counts(manifest):
    assert _count(manifest, "behavior", "behavior-state") == 4
    assert _count(manifest, "behavior", "behavior-transition") == 5


def test_behavior_policy_count_is_exactly_three(manifest):
    # tick_model, transient_states, fault_recovery -- the plan's granularity
    # table names exactly these three ("tick model, transient, fault-freeze").
    policy_facts = [
        f
        for f in manifest["facts"]
        if f["layer"] == "behavior" and f["fact_kind"] == "behavior-policy"
    ]
    assert len(policy_facts) == 3
    local_keys = {f["canonical_id"].split(":")[-1] for f in policy_facts}
    assert local_keys == {"tick_model", "transient_states", "fault_recovery"}


def test_contracts_count(manifest):
    assert _count(manifest, "implementation", "contract") == 14


def test_canonical_traceability_count(manifest):
    assert _count(manifest, "traceability", "trace-link", "input") == 18


def test_expected_traceability_count(manifest):
    assert _count(manifest, "traceability", "trace-link", "expected-output") == 18


def test_test_vector_fact_counts(manifest):
    assert _count(manifest, "verification", "vector-stimulus", "input") == 15
    assert _count(manifest, "verification", "vector-expectation", "expected-output") == 15


def test_arxml_input_fact_counts_match_the_loaded_graph(manifest):
    from tools.harness import arxml as arxml_module

    graph = arxml_module.load_canonical_graph(
        REFERENCE_PATH / "arch" / "Epb_ConfigI.arxml",
        REFERENCE_PATH / "arch" / "Epb_ConfigI_authored.arxml",
    )
    # Measured after the 2026-08 ARXML remediation: Epb/Ssm/Susp/Chassis extracted + Epb
    # authored; 14 + 10 + 1 + 3 extracted ports + 2 authored.
    assert _count(manifest, "architecture", "component", "input") == len(graph.components) == 5
    assert _count(manifest, "architecture", "port", "input") == len(graph.ports) == 30
    assert _count(manifest, "architecture", "interface", "input") == len(graph.interfaces) == 16
    assert _count(manifest, "architecture", "data-type", "input") == len(graph.data_types) == 12
    assert (
        _count(manifest, "architecture", "compu-method", "input") == len(graph.compu_methods) == 12
    )
    assert _count(manifest, "architecture", "connector", "input") == len(graph.connectors) == 14
    assert _count(manifest, "architecture", "runnable", "input") == len(graph.runnables) == 1
    assert _count(manifest, "architecture", "timing-event", "input") == len(graph.events) == 1


def test_expected_arxml_graph_entity_count_matches_input_total(manifest):
    # expected_arxml_graph.yaml projects the SAME graph -- one arxml-graph-entity
    # expected-output fact per ARXML input fact (91 total, measured).
    input_total = sum(
        _count(manifest, "architecture", k, "input")
        for k in (
            "component",
            "port",
            "interface",
            "data-type",
            "compu-method",
            "connector",
            "runnable",
            "timing-event",
        )
    )
    assert input_total == 91
    assert _count(manifest, "architecture", "arxml-graph-entity", "expected-output") == 91


def test_expected_symbols_count(manifest):
    assert _count(manifest, "implementation", "symbol", "expected-output") == 2


def test_total_fact_count(manifest):
    assert len(manifest["facts"]) == 282


def test_suite_variant_count_matches_source_variants(manifest):
    total_source_variants = 0
    for suite_class in ("normal", "negative", "mutation"):
        with (REFERENCE_PATH / "suite" / suite_class / "manifest.yaml").open(
            encoding="utf-8"
        ) as fh:
            doc = yaml.safe_load(fh)
        total_source_variants += len(doc["variants"])
    assert total_source_variants == 6
    assert len(manifest["suite_variants"]) == 6


# --------------------------------------------------------------------------
# Test-vector facts: disjoint selectors, strict resolution, dependency chain
# --------------------------------------------------------------------------


def test_vector_stimulus_and_expectation_selectors_are_disjoint(facts_by_id):
    with (REFERENCE_PATH / "canonical" / "test_vectors.yaml").open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)

    for i, vector in enumerate(doc["vectors"]):
        vector_id = vector["id"]
        ticks = vector["ticks"]
        stimulus = facts_by_id[f"verification:vector-stimulus:{vector_id}/stimulus"]
        expectation = facts_by_id[f"verification:vector-expectation:{vector_id}/expected"]

        expected_stimulus_selectors = [f"/vectors/{i}/ticks/{k}/inputs" for k in range(len(ticks))]
        expected_expectation_selectors = []
        for k in range(len(ticks)):
            expected_expectation_selectors.append(f"/vectors/{i}/ticks/{k}/state")
            expected_expectation_selectors.append(f"/vectors/{i}/ticks/{k}/outputs")

        assert stimulus["source"]["selectors"] == expected_stimulus_selectors
        assert expectation["source"]["selectors"] == expected_expectation_selectors
        assert set(stimulus["source"]["selectors"]).isdisjoint(
            set(expectation["source"]["selectors"])
        )

        # Every selector resolves strictly under RFC 6901 against the source.
        for selector in stimulus["source"]["selectors"] + expectation["source"]["selectors"]:
            builder.resolve_json_pointer(doc, selector)

        assert expectation["dependencies"] == [stimulus["canonical_id"]]


def test_no_wildcard_ever_appears_in_a_vector_selector(manifest):
    for fact in manifest["facts"]:
        if fact["fact_kind"] in ("vector-stimulus", "vector-expectation"):
            for selector in fact["source"]["selectors"]:
                assert "*" not in selector
                assert selector.startswith("/")


# --------------------------------------------------------------------------
# ARXML facts: all eight kinds present, selectable, matched by expected-output
# --------------------------------------------------------------------------


_ARXML_KINDS = (
    "component",
    "port",
    "interface",
    "data-type",
    "compu-method",
    "connector",
    "runnable",
    "timing-event",
)


def test_all_eight_arxml_kinds_present_as_selectable_input_facts(manifest):
    present_kinds = {
        f["fact_kind"]
        for f in manifest["facts"]
        if f["layer"] == "architecture" and f["fact_kind"] != "arxml-graph-entity"
    }
    assert present_kinds == set(_ARXML_KINDS)
    for f in manifest["facts"]:
        if f["layer"] == "architecture" and f["fact_kind"] in _ARXML_KINDS:
            assert f["fact_role"] == "input"
            assert f["selectable"] is True


def test_expected_arxml_graph_entities_depend_on_matching_input_fact(manifest, facts_by_id):
    for fact in manifest["facts"]:
        if fact["fact_kind"] != "arxml-graph-entity":
            continue
        assert len(fact["dependencies"]) == 1
        dependency_id = fact["dependencies"][0]
        assert dependency_id in facts_by_id
        dependency = facts_by_id[dependency_id]
        assert dependency["fact_role"] == "input"
        assert dependency["layer"] == "architecture"


def test_expected_symbols_depend_on_matching_contracts(facts_by_id):
    epb_tick = facts_by_id["implementation:symbol:Epb_Tick"]
    epb_init = facts_by_id["implementation:symbol:Epb_Init"]
    assert len(epb_tick["dependencies"]) == 13  # 14 contracts total, 1 is Epb_Init's
    assert epb_init["dependencies"] == ["implementation:contract:epb_init"]
    for dep in epb_tick["dependencies"]:
        assert dep in facts_by_id
        assert facts_by_id[dep]["fact_role"] == "input"


def test_expected_symbols_facts_raises_for_symbol_with_no_matching_contract():
    # A typo'd/renamed expected symbol that no longer matches any contracts.yaml `symbol`
    # must fail the build, never silently produce a fact with empty `dependencies` --
    # otherwise the required contract linkage is lost without any check catching it.
    doc = {"symbols": [{"symbol": "Nonexistent_Symbol"}]}
    contracts_doc = {"contracts": [{"id": "epb_init", "symbol": "Epb_Init"}]}
    with pytest.raises(builder.ManifestBuildError, match="Nonexistent_Symbol"):
        builder._expected_symbols_facts(doc, contracts_doc, "expected/expected_symbols.yaml")


def test_expected_traceability_depends_on_canonical_trace_link(facts_by_id):
    canonical = facts_by_id["traceability:trace-link:TRC-EPB-001"]
    expected = facts_by_id["traceability:trace-link:TRC-EPB-001/expected"]
    assert canonical["fact_role"] == "input"
    assert expected["fact_role"] == "expected-output"
    assert expected["dependencies"] == [canonical["canonical_id"]]


# --------------------------------------------------------------------------
# Suite variants: related_facts resolve
# --------------------------------------------------------------------------


def test_every_suite_variant_related_facts_resolves(manifest, facts_by_id):
    for variant in manifest["suite_variants"]:
        for related in variant["related_facts"]:
            assert related in facts_by_id


def test_suite_variant_input_class_and_expected_outcome(manifest):
    by_id = {v["variant_id"]: v for v in manifest["suite_variants"]}
    assert by_id["normal_baseline"]["input_class"] == "normal"
    assert by_id["normal_baseline"]["expected_outcome"] == "semantic-equivalence"
    assert by_id["neg_out_of_enum_brkreqtyp1"]["input_class"] == "negative"
    assert by_id["neg_out_of_enum_brkreqtyp1"]["expected_outcome"] == "controlled-rejection"
    assert by_id["mut_flipped_expected_port_direction"]["input_class"] == "mutation"
    assert by_id["mut_flipped_expected_port_direction"]["expected_outcome"] == "defect-detected"


# --------------------------------------------------------------------------
# Canonical-id grammar, uniqueness, dependency resolution
# --------------------------------------------------------------------------


def test_every_canonical_id_matches_the_grammar(manifest):
    for fact in manifest["facts"]:
        builder.check_canonical_id_grammar(fact["canonical_id"])
        _layer, _kind, local_key = fact["canonical_id"].split(":", 2)
        assert ":" not in local_key


def test_all_canonical_ids_unique(manifest):
    ids = [f["canonical_id"] for f in manifest["facts"]]
    assert len(ids) == len(set(ids))


@needs_derived_subset
def test_collision_raises_build_error(monkeypatch):
    # Force two facts to share a canonical_id by feeding a doctored
    # requirements doc with a duplicate id.
    real_load_yaml = builder._load_yaml

    def _patched(path):
        doc = real_load_yaml(path)
        if path.name == "requirements.yaml":
            doc = copy.deepcopy(doc)
            doc["requirements"].append(copy.deepcopy(doc["requirements"][0]))
        return doc

    monkeypatch.setattr(builder, "_load_yaml", _patched)
    with pytest.raises(builder.ManifestBuildError, match="duplicate canonical_id"):
        builder.build(REFERENCE_PATH)


def test_all_dependencies_resolve(manifest):
    ids = {f["canonical_id"] for f in manifest["facts"]}
    for fact in manifest["facts"]:
        for dep in fact.get("dependencies", []):
            assert dep in ids


@needs_derived_subset
def test_dangling_dependency_raises_build_error(monkeypatch):
    real_expected_symbols = builder._expected_symbols_facts

    def _patched(doc, contracts_doc, path):
        facts = real_expected_symbols(doc, contracts_doc, path)
        facts[0]["dependencies"] = ["implementation:contract:totally-invented"]
        return facts

    monkeypatch.setattr(builder, "_expected_symbols_facts", _patched)
    with pytest.raises(builder.ManifestBuildError, match="dangling dependency"):
        builder.build(REFERENCE_PATH)


@needs_derived_subset
def test_undeclared_related_facts_variant_raises_build_error(monkeypatch):
    original = dict(builder._VARIANT_RELATED_FACTS)
    monkeypatch.setattr(builder, "_VARIANT_RELATED_FACTS", {})
    try:
        with pytest.raises(builder.ManifestBuildError, match="no declared"):
            builder.build(REFERENCE_PATH)
    finally:
        builder._VARIANT_RELATED_FACTS.update(original)


@needs_derived_subset
def test_dangling_related_facts_raises_build_error_from_build(monkeypatch):
    # Forces build() itself (via _check_related_facts_resolve) to raise for a dangling
    # related_facts entry -- distinct from manifest_conformance.check's own coverage of the same
    # condition, since manifest_conformance is a different module never invoked by build().
    original = dict(builder._VARIANT_RELATED_FACTS)
    patched = dict(original)
    patched["normal_baseline"] = ["architecture:component:totally-invented"]
    monkeypatch.setattr(builder, "_VARIANT_RELATED_FACTS", patched)
    with pytest.raises(builder.ManifestBuildError, match="dangling"):
        builder.build(REFERENCE_PATH)


@needs_derived_subset
def test_duplicate_variant_id_across_suite_classes_raises_build_error(monkeypatch):
    real_load_yaml = builder._load_yaml

    def _patched(path):
        doc = real_load_yaml(path)
        if path.name == "manifest.yaml" and path.parent.name == "negative":
            doc = copy.deepcopy(doc)
            # Collide with "normal_baseline", a real variant id from the normal suite class.
            doc["variants"][0]["id"] = "normal_baseline"
        return doc

    monkeypatch.setattr(builder, "_load_yaml", _patched)
    original = dict(builder._VARIANT_RELATED_FACTS)
    patched_related = dict(original)
    patched_related["normal_baseline"] = []
    monkeypatch.setattr(builder, "_VARIANT_RELATED_FACTS", patched_related)
    with pytest.raises(builder.ManifestBuildError, match="duplicate variant_id"):
        builder.build(REFERENCE_PATH)


# --------------------------------------------------------------------------
# Content digest correctness
# --------------------------------------------------------------------------


def test_content_digest_recomputes_correctly_for_requirement_facts(manifest):
    with (REFERENCE_PATH / "canonical" / "requirements.yaml").open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)

    for i, requirement in enumerate(doc["requirements"]):
        fact_id = f"requirements:requirement:{requirement['id']}"
        fact = next(f for f in manifest["facts"] if f["canonical_id"] == fact_id)
        selector = f"/requirements/{i}"
        assert fact["source"]["selectors"] == [selector]
        node = builder.resolve_json_pointer(doc, selector)
        assert fact["content_digest"] == builder.compute_content_digest([node])


def test_content_digest_changes_if_source_content_changes(manifest):
    with (REFERENCE_PATH / "canonical" / "requirements.yaml").open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    original = builder.compute_content_digest([doc["requirements"][0]])
    mutated = copy.deepcopy(doc["requirements"][0])
    mutated["statement"] = mutated["statement"] + " MUTATED"
    mutated_digest = builder.compute_content_digest([mutated])
    assert original != mutated_digest


def test_content_digest_format(manifest):
    for fact in manifest["facts"]:
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", fact["content_digest"])


# --------------------------------------------------------------------------
# Deterministic sort, schema validity, drift
# --------------------------------------------------------------------------


def test_facts_are_sorted_by_canonical_id(manifest):
    ids = [f["canonical_id"] for f in manifest["facts"]]
    assert ids == sorted(ids)


def test_suite_variants_are_sorted_by_variant_id(manifest):
    ids = [v["variant_id"] for v in manifest["suite_variants"]]
    assert ids == sorted(ids)


@needs_derived_subset
def test_build_is_deterministic_across_repeated_calls():
    first = builder.build(REFERENCE_PATH)
    second = builder.build(REFERENCE_PATH)
    assert first == second


def test_built_manifest_validates_against_schema(manifest):
    result = assessment_schema.validate_data(
        manifest, "reference-fact-manifest", source_label="<test build>"
    )
    assert result.ok, result.format_report()


@needs_derived_subset
def test_committed_manifest_matches_a_fresh_build():
    """Drift test: the committed `reference/epb/contract/fact-manifest.yaml`
    must byte-equal a fresh `build()` -- the generated-artifact pattern
    (`GENERATED -- do not hand-edit`)."""
    assert MANIFEST_PATH.is_file(), f"missing committed manifest: {MANIFEST_PATH}"

    fresh = builder.build(REFERENCE_PATH)
    buf = io.StringIO()
    buf.write(builder._MANIFEST_HEADER)
    yaml.safe_dump(fresh, buf, sort_keys=False, default_flow_style=False)
    fresh_bytes = buf.getvalue().encode("utf-8")

    committed_bytes = MANIFEST_PATH.read_bytes()
    assert fresh_bytes == committed_bytes


def test_committed_manifest_validates_against_schema():
    with MANIFEST_PATH.open(encoding="utf-8") as fh:
        committed = yaml.safe_load(fh)
    result = assessment_schema.validate_data(
        committed, "reference-fact-manifest", source_label=str(MANIFEST_PATH)
    )
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# resolve_json_pointer: strict-resolution failure modes
# --------------------------------------------------------------------------


def test_resolve_json_pointer_missing_key_raises():
    with pytest.raises(builder.ManifestBuildError, match="not found"):
        builder.resolve_json_pointer({"a": 1}, "/b")


def test_resolve_json_pointer_out_of_range_index_raises():
    with pytest.raises(builder.ManifestBuildError, match="out of range"):
        builder.resolve_json_pointer({"a": [1, 2]}, "/a/5")


def test_resolve_json_pointer_non_integer_index_raises():
    with pytest.raises(builder.ManifestBuildError, match="non-integer index"):
        builder.resolve_json_pointer({"a": [1, 2]}, "/a/x")


def test_resolve_json_pointer_descend_into_leaf_raises():
    with pytest.raises(builder.ManifestBuildError, match="leaf value"):
        builder.resolve_json_pointer({"a": 1}, "/a/b")


def test_resolve_json_pointer_requires_leading_slash():
    with pytest.raises(builder.ManifestBuildError, match="RFC 6901"):
        builder.resolve_json_pointer({"a": 1}, "a")


def test_resolve_json_pointer_resolves_nested_path():
    doc = {"vectors": [{"ticks": [{"inputs": {"x": 1}}]}]}
    assert builder.resolve_json_pointer(doc, "/vectors/0/ticks/0/inputs") == {"x": 1}


def test_resolve_json_pointer_decodes_rfc6901_escape_sequences():
    # ~1 decodes to "/" and ~0 decodes to "~" -- a key containing either character must be
    # reachable through its escaped pointer segment.
    doc = {"a/b": 1, "c~d": 2}
    assert builder.resolve_json_pointer(doc, "/a~1b") == 1
    assert builder.resolve_json_pointer(doc, "/c~0d") == 2


def test_resolve_json_pointer_rejects_invalid_escape_sequence():
    # Only "~0" and "~1" are defined RFC 6901 escapes -- "~2" (and any other "~<x>") must
    # fail closed, never be silently treated as a literal "~2".
    with pytest.raises(builder.ManifestBuildError, match="invalid RFC 6901 escape"):
        builder.resolve_json_pointer({"a~2b": 1}, "/a~2b")


def test_resolve_json_pointer_rejects_leading_zero_array_index():
    # RFC 6901 section 4: an array index must be "0" or a digit sequence not starting with
    # "0" -- "/01" is not a valid canonical index and must fail closed, never be silently
    # coerced to index 1.
    with pytest.raises(builder.ManifestBuildError, match="leading zero"):
        builder.resolve_json_pointer({"a": [1, 2]}, "/a/01")


def test_resolve_json_pointer_accepts_bare_zero_array_index():
    # "0" itself is a valid, canonical index and must not be rejected by the leading-zero check.
    assert builder.resolve_json_pointer({"a": [1, 2]}, "/a/0") == 1


# --------------------------------------------------------------------------
# _stringify_transformation: unknown suite transformation kind
# --------------------------------------------------------------------------


def test_stringify_transformation_raises_for_unknown_kind():
    with pytest.raises(builder.ManifestBuildError, match="unknown suite transformation kind"):
        builder._stringify_transformation({"kind": "not-a-real-kind"})


# --------------------------------------------------------------------------
# Owner-qualified entity identity
# --------------------------------------------------------------------------


def _port(name, owner=None, provenance="authored", direction="P"):
    kind = "PORT-PROTOTYPE-BLUEPRINT" if owner is None else f"{direction}-PORT-PROTOTYPE"
    return harness_arxml.Port(
        name=name,
        provenance=provenance,
        kind=kind,
        direction=direction,
        direction_source=None,
        interface_name="I",
        owner_component=owner,
    )


def _two_owner_graph():
    return harness_arxml.CanonicalGraph(
        components=[
            harness_arxml.Component(
                name="A", provenance="authored", ports=["Out"], kind="ATOMIC-SW-COMPONENT-TYPE"
            ),
            harness_arxml.Component(
                name="B", provenance="authored", ports=["Out"], kind="ATOMIC-SW-COMPONENT-TYPE"
            ),
        ],
        ports=[_port("Out", owner="A"), _port("Out", owner="B", direction="R")],
        runnables=[
            harness_arxml.Runnable(
                name="Tick", symbol="Tick", owner_component="A", provenance="authored"
            )
        ],
        events=[
            harness_arxml.Event(
                name="Tick_Ev",
                kind="TIMING-EVENT",
                runnable_ref="Tick",
                period="0.01",
                owner_component="A",
                provenance="authored",
            )
        ],
    )


def _ids(facts):
    return [f["canonical_id"] for f in facts]


def test_two_owners_with_same_named_ports_build_without_collision():
    facts = builder._arxml_input_facts(_two_owner_graph())
    builder._check_unique_canonical_ids(facts)  # must not raise
    assert "architecture:port:authored/A/Out" in _ids(facts)
    assert "architecture:port:authored/B/Out" in _ids(facts)
    assert "architecture:port:authored/Out" not in _ids(facts)


def test_selector_short_name_path_equals_local_key_minus_provenance():
    for fact in builder._arxml_input_facts(_two_owner_graph()):
        local_key = fact["canonical_id"].split(":", 2)[2]
        provenance, short_name_path = local_key.split("/", 1)
        assert provenance == "authored"
        (selector,) = fact["source"]["selectors"]
        assert selector.split("/", 1)[1] == short_name_path


def test_runnable_and_event_ids_are_owner_qualified():
    ids = _ids(builder._arxml_input_facts(_two_owner_graph()))
    assert "architecture:runnable:authored/A/Tick" in ids
    assert "architecture:timing-event:authored/A/Tick_Ev" in ids


def test_a_port_without_an_owner_is_refused_not_given_a_bare_name_id():
    # Every port id is owner-qualified (`<owner>/<name>`) since contract 3.0.0; no committed
    # port is ownerless (see the committed-manifest tests below), and a synthetic one gets no
    # bare-name id -- it is refused, like a kind-less component.
    graph = harness_arxml.CanonicalGraph(ports=[_port("EpbActrMod", provenance="extracted")])
    with pytest.raises(
        builder.ManifestBuildError, match="extracted/EpbActrMod has no owning component"
    ):
        builder._arxml_input_facts(graph)


def test_extracted_epb_port_ids_are_owner_qualified():
    graph = harness_arxml.CanonicalGraph(
        ports=[
            _port("EpbActrMod", provenance="extracted", owner="Epb"),
            _port("EpbActrMod", provenance="extracted", owner="Ssm", direction="R"),
        ]
    )
    facts = builder._arxml_input_facts(graph)
    builder._check_unique_canonical_ids(facts)
    assert _ids(facts) == [
        "architecture:port:extracted/Epb/EpbActrMod",
        "architecture:port:extracted/Ssm/EpbActrMod",
    ]
    assert [f["source"]["selectors"] for f in facts] == [
        ["P-PORT-PROTOTYPE/Epb/EpbActrMod"],
        ["R-PORT-PROTOTYPE/Ssm/EpbActrMod"],
    ]


def test_a_component_without_a_kind_is_refused_not_given_a_synthetic_locator():
    graph = harness_arxml.CanonicalGraph(
        components=[harness_arxml.Component(name="Ghost", provenance="extracted", ports=[])]
    )
    with pytest.raises(builder.ManifestBuildError, match="extracted/Ghost has no kind"):
        builder._arxml_input_facts(graph)


def test_a_component_with_a_kind_uses_that_tag_as_its_locator():
    graph = harness_arxml.CanonicalGraph(
        components=[
            harness_arxml.Component(
                name="Chassis", provenance="extracted", kind="COMPOSITION-SW-COMPONENT-TYPE"
            )
        ]
    )
    (fact,) = builder._arxml_input_facts(graph)
    assert fact["source"]["selectors"] == ["COMPOSITION-SW-COMPONENT-TYPE/Chassis"]


def test_expected_graph_entity_depends_on_the_owner_qualified_input_id():
    doc = {
        "ports": [
            {"name": "Out", "provenance": "authored", "owner_component": "A", "direction": "P"},
            {
                "name": "EpbActrMod",
                "provenance": "extracted",
                "owner_component": "Epb",
                "direction": "P",
            },
        ],
        "runnables": [{"name": "Tick", "provenance": "authored", "owner_component": "A"}],
    }
    facts = {
        f["canonical_id"]: f for f in builder._expected_arxml_graph_facts(doc, "expected/x.yaml")
    }
    assert facts["architecture:arxml-graph-entity:port/authored/A/Out"]["dependencies"] == [
        "architecture:port:authored/A/Out"
    ]
    assert facts["architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod"][
        "dependencies"
    ] == ["architecture:port:extracted/Epb/EpbActrMod"]
    assert facts["architecture:arxml-graph-entity:runnable/authored/A/Tick"]["dependencies"] == [
        "architecture:runnable:authored/A/Tick"
    ]


def test_same_named_ports_under_one_owner_collide():
    graph = harness_arxml.CanonicalGraph(
        ports=[_port("Out", owner="A"), _port("Out", owner="A", direction="R")]
    )
    with pytest.raises(builder.ManifestBuildError, match="duplicate canonical_id"):
        builder._check_unique_canonical_ids(builder._arxml_input_facts(graph))


def test_real_manifest_owned_ids_are_owner_qualified(facts_by_id):
    assert "architecture:port:authored/EpbCtrl/EpbSwitchPos" in facts_by_id
    assert "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbSwitchPos" in facts_by_id
    assert "architecture:runnable:authored/EpbCtrl/Epb_Tick" in facts_by_id
    assert "architecture:timing-event:authored/EpbCtrl/Epb_Tick_TimingEvent" in facts_by_id
    assert "architecture:port:authored/EpbSwitchPos" not in facts_by_id
    # 4.0.0: the authored component is EpbCtrl; its 3.0.0 ids under Epb are retired.
    assert "architecture:component:authored/EpbCtrl" in facts_by_id
    assert "architecture:component:authored/Epb" not in facts_by_id
    assert "architecture:port:authored/Epb/EpbSwitchPos" not in facts_by_id
    # 3.0.0: the extracted Epb type owns its 14 ports; the 2.0.0 blueprint id is retired.
    assert "architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod" in facts_by_id
    assert "architecture:port:extracted/Epb/EpbActrMod" in facts_by_id
    assert "architecture:arxml-graph-entity:port/extracted/EpbActrMod" not in facts_by_id
    assert "architecture:port:extracted/EpbActrMod" not in facts_by_id


def test_manifest_version_is_4_0_0(manifest):
    # M1b decision 2: an identity change retires the old id under a manifest version bump.
    # 2.0.0 retired the four ownerless authored ids; 3.0.0 retired the 14 ownerless extracted
    # blueprint port ids; 4.0.0 retired the authored component's ids under `Epb` for `EpbCtrl`
    # (reference/epb/PROVENANCE.md, "Rename (2026-12-19)").
    assert manifest["version"] == "4.0.0"


# --------------------------------------------------------------------------
# The committed manifest carries the one local_key rule (owner-qualified
# entity identity, Task 6): read from the committed bytes, not a fresh build,
# so a hand edit that slipped past the drift test is caught here too.
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def committed_manifest() -> dict:
    with MANIFEST_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def expected_graph_doc() -> dict:
    with (REFERENCE_PATH / "expected" / "expected_arxml_graph.yaml").open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _local_key(canonical_id):
    return canonical_id.split(":", 2)[2]


def test_committed_manifest_has_no_ownerless_authored_port_id(committed_manifest):
    """Every `port/authored/...` id names its owning component: the authored document states
    its ports under a component, never as a blueprint, so an id of the retired shape
    `port/authored/<name>` (three segments) would be a 1.0.0 leftover."""
    authored_port_keys = [
        _local_key(fact["canonical_id"])
        for fact in committed_manifest["facts"]
        if fact["fact_kind"] == "arxml-graph-entity"
        and _local_key(fact["canonical_id"]).startswith("port/authored/")
    ]
    assert authored_port_keys, "the committed manifest carries no authored port at all"
    ownerless = [key for key in authored_port_keys if len(key.split("/")) != 4]
    assert ownerless == []
    for key in authored_port_keys:
        _kind, _provenance, owner, _name = key.split("/")
        assert owner == "EpbCtrl"


def test_every_owned_entity_in_the_committed_manifest_is_owner_qualified(
    committed_manifest, expected_graph_doc
):
    """Every expected-graph row with an `owner_component` has an `arxml-graph-entity` id whose
    short-name path is `<owner>/<name>`, and every row without one keeps `<name>` -- the rule
    is applied to exactly the owned entities, not to more and not to fewer."""
    committed_ids = {fact["canonical_id"] for fact in committed_manifest["facts"]}
    owned = 0
    for list_key, kind in builder._ARXML_KIND_MAP.items():
        for row in expected_graph_doc.get(list_key, []):
            owner = row.get("owner_component")
            path = f"{owner}/{row['name']}" if owner else row["name"]
            owned += bool(owner)
            expected_id = f"architecture:arxml-graph-entity:{kind}/{row['provenance']}/{path}"
            assert expected_id in committed_ids, expected_id
    assert owned == 32  # 30 ports (28 extracted + 2 authored), one runnable, one timing event


def test_every_port_in_the_committed_manifest_is_owner_qualified(committed_manifest):
    """Since the remediation every port of both files is a `P-/R-PORT-PROTOTYPE` under a
    `*-SW-COMPONENT-TYPE`: no `port/<provenance>/<name>` (three-segment, ownerless) id may
    remain, and the extracted owners are exactly the four component types of the subset."""
    owners = set()
    port_keys = [
        _local_key(fact["canonical_id"])
        for fact in committed_manifest["facts"]
        if fact["fact_kind"] == "arxml-graph-entity"
        and _local_key(fact["canonical_id"]).startswith("port/")
    ]
    assert len(port_keys) == 30
    for key in port_keys:
        parts = key.split("/")
        assert len(parts) == 4, key
        owners.add((parts[1], parts[2]))
    assert owners == {
        ("extracted", "Epb"),
        ("extracted", "Ssm"),
        ("extracted", "Susp"),
        ("extracted", "Chassis"),
        ("authored", "EpbCtrl"),
    }


def test_every_owned_entity_selector_path_equals_its_id_short_name_path(committed_manifest):
    """For every ARXML `input` fact the selector is `<ELEMENT-TAG>/<short-name path>` and the
    local key is `<provenance>/<short-name path>`: the id and the selector carry the same path,
    owner segment included, so an owned entity's id cannot silently drop its owner while its
    selector keeps it (the 1.0.0 defect)."""
    arxml_kinds = set(builder._ARXML_KIND_MAP.values())
    checked = owned = 0
    for fact in committed_manifest["facts"]:
        if fact["fact_kind"] not in arxml_kinds or fact["fact_role"] != "input":
            continue
        _provenance, short_name_path = _local_key(fact["canonical_id"]).split("/", 1)
        (selector,) = fact["source"]["selectors"]
        _tag, selector_path = selector.split("/", 1)
        assert selector_path == short_name_path, fact["canonical_id"]
        checked += 1
        owned += "/" in short_name_path
    assert checked > 0
    assert owned == 32
