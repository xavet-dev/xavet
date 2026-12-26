"""An open session bound to the real EPB plan of the `architecture-only` profile, with the documents
one comparison of it needs (M3C Task 6).

`architecture-only` because its `normal` cases are the only committed ones the architecture oracle
applies to. The plan goes through the services, `import_profile` to `freeze_plan`, so a test asserts
against a bundle the product publishes; :func:`republish` is the exception, for a bound test case no
committed profile produces.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from tools.assessment.tests import _epb_candidate, _epb_selection, _workbench_fixtures
from tools.assessment.workbench import (
    bound_plan,
    comparison_service,
    declaration_service,
    intake_service,
    participant_service,
    plan_freeze_service,
    plan_service,
    session_manifest,
    session_service,
    trial_service,
    workspace,
)

ACTOR = "kta"
OPERATOR = _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"]
ASSESSOR = _workbench_fixtures.SECOND_SESSION_PARTICIPANT["id"]


def _ok(result):
    assert result.ok, result.to_json()
    return result


def freeze_architecture_plan(
    parent: Path,
    *,
    fact_manifest: Mapping[str, Any],
    rpc: Mapping[str, Any],
    source_docs: Mapping[str, Any],
    arxml_resolver: Callable[[str, str], Any],
) -> Path:
    """A workspace whose frozen plan is the real EPB one for `architecture-only`. The arguments hold
    the data that `conftest.py`'s `epb_*` fixtures give."""
    root = Path(parent) / "workspace"
    _ok(workspace.init_workspace(root, actor=ACTOR))
    _ok(
        intake_service.import_profile(
            root, profile=_epb_selection.load_profile("architecture-only"), actor=ACTOR
        )
    )
    _ok(
        intake_service.import_reference_material(
            root,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=_epb_selection.MANIFEST_PATH.read_bytes(),
            source_docs=source_docs,
            actor=ACTOR,
        )
    )
    _ok(plan_service.build_plan(root, actor=ACTOR, arxml_resolver=arxml_resolver))
    _ok(plan_service.review_plan(root, actor=ACTOR, confirmed=True))
    _ok(plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True))
    return root


def open_session(parent: Path, workspace_root: Path, *, name: str = "session") -> Path:
    """An open session bound to `workspace_root`'s plan, with an operator and an assessor."""
    parent = Path(parent)
    root = parent / name
    _ok(session_service.init_session(root, from_frozen=workspace_root, actor=ACTOR))
    for participant in (
        _workbench_fixtures.DEFAULT_SESSION_PARTICIPANT,
        _workbench_fixtures.SECOND_SESSION_PARTICIPANT,
    ):
        _ok(
            participant_service.add_participant(
                root, participant=copy.deepcopy(participant), actor=ACTOR
            )
        )
    declared = parent / f".{name}-declared.txt"
    declared.write_text("fixture\n", encoding="utf-8")
    _ok(
        declaration_service.declare(root, kind="configuration-baseline", file=declared, actor=ACTOR)
    )
    layout = session_manifest._load_layout(root)
    for ref in bound_plan.required_instruction_refs(layout):
        _ok(
            declaration_service.declare(
                root, kind="developer-instructions", ref=ref, file=declared, actor=ACTOR
            )
        )
    _ok(session_service.open_session(root, actor=ACTOR, confirmed=True))
    return root


def bound_artifact(root: Path, name: str) -> Any:
    return bound_plan.read_bound_artifact(session_manifest._load_layout(root), name)


def normal_test_cases(root: Path) -> list[dict]:
    """The bound plan's comparable test cases, in plan order."""
    return [
        case
        for case in bound_artifact(root, "assessment_plan")["test_cases"]
        if case["input_class"] == "normal"
    ]


def republish(
    parent: Path,
    root: Path,
    *,
    edit_plan: Optional[Callable[[dict], None]] = None,
    edit_case: Optional[Callable[[dict], None]] = None,
    edit_manifest: Optional[Callable[[dict], None]] = None,
) -> Path:
    """A new open session under `parent` over `root`'s bundle with its plan, its first comparable
    test case or its reference-input manifest edited before publication."""
    plan = bound_artifact(root, "assessment_plan")
    manifest = bound_artifact(root, "reference_input_manifest")
    if edit_plan is not None:
        edit_plan(plan)
    if edit_case is not None:
        edit_case(next(case for case in plan["test_cases"] if case["input_class"] == "normal"))
    if edit_manifest is not None:
        edit_manifest(manifest)
    workspace_root = _workbench_fixtures.make_bare_workspace(
        Path(parent), actor=ACTOR, status="frozen", name="edited-workspace"
    )
    _workbench_fixtures.publish_frozen_bundle(
        workspace_root,
        artifact_contents={"assessment_plan": plan, "reference_input_manifest": manifest},
    )
    return open_session(parent, workspace_root, name="edited-session")


def start_trial(root: Path, test_case_ref: str) -> str:
    return _ok(
        trial_service.start_trial(
            root, test_case_ref=test_case_ref, performed_by=OPERATOR, actor=ACTOR
        )
    ).data["trial_id"]


def close_trial(root: Path, trial_id: str) -> None:
    _ok(
        trial_service.close_trial(
            root,
            trial_id=trial_id,
            final_state="the model was exported",
            performed_by=OPERATOR,
            actor=ACTOR,
            confirmed=True,
        )
    )


class Export(NamedTuple):
    """The documents of one comparison, as the paths the service takes them by."""

    candidate: Path
    validation_record: Path
    identity_map: Path
    contract: Path


def export(parent: Path, document: Optional[bytes] = None) -> Export:
    """`document` (the known-good export unless given) beside the validation record generated from
    its bytes, with the committed EPB contract and a copy of its identity map."""
    work = Path(parent) / "export"
    work.mkdir(parents=True, exist_ok=True)
    payload = _epb_candidate.export_bytes() if document is None else document
    candidate = work / _epb_candidate.EXPORT_NAME
    candidate.write_bytes(payload)
    record = work / _epb_candidate.RECORD_PATH.name
    record.write_text(_epb_candidate.blocked_record_for(payload, candidate.name), encoding="utf-8")
    identity_map = work / "identity-map.yaml"
    identity_map.write_bytes(_epb_candidate.IDENTITY_MAP_PATH.read_bytes())
    return Export(candidate, record, identity_map, _epb_candidate.CONTRACT_PATH)


def compare(
    parent: Path,
    root: Path,
    trial_id: str,
    document: Optional[bytes] = None,
    *,
    supersedes: Optional[str] = None,
) -> dict:
    """One recorded comparison of `trial_id` over :func:`export`'s documents: its `Result.data`."""
    return _ok(
        comparison_service.run_comparison(
            root,
            trial_ref=trial_id,
            **export(parent, document)._asdict(),
            performed_by=OPERATOR,
            actor=ACTOR,
            supersedes=supersedes,
        )
    ).data
