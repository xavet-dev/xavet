"""M2Db acceptance suite -- the Python half.

M2Db is complete when M2Db-2 is, so this module is the milestone's acceptance evidence and not only
this plan's. It is deliberately the *smaller* half.

**Acceptance responsibilities are split by language, never faked across the boundary.** M2Db-2 ships
a VS Code extension: a TypeScript program that runs inside an Extension Host. A Python test cannot
prove one line of its behaviour without launching VS Code, and asserting it from here would be an
acceptance claim made by a suite that never ran its subject. So the split is stated once and kept:

* **here** -- repository, packaging and *server-side* invariants: the frozen protocol v1 corpus is
  unchanged by this plan, no mutating method exists on the wire, no Node artifact entered the wheel,
  the inventory guards M2Db-1 converted still hold, and the Python side gained no assessment logic;
* **`clients/vscode/src/test/unit/m2dbAcceptance.test.ts`** -- ADR-0001's thin-client rules, design
  decision 4 (native VS Code UI only) and the M2Dc exclusions;
* **`clients/vscode/src/test/e2e/m2dbAcceptance.e2e.test.ts`** -- the M2Db exit condition as an
  observable flow over a real service. Every one of those is a property of a program this
  interpreter cannot run.

Neither half may pass vacuously because the other covered it, so each carries its own
synthetic-violation cases: over a clean tree, a guard that stopped looking and a guard that found
nothing produce the same green.

**What is new here rather than restated.** `test_m2db1_acceptance.py` *froze* the protocol; this
module asserts that M2Db-2 -- a plan whose only Python file is this one -- left that freeze, the
packaging inventories and the method surface exactly where it found them.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import PurePosixPath
from typing import Iterable

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+; tomli is the pinned backport.
    import tomli as tomllib

from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._protocol_fixtures import (
    PROTOCOL_DIR,
    REPO_ROOT,
    binding_of,
    digest_of,
    frozen_files,
)
from tools.assessment.tests.test_m2db1_acceptance import FROZEN_DIGESTS
from tools.assessment.workbench import intake_service, plan_service, scope_service, workspace
from tools.assessment.workbench.protocol import dispatch, session

#: The client-side half of this milestone's acceptance evidence, each file with the subjects it is
#: about. Only the paths are named here: every claim is restated *there*, in the language that can
#: run it.
CLIENT_ACCEPTANCE_SUITES = {
    REPO_ROOT / "clients" / "vscode" / "src" / "test" / "unit" / "m2dbAcceptance.test.ts": (
        "ADR-0001",
        "design decision 4",
        "M2DC_MUTATING_METHODS",
    ),
    REPO_ROOT / "clients" / "vscode" / "src" / "test" / "e2e" / "m2dbAcceptance.e2e.test.ts": (
        "exit condition",
        "M2DC_MUTATING_METHODS",
    ),
}

#: The Extension Host smoke test M2Db-2 Task 10 shipped -- named for the same reason.
CLIENT_SMOKE_SUITE = (
    REPO_ROOT / "clients" / "vscode" / "src" / "test" / "integration" / "smoke.test.ts"
)

#: The five read-only methods of protocol v1.0 -- the whole of M2Db's wire surface.
#:
#: Restated rather than imported, exactly as `test_m2db1_acceptance.py` restates it from the
#: registry's own declaration: an acceptance suite that imported its expectation would be evidence
#: only that a constant equals itself. What this module *does* import is what it is not the author
#: of -- M2Db-1's freeze table (whose docstring says why that case is the opposite one) and the
#: cross-suite inventory in `_wheel_inventory.py`, where a second literal would let a half-applied
#: rename pass two suites at once.
V1_READ_ONLY_METHODS = (
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)

#: The seven mutating methods M2Dc adds additively under `xavet/1`. None exists in v1.0, and "the
#: extension is read-only" means *unreachable*: there has to be a written-down list for that claim
#: to be checkable at all.
M2DC_MUTATING_METHODS = (
    "workspace.init",
    "workspace.repair",
    "intake.import-profile",
    "intake.import-reference",
    "plan.build",
    "plan.review.confirm",
    "plan.freeze",
)

#: Not a method and never was: the CLI's overloaded name for the read-only plan view. Checked
#: alongside the seven above because its absence is what keeps the rename to `plan.show` from
#: silently half-landing.
RENAMED_AWAY_METHOD = "plan.review"

#: Every method -> M2Da service binding, as `<module>.<function>`. M2Db-1 shipped these five and
#: M2Db-2 adds no sixth: the extension is a projection of `Result` trees the protocol already
#: delivers, so a new binding here would be assessment surface arriving on the Python side under a
#: plan that promised none.
EXPECTED_SERVICE_BINDINGS = {
    "workspace.show": "workspace.open_workspace",
    "workspace.validate": "workspace.validate_workspace",
    "intake.show": "intake_service.get_profile_view",
    "scope.show": "scope_service.get_scope_view",
    "plan.show": "plan_service.get_plan_review_view",
}

#: The M2Da service modules a protocol method may reach, so a binding can be resolved to the very
#: function object the dispatcher will call.
SERVICE_MODULES = {
    "workspace": workspace,
    "intake_service": intake_service,
    "scope_service": scope_service,
    "plan_service": plan_service,
}

#: How many files the freeze covers. A literal, and this module's own: it is what stops
#: `FROZEN_DIGESTS` -- imported above, from M2Db-1 -- from silently becoming an empty dict that
#: every comparison would then agree with.
FROZEN_FILE_COUNT = 77

#: The one directory tracked Node scaffolding may live in, named here because several cases below
#: assert about it. The *rule* -- which filenames and suffixes count, and that `.vsix` is banned
#: everywhere -- is `_wheel_inventory.node_artifact_violations`, which
#: `test_m2da_acceptance_inventory.py`'s converted guard also calls. It was two implementations
#: until this pass, and they had already diverged: `.js`, `.map` and `.mocharc.json` were a
#: violation here and clean there, so a compiled `out/` escaping the client directory was invisible
#: to half the repository's guards. Two suites asserting one rule from opposite ends is exactly the
#: case `EXPECTED_CONSOLE_SCRIPTS` is written down once for.
VSCODE_CLIENT_PREFIX = _wheel_inventory.VSCODE_CLIENT_PREFIX

#: The Python distribution's runtime dependencies. M2Db-2 declares **none**: everything it adds is
#: `devDependencies` in a Node package that never ships inside the wheel.
#:
#: Lowercased, and compared against lowercased names, exactly as `test_m2da_acceptance_inventory.py`
#: and `test_m2db1_acceptance.py` state the same four. A distribution name is case-insensitive
#: (PEP 503), so a respelling of `PyYAML` in `pyproject.toml` would otherwise turn one of the three
#: suites red and leave the other two green -- a disagreement nothing records as deliberate.
EXPECTED_RUNTIME_DEPENDENCY_NAMES = frozenset(
    {"pyyaml", "jsonschema", "referencing", "rfc3339-validator"}
)

#: The distribution's console scripts. `xavet` is M2Da's CLI and `xavet-service` is M2Db-1's server;
#: M2Db-2 resolves and spawns the second and registers no command of its own on this side.
#:
#: Imported rather than restated, against this module's usual rule, because `_wheel_inventory.py`
#: already says why *its* copy is the only one: "two suites assert it from opposite ends and must
#: not disagree... Two literals would let a half-applied rename pass both." A third literal here
#: would be that rename passing a third time.
EXPECTED_CONSOLE_SCRIPTS = tuple(sorted(_wheel_inventory.EXPECTED_CONSOLE_SCRIPTS))

#: The workbench packages M2Db-2 must have left alone, and the concepts whose appearance in any of
#: them would mean the extension shell had leaked across the language boundary. `vscode`/`vsix` are
#: the shell and its packaging; `treeview`, `tree_view`, `webview`, `extension_host` and
#: `virtual_document` are its UI, the first two spelled both ways because Python and TypeScript
#: disagree about the separator; `typescript`/`node_modules` are its toolchain. Matched
#: case-insensitively against executable string literals and defined/used identifiers, never
#: against docstrings -- the modules legitimately *explain* the client that talks to them, and a
#: textual scan would have to be either wrong or silent.
WORKBENCH_PACKAGE = REPO_ROOT / "tools" / "assessment" / "workbench"
CLIENT_SHELL_TOKENS = (
    "vscode",
    "vsix",
    "treeview",
    "tree_view",
    "webview",
    "extension_host",
    "virtual_document",
    "typescript",
    "node_modules",
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _tracked_files() -> list[str]:
    """`git ls-files`, so the guards below judge *the repository* rather than a working directory.

    A filesystem walk would trip over `node_modules/`, a downloaded Extension Host, an editor
    artifact or a nested checkout -- spurious red whose usual cure is weakening the guard.
    """
    listing = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z"],
        capture_output=True,
        check=True,
        text=True,
    )
    return [name for name in listing.stdout.split("\0") if name]


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    """The `id()` of every string literal that is a module/class/function docstring."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                found.add(id(body[0].value))
    return found


def _executable_text(source: str) -> str:
    """Everything a module *computes with*: its executable string literals and its identifiers.

    Docstrings are excluded on purpose. `server.py`'s explains what M2Db-2 does with the process it
    is; `dispatch.py`'s names all seven mutating methods in order to say they are M2Dc. A textual
    scan would have to call those violations or stop looking at strings altogether.
    """
    tree = ast.parse(source)
    docstrings = _docstring_constant_ids(tree)
    parts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                parts.append(node.value)
        elif isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.Attribute):
            parts.append(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parts.append(node.name)
        elif isinstance(node, ast.arg):
            parts.append(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            parts.append(node.arg)
        elif isinstance(node, ast.alias):
            parts.append(node.asname or node.name)
    return "\n".join(parts).lower()


def _client_shell_hits(sources: dict[str, str], tokens: Iterable[str]) -> dict[str, list[str]]:
    """Which of `tokens` each source *computes with*, by name.

    `tokens` is required rather than defaulted, exactly as the sibling scans in
    `test_m2da_acceptance_inventory.py` and `test_m2db1_acceptance.py` take it: a default would let
    a case be written that looks like it names its own subject while silently checking the module
    constant.
    """
    wanted = tuple(tokens)
    hits: dict[str, list[str]] = {}
    for name, source in sources.items():
        found = [token for token in wanted if token in _executable_text(source)]
        if found:
            hits[name] = found
    return hits


def _workbench_sources() -> dict[str, str]:
    """Every Python module of the workbench package -- CLI, services, protocol -- by relative path."""
    return {
        str(path.relative_to(REPO_ROOT)).replace("\\", "/"): path.read_text(encoding="utf-8")
        for path in sorted(WORKBENCH_PACKAGE.rglob("*.py"))
    }


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _dependency_name(requirement: str) -> str:
    """`PyYAML>=6.0,<7` -> `pyyaml`. What M2Db-2 promised is that it declared no *new* dependency at
    all, so the range is nobody's question here; the name is, and it is lowercased because a
    distribution name is case-insensitive (PEP 503) and the two sibling suites that assert the same
    four (`test_m2da_acceptance_inventory.py`, `test_m2db1_acceptance.py`) both lowercase it."""
    for separator in ("[", "<", ">", "=", "!", "~", ";", " "):
        requirement = requirement.split(separator)[0]
    return requirement.strip().lower()


# --------------------------------------------------------------------------
# The frozen protocol v1 corpus is unchanged by this plan
# --------------------------------------------------------------------------


def test_the_frozen_protocol_v1_corpus_is_byte_identical_to_the_freeze():
    """M2Db-2 consumes a frozen contract; the freeze is what it consumes.

    The digest table is **imported**, and this is the one place in this module where importing an
    expectation is the right way round. Every other claim here is restated because an acceptance
    suite that imported its expectation would prove only that a constant equals itself. This claim
    is different in kind: it is *relative* -- "M2Db-2 changed nothing M2Db-1 froze" -- so M2Db-1's
    table is the **subject**, not an expectation about it. A second copy would be a second freeze,
    editable in the same commit as the first, and the guard would then survive exactly the change it
    exists to stop.

    `FROZEN_FILE_COUNT` is this module's own literal and is what keeps the import honest: an empty
    or truncated table would otherwise agree with a recomputation of the same shape.
    """
    assert len(FROZEN_DIGESTS) == FROZEN_FILE_COUNT

    on_disk = {relative: digest_of(path) for relative, path in frozen_files().items()}
    assert on_disk == FROZEN_DIGESTS


def test_this_plan_added_no_schema_and_no_fixture_to_the_frozen_corpus():
    """The other direction. Byte stability catches an *edit*; only a set comparison catches an
    addition, and extensibility rule 6 makes new schema files the normal way a method arrives -- so
    a plan that promised no protocol method must have brought none."""
    present = set(frozen_files())

    assert present == set(FROZEN_DIGESTS)
    assert len([name for name in present if name.startswith("schemas/")]) == 17
    assert len([name for name in present if name.startswith("fixtures/")]) == 60


def test_the_freeze_comparison_still_rejects_a_synthetic_edit(tmp_path):
    """Non-vacuity. With the corpus clean, the comparison above cannot on its own distinguish a
    working guard from one whose subject went missing."""
    name = "schemas/protocol-envelope-request.schema.json"
    edited = tmp_path / "edited.json"
    edited.write_bytes((PROTOCOL_DIR / name).read_bytes() + b"\n")

    assert digest_of(edited) != FROZEN_DIGESTS[name]
    assert frozen_files() != {}


# --------------------------------------------------------------------------
# No mutating method exists -- on the wire, in the registry, or behind a row
# --------------------------------------------------------------------------


def test_the_wire_surface_is_still_exactly_the_five_read_only_methods():
    assert tuple(dispatch.REGISTRY) == V1_READ_ONLY_METHODS

    state = session.Session(dispatch.Dispatcher().methods)
    assert state.handshake_result()["methods"] == list(V1_READ_ONLY_METHODS)


@pytest.mark.parametrize("method", M2DC_MUTATING_METHODS + (RENAMED_AWAY_METHOD,))
def test_no_mutating_method_is_registered_advertised_or_answerable(method):
    """ "Read-only" has to mean *unreachable*. The extension cannot reach what the server does not
    serve, so this is the half of that claim which lives on the Python side; the other half -- that
    no client code path constructs one of these names -- is asserted in the TypeScript suite, where
    the code paths are."""
    assert method not in dispatch.REGISTRY
    assert method not in dispatch.Dispatcher().methods

    answer = dispatch.Dispatcher().dispatch(session.Call(id="1", method=method, params={}))
    assert answer["error"]["code"] == dispatch.METHOD_UNKNOWN
    assert "result" not in answer


def test_this_plan_left_no_registry_row_reaching_a_mutating_service_function():
    """`method-unknown` for a name proves nothing if some *other* name reached `freeze_plan`.

    Named apart from `test_m2db1_acceptance.py`'s case of the same shape on purpose: two acceptance
    modules with one test name make a failure report ambiguous about which milestone's evidence
    broke, and these two are asking different questions -- that one froze the surface, this one
    asserts M2Db-2 did not move it.
    """
    bound = {binding_of(method) for method in dispatch.REGISTRY.values()}

    assert bound == set(EXPECTED_SERVICE_BINDINGS.values())
    for forbidden in (
        "init_workspace",
        "repair_workspace",
        "review_plan",
        "freeze_plan",
        "import_",
    ):
        assert not any(forbidden in binding for binding in bound), forbidden


def test_the_mutating_method_guard_still_rejects_a_synthetic_registry_row():
    """Non-vacuity: with no mutating row present, the parametrized case above would pass just as
    happily against a registry lookup that had stopped working."""
    forged = dispatch.Method(
        name="plan.freeze",
        params_schema="method-plan-show-params",
        module=plan_service,
        function="get_plan_review_view",
        result_schema="method-plan-show-result",
    )
    surface = dispatch.Dispatcher({forged.name: forged})

    assert "plan.freeze" in surface.methods
    answer = surface.dispatch(session.Call(id="1", method="plan.freeze", params={}))
    assert answer.get("error", {}).get("code") != dispatch.METHOD_UNKNOWN


# --------------------------------------------------------------------------
# No Node artifact entered the wheel, and the converted inventory guards still hold
# --------------------------------------------------------------------------


def test_no_node_artifact_entered_the_wheel(wheel_names):
    """M2Db-2 is the plan that fills `clients/vscode/` with TypeScript, a lockfile, a compiled
    `out/` and a downloaded Extension Host. The Python distribution carries none of it, however the
    packaging globs are written."""
    assert _wheel_inventory.node_artifact_violations(wheel_names) == {}
    # Non-vacuous: the member list really did enumerate a wheel.
    assert any(
        name.endswith("tools/assessment/workbench/protocol/server.py") for name in wheel_names
    )


def test_the_repository_keeps_node_scaffolding_inside_the_vscode_client():
    """The repository half of the same guard: the scaffolding may exist, but only in one place."""
    tracked = _tracked_files()

    assert _wheel_inventory.node_artifact_violations(tracked) == {}
    assert "pyproject.toml" in set(tracked)
    # And the one permitted location really is populated, or the guard above is judging nothing.
    assert any(name.startswith(f"{VSCODE_CLIENT_PREFIX}src/") for name in tracked)


def test_the_node_artifact_guard_still_rejects_a_synthetic_violation():
    assert _wheel_inventory.node_artifact_violations(["package.json"]) == {
        "misplaced_node_scaffolding": ["package.json"]
    }
    assert _wheel_inventory.node_artifact_violations(
        ["tools/assessment/workbench/protocol/client.ts"]
    ) == {"misplaced_node_scaffolding": ["tools/assessment/workbench/protocol/client.ts"]}
    # A wheel member list has no `clients/vscode/` prefix at all, which is exactly why the same
    # predicate answers the packaging question.
    assert _wheel_inventory.node_artifact_violations(["xavet/extension.js"]) == {
        "misplaced_node_scaffolding": ["xavet/extension.js"]
    }
    # `.vsix` is M2Dc packaging and stays banned everywhere, the client directory included.
    assert _wheel_inventory.node_artifact_violations([f"{VSCODE_CLIENT_PREFIX}xavet.vsix"]) == {
        "tracked_vsix_artifacts": [f"{VSCODE_CLIENT_PREFIX}xavet.vsix"]
    }
    assert (
        _wheel_inventory.node_artifact_violations([f"{VSCODE_CLIENT_PREFIX}src/extension.ts"]) == {}
    )


def test_the_converted_inventory_guards_still_describe_the_wheel(wheel_names):
    """M2Da's exact inventories, as M2Db-1 reshaped them into subset-plus-declared-delta form. M2Db-2
    adds nothing to any of them, so every declared member must still be in the distribution."""
    members = set(wheel_names)

    for expected in (
        _wheel_inventory.REQUIRED_MODULES,
        _wheel_inventory.EXPECTED_PROTOCOL_MODULES,
        _wheel_inventory.EXPECTED_PROTOCOL_PACKAGE_MARKERS,
    ):
        missing = {name for name in expected if not any(m.endswith(name) for m in members)}
        assert missing == set(), missing

    for schema in _wheel_inventory.expected_protocol_schema_members():
        assert any(name.endswith(schema) for name in members), schema
    for fixture in _wheel_inventory.expected_protocol_fixture_members():
        assert any(name.endswith(fixture) for name in members), fixture


def test_the_packaging_inventory_counts_are_unchanged_by_this_plan():
    """The counts M2Da fixed and M2Db-1 carried forward: sixteen assessment schemas, eight catalogs
    (nine since M3C's `finding-mapping.yaml`), twenty-five assessment fixtures. A view is a projection of a `Result`; a plan that added one of
    these would have added an assessment artifact under cover of a UI."""
    assert len(_wheel_inventory.EXPECTED_SCHEMA_FILES) == 16
    assert len(_wheel_inventory.EXPECTED_CATALOG_FILES) == 9
    assert len(_wheel_inventory.EXPECTED_FIXTURE_FILES) == 25
    # The protocol's own delta sets stay disjoint from the assessment ones, which is what keeps the
    # subset-plus-delta arithmetic meaningful rather than merely arithmetical.
    assert (
        _wheel_inventory.EXPECTED_SCHEMA_FILES & _wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS == set()
    )


# --------------------------------------------------------------------------
# No assessment logic was added on the Python side
# --------------------------------------------------------------------------


def test_every_method_still_resolves_to_the_m2da_service_function_it_always_did():
    """The protocol adds no assessment logic and no new application service, and M2Db-2 adds no
    protocol method: five rows, five functions that shipped in M2Da, resolved through the module
    attribute at call time so this really is the function the dispatcher will call."""
    resolved = []
    for name, method in dispatch.REGISTRY.items():
        assert binding_of(method) == EXPECTED_SERVICE_BINDINGS[name]

        module_name, function_name = EXPECTED_SERVICE_BINDINGS[name].split(".")
        expected = getattr(SERVICE_MODULES[module_name], function_name)
        assert method.service is expected
        resolved.append(expected)

    # One row, one function, no two rows sharing one -- the half M2Db-1 asserts and this module had
    # dropped. Without it, five rows all bound to `get_plan_review_view` would satisfy everything
    # above, because every individual binding would still match its expected spelling.
    assert len({id(function) for function in resolved}) == len(V1_READ_ONLY_METHODS)


def test_no_workbench_module_computes_with_the_extension_shell():
    """The extension shell is a TypeScript program under `clients/vscode/`. Its concepts appearing
    in a Python module would mean the client had started to exist on this side of the wire -- the
    exact inversion ADR-0001's thin-client rule is written against."""
    sources = _workbench_sources()

    assert _client_shell_hits(sources, CLIENT_SHELL_TOKENS) == {}
    # Non-vacuous: the walk really did find the workbench.
    assert len(sources) > 20
    assert "tools/assessment/workbench/protocol/server.py" in sources


def test_the_client_shell_scan_still_rejects_a_synthetic_violation():
    """...and still ignores a docstring, which is the whole reason the scan is AST-based: several
    workbench modules legitimately explain the client that talks to them."""
    assert _client_shell_hits({"synthetic": 'CLIENT = "vscode"\n'}, CLIENT_SHELL_TOKENS) == {
        "synthetic": ["vscode"]
    }
    assert _client_shell_hits(
        {"synthetic": "def build_treeview():\n    pass\n"}, CLIENT_SHELL_TOKENS
    ) == {"synthetic": ["treeview"]}
    assert (
        _client_shell_hits(
            {"synthetic": '"""M2Db-2 adds the vscode extension shell."""\n'}, CLIENT_SHELL_TOKENS
        )
        == {}
    )


def test_this_plan_declared_no_new_python_runtime_dependency_and_no_new_console_script():
    """Two halves of one promise, both read out of `pyproject.toml`.

    Everything M2Db-2 adds is a Node `devDependency` in a package that never ships in the wheel, so
    the runtime dependency set is M1/M2's four and no more. And the extension *spawns* a console
    script rather than adding one: `xavet-service` is M2Db-1's, `xavet` is M2Da's, and a third name
    here would be a command surface arriving on the Python side under a plan that promised none.
    """
    project = _pyproject()["project"]
    declared = {_dependency_name(each) for each in project["dependencies"]}

    assert declared == EXPECTED_RUNTIME_DEPENDENCY_NAMES
    assert tuple(sorted(project["scripts"])) == EXPECTED_CONSOLE_SCRIPTS


def test_the_repository_gained_no_python_module_for_the_extension():
    """`clients/` is the Node side of the boundary and stays that way: a Python module there would
    be a second implementation living where nothing packages, tests or ships it."""
    stray = [
        name
        for name in _tracked_files()
        if name.startswith("clients/") and PurePosixPath(name).suffix == ".py"
    ]

    assert stray == []


# --------------------------------------------------------------------------
# The split by language, stated from this side
# --------------------------------------------------------------------------


def test_the_client_side_acceptance_suite_exists_and_owns_what_python_cannot_observe():
    """A claim about the repository, not about TypeScript behaviour.

    This module deliberately asserts nothing about the extension, so the evidence for M2Db's exit
    condition would be missing altogether if its other half were deleted or renamed. What is checked
    is that the file is there and that it is about the four subjects this one hands it.
    """
    assert CLIENT_SMOKE_SUITE.is_file(), CLIENT_SMOKE_SUITE

    # One token per subject this module's own docstring hands over. `design decision 4` is the one
    # the plan singles out as having had no test until Task 11, so it is the one whose absence here
    # would be least noticed and most misleading.
    for suite, subjects in CLIENT_ACCEPTANCE_SUITES.items():
        assert suite.is_file(), suite
        text = suite.read_text(encoding="utf-8")
        for subject in subjects:
            assert subject in text, f"{suite}: {subject}"
