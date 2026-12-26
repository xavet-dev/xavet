"""The candidate ARXML reader.

Five families of assertion, and each is written against the failure the obvious implementation
produces rather than against the success the right one does:

* **The fixtures.** Every committed candidate document reads into a graph the committed schema
  accepts, projects into a projection the projection schema accepts, and satisfies the counting and
  disjointness invariants `entities.py` states -- swept over the *directory* rather than over a list,
  so a fixture added later joins these assertions by existing. The fixtures are deliberately unlike
  the EPB reference in prefix, nesting, order and content, because a reader tested only against the
  file this project wrote proves only that it can read that file. Each was checked against the real
  AUTOSAR R22-11 schema while it was authored: of the nine, seven are schema-valid and two --
  `repaired-identifiers.arxml` and `vendor-extension.arxml` -- depart in exactly the places their own
  headers enumerate.
* **The absence of reference knowledge.** A source scan asserting `candidate.py` names no file under
  `reference/`, states no path of its own, and imports no part of `tools.harness` -- plus a read
  driven from a temporary directory under a name nothing in the tree has ever seen, which is what
  makes "driven entirely by its argument" an observation rather than a claim about the source.
* **The hardened loader, still hardened.** Every hostile fixture M3B-1a committed is pointed at this
  reader and expected to be refused by exactly the reason M3B-1a's own table names. The table is
  imported from that suite rather than restated: two copies of it could drift into two meanings, and
  the whole point of the assertion is that this reader has no parser of its own.
* **The namespace rule, under attack.** The vendor fixture carries the shapes that defeat a
  careless matcher -- a foreign `SHORT-NAME`, a foreign element named exactly like an AUTOSAR one,
  an AUTOSAR `SHORT-NAME` *inside* a foreign element, an AUTOSAR `*-TREF` inside one, and a whole
  AUTOSAR port nested under a vendor wrapper -- and none of them may be modelled while all of them
  stay visible in `unmodelled_nodes`. The last two are the sharp ones: a vendor extension may be
  present, and it may not supply an AUTOSAR entity's model content, whether it reaches for it
  through a value read or through ownership.
* **What a collision costs.** The colliding fixture's two groups are asserted to keep every
  occurrence in full, with its own `collection` tag, and to put none of them in `entities`. Its
  same-collection group deliberately holds occurrences that *differ*: a fixture whose occurrences
  were identical would pass even if one of them were dropped.

The rest of the group has its own files:

- `test_arxml_candidate_nesting.py`: the repair contract, repaired keys and references nested where
  they do not belong;
- `test_arxml_candidate_names.py`: the repair contract, names, duplicates, blanks and what a defect
  names;
- `test_arxml_candidate_values.py`: `xml:space`, nested entities, port variants and the small rules.
"""

from __future__ import annotations

import ast
import json

import pytest

from tools.assessment.arxml import candidate, canonical, entities, loading
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._arxml_candidate import (
    AUTOSAR_NS,
    _duplicate_group,
    _every_key_field,
    _raw_of,
    _read_fixture,
    _reader_module,
)
from tools.assessment.tests._arxml_doubles import (
    ASSESSMENT_DIR,
    CANDIDATE_DIR,
    candidate_fixtures,
    every_document,
)
from tools.assessment.tests.test_arxml_loading import HOSTILE_DIR, HOSTILE_REFUSALS
from tools.harness.tests._built_files import document_parameters

VENDOR_NS = "http://example.invalid/vendor/1.0"


# --------------------------------------------------------------------------
# The fixtures: shape, schema conformance and the invariants, over the directory.
# --------------------------------------------------------------------------


def test_the_fixture_directory_holds_every_declared_candidate_and_nothing_else():
    """The directory *is* the inventory, and the delta set is what the wheel is built from. A
    fixture that exists without being declared travels in no wheel; one declared without existing
    makes every sweep below quietly narrower."""
    declared = {
        name.rsplit("/", 1)[1]
        for name in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if name.startswith("fixtures/arxml/candidate/")
    }

    assert {path.name for path in candidate_fixtures()} == declared
    assert declared


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_every_document_reads_into_a_schema_conformant_graph(path, graph_validator):
    graph = candidate.read_candidate(path)

    assert _arxml_doubles.all_errors(graph_validator, graph) == []
    assert graph["schema_version"] == candidate.GRAPH_SCHEMA_VERSION
    assert set(graph["entities"]) == set(entities.MODELLED_COLLECTIONS)


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_every_document_projects_into_a_schema_conformant_projection(path, projection_validator):
    projection = candidate.read_projection(path)

    assert _arxml_doubles.all_errors(projection_validator, projection) == []


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_every_invariant_holds_on_every_document(path):
    """Completeness, the tag histogram and disjointness, asserted over the graph the **reader**
    built rather than over one a test assembled. Task 2 could only drive its arithmetic through a
    hand-built census graph, because no reader existed; this is where the same predicates meet the
    real thing."""
    document = entities.load_candidate_document(path)
    graph = candidate.graph_from_document(document)
    census = entities.classify_document(document)

    assert entities.check_completeness(graph, census) == ()
    assert entities.check_tag_histogram(graph) == ()
    assert entities.check_disjointness(graph) == ()
    assert entities.accounted_entity_count(graph) == census.entity_count


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_reading_the_same_document_twice_produces_identical_bytes(path):
    """A graph is machine output that travels between two milestones, so its bytes are the
    interface. Two reads that agreed on the model but not on serialization order would make every
    downstream digest depend on dictionary iteration order."""
    first = canonical.projection_bytes(candidate.read_candidate(path))
    second = canonical.projection_bytes(candidate.read_candidate(path))

    assert first == second


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_the_source_block_names_a_basename_and_the_bytes_that_were_read(path):
    """No directory from the operator's -- or the assessed party's -- machine may enter a graph
    that travels into an evidence bundle. The read is driven by an absolute path on purpose: a
    relative one would pass this even if the reader recorded whatever it was given."""
    graph = candidate.read_candidate(path.resolve())
    source = graph["source"]

    assert source["file_name"] == path.name
    assert "/" not in source["file_name"] and "\\" not in source["file_name"]
    assert source["content_hash"] == loading.document_digest(path)
    assert source["byte_size"] == path.stat().st_size


# --------------------------------------------------------------------------
# No default path, no reference knowledge, no harness.
# --------------------------------------------------------------------------


def _string_constants(tree):
    """Every string literal in the module, docstrings included.

    Docstrings included deliberately: the rule this scan enforces is that the reader carries no
    knowledge of where a document lives, and a path written into a docstring is a path a later edit
    can lift into code.
    """
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_the_reader_names_no_file_under_the_reference_tree():
    """A source scan, because the absence has to hold for *every* document rather than for the ones
    a test happened to try. `tools/harness/arxml.py` keeps its two source paths as module constants;
    that is what makes it a reference loader and this a different program.

    `Epb` is matched **case-sensitively** and `epb` is not, which is the one difference from the two
    sibling scans (`test_arxml_entities.py`, `test_arxml_canonical.py`) and is deliberate rather than
    an oversight: `Epb` in that casing is the reference file's own basename, while this module's
    docstring says in prose that it has "no knowledge of the EPB reference" -- which is the very
    absence being asserted, not a violation of it. Case-folding here would fail the test on the
    sentence that states the property. The vacuity guard is the part all three do share."""
    literals = _string_constants(_reader_module())
    offenders = [
        text for text in literals if "reference/" in text or ".arxml" in text or "Epb" in text
    ]

    assert literals, "no string literal at all would make this scan vacuous"
    assert offenders == []


def test_the_reader_declares_no_module_level_path_of_its_own():
    """Every module-level constant is a rule or a table, never a location. A default path here
    would make "read the candidate" mean "read the one we know about" the first time a caller
    forgot an argument -- which is exactly what `tools/harness/arxml.py` does, and exactly what
    makes it a *reference* loader rather than this.

    Written against the *values* rather than against the names: a constant called `SOURCE` holding
    a path is the thing being forbidden, and a name-based scan would miss it while tripping over
    `PORT_DIRECTIONS`.
    """
    tree = _reader_module()
    literals = []
    constructors = []
    for node in tree.body:
        value = getattr(node, "value", None)
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or value is None:
            continue
        for child in ast.walk(value):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                literals.append(child.value)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                constructors.append(child.func.id)

    assert literals, "no module-level string constants at all would make this scan vacuous"
    assert [text for text in literals if "/" in text or "\\" in text] == []
    assert "Path" not in constructors


def test_the_reader_imports_no_part_of_the_harness():
    """The `CanonicalGraph` the harness returns is a reference loader's answer, stamped `extracted`
    or `authored`. An import of it here would be this reader inheriting a claim about provenance it
    has no business making."""
    imported = set()
    for node in ast.walk(_reader_module()):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")

    assert imported
    assert not {name for name in imported if name.split(".")[:2] == ["tools", "harness"]}


def test_reading_is_driven_entirely_by_its_argument(tmp_path):
    """The same bytes under a name nothing in this tree has ever seen, in a directory created for
    this test, read with no environment and no configuration -- and producing the same model as the
    committed copy. Only `source` differs, which is what `source` is for."""
    original = CANDIDATE_DIR / "prefixed-composition.arxml"
    moved = tmp_path / "an-export-from-somebody-elses-toolchain.arxml"
    moved.write_bytes(original.read_bytes())

    from_fixture = candidate.read_candidate(original)
    from_elsewhere = candidate.read_candidate(moved)

    assert from_elsewhere["source"]["file_name"] == moved.name
    assert from_elsewhere["source"]["content_hash"] == from_fixture["source"]["content_hash"]
    assert canonical.projection_bytes(
        canonical.semantic_projection(from_elsewhere)
    ) == canonical.projection_bytes(canonical.semantic_projection(from_fixture))


# --------------------------------------------------------------------------
# The hardened loader, reached through rather than around.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS), ids=lambda name: name)
def test_a_hostile_document_is_refused_here_by_the_same_name_it_is_refused_by_there(name):
    """M3B-1a's own table, imported rather than restated. The reader has no parser of its own, so
    the untrusted-input limits apply to a candidate read exactly as they do to a validation -- and
    that is an assertion about *this* entry point, not an inference from a shared import."""
    with pytest.raises(loading.LoadError) as refusal:
        candidate.read_candidate(HOSTILE_DIR / name)

    assert refusal.value.reason == HOSTILE_REFUSALS[name]


def test_a_root_in_an_unrecognized_namespace_is_refused_rather_than_read_as_empty(tmp_path):
    """The refusal this package added for itself. A graph with zero entities is indistinguishable
    from a document that genuinely models nothing, and an assessor may conclude nothing from
    either."""
    path = _arxml_doubles.document(
        tmp_path, "foreign-root.arxml", _arxml_doubles.FOREIGN_ROOT_ARXML
    )

    with pytest.raises(entities.CandidateLoadError) as refusal:
        candidate.read_candidate(path)

    assert refusal.value.reason == entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED
    assert isinstance(refusal.value, loading.LoadError)


def test_a_tighter_limit_stated_by_the_caller_reaches_the_loader(tmp_path):
    """`limits` is passed straight through, so a caller that needs a bound tighter than the module
    default states it once. Proved by making a document this reader otherwise reads fail on a limit
    the caller chose."""
    path = _arxml_doubles.document(tmp_path, "shallow.arxml", _arxml_doubles.MINIMAL_ARXML)

    with pytest.raises(loading.LoadError) as refusal:
        candidate.read_candidate(path, max_depth=1)

    assert refusal.value.reason == loading.REASON_NESTING_TOO_DEEP


# --------------------------------------------------------------------------
# The namespace rule, under attack.
# --------------------------------------------------------------------------


def test_no_foreign_namespace_element_is_modelled_as_an_autosar_entity():
    """The three traps the vendor fixture carries. The third is the sharp one: the `SHORT-NAME`
    inside `<v:P-PORT-PROTOTYPE>` really is in the AUTOSAR namespace, so a rule that asked only
    "does it have an AUTOSAR SHORT-NAME child?" would model a vendor element as a port."""
    graph = _read_fixture("vendor-extension.arxml")
    modelled = {key for members in graph["entities"].values() for key in members} | set(
        graph["unknown_entities"]
    )

    assert not [key for key in modelled if key.endswith("NotAnEntity")]
    assert not [key for key in modelled if key.endswith("StillNotAPort")]
    assert set(graph["entities"]["ports"]) == {"/Extended/Instrumented/RealPort"}


def test_foreign_namespace_content_stays_visible_in_the_tag_histogram():
    """Discarding it would make a vendor-extension policy unimplementable; modelling it would be a
    lie. Counting it under its own namespace is the third answer."""
    tags = _read_fixture("vendor-extension.arxml")["unmodelled_nodes"]["tags"]
    foreign = {tag: count for tag, count in tags.items() if tag.startswith(VENDOR_NS + "|")}

    assert foreign == {
        f"{VENDOR_NS}|GENERATOR": 1,
        f"{VENDOR_NS}|SHORT-NAME": 1,
        f"{VENDOR_NS}|VERSION": 1,
        f"{VENDOR_NS}|P-PORT-PROTOTYPE": 1,
        f"{VENDOR_NS}|EXT": 1,
        f"{VENDOR_NS}|EXT-PORTS": 1,
    }
    # The vendor's own `P-PORT-PROTOTYPE` is counted under the *vendor's* URI, so the one AUTOSAR
    # tag of that name in this histogram is the port smuggled inside `<v:EXT-PORTS>`: an element in
    # the AUTOSAR namespace, carrying its own `SHORT-NAME`, and a structural node all the same
    # because a foreign ancestor disqualifies as surely as a foreign tag. The real port is an
    # entity, so it is not in the histogram at all.
    assert tags[f"{AUTOSAR_NS}|P-PORT-PROTOTYPE"] == 1


def test_a_foreign_wrapper_cannot_supply_an_autosar_entitys_model_content():
    """The sharper half of the namespace rule, and the one a classification-only fixture leaves
    untested. The `<PROVIDED-INTERFACE-TREF>` inside `<v:EXT>` really is in the AUTOSAR namespace, so
    a search that checked only the namespace of the element it *landed on* would read the vendor's
    key as this port's interface -- counting the same bytes as vendor content in `unmodelled_nodes`
    and folding them into an AUTOSAR record at the same time."""
    graph = _read_fixture("vendor-extension.arxml")
    port = graph["entities"]["ports"]["/Extended/Instrumented/RealPort"]

    assert port["interface_key"] == "/Extended/RealInterface"
    assert "/Vendor/Injected" not in json.dumps(graph)
    assert graph["unmodelled_nodes"]["tags"][f"{VENDOR_NS}|EXT"] == 1


def test_a_foreign_wrapper_cannot_supply_an_autosar_entity_through_ownership_either():
    """The same impersonation as the test above, reached through *ownership* rather than through a
    value read, and the one a stop inside the value search does not close by itself.

    `<v:EXT-PORTS>` inside `PORTS` holds a whole AUTOSAR port: right namespace, own `SHORT-NAME`,
    own `PROVIDED-INTERFACE-TREF`. A classification that asked only about the element's own tag
    would make it an entity, and the nearest-entity ownership rule would then list it among the
    enclosing component's `ports` -- a vendor extension deciding what an AUTOSAR component
    declares, complete with an `interface_key`. It is a structural node instead, so it appears in no
    collection, in no `ports` list and in no key.

    It does **not** disappear in silence, and that half is not decoration. The count
    `unmodelled_nodes` keeps is dropped by the semantic projection, so a rule that merely declined to
    model the port left a named AUTOSAR entity absent from the only artifact a comparison is made on
    with `defects` empty -- an entity removed from the comparison by writing a vendor wrapper around
    it. The document wrote a `SHORT-NAME` here and this graph does not carry it, so the name is
    reported like every other name the graph does not carry, with a `null` key because a structural
    node has no identity of its own.

    All **three** names this fixture writes inside its vendor block are reported, and the three
    reach `defects` by two different routes. `Smuggled` is a name the reader read and declined to
    use, so a rule stated over the elements a naming scan reaches already covers it; `StillNotAPort`
    and `NotAnEntity` are written inside
    foreign-namespace *parents*, and the naming scan runs only for an AUTOSAR-namespace element --
    so nothing ever read them, and "every name the document wrote and this graph does not carry is
    reported" was false on a fixture this suite already committed. The rule is now closed over the
    document: every `SHORT-NAME` element is either some element's name or an entry here."""
    graph = _read_fixture("vendor-extension.arxml")
    component = graph["entities"]["components"]["/Extended/Instrumented"]
    modelled = {
        key
        for section in ("entities", "unknown_entities")
        for members in (graph[section].values() if section == "entities" else (graph[section],))
        for key in members
    }

    assert component["ports"] == ["/Extended/Instrumented/RealPort"]
    assert not [key for key in modelled if "Smuggled" in key]
    assert _raw_of(graph, canonical.DEFECT_SHORT_NAME_DROPPED) == {
        "Smuggled",
        "StillNotAPort",
        "NotAnEntity",
    }
    assert canonical.semantic_projection(graph)["defects"] == graph["defects"]
    assert graph["unmodelled_nodes"]["tags"][f"{VENDOR_NS}|EXT-PORTS"] == 1


def test_a_namespace_uri_carrying_the_tag_separator_is_escaped_rather_than_emitted_ambiguously():
    """`xmlns:w="urn:vendor|weird"` would otherwise produce `urn:vendor|weird|MARKER`, a histogram
    key that parses two ways and that the graph schema rejects. The escape keeps the tag the pair it
    claims to be, and the departure is data rather than silence."""
    graph = _read_fixture("vendor-extension.arxml")
    tags = graph["unmodelled_nodes"]["tags"]

    assert "urn:vendor%7Cweird|MARKER" in tags
    assert "urn:vendor|weird|MARKER" not in tags
    assert _raw_of(graph, canonical.DEFECT_QUALIFIED_TAG_ESCAPED) == {"urn:vendor|weird|MARKER"}


#: A vendor namespace whose URI *starts* with the AUTOSAR one and carries the tag separator. An
#: `expat` before 2.4.5 accepts it -- a namespace URI is an attribute value -- and it is the shape
#: that turned a first-separator split into an impersonation of the AUTOSAR namespace. A newer
#: `expat` refuses the document, so the tests below plant the `}` behind it
#: (`_arxml_doubles.deliver_the_tag_separator`).
IMPERSONATING_NS = f"{AUTOSAR_NS}}}vendor"


def _impersonating_document(inner):
    declared = IMPERSONATING_NS.replace("}", _arxml_doubles.SEPARATOR_STAND_IN)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{AUTOSAR_NS}" xmlns:v="{declared}">\n'
        f"{inner}"
        "</AUTOSAR>\n"
    )


def test_a_vendor_namespace_carrying_the_separator_cannot_impersonate_the_autosar_one(
    tmp_path, monkeypatch
):
    """Route eight, and the one-character version of it: `entities.namespace_uri` split an
    `{uri}local` tag at the **first** `}` where `loading.local_name` split at the last, so
    `xmlns:v="http://autosar.org/schema/r4.0}vendor"` reported the AUTOSAR URI and every
    namespace-aware rule in this reader accepted the vendor element.

    All three of the properties this module states in prose failed at once, so all three are asserted
    here. A vendor wrapper *supplied model content*, because `_within`'s foreign-namespace stop never
    fired. A `<v:SHORT-NAME>` *named its parent*, shifting every key beneath it with `defects` empty.
    And the vendor content became *invisible to M3B-2's vendor policy*, since the histogram key
    carried the truncated URI -- so two different vendor namespaces collapsed into one entry.

    One extra `xmlns:` declaration was the whole attack. The fixture at `vendor-extension.arxml`
    covers `|`, `&#10;` and `%` in a vendor URI and covered `}` nowhere, which is how this survived
    seven review rounds."""
    _arxml_doubles.deliver_the_tag_separator(monkeypatch)
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "impersonating.arxml",
            _impersonating_document(
                "  <AR-PACKAGES><AR-PACKAGE>\n"
                "    <v:SHORT-NAME>AAA</v:SHORT-NAME><SHORT-NAME>Pkg</SHORT-NAME>\n"
                "    <ELEMENTS><APPLICATION-SW-COMPONENT-TYPE><SHORT-NAME>Comp</SHORT-NAME>\n"
                "      <PORTS><P-PORT-PROTOTYPE><SHORT-NAME>Out</SHORT-NAME>\n"
                "        <v:EXT><PROVIDED-INTERFACE-TREF>/Pkg/Smuggled</PROVIDED-INTERFACE-TREF>"
                "</v:EXT>\n"
                "      </P-PORT-PROTOTYPE></PORTS>\n"
                "    </APPLICATION-SW-COMPONENT-TYPE></ELEMENTS>\n"
                "  </AR-PACKAGE></AR-PACKAGES>\n"
            ),
        )
    )
    tags = graph["unmodelled_nodes"]["tags"]

    # It supplied no model content ...
    assert graph["entities"]["ports"]["/Pkg/Comp/Out"]["interface_key"] is None
    assert "/Pkg/Smuggled" not in _every_key_field(graph)
    # ... it named nothing, and the name it wrote is reported rather than silently unused ...
    assert list(graph["entities"]["components"]) == ["/Pkg/Comp"]
    assert _raw_of(graph, canonical.DEFECT_SHORT_NAME_DROPPED) == {"AAA"}
    # ... and it stayed visible to a vendor policy as the namespace it really declared.
    assert tags[f"{IMPERSONATING_NS}|EXT"] == 1
    assert tags[f"{IMPERSONATING_NS}|SHORT-NAME"] == 1
    assert f"{AUTOSAR_NS}|EXT" not in tags


def test_two_vendor_namespaces_differing_after_the_separator_stay_two_histogram_keys(
    tmp_path, monkeypatch
):
    """The consequence a comparator would have acted on. `unmodelled_nodes.tags` is namespace-
    qualified precisely so M3B-2's `forbid`/`allow-listed`/`report-only` policy can see *which*
    vendor wrote what; truncating at the first `}` collapsed `urn:a}b` and `urn:a}c` into one key
    `urn:a|EXT`, so two unrelated vendors were reported as one and neither was reported as itself."""
    _arxml_doubles.deliver_the_tag_separator(monkeypatch)
    brace = _arxml_doubles.SEPARATOR_STAND_IN
    graph = candidate.read_candidate(
        _arxml_doubles.document(
            tmp_path,
            "two-vendors.arxml",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<AUTOSAR xmlns="{AUTOSAR_NS}" xmlns:b="urn:a{brace}b" xmlns:c="urn:a{brace}c">\n'
            "  <AR-PACKAGES><AR-PACKAGE><SHORT-NAME>Pkg</SHORT-NAME>\n"
            "    <b:EXT/><c:EXT/>\n"
            "  </AR-PACKAGE></AR-PACKAGES>\n"
            "</AUTOSAR>\n",
        )
    )
    tags = graph["unmodelled_nodes"]["tags"]

    assert tags["urn:a}b|EXT"] == 1
    assert tags["urn:a}c|EXT"] == 1
    assert "urn:a|EXT" not in tags


def test_a_document_reads_identically_whichever_prefix_declares_the_namespace(tmp_path):
    """`xmlns=` and `xmlns:ar=` are two spellings of one document. The committed fixture uses the
    prefixed one precisely so a reader matching on a bare tag string reads nothing from it."""
    prefixed = (CANDIDATE_DIR / "prefixed-composition.arxml").read_text(encoding="utf-8")
    defaulted = prefixed.replace('xmlns:ar="', 'xmlns="').replace("ar:", "")
    path = _arxml_doubles.document(tmp_path, "defaulted.arxml", defaulted)

    from_default = canonical.semantic_projection(candidate.read_candidate(path))
    from_prefix = canonical.semantic_projection(_read_fixture("prefixed-composition.arxml"))

    assert canonical.projection_bytes(from_default) == canonical.projection_bytes(from_prefix)


# --------------------------------------------------------------------------
# What the reader reads, and what it refuses to invent.
# --------------------------------------------------------------------------


def test_a_dangling_reference_becomes_the_key_it_names_rather_than_an_error():
    """A `*-REF` naming a key the document never defines is exactly the kind of defect M3B-2 exists
    to report. Refusing the document would deny the comparator the evidence; resolving the reference
    to `null` would lose the distinction between a reference that is absent and one that is
    broken."""
    graph = _read_fixture("dangling-interface-reference.arxml")
    port = graph["entities"]["ports"]["/Sut/Reader/SignalIn"]
    event = graph["entities"]["events"]["/Sut/Reader/ReaderBehaviour/ReaderTick"]

    assert port["interface_key"] == "/Sut/Missing/NotDeclared"
    assert port["interface_key"] not in graph["entities"]["interfaces"]
    assert event["runnable_key"] == "/Sut/Reader/ReaderBehaviour/NeverDeclared"
    assert event["runnable_key"] not in graph["entities"]["runnables"]


def test_a_component_with_no_ports_reads_as_an_empty_list_rather_than_a_missing_field():
    graph = _read_fixture("component-without-ports.arxml")

    assert graph["entities"]["components"]["/Lonely/Isolated"]["ports"] == []
    assert graph["entities"]["ports"] == {}
    assert graph["entities"]["interfaces"]["/Lonely/UnusedService"]["data_elements"] == []


def test_ownership_follows_the_short_name_chain_rather_than_a_container_name():
    """Before its 2026-08-23 remediation the reference wrote `INTERNAL-BEHAVIOR` where R22-11
    declares `INTERNAL-BEHAVIORS`, so a reader keyed to a container name would read one document and
    not the other. Owner is the nearest
    *entity* ancestor, and the internal behaviour is one even though this reader models no fields
    for it."""
    graph = _read_fixture("prefixed-composition.arxml")
    runnable = graph["entities"]["runnables"][
        "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour/Actuator_Step"
    ]
    port = graph["entities"]["ports"]["/Vendor/Sut/Behaviour/Actuator/PedalIn"]

    assert runnable["owner_key"] == "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour"
    assert runnable["owner_key"] in graph["unknown_entities"]
    assert port["owner_key"] == "/Vendor/Sut/Behaviour/Actuator"
    assert graph["entities"]["components"][port["owner_key"]]["ports"] == [
        "/Vendor/Sut/Behaviour/Actuator/BrakeOut",
        "/Vendor/Sut/Behaviour/Actuator/PedalIn",
    ]


def test_connector_endpoints_are_read_in_their_real_autosar_spelling():
    """`PROVIDER-IREF`/`REQUESTER-IREF` and `INNER-PORT-IREF`/`OUTER-PORT-REF`, which is what
    R22-11 declares -- not the `<ENDPOINT COMPONENT=".." PORT=".."/>` shape the EPB reference
    had invented for itself before its 2026-08 remediation. `role` is the document's own word, so a
    delegation and an assembly stay
    distinguishable without either being interpreted here."""
    connectors = _read_fixture("prefixed-composition.arxml")["entities"]["connectors"]
    assembly = connectors["/Vendor/Sut/Composition/Chassis/PedalToActuator"]
    delegation = connectors["/Vendor/Sut/Composition/Chassis/BrakeOutDelegation"]

    assert [endpoint["role"] for endpoint in assembly["endpoints"]] == [
        "PROVIDER-IREF",
        "REQUESTER-IREF",
    ]
    assert assembly["endpoints"][1] == {
        "role": "REQUESTER-IREF",
        "component_key": "/Vendor/Sut/Composition/Chassis/ActuatorInstance",
        "port_key": "/Vendor/Sut/Behaviour/Actuator/PedalIn",
    }
    assert [endpoint["role"] for endpoint in delegation["endpoints"]] == [
        "INNER-PORT-IREF",
        "OUTER-PORT-REF",
    ]
    assert delegation["endpoints"][1]["component_key"] is None
    assert delegation["endpoints"][1]["port_key"] == "/Vendor/Sut/Composition/Chassis/BrakeOut"


def test_an_entity_the_reader_models_no_fields_for_is_recorded_rather_than_discarded():
    """`AR-PACKAGE`, `SW-COMPONENT-PROTOTYPE`, `UNIT`, `SWC-INTERNAL-BEHAVIOR`: all of them carry a
    `SHORT-NAME`, all of them have a key, and none of them has a *modelled* record shape here. They
    are the level at which "what it does not understand, it records" is meaningful.

    The record holds the name and the tag, and no third field. `short_name` is not a guess at a
    modelled field -- it is the one field every entity has by construction, since an element is an
    entity here *because* it carries a `SHORT-NAME` -- and without it two of this reader's committed
    claims were false for exactly these entities: a `short-name-escaped` entry read from one named a
    `field` its record did not have, and the reason `defects` may normalize `raw` ("a repaired
    identity always reaches a record, where `short_name` keeps the document's own spelling") had no
    record to reach. `test_an_unknown_entity_keeps_the_spelling_its_defect_normalizes_away` is the
    second half of that.
    """
    unknown = _read_fixture("prefixed-composition.arxml")["unknown_entities"]

    assert unknown["/Vendor"]["tag"] == f"{AUTOSAR_NS}|AR-PACKAGE"
    assert unknown["/Vendor"]["short_name"] == "Vendor"
    assert unknown["/Vendor/Sut/Types/Percent"]["tag"] == f"{AUTOSAR_NS}|UNIT"
    assert set(unknown["/Vendor"]) == {"short_name", "tag", "path", "location"}


# --------------------------------------------------------------------------
# Collisions: nothing lost, nothing promoted.
# --------------------------------------------------------------------------


def test_a_colliding_key_puts_none_of_its_occurrences_in_entities():
    graph = _read_fixture("colliding-keys.arxml")
    modelled = {key for members in graph["entities"].values() for key in members}

    assert {group["key"] for group in graph["duplicate_entities"]} == {
        "/Clash/Ambiguous",
        "/Clash/Twin/Signal",
    }
    assert not modelled & {"/Clash/Ambiguous", "/Clash/Twin/Signal"}
    assert entities.check_disjointness(graph) == ()


def test_two_occurrences_in_one_collection_survive_in_full_and_differ():
    """The fixture's two ports are a P-port and an R-port. Identical occurrences would have passed
    even if one of them were dropped; differing ones are what makes "no occurrence is lost" an
    assertion."""
    group = _duplicate_group(_read_fixture("colliding-keys.arxml"), "/Clash/Twin/Signal")
    records = [occurrence["record"] for occurrence in group["occurrences"]]

    assert [occurrence["collection"] for occurrence in group["occurrences"]] == ["ports", "ports"]
    assert [record["direction"] for record in records] == ["P", "R"]
    assert [record["interface_key"] for record in records] == ["/Clash/Provided", "/Clash/Required"]
    assert records[0] != records[1]


def test_a_key_colliding_across_two_collections_keeps_each_occurrences_own_tag_and_shape():
    """A group-level `collection` could not describe this set without discarding whichever
    occurrence disagreed with it."""
    group = _duplicate_group(_read_fixture("colliding-keys.arxml"), "/Clash/Ambiguous")
    by_collection = {
        occurrence["collection"]: occurrence["record"] for occurrence in group["occurrences"]
    }

    assert set(by_collection) == {"components", "interfaces"}
    assert by_collection["components"]["kind"] == "COMPOSITION-SW-COMPONENT-TYPE"
    assert set(by_collection["components"]) == {"short_name", "kind", "ports"}
    assert set(by_collection["interfaces"]) == {
        "short_name",
        "kind",
        "is_service",
        "data_elements",
    }


def test_a_collision_between_something_modelled_and_something_unknown_promotes_neither(tmp_path):
    """The `unknown` tag is a member of the occurrence union for this case. An `AR-PACKAGE` and a
    component sharing one key is the shape a real export reaches it by, and the unmodelled
    occurrence must not be reshaped into a modelled one to fit."""
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<AUTOSAR xmlns="{AUTOSAR_NS}">\n'
        "  <AR-PACKAGES>\n"
        "    <AR-PACKAGE>\n"
        "      <SHORT-NAME>Both</SHORT-NAME>\n"
        "      <ELEMENTS>\n"
        "        <APPLICATION-SW-COMPONENT-TYPE>\n"
        "          <SHORT-NAME>Twice</SHORT-NAME>\n"
        "        </APPLICATION-SW-COMPONENT-TYPE>\n"
        "      </ELEMENTS>\n"
        "      <AR-PACKAGES>\n"
        "        <AR-PACKAGE>\n"
        "          <SHORT-NAME>Twice</SHORT-NAME>\n"
        "        </AR-PACKAGE>\n"
        "      </AR-PACKAGES>\n"
        "    </AR-PACKAGE>\n"
        "  </AR-PACKAGES>\n"
        "</AUTOSAR>\n"
    )
    path = _arxml_doubles.document(tmp_path, "modelled-and-unknown.arxml", document)
    graph = candidate.read_candidate(path)
    group = _duplicate_group(graph, "/Both/Twice")

    assert sorted(occurrence["collection"] for occurrence in group["occurrences"]) == [
        "components",
        entities.UNKNOWN_COLLECTION,
    ]
    assert "/Both/Twice" not in graph["unknown_entities"]
    assert "/Both/Twice" not in graph["entities"]["components"]


# --------------------------------------------------------------------------
# The classification table itself.
# --------------------------------------------------------------------------


def test_every_collection_the_reader_may_produce_has_a_record_builder():
    """Derived from `entities.MODELLED_COLLECTIONS` on both sides, so a collection cannot exist in
    the graph schema and be unreachable here."""
    assert set(candidate.RECORD_BUILDERS) == set(canonical.OCCURRENCE_COLLECTIONS)
    assert {name for name, _ in candidate.COLLECTION_RULES} == set(entities.MODELLED_COLLECTIONS)


@pytest.mark.parametrize(
    "tag,collection",
    [
        ("APPLICATION-SW-COMPONENT-TYPE", "components"),
        ("ATOMIC-SW-COMPONENT-TYPE", "components"),
        ("COMPOSITION-SW-COMPONENT-TYPE", "components"),
        ("P-PORT-PROTOTYPE", "ports"),
        ("R-PORT-PROTOTYPE", "ports"),
        ("PR-PORT-PROTOTYPE", "ports"),
        ("PORT-PROTOTYPE-BLUEPRINT", "ports"),
        ("SENDER-RECEIVER-INTERFACE", "interfaces"),
        ("CLIENT-SERVER-INTERFACE", "interfaces"),
        ("MODE-SWITCH-INTERFACE", "interfaces"),
        ("DIAGNOSTIC-EVENT-INTERFACE", "interfaces"),
        ("SECURITY-EVENT-REPORT-INTERFACE", "interfaces"),
        ("APPLICATION-PRIMITIVE-DATA-TYPE", "data_types"),
        ("IMPLEMENTATION-DATA-TYPE", "data_types"),
        ("COMPU-METHOD", "compu_methods"),
        ("ASSEMBLY-SW-CONNECTOR", "connectors"),
        ("DELEGATION-SW-CONNECTOR", "connectors"),
        ("PASS-THROUGH-SW-CONNECTOR", "connectors"),
        ("RUNNABLE-ENTITY", "runnables"),
        ("TIMING-EVENT", "events"),
        ("OPERATION-INVOKED-EVENT", "events"),
        ("AR-PACKAGE", None),
        ("SW-COMPONENT-PROTOTYPE", None),
        ("UNIT", None),
        ("SWC-INTERNAL-BEHAVIOR", None),
        ("VARIABLE-DATA-PROTOTYPE", None),
        ("SW-BASE-TYPE", None),
        ("DIAGNOSTIC-EVENT-PORT-MAPPING", None),
    ],
)
def test_a_tag_is_classified_by_autosars_own_naming_convention(tag, collection):
    """Real R22-11 class names, including the two that come closest to being classified twice: a
    `DIAGNOSTIC-EVENT-INTERFACE` and a `SECURITY-EVENT-REPORT-INTERFACE` are interfaces, not events.
    The `None` rows are the other half of the rule -- an element this reader models no fields for is
    recorded as unknown rather than forced into the nearest collection."""
    assert candidate.collection_for_tag(tag) == collection


def test_no_tag_matches_two_collection_rules():
    """Non-vacuity for the ordering above: the rules are asserted disjoint rather than merely tried
    in an order that happens to work, so a sixth rule cannot be added that silently shadows a
    fifth."""
    names = [
        "APPLICATION-SW-COMPONENT-TYPE",
        "P-PORT-PROTOTYPE",
        "PORT-PROTOTYPE-BLUEPRINT",
        "SENDER-RECEIVER-INTERFACE",
        "DIAGNOSTIC-EVENT-INTERFACE",
        "APPLICATION-PRIMITIVE-DATA-TYPE",
        "COMPU-METHOD",
        "ASSEMBLY-SW-CONNECTOR",
        "RUNNABLE-ENTITY",
        "TIMING-EVENT",
    ]

    for name in names:
        matched = [collection for collection, rule in candidate.COLLECTION_RULES if rule(name)]
        assert len(matched) == 1, (name, matched)


def test_the_reader_is_declared_in_the_delta_sets():
    """The third place `tools/assessment/arxml/` modules are declared. A module in the package and
    in neither set travels in no wheel; one in a set and not on disk makes the packaging guard
    assert about a file nobody ships."""
    assert "tools/assessment/arxml/candidate.py" in _wheel_inventory.REQUIRED_MODULES
    assert "tools/assessment/arxml/candidate.py" in _wheel_inventory.EXPECTED_ARXML_MODULES


def test_the_committed_graph_fixtures_and_a_read_one_agree_on_shape():
    """The task-1 conformance fixtures were hand-written before any reader existed. This is where
    the two meet: a graph the reader produced carries exactly the top-level keys those fixtures
    declare, so a shape drift on either side fails here rather than in M3B-2."""
    fixture = _arxml_doubles.load_json(
        ASSESSMENT_DIR / "fixtures" / "normalized-graph" / "valid" / "every-entity-kind.json"
    )
    graph = _read_fixture("prefixed-composition.arxml")

    assert set(graph) == set(fixture)
    assert set(graph["source"]) == set(fixture["source"])
    assert set(graph["unmodelled_nodes"]) == set(fixture["unmodelled_nodes"])


# --------------------------------------------------------------------------
# Whole records, from a real document. Every modelled field, asserted once.
# --------------------------------------------------------------------------


def test_every_modelled_field_is_asserted_against_a_real_document():
    """One **whole record** per collection, from the fixture that carries every collection at once.

    Written as whole-record equality rather than as key-set checks on purpose: a suite that asserted
    only which keys a record has, or only the two or three fields a test happened to name, would pass
    unchanged if the reader returned `null` for `symbol`, `period`, `category`, `unit_key`,
    `compu_method_key`, `is_service`, `enum_literals` and `data_elements` -- which are precisely the
    fields M3B-2 will compare. `path` and `location` are dropped here because they are provenance,
    which the projection is what pins.
    """
    graph = _read_fixture("prefixed-composition.arxml")

    def record(collection, key):
        return canonical.without_provenance(graph["entities"][collection][key])

    assert record("components", "/Vendor/Sut/Behaviour/Actuator") == {
        "short_name": "Actuator",
        "kind": "APPLICATION-SW-COMPONENT-TYPE",
        "ports": [
            "/Vendor/Sut/Behaviour/Actuator/BrakeOut",
            "/Vendor/Sut/Behaviour/Actuator/PedalIn",
        ],
    }
    assert record("ports", "/Vendor/Sut/Behaviour/Actuator/PedalIn") == {
        "short_name": "PedalIn",
        "direction": "R",
        "interface_key": "/Vendor/Sut/Ifaces/PedalSignal",
        "owner_key": "/Vendor/Sut/Behaviour/Actuator",
    }
    assert record("interfaces", "/Vendor/Sut/Ifaces/BrakeSignal") == {
        "short_name": "BrakeSignal",
        "kind": "SENDER-RECEIVER-INTERFACE",
        "is_service": True,
        "data_elements": [{"short_name": "BrakeTq", "type_key": "/Vendor/Sut/Types/PedalPosType"}],
    }
    assert record("interfaces", "/Vendor/Sut/Ifaces/PedalSignal")["is_service"] is False
    assert record("data_types", "/Vendor/Sut/Types/PedalPosType") == {
        "short_name": "PedalPosType",
        "category": "VALUE",
        "compu_method_key": "/Vendor/Sut/Types/PedalPosScale",
        "unit_key": "/Vendor/Sut/Types/Percent",
    }
    assert record("compu_methods", "/Vendor/Sut/Types/PedalPosScale") == {
        "short_name": "PedalPosScale",
        "category": "TEXTTABLE",
        "enum_literals": ["Released", "Pressed"],
    }
    assert record(
        "runnables", "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour/Actuator_Step"
    ) == {
        "short_name": "Actuator_Step",
        "symbol": "Actuator_Step",
        "owner_key": "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour",
    }
    assert record("events", "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour/ActuatorTick") == {
        "short_name": "ActuatorTick",
        "kind": "TIMING-EVENT",
        "runnable_key": "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour/Actuator_Step",
        "period": "0.02",
        "owner_key": "/Vendor/Sut/Behaviour/Actuator/ActuatorBehaviour",
    }
    assert record("connectors", "/Vendor/Sut/Composition/Chassis/BrakeOutDelegation") == {
        "short_name": "BrakeOutDelegation",
        "kind": "DELEGATION-SW-CONNECTOR",
        "endpoints": [
            {
                "role": "INNER-PORT-IREF",
                "component_key": "/Vendor/Sut/Composition/Chassis/ActuatorInstance",
                "port_key": "/Vendor/Sut/Behaviour/Actuator/BrakeOut",
            },
            {
                "role": "OUTER-PORT-REF",
                "component_key": None,
                "port_key": "/Vendor/Sut/Composition/Chassis/BrakeOut",
            },
        ],
    }
    assert graph["defects"] == []


def test_a_unit_reference_reads_as_the_key_it_names_like_every_other_reference():
    """The canonicalization rule admits no exception. Two spellings of one reference -- `Rad` and
    `/Pkg/Rad` -- would otherwise be two different values in a field a comparison turns on, and the
    field beside it (`compu_method_key`) would be reading the same shape a different way."""
    graph = _read_fixture("nested-data-types.arxml")
    record = graph["entities"]["data_types"]["/Types/Reading"]

    assert record["unit_key"] == "/Types/Celsius"
    assert record["compu_method_key"] == "/Types/Degrees"


def test_the_graph_is_emitted_in_the_writers_own_key_order():
    """Serialization order is a property of this writer, never of the document: a graph whose key
    order followed the document would carry document order into every digest downstream. Asserted on
    the order the reader *builds*, not on a serializer's `sort_keys`, which would pass for a reader
    that emitted them backwards."""
    graph = _read_fixture("prefixed-composition.arxml")

    for collection, members in graph["entities"].items():
        assert list(members) == sorted(members), collection
    assert list(graph["unknown_entities"]) == sorted(graph["unknown_entities"])
    assert [
        group["key"] for group in _read_fixture("colliding-keys.arxml")["duplicate_entities"]
    ] == sorted(
        group["key"] for group in _read_fixture("colliding-keys.arxml")["duplicate_entities"]
    )
