"""End-to-end workbench workflows against the real, committed EPB reference.

Every earlier task proved one module in isolation. This module proves the **whole stack** -- CLI ->
application services -> lock/commit/audit/storage -> the frozen M1/M2 deterministic core -- by
running the complete assessor workflow twice over, once per reference-intake mode, and asking of
each run the only question that matters at this level: *does the workspace publish exactly what the
deterministic core computes, and nothing else?*

**Raw mode (`g0-chat-only`)** -- the profile whose selected facts need no ARXML resolution -- is run
three ways over equivalent inputs, and all three are asserted to produce **byte-identical** frozen
artifacts:

1. through the CLI, one `xavet` command line per lifecycle step (`workspace init` -> `intake
   import-profile` -> `intake import-reference --source-docs-dir` -> `scope show` -> `plan build` ->
   `plan review` -> `plan review --confirm` -> `plan freeze --confirm`);
2. through the application-service functions directly, bypassing `argparse` entirely;
3. through `assessment_package_builder.build_assessment_package_from_profile` plus the three
   renderers -- the deterministic core with no workbench at all.

(1) == (2) is **CLI/service parity**, the concrete groundwork M2Dc's future CLI/extension parity
suite builds on: the CLI is proven to be a transport, not a second implementation. (1) == (3) is the
stronger claim that the workbench *adds* nothing to and *loses* nothing from what M2c2 computes --
it only persists, locks, audits and publishes it.

**Materialized mode (`incomplete-profile`)** -- an ARXML-dependent, architecture-scope profile, the
shape of M3's primary scenario -- is run **entirely through the CLI**, over the already-committed
M2b2 fixture pair (`fixtures/reference-input/incomplete-profile.{manifest,payload}.yaml`), with no
direct Python call anywhere in the flow. This is the executable proof of the plan's round-2/round-5
design decision: an assessment whose facts came out of ARXML is reachable from a command line
**without the workbench ever loading resolver code**, because the resolution already
happened when the reference-input package was built.

That "no resolver anywhere" claim is not asserted by inspection: the whole materialized CLI flow runs
with `assessment_package_builder`'s `materialize_payload`, `build_developer_package` and
`build_assessment_package_from_profile` bindings replaced by functions that raise. `materialize_
payload` is the *only* place an `arxml_resolver` is ever called, so a flow that completes with those
three poisoned has provably resolved nothing and rebuilt nothing -- it carried the imported package
through, exactly as the mode promises.

The expensive real-core runs (one per flow) happen **once per module** in module-scoped fixtures;
every test below is a read-only assertion over an already-published workspace, so nothing is rebuilt
or copied per test.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import yaml

from tools.assessment import assessment_package_builder as apb
from tools.assessment import assessment_planner
from tools.assessment.tests import _epb_selection
from tools.assessment.tests._workbench_fixtures import _fingerprint
from tools.assessment.workbench import (
    audit,
    frozen_bundle,
    intake_service,
    plan_freeze_service,
    plan_service,
    scope_service,
    storage,
    workspace,
)
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.plan_service import GENERATED_ARTIFACT_NAMES

ACTOR = "assessor@example.test"

#: A fixed instant, so every flow's `finding_attribution` is reproducible and the three raw-mode
#: runs are comparable byte-for-byte at all (Task 12/20's contract: `detected_at` is captured once
#: per build and shared by every finding, so two builds agree only if this value agrees).
DETECTED_AT = "2026-07-30T09:00:00Z"

#: The raw-mode profile: no selected fact needs ARXML resolution, so `source_docs` suffices.
RAW_PROFILE_NAME = "g0-chat-only"

#: The materialized-mode profile: architecture-scope, its facts derived from ARXML, buildable only
#: from an already-materialized reference-input package.
MATERIALIZED_PROFILE_NAME = "incomplete-profile"

_REFERENCE_INPUT_DIR = _epb_selection.ASSESSMENT_DIR / "fixtures" / "reference-input"
_MATERIALIZED_MANIFEST_PATH = _REFERENCE_INPUT_DIR / f"{MATERIALIZED_PROFILE_NAME}.manifest.yaml"
_MATERIALIZED_PAYLOAD_PATH = _REFERENCE_INPUT_DIR / f"{MATERIALIZED_PROFILE_NAME}.payload.yaml"

#: The lifecycle, in order. Each label is both a step name and the command line it stands for; the
#: service-driven flow below reuses the same labels so the two runs are comparable step by step.
FLOW_STEPS = (
    "workspace init",
    "intake import-profile",
    "intake import-reference",
    "scope show",
    "plan build",
    "plan review",
    "plan review --confirm",
    "plan freeze --confirm",
)

#: What the audit trail must hold, in order, after a complete flow -- one entry per consequential
#: action and none for the two read-only steps (`scope show`, `plan review` without `--confirm`).
EXPECTED_AUDIT_SEQUENCE = (
    workspace.INIT_OPERATION_TYPE,
    intake_service.PROFILE_IMPORT_OPERATION_TYPE,
    intake_service.REFERENCE_IMPORT_OPERATION_TYPE,
    plan_service.PLAN_BUILD_OPERATION_TYPE,
    plan_service.REVIEW_OPERATION_TYPE,
    frozen_bundle.FREEZE_OPERATION_TYPE,
)


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


def _run_cli(argv) -> tuple[int, dict]:
    """Run one `xavet` command line with `--format json`, returning `(exit code, parsed payload)`.

    `contextlib.redirect_stdout` rather than pytest's `capsys`, because the flows below run inside
    **module-scoped** fixtures (one real build per module, not one per test) and `capsys` is
    function-scoped. The command tree is entered at exactly the same place either way.
    """
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = cli_main.main(list(argv) + ["--format", "json"])
    rendered = buffer.getvalue()
    # Exit 3 prints a traceback to stderr and leaves stdout empty by design, so an unparseable
    # payload is diagnosed here as what it is rather than as a bare `JSONDecodeError` -- this is the
    # shape a violated no-resolver guard would surface in, and it must name itself.
    assert rendered.strip(), (
        f"{' '.join(str(part) for part in argv)} produced no output (exit {code}); see the "
        "captured stderr for the traceback"
    )
    return code, json.loads(rendered)


def _flow_command_lines(root: Path, *, profile_path: Path, mode_args: list[str]):
    """The complete assessor workflow as `(step label, argv)` pairs, in order.

    `--detected-at` is supplied on `plan build` because every byte-identity assertion in this module
    depends on it; `plan review` appears twice on purpose -- the read-only form an assessor looks at,
    then the confirmed transition -- and `--actor`/`--confirm` are never supplied by halves, which
    `plan_commands` refuses outright (Task 20).
    """
    workspace_option = ["--workspace", str(root)]
    return [
        ("workspace init", ["workspace", "init", *workspace_option, "--actor", ACTOR]),
        (
            "intake import-profile",
            [
                "intake",
                "import-profile",
                *workspace_option,
                "--profile",
                str(profile_path),
                "--actor",
                ACTOR,
            ],
        ),
        (
            "intake import-reference",
            [
                "intake",
                "import-reference",
                *workspace_option,
                "--fact-manifest",
                str(_epb_selection.MANIFEST_PATH),
                "--rpc",
                str(_epb_selection.RPC_PATH),
                *mode_args,
                "--actor",
                ACTOR,
            ],
        ),
        ("scope show", ["scope", "show", *workspace_option]),
        (
            "plan build",
            ["plan", "build", *workspace_option, "--actor", ACTOR, "--detected-at", DETECTED_AT],
        ),
        ("plan review", ["plan", "review", *workspace_option]),
        (
            "plan review --confirm",
            ["plan", "review", *workspace_option, "--actor", ACTOR, "--confirm"],
        ),
        (
            "plan freeze --confirm",
            ["plan", "freeze", *workspace_option, "--actor", ACTOR, "--confirm"],
        ),
    ]


def _run_cli_flow(root: Path, *, profile_path: Path, mode_args: list[str]) -> dict[str, dict]:
    """Drive the whole lifecycle through the CLI, asserting each step succeeds, and return every
    step's `--format json` payload by label."""
    payloads: dict[str, dict] = {}
    for label, argv in _flow_command_lines(root, profile_path=profile_path, mode_args=mode_args):
        code, payload = _run_cli(argv)
        assert code == cli_main.EXIT_SUCCESS, (label, payload)
        payloads[label] = payload
    return payloads


def _run_service_flow(
    root: Path,
    *,
    profile: dict,
    fact_manifest: dict,
    rpc: dict,
    source_manifest_bytes: bytes,
    source_docs: dict,
) -> dict[str, dict]:
    """Drive the same lifecycle through the application-service functions, in the same order, with
    no `argparse` involved -- the other half of the CLI/service parity claim."""
    results: dict[str, dict] = {}

    def _step(label: str, result) -> None:
        assert result.ok, (label, result.to_json())
        results[label] = result.to_json()

    _step("workspace init", workspace.init_workspace(root, actor=ACTOR))
    _step("intake import-profile", intake_service.import_profile(root, profile, actor=ACTOR))
    _step(
        "intake import-reference",
        intake_service.import_reference_material(
            root,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=source_manifest_bytes,
            source_docs=source_docs,
            actor=ACTOR,
        ),
    )
    _step("scope show", scope_service.get_scope_view(root))
    _step("plan build", plan_service.build_plan(root, actor=ACTOR, detected_at=DETECTED_AT))
    _step("plan review", plan_service.get_plan_review_view(root))
    _step("plan review --confirm", plan_service.review_plan(root, actor=ACTOR, confirmed=True))
    _step(
        "plan freeze --confirm", plan_freeze_service.freeze_plan(root, actor=ACTOR, confirmed=True)
    )
    return results


def _frozen_dir(root: Path) -> Path:
    return root / frozen_bundle.FROZEN_DIRECTORY_NAME


def _published_artifacts(root: Path) -> dict[str, bytes]:
    """Every published artifact file in `frozen/`, by filename, with its exact bytes.

    `freeze-record.json` is excluded: it carries the freeze's own identity (`freeze_id`,
    `frozen_at`, the review id, the operation id), which is *supposed* to differ between two runs of
    the same workflow. Everything else is content-addressed, so equal names plus equal bytes is
    byte-identity by any reading.
    """
    return {
        path.name: path.read_bytes()
        for path in sorted(_frozen_dir(root).iterdir())
        if path.name != frozen_bundle.FREEZE_RECORD_NAME
    }


def _freeze_record(root: Path) -> dict:
    """The published bundle's index -- read through `frozen/freeze-record.json`, which is what
    indexes a published bundle (Task 15), never through `workspace.yaml.objects`, which keeps
    pointing at `generated/`."""
    return json.loads(
        (_frozen_dir(root) / frozen_bundle.FREEZE_RECORD_NAME).read_text(encoding="utf-8")
    )


def _published_bytes_for(tmp_path: Path, artifacts: dict[str, Any]) -> dict[str, bytes]:
    """The exact `<name>-<hash>.json` files a freeze of `artifacts` would publish.

    Written through the very primitive `freeze_plan` publishes with, so a comparison against a real
    `frozen/` directory compares filenames *and* bytes rather than re-deriving either.
    """
    published: dict[str, bytes] = {}
    for name, content in artifacts.items():
        path = storage.write_content_addressed_object(tmp_path, name, content)
        published[path.name] = path.read_bytes()
    return published


def _audit_events(root: Path) -> list[dict]:
    result = audit.read_audit_log(root)
    assert result.ok, result.to_json()
    return list(result.data)


def _audit_event_types(root: Path) -> list[str]:
    return [event["event_type"] for event in _audit_events(root)]


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


# --------------------------------------------------------------------------
# fixtures: three raw-mode runs and one materialized-mode run, each performed once per module
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def source_docs_dir(tmp_path_factory, epb_source_docs) -> Path:
    """The raw-mode `--source-docs-dir` tree: one file per document plus the `index.json` that maps
    each document's `source.path` (the key the fact manifest uses) to the file holding it."""
    directory = tmp_path_factory.mktemp("source-docs")
    for source_path, document in epb_source_docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({name: name for name in epb_source_docs}, indent=2), encoding="utf-8"
    )
    return directory


@pytest.fixture(scope="module")
def raw_cli(tmp_path_factory, source_docs_dir) -> tuple[Path, dict]:
    """Raw mode, `g0-chat-only`, driven entirely through the CLI, through to a published bundle."""
    root = tmp_path_factory.mktemp("raw-cli") / "ws"
    payloads = _run_cli_flow(
        root,
        profile_path=_epb_selection.SUT_PROFILES_DIR / f"{RAW_PROFILE_NAME}.yaml",
        mode_args=["--source-docs-dir", str(source_docs_dir)],
    )
    return root, payloads


@pytest.fixture(scope="module")
def raw_service(
    tmp_path_factory, epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs
) -> tuple[Path, dict]:
    """The same flow, same inputs, same instant -- through the application services directly."""
    root = tmp_path_factory.mktemp("raw-service") / "ws"
    results = _run_service_flow(
        root,
        profile=_epb_selection.load_profile(RAW_PROFILE_NAME),
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
    )
    return root, results


@pytest.fixture(scope="module")
def core_artifacts(
    epb_manifest, epb_rpc, epb_manifest_bytes, epb_source_docs, epb_rules
) -> dict[str, Any]:
    """The same six artifacts, computed by the deterministic core with no workbench involved.

    `build_assessment_package_from_profile` is M2c2's primary entry point and produces the first
    three; the three projections come from the renderers directly. `finding_attribution` is derived
    by `plan_service.derive_finding_attribution` over a `plan_assessment` result, which is exactly
    what `build_plan` does -- it has to be, since the keys are digests of the drafts themselves and
    cannot be written down in advance.
    """
    profile = _epb_selection.load_profile(RAW_PROFILE_NAME)
    planning_result = assessment_planner.plan_assessment(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        generation_rules=None,
        arxml_resolver=None,
    )
    bundle = apb.build_assessment_package_from_profile(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        generation_rules=None,
        arxml_resolver=None,
        finding_attribution=plan_service.derive_finding_attribution(
            planning_result, actor=ACTOR, detected_at=DETECTED_AT
        ),
    )
    plan = bundle["assessment_plan"]
    return {
        "assessment_plan": plan,
        "reference_input_manifest": bundle["reference_input_manifest"],
        "reference_input_payload": bundle["reference_input_payload"],
        "operator_test_sheet": apb.render_operator_test_sheet(plan),
        "control_point_list": apb.render_control_point_list(plan),
        "evidence_request": apb.render_evidence_request(plan),
    }


@pytest.fixture(scope="module")
def materialized_cli(tmp_path_factory) -> tuple[Path, dict]:
    """Materialized mode, `incomplete-profile`, entirely through the CLI -- with every code path
    that could resolve ARXML or rebuild a reference-input package replaced by a function that
    raises.

    `materialize_payload` is the only place an `arxml_resolver` is ever called, and
    `build_developer_package`/`build_assessment_package_from_profile` are the only routes to it, so
    a flow that completes with all three poisoned has provably resolved nothing: it carried the
    already-built, committed M2b2 package through unchanged, which is precisely what makes an
    ARXML-dependent profile reachable from a command line at all.
    """

    def _refuse(*args, **kwargs):
        raise AssertionError(
            "materialized-mode intake must never materialize a payload, build a developer package "
            "or re-enter the raw-mode entry point -- the reference-input package it was handed is "
            "already built"
        )

    root = tmp_path_factory.mktemp("materialized-cli") / "ws"
    with (
        mock.patch.object(apb, "materialize_payload", _refuse),
        mock.patch.object(apb, "build_developer_package", _refuse),
        mock.patch.object(apb, "build_assessment_package_from_profile", _refuse),
    ):
        payloads = _run_cli_flow(
            root,
            profile_path=_epb_selection.SUT_PROFILES_DIR / f"{MATERIALIZED_PROFILE_NAME}.yaml",
            mode_args=[
                "--reference-manifest",
                str(_MATERIALIZED_MANIFEST_PATH),
                "--reference-payload",
                str(_MATERIALIZED_PAYLOAD_PATH),
            ],
        )
    return root, payloads


# --------------------------------------------------------------------------
# Raw mode: the CLI-driven flow reaches a published bundle at all.
# --------------------------------------------------------------------------


def test_the_raw_mode_cli_flow_runs_every_lifecycle_step_in_order(raw_cli):
    root, payloads = raw_cli

    assert tuple(payloads) == FLOW_STEPS
    assert all(payload["ok"] is True for payload in payloads.values())
    assert payloads["plan build"]["data"]["mode"] == intake_service.RAW_MODE
    assert payloads["plan build"]["data"]["detected_at"] == DETECTED_AT
    assert payloads["plan freeze --confirm"]["data"]["idempotent"] is False
    assert payloads["plan freeze --confirm"]["data"]["workspace"]["status"] == (
        workspace.FROZEN_STATUS
    )
    assert workspace._load_layout(root).status == workspace.FROZEN_STATUS


def test_the_published_bundle_is_the_six_artifacts_and_its_own_freeze_record(raw_cli):
    root, _ = raw_cli
    record = _freeze_record(root)

    assert set(record["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)
    published = _published_artifacts(root)
    assert len(published) == len(GENERATED_ARTIFACT_NAMES)
    # Every published file is the content-addressed file of the artifact the record names, under the
    # hash the record recorded -- the bundle indexes itself.
    expected_names = {
        f"{name}-{digest.split(':', 1)[1]}.json"
        for name, digest in record["content_hashes"].items()
    }
    assert set(published) == expected_names
    assert record["actor"] == ACTOR
    assert record["freeze_operation"]["operation_type"] == frozen_bundle.FREEZE_OPERATION_TYPE
    assert record["freeze_operation"]["actor"] == record["actor"]
    assert record["freeze_operation"]["occurred_at"] == record["frozen_at"]


def test_every_consequential_step_and_only_those_entered_the_audit_trail(raw_cli):
    """`scope show` and the unconfirmed `plan review` are reads; the other six steps are the ones
    the roadmap requires to be attributable."""
    root, _ = raw_cli

    assert tuple(_audit_event_types(root)) == EXPECTED_AUDIT_SEQUENCE
    assert {event["actor"] for event in _audit_events(root)} == {ACTOR}


def test_the_workspace_validates_clean_through_the_cli_after_the_freeze(raw_cli):
    root, _ = raw_cli
    before = _fingerprint(root)

    code, payload = _run_cli(["workspace", "validate", "--workspace", str(root)])

    assert code == cli_main.EXIT_SUCCESS, payload
    assert payload["issues"] == []
    assert _fingerprint(root) == before


def test_repeating_the_final_freeze_through_the_cli_is_an_idempotent_success(raw_cli):
    """The end of the flow is re-runnable: a script that runs `plan freeze --confirm` twice must not
    see a failure the second time, and must not republish anything either (Task 20)."""
    root, _ = raw_cli
    before = _fingerprint(root)

    code, payload = _run_cli(
        ["plan", "freeze", "--workspace", str(root), "--actor", "assessor-2", "--confirm"]
    )

    assert code == cli_main.EXIT_SUCCESS, payload
    assert payload["data"]["idempotent"] is True
    assert payload["data"]["freeze"]["actor"] == ACTOR
    assert _fingerprint(root) == before


def test_a_frozen_workspace_refuses_to_be_rebuilt_through_the_cli(raw_cli):
    root, _ = raw_cli
    before = _fingerprint(root)

    code, payload = _run_cli(
        ["plan", "build", "--workspace", str(root), "--actor", ACTOR, "--detected-at", DETECTED_AT]
    )

    assert code == cli_main.EXIT_ISSUE
    assert _codes(payload) == ["workspace-frozen"]
    assert _fingerprint(root) == before


# --------------------------------------------------------------------------
# Raw mode: (1) == (2), CLI/service parity -- the groundwork M2Dc's parity suite builds on.
# --------------------------------------------------------------------------


def test_the_source_docs_dir_round_trips_the_documents_it_was_written_from(
    source_docs_dir, epb_source_docs
):
    """The precondition the parity claim rests on: the CLI's file-borne `source_docs` and the
    service flow's in-memory ones are the same documents, so a byte-identity result below is about
    the two flows rather than about a lossy YAML round trip."""
    loaded = {
        source_path: yaml.safe_load((source_docs_dir / source_path).read_text(encoding="utf-8"))
        for source_path in epb_source_docs
    }

    assert loaded == epb_source_docs
    index = json.loads(
        (source_docs_dir / intake_commands.SOURCE_DOCS_INDEX_NAME).read_text(encoding="utf-8")
    )
    assert set(index) == set(epb_source_docs)


def test_the_cli_and_service_flows_publish_byte_identical_frozen_artifacts(raw_cli, raw_service):
    """CLI/service parity, stated at the strongest available level: same filenames, same bytes."""
    cli_root, _ = raw_cli
    service_root, _ = raw_service

    assert _published_artifacts(cli_root) == _published_artifacts(service_root)


def test_the_two_flows_freeze_records_agree_on_content_and_differ_only_in_identity(
    raw_cli, raw_service
):
    cli_record = _freeze_record(raw_cli[0])
    service_record = _freeze_record(raw_service[0])

    assert cli_record["content_hashes"] == service_record["content_hashes"]
    assert cli_record["profile_id"] == service_record["profile_id"]
    assert cli_record["actor"] == service_record["actor"] == ACTOR
    # Two genuinely separate runs, not one workspace inspected twice: every minted identity differs.
    assert cli_record["freeze_id"] != service_record["freeze_id"]
    assert cli_record["review_id"] != service_record["review_id"]
    assert (
        cli_record["freeze_operation"]["operation_id"]
        != service_record["freeze_operation"]["operation_id"]
    )


def test_the_two_flows_agree_step_by_step_on_everything_but_minted_identity(raw_cli, raw_service):
    """Parity is not only about the end state: the read-only `scope show` payloads are equal
    outright, and each mutating step's substantive data agrees."""
    _, cli = raw_cli
    _, service = raw_service

    assert cli["scope show"] == service["scope show"]
    for field in ("profile_id", "object", "path", "content_hash"):
        assert (
            cli["intake import-profile"]["data"][field]
            == (service["intake import-profile"]["data"][field])
        ), field
    for field in ("mode", "profile_id", "reference_id", "detected_at", "artifacts"):
        assert cli["plan build"]["data"][field] == service["plan build"]["data"][field], field
    assert cli["plan review"]["data"] == service["plan review"]["data"]
    assert (
        cli["plan review --confirm"]["data"]["review"]["content_hashes"]
        == (service["plan review --confirm"]["data"]["review"]["content_hashes"])
    )
    assert (
        cli["plan freeze --confirm"]["data"]["freeze"]["content_hashes"]
        == (service["plan freeze --confirm"]["data"]["freeze"]["content_hashes"])
    )


def test_both_flows_record_the_same_audit_sequence(raw_cli, raw_service):
    assert _audit_event_types(raw_cli[0]) == _audit_event_types(raw_service[0])
    assert tuple(_audit_event_types(raw_service[0])) == EXPECTED_AUDIT_SEQUENCE


# --------------------------------------------------------------------------
# Raw mode: (1) == (3), the workbench publishes exactly what the deterministic core computes.
# --------------------------------------------------------------------------


def test_the_cli_flow_publishes_exactly_what_the_deterministic_core_builds(
    raw_cli, core_artifacts, tmp_path
):
    """The claim M2Da rests on: no new assessment logic. The published bundle is byte-for-byte the
    output of `build_assessment_package_from_profile` plus the three renderers, over equivalent
    inputs at the same `detected_at` -- the workbench persisted it, and changed nothing."""
    root, _ = raw_cli

    assert _published_artifacts(root) == _published_bytes_for(tmp_path, core_artifacts)


def test_the_service_flow_publishes_exactly_what_the_deterministic_core_builds(
    raw_service, core_artifacts, tmp_path
):
    root, _ = raw_service

    assert _published_artifacts(root) == _published_bytes_for(tmp_path, core_artifacts)


def test_the_published_plan_carries_the_attribution_the_flow_supplied(raw_cli, core_artifacts):
    """`finding_attribution` reached the core through the CLI: every finding in the published plan
    is attributed to the named assessor at the one instant the build captured."""
    root, _ = raw_cli
    record = _freeze_record(root)
    digest = record["content_hashes"]["assessment_plan"].split(":", 1)[1]
    published_plan = storage.read_content_addressed_object(
        _frozen_dir(root) / f"assessment_plan-{digest}.json"
    )

    assert published_plan == core_artifacts["assessment_plan"]
    for finding in published_plan["assessability_findings"]:
        assert finding["detected_by"] == ACTOR
        assert finding["detected_at"] == DETECTED_AT


# --------------------------------------------------------------------------
# Materialized mode: an ARXML-dependent, architecture-scope profile, entirely through the CLI.
# --------------------------------------------------------------------------


def test_the_materialized_cli_flow_completes_without_resolving_any_arxml(materialized_cli):
    """The payoff of the plan's round-2/round-5 decision.

    Reaching this assertion at all is the proof: the whole flow ran with `materialize_payload`,
    `build_developer_package` and `build_assessment_package_from_profile` replaced by functions that
    raise (see the `materialized_cli` fixture), and no CLI verb offers a way to name a resolver
    implementation in the first place (asserted in `test_cli_plan.py`/`test_cli_intake.py`).
    """
    root, payloads = materialized_cli

    assert tuple(payloads) == FLOW_STEPS
    assert payloads["plan build"]["data"]["mode"] == intake_service.MATERIALIZED_MODE
    assert payloads["plan freeze --confirm"]["data"]["idempotent"] is False
    assert workspace._load_layout(root).status == workspace.FROZEN_STATUS
    assert set(_freeze_record(root)["content_hashes"]) == set(GENERATED_ARTIFACT_NAMES)


def test_the_materialized_flow_is_an_architecture_scope_assessment(materialized_cli):
    """M3's primary scenario in shape: the scope really is the ARXML-derived architecture layer, not
    a degenerate empty one that would make the ARXML-independence claim vacuous."""
    _, payloads = materialized_cli
    scope = payloads["scope show"]["data"]["scope"]

    assert scope["layers_in_scope"] == ["architecture"]
    assert scope["per_layer_operations"]["architecture"]
    assert scope["applicable_criteria"]


def test_the_materialized_flow_publishes_the_committed_package_unchanged(materialized_cli):
    """The imported reference-input package is carried through verbatim -- the mode's whole premise
    is that it was built elsewhere, and rebuilding it is what the mode exists to avoid."""
    root, _ = materialized_cli
    record = _freeze_record(root)

    for name, fixture_path in (
        ("reference_input_manifest", _MATERIALIZED_MANIFEST_PATH),
        ("reference_input_payload", _MATERIALIZED_PAYLOAD_PATH),
    ):
        digest = record["content_hashes"][name].split(":", 1)[1]
        published = storage.read_content_addressed_object(
            _frozen_dir(root) / f"{name}-{digest}.json"
        )
        assert published == yaml.safe_load(fixture_path.read_text(encoding="utf-8"))


def test_the_materialized_plan_carries_real_findings_attributed_through_the_cli(materialized_cli):
    """The one committed profile whose plan actually has assessability findings, so the attribution
    derivation is exercised end-to-end rather than over an empty set."""
    root, _ = materialized_cli
    record = _freeze_record(root)
    digest = record["content_hashes"]["assessment_plan"].split(":", 1)[1]
    plan = storage.read_content_addressed_object(
        _frozen_dir(root) / f"assessment_plan-{digest}.json"
    )

    findings = plan["assessability_findings"]
    assert findings, "incomplete-profile is expected to produce assessability findings"
    assert {finding["detected_by"] for finding in findings} == {ACTOR}
    assert {finding["detected_at"] for finding in findings} == {DETECTED_AT}
    # Every finding id is its own draft key -- reference-neutral by construction, no id map anywhere.
    assert len({finding["id"] for finding in findings}) == len(findings)
    assert plan["test_cases"]


def test_the_materialized_flow_records_the_same_audit_sequence_as_the_raw_one(materialized_cli):
    """Two different intake modes, one lifecycle: the audit trail does not depend on how the
    reference material arrived."""
    root, _ = materialized_cli

    assert tuple(_audit_event_types(root)) == EXPECTED_AUDIT_SEQUENCE
