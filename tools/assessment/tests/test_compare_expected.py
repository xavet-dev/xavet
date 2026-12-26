"""The scope-selected expected projection and its coverage.

This suite is where the plan's *measured* numbers live. They were first established twice,
independently, by two reviewers running M3B-1b's reader over the two committed reference documents,
re-measured after the 2026-08 ARXML remediation, and re-measured again after the 2026-09-06
calibration, which absolutized every reference the two documents carry and added a `Units` package
to the derived subset -- so the unknown-entity count and the repair count moved and the join did
not, which is the calibration's central invariant. They are asserted here rather than described in
prose because the whole point of decision 3 -- re-derive the expected side, never convert it -- is
that its cost stays visible:

* the two documents yield **105 modelled entities**, of which **91** join to the manifest's **91**
  `arxml-graph-entity` facts -- the join is total and the coverage-exception list is empty;
* the **14** modelled entities that join to nothing are the upstream `PORT-PROTOTYPE-BLUEPRINT`s,
  which the reader reads as ownerless, directionless ports and no fact names -- they are ports of
  nothing, and the narrowing drops them beside the unknown entities;
* all **14** connectors read back with their endpoints (eleven assembly connectors with two
  resolving ends, three delegation connectors with a resolving inner end and a `null`-component
  outer end), and every one of the **30** joined ports carries a direction;
* the merged expected projection carries **36** `unknown_entities` (packages, variable data
  prototypes, the authored internal behaviour, the three `SW-COMPONENT-PROTOTYPE`s under the
  `Chassis` composition and -- since the calibration -- the derived `Units` package and its four
  `UNIT`s), and not one of them is a manifest fact.

Before the remediation the shortfall was exactly three (`component/extracted/{Epb,Ssm,Susp}`, which
`Epb_ConfigI.arxml` then stated only as attributes of `<ENDPOINT COMPONENT=".." PORT=".."/>`),
every connector read back with `endpoints: []` and 14 of 16 ports with `direction: null`. A further
change to `reference/epb/arch/*.arxml` fails tests here rather than silently changing what every
comparison is made against.

How a fact finds its entity is tested in `test_compare_expected_join.py`.
"""

from __future__ import annotations

import ast
import json
from collections import Counter

import pytest
import yaml

from tools.assessment import schema as assessment_schema
from tools.assessment.compare import expected as expected_module
from tools.assessment.compare import identity
from tools.assessment.tests import _compare_doubles, _wheel_inventory
from tools.assessment.tests._expected_join import (
    BLUEPRINT_PORT_COUNT,
    CAPABILITY,
    CONTRACT_DIR,
    JOIN_PATH,
    MANIFEST_PATH,
    MODELLED_PORT_COUNT,
    PORT_COUNT,
    REFERENCE_ROOT,
    REPO_ROOT,
    _fact,
    _join,
    _projection,
)
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file, needs_derived_subset

IDENTITY_MAP_PATH = CONTRACT_DIR / "architecture-identity-map.yaml"
MODULE_PATH = REPO_ROOT / "tools/assessment/compare/expected.py"

#: The measured totals, written once. A number spelled at each of its uses is a number a fix updates
#: in three places out of four. Measured after the 2026-08 ARXML remediation and re-measured after
#: the 2026-09-06 calibration: the join's ninety-one did not move, and neither did the manifest they
#: join to.
MANIFEST_FACT_COUNT = 91
JOINED_ENTITY_COUNT = 91

#: Packages, variable data prototypes, the authored internal behaviour, the three
#: `SW-COMPONENT-PROTOTYPE`s under the `Chassis` composition (since the remediation) and, since the
#: calibration, the derived `/Epb_ConfigI/Units` package and its four `UNIT`s: 31 + 1 + 4. The
#: reader models no `units` collection, so the target of every `UNIT-REF` is an unknown entity that
#: resolves -- the ordinary fate of a unit reference, as `consistency`'s docstring says.
UNKNOWN_ENTITY_COUNT = 36
CONNECTOR_COUNT = 14
ASSEMBLY_CONNECTOR_COUNT = 11
DELEGATION_CONNECTOR_COUNT = 3
DROPPED_KEY_COUNT = UNKNOWN_ENTITY_COUNT + BLUEPRINT_PORT_COUNT
MERGED_ENTITY_COUNT = JOINED_ENTITY_COUNT + BLUEPRINT_PORT_COUNT

#: The measured shortfall: none. Every `arxml-graph-entity` fact joins to an entity since the
#: remediation; before it, `component/extracted/{Epb,Ssm,Susp}` were the three exceptions.
MEASURED_SHORTFALL = frozenset()

#: A fact no reference document states, for the two coverage mutants below -- with the measured
#: shortfall empty, `unaccounted == ()` would otherwise hold for a check that returns `()`
#: unconditionally.
SYNTHETIC_SHORTFALL = "architecture:arxml-graph-entity:component/extracted/Ghost"


# --------------------------------------------------------------------------
# The expected projection comes from M3B-1b's reader, over both documents.
# --------------------------------------------------------------------------


def test_the_expected_projection_is_produced_by_the_reader_over_both_documents(
    projection, reference_projections
):
    """Every joined record is, byte for byte, the record the reader produces on its own.

    Compared against a *separately* computed reading rather than against a hand-written expectation:
    the plan's decision 3 is that both sides of a comparison come from one code path, and a test
    that restated the reader's output would be asserting about a copy.
    """
    for entity in projection.entities.values():
        source = reference_projections[entity.source]
        assert entity.expected_key in source["entities"][entity.collection]
        assert entity.record == source["entities"][entity.collection][entity.expected_key]

    contributing = {entity.source for entity in projection.entities.values()}
    assert contributing == set(reference_projections)


#: What this module may reach for on the reader's own modules, **keyed by the alias the module
#: actually binds** -- `X as X_module`, the convention every intra-package import in `compare/`
#: follows and which the `arxml` imports were brought into line with. Keying it on the bare name
#: would make this guard vacuous the day somebody aliased one of them, which is the failure mode it
#: exists to prevent rather than an example of it.
#:
#: None of the three parses anything. `loading_module.LoadError` is a *type*: catching it is how a
#: reference document that cannot be read gets its own named refusal instead of being reported
#: against the candidate. `canonical_module.sorted_defects` opens nothing at all: a pure list helper
#: applying the ordering the reader itself writes, so calling it is what keeps that rule spelled
#: once rather than copied here. `candidate_module.read_projection` is the one door to XML, and it
#: is asserted below to be the only member of its module that is reached. (`read_bounded_bytes` is
#: no longer reached from here at all: the YAML inputs go through `compare/reading.py`, which is the
#: one place in this package that reads a document somebody else may have written.)
PERMITTED_READER_ATTRIBUTES = {
    "loading_module": {"LoadError"},
    "canonical_module": {"sorted_defects"},
    "candidate_module": {"read_projection"},
}


def test_the_module_parses_nothing_itself(join):
    """A source scan: the only reading this module performs is `candidate.read_projection`.

    The scan is over the module's imports and its *uses* rather than over its text, because a
    comment mentioning `ElementTree` is not a parser and a `from xml.etree import ElementTree as
    _et` is. A second reader on the expected side would reintroduce exactly the risk decision 3
    removed: a difference between the two sides that is an artifact of two readings rather than of
    the documents.

    A blanket ban on importing the reader's modules said something *narrower* than it meant and
    something *wider*: narrower, because it left `read_projection` itself as the only checked thing
    and said nothing about what else a permitted module could be asked to do; wider, because it
    banned `canonical.sorted_defects`, which opens nothing -- and that ban is what produced a third
    hand-copied spelling of the defect ordering key. So the rule is stated as it is meant: the
    parsers may not be imported at all, and the two modules that are may only be reached for the
    members named in :data:`PERMITTED_READER_ATTRIBUTES`.
    """
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported.add(f"{node.module}.{alias.name}")

    assert "tools.assessment.arxml.candidate" in imported
    assert not [name for name in imported if name.split(".")[0] == "xml"]
    for forbidden in ("tools.assessment.arxml.entities", "xml.etree.ElementTree"):
        assert forbidden not in imported

    reached = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in PERMITTED_READER_ATTRIBUTES:
                reached.setdefault(node.value.id, set()).add(node.attr)
    for module, attributes in reached.items():
        assert attributes <= PERMITTED_READER_ATTRIBUTES[module], module
    assert reached.get("candidate_module") == {"read_projection"}

    called = {
        f"{node.func.value.id}.{node.func.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
    }
    assert "candidate_module.read_projection" in called


def test_the_parses_nothing_guard_is_not_vacuous():
    """The scan above must really fire, or it exonerates any module at all."""
    planted = ast.parse(
        "loading_module.load_document(path)\ncanonical_module.semantic_projection(graph)\n"
    )
    reached = {}
    for node in ast.walk(planted):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in PERMITTED_READER_ATTRIBUTES:
                reached.setdefault(node.value.id, set()).add(node.attr)

    assert reached == {
        "loading_module": {"load_document"},
        "canonical_module": {"semantic_projection"},
    }
    for module, attributes in reached.items():
        assert not attributes <= PERMITTED_READER_ATTRIBUTES[module]


def test_the_module_docstring_records_why_scope_means_the_capabilitys_fact_kind():
    """The plan asks for this in the docstring, so a test keeps it there.

    All ninety-one architecture facts are `selectable: false`, so reading "the scope the contract
    selects" as the M2 selector's notion would produce an *empty* expected projection -- and a
    comparison against nothing passes. That is a trap worth leaving a sign on.
    """
    docstring = ast.get_docstring(ast.parse(MODULE_PATH.read_text(encoding="utf-8"))) or ""
    assert "selectable: false" in docstring
    assert "layer: architecture" in docstring


# --------------------------------------------------------------------------
# The merge, and its collision policy.
# --------------------------------------------------------------------------


def test_the_merge_carries_every_entity_of_both_documents(merged, reference_projections):
    total = sum(
        len(members)
        for projection in reference_projections.values()
        for members in projection["entities"].values()
    )
    # The merge carries every modelled entity, blueprints included; the narrowing drops them later.
    assert total == MERGED_ENTITY_COUNT
    assert len(merged.entities) == MERGED_ENTITY_COUNT
    assert len(merged.unknown_entities) == UNKNOWN_ENTITY_COUNT


def test_the_real_reference_documents_collide_on_no_key(merged):
    """Non-vacuity for the refusal below: today's two documents *do* merge, because their root
    packages differ. That is exactly why the rule has to be written down -- an invariant that
    happens to hold is one nobody notices breaking."""
    keys = [entity.key for entity in merged.entities + merged.unknown_entities]
    assert len(keys) == len(set(keys))


def test_a_key_two_documents_both_define_is_refused_rather_than_last_wins():
    """Silent last-wins would replace one document's entity with another's at the same identity, and
    every comparison afterwards would be made against a reference nobody authored."""
    record = {"short_name": "Epb", "kind": "ATOMIC-SW-COMPONENT-TYPE", "ports": []}
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.merge_projections(
            {
                "authored": _projection(entities={"components": {"/Pkg/Epb": record}}),
                "extracted": _projection(entities={"components": {"/Pkg/Epb": record}}),
            }
        )

    assert raised.value.reason == expected_module.REASON_EXPECTED_KEY_COLLISION
    assert "/Pkg/Epb" in raised.value.detail
    assert "authored" in raised.value.detail and "extracted" in raised.value.detail


def test_a_key_that_is_an_entity_in_one_document_and_unknown_in_the_other_is_refused():
    """The collision is stated over the whole key space. M3B-1b makes `entities` and
    `unknown_entities` disjoint *within* one document; across two, a key that is a component here
    and an `AR-PACKAGE` there is exactly as ambiguous as two components would be."""
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.merge_projections(
            {
                "authored": _projection(
                    entities={"components": {"/Pkg/Thing": {"short_name": "Thing"}}}
                ),
                "extracted": _projection(
                    unknown={"/Pkg/Thing": {"short_name": "Thing", "tag": "ns|AR-PACKAGE"}}
                ),
            }
        )

    assert raised.value.reason == expected_module.REASON_EXPECTED_KEY_COLLISION


def test_the_merge_is_independent_of_the_order_the_sources_are_handed_over():
    """Two sources, two insertion orders, one value -- because the merge sorts rather than iterating
    whatever dictionary the caller built."""
    first = _projection(entities={"ports": {"/A/One": {"short_name": "One"}}})
    second = _projection(entities={"ports": {"/B/Two": {"short_name": "Two"}}})

    forward = expected_module.merge_projections({"authored": first, "extracted": second})
    backward = expected_module.merge_projections({"extracted": second, "authored": first})

    assert forward == backward


# --------------------------------------------------------------------------
# Scope narrowing.
# --------------------------------------------------------------------------


def test_scope_selection_narrows_to_the_capabilitys_fact_kind(manifest, join):
    facts = expected_module.architecture_facts(manifest, fact_kind=join.fact_kind)

    assert len(facts) == MANIFEST_FACT_COUNT
    assert {fact["fact_kind"] for fact in facts} == {"arxml-graph-entity"}
    assert len(facts) < len(manifest["facts"])


def test_every_selected_fact_is_architecture_layer_and_not_selectable(manifest, join):
    """The finding that makes "scope" mean the capability's fact kind here. Asserted rather than
    only written down, because it is the premise the narrowing rests on: the moment one of these
    facts becomes `selectable: true`, the question of whose notion of scope applies is open again.
    """
    facts = expected_module.architecture_facts(manifest, fact_kind=join.fact_kind)

    assert {fact["layer"] for fact in facts} == {"architecture"}
    assert {fact["selectable"] for fact in facts} == {False}


def test_narrowing_drops_every_unknown_entity_before_a_difference_is_computed(merged, projection):
    """The thirty-six unknown entities -- packages, variable data prototypes, an internal
    behaviour, the three component prototypes, the four units -- are not manifest facts, and each one left in would become a
    `missing-required-entity` finding against **every** candidate ever compared. A clean comparison
    would be impossible, which is a stronger failure than a false finding: the oracle could never
    say "nothing is wrong"."""
    unknown_keys = {entity.key for entity in merged.unknown_entities}

    assert len(unknown_keys) == UNKNOWN_ENTITY_COUNT
    assert not unknown_keys & set(projection.expected_keys)
    assert unknown_keys <= set(projection.dropped_keys)


def test_every_unknown_entitys_tag_survives_the_narrowing(merged, projection):
    """What `diff.accounted_unknown_keys` reads to tell a unit from something else called `Rad`:
    the tags of all the unknown entities, and the four units' among them."""
    assert dict(projection.unknown_tags) == {
        entity.key: entity.record["tag"] for entity in merged.unknown_entities
    }
    units = {key for key, tag in projection.unknown_tags.items() if tag.endswith("|UNIT")}
    assert units == {
        f"/Epb_ConfigI/Units/{name}" for name in ("Rad", "NoUnit", "NwtMtr", "NwtMtrPerSec")
    }


def test_no_dropped_key_is_a_manifest_fact_and_the_drop_is_reported(merged, projection):
    """Narrowing that nobody can see is narrowing nobody can review, so the dropped keys are data.

    On this reference the dropped keys are the unknown entities plus exactly the fourteen
    `PORT-PROTOTYPE-BLUEPRINT`s: upstream's own elements, kept in the subset because the reference
    is a subset of upstream, read as ports by the SUT-neutral reader, and named by no fact because
    they are ports of nothing -- the contract's ports are the `P-/R-PORT-PROTOTYPE`s under the
    component types. Every other modelled entity joins to a fact. That equality is the assertion --
    a modelled entity quietly dropped by the narrowing would be a reference entity the contract
    does not require, which is a fact about the manifest worth noticing rather than absorbing.
    """
    assert len(projection.dropped_keys) == DROPPED_KEY_COUNT
    unknown_keys = {entity.key for entity in merged.unknown_entities}
    modelled_dropped = set(projection.dropped_keys) - unknown_keys
    assert len(modelled_dropped) == BLUEPRINT_PORT_COUNT
    assert all(key.startswith("/Epb_ConfigI/PortPrototypeBlueprints/") for key in modelled_dropped)
    assert unknown_keys <= set(projection.dropped_keys)
    assert len(projection.entities) == JOINED_ENTITY_COUNT
    assert len(merged.entities) == MERGED_ENTITY_COUNT


# --------------------------------------------------------------------------
# Coverage: the frozen exception list.
# --------------------------------------------------------------------------


def test_every_manifest_fact_binds_to_an_expected_entity_or_is_excepted(projection, join):
    """The assertion that keeps decision 3's cost visible. Both halves: nothing unaccounted for, and
    no exception that has quietly stopped being true."""
    unaccounted, obsolete = expected_module.coverage_shortfall(projection, join)

    assert unaccounted == ()
    assert obsolete == ()


def test_the_exception_list_is_empty_and_the_join_is_total(projection, join):
    """Ninety-one of ninety-one. Before the 2026-08 remediation the list named
    `component/extracted/{Epb,Ssm,Susp}`, which `Epb_ConfigI.arxml` then stated only as
    `<ENDPOINT COMPONENT=".." PORT=".."/>` attributes; the remediation derives them as component
    types, so the list shrank to nothing and this test pins that it stays there: a fact that stops
    joining again fails here, not silently."""
    assert frozenset(projection.unjoined_facts) == MEASURED_SHORTFALL == frozenset()
    assert frozenset(join.excepted_canonical_ids) == MEASURED_SHORTFALL
    assert join.coverage_exceptions == ()
    assert len(projection.entities) == MANIFEST_FACT_COUNT


def test_every_manifest_fact_of_the_kind_is_a_joined_entity(projection, manifest, join):
    facts = expected_module.architecture_facts(manifest, fact_kind=join.fact_kind)

    assert set(projection.canonical_ids) == {fact["canonical_id"] for fact in facts}


def test_a_non_empty_exception_list_fails_the_totality_check(projection):
    """The mutant for the test above: an exception list that is *not* empty -- here one naming a
    fact that joins -- is reported as obsolete by the same check, so "the list is empty and the
    join is total" is not satisfied by a check that ignores the list."""
    stale = expected_module.build_join_configuration(
        _join(
            coverage_exceptions=[
                {
                    "canonical_id": "architecture:arxml-graph-entity:component/extracted/Epb",
                    "reason": "a shortfall the remediated reference does not have",
                }
            ]
        ),
        capability_id=CAPABILITY,
    )

    assert frozenset(stale.excepted_canonical_ids) != MEASURED_SHORTFALL
    unaccounted, obsolete = expected_module.coverage_shortfall(projection, stale)
    assert obsolete == ("architecture:arxml-graph-entity:component/extracted/Epb",)
    assert unaccounted == ()


def test_an_exception_without_a_reason_is_refused():
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.build_join_configuration(
            _join(coverage_exceptions=[{"canonical_id": "a:b:c"}]), capability_id=CAPABILITY
        )

    assert raised.value.reason == expected_module.REASON_JOIN_MALFORMED


def test_a_fact_excepted_twice_is_refused():
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.build_join_configuration(
            _join(
                coverage_exceptions=[
                    {"canonical_id": "a:b:c", "reason": "one"},
                    {"canonical_id": "a:b:c", "reason": "another"},
                ]
            ),
            capability_id=CAPABILITY,
        )

    assert raised.value.reason == expected_module.REASON_JOIN_MALFORMED


@pytest.fixture(scope="module")
def shortfall_projection(join, manifest):
    """The real derivation over the real manifest plus one synthetic fact no document states --
    the shortfall the remediated reference no longer has, seeded so the coverage check has
    something to notice."""
    built_file(DERIVED_SUBSET)
    seeded = dict(manifest)
    seeded["facts"] = list(manifest["facts"]) + [_fact(SYNTHETIC_SHORTFALL, ["extracted"])]
    projection = expected_module.derive_expected_projection(
        join=join, manifest=seeded, reference_root=REFERENCE_ROOT
    )
    assert projection.unjoined_facts == (SYNTHETIC_SHORTFALL,)
    assert len(projection.entities) == JOINED_ENTITY_COUNT
    return projection


def test_the_coverage_check_notices_a_shortfall_that_is_not_excepted(shortfall_projection):
    """Non-vacuity, driven by mutation: with the measured shortfall empty, `unaccounted == ()`
    over the real projection would hold for a check that returned `()` unconditionally. So the
    shortfall is synthetic -- one fact that joins to nothing, against the committed (empty)
    exception list -- and the check must report exactly it."""
    barren = expected_module.build_join_configuration(
        _join(coverage_exceptions=[]), capability_id=CAPABILITY
    )
    unaccounted, obsolete = expected_module.coverage_shortfall(shortfall_projection, barren)

    assert unaccounted == (SYNTHETIC_SHORTFALL,)
    assert obsolete == ()


def test_an_excepted_synthetic_shortfall_is_accounted_for(shortfall_projection):
    """And the same shortfall, named in the list, is neither unaccounted nor obsolete -- the list
    does what it is for."""
    excepting = expected_module.build_join_configuration(
        _join(
            coverage_exceptions=[
                {"canonical_id": SYNTHETIC_SHORTFALL, "reason": "no document states this one"}
            ]
        ),
        capability_id=CAPABILITY,
    )
    unaccounted, obsolete = expected_module.coverage_shortfall(shortfall_projection, excepting)

    assert unaccounted == ()
    assert obsolete == ()


def test_the_coverage_check_notices_an_exception_that_has_stopped_being_true(shortfall_projection):
    """The other half. A one-sided assertion is one a stale exception passes forever -- and a
    remediated reference produces exactly this: the fact now joins, and the committed reason
    describes a shortfall that no longer exists. Both halves at once, over the seeded projection,
    so neither can mask the other."""
    stale = expected_module.build_join_configuration(
        _join(
            coverage_exceptions=[
                {
                    "canonical_id": "architecture:arxml-graph-entity:component/authored/EpbCtrl",
                    "reason": "a shortfall this reference does not have",
                }
            ]
        ),
        capability_id=CAPABILITY,
    )
    unaccounted, obsolete = expected_module.coverage_shortfall(shortfall_projection, stale)

    assert obsolete == ("architecture:arxml-graph-entity:component/authored/EpbCtrl",)
    assert unaccounted == (SYNTHETIC_SHORTFALL,)


# --------------------------------------------------------------------------
# What the reference exercises since the remediation, pinned so a regression shows up as a failure.
# --------------------------------------------------------------------------


def test_every_assembly_connector_reads_back_with_two_resolving_endpoints(merged, projection):
    """Eleven `ASSEMBLY-SW-CONNECTOR`s, each with a `PROVIDER-IREF` and a `REQUESTER-IREF` whose
    component and port both resolve to entities the projection carries -- so connector-endpoint
    comparison is live on this reference, not empty against empty. The component an endpoint names
    is the `SW-COMPONENT-PROTOTYPE` under `Chassis`, which the reader lists as an unknown entity;
    the port is the type's own `P-/R-PORT-PROTOTYPE`, which is a joined entity."""
    connectors = [entity for entity in merged.entities if entity.collection == "connectors"]
    assembly = [c for c in connectors if c.record["kind"] == "ASSEMBLY-SW-CONNECTOR"]
    unknown_keys = {entity.key for entity in merged.unknown_entities}
    expected_keys = set(projection.expected_keys)

    assert len(connectors) == CONNECTOR_COUNT
    assert len(assembly) == ASSEMBLY_CONNECTOR_COUNT
    for connector in assembly:
        endpoints = connector.record["endpoints"]
        assert len(endpoints) == 2, connector.key
        assert {endpoint["role"] for endpoint in endpoints} == {"PROVIDER-IREF", "REQUESTER-IREF"}
        for endpoint in endpoints:
            assert endpoint["component_key"] in unknown_keys, connector.key
            assert endpoint["port_key"] in expected_keys, connector.key


def test_every_delegation_connector_reads_back_with_an_inner_endpoint_and_a_null_component_outer_end(
    merged, projection
):
    """Three `DELEGATION-SW-CONNECTOR`s: the inner end resolves like an assembly end, the outer
    end is the composition's own port with a `null` component -- the schema gives `OUTER-PORT-REF`
    only a `DEST`, no `CONTEXT-COMPONENT-REF`, so the reader has no component to name, whereas the
    reference-internal loader records `Chassis` there. The asymmetry is by design (see
    `arch/COVERAGE.md`); this pins the reader's half of it."""
    connectors = [entity for entity in merged.entities if entity.collection == "connectors"]
    delegation = [c for c in connectors if c.record["kind"] == "DELEGATION-SW-CONNECTOR"]
    unknown_keys = {entity.key for entity in merged.unknown_entities}
    expected_keys = set(projection.expected_keys)

    assert len(delegation) == DELEGATION_CONNECTOR_COUNT
    for connector in delegation:
        endpoints = connector.record["endpoints"]
        assert len(endpoints) == 2, connector.key
        inner = [e for e in endpoints if e["component_key"] is not None]
        outer = [e for e in endpoints if e["component_key"] is None]
        assert len(inner) == len(outer) == 1, connector.key
        assert inner[0]["component_key"] in unknown_keys
        assert inner[0]["port_key"] in expected_keys
        assert outer[0]["port_key"].startswith("/Epb_ConfigI/SwComponentTypes/Chassis/")
        assert outer[0]["port_key"] in expected_keys


def test_every_joined_port_carries_a_direction(merged, projection):
    """All thirty ports the contract names are `P-/R-PORT-PROTOTYPE`s, so every one carries a
    direction from its element tag and a wrong-direction difference is exercisable on all of them.
    The fourteen ports without a direction are exactly the upstream `PORT-PROTOTYPE-BLUEPRINT`s,
    which the narrowing drops (see the dropped-keys test) -- no joined port is directionless."""
    ports = [entity for entity in merged.entities if entity.collection == "ports"]
    directionless = [port for port in ports if port.record["direction"] is None]
    joined_ports = [
        entity for entity in projection.entities.values() if entity.collection == "ports"
    ]

    assert len(ports) == PORT_COUNT
    assert len(joined_ports) == MODELLED_PORT_COUNT
    assert all(entity.record["direction"] in {"P", "R"} for entity in joined_ports)
    assert Counter(entity.record["direction"] for entity in joined_ports) == {"P": 13, "R": 17}
    assert len(directionless) == BLUEPRINT_PORT_COUNT
    assert all(
        port.key.startswith("/Epb_ConfigI/PortPrototypeBlueprints/") for port in directionless
    )
    assert not {port.key for port in directionless} & set(projection.expected_keys)


# --------------------------------------------------------------------------
# Determinism, and the inherited defects.
# --------------------------------------------------------------------------


#: How many repairs M3B-1b's reader has to make to read this reference at all, measured: none,
#: since the 2026-09-06 calibration. Before it the count was fifty-six, every one
#: `reference-escaped`, because `Epb_ConfigI.arxml` and `Epb_ConfigI_authored.arxml` both wrote
#: their `*-REF`s relative to a `BASE` neither document declared; the calibration absolutized every
#: one of them, and a reference that resolves as written is one the reader has nothing to repair.
#: Kept as a pin rather than dropped, because zero is the claim the calibration makes about this
#: reference's bytes, and a repair creeping back into either document should fail here rather than
#: vanish into a count.
REFERENCE_DEFECT_COUNT = 0


# --------------------------------------------------------------------------
# --------------------------------------------------------------------------


def _canonical(projection):
    return json.dumps(
        {
            "entities": {
                canonical_id: [entity.collection, entity.expected_key, entity.source, entity.record]
                for canonical_id, entity in sorted(projection.entities.items())
            },
            "defects": list(projection.defects),
            "unjoined_facts": list(projection.unjoined_facts),
            "dropped_keys": list(projection.dropped_keys),
            "unknown_tags": dict(projection.unknown_tags),
        },
        sort_keys=True,
    )


@needs_derived_subset
def test_two_derivations_over_one_reference_produce_identical_bytes(join, manifest):
    """The property `read` already holds and a re-run of an assessment needs. No clock, no
    environment, no filesystem ordering enters the derivation."""
    first = expected_module.derive_expected_projection(
        join=join, manifest=manifest, reference_root=REFERENCE_ROOT
    )
    second = expected_module.derive_expected_projection(
        join=join, manifest=manifest, reference_root=REFERENCE_ROOT
    )

    assert _canonical(first) == _canonical(second)


def test_the_expected_projection_inherits_the_references_own_defects(
    projection, reference_projections
):
    """`defects` is the one piece of the reader's own bookkeeping that is not provenance, and this
    test is its consumer: nothing in production reads the *expected* side's defects, deliberately,
    because a repair the reference needed is not a defect of the candidate and reporting it as
    `candidate-repair` would put this project's bookkeeping into an assessment of somebody else's
    document. What the field is for is exactly this -- making it reviewable whether the expected
    side is a repaired reading of the reference or a literal one.

    Since the 2026-09-06 calibration it is a literal one, and that is the assertion: **the
    reference now needs no repair.** Each document reads with an empty `defects` block, so the
    inherited set is empty and `REFERENCE_DEFECT_COUNT` is zero -- asserted per document and not
    only on the merge, because a union of two lists is empty whenever both are and the claim is
    about each document's bytes. Before the calibration the same test pinned fifty-six
    `reference-escaped` repairs, one per relative `*-REF`.

    Zero is the easiest number to assert vacuously -- a merge that dropped `defects` on the floor
    would pass it -- so the second half drives the inheritance on a synthetic pair: one repair
    reported by both documents and a second by one of them yield a merged projection carrying
    exactly those two, deduplicated and sorted, because concatenating two sorted lists is not
    sorted and one repair reported by both documents is one departure from the reference's bytes
    rather than two.
    """
    for source, read in sorted(reference_projections.items()):
        assert read["defects"] == [], f"the {source} document needed a repair to be read at all"
    assert len(projection.defects) == REFERENCE_DEFECT_COUNT == 0
    assert projection.defects == ()

    # The inheritance, exercised where the reference no longer exercises it.
    shared = {"defect": "reference-escaped", "key": "/Pkg/Epb", "field": "type_key", "raw": "Ag1"}
    alone = {"defect": "reference-escaped", "key": "/Pkg/Ag1", "field": "unit_key", "raw": "Rad"}
    merged = expected_module.merge_projections(
        {
            "extracted": _projection(defects=[shared, alone]),
            "authored": _projection(defects=[shared]),
        }
    )

    assert list(merged.defects) == [alone, shared]


def test_the_expected_projection_cannot_be_written_through(projection):
    """A derived input one consumer can edit is an input two consumers can disagree about."""
    with pytest.raises(TypeError):
        projection.entities["architecture:arxml-graph-entity:component/authored/EpbCtrl"] = None


# --------------------------------------------------------------------------
# The generated identity map.
# --------------------------------------------------------------------------


def test_the_committed_identity_map_equals_what_the_join_produces(projection):
    """Byte-for-byte, the drift test `epb_manifest_builder`'s own generated artifact carries.

    A hand-authored ninety-one-entry map would be a second spelling of the join, free to drift
    from it while both stayed committed and with nothing to keep the two honest. Regenerate with the
    module's own two functions if this fails -- and read the diff first, because a change here is a
    change to what every comparison is made against.
    """
    rendered = expected_module.render_identity_map(
        expected_module.identity_map_document(projection)
    )

    assert IDENTITY_MAP_PATH.read_text(encoding="utf-8") == rendered


@needs_derived_subset
def test_the_regeneration_entry_point_reproduces_the_committed_map(tmp_path, capsys):
    """The committed file says `GENERATED -- do not edit by hand` and names a command; this is that
    command, run.

    Without it the drift test above is a trap: a remediation of the reference leaves whoever did it
    with a failing byte comparison and nothing that produces the new bytes. `fact-manifest.yaml`
    carries a `Regenerate with:` block for exactly this reason and this file now does too.
    """
    out = tmp_path / "architecture-identity-map.yaml"
    code = expected_module._regenerate(
        [
            "--join",
            str(JOIN_PATH),
            "--manifest",
            str(MANIFEST_PATH),
            "--reference-root",
            str(REFERENCE_ROOT),
            "--out",
            str(out),
            "--capability",
            CAPABILITY,
        ]
    )

    assert code == 0
    assert out.read_text(encoding="utf-8") == IDENTITY_MAP_PATH.read_text(encoding="utf-8")
    # It reports the coverage statement rather than refusing on it: regenerating is how a
    # *remediated* reference gets its new map, and a remediation is what turns an exception obsolete.
    printed = capsys.readouterr().out
    assert f"{JOINED_ENTITY_COUNT} entries" in printed
    assert "unaccounted" not in printed and "obsolete" not in printed


def test_the_committed_identity_map_validates_against_the_committed_schema():
    document = yaml.safe_load(IDENTITY_MAP_PATH.read_text(encoding="utf-8"))
    result = assessment_schema.validate_data(
        document, identity.IDENTITY_MAP_SCHEMA_NAME, source_label=str(IDENTITY_MAP_PATH)
    )

    assert result.ok, [str(issue) for issue in result.issues]


def test_the_committed_identity_map_loads_through_task_2s_loader(manifest):
    """The generated artifact is a real input to the real loader, not merely a schema-valid file:
    every `canonical_id` it carries is a fact this contract's manifest carries, and no candidate key
    is bound twice."""
    loaded = identity.read_identity_map(IDENTITY_MAP_PATH, capability_id=CAPABILITY)

    assert len(loaded.entries) == JOINED_ENTITY_COUNT
    assert identity.unmapped_canonical_ids(loaded, manifest) == ()
    assert len(loaded.candidate_keys) == JOINED_ENTITY_COUNT


def test_the_generated_map_binds_the_contract_the_join_names(projection, join):
    document = expected_module.identity_map_document(projection)

    assert document["reference_id"] == join.reference_id
    assert document["reference_version"] == join.reference_version
    assert document["capability_id"] == join.capability_id
    assert set(document["entries"]) == set(projection.canonical_ids)


def test_rendering_is_a_function_of_the_document_alone(projection):
    document = expected_module.identity_map_document(projection)

    assert expected_module.render_identity_map(document) == expected_module.render_identity_map(
        dict(reversed(list(document.items())))
    )


# --------------------------------------------------------------------------
# The join configuration: refusals, and the reference inventory.
# --------------------------------------------------------------------------


def test_the_committed_join_names_the_reference_and_capability_it_serves(join):
    assert join.reference_id == "epb"
    # 3.0.0: the remediation retired the fourteen ownerless extracted port ids (M1b decision 2);
    # 4.0.0: the rename retired the authored component's ids under `Epb` for `EpbCtrl`. Moves
    # with reference-project-contract.yaml `version` and the builder's `version`.
    assert join.reference_version == "4.0.0"
    assert join.capability_id == CAPABILITY
    assert join.fact_kind == "arxml-graph-entity"
    assert set(join.sources) == {"authored", "extracted"}


@pytest.mark.parametrize(
    "source", ["authored", pytest.param("extracted", marks=needs_derived_subset)]
)
def test_the_committed_join_names_documents_that_exist(join, source):
    assert (REFERENCE_ROOT / join.sources[source]).is_file()


def test_the_join_refuses_a_configuration_authored_for_another_capability():
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(JOIN_PATH, capability_id="symbol-table-diff")

    assert raised.value.reason == expected_module.REASON_CAPABILITY_MISMATCH


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema_version": "2"},
        {"reference_id": ""},
        {"fact_kind": None},
        {"collections": {}},
        {"sources": {}},
        {"collections": {"port": 3}},
        {"coverage_exceptions": "none"},
    ],
)
def test_a_malformed_configuration_is_refused_by_name(overrides):
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.build_join_configuration(_join(**overrides), capability_id=CAPABILITY)

    assert raised.value.reason == expected_module.REASON_JOIN_MALFORMED


def test_a_configuration_that_is_not_a_mapping_is_refused():
    for document in ([], "collections", None, 3):
        with pytest.raises(expected_module.ExpectedProjectionError) as raised:
            expected_module.build_join_configuration(document, capability_id=CAPABILITY)
        assert raised.value.reason == expected_module.REASON_JOIN_NOT_A_MAPPING


def test_an_unreadable_configuration_is_refused_by_name(tmp_path):
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(tmp_path / "absent.yaml", capability_id=CAPABILITY)

    assert raised.value.reason == expected_module.REASON_JOIN_UNREADABLE


def test_a_configuration_that_is_not_yaml_is_refused(tmp_path):
    path = tmp_path / "broken.yaml"
    path.write_text("collections: [unclosed\n", encoding="utf-8")

    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(path, capability_id=CAPABILITY)

    assert raised.value.reason == expected_module.REASON_JOIN_NOT_YAML


def test_a_configuration_nested_past_the_recursion_limit_is_refused(tmp_path):
    """`RecursionError`, not a `YAMLError` -- and this reader's contract is
    `ExpectedProjectionError` and nothing else. A join configuration is reference material, and
    reference material travels into evidence bundles, so it is read under the same rule the map and
    the policy are."""
    path = tmp_path / "deep.yaml"
    path.write_text(_compare_doubles.NESTED_PAST_THE_RECURSION_LIMIT, encoding="utf-8")

    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(path, capability_id=CAPABILITY)

    assert raised.value.reason == expected_module.REASON_JOIN_NOT_YAML


def test_a_configuration_built_out_of_yaml_aliases_is_refused(tmp_path):
    """The join configuration is the one input whose checks are hand-written rather than schema-run,
    so it was never the *expensive* case -- and it is refused all the same.

    That is deliberate: "this input happens not to reach a tree walk today" is a property of
    `_read_join`'s current implementation, not a bound, and the day a committed schema is written
    for the join file it would silently stop holding. The refusal lives in the shared reader, so
    every input this package reads has it whether or not it currently needs it.
    """
    path = tmp_path / "aliases.yaml"
    path.write_text(_compare_doubles.ALIAS_FAN_OUT_BOMB, encoding="utf-8")

    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(path, capability_id=CAPABILITY)

    assert raised.value.reason == expected_module.REASON_JOIN_NOT_YAML


def test_reading_a_configuration_never_executes_its_content(tmp_path):
    """A join configuration is reference material today, and reference material travels
    into evidence bundles. `safe_load`, like every other loader in this package."""
    path = tmp_path / "hostile.yaml"
    path.write_text("!!python/object/apply:os.system ['true']\n", encoding="utf-8")

    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.read_join_configuration(path, capability_id=CAPABILITY)

    assert raised.value.reason in {
        expected_module.REASON_JOIN_NOT_YAML,
        expected_module.REASON_JOIN_NOT_A_MAPPING,
    }


def test_a_manifest_that_is_not_one_is_refused():
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.architecture_facts({"reference_id": "epb"}, fact_kind="arxml-graph-entity")

    assert raised.value.reason == expected_module.REASON_MANIFEST_NOT_A_MANIFEST


def test_every_refusal_reason_is_in_the_closed_set_and_every_member_is_declared():
    """The closed-set-pinned-against-its-code pattern, both directions: a reason the class would
    accept but nothing declares is a member nobody can see, and one nothing declares is one a caller
    cannot switch on."""
    assert (
        expected_module.ExpectedProjectionError.REFUSAL_REASONS
        == expected_module.EXPECTED_PROJECTION_REFUSAL_REASONS
    )
    declared = {
        value
        for name, value in vars(expected_module).items()
        if name.startswith("REASON_") and isinstance(value, str)
    }
    assert declared == set(expected_module.EXPECTED_PROJECTION_REFUSAL_REASONS)


def test_an_unknown_refusal_reason_cannot_be_carried():
    with pytest.raises(ValueError):
        raise expected_module.ExpectedProjectionError("join-smells-wrong", "invented on the spot")


def test_a_configuration_that_violates_nothing_loads_cleanly():
    """The counterpart every refusal above needs: a loader that raised on everything would satisfy
    each of them and be useless."""
    loaded = expected_module.build_join_configuration(_join(), capability_id=CAPABILITY)

    assert loaded.reference_id == "widget"
    assert loaded.coverage_exceptions == ()


def test_the_reference_contract_directory_holds_exactly_the_four_declared_documents():
    """The reference inventory. `reference/` is deliberately **not** distribution content -- it is
    named in no `package-data` glob and in no wheel inventory -- so the inventory that keeps a stray
    or a missing contract document visible is this one.

    Task 3 adds two: the authored join configuration and the map generated from it.
    """
    assert sorted(path.name for path in CONTRACT_DIR.glob("*.yaml")) == [
        "architecture-identity-map.yaml",
        "architecture-join.yaml",
        "fact-manifest.yaml",
        "reference-project-contract.yaml",
    ]


# --------------------------------------------------------------------------
# Packaging.
# --------------------------------------------------------------------------


def test_the_module_is_declared_in_the_delta_sets():
    """A module in the package and in neither set travels in no wheel; one in a set and not on disk
    makes the packaging guard assert about a file nobody ships."""
    assert "tools/assessment/compare/expected.py" in _wheel_inventory.REQUIRED_MODULES
    assert "tools/assessment/compare/expected.py" in _wheel_inventory.EXPECTED_COMPARE_MODULES
