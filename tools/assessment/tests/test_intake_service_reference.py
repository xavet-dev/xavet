"""`import_reference_material` and `load_reference_material`, and, for both
imports, the documents the schema validator cannot walk.

The lock, the validation before every write and the single commit are asserted as in
`test_intake_service.py`. A second axis is pinned down explicitly, because each half was
argued over across the plan's review rounds and each is easy to get *quietly* wrong:

- **Exactly one mode.** Both modes supplied, neither supplied, and a half-supplied materialized
  pair are each an explicit issue -- never a silent preference for one mode over the other.
- **The RPC/fact-manifest binding runs regardless of mode.** Every schema and conformance refusal
  is parametrized over both modes, so a binding that only ran on the raw path would fail here.
- **Raw mode cross-validates nothing.** A *strict subset* of `source_docs` -- and then an empty
  mapping -- is imported and asserted to succeed, with the stored set equal to what was handed
  over. This is the plan's round-3/round-5 correction made executable: `source_docs` is a fixed,
  profile-independent set, so per-profile sufficiency is not computable at intake time, and an
  intake that "helpfully" checked it would fail these two tests immediately.
- **The recorded mode is unambiguous.** A re-import in the *other* mode is asserted to leave the
  workspace tracking exactly one reference object, carrying only the new mode's pieces -- the
  property Task 12's mode branch reads.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest
import yaml

from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._intake import (
    ACTOR,
    OTHER_ACTOR,
    _codes,
    _import_reference,
    _listing,
    _manifest,
    _manifest_bytes,
    _ready_workspace,
)
from tools.assessment.tests._workbench_fixtures import _events, _log_bytes
from tools.assessment.tests._workspaces import _initialized as _workspace
from tools.assessment.workbench import (
    audit,
    commit,
    intake_service,
    storage,
    workspace,
)
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH, WorkbenchError
from tools.assessment.workbench.intake_service import (
    MATERIALIZED_MODE,
    PROFILE_CATEGORY,
    PROFILE_OBJECT_NAME,
    RAW_MODE,
    REFERENCE_OBJECT_NAME,
    get_profile_view,
    import_profile,
    import_reference_material,
    load_reference_material,
)
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

# --------------------------------------------------------------------------
# import_reference_material: shared scaffolding
# --------------------------------------------------------------------------

#: Both intake modes, used to parametrize every check the plan requires to run "regardless of mode".
BOTH_MODES = [RAW_MODE, MATERIALIZED_MODE]

_REFERENCE_INPUT_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"


@pytest.fixture(scope="module")
def materialized_pair() -> tuple[dict, dict]:
    """The committed M2b2 reference-input package for the ARXML-dependent, architecture-scope
    `incomplete-profile` fixture -- a real materialized package produced by the real
    `build_reference_input_package` pipeline, not a hand-written stand-in. Importing *this* through
    the materialized mode is what proves an ARXML-dependent profile is reachable without the
    workbench ever loading a caller-supplied resolver."""
    return (
        _epb_selection.load_yaml(_REFERENCE_INPUT_DIR / "incomplete-profile.manifest.yaml"),
        _epb_selection.load_yaml(_REFERENCE_INPUT_DIR / "incomplete-profile.payload.yaml"),
    )


def _mode_kwargs(mode: str, epb_source_docs: dict, materialized_pair: tuple[dict, dict]) -> dict:
    if mode == RAW_MODE:
        return {"source_docs": epb_source_docs}
    return {
        "materialized_manifest": materialized_pair[0],
        "materialized_payload": materialized_pair[1],
    }


def _stored_material(root: Path) -> dict:
    return storage.read_content_addressed_object(
        root / _manifest(root)["objects"][REFERENCE_OBJECT_NAME]
    )


# --------------------------------------------------------------------------
# import_reference_material: lock-then-load and the workspace-state refusals
# --------------------------------------------------------------------------


def test_import_reference_takes_a_root_and_only_keyword_material():
    parameters = inspect.signature(import_reference_material).parameters

    assert list(parameters)[0] == "root"
    assert "layout" not in parameters
    # Every document is keyword-only: `import_reference_material(root, manifest, rpc, ...)` must not
    # be positionally expressible, since the two modes' arguments are otherwise easy to transpose.
    for name in ("fact_manifest", "rpc", "source_manifest_bytes", "source_docs", "actor"):
        assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY


def test_import_reference_acquires_the_lock_before_loading_the_workspace(
    tmp_path, monkeypatch, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)
    calls = _workbench_fixtures.install_lock_then_load_spy(monkeypatch)

    result = _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    )

    assert result.ok, result.to_json()
    # (a trailing third "load" is the post-commit `open_workspace` re-read of what was just written)
    assert calls[:2] == ["lock", "load"]


def test_import_reference_reports_a_missing_workspace_rather_than_a_lock_failure(
    tmp_path, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    result = _import_reference(
        tmp_path / "nowhere",
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        source_docs=epb_source_docs,
    )

    assert _codes(result) == ["workspace-not-found"]
    assert not (tmp_path / "nowhere").exists()


def test_both_imports_report_a_root_the_filesystem_cannot_even_be_asked_about(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # The pre-lock probe is `workspace.missing_workspace_issue`, which guards the `Path.exists()`
    # call itself: a component longer than the filesystem allows raises `ENAMETOOLONG` rather than
    # answering "no". A workspace path is untrusted input the assessor typed, so both
    # entry points answer with an issue and exit 1 -- never the bare `OSError` the CLI would report
    # as exit 3, "a genuine programming bug".
    unaskable = tmp_path / ("n" * 300)

    assert _codes(import_profile(unaskable, profile, actor=ACTOR)) == ["workspace-root-invalid"]
    assert _codes(
        _import_reference(
            unaskable, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
        )
    ) == ["workspace-root-invalid"]


def test_import_reference_releases_the_lock_it_took(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)

    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    assert not workspace_lock_path(root).exists()


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_refuses_a_frozen_workspace(
    tmp_path, mode, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, materialized_pair
):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    manifest_before = _manifest_bytes(root)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _codes(result) == ["workspace-frozen"]
    assert _manifest_bytes(root) == manifest_before
    assert _listing(root) == listing_before


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_refuses_a_workspace_with_no_profile_yet(
    tmp_path, mode, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, materialized_pair
):
    # Reference material is imported *for* a profile: the plan a workspace exists to produce binds
    # the two together, so accepting material into a profile-less workspace records a half-state
    # nothing downstream can use.
    root = _workspace(tmp_path)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _codes(result) == ["profile-not-imported"]
    assert _listing(root) == listing_before


# --------------------------------------------------------------------------
# exactly one mode
# --------------------------------------------------------------------------


def test_supplying_both_modes_is_refused(
    tmp_path,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    # Refused, never resolved in favour of one: the two modes carry genuinely different material,
    # and silently ignoring half of it would build a plan from inputs the assessor did not intend.
    root = _ready_workspace(tmp_path, profile)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        source_docs=epb_source_docs,
        materialized_manifest=materialized_pair[0],
        materialized_payload=materialized_pair[1],
    )

    assert _codes(result) == ["reference-mode-invalid"]
    assert "not both" in result.issues[0].message
    assert _listing(root) == listing_before


def test_supplying_neither_mode_is_refused(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes
):
    root = _ready_workspace(tmp_path, profile)
    listing_before = _listing(root)

    result = _import_reference(root, epb_manifest, epb_rpc, epb_manifest_bytes)

    assert _codes(result) == ["reference-mode-invalid"]
    assert "neither was given" in result.issues[0].message
    assert _listing(root) == listing_before


@pytest.mark.parametrize("supplied", ["materialized_manifest", "materialized_payload"])
def test_a_half_supplied_materialized_pair_is_refused(
    tmp_path, supplied, profile, epb_manifest, epb_rpc, epb_manifest_bytes, materialized_pair
):
    root = _ready_workspace(tmp_path, profile)
    document = materialized_pair[0] if supplied == "materialized_manifest" else materialized_pair[1]

    result = _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, **{supplied: document}
    )

    assert _codes(result) == ["reference-mode-invalid"]
    assert "needs both" in result.issues[0].message


def test_non_bytes_source_manifest_bytes_is_refused(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # `manifest_conformance` hashes the manifest's *raw bytes* precisely so a dict that has drifted
    # from the bytes it was parsed from is still detectable; a str here would defeat that silently.
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        source_manifest_bytes=epb_manifest_bytes.decode("utf-8"),
        source_docs=epb_source_docs,
    )

    assert _codes(result) == ["source-manifest-bytes-invalid"]


def test_non_mapping_source_docs_is_refused(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes
):
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=["canonical/behavior.yaml"]
    )

    assert _codes(result) == ["source-docs-invalid"]


# --------------------------------------------------------------------------
# the RPC/fact-manifest binding: required in BOTH modes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_a_schema_invalid_fact_manifest_is_refused_in_either_mode(
    tmp_path, mode, profile, epb_rpc, epb_manifest_bytes, epb_source_docs, materialized_pair
):
    root = _ready_workspace(tmp_path, profile)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        None,
        epb_rpc,
        epb_manifest_bytes,
        fact_manifest={"reference_id": "epb"},
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _codes(result) == ["fact-manifest-invalid"]
    assert _listing(root) == listing_before


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_a_schema_invalid_rpc_is_refused_in_either_mode(
    tmp_path, mode, profile, epb_manifest, epb_manifest_bytes, epb_source_docs, materialized_pair
):
    root = _ready_workspace(tmp_path, profile)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        epb_manifest,
        None,
        epb_manifest_bytes,
        rpc={"reference_id": "epb"},
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _codes(result) == ["reference-project-contract-invalid"]
    assert _listing(root) == listing_before


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_a_conformance_violation_is_refused_in_either_mode(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    # The binding the plan requires "regardless of mode": the RPC's declared fact-manifest hash is
    # stale, so the contract and the manifest no longer describe the same reference revision. A
    # check that only ran on the raw path would let the materialized parametrization through here.
    root = _ready_workspace(tmp_path, profile)
    stale_rpc = copy.deepcopy(epb_rpc)
    stale_rpc["fact_manifest_ref"]["content_hash"] = "sha256:" + "0" * 64
    manifest_before = _manifest_bytes(root)
    listing_before = _listing(root)

    result = _import_reference(
        root,
        epb_manifest,
        None,
        epb_manifest_bytes,
        rpc=stale_rpc,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _codes(result) == ["manifest-conformance-failed"]
    assert "stale" in result.issues[0].message
    assert _manifest_bytes(root) == manifest_before
    assert _listing(root) == listing_before


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_a_mismatched_reference_identity_is_refused_in_either_mode(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)
    other_manifest = copy.deepcopy(epb_manifest)
    other_manifest["reference_id"] = "some-other-reference"

    result = _import_reference(
        root,
        None,
        epb_rpc,
        epb_manifest_bytes,
        fact_manifest=other_manifest,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    # Both the identity mismatch and the now-stale content hash are reported, in one pass.
    assert set(_codes(result)) == {"manifest-conformance-failed"}
    assert any("reference_id" in issue.message for issue in result.issues)


# --------------------------------------------------------------------------
# raw mode: NO cross-validation of source_docs against fact_manifest
# --------------------------------------------------------------------------


def test_raw_mode_accepts_a_strict_subset_of_source_docs(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # The plan's round-3/round-5 correction, made executable. `source_docs` is a fixed,
    # whole-reference, profile-independent set of `fact_role: input` documents, so *which* subset a
    # particular profile needs is not derivable at intake time -- there is no correct check to make
    # here, and an intake that "helpfully" compared the set against `fact_manifest` would fail this
    # test. An insufficient set is a real error, surfaced by `build_plan`, where the selection that
    # decides what is actually needed is computed.
    root = _ready_workspace(tmp_path, profile)
    subset = {next(iter(epb_source_docs)): epb_source_docs[next(iter(epb_source_docs))]}
    assert set(subset) < set(epb_source_docs), "the fixture must be a *strict* subset to prove this"

    result = _import_reference(root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=subset)

    assert result.ok, result.to_json()
    assert result.data["mode"] == RAW_MODE
    # Stored exactly as handed over -- not silently completed from the manifest either.
    assert _stored_material(root)["source_docs"] == subset


def test_raw_mode_accepts_an_empty_source_docs_mapping(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes
):
    # The extreme of the same rule, and the one that cannot be passed by accident: an empty mapping
    # is still "raw mode supplied" (it is not `None`), and intake still has nothing to check it
    # against.
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs={})

    assert result.ok, result.to_json()
    assert _stored_material(root)["source_docs"] == {}


# --------------------------------------------------------------------------
# materialized mode: the pair is schema-validated before anything is persisted
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field,code",
    [
        ("materialized_manifest", "materialized-manifest-invalid"),
        ("materialized_payload", "materialized-payload-invalid"),
    ],
)
def test_materialized_mode_rejects_a_schema_invalid_pair_without_writing(
    tmp_path, field, code, profile, epb_manifest, epb_rpc, epb_manifest_bytes, materialized_pair
):
    root = _ready_workspace(tmp_path, profile)
    listing_before = _listing(root)
    kwargs = {
        "materialized_manifest": materialized_pair[0],
        "materialized_payload": materialized_pair[1],
    }
    kwargs[field] = {"reference_id": "epb"}

    result = _import_reference(root, epb_manifest, epb_rpc, epb_manifest_bytes, **kwargs)

    assert _codes(result) == [code]
    assert _listing(root) == listing_before


def test_materialized_mode_imports_a_real_committed_reference_input_package(
    tmp_path, epb_manifest, epb_rpc, epb_manifest_bytes, materialized_pair
):
    # The M3 scenario: an ARXML-dependent, architecture-scope profile becomes buildable through the
    # workbench because the already-built package is handed over directly -- the workbench never
    # loads a caller-supplied ARXML resolver.
    root = _ready_workspace(tmp_path, _epb_selection.load_profile("incomplete-profile"))

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        materialized_manifest=materialized_pair[0],
        materialized_payload=materialized_pair[1],
    )

    assert result.ok, result.to_json()
    assert result.data["mode"] == MATERIALIZED_MODE
    material = _stored_material(root)
    assert material["materialized_manifest"] == materialized_pair[0]
    assert material["materialized_payload"] == materialized_pair[1]
    assert "source_docs" not in material


# --------------------------------------------------------------------------
# the successful import: content-addressed write, then exactly one commit
# --------------------------------------------------------------------------


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_writes_one_content_addressed_object_under_reference(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert result.ok, result.to_json()
    relative = _manifest(root)["objects"][REFERENCE_OBJECT_NAME]
    material = storage.read_content_addressed_object(root / relative)
    expected_hex = storage.content_hash_hex(material)
    assert relative == f"reference/{REFERENCE_OBJECT_NAME}-{expected_hex}.json"
    assert result.data["path"] == relative
    assert result.data["content_hash"] == "sha256:" + expected_hex
    assert result.data["reference_id"] == epb_manifest["reference_id"]
    assert material["mode"] == mode
    assert material["fact_manifest"] == epb_manifest
    assert material["rpc"] == epb_rpc


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_moves_the_workspace_to_reference_complete(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert _manifest(root)["status"] == "reference-complete"
    assert result.data["workspace"]["status"] == "reference-complete"


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_commits_through_the_shared_commit_protocol(
    tmp_path,
    mode,
    monkeypatch,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)
    commits = []
    real_commit = commit.commit_workspace_change

    def _spy(commit_root, **kwargs):
        commits.append(kwargs)
        return real_commit(commit_root, **kwargs)

    monkeypatch.setattr(commit, "commit_workspace_change", _spy)
    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert result.ok, result.to_json()
    assert len(commits) == 1, "the manifest replace + audit append must never be hand-rolled"
    assert commits[0]["operation_type"] == intake_service.REFERENCE_IMPORT_OPERATION_TYPE
    assert commits[0]["actor"] == ACTOR
    assert commits[0]["updated_status"] == "reference-complete"
    assert set(commits[0]["updated_objects"]) == {REFERENCE_OBJECT_NAME}


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_records_an_audit_entry_matching_last_operation(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        actor=OTHER_ACTOR,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert result.ok, result.to_json()
    operation = _manifest(root)["last_operation"]
    assert operation["operation_type"] == "reference-imported"
    assert operation["actor"] == OTHER_ACTOR
    assert operation["detail"] == {
        "object": REFERENCE_OBJECT_NAME,
        "mode": mode,
        "reference_id": epb_manifest["reference_id"],
        "content_hash": result.data["content_hash"],
    }
    assert _events(root)[-1] == audit.audit_event_for_operation(operation)


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_import_reference_result_is_a_plain_json_tree(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)

    result = _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    )

    assert json.loads(json.dumps(result.to_json())) == result.to_json()


def test_import_reference_is_refused_while_a_prior_operation_is_unaudited(
    tmp_path, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, profile
):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, audited=False)
    # The bare workspace carries no profile, so give it one out of band -- the commit precondition
    # is what this test is about, not the profile check.
    manifest = _manifest(root)
    path = storage.write_content_addressed_object(root / "intake", PROFILE_OBJECT_NAME, profile)
    manifest["objects"][PROFILE_OBJECT_NAME] = str(path.relative_to(root))
    (root / WORKSPACE_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )
    manifest_before = _manifest_bytes(root)

    result = _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    )

    assert _codes(result) == ["unaudited-prior-operation"]
    assert _manifest_bytes(root) == manifest_before
    assert REFERENCE_OBJECT_NAME not in _manifest(root)["objects"]


def test_reimporting_in_the_other_mode_leaves_exactly_one_unambiguous_reference_object(
    tmp_path,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    # The property Task 12's mode branch reads. `commit_workspace_change` merges `updated_objects`
    # and never removes, so a per-piece object scheme would leave the raw mode's `source_docs`
    # tracked here and make "which mode is this workspace in" a guess.
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    first_relative = _manifest(root)["objects"][REFERENCE_OBJECT_NAME]

    assert _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        materialized_manifest=materialized_pair[0],
        materialized_payload=materialized_pair[1],
    ).ok

    objects = _manifest(root)["objects"]
    assert [name for name in objects if name.startswith("reference")] == [REFERENCE_OBJECT_NAME]
    assert objects[REFERENCE_OBJECT_NAME] != first_relative
    loaded = load_reference_material(workspace._load_layout(root))
    assert loaded["mode"] == MATERIALIZED_MODE
    assert "source_docs" not in loaded
    # The superseded object stays on disk (content-addressed writes never overwrite).
    assert (root / first_relative).exists()


# --------------------------------------------------------------------------
# load_reference_material: the shared reader Task 12 resolves material through
# --------------------------------------------------------------------------


@pytest.mark.parametrize("mode", BOTH_MODES)
def test_load_reference_material_round_trips_every_piece(
    tmp_path,
    mode,
    profile,
    epb_manifest,
    epb_rpc,
    epb_manifest_bytes,
    epb_source_docs,
    materialized_pair,
):
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root,
        epb_manifest,
        epb_rpc,
        epb_manifest_bytes,
        **_mode_kwargs(mode, epb_source_docs, materialized_pair),
    ).ok

    loaded = load_reference_material(workspace._load_layout(root))

    assert loaded["mode"] == mode
    assert loaded["fact_manifest"] == epb_manifest
    assert loaded["rpc"] == epb_rpc
    # Decoded back to the *bytes* `manifest_conformance`/`plan_assessment` require, not a str.
    assert loaded["source_manifest_bytes"] == epb_manifest_bytes
    if mode == RAW_MODE:
        assert loaded["source_docs"] == epb_source_docs
        assert "materialized_manifest" not in loaded
    else:
        assert loaded["materialized_manifest"] == materialized_pair[0]
        assert loaded["materialized_payload"] == materialized_pair[1]
        assert "source_docs" not in loaded


def test_load_reference_material_reports_material_that_was_never_imported(tmp_path, profile):
    root = _ready_workspace(tmp_path, profile)

    with pytest.raises(WorkbenchError) as excinfo:
        load_reference_material(workspace._load_layout(root))

    assert excinfo.value.code == "reference-not-imported"


def _repoint(root: Path, name: str, target: Path) -> None:
    """An out-of-band `workspace.yaml` edit: the manifest is repointed without ever going through
    the commit protocol, which is what an external editor (or an attacker) would do."""
    manifest = _workbench_fixtures.read_manifest(root)
    manifest["objects"][name] = str(target.relative_to(root))
    (root / WORKSPACE_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )


def test_load_reference_material_rejects_a_corrupted_object(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    tracked = root / _manifest(root)["objects"][REFERENCE_OBJECT_NAME]
    tracked.write_text(json.dumps({"mode": "raw"}), encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        load_reference_material(workspace._load_layout(root))

    assert excinfo.value.code == "content-hash-mismatch"


def test_load_reference_material_rejects_a_self_consistent_object_of_the_wrong_shape(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # The same construction the profile tamper test uses: the substitute is written under its own
    # correct hash, so `storage.py`'s integrity check passes and only this module's own structural
    # check can catch it.
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    substitute = storage.write_content_addressed_object(
        root / "reference", REFERENCE_OBJECT_NAME, {"mode": "sideways"}
    )
    _repoint(root, REFERENCE_OBJECT_NAME, substitute)

    with pytest.raises(WorkbenchError) as excinfo:
        load_reference_material(workspace._load_layout(root))

    assert excinfo.value.code == "reference-material-invalid"


def test_load_reference_material_rejects_a_self_consistent_object_holding_a_bad_fact_manifest(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    material = copy.deepcopy(_stored_material(root))
    material["fact_manifest"] = {"reference_id": "epb"}
    substitute = storage.write_content_addressed_object(
        root / "reference", REFERENCE_OBJECT_NAME, material
    )
    _repoint(root, REFERENCE_OBJECT_NAME, substitute)

    with pytest.raises(WorkbenchError) as excinfo:
        load_reference_material(workspace._load_layout(root))

    assert excinfo.value.code == "fact-manifest-invalid"


def test_load_reference_material_rejects_bytes_that_disagree_with_their_recorded_hash(
    tmp_path, profile, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    # The wrapper's own consistency, independent of the object's content hash: an object rewritten
    # under a correct hash can still carry a `source_manifest_bytes` blob whose declared digest
    # does not match its own payload, and handing those bytes to `manifest_conformance` unchecked
    # would silently move the conformance verdict.
    root = _ready_workspace(tmp_path, profile)
    assert _import_reference(
        root, epb_manifest, epb_rpc, epb_manifest_bytes, source_docs=epb_source_docs
    ).ok
    material = copy.deepcopy(_stored_material(root))
    material["source_manifest_bytes"]["content_hash"] = "sha256:" + "0" * 64
    substitute = storage.write_content_addressed_object(
        root / "reference", REFERENCE_OBJECT_NAME, material
    )
    _repoint(root, REFERENCE_OBJECT_NAME, substitute)

    with pytest.raises(WorkbenchError) as excinfo:
        load_reference_material(workspace._load_layout(root))

    assert excinfo.value.code == "reference-material-invalid"


# --------------------------------------------------------------------------
# Documents the schema validator cannot walk (the `errors.validate_tree` family)
# --------------------------------------------------------------------------
#
# `jsonschema` walks an instance *recursively* and raises `RecursionError` -- a `RuntimeError`,
# which crosses every `except WorkbenchError` in this module -- rather than reporting, for a
# document nested past the depth `iter_errors` can reach. Both kinds of document this module
# validates are outside trees: a direct service caller's argument (M2Db's stdio caller, most of
# all) and untrusted workspace content read back, whose content address proves only that
# nobody edited the file after it was written. `errors.validate_tree` is the single translation;
# these tests pin that it reaches every one of this module's boundaries.


def _deep(depth: int, leaf=None) -> dict:
    """A `depth`-deep chain of single-key objects, built iteratively (never by recursion)."""
    root: dict = {}
    node = root
    for _ in range(depth):
        child: dict = {}
        node["c"] = child
        node = child
    if leaf is not None:
        node.update(leaf)
    return root


def _deep_canonical_bytes(depth: int) -> bytes:
    """The canonical-JSON bytes of :func:`_deep`, assembled as *text*.

    Built this way on purpose: `canonical_json_bytes` is itself recursive and gives out only a few
    frames after the validator does, so constructing a fixture past the validator's limit through
    the encoder would raise inside the test rather than inside the code under test.
    """
    return (b'{"c":' * depth) + b'{"x":1}' + (b"}" * depth)


def _plant_deep_object(root: Path, category: str, name: str, depth: int) -> Path:
    """Write a *correctly content-addressed* object holding a `depth`-deep tree, out of band.

    The filename carries the true digest of the bytes written, so `storage`'s integrity check passes
    on its own terms and only the schema validation this module performs can refuse it -- the same
    three-step tamper construction the other out-of-band tests here use.
    """
    import hashlib

    payload = _deep_canonical_bytes(depth)
    directory = root / category
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{hashlib.sha256(payload).hexdigest()}.json"
    path.write_bytes(payload)
    _repoint(root, name, path)
    return path


#: Around the nesting limit. `_deep(depth)` has `depth + 1` levels.
_VALIDATOR_SWEEP = range(MAX_NESTING_DEPTH - 10, MAX_NESTING_DEPTH + 10)


def _refused_for_its_depth(result) -> bool:
    """Whether `result` refused its document for being too deep, and not for its shape.

    A depth failure and an ordinary schema violation are reported under the *same* issue code --
    deliberately, since both mean "this is not a valid X" -- so without this the sweeps below would
    pass just as happily with the depth check deleted.
    """
    return "nested too deeply" in result.issues[0].message


def test_import_profile_reports_a_profile_too_deeply_nested_to_validate(tmp_path):
    root = _workspace(tmp_path)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    for depth in _VALIDATOR_SWEEP:
        result = import_profile(root, _deep(depth), actor=ACTOR)

        assert _codes(result) == ["profile-invalid"], depth
        assert _refused_for_its_depth(result) == (depth + 1 > MAX_NESTING_DEPTH), depth
        assert json.dumps(result.to_json(), allow_nan=False), depth

    # Refused before anything was written, like every other pre-write refusal here.
    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
    assert _listing(root) == _listing(root)


def test_get_profile_view_reports_a_persisted_profile_too_deeply_nested_to_validate(
    tmp_path, profile
):
    # The read side. `storage` refuses an object past the nesting limit, and one within it parses,
    # re-hashes to its own filename, and is then this module's schema check's to refuse.
    root = _workspace(tmp_path)
    assert import_profile(root, profile, actor=ACTOR).ok

    for depth in _VALIDATOR_SWEEP:
        _plant_deep_object(root, PROFILE_CATEGORY, PROFILE_OBJECT_NAME, depth)

        result = get_profile_view(root)

        admitted = depth + 1 <= MAX_NESTING_DEPTH
        assert _codes(result) == ["profile-invalid" if admitted else "object-unreadable"], depth
        assert json.dumps(result.to_json(), allow_nan=False), depth


def test_import_reference_material_reports_a_fact_manifest_too_deeply_nested_to_validate(
    tmp_path, profile, epb_rpc, epb_manifest_bytes, epb_source_docs
):
    root = _ready_workspace(tmp_path, profile)
    manifest_before, log_before = _manifest_bytes(root), _log_bytes(root)

    for depth in _VALIDATOR_SWEEP:
        result = import_reference_material(
            root,
            fact_manifest=_deep(depth),
            rpc=epb_rpc,
            source_manifest_bytes=epb_manifest_bytes,
            source_docs=epb_source_docs,
            actor=ACTOR,
        )

        assert _codes(result) == ["fact-manifest-invalid"], depth
        assert _refused_for_its_depth(result) == (depth + 1 > MAX_NESTING_DEPTH), depth
        assert json.dumps(result.to_json(), allow_nan=False), depth

    assert _manifest_bytes(root) == manifest_before
    assert _log_bytes(root) == log_before
