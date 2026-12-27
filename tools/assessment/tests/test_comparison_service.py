"""`comparison_service`: the architecture oracle run for a trial and recorded (M3C).

Over a session bound to the real EPB plan and M3C-0's known-good export. The plan is frozen once per
module; every test records into its own copy of the open session. The candidate, its validation
record and the identity map are treated as the assessed party's: what is asserted of a refusal is
its code **and** that no byte under the session root moved.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import shutil
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

from tools.assessment import catalog_loader, schema
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.compare import comparison, identity
from tools.assessment.tests import (
    _compare_doubles,
    _epb_candidate,
    _epb_session,
    _wheel_inventory,
    _workbench_fixtures,
)
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    checkpoint_view_service,
    commit,
    comparison_service,
    evidence_service,
    session_comparisons,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    storage,
    trial_service,
)
from tools.assessment.workbench.errors import Issue, Result, WorkbenchError

ACTOR = _epb_session.ACTOR
OPERATOR = _epb_session.OPERATOR
ASSESSOR = _epb_session.ASSESSOR
UNKNOWN_COMPARISON = "cmp-" + "0" * 32


class _Base(NamedTuple):
    root: Path
    test_case: dict
    trial: str
    other_trial: str
    mutation_trial: str


@pytest.fixture(scope="module")
def base(tmp_path_factory, epb_manifest, epb_rpc, epb_source_docs, epb_arxml_resolver) -> _Base:
    parent = tmp_path_factory.mktemp("comparison")
    workspace_root = _epb_session.freeze_architecture_plan(
        parent,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_docs=epb_source_docs,
        arxml_resolver=epb_arxml_resolver,
    )
    root = _epb_session.open_session(parent, workspace_root)
    first, second = _epb_session.normal_test_cases(root)
    mutation = next(
        case
        for case in _epb_session.bound_artifact(root, "assessment_plan")["test_cases"]
        if case["input_class"] == "mutation"
    )
    return _Base(
        root,
        first,
        _epb_session.start_trial(root, first["id"]),
        _epb_session.start_trial(root, second["id"]),
        _epb_session.start_trial(root, mutation["id"]),
    )


@pytest.fixture
def session(base, tmp_path) -> Path:
    """This test's own copy of the open session."""
    return Path(shutil.copytree(base.root, tmp_path / "session"))


@pytest.fixture
def export(tmp_path) -> _epb_session.Export:
    return _epb_session.export(tmp_path)


def _run(root, trial, export, **overrides):
    arguments = {"performed_by": OPERATOR, "actor": ACTOR, **export._asdict(), **overrides}
    return comparison_service.run_comparison(root, trial_ref=trial, **arguments)


def _fingerprint(root: Path) -> dict:
    """Every path under `root`, directories included, with the bytes of every file."""
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def _refused(root, trial, export, code, location=None, **overrides):
    """The one refusal, and that it wrote nothing: manifest, audit log, objects, staging."""
    before = _fingerprint(root)
    result = _run(root, trial, export, **overrides)
    assert [issue.code for issue in result.issues] == [code], result.to_json()
    if location is not None:
        assert result.issues[0].location == location
    assert _fingerprint(root) == before
    return result


def _filed_bytes(root: Path, intake_id: str) -> bytes:
    layout = _workbench_fixtures.session_layout(root)
    intake = evidence_service._load_intake(layout, intake_id)
    return storage.read_file_object(layout.path_for(intake["object"]))


# --------------------------------------------------------------------------
# What a comparison records
# --------------------------------------------------------------------------


def test_a_comparison_files_three_intakes_and_one_record_in_one_commit(base, session, export):
    events = len(_workbench_fixtures.read_audit_log_lines(session))
    tracked = set(_workbench_fixtures.session_layout(session).objects)

    result = _run(session, base.trial, export)

    assert result.ok, result.to_json()
    layout = _workbench_fixtures.session_layout(session)
    refs = result.data["evidence_refs"]
    added = {assessment_session.comparison_object_name(result.data["comparison_id"])}
    for intake_id in refs.values():
        record = assessment_session._evidence_object_name(intake_id)
        added |= {record, assessment_session._bytes_object_name(record)}
    assert set(layout.objects) - tracked == added
    assert len(refs) == 3

    lines = _workbench_fixtures.read_audit_log_lines(session)
    assert len(lines) == events + 1
    event = json.loads(lines[-1])
    assert event["event_type"] == "comparison-recorded"
    assert event["detail"]["comparison_id"] == result.data["comparison_id"]
    assert {name: entry["intake_id"] for name, entry in event["detail"]["evidence"].items()} == refs
    assert not list(session.glob(".comparison-staging-*"))
    assert session_view_service.validate_session(session).ok


def test_the_record_validates_and_says_what_was_compared(base, session, export):
    result = _run(session, base.trial, export, recorded_by=ASSESSOR)

    record = _workbench_fixtures.read_session_object(session, result.data["object"])
    validation = schema.validate_data(record, "comparison-record", source_label="<recorded>")
    assert validation.ok, validation.format_report()
    manifest = _epb_session.bound_artifact(session, "reference_input_manifest")
    assert record["contract_ref"] == {
        "reference_id": manifest["rpc_ref"]["reference_id"],
        "version": manifest["rpc_ref"]["version"],
        "fact_manifest_content_hash": manifest["source_manifest_ref"]["content_hash"],
    }
    assert record["trial_ref"] == base.trial
    assert record["test_case_ref"] == base.test_case["id"]
    assert (record["performed_by"], record["recorded_by"]) == (OPERATOR, ASSESSOR)
    assert result.data["path"].startswith("comparisons/")
    # One instant for the record and for every finding.
    assert {entry["finding"]["detected_at"] for entry in record["result"]["results"]} == {
        record["recorded_at"]
    }
    # No mapping is stored.
    assert all("criterion_refs" not in entry["finding"] for entry in record["result"]["results"])


def test_the_filed_bytes_are_the_compared_bytes(base, session, export):
    result = _run(session, base.trial, export)

    refs = result.data["evidence_refs"]
    record = _workbench_fixtures.read_session_object(session, result.data["object"])
    inputs = record["result"]["inputs"]
    candidate = _filed_bytes(session, refs["candidate"])
    assert candidate == export.candidate.read_bytes()
    assert storage.bytes_digest(candidate) == "sha256:" + inputs["candidate"]
    assert (
        storage.bytes_digest(_filed_bytes(session, refs["validation_record"]))
        == "sha256:" + inputs["validation_record"]
    )
    # The embedded copy and the cited bytes are one document.
    assert _filed_bytes(session, refs["result"]) == canonical_json_bytes(record["result"])


def test_the_policy_is_the_plans_and_resolves_the_results_digest(base, session, export):
    result = _run(session, base.trial, export)

    policy = _workbench_fixtures.read_session_object(session, result.data["object"])["policy"]
    assert policy["document"].encode("utf-8") == _epb_candidate.policy_for(base.test_case)
    assert policy["content_hash"] == "sha256:" + result.data["inputs"]["policy"]
    assert policy["unexpected_entity_policy"] == "forbid"

    again = _run(session, base.trial, export, supersedes=result.data["comparison_id"])
    assert again.data["policy"] == policy


def test_the_three_intakes_carry_their_source_and_binding(base, session, export):
    result = _run(session, base.trial, export)

    layout = _workbench_fixtures.session_layout(session)
    digest = storage.bytes_digest(export.candidate.read_bytes())
    facts = {}
    for name, intake_id in result.data["evidence_refs"].items():
        intake = evidence_service._load_intake(layout, intake_id)
        reference = intake["reference"]
        facts[name] = (reference["kind"], intake["source"], reference["locator"])
        assert intake["binding"]["trial_ref"] == base.trial
        assert intake["binding"]["artifact_digest"] == digest
        assert intake["reference"]["collected_by"] == OPERATOR
        assert intake["recorded_by"] == ACTOR
    assert facts == {
        "candidate": ("exported-artifact", "sut", str(export.candidate)),
        "validation_record": ("report", "supplied", str(export.validation_record)),
        "result": ("report", "independent-tool", result.data["comparison_id"]),
    }


def test_a_closed_trial_can_still_be_compared(base, session, export):
    closed = trial_service.close_trial(
        session,
        trial_id=base.trial,
        final_state="exported",
        performed_by=OPERATOR,
        actor=ACTOR,
        confirmed=True,
    )
    assert closed.ok, closed.to_json()
    assert _run(session, base.trial, export).ok


@pytest.mark.parametrize("name", _epb_candidate.MUTANT_NAMES)
def test_a_mutant_reads_back_as_a_mapped_field_mismatch(base, session, tmp_path, name):
    (mutant,) = (mutant for mutant in _epb_candidate.mutants() if mutant.name == name)
    assert _run(session, base.trial, _epb_session.export(tmp_path, mutant.document)).ok

    view = checkpoint_view_service.get_checkpoint_view(session)

    assert view.ok, view.to_json()
    (summary,) = view.data["comparisons"]
    assert summary["mapped"]["issues"] == []
    (entry,) = [
        entry for entry in summary["mapped"]["findings"] if entry["kind"] == "field-mismatch"
    ]
    assert entry["finding"]["criterion_refs"] == ["D1.2"]
    assert entry["finding"]["id"] in summary["mapped"]["by_criterion"]["D1.2"]
    # The export's `blocked` validation is mapped to D1.2 too, and is not held against it.
    assert summary["mapped"]["artifact_findings"] == {"D1.2": [entry["finding"]["id"]]}
    assert summary["mapped"]["assessability_findings"] == {}
    assert summary["mapped"]["validation_blocked"] is True


# --------------------------------------------------------------------------
# Supersession
# --------------------------------------------------------------------------


def test_a_second_comparison_supersedes_the_first_and_its_evidence(base, session, tmp_path):
    defective = _epb_session.export(tmp_path, _epb_candidate.mutants()[0].document)
    first = _run(session, base.trial, defective)
    _refused(session, base.trial, defective, "comparison-already-recorded", location="supersedes")

    fixed = _epb_session.export(tmp_path)
    second = _run(
        session,
        base.trial,
        fixed,
        supersedes=first.data["comparison_id"],
        recorded_by=ASSESSOR,
    )

    assert second.ok, second.to_json()
    layout = _workbench_fixtures.session_layout(session)
    assert len(session_comparisons.load_comparison_records(layout)) == 2
    current = session_comparisons.current_comparisons(layout)
    assert current[base.trial]["comparison_id"] == second.data["comparison_id"]
    for name, intake_id in second.data["evidence_refs"].items():
        intake = evidence_service._load_intake(layout, intake_id)
        assert intake["supersedes"] == first.data["evidence_refs"][name]
    # The audit entry says all of it again: what is superseded is read back from there.
    record = _workbench_fixtures.read_session_object(session, second.data["object"])
    intakes = {
        name: evidence_service._load_intake(layout, intake_id)
        for name, intake_id in record["evidence_refs"].items()
    }
    event = json.loads(_workbench_fixtures.read_audit_log_lines(session)[-1])
    assert event["detail"] == {
        "comparison_id": second.data["comparison_id"],
        "trial_ref": base.trial,
        "test_case_ref": base.test_case["id"],
        "performed_by": OPERATOR,
        "recorded_by": ASSESSOR,
        "supersedes": first.data["comparison_id"],
        "evidence": {
            name: {
                "intake_id": intake["intake_id"],
                "hash": intake["reference"]["hash"],
                "content_hash": storage.content_digest(intake),
                "supersedes": first.data["evidence_refs"][name],
            }
            for name, intake in intakes.items()
        },
        "inputs": record["result"]["inputs"],
        "content_hash": storage.content_digest(record),
    }
    # Otherwise two independent results about two exports would stand against each other for good.
    assert evidence_service.get_evidence_view(session).data["conflicts"] == []

    summaries = {
        entry["comparison_id"]: entry["superseded_by"]
        for entry in checkpoint_view_service.get_checkpoint_view(session).data["comparisons"]
    }
    assert summaries == {
        first.data["comparison_id"]: second.data["comparison_id"],
        second.data["comparison_id"]: None,
    }


def test_only_the_trials_current_comparison_can_be_superseded(base, session, export):
    first = _run(session, base.trial, export).data["comparison_id"]
    second = _run(session, base.trial, export, supersedes=first).data["comparison_id"]

    stale = _refused(session, base.trial, export, "comparison-already-recorded", supersedes=first)
    assert second in stale.issues[0].message
    _refused(session, base.trial, export, "comparison-unknown", supersedes=UNKNOWN_COMPARISON)
    # Another trial's comparison, from a trial that has none and from one that has its own.
    _refused(session, base.other_trial, export, "comparison-unknown", supersedes=second)
    other = _run(session, base.other_trial, export).data["comparison_id"]
    _refused(session, base.trial, export, "comparison-unknown", supersedes=other)


# --------------------------------------------------------------------------
# Refusals: the session, the trial and the plan
# --------------------------------------------------------------------------


def test_a_root_that_is_no_session_is_refused_and_gains_no_file(tmp_path, export):
    root = tmp_path / "elsewhere"
    root.mkdir()
    _refused(root, "tri-1", export, "session-not-found")


def test_a_session_still_declaring_is_refused(base, tmp_path, export):
    root = tmp_path / "declaring"
    bound = _workbench_fixtures.session_layout(base.root).plan_binding["source_root"]
    assert session_service.init_session(root, from_frozen=bound, actor=ACTOR).ok
    _refused(root, base.trial, export, "session-not-open")


def test_a_closed_session_is_refused(base, session, export):
    manifest = _workbench_fixtures.read_session_manifest(session)
    _workbench_fixtures.write_session_manifest(session, {**manifest, "status": "closed"})
    _refused(session, base.trial, export, "session-closed")


def test_an_unknown_trial_is_refused(session, export):
    _refused(session, "tri-" + "0" * 32, export, "comparison-trial-unknown", "trial_ref")


def test_a_mutation_case_is_not_supported(base, session, export):
    _refused(
        session,
        base.mutation_trial,
        export,
        "comparison-not-supported",
        "test_case.input_class",
    )


def _without_identity(case):
    case["expected_results"] = ["expected_outcome: semantic-equivalence"]


def _identity_in_prose(case):
    case["expected_results"] = ["the transformation: identity"]


def _two_transformations(case):
    case["expected_results"].append("transformation: text_replace: target_file=x")


def _no_graph_check(case):
    case["deterministic_checks"] = ["architecture-graph-diff is not planned here"]


@pytest.mark.parametrize(
    "edit, code",
    [
        (_no_graph_check, "comparison-not-planned"),
        (_without_identity, "comparison-not-supported"),
        (_identity_in_prose, "comparison-not-supported"),
        (_two_transformations, "comparison-not-supported"),
        (lambda case: case.pop("unexpected_entity_policy"), "plan-binding-unreachable"),
    ],
)
def test_a_bound_case_the_oracle_cannot_decide_is_refused(base, tmp_path, export, edit, code):
    root = _epb_session.republish(tmp_path, base.root, edit_case=edit)
    trial = _epb_session.start_trial(root, base.test_case["id"])
    _refused(root, trial, export, code)


def test_an_edited_plan_of_record_is_refused(base, tmp_path, export):
    """Any bound artifact, not only the two this verb reads."""
    root = _epb_session.republish(tmp_path, base.root)
    trial = _epb_session.start_trial(root, base.test_case["id"])
    layout = _workbench_fixtures.session_layout(root)
    sheet = bound_plan.bound_artifact_path(layout, "operator_test_sheet")
    sheet.write_bytes(sheet.read_bytes() + b"\n")
    _refused(root, trial, export, "plan-binding-drift", "plan_binding.operator_test_sheet")

    # Every edited artifact is named, not only the first.
    request = bound_plan.bound_artifact_path(layout, "evidence_request")
    request.write_bytes(request.read_bytes() + b"\n")
    assert {(issue.code, issue.location) for issue in _run(root, trial, export).issues} == {
        ("plan-binding-drift", "plan_binding.operator_test_sheet"),
        ("plan-binding-drift", "plan_binding.evidence_request"),
    }


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"performed_by": ASSESSOR}, "role-not-held"),
        ({"performed_by": "nobody"}, "participant-unknown"),
        ({"recorded_by": "nobody"}, "participant-unknown"),
        # Refused after the comparison ran, and still before the first object.
        ({"actor": "k ta"}, "operation-invalid"),
    ],
)
def test_attribution_is_checked(base, session, export, arguments, code):
    _refused(session, base.trial, export, code, **arguments)


def test_the_refusals_come_in_one_fixed_order(base, session, export, tmp_path, monkeypatch):
    """Everything is wrong at once, and is put right one thing at a time: each step shows that its
    refusal stands in front of all the later ones."""
    log = audit.audit_log_path(session)
    logged = log.read_bytes()
    log.write_bytes(b"".join(logged.splitlines(keepends=True)[:-1]))
    wrong = {
        "contract": tmp_path / "absent.yaml",
        "performed_by": ASSESSOR,
        "recorded_by": "nobody",
        "supersedes": UNKNOWN_COMPARISON,
        "candidate": tmp_path / "absent",
        "actor": "",
    }

    def refused(code, *, trial=base.trial, corrected=None):
        _refused(session, trial, export, code, **wrong)
        if corrected is not None:
            del wrong[corrected]

    drift = {"status": "plan-binding-drift", "message": "edited"}
    with monkeypatch.context() as patch:
        patch.setattr(
            bound_plan,
            "verify_plan_binding",
            lambda layout: {"verified": False, "artifacts": {"assessment_plan": drift}},
        )
        refused("plan-binding-drift", trial="tri-" + "0" * 32)
    refused("comparison-trial-unknown", trial="tri-" + "0" * 32)
    refused("comparison-not-supported", trial=base.mutation_trial)
    refused("comparison-refused", corrected="contract")
    refused("role-not-held", corrected="performed_by")
    refused("participant-unknown", corrected="recorded_by")
    refused("comparison-unknown", corrected="supersedes")
    refused("unaudited-prior-operation")
    log.write_bytes(logged)

    def no_policy(test_case):
        raise bound_plan._binding_unusable("the bound test case states no policy")

    with monkeypatch.context() as patch:
        patch.setattr(comparison_service, "_policy_bytes", no_policy)
        refused("comparison-input-unreadable", corrected="candidate")
        refused("plan-binding-unreachable")

    # No argument reaches the schema check of an intake, so its answer is given here.
    invalid = assessment_session._issue("evidence-invalid", "not schema-valid", "evidence")
    monkeypatch.setattr(evidence_service, "_intake_schema_refusal", lambda intake: invalid)
    refused("operation-invalid", corrected="actor")
    refused("evidence-invalid")


# --------------------------------------------------------------------------
# Refusals: the contract
# --------------------------------------------------------------------------


@pytest.fixture
def contract(tmp_path) -> Path:
    """A private copy of the contract directory, so a test can edit it."""
    source = _epb_candidate.CONTRACT_PATH
    copied = shutil.copytree(source.parent, tmp_path / "reference" / source.parent.name)
    return Path(copied) / source.name


def _edit_contract(contract: Path, edit) -> None:
    document = yaml.safe_load(contract.read_text(encoding="utf-8"))
    edit(document)
    contract.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize(
    "edit, location",
    [
        (lambda doc: doc.update(reference_id="another"), "reference_id"),
        (lambda doc: doc.update(version="9.9.9"), "version"),
        (
            lambda doc: doc["fact_manifest_ref"].update(content_hash="sha256:" + "0" * 64),
            "fact_manifest_ref.content_hash",
        ),
    ],
)
def test_a_contract_of_another_reference_is_drift(base, session, export, contract, edit, location):
    _edit_contract(contract, edit)
    _refused(
        session,
        base.trial,
        export,
        "comparison-contract-drift",
        location,
        contract=contract,
    )


def test_an_edited_fact_manifest_is_drift(base, session, export, contract):
    """The contract still states the bound digest; the file it names no longer has it."""
    manifest = contract.parent / "fact-manifest.yaml"
    manifest.write_bytes(manifest.read_bytes() + b"# edited\n")
    _refused(
        session,
        base.trial,
        export,
        "comparison-contract-drift",
        "fact_manifest_ref.path",
        contract=contract,
    )


def test_a_plan_frozen_against_another_manifest_is_drift(base, tmp_path, export):
    """The same rule from the other side: the bundle differs, the contract is the committed one."""
    root = _epb_session.republish(
        tmp_path,
        base.root,
        edit_manifest=lambda doc: doc["source_manifest_ref"].update(
            content_hash="sha256:" + "0" * 64
        ),
    )
    trial = _epb_session.start_trial(root, base.test_case["id"])
    _refused(root, trial, export, "comparison-contract-drift")


def test_a_plan_that_names_no_reference_is_unreachable(base, tmp_path, export):
    root = _epb_session.republish(tmp_path, base.root, edit_manifest=lambda doc: doc.pop("rpc_ref"))
    trial = _epb_session.start_trial(root, base.test_case["id"])
    _refused(root, trial, export, "plan-binding-unreachable")


def test_unusable_contracts_are_comparator_refusals(base, session, export, contract):
    def refuse(reason, path):
        _refused(session, base.trial, export, "comparison-refused", reason, contract=path)

    refuse(comparison.REASON_CONTRACT_UNREADABLE, contract.parent / "absent.yaml")
    (contract.parent / "fact-manifest.yaml").unlink()
    refuse(comparison.REASON_MANIFEST_UNREADABLE, contract)
    contract.write_text("reference_id: epb\n", encoding="utf-8")
    refuse(comparison.REASON_CONTRACT_INVALID, contract)
    contract.write_text("a: [", encoding="utf-8")
    refuse(comparison.REASON_CONTRACT_NOT_YAML, contract)


@pytest.mark.parametrize("name", ["loop.yaml", "nul\0name.yaml"], ids=ascii)
def test_a_contract_path_that_cannot_be_resolved_is_a_comparator_refusal(
    base, session, export, tmp_path, name
):
    (tmp_path / "loop.yaml").symlink_to("loop.yaml")
    # The person is wrong too: the contract is resolved before the people are checked.
    _refused(
        session,
        base.trial,
        export,
        "comparison-refused",
        comparison.REASON_CONTRACT_UNREADABLE,
        contract=tmp_path / name,
        performed_by="nobody",
    )


def test_a_linked_contract_is_resolved_once_for_the_check_and_the_comparator(
    base, session, export, tmp_path, monkeypatch
):
    """The link stands beside no fact manifest, and points elsewhere once the comparator runs."""
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [", encoding="utf-8")
    link = tmp_path / "links" / "contract.yaml"
    link.parent.mkdir()
    link.symlink_to(_epb_candidate.CONTRACT_PATH)

    def retarget():
        link.unlink()
        link.symlink_to(broken)

    _around_the_comparator(monkeypatch, before=retarget)
    result = _run(session, base.trial, export, contract=link)

    assert result.ok, result.to_json()
    assert link.resolve() == broken.resolve()


# --------------------------------------------------------------------------
# Refusals: the three documents the assessed party may have written
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["candidate", "validation_record", "identity_map"])
def test_an_absent_input_is_unreadable(base, session, export, tmp_path, name):
    _refused(
        session,
        base.trial,
        export,
        "comparison-input-unreadable",
        **{name: tmp_path / "absent"},
    )


@pytest.mark.parametrize("name", ["candidate", "validation_record", "identity_map"])
def test_a_fifo_is_refused_rather_than_waited_on(base, session, export, tmp_path, name):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    _refused(session, base.trial, export, "comparison-input-unreadable", **{name: fifo})


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (
            b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>',
            "entity-declaration-refused",
        ),
        (b'<?xml version="1.0" encoding="shift_jis"?><AUTOSAR/>', "file-unreadable"),
    ],
    ids=["entity", "encoding"],
)
def test_a_hostile_candidate_is_unreadable(base, session, tmp_path, document, reason):
    _refused(
        session,
        base.trial,
        _epb_session.export(tmp_path, document),
        "comparison-input-unreadable",
        reason,
    )


def test_a_hostile_identity_map_is_refused(base, session, export):
    export.identity_map.write_text("a: &a [1]\nb: *a\n", encoding="utf-8")
    _refused(
        session,
        base.trial,
        export,
        "comparison-input-unreadable",
        comparison.REASON_MAP_NOT_YAML,
    )
    export.identity_map.write_text("{}\n", encoding="utf-8")
    _refused(session, base.trial, export, "comparison-refused", identity.REASON_MAP_SCHEMA_INVALID)


def test_the_five_provenance_refusals_share_one_code(base, session, export, tmp_path):
    original = export.validation_record.read_text(encoding="utf-8")

    def refuse(reason, text=original, **overrides):
        export.validation_record.write_text(text, encoding="utf-8")
        _refused(
            session, base.trial, export, "comparison-unverified-candidate", reason, **overrides
        )
        seen.add(reason)

    def edited(edit):
        record = yaml.safe_load(original)
        edit(record["documents"])
        return yaml.safe_dump(record, sort_keys=False)

    name = export.candidate.name
    seen: set = set()
    outside = tmp_path / "outside.arxml"
    outside.write_bytes(export.candidate.read_bytes())
    refuse(comparison.REASON_CANDIDATE_UNLOCATABLE, candidate=outside)
    refuse(
        comparison.REASON_CANDIDATE_NOT_RECORDED,
        edited(lambda documents: documents.update({"other.arxml": documents.pop(name)})),
    )
    refuse(
        comparison.REASON_CANDIDATE_DIGEST_MISMATCH,
        edited(lambda documents: documents[name].update(document_digest="0" * 64)),
    )
    refuse(
        comparison.REASON_CANDIDATE_DIGEST_UNKNOWN,
        yaml.safe_dump(
            _compare_doubles.validation_record_document(
                documents={
                    name: _compare_doubles.document_entry(
                        None, outcome="blocked", reason="document-unreadable"
                    )
                },
                validator={"name": "xmlschema", "version": "3.4.5"},
            )
        ),
    )
    refuse(comparison.REASON_RECORD_UNUSABLE, "a: [")
    assert seen == comparison.PROVENANCE_REASONS


# --------------------------------------------------------------------------
# The window between the comparator's read and this module's
# --------------------------------------------------------------------------


def _around_the_comparator(monkeypatch, *, before=None, after=None) -> None:
    real = comparison.compare_documents

    def wrapped(**arguments):
        if before is not None:
            before()
        run = real(**arguments)
        if after is not None:
            after()
        return run

    monkeypatch.setattr(comparison, "compare_documents", wrapped)


def test_a_consistent_swap_before_the_comparison_is_refused(base, session, tmp_path, monkeypatch):
    """The candidate and its record are replaced together, so the comparator has nothing to object
    to: it compared the clean export, and what this module holds is the defective one."""
    export = _epb_session.export(tmp_path, _epb_candidate.mutants()[0].document)
    _around_the_comparator(monkeypatch, before=lambda: _epb_session.export(tmp_path))
    result = _refused(
        session,
        base.trial,
        export,
        "comparison-unverified-candidate",
        comparison.REASON_CANDIDATE_DIGEST_MISMATCH,
    )
    assert "candidate" in result.issues[0].message
    assert "validation_record" in result.issues[0].message


def test_a_swap_after_the_comparison_files_what_was_compared(
    base, session, export, tmp_path, monkeypatch
):
    compared = export.candidate.read_bytes()
    mutant = _epb_candidate.mutants()[0].document
    _around_the_comparator(monkeypatch, after=lambda: _epb_session.export(tmp_path, mutant))

    result = _run(session, base.trial, export)

    assert export.candidate.read_bytes() == mutant
    assert _filed_bytes(session, result.data["evidence_refs"]["candidate"]) == compared


def test_a_contract_changed_after_it_was_checked_is_refused(
    base, session, export, tmp_path, monkeypatch
):
    reference = Path(
        shutil.copytree(_epb_candidate.CONTRACT_PATH.parents[1], tmp_path / "reference")
    )
    contract = reference / _epb_candidate.CONTRACT_PATH.relative_to(
        _epb_candidate.CONTRACT_PATH.parents[1]
    )
    _around_the_comparator(
        monkeypatch, before=lambda: contract.write_bytes(contract.read_bytes() + b"# edited\n")
    )
    result = _refused(
        session, base.trial, export, "comparison-unverified-candidate", contract=contract
    )
    assert "contract" in result.issues[0].message


# --------------------------------------------------------------------------
# Staging, failures and recovery
# --------------------------------------------------------------------------


class _Unexpected(Exception):
    pass


@pytest.mark.parametrize("failure", [_Unexpected, KeyboardInterrupt, MemoryError])
def test_the_staged_policy_is_removed_when_the_comparator_fails(
    base, session, export, monkeypatch, failure
):
    staged = []

    def explode(**arguments):
        staged.append(Path(arguments["policy"]))
        assert staged[0].read_bytes() == _epb_candidate.policy_for(base.test_case)
        assert session in staged[0].parents
        raise failure()

    monkeypatch.setattr(comparison, "compare_documents", explode)
    before = _fingerprint(session)
    with pytest.raises(failure):
        _run(session, base.trial, export)
    assert staged and not staged[0].parent.exists()
    assert _fingerprint(session) == before


def test_a_policy_that_cannot_be_staged_is_refused(base, session, export, monkeypatch):
    real = Path.write_bytes

    def full(self, data):
        if self.name == "policy.json":
            raise OSError("no space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    _refused(session, base.trial, export, "object-unwritable", "policy.json")


def test_text_utf8_cannot_carry_is_refused(base, session, export, monkeypatch):
    def explode(**arguments):
        "\udcff".encode("utf-8")

    monkeypatch.setattr(comparison, "compare_documents", explode)
    _refused(session, base.trial, export, "comparison-refused", "object-not-serializable")


@pytest.mark.parametrize("unexpected", [False, True])
def test_a_failure_between_the_objects_and_the_commit_leaves_no_object(
    base, session, export, monkeypatch, unexpected
):
    """The comparison record is the last object written, so six are already on disk."""
    real = storage.write_content_addressed_object
    on_disk = []

    def fail(directory, name, content, *rest):
        if name.startswith("comparison-"):
            on_disk.extend((session / "evidence").iterdir())
            if unexpected:
                raise _Unexpected()
            raise storage.WorkbenchError(code="object-unwritable", message="full")
        return real(directory, name, content, *rest)

    monkeypatch.setattr(storage, "write_content_addressed_object", fail)
    if unexpected:
        before = _fingerprint(session)
        with pytest.raises(_Unexpected):
            _run(session, base.trial, export)
        assert _fingerprint(session) == before
    else:
        _refused(session, base.trial, export, "object-unwritable")
    assert len(on_disk) == 6


def test_a_category_nobody_can_ask_about_leaves_no_object(base, session, export):
    """The record cannot be written there, and looking for what to remove there must not raise."""
    (session / "comparisons").rmdir()
    (session / "comparisons").symlink_to("a" * 300)
    before = [sorted(files) for _, _, files in os.walk(session)]

    result = _run(session, base.trial, export)

    assert [issue.code for issue in result.issues] == ["object-unwritable"]
    assert [sorted(files) for _, _, files in os.walk(session)] == before


def test_a_failure_on_the_second_intake_leaves_no_object(base, session, export, monkeypatch):
    """The first intake is whole on disk and the second has its bytes but no record."""
    real = storage.write_content_addressed_object
    records, on_disk = [], []

    def fail(directory, name, content, *rest):
        records.append(name)
        if len(records) == 2:
            on_disk.extend((session / "evidence").iterdir())
            raise storage.WorkbenchError(code="object-unwritable", message="full")
        return real(directory, name, content, *rest)

    monkeypatch.setattr(storage, "write_content_addressed_object", fail)
    _refused(session, base.trial, export, "object-unwritable")
    assert len(records) == 2
    assert len(on_disk) == 3


@pytest.mark.parametrize("interrupted", [False, True])
def test_a_commit_that_does_not_happen_leaves_no_object(
    base, session, export, monkeypatch, interrupted
):
    """All seven objects are on disk when the commit refuses, or is interrupted."""
    on_disk = []

    def stop(root, *, updated_objects, **arguments):
        on_disk.extend(path for path in updated_objects.values() if Path(path).is_file())
        if interrupted:
            raise KeyboardInterrupt()
        return Result.failure(Issue(code="workspace-manifest-unwritable", message="full"))

    monkeypatch.setattr(commit, "commit_workspace_change", stop)
    if interrupted:
        before = _fingerprint(session)
        with pytest.raises(KeyboardInterrupt):
            _run(session, base.trial, export)
        assert _fingerprint(session) == before
    else:
        _refused(session, base.trial, export, "workspace-manifest-unwritable")
    assert len(on_disk) == 7


def test_an_invalid_comparison_record_is_refused_before_the_mapping_and_the_first_write(
    base, session, export, monkeypatch
):
    real = comparison.compare_documents

    def undeclared(**arguments):
        run = real(**arguments)
        return dataclasses.replace(run, result={**run.result, "undeclared": 1})

    def broken():
        raise catalog_loader.CatalogError("finding-mapping.yaml: broken")

    monkeypatch.setattr(comparison, "compare_documents", undeclared)
    monkeypatch.setattr(catalog_loader, "load_finding_mapping", broken)
    monkeypatch.setattr(
        storage, "write_bytes_object", lambda *args, **kwargs: pytest.fail("wrote an object")
    )
    refused = _refused(
        session, base.trial, export, "comparison-record-invalid", location="comparison"
    )
    assert "undeclared" in refused.issues[0].message


def test_an_unreadable_mapping_catalog_stops_a_comparison_before_its_first_write(
    base, session, export, monkeypatch
):
    """The mapped findings are only reported, and deriving them can still fail: a comparison that
    was filed first would raise over a record that stands."""
    written = []
    for writer in (storage.write_bytes_object, storage.write_content_addressed_object):

        def spy(*args, real=writer, **kwargs):
            written.append(real.__name__)
            return real(*args, **kwargs)

        monkeypatch.setattr(storage, writer.__name__, spy)

    def broken():
        raise catalog_loader.CatalogError("finding-mapping.yaml: broken")

    monkeypatch.setattr(catalog_loader, "load_finding_mapping", broken)
    before = _fingerprint(session)
    with pytest.raises(catalog_loader.CatalogError):
        _run(session, base.trial, export)
    assert written == []
    assert _fingerprint(session) == before


def test_an_unaudited_session_is_refused_until_repaired_and_loses_nothing(
    base, session, export, monkeypatch
):
    """A crash after the manifest replace keeps the objects the manifest now tracks."""
    with monkeypatch.context() as patch:
        crash = _workbench_fixtures.inject_crash_after_manifest_replace(patch)
        with pytest.raises(crash):
            _run(session, base.trial, export)
    (record,) = session_comparisons.load_comparison_records(
        _workbench_fixtures.session_layout(session)
    )
    _filed_bytes(session, record["evidence_refs"]["candidate"])

    _refused(
        session,
        base.trial,
        export,
        "unaudited-prior-operation",
        supersedes=record["comparison_id"],
    )
    assert session_repair_service.repair_session(session, actor=ACTOR, confirmed=True).ok
    assert _run(session, base.trial, export, supersedes=record["comparison_id"]).ok


def test_the_session_is_locked_before_it_is_loaded(base, session, export, monkeypatch):
    order = _workbench_fixtures.install_lock_then_load_spy(
        monkeypatch, layout_module=session_manifest
    )
    assert _run(session, base.trial, export).ok
    assert order[0] == "lock"


# --------------------------------------------------------------------------
# The reads
# --------------------------------------------------------------------------


def test_the_reads_take_no_lock_and_write_nothing(base, session, export, monkeypatch):
    recorded = _run(session, base.trial, export).data
    before = _fingerprint(session)
    taken = _workbench_fixtures.install_lock_acquisition_spy(monkeypatch)

    (record,) = session_comparisons.load_comparison_records(
        _workbench_fixtures.session_layout(session)
    )
    view = checkpoint_view_service.get_checkpoint_view(session)

    assert (taken, _fingerprint(session)) == ([], before)
    assert record == _workbench_fixtures.read_session_object(session, recorded["object"])
    (summary,) = view.data["comparisons"]
    assert summary["mapped"] == recorded["mapped"]
    assert "result" not in summary
    json.dumps([view.data, recorded], allow_nan=False)


def test_a_session_never_compared_shows_none(session):
    assert checkpoint_view_service.get_checkpoint_view(session).data["comparisons"] == []


def test_the_view_shows_the_survivors_and_the_loader_refuses(base, session, export):
    kept = _run(session, base.trial, export).data["comparison_id"]
    damaged = _run(session, base.other_trial, export).data
    path = session / damaged["path"]
    path.write_bytes(path.read_bytes().replace(b'"forbid"', b'"report-only"'))

    view = checkpoint_view_service.get_checkpoint_view(session)
    assert [issue.code for issue in view.issues] == ["content-hash-mismatch"]
    assert [entry["comparison_id"] for entry in view.data["comparisons"]] == [kept]

    with pytest.raises(WorkbenchError) as refused:
        session_comparisons.load_comparison_records(_workbench_fixtures.session_layout(session))
    assert refused.value.code == "content-hash-mismatch"


def test_a_damaged_comparison_blocks_a_new_one(base, session, export):
    """Which record is current cannot be told, so nothing may claim to replace it."""
    damaged = _run(session, base.trial, export).data
    (session / damaged["path"]).write_text("{}", encoding="utf-8")
    _refused(session, base.trial, export, "content-hash-mismatch")


def test_a_view_without_its_test_cases_says_the_mapping_is_incomplete(base, session, export):
    """An unattributed finding beside an issue, never an empty and silent mapping."""
    assert _run(session, base.trial, export).ok
    (summary,) = session_comparisons._comparison_summaries(
        session_comparisons.load_comparison_records(_workbench_fixtures.session_layout(session)),
        test_cases=[],
    )
    assert [issue["code"] for issue in summary["mapped"]["issues"]] == ["test-case-unreadable"]
    assert len(summary["mapped"]["findings"]) == len(summary["mapped"]["unattributed"]) == 1


# --------------------------------------------------------------------------
# The module
# --------------------------------------------------------------------------


def test_the_session_names_the_comparators_own_capability():
    assert assessment_session.COMPARISON_CAPABILITY_ID == comparison.CAPABILITY_ID


def test_no_service_imports_this_one_and_it_imports_none_above_it():
    def imports(path: Path) -> set:
        names = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names |= {f"{node.module}.{alias.name}" for alias in node.names}
            elif isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
        return names

    own = Path(comparison_service.__file__)
    above = (*_workbench_fixtures.SESSION_SERVICE_FAMILY, *_workbench_fixtures.CHECKPOINT_FAMILY)
    assert not any(name.endswith(above) for name in imports(own))
    for path in own.parent.glob("*.py"):
        assert not any("comparison_service" in name for name in imports(path)), path.name


def test_the_module_is_declared_in_the_packaging_inventory():
    module = "tools/assessment/workbench/comparison_service.py"
    assert module in _wheel_inventory.EXPECTED_SESSION_MODULES
    assert module in _wheel_inventory.REQUIRED_MODULES
