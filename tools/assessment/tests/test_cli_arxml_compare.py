"""`xavet arxml compare` unit tests.

The verb is thin, exactly as `validate` and `read` are, and most of this suite is about the two
places it is *not*: what it refuses, and what it stamps. Everything else -- which documents are
read, how the expected side is derived, what a difference is and which conditions become findings --
is `tools/assessment/compare/`'s, and is driven by that package's own five suites.

Five families:

1. **The signature.** Five inputs, all required, all named on the command line: the candidate, the
   contract, the identity map, the schema-validation record and the per-test policy. No output path
   (the result is printed and nothing is written), no schema option (comparing is not validating)
   and nothing that could take an input from a workspace.

2. **The artifact.** One `architecture-comparison-result` document that validates against the
   committed schema, with every `finding` inside it validating against `finding.schema.json` --
   including the three places that schema is tighter than it looks: a closed `scope_entry`, a closed
   `ref_kind` and a required `source_refs`.

3. **What is refused, and what is merely reported.** A comparison whose input provenance is unknown
   is refused under its own code: no record, a record naming no such document, one filing it with no
   digest, one whose digest is other bytes. A record reporting `invalid` **or** `blocked` is the
   opposite case -- the comparison proceeds and emits `validation-not-clean` -- and `blocked` is the
   *ordinary* path, because the licensed schema is gitignored and CI has no validator at all.

4. **Where the candidate is looked up.** By the record's own directory, which is what
   `$defs.document_key` says its keys are stated against. Not the current directory, not the
   repository root, and not the `--candidate` argument as typed: a SUT export outside this
   repository has no repository-relative key, and that is the ordinary case.

5. **Determinism.** Two runs with the same injected clock produce identical bytes, and a finding's
   id is a function of its content rather than of the run -- a digest, not a counter and not a
   random value. `applicability.to_finding` is reused verbatim for the attribution;
   `applicability.finding_draft_key` is not reusable here at all, and this suite proves that by
   calling it.

Exit codes and the refusals behind them have their own file, `test_cli_arxml_compare_exit_codes.py`.

The fixtures are built in `_cli_arxml_compare.py` rather than committed: Task 8 owns the committed
seeded-defect bundles, and a suite about the *command surface* needs a reference small enough that
what it asserts is legible. The synthetic reference is two entities in one document, with a
contract, a fact manifest and a join configuration authored around them -- which is also what makes
"the comparator holds no reference knowledge" visible: nothing in `tools/assessment/compare/` had to
learn about it.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json

import pytest
import yaml

from tools.assessment import applicability
from tools.assessment.arxml import loading
from tools.assessment.compare import comparison, oracle
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_doubles import (
    ASSESSMENT_DIR,
    issue_codes,
    json_run,
    run_cli,
    verb_options,
)
from tools.assessment.tests._cli_arxml_compare import (
    DOCUMENT,
    RENAMED_DOCUMENT,
    TEST_CASE,
    UNKNOWN_KEYS,
    _bundle,
    _identity_map,
    _record,
)
from tools.assessment.tests._compare_doubles import document_entry
from tools.assessment.workbench import workspace
from tools.assessment.workbench.cli import arxml_commands
from tools.assessment.workbench.cli import main as cli_main

RESULT_SCHEMA = ASSESSMENT_DIR / "schemas" / "architecture-comparison-result.schema.json"
FINDING_SCHEMA = ASSESSMENT_DIR / "schemas" / "finding.schema.json"

#: The five inputs, every one of them required and every one of them a path.
REQUIRED_INPUTS = {
    "--candidate",
    "--contract",
    "--identity-map",
    "--validation-record",
    "--policy",
}

#: The verb's own options, exactly. Pinned because an option added here later is either a second way
#: to name one of the five inputs -- which is what "nothing comes from a workspace" forbids -- or a
#: way to ask this verb for a verdict, which this milestone deliberately does not produce.
#:
#: `--detected-at` is the one option that is neither, and it is optional: it names no input and asks
#: for no verdict, it pins the single value in the result that is not a function of the five inputs.
#: It is spelled as `plan build`'s is, and it exists so that the determinism this verb's result
#: already has is reachable from a **command line** -- an operator assembling an evidence bundle
#: cannot monkeypatch a library clock.
EXPECTED_OPTIONS = REQUIRED_INPUTS | {"--detected-at"}

#: The same document with one extra element declared **twice**, so `/Sut/Vendor` lands in
#: `duplicate_entities` and the identity map binds it to nothing. It is the exact shape a review
#: found produced no finding at all: the difference filed it under `unexpected`, and an allow-list
#: naming the key waived that -- the only statement about it there was.
DUPLICATED_DOCUMENT = DOCUMENT.replace(
    """        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Dt</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
""",
    """        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Dt</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Vendor</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Vendor</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
""",
)

#: The key `DUPLICATED_DOCUMENT` declares twice.
DUPLICATED_KEY = "/Sut/Vendor"


@pytest.fixture(scope="module")
def result_validator():
    return _arxml_doubles.schema_validator(RESULT_SCHEMA)


@pytest.fixture(scope="module")
def finding_validator():
    return _arxml_doubles.schema_validator(FINDING_SCHEMA)


# --------------------------------------------------------------------------
# The signature: five inputs, and nothing that could name a sixth.
# --------------------------------------------------------------------------


def test_the_compare_verb_is_registered_beside_validate_and_read():
    """A sibling verb rather than an option on either: it consumes what both of the others
    establish, and an option on one of them would make a verb that sometimes concludes something
    about a document and sometimes does not."""
    assert set(_arxml_doubles.verb_parsers()) == {"validate", "read", "compare"}


def test_the_verb_offers_exactly_the_five_inputs_a_comparison_needs_and_the_clock():
    assert verb_options("compare") == EXPECTED_OPTIONS


def test_the_verb_offers_no_output_path_and_no_schema_option():
    """It reads five files and writes none, and no official schema is involved in a comparison --
    what is known about the document's validity arrives as a record. Stated over the option
    *spellings*, so an `--out-result` or a `--schema-dir` arriving under any name fails here."""
    options = verb_options("compare")

    assert not [option for option in options if option.startswith("--out")]
    assert not [option for option in options if "schema" in option]


def test_every_input_is_required(bundle):
    for option in REQUIRED_INPUTS:
        argv = bundle.argv()
        index = argv.index(option)
        with pytest.raises(SystemExit) as refusal:
            cli_main.build_parser().parse_args(argv[:index] + argv[index + 2 :])
        assert refusal.value.code == cli_main.EXIT_USAGE


def test_the_whole_signature_parses_into_five_paths(bundle):
    parsed = cli_main.build_parser().parse_args(bundle.argv())

    assert parsed.candidate == bundle.candidate
    assert parsed.contract == bundle.contract
    assert parsed.identity_map == bundle.identity_map
    assert parsed.validation_record == bundle.validation_record
    assert parsed.policy == bundle.policy


def test_a_missing_input_is_a_usage_error_and_writes_only_to_stderr(bundle, capsys):
    code, out, err = run_cli(
        [token for token in bundle.argv() if token not in ("--policy", str(bundle.policy))],
        capsys,
    )

    assert code == cli_main.EXIT_USAGE
    assert out == ""
    assert err != ""


# --------------------------------------------------------------------------
# The artifact: the committed result shape, and the committed finding shape.
# --------------------------------------------------------------------------


def test_a_comparison_emits_a_result_validating_against_the_committed_schema(
    bundle, result_validator, capsys
):
    code, payload, err = json_run(bundle.argv(), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert _arxml_doubles.all_errors(result_validator, payload["data"]["result"]) == []
    assert payload["data"]["result"]["schema_version"] == "1"


def test_every_finding_validates_against_the_committed_finding_schema(
    tmp_path, finding_validator, capsys
):
    """Driven from a bundle that produces findings of several kinds at once -- an empty `results`
    would satisfy a sweep over it exactly as well as a correct one would."""
    bundle = _bundle(
        tmp_path, document=RENAMED_DOCUMENT, outcome="blocked", reason="validator-unavailable"
    )
    _, payload, _ = json_run(bundle.argv(), capsys)

    findings = [entry["finding"] for entry in payload["data"]["result"]["results"]]
    assert len(findings) >= 3
    for finding in findings:
        assert _arxml_doubles.all_errors(finding_validator, finding) == []
        # The three places `finding.schema.json` is tighter than it looks, asserted on the artifact
        # rather than only on the draft the oracle produced.
        assert finding["affected_scope"] == [{"layer": "architecture"}]
        assert finding["source_refs"] == [{"ref_kind": "test-case", "ref": TEST_CASE}]
        assert finding["finding_status"] == "open"


def test_the_result_carries_a_digest_of_every_one_of_the_five_inputs(bundle, capsys):
    """Digests rather than paths: a path names the machine a comparison ran on, and this document
    travels into reports and evidence bundles."""
    _, payload, _ = json_run(bundle.argv(), capsys)
    inputs = payload["data"]["result"]["inputs"]

    assert set(inputs) == {
        "candidate",
        "contract",
        "identity_map",
        "validation_record",
        "policy",
    }
    assert inputs["candidate"] == loading.document_digest(bundle.candidate)
    for name, path in (
        ("contract", bundle.contract),
        ("identity_map", bundle.identity_map),
        ("validation_record", bundle.validation_record),
        ("policy", bundle.policy),
    ):
        assert inputs[name] == hashlib.sha256(path.read_bytes()).hexdigest(), name


def test_the_verb_writes_nothing(bundle, capsys):
    before = sorted(path.name for path in bundle.work.iterdir())
    json_run(bundle.argv(), capsys)

    assert sorted(path.name for path in bundle.work.iterdir()) == before


# --------------------------------------------------------------------------
# The policy input: the test case, the policy in force and the allow-list.
# --------------------------------------------------------------------------


def test_the_policy_supplies_the_test_case_every_finding_cites(tmp_path, capsys):
    """`source_refs` is required with `minItems: 1` and `test-case` is the only ref kind a
    comparison legitimately cites, which is where the `test_case_id` requirement comes from."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    _, payload, _ = json_run(bundle.argv(), capsys)

    refs = {
        tuple(sorted(ref.items()))
        for entry in payload["data"]["result"]["results"]
        for ref in entry["finding"]["source_refs"]
    }
    assert refs == {(("ref", TEST_CASE), ("ref_kind", "test-case"))}


def test_an_allow_listed_key_declared_twice_is_still_reported(tmp_path, capsys):
    """The route a review found open, closed end to end through the real verb.

    `/Sut/Vendor` is declared twice by the candidate, the identity map binds it to nothing, and the
    assessor's allow-list names it. Every statement that used to cover such a key was contingent:
    the difference filed it under `unexpected` and the allow-list waived that, and
    `identity-collision` cannot be said about a key no `canonical_id` is bound to -- so the
    comparison produced **zero** findings. It now produces exactly one, and the `unexpected-entity`
    stays waived, because an allow-list says an entity is permitted and does not say that declaring
    it twice is.
    """
    bundle = _bundle(
        tmp_path,
        document=DUPLICATED_DOCUMENT,
        test_cases={
            TEST_CASE: {
                "unexpected_entity_policy": "allow-listed",
                "allow_list": list(UNKNOWN_KEYS) + [DUPLICATED_KEY],
            }
        },
    )

    code, payload, err = json_run(bundle.argv(), capsys)

    # A finding, not a refusal: the comparison ran, and one issue per finding is what makes the
    # verb exit 1 without the operator having to read the JSON.
    assert (code, err) == (cli_main.EXIT_ISSUE, "")
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_FINDING]
    results = payload["data"]["result"]["results"]
    assert [entry["kind"] for entry in results] == ["duplicate-declaration"]
    assert results[0]["finding"]["description"].startswith(f"{DUPLICATED_KEY}: ")
    assert results[0]["finding"]["finding_category"] == "artifact"


@pytest.mark.parametrize("unexpected_entity_policy", ["forbid", "report-only", "allow-listed"])
def test_the_duplicate_finding_survives_every_policy_the_catalog_admits(
    tmp_path, capsys, unexpected_entity_policy
):
    """Parameterized over the policies rather than asserted once, because the defect was not that
    one policy was wrong -- it was that the reporting of a duplicated key went through a producer a
    policy could reach at all."""
    bundle = _bundle(
        tmp_path,
        document=DUPLICATED_DOCUMENT,
        test_cases={
            TEST_CASE: {
                "unexpected_entity_policy": unexpected_entity_policy,
                "allow_list": list(UNKNOWN_KEYS) + [DUPLICATED_KEY],
            }
        },
    )

    _, payload, _ = json_run(bundle.argv(), capsys)

    kinds = [entry["kind"] for entry in payload["data"]["result"]["results"]]
    assert kinds.count("duplicate-declaration") == 1


def test_the_policy_supplies_the_allow_list_the_allow_listed_policy_consumes(tmp_path, capsys):
    """The same bundle twice, differing only in whether the allow-list names the two entities the
    contract does not select. Non-vacuity by mutation: dropping the allow-list is what makes the
    findings appear."""
    named = _bundle(tmp_path / "named")
    unnamed = _bundle(
        tmp_path / "unnamed",
        test_cases={TEST_CASE: {"unexpected_entity_policy": "allow-listed", "allow_list": []}},
    )

    named_code, named_payload, _ = json_run(named.argv(), capsys)
    unnamed_code, unnamed_payload, _ = json_run(unnamed.argv(), capsys)

    assert (named_code, named_payload["data"]["result"]["results"]) == (
        cli_main.EXIT_SUCCESS,
        [],
    )
    assert unnamed_code == cli_main.EXIT_ISSUE
    assert [entry["kind"] for entry in unnamed_payload["data"]["result"]["results"]] == [
        "unexpected-entity"
    ] * len(UNKNOWN_KEYS)


def test_the_policy_in_force_travels_in_the_findings_description(tmp_path, capsys):
    """`forbid` and `report-only` both emit and differ in what the finding *says*:
    `finding.schema.json` carries no severity field and this milestone consumes that contract rather
    than amending it."""
    payloads = {}
    for policy in ("forbid", "report-only"):
        bundle = _bundle(
            tmp_path / policy,
            test_cases={TEST_CASE: {"unexpected_entity_policy": policy}},
        )
        _, payloads[policy], _ = json_run(bundle.argv(), capsys)

    for policy, payload in payloads.items():
        descriptions = [
            entry["finding"]["description"]
            for entry in payload["data"]["result"]["results"]
            if entry["kind"] == "unexpected-entity"
        ]
        assert len(descriptions) == len(UNKNOWN_KEYS)
        assert all(policy in description for description in descriptions)


def test_a_declared_test_case_stating_no_policy_gets_the_strictest_one(tmp_path, capsys):
    """An omitted `unexpected_entity_policy` defaults to `forbid` rather than to nothing: a default
    that suppressed would make an unstated field the weakest setting there is, and the safe
    direction to fail in is the one that reports."""
    bundle = _bundle(tmp_path, test_cases={TEST_CASE: {}})
    code, payload, _ = json_run(bundle.argv(), capsys)

    kinds = [entry["kind"] for entry in payload["data"]["result"]["results"]]
    assert code == cli_main.EXIT_ISSUE
    assert kinds == ["unexpected-entity"] * len(UNKNOWN_KEYS)
    assert all(
        "forbid" in entry["finding"]["description"]
        for entry in payload["data"]["result"]["results"]
    )


def test_a_test_case_id_naming_no_declared_test_case_is_refused(tmp_path, capsys):
    """A `source_ref` citing nothing is a citation in form only, so the id is checked to name a test
    case the policy declares -- the same code-level existence check `catalog_loader
    .unknown_criterion_refs` makes for a criterion ref, which `finding.schema.json` likewise
    validates only as a non-empty string."""
    bundle = _bundle(tmp_path, test_case_id="TC-TYPO")
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert comparison.REASON_UNKNOWN_TEST_CASE in payload["issues"][0]["message"]
    assert "TC-TYPO" in payload["issues"][0]["message"]
    # And the check is the module's own function, not a side effect of the refusal.
    assert comparison.known_test_case_ids(
        yaml.safe_load(bundle.policy.read_text(encoding="utf-8"))
    ) == {TEST_CASE}


def test_a_policy_naming_another_capability_is_refused(tmp_path, capsys):
    """A contract may declare several oracle capabilities over different fact kinds; running one
    comparison under another's policy would judge an artifact by rules nobody wrote for it."""
    bundle = _bundle(tmp_path, capability_id="symbol-table-diff")
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_REFUSED]
    assert "symbol-table-diff" in payload["issues"][0]["message"]


# --------------------------------------------------------------------------
# The validation record: what is refused, and what is reported.
# --------------------------------------------------------------------------


def test_a_missing_validation_record_is_a_refusal_under_its_own_code(bundle, capsys):
    """`read` establishes nothing about a document's validity, so requiring a digest-matched record
    is what turns a composition rule stated in six documents into a data dependency."""
    bundle.validation_record.unlink()
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert payload["data"]["result"] is None


def test_a_record_describing_other_bytes_is_a_refusal_under_the_same_code(bundle, capsys):
    """A record about some other document's bytes establishes nothing about these, and a comparison
    performed anyway would produce an artifact that looks like an assessment of this document."""
    _record(
        bundle.validation_record,
        documents={"candidate.arxml": document_entry("0" * 64)},
    )
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert comparison.REASON_CANDIDATE_DIGEST_MISMATCH in payload["issues"][0]["message"]


def test_a_record_filing_the_candidate_with_no_digest_refuses_under_the_same_code(bundle, capsys):
    """The schema permits `document_digest: null` for a document that could not be opened at all.
    Identity cannot be established from it, so it refuses exactly as a mismatch does -- and a
    `document-unreadable` record contradicts the successful read that got this far in any case."""
    _record(
        bundle.validation_record,
        documents={
            "candidate.arxml": document_entry(None, outcome="blocked", reason="document-unreadable")
        },
    )
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert comparison.REASON_CANDIDATE_DIGEST_UNKNOWN in payload["issues"][0]["message"]


def test_a_record_naming_no_such_document_refuses_under_the_same_code(bundle, capsys):
    _record(
        bundle.validation_record,
        documents={"other.arxml": document_entry(loading.document_digest(bundle.candidate))},
    )
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert comparison.REASON_CANDIDATE_NOT_RECORDED in payload["issues"][0]["message"]


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [("invalid", None), ("blocked", "validator-unavailable")],
    ids=["invalid", "blocked"],
)
def test_an_invalid_or_blocked_record_lets_the_comparison_proceed(
    tmp_path, outcome, reason, capsys
):
    """`blocked` is the **ordinary** path: the licensed XSD is gitignored and the default
    install carries no validator, so refusing it would make every comparison outside one machine
    impossible. Both are findings, and the finding carries the reason."""
    bundle = _bundle(tmp_path, outcome=outcome, reason=reason)
    if outcome == "invalid":
        # `invalid` means at least one violation was found; the record's own schema says so.
        _record(
            bundle.validation_record,
            documents={
                "candidate.arxml": document_entry(
                    loading.document_digest(bundle.candidate),
                    outcome="invalid",
                    violations=[
                        {
                            "path": "/AUTOSAR[1]",
                            "kind": "element-not-permitted-here",
                            "location": {"line": 2, "column": 0},
                        }
                    ],
                )
            },
        )
    code, payload, _ = json_run(bundle.argv(), capsys)

    results = payload["data"]["result"]["results"]
    assert code == cli_main.EXIT_ISSUE
    assert [entry["kind"] for entry in results] == ["validation-not-clean"]
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_FINDING]
    description = results[0]["finding"]["description"]
    assert outcome in description
    assert (reason or "violations: 1") in description


def test_a_record_that_is_not_a_record_refuses_rather_than_being_read_loosely(bundle, capsys):
    bundle.validation_record.write_text("documents: []\n", encoding="utf-8")
    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]


# --------------------------------------------------------------------------
# Where the candidate is looked up inside the record.
# --------------------------------------------------------------------------


def test_the_candidate_is_located_by_the_records_own_directory(tmp_path, monkeypatch, capsys):
    """`$defs.document_key` says the keys are stated against "the directory the record's keys are
    stated against" -- the record's own directory. Driven from a *different* current directory, with
    the record one level down from it, so a lookup keyed on the current directory or on the argument
    as typed would miss."""
    bundle = _bundle(tmp_path)
    nested = bundle.work / "records"
    nested.mkdir()
    (nested / "candidate.arxml").write_text(DOCUMENT, encoding="utf-8")
    beside = _record(
        nested / "arxml-schema-validation.record.yaml",
        documents={"candidate.arxml": document_entry(loading.document_digest(bundle.candidate))},
    )
    monkeypatch.chdir(tmp_path)

    code, payload, err = json_run(
        bundle.argv(**{"--validation-record": beside, "--candidate": nested / "candidate.arxml"}),
        capsys,
    )

    # The positive half: the key resolves against the record's own directory, from a current
    # directory two levels above it and with the candidate named by an absolute path.
    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["result"]["results"] == []

    # The negative half, and the one that discriminates: the same document, filed under the key the
    # *current directory* would give it. A lookup keyed on the current directory would find it; one
    # keyed on the record's own directory does not, and refuses.
    _record(
        beside,
        documents={
            "work/records/candidate.arxml": document_entry(
                loading.document_digest(bundle.candidate)
            )
        },
    )
    code, payload, _ = json_run(
        bundle.argv(**{"--validation-record": beside, "--candidate": nested / "candidate.arxml"}),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert comparison.REASON_CANDIDATE_NOT_RECORDED in payload["issues"][0]["message"]


def test_a_relative_candidate_argument_is_keyed_from_the_process_directory(
    tmp_path, monkeypatch, capsys
):
    """One bundle, named two ways, has to give one key.

    `record.document_key` reads a relative path as relative to the base it is *given*, which is
    right for `validate` (whose base is the current directory) and wrong here (whose base is the
    record's own directory). So `--candidate export/candidate.arxml` was keyed as
    `export/candidate.arxml` -- the argument as typed, which is exactly what §4.6 and this module's
    docstring say the key is not -- and a valid bundle was refused as unrecorded on the strength of
    how the operator spelled the path.
    """
    bundle = _bundle(tmp_path)
    export = tmp_path / "export"
    export.mkdir()
    moved = export / "candidate.arxml"
    moved.write_text(DOCUMENT, encoding="utf-8")
    record = _record(
        export / "arxml-schema-validation.record.yaml",
        documents={"candidate.arxml": document_entry(loading.document_digest(moved))},
    )

    absolute_code, absolute_payload, _ = json_run(
        bundle.argv(**{"--candidate": moved, "--validation-record": record}), capsys
    )
    monkeypatch.chdir(tmp_path)
    relative_code, relative_payload, _ = json_run(
        bundle.argv(**{"--candidate": "export/candidate.arxml", "--validation-record": record}),
        capsys,
    )

    assert absolute_code == relative_code == cli_main.EXIT_SUCCESS
    assert absolute_payload["data"]["result"] == relative_payload["data"]["result"]
    assert comparison.candidate_document_key(moved, record) == "candidate.arxml"


def test_a_candidate_outside_the_records_directory_has_no_key_and_is_refused(tmp_path, capsys):
    """The ordinary case for a SUT export, and the reason the base is the record's directory rather
    than the repository root: a document outside the tree the record describes has no key in it."""
    bundle = _bundle(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    moved = elsewhere / "candidate.arxml"
    moved.write_text(DOCUMENT, encoding="utf-8")

    code, payload, _ = json_run(bundle.argv(**{"--candidate": moved}), capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_COMPARISON_UNVERIFIED_CANDIDATE]
    assert comparison.REASON_CANDIDATE_UNLOCATABLE in payload["issues"][0]["message"]
    # And the refusal names the file, never the directory it was read from.
    assert str(elsewhere) not in json.dumps(payload)


def test_the_candidate_key_is_relative_to_the_record_and_not_to_the_repository_root(tmp_path):
    """The unit statement behind the two cases above: one function, two bases, two answers."""
    bundle = _bundle(tmp_path)

    assert (
        comparison.candidate_document_key(bundle.candidate, bundle.validation_record)
        == "candidate.arxml"
    )
    with pytest.raises(comparison.ComparisonError) as refusal:
        comparison.candidate_document_key(bundle.candidate, tmp_path / "ref" / "nothing.yaml")
    assert refusal.value.reason == comparison.REASON_CANDIDATE_UNLOCATABLE


# --------------------------------------------------------------------------
# Stamping, ids and determinism.
# --------------------------------------------------------------------------


def test_stamping_reuses_the_shared_attribution_helper(tmp_path, capsys):
    """`applicability.to_finding` was verified to copy a draft's fields verbatim and to impose no
    shape of its own, so it is reused rather than reimplemented beside a second idea of what a
    finding looks like. Asserted by rebuilding one finding through it and comparing."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    _, payload, _ = json_run(bundle.argv(), capsys)
    entry = payload["data"]["result"]["results"][0]

    draft = oracle.KindedFindingDraft(
        kind=entry["kind"],
        draft=applicability.FindingDraft(
            finding_category=entry["finding"]["finding_category"],
            affected_scope=entry["finding"]["affected_scope"],
            description=entry["finding"]["description"],
            source_refs=entry["finding"]["source_refs"],
        ),
    )
    assert entry["finding"] == applicability.to_finding(
        draft.draft,
        finding_id=comparison.finding_id(draft),
        detected_by=comparison.DETECTED_BY,
        detected_at=entry["finding"]["detected_at"],
    )


def test_finding_draft_key_is_not_reusable_for_a_comparison_finding(tmp_path, capsys):
    """The reason this milestone has its own id function, proved by calling the other one: it
    indexes `source_refs` for an `applicability-rule` ref kind and `affected_scope[0]["operation"]`,
    and a comparison finding carries neither."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    _, payload, _ = json_run(bundle.argv(), capsys)
    finding = payload["data"]["result"]["results"][0]["finding"]

    draft = applicability.FindingDraft(
        finding_category=finding["finding_category"],
        affected_scope=finding["affected_scope"],
        description=finding["description"],
        source_refs=finding["source_refs"],
    )
    with pytest.raises((StopIteration, KeyError)):
        applicability.finding_draft_key(draft)


def test_a_finding_id_is_a_function_of_its_content_and_of_nothing_else():
    """A digest, not a counter and not a random value: the same content gives the same id, and any
    change of content -- the kind included -- gives a different one."""
    draft = oracle.KindedFindingDraft(
        kind=oracle.KIND_MISSING_REQUIRED_ENTITY,
        draft=applicability.FindingDraft(
            finding_category="artifact",
            affected_scope=[{"layer": "architecture"}],
            description="a: the contract selects this ports entity.",
            source_refs=[{"ref_kind": "test-case", "ref": TEST_CASE}],
        ),
    )
    same = copy.deepcopy(draft)
    other_description = dataclasses.replace(draft.draft, description="a: something else.")
    other_kind = oracle.KindedFindingDraft(kind=oracle.KIND_FIELD_MISMATCH, draft=draft.draft)

    assert comparison.finding_id(draft) == comparison.finding_id(same)
    assert comparison.finding_id(draft) != comparison.finding_id(
        oracle.KindedFindingDraft(kind=draft.kind, draft=other_description)
    )
    other_refs = dataclasses.replace(
        draft.draft, source_refs=[{"ref_kind": "test-case", "ref": "TC-ARCH-99"}]
    )

    assert comparison.finding_id(draft) != comparison.finding_id(other_kind)
    # `source_refs` too, and not because it is likely to change on its own: the payload is
    # `asdict(draft)` plus the kind, and narrowing it to `{"kind", "description"}` passed every test
    # in this file. Two of the five components were varied; this is the third, and it is the one an
    # operator can change from the outside, by running the same comparison as another test case.
    assert comparison.finding_id(draft) != comparison.finding_id(
        oracle.KindedFindingDraft(kind=draft.kind, draft=other_refs)
    )
    assert comparison.finding_id(draft).startswith(f"{draft.kind}--sha256:")


def test_two_runs_with_the_same_injected_clock_produce_identical_bytes(tmp_path):
    """The property `xavet arxml read` already holds and a re-run of an assessment needs. The clock
    is the only thing that can differ between two runs over the same inputs, so it is injected --
    and with it pinned the two results are equal byte for byte, ids included."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    paths = {
        "candidate": bundle.candidate,
        "contract": bundle.contract,
        "identity_map": bundle.identity_map,
        "validation_record": bundle.validation_record,
        "policy": bundle.policy,
    }
    first = comparison.compare_documents(detected_at="2026-08-21T00:00:00.000000Z", **paths)
    second = comparison.compare_documents(detected_at="2026-08-21T00:00:00.000000Z", **paths)

    assert json.dumps(dict(first.result), sort_keys=True) == json.dumps(
        dict(second.result), sort_keys=True
    )
    assert first.result["results"]


def test_the_verb_takes_its_timestamp_from_the_injectable_clock(tmp_path, monkeypatch, capsys):
    """The command surface reads no clock of its own: pinning the comparator's makes the whole
    invocation reproducible, which is what Task 8's fixtures and Task 9's determinism check need."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    monkeypatch.setattr(comparison, "utc_now_iso", lambda: "2026-08-21T00:00:00.000000Z")

    _, first, _ = json_run(bundle.argv(), capsys)
    _, second, _ = json_run(bundle.argv(), capsys)

    assert first == second
    detected = {entry["finding"]["detected_at"] for entry in first["data"]["result"]["results"]}
    assert detected == {"2026-08-21T00:00:00.000000Z"}


def test_the_clock_can_be_pinned_from_the_command_line(tmp_path, capsys):
    """The same property as above, reachable **without** patching anything.

    The test above pins the library's clock from inside the process, which no operator can do. This
    is the operator's half: `--detected-at` is passed through to `compare_documents` verbatim, and
    every finding of the run carries it.
    """
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)

    argv = bundle.argv() + ["--detected-at", "2026-08-21T00:00:00.000000Z"]

    _, payload, _ = json_run(argv, capsys)

    assert {entry["finding"]["detected_at"] for entry in payload["data"]["result"]["results"]} == {
        "2026-08-21T00:00:00.000000Z"
    }


def test_the_clock_is_optional_and_defaults_to_the_current_instant(bundle, capsys):
    """Optional, unlike the five inputs: a comparison run without it is an ordinary comparison
    stamped with the instant it was made, and only reproducibility asks for more than that."""
    parsed = cli_main.build_parser().parse_args(bundle.argv())

    assert parsed.detected_at is None

    code, payload, _ = json_run(bundle.argv(), capsys)

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["result"]["results"] == []


def test_two_runs_in_two_working_trees_with_the_same_detected_at_print_identical_bytes(
    tmp_path, capsys
):
    """Two independent trees, one command line each, **byte-identical stdout** -- the property an
    evidence bundle carrying a comparison needs, measured where an operator would measure it.

    Two trees rather than two runs in one, because everything a comparison prints has to be a
    function of the five documents' *content*: a digest of each input, keys stated against the
    record's own directory, and finding ids that are digests of their own content. A path that
    leaked into the payload would differ here and nowhere else. `detected_at` is the single value
    that is not derived from the inputs, and it is exactly what the flag pins.
    """
    first_tree = _bundle(tmp_path / "one", document=RENAMED_DOCUMENT)
    second_tree = _bundle(tmp_path / "two", document=RENAMED_DOCUMENT)
    clock = ["--detected-at", "2026-08-21T00:00:00.000000Z"]

    first_code, first_out, _ = run_cli(first_tree.argv() + clock + ["--format", "json"], capsys)
    second_code, second_out, _ = run_cli(second_tree.argv() + clock + ["--format", "json"], capsys)

    assert first_code == second_code == cli_main.EXIT_ISSUE
    assert first_out == second_out
    # Not vacuous: the runs really did produce findings, and the trees really were different.
    assert '"results": []' not in first_out
    assert first_tree.work != second_tree.work


def test_every_finding_is_attributed_to_the_declared_capability(tmp_path, capsys):
    """`detected_by` names the oracle capability that produced the finding rather than an operator
    or a machine: `compare` takes no `--actor`, and a value from the environment would be one more
    thing two otherwise identical runs could differ in."""
    bundle = _bundle(tmp_path, document=RENAMED_DOCUMENT)
    _, payload, _ = json_run(bundle.argv(), capsys)

    assert {entry["finding"]["detected_by"] for entry in payload["data"]["result"]["results"]} == {
        comparison.CAPABILITY_ID
    }


# --------------------------------------------------------------------------
# Nothing from a workspace, and no session.
# --------------------------------------------------------------------------


def test_no_input_comes_from_a_workspace_and_a_decoy_is_ignored(tmp_path, monkeypatch, capsys):
    """A workspace holds content the assessed party influenced. A verb that took the
    contract, the identity map or the policy from one would let them choose what their own artifact
    is judged against -- so the decoys below are ignored even with `--workspace` pointing straight
    at the workspace, and even from inside it as the current directory."""
    bundle = _bundle(tmp_path)
    root = tmp_path / "ws"
    workspace.init_workspace(root, actor="assessor")
    decoy = root / "identity-map.yaml"
    _identity_map(decoy, entries={})
    before = sorted(path.name for path in root.iterdir())
    monkeypatch.chdir(root)

    code, payload, err = json_run(bundle.argv(**{"--workspace": root}), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["result"]["results"] == []
    assert decoy.exists()
    # And the workspace is untouched: no session, no audit entry, no tracked object.
    assert sorted(path.name for path in root.iterdir()) == before


def test_a_workspace_that_does_not_exist_changes_nothing_about_a_comparison(bundle, capsys):
    """The shared `--workspace` option is attached to every verb by the tree, and this one ignores
    it completely; a value that would refuse any other verb is simply irrelevant here."""
    code, payload, err = json_run(bundle.argv(**{"--workspace": bundle.work / "nowhere"}), capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["result"]["results"] == []


def test_the_command_modules_still_hold_no_comparison_vocabulary_of_their_own():
    """M3B-2a's three always-banned tokens stay banned in the command surface, because the
    comparison lives in `tools/assessment/compare/` and the verb hands it five paths. The guard
    is `test_m2da_acceptance_inventory.py`'s and is asserted for this verb here, where an
    implementation that grew a pipeline would be the thing that broke it."""
    for path, source in _arxml_doubles.command_module_sources().items():
        assert _arxml_doubles.m3b2_tokens_reached(source) == [], path
    # Non-vacuous: the scan really did read the modules, and reached `compare`'s own names.
    assert {"compare_documents", "identity_map"} <= _arxml_doubles.command_module_identifiers()


# --------------------------------------------------------------------------
# The wheel inventory.
# --------------------------------------------------------------------------


def test_the_orchestration_module_is_declared_in_the_delta_sets():
    from tools.assessment.tests import _wheel_inventory

    assert "tools/assessment/compare/comparison.py" in _wheel_inventory.EXPECTED_COMPARE_MODULES
    assert "tools/assessment/compare/comparison.py" in _wheel_inventory.REQUIRED_MODULES
