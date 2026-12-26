"""`input_checkpoint_service` -- the manifest-backed input checkpoint's three verbs.

Four properties carry this module:

1. **The manifest decides what must be answered.** `input-checkpoint-start` reads the bound
   `reference_input_manifest` through `bound_plan.read_bound_artifact` -- so the bytes are
   re-hashed against `plan_binding.content_hashes` before anything is read -- and seeds one entry per
   `selected_facts[]` entry. The operator cannot finish by answering the facts they remember
   (`input-checkpoint-incomplete`, naming every one), and cannot answer a fact the manifest does not
   select (`input-fact-unknown`).

2. **`accepted-lossy` is verified, never asserted.** The tolerance claim names the `{layer,
   operation}` pair of a `coverage_gaps[]` entry of the *frozen* manifest, and the service copies
   **every** matching gap's `reason` into the record. A pair the frozen bundle does not carry is
   `input-fact-tolerance-invalid`: a tolerance the bundle does not declare is not a tolerance
   declared before scope freeze.

3. **Every refusal writes nothing.** The bound manifest, the record, the cited intakes and the
   register are all read before the first byte is written, so every code below leaves the manifest,
   the audit trail and the store exactly as they were.

4. **Nothing is trusted because the last write produced it.** The reader re-hashes the object,
   re-validates it against its schema, re-checks `status` against `INPUT_CHECKPOINT_STATUS_VALUES`,
   checks the record is filed under the slot its own id names and checks it belongs to this session
   -- on every read, exactly as the trial and intake readers do.

Every session here is reached through `_workbench_fixtures.make_open_session` (or the
`make_session_with_input_checkpoint` composed on it), never assembled by hand, for the reason that
fixture's docstring gives: a session built any other way asserts against a state no supported command
sequence can reach.

`record_input_fact` has its own file, `test_input_checkpoint_service_facts.py`: property 2, and the
facts the manifest does not select.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from tools.assessment import input_checkpoint
from tools.assessment.tests import _wheel_inventory, _workbench_fixtures
from tools.assessment.tests._input_checkpoints import (
    OPERATOR,
    SHARED_GAP_CLAIM,
    _audit,
    _bound_manifest,
    _canonical_ids,
    _current,
    _document,
    _evidence,
    _layout,
    _record,
    _snapshot,
    _start,
    _wrote_nothing,
)
from tools.assessment.tests._session_records import (
    ACTOR,
    INSTRUCTIONS_REF,
    REVIEWER,
    _open_session,
    _protocol_snapshot,
)
from tools.assessment.workbench import (
    assessment_session,
    checkpoint_records,
    checkpoint_service,
    input_checkpoint_service,
    lock,
    participant_register,
    session_manifest,
    session_service,
    storage,
)

#: The three verbs this module's lifecycle writes with, in the order a session reaches them.
_WRITING_VERBS = ("start_input_checkpoint", "record_input_fact", "close_input_checkpoint")


def _writing_verbs(tmp_path: Path):
    """A session with a **fully answered** in-progress input checkpoint, and a call per verb that
    would write to it.

    Every one of the three is reachable from this one state: `input-checkpoint-start --supersedes`
    re-seeds the inventory, `input-fact` re-answers a seeded fact, and `input-checkpoint-close`
    closes it. Fully answered rather than freshly seeded, deliberately: `close_input_checkpoint`
    refuses `input-checkpoint-incomplete` **before** it reaches the commit at all, so over a seeded
    inventory the two tests below would be asserting a refusal that has nothing to do with the
    commit protocol. Everything this helper writes is written before it returns, so the only
    outstanding write when a call is made is the one under test.
    """
    root = _open_session(tmp_path)
    started = _start(root)
    assert started.ok, started.to_json()
    intake = _evidence(root, tmp_path)
    _record_every_fact(root, tmp_path)
    canonical_id = _canonical_ids(root)[0]
    calls = {
        "start_input_checkpoint": lambda: input_checkpoint_service.start_input_checkpoint(
            root,
            performed_by=OPERATOR,
            actor=ACTOR,
            supersedes=started.data["input_checkpoint_id"],
        ),
        "record_input_fact": lambda: _record(root, canonical_id, evidence_refs=(intake,)),
        "close_input_checkpoint": lambda: input_checkpoint_service.close_input_checkpoint(
            root, actor=ACTOR
        ),
    }
    return root, calls


# --------------------------------------------------------------------------
# The fixture bundle -- the inventory every test here answers
# --------------------------------------------------------------------------


def test_the_fixture_bundle_publishes_a_real_reference_input_manifest(tmp_path):
    # The placeholder every artifact carried before this task (`{"artifact_version": 1, "entries":
    # []}`) is not a manifest any input checkpoint could seed from, which is why the fixture now
    # publishes a schema-valid one. Asserted here rather than assumed, because every case below
    # answers *this* inventory.
    root = _open_session(tmp_path)

    manifest = _bound_manifest(root)

    assert [fact["canonical_id"] for fact in manifest["selected_facts"]] == [
        canonical_id for canonical_id, _, _ in _workbench_fixtures.FIXTURE_REFERENCE_FACTS
    ]
    assert manifest["coverage_gaps"] == [
        {"claim": {"layer": layer, "operation": operation}, "reason": reason}
        for layer, operation, reason in _workbench_fixtures.FIXTURE_COVERAGE_GAPS
    ]


def test_the_fixture_bundle_declares_one_claim_pair_twice(tmp_path):
    # The multi-gap case is only exercised non-vacuously if the fixture actually carries it.
    root = _open_session(tmp_path)

    reasons = input_checkpoint.declared_tolerance_reasons(_bound_manifest(root), **SHARED_GAP_CLAIM)

    assert len(reasons) == 2


# --------------------------------------------------------------------------
# `start_input_checkpoint`
# --------------------------------------------------------------------------


def test_the_checkpoint_is_committed_and_tracked_under_its_own_object(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    assert result.ok, result.to_json()
    checkpoint_id = result.data["input_checkpoint_id"]
    assert checkpoint_id.startswith(assessment_session.INPUT_CHECKPOINT_ID_PREFIX)
    assert re.fullmatch(
        r"[0-9a-f]{32}", checkpoint_id[len(assessment_session.INPUT_CHECKPOINT_ID_PREFIX) :]
    ), checkpoint_id

    expected_object = f"checkpoint-{checkpoint_id}"
    assert result.data["object"] == expected_object
    assert expected_object in _layout(root).objects


def test_the_committed_document_is_the_seeded_in_progress_inventory(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    document = _document(root, result.data["object"])
    assert document["status"] == assessment_session.INPUT_CHECKPOINT_IN_PROGRESS_STATUS
    assert document["session_id"] == _layout(root).session_id
    assert document["performed_by"] == OPERATOR
    assert document["facts"] == input_checkpoint.seed_facts(_bound_manifest(root))
    # Seeded and nothing more: an in-progress record carries no close time and a first checkpoint
    # supersedes nothing.
    assert "closed_at" not in document
    assert "supersedes" not in document


def test_the_seeded_facts_copy_the_manifest_verbatim_and_carry_no_state(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    facts = _document(root, result.data["object"])["facts"]
    selected = _bound_manifest(root)["selected_facts"]
    assert len(facts) == len(selected)
    for fact, entry in zip(facts, selected):
        assert set(fact) == set(input_checkpoint.SEEDED_FACT_FIELDS)
        for field in input_checkpoint.SEEDED_FACT_FIELDS:
            assert fact[field] == entry[field]


def test_the_manifest_ref_names_the_bytes_the_binding_was_verified_against(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    layout = _layout(root)
    document = _document(root, result.data["object"])
    assert document["manifest_ref"] == {
        "artifact": input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT,
        "content_hash": layout.plan_binding["content_hashes"][
            input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT
        ],
        "reference_id": _bound_manifest(root)["reference_id"],
    }
    assert result.data["manifest_ref"] == document["manifest_ref"]


def test_starting_the_checkpoint_leaves_the_session_status_alone(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    assert result.data["session"]["status"] == assessment_session.OPEN_STATUS
    assert _layout(root).status == assessment_session.OPEN_STATUS


def test_the_start_result_carries_the_documented_shape(tmp_path):
    root = _open_session(tmp_path)

    result = _start(root)

    assert set(result.data) == {
        "session",
        "input_checkpoint_id",
        "status",
        "manifest_ref",
        "fact_count",
        "unrecorded",
        "performed_by",
        "supersedes",
        "object",
        "path",
        "content_hash",
    }
    assert result.data["fact_count"] == len(_canonical_ids(root))
    assert result.data["unrecorded"] == _canonical_ids(root)
    assert result.data["performed_by"] == OPERATOR
    assert result.data["supersedes"] is None


def test_the_start_audit_entry_names_the_checkpoint_and_its_bytes(tmp_path):
    root = _open_session(tmp_path)
    before = len(_audit(root))

    result = _start(root)

    entries = _audit(root)
    assert len(entries) == before + 1
    entry = entries[-1]
    assert entry["event_type"] == assessment_session.INPUT_CHECKPOINT_STARTED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    assert entry["detail"]["input_checkpoint_id"] == result.data["input_checkpoint_id"]
    assert entry["detail"]["performed_by"] == OPERATOR
    assert entry["detail"]["content_hash"] == result.data["content_hash"]
    assert entry["detail"]["fact_count"] == result.data["fact_count"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "input_checkpoint_id",
        "performed_by",
        "manifest_content_hash",
        "fact_count",
        "supersedes",
        "content_hash",
    ]


def test_start_takes_the_lock_before_it_loads_the_manifest(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    assert _start(root).ok

    assert order[:2] == ["lock", "load"]


def test_start_refuses_a_session_that_does_not_exist(tmp_path):
    result = _start(tmp_path / "nowhere")

    assert [issue.code for issue in result.issues] == ["session-not-found"]


def test_start_refuses_a_session_that_is_not_open(tmp_path):
    workspace_root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(workspace_root)
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=workspace_root, actor=ACTOR).ok
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["session-not-open"]
    _wrote_nothing(root, before)


def test_start_refuses_a_performer_the_register_does_not_carry(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, performed_by="nobody")

    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    _wrote_nothing(root, before)


def test_start_refuses_a_performer_who_is_not_an_operator(tmp_path):
    # The methodology's step 4 names the *operator* as the one who records the input checkpoint, so
    # the trial record's role rule extends to this act rather than being restated for it.
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, performed_by=REVIEWER["id"])

    assert [issue.code for issue in result.issues] == ["role-not-held"]
    assert input_checkpoint_service.INPUT_CHECKPOINT_PERFORMER_ROLE in result.issues[0].message
    _wrote_nothing(root, before)


def test_start_refuses_a_second_checkpoint_without_supersedes(tmp_path):
    root = _open_session(tmp_path)
    first = _start(root)
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-exists"]
    assert first.data["input_checkpoint_id"] in result.issues[0].message
    _wrote_nothing(root, before)


def test_start_refuses_a_supersedes_this_session_does_not_track(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    before = _snapshot(root)

    result = _start(root, supersedes=assessment_session.INPUT_CHECKPOINT_ID_PREFIX + "0" * 32)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-missing"]
    _wrote_nothing(root, before)


def test_start_refuses_supersedes_when_there_is_nothing_to_supersede(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = _start(root, supersedes=assessment_session.INPUT_CHECKPOINT_ID_PREFIX + "0" * 32)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-missing"]
    _wrote_nothing(root, before)


def test_start_refuses_superseding_a_record_that_is_no_longer_current(tmp_path):
    # Superseding an already-superseded record would leave two records nothing supersedes, and
    # "the session's current input checkpoint" would stop having one answer.
    root = _open_session(tmp_path)
    first = _start(root).data["input_checkpoint_id"]
    second = _start(root, supersedes=first).data["input_checkpoint_id"]
    before = _snapshot(root)

    result = _start(root, supersedes=first)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-exists"]
    assert second in result.issues[0].message
    _wrote_nothing(root, before)


def test_a_superseding_start_tracks_both_records_and_makes_the_new_one_current(tmp_path):
    root = _open_session(tmp_path)
    first = _start(root)
    first_id = first.data["input_checkpoint_id"]

    second = _start(root, supersedes=first_id)

    assert second.ok, second.to_json()
    second_id = second.data["input_checkpoint_id"]
    assert second.data["supersedes"] == first_id
    objects = _layout(root).objects
    assert f"checkpoint-{first_id}" in objects
    assert f"checkpoint-{second_id}" in objects
    # The superseded record is left exactly as it was: nothing here is ever rewritten.
    assert _document(root, f"checkpoint-{first_id}")["input_checkpoint_id"] == first_id
    assert _current(root)["input_checkpoint_id"] == second_id


def test_start_refuses_a_bundle_that_selects_no_facts(tmp_path):
    # A manifest selecting nothing cannot be checkpointed: the record's own `minItems: 1` would
    # refuse the document, and an empty inventory a reader could not tell from a truncated file is
    # worse than a refusal that says why.
    root = _open_session(tmp_path, reference_facts=())
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["plan-binding-unreachable"]
    _wrote_nothing(root, before)


def test_start_refuses_a_bundle_edited_after_the_freeze(tmp_path):
    root = _open_session(tmp_path)
    published = next(
        path
        for path in (tmp_path / "workspace" / "frozen").iterdir()
        if path.name.startswith(input_checkpoint_service.REFERENCE_INPUT_MANIFEST_ARTIFACT + "-")
    )
    published.write_text(
        json.dumps(json.loads(published.read_text(encoding="utf-8")), indent=4),
        encoding="utf-8",
    )
    before = _snapshot(root)

    result = _start(root)

    assert [issue.code for issue in result.issues] == ["plan-binding-drift"]
    _wrote_nothing(root, before)


# --------------------------------------------------------------------------
# `close_input_checkpoint`
# --------------------------------------------------------------------------


def _record_every_fact(root: Path, tmp_path: Path) -> None:
    intake = _evidence(root, tmp_path, name="inventory.txt")
    for canonical_id in _canonical_ids(root):
        assert _record(root, canonical_id, evidence_refs=(intake,)).ok


def test_closing_a_complete_inventory_commits_the_closed_record(tmp_path):
    root = _open_session(tmp_path)
    started = _start(root)
    _record_every_fact(root, tmp_path)

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert result.ok, result.to_json()
    document = _current(root)
    assert document["status"] == assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS
    assert document["closed_at"] == result.data["closed_at"]
    assert document["input_checkpoint_id"] == started.data["input_checkpoint_id"]
    # One record, one slot: closing writes a new version into the slot `start` opened.
    assert result.data["object"] == started.data["object"]


def test_the_close_result_carries_the_derived_consequences(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    ids = _canonical_ids(root)
    assert _record(root, ids[0], evidence_refs=(intake,)).ok
    assert _record(root, ids[1], state=input_checkpoint.STATE_MISSING, evidence_refs=(intake,)).ok
    assert _record(
        root, ids[2], state=input_checkpoint.STATE_UNINSPECTABLE, evidence_refs=(intake,)
    ).ok

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert result.ok, result.to_json()
    consequences = result.data["consequences"]
    assert consequences["missing"] == [ids[1]]
    assert consequences["uninspectable"] == [ids[2]]
    assert consequences["preparation_status"] == input_checkpoint.PREPARATION_FAIL
    assert consequences["dependent_tests_status"] == input_checkpoint.DEPENDENT_TESTS_BLOCKED
    # Derived on every read and stored nowhere -- the record itself carries no such property.
    assert not set(consequences) & set(_current(root))


def test_the_close_audit_entry_names_the_checkpoint(tmp_path):
    root = _open_session(tmp_path)
    started = _start(root)
    _record_every_fact(root, tmp_path)

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    entry = _audit(root)[-1]
    assert entry["event_type"] == assessment_session.INPUT_CHECKPOINT_CLOSED_OPERATION_TYPE
    assert entry["actor"] == ACTOR
    assert entry["detail"]["input_checkpoint_id"] == started.data["input_checkpoint_id"]
    assert entry["detail"]["fact_count"] == len(_canonical_ids(root))
    assert entry["detail"]["content_hash"] == result.data["content_hash"]
    # The manifest keeps the order the service gives, so the order of the keys is part of its bytes.
    written = _workbench_fixtures.read_session_manifest(root)["last_operation"]["detail"]
    assert list(written) == [
        "input_checkpoint_id",
        "fact_count",
        "closed_at",
        "content_hash",
    ]


def test_close_refuses_an_incomplete_inventory_and_names_every_unrecorded_fact(tmp_path):
    root = _open_session(tmp_path)
    _start(root)
    intake = _evidence(root, tmp_path)
    answered = _canonical_ids(root)[0]
    assert _record(root, answered, evidence_refs=(intake,)).ok
    before = _snapshot(root)

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-incomplete"]
    message = result.issues[0].message
    for canonical_id in _canonical_ids(root):
        if canonical_id != answered:
            assert canonical_id in message
    _wrote_nothing(root, before)


def test_close_refuses_a_session_with_no_input_checkpoint(tmp_path):
    root = _open_session(tmp_path)
    before = _snapshot(root)

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-missing"]
    _wrote_nothing(root, before)


def test_close_refuses_a_checkpoint_that_is_already_closed(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,), closed=True
    )
    before = _snapshot(root)

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in result.issues] == ["input-checkpoint-closed"]
    _wrote_nothing(root, before)


def test_close_refuses_a_session_that_is_not_open(tmp_path):
    workspace_root = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(workspace_root)
    root = tmp_path / "session"
    assert session_service.init_session(root, from_frozen=workspace_root, actor=ACTOR).ok

    result = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in result.issues] == ["session-not-open"]


def test_close_takes_the_lock_before_it_loads_the_manifest(tmp_path, monkeypatch):
    root = _open_session(tmp_path)
    _start(root)
    _record_every_fact(root, tmp_path)
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )

    assert input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR).ok

    assert order[:2] == ["lock", "load"]


# --------------------------------------------------------------------------
# The reader re-checks on every read
# --------------------------------------------------------------------------


def test_a_record_with_an_unrecognized_status_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    result = _start(root)
    layout = _layout(root)
    document = _document(root, result.data["object"])
    document["status"] = "paused"
    path = storage.write_content_addressed_object(
        root / assessment_session.CHECKPOINTS_CATEGORY,
        result.data["object"],
        document,
    )
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][result.data["object"]] = str(path.relative_to(root))
    _workbench_fixtures.write_session_manifest(root, manifest)

    outcome = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in outcome.issues] == ["input-checkpoint-invalid"]
    assert "paused" in outcome.issues[0].message
    assert layout.session_id  # the session itself is untouched


def test_another_sessions_record_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    other = _open_session(tmp_path, session_name="other", workspace_name="other-workspace")
    foreign = input_checkpoint_service.start_input_checkpoint(
        other, performed_by=OPERATOR, actor=ACTOR
    )
    document = _document(other, foreign.data["object"])
    path = storage.write_content_addressed_object(
        root / assessment_session.CHECKPOINTS_CATEGORY,
        foreign.data["object"],
        document,
    )
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][foreign.data["object"]] = str(path.relative_to(root))
    _workbench_fixtures.write_session_manifest(root, manifest)

    outcome = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in outcome.issues] == ["input-checkpoint-session-mismatch"]


def test_a_record_filed_in_another_slot_is_refused_on_the_read(tmp_path):
    root = _open_session(tmp_path)
    result = _start(root)
    document = _document(root, result.data["object"])
    other_name = "checkpoint-" + assessment_session.INPUT_CHECKPOINT_ID_PREFIX + "b" * 32
    path = storage.write_content_addressed_object(
        root / assessment_session.CHECKPOINTS_CATEGORY, other_name, document
    )
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][other_name] = str(path.relative_to(root))
    _workbench_fixtures.write_session_manifest(root, manifest)

    outcome = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in outcome.issues] == ["input-checkpoint-invalid"]


def test_two_current_records_are_refused_rather_than_guessed_between(tmp_path):
    # Unreachable by any supported command sequence -- `start` refuses a second checkpoint without
    # `--supersedes` -- and fail-closed all the same: "the session's current input checkpoint" has
    # one answer or none.
    root = _open_session(tmp_path)
    first = _start(root)
    second_id = assessment_session.INPUT_CHECKPOINT_ID_PREFIX + "c" * 32
    document = dict(_document(root, first.data["object"]))
    document["input_checkpoint_id"] = second_id
    name = f"checkpoint-{second_id}"
    path = storage.write_content_addressed_object(
        root / assessment_session.CHECKPOINTS_CATEGORY, name, document
    )
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][name] = str(path.relative_to(root))
    _workbench_fixtures.write_session_manifest(root, manifest)

    outcome = input_checkpoint_service.close_input_checkpoint(root, actor=ACTOR)

    assert [issue.code for issue in outcome.issues] == ["input-checkpoint-invalid"]


def test_a_session_with_no_input_checkpoint_has_no_current_one(tmp_path):
    root = _open_session(tmp_path)

    assert checkpoint_records.current_input_checkpoint(_layout(root)) is None


# --------------------------------------------------------------------------
# The shared fixture, the layering and the packaging inventory
# --------------------------------------------------------------------------


def test_make_session_with_input_checkpoint_reaches_the_state_through_the_real_verbs(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,)
    )

    document = _current(root)
    assert document["status"] == assessment_session.INPUT_CHECKPOINT_IN_PROGRESS_STATUS
    assert input_checkpoint.unrecorded(document) == tuple(_canonical_ids(root))
    # Through the verb, so the audit trail carries the act rather than the state appearing by fiat.
    assert any(
        entry["event_type"] == assessment_session.INPUT_CHECKPOINT_STARTED_OPERATION_TYPE
        for entry in _audit(root)
    )


def test_make_session_with_input_checkpoint_can_close_the_inventory(tmp_path):
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, instruction_refs=(INSTRUCTIONS_REF,), closed=True
    )

    document = _current(root)
    assert document["status"] == assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS
    assert input_checkpoint.unrecorded(document) == ()


@pytest.mark.parametrize("module", _workbench_fixtures.CHECKPOINT_FAMILY)
def test_checkpoint_service_does_not_import_session_service(module):
    # The layering the plan fixes up front: the modules made out of `session_service` import
    # the recording services so `session show` can report them, so none of these may import one
    # back.
    source = Path(checkpoint_service.__file__).with_name(f"{module}.py").read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.update(f"{node.module}.{alias.name}" for alias in node.names or ())

    assert not any(
        name.endswith(_workbench_fixtures.SESSION_SERVICE_FAMILY) for name in imported
    ), sorted(imported)


@pytest.mark.parametrize("module", _workbench_fixtures.CHECKPOINT_FAMILY)
def test_checkpoint_service_is_declared_in_the_packaging_inventory(module):
    """A `workbench/` source is declared in `EXPECTED_SESSION_MODULES` **and** in
    `REQUIRED_MODULES`, in the task and the commit that creates it -- `_wheel_inventory.py`'s own
    rule, and the two guards, in `test_m2da_acceptance.py` and
    `test_m2da_acceptance_inventory.py`, a module can only clear by being in both.
    """
    path = f"tools/assessment/workbench/{module}.py"
    assert path in _wheel_inventory.EXPECTED_SESSION_MODULES
    assert path in _wheel_inventory.REQUIRED_MODULES


def test_the_attribution_policy_now_states_its_second_rule():
    """`resolve_attribution`'s docstring called the trial rule *the whole policy*. The input
    checkpoint is the second act something other than a plan states a role for -- the methodology's
    step 4 -- so the policy gains a second stated rule, in this task, rather than a role check
    appearing in a service the docstring says nothing about.
    """
    docstring = participant_register.resolve_attribution.__doc__
    assert "input checkpoint" in docstring
    assert "assessment-methodology" in docstring
    assert "That is the whole policy" not in docstring


def test_every_fact_rule_violation_maps_to_one_of_the_two_refusal_codes():
    """The completeness the service's `_TOLERANCE_FACT_ISSUES` comment claims.

    Every member of the pure module's closed issue set produces a refusal, the tolerance ones as
    `input-fact-tolerance-invalid` and the rest as `input-fact-invalid` -- so an issue added there
    cannot fall out of both codes and reach an operator as a slug no refusal names.
    """
    for issue in sorted(input_checkpoint.FACT_ISSUES):
        refusal = input_checkpoint_service._fact_refusal("ref-req-1", (issue,))
        expected = (
            "input-fact-tolerance-invalid"
            if issue in input_checkpoint_service._TOLERANCE_FACT_ISSUES
            else "input-fact-invalid"
        )
        assert refusal.code == expected, issue
        assert issue in refusal.message

    assert input_checkpoint_service._TOLERANCE_FACT_ISSUES < input_checkpoint.FACT_ISSUES
    # A mixed set is the stronger statement: one fault outside the tolerance rules makes the whole
    # refusal `input-fact-invalid`, so an operator is never told "your tolerance is wrong" about a
    # fact whose inspection method is also missing.
    mixed = input_checkpoint_service._fact_refusal(
        "ref-req-1",
        (
            input_checkpoint.REASON_INSPECTION_METHOD_MISSING,
            input_checkpoint.REASON_TOLERANCE_CLAIM_MISSING,
        ),
    )
    assert mixed.code == "input-fact-invalid"


# --------------------------------------------------------------------------
# The commit protocol, over every verb this module adds
# --------------------------------------------------------------------------
#
# Two conditions every other writing service in this package pins over its own verbs, and which
# M3A-2b's six writers had no coverage of at all until review round 3: another process holding the
# workspace lock, and a manifest carrying a `last_operation` whose audit entry was never appended.
# Both are refusals rather than waits or crashes, and both must leave what a reader resolves through
# exactly as it was.


@pytest.mark.parametrize("verb", _WRITING_VERBS)
def test_a_locked_workspace_refuses_every_writing_verb(tmp_path, verb):
    """`workspace-locked`, not a wait and not a crash: another process holding the lock is a fact
    about the workspace, and every other mutating service in the package pins it."""
    root, calls = _writing_verbs(tmp_path)
    before = _protocol_snapshot(root)

    with lock.acquire_workspace_lock(root):
        result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["workspace-locked"]
    assert _protocol_snapshot(root) == before


@pytest.mark.parametrize("verb", _WRITING_VERBS)
def test_an_unaudited_prior_operation_refuses_every_writing_verb(tmp_path, verb):
    """The commit protocol's precondition, over this module's writers: a manifest whose
    `last_operation` was never appended to the audit log is the one state the recoverable protocol
    exists to survive, and no further operation may be committed until `session repair` catches it
    up.

    What is asserted unchanged is the manifest and the audit trail, not the store: the precondition
    is checked inside `commit_workspace_change`, which runs after the content-addressed object is
    published, so the refused write leaves an orphan nothing names -- the protocol's own
    orphan-rather-than-delete rule, not a partial commit."""
    root, calls = _writing_verbs(tmp_path)
    log = root / "audit" / "audit-log.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    before = _protocol_snapshot(root)

    result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["unaudited-prior-operation"]
    assert _protocol_snapshot(root) == before


# --------------------------------------------------------------------------
# A refusal before the write, over every verb this module adds
# --------------------------------------------------------------------------
#
# The two tests above refuse in the commit, after the object is published. These refuse before it, so
# the store must not have moved either.


def test_a_rule_refuses_every_writing_verb_before_anything_is_written(tmp_path):
    root = _open_session(tmp_path)
    assert _start(root).ok
    before = _snapshot(root)

    refused = {
        # There is a current record, and nothing says that this one replaces it.
        "start_input_checkpoint": _start(root),
        # The answer names no evidence.
        "record_input_fact": _record(root, _canonical_ids(root)[0], evidence_refs=()),
        # No fact has been answered.
        "close_input_checkpoint": input_checkpoint_service.close_input_checkpoint(
            root, actor=ACTOR
        ),
    }

    assert tuple(refused) == _WRITING_VERBS
    assert {verb: [issue.code for issue in result.issues] for verb, result in refused.items()} == {
        "start_input_checkpoint": ["input-checkpoint-exists"],
        "record_input_fact": ["input-fact-invalid"],
        "close_input_checkpoint": ["input-checkpoint-incomplete"],
    }
    _wrote_nothing(root, before)


@pytest.mark.parametrize(
    ("verb", "patched", "value", "preamble"),
    [
        (
            "start_input_checkpoint",
            "INPUT_CHECKPOINT_IN_PROGRESS_STATUS",
            "",
            "refusing to seed an input checkpoint that is not schema-valid: ",
        ),
        (
            "record_input_fact",
            None,
            None,
            "refusing to record a fact that would leave the input checkpoint not schema-valid: ",
        ),
        (
            "close_input_checkpoint",
            "INPUT_CHECKPOINT_CLOSED_STATUS",
            "finished",
            "refusing to close an input checkpoint into a record that is not schema-valid: ",
        ),
    ],
)
def test_the_schema_refuses_every_writing_verb_before_anything_is_written(
    tmp_path, monkeypatch, verb, patched, value, preamble
):
    """No argument of `start` or `close` reaches this boundary, so the status each of them writes is
    made one the schema refuses. An empty note is enough for `input-fact`: no rule asks about it."""
    root, calls = _writing_verbs(tmp_path)
    intake = _current(root)["facts"][0]["evidence_refs"][0]
    calls["record_input_fact"] = lambda: _record(
        root, _canonical_ids(root)[0], evidence_refs=(intake,), note=""
    )
    if patched is not None:
        monkeypatch.setattr(assessment_session, patched, value)
    before = _snapshot(root)

    result = calls[verb]()

    assert [issue.code for issue in result.issues] == ["input-checkpoint-invalid"]
    assert result.issues[0].message.startswith(preamble)
    _wrote_nothing(root, before)
