"""Shared workbench test scaffolding: a hand-built workspace factory and a crash injector.

Every helper here is needed by several test modules, and all of them follow this repo's
established shared-scaffolding convention (`_wheel_inventory.py`, `_epb_selection.py`,
`_epb_reference_input.py`): one module owns the fixture-construction logic, each consuming test
module keeps only its own assertions. The four that carry the most weight:

- :func:`make_bare_workspace` builds a valid workspace **without** `init_workspace`, which does not
  exist until Task 7 -- Tasks 3-5 (`storage.py`, `audit.py`, `commit.py`) all need a real workspace
  to operate on before then. It is deliberately hand-built rather than a thin wrapper around the
  production code: a test that asserts the commit protocol behaves correctly on a workspace should
  not depend on the same production code to have produced that workspace. Its output is
  schema-validated on every call, so the hand-built shape cannot drift away from
  `assessment-workspace.schema.json` unnoticed.
- :func:`install_lock_then_load_spy` is the one lock-before-load ordering spy every mutating
  service's tests share -- `test_workspace_repair.py`, `test_intake_service*.py`,
  `test_plan_service*.py` and the tests of the session services, which pass it the session's own
  loader (M3A-1, `test_session_service.py` first). It asserts the workspace lock is *held at the
  instant the manifest is read*, rather than merely that `acquire_workspace_lock` was called first
  -- a weaker spy passes a genuine load-outside-the-lock defect, because acquisition happens in
  `__enter__`.
- :func:`make_open_session` (M3A-1) composes the whole declaring phase and leaves an **open**
  session behind: a frozen workspace with a published bundle, a session bound to it, its
  participants (:data:`DEFAULT_SESSION_PARTICIPANT` when the caller names none), its declarations,
  and `session open --confirm`. Shared because M3A-2's records all start from that one state, and
  four modules assembling it by hand would be four chances to assemble it differently.
- :func:`make_session_with_input_checkpoint` (M3A-2b) composes one lifecycle further on, and shares
  for the same reason: every record M3A-2b defines after the input checkpoint starts from a session
  that already has one, and `session close` requires it closed. Like its base it is driven through
  the real verbs, so the state carries the audit trail a supported command sequence produces.
  :func:`make_session_with_checkpoint` (M3A-2b) is its counterpart for the *procedural* checkpoint,
  shared for the identical reason: every record that cites a `chk-` id needs one to exist.
- :func:`inject_crash_after_manifest_replace` produces the one state the recoverable commit protocol
  exists to survive: `workspace.yaml` already carries a `last_operation`, but the audit entry that
  should accompany it was never appended. Tasks 5, 7 and 8 consume it to test the commit
  precondition (`"unaudited-prior-operation"`), `validate_workspace`'s read-only detection, and
  `repair_workspace`'s provenance-preserving catch-up append.

Unlike production `prepare_operation` (Task 5), the operation records minted here are
**deterministic** -- a counter-based id and a fixed timestamp -- so a test can assert exact
manifest/audit bytes without stubbing a clock.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import importlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import yaml

from tools.assessment import schema
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    checkpoint_service,
    declaration_service,
    evidence_service,
    input_checkpoint_service,
    participant_service,
    session_manifest,
    session_service,
    storage,
    trial_service,
)
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME, WORKSPACE_VERSION

#: `session_service` and the modules made out of it, by name: what no module below them may import.
#: The import guards of several test files share it, because a guard that asks for the substring
#: `session_service` does not see the others. `test_session_modules.py` checks that each one exists.
SESSION_SERVICE_FAMILY = (
    "session_service",
    "participant_service",
    "declaration_service",
    "session_diagnostics",
    "session_inspection",
    "session_close_checks",
    "session_close_service",
    "session_view_service",
    "session_repair_service",
)

#: `checkpoint_service` and the modules made out of it, by name, shared and checked like the tuple
#: above.
CHECKPOINT_FAMILY = (
    "checkpoint_records",
    "checkpoint_rules",
    "input_checkpoint_service",
    "checkpoint_service",
    "resolution_service",
    "gate_service",
    "checkpoint_view_service",
)

#: Where the append-only audit log lives inside a workspace. Declared here because Task 3's
#: scaffolding must write a workspace complete with its audit entry before `audit.py` (Task 4)
#: exists to own the constant; Task 4 adopts this exact path, and `test_audit.py` is where the two
#: are asserted to agree.
AUDIT_LOG_RELATIVE_PATH = "audit/audit-log.jsonl"

#: The subdirectories every workspace carries. `frozen/` is deliberately absent: it is created only
#: by `freeze_plan`'s atomic publish (Task 15), and its *existence* is what marks a frozen bundle.
WORKSPACE_SUBDIRECTORIES = ("intake", "reference", "generated", "reviews", "audit")

#: A fixed instant, so two workspaces built in one test are byte-comparable.
FIXTURE_TIMESTAMP = "2026-07-28T09:00:00Z"

_OPERATION_COUNTER = itertools.count(1)


def workbench_imports(source: str) -> list[tuple[str, tuple[str, ...]]]:
    """The workbench modules `source` imports, in order, each with the names bound out of it: none
    when the module is imported whole.

    The whole tree is walked, so an import inside a function or under `TYPE_CHECKING` counts too. A
    module of a subpackage is given as the subpackage.
    """
    package = "tools.assessment.workbench"
    found: list[tuple[str, tuple[str, ...]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported = [(alias.name, ()) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            origin = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            names = tuple(alias.name for alias in node.names)
            if origin == package:
                imported = [(f"{package}.{name}", ()) for name in names]
            else:
                imported = [(origin, names)]
        else:
            continue
        for name, bound in imported:
            if name.startswith(package + "."):
                found.append((name[len(package) + 1 :].split(".")[0], bound))
    return found


def imported_names(path: Path) -> set[str]:
    """Every workbench module the file imports, and every name it binds out of one."""
    found = workbench_imports(path.read_text(encoding="utf-8"))
    return {name for module, bound in found for name in (module, *bound)}


def make_operation(
    *,
    actor: str,
    operation_type: str = "workspace-init",
    detail: Optional[Mapping[str, Any]] = None,
    occurred_at: str = FIXTURE_TIMESTAMP,
) -> dict:
    """One deterministic, schema-shaped five-field operation record.

    The same five fields `workspace.yaml.last_operation` requires and `audit-event.schema.json`
    requires (`event_id` = `operation_id`, `event_type` = `operation_type`), which is what lets
    `repair_workspace` write a byte-for-byte faithful catch-up entry rather than a reconstruction.
    """
    return {
        "operation_id": f"op-{next(_OPERATION_COUNTER):08d}",
        "operation_type": operation_type,
        "actor": actor,
        "occurred_at": occurred_at,
        "detail": dict(detail or {}),
    }


def audit_event_for(operation: Mapping[str, Any]) -> dict:
    """The audit event that faithfully records `operation` -- a pure field rename, no new values."""
    return {
        "event_id": operation["operation_id"],
        "event_type": operation["operation_type"],
        "occurred_at": operation["occurred_at"],
        "actor": operation["actor"],
        "detail": dict(operation["detail"]),
    }


def read_audit_log_lines(root: Path) -> list[str]:
    """The audit log's lines, framed the way `audit.read_audit_log` frames them: `\\n`, and nothing
    else.

    Every test module that inspects the log by hand goes through here, because the obvious spelling
    -- `read_text(...).splitlines()` -- is a bug the production reader used to share: `read_text`
    translates CR and CRLF before the caller sees them, and `str.splitlines` additionally breaks on
    U+2028, U+2029, U+0085, `\\v`, `\\f` and U+001C-U+001E, none of which end a record in JSON
    Lines. A helper asserting against that framing would have kept agreeing with a reader that cut
    one valid event into two unparseable fragments (`audit` module docstring), so the scaffolding
    frames the file exactly as the reader does and no test can quietly re-adopt the broken shape.
    """
    path = Path(root) / AUDIT_LOG_RELATIVE_PATH
    if not path.exists():
        return []
    lines = path.read_bytes().decode("utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _events(root: Path) -> list[dict]:
    """The audit log's entries, in order."""
    return [json.loads(line) for line in read_audit_log_lines(root)]


def _log_bytes(root: Path) -> bytes:
    path = audit.audit_log_path(root)
    return path.read_bytes() if path.exists() else b""


def _fingerprint(root: Path) -> tuple:
    """Everything a refused or read-only command must leave untouched: each file's path and bytes.

    The whole tree's bytes, not only the manifest: a freeze refusal must be provable to have
    published nothing, and a `frozen/` directory appearing is exactly what that would look like.
    """
    return tuple(
        (str(path.relative_to(root)), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    )


def append_audit_line(root: Path, event: Mapping[str, Any]) -> None:
    """Append one JSON-Lines audit event, exactly as `audit.append_audit_event` (Task 4) will.

    Kept here (rather than deferred to Task 4's module) for the same reason
    :data:`AUDIT_LOG_RELATIVE_PATH` is: the scaffolding predates the production writer.
    """
    log_path = Path(root) / AUDIT_LOG_RELATIVE_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")


def link_through_a_loop(link: Path, target: str) -> None:
    """Make `link` lead to `target` through a symlink loop beside it.

    The kernel opens nothing through `link`. Python 3.11's `os.path.realpath` stops at the loop and
    answers with the path of `beyond`, which can be opened, and does not say that it is a link.
    """
    (link.parent / "loop").symlink_to("loop")
    (link.parent / "beyond").symlink_to(target)
    link.symlink_to("loop/../beyond")


def make_bare_workspace(
    parent: Path,
    *,
    actor: str,
    status: str = "new",
    objects: Optional[Mapping[str, str]] = None,
    name: str = "workspace",
    audited: bool = True,
) -> Path:
    """Hand-build a valid workspace under `parent/<name>` and return its root.

    Creates the five lifecycle subdirectories (never `frozen/`), a schema-valid `workspace.yaml`
    carrying a `last_operation`, and -- unless `audited=False`, which reproduces the
    crashed-before-the-audit-append state directly -- the matching audit entry.

    `parent` is the *containing* directory (a test's `tmp_path`, typically), not the workspace root
    itself, so a test can also place files deliberately outside the workspace: the symlink-escape
    and lock tests both need somewhere to put them.
    """
    root = Path(parent) / name
    for subdirectory in WORKSPACE_SUBDIRECTORIES:
        (root / subdirectory).mkdir(parents=True, exist_ok=True)

    operation = make_operation(actor=actor)
    manifest = {
        "workspace_version": WORKSPACE_VERSION,
        "status": status,
        "objects": dict(objects or {}),
        "last_operation": operation,
    }
    result = schema.validate_data(
        manifest, "assessment-workspace", source_label=f"<bare workspace {root}>"
    )
    assert result.ok, "hand-built workspace fixture is not schema-valid:\n" + result.format_report()

    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)
    if audited:
        append_audit_line(root, audit_event_for(operation))
    return root


def read_manifest(root: Path) -> dict:
    """Parse `root/workspace.yaml` (a plain read -- the manifest is not content-addressed)."""
    return yaml.safe_load((Path(root) / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))


#: The provenance a hand-published bundle carries, so a test can assert against fixed values.
FREEZE_ACTOR = "assessor-freezer"
FREEZE_INSTANT = "2026-07-28T10:15:00Z"

#: The artifact names a published bundle must cover, restated rather than imported from
#: `plan_service.GENERATED_ARTIFACT_NAMES` for the same reason this whole factory is hand-built (see
#: :func:`publish_frozen_bundle`): recovery is asserted against the *contract*, not against whatever
#: the producing service happens to do. Drift is loud rather than silent -- a seventh generated
#: artifact would make every bundle published here `frozen-bundle-invalid` on the first test run.
FROZEN_BUNDLE_ARTIFACT_NAMES = (
    "assessment_plan",
    "reference_input_manifest",
    "reference_input_payload",
    "operator_test_sheet",
    "control_point_list",
    "evidence_request",
)

#: The artifact :func:`publish_frozen_bundle`'s `omit_artifact` leaves out of the bundle while still
#: naming it in `content_hashes` -- the half-finished publish Task 8 must refuse to adopt.
OMITTED_BUNDLE_ARTIFACT = "assessment_plan"


def publish_frozen_bundle(
    root: Path,
    *,
    actor: str = FREEZE_ACTOR,
    frozen_at: str = FREEZE_INSTANT,
    operation_id: str = "op-freeze-00000001",
    operation_overrides: Optional[Mapping[str, Any]] = None,
    omit_artifact: bool = False,
    content_hashes: Optional[Mapping[str, str]] = None,
    artifact_contents: Optional[Mapping[str, Any]] = None,
) -> dict:
    """Hand-publish the state an interrupted `freeze_plan` leaves between its rename and its commit.

    Hand-built on purpose: recovery must work against the *contract*
    (`freeze-record.schema.json` plus the content-addressed naming `storage.py` fixes), not against
    whatever `freeze_plan` happens to do. `operation_overrides`/`omit_artifact`/`content_hashes`
    let a test publish a bundle that is deliberately self-inconsistent or incomplete, and
    `artifact_contents` lets one publish a bundle whose artifacts carry real content.

    The bundle covers **all** of :data:`FROZEN_BUNDLE_ARTIFACT_NAMES`, because that is what a
    complete bundle is: a record naming a subset (in the limit, `{}`) is a bundle that publishes
    less than a whole plan of record, and Task 8 refuses to adopt one. `content_hashes` overrides
    the recorded key set outright, which is how a test publishes that under-covering record.

    Shared because several test modules need it: `test_workspace_validate.py` and
    `test_workspace_repair.py` for the diagnose/repair pair, and `test_intake_service.py` for the
    refusals every mutating service owes a workspace whose plan of record is already published behind
    a status that never caught up.
    """
    frozen = Path(root) / "frozen"
    frozen.mkdir(parents=True, exist_ok=True)

    artifacts = {
        name: {name: {"artifact_version": 1, "entries": []}}
        for name in FROZEN_BUNDLE_ARTIFACT_NAMES
    }
    # `artifact_contents` replaces the placeholder content of the named artifacts, and the recorded
    # hashes follow it: M3A-1's `session open` reads the bound `assessment_plan` to learn which
    # `developer_instructions_ref`s its test cases require, so a test of that check needs a bundle
    # carrying a plan rather than a stand-in. Everything else about the publish is unchanged, so a
    # bundle built this way is still hand-built against the contract rather than against whatever
    # `freeze_plan` happens to do.
    artifacts.update(dict(artifact_contents or {}))
    published_hashes = {
        name: "sha256:" + storage.content_hash_hex(content) for name, content in artifacts.items()
    }
    for name, content in artifacts.items():
        if omit_artifact and name == OMITTED_BUNDLE_ARTIFACT:
            continue
        storage.write_content_addressed_object(frozen, name, content)
    content_hashes = dict(published_hashes) if content_hashes is None else dict(content_hashes)

    # Every binding the record states twice -- outer field and `freeze_operation.detail` -- built
    # from one mapping, exactly as `plan_freeze_service.freeze_plan` does, because that agreement is
    # what `frozen_bundle._freeze_record_disagreements` requires before a bundle is adopted.
    bindings = {
        "freeze_id": "freeze-00000001",
        "profile_id": "sut-profile-under-test",
        "review_id": "review-00000001",
        "content_hashes": dict(content_hashes),
    }
    operation = {
        "operation_id": operation_id,
        "operation_type": "plan-frozen",
        "actor": actor,
        "occurred_at": frozen_at,
        "detail": dict(bindings),
    }
    operation.update(operation_overrides or {})

    record = {
        "freeze_id": bindings["freeze_id"],
        "frozen_at": frozen_at,
        "actor": actor,
        "profile_id": bindings["profile_id"],
        "review_id": bindings["review_id"],
        "content_hashes": content_hashes,
        "freeze_operation": operation,
    }
    (frozen / "freeze-record.json").write_text(
        json.dumps(record, sort_keys=True, indent=2), encoding="utf-8"
    )
    return record


def install_lock_then_load_spy(monkeypatch, layout_module=None) -> list[str]:
    """Record the order of `acquire_workspace_lock`/`_load_layout`, and assert the lock is *held*.

    Every mutating service must lock **then** load: a manifest read before the lock is a manifest
    another process may replace before the read-modify-commit cycle closes over it, and for
    `freeze_plan` that means publishing content hashes taken from a manifest that no longer exists.

    Two properties make this spy able to catch that, and both are load-bearing:

    - the lock marker is appended **on `__enter__`**, not when `acquire_workspace_lock` is *called*.
      Acquisition happens in the context manager's `__enter__` (`test_lock.py::
      test_calling_acquire_without_entering_takes_nothing` pins that down), so a spy that recorded
      the call would prove only that the context-manager object was constructed before the load --
      which a genuine `cm = acquire(...); layout = load(); with cm:` defect satisfies;
    - `_load_layout` asserts the lock file **exists at the instant it is read**. That is the
      property itself, rather than a proxy for it.

    `layout_module` names *which* loader to spy on, because M3A-1 added a second manifest-governed
    root: the workspace services load through `workspace._load_layout` (the default) and the session
    services through `session_manifest._load_layout`. Passing the module rather than defaulting
    to the workspace for both is what keeps this able to catch a real ordering defect in a session
    service -- a spy on the wrong module's loader records no `load` at all and would assert nothing.

    Returns the growing list of markers, so a caller asserts `order[:2] == ["lock", "load"]`.
    Patches the `lock` and layout-module attributes, which is why every service calls them
    through those attributes rather than through `from ... import` bindings; each consuming test
    module has a source guard asserting its own module still does.
    """
    lock = importlib.import_module("tools.assessment.workbench.lock")
    if layout_module is None:
        layout_module = importlib.import_module("tools.assessment.workbench.workspace")
    order: list[str] = []
    real_lock = lock.acquire_workspace_lock
    real_load = layout_module._load_layout

    @contextlib.contextmanager
    def _lock_spy(lock_root, **kwargs):
        with real_lock(lock_root, **kwargs) as path:
            order.append("lock")
            yield path

    def _load_spy(load_root, *args, **kwargs):
        order.append("load")
        assert lock.workspace_lock_path(load_root).exists(), (
            f"{load_root}'s manifest was loaded while its workspace lock was not held -- the "
            "read-modify-commit cycle is not protected"
        )
        return real_load(load_root, *args, **kwargs)

    monkeypatch.setattr(lock, "acquire_workspace_lock", _lock_spy)
    monkeypatch.setattr(layout_module, "_load_layout", _load_spy)
    return order


def session_layout(root: Path) -> session_manifest.SessionLayout:
    """`root`'s loaded session layout. The spelling every session test module had of its own."""
    return session_manifest._load_layout(Path(root))


def read_session_manifest(root: Path) -> dict:
    """Parse `root/session.yaml` -- :func:`read_manifest`'s session counterpart, and a plain read
    for its reason: a manifest is not content-addressed."""
    return yaml.safe_load(
        (Path(root) / assessment_session.SESSION_MANIFEST_NAME).read_text(encoding="utf-8")
    )


def write_session_manifest(root: Path, manifest: Mapping[str, Any]) -> None:
    """Replace `root/session.yaml` with `manifest`, hand-edited past every service.

    The states a supported command sequence cannot reach -- a tracked object untracked, a slot
    repointed at another record -- and the whole reason the readers re-validate on every read.
    """
    (Path(root) / assessment_session.SESSION_MANIFEST_NAME).write_text(
        yaml.safe_dump(dict(manifest), sort_keys=False), encoding="utf-8"
    )


def read_session_object(root: Path, object_name: str) -> dict:
    """One tracked document of `root`, read content-addressed through `storage`.

    Through the store rather than by opening the path, so a test that reads a record back is also
    asserting the object still hashes to its own name.
    """
    layout = session_layout(root)
    return storage.read_content_addressed_object(layout.path_for(object_name))


def retrack_as_recorded(
    root: Path, name: str, document: Mapping[str, Any], *, like: Optional[str] = None
) -> None:
    """Track `document` as `name`, and make the audit log say that this is what was recorded.

    The one edit no read detects, because nothing signs the log. For a test of the rule *behind* the
    check against the log: a record edited in the manifest alone is refused before that rule is asked.
    `like` names the tracked record a **new** one is a copy of, whose operation is then copied too.
    """
    root = Path(root)
    tracked = read_session_manifest(root)["objects"][like or name]
    path = storage.write_content_addressed_object((root / tracked).parent, name, document)
    old, new = (Path(entry).stem.rpartition("-")[2] for entry in (tracked, path.name))
    log = root / AUDIT_LOG_RELATIVE_PATH
    if like is None:
        manifest = (root / "session.yaml").read_text(encoding="utf-8")
        (root / "session.yaml").write_text(manifest.replace(old, new), encoding="utf-8")
        log.write_text(log.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        return
    (line,) = [line for line in read_audit_log_lines(root) if old in line]
    prefix = os.path.commonprefix([like, name]).rstrip("0123456789abcdef")  # noqa: RUF071 -- object names, compared by character on purpose
    line = line.replace(old, new).replace(like[len(prefix) :], name[len(prefix) :])
    event = {**json.loads(line), "event_id": "op-" + "c" * 32}
    append_audit_line(root, event)
    manifest = read_session_manifest(root)
    manifest["objects"][name] = str(path.relative_to(root))
    write_session_manifest(root, manifest)


def forget_in_audit_log(root: Path, event_type: str, **detail: Any) -> None:
    """Remove the entries of `event_type` whose detail holds `detail` from the audit log: :func:`retrack_as_recorded`'s edit for
    a record that was dropped, so that the rule behind the check against the log is the one asked."""
    log = Path(root) / AUDIT_LOG_RELATIVE_PATH
    lines = read_audit_log_lines(root)

    def matches(event: Mapping[str, Any]) -> bool:
        return (
            event["event_type"] == event_type
            and detail.items()
            <= {key: value for key, value in event["detail"].items() if key in detail}.items()
        )

    kept = [line for line in lines if not matches(json.loads(line))]
    assert len(kept) < len(lines), f"the log holds no {event_type!r} entry to forget"
    log.write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")


def session_snapshot(root: Path, *, category: str) -> tuple:
    """`(manifest, audit lines, stored object names)` for one session category.

    The three things a refused write must not have moved, taken together because each could change
    on its own: a commit that replaced the manifest and never reached the audit append is exactly
    the recoverable state the protocol models, and an object written before a refusal would be an
    orphan nothing names. `category` names the subdirectory the verb under test writes into
    (`trials`, `evidence`), which is the only part that differs between modules.
    """
    directory = Path(root) / category
    stored = sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []
    return (read_session_manifest(root), read_audit_log_lines(root), stored)


def install_lock_acquisition_spy(monkeypatch) -> list[str]:
    """Record every workspace lock this process actually **holds**, so "takes no lock" is provable.

    The counterpart of :func:`install_lock_then_load_spy`, for the opposite claim. Asserting
    `not lock.workspace_lock_path(root).exists()` after a read verb proves nothing: `lock.py`
    removes the file on release, so every verb in the package -- `init`, `declare`, `open` --
    satisfies it, and a read verb that started taking the write lock would slip straight through.
    What has to be observed is the acquisition itself.

    Recorded on `__enter__` rather than on the call, for the reason that function's docstring gives:
    acquisition happens in the context manager's `__enter__`, so a spy that recorded construction
    would report a lock nobody took.

    Returns the growing list of locked roots, so a caller asserts `taken == []`.
    """
    lock = importlib.import_module("tools.assessment.workbench.lock")
    real_lock = lock.acquire_workspace_lock
    taken: list[str] = []

    @contextlib.contextmanager
    def _spy(lock_root, **kwargs):
        with real_lock(lock_root, **kwargs) as path:
            taken.append(str(lock_root))
            yield path

    monkeypatch.setattr(lock, "acquire_workspace_lock", _spy)
    return taken


class SimulatedCrash(RuntimeError):
    """The failure :func:`inject_crash_after_manifest_replace` raises.

    A dedicated class (not a bare `RuntimeError`) so a test can assert it caught *its own* injected
    failure and not some real error that happened to surface at the same point.
    """


def inject_crash_after_manifest_replace(
    monkeypatch,
    *,
    message: str = "simulated crash between the manifest replace and the audit append",
):
    """Make the audit append fail while letting the manifest replace succeed.

    Patches `append_audit_event` on the `tools.assessment.workbench.audit` module, so every caller
    that reaches it through the module attribute -- which is how `commit.py` calls it -- crashes
    *after* `workspace.yaml` has already been replaced. The result is a workspace whose
    `last_operation` has no corresponding audit entry: the exact state the commit protocol's
    precondition refuses to overwrite and `repair_workspace` exists to resolve.

    Returns :class:`SimulatedCrash` so the caller can `pytest.raises(...)` on it without importing
    it separately. The `audit` module is resolved at call time, not import time, because this
    scaffolding module is used by Task 3's tests, which run before `audit.py` exists.
    """
    audit = importlib.import_module("tools.assessment.workbench.audit")

    def _crash(*args, **kwargs):
        raise SimulatedCrash(message)

    monkeypatch.setattr(audit, "append_audit_event", _crash)
    return SimulatedCrash


#: The participant `make_open_session` registers when a caller names none. One operator, declared
#: organizationally independent -- the ordinary case, and the one M3A-2's records attribute to.
DEFAULT_SESSION_PARTICIPANT = {
    "id": "op-1",
    "name": "Alex Operator",
    "organization": "Independent Assessors Ltd",
    "roles": ["operator"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}

#: A second registered participant, deliberately **not** :data:`DEFAULT_SESSION_PARTICIPANT` and
#: deliberately holding no `operator` role -- opt-in, by naming it in a `participants=` sequence
#: passed to :func:`make_open_session`, so no existing caller that names none is affected.
#:
#: Exists so a test can name a *different* participant as `recorded_by` (or a gate record's
#: `reviewed_by`/`performed_by`, neither of which `resolve_attribution` gates on a role) than the one
#: named as `performed_by`, and assert the two fields separately. `DEFAULT_SESSION_PARTICIPANT` alone
#: cannot do that: a test that passes it as both leaves `performed_by` and `recorded_by` recording
#: the *same* id, so a service that quietly attributed one from the other would still write a
#: document that looked right. `resolve_attribution`'s stated policy is what decides the role this
#: one holds: the procedural checkpoint's and the input checkpoint's `performed_by` are held to
#: `operator`, but the recorder of either -- and every one of a gate record's two participants -- is
#: held to no role at all, so `assessor` (an act `docs/assessment-methodology.md` casts as
#: recording/judging what the operator did, never performing it) is a value the role policy can
#: never accidentally satisfy in place of `operator`.
SECOND_SESSION_PARTICIPANT = {
    "id": "asr-1",
    "name": "Riley Assessor",
    "organization": "Independent Assessors Ltd",
    "roles": ["assessor"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}


#: The reference facts the fixture bundle's `reference_input_manifest` selects, as
#: `(canonical_id, layer, fact_kind)`. **The manifest decides what an input checkpoint must answer**,
#: so this tuple *is* the inventory `input-checkpoint-start` seeds -- three facts across two layers,
#: enough for a test to answer one and leave the rest unrecorded without the count being a
#: coincidence.
FIXTURE_REFERENCE_FACTS = (
    ("ref-req-1", "requirements", "requirement"),
    ("ref-swc-1", "architecture", "component"),
    ("ref-port-1", "architecture", "port"),
)

#: The control points every test case of the fixture plan declares. **A procedural checkpoint
#: identifies its control point by index into this array**, resolved through the plan binding, so a
#: plan whose test cases declared none -- which is what this fixture published before M3A-2b's Task 9
#: -- is a plan no checkpoint can be recorded against at all. Two of them rather than one, so an
#: index *outside* the array is a different number from an index inside it and the range check is
#: exercised non-vacuously; the texts differ so a record copying the wrong one is visible.
FIXTURE_CONTROL_POINTS = (
    "the SUT reports the model loaded with no error dialog",
    "the exported ARXML is written to the path the instructions name",
)

#: The limitations the fixture bundle declares before scope freeze, as `(layer, operation, reason)`.
#: The first two share one `{layer, operation}` claim pair on purpose: M2's frozen `coverage_gap`
#: shape carries no id, so the pair is the only reference an `accepted-lossy` tolerance claim can
#: make, and a bundle where no pair repeats would make `tolerance_reasons`' whole reason for being an
#: array unexercised.
FIXTURE_COVERAGE_GAPS = (
    ("architecture", "export", "whole-model export drops the internal behavior of every SWC"),
    ("architecture", "export", "single-SWC export omits the connectors between components"),
    ("behavior", "generate", "generated code carries no state-machine transition guards"),
)


def fixture_content_digest(value: str) -> str:
    """A real, stable `sha256:` digest derived from `value`.

    Derived rather than a literal so two facts never share a digest by accident, and stable so two
    bundles published from the same inputs are byte-identical.
    """
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_reference_input_manifest(
    *,
    reference_facts: Optional[Sequence[Sequence[str]]] = None,
    coverage_gaps: Optional[Sequence[Sequence[str]]] = None,
) -> dict:
    """One schema-valid `reference_input_manifest` for a hand-published fixture bundle.

    Validated against `reference-input-manifest.schema.json` on every call, exactly as
    :func:`make_bare_workspace` validates the manifest it builds and for its reason: a hand-built
    fixture that drifted away from the contract would let a test assert against a document the
    producing service could never publish. M3A-2b's input checkpoint reads this artifact through the
    plan binding, so the placeholder every artifact carried before it (`{"artifact_version": 1,
    "entries": []}`) is no longer enough for the one artifact a session actually parses.
    """
    facts = FIXTURE_REFERENCE_FACTS if reference_facts is None else reference_facts
    gaps = FIXTURE_COVERAGE_GAPS if coverage_gaps is None else coverage_gaps
    manifest = {
        "reference_id": "fixture-reference-input",
        "version": "1.0.0",
        "scope_ref": {
            "profile_id": "sut-profile-under-test",
            "layers": ["requirements", "architecture"],
            "per_layer_operations": {
                "requirements": ["open-load"],
                "architecture": ["open-load", "export"],
            },
        },
        "selection_rules_ref": {
            "id": "fixture-selection-rules",
            "version": "1.0.0",
            "content_hash": fixture_content_digest("fixture-selection-rules"),
        },
        "source_manifest_ref": {
            "path": "reference/fact-manifest.yaml",
            "content_hash": fixture_content_digest("fixture-fact-manifest"),
        },
        "rpc_ref": {"reference_id": "fixture-reference-project", "version": "1.0.0"},
        "payload_ref": {"content_hash": fixture_content_digest("fixture-payload")},
        "selected_facts": [
            {
                "canonical_id": canonical_id,
                "layer": layer,
                "fact_kind": fact_kind,
                "content_digest": fixture_content_digest(canonical_id),
                "payload_ref": f"facts/{canonical_id}",
            }
            for canonical_id, layer, fact_kind in facts
        ],
        "payload_entries": [
            {
                "canonical_id": canonical_id,
                "content_digest": fixture_content_digest(canonical_id),
            }
            for canonical_id, _, _ in facts
        ],
        "coverage_gaps": [
            {"claim": {"layer": layer, "operation": operation}, "reason": reason}
            for layer, operation, reason in gaps
        ],
    }
    result = schema.validate_data(
        manifest, "reference-input-manifest", source_label="<fixture reference input manifest>"
    )
    assert result.ok, (
        "hand-built reference-input manifest fixture is not schema-valid:\n"
        + result.format_report()
    )
    return manifest


def make_open_session(
    parent: Path,
    *,
    actor: str,
    instruction_refs: Sequence[str] = (),
    participants: Optional[Sequence[Mapping[str, Any]]] = None,
    reference_facts: Optional[Sequence[Sequence[str]]] = None,
    coverage_gaps: Optional[Sequence[Sequence[str]]] = None,
    control_points: Any = None,
    workspace_name: str = "workspace",
    session_name: str = "session",
) -> Path:
    """A session at `parent/<session_name>`, opened and ready to record against.

    Composes the whole declaring phase: a frozen workspace publishing a bundle whose
    `assessment_plan` names `instruction_refs` and whose `reference_input_manifest` is a real,
    schema-valid manifest, a session bound to it, the participants, one `configuration-baseline`,
    one `developer-instructions` declaration per ref, and `session open --confirm`.

    `reference_facts` and `coverage_gaps` override what that manifest selects and declares -- the
    inventory M3A-2b's `input-checkpoint-start` seeds from and the claim pairs its tolerance claims
    resolve against. They are parameters rather than constants because a bundle selecting **no**
    facts cannot be checkpointed at all, which is a refusal a test has to be able to reach.

    `control_points` overrides what every test case declares, defaulting to
    :data:`FIXTURE_CONTROL_POINTS`. **They are real from M3A-2b's Task 9 on**: a procedural
    checkpoint identifies its control point by index into that array, resolved through the plan
    binding, so the test cases this fixture published before -- carrying none -- were test cases no
    checkpoint could be recorded against. It is a parameter for `reference_facts`' reason: a case
    declaring none, and one whose `control_points` is not an array at all, are both refusals a test
    has to be able to reach. Every existing caller is unaffected: nothing before Task 9 reads the
    field, and the default is the same for all of them.

    **Shared because M3A-2 needs one way to reach an open session.** Every record that milestone
    defines -- the trial, the input checkpoint, the operator result, the gate observation -- starts
    from this state, and four test modules each assembling it by hand would be four chances to
    assemble it slightly differently and then assert against their own variant.

    Driven through the *services* rather than by hand-writing the session's files, unlike
    :func:`publish_frozen_bundle`, and the difference is deliberate: that fixture reproduces a state
    an interrupted freeze leaves, which the code under test must handle without having produced it,
    whereas this one reproduces a state the code under test **does** produce, so building it any
    other way would be asserting against a session no supported command sequence can reach.
    """
    workspace_root = make_bare_workspace(parent, actor=actor, status="frozen", name=workspace_name)
    points = FIXTURE_CONTROL_POINTS if control_points is None else control_points
    plan = {
        "test_cases": [
            {
                "id": f"tc-{index}",
                "developer_instructions_ref": ref,
                # Carried verbatim, including a value that is not an array at all: the reader under
                # test has to diagnose a bundle somebody edited rather than crash on it.
                "control_points": list(points) if isinstance(points, (list, tuple)) else points,
            }
            for index, ref in enumerate(instruction_refs, 1)
        ]
    }
    publish_frozen_bundle(
        workspace_root,
        artifact_contents={
            "assessment_plan": plan,
            "reference_input_manifest": make_reference_input_manifest(
                reference_facts=reference_facts, coverage_gaps=coverage_gaps
            ),
        },
    )

    root = Path(parent) / session_name
    result = session_service.init_session(root, from_frozen=workspace_root, actor=actor)
    assert result.ok, f"fixture could not create the session:\n{result.to_json()}"

    for participant in participants or (DEFAULT_SESSION_PARTICIPANT,):
        # Deep, not `dict(...)`: `DEFAULT_SESSION_PARTICIPANT` carries a nested
        # `declared_independence` mapping, and a shallow copy would hand every test module that
        # uses this fixture the *same* nested object -- one mutation in one module reaching every
        # other one.
        result = participant_service.add_participant(
            root, participant=copy.deepcopy(participant), actor=actor
        )
        assert result.ok, f"fixture could not add a participant:\n{result.to_json()}"

    supplied = Path(parent) / f".{session_name}-declared"
    supplied.mkdir(parents=True, exist_ok=True)

    baseline = supplied / "configuration-baseline.json"
    baseline.write_text('{"toolchain": "fixture"}', encoding="utf-8")
    result = declaration_service.declare(
        root, kind="configuration-baseline", file=baseline, actor=actor
    )
    assert result.ok, f"fixture could not declare the baseline:\n{result.to_json()}"

    for index, ref in enumerate(instruction_refs, 1):
        instructions = supplied / f"developer-instructions-{index}.md"
        instructions.write_text(f"# instructions for {ref}\n", encoding="utf-8")
        result = declaration_service.declare(
            root,
            kind="developer-instructions",
            ref=ref,
            file=instructions,
            actor=actor,
        )
        assert result.ok, f"fixture could not declare {ref}:\n{result.to_json()}"

    result = session_service.open_session(root, actor=actor, confirmed=True)
    assert result.ok, f"fixture could not open the session:\n{result.to_json()}"
    return root


def make_session_with_input_checkpoint(
    parent: Path,
    *,
    actor: str,
    closed: bool = False,
    performed_by: Optional[str] = None,
    **session_kwargs: Any,
) -> Path:
    """An open session whose manifest-backed input checkpoint has been started -- and, with
    `closed=True`, answered in full and closed.

    :func:`make_open_session`'s counterpart one lifecycle further on, and shared for that fixture's
    own reason: M3A-2b's later records all start from a session that already has an input checkpoint,
    and each test module assembling it by hand would be another chance to assemble it differently.

    **Reached through the real verbs**, never by writing the record: `input-checkpoint-start`,
    `input-fact` per selected fact and `input-checkpoint-close`, so the state carries the audit trail
    and the content hashes a supported command sequence actually produces. `closed=True` answers
    every fact `exact` against one `note` intake this fixture takes in for the purpose -- the
    methodology makes an evidence reference an unconditional part of every recorded fact, so a closed
    inventory cannot be reached without one.

    `**session_kwargs` are :func:`make_open_session`'s, `performed_by` defaults to
    :data:`DEFAULT_SESSION_PARTICIPANT`'s id, and the session root is returned.
    """
    root = make_open_session(parent, actor=actor, **session_kwargs)
    record_input_checkpoint(parent, root, actor=actor, closed=closed, performed_by=performed_by)
    return root


def record_input_checkpoint(
    parent: Path,
    root: Path,
    *,
    actor: str,
    closed: bool = True,
    performed_by: Optional[str] = None,
) -> None:
    """:func:`make_session_with_input_checkpoint`'s verbs, over an open session made elsewhere."""
    performed_by = performed_by or DEFAULT_SESSION_PARTICIPANT["id"]

    result = input_checkpoint_service.start_input_checkpoint(
        root, performed_by=performed_by, actor=actor
    )
    assert result.ok, f"fixture could not start the input checkpoint:\n{result.to_json()}"
    if not closed:
        return

    supplied = Path(parent) / f".{root.name}-collected"
    supplied.mkdir(parents=True, exist_ok=True)
    note = supplied / "input-checkpoint.txt"
    note.write_text("every selected fact was read back from the SUT\n", encoding="utf-8")
    intake = evidence_service.add_evidence(
        root,
        kind="note",
        file=note,
        source="operator",
        collected_by=performed_by,
        actor=actor,
    )
    assert intake.ok, f"fixture could not record the checkpoint's evidence:\n{intake.to_json()}"

    layout = session_manifest._load_layout(root)
    manifest = bound_plan.read_bound_artifact(
        layout, input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
    )
    for fact in manifest["selected_facts"]:
        canonical_id = fact["canonical_id"]
        recorded = input_checkpoint_service.record_input_fact(
            root,
            canonical_id=canonical_id,
            state="exact",
            expected_sut_id="/SUT/" + canonical_id,
            inspection_method="read back through the SUT's model browser",
            evidence_refs=(intake.data["intake_id"],),
            recorded_by=performed_by,
            actor=actor,
        )
        assert recorded.ok, f"fixture could not record {canonical_id}:\n{recorded.to_json()}"

    result = input_checkpoint_service.close_input_checkpoint(root, actor=actor)
    assert result.ok, f"fixture could not close the input checkpoint:\n{result.to_json()}"


def make_session_with_checkpoint(
    parent: Path,
    *,
    actor: str,
    status: str = "Fail",
    control_point_index: int = 0,
    claim_type: str = "state",
    performed_by: Optional[str] = None,
    test_case_ref: str = "tc-1",
    **session_kwargs: Any,
) -> Path:
    """An open session that has recorded one **procedural** checkpoint against one trial.

    :func:`make_open_session`'s counterpart for the other M3A-2b lifecycle, and shared for the
    reason :func:`make_session_with_input_checkpoint` states: the records that *cite* a `chk-` id --
    an evidence intake bound to a checkpoint (Task 12), a resolution against one (Task 10), a gate
    determination resting on one (Task 11) -- all start from a session that already has one, and
    each test module assembling it by hand would be another chance to assemble it differently.

    **Reached through the real verbs**, never by writing the record: `trial-start` then `checkpoint`,
    so the state carries the audit trail, the trial's own `checkpoint_refs` back-reference and the
    content hashes a supported command sequence actually produces.

    `status` defaults to `Fail` deliberately: it is the outcome that needs no cited evidence at all,
    so a caller that only wants *a checkpoint to exist* does not have to take in an artifact first.
    A `Pass` would need a governing admissible item, which is this record kind's own rule and a
    thing a test should reach on purpose rather than inherit from a fixture.

    `**session_kwargs` are :func:`make_open_session`'s, `performed_by` defaults to
    :data:`DEFAULT_SESSION_PARTICIPANT`'s id, and the session root is returned -- the checkpoint's
    id is read back through `checkpoint_records.load_checkpoints`, so the fixture returns the same
    one thing every other session fixture here returns.
    """
    session_kwargs.setdefault("instruction_refs", ("docs/dev/create-arxml.md",))
    root = make_open_session(parent, actor=actor, **session_kwargs)
    performed_by = performed_by or DEFAULT_SESSION_PARTICIPANT["id"]

    trial = trial_service.start_trial(
        root, test_case_ref=test_case_ref, performed_by=performed_by, actor=actor
    )
    assert trial.ok, f"fixture could not start the trial:\n{trial.to_json()}"

    recorded = checkpoint_service.record_checkpoint(
        root,
        trial_ref=trial.data["trial_id"],
        control_point_index=control_point_index,
        status=status,
        claim_type=claim_type,
        performed_by=performed_by,
        recorded_by=performed_by,
        actor=actor,
    )
    assert recorded.ok, f"fixture could not record the checkpoint:\n{recorded.to_json()}"
    return root
