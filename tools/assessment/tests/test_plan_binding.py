"""Plan-binding verification on every read of a bound artifact.

A session records **content hashes**, not artifacts: the frozen bundle stays where it was published
and `source_root` is a resolution hint. That only works if every single read re-proves the binding,
which is what these tests are about.

Two properties are worth reading closely, because they are the reason this exists as its own layer
rather than reusing `storage.read_content_addressed_object`:

1. **The binding check hashes bytes, not the parsed tree.** For a bundle nothing has touched the two
   digests coincide, so this is never weaker; it is strictly stronger for an artifact re-indented in
   place, which the JSON reader accepts and this refuses. A session asks "is this the exact plan of
   record I was bound to", not "does this still mean the same thing".

2. **Drift cannot be produced by XAVET.** From `frozen`, `plan freeze` is idempotent-or-conflict and
   `plan build` refuses outright, so a published bundle never changes by any supported route. Every
   drift test below therefore edits the bundle *out of band* -- which is precisely the case in which
   workspace content must never be trusted, and the only way this refusal can fire.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment import _filesystem
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import (
    bound_plan,
    frozen_bundle,
    session_manifest,
    session_service,
)
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor-1"
ARTIFACTS = _workbench_fixtures.FROZEN_BUNDLE_ARTIFACT_NAMES


def _session(tmp_path: Path) -> tuple[session_manifest.SessionLayout, Path]:
    """An initialized session bound to a freshly published bundle; returns its layout and source."""
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source)
    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    assert result.ok, result.to_json()
    return session_manifest._load_layout(tmp_path / "session"), source


def _published(source: Path, name: str) -> Path:
    frozen = source / frozen_bundle.FROZEN_DIRECTORY_NAME
    published = next(p for p in frozen.iterdir() if p.name.startswith(f"{name}-"))
    return published


# --------------------------------------------------------------------------
# The success path
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ARTIFACTS)
def test_every_bound_artifact_reads_back_verified(tmp_path, name):
    layout, _ = _session(tmp_path)

    content = bound_plan.read_bound_artifact(layout, name)

    assert content == {name: {"artifact_version": 1, "entries": []}}


def test_the_bytes_read_back_are_the_published_bytes(tmp_path):
    layout, source = _session(tmp_path)

    content = bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert content == json.loads(_published(source, "assessment_plan").read_text(encoding="utf-8"))


def test_verify_plan_binding_reports_all_six_as_verified(tmp_path):
    layout, _ = _session(tmp_path)

    verdict = bound_plan.verify_plan_binding(layout)

    assert verdict["verified"] is True
    assert sorted(verdict["artifacts"]) == sorted(ARTIFACTS)
    assert {entry["status"] for entry in verdict["artifacts"].values()} == {"verified"}


def test_verify_plan_binding_carries_no_artifact_contents(tmp_path):
    # It answers whether the binding holds, not what the plan says: a diagnostic that inlined six
    # documents would make `session validate --format json` unreadable and would put the plan of
    # record in a second place.
    layout, _ = _session(tmp_path)

    verdict = bound_plan.verify_plan_binding(layout)

    assert set(verdict["artifacts"]["assessment_plan"]) == {"status", "path", "message"}


# --------------------------------------------------------------------------
# plan-binding-drift -- out-of-band edits, the only way it can arise
# --------------------------------------------------------------------------


def test_an_edited_published_artifact_is_drift(tmp_path):
    layout, source = _session(tmp_path)
    published = _published(source, "assessment_plan")
    published.write_text(json.dumps({"assessment_plan": {"tampered": True}}), encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-drift"
    assert caught.value.issue.location == "plan_binding.assessment_plan"


def test_a_reindented_published_artifact_is_drift_even_though_it_still_parses_the_same(
    tmp_path,
):
    # The case that makes this a byte check rather than a tree check. `read_content_addressed_object`
    # hashes the canonical serialization of what it *parsed*, so a re-indented file sails through it
    # -- correctly, for its own purpose, which is detecting content drift in a workspace's own
    # object. A session is answering a different question: an assessment whose trials cite a plan of
    # record that was edited after the freeze is not reproducible whether or not the edit changed
    # what the plan means.
    from tools.assessment.workbench import storage

    layout, source = _session(tmp_path)
    published = _published(source, "assessment_plan")
    parsed = json.loads(published.read_text(encoding="utf-8"))
    published.write_text(json.dumps(parsed, indent=4, sort_keys=True), encoding="utf-8")

    # The JSON reader still accepts it -- that is not a bug there ...
    assert storage.read_content_addressed_object(published) == parsed

    # ... and the binding check refuses it.
    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-drift"


def test_verify_plan_binding_reports_every_failure_rather_than_the_first(tmp_path):
    # A diagnostic that short-circuits tells an assessor about one broken artifact and hides the
    # other five, and "one file was edited" versus "the bundle was replaced" is exactly the
    # distinction they need.
    layout, source = _session(tmp_path)
    for name in ("assessment_plan", "control_point_list", "evidence_request"):
        _published(source, name).write_text(f'{{"{name}": "tampered"}}', encoding="utf-8")

    verdict = bound_plan.verify_plan_binding(layout)

    assert verdict["verified"] is False
    drifted = sorted(
        name
        for name, entry in verdict["artifacts"].items()
        if entry["status"] == "plan-binding-drift"
    )
    assert drifted == ["assessment_plan", "control_point_list", "evidence_request"]
    verified = sorted(
        name for name, entry in verdict["artifacts"].items() if entry["status"] == "verified"
    )
    assert verified == [
        "operator_test_sheet",
        "reference_input_manifest",
        "reference_input_payload",
    ]


def test_a_verified_binding_has_no_unverified_issues(tmp_path):
    layout, _ = _session(tmp_path)

    assert bound_plan._unverified_issues(bound_plan.verify_plan_binding(layout)) == []


def test_each_artifact_that_does_not_verify_is_one_issue_in_the_order_of_the_names(tmp_path):
    layout, source = _session(tmp_path)
    _published(source, "operator_test_sheet").write_text('{"tampered": true}', encoding="utf-8")
    _published(source, "assessment_plan").unlink()
    verdict = bound_plan.verify_plan_binding(layout)
    # Handed over in the reverse order, so that the order of the answer is the function's own.
    artifacts = dict(reversed(list(verdict["artifacts"].items())))

    issues = bound_plan._unverified_issues({**verdict, "artifacts": artifacts})

    assert [(issue.code, issue.location) for issue in issues] == [
        ("plan-binding-unreachable", "plan_binding.assessment_plan"),
        ("plan-binding-drift", "plan_binding.operator_test_sheet"),
    ]
    for issue, name in zip(issues, ("assessment_plan", "operator_test_sheet")):
        assert issue.message == (
            f"the bound plan of record cannot be verified: {artifacts[name]['message']}"
        )


# --------------------------------------------------------------------------
# plan-binding-unreachable
# --------------------------------------------------------------------------


def test_a_deleted_bound_workspace_is_unreachable(tmp_path):
    import shutil

    layout, source = _session(tmp_path)
    shutil.rmtree(source)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_bound_workspace_whose_frozen_bundle_was_removed_is_unreachable(tmp_path):
    import shutil

    layout, source = _session(tmp_path)
    shutil.rmtree(source / frozen_bundle.FROZEN_DIRECTORY_NAME)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_bound_workspace_replaced_by_one_publishing_different_artifacts_is_unreachable(
    tmp_path,
):
    # Substitution, not corruption: the path still resolves and still holds a published bundle, and
    # it is not the bundle this session recorded. No file in it is named for the digest this session
    # carries, so there is nothing to read rather than something to disbelieve.
    import shutil

    layout, source = _session(tmp_path)
    replacement = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="frozen", name="other"
    )
    _workbench_fixtures.publish_frozen_bundle(replacement)
    for published in sorted((replacement / frozen_bundle.FROZEN_DIRECTORY_NAME).iterdir()):
        if published.name == "freeze-record.json":
            continue
        published.write_text('{"a": "different plan"}', encoding="utf-8")
        published.rename(published.with_name("x" + published.name))

    shutil.rmtree(source)
    shutil.move(str(replacement), str(source))

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_byte_identical_bundle_republished_at_the_same_path_still_verifies(tmp_path):
    # Deliberately pinned as *verified*, because under content addressing identity IS content. A
    # workspace rebuilt from scratch that publishes byte-identical artifacts has republished the
    # same plan of record, and a session bound to those hashes is bound to exactly this. Refusing it
    # would mean the binding was really to a path or to an inode after all, which is precisely what
    # this design exists not to be.
    import shutil

    layout, source = _session(tmp_path)
    replacement = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="frozen", name="rebuilt"
    )
    _workbench_fixtures.publish_frozen_bundle(replacement)
    shutil.rmtree(source)
    shutil.move(str(replacement), str(source))

    assert bound_plan.verify_plan_binding(layout)["verified"] is True


def test_a_bound_workspace_that_became_a_symlink_elsewhere_is_unreachable(tmp_path):
    # `source_root` was recorded fully resolved; a path that now resolves somewhere else is not the
    # directory this session was bound to, whatever it contains.
    import shutil

    layout, source = _session(tmp_path)
    moved = tmp_path / "moved-workspace"
    shutil.move(str(source), str(moved))
    source.symlink_to(moved)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


@pytest.mark.parametrize("moved", ["the bundle", "one artifact"])
def test_a_bound_plan_that_leaves_the_workspace_is_unreachable(tmp_path, moved):
    # The digests still hold, and `workspace validate` refuses the same bundle: a plan of record is
    # what the bound workspace publishes, not what a link in it leads to.
    layout, source = _session(tmp_path)
    path = _published(source, "assessment_plan")
    path = path.parent if moved == "the bundle" else path
    path.rename(tmp_path / "elsewhere")
    path.symlink_to(tmp_path / "elsewhere")

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert bound_plan.verify_plan_binding(layout)["verified"] is False


def test_a_bound_bundle_the_filesystem_cannot_be_asked_about_is_unreachable(tmp_path):
    layout, source = _session(tmp_path)
    frozen = source / frozen_bundle.FROZEN_DIRECTORY_NAME
    frozen.rename(tmp_path / "elsewhere")
    frozen.symlink_to("a" * 300)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_bound_workspace_that_became_a_file_is_unreachable(tmp_path):
    import shutil

    layout, source = _session(tmp_path)
    shutil.rmtree(source)
    source.write_text("not a workspace", encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_deleted_published_artifact_is_unreachable(tmp_path):
    layout, source = _session(tmp_path)
    _published(source, "assessment_plan").unlink()

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_an_artifact_name_the_binding_does_not_carry_is_unreachable(tmp_path):
    layout, _ = _session(tmp_path)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "a_seventh_artifact")

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert "a_seventh_artifact" in caught.value.issue.message


def test_verify_plan_binding_reports_an_unreachable_root_for_every_artifact(tmp_path):
    import shutil

    layout, source = _session(tmp_path)
    shutil.rmtree(source)

    verdict = bound_plan.verify_plan_binding(layout)

    assert verdict["verified"] is False
    assert {entry["status"] for entry in verdict["artifacts"].values()} == {
        "plan-binding-unreachable"
    }
    assert sorted(verdict["artifacts"]) == sorted(ARTIFACTS)


# --------------------------------------------------------------------------
# Nothing else escapes
# --------------------------------------------------------------------------


def test_no_oserror_escapes_the_binding_boundary(tmp_path, monkeypatch):
    layout, _ = _session(tmp_path)

    def _boom(*args, **kwargs):
        raise OSError("simulated filesystem failure")

    monkeypatch.setattr(frozen_bundle, "published_object_name", _boom)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def test_a_binding_with_no_source_root_is_unreachable_rather_than_a_key_error(tmp_path):
    layout, _ = _session(tmp_path)
    binding = dict(layout.plan_binding)
    del binding["source_root"]
    stripped = session_manifest.SessionLayout(
        root=layout.root,
        session_version=layout.session_version,
        session_id=layout.session_id,
        status=layout.status,
        plan_binding=binding,
        objects=layout.objects,
        last_operation=layout.last_operation,
    )

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(stripped, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"


def _relayout(layout, **overrides):
    """`layout` with some fields replaced -- the tamper the manifest itself would have carried."""
    fields = {
        "root": layout.root,
        "session_version": layout.session_version,
        "session_id": layout.session_id,
        "status": layout.status,
        "plan_binding": layout.plan_binding,
        "objects": layout.objects,
        "last_operation": layout.last_operation,
    }
    fields.update(overrides)
    return session_manifest.SessionLayout(**fields)


# --------------------------------------------------------------------------
# A binding that names less than a plan of record
# --------------------------------------------------------------------------


def test_a_binding_whose_content_hashes_were_emptied_is_not_verified(tmp_path):
    # `all()` over an empty mapping is `True`, so a manifest edited to drop every content hash would
    # otherwise be reported as a *verified* binding by the one tool an assessor runs to check
    # exactly that. The names come from the frozen bundle's own artifact set, not from the binding.
    layout, _ = _session(tmp_path)
    emptied = _relayout(layout, plan_binding={**layout.plan_binding, "content_hashes": {}})

    verdict = bound_plan.verify_plan_binding(emptied)

    assert verdict["verified"] is False
    assert sorted(verdict["artifacts"]) == sorted(ARTIFACTS)
    assert {entry["status"] for entry in verdict["artifacts"].values()} == {
        "plan-binding-unreachable"
    }


def test_a_binding_missing_one_artifact_reports_that_one_and_verifies_the_rest(tmp_path):
    # The subtler edit: keep the five hashes that still verify and drop the one that does not.
    layout, _ = _session(tmp_path)
    kept = {
        name: digest
        for name, digest in layout.plan_binding["content_hashes"].items()
        if name != "operator_test_sheet"
    }
    partial = _relayout(layout, plan_binding={**layout.plan_binding, "content_hashes": kept})

    verdict = bound_plan.verify_plan_binding(partial)

    assert verdict["verified"] is False
    assert verdict["artifacts"]["operator_test_sheet"]["status"] == "plan-binding-unreachable"
    assert {
        name for name, entry in verdict["artifacts"].items() if entry["status"] == "verified"
    } == set(ARTIFACTS) - {"operator_test_sheet"}


def test_a_binding_naming_an_artifact_beyond_the_six_is_still_asked_about(tmp_path):
    # The union, not a replacement: a binding carrying a seventh name is answered for as well, so a
    # name nobody can resolve cannot hide behind the six that are always checked.
    layout, _ = _session(tmp_path)
    extended = _relayout(
        layout,
        plan_binding={
            **layout.plan_binding,
            "content_hashes": {
                **layout.plan_binding["content_hashes"],
                "a_seventh_artifact": "sha256:" + "0" * 64,
            },
        },
    )

    verdict = bound_plan.verify_plan_binding(extended)

    assert verdict["artifacts"]["a_seventh_artifact"]["status"] == "plan-binding-unreachable"
    assert verdict["verified"] is False


def test_a_drifted_artifact_reports_the_path_it_was_found_at(tmp_path):
    # Drift is precisely the case where the file *was* found, and the path is the one thing the
    # assessor has to look at. Reporting `null` there would hide it.
    layout, source = _session(tmp_path)
    published = _published(source, "assessment_plan")
    published.write_text('{"tampered": true}', encoding="utf-8")

    verdict = bound_plan.verify_plan_binding(layout)

    entry = verdict["artifacts"]["assessment_plan"]
    assert entry["status"] == "plan-binding-drift"
    assert entry["path"] == str(published)


def test_an_unreachable_artifact_reports_no_path(tmp_path):
    layout, source = _session(tmp_path)
    _published(source, "assessment_plan").unlink()

    entry = bound_plan.verify_plan_binding(layout)["artifacts"]["assessment_plan"]

    assert entry["status"] == "plan-binding-unreachable"
    assert entry["path"] is None


def test_verify_plan_binding_resolves_each_artifact_once(tmp_path, monkeypatch):
    # It needs the path for its report and the verdict for its answer, and used to obtain them by
    # locating every artifact twice -- re-resolving `source_root` and re-listing the whole bundle
    # per artifact -- and then discarding the path it had found.
    layout, _ = _session(tmp_path)
    calls: list = []
    real = bound_plan.bound_artifact_path

    def _spy(spied_layout, name):
        calls.append(name)
        return real(spied_layout, name)

    monkeypatch.setattr(bound_plan, "bound_artifact_path", _spy)

    bound_plan.verify_plan_binding(layout)

    # Exactly one resolution per artifact: six calls, not twelve.
    assert sorted(calls) == sorted(ARTIFACTS)


# --------------------------------------------------------------------------
# Everything unusable is a refusal, never an exception
# --------------------------------------------------------------------------


def test_bytes_that_verify_but_are_not_json_are_unreachable_rather_than_a_parse_error(tmp_path):
    # A bundle this project never published, carrying a digest it nonetheless matches: the artifact
    # is unusable either way, and a `ValueError` escaping here would be exit 3 for untrusted root
    # content.
    import hashlib

    from tools.assessment.workbench import storage

    layout, source = _session(tmp_path)
    published = _published(source, "assessment_plan")
    published.write_bytes(b"not json at all")
    digest = storage.DIGEST_PREFIX + hashlib.sha256(b"not json at all").hexdigest()
    rebound = _relayout(
        layout,
        plan_binding={
            **layout.plan_binding,
            "content_hashes": {
                **layout.plan_binding["content_hashes"],
                "assessment_plan": digest,
            },
        },
    )
    # The published file is named for the *old* digest, so it has to be renamed too -- otherwise
    # this would test the unreachable path rather than the parse failure.
    published.rename(
        published.with_name(f"assessment_plan-{digest[len(storage.DIGEST_PREFIX) :]}.json")
    )

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(rebound, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert "not parseable JSON" in caught.value.issue.message


def test_an_unreadable_published_artifact_is_unreachable(tmp_path):
    layout, source = _session(tmp_path)
    published = _published(source, "assessment_plan")
    published.chmod(0o000)
    try:
        with pytest.raises(WorkbenchError) as caught:
            bound_plan.read_bound_artifact(layout, "assessment_plan")
    finally:
        published.chmod(0o644)

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert "cannot read the bound artifact" in caught.value.issue.message


def test_an_oserror_resolving_the_bound_root_is_unreachable(tmp_path, monkeypatch):
    # `realpath` on a path this project did not write can raise (a symlink cycle, an over-long
    # component); an `OSError` crossing the service boundary untranslated would be exit 3 for an
    # ordinary property of an unreachable binding.
    layout, _ = _session(tmp_path)

    def _boom(*args, **kwargs):
        raise OSError("simulated resolution failure")

    monkeypatch.setattr(_filesystem, "realpath", _boom)

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.read_bound_artifact(layout, "assessment_plan")

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert "cannot inspect the bound workspace" in caught.value.issue.message
