"""Canonical identity, structural addressing, whitespace and the semantic projection.

`entities.py` answered *is this a thing a comparison can be about?*. This module answers the three
questions that follow -- *what is it called*, *where is it written*, and *what does the comparison
see* -- and it answers them for a document written by a tool this project knows nothing about. It
still builds no graph: which collection an element belongs to and what its record holds is task 4's,
and this module is what task 4 computes identity, addresses and text with.

Seven decisions are worth the words:

**Three identifiers, three jobs, and none of them substitutes for another.** `key` is canonical
identity -- the `/`-joined `SHORT-NAME` chain, entities only, no positional index -- and is what
M3B-2 reconciles. `path` is a structural address carrying an index at every level, unique by
construction, and is what a finding points at when two entities collide on one key. `location` is
line and column, for a human opening the file. Collapsing any two of them would leave a graph that
can either be compared or pointed at, never both.

**A key is computed from the entity chain, not from the element chain.** Only entities carry a
`SHORT-NAME`, so only entities contribute a segment: the `AR-PACKAGES`/`ELEMENTS`/`PORTS` wrappers
between a package and its component are structure, not identity, and a key that spelled them would
name a path no AUTOSAR reference could ever match. The chain is walked over structural paths rather
than over parent pointers because an `ElementTree` node has no parent -- and a second parent map
built here would be a second addressing rule, free to disagree with the one the loader recorded.

**A colliding key loses nothing.** A keyed map holds one entity per key, so the second element
sharing a key has nowhere to live -- and recording only the colliding *paths* would keep the fact
and lose the evidence. :func:`partition_by_key` therefore puts **none** of a colliding key's
occurrences in `entities` and **all** of them in `duplicate_entities`, each as a complete record
tagged with the collection it would have landed in. Promoting one would make M3B-2 silently compare
against whichever occurrence this reader happened to see first, and two occurrences that *differ* --
one path declared once as a P-port and once as an R-port -- are a sharper finding than two that
merely coexist.

**Whitespace is normalized once, here, and `xml:space` is honoured.** Leading and trailing
whitespace is stripped and internal runs collapse to one space, so a document that differs from
another only in indentation reads to the same values. `xml:space="preserve"` suppresses that for its
subtree, because a reader that ignored an explicit instruction to leave content alone would silently
rewrite it. `xml:space="default"` inside a preserving subtree turns normalization back on, exactly as
XML says it does. The attribute is honoured for *values* and never for a **key**: a key is normalized
unconditionally, because an identity carrying a line break would compare unequal to the very key it
claims to be. That asymmetry is deliberate and is not argued from where R22-11 permits the attribute
to be written -- `xml:space` is inherited, so a `*-REF` sits in a preserving subtree whenever any
ancestor says so, and a reader designed not to trust the candidate's schema conformance may not lean
on the schema to decide that a shape cannot reach it. The exemption is stated as a rule of this
reader instead, in :func:`reference_is_repaired`, and applies to every key alike.

**Invariance is a property of the projection, never of the graph.** `source.content_hash`, `path`
and `location` describe *bytes*: they are required to change when a document is reordered,
reprefixed or reindented, so "reordering does not change the graph" is false and a test asserting
byte-identical graphs would be unsatisfiable. :func:`semantic_projection` drops every one of them
and sorts what is left -- entities by key, duplicate groups by key, occurrences by `(collection,
serialized record)` rather than by document position, since position is provenance and ordering by
it would reintroduce exactly the order-dependence the projection exists to be free of.

**What this module does not repair.** A `*-REF` becomes the key it names whether or not that key
exists -- a dangling reference is data, and exactly the kind of defect M3B-2 exists to report.
Nothing here rejects a short name that violates the AUTOSAR `Identifier` production, or a reference
that is not a well-formed AUTOSAR path: judging a document against the schema is M3B-1a's job, and
this reader is not a second, weaker validator.

**What it does repair, and why exactly that much.** A key is `/`-joined short names, so a document
whose `SHORT-NAME` carries a `/` would otherwise emit a key that *lies*: a short name `A/B` written
inside package `Pkg` would produce `/Pkg/A/B`, indistinguishable from an entity `B` inside a package
`A` -- and since M3B-2 reconciles on `key`, a candidate document could forge another entity's
identity, or evict a real entity into `duplicate_entities`, by naming an element carefully. Refusing
such a document is not an option either: it would make this reader the second, weaker validator the
plan forbids, and would deny the assessed party a report of its own defect. So the *key* is
repaired and the *defect is kept as data*. Every key segment is escaped by :func:`key_segment` --
`%` first, then `/`, `[` and `]`, each to its percent form, and an empty segment to `%00` -- which is
injective, so no two short names produce one key and `A%2FB` (repaired) stays distinguishable from a
document that really wrote `A%2FB` (escaped again, to `A%252FB`). The record's `short_name` keeps the
document's own spelling, and every repair is listed in the graph's `defects`, which survives into the
projection precisely so a comparison can report it. `entities.qualified_tag` escapes the same way,
for the same reason, on the `|` that separates a namespace URI from a local name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional
from xml.etree.ElementTree import Element

# `canonical_json_bytes` is re-exported for the reason `normalize_text` below is: `candidate.py`
# serializes a connector's endpoints to order them, and `canonical.py` is the module that decides
# what canonical order and canonical bytes mean. One name reached through one module rather than two
# import paths for one function.
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.arxml.entities import (
    MODELLED_COLLECTIONS,
    UNKNOWN_COLLECTION,
    DocumentCensus,
)

# `normalize_text` is re-exported rather than defined here: `entities.py` decides which of
# several `SHORT-NAME`s names an element and must decide it on normalized spellings, and
# `canonical.py` imports `entities.py` -- so the one implementation lives in `loading.py`,
# beside `character_content`, and every caller keeps the name it already used.
from tools.assessment.arxml.loading import Location, character_content, normalize_text

#: The separator a key is joined with, and the prefix every key carries. One name for the character
#: three rules depend on -- key construction, ancestor-chain walking and reference spelling -- so
#: that none of them can be changed without the others noticing.
KEY_SEPARATOR = "/"

#: The two fields that address bytes rather than model. Required on every entity of a graph, absent
#: from every record of a projection, and stated once here because :func:`semantic_projection` is
#: defined as "the graph minus exactly these".
PROVENANCE_FIELDS = ("path", "location")

#: The reserved XML namespace, and the attribute in it that a document uses to say "leave the
#: whitespace in this subtree alone". `expat` resolves the reserved `xml:` prefix without the
#: document declaring it, so this is the spelling that actually reaches an element's attribute map.
XML_NAMESPACE = "http://www.w3.org/XML/1998/namespace"
XML_SPACE_ATTRIBUTE = "{" + XML_NAMESPACE + "}space"

#: The value of `xml:space` that suppresses whitespace normalization for a subtree. The only other
#: value XML defines is `default`, and **anything** that is not `preserve` -- `default`, a typo, a
#: value XML does not permit and a candidate export carries regardless -- normalizes, because
#: refusing the document over it would make this reader a second, weaker validator.
SPACE_PRESERVE = "preserve"

#: How a character a `key` segment may not carry is spelled inside one, **in the order applied**.
#: `%` first, so the scheme is injective: escaping it last would make the repair of `A/B` collide
#: with a document that really wrote `A%2FB`. The spellings are percent-escapes of the characters'
#: own code points, so the repair is reversible by anything that can read one.
KEY_ESCAPES = (("%", "%25"), ("/", "%2F"), ("[", "%5B"), ("]", "%5D"))

#: What an empty key segment is spelled as, and what :func:`file_name` spells an empty basename as.
#: A key's segments are all non-empty by construction -- `/A//B` and `/A/B` would otherwise be two
#: spellings of one key -- and an empty one can only reach here from a reference the document wrote
#: as `/A//B`, `/A/` or `/`. `%00` is unreachable by escaping any character, so it cannot collide
#: with a repaired segment. One constant for both because it answers one question -- how a
#: constrained string of this graph spells "there was nothing here" -- and two spellings of that
#: answer would be two shapes the schemas would have to accept.
EMPTY_SEGMENT_ESCAPE = "%00"

#: Every departure this reader may have to make from the document's own bytes, as the closed
#: vocabulary the graph's `defects` is written against. A defect is **not** a finding and not a
#: verdict: it is the statement that the document held a shape this reader could not carry into the
#: graph unchanged, kept as data so M3B-2 can report it rather than smoothed away where nobody would
#: ever see it.
#:
#: Every kind names a *comparison* between what the document wrote and what the graph carries, never
#: a list of shapes: `short-name-escaped` is "the emitted key does not spell the document's own
#: `SHORT-NAME`" and `reference-escaped` is "the emitted key does not spell the document's own
#: `*-REF`" -- whatever made them differ, escaping a character or anchoring a relative path at the
#: root. A vocabulary entry per repair *shape* would have to grow every time a new route to a
#: rewritten key was found, and the routes found so far were found by review rather than by the
#: reader.
#:
#: Together the kinds are stated over the **whole key chain** rather than over one segment, because
#: that is what a key is. An entity's key is the chain of segments its named ancestors contribute,
#: and the document chooses both which elements contribute and what each contributes -- so the set
#: below has to be closed under both: `short-name-escaped` says a contribution was rewritten,
#: `short-name-dropped` says a name the document wrote contributed nothing at all,
#: `mixed-content-flattened` says a contribution was assembled out of markup rather than read out of
#: character data, and `value-dropped` says the document wrote a value at a place the record reads and
#: the record does not carry it.
#:
#: That last kind is stated over **every** way a written value fails to reach the record, not over "a
#: field stated twice", which is where it started and which the graph schema
#: and the CLI doc have both been widened past. Four routes wear the same fact: a second
#: contradictory sibling; a spelling nested *inside* the element that carries the field, since a
#: connector endpoint's own `OUTER-PORT-REF` text and a `TARGET-P-PORT-REF` written within it are
#: two candidates for one `port_key`; a word no field of that type can hold, such as
#: `<IS-SERVICE>yes</IS-SERVICE>`, where the record carries `null` and the word would otherwise be
#: indistinguishable from an absent element; and a *tag* stating a value the record cannot hold, as
#: `<XYZ-PORT-PROTOTYPE>` does about `direction` in the one record with no `kind`. One kind rather
#: than four, because "the document wrote it here and the record does not carry it" is one fact and a
#: comparator handed four terms for it would have to reconcile them. A **blank** is recorded under
#: none of them: no value was written, so none failed to be carried.
#:
#: **A departure that fits none of these would have to change a key without any element writing
#: anything -- which is exactly what an omitted `SHORT-NAME` does, and is this reader's documented
#: boundary rather than a hole.** An `AR-PACKAGE` carrying no `SHORT-NAME` at all contributes no
#: segment and shifts every key beneath it, and no kind here names it, because there is nothing
#: written to name: a kind for it would have to say *which tags ought to be named*, which is schema
#: knowledge this reader does not have and may not grow. Such a document is invalid against R22-11,
#: so `xavet arxml validate` is what detects it and M3B-2 is what notices the entity it expected is
#: gone; for an untrusted candidate, `read` is composed with `validate` rather than trusted alone.
#: Within the sentence "what the document wrote", the set is closed: every element whose local name
#: is `SHORT-NAME` is either carried as some element's name or reported here.
DEFECT_SHORT_NAME_ESCAPED = "short-name-escaped"
DEFECT_SHORT_NAME_DROPPED = "short-name-dropped"
DEFECT_REFERENCE_ESCAPED = "reference-escaped"
DEFECT_QUALIFIED_TAG_ESCAPED = "qualified-tag-escaped"
DEFECT_LINE_BREAK_IN_VALUE = "line-break-in-value"
DEFECT_MIXED_CONTENT_FLATTENED = "mixed-content-flattened"
DEFECT_VALUE_DROPPED = "value-dropped"
DEFECT_KINDS = (
    DEFECT_LINE_BREAK_IN_VALUE,
    DEFECT_MIXED_CONTENT_FLATTENED,
    DEFECT_QUALIFIED_TAG_ESCAPED,
    DEFECT_REFERENCE_ESCAPED,
    DEFECT_SHORT_NAME_DROPPED,
    DEFECT_SHORT_NAME_ESCAPED,
    DEFECT_VALUE_DROPPED,
)

#: How a character the graph's `file_name` may not carry is spelled inside one, **in the order
#: applied**. The same `%`-first discipline :data:`KEY_ESCAPES` follows, for the same reason, and for
#: the characters that field excludes rather than the ones a key does: `\` names a directory on the
#: platform that uses it, and a line break is excluded from every constrained string in the graph.
#: A basename is the *operator's* filesystem rather than the document's bytes, so an escape here is
#: not a defect: nothing the assessed party wrote is being repaired, and an entry in `defects`
#: naming a departure the document did not make would be exactly the false record `defects` exists
#: to be free of.
FILE_NAME_ESCAPES = (("%", "%25"), ("\\", "%5C"), ("\r", "%0D"), ("\n", "%0A"))

#: Every collection an occurrence may be tagged with: the eight modelled ones plus `unknown`. The
#: same union the graph schema discriminates its occurrence `oneOf` on, derived from
#: `entities.MODELLED_COLLECTIONS` rather than restated, so a ninth collection cannot exist here and
#: be missing there.
OCCURRENCE_COLLECTIONS = MODELLED_COLLECTIONS + (UNKNOWN_COLLECTION,)

# --------------------------------------------------------------------------
# Escaping: a key that stays unambiguous whatever the document named things.
# --------------------------------------------------------------------------


def key_segment(segment: str) -> str:
    """One `SHORT-NAME` as a key carries it: escaped where it would otherwise make the key lie.

    Four characters and one shape cannot survive into a key unchanged. `/` is the separator, so a
    short name carrying one would make `/Pkg/A/B` mean either "entity `A/B` in `Pkg`" or "entity `B`
    in package `A`" -- and since M3B-2 reconciles on the key, that ambiguity is an identity forgery a
    candidate document could perform on purpose. `[` and `]` are excluded from a key so that a
    *structural path* can never be written where an identity is required. An empty segment would make
    `/A//B` and `/A/B` two spellings of one key. And `%` is escaped **first**, which is what makes the
    whole scheme injective: a document that really wrote `A%2FB` reads as `A%252FB` and stays
    distinguishable from the repair of a document that wrote `A/B`.

    A repaired key is not a silent repair: the record keeps the document's own `short_name`, and the
    graph's `defects` names every escape performed. Nothing is guessed at and nothing is dropped --
    the escape is reversible, so a consumer holding only the key can still recover the name.
    """
    for character, escape in KEY_ESCAPES:
        segment = segment.replace(character, escape)
    return segment or EMPTY_SEGMENT_ESCAPE


def file_name(name: str) -> str:
    """One basename as the graph's `source.file_name` carries it: escaped where the field's own
    shape has no spelling for it.

    A file name comes from the operator's command line rather than from the document, and it is
    still not free-form: `source.file_name` excludes `/`, `\\` and a line break, so a document read
    from a file whose name carries one of the latter two -- both of which POSIX permits -- would make
    this reader print a graph its own committed schema rejects, at exit 0, into an evidence bundle.
    Escaped, the name stays a name, stays reversible, and stays a *basename*: the directory it was
    read from never enters the graph, which is the rule this field exists for.
    """
    for character, escape in FILE_NAME_ESCAPES:
        name = name.replace(character, escape)
    # And the empty result is spelled, exactly as an empty key segment is: the field is declared
    # `minLength: 1`, so a basename that came back empty would be the same "a graph its own
    # committed schema rejects, at exit 0" this function exists to prevent, one shape further along.
    return name or EMPTY_SEGMENT_ESCAPE


def reference_segments(text: str) -> list[str]:
    """A `*-REF` value split into the segments a key is joined from, leading separator dropped.

    The separator is the document's, not this module's: inside a reference a `/` really does end a
    segment, so it is *not* escaped there -- which is why a reference naming an entity whose short
    name carried a `/` cannot resolve to that entity's repaired key. That is the document's own
    ambiguity, faithfully preserved rather than guessed at, and it is reported as a dangling
    reference exactly as any other unresolvable one is.
    """
    normalized = normalize_text(text)
    trimmed = normalized[1:] if normalized.startswith(KEY_SEPARATOR) else normalized
    return trimmed.split(KEY_SEPARATOR)


def reference_key(text: Optional[str]) -> Optional[str]:
    """A `*-REF` value read as the key it names, or `None` when the document names nothing.

    Whitespace-normalized, guaranteed a leading separator, escaped segment by segment through
    :func:`key_segment`, and **not resolved**: a reference to a key the document never defines still
    becomes that key, because refusing it would deny M3B-2 the evidence of exactly the defect it
    exists to report. `None` therefore means the reference is *absent* -- never that it failed to
    resolve -- which is the distinction the graph schema's `nullable_key` is documented to preserve.
    """
    if text is None:
        return None
    if not normalize_text(text):
        return None
    # `text` rather than the normalized spelling: `reference_segments` normalizes what it is given,
    # and normalizing twice is one rule applied in two places, which is how the two come to disagree.
    return KEY_SEPARATOR + KEY_SEPARATOR.join(
        key_segment(segment) for segment in reference_segments(text)
    )


def reference_is_repaired(text: str) -> bool:
    """Whether spelling `text` as a key changed what the document wrote -- **one comparison, of the
    document's own text against the key this module emits for it**.

    Not a list of the repairs anyone thought of. A predicate enumerating conditions can only report
    the routes its author foresaw, and this one has already been overtaken twice: it checked the
    per-segment escapes, so a reference written relative -- `If` inside `/Pkg`, which
    :func:`reference_key` anchors to `/If`, a key that may name a *different* real entity -- came out
    rewritten with `defects` empty and no way for a comparator to learn the document had not spelled
    it that way. Comparing the emitted key against the text it came from cannot miss a route, because
    a route that changes the key without changing this comparison does not exist.

    The one exemption is whitespace, and it is applied by comparing against `normalize_text(text)`
    rather than against `text`: normalization is a universal, documented rule of this reader -- an
    indented document and a one-line document must read alike -- so it is the *normalized* spelling
    that counts as what the document said. Universal means universal: a `*-REF` written inside an
    `xml:space="preserve"` subtree is normalized into its key like any other, and that is not
    reported, where a *value* read from the same subtree keeps its line break and is. The two are one
    decision -- a key must be comparable to itself, a value is the document's to spell -- and the
    exemption is a rule of this reader rather than a claim that R22-11 never puts the attribute above
    a reference, which would be leaning on a schema this reader is written not to trust and would in
    any case be wrong: `xml:space` is inherited, so it never has to be written on the `*-REF` at all.

    `False` for a blank reference, because :func:`reference_key` returns `None` for one. A
    whitespace-only `*-REF` names *nothing*: the record carries `null`, and reporting a repair
    against a field holding `null` would be a false entry in an assessment artifact, which is worse
    than no defects block at all.
    """
    key = reference_key(text)
    return key is not None and key != normalize_text(text)


def short_name_is_repaired(raw: str, key: str) -> bool:
    """Whether the `key` this reader emitted spells `raw`, the document's own `SHORT-NAME`,
    differently -- the identity half of the same single comparison :func:`reference_is_repaired` is.

    `key`'s last segment *is* this entity's name as the key carries it, so the test reads the emitted
    artifact rather than recomputing the derivation: a check that recomputed `key_segment(
    normalize_text(raw))` and compared it to `raw` would compare a derived value against the value it
    was derived from, and any corruption *upstream* of both -- a truncated capture, a name taken from
    the wrong `SHORT-NAME` -- would leave the two equal and the departure unreportable by
    construction. That is not a hypothetical: it is how mixed content in a `SHORT-NAME` evicted a real
    entity into `duplicate_entities` with `defects` empty.

    Combined with a complete capture (:func:`loading.character_content`) this is what makes the
    reader's central claim checkable: two entities can share one key only if they share one raw name,
    since a key differing from its raw name is reported here, and :func:`key_segment` is injective.
    """
    return key.rsplit(KEY_SEPARATOR, 1)[-1] != raw


def defect(kind: str, key: Optional[str], field_name: str, raw: str) -> dict[str, Any]:
    """One departure, in the shape the graph's `defects` carries it.

    Four fields and no address. `key` names the entity the departure was read from (or `null` for
    one read from a structural node, which has no identity of its own), `field` names where in that
    entity's record it lives, and `raw` is the document's own value -- so a defect is self-describing
    without a `path` or a `location`, which is what lets the **same** block survive into the
    provenance-free projection. M3B-2 compares projections, so a departure that lived only in the
    graph would be invisible to exactly the comparison that exists to report it.
    """
    if kind not in DEFECT_KINDS:
        raise ValueError(f"unknown defect kind: {kind!r}")
    return {"defect": kind, "key": key, "field": field_name, "raw": raw}


def defect_order(entry: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """The order defects are serialized in: never document position, which is provenance."""
    return (entry["defect"], entry["key"] or "", entry["field"], entry["raw"])


def sorted_defects(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """`entries` deduplicated and sorted, which is what makes the block a *set* of departures.

    Deduplicated because a vendor namespace carrying a `|` is escaped once per element it appears on,
    and four hundred identical entries would say nothing four hundred times. Sorted for the reason
    every other collection here is: order is a property of this writer, never of the document.
    """
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for entry in entries:
        unique.setdefault(defect_order(entry), dict(entry))
    return [unique[key] for key in sorted(unique)]


class TextReader:
    """Whitespace-normalized text values for one already-loaded document.

    A small object rather than free functions because `xml:space` is *inherited*: whether an
    element's text is normalized depends on an ancestor's attribute, and an `ElementTree` node
    carries no parent pointer to consult. The map is built once by a single walk from the root, so
    the inheritance is resolved where the tree is actually available rather than rediscovered at
    every read.
    """

    def __init__(self, root: Element) -> None:
        # Only the *preserving* elements are held, never one entry per element: this walk runs over
        # a document an assessed party supplied, up to the loader's element cap, and a map with a
        # row per element would add a per-element cost to a read on top of the one that cap was
        # calibrated for. The common answer -- "normalize" -- is the default, so the usual document
        # leaves this set empty.
        self._preserved: set[Element] = set()
        stack: list[tuple[Element, bool]] = [(root, False)]
        while stack:
            element, inherited = stack.pop()
            declared = element.get(XML_SPACE_ATTRIBUTE)
            preserved = inherited if declared is None else declared == SPACE_PRESERVE
            if preserved:
                self._preserved.add(element)
            for child in element:
                stack.append((child, preserved))

    def preserves_space(self, element: Element) -> bool:
        """Whether `element` sits in a subtree a document asked to be left alone."""
        return element in self._preserved

    def text(self, element: Element) -> Optional[str]:
        """`element`'s own character data, normalized unless its subtree preserves whitespace.

        `None` when the element carries no character data at all, which is the graph's spelling of
        "the document states nothing here" -- distinct from an element that states an empty value.

        **All** of the element's character data, through :func:`loading.character_content`, and not
        `element.text` alone: a modelled leaf with mixed content (`<CATEGORY>a<X/>b</CATEGORY>`)
        reads as `ab`, not as `a`. Reading only the first fragment was the older decision, justified
        by R22-11 declaring every element this reader takes a value from with simple content -- but
        that argument says the shape is a schema violation, not that dropping half of it is safe, and
        this reader is not run only behind M3B-1a's validator. A value silently cut at a child element
        is a departure from the document's bytes with nothing in `defects` to say so, which the whole
        point of that block is to make impossible. Reading the content completely leaves no departure
        to report: nothing is dropped, so there is nothing to report dropping. Identity is read the
        same way and for a sharper reason (:func:`loading.character_content`).

        `xml:space` is taken from the element the value is read *from*, which is the element the
        graph attributes the value to. A descendant re-declaring the attribute inside a value is
        therefore not consulted, and the earlier justification for that -- "a shape R22-11 cannot
        produce, since these elements have no element content to declare it on" -- is **false** and
        was checked against the official schema: `IS-SERVICE` is typed `AR:BOOLEAN-VALUE-VARIATION-
        POINT`, `mixed="true"` with an unbounded choice of formula and variation-point groups, and it
        is declared on the `PORT-INTERFACE` group, i.e. on every interface this reader models. A
        legitimate R22-11 document really can put element children inside a value. The rule stands on
        its own merits instead: the graph attributes the value to *this* element, so this element's
        answer to "leave my whitespace alone" is the one that governs it, and a descendant that said
        otherwise would be asking for a value it does not own. Where such a descendant exists at all,
        the caller reports the flattening (`mixed-content-flattened`), so the reinterpretation is
        visible rather than assumed away.
        """
        raw = character_content(element)
        if raw is None:
            return None
        return raw if self.preserves_space(element) else normalize_text(raw)


# --------------------------------------------------------------------------
# Identity and address.
# --------------------------------------------------------------------------


def canonical_keys(census: DocumentCensus) -> dict[str, str]:
    """Every entity's canonical key, keyed by the entity's structural path.

    The key is the `/`-joined chain of `SHORT-NAME` values of the entity and of its **entity**
    ancestors, whitespace-normalized, escaped through :func:`key_segment`, with no positional index
    -- so two entities named alike under different parents get different keys, and the same entity
    read out of a reordered document gets the same one.

    Escaped rather than joined raw, because a short name carrying a `/` would otherwise produce a key
    that names a *different* entity: `A/B` inside `Pkg` would read as `/Pkg/A/B`, which is also what
    an entity `B` inside a package `A` is called. The document's own spelling is not lost -- it is
    what the record's `short_name` holds -- and the escape is reported in the graph's `defects`.

    The chain is walked by trimming structural paths rather than by following parent pointers: the
    loader recorded the path with the statement that built it, an `ElementTree` node has no parent,
    and a second ancestry rule computed here would be free to disagree with the one every location
    in the document is addressed by.
    """
    names = {
        item.path: key_segment(normalize_text(item.short_name or "")) for item in census.entities
    }
    keys: dict[str, str] = {}
    for item in census.entities:
        segments: list[str] = []
        path = item.path
        while path:
            name = names.get(path)
            if name is not None:
                segments.append(name)
            path = path.rsplit(KEY_SEPARATOR, 1)[0]
        keys[item.path] = KEY_SEPARATOR + KEY_SEPARATOR.join(reversed(segments))
    return keys


def location_block(location: Location) -> dict[str, int]:
    """The loader's :class:`Location` as the graph carries it.

    One line, and it exists so that exactly one place in this package decides that a location is
    `{line, column}`: every entity and every duplicate occurrence carries the same block, and two
    spellings of it would be two shapes the schema would have to accept.
    """
    return {"line": location.line, "column": location.column}


# --------------------------------------------------------------------------
# Partition: which keys are entities, and which are collisions.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EntityCandidate:
    """One element the reader has identified, named and described, before anything is decided about
    whether its key is unique.

    Deliberately not "an entity": whether this record ends up in `entities` or as one occurrence of a
    duplicate group is a property of the *document*, not of the element, and is not knowable until
    every element has been read. `collection` is one of :data:`OCCURRENCE_COLLECTIONS`, `unknown`
    included, so an element the reader does not model travels through the same partition as one it
    does and cannot be silently promoted to fit.
    """

    key: str
    collection: str
    record: Mapping[str, Any]
    path: str
    location: Location

    def address(self) -> dict[str, Any]:
        """This candidate's provenance block, in the shape the graph carries it."""
        return {"path": self.path, "location": location_block(self.location)}

    def entity(self) -> dict[str, Any]:
        """The record plus its address: what `entities` and `unknown_entities` hold."""
        entity = dict(self.record)
        entity.update(self.address())
        return entity

    def occurrence(self) -> dict[str, Any]:
        """The tagged, addressed occurrence a duplicate group holds."""
        occurrence: dict[str, Any] = {"collection": self.collection, "record": dict(self.record)}
        occurrence.update(self.address())
        return occurrence


@dataclass(frozen=True)
class PartitionedEntities:
    """The three key-shaped halves of a graph, with every candidate accounted for exactly once.

    `entities` always carries all eight modelled collections, empty ones included, so a consumer
    never has to distinguish "this document has no connectors" from "this reader forgot to say".
    """

    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    unknown_entities: dict[str, Any] = field(default_factory=dict)
    duplicate_entities: list[dict[str, Any]] = field(default_factory=list)


def occurrence_order(occurrence: Mapping[str, Any]) -> tuple[str, bytes]:
    """The order occurrences are serialized in: `(collection, canonical-JSON record)`.

    Never document position, which is provenance: ordering by it would make the projection of a
    reordered document differ from the projection of the document it reorders, which is precisely
    what the projection exists to be free of. Two occurrences agreeing on both halves are
    indistinguishable once their addresses are dropped, so the tie is unobservable in the bytes this
    order exists to stabilize.
    """
    return (occurrence["collection"], canonical_json_bytes(occurrence["record"]))


def partition_by_key(candidates: Iterable[EntityCandidate]) -> PartitionedEntities:
    """Split `candidates` into modelled entities, unknown entities and duplicate groups.

    A key carried by exactly one candidate lands in `entities` under its collection, or in
    `unknown_entities` when that collection is `unknown`. A key carried by two or more lands in
    `duplicate_entities` **in full** -- every occurrence, complete, tagged with its own collection --
    and in `entities` not at all. The `- 1` a shape that promoted one occurrence would need is
    exactly what hid the record such a shape was dropping, and an ambiguous key cannot be compared
    anyway: promoting one would make M3B-2 compare against whichever occurrence this reader happened
    to see first.

    Everything is emitted in canonical order -- collections by key, groups by key, occurrences by
    :func:`occurrence_order` -- because serialization order is a property of this writer, and a graph
    whose order depended on the document would carry document order into the projection.
    """
    grouped: dict[str, list[EntityCandidate]] = {}
    for candidate in candidates:
        if candidate.collection not in OCCURRENCE_COLLECTIONS:
            raise ValueError(f"unknown occurrence collection: {candidate.collection!r}")
        grouped.setdefault(candidate.key, []).append(candidate)

    entities: dict[str, dict[str, Any]] = {name: {} for name in MODELLED_COLLECTIONS}
    unknown: dict[str, Any] = {}
    duplicates: list[dict[str, Any]] = []
    for key in sorted(grouped):
        occurrences = grouped[key]
        if len(occurrences) > 1:
            duplicates.append(
                {
                    "key": key,
                    "occurrences": sorted(
                        (candidate.occurrence() for candidate in occurrences),
                        key=occurrence_order,
                    ),
                }
            )
            continue
        only = occurrences[0]
        if only.collection == UNKNOWN_COLLECTION:
            unknown[key] = only.entity()
        else:
            entities[only.collection][key] = only.entity()
    return PartitionedEntities(
        entities=entities, unknown_entities=unknown, duplicate_entities=duplicates
    )


# --------------------------------------------------------------------------
# The semantic projection.
# --------------------------------------------------------------------------


def without_provenance(record: Mapping[str, Any]) -> dict[str, Any]:
    """`record` with exactly :data:`PROVENANCE_FIELDS` removed, and nothing else touched."""
    return {name: value for name, value in record.items() if name not in PROVENANCE_FIELDS}


def semantic_projection(graph: Mapping[str, Any]) -> dict[str, Any]:
    """The provenance-free projection of `graph`, as a pure function of it.

    `source`, `unmodelled_nodes`, `path` and `location` are dropped: all four describe bytes, all
    four *must* change when a document is reordered, and what is left is the model two documents
    agree on when they say the same thing differently. What survives is everything a comparison can
    be about -- including each duplicate occurrence's `collection` tag and whole record, since a
    comparison that cannot see *how* two declarations differ, or that they differ in *kind*, can only
    report that they differ at all, and including `defects`, which carries no address for exactly
    this reason: a departure invisible to the comparison would be a defect nobody could ever report.

    Idempotent by construction: a projection is a graph missing only the parts this function
    already removes, and the orderings it imposes are stable under a second application. That is
    what lets M3B-2 hold "the projection" as one value rather than as "the projection of whatever
    this came from".

    `schema_version` is *required* rather than defaulted, and it is the one field read that way: a
    projection labelled with a version its graph never claimed would be a lie about which schema
    describes it, where an absent collection is merely a graph with nothing in it.
    """
    if "schema_version" not in graph:
        raise ValueError("the graph carries no schema_version, so its projection has no version")
    entities = graph.get("entities", {})
    return {
        "schema_version": graph["schema_version"],
        "entities": {
            collection: {
                key: without_provenance(entity)
                for key, entity in sorted(entities.get(collection, {}).items())
            }
            for collection in MODELLED_COLLECTIONS
        },
        "unknown_entities": {
            key: without_provenance(entity)
            for key, entity in sorted(graph.get("unknown_entities", {}).items())
        },
        "duplicate_entities": [
            {
                "key": group["key"],
                "occurrences": sorted(
                    (
                        {
                            "collection": occurrence["collection"],
                            "record": dict(occurrence["record"]),
                        }
                        for occurrence in group["occurrences"]
                    ),
                    key=occurrence_order,
                ),
            }
            for group in sorted(graph.get("duplicate_entities", ()), key=lambda group: group["key"])
        ],
        "defects": sorted_defects(graph.get("defects", ())),
    }


def projection_bytes(projection: Mapping[str, Any]) -> bytes:
    """A projection as the bytes two projections are compared *as*.

    Equality of projections is decided on bytes rather than on a comparator of this project's own,
    because a comparator is free to overlook a difference and bytes are not. Canonical JSON, the
    same serialization `_canonical_json.py` already gives every digest in this tree, so the answer
    does not depend on how either projection was built or parsed.
    """
    return canonical_json_bytes(projection)
