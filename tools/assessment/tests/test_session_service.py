"""`session_service.init_session` and `read_session`.

A session is created **from a frozen workspace and from nothing else**, which is what most of this
module is about. The plan of record is what a session's trials are attributable to, so a workspace
whose plan can still be rebuilt is refused, and so is one whose published bundle is gone or
unreadable -- each under the code M2Da already gives that state, never a second spelling of it.

The other half is the promise every refusal makes: **nothing is created**. `init_session` reads the
source workspace and mints its operation record before it touches the filesystem, so a bad actor, a
bad root and a bad source all leave the disk exactly as they found it. Every refusal test below
asserts that directly rather than trusting the ordering.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml

from tools.assessment import schema
from tools.assessment.tests import _epb_session, _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_service,
    declaration_service,
    participant_register,
    participant_service,
    published_report,
    report_service,
    session_close_checks,
    session_close_service,
    session_commit,
    session_comparisons,
    session_declarations,
    session_diagnostics,
    session_inspection,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    storage,
    trial_records,
    trial_service,
)
from tools.assessment.workbench.assessment_session import (
    SESSION_MANIFEST_NAME,
    SESSION_SUBDIRECTORIES,
    SESSION_VERSION,
)
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor-1"

#: What every session service may depend on, and what may depend on none of them.
LOWER_MODULES = (
    assessment_session,
    session_manifest,
    session_commit,
    bound_plan,
    participant_register,
    session_declarations,
    session_comparisons,
    published_report,
)

#: `session_service` and the modules made out of it.
SERVICE_MODULES = (
    session_service,
    participant_service,
    declaration_service,
    session_diagnostics,
    session_inspection,
    session_close_checks,
    session_close_service,
    session_view_service,
    session_repair_service,
)


def _module_name(module) -> str:
    return module.__name__.rsplit(".", 1)[-1]


def _frozen_workspace(tmp_path: Path, **publish_kwargs) -> tuple[Path, dict]:
    """A workspace whose status is `frozen` and which carries a complete published bundle."""
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    record = _workbench_fixtures.publish_frozen_bundle(root, **publish_kwargs)
    return root, record


def _entries(root: Path) -> list[str]:
    return sorted(entry.name for entry in root.iterdir()) if root.exists() else []


def _read_manifest(root: Path) -> dict:
    return yaml.safe_load((root / SESSION_MANIFEST_NAME).read_text(encoding="utf-8"))


def _audit_events(root: Path) -> list[dict]:
    return [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root) if line]


# --------------------------------------------------------------------------
# The success path
# --------------------------------------------------------------------------


def test_init_session_writes_a_schema_valid_session_manifest(tmp_path):
    source, _ = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert result.ok, result.to_json()
    manifest = _read_manifest(tmp_path / "session")
    validation = schema.validate_data(
        manifest, "assessment-session", source_label="<initialized session>"
    )
    assert validation.ok, validation.format_report()


def test_init_session_writes_session_yaml_and_no_workspace_yaml(tmp_path):
    # The proof that Task 2's generalization reached this far: the shared commit protocol replaced
    # the manifest the *layout* names, not the one M2Da was written around.
    source, _ = _frozen_workspace(tmp_path)

    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert (tmp_path / "session" / SESSION_MANIFEST_NAME).is_file()
    assert not (tmp_path / "session" / "workspace.yaml").exists()


def test_init_session_creates_exactly_the_declared_subdirectories(tmp_path):
    # No `frozen/` -- a session publishes no bundle -- and no `generated/` -- a session generates
    # nothing, it records. Five since M3A-2a Task 8: `trials/` and `evidence/` joined the three
    # M3A-1 created, because the recording phase writes a category of tracked object under each.
    # Eight since M3A-2b Task 2, which added the checkpoint half's three at once -- `checkpoints/`,
    # `resolutions/` and `gates/` -- at the bottom of the stack rather than in whichever service
    # writes each first, `audit` still last. Nine since M3C, which added `comparisons/`.
    source, _ = _frozen_workspace(tmp_path)

    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    directories = sorted(entry.name for entry in (tmp_path / "session").iterdir() if entry.is_dir())
    assert directories == sorted(SESSION_SUBDIRECTORIES)


def test_the_plan_binding_copies_the_freeze_records_own_fields(tmp_path):
    source, record = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    binding = result.data["session"]["plan_binding"]
    assert binding["content_hashes"] == record["content_hashes"]
    assert binding["freeze_id"] == record["freeze_id"]
    assert binding["frozen_at"] == record["frozen_at"]
    assert binding["profile_id"] == record["profile_id"]
    assert binding["review_id"] == record["review_id"]


def test_frozen_by_is_the_freezing_assessor_and_bound_by_is_the_session_creator(tmp_path):
    # Two different people in general: whoever conducts an assessment need not be whoever froze its
    # plan, and a session that conflated them would misattribute one of the two.
    source, record = _frozen_workspace(tmp_path)

    result = session_service.init_session(
        tmp_path / "session", from_frozen=source, actor="assessor-operator"
    )

    binding = result.data["session"]["plan_binding"]
    assert binding["frozen_by"] == record["actor"] == _workbench_fixtures.FREEZE_ACTOR
    assert binding["bound_by"] == "assessor-operator"


def test_the_session_id_is_minted_with_its_prefix_and_is_fresh_per_session(tmp_path):
    source, _ = _frozen_workspace(tmp_path)

    first = session_service.init_session(tmp_path / "a", from_frozen=source, actor=ACTOR)
    second = session_service.init_session(tmp_path / "b", from_frozen=source, actor=ACTOR)

    ids = [result.data["session"]["session_id"] for result in (first, second)]
    assert all(session_id.startswith("ses-") for session_id in ids)
    assert ids[0] != ids[1]


def test_init_session_starts_in_the_new_status(tmp_path):
    source, _ = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert result.data["session"]["status"] == "new"
    assert result.data["session"]["objects"] == {}
    assert result.data["session"]["session_version"] == SESSION_VERSION


def test_the_audit_log_holds_one_entry_that_copies_last_operation_field_for_field(tmp_path):
    source, _ = _frozen_workspace(tmp_path)

    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    events = _audit_events(tmp_path / "session")
    assert len(events) == 1
    operation = _read_manifest(tmp_path / "session")["last_operation"]
    assert events[0]["event_id"] == operation["operation_id"]
    assert events[0]["event_type"] == operation["operation_type"] == "session-init"
    for field in ("actor", "occurred_at", "detail"):
        assert events[0][field] == operation[field]


def test_the_operation_detail_records_what_the_session_was_bound_to(tmp_path):
    source, record = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    detail = _read_manifest(tmp_path / "session")["last_operation"]["detail"]
    assert detail["freeze_id"] == record["freeze_id"]
    assert detail["session_id"] == result.data["session"]["session_id"]
    assert Path(detail["source_root"]) == Path(os.path.realpath(source))


def test_the_returned_descriptor_is_read_back_from_disk(tmp_path):
    # Not the in-memory assumption that produced the manifest: a descriptor that could disagree with
    # what is on disk would be the one place a session's own state was reported unverified.
    source, _ = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    reopened = session_service.read_session(tmp_path / "session")

    assert reopened.ok, reopened.to_json()
    assert reopened.data == result.data


@pytest.mark.parametrize("spelling", ["relative", "symlink", "traversal"])
def test_source_root_is_recorded_absolute_and_fully_resolved(tmp_path, monkeypatch, spelling):
    # A relative or symlinked spelling would make the recorded provenance depend on where the CLI
    # happened to be invoked from, and Task 6 re-resolves this value on every read.
    source, _ = _frozen_workspace(tmp_path)
    if spelling == "relative":
        monkeypatch.chdir(tmp_path)
        named = Path(source.name)
    elif spelling == "symlink":
        named = tmp_path / "link-to-workspace"
        named.symlink_to(source)
    else:
        # A `..` traversal, not `source / "."`: `pathlib` drops a `.` component outright, so that
        # spelling produced a path byte-identical to `source` and tested nothing. `..` survives
        # into the path and is normalized only by the `realpath` this records.
        named = source.parent / source.name / ".." / source.name

    result = session_service.init_session(tmp_path / "session", from_frozen=named, actor=ACTOR)

    assert result.ok, result.to_json()
    recorded = result.data["session"]["plan_binding"]["source_root"]
    assert Path(recorded).is_absolute()
    assert recorded == os.path.realpath(source)


# --------------------------------------------------------------------------
# Refusals -- every one of them creating nothing
# --------------------------------------------------------------------------


def test_a_source_that_is_not_a_workspace_is_refused(tmp_path):
    (tmp_path / "not-a-workspace").mkdir()

    result = session_service.init_session(
        tmp_path / "session", from_frozen=tmp_path / "not-a-workspace", actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["workspace-not-found"]
    assert not (tmp_path / "session").exists()


@pytest.mark.parametrize("status", ["new", "intake-complete", "plan-generated", "reviewed"])
def test_a_workspace_that_has_not_frozen_its_plan_is_refused(tmp_path, status):
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status=status)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["workspace-not-frozen"]
    assert not (tmp_path / "session").exists()


def test_a_frozen_workspace_whose_bundle_was_deleted_is_refused(tmp_path):
    # `frozen-bundle-missing`, in exactly the meaning `validate_workspace` already gives it: the
    # manifest claims a plan of record that is not on disk, and there is nothing to bind to.
    source, _ = _frozen_workspace(tmp_path)
    for entry in (source / "frozen").iterdir():
        entry.unlink()
    (source / "frozen").rmdir()

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["frozen-bundle-missing"]
    assert not (tmp_path / "session").exists()


def test_a_truncated_freeze_record_is_refused(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    (source / "frozen" / "freeze-record.json").write_text('{"freeze_id":', encoding="utf-8")

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["frozen-bundle-invalid"]
    assert not (tmp_path / "session").exists()


def test_an_incomplete_bundle_is_refused(tmp_path):
    # A record naming six artifacts over a directory holding five: a published bundle that covers
    # less than a whole plan of record is not one, and `_frozen_bundle_record` already says so.
    source, _ = _frozen_workspace(tmp_path, omit_artifact=True)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["frozen-bundle-invalid"]
    assert not (tmp_path / "session").exists()


@pytest.mark.parametrize(
    "actor,label",
    [
        ("", "empty"),
        # Written as an escape so a reader can SEE it: U+2028 is a line terminator to the manifest's
        # YAML and to every line-oriented reader of the audit log, so `commit._operation_issues`
        # refuses it at the source rather than letting the manifest and the trail come to record two
        # different actors for one operation. Pinned here because a session's audit trail inherits
        # that guarantee from the shared protocol rather than restating it.
        ("assessor\u2028one", "line-separator"),
    ],
    ids=["empty", "line-separator"],
)
def test_an_unusable_actor_is_refused_before_anything_is_created(tmp_path, actor, label):
    source, _ = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=actor)

    assert not result.ok, label
    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    assert not (tmp_path / "session").exists()


def test_a_whitespace_only_actor_is_accepted_and_that_is_m2das_contract(tmp_path):
    # Deliberately pinned as *accepted*, because it is: `commit.prepare_operation` refuses an empty
    # actor and the three line separators, and nothing else. Whether a name of blanks ought to be
    # refused is a question about M2Da's operation record, not about this milestone's session root,
    # and a session that quietly applied a stricter rule than the protocol it commits through would
    # be a second place that rule lived. Recorded so the next reader knows the gap is known rather
    # than discovering it as a surprise.
    source, _ = _frozen_workspace(tmp_path)

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor="   ")

    assert result.ok, result.to_json()


def test_an_already_initialized_session_is_refused(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    before = _read_manifest(tmp_path / "session")

    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-already-initialized"]
    # Re-initializing would have discarded the session's history; it did not.
    assert _read_manifest(tmp_path / "session") == before


def test_a_non_empty_directory_is_refused(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    target = tmp_path / "session"
    target.mkdir()
    (target / "notes.txt").write_text("mine", encoding="utf-8")

    result = session_service.init_session(target, from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-empty"]
    assert _entries(target) == ["notes.txt"]


def test_a_stale_lock_file_does_not_make_a_directory_un_initializable(tmp_path):
    # The lock is transient runtime state, never a tracked object, so a leftover one from a crashed
    # process must not permanently block a root the assessor can otherwise use.
    from tools.assessment.workbench import lock

    source, _ = _frozen_workspace(tmp_path)
    target = tmp_path / "session"
    target.mkdir()
    (target / lock.WORKSPACE_LOCK_NAME).write_text("{}", encoding="utf-8")

    result = session_service.init_session(target, from_frozen=source, actor=ACTOR)

    assert result.ok, result.to_json()


def test_a_root_that_is_a_file_is_refused(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    target = tmp_path / "session"
    target.write_text("not a directory", encoding="utf-8")

    result = session_service.init_session(target, from_frozen=source, actor=ACTOR)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-root-invalid"]
    assert target.read_text(encoding="utf-8") == "not a directory"


# --------------------------------------------------------------------------
# read_session
# --------------------------------------------------------------------------


def test_read_session_reports_a_root_that_is_not_a_session(tmp_path):
    (tmp_path / "empty").mkdir()

    result = session_service.read_session(tmp_path / "empty")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_read_session_creates_nothing(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    before = sorted(str(p.relative_to(tmp_path)) for p in (tmp_path / "session").rglob("*"))

    session_service.read_session(tmp_path / "session")

    after = sorted(str(p.relative_to(tmp_path)) for p in (tmp_path / "session").rglob("*"))
    assert after == before


def test_read_session_reports_a_manifest_that_is_not_schema_valid(tmp_path):
    source, _ = _frozen_workspace(tmp_path)
    session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    manifest = _read_manifest(tmp_path / "session")
    del manifest["plan_binding"]["content_hashes"]
    (tmp_path / "session" / SESSION_MANIFEST_NAME).write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )

    result = session_service.read_session(tmp_path / "session")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["workspace-manifest-invalid"]


# --------------------------------------------------------------------------
# Lock, then load -- inside the lock, for every mutating session service
# --------------------------------------------------------------------------


def _declaring_session(tmp_path: Path) -> Path:
    source, _ = _frozen_workspace(tmp_path)
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=source, actor=ACTOR).ok
    assert participant_service.add_participant(
        root, participant=_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, actor=ACTOR
    ).ok
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    baseline = incoming / "baseline.json"
    baseline.write_bytes(b'{"toolchain": "1.4.2"}')
    assert declaration_service.declare(
        root, kind="configuration-baseline", file=baseline, actor=ACTOR
    ).ok
    return root


def _second_participant() -> dict:
    return {**_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, "id": "op-2"}


@pytest.mark.parametrize(
    "verb",
    [
        "add_participant",
        "correct_participant",
        "declare",
        "open_session",
        "close_session",
        "repair_session",
    ],
)
def test_each_lock_taking_session_service_locks_then_loads(tmp_path, monkeypatch, verb):
    # The four of `test_m2da_acceptance._MUTATING_SERVICE_FUNCTIONS`' five session functions that
    # take the lock, plus M3A-2b's `correct_participant` and `close_session`, which take the same
    # root first and lock before they load. `init_session` is the one deliberately absent: it
    # *creates* the root, so there is no manifest to load inside a lock and nothing for this
    # ordering to be about.
    #
    # A manifest read before the lock is a manifest another process may replace before the
    # read-modify-commit cycle closes over it. The spy asserts the lock is *held* at the instant the
    # manifest is read, which is the property itself rather than a proxy for it -- and it is
    # installed on `session_manifest._load_layout`, the loader these services actually use.
    root = _closable(tmp_path) if verb == "close_session" else _declaring_session(tmp_path)
    incoming = tmp_path / "incoming" / "instructions.md"
    incoming.parent.mkdir(exist_ok=True)
    incoming.write_bytes(b"# instructions\n")
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    calls = {
        "add_participant": lambda: participant_service.add_participant(
            root, participant=_second_participant(), actor=ACTOR
        ),
        "correct_participant": lambda: participant_service.correct_participant(
            root,
            participant_id=_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"],
            name="Alexandra Operator",
            actor=ACTOR,
        ),
        "declare": lambda: declaration_service.declare(
            root,
            kind="developer-instructions",
            ref="docs/dev/x.md",
            file=incoming,
            actor=ACTOR,
        ),
        "open_session": lambda: session_service.open_session(root, actor=ACTOR, confirmed=True),
        "close_session": lambda: session_close_service.close_session(
            root, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
        ),
        "repair_session": lambda: session_repair_service.repair_session(
            root, actor=ACTOR, confirmed=True
        ),
    }
    result = calls[verb]()

    assert result.ok, result.to_json()
    assert order[:2] == ["lock", "load"]


@pytest.mark.parametrize(
    "module",
    [
        session_service,
        participant_service,
        declaration_service,
        session_close_service,
        session_repair_service,
    ],
    ids=_module_name,
)
def test_the_session_services_call_the_lock_and_the_loader_through_module_attributes(module):
    # The ordering test above patches `lock.acquire_workspace_lock` and
    # `session_manifest._load_layout` on the module objects; a `from ... import` binding here
    # would silently defeat both patches and make that assertion vacuous. The same source-level
    # guard `test_workspace_repair.py`, `test_intake_service.py` and `test_plan_service.py` apply to
    # their own modules. The five are every module that takes the session's lock.
    source = Path(module.__file__).read_text(encoding="utf-8")

    assert "lock.acquire_workspace_lock(" in source
    assert "session_manifest._load_layout(" in source
    assert "import acquire_workspace_lock" not in source
    assert "import _load_layout" not in source


# --------------------------------------------------------------------------
# The shared readers live on `session_declarations` and `bound_plan`, so the services stay acyclic
#
# M3A-2a Task 1. `trial_service` needs the declaration readers for a trial's frozen initial state
# and `required_instruction_refs` for the shape-checked read of the bound plan's test cases, while
# `session_view_service.get_session_view` must by the end of that plan report trials -- which is a
# cycle if the readers stay on the session's services. They move **down**, onto
# `session_declarations` and `bound_plan`, which every session service may depend on: `trial_service`
# and `evidence_service` both need them, and neither may import a service that governs the session.
# `session_view_service` reads the trials through `trial_records`, which is below both services.
#
# These tests pin the moved behavior at its new home *and* every refusal it raises, so the move is
# proved to have changed nothing rather than merely believed to have.
# --------------------------------------------------------------------------


def _bound_session(parent: Path, plan) -> Path:
    """A session bound to a bundle whose `assessment_plan` is exactly `plan`.

    Takes the artifact whole rather than only its refs, because the shape guards below bind to
    bundles that are not plan-shaped at all -- which is precisely the content `read_bound_artifact`
    verifies and does not schema-check.
    """
    parent.mkdir(parents=True, exist_ok=True)
    source = _workbench_fixtures.make_bare_workspace(parent, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source, artifact_contents={"assessment_plan": plan})
    root = parent / "session"
    result = session_service.init_session(root, from_frozen=source, actor=ACTOR)
    assert result.ok, result.to_json()
    return root


def _retrack_object(root: Path, name: str, document) -> None:
    """Write `document` as the tracked object `name` and point `session.yaml` at it.

    Content-addressed, so its bytes match its own filename perfectly -- which is the point: content
    addressing proves a file has not been edited since it was written and can say nothing about
    whether the thing written was a declaration of this session at all.
    """
    path = storage.write_content_addressed_object(root / "declarations", name, document)
    manifest_path = root / SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"][name] = str(path.relative_to(root))
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")


def _declaration_document(root: Path, **overrides) -> dict:
    document = {
        "declaration_id": "dec-" + "0" * 32,
        "session_id": session_manifest._load_layout(root).session_id,
        "kind": "configuration-baseline",
        "locator": "/incoming/baseline.json",
        "hash": "sha256:" + "0" * 64,
        "object": "configuration_baseline_bytes",
        "declared_by": ACTOR,
        "declared_at": "2026-08-22T10:00:00Z",
    }
    document.update(overrides)
    return document


REFS = ("docs/dev/edit.md", "docs/dev/export.md")


def test_the_declaration_readers_are_public_on_session_declarations(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=REFS)
    layout = session_manifest._load_layout(root)

    declarations = session_declarations.load_declarations(layout)

    assert declarations["configuration-baseline"]["kind"] == "configuration-baseline"
    assert sorted(declarations["developer-instructions"]) == sorted(REFS)


def test_the_empty_declaration_shape_names_every_kind(tmp_path):
    layout = session_manifest._load_layout(_bound_session(tmp_path, {"test_cases": []}))

    assert session_declarations.load_declarations(layout) == {
        "configuration-baseline": None,
        "developer-instructions": {},
    }


def test_the_keyed_declaration_object_name_carries_the_whole_digest():
    name = assessment_session.declaration_object_name("developer-instructions", "docs/dev/x.md")

    assert len(name) == len("developer_instructions_") + 64
    assert name != assessment_session.declaration_object_name(
        "developer-instructions", "docs/dev/y.md"
    )
    assert (
        assessment_session.declaration_object_name("configuration-baseline", None)
        == "configuration_baseline"
    )


def test_the_declaration_kinds_come_from_the_vocabulary():
    kinds = assessment_session.declaration_kinds()

    assert assessment_session.KEYED_DECLARATION_KIND in kinds
    assert "configuration-baseline" in kinds
    # Memoized, and the same tuple object on the second call -- the read is a YAML parse.
    assert assessment_session.declaration_kinds() is kinds


@pytest.mark.parametrize(
    "name, is_document",
    [
        ("configuration_baseline", True),
        ("configuration_baseline_bytes", False),
        ("developer_instructions_" + "a" * 64, True),
        ("developer_instructions_" + "a" * 64 + "_bytes", False),
        ("participant_register", False),
    ],
)
def test_the_declaration_document_slots_are_derived_not_listed(name, is_document):
    assert session_declarations._is_declaration_document_name(name) is is_document


def test_a_hash_valid_document_that_is_not_a_declaration_is_refused_by_the_reader(tmp_path):
    root = _bound_session(tmp_path, {"test_cases": []})
    _retrack_object(root, "configuration_baseline", ["not", "a", "declaration"])
    layout = session_manifest._load_layout(root)

    with pytest.raises(WorkbenchError) as caught:
        session_declarations.load_declarations(layout)

    assert caught.value.issue.code == "declaration-invalid"
    assert caught.value.issue.location == "objects.configuration_baseline"


def test_a_declaration_filed_in_another_slot_is_refused_by_the_reader(tmp_path):
    root = _bound_session(tmp_path, {"test_cases": []})
    misplaced = assessment_session.declaration_object_name(
        "developer-instructions", "docs/dev/two.md"
    )
    _retrack_object(
        root,
        misplaced,
        _declaration_document(root, kind="developer-instructions", ref="docs/dev/one.md"),
    )
    layout = session_manifest._load_layout(root)

    with pytest.raises(WorkbenchError) as caught:
        session_declarations._read_declaration_document(layout, misplaced)

    assert caught.value.issue.code == "declaration-invalid"
    assert "slot" in caught.value.issue.message


def test_another_sessions_declaration_is_refused_by_the_reader(tmp_path):
    root = _bound_session(tmp_path, {"test_cases": []})
    _retrack_object(
        root,
        "configuration_baseline",
        _declaration_document(root, session_id="ses-" + "0" * 32),
    )
    layout = session_manifest._load_layout(root)

    with pytest.raises(WorkbenchError) as caught:
        session_declarations.load_declarations(layout)

    assert caught.value.issue.code == "declaration-session-mismatch"


def test_the_collecting_reader_reports_the_damaged_document_beside_what_survived(tmp_path):
    # `load_declarations` is all-or-nothing; `_declarations_with_failures` is the spelling
    # `get_session_view` needs, and the difference between them survives the move.
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=REFS)
    _retrack_object(root, "configuration_baseline", ["not", "a", "declaration"])
    layout = session_manifest._load_layout(root)

    declarations, failures = session_declarations._declarations_with_failures(layout)

    assert [failure.issue.code for failure in failures] == ["declaration-invalid"]
    assert declarations["configuration-baseline"] is None
    assert sorted(declarations["developer-instructions"]) == sorted(REFS)


def test_required_instruction_refs_reads_the_bound_plan(tmp_path):
    root = _bound_session(
        tmp_path,
        {
            "test_cases": [
                {"id": "tc-1", "developer_instructions_ref": REFS[1]},
                {"id": "tc-2", "developer_instructions_ref": REFS[0]},
                {"id": "tc-3", "developer_instructions_ref": REFS[0]},
                {"id": "tc-4"},
            ]
        },
    )
    layout = session_manifest._load_layout(root)

    assert bound_plan.required_instruction_refs(layout) == sorted(REFS)


def test_a_bound_plan_with_no_test_cases_still_requires_nothing(tmp_path):
    layout = session_manifest._load_layout(_bound_session(tmp_path, {"plan_version": 1}))

    assert bound_plan.required_instruction_refs(layout) == []


@pytest.mark.parametrize(
    "plan",
    (
        "not an object",
        ["tc-1", "tc-2"],
        7,
        {"test_cases": "tc-1"},
        {"test_cases": [42]},
        {"test_cases": [{"id": "tc-1", "developer_instructions_ref": 5}]},
    ),
)
def test_a_bound_plan_of_the_wrong_shape_is_refused_not_an_attribute_error(tmp_path, plan):
    layout = session_manifest._load_layout(_bound_session(tmp_path, plan))

    with pytest.raises(WorkbenchError) as caught:
        bound_plan.required_instruction_refs(layout)

    assert caught.value.issue.code == "plan-binding-unreachable"
    assert caught.value.issue.location == "plan_binding.assessment_plan"


def test_the_two_session_phase_probes_answer_from_the_status(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=REFS)
    opened = session_manifest._load_layout(root)
    declaring = session_manifest._load_layout(
        _bound_session(tmp_path / "second", {"test_cases": []})
    )

    assert session_manifest._session_open_issue(declaring, "declaring") is None
    assert session_manifest._session_open_issue(opened, "declaring").code == "session-open"
    assert session_manifest._session_not_open_issue(opened, "recording") is None
    not_open = session_manifest._session_not_open_issue(declaring, "starting a trial")
    assert not_open.code == "session-not-open"
    assert "starting a trial" in not_open.message
    assert not_open.location == SESSION_MANIFEST_NAME


def test_a_root_that_is_not_a_session_is_probed_before_any_lock_is_taken(tmp_path, monkeypatch):
    """The probe answers, and **no lock is taken**, which is what the name claims.

    Calling the predicate on its own could not observe the second half: no service runs, so no lock
    could exist whatever the services did. So a real writing verb is driven against a root that is
    not a session, through the shared acquisition spy -- a lock file left in a directory the
    assessor merely mistyped is a side effect of a refusal, and the probe runs outside the lock
    block precisely to avoid it."""
    nowhere = tmp_path / "nowhere"

    assert session_manifest._missing_session_issue(nowhere).code == "session-not-found"

    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)
    result = participant_service.add_participant(
        nowhere, participant=_second_participant(), actor=ACTOR
    )

    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert taken == []
    assert _entries(tmp_path) == []


def test_an_unaskable_root_is_reported_rather_than_escaping_as_an_os_error(tmp_path):
    # `exists` answers "no" for a missing path, not for every failure: a component too long for the
    # filesystem surfaces as an `OSError`, which every caller runs *outside* its lock block.
    unaskable = Path(str(tmp_path) + "/" + "n" * 4096)

    issue = session_manifest._missing_session_issue(unaskable)

    assert issue.code == "session-root-invalid"


def test_the_naming_rule_and_the_choices_source_stay_reachable_from_the_service():
    # Thin re-exports, kept because `session_setup_commands.py` builds `--kind`'s choices
    # through `session_service.declaration_kinds` and the acceptance pins name both as service
    # functions.
    assert session_service.declaration_kinds is assessment_session.declaration_kinds
    assert session_service.declaration_object_name is assessment_session.declaration_object_name


@pytest.mark.parametrize(
    "module",
    LOWER_MODULES,
    ids=_module_name,
)
def test_assessment_session_imports_no_service_module(module):
    """The acyclicity claim, at the source level: `assessment_session` is the bottom of the session
    stack, `session_manifest` sits directly on it, and the shared commit tail and the readers of the
    plan, the register, the declarations, the comparisons and the published report sit on both, so
    none of them may import anything above them: `session_service` and `checkpoint_service`, the
    modules made out of either, `trial_records`, `trial_service` and `evidence_service`. A cycle
    here is not a style complaint: Python resolves it as a half-initialized module at import time,
    which surfaces as an `AttributeError` raised from a module that plainly defines the name.
    """
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.rsplit(".", 1)[-1] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.update(alias.name for alias in node.names)
            if node.module:
                imported.add(node.module.rsplit(".", 1)[-1])

    above = {
        *_workbench_fixtures.SESSION_SERVICE_FAMILY,
        *_workbench_fixtures.CHECKPOINT_FAMILY,
        "trial_records",
        "trial_service",
        "evidence_service",
    }
    assert not (imported & above), f"{sorted(imported)} would make the session services cyclic"


# --------------------------------------------------------------------------
# `session show` and `session validate` read the records downward, and once
# --------------------------------------------------------------------------


def test_the_read_verbs_reach_the_record_services_through_module_attributes():
    # The same source-level guard the lock and the loader get above, for the two modules the read
    # verbs import downward: a `from trial_records import ...` binding would defeat the spies
    # `test_session_diagnostics.py` and the test below set on the module objects, and would make
    # those assertions vacuous rather than failing. Each call is asked of the modules that make it.
    trials = "trial_records.load_trials_with_failures("
    trial_view = "trial_records.trial_summaries("
    evidence = "evidence_service.evidence_summaries("
    calls = {
        session_diagnostics: (trials, trial_view, evidence),
        session_inspection: (evidence,),
        session_close_service: (trials, evidence),
        session_view_service: (trial_view,),
    }
    for module, expected in calls.items():
        source = Path(module.__file__).read_text(encoding="utf-8")
        for call in expected:
            assert call in source, (_module_name(module), call)


@pytest.mark.parametrize("module", LOWER_MODULES + SERVICE_MODULES, ids=_module_name)
def test_no_session_module_imports_a_record_reader_by_name(module):
    # The other half of the test above, over every module the two session files were split into: the
    # binding that would defeat the spies can be written in any of them.
    source = Path(module.__file__).read_text(encoding="utf-8")

    assert "import load_trials_with_failures" not in source
    assert "import trial_summaries" not in source
    assert "import evidence_summaries" not in source


@pytest.mark.parametrize("verb", ["get_session_view", "validate_session"], ids=["show", "validate"])
def test_the_read_verbs_load_the_trials_exactly_once(tmp_path, monkeypatch, verb):
    """A view reports a damaged trial **once**, which is only true if it reads them once.

    `trial_summaries` and `evidence_summaries` both take the documents the caller has already read
    rather than reading them, so the trial half of the view and the evidence half agree about a
    session that is being written while it is read -- and so one broken document produces one
    issue rather than two.
    """
    root = _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=("docs/dev/create-arxml.md",)
    )
    started = trial_service.start_trial(
        root,
        test_case_ref="tc-1",
        performed_by=_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"],
        actor=ACTOR,
    )
    assert started.ok, started.to_json()

    calls = []
    reader = trial_records.load_trials_with_failures

    def counting(layout):
        calls.append(layout)
        return reader(layout)

    monkeypatch.setattr(trial_records, "load_trials_with_failures", counting)

    result = getattr(session_view_service, verb)(root)

    assert result.ok, result.to_json()
    assert len(calls) == 1


# --------------------------------------------------------------------------
# `session show` grows: the counts, and the session's readiness for `close`
# --------------------------------------------------------------------------


OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
REF = "docs/dev/create-arxml.md"


def _closable(tmp_path: Path, **kwargs) -> Path:
    """An open session whose input checkpoint is closed and which has attempted nothing."""
    return _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True, instruction_refs=(REF,), **kwargs
    )


def _readiness(root: Path) -> dict:
    result = session_view_service.get_session_view(root)
    assert result.data is not None, result.to_json()
    return result.data["close_readiness"]


def _first_blocking(readiness: dict) -> dict:
    for entry in readiness["checks"]:
        if entry["holds"] is False:
            return entry
    return {}


def test_show_reports_a_count_for_every_record_kind_a_session_holds(tmp_path):
    root = _closable(tmp_path)
    trial = trial_service.start_trial(
        root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["counts"] == {
        "trials": 1,
        "evidence": 1,
        "checkpoints": 0,
        "resolutions": 0,
        "gate_records": 0,
        "comparisons": 0,
        "report": False,
    }
    assert result.data["counts"]["trials"] == len(result.data["trials"])
    assert result.data["counts"]["evidence"] == len(result.data["evidence"])


def test_show_counts_the_checkpoint_records_a_session_has_recorded(tmp_path):
    root = _workbench_fixtures.make_session_with_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(REF,)
    )

    result = session_view_service.get_session_view(root)

    assert result.data["counts"]["checkpoints"] == 1
    assert result.data["counts"]["gate_records"] == 0


def test_show_reports_every_close_check_in_the_order_close_runs_them(tmp_path):
    root = _closable(tmp_path)

    readiness = _readiness(root)

    assert [entry["check"] for entry in readiness["checks"]] == list(range(1, 11))
    assert [entry["name"] for entry in readiness["checks"]] == list(
        session_close_checks.CLOSE_CHECKS
    )
    assert len(session_close_checks.CLOSE_CHECKS) == 10


def test_a_closable_session_is_reported_closable_and_then_closes(tmp_path):
    root = _closable(tmp_path)

    readiness = _readiness(root)

    assert readiness["closable"] is True
    assert readiness["idempotent"] is False
    # Every check a read can judge holds; only the caller's flag is left, and it is not judged here.
    assert [entry["holds"] for entry in readiness["checks"]] == [True] * 9 + [None]
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok


def test_the_readiness_report_answers_every_check_at_once_where_a_refusal_answers_one(tmp_path):
    """The whole reason it earns its keep: `close` stops at the first failing check by design, so
    probing by refusal answers one question per attempt."""
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))
    trial = trial_service.start_trial(
        root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()

    readiness = _readiness(root)

    refusing = {entry["name"] for entry in readiness["checks"] if entry["holds"] is False}
    assert {"input-checkpoint-closed", "trials-closed", "control-points-recorded"} <= refusing
    assert readiness["closable"] is False
    # One attempt would have named only the first of them.
    refusal = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert [issue.code for issue in refusal.issues] == ["input-checkpoint-missing"]


@pytest.mark.parametrize(
    "state",
    [
        "not-open",
        "no-input-checkpoint",
        "input-checkpoint-in-progress",
        "trial-in-progress",
        "unrecorded-control-points",
        "unconfirmed",
        "closable",
    ],
)
def test_the_readiness_report_and_close_session_cannot_disagree(tmp_path, state):
    """One producer, two callers: what `show` reports as the first refusing check is exactly what
    `close` refuses with, and a session `show` calls closable is one `close --confirm` closes."""
    confirmed = state != "unconfirmed"
    if state == "not-open":
        workspace = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
        _workbench_fixtures.publish_frozen_bundle(workspace)
        root = tmp_path / "unopened"
        assert session_service.init_session(root, from_frozen=workspace, actor=ACTOR).ok
    elif state == "no-input-checkpoint":
        root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))
    elif state == "input-checkpoint-in-progress":
        root = _workbench_fixtures.make_session_with_input_checkpoint(
            tmp_path, actor=ACTOR, closed=False, instruction_refs=(REF,)
        )
    elif state == "trial-in-progress":
        root = _closable(tmp_path)
        assert trial_service.start_trial(
            root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
        ).ok
    elif state == "unrecorded-control-points":
        root = _closable(tmp_path)
        trial = trial_service.start_trial(
            root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
        )
        assert trial.ok, trial.to_json()
        assert trial_service.close_trial(
            root,
            trial_id=trial.data["trial_id"],
            final_state="the model was exported",
            performed_by=OPERATOR,
            actor=ACTOR,
            confirmed=True,
        ).ok
    else:
        root = _closable(tmp_path)

    readiness = _readiness(root)
    result = session_close_service.close_session(root, actor=ACTOR, confirmed=confirmed)

    if state in ("closable", "unconfirmed"):
        assert readiness["closable"] is True
        assert result.ok is confirmed
        if not confirmed:
            assert [issue.code for issue in result.issues] == ["confirmation-required"]
        return
    assert readiness["closable"] is False
    blocking = _first_blocking(readiness)
    assert [issue["code"] for issue in blocking["issues"]] == [
        issue.code for issue in result.issues
    ]


def test_a_closed_session_is_reported_idempotently_closable_and_the_rest_is_not_evaluated(
    tmp_path,
):
    root = _closable(tmp_path)
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok

    readiness = _readiness(root)

    assert readiness["idempotent"] is True
    assert readiness["closable"] is True
    assert readiness["checks"][0]["holds"] is True
    # `close_session` returns at check 1 without evaluating the rest, and a report that judged
    # them anyway would say `session-not-open` about a session that closes successfully.
    assert [entry["holds"] for entry in readiness["checks"][1:]] == [None] * 9
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=False).ok


def test_a_refusing_check_carries_the_issue_close_would_refuse_with(tmp_path):
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))

    readiness = _readiness(root)

    blocking = _first_blocking(readiness)
    assert blocking["name"] == "input-checkpoint-closed"
    assert [issue["code"] for issue in blocking["issues"]] == ["input-checkpoint-missing"]
    assert blocking["issues"][0]["message"]
    assert "input-checkpoint-start" in blocking["issues"][0]["message"]


def _damage(root: Path, category: str, object_name: str) -> None:
    """Replace one tracked object with a document that is not valid against its own schema.

    Written through the store and re-tracked, so the reader under test still re-hashes what it
    reads: what makes this document unreadable is its shape, not a hash it fails.
    """
    document = dict(_workbench_fixtures.read_session_object(root, object_name))
    document.pop("session_id", None)
    path = storage.write_content_addressed_object(root / category, object_name, document)
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][object_name] = str(path.relative_to(root))
    _workbench_fixtures.write_session_manifest(root, manifest)


def test_the_readiness_report_and_the_close_agree_about_a_damaged_checkpoint(tmp_path):
    """Task 15's promise: what `session show` says is outstanding is what `close --confirm` does.

    The two read the checkpoints through different spellings on purpose -- the close is
    all-or-nothing (`load_checkpoints`), because a record a reader silently dropped would be a
    control point reported as unanswered; the view keeps the survivors, because a view promises the
    parts of a damaged session that lived. They must still reach the same verdict, and check 6 is
    where they could have diverged: it judges completeness over the records it was handed.
    """
    root = _closable(tmp_path, control_points=("the only control point",))
    trial = trial_service.start_trial(
        root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=0,
        status="Fail",
        claim_type="state",
        performed_by=OPERATOR,
        recorded_by=OPERATOR,
        actor=ACTOR,
    )
    assert recorded.ok, recorded.to_json()
    closed = trial_service.close_trial(
        root,
        trial_id=trial.data["trial_id"],
        final_state="the SUT was left as found",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert closed.ok, closed.to_json()
    _damage(root, assessment_session.CHECKPOINTS_CATEGORY, recorded.data["object"])

    readiness = _readiness(root)
    refused = session_close_service.close_session(root, actor=ACTOR, confirmed=True)

    # The same check refuses in both, with the same code -- not "check 6 holds" in one and a
    # refusal in the other.
    assert _first_blocking(readiness)["name"] == "control-points-recorded"
    assert [issue["code"] for issue in _first_blocking(readiness)["issues"]] == [
        "checkpoint-invalid"
    ]
    assert [issue.code for issue in refused.issues] == ["checkpoint-invalid"]


def test_check_six_does_not_hold_over_a_trial_the_read_could_not_make_out(tmp_path):
    """Check 6 judges *over the trials*: which test cases were attempted, and therefore which
    control points are owed an answer. A trial the read dropped is a test case this check cannot
    see, so reporting "every control point is answered" over the ones that survived would be a
    completeness claim about a session nobody could read.

    Only the readiness report can show it: inside `close_session`, check 5 refuses on the same
    failure first. The report has no such ordering -- it renders every check -- which is exactly
    why the check has to answer for itself.
    """
    root = _closable(tmp_path)
    trial = trial_service.start_trial(
        root, test_case_ref="tc-1", performed_by=OPERATOR, actor=ACTOR
    )
    assert trial.ok, trial.to_json()
    _damage(
        root,
        assessment_session.TRIALS_CATEGORY,
        assessment_session._trial_object_name(trial.data["trial_id"]),
    )

    readiness = _readiness(root)

    control_points = next(
        entry for entry in readiness["checks"] if entry["name"] == "control-points-recorded"
    )
    assert control_points["holds"] is False
    assert [issue["code"] for issue in control_points["issues"]] == ["trial-invalid"]


def test_the_readiness_report_is_data_and_never_makes_a_healthy_show_fail(tmp_path):
    # An outstanding close check is not a *diagnosis*: a session mid-recording is exactly what an
    # open session looks like, so the report is `data` and `session show` stays `ok`.
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR, instruction_refs=(REF,))

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    assert result.data["close_readiness"]["closable"] is False


def test_show_still_reports_the_records_of_a_session_whose_bundle_has_drifted(tmp_path):
    root = _closable(tmp_path)
    published = next(
        path
        for path in (tmp_path / "workspace" / "frozen").iterdir()
        if path.name.startswith("reference_input_manifest-")
    )
    published.write_text(
        json.dumps(json.loads(published.read_text(encoding="utf-8")), indent=4),
        encoding="utf-8",
    )

    result = session_view_service.get_session_view(root)

    assert result.ok, result.to_json()
    readiness = result.data["close_readiness"]
    assert _first_blocking(readiness)["name"] == "plan-binding-verified"
    assert result.data["counts"]["evidence"] == 1


# --------------------------------------------------------------------------
# `session show` over comparisons and the report (M3C Task 14)
# --------------------------------------------------------------------------


def _codes(result) -> list[str]:
    return [issue.code for issue in result.issues]


def test_show_counts_every_comparison_and_says_whether_the_report_is_published(
    closed,
):
    draft = session_view_service.get_session_view(closed)
    assert draft.ok, draft.to_json()
    # The superseded one is still a record the session holds.
    assert draft.data["counts"]["comparisons"] == 2
    assert draft.data["counts"]["report"] is False

    # What a publication killed before its commit leaves: nothing the manifest calls published.
    (closed / "report").mkdir()
    assert session_view_service.get_session_view(closed).data["counts"]["report"] is False
    (closed / "report").rmdir()

    result = report_service.publish_report(closed, actor="kta", confirmed=True)
    assert result.ok, result.to_json()
    published = session_view_service.get_session_view(closed)
    assert published.ok, published.to_json()
    assert published.data["counts"] == {**draft.data["counts"], "report": True}

    (closed / "report" / assessment_session.REPORT_MARKDOWN_NAME).write_text("# Met\n")
    damaged = session_view_service.get_session_view(closed)
    assert _codes(damaged) == ["report-invalid"]
    assert damaged.data["counts"]["report"] is True


def test_show_reports_each_damaged_comparison_beside_the_count_of_the_rest(sessions, tmp_path):
    # Open: the checks of a closed session are not judged.
    root = Path(shutil.copytree(sessions.open, tmp_path / "session"))
    layout = session_manifest._load_layout(root)
    paths = [root / layout.objects[name] for name in session_manifest.comparison_objects(layout)]
    for damaged, path in enumerate(paths, start=1):
        path.write_bytes(b"{}")
        result = session_view_service.get_session_view(root)
        assert _codes(result) == ["content-hash-mismatch"] * damaged
        assert result.data["counts"]["comparisons"] == len(paths) - damaged
        (check,) = [
            entry
            for entry in result.data["close_readiness"]["checks"]
            if entry["name"] == "comparisons-recorded"
        ]
        assert check["holds"] is False
        assert [issue["code"] for issue in check["issues"]] == ["content-hash-mismatch"] * damaged


def test_the_ninth_check_waits_for_the_comparison_of_a_closed_trial(sessions, tmp_path):
    root = Path(shutil.copytree(sessions.open, tmp_path / "session"))

    def check() -> dict:
        (entry,) = [item for item in _readiness(root)["checks"] if item["check"] == 9]
        assert entry["name"] == "comparisons-recorded"
        return entry

    assert check()["holds"] is True
    trial = _epb_session.start_trial(root, _epb_session.normal_test_cases(root)[0]["id"])
    _epb_session.close_trial(root, trial)
    owed = check()
    assert owed["holds"] is False
    assert [issue["code"] for issue in owed["issues"]] == ["comparison-missing"]
    assert trial in owed["issues"][0]["message"]

    _epb_session.compare(tmp_path, root, trial)
    assert check()["holds"] is True
    assert session_view_service.get_session_view(root).data["counts"]["comparisons"] == 3
