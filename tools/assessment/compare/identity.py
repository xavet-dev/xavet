"""The authored identity map, loaded into the lookup a comparison uses (M3B-2a).

Three identifier spaces meet in a comparison -- the candidate key the SUT's own document carries,
the expected key a reference document read by the same reader carries, and the `canonical_id` the
fact manifest states -- and only the third is a property of the *contract* rather than of a file
that gets re-read. So the authored binding is `canonical_id` -> candidate key, and this module turns
one such document into a lookup in **both** directions: the expected side asks what key a fact's
entity should carry, and the candidate side asks which fact, if any, a key is. The second is what
makes an unmatched candidate entity *unexpected* rather than invisible.

`architecture-identity-map.schema.json` says everything a schema can say about the document. Two
things it cannot say live here, and the difference between them is the shape of this module:

* **Two facts bound to one candidate key is a refusal.** No JSON Schema keyword compares one
  member's value against another's, so such a map validates -- Task 1's suite proves it on purpose.
  Under it the reverse lookup is not a function: one key answers to two identities, a finding would
  cite whichever binding was built last, and the assessor would have no way to see which. The map is
  unusable and the comparison never starts. (The converse -- two candidate keys for one fact -- is
  *unrepresentable*, because `entries` is keyed by `canonical_id`; that is strictly stronger than
  being rejected, and it is why no fixture for it exists.)
* **A `canonical_id` the contract's manifest does not carry is a reported condition.** That is a
  cross-document question, and JSON Schema validates one document. It is deliberately not a refusal:
  a required fact that cannot be assessed is an *assessability* statement an assessor must be told,
  which the oracle turns into an `unmapped-canonical-id` finding. Collapsing it into a refusal would
  hide a finding behind a crash.

Reference-neutral throughout, and structurally so. The capability being run arrives as an argument
rather than as a constant here, because a contract may declare several oracle capabilities over
different fact kinds and a map is meaningful only for the one whose comparison consumes it. The
manifest arrives as an already-loaded document, exactly as `manifest_conformance.py` takes its two:
a module that opened a reference file itself would be holding knowledge of where a reference lives.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Union

from tools.assessment import schema as assessment_schema
from tools.assessment.compare import reading

#: The committed schema every map is validated against, by the name `schema.load_schema` resolves.
IDENTITY_MAP_SCHEMA_NAME = "architecture-identity-map"

#: The reasons a map is refused. Closed, and in XAVET's own vocabulary rather than a library's --
#: the same treatment `loading.LOAD_REFUSAL_REASONS` gives a document that cannot be read. A refusal
#: is a statement that the map is *unusable*; a condition the comparison reports about a usable map
#: (see :func:`unmapped_canonical_ids`) is never one of these.
REASON_MAP_UNREADABLE = "map-unreadable"
REASON_MAP_NOT_YAML = "map-not-yaml"
REASON_MAP_NOT_A_MAPPING = "map-not-a-mapping"
REASON_MAP_SCHEMA_INVALID = "map-schema-invalid"
REASON_CAPABILITY_MISMATCH = "capability-mismatch"
REASON_CANDIDATE_KEY_BOUND_TWICE = "candidate-key-bound-twice"
REASON_MANIFEST_NOT_A_MANIFEST = "manifest-not-a-manifest"

#: The closed set, as one object. Public because it *is* the classification: a reason absent from it
#: is not a reason this module may produce, and :class:`IdentityMapError` refuses to carry one.
IDENTITY_MAP_REFUSAL_REASONS = frozenset(
    (
        REASON_MAP_UNREADABLE,
        REASON_MAP_NOT_YAML,
        REASON_MAP_NOT_A_MAPPING,
        REASON_MAP_SCHEMA_INVALID,
        REASON_CAPABILITY_MISMATCH,
        REASON_CANDIDATE_KEY_BOUND_TWICE,
        REASON_MANIFEST_NOT_A_MANIFEST,
    )
)


class IdentityMapError(Exception):
    """A named, complete refusal to use an identity map.

    Carries one `reason` from :data:`IDENTITY_MAP_REFUSAL_REASONS` and a `detail` written in this
    project's own words. One exception class rather than a hierarchy, because every caller does the
    same thing with it -- the command surface reports it and exits without producing an artifact --
    and a caller that must tell one cause from another matches on `reason` rather than on message
    text.

    Never a statement about what a comparison *found*: an unbound fact, an unmatched candidate
    entity and a `canonical_id` the manifest does not carry are all findings, produced and reported.
    This is a statement that no comparison can honestly be run at all.
    """

    #: The reasons instances of this class may carry, as a class attribute so that a subclass with a
    #: vocabulary of its own states it rather than bypassing the check.
    REFUSAL_REASONS = IDENTITY_MAP_REFUSAL_REASONS

    def __init__(self, reason: str, detail: str) -> None:
        if reason not in self.REFUSAL_REASONS:
            raise ValueError(f"unknown identity-map refusal reason: {reason!r}")
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class IdentityMap:
    """One authored map, as the two lookups a comparison actually performs.

    `entries` and the reverse index are read-only views rather than dictionaries: a loaded map is an
    input, and an input one consumer can edit is an input two consumers can disagree about --
    the same reason `canonical.semantic_projection()` returns a value nobody can write through.

    `reference_id` and `reference_version` travel with the lookups rather than being dropped at the
    door. What a comparison compares against is one *frozen* reference, and the artifact it produces
    has to be able to say which one.
    """

    reference_id: str
    reference_version: str
    capability_id: str
    entries: Mapping[str, str]
    _by_candidate_key: Mapping[str, str]

    def candidate_key_for(self, canonical_id: str) -> Optional[str]:
        """The candidate key bound to `canonical_id`, or `None` where the map binds none.

        `None` is an ordinary answer, not an error: a map is not required to be total, and an
        unbound fact is exactly what the comparator reports as a missing entity.
        """
        return self.entries.get(canonical_id)

    def canonical_id_for(self, candidate_key: str) -> Optional[str]:
        """The `canonical_id` bound to `candidate_key`, or `None` where the map binds none.

        A total function because :func:`build_identity_map` refuses a map in which it would not be
        one -- see this module's docstring.
        """
        return self._by_candidate_key.get(candidate_key)

    @property
    def canonical_ids(self) -> tuple[str, ...]:
        """Every bound `canonical_id`, sorted. Sorted rather than in document order because every
        artifact this milestone produces is byte-stable, and a set iterated in insertion order is
        stable only until somebody re-serializes the input."""
        return tuple(sorted(self.entries))

    @property
    def candidate_keys(self) -> tuple[str, ...]:
        """Every bound candidate key, sorted, for the reason above."""
        return tuple(sorted(self._by_candidate_key))


def build_identity_map(document: Any, *, capability_id: str) -> IdentityMap:
    """`document` as an :class:`IdentityMap`, or a named refusal.

    Checked in the order the checks depend on each other, which is not an implementation detail: a
    document with no `capability_id` at all has not been "authored for the wrong capability", and
    reporting it that way would send an assessor looking for a value that is not there. So the shape
    is settled against the committed schema first, then the capability the map declares, then the
    invariant no schema can express.
    """
    if not isinstance(document, Mapping):
        raise IdentityMapError(
            REASON_MAP_NOT_A_MAPPING,
            f"an identity map is a mapping, and this document is a {type(document).__name__}",
        )
    _validate(document)
    _check_capability(document, capability_id)
    entries = dict(document["entries"])
    return IdentityMap(
        reference_id=document["reference_id"],
        reference_version=document["reference_version"],
        capability_id=document["capability_id"],
        entries=MappingProxyType(entries),
        _by_candidate_key=MappingProxyType(_reverse(entries)),
    )


def read_identity_map(path: Union[str, Path], *, capability_id: str) -> IdentityMap:
    """The map at `path`, loaded and checked exactly as :func:`build_identity_map` checks one.

    A thin wrapper on purpose: a second code path for the on-disk case is a second place a rule can
    be forgotten. A safe loader rather than the default one, like every other read in this
    package -- an identity map can arrive from the party being assessed alongside the export it
    describes, and SUT-controlled content is never executed.

    Bounded, named and caught by :func:`reading.read_yaml_document`, which is the one place this
    package reads a YAML input somebody else may have written -- the size cap, the `RecursionError`
    that a document nested past the interpreter's limit raises, the alias a document may not carry,
    and the sentence a refusal is phrased in are that module's, so this reader and the other three
    cannot drift apart on any of the four. The reasons are this module's own, because the
    vocabulary is.
    """
    _, document = reading.read_yaml_document(
        path,
        error=IdentityMapError,
        unreadable=REASON_MAP_UNREADABLE,
        not_yaml=REASON_MAP_NOT_YAML,
        label="identity map",
    )
    return build_identity_map(document, capability_id=capability_id)


#: What a refusal says about a document that is not a reference-fact manifest. Spelled once and
#: shared, because `expected.architecture_facts` makes the same check for its own named refusal and
#: two byte-identical messages are two things to keep in step.
MANIFEST_NOT_A_MANIFEST_DETAIL = (
    "a reference-fact manifest carries a `facts` array, and this document carries none"
)


def manifest_facts(manifest: Mapping[str, Any]) -> Optional[list[Mapping[str, Any]]]:
    """A reference-fact manifest's `facts` array, or `None` where the document carries none.

    The predicate alone, with no refusal attached, because two modules need the same question
    answered and each has a refusal vocabulary of its own: this one refuses under
    :data:`REASON_MANIFEST_NOT_A_MANIFEST` and `expected.py` under its own reason of the same name.
    A manifest with **no** `facts` is deliberately not read as a manifest carrying nothing -- that
    would silently report every bound fact as unknown, which reads exactly like a real finding set.
    """
    facts = manifest.get("facts") if isinstance(manifest, Mapping) else None
    return facts if isinstance(facts, list) else None


def unmapped_canonical_ids(
    identity_map: IdentityMap, manifest: Mapping[str, Any]
) -> tuple[str, ...]:
    """Every `canonical_id` the map binds that `manifest` does not carry, sorted.

    A *condition*, never a refusal. The map is usable -- every binding it states is still a binding
    -- and what it says is that a fact the comparison would have to reach is not in the contract at
    all, so the fact cannot be assessed. That is an assessability statement an assessor acts on, and
    the oracle turns each id here into one `unmapped-canonical-id` finding.

    Named rather than counted, and sorted rather than in document order, for the two reasons every
    output in this milestone is: "one entry is unknown" is not something anybody can act on, and two
    runs over one map must produce one finding set in one order.

    `manifest` is an already-loaded document, and a document with no `facts` array is refused rather
    than treated as a manifest carrying nothing -- which would silently report *every* bound fact as
    unknown, and would read exactly like a real finding set.
    """
    facts = manifest_facts(manifest)
    if facts is None:
        raise IdentityMapError(REASON_MANIFEST_NOT_A_MANIFEST, MANIFEST_NOT_A_MANIFEST_DETAIL)
    declared = [fact.get("canonical_id") for fact in facts if isinstance(fact, Mapping)]
    # The map's ids are strings, and what stands for an id in an outside document may be anything.
    return tuple(
        sorted(set(identity_map.entries) - {name for name in declared if isinstance(name, str)})
    )


def _validate(document: Mapping[str, Any]) -> None:
    """Check `document` against the committed schema, raising for every issue at once.

    Against the *committed* schema rather than a shape restated here: a loader carrying its own idea
    of the shape would be a second spelling of a committed contract, free to drift from it while
    both remained in the tree. Every issue is reported together rather than the first, because a map
    is authored by hand and fixing one problem per run would be its own small defeat.
    """
    result = assessment_schema.validate_data(
        document, IDENTITY_MAP_SCHEMA_NAME, source_label="<identity map>"
    )
    if not result.ok:
        raise IdentityMapError(
            REASON_MAP_SCHEMA_INVALID,
            f"the document is not a valid {IDENTITY_MAP_SCHEMA_NAME}: "
            + "; ".join(str(issue) for issue in result.issues),
        )


def _check_capability(document: Mapping[str, Any], capability_id: str) -> None:
    """Refuse a map authored for a capability other than the one being run.

    A contract may declare several oracle capabilities over different fact kinds. Running one
    comparison against another's map would compare identities nobody bound for it -- silently, with
    a perfectly schema-valid input, and producing an artifact that looks like an assessment.
    """
    declared = document["capability_id"]
    if declared != capability_id:
        raise IdentityMapError(
            REASON_CAPABILITY_MISMATCH,
            f"the map is authored for capability {declared!r}, and the comparison being run is "
            f"{capability_id!r}",
        )


def _reverse(entries: Mapping[str, str]) -> dict[str, str]:
    """The candidate-key -> `canonical_id` index, refusing a map in which it is not a function.

    Every collision is collected before anything is raised, and each is reported with **both** facts
    sorted: an assessor resolves this by choosing between the two bindings, and a message naming one
    of them hides half of the choice. Sorting is also what makes the refusal independent of the
    order the entries happen to be written in -- a check keyed on "the one seen second" would report
    a different fact for the same map depending on how it was serialized.
    """
    index: dict[str, str] = {}
    collisions: dict[str, list[str]] = {}
    for canonical_id in sorted(entries):
        candidate_key = entries[canonical_id]
        if candidate_key in index:
            collisions.setdefault(candidate_key, [index[candidate_key]]).append(canonical_id)
        else:
            index[candidate_key] = canonical_id
    if collisions:
        detail = "; ".join(
            f"{key!r} is bound by " + ", ".join(repr(fact) for fact in facts)
            for key, facts in sorted(collisions.items())
        )
        raise IdentityMapError(
            REASON_CANDIDATE_KEY_BOUND_TWICE,
            "a candidate key answers to more than one fact, so the identity a finding would cite "
            f"is ambiguous: {detail}",
        )
    return index
