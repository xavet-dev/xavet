"""The candidate ARXML reader: one foreign document, read into the normalized graph.

`entities.py` decided *what is a thing a comparison can be about*, and `canonical.py` decided *what
it is called, where it is written, and what a comparison sees*. This module is where those two are
pointed at a file **this project did not write** and asked to produce the graph M3B-2 will consume.
It adds no comparison and no verdict: producing a normalized graph is not judging it.

The one sentence that governs every decision below: **the reader assumes nothing about the tool that
produced the document.** There is no default path here, no knowledge of the EPB reference, no
provenance stamp, and no repair of anything the document got wrong. What follows is what that costs.

**It reads through M3B-1a's hardened loader, never around it.** Every document arrives through
:func:`entities.load_candidate_document`, which is :func:`loading.load_document` plus the namespace
check -- so the size, depth, element-count, DTD and external-entity limits that defend `xavet arxml
validate` defend this reader too, and there is no second parser here to be hardened separately. A
hostile document is refused here by exactly the name it is refused by there.

**A tag is classified by AUTOSAR's own naming convention, not by a list of names this project
happens to know.** AUTOSAR names a family of classes with a shared suffix -- every one of R22-11's
software component types ends `SW-COMPONENT-TYPE`, every port prototype ends `PORT-PROTOTYPE`, every
port interface ends `-INTERFACE`, every connector ends `-SW-CONNECTOR` -- and :data:`COLLECTION_RULES`
matches on exactly that. The considered alternative was a closed set enumerated from R22-11's own
`*--SUBTYPES-ENUM` declarations, and it was rejected on which mistake each makes. A closed set makes
*false negatives*: a component type introduced in a later release, or one this reader's author never
met, lands in `unknown_entities`, and the assessed party's component silently stops being a component
the moment they upgrade their toolchain. A suffix rule makes *false positives*: `BSW-TIMING-EVENT` is
not an RTE event and is nevertheless a member of `events` here. The second costs nothing -- `kind`
carries the document's own word for what the element is, so nothing is lost and M3B-2 can tell the
two apart -- while the first quietly removes the very entity a comparison is about. The rules were
checked against R22-11's subtype enumerations rather than guessed: each suffix covers its whole
family, and the families do not overlap.

**A tag no rule matches is recorded, not discarded.** It becomes an `unknown_entity` keyed by its
canonical key and tagged with its namespace-qualified name -- `AR-PACKAGE`, `SW-COMPONENT-PROTOTYPE`,
`UNIT`, `VARIABLE-DATA-PROTOTYPE` and everything else this reader models no fields for. That is the
level at which "what it does not understand, it records" is meaningful: a structural node has no
identity of its own and is counted in `unmodelled_nodes` instead, because enumerating the reference's
457 of them would bury the handful that matter under plumbing.

**Ownership is the nearest *entity* ancestor, uniformly.** A port's owner is the component it is
written inside, a runnable's owner is the internal behaviour it is written inside, and neither is
resolved by knowing which container AUTOSAR declares them under. That matters because a candidate
export nests differently from the reference -- before its 2026-08-23 remediation the reference itself
wrote `INTERNAL-BEHAVIOR` where R22-11 declares `INTERNAL-BEHAVIORS` -- so a reader keyed to a
container name would read one document and not the other. The nearest-entity rule is keyed to
nothing but the `SHORT-NAME` chain the key is already built from.

**A reference becomes the key it names, resolved or not.** A `*-REF` naming a key the document never
defines still becomes that key. A dangling reference is data, and exactly the kind of defect M3B-2
exists to report; refusing the document would deny the comparator the evidence, and `null` is
reserved for a reference that is *absent*.

**Nothing from the operator's filesystem enters the graph.** `source.file_name` is a basename. The
graph travels into evidence bundles, and the directory a document was read from names the machine it
was read on.

**What a read costs on top of a load, stated rather than assumed.** `loading.MAX_ELEMENT_COUNT`
bounds a document held whole, and it was calibrated for the loader's own structures -- so a reader
that added a per-element map on top would be spending a budget somebody else set. It adds none: the
whitespace map holds only the elements inside a preserving subtree (none, in the usual document), the
census keeps one classification per element and derives its structural half rather than storing it,
and the three maps :class:`_Reading` builds are keyed by *entity*, which is a minority of any real
export. Measured on a 10.5 MB, 240,005-element document: 241 MB after the load, 418 MB after the
read. The remaining term is the graph itself, which is the artifact and cannot be smaller than what
it says.

**A document that cannot be spelled in the graph's own vocabulary is repaired, never refused, and
never emitted unchanged.** A `SHORT-NAME` carrying a `/`, `[` or `]`, or whitespace AUTOSAR's
`IDENTIFIER` production does not admit; a `*-REF` whose path has an empty segment; a namespace URI
carrying the `|` a qualified tag is spelled with, or a line break delivered through a character
reference; a `*-REF` written relative, which a key must anchor at the root; a second `SHORT-NAME` on
one element, of which only one can be carried; a line break surviving into a modelled value under
`xml:space="preserve"` -- every one of them is a shape an assessed party's export really can carry,
and every one of them, emitted as-is, would make this reader print a graph its own committed schema
rejects or drop something the document said. The `/` case is the sharp one:
`<SHORT-NAME>A/B</SHORT-NAME>` under `Pkg` would read as `/Pkg/A/B`, which is also what an entity `B`
under a package `A` is called,
so a candidate document could **forge another entity's identity** -- or evict the real entity into
`duplicate_entities` -- by naming an element carefully. Three answers were possible and two are
wrong: refusing the document would make this reader the second, weaker validator the plan forbids and
would deny the assessed party a report of its own defect, and emitting the shape unchanged would put
a lie in the identity M3B-2 reconciles on. So the *key* is repaired (`canonical.key_segment`, an
injective escape), the *record* keeps the document's own spelling in `short_name`, and every
departure is listed in the graph's `defects` -- which, alone among the reader's own bookkeeping,
survives into the semantic projection, because a comparison that could not see the departure could
not report it. `defects` carries no address for exactly that reason; the key it names is the address.

**Every repair is reported, and only repairs are -- and that is checked by comparing the document's
own spelling against the emitted key, never by listing the repairs anyone thought of.** A predicate
that enumerates conditions reports the routes its author foresaw, and this one was overtaken three
times: a `/` in a short name, then padding around one, then mixed content inside one, each making a
real entity vanish out of `entities` with `defects` empty. The last route is the instructive one,
because no added condition would have caught it. The old test compared `key_segment(normalize_text(
name))` against `name` -- a value derived from `name` against `name` itself -- so anything that
corrupted `name` *before* the comparison corrupted both sides equally and could not be seen. So the
shape is fixed rather than the instances: an identity is captured **once and completely**
(`loading.character_content`: an element's own text *and* every descendant's text and tail, since
`<SHORT-NAME>Twin<X/>Extra</SHORT-NAME>` hangs half of what the document wrote off a child), and the
departure test is a **single comparison of that captured spelling against the key actually emitted**
(`canonical.short_name_is_repaired`, and `canonical.reference_is_repaired` for the reference half).
A future corruption route cannot slip past reporting without also failing to build the key.

**And the rule is stated over the whole key chain, because that is what a key is.** An entity's key
is the `/`-joined chain of segments its named ancestors and itself contribute, and a candidate
document chooses *both* halves of that: which elements contribute, and what each one contributes.
Hardening only the second half left the first wide open, and the next review round walked straight
through it twice. An `AR-PACKAGE` whose only `SHORT-NAME` is blank -- or is written in a vendor
namespace -- contributes no segment, so every key beneath it loses a level: `/Pkg/Victim` is emitted
as `/Victim`, where an unrelated real package called `Victim` collides with it and evicts both out of
`entities`, with `defects` empty and all three invariants clean. And a `SHORT-NAME` that itself
contained a `SHORT-NAME` satisfied "AUTOSAR namespace plus its own direct `SHORT-NAME` child", so its
text joined its parent's name **and** minted a phantom entity at a key the document picked -- the
document holding both halves of the comparison again, one level up, handed back to it by the very
completeness that fixed the level below. So:

* **who may contribute a segment** is fixed and ancestry-aware (`entities.classify_document`): a
  recognized AUTOSAR namespace, not a `SHORT-NAME` itself, no foreign-namespace and no `SHORT-NAME`
  ancestor, and a non-blank AUTOSAR `SHORT-NAME` child of its own;
* **every `SHORT-NAME` the document wrote and this graph does not carry** leaves its spelling in
  `defects` as `short-name-dropped`, blanks and vendor-namespaced names included, with a `null` key
  where the element has no identity of its own. Stated over the *document* rather than over the
  elements a scan reaches, because the earlier wording -- "every element that could have contributed
  and did not" -- was literally false: the naming scan runs only for an element in a recognized
  AUTOSAR namespace and looks only at its direct children, so a `SHORT-NAME` written inside a vendor
  wrapper was read by nothing and reported nowhere, and `<AR-PACKAGE><v:W><SHORT-NAME>Pkg</SHORT-
  NAME></v:W>` evicted a real component with `defects` empty. Every element whose local name is
  `SHORT-NAME` is now either some element's name or an entry here;
* **every element that contributed something other than what it spelled** leaves a
  `short-name-escaped`, and where the spelling had to be assembled out of markup, a
  `mixed-content-flattened` beside it -- reading markup as text is a decision, not a reading, and the
  concatenation is the only place it is observable.

The same reasoning gives `value-dropped` its job on the other side: a record field holds one value,
so where the document states one more than once the value carried is chosen by a rule of this
reader's own -- the smallest emitted key or value, and never a blank one while any spelling is not
blank -- rather than by document order, and every spelling not carried is recorded. Choosing by
position dropped a real reference behind a decoy in silence *and* made the semantic projection change
its bytes when two contradictory siblings were swapped; letting a blank win the choice nulled a field
the document plainly stated, which is the loss `entities.short_name_reading` had already refused to
allow on the identity side.

**And that kind is stated over every way a written value fails to reach the record, not over "a
second sibling".** Three shapes are the same fact wearing different clothes, and each of them cost a
silence. A spelling written *inside* the element that carries the field: `_endpoint` used to read a
port in two **stages** -- every nested `TARGET-*-REF` first, the endpoint element's own text only if
that named nothing -- and a stage that runs first is a stage the document can aim, so `<OUTER-PORT-
REF>/Pkg/Real<TARGET-P-PORT-REF>/Pkg/Decoy</TARGET-P-PORT-REF></OUTER-PORT-REF>` emitted `/Pkg/Decoy`
with `defects` empty and the outer element's own value was never a candidate. A word no field of that
type can hold: `<IS-SERVICE>yes</IS-SERVICE>` stayed `null` -- correctly, since guessing `false` for a
word this reader does not know would state something the document does not -- but said so nowhere, so
a document that stated something was byte-identical to one that stated nothing. And a *tag* that
states a value the record cannot hold: a port's direction is read off its own tag and the port record
is the one record with no `kind`, so `<XYZ-PORT-PROTOTYPE>` emitted `direction: null` and the prefix
the document wrote survived nowhere in the graph. The remedy is the same in all three -- pool the
candidates, choose by this reader's own rule, record what the record does not carry -- and the kind is
the same, because "the document wrote it here and the record does not carry it" is one fact and a
comparator handed three terms for it would have to reconcile them. What is **not** recorded, in any
of the three, is a blank: no word was written, so no word failed to be carried, and an entry claiming
one would be a false statement in an assessment artifact.

**Reporting is the remedy for a value the reader loses; it is not the remedy for a value the reader
should never have read.** Every shape above is an *eviction* -- the document wrote two things where
the record holds one -- and pooling makes the loss reportable because the reader was reading that
place anyway. A *substitution* is the other direction, and reporting cannot reach it: `<VARIABLE-
DATA-PROTOTYPE><SHORT-NAME>DE</SHORT-NAME><CATEGORY><TYPE-TREF>/Pkg/T</TYPE-TREF></CATEGORY>` used to
emit `type_key: "/Pkg/T"` with `defects` empty, and nothing could have said so, because a data
element's record reads no `CATEGORY` at all -- there was no capture to hang a flattening off and no
losing spelling to drop. The fix is the boundary, not the bookkeeping: `_within` stops at every
element this reader reads a value from -- `entities.VALUE_ELEMENTS`, `entities.REFERENCE_ELEMENTS`
and the two endpoint families, since a `*-REF`'s content is a value too -- so a reference written
inside one is not read, exactly as one written inside a `SHORT-NAME` has never been. It remains
visible as the unmodelled node it is, and `entities.classify_document` applies the same rule so that
one written there is not *minted* as an entity either. R22-11 is what settles that this costs a
legitimate document nothing: every reference name is `xsd:simpleContent` in every declaration of it,
and of the value elements only `IS-SERVICE` and `PERIOD` have a spelling with element children --
neither admitting an element this reader reads.

**Where this reader's responsibility ends, stated rather than left to be discovered.** What is
guaranteed is a claim about what the document *wrote*: every departure from the document's own bytes
is reported, and every `SHORT-NAME` it wrote is either carried or listed. What is **out of scope** is
a document that writes no `SHORT-NAME` where one belongs, or a name where none does. An
`<ELEMENTS><SHORT-NAME>Extra</SHORT-NAME>` makes a container R22-11 says has no name into an entity
and shifts every key beneath it, which needs the same table of which tags carry a name to detect as
the omission does -- so the two halves are out of scope together. The surplus half at least leaves a
visible `unknown_entities` member carrying the offending tag; the omitted half leaves nothing. An
`AR-PACKAGE` with no `SHORT-NAME` at all contributes no segment, so every key beneath it loses a
level exactly as a blank one does -- and nothing here reports it, because nothing was written to
report. Closing that would mean deciding
which tags *ought* to carry a name, which is schema knowledge this reader deliberately does not have:
a reader that grew it would be the second, weaker validator the plan forbids, disagreeing with the
real one on documents nobody tested. Such a document is invalid against R22-11, which requires a
`SHORT-NAME` on every identifiable element and declares no `xsd:any` at all, so detecting it is
`xavet arxml validate`'s job (M3B-1a) and noticing that an expected entity is missing is M3B-2's.
**For an untrusted candidate, `read` must be preceded by `validate`. Reading alone does not establish
that a document is well-formed AUTOSAR, and this module never claims it does.**
`test_arxml_candidate_names.py`'s `OMITTED_NAME_SHAPES` pins that boundary as behaviour.

Both halves of "every repair, and only repairs" are load-bearing, and each has cost this reader a
hole. A key spelled anywhere but through `_Reading.reference_among` is a repair nobody
downstream can see -- a connector endpoint's `port_key` was written that way, so a malformed
reference put *there* reached M3B-2 silently rewritten while the same spelling anywhere else was
reported. And a defect recorded for a repair that did not happen is a false statement in an
assessment artifact: a blank `*-REF` names nothing, the record carries `null`, and an entry claiming
an escape of `""` against it would be an escape of a value the graph does not hold. `field` names the
**record's** field rather than the document's element -- `interface_key`, not
`REQUIRED-INTERFACE-TREF` -- because the graph schema defines it as where in that entity's record the
value lives, and a comparator handed an element name would have to re-implement this module's own
spelling tables to find the field it belongs to.

**And `raw` is normalized wherever this reader normalizes the value it names -- one rule, not one
per emission site.** Six places write a `defects` entry and five of them normalized; the sixth,
`short-name-escaped`, wrote the document's literal spelling, so one `field` -- `short_name` -- was
spelled two ways inside one block. The rule that resolves it is not a preference between the two: it
follows from `defects` being the one piece of this reader's bookkeeping that **survives into the
projection**. A projection whose bytes changed when a document was reindented would lose exactly the
property M3B-2 compares on, so an entry travelling into one may not carry insignificant whitespace.
Which whitespace is insignificant is a question this module already answers everywhere else: a key is
normalized unconditionally, a `SHORT-NAME` is normalized unconditionally into its key, and a modelled
value is normalized unless `xml:space` asked otherwise -- and `raw` follows that same answer, field by
field. Nothing is lost by it, because a repaired identity always reaches a record: `short_name` keeps
the document's own spelling there, in `entities` or in a duplicate group's occurrences, which is
where two names differing only in padding stay distinguishable. That is *why* an unknown record
carries `short_name` beside its `tag` and is not the bare tag it started as: an entity outside the
eight modelled collections is still an entity, its repaired name is still reported with `field:
"short_name"`, and a record with no such field made both that entry and this paragraph false for it.
A *dropped* name has no record and is
normalized regardless, which is the trade stated where it is made: an unreadable projection costs
more than the padding of a name the graph does not carry.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Union
from xml.etree.ElementTree import Element

from tools.assessment.arxml import canonical, entities
from tools.assessment.arxml.loading import LoadedDocument, local_name

#: The version of the normalized-graph schema this reader writes. `const` in the schema, so a second
#: version would be a second schema file; stated here so the writer and the document it validates
#: against cannot drift silently.
GRAPH_SCHEMA_VERSION = "1"

#: How a tag is read as a collection of the graph, in the order the rules are tried. Each entry is
#: `(collection, predicate over the local tag name)`.
#:
#: The suffixes are AUTOSAR's own: R22-11 declares its class families by shared suffix, and each rule
#: below was checked against the corresponding `*--SUBTYPES-ENUM` declaration so that it covers the
#: whole family rather than the members this project happened to think of. `PORT-PROTOTYPE-BLUEPRINT`
#: is named on its own because it is a class beside `PortPrototype` rather than a subtype of it, and
#: the EPB reference is full of them.
#:
#: The order is stated rather than incidental, and the rules are disjoint by construction -- no
#: R22-11 element name matches two of them, which `test_arxml_candidate.py` pins with the names that
#: come closest (`DIAGNOSTIC-EVENT-INTERFACE` is an interface, not an event;
#: `SECURITY-EVENT-REPORT-INTERFACE` likewise).
COLLECTION_RULES: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("components", lambda tag: tag.endswith("SW-COMPONENT-TYPE")),
    (
        "ports",
        lambda tag: tag.endswith("PORT-PROTOTYPE") or tag == "PORT-PROTOTYPE-BLUEPRINT",
    ),
    ("interfaces", lambda tag: tag.endswith("-INTERFACE")),
    ("data_types", lambda tag: tag.endswith("-DATA-TYPE")),
    ("compu_methods", lambda tag: tag == "COMPU-METHOD"),
    ("connectors", lambda tag: tag.endswith("-SW-CONNECTOR")),
    ("runnables", lambda tag: tag == "RUNNABLE-ENTITY"),
    ("events", lambda tag: tag.endswith("-EVENT")),
)

#: The `*-TREF` spellings a port names its interface with, in the order a port may carry them. Four
#: rather than one because AUTOSAR gives the provided, required, provided-and-required and blueprint
#: cases four different element names for one relationship; a reader that knew only the two the
#: reference uses would read a `PR-PORT-PROTOTYPE` as a port with no interface at all.
#:
#: Each is mapped to the direction it *implies*, which is what makes the four-into-one abstraction
#: checkable. Folding four element names into one `interface_key` was justified by the mapping being
#: recoverable -- "distinguishable by the port's own direction" -- and that justification holds only
#: while the two agree. A `P-PORT-PROTOTYPE` carrying a `REQUIRED-INTERFACE-TREF` states a direction
#: the record cannot hold beside the one its tag states, so the spelling the record does not carry is
#: reported rather than discarded. `INTERFACE-REF` implies nothing: it is the blueprint's spelling and
#: says only which interface, never which way round.
PORT_INTERFACE_REFERENCES: Mapping[str, Optional[str]] = {
    "PROVIDED-INTERFACE-TREF": "P",
    "REQUIRED-INTERFACE-TREF": "R",
    "PROVIDED-REQUIRED-INTERFACE-TREF": "PR",
    "INTERFACE-REF": None,
}

#: Which tag prefixes say something about a port's direction. `P-PORT-PROTOTYPE` provides,
#: `R-PORT-PROTOTYPE` requires, `PR-PORT-PROTOTYPE` does both; a `PORT-PROTOTYPE-BLUEPRINT` says
#: nothing about direction and gets `null` rather than a guess. A whitelist rather than a mapping,
#: because the direction *is* the prefix: AUTOSAR's own one-letter spelling is what the reference
#: loader already records, so a comparator does not have to reconcile two vocabularies for one fact.
PORT_DIRECTIONS = frozenset({"P", "R", "PR"})

#: The suffix that marks a connector endpoint. `-IREF` is an instance reference (a component context
#: plus a target port); `-PORT-REF` is the plain reference a delegation or pass-through connector
#: names its outer port with. Deliberately not "every `*-REF` child": `SW-CONNECTOR` also declares
#: `MAPPING-REF`, which is not an endpoint, and reading it as one would invent an end the document
#: does not have.
ENDPOINT_SUFFIXES = ("-IREF", "-PORT-REF")

#: Inside an endpoint, which reference names the component and which names the port. The component is
#: always `CONTEXT-COMPONENT-REF`; the port is whichever `TARGET-*-REF` the endpoint carries, since
#: AUTOSAR spells it `TARGET-P-PORT-REF`, `TARGET-R-PORT-REF` or `TARGET-PORT-REF` depending on what
#: the port is. Both spellings come from `entities.py`, which is also where :func:`_within` and the
#: census read them from: the rule that says "a `TARGET-*-REF` is a place a value is written" and the
#: rule that reads the value out of it are the same rule, and two copies of it may drift.
ENDPOINT_COMPONENT_REFERENCE = "CONTEXT-COMPONENT-REF"
ENDPOINT_PORT_PREFIX = entities.ENDPOINT_PORT_PREFIX

#: Every element this reader reads a modelled value out of, and therefore never reads *into*:
#: `entities.VALUE_ELEMENTS` for the four :meth:`_Reading.value` reads and the `VT` literals
#: :meth:`_Reading.texts` reads, `entities.REFERENCE_ELEMENTS` and the two endpoint families for the
#: :meth:`_Reading.reference` and :meth:`_Reading.reference_among` reads, and
#: `entities.names_itself` for `SHORT-NAME`, which had the rule first.
#:
#: Re-exported here, from there, rather than defined here: the rule has two consumers -- this
#: module's :func:`_within`, which refuses to *read* inside a value, and
#: `entities.classify_document`, which refuses to *mint an entity* inside one -- and when the set
#: lived here only the first of them could see it. `entities.py` is the module both already import,
#: so that is where it lives now and there is one set for the two to agree on.
#:
#: `test_arxml_candidate_nesting.py` reads this module's own source for the names passed to all four
#: reading methods and requires them to be exactly this set, so a sixth value read or a tenth
#: reference read cannot be added and left out of the boundary.
VALUE_ELEMENTS = entities.VALUE_ELEMENTS
REFERENCE_ELEMENTS = entities.REFERENCE_ELEMENTS


def collection_for_tag(tag: str) -> Optional[str]:
    """Which collection an AUTOSAR element with local name `tag` belongs to, or `None` when this
    reader models no fields for it.

    `None` is a real answer and not a failure: it sends the entity to `unknown_entities` with its
    tag, which is what M3B-2 needs in order to decide anything about it.
    """
    for collection, matches in COLLECTION_RULES:
        if matches(tag):
            return collection
    return None


# --------------------------------------------------------------------------
# Walking one element's own content, without crossing into another entity.
# --------------------------------------------------------------------------


def _within(element: Element) -> list[Element]:
    """Every descendant of `element` that still describes `element`, in document order.

    The walk stops at four kinds of node, and returns each of them without descending into it.

    It stops at an **entity**, because an `APPLICATION-RECORD-DATA-TYPE`'s record elements carry
    `SW-DATA-DEF-PROPS` of their own, and a search that crossed into one would read a child's compu
    method as its parent's.

    It stops at an element in a **foreign namespace**, because the alternative is not merely
    untidy -- it is a hole. Checking only the namespace of the node a search finally *lands* on says
    nothing about its ancestors, so an AUTOSAR-namespace `<PROVIDED-INTERFACE-TREF>` written inside
    `<v:EXT>` inside a port would be read as that port's interface: the same bytes counted in
    `unmodelled_nodes` as vendor content *and* folded into an AUTOSAR record. A vendor extension may
    be present and must stay visible, but it may not supply an AUTOSAR entity's model content, which
    is what "an element in any other namespace is never modelled as AUTOSAR" means when it is taken
    seriously.

    And it stops at a **`SHORT-NAME`**, which is the same rule about a different wrapper: a name's
    content is a name, and a `<PROVIDED-INTERFACE-TREF>` written inside a port's `SHORT-NAME` would
    otherwise be read as that port's interface while its text simultaneously joined the port's own
    identity. `entities.classify_document` refuses to model anything inside a name for exactly that
    reason, and two implementations of one rule are two rules.

    Finally it stops at every element `entities.reads_a_value` recognizes, which is that same rule
    stated once for all of them rather than only for the identity one. A `SHORT-NAME` is a value
    element -- the one that spells an identity -- and the argument for stopping there was never about
    names: it is that **a value's content is a value**, so nothing written inside one is model
    content. Left descending, `<CATEGORY><TYPE-TREF>/Pkg/T</TYPE-TREF></CATEGORY>` inside a data
    element made the document *substitute* a type the reader would then carry, and `defects` stayed
    empty because nothing in that record reads `CATEGORY` -- so there was no capture to report the
    flattening from and nothing whatever to make the substitution visible. That is the difference
    between this route and the six before it: every earlier one *evicted* a value the reader also
    read, and pooling the spellings made the loss reportable; this one smuggled a value into a place
    the reader reaches and AUTOSAR does not put one, where there was no second spelling to report
    against.

    **A `*-REF` is a value element too**, and leaving the references out was that same route with a
    different wrapper: `<COMPU-METHOD-REF DEST="COMPU-METHOD"><TYPE-TREF>/Pkg/Smuggled</TYPE-TREF>
    </COMPU-METHOD-REF>` substituted a data element's type with `defects` empty, because the outer
    reference's own capture is a *key* read and nothing there reports an element child. A reference's
    complete character content is a value this reader reads, by the module's own definition, so the
    boundary covers `entities.REFERENCE_ELEMENTS` and the two endpoint families with it. R22-11
    settles that this costs a legitimate document nothing: every one of those names is
    `xsd:simpleContent` in every declaration of it, so a valid one has no element child to lose.

    It covers those names and no more: the set is explicit rather than a `-REF` suffix test because a
    suffix is wrong in both directions at once -- too narrow to catch `TYPE-TREF`, which does not end
    `-REF` at all, and too wide for the 847 `*-REF` elements R22-11 declares that this reader never
    reads, which it would silently make boundary elements. `*-IREF` is *not* part of that argument:
    `"PROVIDER-IREF".endswith("-REF")` is `False`, so a suffix test never reached an instance
    reference either -- the composites are safe by construction. See `entities.REFERENCE_ELEMENTS`.

    Each stopped-at element is still returned, so a caller counting what it walked past sees it --
    and `_all_within(element, "VT")` still finds a `VT`, since the walk stops *at* it and not before.
    That is also what keeps :func:`_endpoint`'s pooling intact under the reference stop: an
    `<OUTER-PORT-REF>` still yields the `TARGET-P-PORT-REF` nested inside it as a pooled candidate,
    because the walk stops *at* the target rather than before reaching it. `unmodelled_nodes` is
    counted by `entities.classify_document` over the whole tree and is unaffected by where this walk
    stops, so a smuggled element stays visible in the graph as the unmodelled node it is -- and, now
    that the census applies the same rule, an element smuggled inside a value is an unmodelled node
    even when it carries a `SHORT-NAME`, which is the half of this claim that used to be false.
    """
    found: list[Element] = []
    stack = list(reversed(element))
    while stack:
        node = stack.pop()
        found.append(node)
        if (
            entities.is_entity(node)
            or entities.names_itself(node)
            or not entities.in_autosar_namespace(node.tag)
            or entities.reads_a_value(node)
        ):
            continue
        stack.extend(reversed(node))
    return found


def _all_within(element: Element, name: str) -> list[Element]:
    """**Every** descendant of `element`'s own content named `name` in a recognized AUTOSAR
    namespace, in document order.

    All of them rather than the first, because "the first" is a choice the *document* makes. A record
    field holds one key, and a port carrying two `PROVIDED-INTERFACE-TREF`s says two contradictory
    things about which interface it has; a reader returning the first carried whichever the document
    wrote first, dropped the other with nothing in `defects` to say so, and made the semantic
    projection depend on document order -- so permuting two sibling references changed the bytes M3B-2
    compares, which is precisely what a projection exists not to do. Returning them all lets the
    caller pick by a rule of its own and report the rest.
    """
    return [
        node
        for node in _within(element)
        if local_name(node.tag) == name and entities.in_autosar_namespace(node.tag)
    ]


def _children_named(element: Element, name: str) -> list[Element]:
    """`element`'s **direct** AUTOSAR-namespace children named `name`."""
    return [
        child
        for child in element
        if local_name(child.tag) == name and entities.in_autosar_namespace(child.tag)
    ]


# --------------------------------------------------------------------------
# The read: one document, one graph.
# --------------------------------------------------------------------------


class _Reading:
    """One document being read, with the three derived maps every record needs.

    A small object rather than a chain of arguments because ownership, identity and text are each
    computed once for the whole document and consulted from several record builders: a component's
    `ports` needs the ownership map that a port's `owner_key` needs, and recomputing either would be
    a second rule free to disagree with the first.
    """

    def __init__(self, document: LoadedDocument) -> None:
        self.document = document
        self.census = entities.classify_document(document)
        self.keys = canonical.canonical_keys(self.census)
        self.text = canonical.TextReader(document.root)
        self.defects: list[dict[str, Any]] = []
        self.by_path = {item.path: item for item in self.census.entities}
        self.owners = {item.path: self._owner_path(item.path) for item in self.census.entities}
        self.collections = {
            item.path: collection_for_tag(local_name(item.element.tag))
            for item in self.census.entities
        }
        self.ports_by_owner: dict[str, list[str]] = {}
        for path, collection in self.collections.items():
            owner = self.owners[path]
            if collection == "ports" and owner is not None:
                self.ports_by_owner.setdefault(owner, []).append(self.keys[path])

    def _owner_path(self, path: str) -> Optional[str]:
        """The structural path of the nearest ancestor that is itself an entity, or `None`.

        Walked by trimming the structural path, for the reason :func:`canonical.canonical_keys`
        walks it that way: an `ElementTree` node carries no parent pointer, and a parent map built
        here would be a second ancestry rule beside the one the loader recorded.
        """
        candidate = path.rsplit(canonical.KEY_SEPARATOR, 1)[0]
        while candidate:
            if candidate in self.by_path:
                return candidate
            candidate = candidate.rsplit(canonical.KEY_SEPARATOR, 1)[0]
        return None

    def owner_key(self, path: str) -> Optional[str]:
        """The canonical key of `path`'s nearest entity ancestor, or `None` at the top."""
        owner = self.owners.get(path)
        return None if owner is None else self.keys[owner]

    def key_of(self, item: entities.ClassifiedElement) -> str:
        """The canonical key of the entity `item` describes -- what a defect read from it names."""
        return self.keys[item.path]

    def note(self, kind: str, key: Optional[str], field_name: str, raw: str) -> None:
        """Record one departure from the document's own bytes, to be emitted in `defects`."""
        self.defects.append(canonical.defect(kind, key, field_name, raw))

    def note_line_break(self, key: Optional[str], field_name: str, text: str) -> None:
        """Record a line break that survived into a modelled value, where there is one.

        Only an `xml:space="preserve"` subtree can put one there -- everything else is normalized --
        and the value is kept rather than reflowed, because a value the document asked to be left
        alone is not this reader's to tidy. One spelling of the test and of the entry, because
        :meth:`value` and a compu method's `enum_literals` both need it and two copies of a
        three-line rule are two rules.
        """
        if "\n" in text or "\r" in text:
            self.note(canonical.DEFECT_LINE_BREAK_IN_VALUE, key, field_name, text)

    def capture(self, node: Element) -> tuple[Optional[str], bool]:
        """One element's complete character content, and whether reading it flattened markup.

        **The only route from an element to the text this reader read out of it.**
        `canonical.TextReader.text` reads all of the character data -- the element's own text and
        every descendant's text and tail -- which is what makes the identity and reference repair
        tests honest: a capture that stopped at a child would feed the same truncation to both sides
        of every comparison.

        Completeness is not free, though, and the earlier claim that "reading completely leaves no
        departure to report" was wrong. Where the element carries element *children*, the complete
        capture is a **decision**: the document wrote markup, and this reader chose to read it as one
        string. That choice is one the document can aim -- `<SHORT-NAME>Pkg<SHORT-NAME>Comp</SHORT-
        NAME></SHORT-NAME>` moves every descendant's key one level without a single character of the
        raw name disagreeing with the emitted one -- so it is recorded as `mixed-content-flattened`
        rather than performed silently.

        The *fact* is returned rather than reported here, because whether it is reportable is a
        question about the value's fate rather than about the element: a departure recorded against
        a value the graph does not hold is a false record, which is the same hazard
        :meth:`reference_among` computes its key first for. `<UNIT-REF> <FOO/> </UNIT-REF>` names
        nothing, the record carries `null`, and a flattening entry against it claimed a repair of a
        value that reached nothing at all.
        """
        text = self.text.text(node)
        return text, text is not None and len(node) > 0

    def captured_text(self, node: Element, key: Optional[str], field_name: str) -> Optional[str]:
        """:meth:`capture`, with the flattening reported where there was one.

        The form for a caller whose every capture reaches the graph -- as the record's value, or as
        the `value-dropped` entry that says the document stated the field twice. `raw` is spelled the
        way the field itself is spelled, which for a text field is the value the graph carries.
        """
        text, flattened = self.capture(node)
        if flattened:
            self.note(canonical.DEFECT_MIXED_CONTENT_FLATTENED, key, field_name, text or "")
        return text

    def reference_among(
        self, nodes: Iterable[Element], key: Optional[str], field_name: str
    ) -> Optional[str]:
        """The one key a record field holds, chosen from **every** `*-REF` element the document
        offered for it, with every departure recorded.

        **The only route from a `*-REF` element to a key.** `canonical.reference_key` performs the
        escape; this method is what makes the escape *visible*, and a caller reaching past it would
        emit a repaired key with nothing in `defects` to say the document spelled it differently --
        which, since `defects` is the one piece of this reader's bookkeeping that survives into the
        projection, would hide the departure from the only comparison that could report it. A
        connector endpoint's `port_key` was exactly that hole: a malformed reference written there,
        and nowhere else, reached M3B-2 silently rewritten.

        **It takes every candidate rather than the first, and chooses by a rule of its own.** A
        record field holds one key; a port carrying two `PROVIDED-INTERFACE-TREF`s says two
        contradictory things about which interface it has. Taking the first handed the choice to the
        document twice over: the decoy written first became the key, the real one was dropped with
        nothing to say so, and the *semantic projection* -- which exists precisely so that two
        documents saying the same thing differently compare equal -- changed its bytes when the two
        siblings were swapped. So the value is the smallest emitted key, which is a function of what
        the document said and not of where it said it, and every other spelling is recorded as
        `value-dropped`. Two elements spelling the identical value drop nothing and report nothing.

        `field_name` names the field of the *record* the key lands in, never the element it was read
        from: the graph schema defines `field` as "where in that entity's record it lives", and a
        comparator handed `REQUIRED-INTERFACE-TREF` would have to re-implement this module's own
        spelling table to discover that the field is `interface_key`.

        The key is computed **first**, and *every* departure -- the escape, a dropped spelling and
        the flattening alike -- is reported only if a key came back. A blank `*-REF` names nothing --
        the record carries `null` -- so an entry claiming a repair against it would be a false record
        in an assessment artifact. `<UNIT-REF> <FOO/> </UNIT-REF>` was exactly that: the flattening
        was noted before the guard, against a `unit_key` the graph holds as `null`.

        Every `raw` emitted here is the **normalized** spelling, because that is how the field it
        names is spelled: `interface_key`, `unit_key` and the rest hold a key, and a key is
        normalized unconditionally (`canonical.reference_is_repaired` states why). The record's
        `short_name` is the one field that keeps the document's own whitespace, and it is the one
        whose departures carry the document's literal spelling.

        *Which* departures count is `canonical.reference_is_repaired`'s single comparison of the
        document's own text against the emitted key, not a list of shapes: a per-segment escape check
        reported the `%00` an empty segment needs and said nothing about a relative reference being
        anchored at the root, which changes which entity the key names.
        """
        readings: list[tuple[str, str]] = []
        for node in nodes:
            raw, flattened = self.capture(node)
            if raw is None:
                continue
            resolved = canonical.reference_key(raw)
            if resolved is None:
                continue
            normalized = canonical.normalize_text(raw)
            if flattened:
                self.note(canonical.DEFECT_MIXED_CONTENT_FLATTENED, key, field_name, normalized)
            readings.append((resolved, normalized))
        if not readings:
            return None
        chosen = min(readings)
        for reading in readings:
            if reading != chosen:
                self.note(canonical.DEFECT_VALUE_DROPPED, key, field_name, reading[1])
        if canonical.reference_is_repaired(chosen[1]):
            self.note(canonical.DEFECT_REFERENCE_ESCAPED, key, field_name, chosen[1])
        return chosen[0]

    def reference(
        self, element: Element, name: str, key: Optional[str], field_name: str
    ) -> Optional[str]:
        """The key named by `element`'s own `name` reference, wherever inside its content it is
        written, or `None` when it names none.

        `key` names the entity the reference is being read *for*, so that a reference this reader had
        to escape is reported against something an assessor can find. A reference is escaped exactly
        where its own text could not be spelled as a key -- an empty segment, a `[`, a `]` or a `%` --
        and never on its separators, which are the document's own.
        """
        return self.reference_among(_all_within(element, name), key, field_name)

    def entity_at(self, element: Element) -> Optional[entities.ClassifiedElement]:
        """The census's classification of an entity held as a bare `Element`, or `None` when the
        census does not hold it as one.

        **The one answer to "is this element an entity, and which one".** The loader's
        `element_paths` is keyed by the node itself, so an element read out of another entity's
        content -- an interface's data element, which carries a `SHORT-NAME` and is therefore an
        entity of `unknown_entities` in its own right -- is looked up rather than re-classified.
        That matters beyond convenience: :func:`entities.is_entity` answers from the element alone
        and is ancestry-blind by construction, and :func:`entities.short_name_text` re-reads the
        naming with `may_be_named` defaulted to `True` -- so a record builder that asked either of
        them directly would be applying a *second*, weaker spelling of a rule
        :func:`entities.classify_document` already decided with the walk that can see the ancestry.
        Two implementations of one rule are two rules.

        `item.short_name` is the document's own spelling, raw and complete, because that is what the
        record's `short_name` carries. The *key* is normalized and escaped regardless
        (`canonical.canonical_keys`) -- an identity carrying a line break would compare unequal to
        the very key it claims to be -- and the difference between the two is reported in `defects`
        by `canonical.short_name_is_repaired`. That difference is not a formality: two siblings
        spelled `  Padded  ` and `Padded` normalize to one key, which evicts both out of `entities`
        and into `duplicate_entities`, and a reader that normalized the record too would leave two
        identical-looking occurrences with nothing to say why the real entity left the map a
        comparison reaches it in.
        """
        path = self.document.element_paths.get(element)
        return None if path is None else self.by_path.get(path)

    def value(
        self, element: Element, name: str, key: Optional[str], field_name: str
    ) -> Optional[str]:
        """The whitespace-normalized text of `element`'s **direct** child `name`, or `None`.

        Direct rather than descendant: `CATEGORY`, `SYMBOL`, `PERIOD` and `IS-SERVICE` all describe
        the element that carries them, and a descendant search would let a nested one answer for its
        ancestor. `field_name` is the record's field rather than the element's name, for the reason
        :meth:`reference_among`'s is.

        Every such child rather than the first, chosen by the same rule and reported the same way a
        reference is: a record field holds one value, a document writing `<CATEGORY>` twice says two
        things, and taking the one written first both dropped the other in silence and made the
        projection depend on document order.

        **The choice is ordered on the normalized spelling first and the raw spelling second**, the
        same two-part key `entities.short_name_reading` orders names by, and for its reason: outside
        a preserving subtree the two agree, and *inside* one they do not, so ordering on the raw text
        alone let indentation decide which of two contradictory `<CATEGORY>`s the record carries.
        The tie-break on the raw spelling keeps the choice total, so two children normalizing to one
        value still resolve to the same one whichever order they were written in.

        **A blank spelling is skipped where any spelling is not blank**, exactly as
        `entities.short_name_reading` skips a blank `SHORT-NAME`. Without that, `<CATEGORY>
        </CATEGORY><CATEGORY>VALUE</CATEGORY>` sorted the empty string to the front of the `min`, so
        the record carried `""`, `is_service` came back `null` for a document that wrote `true`, and
        the real value survived only as a `value-dropped` entry -- a genuinely stated field nulled by
        prepending a blank. Preventing a loss beats reporting it; the blank is still reported, since
        "the document said two things here" remains the fact. Where *every* spelling is blank there
        is nothing to prefer, so the blank is carried and nothing is skipped.

        A value under `xml:space="preserve"` is **not** normalized -- that is what the attribute
        asks for -- so a line break can survive into a modelled field here, and only here. It is kept
        rather than rewritten, and reported as a defect against `key`, because a value the document
        asked to be left alone is not this reader's to tidy and a comparison is owed the fact.
        """
        readings = []
        for child in _children_named(element, name):
            text = self.captured_text(child, key, field_name)
            if text is not None:
                readings.append(text)
        if not readings:
            return None
        # A blank spelling may not win the `min` and null a field the document genuinely stated.
        # `<CATEGORY> </CATEGORY><CATEGORY>VALUE</CATEGORY>` sorted `""` ahead of `"VALUE"`, so the
        # record carried the empty string and the real value was *reported* as dropped -- the
        # document erasing a modelled field by prepending a blank, which is precisely the attack
        # `entities.short_name_reading` closed on the identity side by requiring a non-blank
        # `canonical.normalize_text` before a spelling is eligible, and for the same reason:
        # preventing a loss beats reporting it. Values got the pooling half of that fix and not the
        # non-blank half. One spelling of the blank test on both sides, and one spelling of the
        # ordering key beside it: `normalize_text` decides both, here and there.
        # `reference_among` above needs no such clause -- `canonical.reference_key` returns `None`
        # for a blank, so a blank never becomes a reading at all.
        stated = [text for text in readings if canonical.normalize_text(text)]
        chosen = min(stated or readings, key=lambda text: (canonical.normalize_text(text), text))
        for text in readings:
            if text != chosen:
                self.note(canonical.DEFECT_VALUE_DROPPED, key, field_name, text)
        self.note_line_break(key, field_name, chosen)
        return chosen

    def texts(self, element: Element, name: str, key: Optional[str], field_name: str) -> list[str]:
        """Every `name` value inside `element`'s own content, in **document order**, each captured
        and reported the way :meth:`captured_text` reports one.

        The list form of :meth:`value`, for the one field that holds a sequence rather than a single
        value: a `COMPU-METHOD`'s `enum_literals` are its `VT`s in the order the `COMPU-SCALES` are
        written, so there is nothing here to choose between and nothing to drop -- which is why this
        reports a flattening and a preserved line break and never `value-dropped`.

        Descendant rather than direct child, because a `VT` is written inside
        `COMPU-INTERNAL-TO-PHYS/COMPU-SCALES/COMPU-SCALE/COMPU-CONST` and the record is the compu
        method's. The walk stops *at* a `VT` (:data:`VALUE_ELEMENTS`), so a `VT` nested inside a `VT`
        is not a second literal: it is markup inside one value, which the capture flattens and says
        so.

        It is a method beside :meth:`value` rather than an inline loop so that "which elements this
        reader reads a value from" is answerable by reading the calls to two methods, which is what
        `test_arxml_candidate_nesting.py` asks of this module's source to keep :data:`VALUE_ELEMENTS`
        honest.
        """
        found = []
        for node in _all_within(element, name):
            text = self.captured_text(node, key, field_name) or ""
            self.note_line_break(key, field_name, text)
            found.append(text)
        return found


def _boolean(
    reading: _Reading, text: Optional[str], key: Optional[str], field_name: str
) -> Optional[bool]:
    """An AUTOSAR boolean as a boolean, or `None` when the record cannot carry what was written.

    `true`/`false` and `1`/`0` are both spellings XSD accepts, so both are read. A value that is
    neither stays `None` rather than becoming a guess: this reader is not a second, weaker validator,
    and inventing `false` for a word it did not recognize would state something the document does
    not. That half was always right; what was missing beside it is the *report*.

    **A word the record could not carry is `value-dropped`, not silence.** `<IS-SERVICE>yes</IS-
    SERVICE>` used to emit `is_service: null` with `defects` empty, which made a document that stated
    something byte-for-byte indistinguishable from one that stated nothing -- the same substitution
    `reference_among` and :meth:`_Reading.value` exist to report, performed by a *type* rather than
    by a second sibling. The kind is the existing one rather than a new one: `value-dropped` says
    "the document wrote this here and the record does not carry it", which is exactly what happened,
    and widening a closed vocabulary to distinguish *why* a value was not carried would hand M3B-2 a
    second term for one fact.

    A **blank** spelling reports nothing, for the reason `entities.short_name_reading` skips a blank
    `SHORT-NAME`: `<IS-SERVICE></IS-SERVICE>` states no word, so there is no word the record failed
    to carry, and an entry claiming one would be a false record in an assessment artifact.
    """
    if text is None:
        return None
    lowered = text.strip().lower()
    if lowered in ("true", "1"):
        return True
    if lowered in ("false", "0"):
        return False
    if canonical.normalize_text(text):
        reading.note(canonical.DEFECT_VALUE_DROPPED, key, field_name, text)
    return None


def _component_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    return {
        "short_name": name,
        "kind": local_name(item.element.tag),
        "ports": sorted(reading.ports_by_owner.get(item.path, ())),
    }


def _port_record(reading: _Reading, item: entities.ClassifiedElement, name: str) -> dict[str, Any]:
    key = reading.key_of(item)
    tag = local_name(item.element.tag)
    prefix = tag[: -len("-PORT-PROTOTYPE")] if tag.endswith("-PORT-PROTOTYPE") else ""
    direction = prefix if prefix in PORT_DIRECTIONS else None
    # A prefix the record cannot hold is reported rather than nulled, exactly as `_boolean`'s
    # unrecognized word is: `<XYZ-PORT-PROTOTYPE>` is a port whose tag states a direction, and a
    # record carrying `direction: null` for it said the document stated none. The port record is the
    # one record with no `kind`, so the tag survives nowhere else. A bare `PORT-PROTOTYPE` and a
    # `PORT-PROTOTYPE-BLUEPRINT` both leave `prefix` empty and report nothing, because neither states
    # a direction to begin with.
    if prefix and direction is None:
        reading.note(canonical.DEFECT_VALUE_DROPPED, key, "direction", prefix)
    # Every spelling pooled, not tried in order until one answers. A port carrying both a decoy
    # `PROVIDED-INTERFACE-TREF` and a real `REQUIRED-INTERFACE-TREF` says two contradictory things
    # about one field, and a first-wins loop carried whichever spelling this table happened to list
    # earlier and dropped the other with nothing in `defects` to say so.
    nodes = []
    for reference, implied in PORT_INTERFACE_REFERENCES.items():
        found = _all_within(item.element, reference)
        # The spelling states a direction too, and the record holds one direction -- its tag's. Where
        # the two disagree the abstraction of four element names onto one `interface_key` stops being
        # recoverable, so the direction the record does not carry is recorded instead of vanishing.
        if found and implied is not None and direction is not None and implied != direction:
            reading.note(canonical.DEFECT_VALUE_DROPPED, key, "direction", implied)
        nodes.extend(found)
    interface_key = reading.reference_among(nodes, key, "interface_key")
    return {
        "short_name": name,
        "direction": direction,
        "interface_key": interface_key,
        "owner_key": reading.owner_key(item.path),
    }


def _interface_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    key = reading.key_of(item)
    data_elements = []
    for container in _children_named(item.element, "DATA-ELEMENTS"):
        for child in container:
            # The census's answer, never a second reading of the same element: `is_entity` is
            # ancestry-blind by construction and `short_name_text` re-reads the naming as though
            # nothing above the element could disqualify it, so asking either here would be a
            # second, weaker spelling of a rule `classify_document` already applied with the walk
            # that can see the ancestry. Nothing diverges today -- an interface's `DATA-ELEMENTS`
            # children cannot be disqualified -- and two implementations of one rule are two rules.
            data_item = reading.entity_at(child)
            if data_item is None:
                continue
            # Attributed to the data element's **own** key, not to the interface's: a data
            # element carries a `SHORT-NAME`, so it is an entity of `unknown_entities` with a key of
            # its own, and two repaired `TYPE-TREF`s reported against the interface would be two
            # entries distinguishable only by their `raw`.
            data_elements.append(
                {
                    "short_name": data_item.short_name or "",
                    "type_key": reading.reference(
                        child, "TYPE-TREF", reading.key_of(data_item), "type_key"
                    ),
                }
            )
    return {
        "short_name": name,
        "kind": local_name(item.element.tag),
        "is_service": _boolean(
            reading,
            reading.value(item.element, "IS-SERVICE", key, "is_service"),
            key,
            "is_service",
        ),
        # Sorted, not left in document order: a data element is identified by its `SHORT-NAME`
        # within the aggregation, exactly as a `PORT-PROTOTYPE` is, so two exports listing the same
        # two elements in two orders describe one interface -- and a projection that ordered them by
        # document position would report a difference where there is none. `COMPU-SCALES` is the
        # genuinely ordered case, and `enum_literals` below is correspondingly *not* sorted.
        "data_elements": sorted(
            data_elements, key=lambda entry: (entry["short_name"], entry["type_key"] or "")
        ),
    }


def _data_type_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    key = reading.key_of(item)
    return {
        "short_name": name,
        "category": reading.value(item.element, "CATEGORY", key, "category"),
        "compu_method_key": reading.reference(
            item.element, "COMPU-METHOD-REF", key, "compu_method_key"
        ),
        # A `*-REF` read as the key it names, exactly like `compu_method_key` beside it. The
        # canonicalization rule "a `*-REF` becomes the key it names" admits no exception: `UNIT-REF`
        # holding raw text would make `Rad` and `/Pkg/Rad` two different values of one reference, in
        # a field M3B-2 compares.
        "unit_key": reading.reference(item.element, "UNIT-REF", key, "unit_key"),
    }


def _compu_method_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    key = reading.key_of(item)
    return {
        "short_name": name,
        "category": reading.value(item.element, "CATEGORY", key, "category"),
        # Document order, deliberately: `COMPU-SCALES` is a *sequence*, and which literal comes
        # first is part of what a texttable means. This is the one collection in a record that is
        # not sorted.
        "enum_literals": reading.texts(item.element, "VT", key, "enum_literals"),
    }


def _connector_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    key = reading.key_of(item)
    endpoints = []
    for child in item.element:
        tag = local_name(child.tag)
        if not entities.in_autosar_namespace(child.tag):
            continue
        if not any(tag.endswith(suffix) for suffix in ENDPOINT_SUFFIXES):
            continue
        endpoints.append(_endpoint(reading, child, tag, key))
    return {
        "short_name": name,
        "kind": local_name(item.element.tag),
        # Sorted by their own serialized bytes, for the reason a duplicate group's occurrences are
        # (`canonical.occurrence_order`): the ends of a connector are a set, not a sequence, and
        # ordering them by document position would make the projection of a reordered document
        # differ from the projection of the document it reorders.
        "endpoints": sorted(endpoints, key=canonical.canonical_json_bytes),
    }


def _endpoint(reading: _Reading, child: Element, tag: str, key: Optional[str]) -> dict[str, Any]:
    """One end of a connector, as the two keys it names and the document's own word for its role.

    `role` is the element's own name rather than a term this project chose, so a delegation's inner
    end and an assembly's provider end stay distinguishable without either being interpreted here.

    **Both spellings of the port are pooled into one choice, never tried in order until one
    answers.** An instance reference names its port with a nested `TARGET-*-REF`; a delegation or
    pass-through connector names its outer port with the endpoint element itself. Those used to be
    two *stages* -- the nested spelling first, the element's own text only if that returned `None` --
    and a stage that runs first is a stage the document can aim. `<OUTER-PORT-REF>/Pkg/Real<TARGET-P-
    PORT-REF>/Pkg/Decoy</TARGET-P-PORT-REF></OUTER-PORT-REF>` emitted `port_key: "/Pkg/Decoy"` with
    `defects` empty: the nested decoy answered first, so what the document wrote on the outer element
    was never a candidate and its loss was never a departure anything recorded. That is the eviction
    class one last time, inside a reference element rather than in a name or an ancestor chain.

    Pooling closes it by construction, because :meth:`_Reading.reference_among` is the rule the rest
    of this reader already uses: every candidate spelling in, the smallest emitted key out, and every
    spelling the record does not carry recorded as `value-dropped`. Nothing changes for a document
    that writes one spelling -- a plain `<OUTER-PORT-REF>` still contributes exactly itself, and an
    `-IREF` endpoint, which is a composite and not a reference in R22-11, still contributes only its
    `TARGET-*-REF` children -- and a document that writes both now says so in `defects`, with the
    `mixed-content-flattened` entry that reading the outer element's complete character data through
    markup earns beside it.
    """
    targets = [
        node
        for node in _within(child)
        if entities.in_autosar_namespace(node.tag)
        and local_name(node.tag).startswith(ENDPOINT_PORT_PREFIX)
        and local_name(node.tag).endswith(entities.REFERENCE_SUFFIX)
    ]
    # The endpoint element first, which is document order: it opens before anything nested inside it.
    # The order is cosmetic -- `reference_among` chooses the smallest emitted key, not the first --
    # and it is spelled that way so that reading the list is reading the document.
    spellings = ([child] if tag.endswith(entities.PORT_REFERENCE_SUFFIX) else []) + targets
    port_key = reading.reference_among(spellings, key, "port_key")
    return {
        "role": tag,
        "component_key": reading.reference(
            child, ENDPOINT_COMPONENT_REFERENCE, key, "component_key"
        ),
        "port_key": port_key,
    }


def _runnable_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    return {
        "short_name": name,
        "symbol": reading.value(item.element, "SYMBOL", reading.key_of(item), "symbol"),
        "owner_key": reading.owner_key(item.path),
    }


def _event_record(reading: _Reading, item: entities.ClassifiedElement, name: str) -> dict[str, Any]:
    key = reading.key_of(item)
    return {
        "short_name": name,
        "kind": local_name(item.element.tag),
        "runnable_key": reading.reference(item.element, "START-ON-EVENT-REF", key, "runnable_key"),
        "period": reading.value(item.element, "PERIOD", key, "period"),
        "owner_key": reading.owner_key(item.path),
    }


def _unknown_record(
    reading: _Reading, item: entities.ClassifiedElement, name: str
) -> dict[str, Any]:
    """An entity this reader models no fields for: its own name and its namespace-qualified tag.

    Deliberately not a guess at *modelled* fields -- there is no `category`, no `owner_key` and no
    reference here, because inventing one would be this reader interpreting a document it has just
    said it does not understand. The tag is what M3B-2 needs in order to decide whether an unmodelled
    entity belongs in the candidate at all.

    `short_name` is not such a guess and used to be missing anyway, which made two committed claims
    false. The record held only `tag`, so a `short-name-escaped`, `short-name-dropped` or
    `mixed-content-flattened` entry read from an unknown entity named `field: "short_name"` -- a
    field that record did not have, against the graph schema's own definition of `field` as "where in
    that entity's **record** it lives". And the reason `raw` may be normalized everywhere is that "a
    repaired identity always reaches a record, where `short_name` keeps the document's own spelling":
    for an unknown entity it reached nothing, so `<UNIT><SHORT-NAME>  Padded  </SHORT-NAME></UNIT>`
    and `<UNIT><SHORT-NAME>Padded</SHORT-NAME></UNIT>` -- two spellings that normalize to one key and
    evict each other into `duplicate_entities` -- left two occurrences with the very spelling that
    separated them destroyed. Carrying the document's own name here makes both claims true for every
    entity rather than for the eight modelled collections, and it is the one field every entity has
    by construction: an element is an entity here *because* it carries a `SHORT-NAME`.
    """
    return {"short_name": name, "tag": item.tag}


#: One record builder per collection, plus the `unknown` member. A table rather than a chain of
#: branches so that a collection cannot be added to :data:`COLLECTION_RULES` and left without a
#: record shape: `test_arxml_candidate.py` asserts the two agree, and `entities.MODELLED_COLLECTIONS`
#: is what both are checked against.
RECORD_BUILDERS: Mapping[
    str, Callable[[_Reading, entities.ClassifiedElement, str], dict[str, Any]]
] = {
    "components": _component_record,
    "ports": _port_record,
    "interfaces": _interface_record,
    "data_types": _data_type_record,
    "compu_methods": _compu_method_record,
    "connectors": _connector_record,
    "runnables": _runnable_record,
    "events": _event_record,
    entities.UNKNOWN_COLLECTION: _unknown_record,
}


def graph_from_document(document: LoadedDocument) -> dict[str, Any]:
    """The normalized graph of an already-loaded document.

    Separate from :func:`read_candidate` so that a caller holding a document -- one that loaded it
    for some other reason -- reads it without a second load, and so that the load and the read can be
    tested apart. It still applies :func:`entities.require_recognized_root` itself rather than
    trusting the caller to have done it: a graph with zero entities is indistinguishable from a
    document that genuinely models nothing, and an entry point that could produce one would be a way
    around this package's own refusal. The check is one namespace comparison, so paying it twice on
    the :func:`read_candidate` path costs nothing measurable.

    Every key, address and record here comes from `entities.py` and `canonical.py`; what this
    function adds is which collection an element belongs to, what its record holds, and which
    departures from the document's own bytes had to be made to spell either.
    """
    entities.require_recognized_root(document)
    reading = _Reading(document)
    candidates = []
    for item in reading.census.entities:
        collection = reading.collections[item.path] or entities.UNKNOWN_COLLECTION
        name = item.short_name or ""
        key = reading.keys[item.path]
        # The record keeps the document's complete spelling; the key is normalized and escaped. Where
        # the two differ -- for a `/`, a `[`, a `]`, a `%`, or for whitespace the `IDENTIFIER`
        # production does not admit and the key cannot carry -- the difference is the departure, and
        # it is reported with the document's own value beside it. The test reads the **emitted key**
        # (`canonical.short_name_is_repaired`) rather than recomputing the derivation, so a future
        # change to how a key is spelled cannot go unreported without also failing to build the key.
        if canonical.short_name_is_repaired(name, key):
            # The **test** reads the raw name; the entry's `raw` reads the normalized one, and the
            # two are not in tension. Whether a departure happened is a question about the document's
            # own bytes, so it is asked of them. What the entry *carries* is a value that travels
            # into the projection, and a projection that changed its bytes when a document was
            # reindented would lose the property M3B-2 compares on -- which is why the other five
            # emission sites normalize, and why this one, alone, used not to. Nothing is lost by it:
            # this candidate always becomes a record, in `entities` or in a duplicate group, and that
            # record's `short_name` is where the document's own spelling survives.
            reading.note(
                canonical.DEFECT_SHORT_NAME_ESCAPED,
                key,
                "short_name",
                canonical.normalize_text(name),
            )
        candidates.append(
            canonical.EntityCandidate(
                key=key,
                collection=collection,
                record=RECORD_BUILDERS[collection](reading, item, name),
                path=item.path,
                location=item.location,
            )
        )
    # Every `SHORT-NAME` the document wrote and this reader did not carry, whatever the element it
    # was written on turned out to be. Walked over the census rather than inside the loop above,
    # because an element that ends up *not* being an entity is exactly the case that went unreported:
    # a blank first `SHORT-NAME` used to make the element nameless, and a nameless element's dropped
    # names were never looked at. `keys.get` therefore, not `keys[]` -- `defect.key` is nullable, and
    # a departure read from a structural node has no identity of its own to be attributed to.
    for path, dropped_names in reading.census.dropped_short_names.items():
        for dropped in dropped_names:
            reading.note(
                canonical.DEFECT_SHORT_NAME_DROPPED,
                reading.keys.get(path),
                "short_name",
                canonical.normalize_text(dropped),
            )
    # A name assembled out of markup is a name the document did not unambiguously spell, and the
    # concatenation is the only place that fact is observable: the raw name and the emitted key agree
    # letter for letter afterwards, so the repair comparison cannot see it. Reported here for the
    # same reason a dropped name is -- an element inside a `SHORT-NAME` is not modelled, so its
    # content reaches the graph only as part of its ancestor's identity.
    for path, flattened_names in reading.census.flattened_short_names.items():
        for flattened in flattened_names:
            reading.note(
                canonical.DEFECT_MIXED_CONTENT_FLATTENED,
                reading.keys.get(path),
                "short_name",
                canonical.normalize_text(flattened),
            )
    for raw_tag in reading.census.repaired_tags.values():
        reading.note(canonical.DEFECT_QUALIFIED_TAG_ESCAPED, None, "tag", raw_tag)
    partition = canonical.partition_by_key(candidates)
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "source": {
            "file_name": canonical.file_name(document.path.name),
            "content_hash": document.digest,
            "byte_size": document.byte_count,
        },
        "entities": partition.entities,
        "unknown_entities": partition.unknown_entities,
        "duplicate_entities": partition.duplicate_entities,
        "unmodelled_nodes": reading.census.unmodelled_nodes(),
        "defects": canonical.sorted_defects(reading.defects),
    }


def read_candidate(path: Union[str, Path], **limits: Any) -> dict[str, Any]:
    """Read the ARXML at `path` into a normalized graph.

    The whole entry point, and it takes the document as an argument: there is no default path here,
    no environment variable, and nothing about where a document usually lives. `limits` is passed
    through to M3B-1a's loader, so a caller that needs a tighter bound than the module defaults
    states it once rather than reimplementing the load.

    Raises :class:`loading.LoadError` -- or its subclass :class:`entities.CandidateLoadError` --
    carrying a named reason, and never returns a partial graph. A caller holding half a graph could
    not tell which half is missing, and the one thing an assessor must never do is conclude from an
    artifact that was quietly cut short.
    """
    return graph_from_document(entities.load_candidate_document(path, **limits))


def read_projection(path: Union[str, Path], **limits: Any) -> dict[str, Any]:
    """The provenance-free projection of the document at `path`.

    A convenience over :func:`read_candidate` and :func:`canonical.semantic_projection`, spelled
    once here so the CLI's `--projection` and this suite's invariance tests project the same way. It
    is the *projection* that two documents differing only in order, prefix or whitespace agree on;
    the graph above legitimately differs in `content_hash`, `path` and `location`, and must.
    """
    return canonical.semantic_projection(read_candidate(path, **limits))
