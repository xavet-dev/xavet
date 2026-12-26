"""The candidate ARXML reader's repair contract, second part: names, duplicates, blanks and defects.

`test_arxml_candidate_nesting.py` holds the first part and states the contract: every departure from
the document's own bytes is reported in `defects`, and only departures are. Here it is asserted as a
*class* rather than as a list of shapes, because every hole found in it so far was a route nobody
had enumerated: `KEY_CHAIN_ATTACKS` writes an entity a comparator would go looking for and then
attacks the derivation of its key from both halves at once -- which elements contribute a segment,
and what each contributes -- and requires that the entity is still modelled, or still visible in
`duplicate_entities`, or named in `defects`, never simply gone. The check runs against an
**independent** re-implementation of the naming rules, because one that asked `entities.py` who the
entities are could only confirm that `entities.py` agrees with itself. `OMITTED_NAME_SHAPES` pins
the other edge of the same contract: a document that writes *no* `SHORT-NAME` where one belongs is
out of this reader's scope and stated to be, rather than silently unreported.
"""

from __future__ import annotations

import pytest

from tools.assessment.arxml import candidate, canonical, entities, loading
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_candidate import AUTOSAR_NS, _package, _raw_of, _read_fixture
from tools.assessment.tests._arxml_doubles import every_document
from tools.harness.tests._built_files import document_parameters

# --------------------------------------------------------------------------
# A name the document spells oddly, blank or twice, and the key made from it
# --------------------------------------------------------------------------


@pytest.mark.parametrize("attribute", ["", ' xml:space="preserve"'], ids=["plain", "preserved"])
def test_a_padded_short_name_cannot_evict_an_entity_without_leaving_a_trace(tmp_path, attribute):
    """The identity-eviction attack on a second character class, and the reason the record keeps the
    document's own spelling.

    Two siblings, one padded, normalize to one key: **both** leave `entities` for
    `duplicate_entities`, where a comparator reaching for `/Pkg/Padded` no longer finds it. That is
    the eviction the `/` escape was introduced to close, performed with a space -- and a reader that
    normalized the record too would leave two occurrences that look identical, with the spelling
    that separated them destroyed and nothing in `defects` to say a repair happened at all. R22-11
    types a `SHORT-NAME` as `IDENTIFIER`, which admits no whitespace, so the padding is the assessed
    party's own departure and recording it is this reader's job.

    Both spellings of the attack, with and without `xml:space="preserve"`, and they must behave
    identically: an identity is *never* read through the whitespace map, so the attribute buys the
    document nothing here. Only the preserved case was written before, which left the realistic one
    -- an ordinary padded name -- resting on the assumption that the two agree.

    `defects` carries the **normalized** spelling, and the record carries the literal one. The
    entry travels into the projection, where a byte that changed with a document's indentation would
    cost the property M3B-2 compares on; the literal spelling is not lost by that, because it is one
    field away, in the occurrence whose eviction the entry is reporting."""
    padded = (
        "    <APPLICATION-SW-COMPONENT-TYPE>\n"
        f"      <SHORT-NAME{attribute}>  Padded  </SHORT-NAME>\n"
        "    </APPLICATION-SW-COMPONENT-TYPE>\n"
        "    <APPLICATION-SW-COMPONENT-TYPE>\n"
        "      <SHORT-NAME>Padded</SHORT-NAME>\n"
        "    </APPLICATION-SW-COMPONENT-TYPE>\n"
    )
    path = _arxml_doubles.document(tmp_path, "padded.arxml", _package(padded))
    graph = candidate.read_candidate(path)
    group = graph["duplicate_entities"][0]

    assert graph["entities"]["components"] == {}
    assert group["key"] == "/Pkg/Padded"
    assert sorted(occurrence["record"]["short_name"] for occurrence in group["occurrences"]) == [
        "  Padded  ",
        "Padded",
    ]
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_SHORT_NAME_ESCAPED,
            "key": "/Pkg/Padded",
            "field": "short_name",
            "raw": "Padded",
        }
    ]


@pytest.mark.parametrize(
    "names", [("First", "Second"), ("Second", "First")], ids=["ascending", "descending"]
)
def test_one_short_name_is_taken_where_a_document_declares_several_and_the_rest_are_reported(
    tmp_path, names
):
    """Reporting the contradiction is M3B-2's job, on a graph it can only have if the document was
    read at all -- and it is only *reportable* if the name that was not taken survives. The second
    `SHORT-NAME` becomes neither the key nor the record, so unless it is recorded in `defects` it
    reaches a comparator nowhere at all and the rule reduces to "the second name is dropped".

    *Which* one is taken is a stated rule -- the smallest non-blank spelling -- and deliberately not
    "whichever came first": a rule reading document position would make swapping two `SHORT-NAME`
    siblings change every key beneath the element, and with it the bytes a comparison is made on.
    Both orders are written here for exactly that reason; a single order cannot tell the two rules
    apart, and the two tests this replaces were byte-identical documents that each wrote only one."""
    written = "".join(f"      <SHORT-NAME>{name}</SHORT-NAME>\n" for name in names)
    path = _arxml_doubles.document(
        tmp_path,
        "two-names.arxml",
        _package(
            f"    <APPLICATION-SW-COMPONENT-TYPE>\n{written}    </APPLICATION-SW-COMPONENT-TYPE>\n"
        ),
    )
    graph = candidate.read_candidate(path)

    assert set(graph["entities"]["components"]) == {"/Pkg/First"}
    assert graph["entities"]["components"]["/Pkg/First"]["short_name"] == "First"
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_SHORT_NAME_DROPPED,
            "key": "/Pkg/First",
            "field": "short_name",
            "raw": "Second",
        }
    ]
    assert canonical.semantic_projection(graph)["defects"] == graph["defects"]


def test_a_short_name_is_read_completely_so_a_child_element_cannot_truncate_an_identity(tmp_path):
    """The third route to the same attack, and the one that shows why the repair test had to change
    shape rather than gain a case.

    `<SHORT-NAME>Twin<X/>Extra</SHORT-NAME>` splits what the document wrote across the child's tail,
    so a reader taking `element.text` reads `Twin` -- into the key *and* into the record, where the
    two agree and no comparison between them can notice. Beside a sibling really named `Twin` that
    truncation evicted **both** into `duplicate_entities`, with two byte-identical occurrences and
    `defects` empty: the entity a comparator reaches for was gone and nothing said so.

    Read completely, the two are what the document says they are -- two entities, two keys, neither
    evicted. The second case pins that completeness means *all* character data and not merely the
    tails: a child's own text is part of what the document wrote too, and stopping at tails would
    leave `Twin<X>Hidden</X>` colliding with a plain `Twin` exactly as before.

    Completeness is not, however, free of departure, and the claim that it was ("no repair is
    recorded, because none was performed") was wrong. R22-11 types `SHORT-NAME` as `AR:IDENTIFIER`,
    which is `xsd:simpleContent`, so a `SHORT-NAME` carrying element children is a shape the schema
    cannot produce and reading it is a **decision**: the reader chose to read markup as text. That
    decision is one the document can aim -- writing `<SHORT-NAME>Pkg<SHORT-NAME>Comp</SHORT-NAME>
    </SHORT-NAME>` moves every descendant's key one level up while the raw name and the emitted key
    still agree letter for letter, so the repair comparison cannot see it -- and the concatenation is
    the only place it is observable. Each flattening is therefore recorded."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "mixed.arxml",
            _package(
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME>Twin<X/>Extra</SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME>Twin</SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME>Deep<X>Hidden</X></SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME>Deep</SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )
    components = graph["entities"]["components"]

    assert graph["duplicate_entities"] == []
    assert set(components) == {"/Pkg/TwinExtra", "/Pkg/Twin", "/Pkg/DeepHidden", "/Pkg/Deep"}
    assert components["/Pkg/TwinExtra"]["short_name"] == "TwinExtra"
    assert components["/Pkg/DeepHidden"]["short_name"] == "DeepHidden"
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_MIXED_CONTENT_FLATTENED,
            "key": "/Pkg/DeepHidden",
            "field": "short_name",
            "raw": "DeepHidden",
        },
        {
            "defect": canonical.DEFECT_MIXED_CONTENT_FLATTENED,
            "key": "/Pkg/TwinExtra",
            "field": "short_name",
            "raw": "TwinExtra",
        },
    ]


def test_a_blank_short_name_before_a_real_one_cannot_erase_an_entity(tmp_path):
    """`<SHORT-NAME/>` prepended to any element used to remove that element from the comparison
    entirely: the blank made it nameless, a nameless element is a structural node, and a structural
    node was never asked what names it had dropped -- so the real name reached neither `entities` nor
    `defects`, and the only trace was one tick in a tag histogram the projection drops.

    A **non-blank** name is the element's name, so the entity stays modelled at the key its only real
    name spells: the eviction is *prevented* rather than reported after the fact. The blank is still
    recorded, because the document did say two things about one element's identity."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "blank-first.arxml",
            _package(
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME></SHORT-NAME>\n"
                "      <SHORT-NAME>Real</SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert set(graph["entities"]["components"]) == {"/Pkg/Real"}
    assert graph["entities"]["components"]["/Pkg/Real"]["short_name"] == "Real"
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_SHORT_NAME_DROPPED,
            "key": "/Pkg/Real",
            "field": "short_name",
            "raw": "",
        }
    ]


def test_an_element_named_only_by_blanks_stays_a_structural_node_and_says_so(tmp_path):
    """The counter-case, and the one whose earlier reading was wrong.

    An element whose `SHORT-NAME`s are *all* blank still carries no name and is still a structural
    node: the graph schema requires a non-empty `short_name` on every record, and modelling one would
    produce a record no schema accepts. What was wrong was the sentence after that -- "which loses
    nothing". It loses the element's **contribution to every descendant's key**. A key is the chain
    of segments its named ancestors contribute, so a package named only by a blank is a level that
    disappears out of every key beneath it: a component the document wrote at `/Pkg/Victim` is
    emitted at `/Victim`, where an unrelated real package called `Victim` collides with it and evicts
    both out of `entities` into `duplicate_entities` -- an entity removed from the comparison, with
    `defects` empty and all three invariants clean. So the blank is reported, with a `null` key,
    because a structural node has no identity of its own to attribute it to."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "all-blank.arxml",
            _package(
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME></SHORT-NAME>\n"
                "      <SHORT-NAME>   </SHORT-NAME>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert graph["entities"]["components"] == {}
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_SHORT_NAME_DROPPED,
            "key": None,
            "field": "short_name",
            "raw": "",
        }
    ]
    assert graph["unmodelled_nodes"]["tags"][f"{AUTOSAR_NS}|APPLICATION-SW-COMPONENT-TYPE"] == 1


@pytest.mark.parametrize(
    ("written", "key", "repaired"),
    [
        ("/Pkg/If", "/Pkg/If", False),
        ("Pkg/If", "/Pkg/If", True),
        ("If", "/If", True),
        ("/Pkg/If/", "/Pkg/If/%00", True),
        ("  /Pkg/If  ", "/Pkg/If", False),
    ],
)
def test_a_reference_the_document_wrote_relative_is_anchored_and_the_rewrite_is_reported(
    tmp_path, written, key, repaired
):
    """A key is absolute, so `If` written inside `/Pkg` becomes `/If` -- which may name a *different*
    real entity, and which the document never said. That rewrite went unreported while `/Pkg/If/`,
    a strictly more cosmetic repair, was reported, because the predicate looked at the per-segment
    escapes and nothing else.

    It is now one comparison of the document's own text against the key that was emitted, so no
    rewrite can be missed by not having been thought of. Whitespace is the one exemption, applied by
    comparing against the *normalized* text: normalization is a universal documented rule of this
    reader, and a padded reference is not a rewritten one."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "relative-reference.arxml",
            _package(
                "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                "      <SHORT-NAME>C</SHORT-NAME>\n"
                "      <PORTS><R-PORT-PROTOTYPE><SHORT-NAME>P</SHORT-NAME>"
                '<REQUIRED-INTERFACE-TREF DEST="SENDER-RECEIVER-INTERFACE">'
                f"{written}"
                "</REQUIRED-INTERFACE-TREF></R-PORT-PROTOTYPE></PORTS>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE>\n"
            ),
        )
    )

    assert graph["entities"]["ports"]["/Pkg/C/P"]["interface_key"] == key
    assert graph["defects"] == (
        [
            {
                "defect": canonical.DEFECT_REFERENCE_ESCAPED,
                "key": "/Pkg/C/P",
                "field": "interface_key",
                "raw": canonical.normalize_text(written),
            }
        ]
        if repaired
        else []
    )


def test_a_dropped_short_name_is_normalized_so_indentation_alone_cannot_change_a_projection(
    tmp_path,
):
    """Whitespace-invariance of the projection, on the one value that reaches no record. A dropped
    name is carried only by `defects`, so keeping its raw spelling bought nothing -- the argument for
    keeping a *record's* `short_name` raw is that two evicted occurrences would otherwise look
    identical, and a dropped name has no occurrence to be told apart from -- while costing the
    property M3B-2 compares on: two documents differing only in how the dropped element was indented
    projected to different bytes."""

    def graph_for(spelling):
        return candidate.read_candidate(
            _arxml_doubles.document(
                tmp_path,
                f"dropped-{len(spelling)}.arxml",
                _package(
                    "    <APPLICATION-SW-COMPONENT-TYPE>\n"
                    "      <SHORT-NAME>A</SHORT-NAME>\n"
                    f"      <SHORT-NAME>{spelling}</SHORT-NAME>\n"
                    "    </APPLICATION-SW-COMPONENT-TYPE>\n"
                ),
            )
        )

    plain = canonical.semantic_projection(graph_for("Second"))
    indented = canonical.semantic_projection(graph_for("\n        Second\n      "))

    assert plain["defects"] == [
        {
            "defect": canonical.DEFECT_SHORT_NAME_DROPPED,
            "key": "/Pkg/A",
            "field": "short_name",
            "raw": "Second",
        }
    ]
    assert canonical.projection_bytes(indented) == canonical.projection_bytes(plain)


def test_no_document_can_make_two_spellings_of_a_name_into_one_key_in_silence(tmp_path):
    """A whole class of attack, asserted as a class rather than as the instances of it that were
    found one at a time.

    Every case below writes an entity a comparator would go looking for by name and then attacks the
    *derivation* of that name -- with a separator, padding, a line break, a child element, a second
    `SHORT-NAME`, a blank one first, a hand-spelled escape. What each attack wants is for the victim
    to leave `entities` while the graph says nothing happened.

    Two outcomes are honest and a third is not. The entity may stay modelled at the key its name
    spells. Or it may be evicted into `duplicate_entities` -- but only where the document really did
    write the same name twice, which the group itself then reports, since a comparator reaching
    `/Pkg/Victim` and finding a duplicate group knows the key is ambiguous. What may never happen is
    an eviction that claims **two different spellings are one name** with nothing in `defects`: that
    is the graph asserting something the document did not say, and it is what a truncated capture
    produced -- two occurrences byte-identical in the projection M3B-2 compares, of two elements the
    document named differently.

    So the invariant asserted here is exactly that: every duplicate group is either explained by a
    defect or holds occurrences that agree, letter for letter, on the name they carry.

    One case reaches the third outcome honestly and is worth naming. Where the document writes *two*
    names on one element it has contradicted itself, and only one of them can be the key; the reader
    carries the smallest -- a function of the names rather than of the order they were written in,
    so that swapping two `SHORT-NAME` siblings cannot change every key beneath the element -- and
    reports the other. `Victim` is then not a key at all, which is fine precisely because it is in
    `defects` by name: a comparator that goes looking for it is told the document wrote it and this
    graph does not carry it, which is what the whole block is for.

    A test enumerating cases cannot prove the class closed; what makes it closed is that the identity
    is captured once and completely and the departure test compares that capture against the emitted
    key, so a route that evaded reporting would have to evade key construction. These cases are the
    record of the routes that were actually found."""

    def attack(inner):
        return candidate.read_candidate(
            _arxml_doubles.document(tmp_path, "attack.arxml", _package(inner))
        )

    def component(short_name, attribute=""):
        return (
            "    <APPLICATION-SW-COMPONENT-TYPE>\n"
            f"      <SHORT-NAME{attribute}>{short_name}</SHORT-NAME>\n"
            "    </APPLICATION-SW-COMPONENT-TYPE>\n"
        )

    attacks = {
        "a-separator": component("Real/Victim") + component("Victim"),
        "padding": component("  Victim  ", ' xml:space="preserve"') + component("Victim"),
        "a-line-break": component("Vic\ntim") + component("Victim"),
        "a-child-element": component("Vic<X/>tim") + component("Victim"),
        "a-second-name": (
            "    <APPLICATION-SW-COMPONENT-TYPE>\n"
            "      <SHORT-NAME>Victim</SHORT-NAME><SHORT-NAME>Decoy</SHORT-NAME>\n"
            "    </APPLICATION-SW-COMPONENT-TYPE>\n"
        ),
        "a-blank-name-first": (
            "    <APPLICATION-SW-COMPONENT-TYPE>\n"
            "      <SHORT-NAME/><SHORT-NAME>Victim</SHORT-NAME>\n"
            "    </APPLICATION-SW-COMPONENT-TYPE>\n"
        ),
        "a-child-element-carrying-the-whole-name": component("<X>Victim</X>"),
        "a-percent-escape-spelled-by-hand": component("Vic%74im") + component("Victim"),
        "a-trailing-child-whose-tail-is-whitespace": component("Victim<X/>   ")
        + component("Victim"),
        "a-comment-splitting-a-name": component("Vic<!-- gap -->tim") + component("Victim"),
    }

    for name, inner in sorted(attacks.items()):
        graph = attack(inner)
        modelled = {key for members in graph["entities"].values() for key in members}
        projection = canonical.semantic_projection(graph)
        census = entities.classify_document(
            entities.load_candidate_document(tmp_path / "attack.arxml")
        )

        dropped = _raw_of(graph, canonical.DEFECT_SHORT_NAME_DROPPED)
        assert ("/Pkg/Victim" in modelled) or graph["duplicate_entities"] or "Victim" in dropped, (
            name
        )
        for group in graph["duplicate_entities"]:
            # Every occurrence, with no "if it has a name" guard: `short_name` is required of all
            # nine record shapes, the `unknown` one included, because an element is an entity here
            # precisely by carrying a `SHORT-NAME`. The guard dates from when an unknown record
            # held only `tag`, and it would now silently narrow this assertion to the modelled
            # collections if some record shape ever lost the field.
            spellings = {occurrence["record"]["short_name"] for occurrence in group["occurrences"]}
            assert len(spellings) <= 1 or graph["defects"], (name, spellings)
        assert entities.check_disjointness(graph) == (), name
        assert entities.check_completeness(graph, census) == (), name
        assert projection["defects"] == graph["defects"], name


# --------------------------------------------------------------------------
# A field the document states twice
# --------------------------------------------------------------------------


def _port_document(first, second):
    """One P-port carrying two references, in the order given."""
    return _package(
        "    <APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>C</SHORT-NAME><PORTS>\n"
        "      <P-PORT-PROTOTYPE><SHORT-NAME>P</SHORT-NAME>\n"
        f"        {first}\n        {second}\n"
        "      </P-PORT-PROTOTYPE>\n"
        "    </PORTS></APPLICATION-SW-COMPONENT-TYPE>\n"
    )


def test_a_second_reference_on_one_element_is_reported_and_does_not_depend_on_document_order(
    tmp_path,
):
    """A record field holds one key, so a port carrying two `PROVIDED-INTERFACE-TREF`s hands the
    reader two answers -- and taking the first handed the choice to the document twice over.

    The decoy written first became the port's `interface_key`; the real one reached neither the
    record nor `defects`, which is the exact shape `short-name-dropped` was added for on the identity
    side. And because "first" is a document-order question, the *semantic projection* -- the artifact
    M3B-2 compares, which exists so that two documents saying the same thing differently compare
    equal -- changed its bytes when the two siblings were swapped.

    So the value is a function of what the document said and not of where it said it (the smallest
    emitted key), every other spelling is recorded as `value-dropped`, and the projection is
    byte-identical under the swap."""
    decoy = '<PROVIDED-INTERFACE-TREF DEST="X">/Pkg/Decoy</PROVIDED-INTERFACE-TREF>'
    real = '<PROVIDED-INTERFACE-TREF DEST="X">/Pkg/Real</PROVIDED-INTERFACE-TREF>'
    forwards = candidate.read_candidate(
        _arxml_doubles.document(tmp_path, "forwards.arxml", _port_document(decoy, real))
    )
    backwards = candidate.read_candidate(
        _arxml_doubles.document(tmp_path, "backwards.arxml", _port_document(real, decoy))
    )

    assert forwards["entities"]["ports"]["/Pkg/C/P"]["interface_key"] == "/Pkg/Decoy"
    assert forwards["defects"] == [
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/C/P",
            "field": "interface_key",
            "raw": "/Pkg/Real",
        }
    ]
    assert canonical.projection_bytes(
        canonical.semantic_projection(forwards)
    ) == canonical.projection_bytes(canonical.semantic_projection(backwards))


def test_a_reference_whose_spelling_contradicts_the_ports_own_direction_is_reported(tmp_path):
    """Four `*-TREF` element names are folded onto one `interface_key`, and the justification for
    that was that the mapping stays recoverable -- "distinguishable by the port's own direction".

    It is not, where the document contradicts itself. A `P-PORT-PROTOTYPE` carrying only a
    `REQUIRED-INTERFACE-TREF` produced `direction: "P"` and that interface, a record saying something
    the document never said and dropping the one thing that made the two spellings tell apart. The
    reference is still read -- refusing it would lose the interface the document does name -- and the
    direction the record cannot carry is recorded instead."""
    required = '<REQUIRED-INTERFACE-TREF DEST="X">/Pkg/If</REQUIRED-INTERFACE-TREF>'
    graph = candidate.read_candidate(
        _arxml_doubles.document(tmp_path, "contradictory.arxml", _port_document(required, ""))
    )

    assert graph["entities"]["ports"]["/Pkg/C/P"]["direction"] == "P"
    assert graph["entities"]["ports"]["/Pkg/C/P"]["interface_key"] == "/Pkg/If"
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/C/P",
            "field": "direction",
            "raw": "R",
        }
    ]


def test_a_second_value_on_one_element_is_reported_like_a_second_reference(tmp_path):
    """The same rule on the value side, since `CATEGORY` is a field a comparison reads: two of them
    is the document stating one field twice, and the one the record does not carry is recorded rather
    than dropped where nothing could report it."""
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "two-categories.arxml",
            _package(
                "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>Dt</SHORT-NAME>\n"
                "      <CATEGORY>REAL</CATEGORY><CATEGORY>DECOY</CATEGORY>\n"
                "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
            ),
        )
    )

    assert graph["entities"]["data_types"]["/Pkg/Dt"]["category"] == "DECOY"
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/Dt",
            "field": "category",
            "raw": "REAL",
        }
    ]


def _blank_value_document(categories, services):
    """One data type and one interface, each stating its field twice, in the order given."""
    return _package(
        "    <APPLICATION-PRIMITIVE-DATA-TYPE><SHORT-NAME>Dt</SHORT-NAME>\n"
        + "".join(f"      <CATEGORY>{text}</CATEGORY>\n" for text in categories)
        + "    </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
        "    <CLIENT-SERVER-INTERFACE><SHORT-NAME>If</SHORT-NAME>\n"
        + "".join(f"      <IS-SERVICE>{text}</IS-SERVICE>\n" for text in services)
        + "    </CLIENT-SERVER-INTERFACE>\n"
    )


def test_a_blank_duplicate_cannot_null_a_field_the_document_stated(tmp_path):
    """The other half of the fix that made a *name* skip a blank spelling, applied to values.

    Pooling every spelling and choosing the smallest made the choice independent of document order,
    which is what the projection needs -- but the empty string sorts before everything, so
    `<CATEGORY> </CATEGORY><CATEGORY>VALUE</CATEGORY>` put `""` in the record and left `VALUE` alive
    only as a `value-dropped` entry, and `<IS-SERVICE> </IS-SERVICE><IS-SERVICE>true</IS-SERVICE>`
    made `is_service` come back `null` for a document that plainly wrote `true`. That is a modelled
    field erased by prepending a blank, and `entities.short_name_reading` had already ruled on this
    exact trade for identities: preventing a loss beats reporting one, so a blank spelling is not
    eligible while any spelling is not blank.

    The blank is still reported -- "the document said two things here" is the fact either way -- and
    the choice stays a function of the values rather than of their order, which the reversed document
    pins.
    """
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path, "blank-first.arxml", _blank_value_document((" ", "VALUE"), (" ", "true"))
        )
    )
    reversed_document = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path, "blank-second.arxml", _blank_value_document(("VALUE", " "), ("true", " "))
        )
    )

    assert graph["entities"]["data_types"]["/Pkg/Dt"]["category"] == "VALUE"
    assert graph["entities"]["interfaces"]["/Pkg/If"]["is_service"] is True
    assert graph["defects"] == [
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/Dt",
            "field": "category",
            "raw": "",
        },
        {
            "defect": canonical.DEFECT_VALUE_DROPPED,
            "key": "/Pkg/If",
            "field": "is_service",
            "raw": "",
        },
    ]
    assert canonical.projection_bytes(
        canonical.semantic_projection(graph)
    ) == canonical.projection_bytes(canonical.semantic_projection(reversed_document))


def test_a_field_stated_only_blank_stays_blank_and_reports_nothing(tmp_path):
    """The complement, so the rule above is "prefer a stated value", not "never carry a blank".

    Where *every* spelling is blank there is nothing to prefer: the document really did state an
    empty category, the record carries it, and no spelling was passed over -- so `defects` says
    nothing, because a `value-dropped` entry naming a value nothing displaced would be a false record
    in an assessment artifact.
    """
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path, "both-blank.arxml", _blank_value_document((" ", "  "), ("true", "true"))
        )
    )

    assert graph["entities"]["data_types"]["/Pkg/Dt"]["category"] == ""
    assert [entry for entry in graph["defects"] if entry["key"] == "/Pkg/Dt"] == []


# --------------------------------------------------------------------------
# The whole key chain: what a document cannot change in silence, and what is out of scope
# --------------------------------------------------------------------------


def _independently_named(document):
    """`{structural path: raw name}` for every element the reader's *documented* rules make an
    entity, computed here from the raw tree and sharing no code with `entities.py`.

    The rules, restated: a recognized AUTOSAR namespace; not a `SHORT-NAME` itself; no
    foreign-namespace and no `SHORT-NAME` ancestor; and a direct `SHORT-NAME` child of its own, in a
    recognized namespace, whose **complete character content** is not blank. Restated rather than
    imported on purpose -- a check that asked `entities.py` who the entities are could only confirm
    that `entities.py` agrees with itself, and self-reference is the shape every hole found under the
    repair reporting has had: a value derived from the document compared against another value
    derived the same way, agreeing about something the document never said."""
    named = {}

    def walk(element, blocked):
        is_autosar = element.tag.startswith("{" + AUTOSAR_NS + "}")
        is_short_name = loading.local_name(element.tag) == "SHORT-NAME"
        if is_autosar and not blocked and not is_short_name:
            for child in element:
                if child.tag == "{" + AUTOSAR_NS + "}SHORT-NAME":
                    text = "".join(child.itertext())
                    if text.strip():
                        named[document.element_paths[element]] = text
                        break
        for child in element:
            walk(child, blocked or not is_autosar or is_short_name)

    walk(document.root, False)
    return named


def _key_by_path(graph):
    """Every key the graph carries, by the structural path it was read from -- duplicate occurrences
    included, since an evicted entity is still one the graph accounts for."""
    keys = {}
    for members in graph["entities"].values():
        for key, entity in members.items():
            keys[entity["path"]] = key
    for key, entity in graph["unknown_entities"].items():
        keys[entity["path"]] = key
    for group in graph["duplicate_entities"]:
        for occurrence in group["occurrences"]:
            keys[occurrence["path"]] = group["key"]
    return keys


KEY_CHAIN_ATTACKS = {
    # An ancestor that could have contributed a segment and did not, in every way a document can
    # arrange that. Each shifts every descendant's key one level and, unreported, collides the
    # descendant with an unrelated real entity.
    "a-blank-package-above-the-victim": (
        "<AR-PACKAGES>"
        "<AR-PACKAGE><SHORT-NAME> </SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE>"
        "</AR-PACKAGES>"
    ),
    "a-vendor-named-package-above-the-victim": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v"><v:SHORT-NAME>Pkg</v:SHORT-NAME>'
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    "several-blank-and-vendor-links": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v"><v:SHORT-NAME>A</v:SHORT-NAME><ELEMENTS>'
        "<AR-PACKAGE><SHORT-NAME/><ELEMENTS>"
        '<AR-PACKAGE xmlns:w="urn:w"><w:SHORT-NAME>C</w:SHORT-NAME><ELEMENTS>{victim}</ELEMENTS>'
        "</AR-PACKAGE></ELEMENTS></AR-PACKAGE></ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    # The same, reached by an ancestor that disqualifies rather than by one that cannot be named.
    "a-foreign-wrapper-above-the-victim": (
        '<AR-PACKAGES><v:EXT xmlns:v="urn:v"><AR-PACKAGE><SHORT-NAME>Pkg</SHORT-NAME>'
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE></v:EXT></AR-PACKAGES>"
    ),
    "a-short-name-above-the-victim": (
        "<AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg{victim}</SHORT-NAME>"
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    # A `SHORT-NAME` minting an entity of its own at a key the document picks, which is the shape
    # the complete capture created: its text joins its parent's name *and* names a second element.
    "a-short-name-that-names-itself": (
        "<AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg<SHORT-NAME>Victim</SHORT-NAME></SHORT-NAME>"
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-short-name-nested-three-deep": (
        "<AR-PACKAGES><AR-PACKAGE><SHORT-NAME>A<SHORT-NAME>B<SHORT-NAME>C</SHORT-NAME>"
        "</SHORT-NAME></SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    # The attack nested inside each of the three places a previous round blessed as safe.
    "the-attack-inside-a-duplicate-group": (
        "<AR-PACKAGES>"
        "<AR-PACKAGE><SHORT-NAME>Dup</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><SHORT-NAME> </SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Dup</SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</AR-PACKAGES>"
    ),
    "the-attack-inside-an-already-repaired-name": (
        "<AR-PACKAGES>"
        "<AR-PACKAGE><SHORT-NAME>A/B</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><SHORT-NAME/><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>A</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><SHORT-NAME>B</SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    "the-attack-inside-a-foreign-namespace": (
        '<AR-PACKAGES><v:A xmlns:v="urn:v"><v:B>'
        "<AR-PACKAGE><SHORT-NAME> </SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</v:B></v:A></AR-PACKAGES>"
    ),
    # A name the document wrote where **no element's naming scan ever looked**: the reading runs
    # only for an AUTOSAR-namespace element and only over its direct children, so a `SHORT-NAME`
    # inside a foreign wrapper was carried nowhere *and* reported nowhere.
    "a-name-inside-a-foreign-wrapper": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v"><v:W><SHORT-NAME>Pkg</SHORT-NAME></v:W>'
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-name-two-foreign-levels-down": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v"><v:W><v:X><SHORT-NAME>Pkg</SHORT-NAME></v:X>'
        "</v:W><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-vendor-name-inside-a-foreign-wrapper": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v"><v:W><v:SHORT-NAME>Pkg</v:SHORT-NAME></v:W>'
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-name-inside-a-foreign-wrapper-inside-a-short-name": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v">'
        "<SHORT-NAME>Pkg<v:W><SHORT-NAME>Deep</SHORT-NAME></v:W></SHORT-NAME>"
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-nested-name-inside-a-foreign-wrapper": (
        '<AR-PACKAGES><AR-PACKAGE xmlns:v="urn:v">'
        "<v:W><SHORT-NAME>Out<SHORT-NAME>In</SHORT-NAME></SHORT-NAME></v:W>"
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
    "a-foreign-wrapper-name-inside-a-duplicate-group": (
        '<AR-PACKAGES xmlns:v="urn:v">'
        "<AR-PACKAGE><SHORT-NAME>Dup</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><v:W><SHORT-NAME>Inner</SHORT-NAME></v:W><ELEMENTS>{victim}</ELEMENTS>"
        "</AR-PACKAGE></ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Dup</SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</AR-PACKAGES>"
    ),
    "a-foreign-wrapper-name-beside-an-already-repaired-name": (
        '<AR-PACKAGES xmlns:v="urn:v">'
        "<AR-PACKAGE><SHORT-NAME>A/B</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><v:W><SHORT-NAME>C</SHORT-NAME></v:W><ELEMENTS>{victim}</ELEMENTS>"
        "</AR-PACKAGE></ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>A</SHORT-NAME><ELEMENTS>"
        "<AR-PACKAGE><SHORT-NAME>B</SHORT-NAME><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES>"
    ),
    # A preserved subtree, since `xml:space` is the one place a value escapes normalization.
    "a-preserved-blank-package": (
        '<AR-PACKAGES><AR-PACKAGE xml:space="preserve"><SHORT-NAME>   </SHORT-NAME>'
        "<ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>"
    ),
}


def test_no_document_can_change_a_key_chain_in_silence(tmp_path, graph_validator):
    """The same class as the one above, asserted over the **whole key chain** rather than over one
    segment.

    A key is not a name. It is the `/`-joined chain of segments contributed by an entity's named
    ancestors and itself, and the document chooses *both* halves of that: which elements contribute,
    and what each contributes. Hardening the second half alone -- a complete capture, compared once
    against the emitted key -- leaves the first wide open, and every attack below walks through it.
    An `AR-PACKAGE` whose only
    `SHORT-NAME` is blank, or is in a vendor namespace, contributes nothing; every key beneath it
    loses a level; `/Pkg/Victim` is emitted as `/Victim`, where an unrelated real package called
    `Victim` collides with it and evicts both out of `entities` into `duplicate_entities` -- with
    `defects` empty, all three invariants clean and the graph schema-valid. A `SHORT-NAME` that
    contained a `SHORT-NAME` did the same from the other side, satisfying the entity rule and minting
    a phantom at a key the document picked.

    So the invariant is stated over both halves, and it is checked against an **independent**
    re-implementation of the rules (:func:`_independently_named`) rather than against the reader's
    own census, because a check that asks the classifier who the entities are can only confirm that
    the classifier agrees with itself:

    1. every element the documented rules name is modelled, and no element they do not is;
    2. every emitted key is exactly the chain those elements spell;
    3. every `SHORT-NAME` the document wrote and the graph does **not** carry -- blank, vendor,
       second, written under an ancestor that disqualifies it, or written where no element's naming
       scan ever looked -- appears in `defects` by name; and
    4. where the truncated and the complete readings of a name differ, `defects` says the reader
       chose one.

    Together those close the class rather than the instances: a route that changed a key without
    failing (1) or (2) does not exist, and a route that removed a name without failing (3) would have
    to be a name the document never wrote.

    **That last clause is the reader's boundary, not a proof of impossibility, and every shape in
    this table writes a `SHORT-NAME`.** A document that simply *omits* one -- an `AR-PACKAGE` with no
    `SHORT-NAME` at all -- shifts every descendant's key just as effectively, and nothing here
    reports it because there is nothing written to report. Covering that would mean deciding which
    tags *ought* to carry a name, which is schema knowledge this reader is forbidden to grow. Such a
    document is invalid against R22-11, so it is `xavet arxml validate`'s business, and
    :data:`OMITTED_NAME_SHAPES` below pins the behaviour as the deliberate boundary it is."""
    victim = (
        "<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Victim</SHORT-NAME>"
        "</APPLICATION-SW-COMPONENT-TYPE>"
    )
    for name, template in sorted(KEY_CHAIN_ATTACKS.items()):
        path = _arxml_doubles.document(
            tmp_path,
            f"{name}.arxml",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<AUTOSAR xmlns="{AUTOSAR_NS}">{template.format(victim=victim)}</AUTOSAR>\n',
        )
        document = entities.load_candidate_document(path)
        graph = candidate.graph_from_document(document)
        projection = canonical.semantic_projection(graph)
        expected = _independently_named(document)
        emitted = _key_by_path(graph)
        dropped = _raw_of(graph, canonical.DEFECT_SHORT_NAME_DROPPED)
        escaped = _raw_of(graph, canonical.DEFECT_SHORT_NAME_ESCAPED)
        flattened = _raw_of(graph, canonical.DEFECT_MIXED_CONTENT_FLATTENED)

        assert _arxml_doubles.all_errors(graph_validator, graph) == [], name
        assert set(emitted) == set(expected), name
        assert projection["defects"] == graph["defects"], name

        for element_path, raw in expected.items():
            chain, walk = [], element_path
            while walk:
                if walk in expected:
                    chain.append(canonical.key_segment(canonical.normalize_text(expected[walk])))
                walk = walk.rsplit(canonical.KEY_SEPARATOR, 1)[0]
            assert emitted[element_path] == canonical.KEY_SEPARATOR + canonical.KEY_SEPARATOR.join(
                reversed(chain)
            ), (name, element_path)
            segment = emitted[element_path].rsplit(canonical.KEY_SEPARATOR, 1)[-1]
            assert segment == raw or raw in escaped, (name, segment, raw)

        # Over **every** element, not only the AUTOSAR-namespace ones. Filtering the parents here
        # made the assertion agree with the reader's own scan instead of with the document: a
        # `SHORT-NAME` inside `<v:W>` has a foreign parent, so this loop skipped exactly the names
        # the reader was also skipping, and the two silences confirmed each other. `expected` holds
        # no foreign element, so `content == carried` is false for one anyway and the name has
        # nowhere to go but `dropped`.
        for element in document.root.iter():
            carried = expected.get(document.element_paths[element])
            taken = False
            for child in element:
                if loading.local_name(child.tag) != "SHORT-NAME":
                    continue
                content = "".join(child.itertext())
                if (
                    not taken
                    and content == carried
                    and child.tag.startswith("{" + AUTOSAR_NS + "}")
                ):
                    taken = True
                    continue
                assert canonical.normalize_text(content) in dropped, (name, content)
                if (child.text or "") != content:
                    assert canonical.normalize_text(content) in flattened, (name, content)


#: Documents that shift a key by writing **no** `SHORT-NAME` where one belongs, with the key the
#: victim is emitted at. Every one of them is out of this reader's scope by an explicit decision --
#: see the test below -- and they are listed here so the boundary is executable rather than a
#: paragraph. Each is invalid against R22-11, which requires a `SHORT-NAME` on every identifiable
#: element and admits a foreign namespace nowhere.
OMITTED_NAME_SHAPES = {
    "an-unnamed-package-above-the-victim": (
        "<AR-PACKAGES><AR-PACKAGE><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>",
        "/Victim",
    ),
    "two-unnamed-packages-above-the-victim": (
        "<AR-PACKAGES><AR-PACKAGE><ELEMENTS>"
        "<AR-PACKAGE><ELEMENTS>{victim}</ELEMENTS></AR-PACKAGE>"
        "</ELEMENTS></AR-PACKAGE>"
        "<AR-PACKAGE><SHORT-NAME>Victim</SHORT-NAME></AR-PACKAGE></AR-PACKAGES>",
        "/Victim",
    ),
    "an-unnamed-component-owning-the-victim": (
        "<AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg</SHORT-NAME><ELEMENTS>"
        "<APPLICATION-SW-COMPONENT-TYPE><PORTS>{victim}</PORTS></APPLICATION-SW-COMPONENT-TYPE>"
        "</ELEMENTS></AR-PACKAGE></AR-PACKAGES>",
        "/Pkg/Victim",
    ),
}


def test_a_document_that_omits_a_short_name_is_out_of_this_readers_scope(tmp_path, graph_validator):
    """The deliberate boundary of the reader's reporting contract, pinned so nobody reads its
    silence here as an unnoticed bug.

    What `read` guarantees is stated over what the document **wrote**: every `SHORT-NAME` element
    anywhere in the file is either carried as some element's name or reported in `defects`, and every
    key that does not spell the name it came from is reported too. A document that writes no
    `SHORT-NAME` at all falls outside that sentence rather than through a hole in it. There is
    nothing written to report, and the only way to notice the omission is to know which tags *ought*
    to carry a name -- schema knowledge this reader deliberately does not have, because a reader that
    grew it would be the second, weaker validator the plan forbids, disagreeing with the real one on
    documents nobody tested.

    Two other verbs cover it, and they cover it properly. R22-11 requires a `SHORT-NAME` on every
    identifiable element and declares no `xsd:any`, so each shape below is **invalid**, and `xavet
    arxml validate` says so against the official schema. And an entity that a comparison expected and
    did not find is M3B-2's finding, made against the reference. **For an untrusted candidate, `read`
    is composed with `validate`; it does not replace it.**

    So the assertions here are of the current behaviour, deliberately: the key shifts, `defects` says
    nothing about it, all three invariants hold and the graph is schema-valid. If a later change
    makes one of these report something, this test is the place to decide that on purpose.
    """
    victim = (
        "<APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Victim</SHORT-NAME>"
        "</APPLICATION-SW-COMPONENT-TYPE>"
    )
    port = "<P-PORT-PROTOTYPE><SHORT-NAME>Victim</SHORT-NAME></P-PORT-PROTOTYPE>"
    for name, (template, shifted) in sorted(OMITTED_NAME_SHAPES.items()):
        body = template.format(victim=port if "PORTS" in template else victim)
        path = _arxml_doubles.document(
            tmp_path,
            f"{name}.arxml",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<AUTOSAR xmlns="{AUTOSAR_NS}">{body}</AUTOSAR>\n',
        )
        document = entities.load_candidate_document(path)
        graph = candidate.graph_from_document(document)
        emitted = set(_key_by_path(graph).values())

        assert _arxml_doubles.all_errors(graph_validator, graph) == [], name
        assert entities.check_completeness(graph, entities.classify_document(document)) == (), name
        assert entities.check_disjointness(graph) == (), name
        assert entities.check_tag_histogram(graph) == (), name
        # The key really is the shifted one -- the boundary is a loss, not a curiosity.
        assert shifted in emitted, (name, sorted(emitted))
        # And nothing is reported, because nothing was written to report.
        assert graph["defects"] == [], name


def test_a_name_written_on_a_nested_element_is_carried_by_that_element(tmp_path):
    """The near neighbour of the shapes above, and the one that is *not* silent.

    `<AR-PACKAGE><ANNOTATIONS><SHORT-NAME>Pkg</SHORT-NAME></ANNOTATIONS>` writes a name one level
    below where a package's name belongs. The package itself wrote none, so its key contribution is
    gone and the component beneath it shifts -- that half is the boundary above. But the name is
    *not* lost: `ANNOTATIONS` is a recognized-namespace element carrying its own direct
    `SHORT-NAME`, so it is an entity in its own right and the document's own spelling reaches the
    graph as `/Pkg` in `unknown_entities`, where M3B-2 sees both it and the shifted component.

    This is the difference between "written where the reader never looked" -- which was a bug and is
    fixed, since a name inside a foreign wrapper is now reported -- and "written on a different
    element than the one that needed it", which is the document saying something the graph faithfully
    carries.
    """
    path = _arxml_doubles.document(
        tmp_path,
        "name-one-level-down.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{AUTOSAR_NS}"><AR-PACKAGES><AR-PACKAGE>'
        "<ANNOTATIONS><SHORT-NAME>Pkg</SHORT-NAME></ANNOTATIONS>"
        "<ELEMENTS><APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Victim</SHORT-NAME>"
        "</APPLICATION-SW-COMPONENT-TYPE></ELEMENTS>"
        "</AR-PACKAGE></AR-PACKAGES></AUTOSAR>\n",
    )
    graph = candidate.read_candidate(path)

    assert "/Pkg" in graph["unknown_entities"]
    assert set(graph["entities"]["components"]) == {"/Victim"}
    assert graph["defects"] == []


# --------------------------------------------------------------------------
# What a defect names, and that it reaches a schema-valid projection
# --------------------------------------------------------------------------


def _field_names(value):
    """Every field name anywhere inside one record, nested collections included: an endpoint's
    `port_key` and a data element's `type_key` name where a value lives exactly as a port's
    `interface_key` does."""
    if isinstance(value, dict):
        for name, child in value.items():
            yield name
            yield from _field_names(child)
    elif isinstance(value, list):
        for child in value:
            yield from _field_names(child)


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_every_defect_names_a_field_of_the_record_it_was_read_for(path):
    """The vocabulary `field` is written in, swept over every document this suite reads.

    The graph schema defines `field` as "where in that entity's record it lives", so an entry naming
    `REQUIRED-INTERFACE-TREF` would be false twice over: no record has a field of that name, and a
    comparator would have to re-implement this reader's element-to-field tables to learn that the
    field affected is `interface_key`. `tag` is the one member naming no record field, because the
    node it belongs to has no record and no key at all."""
    graph = candidate.read_candidate(path)
    known = {"tag"}
    for collection in list(graph["entities"].values()) + [graph["unknown_entities"]]:
        for record in collection.values():
            known |= set(_field_names(record)) - {"path", "location"}
    for group in graph["duplicate_entities"]:
        for occurrence in group["occurrences"]:
            known |= set(_field_names(occurrence["record"]))
    for entry in graph["defects"]:
        assert entry["field"] in known, (path, entry)


def test_the_committed_fixtures_carry_defects_for_the_sweep_above():
    """The sweep is only worth its name if the fixtures really carry defects."""
    assert {entry["field"] for entry in _read_fixture("repaired-identifiers.arxml")["defects"]} == {
        "short_name",
        "interface_key",
    }


def test_a_malformed_reference_becomes_a_key_rather_than_an_error_or_a_null():
    """`/Pkg[1]//If/` is not a well-formed AUTOSAR path, and it is still evidence. Escaped segment by
    segment, with the empty ones spelled `%00`, it stays a key the schema accepts and a value M3B-2
    can report as dangling -- where `null` would have said the document names nothing at all."""
    port = _read_fixture("repaired-identifiers.arxml")["entities"]["ports"]["/Pkg/A/Malformed"]

    assert port["interface_key"] == "/Pkg%5B1%5D/%00/If/%00"
    assert (
        port["interface_key"]
        not in _read_fixture("repaired-identifiers.arxml")["entities"]["interfaces"]
    )


def test_defects_survive_into_the_projection_and_are_deduplicated_and_sorted():
    """A comparison is made over the projection, so a defect visible only in the graph would be one
    nobody could ever report. Deduplicated because a namespace escaped on four hundred elements says
    one thing four hundred times."""
    graph = _read_fixture("repaired-identifiers.arxml")
    projection = canonical.semantic_projection(graph)

    assert projection["defects"] == graph["defects"]
    assert canonical.sorted_defects(graph["defects"] + graph["defects"]) == graph["defects"]
    assert graph["defects"] == sorted(graph["defects"], key=canonical.defect_order)


def test_the_reader_cannot_emit_a_graph_its_own_schema_rejects(
    tmp_path, graph_validator, projection_validator
):
    """The sweep the committed fixtures cannot be: hostile *shapes*, generated here, each one a value
    that the graph's own vocabulary has no unrepaired spelling for.

    The plan's exit condition is that a foreign ARXML reads into a schema-conformant graph, and a
    sweep over documents this project authored proves that only for documents this project authored.
    Every case below produced a schema-*invalid* graph before the repair existed, and every one of
    them is a shape a real export can carry.
    """

    def wrap(inner, extra=""):
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<AUTOSAR xmlns="{AUTOSAR_NS}"{extra}>\n'
            "  <AR-PACKAGES>\n"
            "    <AR-PACKAGE>\n"
            "      <SHORT-NAME>Pkg</SHORT-NAME>\n"
            "      <ELEMENTS>\n"
            f"{inner}"
            "      </ELEMENTS>\n"
            "    </AR-PACKAGE>\n"
            "  </AR-PACKAGES>\n"
            "</AUTOSAR>\n"
        )

    def component(short_name, body="", preserve=False):
        space = ' xml:space="preserve"' if preserve else ""
        return (
            "        <APPLICATION-SW-COMPONENT-TYPE>\n"
            f"          <SHORT-NAME{space}>{short_name}</SHORT-NAME>\n"
            f"{body}"
            "        </APPLICATION-SW-COMPONENT-TYPE>\n"
        )

    def data_type(body):
        return (
            "        <APPLICATION-PRIMITIVE-DATA-TYPE>\n"
            "          <SHORT-NAME>T</SHORT-NAME>\n"
            f"{body}"
            "        </APPLICATION-PRIMITIVE-DATA-TYPE>\n"
        )

    hostile = {
        "separator-in-a-short-name": wrap(component("A/B")),
        "brackets-in-a-short-name": wrap(component("Bracket[1]")),
        "percent-in-a-short-name": wrap(component("Pct%2F")),
        "every-excluded-character-at-once": wrap(component("a/b[c]d%e")),
        "a-short-name-of-only-excluded-characters": wrap(component("///")),
        "a-line-break-in-a-short-name": wrap(component("Two\nLines")),
        "a-tab-in-a-short-name": wrap(component("Two\tWords")),
        "a-reference-with-an-empty-segment": wrap(
            data_type(
                "          <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>"
                "<SW-DATA-DEF-PROPS-CONDITIONAL>"
                '<COMPU-METHOD-REF DEST="COMPU-METHOD">/A//B</COMPU-METHOD-REF>'
                "</SW-DATA-DEF-PROPS-CONDITIONAL>"
                "</SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
            )
        ),
        "a-reference-that-is-only-a-separator": wrap(
            data_type(
                "          <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>"
                "<SW-DATA-DEF-PROPS-CONDITIONAL>"
                '<COMPU-METHOD-REF DEST="COMPU-METHOD">/</COMPU-METHOD-REF>'
                "</SW-DATA-DEF-PROPS-CONDITIONAL>"
                "</SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
            )
        ),
        "a-reference-carrying-a-positional-index": wrap(
            data_type(
                "          <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>"
                "<SW-DATA-DEF-PROPS-CONDITIONAL>"
                '<UNIT-REF DEST="UNIT">/Pkg[1]/Unit</UNIT-REF>'
                "</SW-DATA-DEF-PROPS-CONDITIONAL>"
                "</SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
            )
        ),
        "a-line-break-in-a-preserved-category": wrap(
            data_type('          <CATEGORY xml:space="preserve">line one\nline two</CATEGORY>\n')
        ),
        "a-line-break-in-a-preserved-symbol": wrap(
            component(
                "Behaviour",
                "          <INTERNAL-BEHAVIORS><SWC-INTERNAL-BEHAVIOR>"
                "<SHORT-NAME>B</SHORT-NAME><RUNNABLES><RUNNABLE-ENTITY>"
                "<SHORT-NAME>R</SHORT-NAME>"
                '<SYMBOL xml:space="preserve">one\ntwo</SYMBOL>'
                "</RUNNABLE-ENTITY></RUNNABLES>"
                "</SWC-INTERNAL-BEHAVIOR></INTERNAL-BEHAVIORS>\n",
            )
        ),
        "a-line-break-in-a-preserved-enum-literal": wrap(
            "        <COMPU-METHOD>\n"
            "          <SHORT-NAME>M</SHORT-NAME>\n"
            "          <COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE><COMPU-CONST>"
            '<VT xml:space="preserve">one\ntwo</VT>'
            "</COMPU-CONST></COMPU-SCALE></COMPU-SCALES></COMPU-INTERNAL-TO-PHYS>\n"
            "        </COMPU-METHOD>\n"
        ),
        "a-separator-in-a-namespace-uri": wrap(
            component("C", "          <v:EXT>x</v:EXT>\n"),
            extra=' xmlns:v="urn:vendor|weird"',
        ),
        # A character reference, which attribute-value normalization keeps: the URI really does
        # reach the reader carrying a newline, and the graph's `qualified_tag` forbids one outright.
        "a-line-break-in-a-namespace-uri": wrap(
            component("C", "          <v:EXT>x</v:EXT>\n"),
            extra=' xmlns:v="urn:vendor&#10;weird"',
        ),
        # Whitespace `IDENTIFIER` does not admit, in the two shapes that evict a real entity out of
        # `entities`: one padded name colliding with a plain one, and one element named twice.
        "a-padded-short-name": wrap(component("  Padded  ", preserve=True) + component("Padded")),
        "a-second-short-name-on-one-element": wrap(
            component("First", "          <SHORT-NAME>Second</SHORT-NAME>\n")
        ),
        # A blank name first, which used to make the element nameless and take the real name out of
        # the graph with it; and mixed content, which used to truncate a name into the key and the
        # record alike, where no comparison of the two could notice.
        "a-blank-short-name-before-a-real-one": wrap(
            component("", "          <SHORT-NAME>Real</SHORT-NAME>\n")
        ),
        "mixed-content-in-a-short-name": wrap(component("Twin<X/>Extra") + component("Twin")),
        "a-reference-written-relative-to-nothing": wrap(
            data_type(
                "          <SW-DATA-DEF-PROPS><SW-DATA-DEF-PROPS-VARIANTS>"
                "<SW-DATA-DEF-PROPS-CONDITIONAL>"
                '<UNIT-REF DEST="UNIT">Pkg/Unit</UNIT-REF>'
                "</SW-DATA-DEF-PROPS-CONDITIONAL>"
                "</SW-DATA-DEF-PROPS-VARIANTS></SW-DATA-DEF-PROPS>\n"
            )
        ),
        "a-percent-in-a-namespace-uri": wrap(
            component("C", "          <v:EXT>x</v:EXT>\n"),
            extra=' xmlns:v="urn:vendor%weird"',
        ),
        "an-element-in-no-namespace-at-all": wrap(component("C", "          <bare>x</bare>\n")),
        # Two elements whose repaired keys collide: the collision is real, and it is a collision
        # between two *repaired* keys, which is the case a partition could get wrong by comparing
        # raw names on one side and escaped ones on the other.
        "a-colliding-key-whose-occurrences-were-both-repaired": wrap(
            component("A/B") + component("A/B")
        ),
    }

    # Schema conformance is only half of what these documents are owed. Every case but one departs
    # from the document's own bytes somewhere, and a repair nobody can see is the smoothing-away
    # that makes an assessment worthless -- so each must also leave an entry in `defects`, and that
    # entry must survive into the projection M3B-2 compares. The exception is the element in no
    # namespace at all: `|bare` is a tag the graph spells exactly as the document wrote it, so
    # recording a repair there would be recording one that never happened. Mixed content in a short
    # name is *not* a second such case, though it was once listed as one: reading `Twin<X/>Extra` as
    # `TwinExtra` keeps the entity distinct from the sibling really named `Twin`, which is the point,
    # but choosing to read markup as text is still a decision the document can aim, so the flattening
    # is reported even though no character of the name was escaped.
    without_repair = {"an-element-in-no-namespace-at-all"}

    for name, text in sorted(hostile.items()):
        path = _arxml_doubles.document(tmp_path, f"{name}.arxml", text)
        graph = candidate.read_candidate(path)
        projection = canonical.semantic_projection(graph)

        assert _arxml_doubles.all_errors(graph_validator, graph) == [], name
        assert _arxml_doubles.all_errors(projection_validator, projection) == [], name
        assert entities.check_tag_histogram(graph) == (), name
        assert entities.check_disjointness(graph) == (), name
        census = entities.classify_document(entities.load_candidate_document(path))
        assert entities.check_completeness(graph, census) == (), name
        assert (graph["defects"] == []) == (name in without_repair), name
        assert projection["defects"] == graph["defects"], name
