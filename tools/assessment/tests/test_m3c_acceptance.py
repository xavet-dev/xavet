"""M3C's exit condition driven end to end through the CLI against the committed EPB reference.

The documented sequence, over the `architecture-only` profile:

```text
workspace init -> intake import-profile -> intake import-reference -> plan build -> plan review
  -> plan freeze --confirm
session init -> add-participant x2 -> declare xN -> open --confirm
  -> evidence-add -> input-checkpoint-start -> input-fact xN -> input-checkpoint-close
per trial, one for each of the plan's four test cases:
  trial-start -> evidence-add x2 -> trial-action xN -> trial-close --confirm
  -> arxml validate -> session compare         (the two `normal` cases; a `mutation` case owes none)
  -> checkpoint, one per control point
gate-record x6 -> close --confirm -> report -> report --publish --confirm
```

**All four cases are attempted and every selected fact is answered `exact`**, because D1.2 is in all
four and is `Met` only when each of them is `Pass`. Nothing is patched and no plan artifact is cut
down. The two sessions below share their first half by being byte copies of one root.

The exit condition of M3C, and where each sentence is asserted:

1. *"an identified operator can complete the slice using only the developer's frozen instructions
   and XAVET's generated test sheet"* -- the sequence itself, whose instructions, actions and control
   points are read from the bound plan;
   `test_an_identified_operator_completes_the_slice_from_the_plans_own_test_sheet`.
2. *"a known-good artifact bundle passes and seeded candidate defects produce the expected
   criterion-linked findings"* -- the `known_good` and `seeded_defect` sessions, and
   `test_each_seeded_fixture_maps_to_the_criterion_its_test_case_lists` over the synthetic family.
3. *"the report resolves every verdict to the participant, test, evidence, deterministic check,
   criterion, and applicable gate"* --
   `test_the_published_report_resolves_the_verdict_to_everything_it_rests_on`.

Whether the official schema ran is the environment's answer: `arxml validate` is run as the operator
runs it, and what is expected of the evidence strength is read from the record it wrote.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

from tools.assessment import catalog_loader, finding_mapping
from tools.assessment.compare import oracle
from tools.assessment.tests import (
    _epb_candidate,
    _epb_selection,
    _workbench_fixtures,
)
from tools.assessment.tests._oracle_inputs import SEEDED_EXPECTATIONS, _run_seeded
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    session_manifest,
    storage,
)
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import validate_tree

SETUP_ACTOR = "assessor@example.test"
OPERATOR_ACTOR = "alex.operator@example.test"
PUBLISHER = "lead.assessor@example.test"
PERFORMER = "op-1"
REVIEWER = "rev-1"
USE_CASE = "uc-arch-edit"
CRITERION = "D1.2"
GATES = ("G0", "G1", "G2", "G3", "G4", "G5")
DOCUMENT_NAME = "assessment-report.json"
MARKDOWN_NAME = "assessment-report.md"

#: The control point that is about the exported document, by the plan's own text. Its outcome is an
#: `artifact-correctness` claim, the one the comparator may contradict.
ARTIFACT_POINT = "artifact exported"
INPUT_POINT = "input checkpoint recorded"

#: The developer's materialized reference-input package for the profile: the committed one
#: `test_reference_input_builder_epb.py` holds to what the builder makes of `reference/epb`. The
#: profile's facts are ARXML elements, and `--source-docs-dir` cannot name those
#: (`plan_commands.py`, property 5).
PACKAGE = {
    f"reference_{part}": _epb_selection.ASSESSMENT_DIR
    / f"fixtures/reference-input/architecture-only.{part}.yaml"
    for part in ("manifest", "payload")
}

#: The issue codes that M3C adds.
PLAN_ISSUE_CODES = (
    "comparison-trial-unknown",
    "comparison-not-planned",
    "comparison-not-supported",
    "comparison-contract-drift",
    "comparison-input-unreadable",
    "comparison-unverified-candidate",
    "comparison-refused",
    "comparison-already-recorded",
    "comparison-unknown",
    "checkpoint-contradicts-comparison",
    "checkpoint-contradicted",
    "comparison-missing",
    "report-session-not-closed",
    "report-already-published",
    "report-publish-conflict",
    "report-invalid",
    "comparison-record-invalid",
    "report-record-invalid",
)


# --------------------------------------------------------------------------
# The command line
# --------------------------------------------------------------------------


def _run(*argv) -> tuple[int, dict]:
    """One CLI command with `--format json`: its exit code and the payload a caller would parse."""
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        exit_code = cli_main.main([*map(str, argv), "--format", "json"])
    return exit_code, json.loads(stream.getvalue())


def _ok(*argv) -> dict:
    exit_code, payload = _run(*argv)
    assert exit_code == cli_main.EXIT_SUCCESS, (argv, json.dumps(payload["issues"], indent=2))
    assert payload["issues"] == [], argv
    return payload["data"]


def _options(**named) -> list[str]:
    """`named` as command-line options: `True` is a flag, a list repeats its option."""
    argv: list[str] = []
    for name, value in named.items():
        option = "--" + name.replace("_", "-")
        if value is True:
            argv.append(option)
        else:
            for entry in value if isinstance(value, (list, tuple)) else (value,):
                argv += [option, str(entry)]
    return argv


def _session(root: Path, verb: str, **named) -> list[str]:
    return ["session", verb, "-w", str(root), *_options(**named)]


def _codes(payload: dict) -> list[str]:
    return [issue["code"] for issue in payload["issues"]]


def _fingerprint(root: Path) -> dict:
    """Every path under `root`, directories included, with the bytes of every file."""
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def _refused(root: Path, code: str, *argv) -> dict:
    """Run a command `root`'s session must refuse with `code`, writing nothing."""
    before = _fingerprint(root)
    exit_code, payload = _run(*argv)
    assert exit_code == cli_main.EXIT_ISSUE, (argv, payload["issues"])
    assert code in _codes(payload), (argv, payload["issues"])
    assert _fingerprint(root) == before, argv
    return payload


def _bound(root: Path, name: str) -> dict:
    return bound_plan.read_bound_artifact(session_manifest._load_layout(root), name)


# --------------------------------------------------------------------------
# The documented sequence
# --------------------------------------------------------------------------


def _freeze_plan(root: Path, profile: str, **package) -> None:
    """`workspace init` to `plan freeze`. `package` is how the reference facts are handed over:
    `source_docs_dir`, or `reference_manifest` with `reference_payload`."""

    def run(group, verb, **named):
        _ok(group, verb, "-w", root, *_options(actor=SETUP_ACTOR, **named))

    run("workspace", "init")
    run("intake", "import-profile", profile=_epb_selection.SUT_PROFILES_DIR / f"{profile}.yaml")
    run(
        "intake",
        "import-reference",
        fact_manifest=_epb_selection.MANIFEST_PATH,
        rpc=_epb_selection.RPC_PATH,
        **package,
    )
    run("plan", "build")
    run("plan", "review", confirm=True)
    run("plan", "freeze", confirm=True)


def _open_session(root: Path, workspace_root: Path, supplied: Path) -> None:
    def run(verb, **named):
        return _ok(*_session(root, verb, actor=SETUP_ACTOR, **named))

    run("init", from_frozen=workspace_root)
    for participant_id, name, role in (
        (PERFORMER, "Alex Operator", "operator"),
        (REVIEWER, "Robin Reviewer", "reviewer"),
    ):
        run(
            "add-participant",
            id=participant_id,
            name=name,
            organization="Independent Assessors Ltd",
            role=role,
            independent_of_vendor=True,
            relationship_to_sut="none",
        )
    baseline = supplied / "configuration-baseline.json"
    baseline.write_text('{"toolchain": "epb-fixture"}', encoding="utf-8")
    run("declare", kind="configuration-baseline", file=baseline)
    for ref in bound_plan.required_instruction_refs(session_manifest._load_layout(root)):
        instructions = supplied / Path(ref).name
        instructions.write_text(f"# the developer's {ref}\n", encoding="utf-8")
        run("declare", kind="developer-instructions", ref=ref, file=instructions)
    run("open", confirm=True)


def _record(root: Path, verb: str, **named) -> dict:
    """A recording verb that takes both participants, run by the operator."""
    return _ok(
        *_session(
            root,
            verb,
            performed_by=PERFORMER,
            recorded_by=REVIEWER,
            actor=OPERATOR_ACTOR,
            **named,
        )
    )


def _collect(root: Path, supplied: Path, name: str, text: str, **named) -> str:
    """One evidence file the operator authored, taken in: its intake id."""
    path = supplied / name
    path.write_text(text, encoding="utf-8")
    return _ok(
        *_session(
            root,
            "evidence-add",
            file=path,
            source="operator",
            collected_by=PERFORMER,
            actor=OPERATOR_ACTOR,
            **named,
        )
    )["intake_id"]


def _answer_every_fact(root: Path, supplied: Path) -> str:
    """The input checkpoint, with every fact the bound manifest selects read back `exact`."""
    inspection = _collect(
        root,
        supplied,
        "input-inspection.md",
        "# input checkpoint\n\nEach selected fact was read back in the model browser.\n",
        kind="report",
    )
    _ok(*_session(root, "input-checkpoint-start", performed_by=PERFORMER, actor=OPERATOR_ACTOR))
    for fact in _bound(root, "reference_input_manifest")["selected_facts"]:
        _ok(
            *_session(
                root,
                "input-fact",
                canonical_id=fact["canonical_id"],
                state="exact",
                expected_sut_id="/SUT/" + fact["canonical_id"].replace(":", "/"),
                inspection_method="read back in the SUT's model browser",
                evidence=inspection,
                recorded_by=PERFORMER,
                actor=OPERATOR_ACTOR,
            )
        )
    _ok(*_session(root, "input-checkpoint-close", actor=OPERATOR_ACTOR))
    return inspection


class Trial(NamedTuple):
    """One closed attempt at one test case, and the evidence the operator took during it."""

    id: str
    case: dict
    observation: str
    log: str


def _attempt(root: Path, supplied: Path, case: dict) -> Trial:
    """`trial-start` to `trial-close`, the actions being the ones the test case prescribes."""
    trial_id = _ok(
        *_session(
            root,
            "trial-start",
            test_case=case["id"],
            performed_by=PERFORMER,
            actor=OPERATOR_ACTOR,
        )
    )["trial_id"]
    observation = _collect(
        root,
        supplied,
        f"{trial_id}-observation.md",
        f"# what the operator saw\n\n{case['title']}\n",
        kind="report",
        trial=trial_id,
    )
    log = _collect(
        root,
        supplied,
        f"{trial_id}-execution.log",
        "\n".join(case["operator_actions"]) + "\nexit 0, model services unavailable\n",
        kind="log",
        completeness="complete",
        trial=trial_id,
    )
    for action in case["operator_actions"]:
        _ok(
            *_session(
                root,
                "trial-action",
                trial=trial_id,
                action=action,
                response="completed as the instructions state",
                performed_by=PERFORMER,
                evidence=log,
                actor=OPERATOR_ACTOR,
            )
        )
    _ok(
        *_session(
            root,
            "trial-close",
            trial=trial_id,
            final_state="every step of the instructions was carried out",
            performed_by=PERFORMER,
            reviewed_by=REVIEWER,
            execution_independent=True,
            actor=OPERATOR_ACTOR,
            confirm=True,
        )
    )
    return Trial(trial_id, case, observation, log)


class Export(NamedTuple):
    """The documents of one comparison, under `session compare`'s own option names."""

    candidate: Path
    validation_record: Path
    identity_map: Path
    contract: Path


def _export(directory: Path, document: bytes) -> Export:
    """What the SUT exported, with the record `arxml validate` makes of it on this machine."""
    directory.mkdir(parents=True)
    candidate = directory / "export.arxml"
    candidate.write_bytes(document)
    record = directory / "export.record.yaml"
    here = os.getcwd()
    # A record names its documents relative to the directory the verb is run from.
    os.chdir(directory)
    try:
        _run("arxml", "validate", "--file", candidate.name, "--out-record", record.name)
    finally:
        os.chdir(here)
    assert record.is_file()
    return Export(candidate, record, _epb_candidate.IDENTITY_MAP_PATH, _epb_candidate.CONTRACT_PATH)


def _validation_outcome(export: Export) -> str:
    (document,) = _epb_selection.load_yaml(export.validation_record)["documents"].values()
    return document["outcome"]


def _compare_argv(root: Path, trial_id: str, export: Export, **named) -> list[str]:
    options = {
        "trial": trial_id,
        **export._asdict(),
        "performed_by": PERFORMER,
        "recorded_by": REVIEWER,
        "actor": OPERATOR_ACTOR,
        **named,
    }
    return _session(root, "compare", **options)


def _checkpoint_argv(root: Path, trial: Trial, point: str, status: str, **named) -> list[str]:
    """One control point answered with the evidence that can govern its claim."""
    if point == ARTIFACT_POINT:
        claim = {"claim_type": "artifact-correctness"}
    elif point == INPUT_POINT:
        claim = {"claim_type": "state", "evidence": trial.observation}
    else:
        claim = {"claim_type": "operation-executed", "evidence": trial.log}
    return _session(
        root,
        "checkpoint",
        trial=trial.id,
        control_point=trial.case["control_points"].index(point),
        status=status,
        performed_by=PERFORMER,
        recorded_by=REVIEWER,
        actor=OPERATOR_ACTOR,
        **{**claim, **named},
    )


def _about(comparison: dict) -> dict:
    """The options that rest a checkpoint on `comparison`: its result, about its candidate."""
    return {
        "evidence": comparison["evidence_refs"]["result"],
        "subject_artifact_digest": "sha256:" + comparison["inputs"]["candidate"],
    }


def _answer_points(root: Path, trial: Trial, **artifact) -> dict[str, str]:
    """Every control point `Pass`, the artifact's on `artifact`: `{control point: its record}`."""
    return {
        point: _ok(
            *_checkpoint_argv(
                root, trial, point, "Pass", **(artifact if point == ARTIFACT_POINT else {})
            )
        )["checkpoint_record_id"]
        for point in trial.case["control_points"]
    }


def _record_gates(root: Path, inspection: str, checkpoints) -> dict[str, str]:
    return {
        gate_id: _record(
            root,
            "gate-record",
            gate=gate_id,
            not_triggered=True,
            scope=[f"{USE_CASE}/architecture/{operation}" for operation in ("create", "edit")],
            reason="checked over both operations; the condition was not met",
            evidence=inspection,
            checkpoint=checkpoints,
        )["gate_record_id"]
        for gate_id in GATES
    }


# --------------------------------------------------------------------------
# The sessions
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def source_docs_dir(tmp_path_factory, epb_source_docs) -> Path:
    """The `--source-docs-dir` tree of the committed EPB reference."""
    directory = tmp_path_factory.mktemp("m3c-source-docs")
    for source_path, document in epb_source_docs.items():
        target = directory / source_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    (directory / intake_commands.SOURCE_DOCS_INDEX_NAME).write_text(
        json.dumps({name: name for name in epb_source_docs}), encoding="utf-8"
    )
    return directory


class Prepared(NamedTuple):
    """An open session whose inputs are confirmed and whose four trials are closed, with the two
    `mutation` ones answered. What is left is what depends on the `normal` exports."""

    root: Path
    inspection: str
    trials: tuple[Trial, ...]
    checkpoints: dict[str, dict[str, str]]

    @property
    def normal(self) -> tuple[Trial, ...]:
        return tuple(trial for trial in self.trials if trial.case["input_class"] == "normal")


@pytest.fixture(scope="module")
def prepared(tmp_path_factory) -> Prepared:
    base = tmp_path_factory.mktemp("m3c-acceptance")
    supplied = base / "supplied"
    supplied.mkdir()
    _freeze_plan(base / "workspace", "architecture-only", **PACKAGE)
    root = base / "session"
    _open_session(root, base / "workspace", supplied)
    inspection = _answer_every_fact(root, supplied)
    trials = tuple(
        _attempt(root, supplied, case) for case in _bound(root, "assessment_plan")["test_cases"]
    )
    checkpoints = {
        trial.id: _answer_points(root, trial)
        for trial in trials
        if trial.case["input_class"] == "mutation"
    }
    return Prepared(root, inspection, trials, checkpoints)


class Assessed(NamedTuple):
    """One session taken to publication, and what was seen on the way. `open` is a copy of it made
    just before `close`, `closed` one made just before publication."""

    root: Path
    open: Path
    closed: Path
    exports: dict[str, Export]
    comparisons: dict[str, dict]
    checkpoints: dict[str, dict[str, str]]
    gate_records: dict[str, str]
    verdicts: dict
    published: dict

    def criterion(self, criterion_id: str) -> dict:
        (row,) = [row for row in self.verdicts["criteria"] if row["criterion_id"] == criterion_id]
        return row

    @property
    def document(self) -> dict:
        return json.loads((self.root / "report" / DOCUMENT_NAME).read_bytes())

    @property
    def markdown(self) -> str:
        return (self.root / "report" / MARKDOWN_NAME).read_text(encoding="utf-8")


def _assess(prepared: Prepared, base: Path, documents, answer) -> Assessed:
    """The rest of the sequence over a copy of `prepared`: each `normal` trial's export compared,
    its control points answered by `answer`, the gates, the close, and the publication."""
    root = Path(shutil.copytree(prepared.root, base / "session"))
    exports, comparisons = {}, {}
    checkpoints = dict(prepared.checkpoints)
    for trial, document in zip(prepared.normal, documents):
        exports[trial.id] = _export(base / "exports" / trial.id, document)
        comparisons[trial.id] = _ok(*_compare_argv(root, trial.id, exports[trial.id]))
        checkpoints[trial.id] = answer(root, trial, comparisons[trial.id])
    gate_records = _record_gates(
        root,
        prepared.inspection,
        [record_id for points in checkpoints.values() for record_id in points.values()],
    )
    before_close = Path(shutil.copytree(root, base / "open"))
    _refused(root, "confirmation-required", *_session(root, "close", actor=OPERATOR_ACTOR))
    _ok(*_session(root, "close", actor=OPERATOR_ACTOR, confirm=True))
    before_publication = Path(shutil.copytree(root, base / "closed"))
    verdicts = _ok(*_session(root, "verdicts"))
    _refused(
        root, "confirmation-required", *_session(root, "report", publish=True, actor=PUBLISHER)
    )
    published = _ok(*_session(root, "report", publish=True, confirm=True, actor=PUBLISHER))
    return Assessed(
        root,
        before_close,
        before_publication,
        exports,
        comparisons,
        checkpoints,
        gate_records,
        verdicts,
        published,
    )


@pytest.fixture(scope="module")
def known_good(prepared, tmp_path_factory) -> Assessed:
    """Both `normal` trials exported the known-good document."""

    def answer(root, trial, comparison):
        return _answer_points(root, trial, **_about(comparison))

    document = _epb_candidate.export_bytes()
    return _assess(prepared, tmp_path_factory.mktemp("known-good"), [document] * 2, answer)


@pytest.fixture(scope="module")
def seeded_defect(prepared, tmp_path_factory) -> Assessed:
    """Each `normal` trial exported one of the two mutants. Its `Pass` is attempted, refused, and
    recorded `Fail`."""

    def answer(root, trial, comparison):
        about = _about(comparison)
        _refused(
            root,
            "checkpoint-contradicts-comparison",
            *_checkpoint_argv(root, trial, ARTIFACT_POINT, "Pass", **about),
        )
        return {
            point: _ok(
                *_checkpoint_argv(
                    root,
                    trial,
                    point,
                    "Fail" if point == ARTIFACT_POINT else "Pass",
                    **(about if point == ARTIFACT_POINT else {}),
                )
            )["checkpoint_record_id"]
            for point in trial.case["control_points"]
        }

    documents = [mutant.document for mutant in _epb_candidate.mutants()]
    return _assess(prepared, tmp_path_factory.mktemp("seeded-defect"), documents, answer)


# --------------------------------------------------------------------------
# 1. An identified operator, the frozen instructions, the generated test sheet
# --------------------------------------------------------------------------


def test_an_identified_operator_completes_the_slice_from_the_plans_own_test_sheet(
    prepared, known_good
):
    document = known_good.document
    cases = _bound(known_good.root, "assessment_plan")["test_cases"]
    assert [case["input_class"] for case in cases] == ["mutation", "normal"] * 2
    assert document["plan"]["test_cases"] == cases

    # Each attempt followed the actions its test case prescribes, under the instructions it names.
    attempted = {trial["test_case_ref"]: trial for trial in document["trials"]}
    assert len(document["trials"]) == len(attempted) == len(cases)
    declared = {entry.get("ref") for entry in document["declarations"]}
    for case in cases:
        trial = attempted[case["id"]]
        assert trial["status"] == "closed" and trial["deviations"] == []
        assert [action["action"] for action in trial["actions"]] == case["operator_actions"]
        assert {action["performed_by"] for action in trial["actions"]} == {PERFORMER}
        assert case["developer_instructions_ref"] in declared

    # And every fact the frozen manifest selects was found in the SUT.
    selected = _bound(known_good.root, "reference_input_manifest")["selected_facts"]
    consequences = document["input_checkpoint"]["consequences"]
    assert set(consequences["exact"]) == {fact["canonical_id"] for fact in selected}
    assert document["procedural_findings"] == []


def test_the_audit_trail_names_who_ran_each_step(known_good):
    events = audit.read_audit_log(known_good.root)
    assert events.ok, events.to_json()
    facts = len(_bound(known_good.root, "reference_input_manifest")["selected_facts"])
    types = [event["event_type"] for event in events.data]
    opened = types.index("session-opened")
    assert {event["actor"] for event in events.data[: opened + 1]} == {SETUP_ACTOR}
    assert {event["actor"] for event in events.data[opened + 1 : -1]} == {OPERATOR_ACTOR}
    assert (types[-1], events.data[-1]["actor"]) == ("report-published", PUBLISHER)

    tail = ["comparison-recorded", *["checkpoint-recorded"] * 3] * 2
    tail += [*["gate-recorded"] * len(GATES), "session-closed", "report-published"]
    assert types[-len(tail) :] == tail
    assert types.count("input-fact-recorded") == facts
    assert types.count("trial-closed") == 4


# --------------------------------------------------------------------------
# 2. The known-good
# --------------------------------------------------------------------------


def _findings(comparison: dict) -> list[tuple[str, dict]]:
    return [(entry["kind"], entry["finding"]) for entry in comparison["mapped"]["findings"]]


def test_the_known_good_compares_clean_but_for_the_schema_verdict(prepared, known_good):
    for trial in prepared.normal:
        comparison = known_good.comparisons[trial.id]
        outcome = _validation_outcome(known_good.exports[trial.id])
        assert outcome in ("blocked", "valid")
        assert comparison["mapped"]["issues"] == []
        assert comparison["mapped"]["artifact_findings"] == {}
        assert comparison["mapped"]["validation_blocked"] is (outcome == "blocked")
        findings = _findings(comparison)
        assert [kind for kind, _ in findings] == (
            ["validation-not-clean"] if outcome == "blocked" else []
        )
        assert all(finding["criterion_refs"] == [CRITERION] for _, finding in findings)


def test_the_known_good_is_met_on_everything_that_was_recorded(prepared, known_good):
    blocked = "blocked" in {_validation_outcome(export) for export in known_good.exports.values()}
    row = known_good.criterion(CRITERION)
    assert (row["status"], row["verdict"]) == ("assessed", "Met")
    # `Documented` where a validator ran here too: the session took its record and did not run it.
    assert row["evidence_strength"] == "Documented"
    assert {reason["code"] for reason in row["reasons"]} == {
        "test-cases-passed",
        *(["validation-blocked", "schema-unchecked"] if blocked else ["validation-supplied"]),
    }

    expected = set()
    for trial in prepared.trials:
        expected |= {trial.id, trial.case["id"], trial.log, trial.observation}
        expected |= set(known_good.checkpoints[trial.id].values())
    for comparison in known_good.comparisons.values():
        expected |= {comparison["comparison_id"], *comparison["evidence_refs"].values()}
    assert set(row["basis"]) == expected
    assert len(row["basis"]) == len(expected)


def _table_and_plan(assessed: Assessed) -> tuple[dict[str, set[str]], set[str], set[str]]:
    """The criterion ids by status, those a bound test case cites, and those none does."""
    by_status: dict[str, set[str]] = {}
    for row in assessed.verdicts["criteria"]:
        by_status.setdefault(row["status"], set()).add(row["criterion_id"])
    cited = {
        criterion
        for case in _bound(assessed.root, "assessment_plan")["test_cases"]
        for criterion in case["criteria"]
    }
    catalog = {row["id"] for row in catalog_loader.load_criteria()["criteria"]}
    assert (len(cited), len(catalog - cited)) == (32, 7)
    return by_status, cited, catalog - cited


@pytest.mark.parametrize("which", ["known_good", "seeded_defect"])
def test_the_criterion_table_is_the_one_the_plan_specifies(which, request):
    """1 `assessed`, 31 `not-assessed`, 7 `not-applicable`."""
    assessed = request.getfixturevalue(which)
    by_status, cited, uncited = _table_and_plan(assessed)
    assert by_status == {
        "assessed": {CRITERION},
        "not-assessed": cited - {CRITERION},
        "not-applicable": uncited,
    }
    assert {status: len(ids) for status, ids in by_status.items()} == {
        "assessed": 1,
        "not-assessed": 31,
        "not-applicable": 7,
    }
    for row in assessed.verdicts["criteria"]:
        if row["status"] == "not-assessed":
            assert row["verdict"] is None
            assert "no-rule-reaches-criterion" in {entry["code"] for entry in row["reasons"]}


def test_no_gate_fired_and_every_gate_was_recorded(known_good):
    envelope = known_good.verdicts["envelope"]
    assert (envelope["value"], envelope["cap"], envelope["reasons"]) == ("no-gate-effect", None, [])
    assert set(envelope["basis"]) == set(known_good.gate_records.values())
    assert {gate["gate_id"]: gate["basis"] for gate in known_good.verdicts["gates"]} == {
        gate_id: [record_id] for gate_id, record_id in known_good.gate_records.items()
    }
    assert not any(gate["triggered"] for gate in known_good.verdicts["gates"])


# --------------------------------------------------------------------------
# 3. The report
# --------------------------------------------------------------------------


@pytest.mark.parametrize("which", ["known_good", "seeded_defect"])
def test_the_published_report_is_valid_and_the_session_validates(which, request):
    assessed = request.getfixturevalue(which)
    document = assessed.document
    validation = validate_tree(document, "assessment-report", source_label=DOCUMENT_NAME)
    assert validation.ok, validation.format_report()
    assert (document["status"], document["issues"]) == ("published", [])
    # `session verdicts` and the report are one derivation.
    stated = [
        {key: value for key, value in row.items() if key in assessed.verdicts["criteria"][0]}
        for row in document["criteria"]
    ]
    assert stated == assessed.verdicts["criteria"]
    record = json.loads((assessed.root / "report" / "report-record.json").read_bytes())
    assert record["published_by"] == PUBLISHER
    diagnosis = _ok(*_session(assessed.root, "validate"))
    assert diagnosis["repairs_available"] == []
    assert _ok(*_session(assessed.root, "show"))["counts"] == {
        "trials": 4,
        "evidence": 1 + 4 * 2 + 2 * 3,
        "checkpoints": 2 * 2 + 2 * 3,
        "resolutions": 0,
        "gate_records": 6,
        "comparisons": 2,
        "report": True,
    }


def test_the_published_report_resolves_the_verdict_to_everything_it_rests_on(known_good):
    """From the published document alone, and from there to the bytes the session holds."""
    document = known_good.document
    (row,) = [row for row in document["criteria"] if row["criterion_id"] == CRITERION]

    def held(section: str, key: str) -> dict[str, dict]:
        return {entry[key]: entry for entry in document[section] if entry[key] in row["basis"]}

    cases = {
        case["id"]: case for case in document["plan"]["test_cases"] if case["id"] in row["basis"]
    }
    trials = held("trials", "trial_id")
    checkpoints = held("checkpoints", "checkpoint_record_id")
    comparisons = held("comparisons", "comparison_id")
    evidence = held("evidence_index", "intake_id")
    parts = (cases, trials, checkpoints, comparisons, evidence)
    assert all(parts)
    assert sorted(entry for part in parts for entry in part) == sorted(row["basis"])

    # The participant.
    roles = {entry["id"]: entry["roles"] for entry in document["participants"]}
    for entry in (*trials.values(), *checkpoints.values(), *comparisons.values()):
        assert "operator" in roles[entry["performed_by"]]
    # The test, and the criterion it was planned for.
    assert {trial["test_case_ref"] for trial in trials.values()} == set(cases)
    assert all(CRITERION in case["criteria"] for case in cases.values())
    # The deterministic check, one per test case it applies to.
    assert {entry["test_case_ref"] for entry in comparisons.values()} == {
        case_id for case_id, comparable in document["plan"]["comparability"].items() if comparable
    }
    for entry in comparisons.values():
        case = cases[entry["test_case_ref"]]
        assert entry["capability_id"] in case["deterministic_checks"]
        assert set(entry["evidence_refs"].values()) <= set(evidence)
    # The evidence, whose bytes are still the ones the index states.
    objects = session_manifest._load_layout(known_good.root).objects
    for item in evidence.values():
        assert item["admissibility"]["admissible"] is True
        held_bytes = (known_good.root / objects[item["object"]]).read_bytes()
        assert item["hash"] == "sha256:" + _epb_candidate.sha256(held_bytes)
    # The applicable gates, each with the record that determined it.
    gates = {gate["gate_id"]: gate for gate in document["gates"]}
    records = {record["gate_record_id"] for record in document["gate_records"]}
    for case in cases.values():
        for gate_id in case["gates"]:
            assert gates[gate_id]["recorded"] is True
            assert gates[gate_id]["basis"] and set(gates[gate_id]["basis"]) <= records


def _appendix(markdown: str, letter: str) -> str:
    title = f"## Appendix {letter} "
    (heading,) = [line for line in markdown.splitlines() if line.startswith(title)]
    return markdown.split(heading, 1)[1].split("\n## ", 1)[0]


def _table_row(text: str, first_cell: str) -> str:
    (row,) = [line for line in text.splitlines() if line.startswith(f"| {first_cell} |")]
    return row


@pytest.mark.parametrize("which, verdict", [("known_good", "Met"), ("seeded_defect", "Not met")])
def test_appendix_a_resolves_the_criterion_to_the_same_ids(which, verdict, request):
    assessed = request.getfixturevalue(which)
    row = _table_row(_appendix(assessed.markdown, "A"), f"`{CRITERION}`")
    assert f"| **{verdict}** |" in row
    basis = assessed.criterion(CRITERION)["basis"]
    assert f"| {', '.join(f'`{entry}`' for entry in basis)} |" in row
    assert "(not in this report)" not in assessed.markdown


def test_a_fail_on_a_hard_gate_criterion_nobody_assessed_blocks_the_envelope(
    prepared, seeded_defect
):
    """Both gates and D1.2 leave the envelope alone. What blocks it is the two recorded `Fail`s,
    whose test cases cite hard-gate criteria that no rule of this release reaches."""
    document = seeded_defect.document
    hard = [
        row["criterion_id"]
        for row in document["criteria"]
        if row["hard_gate"] and row["status"] == "not-assessed"
    ]
    assert hard and document["envelope"]["value"] == "blocked"
    assert document["envelope"]["reasons"] == [
        {"code": "hard-gate-fail-recorded", "ref": criterion_id} for criterion_id in hard
    ]
    failed = {
        seeded_defect.checkpoints[trial.id][ARTIFACT_POINT]: trial.case["id"]
        for trial in prepared.normal
    }
    assert {
        entry["checkpoint_ref"]: entry["test_case_id"] for entry in document["unassessed_fails"]
    } == failed
    for entry in document["unassessed_fails"]:
        assert len(entry["criterion_ids"]) == 31 and CRITERION not in entry["criterion_ids"]


@pytest.mark.parametrize(
    "which, named, value",
    [
        ("known_good", "none", "no-gate-effect"),
        ("seeded_defect", f"`{CRITERION}`", "blocked"),
    ],
)
def test_the_report_names_what_was_not_met_before_the_envelope(which, named, value, request):
    markdown = request.getfixturevalue(which).markdown
    for heading in ("\n## 1. ", "\n## 8. "):
        section = markdown.split(heading, 1)[1].split("\n## ", 1)[0]
        before, envelope, _ = section.partition(f"**{value}**")
        assert envelope and f"- **Criteria Not met:** {named}\n" in before
        assert "- **Criteria Partially met:** none\n" in before
        fails = before.count("- **Fail recorded on criteria not assessed:** checkpoint `chk-")
        assert fails == (2 if which == "seeded_defect" else 0)


def test_the_report_is_byte_identical_across_renders_and_after_validate(known_good, tmp_path):
    for root in (known_good.closed, known_good.root):
        before = _fingerprint(root)
        renders = []
        for index in range(3):
            if index == 2:
                _ok(*_session(root, "validate"))
            out = tmp_path / root.name / str(index)
            _ok(*_session(root, "report", out=out))
            renders.append(_fingerprint(out))
        assert set(renders[0]) == {DOCUMENT_NAME, MARKDOWN_NAME}
        assert renders[0] == renders[1] == renders[2]
        assert _fingerprint(root) == before
    # The last root is the published one, whose render is the published bytes.
    for name, rendered in renders[0].items():
        assert rendered == (known_good.root / "report" / name).read_bytes()


# --------------------------------------------------------------------------
# 4. The seeded defect
# --------------------------------------------------------------------------


def test_each_mutant_yields_its_one_criterion_linked_finding(prepared, seeded_defect):
    mutants = _epb_candidate.mutants()
    assert len(mutants) == len(prepared.normal)
    appendix = _appendix(seeded_defect.markdown, "B")
    for trial, mutant in zip(prepared.normal, mutants):
        comparison = seeded_defect.comparisons[trial.id]
        (mismatch,) = [
            finding for kind, finding in _findings(comparison) if kind != "validation-not-clean"
        ]
        assert "field-mismatch" in [kind for kind, _ in _findings(comparison)]
        assert mismatch["criterion_refs"] == [CRITERION]
        assert mismatch["description"].startswith(mutant.expected_entity + ": ")
        assert f"`{mutant.expected_field}`" in mismatch["description"]
        assert comparison["mapped"]["artifact_findings"] == {CRITERION: [mismatch["id"]]}

        # The report's finding row, under the comparison it belongs to.
        block = appendix.split(f"**Comparison `{comparison['comparison_id']}`", 1)[1]
        row = _table_row(block.split("\n**Comparison ", 1)[0], f"`{mismatch['id']}`")
        for expected in (
            "field-mismatch",
            f"| `{CRITERION}` |",
            mutant.expected_entity,
            f"`{mutant.expected_field}`",
        ):
            assert expected in row


def test_the_seeded_defect_closes_and_is_not_met(prepared, seeded_defect):
    """`_assess` closed and published it: a failed assessment is a complete one."""
    row = seeded_defect.criterion(CRITERION)
    assert (row["status"], row["verdict"]) == ("assessed", "Not met")
    assert row["evidence_strength"] is None
    expected = set()
    for trial in prepared.normal:
        failed = seeded_defect.checkpoints[trial.id][ARTIFACT_POINT]
        (finding,) = seeded_defect.comparisons[trial.id]["mapped"]["artifact_findings"][CRITERION]
        expected |= {("checkpoint-failed", failed), ("artifact-finding", finding)}
        assert {failed, trial.id, seeded_defect.comparisons[trial.id]["comparison_id"]} <= set(
            row["basis"]
        )
    assert {(reason["code"], reason["ref"]) for reason in row["reasons"]} == expected


# --------------------------------------------------------------------------
# 5. The seeded synthetic family, at the mapping level
# --------------------------------------------------------------------------


@pytest.mark.parametrize("stem", sorted(SEEDED_EXPECTATIONS))
def test_each_seeded_fixture_maps_to_the_criterion_its_test_case_lists(stem, tmp_path):
    plan = _epb_selection.load_yaml(
        _epb_selection.ASSESSMENT_DIR / "fixtures/assessment-plan/architecture-only.yaml"
    )
    case = next(case for case in plan["test_cases"] if case["input_class"] == "normal")
    assert CRITERION in case["criteria"] and "D1.4" not in case["criteria"]

    mapped = finding_mapping.map_result(
        _run_seeded(tmp_path, stem).result,
        test_case=case,
        mapping=catalog_loader.load_finding_mapping(),
    )
    assert (mapped.issues, mapped.unattributed) == ((), ())
    kinds = [kind for kind, _, _ in SEEDED_EXPECTATIONS[stem]]
    blocked = oracle.KIND_VALIDATION_NOT_CLEAN
    assert [entry["kind"] for entry in mapped.findings] == [*kinds, blocked]
    for entry in mapped.findings:
        assert entry["finding"]["criterion_refs"] == [CRITERION]
        assert entry["finding"]["gate_refs"] == []
    # All but the blocked validation count against the artifact, so a known-good has nothing.
    against = mapped.artifact_findings.get(CRITERION, ())
    assert against == tuple(
        entry["finding"]["id"] for entry in mapped.findings if entry["kind"] != blocked
    )
    assert bool(against) is ("known-good" not in stem)


# --------------------------------------------------------------------------
# 6. The issue codes
# --------------------------------------------------------------------------


def test_every_issue_code_this_plan_adds_is_reachable_from_the_cli(
    prepared, known_good, seeded_defect, source_docs_dir, tmp_path
):
    """Each from a real command line over the sessions above, each writing nothing. The last group
    is what a session damaged by hand answers; everything before it is an operator's own mistake."""
    reached = set()

    def refuse(root: Path, code: str, *argv) -> None:
        _refused(root, code, *argv)
        reached.add(code)

    def copy(root: Path, name: str) -> Path:
        return Path(shutil.copytree(root, tmp_path / name))

    trial = prepared.normal[0]
    export = known_good.exports[trial.id]
    current = known_good.comparisons[trial.id]["comparison_id"]
    mutant = _export(tmp_path / "mutant", _epb_candidate.mutants()[0].document)

    # -- `session compare`'s refusals --------------------------------------------------------
    root = known_good.open
    refuse(root, "comparison-trial-unknown", *_compare_argv(root, "tri-" + "0" * 32, export))
    mutation = next(trial for trial in prepared.trials if trial.case["input_class"] == "mutation")
    refuse(root, "comparison-not-supported", *_compare_argv(root, mutation.id, export))
    refuse(root, "comparison-already-recorded", *_compare_argv(root, trial.id, export))
    refuse(
        root,
        "comparison-unknown",
        *_compare_argv(root, trial.id, export, supersedes="cmp-" + "0" * 32),
    )

    contract = Path(shutil.copytree(_epb_candidate.CONTRACT_DIR, tmp_path / "ref" / "contract"))
    with (contract / "fact-manifest.yaml").open("a", encoding="utf-8") as handle:
        handle.write("# edited\n")
    empty_map = tmp_path / "empty-map.yaml"
    empty_map.write_text("{}\n", encoding="utf-8")
    for code, changed in (
        ("comparison-contract-drift", {"contract": contract / export.contract.name}),
        ("comparison-input-unreadable", {"candidate": tmp_path / "absent"}),
        ("comparison-input-unreadable", {"validation_record": tmp_path / "absent"}),
        ("comparison-input-unreadable", {"identity_map": tmp_path / "absent"}),
        ("comparison-unverified-candidate", {"candidate": mutant.candidate}),
        ("comparison-refused", {"identity_map": empty_map}),
    ):
        refuse(root, code, *_compare_argv(root, trial.id, export, supersedes=current, **changed))

    # The chat-only profile's plan is the committed one whose cases the oracle does not apply to.
    supplied = tmp_path / "supplied"
    supplied.mkdir()
    _freeze_plan(tmp_path / "chat", "g0-chat-only", source_docs_dir=source_docs_dir)
    chat = tmp_path / "chat-session"
    _open_session(chat, tmp_path / "chat", supplied)
    attempt = _attempt(chat, supplied, _bound(chat, "assessment_plan")["test_cases"][0])
    refuse(chat, "comparison-not-planned", *_compare_argv(chat, attempt.id, export))

    # -- the two contradictions, and the comparison nobody made ------------------------------
    defect = seeded_defect.comparisons[trial.id]
    refuse(
        seeded_defect.open,
        "checkpoint-contradicts-comparison",
        *_checkpoint_argv(
            seeded_defect.open,
            trial,
            ARTIFACT_POINT,
            "Pass",
            supersedes=seeded_defect.checkpoints[trial.id][ARTIFACT_POINT],
            **_about(defect),
        ),
    )

    root = copy(known_good.open, "contradicted")
    _ok(*_compare_argv(root, trial.id, mutant, supersedes=current))
    close = {"actor": OPERATOR_ACTOR, "confirm": True}
    refuse(root, "checkpoint-contradicted", *_session(root, "close", **close))
    refuse(root, "checkpoint-contradicted", *_session(root, "validate"))

    root = copy(known_good.open, "uncompared")
    again = _attempt(root, supplied, trial.case)
    for point in again.case["control_points"]:
        status = "Blocked" if point == ARTIFACT_POINT else "Pass"
        _ok(*_checkpoint_argv(root, again, point, status, note="not compared yet"))
    refuse(root, "comparison-missing", *_session(root, "close", **close))

    # -- the report --------------------------------------------------------------------------
    publish = {"publish": True, "confirm": True, "actor": PUBLISHER}
    refuse(
        known_good.open,
        "report-session-not-closed",
        *_session(known_good.open, "report", **publish),
    )
    refuse(
        known_good.root,
        "report-already-published",
        *_session(known_good.root, "report", **publish),
    )

    # -- a session somebody edited -----------------------------------------------------------
    root = copy(known_good.closed, "conflict")
    (root / "report").mkdir()
    refuse(root, "report-publish-conflict", *_session(root, "report", **publish))
    refuse(root, "report-publish-conflict", *_session(root, "validate"))

    for name, text, code in (
        (MARKDOWN_NAME, "# Met\n", "report-invalid"),
        ("report-record.json", "{}", "report-record-invalid"),
    ):
        root = copy(known_good.root, code)
        (root / "report" / name).write_text(text, encoding="utf-8")
        refuse(root, code, *_session(root, "report"))
        refuse(root, code, *_session(root, "validate"))

    root = copy(known_good.closed, "record")
    name = assessment_session.comparison_object_name(current)
    record = {**_workbench_fixtures.read_session_object(root, name), "performed_by": ""}
    path = storage.write_content_addressed_object(root / "comparisons", name, record)
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][name] = f"comparisons/{path.name}"
    _workbench_fixtures.write_session_manifest(root, manifest)
    refuse(root, "comparison-record-invalid", *_session(root, "validate"))
    refuse(root, "comparison-record-invalid", *_session(root, "report", **publish))

    assert reached == set(PLAN_ISSUE_CODES)
