"""`tools/assessment/workbench/scope_service.py` unit tests.

`get_scope_view` is the smallest service in the workbench -- load the profile, call the frozen
resolver, return what it returned -- so what these tests pin down is precisely the ways that
smallness can be lost:

1. **The resolver's own key names, unmodified.** The plan's round-5 review found a draft that had
   renamed `applicable_criteria`/`applicable_gates` to `criteria`/`gates` on the way out. Renaming
   is exactly the kind of "small convenience" that silently forks the vocabulary M1/M2 already
   froze, so the assertion here is on the **exact key set**, not on "some scope data is present",
   and the values are compared both against a live `scope_resolver.resolve_scope` call and against
   the committed *hand-derived* `expected-scope/*.yaml` oracle -- the second comparison holds even
   if the resolver and the service were wrong in the same way.
2. **A pure read that recomputes.** Nothing is written, no lock is taken, and the scope is
   re-derived on every call: a test re-imports a *different* profile between two calls and asserts
   the second call reports the second profile's scope. A cache -- even a well-meant one keyed on
   the workspace root -- fails that test, which is the point: the profile behind a workspace is
   mutable, and a stale scope is a wrong scope.
3. **No assessment logic.** The service is asserted to call `scope_resolver.resolve_scope` (through
   the module attribute, so the spy is not defeated) exactly once per call and to return its output
   verbatim -- there is no place for a filter, a sort or a "helpful" derived field to appear.
4. **The shared profile reader.** The profile arrives through `intake_service.load_profile`, so
   every guarantee that reader documents (content-hash verification, schema validation,
   path-escape) applies here without being restated -- proven by a spy plus the two tamper
   constructions (`content-hash-mismatch`, `profile-invalid`) inherited from it.
5. **An absent profile is a lifecycle state, not an exception.** A workspace with no profile yet
   reports `profile-not-imported` -- the same code Task 9 introduced, deliberately reused rather
   than duplicated under a synonym.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest
import yaml

from tools.assessment import scope_resolver
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._workspaces import _initialized as _workspace
from tools.assessment.workbench import intake_service, scope_service, storage, workspace
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.intake_service import PROFILE_OBJECT_NAME, import_profile
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.scope_service import SCOPE_KEYS, get_scope_view
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

ACTOR = "assessor-1"

EXPECTED_SCOPE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "expected-scope"


@pytest.fixture(scope="module")
def profile() -> dict:
    """A real, committed SUT-profile fixture -- the whole contract, not a hand-trimmed stand-in."""
    return _epb_selection.load_profile("g0-chat-only")


@pytest.fixture(scope="module")
def other_profile() -> dict:
    """A profile whose scope differs from `profile`'s in every one of the four resolved keys."""
    return _epb_selection.load_profile("requirements-through-code")


def _expected_scope(name: str) -> dict:
    """The hand-derived scope oracle committed for `name` (M2a's Task 5 fixtures)."""
    return yaml.safe_load((EXPECTED_SCOPE_DIR / f"{name}.yaml").read_text(encoding="utf-8"))


def _codes(result: Result) -> list[str]:
    return [issue.code for issue in result.issues]


def _manifest(root: Path) -> dict:
    return _workbench_fixtures.read_manifest(root)


def _manifest_bytes(root: Path) -> bytes:
    return (root / WORKSPACE_MANIFEST_NAME).read_bytes()


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


# --------------------------------------------------------------------------
# the resolver's exact key names, unmodified
# --------------------------------------------------------------------------


def test_scope_view_carries_exactly_the_resolvers_four_keys(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok

    result = get_scope_view(root)

    assert result.ok, result.to_json()
    # The exact key set, not a superset and not a rename: `applicable_criteria`/`applicable_gates`
    # keep the names `resolve_scope` gives them.
    assert set(result.data["scope"]) == {
        "layers_in_scope",
        "per_layer_operations",
        "applicable_criteria",
        "applicable_gates",
    }
    assert set(result.data["scope"]) == set(SCOPE_KEYS)


def test_scope_view_equals_a_live_resolve_scope_call(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok

    result = get_scope_view(root)

    assert result.data["scope"] == scope_resolver.resolve_scope(profile)
    assert result.data["profile_id"] == profile["profile_id"]


@pytest.mark.parametrize(
    "fixture_name", ["g0-chat-only", "architecture-only", "requirements-through-code"]
)
def test_scope_view_matches_the_hand_derived_expected_scope_fixture(tmp_path, fixture_name):
    # The independent oracle: `expected-scope/*.yaml` was traced by hand through the applicability
    # matrix, never produced by running the resolver, so this comparison survives the resolver and
    # the service being wrong in the same way.
    root = _workspace(tmp_path, name=fixture_name)
    imported = _epb_selection.load_profile(fixture_name)
    assert import_profile(root, imported, actor=ACTOR).ok

    result = get_scope_view(root)

    assert result.ok, result.to_json()
    assert result.data["scope"] == _expected_scope(fixture_name)


def test_scope_view_is_plain_json(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok

    result = get_scope_view(root)

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


# --------------------------------------------------------------------------
# a pure read that recomputes on every call
# --------------------------------------------------------------------------


def test_get_scope_view_takes_a_root_and_never_a_caller_held_layout():
    parameters = list(inspect.signature(get_scope_view).parameters.values())

    assert parameters[0].name == "root"
    assert "layout" not in inspect.signature(get_scope_view).parameters


def test_scope_is_recomputed_after_the_stored_profile_changes(tmp_path, profile, other_profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    first = get_scope_view(root)

    assert import_profile(root, other_profile, actor=ACTOR).ok
    second = get_scope_view(root)

    assert first.ok and second.ok, (first.to_json(), second.to_json())
    # Not "the two differ somewhere": the second call reports the *second* profile's scope, which
    # is what a cache keyed on the workspace root would silently get wrong.
    assert second.data["scope"] == scope_resolver.resolve_scope(other_profile)
    assert second.data["profile_id"] == other_profile["profile_id"]
    assert first.data["scope"] != second.data["scope"]


def test_every_call_re_runs_the_resolver(tmp_path, monkeypatch, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    calls: list[dict] = []
    real_resolve = scope_resolver.resolve_scope

    def _spy(resolved_profile, **kwargs):
        calls.append(resolved_profile)
        return real_resolve(resolved_profile, **kwargs)

    # Patched on the module object: a `from ... import resolve_scope` binding in the service would
    # defeat this spy and make the assertion vacuous.
    monkeypatch.setattr(scope_resolver, "resolve_scope", _spy)

    assert get_scope_view(root).ok
    assert get_scope_view(root).ok

    assert len(calls) == 2
    assert calls == [profile, profile]


def test_scope_service_calls_its_collaborators_through_module_attributes():
    source = Path(scope_service.__file__).read_text(encoding="utf-8")

    assert "scope_resolver.resolve_scope(" in source
    assert "intake_service.load_profile(" in source
    assert "workspace._load_layout(" in source
    assert "import resolve_scope" not in source
    assert "import load_profile" not in source
    assert "import _load_layout" not in source


def test_get_scope_view_writes_nothing_and_takes_no_lock(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    manifest_before = _manifest_bytes(root)
    mtime_before = (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns
    listing_before = _listing(root)
    # Another process holds the lock: a pure read must not care, and must not wait on it.
    workspace_lock_path(root).write_text(
        json.dumps(
            {"pid": 1, "hostname": "some-other-host", "acquired_at": "2026-07-28T09:00:00Z"}
        ),
        encoding="utf-8",
    )

    assert get_scope_view(root).ok

    workspace_lock_path(root).unlink()
    assert _manifest_bytes(root) == manifest_before
    assert (root / WORKSPACE_MANIFEST_NAME).stat().st_mtime_ns == mtime_before
    assert _listing(root) == listing_before


def test_get_scope_view_does_not_mutate_the_stored_profile(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    tracked = root / _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    before = tracked.read_bytes()
    supplied = copy.deepcopy(profile)

    assert get_scope_view(root).ok

    assert tracked.read_bytes() == before
    assert profile == supplied


# --------------------------------------------------------------------------
# the shared profile reader, and its failures reported as issues
# --------------------------------------------------------------------------


def test_the_profile_is_read_through_the_shared_intake_reader(tmp_path, monkeypatch, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    reads: list[object] = []
    real_load = intake_service.load_profile

    def _spy(layout):
        reads.append(layout)
        return real_load(layout)

    monkeypatch.setattr(intake_service, "load_profile", _spy)

    assert get_scope_view(root).ok

    # One read, through Task 9's shared reader -- not a second, independently-written
    # `objects["sut_profile"]` lookup that could drift from its verification guarantees.
    assert len(reads) == 1
    assert isinstance(reads[0], workspace.WorkspaceLayout)


def test_get_scope_view_reports_a_not_yet_imported_profile_as_an_issue(tmp_path):
    root = _workspace(tmp_path)

    result = get_scope_view(root)

    # Task 9's code, reused verbatim rather than given a scope-flavoured synonym.
    assert _codes(result) == ["profile-not-imported"]
    assert result.data is None


def test_get_scope_view_reports_a_missing_workspace(tmp_path):
    result = get_scope_view(tmp_path / "nowhere")

    assert _codes(result) == ["workspace-not-found"]


def test_get_scope_view_rejects_a_corrupted_profile_object(tmp_path, profile):
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    tracked = root / _manifest(root)["objects"][PROFILE_OBJECT_NAME]
    # Edited in place, without renaming: the file no longer hashes to what its own name claims.
    tracked.write_text(json.dumps({"profile_id": "tampered"}), encoding="utf-8")

    result = get_scope_view(root)

    assert _codes(result) == ["content-hash-mismatch"]
    assert result.data is None


def test_get_scope_view_rejects_a_self_consistent_object_that_is_not_a_profile(tmp_path, profile):
    # Written under its *own* correct hash, so the storage layer's integrity check passes and only
    # the shared reader's schema check can catch it -- the resolver is never reached with a
    # document that is not a profile.
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok
    substitute = storage.write_content_addressed_object(
        root / "intake", PROFILE_OBJECT_NAME, {"profile_id": "not-really-a-profile"}
    )
    manifest = _manifest(root)
    manifest["objects"][PROFILE_OBJECT_NAME] = str(substitute.relative_to(root))
    (root / WORKSPACE_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )

    result = get_scope_view(root)

    assert _codes(result) == ["profile-invalid"]
