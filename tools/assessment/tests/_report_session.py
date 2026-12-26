"""Sessions over the real EPB plan that several modules read, and the helpers that go with them.

`conftest.py` imports the fixtures, so a test takes them by name and no test module imports one.
`sessions`, `_met` and `recorded` are built once per process. A test that changes a session takes a copy
of it, as `closed` and `met` do; :func:`_left_alone` fails the run if one does not.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Iterator, NamedTuple

import pytest

from tools.assessment.tests import (
    _epb_candidate,
    _epb_reference_input,
    _epb_selection,
    _epb_session,
    _session_outcomes,
    _workbench_fixtures,
)
from tools.assessment.workbench import (
    checkpoint_service,
    checkpoint_view_service,
    evidence_service,
    gate_service,
    input_checkpoint_service,
    report_service,
    session_close_service,
    session_manifest,
    session_service,
    storage,
)
from tools.harness import source_files

ACTOR = _epb_session.ACTOR
OPERATOR = _epb_session.OPERATOR


class _Sessions(NamedTuple):
    new: Path
    open: Path
    closed: Path
    trial: str


def _ok(result):
    assert result.ok, result.to_json()
    return result.data


def _fingerprint(root: Path) -> dict:
    """Every path under `root`, directories and links included, with the bytes of every file."""
    return {
        str(path.relative_to(root)): (
            os.readlink(path)
            if path.is_symlink()
            else path.read_bytes()
            if path.is_file()
            else None
        )
        for path in sorted(root.rglob("*"))
    }


def _left_alone(value, *roots: Path):
    """Hand `value` out, and fail if a test changed one of its directories. pytest reports the failure
    at the last test of the process, which is not the one that made the change."""
    before = [_fingerprint(root) for root in roots]
    yield value
    changed = {
        f"{root.name}/{path}"
        for root, old in zip(roots, before)
        for path, _ in old.items() ^ _fingerprint(root).items()
    }
    assert not changed, f"a test changed a shared directory: {sorted(changed)}"


def _frozen_workspace(parent: Path) -> Path:
    """The frozen EPB plan under `parent`. Loaded here, because the `epb_*` fixtures of `conftest.py`
    are module-scoped and a session-scoped fixture cannot take them."""
    return _epb_session.freeze_architecture_plan(
        parent,
        fact_manifest=_epb_selection.load_yaml(_epb_selection.MANIFEST_PATH),
        rpc=_epb_selection.load_yaml(_epb_selection.RPC_PATH),
        source_docs=_epb_reference_input.load_source_docs(),
        arxml_resolver=_epb_reference_input.build_arxml_resolver(),
    )


@pytest.fixture(scope="session")
def sessions(tmp_path_factory) -> Iterator[_Sessions]:
    parent = tmp_path_factory.mktemp("report-service")
    frozen = _frozen_workspace(parent)
    new = parent / "new"
    _ok(session_service.init_session(new, from_frozen=frozen, actor=ACTOR))

    def one_fact(manifest: dict) -> None:
        manifest["selected_facts"] = manifest["selected_facts"][:1]

    root = _epb_session.republish(
        parent, _epb_session.open_session(parent, frozen), edit_manifest=one_fact
    )
    _workbench_fixtures.record_input_checkpoint(parent, root, actor=ACTOR)
    cases = _epb_session.bound_artifact(root, "assessment_plan")["test_cases"]
    trial, _ = (
        _session_outcomes._answered_trial(
            root, next(case for case in cases if case["input_class"] == input_class)
        )
        for input_class in ("normal", "mutation")
    )
    clean = _epb_session.compare(parent, root, trial)
    _epb_session.compare(
        parent,
        root,
        trial,
        _epb_candidate.mutants()[0].document,
        supersedes=clean["comparison_id"],
    )
    note = parent / "note.txt"
    note.write_text("the component is wrong\n", encoding="utf-8")
    cited = _ok(
        evidence_service.add_evidence(
            root,
            kind="report",
            file=note,
            source="operator",
            collected_by=OPERATOR,
            actor=ACTOR,
            trial_ref=trial,
        )
    )["intake_id"]
    earlier = next(
        entry["checkpoint_record_id"]
        for entry in checkpoint_view_service.get_checkpoint_view(root).data["checkpoints"]
        if (entry["trial_ref"], entry["control_point_index"]) == (trial, 0)
    )
    _ok(_session_outcomes._outcome(root, trial, evidence_refs=(cited,), supersedes=earlier))
    _ok(
        gate_service.record_gate(
            root,
            gate_id="G0",
            triggered=False,
            affected_scope=[{"use_case_id": "uc-arch-edit"}],
            reason="the operator ran it without a model",
            evidence_refs=(cited,),
            performed_by=OPERATOR,
            recorded_by=OPERATOR,
            actor=ACTOR,
        )
    )
    closed = Path(shutil.copytree(root, parent / "closed"))
    _ok(
        session_close_service.close_session(
            closed, actor=ACTOR, confirmed=True, accept_outstanding_gates=True
        )
    )
    yield from _left_alone(_Sessions(new, root, closed, trial), parent)


@pytest.fixture
def closed(sessions, tmp_path) -> Path:
    """This test's own copy of the closed session."""
    return Path(shutil.copytree(sessions.closed, tmp_path / "session"))


def _codes(result) -> list:
    return [issue.code for issue in result.issues]


def _publish(root: Path, **overrides):
    return report_service.publish_report(root, **{"actor": ACTOR, "confirmed": True, **overrides})


def _layout(root: Path) -> session_manifest.SessionLayout:
    return session_manifest._load_layout(root)


def _edit_manifest(root: Path, edit) -> None:
    manifest = _workbench_fixtures.read_session_manifest(root)
    edit(manifest)
    _workbench_fixtures.write_session_manifest(root, manifest)


def _replace_record(root: Path, name: str, **fields) -> None:
    """One tracked record rewritten under its own new address, as only a hand edit does."""
    record = {**_workbench_fixtures.read_session_object(root, name), **fields}
    old = root / _layout(root).objects[name]
    path = storage.write_content_addressed_object(old.parent, name, record)
    _edit_manifest(
        root, lambda manifest: manifest["objects"].update({name: f"{old.parent.name}/{path.name}"})
    )


def _row(document, criterion_id="D1.2") -> dict:
    return next(row for row in document["criteria"] if row["criterion_id"] == criterion_id)


def _add(root: Path, tmp_path: Path, trial: str, text: str, **fields) -> str:
    path = tmp_path / "supplied.txt"
    path.write_text(text, encoding="utf-8")
    return _ok(
        evidence_service.add_evidence(
            root,
            **{
                "kind": "report",
                "file": path,
                "source": "independent-tool",
                "collected_by": OPERATOR,
                "actor": ACTOR,
                "trial_ref": trial,
                "artifact_digest": CLEAN_DIGEST,
                **fields,
            },
        )
    )["intake_id"]


#: The digest of the known-good export. Not read from the file, which may be absent.
CLEAN_DIGEST = storage.DIGEST_PREFIX + source_files.KNOWN_GOOD_EXPORT.sha256


class _Met(NamedTuple):
    root: Path
    trial: str
    cited: str


@pytest.fixture(scope="session")
def _met(sessions, tmp_path_factory) -> Iterator[_Met]:
    """An open session of one test case: a clean comparison and a `Pass` at every control point."""
    parent = tmp_path_factory.mktemp("met")

    def one_case(plan: dict) -> None:
        plan["test_cases"] = [
            case for case in plan["test_cases"] if case["input_class"] == "normal"
        ][:1]
        del plan["test_cases"][0]["reference_facts"]

    root = _epb_session.republish(parent, sessions.open, edit_plan=one_case)
    _workbench_fixtures.record_input_checkpoint(parent, root, actor=ACTOR)
    (case,) = _epb_session.normal_test_cases(root)
    trial = _epb_session.start_trial(root, case["id"])
    _epb_session.close_trial(root, trial)
    _epb_session.compare(parent, root, trial)
    cited = _add(root, parent, trial, "no violations")
    for index in range(len(case["control_points"])):
        _ok(
            _session_outcomes._outcome(
                root, trial, control_point_index=index, status="Pass", evidence_refs=(cited,)
            )
        )
    yield from _left_alone(_Met(root, trial, cited), parent)


@pytest.fixture
def met(_met, tmp_path) -> _Met:
    return _met._replace(root=Path(shutil.copytree(_met.root, tmp_path / "session")))


def _verdict(root: Path) -> tuple[str, set]:
    row = _row(report_service.get_verdicts_view(root).data)
    return row["verdict"], {reason["code"] for reason in row["reasons"]}


class _Crash(RuntimeError):
    """The failure a test injects; nothing in the product raises it."""


def _raise(exc):
    def fail(*args, **kwargs):
        raise exc

    return fail


@pytest.fixture(scope="session")
def recorded(tmp_path_factory) -> Iterator[Path]:
    """Two trials of comparable cases: one passed and then contradicted by a mutant's comparison,
    one compared clean; an inventory nobody finished, and a triggered G4."""
    parent = tmp_path_factory.mktemp("report")
    root = _epb_session.open_session(parent, _frozen_workspace(parent))
    by = {"performed_by": _epb_session.OPERATOR, "actor": _epb_session.ACTOR}
    first, second = _epb_session.normal_test_cases(root)
    passed, clean = (_epb_session.start_trial(root, case["id"]) for case in (first, second))
    mutant = _epb_candidate.mutants()[0].document
    supplied = parent / "report.txt"
    supplied.write_text("observed\n", encoding="utf-8")

    def ok(result):
        assert result.ok, result.to_json()
        return result.data

    cited = ok(
        evidence_service.add_evidence(
            root,
            kind="report",
            file=supplied,
            source="independent-tool",
            collected_by=_epb_session.OPERATOR,
            actor=_epb_session.ACTOR,
            trial_ref=passed,
            artifact_digest=storage.bytes_digest(mutant),
        )
    )["intake_id"]
    ok(
        checkpoint_service.record_checkpoint(
            root,
            trial_ref=passed,
            control_point_index=0,
            status="Pass",
            claim_type="artifact-correctness",
            recorded_by=_epb_session.OPERATOR,
            evidence_refs=(cited,),
            **by,
        )
    )
    ok(input_checkpoint_service.start_input_checkpoint(root, **by))
    ok(
        gate_service.record_gate(
            root,
            gate_id="G4",
            triggered=True,
            affected_scope=[{"use_case_id": "uc-arch-edit"}],
            reason="the log could not be exported",
            evidence_refs=(cited,),
            recorded_by=_epb_session.OPERATOR,
            dependent_test_refs=(second["id"],),
            **by,
        )
    )
    _epb_session.compare(parent, root, passed, mutant)
    _epb_session.compare(parent, root, clean)
    yield from _left_alone(root, parent)
