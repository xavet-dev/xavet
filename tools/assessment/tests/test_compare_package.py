"""Package-scoped guards over `tools/assessment/compare/`.

Two of the plan's acceptance criteria are statements about the **package**, not about any one of
its seven modules, and Task 9 found neither of them expressible anywhere in the suite as it stood:

* *"the comparator holds no SUT-specific logic"* -- the exit condition's own clause, and the reason
  `reference/epb/contract/architecture-join.yaml` exists at all. Tasks 3-8 put the collection-token
  map, the tag-to-file map and the coverage exceptions in that file precisely so a scan of the
  package would come back clean, and the plan says so twice ("Task 9 scans
  `tools/assessment/compare/` for exactly that"). Nothing scanned.
* *"no module under `tools/assessment/compare/` imports `tools.harness`"* -- Tasks 3 and 4 each
  wrote that assertion for their **own** module, and Task 5 folded it into a longer forbidden-import
  list for its own. Three of the six modules were covered; `identity.py`, `oracle.py`,
  `comparison.py` and the package marker were not, and a per-module test cannot notice a seventh
  module arriving.

Both are written here over `compare/*.py` by glob, so a module added later is inside them the day
it lands rather than the day somebody remembers to extend a list.

Three more package-scoped guards were folded in later, each after the same failure repeated itself:
a rule stated for one module and missed at its sibling.

* **The purity scan.** Tasks 4 and 5 each wrote one for their own module, and the copy dropped the
  half of the original that catches `open` and `print` -- which are *builtins*, so an import-only
  scan cannot see them, while the copy's docstring claimed it was the same scan. `oracle.py` had
  none at all. It is one scan here now, over both imports and calls, and it is **default-deny**:
  every module is pure unless :data:`IMPURE_IMPORTS_BY_MODULE` or :data:`IMPURE_CALLS_BY_MODULE`
  declares otherwise, so a module added tomorrow is scanned as pure rather than unscanned.
* **The judgement-field guard.** Also written twice, with forbidden sets that had *drifted*: four
  names were checked only in Task 4's copy and one only in Task 5's. One set here, one scan, and
  the same default-deny shape -- `oracle.py` and `comparison.py` are the two modules that judge, and
  they say so in :data:`JUDGEMENT_FIELDS_BY_MODULE` rather than being silently outside the rule.
* **`duplicate_entities` is read in exactly one place.** The fourth walk of that block kept the
  per-group shape the third had replaced with a per-key merge, so for two groups naming one key the
  difference reported whichever collection the array happened to end with while the consistency
  check reported the union. The two answers were about the same key of the same document. Since one
  enumerator is the fix, "there is one enumerator" is what is asserted.

The three allowance tables are **exact**, not upper bounds: an entry for something a module no
longer does fails here too. A stale allowance is how a rule quietly stops applying to the module it
was written about.

**The banned vocabulary is derived from the committed join file, never written down.** That is the
whole point: a hand-written list of "EPB-ish words" would be a second, weaker spelling of what the
join file already says, and this plan's execution turned up nine errors of exactly that shape. So
the reference id, the eight collection tokens, the two source tags, the two document paths and the
three coverage-exception ids come out of `read_join_configuration`, and the scan asserts none of
them appears in executable code. Shrink the exception list by remediating the reference and this
test shrinks with it; add a ninth collection token and it is banned the same day.

The scan is AST-level rather than textual, for the reason `test_m2da_acceptance.py`'s equivalent
is: the module docstrings *legitimately* discuss EPB -- they explain why the code does not depend
on it -- so only string literals the code actually computes with are read.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

from tools.assessment.compare import expected as expected_module
from tools.assessment.compare import reading as reading_module
from tools.assessment.tests import _compare_doubles, _wheel_inventory
from tools.assessment.tests._arxml_doubles import identifiers as _identifiers

REPO_ROOT = _wheel_inventory.REPO_ROOT
PACKAGE_DIR = REPO_ROOT / "tools/assessment/compare"
JOIN_PATH = REPO_ROOT / "reference/epb/contract/architecture-join.yaml"
CAPABILITY = "architecture-graph-diff"

#: Every directory holding a YAML document this project commits and one of these readers can be
#: pointed at: the reference material, the conformance fixtures and the catalog. Scanned by glob,
#: for the reason `MODULE_PATHS` is: a list of documents stops covering the tree the day one is
#: added.
COMMITTED_YAML_ROOTS = (
    REPO_ROOT / "reference",
    REPO_ROOT / "tools/assessment/fixtures",
    REPO_ROOT / "tools/assessment/catalog",
)

#: Every module in the package, by glob rather than by list. A guard that enumerates what it scans
#: stops covering the package the moment the package grows.
MODULE_PATHS = sorted(PACKAGE_DIR.glob("*.py"))

#: The imports no module in this package makes, unless it is declared below. Three families, and
#: they are named separately because they fail differently: a clock destroys the byte-stability a
#: re-run of an assessment needs, a filesystem read makes an answer depend on a machine, and a
#: catalog, applicability or schema import moves a judgement out of the one module that is supposed
#: to make one.
IMPURE_IMPORTS = (
    "datetime",
    "time",
    "os",
    "pathlib",
    "yaml",
    "random",
    "tools.assessment.catalog_loader",
    "tools.assessment.applicability",
    "tools.assessment.schema",
)

#: The calls no module in this package makes, unless it is declared below. `open`, `print` and
#: `input` are **builtins**: an import scan cannot see any of them, which is exactly what the
#: per-module copy of this test claimed to be doing and could not. The rest are this package's own
#: doors to a file, named so that "reads no filesystem" means what it says one level up as well.
IMPURE_CALLS = (
    "open",
    "print",
    "input",
    "candidate_module.read_projection",
    "expected_module.read_join_configuration",
    "expected_module.derive_expected_projection",
    "identity_module.read_identity_map",
    "reading.read_yaml_document",
)

#: Which module may import what, and why. Exact: an entry naming something the module no longer
#: imports fails, because a stale allowance is a rule that has quietly stopped applying.
IMPURE_IMPORTS_BY_MODULE = {
    # The edge of one comparison, and the only module that asks what time it is. `applicability`
    # builds the finding drafts and `schema` validates the inputs and the result; both are the
    # judgement this module exists to make.
    "comparison.py": {
        "datetime",
        "pathlib",
        "tools.assessment.applicability",
        "tools.assessment.schema",
    },
    # Reads the reference's own documents through M3B-1b's reader, and carries the regeneration
    # entry point that writes the committed identity map.
    "expected.py": {"pathlib", "yaml"},
    # Reads the authored map and validates it against the committed schema.
    "identity.py": {"pathlib", "tools.assessment.schema"},
    # Builds `applicability.FindingDraft`s. It reads no file and no clock: the drafts are
    # unattributed, and `comparison.py` stamps them.
    "oracle.py": {"tools.assessment.applicability"},
    # The one place this package reads a YAML input somebody else may have written.
    "reading.py": {"pathlib", "yaml"},
}

#: Which module may call what, and why. Exact, for the reason above.
IMPURE_CALLS_BY_MODULE = {
    "comparison.py": {
        "expected_module.derive_expected_projection",
        "expected_module.read_join_configuration",
        "reading.read_yaml_document",
    },
    # `print` is `_regenerate`'s, the operator entry point that regenerates a reference's identity
    # map: it reports the coverage shortfall rather than refusing it, because regenerating is how a
    # remediated reference gets its new map.
    "expected.py": {"candidate_module.read_projection", "print", "reading.read_yaml_document"},
    "identity.py": {"reading.read_yaml_document"},
}

#: The fields that would turn a value into a judgement. One set, the union of the two that had
#: drifted apart across the two per-module copies of this guard.
JUDGEMENT_FIELDS = frozenset(
    {
        "severity",
        "verdict",
        "finding",
        "finding_category",
        "finding_status",
        "status",
        "policy",
        "outcome",
        "acceptable",
        "passed",
    }
)

#: The dataclass fields that *are* a judgement, per module. `oracle.py` is the one module that
#: judges and `ValidationOutcome` is the judgement: `valid`, `invalid` or `blocked`, read off the
#: schema-validation record. Everything the difference and the consistency check return is a
#: description, which is what lets the oracle be the single place a reviewer looks for a verdict.
JUDGEMENT_FIELDS_BY_MODULE = {
    "oracle.py": {"ValidationOutcome": {"outcome"}},
}


@pytest.fixture(scope="module")
def join():
    return expected_module.read_join_configuration(JOIN_PATH, capability_id=CAPABILITY)


def _docstring_constant_ids(tree: ast.AST) -> set:
    """The `id()` of every string constant that is a module, class or function docstring."""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
    return ids


def _executable_string_literals(source: str) -> list:
    """Every string literal in `source` that is not a docstring -- every one the module computes
    with rather than explains itself in."""
    tree = ast.parse(source)
    docstrings = _docstring_constant_ids(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def _imported_names(source: str) -> set:
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported.update(f"{module}.{alias.name}" for alias in node.names)
    return imported


def _exact_and_substring_bans(join):
    """The two halves of the derived vocabulary.

    Exact-match for the collection tokens and the source tags: `port` and `interface` are ordinary
    English and appear inside `ports`/`interfaces`, which are the *projection's* own collection
    names and entirely SUT-neutral, so a substring rule here would ban the comparator from naming
    the schema it consumes. Substring for the reference id, the two document paths and every
    exception id, none of which has an innocent containing word. (The committed exception list is
    empty since the 2026-08 remediation -- the join is total -- so that half of the ban set is
    driven below by a join authored with one exception, not by the real file.)
    """
    exact = set(join.collections) | set(join.sources)
    substring = (
        {join.reference_id}
        | set(join.sources.values())
        | {exception.canonical_id for exception in join.coverage_exceptions}
    )
    return exact, substring


def _reference_vocabulary_hits(source: str, join) -> list:
    exact, substring = _exact_and_substring_bans(join)
    literals = _executable_string_literals(source)
    return sorted(
        {
            literal
            for literal in literals
            if literal in exact or any(token.lower() in literal.lower() for token in substring)
        }
    )


# --------------------------------------------------------------------------
# "The comparator holds no SUT-specific logic."
# --------------------------------------------------------------------------


def test_the_scan_covers_every_module_the_package_ships(join):
    """The guards below scan whatever `compare/*.py` finds. This is what ties that glob to the
    inventory the wheel is built from, so "the scan came back clean" cannot mean "the scan looked
    at nothing"."""
    scanned = {f"tools/assessment/compare/{path.name}" for path in MODULE_PATHS}
    declared = (
        _wheel_inventory.EXPECTED_COMPARE_MODULES
        | _wheel_inventory.EXPECTED_COMPARE_PACKAGE_MARKERS
    )

    assert scanned == declared
    assert len(scanned) >= 6


def test_no_compare_module_holds_this_references_own_vocabulary(join):
    """The exit condition's "no SUT-specific logic in the core", stated against the one reference
    this repository actually commits.

    Everything banned here is read out of `architecture-join.yaml` rather than typed, so the two
    documents cannot drift: the words the comparator must not know are exactly the words the join
    file exists to tell it.
    """
    offenders = {
        path.name: _reference_vocabulary_hits(path.read_text(encoding="utf-8"), join)
        for path in MODULE_PATHS
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}

    assert offenders == {}, (
        "the comparator computes with this reference's own vocabulary, which belongs in "
        f"reference/epb/contract/architecture-join.yaml: {offenders!r}"
    )


def test_the_vocabulary_scan_is_not_vacuous(join):
    """Two ways this guard could pass while looking at nothing, both closed.

    A derived ban set that came back empty would exonerate every module, and a literal extractor
    that returned nothing would do the same -- the second is the exact failure mode
    `test_m2da_acceptance.py` records for its own copy of this machinery.
    """
    exact, substring = _exact_and_substring_bans(join)
    # Eight collection tokens and two source tags; the reference id and the two document paths.
    # The committed exception list is empty (the join is total since the 2026-08 remediation), so
    # no exception id is in the real ban set -- that half is driven by the authored join below.
    assert len(exact) >= 10 and len(substring) >= 3
    assert join.coverage_exceptions == ()

    # The extractor really reads the real modules: `expected.py` computes with the join file's own
    # key names, none of which is reference-specific.
    literals = _executable_string_literals(
        (PACKAGE_DIR / "expected.py").read_text(encoding="utf-8")
    )
    assert "coverage_exceptions" in literals

    # And the scan really fires. Both halves of the ban, driven separately: a collection token
    # (exact) and an excepted `canonical_id` (substring) -- the latter over a join authored with
    # one exception, since the committed one has none.
    token = sorted(join.collections)[0]
    excepted = "architecture:arxml-graph-entity:component/extracted/Epb"
    excepting = expected_module.build_join_configuration(
        {
            "schema_version": "1",
            "reference_id": join.reference_id,
            "reference_version": join.reference_version,
            "capability_id": CAPABILITY,
            "fact_kind": join.fact_kind,
            "collections": dict(join.collections),
            "sources": dict(join.sources),
            "coverage_exceptions": [
                {"canonical_id": excepted, "reason": "authored for the vocabulary scan"}
            ],
        },
        capability_id=CAPABILITY,
    )
    _exact, with_exception = _exact_and_substring_bans(excepting)
    assert with_exception == substring | {excepted}
    planted = (
        '"""A module that knows which reference it was given."""\n'
        f'COLLECTIONS = {{{token!r}: "components"}}\n'
        f"SKIP = ({excepted!r},)\n"
    )
    assert _reference_vocabulary_hits(planted, excepting) == sorted({token, excepted})
    # Without the exception the id is still caught, through the reference id it contains: the
    # substring half is not carried by the exception list alone.
    assert _reference_vocabulary_hits(planted, join) == sorted({token, excepted})

    # A docstring saying the same words is *not* a hit -- that is the distinction the AST buys.
    explained = f'"""This module never consults {token} or {excepted}."""\nX = 1\n'
    assert _reference_vocabulary_hits(explained, excepting) == []


def test_no_compare_module_defines_a_reference_shaped_identifier(join):
    """The other half: a hard-coded table does not have to hold an EPB *string* to be EPB-specific.
    `_epb_sources`, `EPB_COLLECTIONS` and friends are caught here."""
    needle = join.reference_id.lower()
    offenders = {
        path.name: sorted(
            name
            for name in _identifiers(path.read_text(encoding="utf-8"))
            if needle in name.lower()
        )
        for path in MODULE_PATHS
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}

    assert offenders == {}
    # Non-vacuous: `_identifiers` really walks the modules, and it really would catch one.
    assert "build_join_configuration" in _identifiers(
        (PACKAGE_DIR / "expected.py").read_text(encoding="utf-8")
    )
    assert _identifiers(f"def {needle}_sources(): pass") == {f"{needle}_sources"}


# --------------------------------------------------------------------------
# `tools/harness/` stays unimported, across the whole package.
# --------------------------------------------------------------------------


def test_no_compare_module_imports_the_harness():
    """`tools/harness/expected.py` was read for mechanics and is deliberately not imported, on
    either side of a comparison.

    Tasks 3 and 4 each asserted this of their own module and Task 5 folded it into a longer list
    for its own; four of the package's files were outside all three, and no per-module test can
    cover a module that does not exist yet. This one is over the glob.
    """
    offenders = {
        path.name: sorted(
            name
            for name in _imported_names(path.read_text(encoding="utf-8"))
            if name.startswith("tools.harness")
        )
        for path in MODULE_PATHS
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}

    assert offenders == {}
    # Non-vacuous: the extractor reads both import forms, and the package really does import
    # something -- an extractor returning nothing would exonerate every module here.
    assert _imported_names("import tools.harness.arxml") == {"tools.harness.arxml"}
    assert _imported_names("from tools.harness import expected") == {
        "tools.harness",
        "tools.harness.expected",
    }
    assert any(
        name.startswith("tools.assessment")
        for name in _imported_names((PACKAGE_DIR / "oracle.py").read_text(encoding="utf-8"))
    )


# --------------------------------------------------------------------------
# Purity, over the package rather than per module.
# --------------------------------------------------------------------------


def _called_names(source: str) -> set:
    """Every call in `source`, as `name` or `receiver.attribute`.

    Both forms, because half of what this scan bans is a **builtin**: `open(...)` and `print(...)`
    are `ast.Name` calls with no import behind them, so the import scan beside this one is blind to
    them by construction. That is not hypothetical -- it is what the per-module copy of this test
    dropped while its docstring went on claiming to be the same scan.
    """
    tree = ast.parse(source)
    return {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    } | {
        f"{node.func.value.id}.{node.func.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
    }


def _dataclass_fields(source: str) -> dict:
    """Every dataclass in `source`, as class name -> its annotated field names.

    Over **every** dataclass rather than over the container alone: a severity smuggled into a leaf
    record is a judgement in the value just as much as one on the top-level type, and it is the half
    nobody looks at. The decorator is matched through `ast.dump` so that `@dataclass`,
    `@dataclass(frozen=True)` and `@dataclasses.dataclass` are all one case -- the two per-module
    copies of this guard detected them differently, which is a second way for one rule to become
    two.
    """
    fields = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        if not any("dataclass" in ast.dump(decorator) for decorator in node.decorator_list):
            continue
        fields[node.name] = {
            statement.target.id
            for statement in node.body
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
        }
    return fields


def test_no_compare_module_reads_a_clock_a_filesystem_or_a_policy():
    """The package's purity rule, stated once and scanned over the glob.

    Default-deny: a module is pure unless the two tables above declare what it does and why, so a
    module that lands tomorrow is covered the day it lands. Tasks 4 and 5 wrote this per module and
    `oracle.py` was covered by neither -- and the copy that was written second dropped the call half
    entirely, which is the half that can see `open` and `print`.
    """
    impure = {}
    for path in MODULE_PATHS:
        source = path.read_text(encoding="utf-8")
        imported = _imported_names(source)
        called = _called_names(source)
        found_imports = {name for name in IMPURE_IMPORTS if name in imported}
        found_calls = {name for name in IMPURE_CALLS if name in called}
        if found_imports or found_calls:
            impure[path.name] = (found_imports, found_calls)

    declared = {
        name: (
            IMPURE_IMPORTS_BY_MODULE.get(name, set()),
            IMPURE_CALLS_BY_MODULE.get(name, set()),
        )
        for name in set(IMPURE_IMPORTS_BY_MODULE) | set(IMPURE_CALLS_BY_MODULE)
    }
    assert impure == declared, (
        "a compare module reads a clock, a filesystem or a judgement source that "
        f"test_compare_package.py does not declare, or declares one it no longer reads: {impure!r}"
    )

    # And the two modules the whole package exists to keep pure really are in the scan.
    assert "diff.py" not in impure
    assert "consistency.py" not in impure


def test_the_purity_scan_is_not_vacuous():
    """Both halves really fire, and the call half really catches a builtin an import scan cannot."""
    assert _imported_names("import datetime") == {"datetime"}
    assert _called_names("open(path)\nprint(x)\ncandidate_module.read_projection(p)\n") == {
        "open",
        "print",
        "candidate_module.read_projection",
    }
    # The point of the call half, in one line: nothing is imported here, and two bans are broken.
    planted = "def f(path):\n    print(open(path).read())\n"
    assert _imported_names(planted) == set()
    assert {name for name in IMPURE_CALLS if name in _called_names(planted)} == {"open", "print"}

    # And the tables describe real modules rather than absent ones.
    scanned = {path.name for path in MODULE_PATHS}
    assert set(IMPURE_IMPORTS_BY_MODULE) <= scanned
    assert set(IMPURE_CALLS_BY_MODULE) <= scanned


# --------------------------------------------------------------------------
# No module below the oracle carries a judgement.
# --------------------------------------------------------------------------


def test_no_compare_module_carries_a_judgement_on_a_dataclass():
    """The boundary the plan draws instead of a committed schema, asserted over the package.

    One forbidden set. The two per-module copies of this had drifted to two sets of different sizes
    -- `finding`, `finding_status`, `outcome` and `acceptable` were checked in one module only, and
    `status` in the other -- so the same rule was four names weaker on one side of the package than
    on the other. Default-deny again: `oracle.py` is the module that judges and declares the one
    field that is a judgement.
    """
    judging = {}
    for path in MODULE_PATHS:
        found = {
            name: fields & JUDGEMENT_FIELDS
            for name, fields in _dataclass_fields(path.read_text(encoding="utf-8")).items()
            if fields & JUDGEMENT_FIELDS
        }
        if found:
            judging[path.name] = found

    assert judging == JUDGEMENT_FIELDS_BY_MODULE, (
        "a compare dataclass carries a judgement this package does not declare, or declares one it "
        f"no longer carries: {judging!r}"
    )


def test_the_judgement_scan_is_not_vacuous():
    """The loop above passes trivially over a package with no dataclasses at all.

    The counts are the two per-module guards' own minimums, kept rather than lost in the move: Task
    4 asserted four dataclasses in `diff.py` and Task 5 three in `consistency.py`.
    """
    per_module = {
        path.name: _dataclass_fields(path.read_text(encoding="utf-8")) for path in MODULE_PATHS
    }
    assert len(per_module["diff.py"]) >= 4
    assert len(per_module["consistency.py"]) >= 3
    assert sum(len(found) for found in per_module.values()) >= 18

    # It really would catch one, in any of the three decorator spellings.
    for decorator in ("@dataclass", "@dataclass(frozen=True)", "@dataclasses.dataclass"):
        planted = f"{decorator}\nclass Entry:\n    key: str\n    severity: str\n"
        assert _dataclass_fields(planted) == {"Entry": {"key", "severity"}}
    # And a plain class is not a dataclass, which is what makes the scan about the value type.
    assert _dataclass_fields("class Entry:\n    severity: str\n") == {}


# --------------------------------------------------------------------------
# `duplicate_entities` has one reader.
# --------------------------------------------------------------------------


def test_the_duplicate_entities_block_is_read_in_exactly_one_place():
    """One enumerator, asserted structurally rather than remembered.

    `duplicate_entities` is the one block of the candidate projection that four separate things ask
    about -- the difference (which files an unbound colliding key under `unexpected`), the
    ambiguous-reference rule, the identity-collision rule and the `duplicate-declaration` finding --
    and each of the four grew its own walk. The third was rewritten to merge by key, because that
    array's committed schema does not make its keys unique; the fourth was not, so for two groups
    naming one key the difference reported whichever collection came last in the array while the
    consistency check reported the union of both. Two statements about one key of one document,
    disagreeing, and one of them a function of the order a caller happened to build the mapping in.

    `diff.merge_duplicate_groups` is now that one walk and everything else reads it. This is what
    keeps a fifth from being written: the literal may appear in exactly one module, once.
    """
    reading_it = {
        path.name: _executable_string_literals(path.read_text(encoding="utf-8")).count(
            "duplicate_entities"
        )
        for path in MODULE_PATHS
    }
    reading_it = {name: count for name, count in reading_it.items() if count}

    assert reading_it == {"diff.py": 1}, (
        "`duplicate_entities` is read in more than one place; merge by key once in "
        f"`diff.merge_duplicate_groups` and read that: {reading_it!r}"
    )

    # Non-vacuous: the extractor really finds the literal, and really ignores prose about it.
    assert _executable_string_literals('x = candidate.get("duplicate_entities")') == [
        "duplicate_entities"
    ]
    assert _executable_string_literals('"""A block named duplicate_entities."""\nX = 1\n') == []


def _committed_yaml_paths() -> list[Path]:
    """Every committed `.yaml`/`.yml` under :data:`COMMITTED_YAML_ROOTS`, sorted."""
    found: set[Path] = set()
    for root in COMMITTED_YAML_ROOTS:
        for pattern in ("*.yaml", "*.yml"):
            found.update(root.rglob(pattern))
    return sorted(found)


def test_the_alias_refusal_costs_this_project_nothing():
    """`reading._AliasFreeLoader` refuses a YAML feature outright, so the price is stated here.

    A refusal is only the right shape if nothing legitimate uses the feature, and "nothing does" is
    a claim about the tree that has to be re-checked as the tree grows rather than asserted once in
    a docstring. So every committed YAML document under the reference material, the conformance
    fixtures and the catalog is parsed both ways and the two results compared: at the time of
    writing, 96 documents, all identical, not one of them carrying an anchor.

    Whole-value equality rather than "did not raise", because the two loaders differing *quietly* --
    an alias resolved to something else instead of refused -- is the failure this cannot afford: it
    would change what an assessment compares while every test still passed.
    """
    paths = _committed_yaml_paths()
    # Non-vacuous: the roots exist and hold documents. A typo'd path would otherwise scan nothing
    # and pass.
    assert len(paths) > 50, f"the committed-YAML scan found only {len(paths)} documents"

    differing = []
    for path in paths:
        text = path.read_bytes().decode("utf-8")
        with_aliases = yaml.safe_load(text)
        try:
            without = yaml.load(text, Loader=reading_module._AliasFreeLoader)
        except yaml.YAMLError as exc:
            differing.append(f"{path.relative_to(REPO_ROOT)}: refused ({exc})")
            continue
        if without != with_aliases:
            differing.append(f"{path.relative_to(REPO_ROOT)}: parsed to a different value")

    assert differing == [], (
        "a committed YAML document uses an anchor, so refusing aliases is no longer free: "
        + "; ".join(differing)
    )


def test_the_alias_refusal_is_not_vacuous():
    """The loader really refuses, really refuses *as a `YAMLError`*, and really is fast about it.

    Each clause is load-bearing. A loader that refused nothing would leave the test above passing on
    96 documents and the bomb unbounded. A refusal that were not a `yaml.YAMLError` would escape
    all four readers' `except` tuples as exit 3 and a traceback rather than an exit-1 named refusal
    -- which is precisely the mistake `RecursionError` made and the reason it had to be named. And
    the refusal has to happen at the *parse*: the point is not to report the bomb, it is not to walk
    it.
    """
    with pytest.raises(yaml.constructor.ConstructorError) as raised:
        yaml.load(_compare_doubles.ALIAS_FAN_OUT_BOMB, Loader=reading_module._AliasFreeLoader)

    assert isinstance(raised.value, yaml.YAMLError)
    assert "alias" in str(raised.value)
    # The stock safe loader accepts the same bytes -- which is what makes this a difference the
    # loader makes rather than a document PyYAML would have rejected anyway.
    assert yaml.safe_load(_compare_doubles.ALIAS_FAN_OUT_BOMB) is not None
