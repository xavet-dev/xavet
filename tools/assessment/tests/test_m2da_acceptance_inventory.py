"""M2Da acceptance suite: the dependency and scope-creep guards over `workbench/` and `arxml/`, the
packaging exact-inventory (16 schemas, 30 modules, 25 fixtures unchanged, 8 catalogs unchanged), and
the delta sets later milestones declared. `test_m2da_acceptance.py` holds the rest of the suite.

**Reshaped by M2Db-1 Task 1.** M2Da's exact counts and exact sets were correct for M2Da and wrong as
permanent fixtures: M2Db-1 legitimately adds `workbench/protocol/`, its schemas and fixtures, and
the stdlib imports a stdio server needs. Each exact pin below became **"M2Da's surface is still
fully present" plus an exact, separately declared delta** --
`_wheel_inventory.EXPECTED_PROTOCOL_MODULES`, `EXPECTED_PROTOCOL_PACKAGE_MARKERS`,
`EXPECTED_PROTOCOL_SCHEMAS`, `EXPECTED_PROTOCOL_FIXTURES` and `_EXPECTED_PROTOCOL_IMPORT_ROOTS`
here. That is *stronger* than the count it replaces: it names what must remain rather than merely
counting it, and nothing new lands without being declared in the same commit. The one guard
genuinely narrowed is the out-of-scope-token scan, which no longer bans `stdio`/`jsonrpc` inside
`workbench/protocol/` -- the package whose entire job is the stdio protocol. Everything on
`_ALWAYS_OUT_OF_SCOPE_TOKENS` stays banned there too, and every other guard in this file still reads
the protocol package along with the rest of `workbench/`.

**Reshaped again by M3B-1a Task 1**, for a third package: `tools/assessment/arxml/`, the
official-schema validator. Two things changed.

*Scope.* `arxml/` is outside `workbench/`, so M2Da's guards never read it at all -- a package can
only be confined by a guard that looks at it. `_guarded_module_sources()` is now what the guards
scan, and `test_the_guard_actually_covers_every_workbench_module` measures its delta against **two**
declared surfaces rather than one.

*Layering.* With three packages, "the full list minus the protocol's three tokens, outside the
protocol package" stops being expressible as a single narrowing. `_LAYER_TOKEN_EXEMPTIONS` states
which prefix relaxes which vocabulary in one table: `stdio`/`jsonrpc` inside `protocol/` only,
`xsd`/`xmlschema` inside `arxml/` only, and `_ALWAYS_OUT_OF_SCOPE_TOKENS` -- which M3B-1a extended
with M3B-1b's and M3B-2's vocabulary -- relaxed nowhere, since it is not in the table at all.

Both delta sets (`EXPECTED_ARXML_MODULES`, `EXPECTED_ARXML_PACKAGE_MARKERS`,
`EXPECTED_ARXML_SCHEMAS`, `EXPECTED_ARXML_FIXTURES` and `_EXPECTED_ARXML_IMPORT_ROOTS`) start
**empty**: that task reshapes guards and adds no arxml file, which is precisely the state in which a
subset-plus-delta guard is indistinguishable from one that checks nothing -- hence the non-vacuity
tests that drive synthetic arxml violations through every converted predicate.

Each converted guard is expressed as a small pure predicate (`_module_inventory_violations`,
`_import_root_violations`, `_out_of_scope_token_hits`, `_node_scaffolding_violations`, ...) so the
real assertion and a **non-vacuity** test driving synthetic violations through the same code can
coexist. Without those, a subset-plus-delta guard is indistinguishable from a guard that checks
nothing -- most obviously while its delta set is still empty, which every one of them was at Task 1,
and no less so afterwards, when the delta has grown to match whatever is on disk.
"""

from __future__ import annotations

import ast
import inspect
import re
import subprocess
from pathlib import PurePosixPath
from typing import Iterable

from tools.assessment.tests import _wheel_inventory, test_schema_conventions
from tools.assessment.tests._module_scans import (
    _PUBLIC_SERVICE_FUNCTIONS,
    ARXML_DIR,
    ASSESSMENT_DIR,
    M2DA_WORKBENCH_MODULES,
    WORKBENCH_DIR,
    _executable_string_literals,
    _guarded_module_sources,
    _identifiers,
    _module_sources,
)
from tools.assessment.workbench import (
    checkpoint_records,
    checkpoint_rules,
    checkpoint_service,
    checkpoint_view_service,
    declaration_service,
    evidence_service,
    gate_service,
    input_checkpoint_service,
    participant_service,
    resolution_service,
    session_close_checks,
    session_close_service,
    session_diagnostics,
    session_inspection,
    session_repair_service,
    session_service,
    session_view_service,
    trial_records,
    trial_service,
)

#: Everything under `workbench/protocol/` is M2Db-1's stdio server. It is inside `workbench/`, so
#: every guard in this file still reads it -- except the out-of-scope-token scan, which cannot
#: sensibly ban `stdio` from the stdio implementation.
PROTOCOL_PACKAGE_PREFIX = "tools/assessment/workbench/protocol/"

#: Everything under `arxml/` is M3B-1a's official-schema validator. It is *not* inside `workbench/`,
#: so M2Da's guards did not reach it at all; Task 1 of that plan extends them to it, which is the
#: only way `xmlschema` and the `xsd` vocabulary can be confined to it rather than merely unmentioned.
ARXML_PACKAGE_PREFIX = "tools/assessment/arxml/"

#: The command package. Named here because M3B-1a Task 6 adds a command module to it that is
#: declared in an arxml delta set, and the two guards that read that set have to agree on where its
#: members live.
CLI_PACKAGE_PREFIX = "tools/assessment/workbench/cli/"


def _violations(**candidates: Iterable[str]) -> dict[str, list[str]]:
    """Collapse named violation buckets into a dict holding only the non-empty ones.

    Every converted guard reports through this, so its real assertion is the same `== {}` in every
    case and its failure message names *which* way the guard was broken -- an undeclared module reads
    differently from a deleted one, and a subset-plus-delta guard that reported only "not equal"
    would be markedly worse than the exact comparison it replaced.
    """
    return {name: sorted(values) for name, values in candidates.items() if values}


def _non_protocol_module_sources() -> dict[str, str]:
    """`_module_sources()` minus the M2Db-1 protocol package -- the scope of the out-of-scope-token
    guard, and of nothing else in this file."""
    return {
        path: source
        for path, source in _module_sources().items()
        if not path.startswith(PROTOCOL_PACKAGE_PREFIX)
    }


# --------------------------------------------------------------------------
# "`argparse`, one dependency" and "no VS Code / stdio-protocol / VSIX / Workspace-Trust /
# Remote-SSH / AI scope creep" -- the plan's Overview #4 and its "Out of scope (do not expand into
# this plan)" list, made executable. M2Db and M2Dc are the milestones that add a protocol and an
# extension; the guard is what keeps a well-meaning "while I'm here" out of M2Da.
# --------------------------------------------------------------------------


#: Every top-level package `workbench/` imports, named exactly rather than filtered against
#: `sys.stdlib_module_names`, which would let a new standard module such as `http` pass. Only two
#: are not standard library: `tools`, the repo's own package, and `yaml`, which M1/M2 already depend
#: on. Notably absent is any CLI framework -- Overview #4's "`argparse`, one dependency" is what this
#: pins -- and any RPC, HTTP or subprocess machinery.
_EXPECTED_IMPORT_ROOTS = frozenset(
    {
        "__future__",
        "argparse",
        "base64",
        "binascii",
        "contextlib",
        "copy",
        "dataclasses",
        "datetime",
        "hashlib",
        "json",
        # `errors.json_tree_defect` uses `math.isfinite` to reject the `NaN`/`Infinity` that
        # `json.dumps` emits by default and no strict JSON reader accepts.
        "math",
        "os",
        "pathlib",
        "re",
        "shutil",
        "socket",
        "sys",
        "tempfile",
        "time",
        "tools",
        "traceback",
        "types",
        "typing",
        "uuid",
        "yaml",
    }
)

#: The two of those that are not standard library.
_ALLOWED_NON_STDLIB_IMPORT_ROOTS = frozenset({"tools", "yaml"})

#: The roots M2Db-1's protocol package adds on top of `_EXPECTED_IMPORT_ROOTS` -- an explicit,
#: reviewed list, not an open door. Created empty at Task 1; each task that needed a root declared it
#: in the same commit as the module that imports it, which is how the set below was filled.
#: A third-party root appearing here still has to survive
#: `test_the_workbench_declared_no_new_runtime_dependency`, which is why `jsonschema` may be here and
#: a new dependency may not: it is one of the four M1/M2 already declared in `pyproject.toml`.
#:
#: Task 5 declared both of these, for `session.py`:
#:
#: * `importlib` -- `resources` reads the protocol schemas as **package data**, so they are found
#:   wherever the package really lives, source tree or installed wheel alike; `metadata` reads the
#:   distribution's own version, which is what `server_version` reports rather than a constant
#:   restated in the source.
#: * `jsonschema` -- the frozen envelope and per-method params schemas do the validating. A
#:   hand-written reimplementation of them would be a second statement of the contract, free to drift
#:   from the one the TypeScript client is written against.
#:
#: Task 7 declared one more, for `server.py`:
#:
#: * `signal` -- `SIGTERM`/`SIGINT` must end a session promptly *and* without leaving a partial
#:   frame on the wire, and neither half is expressible without installing a handler: PEP 475
#:   resumes the interrupted `read()` a flag-setting handler would return to, and a handler that
#:   raised unconditionally could raise between the bytes of a frame and its flush.
#:
#: `io` was named as a likely third in the plan's task 7 file list and is deliberately **not** here:
#: nothing in `server.py` imports it. The binary streams are reached as `sys.stdin.buffer`/
#: `sys.stdout.buffer` and typed through `typing.BinaryIO`, and a declared root nothing imports is a
#: violation of this very guard.
_EXPECTED_PROTOCOL_IMPORT_ROOTS: frozenset[str] = frozenset({"importlib", "jsonschema", "signal"})

#: The roots M3B-1a's `arxml/` package adds, declared exactly as the protocol's are: created empty at
#: that plan's Task 1, and grown in the same commit as the module that imports the root.
#:
#: Task 2 declared one, for `loading.py`:
#:
#: * `xml` -- `xml.parsers.expat` is driven directly, and `xml.etree.ElementTree.Element` is the tree
#:   it builds. Directly rather than through `ElementTree.parse` because the hardening *is* the
#:   handler set: the limits have to refuse at the element, the entity declaration and the doctype
#:   that breach them, which is strictly before the tree `ElementTree` would hand back exists. It is
#:   also the only way to obtain a line and column per element, which every later finding is
#:   addressed by and which an `ElementTree` node does not carry.
#:
#: Task 3 declared **none**, which is the interesting part. `schema_source.py` needs `os`, `re`,
#: `pathlib`, `dataclasses` and `typing`, all of them already in the baseline above, and it
#: deliberately imports no validator at all: the import closure is walked here, over
#: `schemaLocation` attributes read through `loading.py`, rather than delegated to `xmlschema`. The
#: closure is what the *record* pins, so it must be resolved identically whether or not the optional
#: extra is installed -- most of all in the `validator-unavailable` case, whose schema block the
#: record still has to carry.
#:
#: Task 4 declared `xmlschema`, and it is the one entry here that is **not** a core dependency: it
#: arrives as the `xsd` optional extra (`pyproject.toml`, added in task 3), so
#: `test_the_workbench_declared_no_new_runtime_dependency` (which reads `[project] dependencies`)
#: keeps passing unchanged. `tools.assessment.arxml` stays importable without it because the import
#: sits inside `schema_validation.default_validator_factory` rather than at module level -- a
#: distinction this guard cannot see (it walks every import, function-local ones included) and which
#: `test_arxml_schema_validation_real.py` therefore asserts separately.
#:
#: The second review round added `warnings`, and it is a *policy* import rather than a convenience:
#: `xmlschema` speaks through `warnings.warn` as well as through errors, Python prints that straight
#: to stderr without passing through any code this project wrote, and several of those messages
#: interpolate the licensed schema's own declarations. `schema_validation` therefore runs both places
#: the library is allowed to execute inside a `warnings.catch_warnings()` boundary.
#:
#: The third review round added `logging`, for the same policy and in the same boundary: `xmlschema`
#: owns a `logging.getLogger("xmlschema")`, and in a process that configured no logging -- every run
#: of this CLI -- `logging.lastResort` writes its WARNING and above straight to stderr, past
#: everything this project wrote, exactly as `warnings.warn` does. `_validator_warnings_silenced`
#: therefore gives that logger a `NullHandler` and turns propagation off for the duration. Nothing in
#: 4.2.0 logs schema text on the build or validate path, so this closes a channel rather than a leak
#: -- which is the point: the leak's absence is a fact about the installed release, not a property
#: this package can assert.
#:
#: The fourth review round added `stat`, and it is a hardening import: `loading.py` refuses anything
#: that is not a regular file *before* it opens it, because `os.stat().st_size` is `0` for a FIFO, a
#: character device, a socket and a directory alike -- so every size-based limit in that module
#: passes them through, and then `open()` on a FIFO with no writer blocks forever and a read of
#: `/dev/zero` never reaches EOF. `stat.S_ISREG` is the check; there is no size at which either
#: could be refused, so the file *type* had to become the question.
#:
#: The fifth review round added `threading`, and it is the same policy import as `warnings` and
#: `logging` rather than a step toward concurrency in this project: everything the suppression
#: boundary adjusts is *process* state -- `warnings.filters` is a module-level list and the
#: `xmlschema` logger is one shared object -- so two threads entering it would interleave their
#: save-and-restore pairs and one of them would restore `propagate` while the other was still
#: iterating a document. `schema_validation` therefore serializes the boundary on a module-level
#: `RLock` (reentrant because it genuinely nests: the factory call wraps the schema build). Nothing
#: under `tools/assessment/` starts a thread, which is a fact about this repository's callers and
#: not a property the module can assert -- and the no-leak rule is the reason M3B-1a exists.
#:
#: `codecs` answers one question for `loading`: which encoding does the name that a document declares
#: mean? Python's registry knows every spelling, and a list of them here would be a second one.
_EXPECTED_ARXML_IMPORT_ROOTS: frozenset[str] = frozenset(
    {"codecs", "logging", "stat", "threading", "warnings", "xml", "xmlschema"}
)

#: Concepts belonging to later milestones that stay banned **everywhere the guards reach -- every
#: module under `workbench/` and `arxml/`, the protocol package included** -- matched
#: case-insensitively against executable string literals and defined/used identifiers.
#: `vsix`/`vscode` are M2Dc packaging and M2Db-2's extension; trust/restricted/remote-ssh are M2Dc;
#: `llm`/`anthropic`/`openai` are M2E. In particular `vscode` is banned inside `protocol/` on purpose
#: -- the protocol layer is an editor-agnostic wire contract, and its headless-client counterpart is
#: guarded the same way on the TypeScript side.
#:
#: M3B-1a Task 1 added five: `normalized_graph`, `semantic_projection`, `semantic_diff`,
#: `expected_projection` and `unexpected_entity` are **M3B-1b and M3B-2** vocabulary. M3B-1a
#: validates a document against a schema and concludes nothing about what it means, so the guard is
#: what stopped that plan from quietly starting to read an ARXML into a graph or to judge one against
#: an expected projection -- the two pieces of work deliberately split out of it.
#:
#: M3B-1b Task 3 moved the first two of those five out of this list and into `_M3B1B_LAYER_TOKENS`,
#: relaxed inside `tools/assessment/arxml/` only -- the same treatment `xsd`/`xmlschema` got when
#: M3B-1a made them legitimate somewhere. Reading an ARXML into a normalized graph and projecting it
#: is now what that package is *for*, so banning the words there would be banning the milestone; they
#: stay banned in every other guarded module, which is the half of the guard that still means
#: something. The remaining three are M3B-2's comparison and stay on the always list, which is what
#: makes "no M3B-2 capability leaked in" an assertion rather than an intention.
_ALWAYS_OUT_OF_SCOPE_TOKENS = (
    "vscode",
    "vsix",
    "workspace_trust",
    "restricted_mode",
    "remote_ssh",
    "anthropic",
    "openai",
    "llm",
    "semantic_diff",
    "expected_projection",
    "unexpected_entity",
)

#: M2Db-1's own protocol vocabulary. Out of scope for the application-service layer, and exactly the
#: three tokens M2Db-1 Task 1 had to relax inside `workbench/protocol/` -- banning them there would
#: be banning the milestone.
_PROTOCOL_LAYER_TOKENS = ("jsonrpc", "json_rpc", "stdio")

#: M3B-1a's own vocabulary, relaxed only inside `tools/assessment/arxml/`. `xsd` and `xmlschema` name
#: the licensed schema language and the optional validator library: legitimate inside the validator,
#: and a leak everywhere else. The confinement is the point -- an `xmlschema` import from a workbench
#: service would make a core install's behaviour depend on an optional extra, and an `.xsd` path
#: reached from anywhere but the validator is the licensing rule eroding.
#:
#: M3B-1b's own two words, added by its Task 3 and relaxed in exactly the same package for exactly
#: the same reason. `normalized_graph` and `semantic_projection` name what `arxml/canonical.py` and
#: `arxml/candidate.py` compute; anywhere else they are a workbench service or a protocol handler
#: starting to model an ARXML, which is the leak this guard exists to catch. They are deliberately
#: *not* joined by M3B-2's three: producing a graph is not judging it, and the always list is where
#: that distinction is enforced.
_M3B1B_LAYER_TOKENS = ("normalized_graph", "semantic_projection")

_ARXML_LAYER_TOKENS = ("xsd", "xmlschema") + _M3B1B_LAYER_TOKENS

#: One module may spell one **field name** that contains a banned token, and the token stays banned in
#: it. `unexpected_entity_policy` is the bound test case's frozen field, and M3C's
#: `comparison_service` copies it into the policy it hands the comparator: it carries the value and
#: judges no entity by it. Keyed by exact path and exact spelling, so the always list is relaxed for
#: no layer.
_FROZEN_FIELD_SPELLINGS = {
    "tools/assessment/workbench/comparison_service.py": ("unexpected_entity_policy",),
}

#: Which package prefix relaxes which layer vocabulary, in one table rather than as a chain of
#: special cases. Every token not exempted for a file is banned in it.
_LAYER_TOKEN_EXEMPTIONS = (
    (PROTOCOL_PACKAGE_PREFIX, _PROTOCOL_LAYER_TOKENS),
    (ARXML_PACKAGE_PREFIX, _ARXML_LAYER_TOKENS),
)

#: The full list, over every guarded module in no layer's own package. Derived rather than restated,
#: so the narrower lists above cannot drift out of it: each relaxation is a difference of exactly one
#: declared tuple by construction rather than by a reader's arithmetic.
_OUT_OF_SCOPE_TOKENS = _ALWAYS_OUT_OF_SCOPE_TOKENS + _PROTOCOL_LAYER_TOKENS + _ARXML_LAYER_TOKENS


def _imported_roots(source: str) -> set[str]:
    """The top-level package of every import in `source`, including function-local ones."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".", 1)[0])
    return roots


def _import_root_violations(
    roots: Iterable[str], baseline: Iterable[str], declared_delta: Iterable[str]
) -> dict[str, list[str]]:
    """The subset-plus-delta form of M2Da's exact `roots == _EXPECTED_IMPORT_ROOTS`.

    All three buckets matter. A missing baseline root means M2Da's surface shrank without anyone
    saying so; an undeclared root is the scope creep the original guard existed to catch; a declared
    root nothing imports is a delta set drifting into a wish list.
    """
    roots, baseline, declared_delta = set(roots), set(baseline), set(declared_delta)
    return _violations(
        missing_baseline_roots=baseline - roots,
        undeclared_roots=roots - baseline - declared_delta,
        declared_but_unused_roots=declared_delta - roots,
    )


def test_the_workbench_imports_argparse_and_no_third_party_beyond_the_repos_own_stack():
    """ "One dependency": a CLI framework, an RPC library or an HTTP client would each be a
    dependency this plan did not take, and each is the first step of a scope this plan excluded.

    M2Db-1 Task 1: the protocol server needs stdlib roots M2Da never imported, so the exact set
    became M2Da's set plus `_EXPECTED_PROTOCOL_IMPORT_ROOTS` -- itself an exact, reviewed list.

    M3B-1a Task 1 widened the *scan* to `arxml/` and added a second declared delta beside it. Both
    matter: without the wider scan the validator could import anything at all unobserved, and without
    a separate delta set `xmlschema` would end up indistinguishable from a root the workbench needs.
    """
    roots = set().union(*(_imported_roots(source) for source in _guarded_module_sources().values()))

    assert (
        _import_root_violations(
            roots,
            _EXPECTED_IMPORT_ROOTS,
            _EXPECTED_PROTOCOL_IMPORT_ROOTS | _EXPECTED_ARXML_IMPORT_ROOTS,
        )
        == {}
    )
    # Non-vacuous: the walk really did see the imports, and `argparse` really is the parser the CLI
    # is built on.
    assert {"tools", "yaml", "argparse"} <= roots


def test_the_import_root_guard_still_rejects_an_undeclared_root():
    """Non-vacuity for the conversion above: the real assertion alone cannot distinguish a working
    guard from one that stopped looking, since a guard that reported nothing would satisfy it
    exactly as well as a guard that found nothing."""
    with_socket_server = set(_EXPECTED_IMPORT_ROOTS) | {"socketserver"}

    assert _import_root_violations(with_socket_server, _EXPECTED_IMPORT_ROOTS, frozenset()) == {
        "undeclared_roots": ["socketserver"]
    }
    # Declaring it in the delta set -- in the same commit as the module importing it -- is what
    # clears the violation. Nothing else does.
    assert (
        _import_root_violations(with_socket_server, _EXPECTED_IMPORT_ROOTS, {"socketserver"}) == {}
    )
    # And M2Da's own roots cannot quietly disappear behind the relaxation.
    assert _import_root_violations(
        set(_EXPECTED_IMPORT_ROOTS) - {"argparse"}, _EXPECTED_IMPORT_ROOTS, frozenset()
    ) == {"missing_baseline_roots": ["argparse"]}
    # A delta entry nothing imports is a violation too, so the set cannot be pre-loaded.
    assert _import_root_violations(_EXPECTED_IMPORT_ROOTS, _EXPECTED_IMPORT_ROOTS, {"signal"}) == {
        "declared_but_unused_roots": ["signal"]
    }


def test_the_workbench_declared_no_new_runtime_dependency():
    """The other half of "one dependency": `yaml` is the only third-party import above, and it was
    already declared before M2Da. A new import root would have to be added to
    `_EXPECTED_IMPORT_ROOTS` *and* declared here -- neither happens by accident."""
    pyproject = (ASSESSMENT_DIR.parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r"^dependencies\s*=\s*\[(.*?)\]", pyproject, re.MULTILINE | re.DOTALL)

    assert declared is not None
    names = {
        match.group(1).lower() for match in re.finditer(r'"([A-Za-z0-9._-]+)', declared.group(1))
    }
    # The four M1/M2 already declared -- PyYAML and the jsonschema stack. M2Da added none.
    assert names == {"pyyaml", "jsonschema", "referencing", "rfc3339-validator"}, names
    assert _ALLOWED_NON_STDLIB_IMPORT_ROOTS == {"tools", "yaml"}


def _out_of_scope_token_hits(
    sources: dict[str, str], tokens: Iterable[str]
) -> dict[str, list[str]]:
    """Which of `tokens` each source in `sources` reaches for, in executable code only.

    AST-based like the reference-neutrality checks of `test_m2da_acceptance.py`, for the same
    reason: the module docstrings legitimately explain what M2Db and M2Dc add.
    """
    hits: dict[str, list[str]] = {}
    for path, source in sources.items():
        literals = [literal.lower() for literal in _executable_string_literals(source)]
        names = [name.lower() for name in _identifiers(source)]
        for field in _FROZEN_FIELD_SPELLINGS.get(path, ()):
            literals = [literal.replace(field, "") for literal in literals]
            names = [name for name in names if name != field]
        found = sorted(
            {
                token
                for token in tokens
                if any(token in literal for literal in literals)
                or any(token in name for name in names)
            }
        )
        if found:
            hits[path] = found
    return hits


def _banned_tokens_for(path: str) -> tuple[str, ...]:
    """The out-of-scope tokens `path` is judged against: the full list minus whatever its own
    package's layer exemption relaxes.

    Derived from `_LAYER_TOKEN_EXEMPTIONS` rather than restated, so a layer cannot acquire a wider
    relaxation than the one tuple it declared, and `_ALWAYS_OUT_OF_SCOPE_TOKENS` cannot be relaxed by
    any layer at all -- it is not in the exemption table, so subtracting from the full list can never
    remove one of its members.
    """
    exempt = {
        token
        for prefix, tokens in _LAYER_TOKEN_EXEMPTIONS
        if path.startswith(prefix)
        for token in tokens
    }
    return tuple(token for token in _OUT_OF_SCOPE_TOKENS if token not in exempt)


def _layer_token_hits(sources: dict[str, str]) -> dict[str, list[str]]:
    """`_out_of_scope_token_hits`, applied per file against that file's own banned set.

    One guard over three layers, rather than one guard per layer with a hand-maintained exclusion
    list each: a fourth package added later is judged against the full list by default, which is the
    safe direction to fail in.
    """
    hits: dict[str, list[str]] = {}
    for path, source in sources.items():
        hits.update(_out_of_scope_token_hits({path: source}, _banned_tokens_for(path)))
    return hits


def test_no_guarded_module_reaches_beyond_its_own_layers_vocabulary():
    """The layered form of the two scans below, over **every** module the guards cover -- including
    `arxml/`, which is outside `workbench/` and which M2Da's guards therefore never read.

    M3B-1a Task 1 introduced it because a third package makes "the full list, minus the protocol's
    three tokens, outside the protocol package" no longer expressible as one narrowing: `xsd` and
    `xmlschema` belong in `arxml/` and nowhere else, and the protocol's tokens belong in `protocol/`
    and nowhere else -- including `arxml/`.
    """
    offenders = _layer_token_hits(_guarded_module_sources())

    assert offenders == {}, (
        f"found out-of-layer concept(s) in executable code: {offenders!r} -- each package is "
        "judged against the full out-of-scope list minus its own declared layer vocabulary"
    )
    # Non-vacuous: the scan really did read the modules it claims to cover.
    assert M2DA_WORKBENCH_MODULES <= set(_guarded_module_sources())


def test_no_workbench_module_outside_the_protocol_package_reaches_into_a_later_milestones_scope():
    """The out-of-scope list as a guard, over the M2Da application-service layer.

    M2Db-1 Task 1 narrowed the *scope* of this scan, not its list: `workbench/protocol/` implements
    the stdio protocol, so banning `stdio` there would be banning the milestone. Everything else
    under `workbench/` is still judged against the full list -- the application services must not
    grow protocol awareness just because a protocol package now exists beside them.
    """
    non_protocol = _non_protocol_module_sources()
    offenders = _out_of_scope_token_hits(non_protocol, _OUT_OF_SCOPE_TOKENS)

    assert offenders == {}, (
        f"found later-milestone concept(s) in executable workbench code: {offenders!r} -- the "
        "stdio protocol, the VS Code extension, VSIX packaging, Workspace Trust, Remote SSH and AI "
        "are M2Db/M2Dc/M2E, explicitly out of the application-service layer's scope"
    )
    # The narrowing removed the protocol package and nothing else: every M2Da module is still read.
    assert M2DA_WORKBENCH_MODULES <= set(non_protocol)


def test_no_workbench_module_including_the_protocol_package_reaches_into_m2db2_or_later_scope():
    """The half of the list that no milestone in this plan may touch, scanned over **every**
    workbench module, protocol package included. The protocol is an editor-agnostic wire contract:
    a `vscode` identifier inside it would be M2Db-2 leaking into M2Db-1's frozen surface.

    M3B-1a Task 1 extended it to `arxml/` and added M3B-1b/M3B-2's vocabulary to the list, so the
    same assertion now also says: this plan validates a document and concludes nothing about what it
    means -- no normalized graph, no semantic projection, no comparison.
    """
    offenders = _out_of_scope_token_hits(_guarded_module_sources(), _ALWAYS_OUT_OF_SCOPE_TOKENS)

    assert offenders == {}, (
        f"found later-milestone concept(s) in executable workbench code: {offenders!r} -- these "
        "stay banned everywhere under workbench/, the protocol package included"
    )


def test_the_out_of_scope_token_guard_still_rejects_a_protocol_token_outside_the_protocol_package():
    """Non-vacuity for the narrowing: exactly `stdio`/`jsonrpc`/`json_rpc` were relaxed, exactly
    inside `workbench/protocol/`, and nothing else moved."""
    service_module = "tools/assessment/workbench/workspace.py"
    protocol_module = f"{PROTOCOL_PACKAGE_PREFIX}server.py"

    # Still rejected where it always was.
    assert _out_of_scope_token_hits(
        {service_module: "stdio_mode = 'stdio'\n"}, _OUT_OF_SCOPE_TOKENS
    ) == {service_module: ["stdio"]}
    # Allowed inside the protocol package -- which is the whole point of the narrowing.
    stdio_in_protocol = {protocol_module: "stdio_loop = 1\n"}
    assert _out_of_scope_token_hits(stdio_in_protocol, _OUT_OF_SCOPE_TOKENS) == {
        protocol_module: ["stdio"]
    }
    assert _out_of_scope_token_hits(stdio_in_protocol, _ALWAYS_OUT_OF_SCOPE_TOKENS) == {}
    # But `vscode` is not: the relaxation is three tokens wide, not a blanket exemption.
    assert _out_of_scope_token_hits(
        {protocol_module: "vscode_channel = 1\n"}, _ALWAYS_OUT_OF_SCOPE_TOKENS
    ) == {protocol_module: ["vscode"]}
    # And the filter that decides which files are exempt keys on the package path, not on a name.
    assert protocol_module.startswith(PROTOCOL_PACKAGE_PREFIX)
    assert not service_module.startswith(PROTOCOL_PACKAGE_PREFIX)


#: Node/VS Code scaffolding, by exact filename and by suffix. Tracked copies are confined to
#: `clients/vscode/`; `.vsix` build artifacts are banned repo-wide in every milestone.
#:
#: The rule itself lives in `_wheel_inventory.py`, beside `EXPECTED_CONSOLE_SCRIPTS` and for the
#: same reason: M2Db-2's acceptance suite asserts it from the other end (nothing entered the wheel),
#: and two copies let a stray file be a violation in one suite and clean in the other -- which is
#: what had already happened to the suffix set.
_node_scaffolding_violations = _wheel_inventory.node_artifact_violations


def test_node_scaffolding_is_confined_to_the_vscode_client(wheel_names):
    """M2Da's "no VS Code scaffolding anywhere", converted for M2Db-1, which legitimately creates
    `clients/vscode/`: the scaffolding may exist, but only there, and it may never reach the wheel.

    `git ls-files`, not a filesystem walk: the guard judges *the repository*, not whatever a
    developer's working directory happens to contain. A walk fails on an untracked scratch file, an
    editor artifact, `node_modules/` or a nested tool checkout -- spurious red whose usual cure is
    weakening the guard rather than debugging it.
    """
    repo_root = ASSESSMENT_DIR.parent.parent
    listing = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z"],
        capture_output=True,
        check=True,
        text=True,
    )
    tracked = [name for name in listing.stdout.split("\0") if name]

    assert _node_scaffolding_violations(tracked) == {}
    # Non-vacuous: the listing really did enumerate the repository's files.
    assert "pyproject.toml" in set(tracked)
    # The Python distribution carries none of it, however the globs are written.
    assert _node_scaffolding_violations(wheel_names) == {}


def test_the_node_scaffolding_guard_still_rejects_scaffolding_outside_the_client():
    """Non-vacuity: the conversion relaxed *where* Node scaffolding may live, not *whether* it is
    checked, and it relaxed nothing at all for `.vsix`."""
    assert _node_scaffolding_violations(["package.json"]) == {
        "misplaced_node_scaffolding": ["package.json"]
    }
    assert _node_scaffolding_violations(["tools/assessment/workbench/protocol/framing.ts"]) == {
        "misplaced_node_scaffolding": ["tools/assessment/workbench/protocol/framing.ts"]
    }
    # The one permitted location, for every scaffolding kind M2Db-1 actually adds there.
    assert (
        _node_scaffolding_violations(
            [
                "clients/vscode/package.json",
                "clients/vscode/package-lock.json",
                "clients/vscode/tsconfig.json",
                "clients/vscode/.vscodeignore",
                "clients/vscode/src/protocol/framing.ts",
            ]
        )
        == {}
    )
    # `.vsix` is M2Dc packaging and stays banned everywhere -- `clients/vscode/` included.
    assert _node_scaffolding_violations(["clients/vscode/xavet.vsix"]) == {
        "tracked_vsix_artifacts": ["clients/vscode/xavet.vsix"]
    }


# --------------------------------------------------------------------------
# "packaging exact-inventory (16 schemas, 30 modules, 25 fixtures unchanged, 8 catalogs unchanged)"
# -- as reshaped by M2Db-1 Task 1: the schema, fixture and catalog inventories stay exactly where
# M2Da left them (the protocol's own artifacts are declared in separate delta sets, and asserted
# disjoint from these), while the module inventory becomes "M2Da's thirty plus exactly
# `EXPECTED_PROTOCOL_MODULES`".
# --------------------------------------------------------------------------


#: The four schemas M2Da adds, all in the repo's existing assessment `$id` namespace --
#: `tag:tarandevich.org,2026:xavet:assessment:` since the XAVET rename (plan decision D4)
#: (Key design decision #1 -- a separate workbench namespace would fail
#: `test_schema_conventions.py` on contact).
M2DA_EXPECTED_SCHEMA_FILES = {
    "assessment-workspace.schema.json",
    "audit-event.schema.json",
    "freeze-record.schema.json",
    "review-record.schema.json",
}

#: The fifteen modules M2Da adds: nine application-service modules plus six under `cli/`.
M2DA_REQUIRED_MODULES = {
    "tools/assessment/workbench/errors.py",
    "tools/assessment/workbench/workspace.py",
    "tools/assessment/workbench/storage.py",
    "tools/assessment/workbench/audit.py",
    "tools/assessment/workbench/commit.py",
    "tools/assessment/workbench/lock.py",
    "tools/assessment/workbench/intake_service.py",
    "tools/assessment/workbench/scope_service.py",
    "tools/assessment/workbench/plan_service.py",
    "tools/assessment/workbench/cli/main.py",
    "tools/assessment/workbench/cli/_output.py",
    "tools/assessment/workbench/cli/workspace_commands.py",
    "tools/assessment/workbench/cli/intake_commands.py",
    "tools/assessment/workbench/cli/scope_commands.py",
    "tools/assessment/workbench/cli/plan_commands.py",
}


def test_packaging_inventory_literals_reflect_m2da_additions():
    """M2Da's exact counts, kept exact where M2Db-1 adds nothing and expressed as
    "M2Da's thirty plus exactly the declared protocol delta" where it does.

    The module count is still a count -- parameterized by `EXPECTED_PROTOCOL_MODULES`, since
    M3B-1a Task 1 by `EXPECTED_ARXML_MODULES` too, and since M3B-2a Task 2 by
    `EXPECTED_COMPARE_MODULES` -- so the fifteen pre-M2Da modules stay pinned, and a module can only
    appear in `REQUIRED_MODULES` by being declared in a delta set in the same commit.

    M3A-2a Task 5 adds a seventh term, `EXPECTED_ADMISSIBILITY_MODULES`, for the same reason
    `EXPECTED_ARXML_SHARED_MODULES` is a term of its own: a module at the top level is under neither
    `arxml/` nor `workbench/`, so no package-scoped delta set can hold it. The literal `30` is not
    bumped -- `_wheel_inventory.py` says why.

    M3A-2b adds two modules and bumps the literal for neither, which is Task 19's whole claim about
    this arithmetic: `input_checkpoint.py` is another top-level pure module and joined
    `EXPECTED_ADMISSIBILITY_MODULES` in the commit that created it (Task 5), `checkpoint_service.py`
    is a `workbench/` source and joined `EXPECTED_SESSION_MODULES` in the commit that created it
    (Task 8), and both sets already carry a `+ len(...)` term below. A module that forced the `30`
    upwards would be a module declared in the wrong set, and the fix would belong in that set.
    """
    assert M2DA_EXPECTED_SCHEMA_FILES <= _wheel_inventory.EXPECTED_SCHEMA_FILES
    assert len(_wheel_inventory.EXPECTED_SCHEMA_FILES) == 16

    assert M2DA_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(M2DA_REQUIRED_MODULES) == 15
    assert _wheel_inventory.EXPECTED_PROTOCOL_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_ARXML_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_ARXML_CLI_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_ARXML_SHARED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_COMPARE_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_SESSION_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_WORKSPACE_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert len(_wheel_inventory.REQUIRED_MODULES) == (
        30
        + len(_wheel_inventory.EXPECTED_PROTOCOL_MODULES)
        + len(_wheel_inventory.EXPECTED_ARXML_MODULES)
        + len(_wheel_inventory.EXPECTED_ARXML_CLI_MODULES)
        + len(_wheel_inventory.EXPECTED_ARXML_SHARED_MODULES)
        + len(_wheel_inventory.EXPECTED_COMPARE_MODULES)
        + len(_wheel_inventory.EXPECTED_SESSION_MODULES)
        + len(_wheel_inventory.EXPECTED_WORKSPACE_MODULES)
        + len(_wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES)
    )
    workbench_required = {
        path
        for path in _wheel_inventory.REQUIRED_MODULES
        if path.startswith("tools/assessment/workbench/")
    }
    # M3B-1a Task 6's command module is under `workbench/cli/` and therefore counted here, which is
    # why it is a declared delta of its own rather than an entry in the validator package's set.
    assert workbench_required == (
        M2DA_REQUIRED_MODULES
        | _wheel_inventory.EXPECTED_PROTOCOL_MODULES
        | _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
        | _wheel_inventory.EXPECTED_SESSION_MODULES
        | _wheel_inventory.EXPECTED_WORKSPACE_MODULES
    )

    # "unchanged": M2Da adds no catalog (Key design decision #12) and no fixture -- both end-to-end
    # profiles reuse already-committed ones. M2Db-1 adds neither either: its schemas and fixtures
    # are protocol artifacts and live in their own delta sets, asserted below.
    # Eight until M3C's `finding-mapping.yaml`, the ninth.
    assert len(_wheel_inventory.EXPECTED_CATALOG_FILES) == 9
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) == 25


def _inventory_intrusions(assessment_names: Iterable[str], delta_names: Iterable[str]) -> list[str]:
    """Names claimed by both an assessment inventory and a declared delta set (protocol or arxml),
    or by two delta sets at once."""
    return sorted(set(assessment_names) & set(delta_names))


def test_no_protocol_schema_or_fixture_enters_the_assessment_inventories():
    """The protocol is a normative *interface* contract, never a normative *assessment* artifact:
    it never enters a frozen assessment bundle and never participates in its hashes. Its schemas
    live under their own `$id` namespace, outside the offline schema registry, and its fixtures are
    conformance vectors for a wire format rather than assessment documents.

    So `EXPECTED_SCHEMA_FILES` stays at sixteen and `EXPECTED_FIXTURE_FILES` at twenty-five, and the
    two families are asserted disjoint -- the cheap mistake here is "just add it to the list that
    already ships", which would quietly enrol a transport schema in the assessment registry.
    """
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_SCHEMA_FILES, _wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS
        )
        == []
    )
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_FIXTURE_FILES, _wheel_inventory.EXPECTED_PROTOCOL_FIXTURES
        )
        == []
    )
    # Neither assessment inventory names anything from the protocol package, whatever it is called.
    assessment_names = (
        _wheel_inventory.EXPECTED_SCHEMA_FILES | _wheel_inventory.EXPECTED_FIXTURE_FILES
    )
    assert [name for name in assessment_names if "protocol" in name.lower()] == []

    # Non-vacuity: the disjointness check really does reject an overlap.
    assert _inventory_intrusions(
        _wheel_inventory.EXPECTED_SCHEMA_FILES | {"protocol-envelope-request.schema.json"},
        {"protocol-envelope-request.schema.json"},
    ) == ["protocol-envelope-request.schema.json"]


def test_the_two_protocol_module_delta_sets_cannot_be_merged_by_mistake():
    """`EXPECTED_PROTOCOL_MODULES` and `EXPECTED_PROTOCOL_PACKAGE_MARKERS` exist separately because
    the two guards they feed disagree about `__init__.py` **on purpose**: the packaging inventory
    filters markers out (a marker holds no code worth an inventory entry), while the guard-coverage
    scan includes them (the reference-neutrality guards must read every file). One shared set would
    break whichever guard it was not shaped for, on contact.
    """
    assert (
        _marker_split_violations(
            _wheel_inventory.EXPECTED_PROTOCOL_MODULES,
            _wheel_inventory.EXPECTED_PROTOCOL_PACKAGE_MARKERS,
        )
        == {}
    )
    # Non-vacuity: a predicate that reported nothing would satisfy the assertion above either way.
    assert _marker_split_violations(
        {f"{PROTOCOL_PACKAGE_PREFIX}__init__.py"}, {f"{PROTOCOL_PACKAGE_PREFIX}framing.py"}
    ) == {
        "markers_declared_as_modules": [f"{PROTOCOL_PACKAGE_PREFIX}__init__.py"],
        "modules_declared_as_markers": [f"{PROTOCOL_PACKAGE_PREFIX}framing.py"],
    }
    assert (
        _marker_split_violations(
            {f"{PROTOCOL_PACKAGE_PREFIX}framing.py"}, {f"{PROTOCOL_PACKAGE_PREFIX}__init__.py"}
        )
        == {}
    )


def test_schema_directory_matches_inventory_literals_on_disk():
    """Exact in both directions, as M2Da left it -- but stated as "the sixteen, plus exactly the
    declared arxml delta".

    Unlike the protocol's, M3B-1a's schemas really are assessment documents and really do live in
    `tools/assessment/schemas/`, registered in the offline registry under the assessment `$id`
    namespace. They are declared separately anyway, because `EXPECTED_SCHEMA_FILES == 16` is a pin
    six milestone acceptance suites assert counts against; growing it in place would silently rewrite
    what each of those milestones claims to have shipped.
    """
    present_schemas = {p.name for p in (ASSESSMENT_DIR / "schemas").glob("*.json")}

    assert present_schemas == (
        _wheel_inventory.EXPECTED_SCHEMA_FILES
        | _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        | _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    )
    assert M2DA_EXPECTED_SCHEMA_FILES <= present_schemas


def _marker_split_violations(
    modules: Iterable[str], markers: Iterable[str]
) -> dict[str, list[str]]:
    """Entries filed in the wrong one of the two protocol delta sets."""
    return _violations(
        markers_declared_as_modules=[
            path for path in modules if PurePosixPath(path).name == "__init__.py"
        ],
        modules_declared_as_markers=[
            path for path in markers if PurePosixPath(path).name != "__init__.py"
        ],
    )


def _module_inventory_violations(
    on_disk: Iterable[str], baseline: Iterable[str], declared_delta: Iterable[str]
) -> dict[str, list[str]]:
    """The subset-plus-delta form of M2Da's exact `on_disk == M2DA_REQUIRED_MODULES`.

    Drift is still caught in both directions and in both places: a deleted M2Da module, a module on
    disk nobody declared, and a declaration with no module behind it.
    """
    on_disk, baseline, declared_delta = set(on_disk), set(baseline), set(declared_delta)
    return _violations(
        missing_baseline_modules=baseline - on_disk,
        undeclared_modules=on_disk - baseline - declared_delta,
        declared_but_absent_modules=declared_delta - on_disk,
    )


def test_every_workbench_module_on_disk_is_declared_in_the_packaging_inventory():
    """The drift guard in both directions: the inventory names exactly the substantive modules that
    exist, so neither a module added without an inventory entry nor an entry left behind by a
    deleted module survives.

    M2Db-1 Task 1 kept it exact by splitting it: M2Da's fifteen, plus exactly
    `EXPECTED_PROTOCOL_MODULES`. Package markers are filtered out of the scan, which is precisely why
    they are declared in a *different* set (see
    `test_the_two_protocol_module_delta_sets_cannot_be_merged_by_mistake`).

    M3B-1a Task 1 widened the scan to `arxml/` and added `EXPECTED_ARXML_MODULES` beside it -- the
    union of the two deltas, not a merged set, so an arxml module cannot be cleared by a protocol
    declaration or the reverse.
    """
    on_disk = {
        str(path.relative_to(ASSESSMENT_DIR.parent.parent)).replace("\\", "/")
        for directory in (WORKBENCH_DIR, ARXML_DIR)
        for path in directory.rglob("*.py")
        if path.name != "__init__.py"
    }

    assert (
        _module_inventory_violations(
            on_disk,
            M2DA_REQUIRED_MODULES,
            _wheel_inventory.EXPECTED_PROTOCOL_MODULES
            | _wheel_inventory.EXPECTED_ARXML_MODULES
            | _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
            | _wheel_inventory.EXPECTED_SESSION_MODULES
            | _wheel_inventory.EXPECTED_WORKSPACE_MODULES,
        )
        == {}
    )
    assert on_disk <= _wheel_inventory.REQUIRED_MODULES


def test_the_module_inventory_guard_still_rejects_an_undeclared_module():
    """Non-vacuity for the conversion above -- the real assertion on its own would pass equally well
    if the guard had stopped comparing anything."""
    stray = f"{PROTOCOL_PACKAGE_PREFIX}framing.py"
    with_stray = set(M2DA_REQUIRED_MODULES) | {stray}

    assert _module_inventory_violations(with_stray, M2DA_REQUIRED_MODULES, frozenset()) == {
        "undeclared_modules": [stray]
    }
    # Declaring it -- in the same commit that adds it -- is the only thing that clears the violation.
    assert _module_inventory_violations(with_stray, M2DA_REQUIRED_MODULES, {stray}) == {}
    # A deleted M2Da module is still caught, so the relaxation is one-directional.
    assert _module_inventory_violations(
        set(M2DA_REQUIRED_MODULES) - {"tools/assessment/workbench/errors.py"},
        M2DA_REQUIRED_MODULES,
        frozenset(),
    ) == {"missing_baseline_modules": ["tools/assessment/workbench/errors.py"]}
    # And a delta set filled ahead of the code it describes is a violation too.
    assert _module_inventory_violations(M2DA_REQUIRED_MODULES, M2DA_REQUIRED_MODULES, {stray}) == {
        "declared_but_absent_modules": [stray]
    }


# --------------------------------------------------------------------------
# M3B-1a Task 1: the third package's delta sets, and the non-vacuity proofs for every guard the
# conversion touched. The delta sets were **empty** when these landed -- the plan's task 1 reshapes
# the guards and adds no arxml file -- which is exactly the state in which a guard is hardest to
# distinguish from one that checks nothing, and therefore exactly the state the proofs below mattered
# most in. Task 2 filled the first entries (`__init__.py`, `loading.py`, the hostile fixtures, and
# the `xml` import root); the proofs are unchanged, because each drives its predicate over a
# synthetic input rather than over whatever the sets currently hold.
# --------------------------------------------------------------------------


def test_no_arxml_schema_or_fixture_enters_the_assessment_inventories():
    """`EXPECTED_SCHEMA_FILES` stays at sixteen and `EXPECTED_FIXTURE_FILES` at twenty-five.

    The reasoning differs from the protocol's. A protocol schema is not an assessment document at
    all; an arxml schema *is* one, and does live in `tools/assessment/schemas/`. What forbids merging
    the sets here is the pins themselves: `test_m2b2_acceptance.py`, `test_m2c1_acceptance.py`,
    `test_m2c2_acceptance.py` and this module all assert counts against those two literals, and each
    count is a claim about what that milestone shipped. Growing them in place would rewrite six
    milestones' claims to accommodate a seventh.
    """
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_SCHEMA_FILES, _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        )
        == []
    )
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_FIXTURE_FILES, _wheel_inventory.EXPECTED_ARXML_FIXTURES
        )
        == []
    )
    assert len(_wheel_inventory.EXPECTED_SCHEMA_FILES) == 16
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) == 25
    # Neither assessment inventory names an arxml artifact, whatever it ends up being called.
    assessment_names = (
        _wheel_inventory.EXPECTED_SCHEMA_FILES | _wheel_inventory.EXPECTED_FIXTURE_FILES
    )
    assert [name for name in assessment_names if "arxml" in name.lower()] == []
    # The two delta families are disjoint from each other too: the protocol and the validator are
    # unrelated surfaces, and a name claimed by both would make either set's count meaningless.
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS, _wheel_inventory.EXPECTED_ARXML_SCHEMAS
        )
        == []
    )
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_PROTOCOL_MODULES, _wheel_inventory.EXPECTED_ARXML_MODULES
        )
        == []
    )
    # And the validator package's modules are disjoint from the command modules M3B-1a adds under
    # `workbench/cli/`: the two sets are checked against different things (the wheel's `arxml/`
    # members, and the guards that scan `workbench/`), so a name in both would satisfy neither.
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_ARXML_MODULES, _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
        )
        == []
    )
    assert all(
        path.startswith(f"{CLI_PACKAGE_PREFIX}") and not path.endswith("__init__.py")
        for path in _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
    )

    # And the top-level leaf helpers are disjoint from both, and really are top-level: a module
    # under `arxml/` or `workbench/` declared here would escape the guards that scan those two
    # packages, which is the one thing this set must not be able to do.
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_ARXML_SHARED_MODULES,
            _wheel_inventory.EXPECTED_ARXML_MODULES
            | _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
            | _wheel_inventory.EXPECTED_PROTOCOL_MODULES,
        )
        == []
    )
    assert all(
        path.startswith("tools/assessment/")
        and "/" not in path[len("tools/assessment/") :]
        and path.endswith(".py")
        and not path.endswith("__init__.py")
        for path in _wheel_inventory.EXPECTED_ARXML_SHARED_MODULES
    )

    # M3A-2a Task 5 declares a second top-level delta the same way, and it is held to the same two
    # things: disjoint from every package-scoped set, and really top-level. A module under
    # `workbench/` declared here would escape the coverage scan that reads
    # `EXPECTED_SESSION_MODULES`, which is exactly what that set exists to prevent.
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES,
            _wheel_inventory.EXPECTED_ARXML_MODULES
            | _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
            | _wheel_inventory.EXPECTED_ARXML_SHARED_MODULES
            | _wheel_inventory.EXPECTED_PROTOCOL_MODULES
            | _wheel_inventory.EXPECTED_SESSION_MODULES
            | _wheel_inventory.EXPECTED_WORKSPACE_MODULES,
        )
        == []
    )
    assert all(
        path.startswith("tools/assessment/")
        and "/" not in path[len("tools/assessment/") :]
        and path.endswith(".py")
        and not path.endswith("__init__.py")
        for path in _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    )

    # Non-vacuity: the disjointness check really does reject an overlap, and the two top-level delta
    # sets are non-empty -- `all(...)` and `_inventory_intrusions(...) == []` are both satisfied by
    # an empty set, so a delta set emptied by a bad merge would satisfy every assertion above.
    assert _inventory_intrusions(
        _wheel_inventory.EXPECTED_SCHEMA_FILES | {"arxml-schema-validation.schema.json"},
        {"arxml-schema-validation.schema.json"},
    ) == ["arxml-schema-validation.schema.json"]
    assert _wheel_inventory.EXPECTED_ARXML_SHARED_MODULES
    assert _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert "tools/assessment/admissibility.py" in _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES


def test_the_two_arxml_module_delta_sets_cannot_be_merged_by_mistake():
    """`EXPECTED_ARXML_MODULES` holds no `__init__.py`, for the same reason the protocol's does not:
    the packaging-inventory guard filters markers out of its on-disk scan, so a marker declared there
    would be permanently `declared_but_absent`. Markers go in `EXPECTED_ARXML_PACKAGE_MARKERS`, which
    the guard-coverage scan reads instead.
    """
    assert (
        _marker_split_violations(
            _wheel_inventory.EXPECTED_ARXML_MODULES,
            _wheel_inventory.EXPECTED_ARXML_PACKAGE_MARKERS,
        )
        == {}
    )
    # Non-vacuity: a predicate that reported nothing would satisfy the assertion above either way.
    assert _marker_split_violations(
        {f"{ARXML_PACKAGE_PREFIX}__init__.py"}, {f"{ARXML_PACKAGE_PREFIX}loading.py"}
    ) == {
        "markers_declared_as_modules": [f"{ARXML_PACKAGE_PREFIX}__init__.py"],
        "modules_declared_as_markers": [f"{ARXML_PACKAGE_PREFIX}loading.py"],
    }
    assert (
        _marker_split_violations(
            {f"{ARXML_PACKAGE_PREFIX}loading.py"}, {f"{ARXML_PACKAGE_PREFIX}__init__.py"}
        )
        == {}
    )


def test_the_module_inventory_guard_still_rejects_an_undeclared_arxml_module():
    """Non-vacuity for the widened scan: an arxml module on disk that nobody declared is a
    violation, and only a declaration in `EXPECTED_ARXML_MODULES` clears it."""
    stray = f"{ARXML_PACKAGE_PREFIX}loading.py"
    with_stray = set(M2DA_REQUIRED_MODULES) | {stray}
    protocol_delta = _wheel_inventory.EXPECTED_PROTOCOL_MODULES

    assert _module_inventory_violations(with_stray, M2DA_REQUIRED_MODULES, frozenset()) == {
        "undeclared_modules": [stray]
    }
    # A protocol declaration does not clear an arxml module: the guard takes the *union* of two
    # separately reviewed sets, so neither can launder the other's additions.
    assert _module_inventory_violations(with_stray, M2DA_REQUIRED_MODULES, protocol_delta) == {
        "undeclared_modules": [stray],
        "declared_but_absent_modules": sorted(protocol_delta),
    }
    assert _module_inventory_violations(with_stray, M2DA_REQUIRED_MODULES, {stray}) == {}
    # And a delta set filled ahead of the code it describes is still a violation.
    assert _module_inventory_violations(M2DA_REQUIRED_MODULES, M2DA_REQUIRED_MODULES, {stray}) == {
        "declared_but_absent_modules": [stray]
    }


def test_the_import_root_guard_still_rejects_an_undeclared_arxml_root():
    """Non-vacuity for the second delta set: `xmlschema` is not a root the workbench may import, and
    it becomes acceptable only by being declared in `_EXPECTED_ARXML_IMPORT_ROOTS`.

    Driven through the same predicate the real assertion uses, on a synthetic root set, so it
    exercises the mechanism rather than restating the literal.
    """
    with_xmlschema = set(_EXPECTED_IMPORT_ROOTS) | {"xmlschema"}

    assert _import_root_violations(with_xmlschema, _EXPECTED_IMPORT_ROOTS, frozenset()) == {
        "undeclared_roots": ["xmlschema"]
    }
    assert _import_root_violations(with_xmlschema, _EXPECTED_IMPORT_ROOTS, {"xmlschema"}) == {}
    # The delta names only what the package really imports, which is what stops it being pre-loaded.
    # Task 1 asserted that as "still empty"; task 2 added `xml` (`expat` plus `ElementTree.Element`,
    # for `loading.py`); task 3 added nothing at all -- `schema_source.py` walks the import closure
    # itself, through `loading.py`, so declaring the optional extra in `pyproject.toml` did not make
    # anything import it -- and task 4 added `xmlschema`, imported inside
    # `schema_validation.default_validator_factory` and nowhere else, plus `warnings`, which the
    # second review round added to close the library's stderr channel and `logging`, which the third
    # added to close the other half of it -- the log records `logging.lastResort` would put on the
    # same stream. The fourth added `stat`, which is how `loading.py` refuses a FIFO or a device node
    # before opening it: `st_size` is 0 for both, so no size limit could ever refuse either. The
    # fifth added `threading`: the same suppression boundary adjusts process-global state, so it is
    # serialized on a module-level `RLock` rather than left to interleave across threads. `codecs`
    # came later, for `loading.py`: it tells which encoding a declared name means.
    assert _EXPECTED_ARXML_IMPORT_ROOTS == frozenset(
        {"codecs", "logging", "stat", "threading", "warnings", "xml", "xmlschema"}
    )
    # And a delta naming a root nothing imports is still a violation, so the set cannot drift into a
    # wish list now that it holds something.
    assert _import_root_violations(_EXPECTED_IMPORT_ROOTS, _EXPECTED_IMPORT_ROOTS, {"lxml"}) == {
        "declared_but_unused_roots": ["lxml"]
    }


def test_the_layer_token_guard_confines_the_xsd_vocabulary_to_the_arxml_package():
    """Non-vacuity for `_ARXML_LAYER_TOKENS`: `xsd`/`xmlschema` are relaxed inside
    `tools/assessment/arxml/` and banned everywhere else, and the relaxation is exactly two tokens
    wide -- it is not a blanket exemption for that package.
    """
    service_module = "tools/assessment/workbench/workspace.py"
    protocol_module = f"{PROTOCOL_PACKAGE_PREFIX}server.py"
    arxml_module = f"{ARXML_PACKAGE_PREFIX}schema_source.py"

    # An `xmlschema` import outside the validator is a violation wherever it sits -- including the
    # protocol package, whose own relaxation is three unrelated tokens.
    assert _layer_token_hits({service_module: "import xmlschema\n"}) == {
        service_module: ["xmlschema"]
    }
    assert _layer_token_hits({protocol_module: "import xmlschema\n"}) == {
        protocol_module: ["xmlschema"]
    }
    assert _layer_token_hits({service_module: "entry = 'AUTOSAR_00050.xsd'\n"}) == {
        service_module: ["xsd"]
    }
    # Inside the validator both are fine -- which is the whole point of the relaxation.
    assert _layer_token_hits({arxml_module: "import xmlschema\nentry = 'a.xsd'\n"}) == {}
    # But the protocol's vocabulary is not relaxed there, and neither is anything on the always list.
    assert _layer_token_hits({arxml_module: "stdio_loop = 1\n"}) == {arxml_module: ["stdio"]}
    assert _layer_token_hits({arxml_module: "vscode_channel = 1\n"}) == {arxml_module: ["vscode"]}
    # The exemption keys on the package path, not on a filename.
    assert _banned_tokens_for(arxml_module) == tuple(
        token for token in _OUT_OF_SCOPE_TOKENS if token not in _ARXML_LAYER_TOKENS
    )
    assert set(_ALWAYS_OUT_OF_SCOPE_TOKENS) <= set(_banned_tokens_for(arxml_module))


def test_the_layer_token_guard_rejects_m3b2_vocabulary_anywhere():
    """The M3B split, made executable: producing a normalized graph is not judging it.

    `semantic_diff`, `expected_projection` and `unexpected_entity` are M3B-2's comparison and stay on
    the **always** list, so no layer exemption reaches them -- least of all `arxml/`'s, where they
    would be most convenient to reach for. This is the assertion behind M3B-1b's "no M3B-2 capability
    leaked in": the reader may read, and it may not conclude.
    """
    arxml_module = f"{ARXML_PACKAGE_PREFIX}canonical.py"
    m3b2_tokens = ("semantic_diff", "expected_projection", "unexpected_entity")

    assert set(m3b2_tokens) <= set(_ALWAYS_OUT_OF_SCOPE_TOKENS)
    for token in m3b2_tokens:
        assert _layer_token_hits({arxml_module: f"{token} = 1\n"}) == {arxml_module: [token]}
        assert _layer_token_hits({f"{PROTOCOL_PACKAGE_PREFIX}server.py": f"{token} = 1\n"}) == {
            f"{PROTOCOL_PACKAGE_PREFIX}server.py": [token]
        }
        assert _layer_token_hits({"tools/assessment/workbench/plan_service.py": f"x = {token}\n"})
    # No exemption table entry can reach them: subtracting a layer's tuple from the full list never
    # removes an always-banned token, because none of them is in the table.
    for _prefix, tokens in _LAYER_TOKEN_EXEMPTIONS:
        assert not set(tokens) & set(_ALWAYS_OUT_OF_SCOPE_TOKENS)


def test_the_frozen_field_spelling_relaxes_one_name_in_one_module():
    """Non-vacuity for `_FROZEN_FIELD_SPELLINGS`: the field in its module, and nothing near it."""
    ((module, (field,)),) = _FROZEN_FIELD_SPELLINGS.items()
    service_module = "tools/assessment/workbench/plan_service.py"
    read = f"x = case['{field}']\n"

    assert _layer_token_hits({module: read}) == {}
    assert _layer_token_hits({service_module: read}) == {service_module: ["unexpected_entity"]}
    for source in ("unexpected_entity = 1\n", "kind = 'unexpected_entity'\n"):
        assert _layer_token_hits({module: source}) == {module: ["unexpected_entity"]}
    assert _layer_token_hits({module: "semantic_diff = 1\n"}) == {module: ["semantic_diff"]}


def test_the_layer_token_guard_confines_m3b1b_vocabulary_to_the_arxml_package():
    """Non-vacuity for `_M3B1B_LAYER_TOKENS`, and the reason the relaxation is a *layer* one rather
    than a deletion.

    M3B-1b Task 3 made `normalized_graph` and `semantic_projection` this package's own words -- they
    name what it computes, so banning them inside `arxml/` would ban the milestone. Everywhere else
    they still mean a workbench service or a protocol handler starting to model an ARXML, which is
    exactly the leak the guard was written for, and the relaxation is two tokens wide rather than a
    blanket exemption for the package.
    """
    arxml_module = f"{ARXML_PACKAGE_PREFIX}canonical.py"
    service_module = "tools/assessment/workbench/plan_service.py"
    protocol_module = f"{PROTOCOL_PACKAGE_PREFIX}server.py"

    for token in _M3B1B_LAYER_TOKENS:
        assert token not in _ALWAYS_OUT_OF_SCOPE_TOKENS
        assert token in _OUT_OF_SCOPE_TOKENS
        assert _layer_token_hits({arxml_module: f"{token} = 1\n"}) == {}
        assert _layer_token_hits({service_module: f"{token} = 1\n"}) == {service_module: [token]}
        assert _layer_token_hits({protocol_module: f"{token} = 1\n"}) == {protocol_module: [token]}
    # The package's relaxation reaches M3B-1b's vocabulary and stops there.
    assert _layer_token_hits({arxml_module: "semantic_diff = 1\n"}) == {
        arxml_module: ["semantic_diff"]
    }
    assert _layer_token_hits({arxml_module: "vscode_channel = 1\n"}) == {arxml_module: ["vscode"]}


def test_the_workbench_packages_are_registered_for_distribution():
    """`pyproject.toml` uses an explicit `packages` list, so a new package that is not listed is
    silently absent from the wheel however many modules it holds."""
    pyproject = (ASSESSMENT_DIR.parent.parent / "pyproject.toml").read_text(encoding="utf-8")

    assert '"tools.assessment.workbench"' in pyproject
    assert '"tools.assessment.workbench.cli"' in pyproject
    assert "xavet = " in pyproject
    # Hard cutover (XAVET rename, D1): the old console script is gone, not merely superseded.
    assert "a3se = " not in pyproject


# --------------------------------------------------------------------------
# M3A-2b Task 19: the aggregate arithmetic over the delta sets every earlier task already grew.
#
# Every per-file declaration landed in the task and the commit that created the file it names --
# `_wheel_inventory.py`'s own rule. What is left here is only what sums over those sets, which no
# single earlier task owns: that the four record schemas reached the shipped set through
# `EXPECTED_SESSION_SCHEMAS` rather than by growing `EXPECTED_SCHEMA_FILES`, that the two new
# modules reached `REQUIRED_MODULES` through delta sets that already carry a `+ len(...)` term in
# the arithmetic above, and that the generic schema meta-test reaches all four new documents.
# --------------------------------------------------------------------------


#: The four session schemas M3A-2b adds (Tasks 2, 3 and 4): the manifest-backed input checkpoint,
#: the operator result for one control point, the recorded resolution of an evidence conflict and
#: the G0-G5 execution record. Declared here as an independent copy, exactly as
#: `M2DA_EXPECTED_SCHEMA_FILES` is: "these four shipped" must stay checkable whatever a later
#: milestone does to the delta set that carries them.
M3A2B_EXPECTED_SESSION_SCHEMAS = {
    "input-checkpoint-record.schema.json",
    "checkpoint-record.schema.json",
    "evidence-resolution-record.schema.json",
    "gate-execution-record.schema.json",
}

#: The two modules M3A-2b adds: the pure input-checkpoint completeness rules at the top level
#: (Task 5, `EXPECTED_ADMISSIBILITY_MODULES` for `admissibility.py`'s reason -- the guard-coverage
#: scan that reads `EXPECTED_SESSION_MODULES` scans `workbench/` only) and the session's fourth
#: lifecycle under `workbench/` (Task 8, `EXPECTED_SESSION_MODULES`).
M3A2B_REQUIRED_MODULES = {
    "tools/assessment/input_checkpoint.py",
    "tools/assessment/workbench/checkpoint_service.py",
}


def test_the_m3a2b_records_joined_the_declared_deltas_and_moved_no_pinned_literal():
    """The whole of this milestone's aggregate arithmetic, in one place.

    `EXPECTED_SESSION_SCHEMAS` goes five -> nine and `EXPECTED_SCHEMA_FILES` stays at sixteen: a
    session schema joins the shipped set through the named delta and **never** by growing the
    baseline literal, whose count three assertions in this repository pin
    (`test_m2da_acceptance_inventory.py` twice, `test_m2db_acceptance.py` once). Growing it in place
    would silently rewrite what M1, M2b2 and M2c2 each claim to have shipped.

    The two new modules are in delta sets that already carry their own `+ len(...)` term in
    `test_packaging_inventory_literals_reflect_m2da_additions` above, which is why the literal `30`
    that arithmetic is expressed against needs no bump. A module that forced one would be a module
    declared in the wrong set.
    """
    assert M3A2B_EXPECTED_SESSION_SCHEMAS <= _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    # Nine as this milestone left it; M3C Task 5 added `comparison-record`, Task 9 the report's two.
    assert len(_wheel_inventory.EXPECTED_SESSION_SCHEMAS) == 12
    assert len(M3A2B_EXPECTED_SESSION_SCHEMAS) == 4

    # The baseline literal is untouched, and the two families stay disjoint -- "just add it to the
    # list that already ships" is the cheap mistake here.
    assert len(_wheel_inventory.EXPECTED_SCHEMA_FILES) == 16
    assert (
        _inventory_intrusions(
            _wheel_inventory.EXPECTED_SCHEMA_FILES, _wheel_inventory.EXPECTED_SESSION_SCHEMAS
        )
        == []
    )

    assert M3A2B_REQUIRED_MODULES <= _wheel_inventory.REQUIRED_MODULES
    assert "tools/assessment/input_checkpoint.py" in _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert (
        "tools/assessment/workbench/checkpoint_service.py"
        in _wheel_inventory.EXPECTED_SESSION_MODULES
    )
    # Neither is in the frozen M2Da baseline, which is what makes the unbumped `30` honest.
    assert not (M3A2B_REQUIRED_MODULES & M2DA_REQUIRED_MODULES)


def _parametrized_schema_names(fn) -> set:
    """The schema filenames one of `test_schema_conventions.py`'s generic guards actually runs on.

    Read off the `parametrize` mark rather than assumed: the claim is that the four new documents
    are *covered*, and a guard that no longer parametrized over the directory would cover nothing
    while still passing.
    """
    for mark in getattr(fn, "pytestmark", ()):
        if mark.name == "parametrize" and mark.args[0] == "name":
            return set(mark.args[1])
    raise AssertionError(f"{fn.__name__} is no longer parametrized over schema names")


def test_the_schema_conventions_meta_test_covers_the_four_m3a2b_records():
    """`test_schema_conventions.py` is generic on purpose -- it globs `schemas/*.json` rather than
    naming a file, so it never needs editing when a schema is added. That is exactly why the
    coverage claim needs asserting somewhere: a document that failed to reach the glob would make
    the meta-test pass by not being looked at.

    The two rules that matter for this milestone's four are the ones the Testing Strategy names:
    **no local `enum`** (the vocabulary is the single source of every closed set, and this rule has
    no exemptions) and `unevaluatedProperties: false` on every object subschema.
    """
    covered = set(test_schema_conventions.SCHEMA_DOCS)
    no_enum = test_schema_conventions.test_no_enum_keyword_outside_vocabulary
    closed_objects = test_schema_conventions.test_every_object_schema_naming_properties_sets_unevaluated_properties_false

    assert M3A2B_EXPECTED_SESSION_SCHEMAS <= covered
    assert M3A2B_EXPECTED_SESSION_SCHEMAS <= _parametrized_schema_names(no_enum)
    assert M3A2B_EXPECTED_SESSION_SCHEMAS <= _parametrized_schema_names(closed_objects)
    # The parametrization is the directory, not a hand-kept list -- so no fifth record can be added
    # later and quietly escape both rules.
    assert covered == {path.name for path in (ASSESSMENT_DIR / "schemas").glob("*.json")}

    # Non-vacuity: the guards really do run on these documents, and really do pass on them.
    for name in sorted(M3A2B_EXPECTED_SESSION_SCHEMAS):
        no_enum(name)
        closed_objects(name)


#: The application-service modules the assessment *session* is built from -- M3A-1's
#: `session_service` with the eight modules that were split from it, M3A-2a's `trial_service` with
#: `trial_records` split from it and `evidence_service`, and M3A-2b's `checkpoint_service` with the
#: six modules split from it, of which `checkpoint_rules` has no public function. Their public
#: surface is asserted
#: **exhaustive** against `_PUBLIC_SERVICE_FUNCTIONS` below, which the pre-M3A modules' is not:
#: `workspace.py` carries three public helpers M2Da never declared, `session_declarations.py` and
#: `bound_plan.py` one each that M3A-2a did not, and retro-declaring either milestone's surface
#: inside an M3A-2b task would be that milestone's change made silently here.
_SESSION_SERVICE_MODULES = (
    session_service,
    participant_service,
    declaration_service,
    session_diagnostics,
    session_inspection,
    session_close_checks,
    session_close_service,
    session_view_service,
    session_repair_service,
    trial_records,
    trial_service,
    evidence_service,
    checkpoint_records,
    checkpoint_rules,
    input_checkpoint_service,
    checkpoint_service,
    resolution_service,
    gate_service,
    checkpoint_view_service,
)


def test_every_public_function_of_the_session_services_is_classified():
    """The aggregate half of the same-task declaration rule: a task adds a service function *and*
    names it, and this is what makes "names it" checkable rather than habitual.

    `test_every_cli_reachable_service_function_is_wired_to_its_group` already splits everything
    **declared** into CLI-reachable and deliberately-internal, with no third bucket. What it cannot
    see is a public function nobody declared at all -- which reads as a private helper to every
    guard in this file while being importable, callable and part of the surface M2Db's protocol
    layer dispatches onto.
    """
    declared: dict = {}
    for fn in _PUBLIC_SERVICE_FUNCTIONS:
        declared.setdefault(fn.__module__, set()).add(fn.__name__)

    surface = {
        module.__name__: {
            name
            for name, value in vars(module).items()
            if not name.startswith("_")
            and inspect.isfunction(value)
            and value.__module__ == module.__name__
        }
        for module in _SESSION_SERVICE_MODULES
    }

    assert surface == {
        module.__name__: declared.get(module.__name__, set()) for module in _SESSION_SERVICE_MODULES
    }
