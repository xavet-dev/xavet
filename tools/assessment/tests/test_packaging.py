"""Real-packaging test (Part C).

Builds an actual wheel from a copy of the checkout (`python -m pip wheel . --no-deps
--no-build-isolation`, same invocation the plan specifies and this repo's own CI/README dev-setup
already produce a compatible build environment for -- `requirements-dev.lock` pins a `setuptools`
that meets `[build-system]`), then asserts two different kinds of thing against it:

1. An **exact** inventory (via `zipfile`, no extras, no omissions) of the three data-only
   directories under `tools/assessment` that `package-data` globs govern and that silently drop
   files if misconfigured: `schemas/*.json`, `catalog/*.yaml`, `fixtures/**`. This is
   deliberately scoped to just those three directories -- a wheel built from the `packages` list
   also legitimately contains `__init__.py` files, test modules, and `.dist-info/` metadata that an
   "exact match over the whole wheel" assertion would have to (fragilely) enumerate too.
2. A **presence/subset** check that every required non-test Python module is included -- this is
   already governed by `[tool.setuptools] packages`, not `package-data`, so it is asserted as
   "at least these," not "exactly these."

Then the wheel is installed into a temp `--target` directory and, in a *subprocess* with
`PYTHONPATH` pointed at that target (so nothing from the source checkout or an editable install can
leak in), `tools.assessment.resolver` is imported, the offline schema registry is built, and one
fixture (also shipped in the wheel per Task 2's package-data change) is loaded via
`importlib.resources` and validated against `sut-profile.schema.json` -- proving `tools.assessment`
is actually importable and resolvable from an installed, non-editable tree, not just the source
checkout under test.

M2Db-1's Task 8 extends both halves to the protocol package, which is where a packaging mistake is
*least* visible from a source checkout: the server reads its schemas through `importlib.resources`,
so a missing `package-data` glob leaves an editable install perfectly healthy and every non-editable
one unable to validate a single frame. So the protocol schemas and conformance fixtures get their
own **exact** wheel inventory, one is read back **from the installed tree** in a subprocess whose
`sys.path` cannot reach this checkout, and the `xavet-service` console script is not merely declared
but installed, spawned, and made to complete a handshake.

The wheel build itself and the expected-inventory literals live in `_wheel_inventory.py`, shared
with `test_m1_acceptance.py` (which restates these same packaging checks as part of the full-M1
deliverable list); `built_wheel`/`wheel_names` are session-scoped fixtures from `conftest.py` so the
wheel is only actually built once per test process, not once per module.
"""

from __future__ import annotations

import configparser
import fnmatch
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import textwrap
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9: stdlib tomllib is 3.11+; tomli is the pinned backport.
    import tomli as tomllib

from tools.assessment.arxml import schema_validation
from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._wheel_inventory import (
    ARXML_PACKAGE_PATH,
    COMPARE_PACKAGE_PATH,
    EXPECTED_ARXML_FIXTURES,
    EXPECTED_ARXML_MODULES,
    EXPECTED_ARXML_PACKAGE_MARKERS,
    EXPECTED_ARXML_SCHEMAS,
    EXPECTED_CATALOG_FILES,
    EXPECTED_COMPARE_MODULES,
    EXPECTED_COMPARE_PACKAGE_MARKERS,
    EXPECTED_CONSOLE_SCRIPTS,
    EXPECTED_FIXTURE_FILES,
    EXPECTED_PROTOCOL_MODULES,
    EXPECTED_SCHEMA_FILES,
    EXPECTED_SESSION_SCHEMAS,
    PROTOCOL_PACKAGE_PATH,
    REPO_ROOT,
    REQUIRED_MODULES,
    WHEEL_BUILD_TIMEOUT_SECONDS,
    WHEEL_INSTALL_TIMEOUT_SECONDS,
    build_sdist,
    build_wheel,
    expected_protocol_fixture_members,
    expected_protocol_schema_members,
)
from tools.harness.source_files import SOURCE_FILES

#: The wire contract's major version token, spelled out rather than imported from
#: `protocol/session.py`: this module drives the **installed** service as a foreign client would, and
#: a request built from the server's own constants would agree with it by construction.
PROTOCOL_TOKEN = "xavet/1"

#: The five read-only methods the handshake must advertise, asserted as a **subset** of what the
#: installed service reports (extensibility rule 3: `methods` is an open capability list).
V1_READ_ONLY_METHODS = (
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)

#: One protocol schema and one framing fixture, read back out of the installed tree. Named here
#: because a `package-data` glob is silently wrong for a non-editable install until something
#: actually reads a resource from it, and the two globs (`schemas/*.json`, `fixtures/**`) fail
#: independently -- the second is the recursive one, so its probe is deliberately three levels deep.
PROBE_SCHEMA_STEM = "protocol-envelope-request"
PROBE_SCHEMA_ID = f"tag:tarandevich.org,2026:xavet:protocol:{PROBE_SCHEMA_STEM}:v1"
PROBE_FIXTURE_PARTS = ("fixtures", "framing", "accept", "handshake-request.bin")

# --------------------------------------------------------------------------
# Exact inventory: schemas/*.json, catalog/*.yaml, fixtures/** -- one
# separate exact-match assertion per data directory.
# --------------------------------------------------------------------------


def test_wheel_contains_exactly_the_declared_schema_files(wheel_names):
    """Exact, as it always was -- restated as "the baseline set, plus exactly the declared deltas".

    M3B-1a Task 1 converted the literal rather than growing it: `EXPECTED_SCHEMA_FILES == 16` is a
    pin several milestone acceptance suites assert counts against, so an arxml schema joins the
    shipped set through `EXPECTED_ARXML_SCHEMAS`, an M3A-1 session schema through
    `EXPECTED_SESSION_SCHEMAS`, and neither by being added to the baseline.

    The name no longer states a count. It said "nine" while the baseline was sixteen and the shipped
    set nineteen, which is the failure mode a delta-set conversion invites: the assertion moves with
    the code and the name it is read by does not.
    """
    present = {
        Path(n).name
        for n in wheel_names
        if n.startswith("tools/assessment/schemas/") and n.endswith(".json")
    }
    assert present == EXPECTED_SCHEMA_FILES | EXPECTED_ARXML_SCHEMAS | EXPECTED_SESSION_SCHEMAS
    assert EXPECTED_SCHEMA_FILES <= present


def test_wheel_contains_exactly_the_declared_catalog_yaml_files(wheel_names):
    present = {
        Path(n).name
        for n in wheel_names
        if n.startswith("tools/assessment/catalog/") and n.endswith(".yaml")
    }
    assert present == EXPECTED_CATALOG_FILES


def test_wheel_contains_exactly_the_nine_fixture_files(wheel_names):
    """The same conversion as the schema inventory above, for the recursive `fixtures/**` glob --
    the one that silently ships nothing at all if it is written `fixtures/*`."""
    prefix = "tools/assessment/"
    present = {n[len(prefix) :] for n in wheel_names if n.startswith(prefix + "fixtures/")}
    assert present == EXPECTED_FIXTURE_FILES | EXPECTED_ARXML_FIXTURES
    assert EXPECTED_FIXTURE_FILES <= present


# --------------------------------------------------------------------------
# Presence (subset) check: required Python modules, governed by `packages`
# rather than `package-data`.
# --------------------------------------------------------------------------


def test_wheel_contains_all_required_python_modules(wheel_names):
    present = set(wheel_names)
    missing = REQUIRED_MODULES - present
    assert missing == set(), f"wheel is missing required module(s): {sorted(missing)}"


#: M3A-2b's four record schemas and two modules, named here rather than derived from the delta sets
#: they were declared in. The two checks above are set equalities *against those same sets*, so
#: they would agree with a declaration that was itself wrong -- an undeclared file fails them, a
#: misdeclared one does not. This is the independent copy that makes "the milestone's own artifacts
#: are in the distribution" a claim about the wheel rather than about the inventory.
M3A2B_SCHEMAS = {
    "input-checkpoint-record.schema.json",
    "checkpoint-record.schema.json",
    "evidence-resolution-record.schema.json",
    "gate-execution-record.schema.json",
}
M3A2B_MODULES = {
    "tools/assessment/input_checkpoint.py",
    "tools/assessment/workbench/checkpoint_service.py",
}


def test_wheel_carries_the_m3a2b_records_and_modules(wheel_names):
    """The four schemas ship through the `schemas/*.json` `package-data` glob and the two modules
    through the `packages` list -- two different mechanisms, each of which fails by *omission* and
    neither of which a source checkout can prove.

    It matters most for the schemas: every record a checkpoint verb writes is validated, and every
    record `checkpoint_records` reads is re-validated, through the offline registry, so a schema
    missing from the wheel leaves an editable install perfectly healthy and every non-editable one
    unable to record a single checkpoint.
    """
    present_schemas = {
        Path(n).name
        for n in wheel_names
        if n.startswith("tools/assessment/schemas/") and n.endswith(".json")
    }

    assert M3A2B_SCHEMAS <= present_schemas
    assert M3A2B_MODULES <= set(wheel_names)
    # And they reached the wheel by being declared, not by a glob that happens to be wide enough.
    assert M3A2B_SCHEMAS <= EXPECTED_SESSION_SCHEMAS
    assert M3A2B_MODULES <= REQUIRED_MODULES
    # The baseline literal stayed where it was: a session schema joins the shipped set through the
    # named delta, never by growing the count several milestone suites assert against.
    assert not (M3A2B_SCHEMAS & EXPECTED_SCHEMA_FILES)


#: M3C's three schemas, one catalog file and six modules: the same independent copy, for the same
#: reason.
M3C_SCHEMAS = {
    "comparison-record.schema.json",
    "assessment-report.schema.json",
    "report-record.schema.json",
}
M3C_CATALOG_FILES = {"finding-mapping.yaml"}
M3C_MODULES = {
    "tools/assessment/finding_mapping.py",
    "tools/assessment/verdicts.py",
    "tools/assessment/report.py",
    "tools/assessment/workbench/comparison_service.py",
    "tools/assessment/workbench/report_assembly.py",
    "tools/assessment/workbench/report_service.py",
}


def test_wheel_carries_the_m3c_records_catalog_and_modules(wheel_names):
    """As above, with a third mechanism: the mapping ships through the `catalog/*.yaml` glob.

    `run_comparison` maps the findings before it writes, so a wheel without the catalog file can record
    no comparison at all.
    """
    members = set(wheel_names)

    assert {f"tools/assessment/schemas/{name}" for name in M3C_SCHEMAS} <= members
    assert {f"tools/assessment/catalog/{name}" for name in M3C_CATALOG_FILES} <= members
    assert M3C_MODULES <= members
    # Declared, and in the delta rather than the baseline.
    assert M3C_SCHEMAS <= EXPECTED_SESSION_SCHEMAS
    assert M3C_CATALOG_FILES <= EXPECTED_CATALOG_FILES
    assert M3C_MODULES <= REQUIRED_MODULES
    assert not (M3C_SCHEMAS & EXPECTED_SCHEMA_FILES)


# --------------------------------------------------------------------------
# The protocol package's own resources (M2Db-1, Task 8). Exact, like the
# assessment data directories above and for the same reason -- these are
# `package-data` globs, the one part of the distribution that fails by
# *omission* -- but kept in their own inventory: the protocol is a normative
# interface contract, never a normative assessment artifact.
# --------------------------------------------------------------------------


def test_wheel_contains_exactly_the_declared_protocol_schemas(wheel_names):
    prefix = f"{PROTOCOL_PACKAGE_PATH}/schemas/"
    present = {n for n in wheel_names if n.startswith(prefix)}
    assert present == expected_protocol_schema_members()


def test_wheel_contains_exactly_the_declared_protocol_fixtures(wheel_names):
    # `fixtures/**` is the recursive glob, and the one that silently ships an empty directory tree
    # if it is written `fixtures/*` -- so the assertion is exact over every nested category
    # (`schema/valid`, `schema/invalid`, `framing/accept`, `framing/reject`, `framing/eof-tail`),
    # not a count and not a presence check on one of them.
    prefix = f"{PROTOCOL_PACKAGE_PATH}/fixtures/"
    present = {n for n in wheel_names if n.startswith(prefix)}
    assert present == expected_protocol_fixture_members()


def test_the_wheels_protocol_modules_are_exactly_the_declared_ones(wheel_names):
    """Every protocol module tasks 2-7 added is declared, and nothing else slipped in.

    The delta sets grow in the task that adds the file they name ("staged expectations"), so by
    task 8 this is a *verification*, not a backfill -- and it is stated against the built artifact
    rather than against the source tree, which `test_m2da_acceptance_inventory.py` already scans.
    The two can disagree: a module present on disk but in an unregistered package is simply absent
    here.
    """
    prefix = f"{PROTOCOL_PACKAGE_PATH}/"
    marker = f"{prefix}__init__.py"
    present = {n for n in wheel_names if n.startswith(prefix) and n.endswith(".py")}

    assert present == EXPECTED_PROTOCOL_MODULES | {marker}
    # The package marker is deliberately *not* in `EXPECTED_PROTOCOL_MODULES` (it lives in
    # `EXPECTED_PROTOCOL_PACKAGE_MARKERS`), so its presence in the wheel is asserted separately
    # rather than by letting the two sets quietly merge here.
    assert marker not in EXPECTED_PROTOCOL_MODULES
    # And each one is in the shared required-module inventory the presence check above uses.
    assert EXPECTED_PROTOCOL_MODULES <= REQUIRED_MODULES


def test_the_wheels_arxml_modules_are_exactly_the_declared_ones(wheel_names):
    """M3B-1a's counterpart of the protocol check above, stated against the built artifact.

    `tools.assessment.arxml` is registered in `[tool.setuptools] packages` in the same task that
    creates it (that plan's task 2, not later), because an unregistered package is simply absent from
    every wheel however many modules the source tree holds -- and the source-tree scan in
    `test_m2da_acceptance_inventory.py` cannot see the difference.

    Empty on both sides at task 1, which is what "the guards are reshaped, not pre-loaded" means
    here: the package marker is expected via `EXPECTED_ARXML_PACKAGE_MARKERS` rather than spliced in
    literally, so this assertion is already the right shape when task 2 fills both sets.
    """
    prefix = f"{ARXML_PACKAGE_PATH}/"
    present = {n for n in wheel_names if n.startswith(prefix) and n.endswith(".py")}

    assert present == EXPECTED_ARXML_MODULES | EXPECTED_ARXML_PACKAGE_MARKERS
    # The two delta sets stay unmerged: a marker is never an inventory entry (see
    # `test_m2da_acceptance_inventory.py::test_the_two_arxml_module_delta_sets_cannot_be_merged_by_mistake`).
    assert f"{prefix}__init__.py" not in EXPECTED_ARXML_MODULES
    # And each substantive module is in the shared required-module inventory the presence check
    # above uses -- declared in `REQUIRED_MODULES` and in the delta set, in the same commit.
    assert EXPECTED_ARXML_MODULES <= REQUIRED_MODULES


def test_the_wheels_compare_modules_are_exactly_the_declared_ones(wheel_names):
    """M3B-2a's counterpart of the two checks above, and the assertion that makes "the comparator
    ships" a test rather than an eyeball.

    The subset check further up (`test_wheel_contains_all_required_python_modules`) cannot make it:
    a subset assertion passes for a package that is present, absent, or half-present, and the one
    failure mode being guarded against here is precisely a package nobody registered in
    `[tool.setuptools] packages` -- whose modules are then absent from every wheel, however many the
    source tree holds, with no source-tree scan able to see the difference. So the claim is stated
    exactly, against the built artifact, and against `compare/`'s own path: a module living
    elsewhere could never satisfy it.
    """
    prefix = f"{COMPARE_PACKAGE_PATH}/"
    present = {n for n in wheel_names if n.startswith(prefix) and n.endswith(".py")}

    assert present == EXPECTED_COMPARE_MODULES | EXPECTED_COMPARE_PACKAGE_MARKERS
    # Non-vacuity: the equality above would hold just as well between two empty sets, which is
    # exactly the state an unregistered package produces.
    assert EXPECTED_COMPARE_MODULES
    # The two delta sets stay unmerged, for the reason the arxml pair does: one guard filters
    # package markers out of its scan and another deliberately reads them.
    assert f"{prefix}__init__.py" not in EXPECTED_COMPARE_MODULES
    # And each substantive module is in the shared required-module inventory the presence check
    # above uses -- declared in `REQUIRED_MODULES` and in the delta set, in the same commit.
    assert EXPECTED_COMPARE_MODULES <= REQUIRED_MODULES


def test_the_wheel_carries_the_allowlisted_fixture_schemas_and_no_other_xsd(wheel_names):
    """The licensing rule, restated against the *distribution* (M3B-1a, task 3).

    `test_arxml_schema_source.py` states it against the repository -- no `.xsd` is tracked by git
    outside `tools/assessment/fixtures/arxml/schema/`. That is the rule that matters for what gets
    committed, and it says nothing at all about what gets *shipped*: a package-data glob is free to
    sweep up a gitignored licensed schema sitting in an operator's checkout, and the resulting wheel
    would redistribute it. So the distribution is asserted separately and exactly: the twelve
    project-authored fixtures, and no other `.xsd` member anywhere in the archive.
    """
    allowlist_prefix = "tools/assessment/fixtures/arxml/schema/"
    shipped = {n for n in wheel_names if n.endswith(".xsd")}
    expected = {
        f"tools/assessment/{path}" for path in EXPECTED_ARXML_FIXTURES if path.endswith(".xsd")
    }

    assert shipped == expected
    assert expected, "no fixture schema is declared, so this assertion would hold vacuously"
    assert all(name.startswith(allowlist_prefix) for name in shipped)


def test_the_wheel_holds_no_file_made_from_autosar_material(built_wheel: Path):
    """Under any name. The exact inventory above holds the names under `fixtures/` only."""
    with zipfile.ZipFile(built_wheel) as wheel:
        members = {name: hashlib.sha256(wheel.read(name)).hexdigest() for name in wheel.namelist()}
    built = {file.sha256 for file in SOURCE_FILES}

    assert members
    assert [name for name, digest in members.items() if digest in built] == []


# --------------------------------------------------------------------------
# The Node client never ships inside the Python wheel (M2Db-1, Task 8).
# --------------------------------------------------------------------------

#: Node/TypeScript/VS Code scaffolding, by exact filename and by suffix.
#:
#: `test_m2da_acceptance_inventory.py` states the *repository* rule -- this scaffolding is confined
#: to `clients/vscode/` -- and applies it to the wheel as a corollary. This module states the
#: *distribution* rule directly, because it is a different claim with a different lifetime: the
#: acceptance suite is milestone-scoped, and "the Python wheel carries no Node artifact" must outlive
#: it. Stated as its own predicate so the non-vacuity check below exercises the mechanism.
_NODE_ARTIFACT_NAMES = frozenset(
    {"package.json", "package-lock.json", "tsconfig.json", ".vscodeignore"}
)
_NODE_ARTIFACT_SUFFIXES = frozenset({".ts", ".vsix"})


def _node_artifacts(paths) -> list:
    return sorted(
        name
        for name in paths
        if PurePosixPath(name).name in _NODE_ARTIFACT_NAMES
        or PurePosixPath(name).suffix in _NODE_ARTIFACT_SUFFIXES
    )


def test_wheel_contains_no_node_or_vs_code_artifacts(wheel_names):
    assert _node_artifacts(wheel_names) == []
    # Non-vacuous: the member list really did enumerate the archive.
    assert "pyproject.toml" not in wheel_names  # a wheel carries built content, not the build file
    assert f"{PROTOCOL_PACKAGE_PATH}/__init__.py" in wheel_names


def test_the_wheel_node_artifact_guard_still_rejects_each_artifact_kind():
    """Non-vacuity: every banned name and suffix is really banned, wherever it sits in the archive.

    Unlike the repository rule, this one has no permitted location -- there is no `clients/vscode/`
    inside a Python wheel -- so a path under that prefix is a violation here too.
    """
    assert _node_artifacts(["clients/vscode/package.json"]) == ["clients/vscode/package.json"]
    assert _node_artifacts(
        [
            f"{PROTOCOL_PACKAGE_PATH}/framing.ts",
            "tsconfig.json",
            "package-lock.json",
            ".vscodeignore",
            "xavet.vsix",
            f"{PROTOCOL_PACKAGE_PATH}/framing.py",
        ]
    ) == [
        ".vscodeignore",
        "package-lock.json",
        f"{PROTOCOL_PACKAGE_PATH}/framing.ts",
        "tsconfig.json",
        "xavet.vsix",
    ]


# --------------------------------------------------------------------------
# The build itself: safe to start from several processes at once.
# --------------------------------------------------------------------------

_SIMULTANEOUS_BUILDS = 4

_BUILD_ONE_WHEEL = """\
import sys
from pathlib import Path

from tools.assessment.tests._wheel_inventory import build_wheel

print(build_wheel(Path(sys.argv[1])).name)
"""


def test_wheels_built_at_the_same_time_do_not_break_each_other(tmp_path: Path):
    """`pip wheel` works inside the `build/` of the directory it builds from, so two builds in one
    directory break each other, and `pytest -n` has a `built_wheel` per worker process. Separate
    processes here, because that is what the workers are. Each has a temporary directory of its own,
    as two runs started from different environments do."""

    def build(number: int) -> subprocess.CompletedProcess:
        dest_dir = tmp_path / str(number)
        temp_dir = dest_dir / "tmp"
        temp_dir.mkdir(parents=True)
        return subprocess.run(
            [sys.executable, "-c", _BUILD_ONE_WHEEL, str(dest_dir)],
            cwd=REPO_ROOT,
            env={**os.environ, "TMPDIR": str(temp_dir)},
            capture_output=True,
            text=True,
            # More than the limit of the build itself, which ends first and says more.
            timeout=2 * WHEEL_BUILD_TIMEOUT_SECONDS,
            check=False,
        )

    with ThreadPoolExecutor(_SIMULTANEOUS_BUILDS) as pool:
        results = list(pool.map(build, range(_SIMULTANEOUS_BUILDS)))

    failures = [result.stderr for result in results if result.returncode != 0]
    assert not failures, f"{len(failures)} of {len(results)} builds failed:\n" + "\n".join(failures)
    assert len(list(tmp_path.glob("*/*.whl"))) == _SIMULTANEOUS_BUILDS


@pytest.fixture
def small_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small project in the place of the checkout. Only the test that asked for it uses it, so a
    change there comes from the build and not from another worker."""
    checkout = tmp_path / "checkout"
    (checkout / "tools").mkdir(parents=True)
    for name, text in {
        "pyproject.toml": (
            '[project]\nname = "small"\nversion = "1"\n'
            '[build-system]\nrequires = ["setuptools"]\n'
            'build-backend = "setuptools.build_meta"\n'
            '[tool.setuptools]\npackages = ["tools"]\npackage-data = {tools = ["*.yaml"]}\n'
        ),
        "tools/__init__.py": "",
    }.items():
        (checkout / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(_wheel_inventory, "REPO_ROOT", checkout)
    return checkout


def _change_times(folder: Path) -> dict:
    """A directory gets a new time also when something is made in it and removed again."""
    return {
        path.relative_to(folder).as_posix(): path.stat().st_ctime_ns
        for path in (folder, *folder.rglob("*"))
    }


@pytest.mark.parametrize("build", [build_wheel, build_sdist])
def test_a_build_changes_nothing_in_the_checkout(build, small_checkout: Path, tmp_path: Path):
    """A test in another worker may read the checkout at any moment of the build."""
    before = _change_times(small_checkout)

    build(tmp_path)

    after = _change_times(small_checkout)
    names = before.keys() | after.keys()
    changed = sorted(name for name in names if before.get(name) != after.get(name))
    assert not changed, f"the build made, changed or removed: {changed}"


def test_a_build_takes_what_an_earlier_one_left_in_the_checkout(
    small_checkout: Path, tmp_path: Path
):
    """As a build in the checkout does. Else the tests of the contents would pass while a wheel that
    somebody builds there holds a file that must not go out."""
    for name, text in {
        "build/lib/tools/left.yaml": "",
        "small.egg-info/SOURCES.txt": "closed/named.txt\n",
        "closed/named.txt": "",
    }.items():
        (small_checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (small_checkout / name).write_text(text, encoding="utf-8")

    with zipfile.ZipFile(build_wheel(tmp_path)) as wheel:
        assert "tools/left.yaml" in wheel.namelist()
    with tarfile.open(build_sdist(tmp_path)) as archive:
        assert "small-1/closed/named.txt" in archive.getnames()


# --------------------------------------------------------------------------
# Distribution identity: the built wheel's own name and console entry point.
# `build_wheel` finds the artifact by `glob("*.whl")`, so nothing else in the
# suite pins which distribution was actually built.
# --------------------------------------------------------------------------


def _declared_project() -> dict:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]


def _declared_version() -> str:
    """`[project].version` as declared in `pyproject.toml`.

    Read rather than hard-coded: the rename deliberately deferred the version decision (plan D2), so
    pinning `0.1.0` here would turn the first version bump into a packaging failure with a message
    about the wrong subject. The distribution *name* stays a literal -- that one is the assertion.
    """
    return _declared_project()["version"]


def test_built_wheel_is_the_xavet_distribution_at_the_declared_version(wheel_names):
    # Asserted on the `.dist-info/` member rather than on `built_wheel.name`: both are generated
    # from the same `[project]` metadata, so the filename cannot disagree with it, and the member
    # additionally proves the metadata is what actually shipped *inside* the archive.
    expected = f"xavet-{_declared_version()}.dist-info"
    dist_info_dirs = {n.split("/", 1)[0] for n in wheel_names if ".dist-info/" in n}
    assert dist_info_dirs == {expected}, (
        f"wheel does not carry exactly one {expected}/ member; found: {sorted(dist_info_dirs)}"
    )


#: How the metadata of both distributions names the licence and its files.
LICENCE_FILES = ("LICENSE", "NOTICE")
LICENCE_METADATA = [
    "License-Expression: Apache-2.0",
    *(f"License-File: {name}" for name in LICENCE_FILES),
]


def _licence_lines(metadata: bytes) -> list[str]:
    return [line for line in metadata.decode("utf-8").splitlines() if line.startswith("License")]


def test_the_built_wheel_carries_the_licence_and_the_notice_and_names_them(built_wheel: Path):
    dist_info = f"xavet-{_declared_version()}.dist-info"
    with zipfile.ZipFile(built_wheel) as zf:
        shipped = {name: zf.read(f"{dist_info}/licenses/{name}") for name in LICENCE_FILES}
        metadata = zf.read(f"{dist_info}/METADATA")

    assert shipped == {name: (REPO_ROOT / name).read_bytes() for name in LICENCE_FILES}
    assert _licence_lines(metadata) == LICENCE_METADATA


def test_the_source_distribution_carries_them_too_and_nothing_made_from_autosar_material(
    tmp_path: Path,
):
    folder = f"xavet-{_declared_version()}"
    with tarfile.open(build_sdist(tmp_path)) as archive:
        members = {
            member.name: archive.extractfile(member).read()
            for member in archive.getmembers()
            if member.isfile()
        }

    for name in LICENCE_FILES:
        assert members[f"{folder}/{name}"] == (REPO_ROOT / name).read_bytes()
    assert _licence_lines(members[f"{folder}/PKG-INFO"]) == LICENCE_METADATA
    digests = {hashlib.sha256(content).hexdigest() for content in members.values()}
    assert not digests & {file.sha256 for file in SOURCE_FILES}


def test_the_client_and_the_distribution_name_the_same_licence():
    client = REPO_ROOT / "clients" / "vscode"
    package = json.loads((client / "package.json").read_text(encoding="utf-8"))
    lockfile = json.loads((client / "package-lock.json").read_text(encoding="utf-8"))

    assert _declared_project()["license"] == "Apache-2.0"
    assert package["license"] == _declared_project()["license"]
    # `npm ci` does not compare this field, so a stale copy would go unnoticed.
    assert lockfile["packages"][""]["license"] == package["license"]


def test_the_built_wheel_needs_no_validator_outside_the_xsd_extra(built_wheel: Path, wheel_names):
    """The optional-extra claim, stated against the *distribution* rather than against the source.

    `test_arxml_schema_source.py` reads `pyproject.toml` and the dev lock file; neither is what a
    user installs, and neither says anything on a machine where the extra happens to be present --
    which is precisely the machine M3B-1a task 7 is run on. The wheel's own `METADATA` is the
    contract every `pip install xavet` obeys: `xmlschema` may appear only behind
    `extra == "xsd"`, and the extra must actually be declared, or `pip install xavet[xsd]` would
    install nothing while reporting success.
    """
    members = [n for n in wheel_names if fnmatch.fnmatch(n, "*.dist-info/METADATA")]
    assert len(members) == 1, f"expected exactly one METADATA, found: {members}"

    with zipfile.ZipFile(built_wheel) as zf:
        metadata = zf.read(members[0]).decode("utf-8")

    requirements = [
        line.split(":", 1)[1].strip()
        for line in metadata.splitlines()
        if line.startswith("Requires-Dist:")
    ]
    core = [line for line in requirements if "extra ==" not in line]
    behind_the_extra = [line for line in requirements if 'extra == "xsd"' in line]

    assert not any("xmlschema" in line.lower() for line in core), core
    assert "Provides-Extra: xsd" in metadata.splitlines()
    assert any(line.lower().startswith("xmlschema") for line in behind_the_extra), requirements
    # The floor as the *metadata* spells it: setuptools normalizes a specifier set and is free to
    # reorder it, so the clause is asserted rather than the literal `pyproject` string.
    assert any(">=3.3" in line for line in behind_the_extra), behind_the_extra


#: The `xsd` extra's version floor, spelled exactly as the three places that must agree spell it.
#: The floor is measured rather than conventional: on `xmlschema` 2.5.1 and 3.2.0 the operator's
#: real AUTOSAR R22-11 closure exceeds the library's own model-depth check and *every* document is
#: `blocked` / `schema-incomplete`, with nothing saying the validator is the cause; 3.3.0 and later
#: reproduce the committed reference record exactly.
_XSD_REQUIREMENT = "xmlschema>=3.3,<5"


def test_the_xsd_extras_version_floor_is_the_same_one_in_every_place_that_states_it():
    """Three statements of one floor -- the extra, the code that enforces it at run time and the
    README -- and no mechanism keeps them equal but this test.

    The failure this guards against is not cosmetic: a floor that admits a version on which every
    document comes back `blocked` is a milestone-wide capability loss that no suite would show,
    because CI has neither the schema nor the extra. The previous floor (`>=2.5`) was exactly that.
    """
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = pyproject["project"]["optional-dependencies"]["xsd"]

    assert declared == [_XSD_REQUIREMENT]

    floor = tuple(int(part) for part in _XSD_REQUIREMENT.split(">=")[1].split(",")[0].split("."))
    assert schema_validation.MINIMUM_XMLSCHEMA_VERSION == floor

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert f"`{_XSD_REQUIREMENT}`" in readme
    # And the superseded floor is gone from both texts, so a stale sentence cannot survive beside
    # a corrected declaration.
    for text in (readme, (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")):
        assert "xmlschema>=2.5" not in text


def _parse_entry_points(entry_points: str) -> configparser.ConfigParser:
    """`entry_points.txt` bytes, parsed the one way every assertion here parses them.

    Shared with the non-vacuity test below so that test exercises the real mechanism rather than
    restating the literal. `optionxform` is neutered because entry-point names are case-sensitive
    and `configparser` lowercases option names by default -- which would quietly make `XAVET` pass.
    """
    parser = configparser.ConfigParser()
    parser.optionxform = str
    parser.read_string(entry_points)
    return parser


def test_wheel_registers_exactly_the_declared_console_entry_points(built_wheel: Path, wheel_names):
    # Located by pattern rather than by exact key so a wrong distribution name fails as a readable
    # identifier assertion below, not as a `KeyError` out of `zipfile`.
    members = [n for n in wheel_names if fnmatch.fnmatch(n, "*.dist-info/entry_points.txt")]
    assert len(members) == 1, f"expected exactly one entry_points.txt, found: {members}"

    with zipfile.ZipFile(built_wheel) as zf:
        entry_points = zf.read(members[0]).decode("utf-8")

    # Parsed and compared for *equality*, not searched for a substring: "the expected scripts are
    # present" would still pass with an undeclared console script registered beside them, which is
    # exactly what D1 forbids. Scoped to `console_scripts` on purpose -- D1 forbids an undeclared
    # *command*, so another entry-point group appearing later is not this test's business.
    parser = _parse_entry_points(entry_points)
    assert parser.has_section("console_scripts"), (
        f"wheel declares no console_scripts group; found: {parser.sections()}"
    )
    assert dict(parser["console_scripts"]) == EXPECTED_CONSOLE_SCRIPTS

    # M2Db-1 task 8: the protocol server is a real second *command*, and it points at `server:main`
    # -- the function whose return value the generated wrapper turns into the process exit code.
    assert set(parser["console_scripts"]) == {"xavet", "xavet-service"}

    # Hard cutover (XAVET rename, D1): no `a3se` console alias ships alongside them. Kept as a raw
    # text scan too -- it reads the bytes that shipped, independently of how they parse.
    assert "a3se" not in entry_points


def test_the_console_script_guard_still_rejects_an_undeclared_script():
    """Non-vacuity for the one M2Da exact inventory M2Db-1 left exact.

    Every other exact pin became "M2Da's set plus a declared delta"; this one stayed an exact dict
    comparison through task 8, which merely *extended* it by the one script it registered. A console
    script is a command name in the user's PATH -- the one part of the distribution's surface where
    "and whatever else showed up" is never acceptable -- so the guard is proved still to bite against
    a third script, and still to notice a *missing* one. Driven through the same parse-then-compare
    path the real assertion uses, on synthetic `entry_points.txt` bytes, so it exercises the
    mechanism rather than restating the literal.
    """
    both = (
        "[console_scripts]\n"
        "xavet = tools.assessment.workbench.cli.main:main\n"
        "xavet-service = tools.assessment.workbench.protocol.server:main\n"
    )
    extra = _parse_entry_points(
        both + "xavet-daemon = tools.assessment.workbench.protocol.server:main\n"
    )
    assert dict(extra["console_scripts"]) != EXPECTED_CONSOLE_SCRIPTS
    assert set(extra["console_scripts"]) - set(EXPECTED_CONSOLE_SCRIPTS) == {"xavet-daemon"}

    # ... and the same comparison catches a script that stopped shipping, which is how a renamed or
    # dropped entry point would otherwise land silently.
    dropped = _parse_entry_points(
        "[console_scripts]\nxavet = tools.assessment.workbench.cli.main:main\n"
    )
    assert dict(dropped["console_scripts"]) != EXPECTED_CONSOLE_SCRIPTS

    # ... and a script pointed at the wrong callable, which no name-only check would notice.
    retargeted = _parse_entry_points(both.replace("protocol.server:main", "protocol.dispatch:main"))
    assert dict(retargeted["console_scripts"]) != EXPECTED_CONSOLE_SCRIPTS

    # The declared pair itself passes, so the guard is not simply refusing everything.
    assert dict(_parse_entry_points(both)["console_scripts"]) == EXPECTED_CONSOLE_SCRIPTS


# --------------------------------------------------------------------------
# Install into a temp --target dir and import/validate from a subprocess,
# proving the wheel is actually importable and resolvable once installed
# (not just present as source under test).
# --------------------------------------------------------------------------


_SUBPROCESS_CHECK_SCRIPT = textwrap.dedent(
    """
    import sys

    import yaml

    from tools.assessment import resolver, schema
    from importlib import resources

    registry = resolver.build_registry()
    assert registry is not None, "resolver.build_registry() returned None"

    fixture_text = (
        resources.files("tools.assessment")
        .joinpath("fixtures", "sut-profiles", "architecture-only.yaml")
        .read_text(encoding="utf-8")
    )
    profile = yaml.safe_load(fixture_text)

    result = schema.validate_data(
        profile, "sut-profile", source_label="<installed-wheel fixture>"
    )
    assert result.ok, result.format_report()

    print("INSTALLED_WHEEL_IMPORT_AND_VALIDATION_OK")
    """
)


#: The protocol half of the same question (M2Db-1, Task 8). Three separate claims, because they fail
#: separately: the `schemas/*.json` glob shipped, the recursive `fixtures/**` glob shipped, and the
#: server's own `importlib.resources` loader finds them where they really are. The last one is the
#: point -- `session.load_schema` is what every frame is validated by, and a path computed relative
#: to `session.py` would pass in a checkout and fail in every wheel install.
#:
#: `sys.argv[1]` is the install target: the resolved package location is asserted to be *inside* it,
#: so a run that silently fell back to this checkout fails loudly instead of proving nothing.
_PROTOCOL_RESOURCE_CHECK_SCRIPT = textwrap.dedent(
    """
    import json
    import sys
    from importlib import resources

    install_target = sys.argv[1]
    package = resources.files("tools.assessment.workbench.protocol")
    assert str(package).startswith(install_target), (
        "the protocol package resolved outside the install target -- this run proves nothing "
        "about the wheel: " + str(package)
    )

    schema_text = (
        package.joinpath("schemas", sys.argv[2] + ".schema.json").read_text(encoding="utf-8")
    )
    schema = json.loads(schema_text)
    assert schema["$id"] == sys.argv[3], schema.get("$id")

    fixture = package.joinpath(*sys.argv[4:]).read_bytes()
    assert fixture.endswith(b"\\n"), repr(fixture[-16:])
    assert json.loads(fixture.decode("utf-8"))["method"] == "session.initialize", repr(fixture)

    from tools.assessment.workbench.protocol import session

    assert session.load_schema(sys.argv[2]) == schema
    assert str(sys.modules["tools.assessment.workbench.protocol.session"].__file__).startswith(
        install_target
    )

    print("INSTALLED_WHEEL_PROTOCOL_RESOURCES_OK")
    """
)

#: One handshake, as a foreign client would send it: raw bytes, built here rather than through
#: `framing.encode_frame`, because a request the server generated for itself would agree with the
#: server by construction and prove nothing about the wire.
_HANDSHAKE_REQUEST = (
    json.dumps(
        {
            "protocol": PROTOCOL_TOKEN,
            "id": "1",
            "method": "session.initialize",
            "params": {"client": "packaging-test", "client_version": "0.1.0"},
        },
        separators=(",", ":"),
    ).encode("utf-8")
    + b"\n"
)


@pytest.fixture(scope="module")
def install_target(built_wheel: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The wheel, installed into a temp `--target` directory, once per module.

    `--no-deps` on purpose: the point is that *this* distribution is complete and importable, and
    the subprocesses below reach its declared dependencies through the ambient environment the test
    run already has. Module-scoped because three tests need an installed tree and `pip install` is
    the second most expensive thing this module does.
    """
    target = tmp_path_factory.mktemp("wheel-install-target")
    install_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(target),
            str(built_wheel),
        ],
        capture_output=True,
        text=True,
        timeout=WHEEL_INSTALL_TIMEOUT_SECONDS,
        check=False,
    )
    assert install_result.returncode == 0, (
        f"wheel install failed (exit {install_result.returncode})\n"
        f"--- stdout ---\n{install_result.stdout}\n--- stderr ---\n{install_result.stderr}"
    )
    return target


def _installed_environment(install_target: Path) -> dict:
    """An environment whose only route to `tools` is the installed tree.

    The inherited `PYTHONPATH` is *dropped*, not extended: this checkout (or an editable install
    pointing at it) is exactly what these tests must not be able to fall back to.
    """
    return {
        **{k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        "PYTHONPATH": str(install_target),
    }


def _run_against_installed_wheel(
    install_target: Path, name: str, script: str, arguments=()
) -> subprocess.CompletedProcess:
    """Run `script` in a subprocess that can see only the installed tree."""
    script_path = install_target.parent / name
    script_path.write_text(script, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(script_path), *arguments],
        capture_output=True,
        text=True,
        env=_installed_environment(install_target),
        timeout=60,
        check=False,
    )


def test_installed_wheel_is_importable_and_validates_a_fixture_from_a_subprocess(
    install_target: Path,
):
    check_result = _run_against_installed_wheel(
        install_target, "check_installed_wheel.py", _SUBPROCESS_CHECK_SCRIPT
    )
    assert check_result.returncode == 0, (
        f"subprocess import/validation against the installed wheel failed "
        f"(exit {check_result.returncode})\n"
        f"--- stdout ---\n{check_result.stdout}\n--- stderr ---\n{check_result.stderr}"
    )
    assert "INSTALLED_WHEEL_IMPORT_AND_VALIDATION_OK" in check_result.stdout


def test_installed_wheel_serves_protocol_schemas_and_fixtures_from_the_installed_location(
    install_target: Path,
):
    """The protocol resources are read back **from the wheel**, not from this source tree.

    A packaging test that only listed archive members would pass with a `package-data` glob that
    shipped the files somewhere `importlib.resources` never looks. This one asks the server's own
    loader for a schema and gets the same document the archive carries -- in a subprocess whose
    `sys.path` cannot reach the checkout, which is the only way to tell the two apart.
    """
    check_result = _run_against_installed_wheel(
        install_target,
        "check_installed_protocol_resources.py",
        _PROTOCOL_RESOURCE_CHECK_SCRIPT,
        [str(install_target), PROBE_SCHEMA_STEM, PROBE_SCHEMA_ID, *PROBE_FIXTURE_PARTS],
    )
    assert check_result.returncode == 0, (
        f"the installed wheel could not serve its protocol resources "
        f"(exit {check_result.returncode})\n"
        f"--- stdout ---\n{check_result.stdout}\n--- stderr ---\n{check_result.stderr}"
    )
    assert "INSTALLED_WHEEL_PROTOCOL_RESOURCES_OK" in check_result.stdout


def _console_script(install_target: Path, name: str) -> Path:
    """The generated wrapper `pip install --target` writes for one `[project.scripts]` entry.

    Looked up on disk rather than assumed: `entry_points.txt` says what *should* be installed, and
    this says what was -- the difference being everything a client that spawns `xavet-service` off
    PATH depends on.
    """
    candidates = (
        install_target / "bin" / name,
        install_target / "Scripts" / f"{name}.exe",
        install_target / "Scripts" / name,
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise AssertionError(
        f"the installed tree has no {name!r} console script; looked at "
        f"{[str(c) for c in candidates]}"
    )


def test_installed_wheel_provides_a_working_xavet_service_console_script(install_target: Path):
    """`xavet-service` is installed as a command and completes a handshake over real pipes.

    The load-bearing word is *installed*. `python -m tools.assessment.workbench.protocol.server`
    already works from a checkout and is what `test_protocol_server.py` drives; nothing about it
    proves the console script exists, that its generated wrapper turns `main()`'s return value into
    an exit code, or that the schemas the handshake is validated against travelled with it. Driving
    the script is what proves all three at once -- and it is the exact shape M2Db-2's process
    manager will use, since that resolves an executable on PATH rather than an interpreter plus a
    module path.
    """
    script = _console_script(install_target, "xavet-service")

    finished = subprocess.run(
        [str(script)],
        input=_HANDSHAKE_REQUEST,
        capture_output=True,
        env=_installed_environment(install_target),
        timeout=60,
        check=False,
    )

    assert finished.returncode == 0, (
        f"xavet-service exited {finished.returncode}\n"
        f"--- stdout ---\n{finished.stdout!r}\n--- stderr ---\n{finished.stderr.decode()}"
    )
    # Stdout is frames and nothing else: exactly one whole line for the one request sent.
    assert finished.stdout.endswith(b"\n"), repr(finished.stdout[-80:])
    lines = finished.stdout.split(b"\n")[:-1]
    assert len(lines) == 1, f"expected one response frame, got {len(lines)}: {lines!r}"

    frame = json.loads(lines[0].decode("utf-8"))
    assert frame["protocol"] == PROTOCOL_TOKEN
    assert frame["id"] == "1"
    assert "error" not in frame, frame

    result = frame["result"]
    # The version the wheel's own metadata carries -- reachable only because the `.dist-info` was
    # installed alongside the modules, which a bare `PYTHONPATH` copy of the source tree would not be.
    assert result["server_version"] == _declared_version()
    assert result["protocol_version"]
    # A subset check, never an equality one: `methods` is an open capability list (extensibility
    # rule 3), and a packaging test asserting its exact membership would become the closed-set
    # assumption that rule exists to forbid.
    assert set(V1_READ_ONLY_METHODS) <= set(result["methods"]), result["methods"]


def test_the_installed_console_script_lookup_still_rejects_a_missing_script(install_target: Path):
    """Non-vacuity: `_console_script` finds a script because one is there, not because it always
    returns a path."""
    assert _console_script(install_target, "xavet").exists()
    with pytest.raises(AssertionError, match="no 'xavet-daemon' console script"):
        _console_script(install_target, "xavet-daemon")
