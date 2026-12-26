"""Entity classification and the counting invariants that keep a read honest.

This module answers one question about an element -- *is this a thing a comparison can be about?* --
and then states, as executable predicates, the arithmetic that says nothing was lost while answering
it for a whole document. It builds no graph: keys, paths and the record shapes are task 3's, and the
reader that assembles them is task 4's. What lives here is the classification both of them rest on,
because a wrong answer here is silent everywhere else.

Seven decisions are worth the words:

**An entity is namespace-aware, not local-name-shaped.** An element is an entity when it sits in a
recognized AUTOSAR namespace *and* carries its own `SHORT-NAME`. Matching on the local name alone is
wrong exactly where a candidate export differs from the file this project wrote: tool vendors put
extensions in their own namespace, so a `<vendor:SHORT-NAME>` would hand a vendor node an AUTOSAR
identity, and a vendor element that happens to be called `PORT-PROTOTYPE` would be modelled as an
AUTOSAR port. The prefix, by contrast, carries no meaning at all -- `xmlns=` and `xmlns:ar=` are two
spellings of one document -- so recognition is by URI and is blind to how it was declared.

**And it is a claim about the whole ancestry, not about one tag.** An element with a
foreign-namespace *ancestor* is not an entity either, however AUTOSAR its own tag and its own
`SHORT-NAME` are. R22-11 declares no `xsd:any` at all, so an AUTOSAR entity nested inside a vendor
wrapper is not a legitimate shape in the first place, and classifying one would let a vendor
extension supply an AUTOSAR entity's model content -- a port inside `<v:EXT>` landing in its
component's `ports` list, from inside a block the same graph counts as vendor content.
:func:`classify_document` therefore carries the answer down the walk, and it is the only place the
rule is applied: `candidate._within` stops at the same boundary for values, and two implementations
of one rule are two rules.

**"Its own" is a structural claim, not a search.** The `SHORT-NAME` must be a *direct child*.
Anything looser makes every ancestor of a named element an entity too, which on the reference would
promote the `AR-PACKAGES`/`ELEMENTS` wrappers and the root itself -- and the completeness identity
would still balance, because both of its sides would be wrong together. That is the failure this
module's split between an entity and a structural node exists to make impossible.

**A blank `SHORT-NAME` is not one carried -- but a blank one does not speak for a real one, and an
uncarried name is still a name the document wrote.** An element whose short names are *all* empty or
all whitespace is classified as a structural node rather than as an entity with an unusable identity:
the graph schema requires a non-empty `short_name` on every record, so the alternative is a document
this reader can classify but not describe. Where a blank one is followed by a real one, though, the
real one is the name. Taking the first `SHORT-NAME` unconditionally handed a document a way to
*erase* an entity: `<SHORT-NAME/>` prepended made the element nameless, a nameless element is a
structural node, and the real name reached neither the graph nor its `defects`. Which of several
non-blank ones is carried is the **smallest** spelling and never the first, so that swapping two
`SHORT-NAME` siblings cannot change every key beneath the element. The same predicate drives both
sides of every identity below, so the arithmetic stays exact either way.

That classification is where the reasoning used to stop, and stopping there was wrong. A key is the
chain of segments its **named ancestors** contribute, so an element that carries no usable name does
not merely fail to be an entity -- it is a level that disappears out of every key beneath it. A
package whose only `SHORT-NAME` is blank, or is in a vendor namespace, emits its component at
`/Victim` rather than `/Pkg/Victim`, where it can collide with an unrelated real package and be
evicted out of `entities` into `duplicate_entities` with `defects` empty. So every `SHORT-NAME` the
document wrote and this graph does not carry is recorded, whatever stopped it from being carried:
blank, foreign-namespaced, second, written under an ancestor that disqualifies it, or written where
no naming scan ever looked -- inside a foreign-namespace element, which the scan above never runs
for. The rule is closed over the **document** and not over the elements a scan reaches: every element
whose local name is `SHORT-NAME` is either carried as some element's name or recorded as dropped.

**What this does not cover, and will not.** An element that writes **no** `SHORT-NAME` at all loses
exactly the same level out of every key beneath it, and nothing here reports it, because there is
nothing written to report. Neither does the mirror image -- a `SHORT-NAME` written on a container
R22-11 says has none, which makes that container an entity and *adds* a level to every key beneath
it. The two are one boundary and not two: reporting either needs the same table of which tags carry
a name, which is schema knowledge this module deliberately does not have -- a reader that grew it
would be a second, weaker validator, disagreeing with the real one wherever nobody tested. R22-11
requires a `SHORT-NAME` on every identifiable element and declares no `xsd:any`, so such a document
is invalid, `xavet arxml validate` is the verb that detects it, and a comparison against the
reference is what notices the entity it expected is gone. For an untrusted candidate, a read is
composed with a validation rather than trusted alone.

**And an identity is captured completely, or it is not captured -- but a complete capture of markup
is a decision, not a reading.** A `SHORT-NAME`'s value is all of its character data
(:func:`loading.character_content`), never `element.text`: an `ElementTree` node splits
`Twin<X/>Extra` across its own text and the child's tail, and a reader taking the first fragment
feeds `Twin` to the key *and* to the record, where the two agree about a name the document never
wrote and no comparison between them can notice. Completeness here is what makes the repair
reporting in `candidate.py` worth anything at all. It is not, however, free: R22-11 types
`SHORT-NAME` as `AR:IDENTIFIER`, which is `xsd:simpleContent`, so a `SHORT-NAME` carrying element
children is a shape the schema cannot produce and this reader has to *choose* a reading for. Reading
all of the character data is that choice, and because the document controls the markup it is a choice
the document can aim -- so it is recorded (`flattened_short_names`) rather than performed silently.
An element that is itself a `SHORT-NAME` is never an entity, for the same reason
(:func:`names_itself`).

**The refusals here extend M3B-1a's rather than reinterpreting them.** A document whose root is not
in a recognized namespace is refused, not read into a graph with zero entities -- an empty result is
indistinguishable from a document that genuinely models nothing, and an assessor may conclude
nothing from either. `loading.py` owns a closed set of nine refusal reasons and its own suite pins
that count, so this refusal gets a reason of its own here and a :class:`CandidateLoadError` that
*is* a :class:`loading.LoadError`: every `except LoadError` already written keeps catching it, and no
caller has to learn a second exception hierarchy to notice that a document was refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Union
from xml.etree.ElementTree import Element

from tools.assessment.arxml import loading
from tools.assessment.arxml.loading import (
    LoadedDocument,
    Location,
    local_name,
    namespace_uri,
)

#: The AUTOSAR schema namespaces this reader recognizes, whatever prefix declares them. Only
#: `r4.0` today -- the 4.x line, which is what both reference documents and every R22-11 export
#: declare -- and a set rather than a constant because recognizing a second line later is adding a
#: URI here, not rewriting the rule that consults it. An element outside these is never modelled as
#: AUTOSAR, however it is named.
AUTOSAR_NAMESPACES = frozenset({"http://autosar.org/schema/r4.0"})

#: The `|` a namespace-qualified tag is spelled with, and how a `|` (or a `%`) *inside* either half
#: is escaped so that the spelling stays the pair it claims to be. `%` first, which is what makes the
#: scheme injective -- the same rule, for the same reason, as `canonical.KEY_ESCAPES`; it lives here
#: rather than there because `qualified_tag` is the one place that spells a tag, and `canonical.py`
#: imports this module rather than the other way round.
TAG_SEPARATOR = "|"
TAG_ESCAPES = (("%", "%25"), (TAG_SEPARATOR, "%7C"), ("\r", "%0D"), ("\n", "%0A"))

#: Every character :data:`TAG_ESCAPES` has a spelling for, as one string to test membership against.
#: A line break is in the set because XML attribute-value normalization preserves a *character
#: reference*: `xmlns:v="urn:vendor&#10;weird"` really does deliver a namespace URI carrying a
#: newline, and the graph's `qualified_tag` pattern forbids one -- so an unescaped tag would make
#: this reader print a graph its own committed schema rejects, at exit 0, with nothing in `defects`
#: to say so.
TAG_ESCAPED_CHARACTERS = "".join(character for character, _ in TAG_ESCAPES)

#: The local name of the element that gives an AUTOSAR element its identity. It must be in a
#: recognized namespace itself, which is what stops a `<vendor:SHORT-NAME>` from naming its parent.
SHORT_NAME_TAG = "SHORT-NAME"

#: Every element `candidate.py` reads a modelled **value** out of: the four `_Reading.value` reads
#: and the `VT` literals `_Reading.texts` reads. `SHORT-NAME` is the fifth and is spelled separately,
#: as :func:`names_itself`, because a name is the one value that also decides an element's identity.
#:
#: R22-11 types four of the five as `xsd:simpleContent` extensions -- `CATEGORY` as
#: `CATEGORY-STRING`, `IDENTIFIER`, `NMTOKEN-STRING`, `CALPRM-AXIS-CATEGORY-ENUM` or
#: `ASAM-RECORD-LAYOUT-SEMANTICS` depending on who carries it, `SYMBOL` as `SYMBOL-STRING`,
#: `C-IDENTIFIER` or `AR:IDENTIFIER`, `VT` as `VERBATIM-STRING` or `STRING` -- so a legitimate one has
#: no element children at all. **Two** of the five have a spelling that does: `IS-SERVICE` is
#: `BOOLEAN-VALUE-VARIATION-POINT`, `mixed="true"` and admitting the formula groups, so it may
#: legally carry a `SYSC-REF` or a `SYSC-STRING-REF`; and `PERIOD`, besides `TIME-VALUE` and
#: `POSITIVE-INTEGER`, is twice typed `MULTIDIMENSIONAL-TIME`, a `mixed="false"` complex type with
#: `CSE-CODE` and `CSE-CODE-FACTOR` element children, in the `PERIODIC-EVENT-TRIGGERING` and
#: `SPORADIC-EVENT-TRIGGERING` groups. Neither exception costs a legitimate document anything here,
#: because none of the four elements those two admit is a reference or a value this reader reads.
VALUE_ELEMENTS = frozenset({"CATEGORY", "SYMBOL", "PERIOD", "IS-SERVICE", "VT"})

#: Every element `candidate.py` reads a modelled **key** out of by name -- `_Reading.reference` and
#: the fixed-name half of `_Reading.reference_among`. A `*-REF`'s complete character content *is* a
#: value by this reader's own definition, read through `canonical.reference_key`, so the rule that
#: keeps a value's content out of the model has to cover these too; leaving them out was route eight,
#: with `<COMPU-METHOD-REF><TYPE-TREF>/Pkg/Smuggled</TYPE-TREF></COMPU-METHOD-REF>` substituting a
#: type the reader then carried with `defects` empty.
#:
#: An explicit set of names rather than a `-REF` suffix test, for two reasons that pull in opposite
#: directions and are both fatal to the suffix. It is too narrow: `"TYPE-TREF".endswith("-REF")` is
#: `False`, so the largest reference this reader reads would be missed -- and with it the whole
#: `*-TREF` class. And it is too wide in the other direction: R22-11 declares 911 elements whose name
#: ends `-REF`, of which this set and :func:`reads_a_value`'s two endpoint families cover 64, so a
#: suffix test would also stop at the other 847 this reader never reads -- `MAPPING-REF`, `SYSC-REF`,
#: `ECU-INSTANCE-REF` and the rest -- widening a security boundary by accident rather than by
#: decision. (`*-IREF` is *not* an argument here: `"PROVIDER-IREF".endswith("-REF")` is `False`, the
#: last four characters being `IREF`, so a suffix test never reached an instance reference at all.
#: The 100 `-IREF` composites R22-11 declares are safe by construction, and `reads_a_value`'s
#: `TARGET-`/`-PORT-REF` families exclude them by the same hyphen arithmetic.) Every name here was
#: checked against `AUTOSAR_00051.xsd` and is `xsd:simpleContent` in every declaration of it.
REFERENCE_ELEMENTS = frozenset(
    {
        "PROVIDED-INTERFACE-TREF",
        "REQUIRED-INTERFACE-TREF",
        "PROVIDED-REQUIRED-INTERFACE-TREF",
        "INTERFACE-REF",
        "TYPE-TREF",
        "COMPU-METHOD-REF",
        "UNIT-REF",
        "START-ON-EVENT-REF",
        "CONTEXT-COMPONENT-REF",
    }
)

#: The two *families* of endpoint port spelling, which `candidate._endpoint` matches by shape rather
#: than by name because AUTOSAR spells the target of an instance reference after the port's kind
#: (`TARGET-P-PORT-REF`, `TARGET-R-PORT-REF`) and a delegation or pass-through connector names its
#: outer port with the endpoint element itself (`OUTER-PORT-REF`, `PROVIDED-OUTER-PORT-REF`,
#: `REQUIRED-OUTER-PORT-REF`). They are spelled here, once, and `_endpoint` matches against these
#: same three constants: a stopping rule and a reading rule stated separately are two rules, and this
#: whole finding is what happens when they drift apart. Every `TARGET-*-REF` and every `*-PORT-REF`
#: R22-11 declares -- 38 and 23 of them respectively -- is `xsd:simpleContent`, so no legitimate
#: document has an element child inside one to lose.
ENDPOINT_PORT_PREFIX = "TARGET-"
REFERENCE_SUFFIX = "-REF"
PORT_REFERENCE_SUFFIX = "-PORT-REF"

#: This module's own refusal reason, deliberately **not** added to `loading.LOAD_REFUSAL_REASONS`:
#: that set is M3B-1a's closed vocabulary, its own suite pins its size at nine, and a document with a
#: well-formed `AUTOSAR` root in an unrecognized namespace is refused for a reason M3B-1a never had
#: -- it is not "the root element is wrong", because the root element is exactly right.
REASON_ROOT_NAMESPACE_NOT_RECOGNIZED = "root-namespace-not-recognized"

#: Every reason this package may refuse a candidate document for, in the same closed-set shape
#: `loading.LOAD_REFUSAL_REASONS` has. Disjoint from it by construction: a refusal is either M3B-1a's
#: or this module's, and a reader can tell which by asking which set holds the reason.
CANDIDATE_REFUSAL_REASONS = frozenset({REASON_ROOT_NAMESPACE_NOT_RECOGNIZED})

#: The modelled collections of the graph schema, in its own order. Stated once here because three
#: different invariants iterate them and a fourth spelling of the list would be free to omit one --
#: which is precisely how a whole collection escapes a completeness check.
MODELLED_COLLECTIONS = (
    "components",
    "ports",
    "interfaces",
    "data_types",
    "compu_methods",
    "connectors",
    "runnables",
    "events",
)

#: The occurrence tag for a duplicate whose occurrence would have landed in `unknown_entities`. Not
#: a collection of the graph: `unknown_entities` is keyed separately, and this is the ninth member of
#: the occurrence union rather than a ninth entity map.
UNKNOWN_COLLECTION = "unknown"


class CandidateLoadError(loading.LoadError):
    """A named, complete refusal to read a *candidate* document, carrying one reason from
    :data:`CANDIDATE_REFUSAL_REASONS`.

    A subclass of :class:`loading.LoadError` so that a caller which already handles a refusal keeps
    handling this one -- the CLI maps a refusal to an exit code and a named reason, and two
    hierarchies would mean two mappings free to disagree. It *narrows* the base class's vocabulary
    rather than widening it: `loading.LOAD_REFUSAL_REASONS` is M3B-1a's closed set, asserted to hold
    exactly nine reasons, and this refusal is not one of them. The whole body is therefore one class
    attribute -- an earlier shape copied the base initializer and called `Exception.__init__` to
    step around the membership check, which is a check duplicated in order to be skipped, and it
    left :data:`CANDIDATE_REFUSAL_REASONS` as documentation nothing consulted. Now the set is what
    the inherited check reads, so a reason absent from it cannot be constructed here.
    """

    REFUSAL_REASONS = CANDIDATE_REFUSAL_REASONS


# --------------------------------------------------------------------------
# Naming: an element is a `(namespace URI, local name)` pair, never a bare tag.
# --------------------------------------------------------------------------


# `namespace_uri` and `local_name` are both imported from `loading`, which defines them side by side
# as the one rule they are. They used to be split across the two modules -- `local_name` there,
# `namespace_uri` here -- and the two implementations disagreed about which `}` in a tag is the
# separator, which is how a `}`-bearing vendor URI came to impersonate the AUTOSAR namespace.


def escape_tag_half(half: str) -> str:
    """One half of a namespace-qualified tag, with the separator escaped out of it.

    A vendor may declare any URI at all, `urn:vendor|weird` included, and a histogram keyed by
    `"<uri>|<local>"` would then hold a key that parses two ways. Escaped, `|` means exactly one
    thing in that spelling and the tag stays the pair it claims to be.
    """
    # The membership test first, because this runs once per half of every element in a document up
    # to the loader's element cap, and the answer is "nothing to escape" for every tag but a
    # vendor's oddity. Escaping unconditionally would spend one string scan per escaped character
    # per element to discover that.
    if not any(character in half for character in TAG_ESCAPED_CHARACTERS):
        return half
    for character, escape in TAG_ESCAPES:
        half = half.replace(character, escape)
    return half


def qualified_tag(tag: str) -> str:
    """An element's identity as the pair it really is, spelled `"<namespace-uri>|<local-name>"`.

    The spelling the graph schema's `unmodelled_nodes.tags` is keyed by. Namespace-qualified because
    a vendor extension and an AUTOSAR structural node must stay distinguishable in the histogram --
    discarding the URI here would make M3B-2's `forbid`/`allow-listed`/`report-only` policy
    unimplementable, since it could no longer see that vendor content was present at all.

    Both halves are escaped through :func:`escape_tag_half`, because a vendor may declare
    any URI at all: `xmlns:v="urn:vendor|weird"` would otherwise produce `urn:vendor|weird|EXT`, a
    key that parses two ways and that the graph schema rejects, and `xmlns:v="urn:vendor&#10;weird"`
    -- a character reference, which attribute-value normalization keeps -- a key carrying a line
    break, which that schema forbids outright. Escaped, the separator means one thing and the key
    stays a single line; the escape is reported in the graph's `defects`, so the departure stays
    visible as data.
    """
    return TAG_SEPARATOR.join(
        (escape_tag_half(namespace_uri(tag)), escape_tag_half(local_name(tag)))
    )


def in_autosar_namespace(tag: str) -> bool:
    """Whether `tag` names an element in a recognized AUTOSAR namespace, whatever prefix declared it.

    `expat` consumes namespace declarations and resolves every name to its URI before this module
    sees it, so prefix-insensitivity is not implemented here -- it is inherited, and the tests pin it
    by classifying one document twice, once with `xmlns=` and once with `xmlns:ar=`.
    """
    return namespace_uri(tag) in AUTOSAR_NAMESPACES


def declared_short_name_children(element: Element) -> list[Element]:
    """Every **direct** child of `element` whose *local* name is `SHORT-NAME`, in **any** namespace
    and in document order.

    Namespace-blind on purpose, and it is the only place in this module that is. This is not the
    question "what is this element called" -- that one is namespace-aware, because a
    `<vendor:SHORT-NAME>` may not name an AUTOSAR element. This is the question *"did the document
    try to name this element here?"*, and the answer to it has to be blind to the namespace for the
    same reason the answer to the first one may not be: the document chooses the namespace. A
    package named only by a `<v:SHORT-NAME>` carries no AUTOSAR name, so it contributes no segment to
    any descendant's key -- and every descendant's key therefore loses a level, silently, unless
    something notices that a name was written and not used. This is what notices.
    """
    return [child for child in element if local_name(child.tag) == SHORT_NAME_TAG]


@dataclass(frozen=True)
class ShortNameReading:
    """One element's naming, read once: what it is called, what it was called and is not, and where
    this reader had to flatten markup to get an answer.

    Three fields rather than one because a key is a *chain*, and the document controls both which
    elements contribute a segment to it and what each contributes. Every one of those three answers
    is a departure a comparison has to be able to see:

    * `name` is the spelling that became the element's identity, or `None` when nothing here could.
    * `dropped` is every other `SHORT-NAME` spelling the document wrote on this element -- a second
      one, a blank one, a vendor-namespaced one, and (when the caller says the element may not be
      named at all) the would-be name itself. Each is a name the document wrote and the graph does
      not carry.
    * `flattened` is the captured content of every `SHORT-NAME` here that carried *element* children.
      R22-11 types `SHORT-NAME` as `AR:IDENTIFIER`, which is `xsd:simpleContent`, so a `SHORT-NAME`
      with element content is not a legitimate shape and this reader has to *decide* what it says.
      It reads all of the character data (:func:`loading.character_content`), which is a
      reinterpretation of markup as text -- and one the document can aim: writing
      `<SHORT-NAME>Pkg<SHORT-NAME>Comp</SHORT-NAME></SHORT-NAME>` shifts every descendant's key
      without a single character of the raw name disagreeing with the emitted one.
    """

    name: Optional[str]
    dropped: tuple[str, ...]
    flattened: tuple[str, ...]


def short_name_reading(element: Element, may_be_named: bool = True) -> ShortNameReading:
    """`element`'s naming, read in one pass: :class:`ShortNameReading`.

    The single capture point for an AUTOSAR identity, and it answers every half at once on purpose:
    "which name does this element carry", "which names does it carry besides that one" and "did the
    reader have to flatten markup to read either" are three readings of one list of children, and
    three functions walking it separately are three rules that may disagree about which child was
    taken. Everything downstream -- the classification, the key, the record's `short_name` and the
    departure test that compares the last two -- is fed from here.

    **Complete character content, never `child.text`.** :func:`loading.character_content` explains
    why at length; the short version is that `<SHORT-NAME>Twin<X/>Extra</SHORT-NAME>` splits what the
    document wrote across a child's tail, and a reader taking the first fragment reads `Twin` into
    both the key and the record, where no comparison of the two can ever notice.

    **A non-blank name wins, and every other `SHORT-NAME` is reported.** R22-11 declares `SHORT-NAME`
    once, so a second is a document defect -- and the choice of *which* one to carry is load-bearing
    rather than arbitrary. Taking the first unconditionally let a document erase an entity by
    prepending `<SHORT-NAME/>`: the blank made the element nameless, a nameless element is a
    structural node, and a structural node's dropped names were never even looked at, so `Real` left
    the graph with `defects` empty. Skipping the blank keeps the entity *modelled*, at the key the
    document's only real name spells, which prevents the eviction rather than merely reporting it --
    and the blank is still reported, because "the document said two things here" is the fact.

    **Which non-blank one is a function of the names, never of their order.** The smallest spelling
    wins, exactly as `candidate._Reading.reference_among` picks the smallest key where a document
    states one field twice, and for the same reason: "the first" is a question about document
    position, and the semantic projection -- the artifact a comparison is made on -- exists so that
    two documents differing only in the order they wrote things in compare equal. A first-wins rule
    made swapping two `SHORT-NAME` siblings change every key beneath the element. Neither choice is
    more faithful than the other, since the document contradicted itself and both spellings are
    reported either way; only one of them is independent of where the contradiction was written.

    **A name written and not carried is a name dropped, whatever stopped it.** An element whose
    `SHORT-NAME`s are *all* blank still carries no name and still stays a structural node -- the
    graph schema requires a non-empty `short_name` on every record, so modelling one would produce a
    record no schema accepts -- but it does **not** follow that nothing was lost. What that element
    lost is its *contribution to every descendant's key*: a package whose only `SHORT-NAME` is blank
    is a level that disappears out of every key below it, so a component the document wrote at
    `/Pkg/Victim` is emitted at `/Victim`, where it can collide with an unrelated real package and
    evict it out of `entities` into `duplicate_entities` with nothing to say why. The same holds for a
    name written in a vendor namespace, which is why the scan is
    :func:`declared_short_name_children`, which is namespace-blind, while only a child in a
    recognized AUTOSAR namespace may actually *become* the name. So every spelling that did not
    become the name is reported, blanks and vendor-namespaced names included.

    `may_be_named` is the caller's answer to "may this element be named *at all*" -- `False` for one
    whose ancestry disqualifies it (a foreign-namespace wrapper above it, or a `SHORT-NAME` above it,
    both of which :func:`classify_document` decides). It is a parameter rather than something checked
    here because ancestry is not visible from an `ElementTree` node, and the *effect* belongs here:
    such an element's would-be name joins `dropped`, so "the document named this and the graph does
    not carry it" is stated once, in one place, for every reason it can happen.

    Raw rather than normalized: whitespace normalization is one rule living in `canonical.py`, and a
    second implementation here would be free to disagree with the one that computes the keys.
    """
    children = declared_short_name_children(element)
    texts = tuple(loading.character_content(child) or "" for child in children)
    flattened = tuple(text for child, text in zip(children, texts) if len(child))
    # `normalize_text` rather than `str.strip` decides "blank", here and in
    # `candidate._Reading.value`, which applies the same rule to a modelled value: the two are
    # equivalent on this question, and one spelling of it is what keeps them from ceasing to be.
    # It is also the first half of the ordering key below, so the eligibility test and the choice
    # are asking the same function.
    eligible = [
        index
        for index, (child, text) in enumerate(zip(children, texts))
        if loading.normalize_text(text) and in_autosar_namespace(child.tag)
    ]
    # Ordered on the **normalized** spelling first, so that indentation alone cannot decide which
    # name an element carries -- and on the raw spelling second, so that two children normalizing to
    # one name still resolve to the same one whichever order they were written in.
    chosen = (
        min(eligible, key=lambda index: (loading.normalize_text(texts[index]), texts[index]))
        if (may_be_named and eligible)
        else None
    )
    if chosen is None:
        return ShortNameReading(name=None, dropped=texts, flattened=flattened)
    return ShortNameReading(
        name=texts[chosen],
        dropped=texts[:chosen] + texts[chosen + 1 :],
        flattened=flattened,
    )


def short_name_text(element: Element) -> Optional[str]:
    """The **raw**, complete character content of the element's own `SHORT-NAME`, or `None` when it
    carries none.

    **Direct children only, and in a recognized namespace only.** A descendant search would make
    every ancestor of a named element an entity, and a namespace-blind one would let a
    `<vendor:SHORT-NAME>` name an AUTOSAR-looking parent. Which of several is taken, and what becomes
    of the rest, is :func:`short_name_reading`'s decision -- stated once, there.
    """
    return short_name_reading(element).name


def names_itself(element: Element) -> bool:
    """Whether `element` *is* a `SHORT-NAME` -- an element that spells another element's identity
    rather than being an identity of its own.

    R22-11 types `SHORT-NAME` as `AR:IDENTIFIER`, an `xsd:simpleContent` extension of
    `IDENTIFIER--SIMPLE`, so a legitimate one has no element children at all and can neither be an
    entity nor contain one. Left to the general rule it could be both at once: a `SHORT-NAME` that
    carries a `SHORT-NAME` satisfies "AUTOSAR namespace plus its own direct `SHORT-NAME` child", so
    its text would join its parent's name (the capture is complete, by design) **and** mint a second
    entity at a key the document picks. That is the document holding both halves of the comparison
    again, one level up, and it is why a name's content is never model content.
    """
    return local_name(element.tag) == SHORT_NAME_TAG


def reads_a_value(element: Element) -> bool:
    """Whether `element` is one this reader reads a **value** out of -- a value element
    (:data:`VALUE_ELEMENTS`) or a reference whose character content becomes a key
    (:data:`REFERENCE_ELEMENTS` and the two endpoint families).

    The one statement of "a value's content is a value, so nothing written inside one is model
    content", and it is stated *here*, in the module both readers already import, because it was
    stated twice and the two copies disagreed. `candidate._within` stopped at the value elements
    while `classify_document` did not, so the same `<SYMBOL><P-PORT-PROTOTYPE><SHORT-NAME>Out
    </SHORT-NAME>...</SYMBOL>` that the walk refused to read as a port was still *minted* as one by
    the census, at a key the document picked, evicting the real port of that name into
    `duplicate_entities` with `defects` empty.

    Namespace-blind on purpose, exactly like :func:`names_itself`, and for its reason: both callers
    ask `in_autosar_namespace` first and stop on a foreign element anyway, so a `<v:CATEGORY>` is
    never reached here and can never be read as an AUTOSAR value element.

    `SHORT-NAME` is deliberately **not** in the set. It is a value element, and the oldest one, but
    it is also the element the identity is read from, so the two questions stay separate names --
    :func:`names_itself` for "does this spell its parent's identity", this one for "is this a place a
    value is written". Both callers ask both.
    """
    name = local_name(element.tag)
    return (
        name in VALUE_ELEMENTS
        or name in REFERENCE_ELEMENTS
        or name.endswith(PORT_REFERENCE_SUFFIX)
        or (name.startswith(ENDPOINT_PORT_PREFIX) and name.endswith(REFERENCE_SUFFIX))
    )


def is_entity(element: Element) -> bool:
    """Whether `element` is an entity: in a recognized AUTOSAR namespace, not a `SHORT-NAME` itself,
    *and* carrying its own non-blank `SHORT-NAME`. Everything else is a structural node.

    Answered from the element alone, because an `ElementTree` node carries no parent pointer. The
    ancestry half of the rule -- that a foreign-namespace *ancestor*, or a `SHORT-NAME` ancestor,
    disqualifies an element too -- is applied by :func:`classify_document`, which has the walk to
    apply it with, and by `candidate._within`, which never descends past either and so never offers
    one here.
    """
    return (
        in_autosar_namespace(element.tag)
        and not names_itself(element)
        and short_name_text(element) is not None
    )


# --------------------------------------------------------------------------
# The census: one classification of every element in a document.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ClassifiedElement:
    """One element, classified, with the two addresses a later finding needs.

    `short_name` is `None` for a structural node and is the raw text for an entity, so `is_entity` is
    derived from the same value the reader will normalize rather than recomputed from the tree --
    two walks of one rule are two rules.
    """

    element: Element
    path: str
    location: Location
    tag: str
    short_name: Optional[str]

    @property
    def is_entity(self) -> bool:
        return self.short_name is not None


@dataclass(frozen=True)
class DocumentCensus:
    """Every element of one document, split at the only level where the split is meaningful.

    Holds the elements themselves rather than counts alone: task 3 walks `entities` to compute keys
    and task 4 walks it to build records, and a census that yielded only numbers would force a second
    traversal applying the classification rule a second time.

    `structural_nodes` is *derived* rather than stored. Three parallel tuples over one classification
    -- all elements, the entities, and their complement -- is one more than the arithmetic needs, and
    this walk runs over a document an assessed party supplied, up to the loader's element cap.
    `__post_init__` is what a stored complement used to buy: a hand-built census whose halves do not
    add up is rejected where it is built, rather than by a completeness check that could never fire
    on a census the only producer constructs correctly by construction.
    """

    elements: tuple[ClassifiedElement, ...]
    entities: tuple[ClassifiedElement, ...]
    unmodelled_tags: Mapping[str, int]
    repaired_tags: Mapping[str, str] = field(default_factory=dict)
    dropped_short_names: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    flattened_short_names: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not all(item.is_entity for item in self.entities):
            raise ValueError("a census's entities must all carry a SHORT-NAME")
        if self.entity_count > self.element_count:
            raise ValueError("a census cannot hold more entities than elements")

    @property
    def element_count(self) -> int:
        return len(self.elements)

    @property
    def entity_count(self) -> int:
        return len(self.entities)

    @property
    def structural_count(self) -> int:
        return self.element_count - self.entity_count

    @property
    def structural_nodes(self) -> tuple[ClassifiedElement, ...]:
        """Every element that is not an entity, derived from the two tuples above."""
        return tuple(item for item in self.elements if not item.is_entity)

    def unmodelled_nodes(self) -> dict[str, Any]:
        """The `unmodelled_nodes` block of the graph, ready to serialize: the count and the
        namespace-qualified tag histogram, which sum to each other by construction."""
        return {"count": self.structural_count, "tags": dict(self.unmodelled_tags)}


def classify_document(document: LoadedDocument) -> DocumentCensus:
    """Classify every element of an already-loaded document, in document order.

    Addresses are taken from the loader's own maps rather than re-derived: `element_paths` was built
    by the statement that built the path, and `locations` is the only record of where an element was
    written -- an `ElementTree` node carries no position at all, so a second walk could not recover
    one even if it wanted to.

    Walked as an explicit depth-first traversal rather than through `root.iter()` because ancestry is
    part of the answer, and it is where the **key-chain rule** is applied.

    A key is the chain of segments its named ancestors contribute, and the document controls both
    halves of that: *which* elements contribute, and *what* each contributes. So this walk states the
    first half and reports every element that could have contributed and did not.

    **An element with a foreign-namespace ancestor is not an AUTOSAR entity**, however AUTOSAR its
    own tag and its own `SHORT-NAME` are: R22-11 declares no `xsd:any` anywhere at all, so an AUTOSAR
    entity written inside a vendor wrapper is not a legitimate shape to begin with, and modelling one
    would let a vendor extension supply an AUTOSAR entity's model content -- a port smuggled into a
    component's `ports` list, complete with an `interface_key`, from inside a block the same graph
    counts as vendor content. **An element inside a `SHORT-NAME` is not one either**, for the reason
    :func:`names_itself` gives: a name's content is a name, never model content, and treating it as
    both let a `SHORT-NAME` join its parent's identity *and* mint an entity of its own at a key the
    document chose. Neither rule is a statement about the element a search lands on; both are
    statements about the element and everything above it. Such an element becomes a structural node,
    counted in the tag histogram like any other, so both counting identities follow unchanged.

    **And every `SHORT-NAME` the document wrote is reported.** The claim is stated over the
    *document*, not over the elements a scan happened to reach, because the earlier wording -- "every
    element that could have contributed and did not leaves the name it wrote in `defects`" -- was
    literally false. Two things are recorded in `dropped_short_names`, keyed by structural path:

    * every `SHORT-NAME` an AUTOSAR-namespace element wrote and this graph does not carry, because
      the name was blank, because it was in a vendor namespace, because a vendor wrapper or a
      `SHORT-NAME` stood above it, or because a second one could not also be the name; and
    * every `SHORT-NAME` **no element's naming was ever read from**, which is one written inside a
      foreign-namespace element at any depth. The reading above runs only for an AUTOSAR-namespace
      element and looks only at its direct children, so `<AR-PACKAGE><v:W><SHORT-NAME>Pkg</SHORT-
      NAME></v:W>` was scanned by nothing: the package stayed nameless, every key beneath it lost a
      level, and a real component was evicted into `duplicate_entities` with `defects` empty.

    Together those two make the census exhaustive over `SHORT-NAME` elements: each one is either
    some element's `name`, or one of that element's `dropped`, or recorded in its own right with no
    key of its own.

    **What this does not cover, deliberately.** An ancestor that writes **no** `SHORT-NAME` at all
    shifts every descendant's key just as surely, and nothing here reports it -- there is no name to
    report. Nor does the mirror image: a `SHORT-NAME` written on a container R22-11 says has none
    makes that container an entity and *adds* a level to every key beneath it, again with `defects`
    empty -- visible as an `unknown_entities` member carrying the offending tag, but not reported.
    Covering either would mean deciding which tags *ought* to carry a name, which is schema knowledge
    this reader does not have and is forbidden to grow (the plan's "second, weaker validator"), and
    it is one table for both halves, so they are in or out together. Such a document is invalid
    against R22-11, which requires a `SHORT-NAME` on every identifiable element and admits a foreign
    namespace nowhere, so detecting it is `xavet arxml validate`'s job and noticing that an expected
    entity is missing is M3B-2's. For an untrusted
    candidate, `read` is composed with `validate`; it does not replace it.

    Names read out of markup this reader had to flatten are recorded beside them in
    `flattened_short_names`, since a name assembled out of element content is a name the document did
    not unambiguously spell.
    """
    elements: list[ClassifiedElement] = []
    entities: list[ClassifiedElement] = []
    tags: dict[str, int] = {}
    repaired: dict[str, str] = {}
    dropped: dict[str, tuple[str, ...]] = {}
    flattened: dict[str, tuple[str, ...]] = {}
    # Preorder, so `elements` stays in document order: the children of the element just popped go
    # back on reversed, and the next pop is the one the document writes next.
    stack: list[tuple[Element, bool, bool]] = [(document.root, False, False)]
    while stack:
        element, disqualified, name_was_scanned = stack.pop()
        path = document.element_paths[element]
        tag = qualified_tag(element.tag)
        # `element.tag` is `{uri}local`, so a character needing an escape is in *it* if it is in
        # either half: one membership test per element rather than a second pass over the tag.
        if any(character in element.tag for character in TAG_ESCAPED_CHARACTERS) and (
            tag not in repaired
        ):
            repaired[tag] = f"{namespace_uri(element.tag)}{TAG_SEPARATOR}{local_name(element.tag)}"
        is_autosar = in_autosar_namespace(element.tag)
        is_a_name = names_itself(element)
        # And the same question for every *other* place a value is written. `is_a_name` closed this
        # route for `SHORT-NAME` alone; the four other value elements and every reference element
        # were left open, so a `<P-PORT-PROTOTYPE>` written inside a `<SYMBOL>` was still minted as
        # an entity here even after `candidate._within` had stopped reading inside one. One rule, in
        # one place, applied by both readers -- the two must not be able to disagree again.
        is_a_value = is_autosar and reads_a_value(element)
        # One reading of the element's `SHORT-NAME` children feeds the classification, the
        # dropped-name record and the flattening record, and the last two are kept **outside** the
        # entity branch: a dropped name that only a classified entity's branch looked at was exactly
        # how a blank first `SHORT-NAME` erased a real one with `defects` empty. `may_be_named` is
        # the ancestry answer, so a name written under a vendor wrapper or inside another name is
        # *dropped* rather than silently unread -- and so is one written inside a value element,
        # which is why `is_a_value` joins the conjunction rather than only blocking descendants: a
        # `<CATEGORY><SHORT-NAME>X</SHORT-NAME></CATEGORY>` stops naming the `CATEGORY` **and**
        # becomes a `short-name-dropped` entry, so closing the route loses nothing to silence.
        reading = (
            short_name_reading(
                element, may_be_named=not disqualified and not is_a_name and not is_a_value
            )
            if is_autosar
            else ShortNameReading(name=None, dropped=(), flattened=())
        )
        # **And a `SHORT-NAME` nobody read is still a name the document wrote.** The reading above
        # is computed only for an element in a recognized AUTOSAR namespace, and it looks at that
        # element's *direct* children -- so a `SHORT-NAME` written inside a foreign wrapper, at any
        # depth, was scanned by nothing at all and therefore reported nowhere. That is not the same
        # hole as an unnamed ancestor: the document *did* write the name, so "every name the
        # document wrote and this graph does not carry is reported" was literally false, and
        # `<AR-PACKAGE><v:W><SHORT-NAME>Pkg</SHORT-NAME></v:W>...` evicted a real component with
        # `defects` empty. So the rule is closed over the document rather than over the elements a
        # scan happened to reach: **every** element whose local name is `SHORT-NAME` is either read
        # as some element's naming -- which makes it this element's `name` or one of its `dropped`
        # -- or recorded here, under its own path, with a `null` key.
        #
        # `name_was_scanned` is the parent's answer, pushed down with the walk for the reason
        # `disqualified` is: an `ElementTree` node carries no parent pointer, and the parent read
        # its `SHORT-NAME` children exactly when the parent was in an AUTOSAR namespace.
        # Namespace-blind on the child, like :func:`declared_short_name_children` and for its
        # reason -- the document chooses the namespace, so "did the document try to name something
        # here" may not be answered by asking the document.
        unscanned = (
            (loading.character_content(element) or "",)
            if is_a_name and not name_was_scanned
            else ()
        )
        # Read completely, like every other name, so where the reading had to be assembled out of
        # markup it is recorded as such: an unscanned `<SHORT-NAME>Out<SHORT-NAME>In</SHORT-NAME>
        # </SHORT-NAME>` reports `OutIn`, and `OutIn` is a concatenation this reader decided on
        # rather than a spelling the document wrote.
        unscanned_flattened = unscanned if unscanned and len(element) else ()
        classified = ClassifiedElement(
            element=element,
            path=path,
            location=document.locations[path],
            tag=tag,
            short_name=reading.name,
        )
        elements.append(classified)
        if unscanned or reading.dropped:
            dropped[path] = unscanned + reading.dropped
        if unscanned_flattened or reading.flattened:
            flattened[path] = unscanned_flattened + reading.flattened
        if classified.is_entity:
            entities.append(classified)
        else:
            tags[classified.tag] = tags.get(classified.tag, 0) + 1
        blocks_descendants = disqualified or not is_autosar or is_a_name or is_a_value
        for child in reversed(element):
            stack.append((child, blocks_descendants, is_autosar))
    return DocumentCensus(
        elements=tuple(elements),
        entities=tuple(entities),
        unmodelled_tags=tags,
        repaired_tags=repaired,
        dropped_short_names=dropped,
        flattened_short_names=flattened,
    )


def require_recognized_root(document: LoadedDocument) -> None:
    """Refuse a document whose root is not `AUTOSAR` in a recognized namespace.

    The element *name* is already M3B-1a's business -- `load_document` refuses any other root with
    `unexpected-root-element` -- so what is left here is the namespace, and it is refused rather than
    tolerated: a foreign-namespace root would classify every element in the document as a structural
    node, and "a graph with zero entities" is indistinguishable from a document that genuinely models
    nothing. An assessor may conclude nothing from either, so the honest answer is a named refusal.
    """
    if in_autosar_namespace(document.root.tag):
        return
    path = document.element_paths.get(document.root)
    raise CandidateLoadError(
        REASON_ROOT_NAMESPACE_NOT_RECOGNIZED,
        "the document's root element is not in a recognized AUTOSAR namespace",
        document.locations.get(path) if path is not None else None,
        path,
    )


def load_candidate_document(path: Union[str, Path], **limits: Any) -> LoadedDocument:
    """`loading.load_document` plus the namespace check, as one entry point.

    Every candidate document arrives through here, so the untrusted-input limits M3B-1a hardened
    apply to a candidate read exactly as they do to a validation -- the reader has no parser of its
    own to be defended separately. `limits` is passed straight through, so a caller that needs a
    tighter bound states it once rather than reimplementing the loader.
    """
    document = loading.load_document(path, **limits)
    require_recognized_root(document)
    return document


# --------------------------------------------------------------------------
# The invariants. Stated as predicates returning violations, never as bare
# assertions: a non-vacuity test has to be able to drive a violation through
# the same code the real assertion uses.
# --------------------------------------------------------------------------


def modelled_entity_count(graph: Mapping[str, Any]) -> int:
    """How many entities the graph models, summed over every collection."""
    entities = graph.get("entities", {})
    return sum(len(entities.get(collection, {})) for collection in MODELLED_COLLECTIONS)


def duplicate_occurrence_count(graph: Mapping[str, Any]) -> int:
    """How many entities the graph's duplicate groups account for: **every** occurrence, not every
    occurrence but one.

    A colliding key puts none of its occurrences in `entities`, so all of them are counted here. The
    `- 1` an earlier shape would have needed is exactly what hid the record that shape was dropping.
    """
    return sum(len(group.get("occurrences", ())) for group in graph.get("duplicate_entities", ()))


def accounted_entity_count(graph: Mapping[str, Any]) -> int:
    """Every element the graph accounts for as an entity: modelled, unknown, or one occurrence of a
    duplicate."""
    return (
        modelled_entity_count(graph)
        + len(graph.get("unknown_entities", {}))
        + duplicate_occurrence_count(graph)
    )


def check_completeness(graph: Mapping[str, Any], census: DocumentCensus) -> tuple[str, ...]:
    """The completeness invariant, as the two counting identities the plan states.

    Every element in a recognized AUTOSAR namespace carrying a `SHORT-NAME` appears exactly once --
    as a modelled entity, an unknown entity, or one occurrence of a duplicate -- and everything else
    is counted in `unmodelled_nodes`. Returns one message per broken identity and an empty tuple when
    the graph accounts for the document in full.
    """
    violations: list[str] = []
    accounted = accounted_entity_count(graph)
    if accounted != census.entity_count:
        violations.append(
            f"the graph accounts for {accounted} entities; the document holds "
            f"{census.entity_count} elements carrying a SHORT-NAME"
        )
    counted = graph.get("unmodelled_nodes", {}).get("count")
    if counted != census.structural_count:
        violations.append(
            f"the graph counts {counted} unmodelled nodes; the document holds "
            f"{census.structural_count} elements carrying no SHORT-NAME"
        )
    tags = graph.get("unmodelled_nodes", {}).get("tags", {})
    if dict(tags) != dict(census.unmodelled_tags):
        violations.append(
            "the graph's tag histogram does not describe the document's structural nodes"
        )
    return tuple(violations)


def check_tag_histogram(graph: Mapping[str, Any]) -> tuple[str, ...]:
    """`unmodelled_nodes` internal consistency: every key namespace-qualified, every value positive,
    and the values summing to `count`.

    An identity JSON Schema cannot express -- it relates a number to the sum of a sibling object's
    values -- so it lives here, beside the completeness identity it belongs with.
    """
    violations: list[str] = []
    block = graph.get("unmodelled_nodes", {})
    tags = block.get("tags", {})
    for tag, count in tags.items():
        if tag.count(TAG_SEPARATOR) != 1 or not tag.split(TAG_SEPARATOR, 1)[1]:
            violations.append(f"tag {tag!r} is not spelled '<namespace-uri>|<local-name>'")
        if not isinstance(count, int) or count < 1:
            violations.append(
                f"tag {tag!r} is counted {count!r} times, which is not a positive count"
            )
    total = sum(tags.values())
    if total != block.get("count"):
        violations.append(
            f"the tag histogram sums to {total}; unmodelled_nodes.count is {block.get('count')}"
        )
    return tuple(violations)


def check_disjointness(graph: Mapping[str, Any]) -> tuple[str, ...]:
    """No key is accounted for twice.

    Three ways one could be, all checked: a key in two modelled collections, a key both modelled (or
    unknown) and duplicated, and a key carried by two duplicate groups. **JSON Schema can express
    none of them** -- every one is a relation between key sets in different subtrees, and no keyword
    compares those -- so this is the invariant that has to live in the reader's own suite, which is
    why it is a predicate rather than a chain of asserts: a non-vacuity test drives a synthetic
    violation through this same code.
    """
    violations: list[str] = []
    entities = graph.get("entities", {})
    seen: dict[str, str] = {}
    for collection in MODELLED_COLLECTIONS:
        for key in entities.get(collection, {}):
            if key in seen:
                violations.append(
                    f"key {key!r} is in both entities.{seen[key]} and entities.{collection}"
                )
            else:
                seen[key] = collection
    for key in graph.get("unknown_entities", {}):
        if key in seen:
            violations.append(f"key {key!r} is in both entities.{seen[key]} and unknown_entities")
        else:
            seen[key] = "unknown_entities"
    grouped: list[str] = []
    for group in graph.get("duplicate_entities", ()):
        key = group.get("key")
        if key in seen:
            violations.append(f"key {key!r} is in both {seen[key]} and duplicate_entities")
        if key in grouped:
            violations.append(f"key {key!r} is carried by two duplicate groups")
        grouped.append(key)
    return tuple(violations)
