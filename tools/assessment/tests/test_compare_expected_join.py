"""The join of the manifest's facts to the entities of the expected projection, and the owning
component as a member of its key.

The join needs two translations no schema states and neither of which is mechanical, and both are
pinned below against the real manifest:

* the manifest's collection token is **not** the projection's collection name -- `component` ->
  `components`, `compu-method` -> `compu_methods`, `data-type` -> `data_types`, `runnable` ->
  `runnables`, and the entirely non-mechanical `timing-event` -> `events`;
* the "source document" side is **not a path**: all ninety-one facts carry the same `source.path`,
  so the discriminator is the `authored`/`extracted` token in `tags`.

Both are knowledge about EPB, so both live in `reference/epb/contract/architecture-join.yaml` and
the comparator reads them as data. Two tests below drive that home: one shows the collection map is
consulted rather than derived, and one shows the tag wins over the `canonical_id`'s own middle
segment, which happens to spell the same word today.
"""

from __future__ import annotations

from collections import Counter

import pytest

from tools.assessment.compare import expected as expected_module
from tools.assessment.tests._expected_join import (
    BLUEPRINT_PORT_COUNT,
    CAPABILITY,
    EMPTY_COLLECTIONS,
    MODELLED_PORT_COUNT,
    _fact,
    _join,
    _projection,
)

# --------------------------------------------------------------------------
# The join: the triple, and the two translations that are not mechanical.
# --------------------------------------------------------------------------


def test_the_collection_token_map_is_consulted_rather_than_derived(join):
    """Five of eight tokens are not the collection's name, and one is not derivable at all.

    `timing-event` -> `events` is the sharp one: the projection's `events` collection carries every
    RTE event, of which a timing event is one kind. A rule that pluralized and swapped `-` for `_`
    would get seven right and this one silently wrong -- and `timing-event/authored/
    Epb_Tick_TimingEvent` is the only fact of its kind, so the silence would be complete.
    """
    assert join.collections["timing-event"] == "events"
    assert join.collections["compu-method"] == "compu_methods"
    assert join.collections["data-type"] == "data_types"
    assert join.collections["component"] == "components"
    assert join.collections["runnable"] == "runnables"
    assert set(join.collections.values()) <= set(EMPTY_COLLECTIONS)


def test_a_short_name_shared_across_collections_resolves_to_each_collections_own_entity(
    projection,
):
    """`data-type/authored/EpbActrDiagRawSt1` and `compu-method/authored/EpbActrDiagRawSt1` are one
    short name in two collections, and a join keyed on the name alone would bind both facts to
    whichever was indexed last."""
    data_type = projection.entities[
        "architecture:arxml-graph-entity:data-type/authored/EpbActrDiagRawSt1"
    ]
    compu_method = projection.entities[
        "architecture:arxml-graph-entity:compu-method/authored/EpbActrDiagRawSt1"
    ]

    assert data_type.collection == "data_types"
    assert data_type.expected_key == "/Epb_ConfigI_Authored/ApplicationDataTypes/EpbActrDiagRawSt1"
    assert compu_method.collection == "compu_methods"
    assert compu_method.expected_key == "/Epb_ConfigI_Authored/CompuMethods/EpbActrDiagRawSt1"


def test_the_authored_component_and_the_extracted_composition_each_bind_their_own_document(
    projection,
):
    """Until contract 4.0.0 `component/authored/Epb` and `component/extracted/Epb` were one short
    name in one collection in two documents -- the pair that proved the *source* member of the
    triple carried weight on real data. The rename of 2026-12-19 (reference/epb/PROVENANCE.md)
    named the authored component `EpbCtrl`, so the real reference no longer shares a short name
    across documents; the rule itself stays pinned by the synthetic test below. Here each
    component still binds its own document's entity, at its own AUTOSAR path.
    """
    authored = projection.entities["architecture:arxml-graph-entity:component/authored/EpbCtrl"]
    assert authored.source == "authored"
    assert authored.expected_key == "/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl"
    assert authored.record["kind"] == "APPLICATION-SW-COMPONENT-TYPE"
    extracted = projection.entities["architecture:arxml-graph-entity:component/extracted/Epb"]
    assert extracted.source == "extracted"
    assert extracted.expected_key == "/Epb_ConfigI/SwComponentTypes/Epb"
    assert extracted.record["kind"] == "COMPOSITION-SW-COMPONENT-TYPE"
    assert authored.expected_key != extracted.expected_key


def test_two_documents_defining_one_short_name_each_bind_their_own(join):
    """Two documents, one short name, each fact binding its own document's entity, isolated from
    the reference so the rule is exercised on its own. The real reference carried such a pair,
    `component/{authored,extracted}/Epb`, until contract 4.0.0; this test is now the rule's only
    proof."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(entities={"ports": {"/A/Shared": {"short_name": "Shared"}}}),
            "extracted": _projection(entities={"ports": {"/B/Shared": {"short_name": "Shared"}}}),
        }
    )
    facts = [
        _fact("architecture:arxml-graph-entity:port/authored/Shared", ["authored"]),
        _fact("architecture:arxml-graph-entity:port/extracted/Shared", ["extracted"]),
    ]

    joined, unjoined, _ = expected_module.join_facts(
        merged, facts, expected_module.build_join_configuration(_join(), capability_id=CAPABILITY)
    )

    assert unjoined == ()
    assert joined[facts[0]["canonical_id"]].expected_key == "/A/Shared"
    assert joined[facts[1]["canonical_id"]].expected_key == "/B/Shared"


def test_the_source_document_is_read_from_the_tag_and_not_from_the_canonical_id(join):
    """All ninety-one facts carry one and the same `source.path`, so the path discriminates
    nothing; the `authored`/`extracted` token in `tags` does.

    Driven with a fact whose `canonical_id` and `tags` deliberately *disagree*, because on the real
    manifest they always agree and a join reading the id's middle segment would pass every other
    test in this file. The tag is the field that states the fact's provenance; the identifier merely
    happens to spell it too.
    """
    merged = expected_module.merge_projections(
        {
            "authored": _projection(entities={"ports": {"/A/Shared": {"short_name": "Shared"}}}),
            "extracted": _projection(entities={"ports": {"/B/Shared": {"short_name": "Shared"}}}),
        }
    )
    misleading = _fact("architecture:arxml-graph-entity:port/authored/Shared", ["extracted"])

    joined, _, _ = expected_module.join_facts(
        merged,
        [misleading],
        expected_module.build_join_configuration(_join(), capability_id=CAPABILITY),
    )

    assert joined[misleading["canonical_id"]].expected_key == "/B/Shared"


def test_every_real_fact_carries_exactly_one_source_tag(manifest, join):
    """The join key needs exactly one: none leaves a fact unattributable, two make the member that
    tells an authored fact from an extracted one ambiguous."""
    facts = expected_module.architecture_facts(manifest, fact_kind=join.fact_kind)
    for fact in facts:
        assert len([tag for tag in fact["tags"] if tag in join.sources]) == 1


def test_a_fact_naming_no_source_document_is_refused(join):
    merged = expected_module.merge_projections({"authored": _projection()})
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.join_facts(
            merged,
            [_fact("architecture:arxml-graph-entity:port/authored/Shared", ["nowhere"])],
            expected_module.build_join_configuration(_join(), capability_id=CAPABILITY),
        )

    assert raised.value.reason == expected_module.REASON_UNKNOWN_SOURCE_TAG


def test_a_collection_token_the_configuration_does_not_map_is_refused(join):
    """A refusal, not an unjoinable fact: silently treating a stale configuration as a coverage
    shortfall would turn a configuration bug into the very condition the exception list exists to
    make deliberate."""
    merged = expected_module.merge_projections({"authored": _projection()})
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.join_facts(
            merged,
            [_fact("architecture:arxml-graph-entity:widget/authored/Shared", ["authored"])],
            expected_module.build_join_configuration(_join(), capability_id=CAPABILITY),
        )

    assert raised.value.reason == expected_module.REASON_UNKNOWN_COLLECTION_TOKEN
    assert "widget" in raised.value.detail


def test_two_entities_sharing_one_join_triple_are_refused():
    """One join key naming two entities means a fact binds to whichever was indexed last, which is
    the same failure last-wins would be one level down. The real reference exhibits none -- checked
    by `test_no_real_join_key_is_ambiguous` -- so this is driven synthetically."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "ports": {
                        "/A/One/Shared": {"short_name": "Shared"},
                        "/A/Two/Shared": {"short_name": "Shared"},
                    }
                }
            )
        }
    )
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module.join_facts(
            merged,
            [_fact("architecture:arxml-graph-entity:port/authored/Shared", ["authored"])],
            expected_module.build_join_configuration(_join(), capability_id=CAPABILITY),
        )

    assert raised.value.reason == expected_module.REASON_AMBIGUOUS_EXPECTED_ENTITY
    assert "ports 'Shared' from source 'authored' names 2 entities" in raised.value.detail
    assert "/A/One/Shared" in raised.value.detail and "/A/Two/Shared" in raised.value.detail


def test_no_real_join_key_is_ambiguous(merged):
    """The property, not the accident: the real reference's join keys are unique once the owning
    component is part of the key for the owned collections. The bare triple is deliberately *not*
    asserted unique -- a reference with two components owning one port name is ordinary AUTOSAR,
    and the remediated reference will be one."""
    keys = [_real_join_key(entity, merged) for entity in merged.entities]
    assert len(keys) == len(set(keys))


def _owner_of(entity, merged):
    """`_owning_component` over the component map `join_facts` builds once per source."""
    components = expected_module._components_by_source(merged).get(entity.source, {})
    return expected_module._owning_component(entity, components)


def _real_join_key(entity, merged):
    owner = _owner_of(entity, merged)
    if entity.collection in expected_module.OWNED_COLLECTIONS:
        return (entity.collection, entity.source, owner, entity.record["short_name"])
    return (entity.collection, entity.source, entity.record["short_name"])


def test_every_real_owned_entity_resolves_its_owning_component(merged):
    """The authored `EpbCtrl` owns its two ports, the runnable and the timing event -- the runnable
    through the internal behavior, which is an entity ancestor but not a component; the extracted
    `Epb`, `Ssm`, `Susp` and `Chassis` types own 14, 10, 1 and 3 ports; and no blueprint has an
    owner at all. These are exactly the values the manifest builder's `owner_component` holds."""
    owners = {
        entity.key: _owner_of(entity, merged)
        for entity in merged.entities
        if entity.collection in expected_module.OWNED_COLLECTIONS
    }
    owned = {key: owner for key, owner in owners.items() if owner is not None}
    authored = {
        key: owner for key, owner in owned.items() if key.startswith("/Epb_ConfigI_Authored/")
    }
    assert authored == {
        "/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl/EpbActrDiagRaw": "EpbCtrl",
        "/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl/EpbSwitchPos": "EpbCtrl",
        "/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl/Epb_InternalBehavior/Epb_Tick": "EpbCtrl",
        "/Epb_ConfigI_Authored/SwComponentTypes/EpbCtrl/Epb_InternalBehavior/Epb_Tick_TimingEvent": (
            "EpbCtrl"
        ),
    }
    extracted = {key: owner for key, owner in owned.items() if key.startswith("/Epb_ConfigI/")}
    assert Counter(extracted.values()) == {"Epb": 14, "Ssm": 10, "Susp": 1, "Chassis": 3}
    assert all(
        key == f"/Epb_ConfigI/SwComponentTypes/{owner}/{key.rsplit('/', 1)[1]}"
        for key, owner in extracted.items()
    )
    assert len(owned) == MODELLED_PORT_COUNT + 2  # plus the runnable and the timing event
    ownerless = [key for key in owners if key not in owned]
    assert len(ownerless) == BLUEPRINT_PORT_COUNT
    assert all(key.startswith("/Epb_ConfigI/PortPrototypeBlueprints/") for key in ownerless)


# --------------------------------------------------------------------------
# The owning component is the fourth member of the key for ports, runnables and events.
# --------------------------------------------------------------------------


def _component(short_name, ports=()):
    return {"short_name": short_name, "kind": "APPLICATION-SW-COMPONENT-TYPE", "ports": list(ports)}


def _port(short_name, owner_key):
    return {"short_name": short_name, "direction": "P", "owner_key": owner_key}


def _two_owners_projection():
    """Two components each owning a port named `Shared` -- ordinary AUTOSAR, and the shape the
    triple could not carry."""
    return _projection(
        entities={
            "components": {
                "/A/One": _component("One", ["/A/One/Shared"]),
                "/A/Two": _component("Two", ["/A/Two/Shared"]),
            },
            "ports": {
                "/A/One/Shared": _port("Shared", "/A/One"),
                "/A/Two/Shared": _port("Shared", "/A/Two"),
            },
        }
    )


def _join_facts(merged, facts, **overrides):
    return expected_module.join_facts(
        merged,
        facts,
        expected_module.build_join_configuration(_join(**overrides), capability_id=CAPABILITY),
    )


def _only(merged, collection):
    (entity,) = [entity for entity in merged.entities if entity.collection == collection]
    return entity


def test_two_components_owning_one_port_name_are_two_entities():
    merged = expected_module.merge_projections({"authored": _two_owners_projection()})
    facts = [
        _fact("architecture:arxml-graph-entity:port/authored/One/Shared", ["authored"]),
        _fact("architecture:arxml-graph-entity:port/authored/Two/Shared", ["authored"]),
    ]

    joined, unjoined, dropped = _join_facts(merged, facts)

    assert unjoined == ()
    assert joined[facts[0]["canonical_id"]].expected_key == "/A/One/Shared"
    assert joined[facts[1]["canonical_id"]].expected_key == "/A/Two/Shared"
    assert dropped == ("/A/One", "/A/Two")


def test_two_same_named_ports_under_one_component_are_refused_naming_the_component():
    """The ambiguity that remains once the owner is in the key: one component stating one port name
    twice. The reader reports that as `duplicate_entities` on a real document; the join refuses it
    the same way it refuses any key naming two entities, and says which component."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {"/A/One": _component("One")},
                    "ports": {
                        "/A/One/Shared": _port("Shared", "/A/One"),
                        "/A/One/Shared~1": _port("Shared", "/A/One"),
                    },
                }
            )
        }
    )
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        _join_facts(
            merged,
            [_fact("architecture:arxml-graph-entity:port/authored/One/Shared", ["authored"])],
        )

    assert raised.value.reason == expected_module.REASON_AMBIGUOUS_EXPECTED_ENTITY
    assert "ports 'Shared' from source 'authored' under component 'One'" in raised.value.detail
    assert "/A/One/Shared" in raised.value.detail and "/A/One/Shared~1" in raised.value.detail


def test_an_ownerless_fact_does_not_bind_a_component_owned_port():
    merged = expected_module.merge_projections({"authored": _two_owners_projection()})

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:port/authored/Shared", ["authored"])]
    )

    assert joined == {}
    assert unjoined == ("architecture:arxml-graph-entity:port/authored/Shared",)


def test_an_owner_qualified_fact_does_not_bind_an_ownerless_port():
    merged = expected_module.merge_projections(
        {"authored": _projection(entities={"ports": {"/A/Shared": {"short_name": "Shared"}}})}
    )

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:port/authored/One/Shared", ["authored"])]
    )

    assert joined == {}
    assert unjoined == ("architecture:arxml-graph-entity:port/authored/One/Shared",)


def test_a_fact_naming_an_owner_no_component_has_is_unjoined():
    merged = expected_module.merge_projections({"authored": _two_owners_projection()})

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:port/authored/Three/Shared", ["authored"])]
    )

    assert joined == {}
    assert unjoined == ("architecture:arxml-graph-entity:port/authored/Three/Shared",)


def test_a_port_under_a_package_only_joins_an_ownerless_id():
    """A `PORT-PROTOTYPE-BLUEPRINT` lives under a package, which is an entity ancestor -- so the
    record carries an `owner_key` -- but not a component. Its id stays unqualified, exactly as the
    fourteen extracted EPB ports' do."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {"/A/One": _component("One")},
                    "ports": {"/B/Blueprints/Shared": _port("Shared", "/B/Blueprints")},
                }
            )
        }
    )

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:port/authored/Shared", ["authored"])]
    )

    assert unjoined == ()
    assert joined["architecture:arxml-graph-entity:port/authored/Shared"].expected_key == (
        "/B/Blueprints/Shared"
    )


def test_the_owner_prefix_is_taken_segment_wise_not_as_a_string_prefix():
    """`/A/Epb` is a string prefix of `/A/EpbX/p` and not a path prefix of it."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {"/A/Epb": _component("Epb")},
                    "ports": {"/A/EpbX/p": _port("p", "/A/EpbX")},
                }
            )
        }
    )

    assert _owner_of(_only(merged, "ports"), merged) is None

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:port/authored/Epb/p", ["authored"])]
    )
    assert joined == {}
    assert unjoined == ("architecture:arxml-graph-entity:port/authored/Epb/p",)


def test_the_owner_is_the_longest_component_prefix():
    """A composition owning an atomic component: the port belongs to the nearer one."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {
                        "/A/Outer": _component("Outer"),
                        "/A/Outer/Inner": _component("Inner"),
                    },
                    "ports": {"/A/Outer/Inner/p": _port("p", "/A/Outer/Inner")},
                }
            )
        }
    )

    assert _owner_of(_only(merged, "ports"), merged) == "Inner"


def test_a_runnable_under_an_internal_behavior_resolves_the_component_as_its_owner():
    """The record's `owner_key` is the internal behavior -- the nearest *entity* ancestor -- and the
    join must not take it for the owner: the manifest's `runnable/authored/EpbCtrl/Epb_Tick` skips that
    level, because the builder's `owner_component` is the component."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {"/A/EpbCtrl": _component("EpbCtrl")},
                    "runnables": {
                        "/A/EpbCtrl/Epb_InternalBehavior/Epb_Tick": {
                            "short_name": "Epb_Tick",
                            "symbol": "Epb_Tick",
                            "owner_key": "/A/EpbCtrl/Epb_InternalBehavior",
                        }
                    },
                }
            )
        }
    )
    assert _owner_of(_only(merged, "runnables"), merged) == "EpbCtrl"

    joined, unjoined, _ = _join_facts(
        merged,
        [_fact("architecture:arxml-graph-entity:runnable/authored/EpbCtrl/Epb_Tick", ["authored"])],
        collections={"port": "ports", "component": "components", "runnable": "runnables"},
    )
    assert unjoined == ()
    assert joined[
        "architecture:arxml-graph-entity:runnable/authored/EpbCtrl/Epb_Tick"
    ].expected_key == ("/A/EpbCtrl/Epb_InternalBehavior/Epb_Tick")


def test_the_owner_is_looked_up_in_the_same_source_only():
    """A component in the other document is not an owner: the key space is per source."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(entities={"components": {"/A/One": _component("One")}}),
            "extracted": _projection(
                entities={"ports": {"/A/One/Shared": _port("Shared", "/A/One")}}
            ),
        }
    )

    assert _owner_of(_only(merged, "ports"), merged) is None


def test_components_and_connectors_keep_the_triple():
    """A component nested under a composition is still keyed without an owner: the manifest mints
    `component/<prov>/<name>`, and the projection carries no owner for a connector at all."""
    merged = expected_module.merge_projections(
        {
            "authored": _projection(
                entities={
                    "components": {
                        "/A/Outer": _component("Outer"),
                        "/A/Outer/Inner": _component("Inner"),
                    }
                }
            )
        }
    )

    joined, unjoined, _ = _join_facts(
        merged, [_fact("architecture:arxml-graph-entity:component/authored/Inner", ["authored"])]
    )

    assert unjoined == ()
    assert joined["architecture:arxml-graph-entity:component/authored/Inner"].expected_key == (
        "/A/Outer/Inner"
    )


@pytest.mark.parametrize(
    ("canonical_id", "expected"),
    [
        (
            "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbSwitchPos",
            ("ports", "EpbCtrl", "EpbSwitchPos"),
        ),
        (
            "architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod",
            ("ports", "Epb", "EpbActrMod"),
        ),
        (
            "architecture:arxml-graph-entity:port/extracted/Ssm/EpbActrMod",
            ("ports", "Ssm", "EpbActrMod"),
        ),
        (
            "architecture:arxml-graph-entity:component/authored/EpbCtrl",
            ("components", None, "EpbCtrl"),
        ),
    ],
)
def test_the_collection_owner_and_short_name_are_read_out_of_the_local_key(canonical_id, expected):
    join = expected_module.build_join_configuration(_join(), capability_id=CAPABILITY)
    assert expected_module._collection_owner_and_short_name(canonical_id, join) == expected


def test_a_local_key_with_more_than_four_segments_is_refused():
    """A `SHORT-NAME` is an AUTOSAR `Identifier` and cannot contain `/`, so a fifth segment is not
    an escaped name: it is a key this module's grammar does not define."""
    join = expected_module.build_join_configuration(_join(), capability_id=CAPABILITY)
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module._collection_owner_and_short_name(
            "architecture:arxml-graph-entity:port/authored/EpbCtrl/Behavior/EpbSwitchPos", join
        )

    assert raised.value.reason == expected_module.REASON_MALFORMED_CANONICAL_ID
    assert "port/authored/EpbCtrl/Behavior/EpbSwitchPos" in raised.value.detail


def test_a_five_segment_fact_is_refused_by_the_join_itself():
    """The refusal observed through `join_facts`, not only through the private parser."""
    merged = expected_module.merge_projections(
        {"authored": _projection(entities={"ports": {"/A/Epb/p": _port("p", "/A/Epb")}})}
    )
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        _join_facts(
            merged, [_fact("architecture:arxml-graph-entity:port/authored/A/Epb/p", ["authored"])]
        )

    assert raised.value.reason == expected_module.REASON_MALFORMED_CANONICAL_ID
    assert "port/authored/A/Epb/p" in raised.value.detail


def test_an_owner_segment_on_a_collection_no_component_owns_is_refused():
    """`component/authored/X/Epb` parses to owner `X`, but components are keyed without an owner,
    so the fact could only ever go unjoined -- a grammar the join does not define is refused by
    name rather than reported as a coverage shortfall."""
    join = expected_module.build_join_configuration(_join(), capability_id=CAPABILITY)
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        expected_module._collection_owner_and_short_name(
            "architecture:arxml-graph-entity:component/authored/X/Epb", join
        )
    assert raised.value.reason == expected_module.REASON_MALFORMED_CANONICAL_ID
    assert "component/authored/X/Epb" in raised.value.detail


def test_an_owner_segment_on_an_ownerless_collection_is_refused_by_the_join_itself():
    """The refusal observed through `join_facts`, not only through the private parser."""
    merged = expected_module.merge_projections(
        {"authored": _projection(entities={"components": {"/A/Epb": _component("Epb")}})}
    )
    with pytest.raises(expected_module.ExpectedProjectionError) as raised:
        _join_facts(
            merged,
            [_fact("architecture:arxml-graph-entity:component/authored/X/Epb", ["authored"])],
        )

    assert raised.value.reason == expected_module.REASON_MALFORMED_CANONICAL_ID
    assert "component/authored/X/Epb" in raised.value.detail
