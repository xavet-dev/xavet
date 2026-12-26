"""Shared test doubles and shared readings for the arxml suites.

M3B-1a's validator suites, the two reference suites, the suites M3B-1b added for the reader, the
canonicalizer, the graph schema and the two command surfaces, and later ones import this module.
What they share falls into two kinds. Some of it may not be *real*, because the thing it stands for
is exactly what the machine under test does not have:

* **A validator that is not a validator.** The optional `xsd` extra is exactly what CI does not
  have, and the licensed schema is exactly what nobody has but the operator. Every outcome those
  suites assert is therefore driven through the injected factory seam
  `schema_validation.validate_documents` takes, with a fake that decides what is "wrong" with a
  document without reading a schema at all.
* **A forced absence.** `BlockXmlschema` makes `import xmlschema` fail whatever is installed,
  because the machine this project is developed on is precisely the machine where the extra *is*
  present -- an absence that merely happened to hold there would assert nothing about CI.
* **One reading of a module's source.** `command_module_sources`, `verb_parsers`,
  `executable_string_literals` and `identifiers` are how the command-surface suites ask what the
  `arxml` command modules may reach. They were byte-identical copies in two files: two readings of
  one module's source could drift into two answers about which verbs exist or which names a module
  touches, with nothing failing. `test_compare_package.py` and `test_m2db1_acceptance.py` ask the
  same of other packages with `identifiers`.
* **One reading of a JSON Schema failure.** `schema_validator`, `all_errors` and `error_signature`
  are how three of those suites say *where* a committed schema rejected a fixture. The signature
  encodes a rule -- collapse `oneOf`/`anyOf` branch indices, keep the last four schema-path steps --
  that two independent expectation tables are written against, so two copies of it could drift into
  two meanings of one table entry with nothing failing.

* **One document, one fixture directory, one hostile inventory.** `MINIMAL_ARXML`,
  `FOREIGN_ROOT_DOCUMENT`, `document`, `HOSTILE_DIR`, `CANDIDATE_DIR` and the schema paths beside
  them are the *inputs* several suites name, and a suite spelling one of them by hand is a suite
  asserting about a document nobody else is asserting about. The foreign-root document is the
  instructive one: it existed three times, in two different namespaces, and "the root is not
  AUTOSAR" is one fact rather than two.

They live here rather than in each suite because three near-identical copies is how the copies drift:
the strongest `FakeError` -- the one whose `__str__` embeds the reason, which is what makes a
no-leak assertion meaningful -- has to be the one every suite uses, and a fake that quietly lacked it
would weaken a suite's leak coverage with nothing saying so. `_wheel_inventory.py`,
`_epb_selection.py` and `_protocol_fixtures.py`'s own shared `validator()` already establish the
`_`-prefixed shared test module for this.
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from jsonschema import Draft202012Validator, FormatChecker

from tools.assessment import resolver
from tools.assessment.arxml import loading
from tools.assessment.tests import _wheel_inventory

#: The operator declaration every fixture run is given. Never defaulted by the code under test:
#: entry, release and source label are declared or the run is `schema-unavailable`.
DECLARED = {
    "release": "XAVET fixture release 1",
    "source_label": "project-authored fixture schema, not licensed content",
}

#: A document the hardened loader accepts: the root element an ARXML is required to have, a
#: namespace, and two same-named siblings so that a structural path's positional index has something
#: to distinguish. Its *content* is irrelevant to every test that drives a fake validator, because
#: the fake decides what is wrong with it.
MINIMAL_ARXML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
    "  <AR-PACKAGES>\n"
    "    <AR-PACKAGE/>\n"
    "    <AR-PACKAGE/>\n"
    "  </AR-PACKAGES>\n"
    "</AUTOSAR>\n"
)

#: A root element named `AUTOSAR` in a namespace nobody recognizes. `load_document` accepts it --
#: the *name* is right -- so what any refusal of it is testing is the namespace check and nothing
#: else. One spelling, because "the root is not AUTOSAR" is one fact: it stood in three suites in
#: two different namespaces, and a suite whose fixture differed was a suite asserting about a
#: document nobody else was asserting about.
FOREIGN_ROOT_ARXML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<AUTOSAR xmlns="http://example.invalid/not-autosar/1.0">\n'
    "  <AR-PACKAGES>\n"
    "    <AR-PACKAGE>\n"
    "      <SHORT-NAME>Sut</SHORT-NAME>\n"
    "    </AR-PACKAGE>\n"
    "  </AR-PACKAGES>\n"
    "</AUTOSAR>\n"
)

#: Where the tree's own artifacts are, for the suites that read them rather than write them. Stated
#: once because five suites name the same candidate directory and the same two committed schemas,
#: and a second spelling of a path is how one suite ends up sweeping a directory another has moved.
REPO_ROOT = Path(__file__).resolve().parents[3]
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
CANDIDATE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "candidate"
GRAPH_SCHEMA = ASSESSMENT_DIR / "schemas" / "normalized-architecture-graph.schema.json"
PROJECTION_SCHEMA = ASSESSMENT_DIR / "schemas" / "normalized-architecture-projection.schema.json"
GRAPH_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "normalized-graph"
PROJECTION_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "normalized-projection"

#: The two reference documents, as *shape* fixtures at a scale no hand-written fixture reaches.
#: Neither is schema-valid against AUTOSAR R22-11 (M3B-1a's verdict), which is the point: reading is
#: not validating, and a reader that assumes nothing must read a document no schema blessed.
REFERENCE_DOCUMENTS = (
    REPO_ROOT / "reference/epb/arch/Epb_ConfigI.arxml",
    REPO_ROOT / "reference/epb/arch/Epb_ConfigI_authored.arxml",
)


def candidate_fixtures() -> list[Path]:
    """Every committed candidate document, in sorted order.

    The *directory* is the inventory rather than a list: a fixture added later joins every sweep
    written against this by existing, rather than by being remembered in each suite separately.
    """
    return sorted(CANDIDATE_DIR.glob("*.arxml"))


def every_document() -> list[Path]:
    """Every document the reader is swept over: the candidate fixtures and both reference files."""
    return candidate_fixtures() + list(REFERENCE_DOCUMENTS)


class FakeError:
    """One validator error, in the shape `schema_validation` reads: an element and a reason string.

    `__str__` deliberately embeds the reason, because that is what a real validator does and what
    makes the no-leak assertion meaningful -- a result built by `str`-ing the error would otherwise
    pass a check that only looked at `reason`.
    """

    def __init__(self, reason: str, elem: Any = None) -> None:
        self.reason = reason
        self.elem = elem

    def __str__(self) -> str:
        return f"failed validating with XsdGroup(...): {self.reason}"


class TextOnlyError:
    """A validator error carrying **no** `reason` at all, only its string form.

    The riskiest shape in the classifier's input, and the reason `_error_text` has a second tier: a
    real error object without a `reason` has its whole `str()` -- which quotes the schema -- read as
    the classifier's input, so that path needs its own no-leak coverage rather than an assumption.
    """

    def __init__(self, text: str, elem: Any = None) -> None:
        self._text = text
        self.elem = elem

    def __str__(self) -> str:
        return self._text


class FakeValidator:
    """A validator built from a callable, which never reads a schema.

    `iter_errors` takes the same `namespaces` keyword the real one does: the production code passes
    the document's prefix map, and a double that could not accept it would make every suite here
    assert against a call the real library never receives.
    """

    def __init__(self, build_errors: Callable[[Any], Iterable[Any]]) -> None:
        self._build_errors = build_errors

    def iter_errors(self, root: Any, namespaces: Optional[dict[str, str]] = None):
        self.namespaces = namespaces
        return iter(self._build_errors(root))


def fake_factory(build_errors: Callable[[Any], Iterable[Any]]) -> Callable[[Any], FakeValidator]:
    """A `validator_factory` that never touches the filesystem and never imports anything."""

    def factory(schema_path: Any) -> FakeValidator:
        return FakeValidator(build_errors)

    return factory


def no_errors(root: Any) -> list[Any]:
    """The `build_errors` of a document the validator finds nothing wrong with."""
    return []


def failing_factory(exception: BaseException) -> Callable[[Any], Any]:
    """A `validator_factory` that raises `exception` instead of building anything.

    Used for both of the factory's declared failures -- `ValidatorUnavailable` and
    `SchemaNotBuildable` -- which reach different blocked reasons and must each be driven by a test.
    """

    def factory(schema_path: Any) -> Any:
        raise exception

    return factory


def document(directory: Path, name: str, text: str = MINIMAL_ARXML) -> Path:
    """Write `text` to `directory/name`, creating parents, and return the path."""
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


#: Stands for a `}` in a namespace URI a suite writes. See :func:`deliver_the_tag_separator`.
SEPARATOR_STAND_IN = "-BRACE-"


def deliver_the_tag_separator(monkeypatch) -> None:
    """Let the loader receive a `}` wherever a document's namespace URI holds the stand-in.

    `}` is the separator the loader asks `expat` for. Before 2.4.5 `expat` accepted a namespace URI
    that contains it and delivered `uri}with}local`; from 2.4.5 on it refuses the document. The
    program must take such a name apart correctly wherever an older `expat` is linked, and no other
    test can show that on a machine with a newer one. So the name is planted at the one place it
    enters the program, and everything behind it is real.
    """
    received = loading._expat_tag
    monkeypatch.setattr(
        loading,
        "_expat_tag",
        lambda qualified_name: received(qualified_name.replace(SEPARATOR_STAND_IN, "}")),
    )


def schema_validator(path: Path) -> Draft202012Validator:
    """The committed schema at `path`, resolved through the package's own offline registry.

    The registry rather than a bare validator: every schema this milestone commits `$ref`s the
    vocabulary catalog and the sibling single-document schema by absolute `tag:` URI, and
    `resolver.build_registry()` is the same fail-closed, network-free registry `schema.py` validates
    with in production. A suite that resolved those references some other way would be asserting
    about a schema nobody validates against.
    """
    schema = json.loads(Path(path).read_text(encoding="utf-8"))
    return Draft202012Validator(
        schema, registry=resolver.build_registry(), format_checker=FormatChecker()
    )


def all_errors(validator: Any, instance: Any) -> list[Any]:
    """Every JSON Schema error, including the ones nested inside a `oneOf`/`anyOf` context."""

    def flatten(errors):
        for error in errors:
            yield error
            yield from flatten(error.context or [])

    return list(flatten(validator.iter_errors(instance)))


def error_signature(error: Any) -> tuple[str, str, tuple[str, ...]]:
    """One JSON Schema error as `(keyword, instance location, schema location)`.

    The schema location is the last four steps of `absolute_schema_path`, with `oneOf`/`anyOf`
    branch indices collapsed to `*`. Both halves of that are load-bearing, and both are why this
    lives here rather than once per suite: the keyword alone names no *rule* (`all_errors` flattens
    `oneOf` context, so the null branch of every `nullable_*` reference contributes a free `type`
    error at the same instance location), while an uncollapsed branch index would pin which arm of a
    `oneOf` happened to be listed first. The expectation tables in `test_arxml_schema_validation.py`
    and `test_arxml_record.py` are both written against exactly this reading; two copies of it could
    drift into two meanings of one table entry.
    """
    parts = [str(part) for part in error.absolute_schema_path]
    collapsed = [
        "*" if part.isdigit() and index and parts[index - 1] in ("oneOf", "anyOf") else part
        for index, part in enumerate(parts)
    ]
    return (error.validator, error.json_path, tuple(collapsed[-4:]))


class BlockXmlschema:
    """A `sys.meta_path` finder that makes `import xmlschema` fail, whatever is installed.

    The absence has to be *forced*: a suite would otherwise assert nothing on a machine where the
    `xsd` extra happens to be installed, which is exactly the machine the reference verdict was
    produced on.
    """

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "xmlschema" or fullname.startswith("xmlschema."):
            raise ImportError("xmlschema is not installed in this environment")
        return None


# --------------------------------------------------------------------------
# Reading the command modules and the arxml modules as *source*, once.
# --------------------------------------------------------------------------


def command_module_sources() -> dict[str, str]:
    """Each `arxml` command module's own text, by path, for the scans of what it may reach.

    The modules are exactly the declared ones. The inventory guards compare that set with the disk,
    so a module added to the group later is either read here or fails there. One entry per module
    rather than one joined string: a docstring is one only at the top of its own module, and in a
    joined text every later module's would count as an executable literal.
    """
    return {
        path: (REPO_ROOT / path).read_text(encoding="utf-8")
        for path in sorted(_wheel_inventory.EXPECTED_ARXML_CLI_MODULES)
    }


def command_module_identifiers() -> set[str]:
    """Every name any `arxml` command module binds or reaches, for the scans' non-vacuity checks."""
    return set().union(*(identifiers(source) for source in command_module_sources().values()))


def verb_parsers() -> dict[str, Any]:
    """Every `arxml` verb's parser, built the way `main` builds them.

    Shared rather than copied into each suite: `test_cli_arxml.py` and `test_cli_arxml_read.py` both
    assert about the verb table of the *same* module, and two constructions of it could drift into
    two answers about which verbs exist.

    The command modules are imported **here** rather than at module level: every arxml suite imports
    this one, and a module-level import would put the whole workbench CLI in the import graph of
    suites that test the reader and never touch a command line. `argparse` is not part of that
    argument and is imported with the rest of the standard library, at the top.
    """
    from tools.assessment.workbench.cli import arxml_commands
    from tools.assessment.workbench.cli import main as cli_main

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    arxml_commands.register(
        cli_main.CommandRegistrar("arxml", subparsers, [cli_main._shared_options_parser()])
    )
    return dict(subparsers.choices)


#: The three capabilities `test_m2da_acceptance_inventory.py` keeps always-banned from the command
#: surface: comparing two artifacts, holding an expected projection, and deciding what an unexpected
#: entity means. All three are M3B-2's, and producing a normalized graph is not judging it.
M3B2_TOKENS = ("semantic_diff", "expected_projection", "unexpected_entity")


def m3b2_tokens_reached(source: str) -> list[str]:
    """Which of :data:`M3B2_TOKENS` `source` reaches, by any route.

    Literals *and* identifiers, because a capability arrives as a name whether it is called,
    imported or spelled in a string. All three command-surface suites make this assertion, of every
    module of the group, and three copies of the scan would be three answers to one question about
    one module's text.
    """
    haystack = [literal.lower() for literal in executable_string_literals(source)] + [
        name.lower() for name in identifiers(source)
    ]
    return [token for token in M3B2_TOKENS if any(token in entry for entry in haystack)]


def json_fixtures(directory: Path, kind: str) -> list[Path]:
    """Every committed JSON fixture under `directory/kind`, sorted.

    The *directory* is the inventory, for the reason `candidate_fixtures` reads one: a fixture added
    later joins every sweep written against this by existing. Three suites sweep the same `valid/`
    graphs and had three spellings of the sweep, which is three chances for one of them to stop
    reaching a fixture the other two do.
    """
    return sorted((directory / kind).glob("*.json"))


def load_json(path: Path) -> Any:
    """One committed JSON fixture, read the one way every arxml suite reads one.

    A one-liner, and it is shared for the reason the fixture *paths* are: the encoding is stated
    rather than left to the platform, and four suites spelling `json.loads(path.read_text(...))` by
    hand is four places for one of them to stop stating it.
    """
    return json.loads(path.read_text(encoding="utf-8"))


def graph_with_a_promoted_occurrence() -> dict[str, Any]:
    """A committed graph fixture with one duplicate occurrence *also* promoted into `entities`.

    The shape the disjointness invariant exists to reject, and the shape the graph schema
    nevertheless accepts -- which is precisely why two suites need it: the schema suite asserts that
    it validates (so the invariant has nowhere to live but the reader's own suite) and the reader's
    suite asserts that the predicate catches it (so the invariant is not vacuous). Two copies of the
    mutation would be two documents, and the second assertion would stop being about the first one's
    document.
    """
    graph = load_json(
        ASSESSMENT_DIR
        / "fixtures"
        / "normalized-graph"
        / "valid"
        / "duplicate-differing-occurrences-in-one-collection.json"
    )
    group = graph["duplicate_entities"][0]
    promoted = {
        key: value
        for key, value in group["occurrences"][0].items()
        if key not in ("collection", "record")
    }
    promoted.update(copy.deepcopy(group["occurrences"][0]["record"]))
    graph["entities"]["ports"][group["key"]] = promoted
    return graph


def verb_options(name: str) -> set[str]:
    """One `arxml` verb's **own** options: everything the tree attaches to every verb removed.

    `-h`, `--format` and `--workspace` come from the shared parent parser rather than from the verb,
    so a suite pinning a verb's surface has to subtract them -- and both command-surface suites do,
    against the same four-name filter. One spelling of that filter, because the assertion each suite
    makes is "this verb offers exactly these and nothing more", and a filter that grew a name in one
    copy would quietly stop reporting an option the other still refuses.
    """
    return {
        option
        for action in verb_parsers()[name]._actions
        for option in action.option_strings
        if option not in {"-h", "--help", "--format", "-w", "--workspace"}
    }


def run_cli(argv: Iterable[str], capsys: Any) -> tuple[int, str, str]:
    """Run one `xavet` command line and return `(exit_code, stdout, stderr)`."""
    from tools.assessment.workbench.cli import main as cli_main

    code = cli_main.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def json_run(argv: Iterable[str], capsys: Any) -> tuple[int, Any, str]:
    """Run one command line with `--format json` and return `(exit_code, payload, stderr)`."""
    code, out, err = run_cli(list(argv) + ["--format", "json"], capsys)
    return code, json.loads(out), err


def issue_codes(payload: Mapping[str, Any]) -> list[str]:
    """The `code` of every issue in a command's JSON payload, in order."""
    return [issue["code"] for issue in payload["issues"]]


def executable_string_literals(source: str) -> list[str]:
    """Every string literal in `source` that is not a docstring -- i.e. data the module computes with.

    Docstrings are excluded here and deliberately *included* by `test_arxml_candidate.py`'s own
    scan, which is a different question: this one asks what the module can act on, that one asks
    what a later edit could lift into code from a comment. Two questions, two readings, one
    implementation each.
    """
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def identifiers(source: str) -> set[str]:
    """Every name `source` binds or reaches.

    The sharpest form of "this module may not reach that": an import, an attribute and a call all
    leave a name behind, so a scan over these notices a capability arriving by any route.
    """
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
    return names
