"""The exit codes of `xavet arxml compare`, and the refusals behind them.

0 for a comparison that found nothing, 1 for one that did, 1 for a refusal under a *distinct* issue
code, 2 for a usage error. A finding and a refusal share an exit code on purpose, which is why the
code in `issues` is what tells them apart.
"""

from __future__ import annotations

import hashlib
import json

import pytest
import yaml

from tools.assessment.arxml import loading
from tools.assessment.compare import comparison, expected, identity, oracle
from tools.assessment.tests import _compare_doubles
from tools.assessment.tests._arxml_doubles import (
    issue_codes,
    json_run,
)
from tools.assessment.tests._cli_arxml_compare import (
    DATA_TYPE_FACT,
    DOCUMENT,
    INTERFACE_FACT,
    RENAMED_DOCUMENT,
    _bundle,
    _identity_map,
    _record,
)
from tools.assessment.tests._compare_doubles import document_entry, write_yaml
from tools.assessment.workbench.cli import arxml_commands
from tools.assessment.workbench.cli import main as cli_main


def _add_fact(bundle, canonical_id, *, tags=("authored",), fact_kind="arxml-graph-entity"):
    """One more fact in the bundle's manifest, with the contract's `content_hash` kept in step.

    The hash is not optional bookkeeping: `_read_manifest` refuses a manifest whose bytes are not
    the ones the contract was authored against, so a fixture that edited one without the other would
    be exercising that refusal instead of the thing it names.
    """
    manifest_path = bundle.contract.parent / "fact-manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["facts"].append(
        {
            "canonical_id": canonical_id,
            "fact_kind": fact_kind,
            "layer": "architecture",
            "tags": tags if tags is None or isinstance(tags, int) else list(tags),
        }
    )
    write_yaml(manifest_path, manifest)
    contract = yaml.safe_load(bundle.contract.read_text(encoding="utf-8"))
    contract["fact_manifest_ref"]["content_hash"] = (
        "sha256:" + hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    )
    return write_yaml(bundle.contract, contract)


# --------------------------------------------------------------------------
# Exit codes.
# --------------------------------------------------------------------------


def test_a_comparison_that_found_nothing_exits_zero(bundle, capsys):
    """An oracle that fires on everything is as useless as one that fires on nothing, so the clean
    case is asserted rather than assumed."""
    code, payload, err = json_run(bundle.argv(), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["issues"] == []
    assert payload["data"]["result"]["results"] == []
    assert payload["data"]["summary"] == "0 result(s)"


def test_findings_present_exits_one_with_one_issue_per_finding(tmp_path, capsys):
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    code, payload, _ = json_run(bundle.argv(), capsys)

    results = payload["data"]["result"]["results"]
    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_FINDING] * len(results)
    assert [issue["message"].split(":")[0] for issue in payload["issues"]] == [
        entry["kind"] for entry in results
    ]
    assert payload["data"]["summary"].startswith(f"{len(results)} result(s): ")


#: The same document with the data element's `TYPE-TREF` written **relative**, which is a shape
#: M3B-1b's reader repairs: it escapes the reference and records a `reference-escaped` defect. The
#: only way to drive `candidate-repair` through the real pipeline, because the reader is the only
#: producer of `defects` and `compare` reads the ARXML itself.
RELATIVE_REFERENCE_DOCUMENT = DOCUMENT.replace(">/Sut/Dt<", ">Dt<")


def test_a_candidate_the_reader_had_to_repair_produces_a_candidate_repair_finding(tmp_path, capsys):
    """One of the two kinds nothing drove end to end.

    `candidate-repair` was proven only at the `produce_findings` unit level, and the input it reads
    is structurally always empty in every other test here -- every seeded candidate is guaranteed to
    need no repair. So `candidate=candidate_projection` could be replaced with
    `candidate={**candidate_projection, "defects": []}` and the whole suite passed, while every
    reader repair silently vanished from real comparison results.
    """
    bundle = _bundle(tmp_path, document=RELATIVE_REFERENCE_DOCUMENT)

    code, payload, _ = json_run(bundle.argv(), capsys)

    results = payload["data"]["result"]["results"]
    repairs = [entry for entry in results if entry["kind"] == oracle.KIND_CANDIDATE_REPAIR]
    assert code == cli_main.EXIT_ISSUE
    assert len(repairs) == 1
    assert "reference-escaped" in repairs[0]["finding"]["description"]
    assert "/Sut/Iface/Sig" in repairs[0]["finding"]["description"]

    # Non-vacuity: the unmodified document needs no repair at all, so the finding above came from
    # the edit rather than from a projection that always carries one.
    clean = _bundle(tmp_path / "clean")
    _, clean_payload, _ = json_run(clean.argv(), capsys)
    assert clean_payload["data"]["result"]["results"] == []


def test_a_map_entry_the_manifest_does_not_carry_produces_an_unmapped_canonical_id_finding(
    tmp_path, capsys
):
    """The other kind nothing drove end to end, and the one whose category is `assessability`.

    `unmapped_canonical_ids=unmapped` could be replaced with `unmapped_canonical_ids=()` and every
    test passed: every map in a pipeline test binds only facts its own manifest carries. A wiring
    regression there drops the finding that says a required fact cannot be assessed *at all* --
    which is the finding an assessor most needs and least expects to be missing.
    """
    unknown_fact = "architecture:arxml-graph-entity:interface/authored/NotAFact"
    bundle = _bundle(tmp_path)
    _identity_map(
        bundle.identity_map,
        entries={
            INTERFACE_FACT: "/Sut/Iface",
            DATA_TYPE_FACT: "/Sut/Dt",
            unknown_fact: "/Sut/Nothing",
        },
    )

    code, payload, _ = json_run(bundle.argv(), capsys)

    results = payload["data"]["result"]["results"]
    assert code == cli_main.EXIT_ISSUE
    assert [entry["kind"] for entry in results] == [oracle.KIND_UNMAPPED_CANONICAL_ID]
    assert results[0]["finding"]["finding_category"] == "assessability"
    assert unknown_fact in results[0]["finding"]["description"]


def test_an_entity_declared_twice_cannot_hide_from_the_comparison(tmp_path, capsys):
    """The attack this milestone exists to close, driven end to end.

    A candidate that adds one interface no fact names is reported as `unexpected-entity`. The **same**
    document with that interface declared *twice* used to report nothing at all and exit 0: a
    colliding key is in no collection the difference reads, and `identity_collisions` only reports a
    key the map binds -- so a colliding key the map does not bind was reported by nothing. Two lines
    of XML, in a document the assessed party writes, removed arbitrary content from the comparison.
    """
    vendor_once = DOCUMENT.replace(
        "        <APPLICATION-PRIMITIVE-DATA-TYPE>",
        "        <SENDER-RECEIVER-INTERFACE>\n"
        "          <SHORT-NAME>Vendor</SHORT-NAME>\n"
        "        </SENDER-RECEIVER-INTERFACE>\n"
        "        <APPLICATION-PRIMITIVE-DATA-TYPE>",
    )
    vendor_twice = vendor_once.replace(
        "        <APPLICATION-PRIMITIVE-DATA-TYPE>",
        "        <SENDER-RECEIVER-INTERFACE>\n"
        "          <SHORT-NAME>Vendor</SHORT-NAME>\n"
        "          <IS-SERVICE>true</IS-SERVICE>\n"
        "        </SENDER-RECEIVER-INTERFACE>\n"
        "        <APPLICATION-PRIMITIVE-DATA-TYPE>",
    )

    once_code, once_payload, _ = json_run(
        _bundle(tmp_path / "once", document=vendor_once).argv(), capsys
    )
    twice_code, twice_payload, _ = json_run(
        _bundle(tmp_path / "twice", document=vendor_twice).argv(), capsys
    )

    def unexpected(payload):
        return [
            entry["finding"]["description"]
            for entry in payload["data"]["result"]["results"]
            if entry["kind"] == oracle.KIND_UNEXPECTED_ENTITY
        ]

    assert once_code == twice_code == cli_main.EXIT_ISSUE
    assert len(unexpected(once_payload)) == 1
    assert len(unexpected(twice_payload)) == 1
    assert all("/Sut/Vendor" in description for description in unexpected(twice_payload))


def test_a_refusal_and_a_findings_present_run_are_told_apart_by_the_issue_code(tmp_path, capsys):
    """Both exit 1, which is why "its own named reason" has to mean a distinct `issues[].code`."""
    found = _bundle(tmp_path / "found", document=RENAMED_DOCUMENT)
    refused = _bundle(tmp_path / "refused")
    refused.identity_map.unlink()

    found_code, found_payload, _ = json_run(found.argv(), capsys)
    refused_code, refused_payload, _ = json_run(refused.argv(), capsys)

    assert found_code == refused_code == cli_main.EXIT_ISSUE
    assert set(issue_codes(found_payload)) == {arxml_commands.ISSUE_COMPARISON_FINDING}
    assert issue_codes(refused_payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]


@pytest.mark.parametrize(
    "text", ["<NOT-AUTOSAR/>\n", '<?xml version="1.0" encoding="shift_jis"?><AUTOSAR/>']
)
def test_a_candidate_the_loader_refuses_is_reported_as_it_is_by_read(bundle, text, capsys):
    """One refusal hierarchy for both verbs: `loading.LoadError` covers the reader's own
    `CandidateLoadError` by subclassing, so a hostile document is refused here by exactly the name
    and the code `read` refuses it by."""
    bundle.candidate.write_text(text, encoding="utf-8")
    _record(
        bundle.validation_record,
        documents={"candidate.arxml": document_entry(loading.document_digest(bundle.candidate))},
    )
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_DOCUMENT_UNREADABLE]
    assert payload["issues"][0]["location"] == "candidate.arxml"


#: Every YAML input a comparison reads, with the reason each is refused under when it is not the
#: document it claims to be, when it cannot be read at all, and when it is not YAML.
#:
#: The reason is a *parameter* rather than something the assertions leave unsaid. Asserting only the
#: issue code let all four inputs refuse under each other's reasons and pass -- `_read_document`'s
#: `unreadable`/`not_yaml` labels could have been swapped between the contract, the manifest and the
#: policy with nothing failing -- and eight of the reasons `COMPARISON_REFUSAL_REASONS` declares
#: were raised by no test at all.
#:
#: `validation_record` is deliberately absent: `_check_record` refuses every shape of it under one
#: reason, and it is covered by the validation record's tests in
#: `test_cli_arxml_compare.py`.
BROKEN_INPUTS = {
    "contract": (
        "contract",
        comparison.REASON_CONTRACT_INVALID,
        comparison.REASON_CONTRACT_UNREADABLE,
        comparison.REASON_CONTRACT_NOT_YAML,
    ),
    "identity-map": (
        "identity_map",
        identity.REASON_MAP_NOT_A_MAPPING,
        comparison.REASON_MAP_UNREADABLE,
        comparison.REASON_MAP_NOT_YAML,
    ),
    "policy": (
        "policy",
        comparison.REASON_POLICY_MALFORMED,
        comparison.REASON_POLICY_UNREADABLE,
        comparison.REASON_POLICY_NOT_YAML,
    ),
    "join": (
        "join",
        expected.REASON_JOIN_NOT_A_MAPPING,
        expected.REASON_JOIN_UNREADABLE,
        expected.REASON_JOIN_NOT_YAML,
    ),
}


@pytest.mark.parametrize("case", sorted(BROKEN_INPUTS), ids=sorted(BROKEN_INPUTS))
def test_an_input_that_is_not_the_document_it_claims_to_be_is_refused(tmp_path, case, capsys):
    attribute, not_a_mapping, _unreadable, _not_yaml = BROKEN_INPUTS[case]
    bundle = _bundle(tmp_path)
    getattr(bundle, attribute).write_text("- not a mapping\n", encoding="utf-8")
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert payload["data"]["result"] is None
    assert not_a_mapping in payload["issues"][0]["message"]


@pytest.mark.parametrize("case", sorted(BROKEN_INPUTS), ids=sorted(BROKEN_INPUTS))
def test_an_input_that_cannot_be_read_is_refused_under_its_own_reason(tmp_path, case, capsys):
    """A directory where a document belongs: the file type is refused before anything is opened,
    and each of the four inputs says which document it was."""
    attribute, _invalid, unreadable, _not_yaml = BROKEN_INPUTS[case]
    bundle = _bundle(tmp_path)
    path = getattr(bundle, attribute)
    path.unlink()
    path.mkdir()

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert unreadable in payload["issues"][0]["message"]
    # And the refusal names the file, never the directory it was looked for in.
    assert str(tmp_path) not in json.dumps(payload)


@pytest.mark.parametrize("case", sorted(BROKEN_INPUTS), ids=sorted(BROKEN_INPUTS))
def test_an_input_that_is_not_yaml_is_refused_under_its_own_reason(tmp_path, case, capsys):
    attribute, _invalid, _unreadable, not_yaml = BROKEN_INPUTS[case]
    bundle = _bundle(tmp_path)
    getattr(bundle, attribute).write_text("key: [unclosed\n", encoding="utf-8")

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert not_yaml in payload["issues"][0]["message"]


#: Every YAML input one invocation reads, and the named refusal each owes for a document that is
#: small in bytes and unbounded to walk -- nested past the interpreter's recursion limit, or built
#: out of aliases. Six rather than `BROKEN_INPUTS`' four: the two that
#: parametrization excludes for reasons that do not apply here -- the validation record, whose every
#: malformed shape is one reason, and the fact manifest, which `--contract` is reached *through* --
#: go through the same `_read_document` and were the two that had no driver for this at all.
#:
#: The issue code is a parameter because the record's is a different one: a comparison whose input
#: provenance cannot be established is refused under `arxml-comparison-unverified-candidate`, and
#: collapsing the two here would let that distinction go untested for this input class.
HOSTILE_YAML_INPUTS = {
    "contract": (
        lambda bundle: bundle.contract,
        comparison.REASON_CONTRACT_NOT_YAML,
        arxml_commands.ISSUE_COMPARISON_REFUSED,
    ),
    "identity-map": (
        lambda bundle: bundle.identity_map,
        comparison.REASON_MAP_NOT_YAML,
        arxml_commands.ISSUE_COMPARISON_REFUSED,
    ),
    "policy": (
        lambda bundle: bundle.policy,
        comparison.REASON_POLICY_NOT_YAML,
        arxml_commands.ISSUE_COMPARISON_REFUSED,
    ),
    "join": (
        lambda bundle: bundle.join,
        expected.REASON_JOIN_NOT_YAML,
        arxml_commands.ISSUE_COMPARISON_REFUSED,
    ),
    "fact-manifest": (
        lambda bundle: bundle.contract.parent / "fact-manifest.yaml",
        comparison.REASON_MANIFEST_NOT_YAML,
        arxml_commands.ISSUE_COMPARISON_REFUSED,
    ),
    "validation-record": (
        lambda bundle: bundle.validation_record,
        comparison.REASON_RECORD_UNUSABLE,
        arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE,
    ),
}


@pytest.mark.parametrize("case", sorted(HOSTILE_YAML_INPUTS), ids=sorted(HOSTILE_YAML_INPUTS))
def test_an_input_nested_past_the_recursion_limit_is_refused_by_name(tmp_path, case, capsys):
    """A refusal, not a traceback -- for all six inputs, and for the reason the input owns.

    `yaml.safe_load` raises `RecursionError`, which is a `RuntimeError` and not a `yaml.YAMLError`,
    so the readers' `except` clauses had to name it: without that, every one of these six exited 3
    with a traceback, and `docs/assessor-workbench-cli.md` reserves exit 3 for a programming bug
    rather than for a file the assessed party wrote. The input is 40 kB -- well inside the cap
    `read_bounded_bytes` enforces -- which is why a byte cap does not close this and naming the
    exception does.
    """
    path_of, reason, issue_code = HOSTILE_YAML_INPUTS[case]
    bundle = _bundle(tmp_path)
    path_of(bundle).write_text(_compare_doubles.NESTED_PAST_THE_RECURSION_LIMIT, encoding="utf-8")

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [issue_code]
    assert payload["data"]["result"] is None
    assert reason in payload["issues"][0]["message"]


@pytest.mark.parametrize("case", sorted(HOSTILE_YAML_INPUTS), ids=sorted(HOSTILE_YAML_INPUTS))
def test_an_input_built_out_of_yaml_aliases_is_refused_by_name(tmp_path, case, capsys):
    """The other half, for the same six inputs -- and the half the byte cap and the depth catch both
    miss.

    An alias bomb is two levels deep and parses in microseconds, because PyYAML shares the aliased
    node rather than copying it; what comes back is a DAG that `assessment_schema.validate_data`
    walks as a tree. Measured through this verb before `reading._AliasFreeLoader` existed: 0.16 s
    for the unmodified bundle, 1.56 s with a seven-level map, 12.24 s at eight, out of 558 bytes --
    and four more lines is upward of a day. So this is a **timed** assertion as much as a named one:
    the twelve-level document here is ~10**4 times the eight-level measurement, so any regression
    that lets it reach the validator does not fail this test, it never finishes it.

    Refused under each input's own `not_yaml` reason and not a new one: `ConstructorError` is a
    `yaml.YAMLError`, so the refusal lands where a malformed document already landed and no closed
    vocabulary grew a term.
    """
    path_of, reason, issue_code = HOSTILE_YAML_INPUTS[case]
    bundle = _bundle(tmp_path)
    path_of(bundle).write_text(_compare_doubles.ALIAS_FAN_OUT_BOMB, encoding="utf-8")

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [issue_code]
    assert payload["data"]["result"] is None
    assert reason in payload["issues"][0]["message"]


def test_a_fact_manifest_that_cannot_be_read_is_refused_under_its_own_reason(tmp_path, capsys):
    """The manifest is the one input `--contract` reaches *through* rather than naming, so its two
    read refusals had no driver at all -- and `_read_document`'s `unreadable`/`not_yaml` labels
    could have been swapped between the contract, the manifest and the policy with nothing
    failing."""
    bundle = _bundle(tmp_path)
    manifest = bundle.contract.parent / "fact-manifest.yaml"
    manifest.unlink()
    manifest.mkdir()

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_MANIFEST_UNREADABLE in payload["issues"][0]["message"]
    assert str(tmp_path) not in json.dumps(payload)


def test_a_fact_manifest_that_is_not_yaml_is_refused_under_its_own_reason(tmp_path, capsys):
    bundle = _bundle(tmp_path)
    (bundle.contract.parent / "fact-manifest.yaml").write_text(
        "facts: [unclosed\n", encoding="utf-8"
    )

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_MANIFEST_NOT_YAML in payload["issues"][0]["message"]


def _refusal(argv, capsys) -> str:
    """The message of the one issue of a refused comparison."""
    code, payload, err = json_run(argv, capsys)
    assert (code, err) == (cli_main.EXIT_ISSUE, "")
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    return payload["issues"][0]["message"]


@pytest.mark.parametrize("value", [["forbid"], {"forbid": 1}, None, 1])
def test_a_policy_whose_entity_policy_is_not_a_name_is_refused(bundle, value, capsys):
    policy = yaml.safe_load(bundle.policy.read_text(encoding="utf-8"))
    policy["test_cases"][policy["test_case_id"]]["unexpected_entity_policy"] = value
    write_yaml(bundle.policy, policy)

    assert comparison.REASON_POLICY_MALFORMED in _refusal(bundle.argv(), capsys)


def test_a_policy_whose_test_cases_are_not_all_named_by_strings_is_refused(bundle, capsys):
    policy = yaml.safe_load(bundle.policy.read_text(encoding="utf-8"))
    policy["test_case_id"] = "TC-ELSEWHERE"
    policy["test_cases"][1] = {}
    write_yaml(bundle.policy, policy)

    assert comparison.REASON_UNKNOWN_TEST_CASE in _refusal(bundle.argv(), capsys)


@pytest.mark.parametrize("tags", [7, None])
def test_a_fact_whose_tags_are_not_a_list_names_no_source(bundle, tags, capsys):
    _add_fact(bundle, INTERFACE_FACT + "2", tags=tags)

    assert expected.REASON_UNKNOWN_SOURCE_TAG in _refusal(bundle.argv(), capsys)


def test_a_fact_of_another_kind_may_have_any_id(bundle, capsys):
    # The comparison is not about it, so what stands for its id is not this verb's to judge.
    _add_fact(bundle, ["not", "an", "id"], fact_kind="something-else")

    code, payload, err = json_run(bundle.argv(), capsys)

    assert (code, err, payload["issues"]) == (cli_main.EXIT_SUCCESS, "", [])


def test_a_contract_behind_a_link_that_cannot_be_read_is_refused(
    bundle, unreadable_links, tmp_path, capsys
):
    link = tmp_path / "unreadable.yaml"
    link.symlink_to(bundle.contract)

    message = _refusal(bundle.argv(**{"--contract": link}), capsys)

    assert comparison.REASON_CONTRACT_UNREADABLE in message
    assert str(tmp_path) not in message


def test_a_result_the_committed_schema_rejects_is_refused_rather_than_printed():
    """The guard that keeps an invalid artifact out of an evidence bundle, and it had never run.

    `build_result` validates what it built for the reason `record.build_record` does: a caller must
    never be handed a document that looks like the committed artifact and is not one. It is this
    project's own defect rather than an operator condition, which is exactly why printing it anyway
    would be the worse failure.
    """
    digests = dict.fromkeys(
        ("candidate", "contract", "identity_map", "validation_record", "policy"), "0" * 64
    )

    assert comparison.build_result(results=[], digests=digests)["results"] == []

    with pytest.raises(comparison.ComparisonError) as refusal:
        comparison.build_result(
            results=[{"kind": "not-an-architecture-finding-kind", "finding": {}}], digests=digests
        )

    assert refusal.value.reason == comparison.REASON_RESULT_INVALID
    assert comparison.RESULT_SCHEMA_NAME in refusal.value.detail


def test_the_broken_input_table_names_reasons_the_module_declares():
    """Non-vacuity for the three parametrizations above: every reason in the table is a member of
    the closed set, so a typo is a failure here rather than a substring assertion that quietly
    matches nothing."""
    named = {reason for entry in BROKEN_INPUTS.values() for reason in entry[1:]}

    assert named <= comparison.COMPARISON_REFUSAL_REASONS
    assert len(named) == 12


def test_a_missing_join_configuration_is_refused_rather_than_crashing(tmp_path, capsys):
    """The join is not one of the five paths an operator types -- `compare` finds it beside the
    contract -- and it was the one input whose loader's exception was not wrapped.

    `ExpectedProjectionError` is not a `ComparisonError`, so it escaped `_compare` (which catches
    `LoadError` and `ComparisonError`) to the exit-3 backstop, which prints a traceback naming the
    operator's absolute filesystem path: the one thing every refusal message in this package is
    written to prevent, and the opposite of what §5.3 promises.
    """
    bundle = _bundle(tmp_path)
    bundle.join.unlink()

    code, payload, err = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert expected.REASON_JOIN_UNREADABLE in payload["issues"][0]["message"]
    assert err == ""
    assert str(tmp_path) not in json.dumps(payload)


@pytest.mark.parametrize("broken", ["identity_map", "join"], ids=["identity-map", "join"])
def test_an_input_authored_against_another_reference_is_refused(tmp_path, broken, capsys):
    """Both documents carry `reference_id`/`reference_version`, and the identity-map schema says
    those fields "bind an instance to one contract and one declared capability" -- only the
    capability half was ever enforced.

    The realistic case is a map left over from an earlier frozen version of the same reference,
    where most `canonical_id`s still match and the ones that do not read exactly like findings about
    the candidate.
    """
    bundle = _bundle(tmp_path)
    path = getattr(bundle, broken)
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["reference_id"] = "some-other-reference"
    document["reference_version"] = "9.9.9"
    write_yaml(path, document)

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_REFERENCE_MISMATCH in payload["issues"][0]["message"]
    assert "some-other-reference" in payload["issues"][0]["message"]


def test_a_contract_fact_the_join_cannot_reach_is_refused_rather_than_left_unassessed(
    tmp_path, capsys
):
    """`coverage_shortfall` existed, was correct, and was called by nothing at runtime.

    A fact the contract selects and the reference's own documents do not supply simply never reached
    the expected projection, so no `missing-required-entity` could be raised for it and the run
    reported success -- while the mirror-image condition (the map cites an id the manifest lacks)
    emitted an `assessability` finding. `coverage_exceptions` exists precisely so a shortfall is
    *declared*; an undeclared one is refused, exactly as a stale manifest is.
    """
    bundle = _bundle(tmp_path)
    unreachable = "architecture:arxml-graph-entity:interface/authored/Nowhere"
    _add_fact(bundle, unreachable)

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_COVERAGE_SHORTFALL in payload["issues"][0]["message"]
    assert unreachable in payload["issues"][0]["message"]


def test_a_declared_coverage_exception_is_not_a_shortfall(tmp_path, capsys):
    """The other half, and the non-vacuity of the refusal above: the very same unreachable fact,
    named in the join's `coverage_exceptions`, is a declared cost rather than a silent one and the
    comparison runs."""
    bundle = _bundle(tmp_path)
    unreachable = "architecture:arxml-graph-entity:interface/authored/Nowhere"
    _add_fact(bundle, unreachable)
    join = yaml.safe_load(bundle.join.read_text(encoding="utf-8"))
    join["coverage_exceptions"] = [
        {"canonical_id": unreachable, "reason": "this fixture's reference declares no such thing."}
    ]
    write_yaml(bundle.join, join)

    code, payload, err = json_run(bundle.argv(), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["result"]["results"] == []


def test_a_reference_document_that_cannot_be_read_is_not_reported_against_the_candidate(
    tmp_path, capsys
):
    """The reference's own ARXML is read through the same `candidate.read_projection` the candidate
    goes through, and its `LoadError` used to propagate unwrapped -- so `_compare` mapped it to
    `arxml-document-unreadable` located at `--candidate`, reporting a failure against the one
    document that was fine."""
    bundle = _bundle(tmp_path)
    (bundle.contract.parent.parent / "arch" / "authored.arxml").unlink()

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    message = payload["issues"][0]["message"]
    assert expected.REASON_REFERENCE_UNREADABLE in message
    # It names the join's own tag and relative path, not an absolute one and not the candidate.
    assert "'authored'" in message and "arch/authored.arxml" in message
    assert str(tmp_path) not in json.dumps(payload)


def test_a_contract_declaring_no_such_capability_is_refused(tmp_path, capsys):
    """The comparator implements one *declared* capability. A contract that declares no
    architecture-graph oracle asked for no such comparison, and running one anyway would produce
    findings against a capability nobody claimed."""
    bundle = _bundle(tmp_path)
    contract = yaml.safe_load(bundle.contract.read_text(encoding="utf-8"))
    contract["oracle_capabilities"][0]["capability_id"] = "symbol-table-diff"
    write_yaml(bundle.contract, contract)

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_CAPABILITY_NOT_DECLARED in payload["issues"][0]["message"]


def test_a_stale_fact_manifest_is_refused(tmp_path, capsys):
    """The contract's own `fact_manifest_ref.content_hash` is what binds a contract to the facts it
    was authored against; a manifest whose bytes are not those describes a different set of them."""
    bundle = _bundle(tmp_path)
    manifest = bundle.contract.parent / "fact-manifest.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_MANIFEST_STALE in payload["issues"][0]["message"]


def test_a_join_selecting_a_fact_kind_the_capability_does_not_compare_is_refused(tmp_path, capsys):
    """The contract's `compares_fact_kinds` was bound to nothing.

    `_check_contract` checked that the capability was *declared*, `_check_reference` checked the
    reference id and version, the join loader accepts any non-empty string as a `fact_kind`, and the
    expected projection selects manifest facts solely by that string. So a stale or mistyped
    `architecture-join.yaml` could narrow the expected side -- or empty it, which reads as a
    candidate with nothing missing -- while passing every check the comparator made.
    """
    bundle = _bundle(tmp_path)
    join = yaml.safe_load(bundle.join.read_text(encoding="utf-8"))
    join["fact_kind"] = "symbol"
    write_yaml(bundle.join, join)

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    message = payload["issues"][0]["message"]
    assert comparison.REASON_FACT_KIND_NOT_COMPARED in message
    assert "'symbol'" in message and "'arxml-graph-entity'" in message


def test_the_binding_is_to_this_capabilitys_kinds_and_not_to_any_declared_in_the_contract(
    tmp_path, capsys
):
    """A contract may declare a symbol-table oracle beside this one.

    A fact kind *that* capability compares is not a fact kind this one does, so the check reads the
    entry whose `capability_id` matches rather than the union across the contract -- otherwise a
    second declared capability would silently widen what the architecture join may select.
    """
    bundle = _bundle(tmp_path)
    contract = yaml.safe_load(bundle.contract.read_text(encoding="utf-8"))
    contract["oracle_capabilities"].append(
        {
            "capability_id": "symbol-table-diff",
            "description": "Compares emitted linkable symbols against the expected symbol table.",
            "compares_fact_kinds": ["symbol"],
        }
    )
    write_yaml(bundle.contract, contract)
    join = yaml.safe_load(bundle.join.read_text(encoding="utf-8"))
    join["fact_kind"] = "symbol"
    write_yaml(bundle.join, join)

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert comparison.REASON_FACT_KIND_NOT_COMPARED in payload["issues"][0]["message"]


def test_a_symlinked_contract_reads_its_join_from_the_same_tree_as_its_reference(tmp_path, capsys):
    """One argument, resolved once, and every path derived from that one value.

    The reference root was `Path(contract).resolve().parent.parent` and the join was
    `Path(contract).parent / "architecture-join.yaml"` -- so a symlinked `--contract` took the
    manifest and the reference ARXML from the resolved reference tree and the join configuration
    from the symlink's own directory. That is two references in one comparison, and the join is
    precisely the document that says which facts are selected and which are excepted from coverage.

    The decoy join beside the symlink is what makes the assertion non-vacuous: it is authored
    against another reference, so reading it would refuse under `reference-mismatch` instead of
    comparing.
    """
    bundle = _bundle(tmp_path)
    link_dir = tmp_path / "link"
    link_dir.mkdir()
    link = link_dir / "reference-project-contract.yaml"
    link.symlink_to(bundle.contract)
    decoy = yaml.safe_load(bundle.join.read_text(encoding="utf-8"))
    decoy["reference_id"] = "some-other-reference"
    write_yaml(link_dir / comparison.JOIN_FILE_NAME, decoy)

    code, payload, err = json_run(bundle.argv(**{"--contract": link}), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["result"]["results"] == []


def test_every_refusal_reason_maps_to_one_of_the_two_codes():
    """The command surface derives a refusal's code from a declared set rather than from a chain of
    comparisons, so a reason added later cannot silently land in neither bucket."""
    assert comparison.PROVENANCE_REASONS <= comparison.COMPARISON_REFUSAL_REASONS
    assert comparison.COMPARISON_REFUSAL_REASONS - comparison.PROVENANCE_REASONS
