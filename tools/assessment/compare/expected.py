"""The scope-selected expected projection, re-derived rather than converted (Task 3 of
`docs/plans/completed/20260821-m3b2a-architecture-graph-comparator.md`).

A comparison needs *something to compare against*, and this module produces it. Not by loading a
committed expectation, and not by converting one: the reference's own architecture documents are run
through **M3B-1b's reader** -- the same `arxml/candidate.py` the candidate side goes through -- and
the resulting projections are merged, joined to the contract's fact manifest and narrowed to the
facts the capability compares. Nothing here parses XML, and that is the point: if both sides of a
comparison are produced by one code path, a difference between them cannot be an artifact of two
different readings of one file format.

**What "the scope the contract selects" means here.** The capability declares a fact kind, and this
module narrows the manifest to it. It is worth writing down why that is the whole of the narrowing:
every one of the ninety-one `arxml-graph-entity` facts the EPB manifest carries is
`layer: architecture` and `selectable: false`, so the M2 selector -- which narrows a manifest by
*selectable* scope -- has nothing to narrow here. Reading "scope" as the selector's notion would
have produced an empty expected projection and a comparison that trivially passes.

**Three identifier spaces meet, and the join between two of them is derived here.** The candidate
key comes from the SUT's document, the expected key from a reference document read by the same
reader, and the `canonical_id` from the fact manifest. `identity.py` holds the *authored* binding
(`canonical_id` -> candidate key). This module derives the other one (`canonical_id` -> expected
key), and the derivation is not a string rewrite: a `canonical_id`'s local key is
`<collection-token>/<source-tag>/[<owning-component>/]<short-name>`, `data-type/.../EpbActrDiagRawSt1`
and `compu-method/.../EpbActrDiagRawSt1` share a short name **across collections**,
a short name may recur **across files** (the EPB reference's `component/authored/Epb` and
`component/extracted/Epb` did until contract 4.0.0 renamed the authored one `EpbCtrl`), and two
components may each own a port of one name **within one file**. So the join key is the triple
`(collection, source document, short name)` for components and connectors and the 4-tuple
`(collection, source document, owning component, short name)` for the collections a component owns
(:data:`OWNED_COLLECTIONS` -- ports, runnables, events), and none of its members can be dropped.

**And none of what that key needs is knowledge this package may hold.** Which word a manifest
uses for a collection, which tag names which document, and which facts a reference cannot currently
supply are all statements about *one* reference. They arrive as an already-loaded join
configuration -- `reference/epb/contract/architecture-join.yaml` for EPB -- exactly as
`identity.py` takes its manifest as an already-loaded document. A module that opened a reference
file itself would be holding the knowledge of where a reference lives, and Task 9's source scan
would have nothing to find.

**Narrowing happens here, before any difference is computed.** The merged reference projection
carries thirty-six `unknown_entities` -- packages, variable data prototypes, an internal
behaviour, the three component prototypes, the four units -- and not one of them is a manifest fact. Left in,
each would become a `missing-required-entity` finding against every candidate ever compared, and a
clean comparison
would be impossible. Dropping them is therefore not an optimization; it is what makes the oracle
able to say "nothing is wrong". The dropped keys are *reported* rather than discarded
(:attr:`ExpectedProjection.dropped_keys`), because a narrowing nobody can see is a narrowing nobody
can review.

**What the reference cannot supply is a committed list, never an absorbed loss.** The join
configuration's `coverage_exceptions` names each fact this reference's documents do not yield and
why; :func:`coverage_shortfall` computes the real shortfall and the suite asserts the two are equal.
A future remediation of the reference then *shrinks a committed list* and fails a test, rather than
silently changing what every comparison is made against.

**`defects` is inherited, not dropped -- and it is not a source of findings.** The expected
projection carries the reader's own departures from the *reference's* bytes, and on EPB there are
none since the 2026-09-06 calibration
(`docs/plans/completed/20260906-m3c0-oracle-calibration-on-the-reference.md`): before it there were fifty-six,
every one `reference-escaped`, because both documents wrote their `*-REF`s relative to a `BASE`
neither declared, and the calibration absolutized every one. The field is still worth being able
to see, because it is what says whether the expected side is a *repaired* reading of the reference
or a literal one, and the suite pins the count -- zero -- so a repair creeping back into either
document, or a reader that starts repairing what it did not, is noticed rather than absorbed. What
it is deliberately **not** is a
`candidate-repair` finding: the oracle emits those from the candidate's own `defects`, and reporting
the reference's repairs alongside them would put this project's bookkeeping in an assessment of
somebody else's document. Both sides are read by one reader, so the repair is applied identically on
each and the comparison stays sound.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence, Union

import yaml

from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.arxml import canonical as canonical_module
from tools.assessment.arxml import loading as loading_module
from tools.assessment.compare import identity as identity_module
from tools.assessment.compare import reading

#: The collection tag an unmodelled entity carries once it leaves this module. The projection keeps
#: unknown entities in a block of their own rather than in a collection; the comparison needs one
#: word for "which collection is this in", and `unknown` is the member M3B-1b's occurrence-tag set
#: already committed. Expected-side unknown entities are dropped by narrowing and never reach a
#: difference -- this constant exists so the *candidate* side, which does keep them, spells the tag
#: the same way.
UNKNOWN_COLLECTION = "unknown"

#: The projection collections whose members a software component owns, and whose join key therefore
#: carries the owning component's short name as its fourth member. In AUTOSAR a `SHORT-NAME` is
#: unique only within its parent, so two components each owning a port of one name is ordinary;
#: the manifest builder mints those ids owner-qualified (`port/authored/EpbCtrl/EpbSwitchPos`), and the
#: join reads the owner back the same way. Components and connectors keep the bare triple: the
#: manifest never qualifies a component, and the projection carries no owner for a connector at all
#: -- two compositions each declaring one connector name would still be ambiguous, which is a
#: recorded limitation awaiting a reader change, not a case this module can resolve.
OWNED_COLLECTIONS = frozenset(("ports", "runnables", "events"))

#: The collection whose records are the owners.
COMPONENTS_COLLECTION = "components"

#: The reasons a join configuration, or a derivation driven by one, is refused. Closed, and in
#: XAVET's own vocabulary rather than a library's, exactly as `identity.IDENTITY_MAP_REFUSAL_REASONS`
#: is. A refusal says no honest expected projection can be produced at all; a *condition* the
#: derivation reports about a usable configuration -- an unbound fact, a narrowed-away entity -- is
#: never one of these.
REASON_JOIN_UNREADABLE = "join-unreadable"
REASON_JOIN_NOT_YAML = "join-not-yaml"
REASON_JOIN_NOT_A_MAPPING = "join-not-a-mapping"
REASON_JOIN_MALFORMED = "join-malformed"
#: Aliased from `identity.py` rather than spelled again: the identity map, the join and the
#: per-test policy all refuse the same condition, and one string cannot drift from itself.
REASON_CAPABILITY_MISMATCH = identity_module.REASON_CAPABILITY_MISMATCH
REASON_EXPECTED_KEY_COLLISION = "expected-key-collision"
REASON_AMBIGUOUS_EXPECTED_ENTITY = "ambiguous-expected-entity"
REASON_UNKNOWN_COLLECTION_TOKEN = "unknown-collection-token"
REASON_UNKNOWN_SOURCE_TAG = "unknown-source-tag"
#: A fact's local key has a shape the join grammar does not define -- more than the four
#: `<collection>/<provenance>/<owner>/<name>` segments. A `SHORT-NAME` is an AUTOSAR `Identifier`
#: and cannot contain `/`, so a fifth segment is never an escaped name; it is an id this module
#: cannot honestly read a key out of, and guessing would bind the fact to the wrong entity.
REASON_MALFORMED_CANONICAL_ID = "malformed-canonical-id"
REASON_MANIFEST_NOT_A_MANIFEST = identity_module.REASON_MANIFEST_NOT_A_MANIFEST

#: One of the reference's own architecture documents could not be read by the reader. Its own
#: reason rather than a bare `loading.LoadError`, because that exception reaches the command
#: surface as `arxml-document-unreadable` *located at the candidate* -- so a deleted or oversized
#: reference document was reported as a failure to read the document the operator named, which is
#: the one document that was fine.
REASON_REFERENCE_UNREADABLE = "reference-unreadable"

#: The closed set, as one object, for the reason `identity.py` publishes its own: a reason absent
#: from it is not a reason this module may produce, and :class:`ExpectedProjectionError` refuses to
#: carry one.
EXPECTED_PROJECTION_REFUSAL_REASONS = frozenset(
    (
        REASON_JOIN_UNREADABLE,
        REASON_JOIN_NOT_YAML,
        REASON_JOIN_NOT_A_MAPPING,
        REASON_JOIN_MALFORMED,
        REASON_CAPABILITY_MISMATCH,
        REASON_EXPECTED_KEY_COLLISION,
        REASON_AMBIGUOUS_EXPECTED_ENTITY,
        REASON_UNKNOWN_COLLECTION_TOKEN,
        REASON_UNKNOWN_SOURCE_TAG,
        REASON_MALFORMED_CANONICAL_ID,
        REASON_MANIFEST_NOT_A_MANIFEST,
        REASON_REFERENCE_UNREADABLE,
    )
)

#: The join configuration's own version. `const`-style rather than a range, for the reason every
#: other `schema_version` in this tree is one: a second version is a second document shape, and a
#: loader that accepted both would be two loaders sharing one name.
JOIN_SCHEMA_VERSION = "1"


class ExpectedProjectionError(Exception):
    """A named, complete refusal to derive an expected projection.

    Carries one `reason` from :data:`EXPECTED_PROJECTION_REFUSAL_REASONS` and a `detail` in this
    project's own words. One class rather than a hierarchy, for the reason
    :class:`identity.IdentityMapError` is one: every caller does the same thing with it, and a
    caller that must tell one cause from another matches on `reason` rather than on message text.

    Never a statement about what a comparison *found*. A fact the reference cannot supply is a
    coverage condition, reported by :func:`coverage_shortfall`; an entity the manifest does not name
    is narrowed away and listed in :attr:`ExpectedProjection.dropped_keys`. Both are data. This is a
    statement that the expected side cannot honestly be built.
    """

    #: The reasons instances of this class may carry, as a class attribute so a subclass with a
    #: vocabulary of its own states it rather than bypassing the check.
    REFUSAL_REASONS = EXPECTED_PROJECTION_REFUSAL_REASONS

    def __init__(self, reason: str, detail: str) -> None:
        if reason not in self.REFUSAL_REASONS:
            raise ValueError(f"unknown expected-projection refusal reason: {reason!r}")
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class CoverageException:
    """One fact the reference's own documents cannot supply, with the reason it cannot.

    The reason travels with the id rather than living in a comment beside it, because this list is
    read by a test and by a reviewer, and a list of bare identifiers is a list nobody can review.
    """

    canonical_id: str
    reason: str


@dataclass(frozen=True)
class JoinConfiguration:
    """One reference's architecture-join configuration, checked and frozen.

    Everything reference-specific a derivation needs, and nothing else: the collection-token map,
    the source-tag map, the fact kind the capability compares and the coverage exceptions. Mappings
    are read-only views rather than dictionaries, for the reason `identity.IdentityMap`'s are -- an
    input one consumer can edit is an input two consumers can disagree about.
    """

    reference_id: str
    reference_version: str
    capability_id: str
    fact_kind: str
    collections: Mapping[str, str]
    sources: Mapping[str, str]
    coverage_exceptions: tuple[CoverageException, ...]

    @property
    def excepted_canonical_ids(self) -> tuple[str, ...]:
        """Every excepted `canonical_id`, sorted. Sorted rather than in document order for the
        reason every output in this milestone is: two runs over one configuration must produce one
        answer in one order."""
        return tuple(sorted(exception.canonical_id for exception in self.coverage_exceptions))


@dataclass(frozen=True)
class MergedEntity:
    """One entity of one reference document, tagged with the document it came from.

    `source` is the join configuration's own tag (`authored`, `extracted` for EPB) rather than a
    path, because that is what the manifest discriminates by and because a path names the machine a
    document was read on. `collection` is the projection's name, already translated.
    """

    source: str
    collection: str
    key: str
    record: Mapping[str, Any]


@dataclass(frozen=True)
class MergedProjection:
    """The two reference documents' projections as one, **before** any narrowing.

    Deliberately a separate value from :class:`ExpectedProjection`. The narrowing is the step the
    plan requires to be visible and asserted, and a merge that narrowed as it went would leave
    nothing to assert it against: this carries the thirty-six unknown entities and the merge is
    where a key collision *between* the two documents is refused, while the expected projection
    carries only what the manifest names.

    A key colliding *within* one reference document is deliberately **not** carried. The reader puts
    none of a colliding key's occurrences in `entities`, so no fact can join to it, so it appears as
    a coverage shortfall -- which `comparison.compare_documents` refuses. Carrying the groups here as
    well would be a second, inert statement of a condition that is already fatal.
    """

    entities: tuple[MergedEntity, ...]
    unknown_entities: tuple[MergedEntity, ...]
    defects: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class ExpectedEntity:
    """One manifest fact and the reference entity it joins to.

    Keyed on `canonical_id` and carrying the expected key beside it rather than instead of it: the
    `canonical_id` is what a finding cites to reach a criterion, and the expected key is what points
    at the bytes the reference actually wrote.
    """

    canonical_id: str
    collection: str
    expected_key: str
    source: str
    record: Mapping[str, Any]


@dataclass(frozen=True)
class ExpectedProjection:
    """The scope-selected expected side of a comparison.

    `entities` is keyed by `canonical_id`, which is what makes the narrowing structural rather than
    procedural: an entity the manifest does not name has no key to be stored under and cannot reach
    a difference by accident.

    `unknown_tags` is the one thing the narrowing drops and still describes: the namespace-qualified
    tag of every unmodelled entity the reference documents carry, by expected key. None of them is
    compared, but `diff.accounted_unknown_keys` has to know what *kind* of element a reference field
    of an expected record points at, and the key alone does not say.
    """

    reference_id: str
    reference_version: str
    capability_id: str
    fact_kind: str
    entities: Mapping[str, ExpectedEntity]
    defects: tuple[Mapping[str, Any], ...]
    unjoined_facts: tuple[str, ...]
    dropped_keys: tuple[str, ...]
    unknown_tags: Mapping[str, str]

    @property
    def canonical_ids(self) -> tuple[str, ...]:
        """Every joined `canonical_id`, sorted."""
        return tuple(sorted(self.entities))

    @property
    def expected_keys(self) -> tuple[str, ...]:
        """Every joined expected key, sorted."""
        return tuple(sorted(entity.expected_key for entity in self.entities.values()))


def build_join_configuration(document: Any, *, capability_id: str) -> JoinConfiguration:
    """`document` as a :class:`JoinConfiguration`, or a named refusal.

    Checked in the order the checks depend on each other, exactly as `identity.build_identity_map`
    is: a document with no `capability_id` has not been "authored for the wrong capability", and
    saying so would send a reviewer looking for a value that is not there.

    There is deliberately **no committed JSON Schema** for this document. Every committed schema in
    this tree describes an artifact that crosses a boundary -- a record an assessor reads, a map an
    assessed party may supply, a result a view consumes -- and this one crosses none: it is read by
    exactly one function, in one repository, alongside the reference it describes. A schema would
    add an `$id`, a fixture directory and two inventory entries to make a second spelling of the
    checks below.
    """
    if not isinstance(document, Mapping):
        raise ExpectedProjectionError(
            REASON_JOIN_NOT_A_MAPPING,
            "an architecture-join configuration is a mapping, and this document is a "
            f"{type(document).__name__}",
        )
    version = document.get("schema_version")
    if version != JOIN_SCHEMA_VERSION:
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            f"the configuration declares schema_version {version!r}, and this loader reads "
            f"{JOIN_SCHEMA_VERSION!r}",
        )
    reference_id = _required_string(document, "reference_id")
    reference_version = _required_string(document, "reference_version")
    declared_capability = _required_string(document, "capability_id")
    fact_kind = _required_string(document, "fact_kind")
    if declared_capability != capability_id:
        raise ExpectedProjectionError(
            REASON_CAPABILITY_MISMATCH,
            f"the join is authored for capability {declared_capability!r}, and the comparison "
            f"being run is {capability_id!r}",
        )
    collections = _required_string_map(document, "collections")
    sources = _required_string_map(document, "sources")
    if not collections:
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            "`collections` maps a manifest collection token onto a projection collection name, and "
            "an empty map joins nothing at all",
        )
    if not sources:
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            "`sources` names the documents the expected projection is read from, and an empty map "
            "names none",
        )
    return JoinConfiguration(
        reference_id=reference_id,
        reference_version=reference_version,
        capability_id=declared_capability,
        fact_kind=fact_kind,
        collections=MappingProxyType(dict(collections)),
        sources=MappingProxyType(dict(sources)),
        coverage_exceptions=_coverage_exceptions(document),
    )


def read_join_configuration(path: Union[str, Path], *, capability_id: str) -> JoinConfiguration:
    """The configuration at `path`, loaded and checked exactly as :func:`build_join_configuration`
    checks one.

    A thin wrapper on purpose, for the reason `identity.read_identity_map` is one: a second code
    path for the on-disk case is a second place a rule can be forgotten. Read through
    :func:`reading.read_yaml_document`, which is that argument taken one step further -- the size
    cap, the `RecursionError` catch, the alias refusal and the refusal sentence are one spelling
    shared by all four of this package's YAML readers. A safe loader rather than the default one,
    per ADR-0001.
    """
    _, document = reading.read_yaml_document(
        path,
        error=ExpectedProjectionError,
        unreadable=REASON_JOIN_UNREADABLE,
        not_yaml=REASON_JOIN_NOT_YAML,
        label="architecture-join configuration",
    )
    return build_join_configuration(document, capability_id=capability_id)


def read_manifest(path: Union[str, Path]) -> Mapping[str, Any]:
    """The reference-fact manifest at `path`, refused by name if it is not one.

    The fourth of this package's YAML readers and the last to get the rule: `_regenerate` read it
    with a bare `read_text()` -- no size cap, and no catch for the `RecursionError` a document
    nested past the interpreter's limit raises -- in the same function body that reads its `--join`
    through the bounded, named path. It is an operator entry point rather than a comparison input,
    but it is also the regeneration command the committed map's own header tells a reader to run,
    which makes it a documented way into this package.

    One reason for all three ways a manifest can fail to be one -- unreadable, unparseable, and
    parseable but carrying no `facts` -- rather than two new members of this module's closed
    vocabulary. :data:`REASON_MANIFEST_NOT_A_MANIFEST` already says the only thing the caller can
    act on: the document handed to `--manifest` is not a manifest this projection can be derived
    from, so nothing is regenerated. `architecture_facts` refuses the third case under the same
    reason, which is why the check belongs here rather than in a second place downstream.
    """
    _, document = reading.read_yaml_document(
        path,
        error=ExpectedProjectionError,
        unreadable=REASON_MANIFEST_NOT_A_MANIFEST,
        not_yaml=REASON_MANIFEST_NOT_A_MANIFEST,
        label="fact manifest",
    )
    if not isinstance(document, Mapping):
        raise ExpectedProjectionError(
            REASON_MANIFEST_NOT_A_MANIFEST,
            f"the fact manifest at {Path(path).name} is not a mapping, so it carries no `facts`",
        )
    return document


def merge_projections(projections: Mapping[str, Mapping[str, Any]]) -> MergedProjection:
    """The per-source projections as one, refusing any key two of them both define.

    A key collision is a **refusal**, never a last-wins. The two EPB documents do not collide today
    because their root packages differ, and that is precisely why the rule has to be written down:
    an invariant that happens to hold is an invariant nobody notices breaking. Under last-wins, one
    document's entity would silently replace another's at the same identity, and every comparison
    afterwards would be made against a reference nobody authored.

    The collision is stated over the whole key space -- modelled entities *and* unknown ones --
    because M3B-1b makes those disjoint within one document, and a key that is an entity in one
    reference file and an unmodelled node in the other is exactly as ambiguous as two entities.

    Sources are visited in sorted order and every collection's members in sorted order, so the
    result is a function of the inputs rather than of the order a caller happened to build the
    mapping in.
    """
    entities: list[MergedEntity] = []
    unknown: list[MergedEntity] = []
    defects: list[Mapping[str, Any]] = []
    seen: dict[str, tuple[str, str]] = {}
    collisions: list[str] = []

    def _claim(key: str, source: str, collection: str) -> None:
        previous = seen.get(key)
        if previous is not None:
            collisions.append(
                f"{key!r} is defined by {previous[0]!r} (as {previous[1]}) and by {source!r} "
                f"(as {collection})"
            )
        else:
            seen[key] = (source, collection)

    for source in sorted(projections):
        projection = projections[source]
        collections = projection.get("entities") or {}
        for collection in sorted(collections):
            members = collections[collection] or {}
            for key in sorted(members):
                _claim(key, source, collection)
                entities.append(
                    MergedEntity(
                        source=source,
                        collection=collection,
                        key=key,
                        record=members[key],
                    )
                )
        for key in sorted(projection.get("unknown_entities") or {}):
            _claim(key, source, UNKNOWN_COLLECTION)
            unknown.append(
                MergedEntity(
                    source=source,
                    collection=UNKNOWN_COLLECTION,
                    key=key,
                    record=projection["unknown_entities"][key],
                )
            )
        defects.extend(projection.get("defects") or ())

    if collisions:
        raise ExpectedProjectionError(
            REASON_EXPECTED_KEY_COLLISION,
            "two reference documents define one key, so the expected side would depend on which "
            "was read last: " + "; ".join(sorted(collisions)),
        )
    return MergedProjection(
        entities=tuple(entities),
        unknown_entities=tuple(unknown),
        defects=tuple(canonical_module.sorted_defects(defects)),
    )


def architecture_facts(
    manifest: Mapping[str, Any], *, fact_kind: str
) -> tuple[dict[str, Any], ...]:
    """Every fact in `manifest` of `fact_kind`, in `canonical_id` order.

    The whole of the scope narrowing on the *manifest* side, and it is worth being explicit about
    why nothing else narrows: the EPB manifest's ninety-one facts of this kind are every one of
    them `layer: architecture` and `selectable: false`, so a selector that narrows by selectable
    scope would return none of them. "The scope the contract selects" therefore means the declared
    capability's fact kind here, which is what the join configuration states.
    """
    facts = identity_module.manifest_facts(manifest)
    if facts is None:
        raise ExpectedProjectionError(
            REASON_MANIFEST_NOT_A_MANIFEST, identity_module.MANIFEST_NOT_A_MANIFEST_DETAIL
        )
    selected = [
        dict(fact)
        for fact in facts
        if isinstance(fact, Mapping) and fact.get("fact_kind") == fact_kind
    ]
    return tuple(sorted(selected, key=lambda fact: str(fact.get("canonical_id"))))


def join_facts(
    merged: MergedProjection, facts: Sequence[Mapping[str, Any]], join: JoinConfiguration
) -> tuple[dict[str, ExpectedEntity], tuple[str, ...], tuple[str, ...]]:
    """Join `facts` onto `merged`'s entities by `(collection, source, owning component, short name)`.

    Returns the joined entities keyed by `canonical_id`, the facts that joined to nothing, and the
    merged keys the join did not claim -- which is the narrowing, made visible.

    The key is read out of three places on purpose. The *collection token*, the *owning component*
    and the *short name* come from the `canonical_id`'s local key -- its first, its third-of-four
    and its last `/`-segment; the *source* comes from the fact's own `tags`, never from
    `source.path`, because every fact in the EPB manifest carries the same `source.path` and the
    path therefore discriminates nothing. The local key's provenance segment (the second) is
    deliberately not consulted: it happens to spell the same tag today, and reading the
    discriminator out of an identifier rather than out of the field that states it would make the
    join depend on a naming convention nobody promised to keep.

    The owning component is a member of the key only for :data:`OWNED_COLLECTIONS` -- ports,
    runnables and events -- and it is defined the same way on both sides: the manifest builder's
    `owner_component`, and on the reader side the component record of the same source whose key is
    the longest proper path-prefix of the entity's key (:func:`_owning_component`); `None` when no
    component's key is, which is what a `PORT-PROTOTYPE-BLUEPRINT` under a package gets. It is
    **not** the record's `owner_key`, which names the nearest *entity* ancestor -- a package for a
    blueprint, the internal behavior for a runnable -- and would therefore bind nothing the builder
    qualifies. Two same-named ports under two components are two keys; two under **one** component
    remain one key naming two entities, and are refused with the component named.

    Matching is on the record's `short_name` rather than on the key's last segment. Those differ
    exactly when the reader had to *repair* an identity -- a short name carrying a `/` is escaped
    into the key and kept verbatim in the record -- and the manifest states the name the document
    wrote. The owner's short name is likewise read from the component's own record, never parsed
    back out of an escaped key.
    """
    components_by_source = _components_by_source(merged)
    index: dict[tuple[str, str, Optional[str], str], list[MergedEntity]] = {}
    for entity in merged.entities:
        short_name = entity.record.get("short_name")
        if not isinstance(short_name, str):
            continue
        owner = (
            _owning_component(entity, components_by_source.get(entity.source, {}))
            if entity.collection in OWNED_COLLECTIONS
            else None
        )
        index.setdefault((entity.collection, entity.source, owner, short_name), []).append(entity)
    ambiguous = sorted(
        _describe_ambiguity(key, hits) for key, hits in index.items() if len(hits) > 1
    )
    if ambiguous:
        raise ExpectedProjectionError(
            REASON_AMBIGUOUS_EXPECTED_ENTITY,
            "one join key names more than one reference entity, so a fact would bind to whichever "
            "was indexed last: " + "; ".join(ambiguous),
        )

    joined: dict[str, ExpectedEntity] = {}
    unjoined: list[str] = []
    claimed: set[str] = set()
    for fact in facts:
        canonical_id = str(fact.get("canonical_id"))
        collection, owner, short_name = _collection_owner_and_short_name(canonical_id, join)
        source = _source_tag(fact, join)
        hits = index.get((collection, source, owner, short_name))
        if not hits:
            unjoined.append(canonical_id)
            continue
        entity = hits[0]
        claimed.add(entity.key)
        joined[canonical_id] = ExpectedEntity(
            canonical_id=canonical_id,
            collection=entity.collection,
            expected_key=entity.key,
            source=entity.source,
            record=entity.record,
        )
    dropped = sorted(
        entity.key
        for entity in tuple(merged.entities) + tuple(merged.unknown_entities)
        if entity.key not in claimed
    )
    return joined, tuple(sorted(unjoined)), tuple(dropped)


def derive_expected_projection(
    *,
    join: JoinConfiguration,
    manifest: Mapping[str, Any],
    reference_root: Union[str, Path],
) -> ExpectedProjection:
    """The scope-selected expected projection for one reference.

    The reference's documents are read by :func:`candidate.read_projection` -- M3B-1b's reader, the
    same entry point the candidate side goes through -- and nothing here touches XML. `limits` is
    deliberately not threaded through: the reference is this project's own content, read from a path
    the join configuration names, and a caller that could tighten the loader's bounds on the
    *expected* side could make the two sides of a comparison disagree by configuration.

    Deterministic by construction. Every collection is built in sorted order, `defects` is sorted
    and deduplicated, and no clock, environment variable or filesystem ordering enters -- so two
    runs over the same reference produce the same value, which is what a re-run of an assessment
    needs.
    """
    root = Path(reference_root)
    projections = {}
    for source, relative_path in sorted(join.sources.items()):
        try:
            projections[source] = candidate_module.read_projection(root / relative_path)
        except loading_module.LoadError as exc:
            # Named by the join's own tag and relative path -- never by the absolute path the read
            # failed on, which names the operator's filesystem. Wrapped rather than left to
            # propagate because the CLI reports a bare `LoadError` against `--candidate`, and the
            # document that could not be read here is one the operator never named.
            raise ExpectedProjectionError(
                REASON_REFERENCE_UNREADABLE,
                f"the reference document tagged {source!r} at {str(relative_path)!r} could not be "
                f"read: {exc.reason} -- {exc.detail}",
            ) from exc
    merged = merge_projections(projections)
    facts = architecture_facts(manifest, fact_kind=join.fact_kind)
    joined, unjoined, dropped = join_facts(merged, facts, join)
    return ExpectedProjection(
        reference_id=join.reference_id,
        reference_version=join.reference_version,
        capability_id=join.capability_id,
        fact_kind=join.fact_kind,
        entities=MappingProxyType(dict(sorted(joined.items()))),
        defects=merged.defects,
        unjoined_facts=unjoined,
        dropped_keys=dropped,
        unknown_tags=MappingProxyType(
            {entity.key: entity.record["tag"] for entity in merged.unknown_entities}
        ),
    )


def coverage_shortfall(
    expected: ExpectedProjection, join: JoinConfiguration
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The two halves of the coverage statement: what is unaccounted for, and what is over-declared.

    The first is every fact that joined to nothing and is **not** named in the configuration's
    exception list -- a silent loss of coverage, and the thing the suite refuses to let happen. The
    second is every excepted fact that *did* join, which is what a remediation of the reference
    produces: the exception is now false, and a list that quietly kept it would describe a shortfall
    that no longer exists.

    Both halves, rather than the first alone, because a one-sided assertion is one a stale exception
    passes forever.
    """
    excepted = set(join.excepted_canonical_ids)
    unaccounted = tuple(
        canonical_id for canonical_id in expected.unjoined_facts if canonical_id not in excepted
    )
    obsolete = tuple(sorted(excepted & set(expected.entities)))
    return unaccounted, obsolete


def identity_map_document(expected: ExpectedProjection) -> dict[str, Any]:
    """The identity map a candidate reproducing the reference's own keys would need.

    Generated rather than authored, and that is the point of it existing at all: a hand-written
    map with one entry per joined fact would be a second spelling of the join, free to drift from it
    while both stayed committed and with nothing to keep the two honest. Here the committed file is
    re-derived by a test and compared.

    The values are the *expected* keys, which is what makes this map meaningful: for a candidate
    that is the reference, the candidate key and the expected key are the same string. It is the
    identity of the reference stated in the map's own vocabulary, not a claim about any particular
    SUT.
    """
    return {
        "schema_version": "1",
        "reference_id": expected.reference_id,
        "reference_version": expected.reference_version,
        "capability_id": expected.capability_id,
        "entries": {
            canonical_id: entity.expected_key
            for canonical_id, entity in sorted(expected.entities.items())
        },
    }


def render_identity_map(document: Mapping[str, Any]) -> str:
    """`document` as the exact bytes the generated map file carries.

    Rendering is part of the derivation rather than a caller's business, because "the committed file
    equals what the join produces" is only checkable if there is one answer to what the join
    produces *as text*. `sort_keys=True` and a width no line here reaches make that answer
    independent of dictionary order and of PyYAML's line-folding heuristics.
    """
    header = (
        f"# reference/{document['reference_id']}/contract/architecture-identity-map.yaml\n"
        "#\n"
        "# GENERATED -- do not edit by hand. Re-derived from contract/architecture-join.yaml, the\n"
        "# reference's own architecture documents and contract/fact-manifest.yaml by\n"
        "# `tools.assessment.compare.expected` (M3B-2a,\n"
        "# docs/plans/completed/20260821-m3b2a-architecture-graph-comparator.md, Task 3), and\n"
        "# compared against these bytes by that task's suite.\n"
        "#\n"
        "# Regenerate with:\n"
        "#   python -m tools.assessment.compare.expected \\\n"
        f"#     --join reference/{document['reference_id']}/contract/architecture-join.yaml \\\n"
        f"#     --manifest reference/{document['reference_id']}/contract/fact-manifest.yaml \\\n"
        f"#     --reference-root reference/{document['reference_id']} \\\n"
        f"#     --out reference/{document['reference_id']}/contract/architecture-identity-map.yaml \\\n"
        f"#     --capability {document['capability_id']}\n"
        "#\n"
        "# It binds each architecture fact this reference can supply to the key the reference's own\n"
        "# documents carry for it -- the map a candidate that *is* the reference would need. Facts\n"
        "# the reference cannot supply are absent here and named, with their reason, in\n"
        "# contract/architecture-join.yaml's `coverage_exceptions`.\n"
    )
    body = yaml.safe_dump(
        dict(document),
        sort_keys=True,
        default_flow_style=False,
        allow_unicode=True,
        width=4096,
    )
    return header + body


def _required_string(document: Mapping[str, Any], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value:
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            f"`{field}` is a non-empty string, and this configuration carries {value!r}",
        )
    return value


def _required_string_map(document: Mapping[str, Any], field: str) -> dict[str, str]:
    value = document.get(field)
    if not isinstance(value, Mapping):
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            f"`{field}` is a mapping of strings, and this configuration carries {value!r}",
        )
    for name, member in value.items():
        if not isinstance(name, str) or not isinstance(member, str) or not member:
            raise ExpectedProjectionError(
                REASON_JOIN_MALFORMED,
                f"`{field}` maps strings onto non-empty strings, and this configuration maps "
                f"{name!r} onto {member!r}",
            )
    return dict(value)


def _coverage_exceptions(document: Mapping[str, Any]) -> tuple[CoverageException, ...]:
    """The exception list, sorted, with every entry carrying both an id and a reason.

    A reason-less exception is refused rather than defaulted. The list is the record of a *decision*
    -- that a fact this contract requires cannot currently be assessed and that this is accepted --
    and an entry nobody had to justify is an entry the next person adds without thinking.
    """
    raw = document.get("coverage_exceptions", [])
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            f"`coverage_exceptions` is a list, and this configuration carries {raw!r}",
        )
    exceptions: list[CoverageException] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise ExpectedProjectionError(
                REASON_JOIN_MALFORMED,
                f"a coverage exception is a mapping, and this configuration carries {entry!r}",
            )
        canonical_id = entry.get("canonical_id")
        reason = entry.get("reason")
        if not isinstance(canonical_id, str) or not canonical_id:
            raise ExpectedProjectionError(
                REASON_JOIN_MALFORMED,
                f"a coverage exception names a `canonical_id`, and this one names {canonical_id!r}",
            )
        if not isinstance(reason, str) or not reason.strip():
            raise ExpectedProjectionError(
                REASON_JOIN_MALFORMED,
                f"the coverage exception for {canonical_id!r} carries no reason, and an exception "
                "nobody had to justify is one the next person adds without thinking",
            )
        exceptions.append(CoverageException(canonical_id=canonical_id, reason=reason.strip()))
    counted = Counter(exception.canonical_id for exception in exceptions)
    duplicates = sorted(entry for entry, count in counted.items() if count > 1)
    if duplicates:
        raise ExpectedProjectionError(
            REASON_JOIN_MALFORMED,
            "a fact is excepted more than once, so two reasons stand for one decision: "
            + ", ".join(repr(entry) for entry in duplicates),
        )
    return tuple(sorted(exceptions, key=lambda exception: exception.canonical_id))


def _components_by_source(merged: MergedProjection) -> dict[str, dict[str, str]]:
    """Per source, the component key -> the component's own `short_name`, built once per join."""
    components: dict[str, dict[str, str]] = {}
    for entity in merged.entities:
        short_name = entity.record.get("short_name")
        if entity.collection == COMPONENTS_COLLECTION and isinstance(short_name, str):
            components.setdefault(entity.source, {})[entity.key] = short_name
    return components


def _owning_component(entity: MergedEntity, components: Mapping[str, str]) -> Optional[str]:
    """The short name of the component that owns `entity`, or `None` when no component does.

    `components` is the key -> short-name map of the component records of the entity's **own
    source** (one member of :func:`_components_by_source`). The owner is the one whose key is the
    longest proper path-prefix of the entity's key. Prefix is taken segment-wise on `/`, so `/A/Epb`
    is a prefix of `/A/Epb/p` and of `/A/Epb/Behavior/r` but not of `/A/EpbX/p`. Longest, because a
    composition may own the component that owns the port, and the nearer one is the owner. The
    short name is read from the component's own record, so an escaped key is never unescaped here.

    Not the record's `owner_key`: that is the nearest *entity* ancestor, which for a blueprint is a
    package and for a runnable is the internal behavior, neither of which is what the manifest
    builder's `owner_component` means.
    """
    segments = entity.key.split("/")
    for length in range(len(segments) - 1, 0, -1):
        short_name = components.get("/".join(segments[:length]))
        if short_name is not None:
            return short_name
    return None


def _describe_ambiguity(key: tuple[str, str, Optional[str], str], hits: list[MergedEntity]) -> str:
    """`key` rendered by member name, so that the owner is named once, then every entity it hits."""
    collection, source, owner, short_name = key
    where = f" under component {owner!r}" if owner is not None else ""
    return (
        f"{collection} {short_name!r} from source {source!r}{where} names {len(hits)} entities: "
        + ", ".join(repr(hit.key) for hit in sorted(hits, key=lambda hit: hit.key))
    )


def _collection_owner_and_short_name(
    canonical_id: str, join: JoinConfiguration
) -> tuple[str, Optional[str], str]:
    """The projection collection, the owning component and the short name a `canonical_id` names.

    The local key is the third `:`-segment. Its `/`-segments are
    `<collection token>/<provenance>/<owning component>/<name>` for an entity a component owns and
    `<collection token>/<provenance>/<name>` otherwise: the first is the collection token, the
    last is the short name, the third is the owner when there are four, and the provenance is not
    consulted here (see :func:`join_facts`). More than four segments is a **refusal**: a
    `SHORT-NAME` is an AUTOSAR `Identifier` and cannot contain `/`, so the manifest side never
    needs the escaping the reader's keys carry, and a fifth segment is a key the grammar does not
    define rather than a name to be repaired; so is a fourth segment on a collection no component
    owns (one outside :data:`OWNED_COLLECTIONS`), which would otherwise parse to an owner the index
    never keys and go silently unjoined. A token the configuration does not map is likewise a
    refusal: silently treating it as unjoinable would turn a stale configuration into a coverage
    shortfall, which is exactly the condition the exception list exists to make deliberate.
    """
    parts = canonical_id.split(":", 2)
    local_key = parts[2] if len(parts) == 3 else canonical_id
    segments = local_key.split("/")
    if len(segments) > 4:
        raise ExpectedProjectionError(
            REASON_MALFORMED_CANONICAL_ID,
            f"{canonical_id!r} has a local key of {len(segments)} segments, and the join grammar "
            "defines at most four: <collection>/<provenance>/<owning component>/<name>",
        )
    token = segments[0]
    collection = join.collections.get(token)
    if collection is None:
        raise ExpectedProjectionError(
            REASON_UNKNOWN_COLLECTION_TOKEN,
            f"{canonical_id!r} names collection token {token!r}, which this reference's join "
            "configuration does not map onto a projection collection",
        )
    if len(segments) == 4 and collection not in OWNED_COLLECTIONS:
        raise ExpectedProjectionError(
            REASON_MALFORMED_CANONICAL_ID,
            f"{canonical_id!r} carries an owning-component segment, and the join grammar defines "
            f"none for {collection!r}: only {', '.join(sorted(OWNED_COLLECTIONS))} are owned",
        )
    owner = segments[2] if len(segments) == 4 else None
    return collection, owner, segments[-1]


def _source_tag(fact: Mapping[str, Any], join: JoinConfiguration) -> str:
    """Which reference document `fact` came from, read from its `tags`.

    From `tags` rather than from `source.path`, because every architecture fact in the EPB manifest
    carries one and the same `source.path` -- the projection the manifest builder read -- so the
    path names no document at all. Exactly one tag must name a source: none leaves the fact
    unattributable, and two would make the key ambiguous in the one member that tells an
    authored entity from an extracted one of the same short name.
    """
    tags = fact.get("tags")
    if not isinstance(tags, list):
        tags = []
    matches = sorted(tag for tag in tags if isinstance(tag, str) and tag in join.sources)
    if len(matches) != 1:
        raise ExpectedProjectionError(
            REASON_UNKNOWN_SOURCE_TAG,
            f"{fact.get('canonical_id')!r} carries {len(matches)} tags naming a reference "
            f"document ({', '.join(repr(tag) for tag in matches) or 'none'}), and the join key "
            "needs exactly one",
        )
    return matches[0]


# --------------------------------------------------------------------------
# Regenerating the committed map.
# --------------------------------------------------------------------------

#: The refusals that are about the join configuration, and those that are about the reference's own
#: documents. Every other one is about the fact manifest.
_JOIN_REASONS = frozenset(
    (
        REASON_JOIN_UNREADABLE,
        REASON_JOIN_NOT_YAML,
        REASON_JOIN_NOT_A_MAPPING,
        REASON_JOIN_MALFORMED,
        REASON_CAPABILITY_MISMATCH,
    )
)
_REFERENCE_REASONS = frozenset(
    (
        REASON_REFERENCE_UNREADABLE,
        REASON_EXPECTED_KEY_COLLISION,
        REASON_AMBIGUOUS_EXPECTED_ENTITY,
    )
)


def _refused_path(reason: str, arguments: argparse.Namespace) -> Path:
    """The argument of the command that a refusal for `reason` is about."""
    path: Path = arguments.manifest
    if reason in _JOIN_REASONS:
        path = arguments.join
    elif reason in _REFERENCE_REASONS:
        path = arguments.reference_root
    return path


def _is_absent(path: Path) -> bool:
    """Whether nothing is at `path`. A file that is there and cannot be read is not absent."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, ValueError):
        # A path with a NUL is a `ValueError`. The reader refuses it by name.
        return False
    return False


def _require_documents(join: JoinConfiguration, reference_root: Path) -> None:
    """Stop the command if a document that the join names is absent, and say how to go on.

    A project may leave out a document that it must not distribute. This module cannot know which one
    or why, so the message sends the reader to the README of the project.
    """
    for _, relative_path in sorted(join.sources.items()):
        document = reference_root / relative_path
        if _is_absent(document):
            raise SystemExit(
                f"{document} is missing. The join configuration names it as a document of the "
                "reference. If --reference-root is right, see the README of the project: it says "
                "how to get the files that are not included."
            )


def _regenerate(argv: Optional[Sequence[str]] = None) -> int:
    """Write one reference's `architecture-identity-map.yaml` from its join and its manifest.

    The map is committed with a `GENERATED -- do not edit by hand` header and the suite compares the
    committed bytes against this derivation, so without an entry point a remediation of the
    reference would leave whoever did it with a failing byte comparison and no documented way to
    produce the new bytes. `fact-manifest.yaml` carries such a line and so does
    `assessment-vocabulary.md`; this is the same convention.

    Every path is an argument and none is defaulted: this module holds no knowledge of where a
    reference lives, and a default path here would be exactly the reference-specific knowledge Task
    9's scan exists to keep out of the package.

    A refusal is one message on stderr and exit code 1, as in the commands of `tools.harness`, and
    `--out` is opened only when the bytes for it are ready. It is written in place, so a disk that
    fills up at that moment can still leave a part of them. Only the named refusals and a failed
    write are caught: any other exception is a bug and keeps its traceback.
    """
    parser = argparse.ArgumentParser(
        prog="python -m tools.assessment.compare.expected",
        description=(
            "Regenerate a reference's architecture-identity-map.yaml from its "
            "architecture-join.yaml, its fact manifest and its own architecture documents."
        ),
    )
    parser.add_argument("--join", required=True, type=Path, help="the join configuration")
    parser.add_argument("--manifest", required=True, type=Path, help="the fact manifest")
    parser.add_argument(
        "--reference-root",
        required=True,
        type=Path,
        help="the directory the join's `sources` paths are relative to",
    )
    parser.add_argument("--out", required=True, type=Path, help="where to write the generated map")
    parser.add_argument(
        "--capability",
        required=True,
        help="the declared oracle capability the join and the map serve",
    )
    arguments = parser.parse_args(argv)

    try:
        join = read_join_configuration(arguments.join, capability_id=arguments.capability)
        manifest = read_manifest(arguments.manifest)
        _require_documents(join, arguments.reference_root)
        projection = derive_expected_projection(
            join=join, manifest=manifest, reference_root=arguments.reference_root
        )
    except ExpectedProjectionError as refusal:
        raise SystemExit(f"{_refused_path(refusal.reason, arguments)}: {refusal}") from refusal
    unaccounted, obsolete = coverage_shortfall(projection, join)
    rendered = render_identity_map(identity_map_document(projection)).encode("utf-8")
    try:
        arguments.out.write_bytes(rendered)
    except OSError as error:
        raise SystemExit(f"{arguments.out} could not be written: {error.strerror}") from error
    # Reported rather than refused: regenerating is how a *remediated* reference gets its new map,
    # and a remediation is precisely what turns an exception obsolete. Both halves are printed so
    # that whoever ran this knows which lines of the join to edit next.
    for canonical_id in unaccounted:
        print(f"unaccounted (add a coverage exception, or fix the reference): {canonical_id}")
    for canonical_id in obsolete:
        print(f"obsolete (drop this coverage exception): {canonical_id}")
    print(f"wrote {arguments.out} with {len(projection.entities)} entries")
    return 0


if __name__ == "__main__":  # pragma: no cover - manual regeneration entrypoint
    raise SystemExit(_regenerate())
