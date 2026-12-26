"""The records of a session against the operations that wrote them (M3C review 2).

`session.yaml` says which file holds each record, and whoever edits it can replace a record or drop
it. The audit log says what it should hold. Every attack here edits the manifest, and at most writes
one re-addressed record beside it; the log is left alone and contradicts the result. The other half
is that no supported command, interrupted at any point and repaired, is ever accused.
"""

from __future__ import annotations

import contextlib
import json
import shutil
from pathlib import Path

import pytest

from tools.assessment.tests import (
    _epb_candidate,
    _epb_session,
    _session_outcomes,
    _workbench_fixtures,
)
from tools.assessment.tests._report_session import (
    ACTOR,
    CLEAN_DIGEST,
    OPERATOR,
    _add,
    _codes,
    _Crash,
    _edit_manifest,
    _fingerprint,
    _layout,
    _Met,
    _ok,
    _publish,
    _raise,
    _replace_record,
    _verdict,
)
from tools.assessment.workbench import (
    assessment_session,
    audit,
    checkpoint_view_service,
    commit,
    evidence_service,
    gate_service,
    participant_service,
    report_service,
    resolution_service,
    session_close_service,
    session_comparisons,
    session_diagnostics,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    storage,
    trial_service,
)

#: What a record that is not the recorded one is refused as, by the prefix of its slot.
CODES = {
    "trial-": "trial-invalid",
    "evidence-": "evidence-invalid",
    "checkpoint-icp-": "input-checkpoint-invalid",
    "checkpoint-chk-": "checkpoint-invalid",
    "resolution-": "resolution-invalid",
    "gate-": "gate-record-invalid",
    "comparison-": "comparison-record-invalid",
    "participant_register": "participant-register-invalid",
    "configuration_baseline": "declaration-invalid",
    "developer_instructions_": "declaration-invalid",
}

OTHER_DIGEST = "sha256:" + "b" * 64


def _code(name: str) -> str:
    return next(code for prefix, code in CODES.items() if name.startswith(prefix))


def _drop(root: Path, *names: str) -> None:
    _edit_manifest(root, lambda manifest: [manifest["objects"].pop(name) for name in names])


def _envelope(root: Path) -> str:
    return report_service.get_verdicts_view(root).data["envelope"]["value"]


def _gates(root: Path, cited: str, *, triggered: tuple[str, ...] = (), only=None) -> dict:
    """`{gate id: the slot of its record}`."""
    return {
        gate: _ok(
            gate_service.record_gate(
                root,
                gate_id=gate,
                triggered=gate in triggered,
                affected_scope=[
                    {"use_case_id": "uc-arch-edit", "layer": "architecture", "operation": operation}
                    for operation in ("create", "edit")
                ],
                reason="the operator ran it",
                evidence_refs=(cited,),
                performed_by=OPERATOR,
                recorded_by=OPERATOR,
                actor=ACTOR,
            )
        )["object"]
        for gate in only or ("G0", "G1", "G2", "G3", "G4", "G5")
    }


def _first_checkpoint(root: Path) -> str:
    return next(
        entry["checkpoint_record_id"]
        for entry in checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]
        if entry["control_point_index"] == 0 and entry["superseded_by"] is None
    )


def _fail(met) -> str:
    """A `Fail` in place of the first `Pass`. Returns its slot."""
    return _ok(
        _session_outcomes._outcome(
            met.root, met.trial, evidence_refs=(met.cited,), supersedes=_first_checkpoint(met.root)
        )
    )["object"]


def _unpublishable(root: Path, name: str) -> None:
    """Every surface says that `name` is not the recorded one, and nothing is published."""
    expected = (_code(name), f"objects.{name}")
    for read in (session_view_service.validate_session, session_view_service.get_session_view):
        issues = {(issue.code, issue.location) for issue in read(root).issues}
        assert expected in issues, (read.__name__, issues)
    verdicts = report_service.get_verdicts_view(root)
    assert _code(name) in _codes(verdicts)
    if _layout(root).status != "closed":
        session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    before = _fingerprint(root)
    assert not _publish(root).ok
    assert _fingerprint(root) == before
    repair = session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)
    assert repair.data["repairs"] == [] and _fingerprint(root) == before


# --------------------------------------------------------------------------
# Every edit the reviewers made
# --------------------------------------------------------------------------


def _conflict(met, tmp_path):
    name = assessment_session._evidence_object_name(
        _add(met.root, tmp_path, met.trial, "violations: 3", artifact_digest=OTHER_DIGEST)
    )
    return name, lambda: _drop(met.root, name, f"{name}_bytes")


def _correction(met, tmp_path):
    name = assessment_session._evidence_object_name(
        _add(met.root, tmp_path, met.trial, "violations: 3", supersedes=met.cited)
    )
    return name, lambda: _drop(met.root, name, f"{name}_bytes")


def _restored_objects(met, tmp_path):
    earlier = dict(_layout(met.root).objects)
    name = _fail(met)
    return name, lambda: _edit_manifest(met.root, lambda m: m.update(objects=earlier))


def _restored_manifest(met, tmp_path):
    """The whole file, from a backup: its last operation agrees with it."""
    earlier = (met.root / "session.yaml").read_bytes()
    name = _fail(met)
    return name, lambda: (met.root / "session.yaml").write_bytes(earlier)


def _dropped_fail(met, tmp_path):
    name = _fail(met)
    return name, lambda: _drop(met.root, name)


def _passed_fail(root: Path, name: str) -> None:
    record = _workbench_fixtures.read_session_object(root, name)
    _replace_record(
        root,
        name,
        checkpoint={**record["checkpoint"], "status": "Pass"},
        subject_artifact_digest=CLEAN_DIGEST,
    )


def _edited_fail(met, tmp_path):
    name = _fail(met)
    return name, lambda: _passed_fail(met.root, name)


def _edited_fail_with_its_operation(met, tmp_path):
    """The manifest's own copy of the operation is edited to agree. The log's is what counts."""
    name = _fail(met)

    def edit():
        _passed_fail(met.root, name)
        digest = storage.content_digest(_workbench_fixtures.read_session_object(met.root, name))
        _edit_manifest(
            met.root, lambda m: m["last_operation"]["detail"].update(content_hash=digest)
        )

    return name, edit


def _edited_fail_with_an_invented_operation(met, tmp_path):
    """As an interrupted command would leave it, had any command recorded one id twice."""
    name = _fail(met)

    def edit():
        _passed_fail(met.root, name)
        digest = storage.content_digest(_workbench_fixtures.read_session_object(met.root, name))

        def invent(manifest):
            manifest["last_operation"]["operation_id"] = "op-" + "d" * 32
            manifest["last_operation"]["detail"]["content_hash"] = digest

        _edit_manifest(met.root, invent)

    return name, edit


@pytest.mark.parametrize("close_first", [False, True], ids=["open", "closed"])
@pytest.mark.parametrize(
    "prepare, before",
    [
        (_conflict, "Partially met"),
        (_correction, "Partially met"),
        (_restored_objects, "Not met"),
        (_restored_manifest, "Not met"),
        (_dropped_fail, "Not met"),
        (_edited_fail, "Not met"),
        (_edited_fail_with_its_operation, "Not met"),
    ],
    ids=lambda value: value.__name__.strip("_") if callable(value) else "",
)
def test_no_edit_of_the_manifest_improves_a_verdict(met, tmp_path, prepare, before, close_first):
    name, edit = prepare(met, tmp_path)
    assert _verdict(met.root)[0] == before
    if close_first:
        if before != "Not met":
            pytest.skip("a standing conflict holds the close")
        if prepare in (_restored_manifest, _restored_objects):
            pytest.skip("an open one: test_a_closed_session_is_not_opened_again_by_its_manifest")
        _gates(met.root, met.cited)
        _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
        if prepare is _edited_fail_with_its_operation:
            pytest.skip("the last operation is the close")
    edit()

    assert _verdict(met.root)[0] is None
    if not close_first:
        close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
        # An earlier manifest holds an earlier trial too, and the close asks about that first.
        assert {_code(name), "trial-invalid"} & set(_codes(close))
    _unpublishable(met.root, name)


def test_a_manifest_without_its_last_operation_is_no_session(met):
    _, edit = _restored_objects(met, None)
    edit()
    _edit_manifest(met.root, lambda m: m.update(last_operation=None))
    for read in (session_view_service.validate_session, report_service.get_verdicts_view):
        assert _codes(read(met.root)) == ["workspace-manifest-invalid"]
    assert _codes(_publish(met.root)) == ["workspace-manifest-invalid"]


def test_an_invented_operation_replaces_no_record(met, tmp_path):
    name, edit = _edited_fail_with_an_invented_operation(met, tmp_path)
    edit()
    assert _verdict(met.root)[0] is None
    found = _codes(session_view_service.validate_session(met.root))
    assert {"checkpoint-invalid", "unaudited-prior-operation"} <= set(found)
    # What the repair then writes is in the log for good, and contradicts the entry before it.
    session_repair_service.repair_session(met.root, actor=ACTOR, confirmed=True)
    assert _verdict(met.root)[0] is None
    _unpublishable(met.root, name)


def _untriggered(root: Path, name: str, like: str) -> None:
    observation = _workbench_fixtures.read_session_object(root, like)["observation"]
    _replace_record(root, name, observation={**observation, "gate_id": "G3"})


@pytest.mark.parametrize("how", ["dropped", "edited", "dropped-later-one", "edited-closed"])
def test_no_edit_of_the_manifest_lifts_a_triggered_gate(met, how):
    if how == "dropped-later-one":
        _gates(met.root, met.cited)
        slots = _gates(met.root, met.cited, triggered=("G3",), only=("G3",))
        assert _envelope(met.root) == "rejected"
    else:
        slots = _gates(met.root, met.cited, triggered=("G3",))
        assert _envelope(met.root) == "rejected"
    if how == "edited-closed":
        _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    if how.startswith("dropped"):
        _drop(met.root, slots["G3"])
    else:
        _untriggered(met.root, slots["G3"], slots["G0"])

    assert _envelope(met.root) == "blocked"
    _unpublishable(met.root, slots["G3"])


@pytest.mark.parametrize("how", ["dropped", "edited"])
def test_every_kind_of_record_is_checked(closed, how):
    """One of each kind the manifest tracks, and the register and the declarations."""
    names = {}
    for name in sorted(_layout(closed).objects):
        if not name.endswith("_bytes"):
            names.setdefault(next(prefix for prefix in CODES if name.startswith(prefix)), name)
    assert set(names) == set(CODES) - {"resolution-"}
    edits = {
        "trial-": {"final_state": "something else"},
        "evidence-": {"recorded_by": "somebody"},
        "checkpoint-icp-": {"performed_by": "somebody"},
        "checkpoint-chk-": {"recorded_by": "somebody"},
        "gate-": {"recorded_by": "somebody"},
        "comparison-": {"performed_by": "somebody"},
        "participant_register": {"declared_at": "2026-01-01T00:00:00Z"},
        "configuration_baseline": {"declared_by": "somebody"},
        "developer_instructions_": {"hash": "sha256:" + "0" * 64},
    }
    for prefix, name in names.items():
        root = Path(shutil.copytree(closed, closed.parent / f"edited-{prefix.strip('-_')}"))
        if how == "dropped":
            _drop(root, name)
        else:
            _replace_record(root, name, **edits[prefix])
        result = report_service.render_report(root)
        found = {(issue.code, name in (issue.location or issue.message)) for issue in result.issues}
        assert CODES[prefix] in {code for code, _ in found}, (name, result.to_json())
        show = session_view_service.get_session_view(root)
        assert (CODES[prefix], f"objects.{name}") in {(i.code, i.location) for i in show.issues}
        before = _fingerprint(root)
        assert CODES[prefix] in _codes(_publish(root))
        assert _fingerprint(root) == before


@pytest.mark.parametrize("how", ["dropped", "repointed"])
def test_a_stored_file_is_the_one_its_record_names(closed, how):
    """The records are whole. Only the slot of the bytes beside one is dropped, or names another."""
    objects = dict(_layout(closed).objects)
    manifest = (closed / "session.yaml").read_bytes()
    stored = sorted(name for name in objects if name.endswith("_bytes"))
    assert {"configuration_baseline_bytes"} < set(stored)
    for name, other in zip(stored, [*stored[1:], stored[0]]):
        if how == "dropped":
            _drop(closed, name)
        elif objects[name].rpartition("-")[2] == objects[other].rpartition("-")[2]:
            continue  # two records of the same bytes
        else:
            _edit_manifest(
                closed,
                lambda m, *, name=name, other=other: m["objects"].update({name: objects[other]}),
            )
        before = _fingerprint(closed)
        codes = _codes(_publish(closed, confirmed=False))
        assert "confirmation-required" not in codes and codes, name
        assert _fingerprint(closed) == before
        (closed / "session.yaml").write_bytes(manifest)
    assert _codes(_publish(closed, confirmed=False)) == ["confirmation-required"]


@pytest.mark.parametrize("how", ["dropped", "repointed"])
def test_a_conflict_whose_file_is_lost_still_stands_in_the_way(met, tmp_path, how):
    name, _ = _conflict(met, tmp_path)
    if how == "dropped":
        _drop(met.root, f"{name}_bytes")
    else:
        other = _layout(met.root).objects["configuration_baseline_bytes"]
        _edit_manifest(met.root, lambda m: m["objects"].update({f"{name}_bytes": other}))
    assert _verdict(met.root)[0] is None
    assert not session_close_service.close_session(met.root, actor=ACTOR, confirmed=True).ok


def test_a_record_no_operation_states_is_refused(met):
    """Planted under an id of its own, as a correction of the `Fail`."""
    fail = _fail(met)
    record = _workbench_fixtures.read_session_object(met.root, fail)
    planted = "chk-" + "e" * 32
    name = assessment_session._checkpoint_object_name(planted)
    path = storage.write_content_addressed_object(
        met.root / "checkpoints",
        name,
        {
            **record,
            "checkpoint_record_id": planted,
            "supersedes": record["checkpoint_record_id"],
            "checkpoint": {**record["checkpoint"], "checkpoint_id": planted, "status": "Pass"},
            "subject_artifact_digest": CLEAN_DIGEST,
        },
    )
    _edit_manifest(met.root, lambda m: m["objects"].update({name: f"checkpoints/{path.name}"}))
    assert _verdict(met.root)[0] != "Met"
    _unpublishable(met.root, name)


def test_a_rewritten_record_put_back_to_its_earlier_version_is_refused(met):
    """Both versions are on disk and both were recorded. Only the last one is the trial."""
    name = assessment_session._trial_object_name(met.trial)
    earlier = _layout(met.root).objects[name]
    _fail(met)
    _edit_manifest(met.root, lambda m: m["objects"].update({name: earlier}))
    assert _verdict(met.root)[0] is None
    _unpublishable(met.root, name)


def test_the_plan_binding_is_the_one_the_session_was_initialized_with(met):
    for key, value in (("freeze_id", "frz-other"), ("source_root", str(met.root.parent))):
        root = Path(shutil.copytree(met.root, met.root.parent / key))
        if key == "source_root":
            # Another workspace with a frozen plan that verifies.
            other = met.root.parent / "other"
            shutil.copytree(_layout(met.root).plan_binding["source_root"], other)
            value = str(other.resolve())
        _edit_manifest(
            root, lambda m, *, key=key, value=value: m["plan_binding"].update({key: value})
        )
        found = session_view_service.validate_session(root)
        assert "plan-binding-drift" in _codes(found), (key, found.to_json())
        assert _verdict(root)[0] is None


def test_a_session_no_operation_closed_is_not_published(met):
    _gates(met.root, met.cited)
    _edit_manifest(met.root, lambda m: m.update(status="closed"))
    before = _fingerprint(met.root)
    assert _codes(_publish(met.root)) == ["report-session-not-closed"]
    assert _fingerprint(met.root) == before


@pytest.mark.parametrize("damage", ["line", "file"])
def test_a_log_that_cannot_be_read_proves_no_record_whole(closed, damage):
    """It may have named what the manifest no longer tracks."""
    log = audit.audit_log_path(closed)
    log.write_bytes(log.read_bytes() + (b"{}\n" if damage == "line" else b"\xff"))
    code = {"line": "audit-log-corrupt", "file": "audit-log-unreadable"}[damage]
    for read in (
        session_view_service.validate_session,
        session_view_service.get_session_view,
        report_service.render_report,
    ):
        assert code in set(_codes(read(closed)))
    assert _codes(session_view_service.validate_session(closed)) == [code]
    assert _envelope(closed) == "blocked"
    assert code in _codes(_publish(closed))


# --------------------------------------------------------------------------
# No supported command is accused
# --------------------------------------------------------------------------


def _operation_types() -> set[str]:
    return {
        value
        for name, value in vars(assessment_session).items()
        if name.endswith("_OPERATION_TYPE") and isinstance(value, str)
    }


#: The operations that write no record, and the publication, which is checked by its own rule.
WITHOUT_RECORDS = {
    "session-init",
    "session-opened",
    "session-closed",
    "session-repaired",
    "report-published",
}


def test_every_operation_type_is_accounted_for():
    """A new recording verb has to say here what its operation states."""
    assert set(session_manifest._STATEMENTS) == (
        _operation_types() - WITHOUT_RECORDS - {"declaration-recorded"}
    )
    # And which status it leaves the session in. Only a repair happens in any.
    assert set(session_manifest._PHASE_REACHED) == _operation_types() - {"session-repaired"}
    assert set(session_manifest._PHASES_ACCEPTED) == set(session_manifest._PHASE_REACHED)
    assert set(assessment_session._PHASES) == assessment_session.STATUS_VALUES


def _every_verb(parent: Path, frozen: Path) -> Path:
    """One session through every verb that commits, to its published report."""

    def one_case(plan: dict) -> None:
        plan["test_cases"] = [c for c in plan["test_cases"] if c["input_class"] == "normal"][:1]
        del plan["test_cases"][0]["reference_facts"]

    def two_facts(manifest: dict) -> None:
        manifest["selected_facts"] = manifest["selected_facts"][:2]

    real_open = session_service.open_session

    def correct_then_open(root, **kwargs):
        _ok(
            participant_service.correct_participant(
                root, participant_id=OPERATOR, name="Corrected Name", actor=ACTOR
            )
        )
        return real_open(root, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session_service, "open_session", correct_then_open)
        root = _epb_session.republish(parent, frozen, edit_plan=one_case, edit_manifest=two_facts)
    _workbench_fixtures.record_input_checkpoint(parent, root, actor=ACTOR)
    (case,) = _epb_session.normal_test_cases(root)
    trial = _epb_session.start_trial(root, case["id"])
    for action in ("opened the model", "exported it"):
        _ok(
            trial_service.record_action(
                root, trial_id=trial, action=action, response="done", performed_by=OPERATOR,
                actor=ACTOR,
            )
        )  # fmt: skip
    _epb_session.close_trial(root, trial)
    mutant = _epb_session.compare(parent, root, trial, _epb_candidate.mutants()[0].document)
    _epb_session.compare(parent, root, trial, supersedes=mutant["comparison_id"])
    first = _add(root, parent, trial, "no violations")
    second = _add(root, parent, trial, "violations: 3", artifact_digest=OTHER_DIGEST)
    for index in range(len(case["control_points"])):
        _ok(
            _session_outcomes._outcome(
                root, trial, control_point_index=index, status="Blocked",
                evidence_refs=(first, second),
            )
        )  # fmt: skip
    for entry in checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]:
        for pair in entry["precedence"]["unresolved"]:
            _ok(
                resolution_service.record_resolution(
                    root,
                    checkpoint_ref=entry["checkpoint_record_id"],
                    conflict_first=pair[0],
                    conflict_second=pair[1],
                    basis="unresolvable",
                    rationale="the two reports are about two exports",
                    resolved_by=_epb_session.ASSESSOR,
                    actor=ACTOR,
                )
            )
            break
    # The conflict is then corrected at its source, so that the session can close.
    _add(root, parent, trial, "no violations", supersedes=second)
    _rest_on(_Met(root, trial, first), first)
    _gates(root, first)
    _ok(session_close_service.close_session(root, actor=ACTOR, confirmed=True))
    _ok(_publish(root))
    return root


def test_no_verb_is_accused_at_any_point_of_its_commit(sessions, tmp_path, monkeypatch):
    """Every commit of a whole session, at its three states: the objects written and the manifest
    not, the manifest replaced and the entry lost, and done. The second is then repaired."""
    real = commit.commit_workspace_change
    seen: dict[str, int] = {}
    accusations = set(CODES.values()) | {
        "report-record-invalid",
        "plan-binding-drift",
        "workspace-manifest-invalid",
        "operation-out-of-order",
        "comparison-evidence-superseded",
    }

    def accused(root: Path) -> list[tuple]:
        issues = [
            *session_view_service.validate_session(root).issues,
            *session_view_service.get_session_view(root).issues,
        ]
        return [(i.code, i.message) for i in issues if i.code in accusations]

    def spied(root, **kwargs):
        root = Path(root)
        if not root.name.startswith("edited-session"):
            return real(root, **kwargs)
        operation = kwargs.get("prepared_operation") or {}
        kind = operation.get("operation_type") or kwargs.get("operation_type")
        seen[kind] = seen.get(kind, 0) + 1
        checked = seen[kind] <= 2
        if checked and (root / "session.yaml").exists():
            assert accused(root) == [], (kind, "before its commit")
        result = real(root, **kwargs)
        assert result.ok, result.to_json()
        if not checked:
            return result
        assert accused(root) == [], (kind, "after its commit")
        layout = _layout(root)
        stated = {*layout.history.stated, *layout.history.declared, "report_record"}
        assert {name for name in layout.objects if not name.endswith("_bytes")} <= stated

        crashed = tmp_path / f"crashed-{kind}-{seen[kind]}"
        shutil.copytree(root, crashed, ignore=shutil.ignore_patterns(".lock*", "*.lock"))
        log = audit.audit_log_path(crashed)
        lines = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(b"".join(lines[:-1]))
        assert accused(crashed) == [], (kind, "with its entry lost")
        found = session_view_service.validate_session(crashed)
        assert "missing-audit-entry" in found.data["repairs_available"], found.to_json()
        repaired = session_repair_service.repair_session(crashed, actor="repairer", confirmed=True)
        assert repaired.data["recovered_operation_ids"] == [
            layout.last_operation["operation_id"]
        ], repaired.to_json()
        assert accused(crashed) == [], (kind, "repaired")
        assert "unaudited-prior-operation" not in _codes(
            session_view_service.validate_session(crashed)
        )
        shutil.rmtree(crashed)
        return result

    monkeypatch.setattr(commit, "commit_workspace_change", spied)
    root = _every_verb(tmp_path, sessions.open)

    assert set(seen) == _operation_types() - {"session-repaired"}
    assert session_view_service.validate_session(root).ok
    assert report_service.render_report(root).data["status"] == "published"


_READS = {
    "validate": session_view_service.validate_session,
    "show": session_view_service.get_session_view,
    "checkpoints": checkpoint_view_service.get_checkpoint_view,
    "evidence": evidence_service.get_evidence_view,
    "verdicts": report_service.get_verdicts_view,
}


@pytest.mark.parametrize("read", sorted(_READS))
@pytest.mark.parametrize("verb", ["evidence", "checkpoint", "comparison", "close"])
def test_a_read_that_overlaps_a_commit_accuses_nobody(met, tmp_path, monkeypatch, read, verb):
    """The manifest is loaded, another command commits, and then the log is read."""
    (current,) = session_comparisons.current_comparisons(_layout(met.root)).values()
    if verb == "close":
        _gates(met.root, met.cited)
    real, commits = audit.read_audit_log, []

    def overtaken(root):
        if not commits:
            commits.append(verb)
            if verb == "evidence":
                _add(met.root, tmp_path, met.trial, "no violations")
            elif verb == "checkpoint":
                _fail(met)
            elif verb == "close":
                _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
            else:
                _epb_session.compare(
                    tmp_path, met.root, met.trial, supersedes=current["comparison_id"]
                )
        return real(root)

    monkeypatch.setattr(audit, "read_audit_log", overtaken)
    result = _READS[read](met.root)

    assert commits == [verb]
    allowed = {"session-changed"} if read == "verdicts" else set()
    # `comparisons/` already holds the next comparison, which this manifest does not name.
    if verb == "comparison" and read == "validate":
        allowed = {"session-changed"}
    assert set(_codes(result)) <= allowed, result.to_json()


@pytest.mark.parametrize("moment", ["log", "diagnosis"])
def test_a_validate_that_overlaps_a_publication_calls_it_no_interruption(
    closed, monkeypatch, moment
):
    """It commits after the manifest is loaded, or while its renamed `report/` is being judged."""
    if moment == "log":
        real, done = audit.read_audit_log, []

        def overtaken(root):
            if not done:
                done.append(True)
                _ok(_publish(closed))
            return real(root)

        monkeypatch.setattr(audit, "read_audit_log", overtaken)
        found = session_view_service.validate_session(closed)
    else:
        seen, real_diagnose = [], session_diagnostics._diagnose_records

        def diagnosed(*args):
            answer = real_diagnose(*args)
            if not seen:
                seen.append(True)
                session_repair_service.repair_session(closed, actor=ACTOR, confirmed=True)
            return answer

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(commit, "commit_workspace_change", _raise(_Crash()))
            with pytest.raises(_Crash):
                _publish(closed)
        monkeypatch.setattr(session_diagnostics, "_diagnose_records", diagnosed)
        found = session_view_service.validate_session(closed)
    assert _codes(found) == ["session-changed"], found.to_json()
    assert found.data["repairs_available"] == []
    assert session_view_service.validate_session(closed).ok


@pytest.mark.parametrize("read", sorted(_READS))
def test_one_read_of_a_session_reads_the_log_once(met, monkeypatch, read):
    real, reads = audit.read_audit_log, []
    monkeypatch.setattr(audit, "read_audit_log", lambda root: reads.append(root) or real(root))
    assert _READS[read](met.root).ok
    # `show` also judges the close, and asks the commit's own precondition for it.
    assert len(reads) == (2 if read == "show" else 1)


# --------------------------------------------------------------------------
# One publication, by the log
# --------------------------------------------------------------------------


def _twice_interrupted(root: Path) -> None:
    """Renamed and not committed; then the repair, logged and not committed."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(commit, "commit_workspace_change", _raise(_Crash()))
        with pytest.raises(_Crash):
            _publish(root)
        with pytest.raises(_Crash):
            session_repair_service.repair_session(root, actor=ACTOR, confirmed=True)


def _refused_a_second(root: Path) -> None:
    before = _fingerprint(root)
    for confirmed in (True, False):
        assert _codes(_publish(root, confirmed=confirmed)) == ["report-already-published"]
    diagnosis = session_view_service.validate_session(root)
    assert _codes(diagnosis) == ["report-record-invalid"], diagnosis.to_json()
    assert diagnosis.issues[0].location == "objects.report_record"
    for read in (report_service.render_report, session_view_service.get_session_view):
        assert "report-record-invalid" in _codes(read(root))
    assert report_service.render_report(root).data is None
    assert _fingerprint(root) == before


def _published_again(root: Path, record: bytes) -> None:
    assert session_view_service.validate_session(root).data["repairs_available"] == [
        "uncommitted-report"
    ]
    repaired = session_repair_service.repair_session(root, actor="repairer", confirmed=True)
    assert repaired.ok, repaired.to_json()
    assert repaired.data["recovered_operation_ids"] == []
    assert session_view_service.validate_session(root).ok
    assert report_service.render_report(root).data["status"] == "published"
    assert (root / "report" / "report-record.json").read_bytes() == record
    events = [json.loads(line) for line in _workbench_fixtures.read_audit_log_lines(root)]
    assert [event["event_type"] for event in events].count("report-published") == 1


def test_a_report_moved_away_after_two_interruptions_is_not_published_twice(closed):
    _twice_interrupted(closed)
    assert _codes(_publish(closed)) == ["report-publish-conflict"]
    away = closed.parent / "away"
    (closed / "report").rename(away)
    record = (away / "report-record.json").read_bytes()

    _refused_a_second(closed)

    away.rename(closed / "report")
    _published_again(closed, record)


def test_a_logged_publication_is_adopted_by_a_release_that_renders_differently(closed, monkeypatch):
    _twice_interrupted(closed)
    record = (closed / "report" / "report-record.json").read_bytes()
    monkeypatch.setattr(report_service.report, "render_markdown", lambda document: "# Other\n")
    _published_again(closed, record)


@pytest.mark.parametrize("repaired_since", [False, True])
def test_a_lost_publication_is_diagnosed_and_put_back(closed, repaired_since):
    _ok(_publish(closed))
    if repaired_since:
        log = audit.audit_log_path(closed)
        log.write_bytes(b"".join(log.read_bytes().splitlines(keepends=True)[:-1]))
        _ok(session_repair_service.repair_session(closed, actor="repairer", confirmed=True))
    away = closed.parent / "away"
    (closed / "report").rename(away)
    _drop(closed, "report_record")

    _refused_a_second(closed)

    record = (away / "report-record.json").read_bytes()
    # Not any bundle: one rewritten to agree with itself is not the one the log names.
    shutil.copytree(away, closed / "report")
    (closed / "report" / "assessment-report.md").write_text("# Met\n", encoding="utf-8")
    planted = session_view_service.validate_session(closed)
    assert planted.data["repairs_available"] == []
    (conflict,) = [i for i in planted.issues if i.code == "report-publish-conflict"]
    assert "publish again" not in conflict.message and "new session" in conflict.message
    shutil.rmtree(closed / "report")

    away.rename(closed / "report")
    _published_again(closed, record)


# --------------------------------------------------------------------------
# A damaged item that was corrected
# --------------------------------------------------------------------------


def _damage_bytes(root: Path, intake_id: str, how: str = "altered") -> None:
    name = f"{assessment_session._evidence_object_name(intake_id)}_bytes"
    path = root / _layout(root).objects[name]
    if how == "deleted":
        path.unlink()
    else:
        path.write_bytes(b"damaged")


#: A stored file that is gone is corrected as one that was altered is.
_damages = pytest.mark.parametrize("how", ["altered", "deleted"])
_DAMAGE_CODE = {"altered": "content-hash-mismatch", "deleted": "object-unreadable"}


def _rest_on(met, intake_id: str) -> None:
    """Every outcome of the trial recorded again, citing `intake_id`."""
    for entry in checkpoint_view_service.get_checkpoint_view(met.root).data["checkpoints"]:
        if entry["superseded_by"] is None:
            _ok(
                _session_outcomes._outcome(
                    met.root, met.trial, control_point_index=entry["control_point_index"],
                    status="Pass", evidence_refs=(intake_id,),
                    supersedes=entry["checkpoint_record_id"],
                )
            )  # fmt: skip


def _closes_and_publishes(met) -> None:
    assert _verdict(met.root)[0] == "Met"
    _gates(met.root, _cited(met))
    assert session_view_service.validate_session(met.root).ok
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _ok(_publish(met.root))


def _cited(met) -> str:
    view = checkpoint_view_service.get_checkpoint_view(met.root).data["checkpoints"]
    return next(e["evidence_refs"][0] for e in view if e["superseded_by"] is None)


@_damages
def test_a_damaged_cited_item_is_corrected_by_superseding_it(met, tmp_path, how):
    _damage_bytes(met.root, met.cited, how)
    good = _add(met.root, tmp_path, met.trial, "no violations", supersedes=met.cited)
    _rest_on(met, good)
    _closes_and_publishes(met)


@_damages
def test_a_damaged_item_nobody_cited_is_corrected_by_superseding_it(met, tmp_path, how):
    item = _add(met.root, tmp_path, met.trial, "no violations")
    _damage_bytes(met.root, item, how)
    assert _verdict(met.root)[0] is None
    close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
    assert _codes(close) == [_DAMAGE_CODE[how]]
    assert f"evidence-add --supersedes {item}`" in close.issues[0].message
    _add(met.root, tmp_path, met.trial, "no violations", supersedes=item)
    _closes_and_publishes(met)


@_damages
def test_a_damaged_item_is_corrected_only_by_one_that_can_be_read(met, tmp_path, how):
    """The whole chain: damaged, superseded by a damaged one, superseded by a readable one, which
    is itself superseded; and then the end of the chain damaged as well."""
    chain = [_add(met.root, tmp_path, met.trial, "no violations")]
    _damage_bytes(met.root, chain[0], how)
    chain.append(_add(met.root, tmp_path, met.trial, "no violations", supersedes=chain[0]))
    assert _verdict(met.root)[0] == "Met"
    _damage_bytes(met.root, chain[1], how)
    assert _verdict(met.root)[0] is None
    for _ in range(2):
        chain.append(_add(met.root, tmp_path, met.trial, "no violations", supersedes=chain[-1]))
        assert _verdict(met.root)[0] == "Met"
    copy = met._replace(root=Path(shutil.copytree(met.root, tmp_path / "copy")))
    _closes_and_publishes(copy)
    _damage_bytes(met.root, chain[-1], how)
    assert _verdict(met.root)[0] is None
    assert session_close_service.close_session(met.root, actor=ACTOR, confirmed=True).issues


def test_a_damaged_conflict_is_not_cleared_by_correcting_something_else(met, tmp_path):
    conflicting = _add(met.root, tmp_path, met.trial, "violations: 3", artifact_digest=OTHER_DIGEST)
    _damage_bytes(met.root, conflicting)
    good = _add(met.root, tmp_path, met.trial, "no violations", supersedes=met.cited)
    _rest_on(met, good)
    assert _verdict(met.root)[0] is None


def _unbound(met, tmp_path):
    note = tmp_path / "unbound.txt"
    note.write_text("the bench was recalibrated\n", encoding="utf-8")
    return _ok(
        evidence_service.add_evidence(
            met.root, kind="report", file=note, source="operator", collected_by=OPERATOR,
            actor=ACTOR,
        )
    )["intake_id"], "Met"  # fmt: skip


def _cited_by_the_gates(met, tmp_path):
    item, verdict = _unbound(met, tmp_path)
    _gates(met.root, item)
    return item, verdict


def _cited_by_every_fail(met, tmp_path):
    item = _add(met.root, tmp_path, met.trial, "violations: 3")
    for entry in checkpoint_view_service.get_checkpoint_view(met.root).data["checkpoints"]:
        if entry["superseded_by"] is None:
            _ok(
                _session_outcomes._outcome(
                    met.root, met.trial, control_point_index=entry["control_point_index"],
                    status="Fail", evidence_refs=(item,), supersedes=entry["checkpoint_record_id"],
                )
            )  # fmt: skip
    return item, "Not met"


def _outcomes_check(root: Path) -> dict:
    checks = session_view_service.get_session_view(root).data["close_readiness"]["checks"]
    return next(check for check in checks if check["name"] == "outcomes-supportable")


@_damages
@pytest.mark.parametrize("prepare", [_unbound, _cited_by_the_gates, _cited_by_every_fail])
def test_damage_that_stops_the_publication_stops_the_close_first(met, tmp_path, prepare, how):
    """No verdict rests on it. Only before the close can it still be corrected."""
    item, verdict = prepare(met, tmp_path)
    if prepare is not _cited_by_the_gates:
        _gates(met.root, met.cited)
    assert _outcomes_check(met.root)["holds"] is True
    _damage_bytes(met.root, item, how)

    before = _fingerprint(met.root)
    close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
    assert _codes(close) == [_DAMAGE_CODE[how]], close.to_json()
    assert _outcomes_check(met.root)["issues"] == [issue.to_json() for issue in close.issues]
    diagnosis = session_view_service.validate_session(met.root)
    assert _codes(diagnosis) == [
        "missing-tracked-object" if how == "deleted" else "content-hash-mismatch"
    ]
    draft = report_service.render_report(met.root)
    assert _DAMAGE_CODE[how] in _codes(draft)
    for found in (close, diagnosis, draft):
        assert any(f"--supersedes {item}`" in issue.message for issue in found.issues)
    assert _fingerprint(met.root) == before

    _add(met.root, tmp_path, met.trial, "a good copy", supersedes=item)
    assert session_view_service.validate_session(met.root).ok
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    assert _verdict(met.root)[0] == verdict
    _ok(_publish(met.root))


def test_an_interrupted_publication_over_a_corrected_missing_file_is_adopted(met, tmp_path):
    item, _ = _unbound(met, tmp_path)
    _damage_bytes(met.root, item, "deleted")
    _add(met.root, tmp_path, met.trial, "a good copy", supersedes=item)
    _gates(met.root, met.cited)
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(commit, "commit_workspace_change", _raise(_Crash()))
        with pytest.raises(_Crash):
            _publish(met.root)
    repaired = _ok(session_repair_service.repair_session(met.root, actor=ACTOR, confirmed=True))
    assert repaired["repairs"] == ["uncommitted-report"]
    assert report_service.render_report(met.root).data["status"] == "published"


@pytest.mark.parametrize("which", ["compared", "declared"])
def test_a_file_nothing_can_correct_stops_the_close_and_says_so(met, which):
    """A declaration is frozen, and a comparison is proven by its own intakes."""
    _gates(met.root, met.cited)
    layout = _layout(met.root)
    name = (
        "configuration_baseline_bytes"
        if which == "declared"
        else f"{min(layout.history.compared)}_bytes"
    )
    path = met.root / layout.objects[name]
    payload = path.read_bytes()
    path.write_bytes(b"damaged")
    (issue,) = [
        issue
        for issue in session_close_service.close_session(
            met.root, actor=ACTOR, confirmed=True
        ).issues
        if issue.location == path.name
    ]
    assert "new session" in issue.message and "evidence-add" not in issue.message
    assert issue in session_view_service.validate_session(met.root).issues

    path.write_bytes(payload)
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _ok(_publish(met.root))


# --------------------------------------------------------------------------
# The status, which no command moves back
# --------------------------------------------------------------------------

PUT_BACK = ("workspace-manifest-invalid", "status")


def _status_refusals(root: Path) -> None:
    """Every surface says that the status is not the one the operations reached."""
    before = _fingerprint(root)
    for read in (
        session_view_service.validate_session,
        session_view_service.get_session_view,
        report_service.get_verdicts_view,
        report_service.render_report,
    ):
        assert PUT_BACK in {(i.code, i.location) for i in read(root).issues}, read.__name__
    readiness = session_view_service.get_session_view(root).data["close_readiness"]
    assert (readiness["closable"], readiness["idempotent"]) == (False, False)
    assert readiness["checks"][1]["holds"] is False
    for act in (session_close_service.close_session, session_service.open_session):
        result = act(root, actor=ACTOR, confirmed=True)
        assert [(i.code, i.location) for i in result.issues] == [PUT_BACK], act.__name__
    assert _fingerprint(root) == before


def _repaired(root: Path, status: str) -> None:
    assert session_view_service.validate_session(root).data["repairs_available"] == ["stale-status"]
    before = _fingerprint(root)
    refused = session_repair_service.repair_session(root, actor="repairer", confirmed=False)
    assert _codes(refused) == ["confirmation-required"] and _fingerprint(root) == before
    repaired = _ok(session_repair_service.repair_session(root, actor="repairer", confirmed=True))
    assert repaired["repairs"] == ["stale-status"]
    assert repaired["recovered_operation_ids"] == []
    assert _layout(root).status == status
    assert session_view_service.validate_session(root).ok


@pytest.mark.parametrize("how", ["restored", "edited"])
def test_a_closed_session_is_not_opened_again_by_its_manifest(met, tmp_path, how):
    _fail(met)
    _gates(met.root, met.cited)
    earlier = (met.root / "session.yaml").read_bytes()
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    if how == "restored":
        (met.root / "session.yaml").write_bytes(earlier)
    else:
        _edit_manifest(met.root, lambda m: m.update(status="open"))

    _status_refusals(met.root)
    before = _fingerprint(met.root)
    passed = _session_outcomes._outcome(
        met.root, met.trial, status="Pass", evidence_refs=(met.cited,),
        supersedes=_first_checkpoint(met.root),
    )  # fmt: skip
    note = tmp_path / "late.txt"
    note.write_text("late\n", encoding="utf-8")
    added = evidence_service.add_evidence(
        met.root, kind="report", file=note, source="operator", collected_by=OPERATOR, actor=ACTOR
    )
    for refused in (passed, added, _publish(met.root)):
        assert [(i.code, i.location) for i in refused.issues] == [PUT_BACK]
    assert _fingerprint(met.root) == before

    _repaired(met.root, "closed")
    assert _verdict(met.root)[0] == "Not met"
    _ok(_publish(met.root))


@pytest.mark.parametrize("status", ["declaring", "new"])
def test_an_open_session_is_not_declared_into_again(met, status):
    _edit_manifest(met.root, lambda m: m.update(status=status))
    _status_refusals(met.root)
    before = _fingerprint(met.root)
    for refused in (
        participant_service.correct_participant(
            met.root, participant_id=OPERATOR, name="Somebody Else", actor=ACTOR
        ),
        _publish(met.root),
    ):
        assert [(i.code, i.location) for i in refused.issues] == [PUT_BACK]
    assert _fingerprint(met.root) == before
    _repaired(met.root, "open")
    _fail(met)


def test_a_backup_from_before_the_close_and_the_publication_is_repaired(met):
    """One repair for the status, and the next for the report it uncovers."""
    _gates(met.root, met.cited)
    earlier = (met.root / "session.yaml").read_bytes()
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _ok(_publish(met.root))
    record = (met.root / "report" / "report-record.json").read_bytes()
    (met.root / "session.yaml").write_bytes(earlier)

    diagnosis = session_view_service.validate_session(met.root)
    assert diagnosis.data["repairs_available"] == ["stale-status"], diagnosis.to_json()
    first = session_repair_service.repair_session(met.root, actor="repairer", confirmed=True)
    assert first.data["repairs"] == ["stale-status"]
    assert _codes(first) == ["report-publish-conflict"]
    _published_again(met.root, record)


def test_a_status_no_operation_reached_has_no_repair(met):
    _gates(met.root, met.cited)
    _edit_manifest(met.root, lambda m: m.update(status="closed"))
    diagnosis = session_view_service.validate_session(met.root)
    assert [(i.code, i.location) for i in diagnosis.issues] == [PUT_BACK]
    assert diagnosis.data["repairs_available"] == []
    # Not the idempotent success of a session that was closed.
    close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
    assert [(i.code, i.location) for i in close.issues] == [PUT_BACK]
    readiness = session_view_service.get_session_view(met.root).data["close_readiness"]
    assert (readiness["closable"], readiness["idempotent"]) == (False, False)


# --------------------------------------------------------------------------
# An operation that an earlier release accepted after the status was put back
# --------------------------------------------------------------------------


@contextlib.contextmanager
def _status_from_the_manifest_alone():
    """The rules of a release that took the status from `session.yaml` and asked nothing else."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session_manifest, "_status_issue", lambda layout: None)
        yield


def _put_back(root: Path, status: str) -> None:
    _edit_manifest(root, lambda manifest: manifest.update(status=status))


def _late(root: Path, operation_type: str) -> None:
    """Every surface names the first late operation, of `operation_type`; nothing offers a repair,
    and nothing is closed or published."""
    event, _ = _layout(root).history.misplaced
    assert event["event_type"] == operation_type
    found = ("operation-out-of-order", event["event_id"])
    before = _fingerprint(root)
    for read in (
        session_view_service.validate_session,
        session_view_service.get_session_view,
        report_service.get_verdicts_view,
        report_service.render_report,
    ):
        assert found in {(i.code, i.location) for i in read(root).issues}, read.__name__
    readiness = session_view_service.get_session_view(root).data["close_readiness"]
    assert (readiness["closable"], readiness["idempotent"]) == (False, False)
    assert session_view_service.validate_session(root).data["repairs_available"] == []
    repair = session_repair_service.repair_session(root, actor="repairer", confirmed=True)
    assert repair.data["repairs"] == [] and found[0] in _codes(repair)
    close = session_close_service.close_session(root, actor=ACTOR, confirmed=True)
    assert [(i.code, i.location) for i in close.issues] == [found]
    assert not _publish(root).ok
    assert _fingerprint(root) == before


def _pass_after_the_close(met) -> None:
    failed = _first_checkpoint(met.root)
    _put_back(met.root, "open")
    with _status_from_the_manifest_alone():
        _ok(
            _session_outcomes._outcome(
                met.root, met.trial, status="Pass", evidence_refs=(met.cited,), supersedes=failed
            )
        )


@pytest.mark.parametrize("then", ["nothing", "repaired", "closed", "entry-lost"])
def test_a_record_made_after_the_close_is_not_made_good(met, then):
    """Review 4: the log is genuine, and shows the violation."""
    _fail(met)
    _gates(met.root, met.cited)
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _pass_after_the_close(met)
    if then == "closed":
        with _status_from_the_manifest_alone():
            _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    elif then == "repaired":  # by 955ba56, whose `stale-status` asked only for the furthest status
        _ok(
            commit.commit_workspace_change(
                met.root, layout=_layout(met.root), operation_type="session-repaired",
                actor="repairer", detail={"repairs": ["stale-status"]}, updated_status="closed",
            )
        )  # fmt: skip
    elif then == "entry-lost":
        log = audit.audit_log_path(met.root)
        log.write_bytes(b"".join(log.read_bytes().splitlines(keepends=True)[:-1]))
    _late(met.root, "checkpoint-recorded")
    assert "operation-out-of-order" in _codes(_publish(met.root))


def test_a_second_close_is_out_of_order(met):
    _gates(met.root, met.cited)
    _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _put_back(met.root, "open")
    with _status_from_the_manifest_alone():
        _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    _late(met.root, "session-closed")


@pytest.mark.parametrize("opened_again", [False, True])
def test_a_register_changed_after_the_opening_is_out_of_order(met, opened_again):
    _gates(met.root, met.cited)
    _put_back(met.root, "declaring")
    with _status_from_the_manifest_alone():
        _ok(
            participant_service.correct_participant(
                met.root, participant_id=OPERATOR, name="Somebody Else", actor=ACTOR
            )
        )
        if opened_again:
            _ok(session_service.open_session(met.root, actor=ACTOR, confirmed=True))
    _late(met.root, "participant-corrected")


# --------------------------------------------------------------------------
# An intake a comparison filed, superseded without it
# --------------------------------------------------------------------------

ROLES = ("candidate", "validation_record", "result")


def _mutant() -> bytes:
    return _epb_candidate.mutants()[0].document


def _current_comparison(root: Path) -> dict:
    (record,) = session_comparisons.current_comparisons(_layout(root)).values()
    return record


def _replace_intake(met, tmp_path: Path, role: str):
    """`evidence-add --supersedes` of one of the current comparison's intakes."""
    supplied = tmp_path / "replacement.bin"
    supplied.write_bytes(_mutant() if role == "candidate" else b"violations: 3")
    return evidence_service.add_evidence(
        met.root,
        file=supplied,
        kind="exported-artifact" if role == "candidate" else "report",
        source="sut" if role == "candidate" else "independent-tool",
        collected_by=OPERATOR,
        actor=ACTOR,
        trial_ref=met.trial,
        artifact_digest=storage.bytes_digest(_mutant()) if role == "candidate" else CLEAN_DIGEST,
        supersedes=_current_comparison(met.root)["evidence_refs"][role],
    )


def _replaced_by_an_earlier_release(met, tmp_path: Path, role: str) -> str:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(evidence_service, "_check_not_compared", lambda *_: None)
        return _ok(_replace_intake(met, tmp_path, role))["intake_id"]


@pytest.mark.parametrize("role", ROLES)
def test_an_intake_of_the_current_comparison_is_replaced_only_with_it(met, tmp_path, role):
    record = _current_comparison(met.root)
    before = _fingerprint(met.root)
    refused = _replace_intake(met, tmp_path, role)
    assert [(i.code, i.location) for i in refused.issues] == [
        ("evidence-held-by-comparison", "supersedes")
    ]
    remedy = f"session compare --supersedes {record['comparison_id']}`"
    assert remedy in refused.issues[0].message
    assert _fingerprint(met.root) == before

    _epb_session.compare(
        tmp_path, met.root, met.trial, _mutant(), supersedes=record["comparison_id"]
    )
    assert _verdict(met.root)[0] == "Not met"
    # The earlier one's intakes prove nothing that stands, so they are corrected as any other is.
    _add(
        met.root, tmp_path, met.trial, "a note", source="operator", kind="note",
        supersedes=record["evidence_refs"][role],
    )  # fmt: skip
    assert set(_codes(session_view_service.validate_session(met.root))) == {
        "checkpoint-contradicted", "conflict-after-record"
    }  # fmt: skip


@pytest.mark.parametrize("corrected", [False, True])
@pytest.mark.parametrize("role", ROLES)
def test_a_comparison_whose_intake_was_replaced_supports_nothing(met, tmp_path, role, corrected):
    """`corrected`: the replacement was itself superseded, which gives the comparison nothing back."""
    _gates(met.root, met.cited)
    later = _replaced_by_an_earlier_release(met, tmp_path, role)
    if corrected:
        _add(met.root, tmp_path, met.trial, "no violations", supersedes=later)
    comparison_id = _current_comparison(met.root)["comparison_id"]
    found = ("comparison-evidence-superseded", f"comparisons.{comparison_id}")

    verdict, reasons = _verdict(met.root)
    assert verdict == "Partially met" and found[0] in reasons
    for read in (session_view_service.validate_session, report_service.render_report):
        (issue,) = read(met.root).issues
        assert (issue.code, issue.location) == found
        assert f"session compare --supersedes {comparison_id}`" in issue.message
        assert later in issue.message
    before = _fingerprint(met.root)
    close = session_close_service.close_session(met.root, actor=ACTOR, confirmed=True)
    assert [(i.code, i.location) for i in close.issues] == [found]
    assert _fingerprint(met.root) == before

    _epb_session.compare(tmp_path, met.root, met.trial, supersedes=comparison_id)
    _closes_and_publishes(met)


def test_a_session_closed_over_a_replaced_intake_is_not_published(met, tmp_path):
    _gates(met.root, met.cited)
    _replaced_by_an_earlier_release(met, tmp_path, "candidate")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session_comparisons, "_superseded_evidence_issues", lambda *_: [])
        _ok(session_close_service.close_session(met.root, actor=ACTOR, confirmed=True))
    (issue,) = _publish(met.root).issues
    assert issue.code == "comparison-evidence-superseded" and "new session" in issue.message
    assert _verdict(met.root)[0] == "Partially met"
