"""`tools/assessment/workbench/cli/plan_commands.py` unit tests.

`plan` is the group that ends the workspace lifecycle, so these tests are aimed at the three places
a CLI in front of that lifecycle goes wrong:

1. **The freeze exit-code mapping**, which is the load-bearing part of this task. The plan's round-2
   review found a draft whose *service* ordering made the idempotent re-freeze branch unreachable
   while a written CLI test demanded exit 0 from it -- a contradiction that was only visible because
   both halves were stated. Task 15 resolved it by checking `status == "frozen"` **first** and
   carrying an `idempotent` flag in `Result.data`. `test_the_four_freeze_outcomes_map_to_the_
   documented_exit_codes` is the CLI-level proof that the resolution holds: all four outcomes are
   constructed for real -- refused, performed, re-affirmed, conflicted -- and each is asserted to
   produce its documented code, with **both** success branches at exit 0. A drift back to "a second
   freeze is a failure" fails there, not in a review round.
2. **`plan review`'s two forms are two different service functions.** Without `--confirm` it is
   `get_plan_review_view`, a pure read asserted to leave the workspace byte-identical and to not
   even create the lock file; with `--confirm --actor` it is `review_plan`, the state transition.
   Because `argparse` cannot express "`--actor` is required only with `--confirm`", the pairing is
   checked in the group module, and *both* half-supplied forms are asserted to be refused, change
   nothing, and not reach either service function -- in particular the one that would otherwise
   silently discard an `--actor` an assessor typed believing it confirmed the review.
3. **Task 15's refusal *ordering* reaches the CLI unmodified.** `freeze_plan` checks `confirmed`
   **last**, so `plan freeze` without `--confirm` on a workspace that is not freezable for some
   other reason reports that other reason (`plan-not-reviewed`), not `confirmation-required`. That
   is asserted directly rather than worked around, because a CLI that pre-empted the service with
   its own "you forgot --confirm" would tell an assessor the least useful of the two facts.

Throughout, `--format json` output is compared for **equality** with the service `Result`'s own
`to_json()` -- the parity property M2Db's extension and M2Dc's parity tests depend on -- and key
*order* is never asserted on rendered JSON, since `_output.render_json` sorts keys (Task 19's note).

The workspace is built once per module and copied per test: `build_plan` calls the real M2c2
deterministic core against the real committed EPB fixtures, and every assertion here is about the
CLI in front of it, not about the core being re-run.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from pathlib import Path

import pytest

from tools.assessment.tests import _epb_selection
from tools.assessment.tests._cli_runs import (
    ACTOR,
    _json_run,
    _run,
    _ServiceSpy,
    _stdout,
    _usage_run,
)
from tools.assessment.tests._wheel_inventory import REQUIRED_MODULES
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    frozen_bundle,
    intake_service,
    plan_freeze_service,
    plan_service,
    storage,
    workspace,
)
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.cli import plan_commands
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.lock import workspace_lock_path
from tools.assessment.workbench.plan_service import GENERATED_ARTIFACT_NAMES
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

#: A fixed instant, so a build is reproducible without stubbing a clock (Task 12's contract).
DETECTED_AT = "2026-07-30T09:00:00Z"

#: The raw-mode profile whose selected facts need no ARXML resolution.
PROFILE_NAME = "g0-chat-only"

EXPECTED_VERBS = ("build", "review", "freeze")


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


def _manifest(root: Path) -> dict:
    import yaml

    return yaml.safe_load((root / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))


def _listing(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _repoint_object_out_of_band(root: Path, name: str, content) -> Path:
    """Make `root`'s current generated content differ from what was frozen, out of band.

    The same three-step construction `_plan_workspace.py` has: the replacement is written under
    *its own* correct hash-suffixed path (so it passes the storage layer's integrity check on its
    own terms) and `workspace.yaml.objects` is repointed at it by a direct manifest write that
    bypasses `commit_workspace_change` entirely -- which is what an edit by something that is not
    this workbench looks like. A frozen workspace cannot be rebuilt through any command, so this is
    the only way the post-freeze drift branch is constructible at all.
    """
    path = storage.write_content_addressed_object(root / "generated", name, content)
    manifest = _manifest(root)
    manifest["objects"][name] = str(path.relative_to(root))
    storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, manifest)
    return path


def _spy(monkeypatch, module, name: str, result: Result) -> _ServiceSpy:
    """Replace one attribute of `module`, the service the verb calls, with a spy.

    Only ever effective because the group calls its services through their **module attributes**.
    """
    spy = _ServiceSpy(result)
    monkeypatch.setattr(module, name, spy)
    return spy


def _verb_parsers() -> dict[str, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    plan_commands.register(
        cli_main.CommandRegistrar("plan", subparsers, [cli_main._shared_options_parser()])
    )
    return dict(subparsers.choices)


def _required_options(verb: str) -> set[str]:
    return {
        option
        for action in _verb_parsers()[verb]._actions
        if action.required
        for option in action.option_strings
    }


# --------------------------------------------------------------------------
# fixtures: one real build per module, copied per test
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def imported_source(
    tmp_path_factory, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
) -> Path:
    """A workspace with the profile and raw-mode reference material imported: ready to build."""
    root = tmp_path_factory.mktemp("imported") / "ws"
    assert workspace.init_workspace(root, actor=ACTOR).ok
    assert intake_service.import_profile(
        root, _epb_selection.load_profile(PROFILE_NAME), actor=ACTOR
    ).ok
    result = intake_service.import_reference_material(
        root,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        actor=ACTOR,
    )
    assert result.ok, result.to_json()
    return root


@pytest.fixture(scope="module")
def built_source(tmp_path_factory, imported_source) -> Path:
    """The same workspace with the six-artifact bundle built, at the fixed `DETECTED_AT`."""
    root = tmp_path_factory.mktemp("built") / "ws"
    shutil.copytree(imported_source, root)
    result = plan_service.build_plan(root, actor=ACTOR, detected_at=DETECTED_AT)
    assert result.ok, result.to_json()
    return root


@pytest.fixture(scope="module")
def reviewed_source(tmp_path_factory, built_source) -> Path:
    """The built bundle, confirmed -- the one state from which a freeze may proceed."""
    root = tmp_path_factory.mktemp("reviewed") / "ws"
    shutil.copytree(built_source, root)
    result = plan_service.review_plan(root, actor=ACTOR, confirmed=True)
    assert result.ok, result.to_json()
    return root


def _copy(source: Path, tmp_path: Path, name: str = "ws") -> Path:
    root = tmp_path / name
    shutil.copytree(source, root)
    return root


@pytest.fixture()
def imported(imported_source, tmp_path) -> Path:
    return _copy(imported_source, tmp_path)


@pytest.fixture()
def built(built_source, tmp_path) -> Path:
    return _copy(built_source, tmp_path)


@pytest.fixture()
def reviewed(reviewed_source, tmp_path) -> Path:
    return _copy(reviewed_source, tmp_path)


@pytest.fixture()
def frozen(reviewed, capsys) -> Path:
    """A workspace whose bundle is published, frozen through the CLI itself."""
    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(reviewed), "--actor", ACTOR, "--confirm"], capsys
    )
    assert code == cli_main.EXIT_SUCCESS, payload
    return reviewed


# --------------------------------------------------------------------------
# Registration: the two-line `main.py` wiring and the shared-option convention.
# --------------------------------------------------------------------------


def test_the_plan_group_is_wired_into_the_command_tree():
    group = {group.name: group for group in cli_main.COMMAND_GROUPS}["plan"]
    assert group.module is plan_commands


def test_registered_verbs_are_the_documented_three():
    assert tuple(_verb_parsers()) == EXPECTED_VERBS


def test_no_verb_redeclares_a_shared_option_or_invents_its_own_root():
    for verb, verb_parser in _verb_parsers().items():
        dests = [action.dest for action in verb_parser._actions]
        assert dests.count("format") == 1, verb
        assert dests.count("workspace") == 1, verb
        options = [option for action in verb_parser._actions for option in action.option_strings]
        assert "--root" not in options, verb


def test_wheel_inventory_requires_the_plan_command_module():
    assert "tools/assessment/workbench/cli/plan_commands.py" in REQUIRED_MODULES


def test_every_verb_is_reachable_through_the_real_tree(capsys):
    for verb in EXPECTED_VERBS:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args(["plan", verb, "--help"])
        help_text = _stdout(capsys)
        assert "--format" in help_text, verb
        assert "--workspace" in help_text, verb


def test_no_verb_offers_a_way_to_load_an_arxml_resolver():
    """Caller-named code is never loaded; materialized intake is what makes the flag
    unnecessary rather than merely missing."""
    for verb, verb_parser in _verb_parsers().items():
        options = [option for action in verb_parser._actions for option in action.option_strings]
        assert not [option for option in options if "resolver" in option or "arxml" in option], verb


def test_build_and_freeze_require_an_actor_and_review_does_not():
    """Task 17's convention, with `review`'s one documented exception: its unconfirmed form is a
    pure read, so `argparse` cannot make `--actor` unconditionally required there."""
    assert "--actor" in _required_options("build")
    assert "--actor" in _required_options("freeze")
    assert "--actor" not in _required_options("review")
    assert "--actor" in {
        option for action in _verb_parsers()["review"]._actions for option in action.option_strings
    }


@pytest.mark.parametrize("verb", ["build", "freeze"])
def test_omitting_actor_on_a_mutating_verb_is_a_usage_error(built, capsys, verb):
    before = _fingerprint(built)

    assert _usage_run(["plan", verb, "--workspace", str(built)], capsys) == cli_main.EXIT_USAGE
    assert _fingerprint(built) == before


def test_build_takes_no_confirm_flag(built, capsys):
    """Building is re-runnable and destroys nothing, so there is nothing to authorize."""
    assert (
        _usage_run(
            ["plan", "build", "--workspace", str(built), "--actor", ACTOR, "--confirm"], capsys
        )
        == cli_main.EXIT_USAGE
    )


# --------------------------------------------------------------------------
# `plan build`
# --------------------------------------------------------------------------


def test_build_produces_the_six_artifact_bundle_its_service_produces(
    imported, imported_source, tmp_path, capsys
):
    """Parity with the service, asserted where it is assertable: the same six artifacts under the
    same content hashes, from the same inputs at the same `--detected-at`."""
    direct_root = _copy(imported_source, tmp_path, name="direct")

    code, payload = _json_run(
        [
            "plan",
            "build",
            "--workspace",
            str(imported),
            "--actor",
            ACTOR,
            "--detected-at",
            DETECTED_AT,
        ],
        capsys,
    )
    direct = plan_service.build_plan(direct_root, actor=ACTOR, detected_at=DETECTED_AT)

    assert code == cli_main.EXIT_SUCCESS
    assert direct.ok, direct.to_json()
    assert payload["data"]["detected_at"] == DETECTED_AT
    assert payload["data"]["profile_id"] == direct.data["profile_id"]
    assert payload["data"]["reference_id"] == direct.data["reference_id"]
    assert payload["data"]["mode"] == direct.data["mode"]
    assert set(payload["data"]["artifacts"]) == set(GENERATED_ARTIFACT_NAMES)
    assert payload["data"]["artifacts"] == direct.data["artifacts"]
    assert _manifest(imported)["status"] == "plan-generated"


def test_build_makes_exactly_one_service_call_with_the_workspace_as_root(
    tmp_path, monkeypatch, capsys
):
    spy = _spy(monkeypatch, plan_service, "build_plan", Result.success({"probe": 1}))

    code, payload = _json_run(
        [
            "plan",
            "build",
            "--workspace",
            str(tmp_path),
            "--actor",
            ACTOR,
            "--detected-at",
            DETECTED_AT,
        ],
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    assert len(spy.calls) == 1
    args, kwargs = spy.calls[0]
    assert args == (tmp_path,)
    assert kwargs == {"actor": ACTOR, "detected_at": DETECTED_AT}
    assert payload == spy.result.to_json()


def test_build_without_detected_at_leaves_the_instant_to_the_service(tmp_path, monkeypatch, capsys):
    """`None`, not a timestamp the CLI invented: `build_plan` captures one instant and shares it
    across every finding of the call, and a second opinion here would break that."""
    spy = _spy(monkeypatch, plan_service, "build_plan", Result.success({"probe": 1}))

    code, _ = _json_run(["plan", "build", "--workspace", str(tmp_path), "--actor", ACTOR], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert spy.calls[0][1]["detected_at"] is None


def test_build_of_a_workspace_with_nothing_imported_is_an_ordinary_issue(tmp_path, capsys):
    root = tmp_path / "empty"
    assert workspace.init_workspace(root, actor=ACTOR).ok

    code, payload = _json_run(["plan", "build", "--workspace", str(root), "--actor", ACTOR], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert payload["ok"] is False
    assert _codes(payload) == ["profile-not-imported"]


def test_build_of_a_frozen_workspace_always_exits_one(frozen, capsys):
    before = _fingerprint(frozen)

    code, payload = _json_run(
        ["plan", "build", "--workspace", str(frozen), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["workspace-frozen"]
    assert _fingerprint(frozen) == before


# --------------------------------------------------------------------------
# `plan review` -- two forms, two service functions.
# --------------------------------------------------------------------------


def test_review_without_confirm_is_the_read_only_view_byte_for_byte(built, capsys):
    code, payload = _json_run(["plan", "review", "--workspace", str(built)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload == plan_service.get_plan_review_view(built).to_json()
    assert set(payload["data"]["artifacts"]) == set(GENERATED_ARTIFACT_NAMES)
    # The documents themselves, not only their hashes -- an assessor cannot confirm what they
    # cannot read.
    assert payload["data"]["artifacts"]["assessment_plan"]["content"]


def test_review_without_confirm_writes_nothing_at_all(built, capsys):
    before = _fingerprint(built)

    code, _ = _json_run(["plan", "review", "--workspace", str(built)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert _fingerprint(built) == before
    assert _manifest(built)["status"] == "plan-generated"
    # A pure read takes no lock, so its file must not even briefly have existed.
    assert not workspace_lock_path(built).exists()


def test_review_without_confirm_calls_the_view_and_never_the_transition(
    tmp_path, monkeypatch, capsys
):
    view = _spy(
        monkeypatch, plan_service, "get_plan_review_view", Result.success({"probe": "view"})
    )
    transition = _spy(
        monkeypatch, plan_service, "review_plan", Result.success({"probe": "transition"})
    )

    code, payload = _json_run(["plan", "review", "--workspace", str(tmp_path)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert [call[0] for call in view.calls] == [(tmp_path,)]
    assert view.calls[0][1] == {}
    assert transition.calls == []
    assert payload == view.result.to_json()


def test_review_with_confirm_records_the_transition(built, capsys):
    code, payload = _json_run(
        ["plan", "review", "--workspace", str(built), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["review"]["actor"] == ACTOR
    assert set(payload["data"]["review"]["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)
    manifest = _manifest(built)
    assert manifest["status"] == "reviewed"
    assert plan_service.REVIEW_RECORD_OBJECT_NAME in manifest["objects"]


def test_review_with_confirm_calls_the_transition_with_a_real_bool(tmp_path, monkeypatch, capsys):
    """`confirmed` is compared with `is True` in the service layer, so it has to arrive as an actual
    `bool` -- never the string `"--confirm"` or a truthy stand-in."""
    view = _spy(
        monkeypatch, plan_service, "get_plan_review_view", Result.success({"probe": "view"})
    )
    transition = _spy(
        monkeypatch, plan_service, "review_plan", Result.success({"probe": "transition"})
    )

    code, payload = _json_run(
        ["plan", "review", "--workspace", str(tmp_path), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert view.calls == []
    assert len(transition.calls) == 1
    args, kwargs = transition.calls[0]
    assert args == (tmp_path,)
    assert kwargs["actor"] == ACTOR
    assert kwargs["confirmed"] is True
    assert payload == transition.result.to_json()


def test_review_confirm_without_actor_is_refused_and_reaches_no_service(built, monkeypatch, capsys):
    """A confirmation nobody is named for is not a confirmation -- and refusing it here means the
    workspace is not even read on the way to the refusal."""
    view = _spy(
        monkeypatch, plan_service, "get_plan_review_view", Result.success({"probe": "view"})
    )
    transition = _spy(
        monkeypatch, plan_service, "review_plan", Result.success({"probe": "transition"})
    )
    before = _fingerprint(built)

    code, payload = _json_run(["plan", "review", "--workspace", str(built), "--confirm"], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == [plan_commands.REVIEW_MODE_INVALID]
    assert view.calls == []
    assert transition.calls == []
    assert _fingerprint(built) == before


def test_review_actor_without_confirm_is_refused_rather_than_silently_ignored(
    built, monkeypatch, capsys
):
    """The failure mode this closes: an assessor types `--actor` believing it confirms the review,
    and a CLI that quietly treated the run as a read would leave them thinking they had confirmed."""
    view = _spy(
        monkeypatch, plan_service, "get_plan_review_view", Result.success({"probe": "view"})
    )
    transition = _spy(
        monkeypatch, plan_service, "review_plan", Result.success({"probe": "transition"})
    )
    before = _fingerprint(built)

    code, payload = _json_run(
        ["plan", "review", "--workspace", str(built), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == [plan_commands.REVIEW_MODE_INVALID]
    assert view.calls == []
    assert transition.calls == []
    assert _fingerprint(built) == before


def test_review_with_confirm_of_a_frozen_workspace_always_exits_one(frozen, capsys):
    before = _fingerprint(frozen)

    code, payload = _json_run(
        ["plan", "review", "--workspace", str(frozen), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["workspace-frozen"]
    assert _fingerprint(frozen) == before


def test_review_of_a_workspace_with_no_built_plan_is_an_ordinary_issue(imported, capsys):
    code, payload = _json_run(["plan", "review", "--workspace", str(imported)], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["plan-not-built"]
    assert payload == plan_service.get_plan_review_view(imported).to_json()


def test_review_renders_a_text_summary(built, capsys):
    code, out = _run(["plan", "review", "--workspace", str(built)], capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert out.splitlines()[0] == "ok"
    assert "artifacts:" in out


# --------------------------------------------------------------------------
# `plan freeze` -- the exit-code mapping this task exists to pin down.
# --------------------------------------------------------------------------


def test_freeze_without_confirm_changes_nothing_and_exits_one(reviewed, capsys):
    before = _fingerprint(reviewed)

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(reviewed), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["confirmation-required"]
    assert _fingerprint(reviewed) == before
    assert not (reviewed / frozen_bundle.FROZEN_DIRECTORY_NAME).exists()


def test_freeze_without_confirm_reports_the_substantive_refusal_not_the_missing_flag(built, capsys):
    """Task 15's ordering, reaching the CLI unmodified: `confirmed` is checked **last**, so an
    unreviewed workspace is told it is unreviewed. A CLI that pre-empted the service with its own
    "you forgot --confirm" would report the less useful of the two facts."""
    before = _fingerprint(built)

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(built), "--actor", ACTOR], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["plan-not-reviewed"]
    assert "confirmation-required" not in _codes(payload)
    assert _fingerprint(built) == before


def test_freeze_with_confirm_before_a_review_exits_one_and_publishes_nothing(built, capsys):
    before = _fingerprint(built)

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(built), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["plan-not-reviewed"]
    assert _fingerprint(built) == before
    assert not (built / frozen_bundle.FROZEN_DIRECTORY_NAME).exists()


def test_freeze_with_confirm_after_a_matching_review_publishes_and_exits_zero(reviewed, capsys):
    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(reviewed), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["idempotent"] is False
    assert payload["data"]["workspace"]["status"] == "frozen"
    assert _manifest(reviewed)["status"] == "frozen"
    record_path = reviewed / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME
    assert record_path.exists()
    published = json.loads(record_path.read_text(encoding="utf-8"))
    assert published == payload["data"]["freeze"]
    assert published["actor"] == ACTOR
    assert set(published["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)


def test_a_second_freeze_of_an_unchanged_frozen_workspace_exits_zero(frozen, capsys):
    """The round-2 finding, pinned at the CLI: exit 0, not 1. Task 15's `freeze_plan` checks
    `status == "frozen"` first and reports `idempotent`; both success branches map to exit 0, so a
    script that runs `plan freeze --confirm` twice must not see a failure the second time."""
    before = _fingerprint(frozen)

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(frozen), "--actor", "assessor-2", "--confirm"],
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["ok"] is True
    assert payload["issues"] == []
    assert payload["data"]["idempotent"] is True
    # A re-freeze re-affirms; it does not re-record. The original assessor stands.
    assert payload["data"]["freeze"]["actor"] == ACTOR
    assert _fingerprint(frozen) == before


def test_a_freeze_after_the_generated_content_drifted_exits_one(frozen, capsys):
    published = json.loads(
        (frozen / frozen_bundle.FROZEN_DIRECTORY_NAME / frozen_bundle.FREEZE_RECORD_NAME).read_text(
            encoding="utf-8"
        )
    )
    wrong = copy.deepcopy(
        storage.read_content_addressed_object(
            frozen / _manifest(frozen)["objects"]["evidence_request"]
        )
    )
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(frozen, "evidence_request", wrong)
    frozen_before = _fingerprint(frozen / frozen_bundle.FROZEN_DIRECTORY_NAME)

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(frozen), "--actor", ACTOR, "--confirm"], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["freeze-conflict"]
    assert "evidence_request" in payload["issues"][0]["message"]
    # It still describes the bundle it disagrees with, and left that bundle alone.
    assert payload["data"]["freeze"] == published
    assert payload["data"]["idempotent"] is False
    assert _fingerprint(frozen / frozen_bundle.FROZEN_DIRECTORY_NAME) == frozen_before


def test_the_four_freeze_outcomes_map_to_the_documented_exit_codes(
    reviewed_source, tmp_path, capsys
):
    """All four `freeze_plan` outcomes, constructed for real, in one test.

    Stated together on purpose: this is exactly the shape in which the plan's round-2 review caught
    a draft whose service ordering made the idempotent branch unreachable while a CLI test demanded
    exit 0 from it. Two of the four succeed, and both of the successes are exit 0.
    """
    root = _copy(reviewed_source, tmp_path, name="lifecycle")
    argv = ["plan", "freeze", "--workspace", str(root), "--actor", ACTOR]

    refused_code, refused = _json_run(argv, capsys)
    performed_code, performed = _json_run(argv + ["--confirm"], capsys)
    reaffirmed_code, reaffirmed = _json_run(argv + ["--confirm"], capsys)

    wrong = copy.deepcopy(
        storage.read_content_addressed_object(
            root / _manifest(root)["objects"]["control_point_list"]
        )
    )
    wrong["assessment_plan_ref"] = {"content_hash": "sha256:" + "0" * 64}
    _repoint_object_out_of_band(root, "control_point_list", wrong)
    conflicted_code, conflicted = _json_run(argv + ["--confirm"], capsys)

    assert (refused_code, _codes(refused)) == (cli_main.EXIT_ISSUE, ["confirmation-required"])
    assert (performed_code, performed["data"]["idempotent"]) == (cli_main.EXIT_SUCCESS, False)
    assert (reaffirmed_code, reaffirmed["data"]["idempotent"]) == (cli_main.EXIT_SUCCESS, True)
    assert (conflicted_code, _codes(conflicted)) == (cli_main.EXIT_ISSUE, ["freeze-conflict"])


@pytest.mark.parametrize(
    "argv_tail, expected",
    [
        pytest.param(["--confirm"], True, id="confirmed"),
        pytest.param([], False, id="not-confirmed"),
    ],
)
def test_freeze_passes_confirmation_as_a_real_bool(
    tmp_path, monkeypatch, capsys, argv_tail, expected
):
    spy = _spy(
        monkeypatch, plan_freeze_service, "freeze_plan", Result.success({"idempotent": False})
    )

    code, payload = _json_run(
        ["plan", "freeze", "--workspace", str(tmp_path), "--actor", ACTOR] + argv_tail, capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert len(spy.calls) == 1
    args, kwargs = spy.calls[0]
    assert args == (tmp_path,)
    assert kwargs["actor"] == ACTOR
    assert kwargs["confirmed"] is expected
    assert payload == spy.result.to_json()


def test_freeze_of_a_missing_workspace_is_an_ordinary_issue_not_a_crash(tmp_path, capsys):
    code, payload = _json_run(
        [
            "plan",
            "freeze",
            "--workspace",
            str(tmp_path / "nowhere"),
            "--actor",
            ACTOR,
            "--confirm",
        ],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["workspace-not-found"]


# --------------------------------------------------------------------------
# The group's own discipline: one service call, called through the module attribute.
# --------------------------------------------------------------------------


def test_the_group_calls_the_service_through_the_module_attribute():
    """The property every spy above depends on, asserted directly rather than assumed."""
    source = Path(plan_commands.__file__).read_text(encoding="utf-8")
    for expected in (
        "plan_service.build_plan(",
        "plan_service.get_plan_review_view(",
        "plan_service.review_plan(",
        "plan_freeze_service.freeze_plan(",
    ):
        assert expected in source, expected
    for forbidden in ("import build_plan", "import freeze_plan", "import review_plan"):
        assert forbidden not in source, forbidden
