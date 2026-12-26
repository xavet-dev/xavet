"""Validation with the optional `xsd` extra: its absence, a real validator, and no network.

**Where a phrasing cannot decide, a real validator drives the test.** Captured strings proved
too weak once: `element-not-permitted-here` and `wrong-element-order` shipped **swapped**, because
the table `KIND_EXPECTATIONS` in `test_arxml_schema_validation.py` attached a semantics to each
phrasing that `xmlschema` does not put there, and no test drove a document that was genuinely out of
order against one that was genuinely forbidden.
`test_a_real_validator_separates_a_misplaced_child_from_a_forbidden_one` is that test -- each
truth once with the `Tag 'X' expected.` clause and once without, so no classifier keyed to the
sentence can pass it.
"""

from __future__ import annotations

import ast
import re
import socket
import sys

import pytest

from tools.assessment.arxml import schema_source, schema_validation
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_validation import (
    ASSESSMENT_DIR,
    SCHEMA_FIXTURE_DIR,
    _document,
    _self_contained_run,
)

VALIDATION_MODULE = ASSESSMENT_DIR / "arxml" / "schema_validation.py"


# --------------------------------------------------------------------------
# The optional extra stays optional.
# --------------------------------------------------------------------------


def test_the_module_imports_the_validator_only_inside_the_function_that_needs_it():
    """A module-level `import xmlschema` would make the whole `arxml` package -- and every consumer
    of it -- fail to import without the optional extra, which is precisely the environment CI runs
    in and the environment the `blocked` path must be honest in.
    """
    tree = ast.parse(VALIDATION_MODULE.read_text(encoding="utf-8"))
    module_level = {
        alias.name.split(".")[0]
        for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in getattr(node, "names", [])
    }
    module_level |= {
        node.module.split(".")[0]
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "xmlschema" not in module_level

    nested = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert "xmlschema" in nested, "the default factory must actually import the validator"


def test_the_default_factory_reports_the_validator_as_unavailable_when_it_is_not_installed(
    monkeypatch,
):
    """Forced absence, not observed absence.

    The extra is installed on the machine this is written on and absent in CI, so a test branching
    on which one it is runs one half in each place and both halves nowhere. `import xmlschema` is
    made to fail instead, so the `ImportError` really is converted into a named outcome wherever
    this runs -- a caller has no way to classify an `ImportError` and every reason to be told the
    outcome instead.
    """
    monkeypatch.setattr(sys, "meta_path", [_arxml_doubles.BlockXmlschema(), *sys.meta_path])
    monkeypatch.delitem(sys.modules, "xmlschema", raising=False)

    with pytest.raises(schema_validation.ValidatorUnavailable):
        schema_validation.default_validator_factory(
            SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd"
        )


class _StubXmlschema:
    """A stand-in for the library that carries a version and nothing else.

    Injected into `sys.modules` so `default_validator_factory`'s function-local `import xmlschema`
    finds it: the floor has to be assertable on a machine where the real extra is installed *and* in
    CI where it is not, and no version of the real library can be both at once.
    """

    def __init__(self, version: str) -> None:
        self.__version__ = version

    def XMLSchema(self, *args, **kwargs):
        # Reaching this at all is the assertion of the "not refused" half below; the tests that
        # expect a refusal never get here, because the floor check runs before the build.
        raise AssertionError("this stub builds nothing")


@pytest.mark.parametrize("version", ["2.5.1", "3.0.1", "3.2.0"])
def test_a_validator_below_the_supported_floor_is_refused_by_name(monkeypatch, version):
    """The version range that silently answers `blocked` forever.

    On these releases the real AUTOSAR R22-11 closure exceeds `xmlschema`'s own model-depth check
    and *every* document comes back `blocked` / `schema-incomplete` -- a milestone-wide capability
    loss that reads to an operator as a broken schema directory. It is refused where it can still be
    named, and the message says what to install.
    """
    monkeypatch.setitem(sys.modules, "xmlschema", _StubXmlschema(version))

    with pytest.raises(schema_validation.ValidatorUnavailable) as caught:
        schema_validation.default_validator_factory(
            SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd"
        )

    assert version in str(caught.value)
    assert "3.3" in str(caught.value)


@pytest.mark.parametrize("version", ["3.3.0", "3.3.2", "4.2.0", "4.10.0", "not-a-version", ""])
def test_a_validator_at_or_above_the_floor_is_not_refused_for_its_version(monkeypatch, version):
    """Including the two unreadable version strings: refusing on a version this cannot parse would
    turn an unrecognised build of a working library into the blocked run the check exists to
    prevent."""
    monkeypatch.setitem(sys.modules, "xmlschema", _StubXmlschema(version))

    with pytest.raises(schema_validation.SchemaNotBuildable):
        # `_StubXmlschema.XMLSchema` raises, and that is the *build* failure, which is the proof
        # the version gate let this one past.
        schema_validation.default_validator_factory(
            SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd"
        )


def test_the_run_says_which_kind_of_missing_validator_it_hit(tmp_path):
    """`validator-unavailable` has two causes -- nothing installed, and something too old -- and an
    operator can act on only one of them at a time, so the detail is the refusal's own words rather
    than a single sentence about the extra."""
    document = _document(tmp_path)

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.failing_factory(
            schema_validation.ValidatorUnavailable("the installed 'xmlschema' 3.2.0 is too old")
        ),
    )

    assert run.reason == schema_validation.REASON_VALIDATOR_UNAVAILABLE
    assert run.detail == "the installed 'xmlschema' 3.2.0 is too old"


def test_the_installed_extra_is_one_this_project_supports():
    """Where the extra *is* installed -- an operator's machine, the one the reference verdict was
    produced on -- the running library is the one the record's reproducibility rests on."""
    xmlschema = pytest.importorskip("xmlschema")

    installed = tuple(
        int(re.match(r"\d+", part).group())
        for part in xmlschema.__version__.split(".")[:2]
        if re.match(r"\d+", part)
    )

    assert installed >= schema_validation.MINIMUM_XMLSCHEMA_VERSION


def test_the_default_factory_builds_a_validator_where_the_extra_is_installed():
    """The other side, and it does not branch either: it skips where the extra is absent, which is
    what `importorskip` is for and what every other end-to-end test here already does."""
    pytest.importorskip("xmlschema")

    built = schema_validation.default_validator_factory(
        SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd"
    )

    assert hasattr(built, "iter_errors")


# --------------------------------------------------------------------------
# End to end, against this project's own fixture schemas -- never AUTOSAR's.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("<CONFIGURATION><ITEM>Alpha</ITEM></CONFIGURATION>", "valid"),
        ("<CONFIGURATION><ITEM>Alpha</ITEM><OTHER>x</OTHER></CONFIGURATION>", "invalid"),
        ("<CONFIGURATION/>", "invalid"),
    ],
    ids=["valid", "unexpected-element", "missing-element"],
)
def test_the_end_to_end_path_produces_the_right_verdict(tmp_path, text, expected):
    """The whole path with a real validator: resolve a closure, build a schema from it, validate a
    document, and translate whatever comes back into this project's own vocabulary.

    Skipped without the optional `xsd` extra, which is how CI runs -- there the `blocked` paths in
    `test_arxml_schema_validation.py` are what prove the module honest. The schema is one of this repository's own tiny fixture XSDs,
    so nothing licensed is needed to exercise it.
    """
    pytest.importorskip("xmlschema")
    document = _document(tmp_path, name="fixture-document.xml", text=text)

    run = schema_validation.validate_documents(
        [document],
        schema_dir=SCHEMA_FIXTURE_DIR / "sibling-import",
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )
    outcome = run.documents[str(document)]

    assert outcome.outcome == expected
    assert outcome.reason is None
    assert outcome.schema is not None
    assert outcome.schema.release == _arxml_doubles.DECLARED["release"]
    if expected == "invalid":
        assert outcome.violations
        assert {v.kind for v in outcome.violations} <= schema_validation.VIOLATION_KINDS
        assert all(v.path.startswith("/CONFIGURATION[1]") for v in outcome.violations)
    else:
        assert outcome.violations == ()


def test_the_end_to_end_path_reports_a_value_violation_in_xavet_vocabulary(tmp_path):
    pytest.importorskip("xmlschema")
    document = _document(
        tmp_path,
        name="fixture-document.xml",
        text="<CONFIGURATION><ITEM>9 not an identifier</ITEM></CONFIGURATION>",
    )

    run = schema_validation.validate_documents(
        [document],
        schema_dir=SCHEMA_FIXTURE_DIR / "sibling-import",
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )
    (violation,) = run.documents[str(document)].violations

    assert violation.kind == "value-not-permitted"
    assert violation.path == "/CONFIGURATION[1]/ITEM[1]"


def test_a_document_carrying_the_standard_schema_location_hint_is_still_valid(tmp_path):
    """The form nearly every real exporter writes, and the one that used to be reported invalid.

    `xsi:schemaLocation` is a namespaced attribute. The loader drives expat with a namespace
    separator, so an unrepaired attribute name reaches the tree as `uri}local` -- not an
    `ElementTree` key at all -- and the validator sees a stray attribute at the root instead of a
    hint it is required to ignore. The document below is schema-valid, and `invalid` on it would
    have been a false finding on exactly the documents this milestone exists to judge.
    """
    pytest.importorskip("xmlschema")
    document = _document(
        tmp_path,
        name="fixture-document.xml",
        text=(
            "<CONFIGURATION "
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:noNamespaceSchemaLocation="http://example.invalid/root.xsd">'
            "<ITEM>Alpha</ITEM></CONFIGURATION>"
        ),
    )

    run = schema_validation.validate_documents(
        [document],
        schema_dir=SCHEMA_FIXTURE_DIR / "sibling-import",
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )
    outcome = run.documents[str(document)]

    assert outcome.outcome == "valid", [(v.path, v.kind) for v in outcome.violations]


#: A content model with an optional middle child, which is the smallest shape in which a misplaced
#: child and a forbidden one are both expressible: `sequence(FIRST, SECOND?, THIRD)`. Authored here
#: rather than committed for the same reason the type-hierarchy schema below is -- it exists to have
#: an *order*, which none of the closure-shape fixtures needs.
_ORDERED_SCHEMA = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" elementFormDefault="qualified">\n'
    '  <xs:element name="CONFIGURATION">\n'
    "    <xs:complexType>\n"
    "      <xs:sequence>\n"
    '        <xs:element name="FIRST" type="xs:string"/>\n'
    '        <xs:element name="SECOND" type="xs:string" minOccurs="0"/>\n'
    '        <xs:element name="THIRD" type="xs:string"/>\n'
    "      </xs:sequence>\n"
    "    </xs:complexType>\n"
    "  </xs:element>\n"
    "</xs:schema>\n"
)


@pytest.mark.parametrize(
    "children,kind",
    [
        ("<FIRST>a</FIRST><THIRD>c</THIRD><SECOND>b</SECOND>", "wrong-element-order"),
        ("<THIRD>c</THIRD><FIRST>a</FIRST><SECOND>b</SECOND>", "wrong-element-order"),
        (
            "<FIRST>a</FIRST><SECOND>b</SECOND><THIRD>c</THIRD><OTHER>z</OTHER>",
            ("element-not-permitted-here"),
        ),
        ("<FIRST>a</FIRST><OTHER>z</OTHER><THIRD>c</THIRD>", "element-not-permitted-here"),
    ],
    ids=[
        "misplaced-with-the-bare-phrasing",
        "misplaced-with-a-tag-expected-clause",
        "forbidden-with-the-bare-phrasing",
        "forbidden-with-a-tag-expected-clause",
    ],
)
def test_a_real_validator_separates_a_misplaced_child_from_a_forbidden_one(
    tmp_path, children, kind
):
    """The test whose absence let the two kinds ship **swapped**, and the reason it is parametrized
    across the phrasing as well as across the truth.

    The classifier used to read `xmlschema`'s optional `Tag 'X' expected.` clause as the mark of an
    out-of-order child. It is nothing of the sort: the clause appears when the content model still
    has a determinate next expectation at that position, which cuts across this table rather than
    along it -- each truth appears here once with the clause and once without. Any classifier keyed
    to the sentence gets two of these four wrong, whichever way round it reads it. Only the parent's
    own content model answers, so only a real validator over a real schema can drive the test.
    """
    pytest.importorskip("xmlschema")
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(_ORDERED_SCHEMA, encoding="utf-8")
    document = _document(
        tmp_path,
        name="fixture-document.xml",
        text=f"<CONFIGURATION>{children}</CONFIGURATION>",
    )

    run = schema_validation.validate_documents(
        [document],
        schema_dir=directory,
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )
    outcome = run.documents[str(document)]

    assert outcome.outcome == "invalid"
    assert [violation.kind for violation in outcome.violations] == [kind]
    assert outcome.violations[0].path == "/CONFIGURATION[1]"


def test_a_prefixed_attribute_value_resolves_against_the_documents_own_namespaces(tmp_path):
    """The half a repaired attribute *name* does not fix.

    `xsi:type="d:Derived"` names a type by prefix, and expat consumes the declaration that binds
    that prefix -- so without the document's namespace map the validator cannot resolve it and
    reports a schema-valid document as invalid. The schema is authored here rather than committed:
    it exists to have a type hierarchy, which none of the closure-shape fixtures needs.
    """
    pytest.importorskip("xmlschema")
    directory = tmp_path / "schema"
    directory.mkdir()
    (directory / "root.xsd").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"\n'
        '           xmlns:tns="urn:xavet:fixture" targetNamespace="urn:xavet:fixture"\n'
        '           elementFormDefault="qualified">\n'
        '  <xs:complexType name="Base"/>\n'
        '  <xs:complexType name="Derived">\n'
        "    <xs:complexContent>\n"
        '      <xs:extension base="tns:Base">\n'
        "        <xs:sequence>\n"
        '          <xs:element name="ITEM" type="xs:string"/>\n'
        "        </xs:sequence>\n"
        "      </xs:extension>\n"
        "    </xs:complexContent>\n"
        "  </xs:complexType>\n"
        '  <xs:element name="CONFIGURATION" type="tns:Base"/>\n'
        "</xs:schema>\n",
        encoding="utf-8",
    )
    document = _document(
        tmp_path,
        name="fixture-document.xml",
        text=(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<CONFIGURATION xmlns="urn:xavet:fixture"\n'
            '               xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
            '               xmlns:d="urn:xavet:fixture" xsi:type="d:Derived">\n'
            "  <ITEM>Alpha</ITEM>\n"
            "</CONFIGURATION>\n"
        ),
    )

    run = schema_validation.validate_documents(
        [document],
        schema_dir=directory,
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )
    outcome = run.documents[str(document)]

    assert outcome.outcome == "valid", [(v.path, v.kind) for v in outcome.violations]


# --------------------------------------------------------------------------
# No network under *any* path -- including the one that builds a real validator (Task 9).
# --------------------------------------------------------------------------


def _forbid_sockets(monkeypatch) -> None:
    """Make any outbound attempt an immediate failure, at three entry points rather than one."""

    def forbidden(*args, **kwargs):
        raise AssertionError("a validated run opened a socket")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def test_a_run_with_a_real_validator_opens_no_socket(tmp_path, monkeypatch):
    """`test_arxml_schema_source.py` proves the *closure walk* reaches no network; this proves the
    step after it does not either.

    That step is the only one this project does not write: `xmlschema` is handed a schema file and
    resolves whatever it finds inside it. A library that fetched an import would make a run depend
    on connectivity and would be quietly outbound from a machine holding assessment material --
    exactly what the closure walk refuses one step earlier. Asserted with a socket guard rather than
    by trusting the library's defaults, because a default is what changes in a patch release.
    """
    pytest.importorskip("xmlschema")
    document = _document(tmp_path, name="fixture-document.xml", text="<CONFIGURATION/>")
    _forbid_sockets(monkeypatch)

    run = schema_validation.validate_documents(
        [document],
        schema_dir=SCHEMA_FIXTURE_DIR / "sibling-import",
        entry="root.xsd",
        environ={},
        require_root=None,
        **_arxml_doubles.DECLARED,
    )

    assert run.documents[str(document)].outcome == "invalid"


def test_a_schema_naming_an_http_import_never_reaches_the_validator_at_all(tmp_path, monkeypatch):
    """The whole run, not the closure walk alone: a schema whose closure names a URL is `blocked`
    before any validator is built, so the library never gets the chance to fetch it."""
    pytest.importorskip("xmlschema")
    document = _document(tmp_path, name="fixture-document.xml", text="<CONFIGURATION/>")
    _forbid_sockets(monkeypatch)

    def refusing_factory(schema_path):
        raise AssertionError("a validator was built from a closure that could not be resolved")

    run = schema_validation.validate_documents(
        [document],
        schema_dir=SCHEMA_FIXTURE_DIR / "http-import",
        entry="root.xsd",
        environ={},
        require_root=None,
        validator_factory=refusing_factory,
        **_arxml_doubles.DECLARED,
    )

    assert run.reason == schema_source.REASON_SCHEMA_INCOMPLETE
    assert run.documents[str(document)].outcome == "blocked"
    assert run.documents[str(document)].reason == schema_source.REASON_SCHEMA_INCOMPLETE
