"""The profiles, workspaces and readers that the `test_plan_service*.py` files share.

A test takes its workspace from a factory: `built_raw()` copies a template that is built once per
process. `conftest.py` imports the fixtures. A test about the setup itself, or one that compares two
setups, calls `_raw_workspace` or `_materialized_workspace` and builds its own.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Callable, Iterator, Optional

import pytest

from tools.assessment.tests import _epb_reference_input, _epb_selection, _workbench_fixtures
from tools.assessment.tests._report_session import _left_alone
from tools.assessment.tests._workspaces import _initialized as _init
from tools.assessment.workbench import frozen_bundle, storage
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.intake_service import import_profile, import_reference_material
from tools.assessment.workbench.plan_service import (
    REVIEW_RECORD_OBJECT_NAME,
    build_plan,
    review_plan,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

ACTOR = "assessor-1"

#: A fixed instant, so a build is reproducible without stubbing a clock.
DETECTED_AT = "2026-07-30T09:00:00Z"

_REFERENCE_INPUT_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"

_RAW_PROFILE = "g0-chat-only"
_MATERIALIZED_PROFILE = "incomplete-profile"


# --------------------------------------------------------------------------
# shared scaffolding: a workspace ready to build, in either intake mode
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_profile() -> dict:
    """The profile the raw mode is exercised with: its selected facts need no ARXML resolution."""
    return _epb_selection.load_profile(_RAW_PROFILE)


@pytest.fixture(scope="module")
def materialized_profile() -> dict:
    """The ARXML-dependent, architecture-scope profile -- M3's primary scenario, and the only real
    EPB fixture that produces any `assessability_finding_drafts` (exactly three)."""
    return _epb_selection.load_profile(_MATERIALIZED_PROFILE)


@pytest.fixture(scope="module")
def materialized_pair() -> tuple[dict, dict]:
    """The committed M2b2 reference-input package for `incomplete-profile` -- a real materialized
    package produced by the real `build_reference_input_package` pipeline."""
    return _load_materialized_pair()


def _load_materialized_pair() -> tuple[dict, dict]:
    return (
        _epb_selection.load_yaml(_REFERENCE_INPUT_DIR / "incomplete-profile.manifest.yaml"),
        _epb_selection.load_yaml(_REFERENCE_INPUT_DIR / "incomplete-profile.payload.yaml"),
    )


def _raw_workspace(
    tmp_path,
    raw_profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    *,
    name: str = "raw-ws",
    profile: Optional[dict] = None,
    source_docs: Optional[dict] = None,
) -> Path:
    """A workspace with a profile and **raw-mode** reference material imported."""
    root = _init(tmp_path, name)
    assert import_profile(root, profile or raw_profile, actor=ACTOR).ok
    result = import_reference_material(
        root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs if source_docs is None else source_docs,
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return root


def _materialized_workspace(
    tmp_path,
    materialized_profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    materialized_pair,
    *,
    name: str = "mat-ws",
    profile: Optional[dict] = None,
) -> Path:
    """A workspace with a profile and **materialized-mode** reference material imported."""
    root = _init(tmp_path, name)
    assert import_profile(root, profile or materialized_profile, actor=ACTOR).ok
    result = import_reference_material(
        root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        materialized_manifest=materialized_pair[0],
        materialized_payload=materialized_pair[1],
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return root


# --------------------------------------------------------------------------
# templates, built once per process, and the factories that copy them
# --------------------------------------------------------------------------


def _epb_reference() -> tuple[dict, dict, bytes]:
    """What `epb_manifest`, `epb_rpc` and `epb_manifest_bytes` hold. Those fixtures are module-scoped, and a
    session-scoped one cannot take them."""
    return (
        _epb_selection.load_yaml(_epb_selection.MANIFEST_PATH),
        _epb_selection.load_yaml(_epb_selection.RPC_PATH),
        _epb_reference_input.load_manifest_bytes(),
    )


def _copy(template: Path, parent: Path) -> Path:
    """A copy of `template` in a new directory under `parent`."""
    return Path(shutil.copytree(template, Path(tempfile.mkdtemp(dir=parent)) / template.name))


@pytest.fixture(scope="session")
def _raw_template(tmp_path_factory) -> Iterator[Path]:
    parent = tmp_path_factory.mktemp("plan-raw")
    root = _raw_workspace(
        parent,
        _epb_selection.load_profile(_RAW_PROFILE),
        *_epb_reference(),
        _epb_reference_input.load_source_docs(),
    )
    yield from _left_alone(root, parent)


@pytest.fixture(scope="session")
def _materialized_template(tmp_path_factory) -> Iterator[Path]:
    parent = tmp_path_factory.mktemp("plan-materialized")
    root = _materialized_workspace(
        parent,
        _epb_selection.load_profile(_MATERIALIZED_PROFILE),
        *_epb_reference(),
        _load_materialized_pair(),
    )
    yield from _left_alone(root, parent)


@pytest.fixture(scope="session")
def _built_raw_template(_raw_template, tmp_path_factory) -> Iterator[Path]:
    parent = tmp_path_factory.mktemp("plan-built-raw")
    root = _copy(_raw_template, parent)
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok
    yield from _left_alone(root, parent)


@pytest.fixture(scope="session")
def _reviewed_raw_template(_built_raw_template, tmp_path_factory) -> Iterator[Path]:
    parent = tmp_path_factory.mktemp("plan-reviewed-raw")
    root = _copy(_built_raw_template, parent)
    assert review_plan(root, actor=ACTOR, confirmed=True).ok
    yield from _left_alone(root, parent)


@pytest.fixture(scope="session")
def _reviewed_materialized_template(_materialized_template, tmp_path_factory) -> Iterator[Path]:
    parent = tmp_path_factory.mktemp("plan-reviewed-materialized")
    root = _copy(_materialized_template, parent)
    assert build_plan(root, actor=ACTOR, detected_at=DETECTED_AT).ok
    assert review_plan(root, actor=ACTOR, confirmed=True).ok
    yield from _left_alone(root, parent)


@pytest.fixture
def raw_workspace(_raw_template, tmp_path) -> Callable[[], Path]:
    """Makes a workspace with a profile and **raw-mode** reference material imported."""
    return lambda: _copy(_raw_template, tmp_path)


@pytest.fixture
def materialized_workspace(_materialized_template, tmp_path) -> Callable[[], Path]:
    """Makes a workspace with a profile and **materialized-mode** reference material imported."""
    return lambda: _copy(_materialized_template, tmp_path)


@pytest.fixture
def built_raw(_built_raw_template, tmp_path) -> Callable[[], Path]:
    """Makes a raw-mode workspace with the six-artifact bundle already built."""
    return lambda: _copy(_built_raw_template, tmp_path)


@pytest.fixture
def reviewed_raw(_reviewed_raw_template, tmp_path) -> Callable[[], Path]:
    """Makes a raw-mode workspace whose bundle is built **and** confirmed -- ready to freeze."""
    return lambda: _copy(_reviewed_raw_template, tmp_path)


@pytest.fixture
def reviewed_materialized(_reviewed_materialized_template, tmp_path) -> Callable[[], Path]:
    """The same, in materialized mode -- the only committed fixture whose content actually changes
    when `detected_at` does, which is what makes a genuine post-review drift constructible."""
    return lambda: _copy(_reviewed_materialized_template, tmp_path)


def _codes(result: Result) -> list[str]:
    return [issue.code for issue in result.issues]


def _manifest(root: Path) -> dict:
    return _workbench_fixtures.read_manifest(root)


def _manifest_bytes(root: Path) -> bytes:
    return (root / WORKSPACE_MANIFEST_NAME).read_bytes()


def _stored(root: Path, name: str):
    """One generated artifact, read back through the verifying content-addressed reader."""
    return storage.read_content_addressed_object(root / _manifest(root)["objects"][name])


# --------------------------------------------------------------------------
# get_plan_review_view: scaffolding
# --------------------------------------------------------------------------


def _repoint_object_out_of_band(root: Path, name: str, content) -> Path:
    """Steps **2 and 3** of the plan's three-step tamper construction (step 1 is the caller's).

    2. `write_content_addressed_object` persists `content` under *its own* correct, internally
       consistent hash-suffixed path -- so the resulting file passes Task 3's storage-layer
       integrity check on its own terms, however wrong its content is. (This is why the tamper
       cannot be "edit the bytes of the existing file": that changes the content without changing
       the filename's hash, which is the *other* check, and is the construction the plan's round-5
       review called impossible for this test.)
    3. `workspace.yaml.objects[name]` is repointed at it by a direct manifest write that bypasses
       `commit_workspace_change` -- no new `last_operation`, no audit entry -- exactly as an
       out-of-band edit by something that is not this workbench would look.
    """
    path = storage.write_content_addressed_object(root / "generated", name, content)
    manifest = _manifest(root)
    manifest["objects"][name] = str(path.relative_to(root))
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)
    return path


def _tree_state(root: Path) -> dict:
    """Every file under `root`, with its bytes and mtime -- a whole-workspace no-write assertion."""
    return {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# --------------------------------------------------------------------------
# review_plan: scaffolding
# --------------------------------------------------------------------------


def _record_path(root: Path) -> Path:
    """The workspace's tracked *latest* review record, resolved from `workspace.yaml.objects`."""
    return root / _manifest(root)["objects"][REVIEW_RECORD_OBJECT_NAME]


def _audit_lines(root: Path) -> list[str]:
    return _workbench_fixtures.read_audit_log_lines(root)


# --------------------------------------------------------------------------
# freeze_plan: scaffolding
# --------------------------------------------------------------------------


def _frozen_dir(root: Path) -> Path:
    return root / frozen_bundle.FROZEN_DIRECTORY_NAME


def _frozen_state(root: Path) -> dict:
    """Every published file with its bytes and mtime -- the byte-for-byte untouched assertion."""
    frozen = _frozen_dir(root)
    if not frozen.exists():
        return {}
    return {
        str(path.relative_to(frozen)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(frozen.rglob("*"))
        if path.is_file()
    }


def _freeze_record(root: Path) -> dict:
    """The published record, read the one way it is readable: directly. It is the single documented
    exception to content-addressed reads -- its own hash cannot sit inside a document describing
    itself."""
    return json.loads(
        (_frozen_dir(root) / frozen_bundle.FREEZE_RECORD_NAME).read_text(encoding="utf-8")
    )
