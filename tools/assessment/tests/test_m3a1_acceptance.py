"""M3A-1's exit conditions, driven end to end through the CLI against the committed EPB reference.

Every other module in this milestone tests one unit against fixtures it built itself. This one runs
the whole documented sequence -- `workspace init` through `plan freeze --confirm`, then
`session init --from-frozen` through `session open --confirm` -- against the real EPB reference, and
asserts the four claims the milestone actually makes:

1. **The binding is what the freeze record says**, field for field, `frozen_by` included.
2. **Every bound artifact reads back verified**, and what comes back is the published bytes.
3. **The audit trail is a complete, ordered account**: one entry per mutating operation, each a
   faithful copy of the `last_operation` it accompanied, and no entry without one.
4. **Attribution resolves through the frozen register**, and independence is classified by M1's own
   classifier rather than by anything this milestone invented.

The negative case is the one that matters most for a session's whole design: a published artifact
edited **out of band** after the session opened makes every bound read refuse with
`plan-binding-drift`, while the session's own recorded state -- its manifest, its register, its
declarations -- is untouched. That is the difference between "the plan of record moved" and "this
session is wrong", and an instrument that could not tell them apart would not be reproducible.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools.assessment import review as review_module
from tools.assessment.tests import _epb_selection, _workbench_fixtures
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    audit,
    bound_plan,
    participant_register,
    session_manifest,
    session_view_service,
)
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import WorkbenchError

ACTOR = "assessor@example.test"

#: The session operations the documented sequence performs, in order, before the per-ref
#: `developer-instructions` declarations the plan of record turns out to require. Those are counted
#: from the plan rather than listed here -- see the `epb_session` fixture.
SESSION_FLOW_PREFIX = (
    "session-init",
    "participant-added",
    "participant-added",
    "declaration-recorded",
)

_OPERATOR = {
    "id": "op-1",
    "name": "Alex Operator",
    "organization": "Independent Assessors Ltd",
    "roles": ["operator"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}

_REVIEWER = {
    "id": "rev-1",
    "name": "Robin Reviewer",
    "organization": "Independent Assessors Ltd",
    "roles": ["reviewer"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "none",
    },
}


def _cli(*argv: str) -> int:
    return cli_main.main(list(argv))


@pytest.fixture(scope="module")
def source_docs_dir(tmp_path_factory, epb_source_docs) -> Path:
    """The raw-mode `--source-docs-dir` tree for the committed EPB reference.

    Built here rather than imported: `test_workbench_epb.py` declares an identical fixture at module
    scope, and reaching into another test module's fixtures would couple two acceptance suites that
    are meant to be able to fail independently.
    """
    directory = tmp_path_factory.mktemp("m3a1-source-docs")
    for source_path, document in epb_source_docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({name: name for name in epb_source_docs}, indent=2), encoding="utf-8"
    )
    return directory


@pytest.fixture(scope="module")
def epb_session(tmp_path_factory, source_docs_dir) -> tuple:
    """A frozen EPB workspace and an opened session bound to it, both driven through the CLI."""
    base = tmp_path_factory.mktemp("m3a1-acceptance")
    workspace_root = base / "ws"
    session_root = base / "session"
    profile = _epb_selection.SUT_PROFILES_DIR / "g0-chat-only.yaml"

    assert _cli("workspace", "init", "-w", str(workspace_root), "--actor", ACTOR) == 0
    assert (
        _cli(
            "intake",
            "import-profile",
            "-w",
            str(workspace_root),
            "--profile",
            str(profile),
            "--actor",
            ACTOR,
        )
        == 0
    )
    assert (
        _cli(
            "intake",
            "import-reference",
            "-w",
            str(workspace_root),
            "--fact-manifest",
            str(_epb_selection.MANIFEST_PATH),
            "--rpc",
            str(_epb_selection.RPC_PATH),
            "--source-docs-dir",
            str(source_docs_dir),
            "--actor",
            ACTOR,
        )
        == 0
    )
    assert _cli("plan", "build", "-w", str(workspace_root), "--actor", ACTOR) == 0
    assert _cli("plan", "review", "-w", str(workspace_root), "--actor", ACTOR, "--confirm") == 0
    assert _cli("plan", "freeze", "-w", str(workspace_root), "--actor", ACTOR, "--confirm") == 0

    assert (
        _cli(
            "session",
            "init",
            "-w",
            str(session_root),
            "--from-frozen",
            str(workspace_root),
            "--actor",
            ACTOR,
        )
        == 0
    )
    for participant in (_OPERATOR, _REVIEWER):
        assert (
            _cli(
                "session",
                "add-participant",
                "-w",
                str(session_root),
                "--actor",
                ACTOR,
                "--id",
                participant["id"],
                "--name",
                participant["name"],
                "--organization",
                participant["organization"],
                "--role",
                participant["roles"][0],
                "--independent-of-vendor",
                "--relationship-to-sut",
                participant["declared_independence"]["relationship_to_sut"],
            )
            == 0
        )

    baseline = base / "configuration-baseline.json"
    baseline.write_text('{"toolchain": "epb-fixture"}', encoding="utf-8")
    assert (
        _cli(
            "session",
            "declare",
            "-w",
            str(session_root),
            "--kind",
            "configuration-baseline",
            "--file",
            str(baseline),
            "--actor",
            ACTOR,
        )
        == 0
    )

    # One instruction set per ref the **real** plan's test cases name, read from the bound plan of
    # record rather than hard-coded. That is what an operator does -- the plan says which
    # instructions the trials need -- and it means this fixture exercises the actual coupling
    # between a scope-resolved EPB plan and `session open`'s completeness check, instead of
    # asserting against a list that would silently stop matching if the reference changed.
    required = bound_plan.required_instruction_refs(_layout(session_root))
    assert required, "the EPB plan of record names no developer instructions to declare"
    for index, ref in enumerate(required, 1):
        instructions = base / f"developer-instructions-{index}.md"
        instructions.write_text(f"# instructions answering {ref}\n", encoding="utf-8")
        assert (
            _cli(
                "session",
                "declare",
                "-w",
                str(session_root),
                "--kind",
                "developer-instructions",
                "--ref",
                ref,
                "--file",
                str(instructions),
                "--actor",
                ACTOR,
            )
            == 0
        ), ref

    assert _cli("session", "open", "-w", str(session_root), "--actor", ACTOR, "--confirm") == 0

    return workspace_root, session_root, required


def _freeze_record(workspace_root: Path) -> dict:
    return json.loads(
        (workspace_root / "frozen" / "freeze-record.json").read_text(encoding="utf-8")
    )


def _layout(session_root: Path):
    return session_manifest._load_layout(session_root)


# --------------------------------------------------------------------------
# 1. The binding is what the freeze record says
# --------------------------------------------------------------------------


def test_the_session_opens_against_the_real_epb_plan_of_record(epb_session):
    _, session_root, _ = epb_session

    view = session_view_service.get_session_view(session_root)

    assert view.ok, view.to_json()
    assert view.data["session"]["status"] == "open"


def test_the_plan_binding_matches_the_freeze_record_field_for_field(epb_session):
    workspace_root, session_root, _ = epb_session
    record = _freeze_record(workspace_root)

    binding = _layout(session_root).plan_binding

    assert binding["freeze_id"] == record["freeze_id"]
    assert binding["frozen_at"] == record["frozen_at"]
    assert binding["frozen_by"] == record["actor"]
    assert binding["profile_id"] == record["profile_id"]
    assert binding["review_id"] == record["review_id"]
    assert binding["content_hashes"] == record["content_hashes"]
    assert Path(binding["source_root"]).resolve() == workspace_root.resolve()


def test_the_binding_covers_all_six_generated_artifacts(epb_session):
    from tools.assessment.workbench.plan_service import GENERATED_ARTIFACT_NAMES

    _, session_root, _ = epb_session

    assert sorted(_layout(session_root).plan_binding["content_hashes"]) == sorted(
        GENERATED_ARTIFACT_NAMES
    )


# --------------------------------------------------------------------------
# 2. Every bound artifact reads back verified
# --------------------------------------------------------------------------


def test_every_bound_artifact_verifies(epb_session):
    _, session_root, _ = epb_session
    layout = _layout(session_root)

    verdict = bound_plan.verify_plan_binding(layout)

    assert verdict["verified"] is True, verdict
    assert {entry["status"] for entry in verdict["artifacts"].values()} == {"verified"}


def test_the_operator_test_sheet_read_back_is_the_published_document(epb_session):
    workspace_root, session_root, _ = epb_session
    layout = _layout(session_root)

    read_back = bound_plan.read_bound_artifact(layout, "operator_test_sheet")

    published = next(
        path
        for path in (workspace_root / "frozen").iterdir()
        if path.name.startswith("operator_test_sheet-")
    )
    assert read_back == json.loads(published.read_text(encoding="utf-8"))
    # And it is a real sheet from the real reference, not a placeholder.
    assert read_back["test_cases"]
    assert (
        read_back["assessment_plan_ref"]["content_hash"]
        == (layout.plan_binding["content_hashes"]["assessment_plan"])
    )


# --------------------------------------------------------------------------
# 3. The audit trail is a complete, ordered account
# --------------------------------------------------------------------------


def test_the_session_audit_trail_records_every_mutating_operation_in_order(epb_session):
    _, session_root, required = epb_session

    events = audit.read_audit_log(session_root)

    assert events.ok, events.to_json()
    expected = list(SESSION_FLOW_PREFIX) + ["declaration-recorded"] * len(required)
    expected.append("session-opened")
    assert [event["event_type"] for event in events.data] == expected


def test_the_final_audit_entry_is_a_faithful_copy_of_last_operation(epb_session):
    _, session_root, _ = epb_session
    events = audit.read_audit_log(session_root).data
    operation = _layout(session_root).last_operation

    final = events[-1]
    assert final["event_id"] == operation["operation_id"]
    assert final["event_type"] == operation["operation_type"] == "session-opened"
    for field in ("actor", "occurred_at", "detail"):
        assert final[field] == operation[field]


def test_no_audit_entry_lacks_an_operation_and_the_session_validates_clean(epb_session):
    _, session_root, _ = epb_session

    result = session_view_service.validate_session(session_root)

    assert result.ok, result.to_json()
    assert result.data["repairs_available"] == []
    assert result.data["plan_binding_verified"]["verified"] is True


# --------------------------------------------------------------------------
# 4. Attribution resolves through the frozen register
# --------------------------------------------------------------------------


def test_attribution_resolves_a_registered_participant(epb_session):
    _, session_root, _ = epb_session
    register = participant_register.load_participant_register(_layout(session_root))

    attribution = participant_register.resolve_attribution(register, performed_by="op-1")

    assert attribution.performed_by["name"] == "Alex Operator"
    assert attribution.reviewed_by is None


def test_attribution_refuses_an_id_the_register_does_not_carry(epb_session):
    _, session_root, _ = epb_session
    register = participant_register.load_participant_register(_layout(session_root))

    with pytest.raises(WorkbenchError) as caught:
        participant_register.resolve_attribution(register, performed_by="nobody")

    assert caught.value.issue.code == "participant-unknown"


def test_a_two_participant_review_is_classified_by_m1s_own_classifier(epb_session):
    _, session_root, _ = epb_session
    register = participant_register.load_participant_register(_layout(session_root))

    attribution = participant_register.resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "rev-1", "execution_independent": True},
    )

    assert attribution.independence == review_module.classify_independence(
        performed_by="op-1",
        reviewed_by="rev-1",
        execution_independent=True,
        organizationally_independent=True,
    )
    assert attribution.independence.independent is True


# --------------------------------------------------------------------------
# The negative case: drift is the plan moving, not the session being wrong
# --------------------------------------------------------------------------


def test_out_of_band_tampering_makes_every_bound_read_refuse(tmp_path):
    # Built fresh rather than against the module-scoped fixture, because it damages the workspace
    # and every other test in this module reads from that one.
    session_root = _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=("docs/dev/create-arxml.md",)
    )
    layout = _layout(session_root)
    before = _fingerprint(session_root)

    frozen = tmp_path / "workspace" / "frozen"
    for published in sorted(frozen.iterdir()):
        if published.name != "freeze-record.json":
            published.write_text('{"tampered": true}', encoding="utf-8")

    verdict = bound_plan.verify_plan_binding(layout)
    assert verdict["verified"] is False
    assert {entry["status"] for entry in verdict["artifacts"].values()} == {"plan-binding-drift"}

    for name in layout.plan_binding["content_hashes"]:
        with pytest.raises(WorkbenchError) as caught:
            bound_plan.read_bound_artifact(layout, name)
        assert caught.value.issue.code == "plan-binding-drift"

    # The session's own recorded state is untouched: what moved is the plan of record, and the
    # instrument says so rather than blaming the session.
    assert _fingerprint(session_root) == before
    view = session_view_service.get_session_view(session_root)
    assert view.ok, view.to_json()
    assert view.data["session"]["status"] == "open"
    assert [p["id"] for p in view.data["participants"]["participants"]] == ["op-1"]


def test_a_tampered_bundle_is_reported_by_validate_without_writing(tmp_path):
    session_root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR)
    frozen = tmp_path / "workspace" / "frozen"
    published = next(path for path in frozen.iterdir() if path.name.startswith("assessment_plan-"))
    published.write_text('{"tampered": true}', encoding="utf-8")
    before = _fingerprint(session_root)

    result = session_view_service.validate_session(session_root)

    assert not result.ok
    assert "plan-binding-drift" in [issue.code for issue in result.issues]
    assert _fingerprint(session_root) == before


# --------------------------------------------------------------------------
# The shared fixture M3A-2 built on
# --------------------------------------------------------------------------


def test_make_open_session_reaches_an_open_session_through_the_services(tmp_path):
    refs = ("docs/dev/a.md", "docs/dev/b.md", "docs/dev/c.md")

    session_root = _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=refs
    )

    view = session_view_service.get_session_view(session_root)
    assert view.data["session"]["status"] == "open"
    assert sorted(view.data["declarations"]["developer-instructions"]) == sorted(refs)
    assert view.data["declarations"]["configuration-baseline"] is not None


def test_the_bundle_this_fixture_publishes_carries_what_m3a2b_reads_from_it(tmp_path):
    """The two artifacts M3A-2b's records are judged against, published for real.

    This suite is where the shared fixture's own contract is asserted, and M3A-2b widened that
    contract twice: `input-checkpoint-start` reads the bound `reference_input_manifest` and seeds
    one entry per selected fact, and a procedural checkpoint identifies its control point by index
    into the bound test case's `control_points`. Both were placeholders when this fixture was
    written, so a bundle that quietly went back to publishing them would leave both of M3A-2b's
    record kinds asserting against an inventory and a plan no `plan build` could produce.

    Read **through the plan binding**, which is the same path the services take: the bytes are
    re-hashed against `plan_binding.content_hashes` before anything is read.
    """
    session_root = _workbench_fixtures.make_open_session(
        tmp_path, actor=ACTOR, instruction_refs=("docs/dev/a.md", "docs/dev/b.md")
    )
    layout = _workbench_fixtures.session_layout(session_root)

    plan = bound_plan.read_bound_artifact(layout, "assessment_plan")
    manifest = bound_plan.read_bound_artifact(layout, "reference_input_manifest")

    assert [case["control_points"] for case in plan["test_cases"]] == [
        list(_workbench_fixtures.FIXTURE_CONTROL_POINTS)
    ] * 2
    assert [fact["canonical_id"] for fact in manifest["selected_facts"]] == [
        canonical_id for canonical_id, _, _ in _workbench_fixtures.FIXTURE_REFERENCE_FACTS
    ]
    assert [
        (gap["claim"]["layer"], gap["claim"]["operation"], gap["reason"])
        for gap in manifest["coverage_gaps"]
    ] == [tuple(gap) for gap in _workbench_fixtures.FIXTURE_COVERAGE_GAPS]
