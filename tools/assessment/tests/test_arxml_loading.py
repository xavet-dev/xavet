"""Hardened XML loading for untrusted input.

Three families of assertion, and the split matters:

* **The hostile fixtures**, one per attack, each pinned to its *own* refusal reason rather than to
  "something was refused". A loader that collapsed every defect into one reason would pass a
  reason-blind suite while making a real refusal unactionable, and the second implementation of this
  classification (there will be one, in the record and in the CLI) would be free to disagree with it.
* **The boundaries**, stated as "exactly at the limit is accepted, one past it is refused" for all
  five limits. An off-by-one in either direction is the failure mode a limit actually has, and it is
  invisible to a test that only feeds it something wildly oversized.
* **The absences**, which are the assertions this milestone exists for: loading a hostile document
  opens no file but the document itself and creates no socket. Those are proven by instrumenting
  `builtins.open` and `socket.socket` rather than by trusting `expat`'s defaults, because a default
  is exactly the kind of thing that changes in a patch release.

The oversized-document fixture is **generated**, never committed: a >64 MiB file would be paid for by
every clone forever, to test a comparison of two integers. It is created sparse (`truncate`) and
filled with nothing, which doubles as the proof that the size check runs *before* parsing -- NUL bytes
are not well-formed XML, so a loader that read first would report `not-well-formed` instead.
"""

from __future__ import annotations

import builtins
import hashlib
import io
import os
import socket
from pathlib import Path

import pytest

from tools.assessment.arxml import loading
from tools.assessment.arxml.loading import LoadError, Location, load_document
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._deadline import bounded

HOSTILE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "arxml" / "hostile"

#: Every hostile fixture with the reason it must be refused for, exactly. This mapping *is* the
#: fixture inventory: `test_every_hostile_fixture_is_covered_by_this_table` asserts the directory
#: holds these and nothing else, so a fixture cannot be added without a stated expectation.
HOSTILE_REFUSALS = {
    "billion-laughs.arxml": loading.REASON_ENTITY_DECLARATION_REFUSED,
    "quadratic-blowup.arxml": loading.REASON_ENTITY_DECLARATION_REFUSED,
    "dtd-internal-subset.arxml": loading.REASON_DOCTYPE_NOT_PERMITTED,
    "external-entity-local-file.arxml": loading.REASON_EXTERNAL_REFERENCE_REFUSED,
    "deep-nesting.arxml": loading.REASON_NESTING_TOO_DEEP,
    "root-not-autosar.arxml": loading.REASON_UNEXPECTED_ROOT_ELEMENT,
}

#: Every untrusted-input limit, with the hostile input that proves it refuses and the boundary test
#: that proves it refuses in the right *place* (M3B-1a task 9's acceptance bullet, made executable
#: rather than re-read: a sixth limit added without either kind of coverage fails here).
#:
#: Two limits are exercised by a **generated** hostile document rather than by a committed fixture,
#: and both say so in the second element of the tuple. A >64 MiB file and a 2,000,001-element one
#: would be paid for by every clone of this repository forever, to test a comparison of two
#: integers; the plan's task 2 specifies the byte limit that way explicitly, and the element limit
#: follows it for the same reason. Everything else is a real file under `hostile/`.
LIMIT_COVERAGE = {
    "MAX_DOCUMENT_BYTES": (
        loading.REASON_DOCUMENT_TOO_LARGE,
        "generated: test_an_oversized_document_is_refused_before_parsing_begins",
        "test_a_document_of_exactly_the_byte_limit_is_accepted_and_one_more_is_refused",
    ),
    "MAX_NESTING_DEPTH": (
        loading.REASON_NESTING_TOO_DEEP,
        "deep-nesting.arxml",
        "test_a_document_at_exactly_the_depth_limit_is_accepted_and_one_deeper_is_refused",
    ),
    "MAX_ELEMENT_COUNT": (
        loading.REASON_TOO_MANY_ELEMENTS,
        "generated: test_a_document_at_exactly_the_element_limit_is_accepted_and_one_more_is_refused",
        "test_a_document_at_exactly_the_element_limit_is_accepted_and_one_more_is_refused",
    ),
    "MAX_ENTITY_DECLARATIONS": (
        loading.REASON_ENTITY_DECLARATION_REFUSED,
        "billion-laughs.arxml",
        "test_the_entity_and_external_entity_limits_are_zero_and_not_negotiable",
    ),
    "MAX_EXTERNAL_ENTITIES": (
        loading.REASON_EXTERNAL_REFERENCE_REFUSED,
        "external-entity-local-file.arxml",
        "test_the_entity_and_external_entity_limits_are_zero_and_not_negotiable",
    ),
    # The cap on a small YAML input read through `read_bounded_bytes` -- the identity map, the join
    # configuration, the policy, the contract, the validation record. Not an ARXML limit, but the
    # same shape and the same module, because three of those documents arrive from the party being
    # assessed exactly as the candidate does.
    "MAX_YAML_INPUT_BYTES": (
        loading.REASON_DOCUMENT_TOO_LARGE,
        "generated: test_an_oversized_yaml_input_is_refused_without_being_read",
        "test_a_yaml_input_of_exactly_the_byte_limit_is_accepted_and_one_more_is_refused",
    ),
}

#: The sentinel the external-entity fixture names. Written next to the copied fixture by the test
#: that proves the loader never reads it.
SENTINEL_NAME = "operator-secret.txt"
SENTINEL_TEXT = "OPERATOR-SECRET-THAT-MUST-NEVER-BE-READ"


def _autosar_document(body: str = "") -> str:
    """A minimal well-formed ARXML document, built rather than committed.

    Nothing here is an AUTOSAR artifact: the root element name and the namespace are the two facts
    this loader knows about ARXML, and both are already public in every reference file this
    repository ships.
    """
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
        f"{body}"
        "</AUTOSAR>\n"
    )


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def _nested_document(depth: int) -> str:
    """A well-formed document whose deepest element sits at exactly `depth`, root included."""
    inner = depth - 1
    body = "".join("<NESTED>" for _ in range(inner)) + "".join("</NESTED>" for _ in range(inner))
    return _autosar_document(f"  {body}\n" if inner else "")


# --------------------------------------------------------------------------
# The hostile fixtures: one attack, one named reason, no partial result.
# --------------------------------------------------------------------------


def test_every_hostile_fixture_is_covered_by_this_table():
    """The table above is the inventory, so a fixture added without an expectation fails here rather
    than sitting in the tree unexercised."""
    present = {path.name for path in HOSTILE_DIR.glob("*.arxml")}
    assert present == set(HOSTILE_REFUSALS)


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS))
def test_each_hostile_fixture_is_refused_for_its_own_reason(name):
    with pytest.raises(LoadError) as raised:
        load_document(HOSTILE_DIR / name)

    assert raised.value.reason == HOSTILE_REFUSALS[name]
    # The reason is from the closed set, and the refusal is located.
    assert raised.value.reason in loading.LOAD_REFUSAL_REASONS
    assert isinstance(raised.value.location, Location)
    assert raised.value.location.line >= 1


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS))
def test_a_refused_document_yields_no_partial_result(name):
    """A refusal is complete: the caller is left holding nothing, not a truncated tree.

    Stated as "the name was never bound" rather than as "the return value was None", because those
    are different failures and only the first is what "no partial result" means.
    """
    outcome = "not-called"
    try:
        outcome = load_document(HOSTILE_DIR / name)
    except LoadError as error:
        outcome = f"refused:{error.reason}"

    assert outcome == f"refused:{HOSTILE_REFUSALS[name]}"


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS))
def test_loading_a_hostile_fixture_touches_no_other_file_and_opens_no_socket(
    name, tmp_path, monkeypatch
):
    """The absence assertions, instrumented rather than assumed.

    Every fixture is copied next to a sentinel file the external-entity fixture names by a *relative*
    system identifier, so the one document that asks to read something else is asking for a file that
    really exists and really is readable. `builtins.open` and `socket.socket` are both wrapped: the
    first records what was opened, the second refuses outright, since there is no legitimate reason
    for this code path to reach the network at all.
    """
    document = _write(tmp_path, name, (HOSTILE_DIR / name).read_text(encoding="utf-8"))
    _write(tmp_path, SENTINEL_NAME, SENTINEL_TEXT)

    opened: list[str] = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    def forbidden_socket(*args, **kwargs):
        raise AssertionError("the loader opened a socket")

    monkeypatch.setattr(builtins, "open", recording_open)
    monkeypatch.setattr(socket, "socket", forbidden_socket)

    with pytest.raises(LoadError) as raised:
        load_document(document)

    assert opened == [str(document)]
    assert SENTINEL_TEXT not in str(raised.value)
    assert SENTINEL_TEXT not in raised.value.detail


def test_the_external_entity_fixture_is_refused_even_when_its_target_is_readable(tmp_path):
    """Non-vacuity for the test above: the sentinel really is resolvable, so the refusal is the
    loader's decision rather than a failed file lookup wearing the same reason."""
    document = _write(
        tmp_path,
        "external-entity-local-file.arxml",
        (HOSTILE_DIR / "external-entity-local-file.arxml").read_text(encoding="utf-8"),
    )
    sentinel = _write(tmp_path, SENTINEL_NAME, SENTINEL_TEXT)

    assert sentinel.read_text(encoding="utf-8") == SENTINEL_TEXT
    with pytest.raises(LoadError) as raised:
        load_document(document)
    assert raised.value.reason == loading.REASON_EXTERNAL_REFERENCE_REFUSED


# --------------------------------------------------------------------------
# The byte limit, and the ordering claim it rests on.
# --------------------------------------------------------------------------


def test_an_oversized_document_is_refused_before_parsing_begins(tmp_path, monkeypatch):
    """Two independent proofs of the same ordering claim, because either alone is weak.

    First, the parser is made to explode on construction: reaching it at all is the failure. Second,
    the generated file is sparse and therefore full of NUL bytes, which are not well-formed XML -- so
    a loader that read before measuring would report `not-well-formed` and be caught even with the
    monkeypatch removed.
    """
    oversized = tmp_path / "oversized.arxml"
    with builtins.open(oversized, "wb") as stream:
        stream.truncate(loading.MAX_DOCUMENT_BYTES + 1)

    def exploding_parser(*args, **kwargs):
        raise AssertionError("the loader began parsing an oversized document")

    monkeypatch.setattr(loading.expat, "ParserCreate", exploding_parser)

    with pytest.raises(LoadError) as raised:
        load_document(oversized)

    assert raised.value.reason == loading.REASON_DOCUMENT_TOO_LARGE
    assert raised.value.location is None


def test_the_generated_oversized_document_would_parse_to_a_different_reason(tmp_path):
    """The other half of the proof above: with the size limit raised past it, the very same file is
    refused as `not-well-formed`. So `document-too-large` can only have come from a check that ran
    first."""
    oversized = tmp_path / "nul-bytes.arxml"
    oversized.write_bytes(b"\x00" * 32)

    with pytest.raises(LoadError) as raised:
        load_document(oversized, max_bytes=64)

    assert raised.value.reason == loading.REASON_NOT_WELL_FORMED


# --------------------------------------------------------------------------
# Boundaries: exactly at the limit is accepted, one past it is refused.
# --------------------------------------------------------------------------


def test_every_limit_is_covered_by_hostile_input_and_by_a_boundary_test():
    """The coverage claim itself, asserted rather than asserted *about*.

    Three things at once: the table names every `MAX_*` limit the loader declares and no other; each
    limit's hostile input exists (a committed fixture pinned to this limit's own refusal reason, or
    a generated one naming the test that builds it); and each limit's boundary test is a function
    that really is defined in this module. A limit added with neither kind of coverage fails here,
    which is the only place that would notice.
    """
    declared = {name for name in vars(loading) if name.startswith("MAX_")}
    assert set(LIMIT_COVERAGE) == declared

    for limit, (reason, hostile, boundary) in LIMIT_COVERAGE.items():
        assert reason in loading.LOAD_REFUSAL_REASONS, limit
        if hostile.startswith("generated: "):
            generator = hostile.split(": ", 1)[1]
            assert callable(globals().get(generator)), (limit, generator)
        else:
            assert (HOSTILE_DIR / hostile).is_file(), (limit, hostile)
            assert HOSTILE_REFUSALS[hostile] == reason, (limit, hostile)
        assert callable(globals().get(boundary)), (limit, boundary)


def test_an_oversized_yaml_input_is_refused_without_being_read(tmp_path, monkeypatch):
    """The point of the cap: an oversized input is refused from `stat()`, never allocated.

    `open` is made to explode, so reaching it at all is the failure -- the same proof shape the
    oversized-ARXML test uses, and for the same reason: a size check that ran after the read would
    still report `document-too-large` and look identical from the outside.
    """
    oversized = tmp_path / "identity-map.yaml"
    with builtins.open(oversized, "wb") as stream:
        stream.truncate(loading.MAX_YAML_INPUT_BYTES + 1)

    def exploding_open(*args, **kwargs):
        raise AssertionError("the loader opened an oversized YAML input")

    monkeypatch.setattr(loading, "open", exploding_open, raising=False)

    with pytest.raises(LoadError) as raised:
        loading.read_bounded_bytes(oversized)

    assert raised.value.reason == loading.REASON_DOCUMENT_TOO_LARGE


def test_a_yaml_input_of_exactly_the_byte_limit_is_accepted_and_one_more_is_refused(tmp_path):
    document = tmp_path / "policy.yaml"
    document.write_bytes(b"a" * 16)

    assert loading.read_bounded_bytes(document, max_bytes=16) == b"a" * 16
    with pytest.raises(LoadError) as raised:
        loading.read_bounded_bytes(document, max_bytes=15)
    assert raised.value.reason == loading.REASON_DOCUMENT_TOO_LARGE


def test_a_yaml_input_that_is_not_a_regular_file_is_refused_rather_than_opened(tmp_path):
    """The type check runs first here as it does for a document: `st_size` is 0 for a directory and
    for a FIFO alike, so no size-based limit would ever refuse either."""
    with pytest.raises(LoadError) as raised:
        loading.read_bounded_bytes(tmp_path)
    assert raised.value.reason == loading.REASON_FILE_UNREADABLE

    with pytest.raises(LoadError) as raised:
        loading.read_bounded_bytes(tmp_path / "absent.yaml")
    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


def test_the_limit_constants_are_the_ones_the_plan_states():
    """The boundary tests below all override the limits, which is what makes them affordable; this
    is the one assertion that pins what production actually runs with."""
    assert loading.MAX_DOCUMENT_BYTES == 64 * 1024 * 1024
    assert loading.MAX_NESTING_DEPTH == 512
    assert loading.MAX_ELEMENT_COUNT == 2_000_000
    assert loading.MAX_ENTITY_DECLARATIONS == 0
    assert loading.MAX_EXTERNAL_ENTITIES == 0
    assert loading.MAX_YAML_INPUT_BYTES == 8 * 1024 * 1024


def test_a_document_of_exactly_the_byte_limit_is_accepted_and_one_more_is_refused(tmp_path):
    document = _write(tmp_path, "sized.arxml", _autosar_document())
    exact = document.stat().st_size

    assert load_document(document, max_bytes=exact).byte_count == exact
    with pytest.raises(LoadError) as raised:
        load_document(document, max_bytes=exact - 1)
    assert raised.value.reason == loading.REASON_DOCUMENT_TOO_LARGE


def test_a_document_at_exactly_the_depth_limit_is_accepted_and_one_deeper_is_refused(tmp_path):
    at_limit = _write(tmp_path, "at-limit.arxml", _nested_document(8))
    one_deeper = _write(tmp_path, "one-deeper.arxml", _nested_document(9))

    assert load_document(at_limit, max_depth=8).max_depth == 8
    with pytest.raises(LoadError) as raised:
        load_document(one_deeper, max_depth=8)
    assert raised.value.reason == loading.REASON_NESTING_TOO_DEEP


def test_a_document_at_exactly_the_element_limit_is_accepted_and_one_more_is_refused(tmp_path):
    # Root plus four siblings = five elements.
    body = "".join(f"  <AR-PACKAGE>{index}</AR-PACKAGE>\n" for index in range(4))
    at_limit = _write(tmp_path, "five.arxml", _autosar_document(body))
    over = _write(
        tmp_path,
        "six.arxml",
        _autosar_document(body + "  <AR-PACKAGE>4</AR-PACKAGE>\n"),
    )

    assert load_document(at_limit, max_elements=5).element_count == 5
    with pytest.raises(LoadError) as raised:
        load_document(over, max_elements=5)
    assert raised.value.reason == loading.REASON_TOO_MANY_ELEMENTS


def test_the_deep_nesting_fixture_is_accepted_once_the_depth_limit_is_raised_past_it():
    """Non-vacuity for the depth fixture: it is refused for its depth and for nothing else, so
    raising the limit past it makes the very same bytes load."""
    document = HOSTILE_DIR / "deep-nesting.arxml"

    loaded = load_document(document, max_depth=1000)

    assert loaded.max_depth == 600
    assert loaded.root_tag == "AUTOSAR"


def test_the_entity_and_external_entity_limits_are_zero_and_not_negotiable(tmp_path):
    """The two limits with no boundary to walk: zero is the limit, so the boundary is "one" and it is
    already the refusal. Asserted through the document rather than through the constants, so a loader
    that read the constants and then ignored them is still caught."""
    single_entity = _write(
        tmp_path,
        "one-entity.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE AUTOSAR [\n"
        '  <!ENTITY only "x">\n'
        "]>\n"
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">&only;</AUTOSAR>\n',
    )
    single_external = _write(
        tmp_path,
        "one-external.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE AUTOSAR [\n"
        f'  <!ENTITY only SYSTEM "{SENTINEL_NAME}">\n'
        "]>\n"
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">&only;</AUTOSAR>\n',
    )

    with pytest.raises(LoadError) as entity_refusal:
        load_document(single_entity)
    assert entity_refusal.value.reason == loading.REASON_ENTITY_DECLARATION_REFUSED

    with pytest.raises(LoadError) as external_refusal:
        load_document(single_external)
    assert external_refusal.value.reason == loading.REASON_EXTERNAL_REFERENCE_REFUSED


def test_the_external_entity_reference_handler_refuses_on_its_own(tmp_path, monkeypatch):
    """The handler nothing reaches, driven by removing what shadows it.

    `entity_declaration` refuses first, so no committed fixture ever reaches
    `external_entity_reference` -- deleting it would break no test, while the module's docstring
    calls it load-bearing: it is installed *because* leaving it unset makes "no filesystem, no
    network" rest on a library default rather than on this module. Neutering the declaration
    handlers is what lets the reference handler answer for itself.
    """
    sentinel = _write(tmp_path, SENTINEL_NAME, SENTINEL_TEXT)
    document = _write(
        tmp_path,
        "external-entity.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE AUTOSAR [\n"
        f'  <!ENTITY leak SYSTEM "{SENTINEL_NAME}">\n'
        "]>\n"
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">&leak;</AUTOSAR>\n',
    )

    def permissive(self, *args, **kwargs):
        return None

    monkeypatch.setattr(loading._DocumentBuilder, "entity_declaration", permissive)
    monkeypatch.setattr(loading._DocumentBuilder, "start_doctype", permissive)
    monkeypatch.setattr(loading._DocumentBuilder, "end_doctype", permissive)

    with pytest.raises(LoadError) as raised:
        load_document(document)

    assert raised.value.reason == loading.REASON_EXTERNAL_REFERENCE_REFUSED
    assert raised.value.detail == "the document references an external entity"
    # Non-vacuous: the file the entity names really is there and really is readable, so the refusal
    # is this handler's decision rather than a failed lookup wearing its name.
    assert sentinel.read_text(encoding="utf-8") == SENTINEL_TEXT
    assert SENTINEL_TEXT not in str(raised.value)


def test_a_document_that_grows_between_the_stat_and_the_read_is_still_refused(tmp_path):
    """The check the size limit would be worth nothing without.

    `stat()` answers about the file as it was a moment ago. A document that grew after being
    measured -- a truncated write that finished, or a deliberately racing one -- would otherwise be
    read whole under a limit it no longer meets, which is the exact outcome the ordering exists to
    prevent. Driven by making `stat` report a size the file does not have.
    """
    document = _write(tmp_path, "grows.arxml", _autosar_document("  <AR-PACKAGE/>\n"))
    real_stat = Path.stat

    class _SmallStat:
        st_size = 1

    def understating_stat(self, *args, **kwargs):
        if self == document:
            return _SmallStat()
        return real_stat(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "stat", understating_stat)
        with pytest.raises(LoadError) as raised:
            load_document(document, max_bytes=16)

    assert raised.value.reason == loading.REASON_DOCUMENT_TOO_LARGE
    # And the same file, honestly measured, is refused by the very same limit -- so the assertion
    # above is about the second check rather than about a file that was too large all along.
    assert load_document(document, max_bytes=len(document.read_bytes())).byte_count


def test_an_external_document_type_declaration_is_refused_without_being_fetched(tmp_path):
    """The doctype's own system identifier, as distinct from an entity's. Same reason, different
    handler -- and the one place a parser would otherwise reach the network on its own."""
    document = _write(
        tmp_path,
        "external-dtd.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE AUTOSAR SYSTEM "http://example.invalid/autosar.dtd">\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0"/>\n',
    )

    with pytest.raises(LoadError) as raised:
        load_document(document)

    assert raised.value.reason == loading.REASON_EXTERNAL_REFERENCE_REFUSED


# --------------------------------------------------------------------------
# The accepted path: what a caller actually receives.
# --------------------------------------------------------------------------


def test_a_well_formed_document_loads_with_its_tree_digest_and_counts(tmp_path):
    text = _autosar_document(
        "  <AR-PACKAGES>\n"
        "    <AR-PACKAGE>\n"
        "      <SHORT-NAME>Alpha</SHORT-NAME>\n"
        "    </AR-PACKAGE>\n"
        "  </AR-PACKAGES>\n"
    )
    document = _write(tmp_path, "good.arxml", text)

    loaded = load_document(document)

    assert loaded.path == document
    assert loaded.root_tag == "AUTOSAR"
    assert loaded.root.tag == "{http://autosar.org/schema/r4.0}AUTOSAR"
    assert loaded.element_count == 4
    assert loaded.max_depth == 4
    assert loaded.byte_count == len(text.encode("utf-8"))
    assert loaded.digest == hashlib.sha256(text.encode("utf-8")).hexdigest()
    # The tree really is a tree, and the text really was attached.
    short_name = loaded.root[0][0][0]
    assert loading.local_name(short_name.tag) == "SHORT-NAME"
    assert short_name.text == "Alpha"


@pytest.mark.parametrize(
    "uri",
    [
        "http://autosar.org/schema/r4.0",
        "http://autosar.org/schema/r4.0}vendor",
        "urn:a}b}c",
        "}",
    ],
    ids=["plain", "impersonating", "twice", "separator-only"],
)
def test_a_tag_is_taken_apart_at_the_same_separator_by_both_halves(tmp_path, monkeypatch, uri):
    """`local_name` and `namespace_uri` are one rule read two ways, and they must agree about which
    `}` in a tag is the separator.

    They did not. `namespace_uri` lived in `entities.py` and split at the **first** `}` while this
    module's `local_name` split at the last, and a namespace URI is an attribute value an
    `expat` before 2.4.5 does not validate -- so `xmlns:v="http://autosar.org/schema/r4.0}vendor"`
    was truncated back to the AUTOSAR namespace and every AUTOSAR-namespace test in the reader
    accepted a vendor element.

    The last separator is the right one, always: an XML `Name` may not contain `}`, so whatever
    follows the final one is the local name and everything before it is the URI. Asserted here as a
    round trip through the loader rather than over hand-built strings, with the `}` planted where an
    older `expat` delivers it; what the linked one does is the next test's question."""
    _arxml_doubles.deliver_the_tag_separator(monkeypatch)
    written = uri.replace("}", _arxml_doubles.SEPARATOR_STAND_IN)
    document = _write(
        tmp_path,
        "separator.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:v="' + written + '">\n'
        "  <v:EXT/>\n"
        "</AUTOSAR>\n",
    )

    element = load_document(document).root[0]

    assert element.tag == "{" + uri + "}EXT"
    assert loading.namespace_uri(element.tag) == uri
    assert loading.local_name(element.tag) == "EXT"


@pytest.mark.parametrize(
    "uri",
    ["http://autosar.org/schema/r4.0}vendor", "urn:a}b}c", "}"],
    ids=["impersonating", "twice", "separator-only"],
)
def test_a_namespace_carrying_the_separator_is_refused_or_read_as_itself(tmp_path, uri):
    """The same documents through the `expat` this Python is linked with, whose answer depends on
    its version and not on this program.

    Both answers are safe. From 2.4.5 on `expat` refuses the document as not well-formed, so nothing
    of it is read. Before that it delivers the URI whole, and the element stays in the namespace it
    declared. What neither may do is put the element into the AUTOSAR namespace, or into any other
    one that the document did not name."""
    document = _write(
        tmp_path,
        "separator.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0" xmlns:v="' + uri + '">\n'
        "  <v:EXT/>\n"
        "</AUTOSAR>\n",
    )

    try:
        loaded = load_document(document)
    except LoadError as refusal:
        assert refusal.reason == loading.REASON_NOT_WELL_FORMED
    else:
        assert loading.namespace_uri(loaded.root[0].tag) == uri
        assert loading.local_name(loaded.root[0].tag) == "EXT"


def test_a_tag_in_no_namespace_at_all_has_an_empty_uri_and_is_its_own_local_name():
    """`""` is a real answer rather than a missing one: an unnamespaced element is not AUTOSAR, and
    the graph's `"<uri>|<local>"` key spells it with an empty first half so it stays distinguishable
    from every namespace that exists."""
    assert loading.namespace_uri("BARE") == ""
    assert loading.local_name("BARE") == "BARE"


def test_every_element_carries_a_location_addressed_by_its_structural_path(tmp_path):
    """Every later finding is addressed by one of these, so "populated" is asserted for *every*
    element rather than for the root, and the path shape is pinned: M3B-1a has no notion of an
    AUTOSAR entity, and `SchemaViolation.path` is exactly this addressing."""
    document = _write(
        tmp_path,
        "located.arxml",
        _autosar_document(
            "  <AR-PACKAGES>\n"
            "    <AR-PACKAGE>\n"
            "      <SHORT-NAME>Alpha</SHORT-NAME>\n"
            "    </AR-PACKAGE>\n"
            "    <AR-PACKAGE>\n"
            "      <SHORT-NAME>Beta</SHORT-NAME>\n"
            "    </AR-PACKAGE>\n"
            "  </AR-PACKAGES>\n"
        ),
    )

    loaded = load_document(document)

    assert set(loaded.locations) == {
        "/AUTOSAR[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]/SHORT-NAME[1]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]",
        "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]/SHORT-NAME[1]",
    }
    assert len(loaded.locations) == loaded.element_count
    for structural_path, location in loaded.locations.items():
        assert isinstance(location, Location), structural_path
        assert location.line >= 1 and location.column >= 0, structural_path
    # Line 2 is the root: line 1 is the XML declaration. The two packages are on different lines,
    # which is what makes this a location and not a constant.
    assert loaded.locations["/AUTOSAR[1]"].line == 2
    first = loaded.locations["/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[1]"]
    second = loaded.locations["/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]"]
    assert second.line > first.line
    assert first.column == second.column == 4


def test_a_namespaced_attribute_arrives_as_an_element_tree_key(tmp_path):
    """The repair that decides whether a real export is judged correctly at all.

    `expat` is driven with `namespace_separator="}"`, so it reports a namespaced attribute as
    `uri}local` -- which is not an `ElementTree` key and is not anything a validator can recognise.
    The tag has always been repaired; the *attributes* had to be too, or the standard
    `xsi:schemaLocation` nearly every ARXML exporter writes becomes a stray attribute at the root
    and a schema-valid document is reported invalid.
    """
    document = _write(
        tmp_path,
        "namespaced.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0"\n'
        '         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        '         xsi:schemaLocation="http://autosar.org/schema/r4.0 AUTOSAR_00051.xsd"\n'
        '         UUID="plain">\n'
        "</AUTOSAR>\n",
    )

    loaded = load_document(document)

    assert loaded.root.attrib == {
        "{http://www.w3.org/2001/XMLSchema-instance}schemaLocation": (
            "http://autosar.org/schema/r4.0 AUTOSAR_00051.xsd"
        ),
        "UUID": "plain",
    }
    # An unnamespaced attribute is left exactly as written, and no key carries expat's spelling.
    assert not [key for key in loaded.root.attrib if key.startswith("http")]


def test_the_documents_namespace_declarations_are_carried_out_of_the_parse(tmp_path):
    """`expat` consumes namespace declarations, so they exist nowhere in the tree afterwards.

    Without the collected map a prefixed *value* -- `xsi:type="d:Derived"` -- cannot be resolved by
    anything downstream, and the document is judged against a schema it was never really compared
    to. The default namespace is carried under the empty prefix, which is the spelling every
    consumer of a prefix map expects.
    """
    document = _write(
        tmp_path,
        "namespaces.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0"\n'
        '         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        '  <AR-PACKAGES xmlns:inner="urn:xavet:inner"/>\n'
        "</AUTOSAR>\n",
    )

    loaded = load_document(document)

    assert loaded.namespaces == {
        "": "http://autosar.org/schema/r4.0",
        "xsi": "http://www.w3.org/2001/XMLSchema-instance",
        "inner": "urn:xavet:inner",
    }


def test_every_element_is_addressable_by_the_same_path_its_location_is_filed_under(tmp_path):
    """One addressing rule, recorded once.

    The structural path is built while parsing -- the only moment a position exists -- and the map
    keyed by the element itself is written by the same statement. A consumer holding a node can
    therefore name it without re-deriving the numbering, and a second implementation that disagreed
    with this one would mislocate every finding it produced.
    """
    document = _write(
        tmp_path,
        "addressed.arxml",
        _autosar_document(
            "  <AR-PACKAGES>\n    <AR-PACKAGE/>\n    <AR-PACKAGE/>\n  </AR-PACKAGES>\n"
        ),
    )

    loaded = load_document(document)

    assert set(loaded.element_paths.values()) == set(loaded.locations)
    assert len(loaded.element_paths) == loaded.element_count
    assert loaded.element_paths[loaded.root] == "/AUTOSAR[1]"
    assert loaded.element_paths[loaded.root[0][1]] == "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]"
    # Keyed by identity, so two same-shaped siblings are two distinct entries.
    assert loaded.element_paths[loaded.root[0][0]] != loaded.element_paths[loaded.root[0][1]]


def test_a_sibling_index_counts_per_local_name_not_per_position(tmp_path):
    """Two element names interleaved at one level each get their own 1-based run, so a structural
    path stays stable when an unrelated sibling is inserted beside it."""
    document = _write(
        tmp_path,
        "siblings.arxml",
        _autosar_document("  <A/>\n  <B/>\n  <A/>\n  <B/>\n"),
    )

    loaded = load_document(document)

    assert set(loaded.locations) == {
        "/AUTOSAR[1]",
        "/AUTOSAR[1]/A[1]",
        "/AUTOSAR[1]/A[2]",
        "/AUTOSAR[1]/B[1]",
        "/AUTOSAR[1]/B[2]",
    }


def test_require_root_none_accepts_a_document_that_is_not_arxml(tmp_path):
    """The seam later tasks need: the closure and end-to-end fixtures are deliberately not AUTOSAR
    documents, and they must go through this loader rather than around it."""
    document = _write(
        tmp_path, "other.arxml", '<?xml version="1.0"?>\n<CONFIGURATION><A/></CONFIGURATION>\n'
    )

    loaded = load_document(document, require_root=None)

    assert loaded.root_tag == "CONFIGURATION"
    # And the default still refuses it, so the relaxation is opt-in.
    with pytest.raises(LoadError) as raised:
        load_document(document)
    assert raised.value.reason == loading.REASON_UNEXPECTED_ROOT_ELEMENT


# --------------------------------------------------------------------------
# Unreadable input, malformed input, and the closed reason set.
# --------------------------------------------------------------------------


def test_a_missing_file_is_refused_as_unreadable(tmp_path):
    with pytest.raises(LoadError) as raised:
        load_document(tmp_path / "absent.arxml")

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE
    assert raised.value.location is None


def test_a_document_that_is_a_symlink_loop_is_refused_as_unreadable(tmp_path):
    """A cycle is `ELOOP` from `os.stat`, so this path was already sound -- and it is pinned here
    because the *other* three places this package resolves a path were not: `Path.resolve()` answers
    the same cycle with `RuntimeError` rather than `OSError` on Python 3.9 and 3.10."""
    loop = tmp_path / "architecture.arxml"
    other = tmp_path / "other.arxml"
    loop.symlink_to(other)
    other.symlink_to(loop)

    with pytest.raises(LoadError) as raised:
        load_document(loop)

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


@pytest.mark.parametrize("call", [load_document, loading.document_digest], ids=["load", "digest"])
def test_a_path_carrying_a_null_byte_is_refused_as_unreadable(tmp_path, call):
    """`os.stat` raises `ValueError('embedded null byte')`, not an `OSError`, for a NUL in a path.

    A guard naming only `OSError` let it escape as an exception where this module's whole contract
    is that it *names* refusals. It cannot arrive through argv, but every programmatic caller can
    produce it, and both public entry points stat the path through the same guard -- so both are
    driven here.
    """
    with pytest.raises(LoadError) as raised:
        call(str(tmp_path / "architect\x00ure.arxml"))

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


def test_a_malformed_document_is_refused_with_its_position_and_no_parser_message(tmp_path):
    """The refusal is stated in this project's words. A parser's own message is a true but useless
    answer to "why was my document rejected?", and it is the habit that would later let a *schema*
    validator's message -- licensed content -- reach a finding."""
    document = _write(
        tmp_path,
        "malformed.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
        "  <AR-PACKAGES>\n"
        "</AUTOSAR>\n",
    )

    with pytest.raises(LoadError) as raised:
        load_document(document)

    assert raised.value.reason == loading.REASON_NOT_WELL_FORMED
    assert raised.value.detail == "the document is not well-formed XML"
    assert raised.value.location is not None and raised.value.location.line >= 1
    # `mismatched tag`, `expat`, `line 4, column 0` -- none of the parser's own vocabulary.
    assert "mismatched" not in str(raised.value).lower()


def test_an_empty_file_is_refused_rather_than_loaded_as_an_empty_document(tmp_path):
    document = _write(tmp_path, "empty.arxml", "")

    with pytest.raises(LoadError) as raised:
        load_document(document)

    assert raised.value.reason == loading.REASON_NOT_WELL_FORMED


def test_the_refusal_reason_set_is_closed_and_matches_the_declared_constants():
    declared = {
        value
        for name, value in vars(loading).items()
        if name.startswith("REASON_") and isinstance(value, str)
    }

    assert declared == set(loading.LOAD_REFUSAL_REASONS)
    assert len(loading.LOAD_REFUSAL_REASONS) == 9
    # Every fixture's expectation is drawn from it, so the table cannot name a reason the loader
    # could never produce.
    assert set(HOSTILE_REFUSALS.values()) <= loading.LOAD_REFUSAL_REASONS


def test_a_load_error_refuses_to_carry_a_reason_outside_the_closed_set():
    """Non-vacuity for the set above: it is enforced at construction, not merely documented."""
    with pytest.raises(ValueError):
        LoadError("invented-reason", "detail")


# --------------------------------------------------------------------------
# `document_digest`: the hash of a document the loader may well have refused.
# --------------------------------------------------------------------------


def test_document_digest_matches_the_files_sha256(tmp_path):
    text = _autosar_document()
    document = _write(tmp_path, "digest.arxml", text)

    assert loading.document_digest(document) == hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS))
def test_a_refused_document_can_still_be_digested(name):
    """The record must name *which* document went unchecked, so the digest cannot be reachable only
    through a successful load."""
    digest = loading.document_digest(HOSTILE_DIR / name)

    assert len(digest) == 64
    assert digest == hashlib.sha256((HOSTILE_DIR / name).read_bytes()).hexdigest()


def test_digesting_a_missing_file_is_the_same_named_refusal(tmp_path):
    with pytest.raises(LoadError) as raised:
        loading.document_digest(tmp_path / "absent.arxml")

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


# --------------------------------------------------------------------------
# A document is a regular file. Anything else is refused, not waited on.
# --------------------------------------------------------------------------


@pytest.fixture()
def fifo(tmp_path):
    """A named pipe with no writer: `open()` on it blocks until one arrives, which is never."""
    path = tmp_path / "candidate.arxml"
    os.mkfifo(path)
    return path


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are a POSIX feature")
@pytest.mark.parametrize("entry_point", ["load_document", "document_digest"])
def test_a_named_pipe_is_refused_rather_than_waited_on(fifo, entry_point):
    """A FIFO reaches the verb through an ordinary shell glob over a delivered artifact directory.

    `stat()` reports `st_size == 0` for it, so every size-based limit here passes it straight
    through -- there is no size at which it could be refused, which is why the file *type* is the
    check and why it runs before anything is opened.
    """
    with bounded():
        with pytest.raises(LoadError) as raised:
            if entry_point == "load_document":
                load_document(fifo, require_root=None)
            else:
                loading.document_digest(fifo)

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE
    assert "regular file" in raised.value.detail


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are a POSIX feature")
@pytest.mark.parametrize("entry_point", ["load_document", "document_digest"])
def test_a_pipe_that_takes_the_name_after_the_check_is_refused(
    tmp_path, fifo, monkeypatch, entry_point
):
    """`stat()` and `open()` are two calls: the first saw a file, and the second meets a pipe."""
    document = _write(tmp_path, "real.arxml", _autosar_document())
    monkeypatch.setattr(loading, "_regular_file_status", lambda path: os.stat(document))

    with bounded(), pytest.raises(LoadError) as raised:
        getattr(loading, entry_point)(fifo)

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


@pytest.mark.skipif(not Path("/dev/zero").exists(), reason="no /dev/zero on this platform")
@pytest.mark.parametrize("entry_point", ["load_document", "document_digest"])
def test_a_character_device_is_refused_rather_than_streamed(entry_point):
    """`/dev/zero` is the other shape of the same defect: it opens, and then never ends.

    A mistyped `--file /dev/zero` used to hash forever. Under the byte limit `load_document` also
    answered `document-too-large` after reading 64 MiB of nothing, which is a true sentence about
    the wrong thing -- the operator did not exceed a limit, they named something that is not a
    document.
    """
    with bounded():
        with pytest.raises(LoadError) as raised:
            if entry_point == "load_document":
                load_document("/dev/zero", require_root=None)
            else:
                loading.document_digest("/dev/zero")

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE
    assert "regular file" in raised.value.detail


@pytest.mark.parametrize("entry_point", ["load_document", "document_digest"])
def test_a_directory_is_refused_by_the_same_check(tmp_path, entry_point):
    """The ordinary mistake the type check also covers, kept so the rule reads as one rule."""
    with pytest.raises(LoadError) as raised:
        if entry_point == "load_document":
            load_document(tmp_path, require_root=None)
        else:
            loading.document_digest(tmp_path)

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE


def test_a_symlink_to_a_regular_file_is_still_a_document(tmp_path):
    """Non-vacuity for the type check: it follows links, so it refuses shapes rather than paths."""
    document = _write(tmp_path, "real.arxml", _autosar_document())
    link = tmp_path / "link.arxml"
    link.symlink_to(document)

    assert load_document(link).root_tag == "AUTOSAR"
    assert loading.document_digest(link) == loading.document_digest(document)


def test_a_document_that_keeps_growing_while_it_is_hashed_is_refused(tmp_path, monkeypatch):
    """Defence in depth for the digest loop: `stat()` and `open()` are two calls.

    The type check closes the case that matters, but it cannot close the race between the two --
    what was measured and what was opened need not be the same file. A stream that never ends is
    refused by the bound rather than hashed forever, and a digest of bytes that were changing while
    they were read would describe nothing anyway.
    """
    document = _write(tmp_path, "growing.arxml", _autosar_document())
    endless = io.BytesIO(b"\0" * (loading.DIGEST_CHUNK_BYTES * 4))
    monkeypatch.setattr(loading, "open", lambda *args, **kwargs: endless, raising=False)

    with pytest.raises(LoadError) as raised:
        loading.document_digest(document)

    assert raised.value.reason == loading.REASON_FILE_UNREADABLE
    assert "growing" in raised.value.detail
