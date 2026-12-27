"""`xavet arxml validate` unit tests, and the `arxml` group's registration guards.

`arxml validate` belongs to no workspace, and most of what is asserted here is about keeping it that
way. M3B-1b Task 6 added a second verb to the same group, `arxml read`; its own suite is
`test_cli_arxml_read.py`, and what stayed here is everything about `validate` plus the registration
guards that are about the group rather than about either verb. Six families:

1. **The signature task 7 is written against.** `--file` is repeatable and one invocation produces
   **one** aggregate record -- a record is the result of a single run against a single schema, and a
   second record per document would make the aggregate meaningless. The flag set is pinned exactly,
   because the plan's task 7 is a single manual invocation quoting it.
2. **A missing declaration is a usage error (exit 2), never a default.** Once a schema directory
   resolves, the entry, the release and the source label are each required: a default would
   fabricate provenance, and `valid` means *valid against the release the operator named*. The
   wording comes from `schema_source.resolve_schema_source`, which is the one place that knows which
   option is undeclared -- so the message names both the option and its environment variable.
3. **Exit codes are the run's worst outcome.** `valid` alone is 0; `invalid` and every `blocked`
   are 1, with the reason named. A mixed run -- one document valid, one refused by the loader --
   exits 1 and says which document was which, because `document-unreadable` is per document while
   the schema block is shared.
4. **`blocked` is recorded, never skipped.** A run with nothing configured still writes a record:
   `schema: null`, every document `blocked` for `schema-unavailable`, every digest present. That is
   the path CI exercises, since CI has neither the schema nor the optional extra.
5. **No schema content, and no validator text, reaches the terminal or the record.** Driven by a
   fake validator emitting a recognizable sentinel, asserted absent from stdout, stderr and the
   written record alike.
6. **Nothing comes from a workspace.** Asserted behaviourally, against a workspace directory
   poisoned with a schema declaration, and structurally, by reading the command modules' imports and
   identifiers -- the rule for the service executable path, applied to the schema for the
   same reason.

Everything here runs with **no schema and no validator installed**: the schemas are this project's
own tiny fixture XSDs and the validator is the injected seam task 4 introduced, so the suite behaves
identically on a developer machine that has the licensed schema and on CI, which never will.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pytest
import yaml

from tools.assessment import schema as assessment_schema
from tools.assessment.arxml import loading, record, schema_source, schema_validation
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._arxml_doubles import (
    ASSESSMENT_DIR,
    REPO_ROOT,
    issue_codes,
    json_run,
    run_cli,
    verb_options,
)
from tools.assessment.tests._wheel_inventory import (
    EXPECTED_ARXML_CLI_MODULES,
    REQUIRED_MODULES,
)
from tools.assessment.tests.test_arxml_loading import HOSTILE_DIR
from tools.assessment.workbench import workspace
from tools.assessment.workbench.cli import (
    arxml_commands,
    arxml_compare_commands,
    arxml_read_commands,
    arxml_validate_commands,
)
from tools.assessment.workbench.cli import main as cli_main

SCHEMA_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "schema"

#: In registration order. `validate` first because it came first and because the group's help text is
#: written round it; `read` second, added by M3B-1b Task 6; `compare` third, added by M3B-2a Task 7
#: and covered by `test_cli_arxml_compare.py`.
EXPECTED_VERBS = ("validate", "read", "compare")

#: Each verb module with the one verb it registers, in the order the group calls them.
ARXML_VERB_MODULES = (
    (arxml_validate_commands, "validate"),
    (arxml_read_commands, "read"),
    (arxml_compare_commands, "compare"),
)

#: The verb's own options, exactly. Pinned because task 7 is one manual invocation written against
#: this list, and because an option added here later is a new way to configure a verdict.
EXPECTED_OPTIONS = {
    "--file",
    "--schema-dir",
    "--schema-entry",
    "--schema-release",
    "--schema-source",
    "--out-record",
}

#: The two halves of the operator declaration this suite spells on a command line, projected out of
#: the shared doubles' one `DECLARED` mapping rather than restated -- so this suite and the two
#: reference suites declare one release rather than three spellings of it. Everything else the
#: doubles offer is reached as `_arxml_doubles.<name>`, which is the only spelling used here.
RELEASE = _arxml_doubles.DECLARED["release"]
SOURCE_LABEL = _arxml_doubles.DECLARED["source_label"]

#: A validator's phrasing quotes the schema it was checking against. This stands in for that text:
#: nothing derived from it may reach a violation, a record, or a line printed to a terminal.
SENTINEL = "LICENSED-SCHEMA-QUOTATION-a1b2c3"


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_ambient_schema_configuration(monkeypatch):
    """No `XAVET_ARXML_SCHEMA_*` variable reaches any test unless that test sets it.

    The verb reads the real environment on purpose -- that is what "trusted configuration" means --
    so a suite that let the developer's own configuration through would pass or fail depending on
    whether a licensed schema happens to be installed on the machine running it.
    """
    for variable in (
        schema_source.ENV_SCHEMA_DIR,
        schema_source.ENV_SCHEMA_ENTRY,
        schema_source.ENV_SCHEMA_RELEASE,
        schema_source.ENV_SCHEMA_SOURCE,
    ):
        monkeypatch.delenv(variable, raising=False)


def _install_validator(monkeypatch, build_errors):
    """Replace the optional extra's factory with one this test controls.

    Patched on `schema_validation` rather than passed in, because the command surface deliberately
    offers no way to name a validator: caller-named code is never loaded, and an option naming one
    would be exactly that.
    """
    monkeypatch.setattr(
        schema_validation, "default_validator_factory", _arxml_doubles.fake_factory(build_errors)
    )


def _install_failing_validator(monkeypatch, exception):
    monkeypatch.setattr(
        schema_validation, "default_validator_factory", _arxml_doubles.failing_factory(exception)
    )


def _one_error(root):
    return [_arxml_doubles.FakeError(f"'OTHER' is not an element of the schema: {SENTINEL}", root)]


def _declaration(schema_dir: Optional[Path] = None, entry: str = "root.xsd") -> list[str]:
    """The four schema options as a command line fragment."""
    directory = SCHEMA_FIXTURE_DIR / "self-contained" if schema_dir is None else schema_dir
    return [
        "--schema-dir",
        str(directory),
        "--schema-entry",
        entry,
        "--schema-release",
        RELEASE,
        "--schema-source",
        SOURCE_LABEL,
    ]


def _outcomes(payload: dict) -> dict:
    return {
        key: document["outcome"] for key, document in payload["data"]["record"]["documents"].items()
    }


def _imported_modules(source: str) -> set:
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


# --------------------------------------------------------------------------
# Registration: the wiring, the flag set, and the packaging inventory.
# --------------------------------------------------------------------------


def test_the_arxml_group_is_wired_into_the_command_tree():
    group = {group.name: group for group in cli_main.COMMAND_GROUPS}["arxml"]
    assert group.module is arxml_commands


def test_registered_verbs_are_the_documented_ones():
    assert tuple(_arxml_doubles.verb_parsers()) == EXPECTED_VERBS


@pytest.mark.parametrize(("module", "verb"), ARXML_VERB_MODULES, ids=EXPECTED_VERBS)
def test_a_verb_module_registers_exactly_its_own_verb(module, verb):
    subparsers = argparse.ArgumentParser().add_subparsers()
    module.register(
        cli_main.CommandRegistrar("arxml", subparsers, [cli_main._shared_options_parser()])
    )

    assert tuple(subparsers.choices) == (verb,)


def test_the_verb_offers_exactly_the_flag_set_task_seven_depends_on():
    """Task 7 is one manual invocation quoting these six options; a rename would silently break it,
    and an addition would be a new way to configure a verdict."""
    assert verb_options("validate") == EXPECTED_OPTIONS


def test_file_is_repeatable_and_required():
    parsed = cli_main.build_parser().parse_args(
        ["arxml", "validate", "--file", "a.arxml", "--file", "b.arxml"]
    )

    assert parsed.files == [Path("a.arxml"), Path("b.arxml")]
    assert parsed.schema_dir is None and parsed.out_record is None
    # Omitting it entirely is an ordinary `argparse` usage error, before anything is opened.
    with pytest.raises(SystemExit):
        cli_main.build_parser().parse_args(["arxml", "validate"])


def test_the_whole_signature_parses_in_one_invocation():
    parsed = cli_main.build_parser().parse_args(
        ["arxml", "validate", "--file", "a.arxml"]
        + _declaration()
        + ["--out-record", "record.yaml"]
    )

    assert parsed.schema_dir == SCHEMA_FIXTURE_DIR / "self-contained"
    assert parsed.schema_entry == "root.xsd"
    assert parsed.schema_release == RELEASE
    assert parsed.schema_source == SOURCE_LABEL
    assert parsed.out_record == Path("record.yaml")


def test_no_verb_redeclares_a_shared_option_or_invents_its_own_root():
    for verb, verb_parser in _arxml_doubles.verb_parsers().items():
        dests = [action.dest for action in verb_parser._actions]
        assert dests.count("format") == 1, verb
        assert dests.count("workspace") == 1, verb


def test_wheel_inventory_declares_the_command_modules():
    paths = {
        "tools/assessment/workbench/cli/arxml_commands.py",
        "tools/assessment/workbench/cli/_arxml_issues.py",
        "tools/assessment/workbench/cli/arxml_validate_commands.py",
        "tools/assessment/workbench/cli/arxml_read_commands.py",
        "tools/assessment/workbench/cli/arxml_compare_commands.py",
    }

    assert paths <= REQUIRED_MODULES
    assert EXPECTED_ARXML_CLI_MODULES == paths
    # They are a command surface, not part of the validator package, and the two sets are checked
    # against different things -- so none of them may appear in the package's own delta set.
    assert paths.isdisjoint(_wheel_inventory.EXPECTED_ARXML_MODULES)


#: How each verb names the document it reads. `--file` for the two that read one and nothing else;
#: `--candidate` for `compare`, which is pointed at five paths and could not call any one of them
#: "the file" without making the operator guess which. Stated as a table asserted **equal** to
#: `EXPECTED_VERBS` below, so a verb added later must say which of its options names its document
#: rather than silently passing a check written for somebody else's option.
VERB_DOCUMENT_OPTIONS = {"validate": "--file", "read": "--file", "compare": "--candidate"}


def test_every_verb_is_reachable_through_the_real_tree(capsys):
    assert set(VERB_DOCUMENT_OPTIONS) == set(EXPECTED_VERBS)
    for verb in EXPECTED_VERBS:
        with pytest.raises(SystemExit):
            cli_main.build_parser().parse_args(["arxml", verb, "--help"])
        help_text = capsys.readouterr().out
        assert "--format" in help_text, verb
        assert VERB_DOCUMENT_OPTIONS[verb] in help_text, verb


# --------------------------------------------------------------------------
# Exit 2: a configured schema directory with an undeclared entry, release or source label.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "omitted,variable",
    [
        ("--schema-entry", schema_source.ENV_SCHEMA_ENTRY),
        ("--schema-release", schema_source.ENV_SCHEMA_RELEASE),
        ("--schema-source", schema_source.ENV_SCHEMA_SOURCE),
    ],
)
def test_an_undeclared_option_beside_a_configured_directory_is_a_usage_error(
    omitted, variable, tmp_path, monkeypatch, capsys
):
    """Exit 2, not a silent default: a default here would fabricate the provenance the record exists
    to hold, and `valid` would stop meaning "valid against the release the operator named"."""
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    declaration = _declaration()
    index = declaration.index(omitted)
    without = declaration[:index] + declaration[index + 2 :]

    code, out, err = run_cli(["arxml", "validate", "--file", "candidate.arxml"] + without, capsys)

    assert code == cli_main.EXIT_USAGE
    assert out == ""
    # The message names both halves of how the option is supplied -- the flag and its variable.
    assert variable in err
    assert omitted in err


def test_the_usage_error_holds_when_the_directory_comes_from_the_environment(
    tmp_path, monkeypatch, capsys
):
    """ "Configured" is not "typed on this command line": a directory in the environment puts the
    same obligation on the other three declarations."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(schema_source.ENV_SCHEMA_DIR, str(SCHEMA_FIXTURE_DIR / "self-contained"))
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, _, err = run_cli(["arxml", "validate", "--file", "candidate.arxml"], capsys)

    assert code == cli_main.EXIT_USAGE
    assert schema_source.ENV_SCHEMA_ENTRY in err


def test_a_usage_error_writes_no_record(tmp_path, monkeypatch, capsys):
    """The refusal comes before anything is written: an incompletely declared run must not leave a
    record claiming a provenance nobody supplied."""
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    declaration = _declaration()
    index = declaration.index("--schema-release")

    code, _, _ = run_cli(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "record.yaml"]
        + declaration[:index]
        + declaration[index + 2 :],
        capsys,
    )

    assert code == cli_main.EXIT_USAGE
    assert not (tmp_path / "record.yaml").exists()


def test_a_schema_entry_that_is_not_a_relative_path_is_a_usage_error(tmp_path, monkeypatch, capsys):
    """An absolute `--schema-entry` is an operator typo, and it used to be the worst kind.

    The entry is copied verbatim into the record's schema block, which pins it to a relative path --
    so an absolute one produced no record at all, an internal schema-validation dump instead of a
    message, and the operator's own filesystem echoed back to them in it. It is a usage error, it is
    reported as one, and the message names the option rather than the value.
    """
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    absolute = str(SCHEMA_FIXTURE_DIR / "self-contained" / "root.xsd")

    code, out, err = run_cli(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "record.yaml"]
        + _declaration(entry=absolute),
        capsys,
    )

    assert code == cli_main.EXIT_USAGE
    assert out == ""
    assert "--schema-entry" in err and schema_source.ENV_SCHEMA_ENTRY in err
    assert absolute not in err
    assert not (tmp_path / "record.yaml").exists()


def test_a_schema_directory_that_does_not_exist_is_blocked_not_a_usage_error(
    tmp_path, monkeypatch, capsys
):
    """The split the exit-code contract already makes elsewhere: a well-formed command line naming
    something the filesystem does not hold is exit 1, not exit 2. Nothing was undeclared here."""
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml"]
        + _declaration(schema_dir=tmp_path / "nowhere"),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert payload["data"]["record"]["schema"] is None


# --------------------------------------------------------------------------
# Exit codes: valid 0, invalid 1, blocked 1, mixed on its worst outcome.
# --------------------------------------------------------------------------


def test_a_valid_document_exits_zero_and_records_the_declared_release(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["ok"] is True
    assert payload["issues"] == []
    assert _outcomes(payload) == {"candidate.arxml": "valid"}
    schema = payload["data"]["record"]["schema"]
    assert schema["release"] == RELEASE
    assert schema["source_label"] == SOURCE_LABEL
    assert schema["entry"] == "root.xsd"
    assert schema["closure_digests"], schema


def test_an_invalid_document_exits_one_and_names_its_violations(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _one_error)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, payload, _out = json_run(
        ["arxml", "validate", "--file", "candidate.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_DOCUMENT_INVALID]
    assert payload["issues"][0]["location"] == "candidate.arxml"
    assert RELEASE in payload["issues"][0]["message"]
    document = payload["data"]["record"]["documents"]["candidate.arxml"]
    assert document["outcome"] == "invalid"
    assert [violation["kind"] for violation in document["violations"]] == [
        "element-not-permitted-here"
    ]


@pytest.mark.parametrize(
    "reason,configure",
    [
        (schema_validation.REASON_SCHEMA_UNAVAILABLE, "nothing"),
        (schema_validation.REASON_VALIDATOR_UNAVAILABLE, "no-validator"),
        (schema_validation.REASON_SCHEMA_INCOMPLETE, "broken-closure"),
        (schema_validation.REASON_SCHEMA_INCOMPLETE, "unbuildable-schema"),
    ],
)
def test_every_run_scoped_block_exits_one_with_the_reason_named(
    reason, configure, tmp_path, monkeypatch, capsys
):
    """Each is `blocked` with its own reason -- recorded, not skipped -- and each exits 1.

    `unbuildable-schema` is the factory's second failure, and it is here because it reaches the
    command surface by a different route than the first: the validator is present and working, and
    the closure this project resolved is what it cannot assemble.
    """
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    argv = ["arxml", "validate", "--file", "candidate.arxml"]
    if configure == "no-validator":
        argv += _declaration()
        _install_failing_validator(
            monkeypatch, schema_validation.ValidatorUnavailable("the extra is absent")
        )
    elif configure == "unbuildable-schema":
        argv += _declaration()
        _install_failing_validator(
            monkeypatch,
            schema_validation.SchemaNotBuildable("the closure will not assemble"),
        )
    elif configure == "broken-closure":
        argv += _declaration(schema_dir=SCHEMA_FIXTURE_DIR / "missing-import")

    code, payload, _ = json_run(argv, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert payload["data"]["record"]["documents"]["candidate.arxml"]["reason"] == reason
    assert reason in payload["issues"][0]["message"]


def test_a_validator_that_fails_mid_document_says_so_rather_than_blaming_the_schema_directory(
    tmp_path, monkeypatch, capsys
):
    """`schema-incomplete` reads, everywhere it is documented, as "the closure could not be
    resolved" -- and here the closure resolved, was digested and built. Without the run's detail the
    operator is told `not checked: schema-incomplete` and sent to inspect the one part of the
    configuration already known to be sound. This is also exactly what an operator running a
    validator below the supported floor used to see."""
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    def build_errors(root):
        raise RuntimeError(f"the validator failed inside XsdGroup({SENTINEL})")

    _install_validator(monkeypatch, build_errors)

    code, payload, out = json_run(
        ["arxml", "validate", "--file", "candidate.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    message = payload["issues"][0]["message"]
    assert schema_validation.REASON_SCHEMA_INCOMPLETE in message
    assert "the validator could not get through 1 of 1 document(s)" in message
    assert SENTINEL not in out


def test_a_missing_file_is_not_reported_as_a_breach_of_the_untrusted_input_limits(
    tmp_path, monkeypatch, capsys
):
    """The message an operator with a typo'd path actually reads.

    One blanket sentence for all seven blocked refusals sent them to look for a size or depth
    problem in a file that is simply not there. The loader classified the refusal; the message says
    which class it was, in the loader's own words -- and still names no path on the operator's
    machine.
    """
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "no-such-file.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    message = payload["issues"][0]["message"]
    assert schema_validation.REASON_DOCUMENT_UNREADABLE in message
    assert "could not be opened" in message
    assert "limits" not in message


def test_a_document_refused_by_a_limit_says_which_limit(tmp_path, monkeypatch, capsys):
    """The other half of the same split: this one really is a hardening refusal, and says so."""
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(
        tmp_path,
        "hostile.arxml",
        (HOSTILE_DIR / "deep-nesting.arxml").read_text(encoding="utf-8"),
    )

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "hostile.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    message = payload["issues"][0]["message"]
    assert schema_validation.REASON_DOCUMENT_UNREADABLE in message
    assert "nests deeper than" in message


def test_a_malformed_document_is_reported_as_a_verdict_rather_than_as_a_block(
    tmp_path, monkeypatch, capsys
):
    """The operator-facing half of the reclassification: a defect in an assessed party's export is
    reported as one, not as "unknown"."""
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "broken.arxml", "<AUTOSAR><A></B></AUTOSAR>")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "broken.arxml"] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_DOCUMENT_INVALID]
    document = payload["data"]["record"]["documents"]["broken.arxml"]
    assert document["outcome"] == "invalid"
    assert [violation["kind"] for violation in document["violations"]] == [
        schema_validation.KIND_DOCUMENT_NOT_WELL_FORMED
    ]


def test_a_document_the_loader_refuses_is_blocked_by_itself_under_a_shared_schema(
    tmp_path, monkeypatch, capsys
):
    """A mixed run: the schema is fine, one document validates and one is refused by the hardened
    loader. `document-unreadable` is per document, so the schema block stays shared and the run
    still exits on its worst outcome.

    Driven by the document type declaration rather than by the wrong-root fixture it used to use:
    a wrong root, like a document that is not well-formed, is now a *verdict* rather than a block
    (`document-not-well-formed`), so it no longer exercises the blocked path at all.
    """
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    _arxml_doubles.document(
        tmp_path,
        "hostile.arxml",
        (HOSTILE_DIR / "dtd-internal-subset.arxml").read_text(encoding="utf-8"),
    )

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--file", "hostile.arxml"]
        + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _outcomes(payload) == {"candidate.arxml": "valid", "hostile.arxml": "blocked"}
    documents = payload["data"]["record"]["documents"]
    assert documents["hostile.arxml"]["reason"] == schema_validation.REASON_DOCUMENT_UNREADABLE
    assert documents["candidate.arxml"]["reason"] is None
    # One schema block for the whole record, and both documents carry a digest.
    assert payload["data"]["record"]["schema"]["release"] == RELEASE
    assert all(document["document_digest"] for document in documents.values())
    # Exactly one issue, naming the blocked document and nothing else.
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert payload["issues"][0]["location"] == "hostile.arxml"


@pytest.mark.parametrize("encoding", ["foo", "shift_jis", "idna", "cp037"])
def test_a_document_in_an_encoding_that_cannot_be_read_is_blocked_and_not_invalid(
    tmp_path, monkeypatch, capsys, encoding
):
    """Such a document can be valid, so `invalid` would be a verdict about a document that nobody
    has read. The other document of the run keeps its own verdict."""
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    _arxml_doubles.document(
        tmp_path, "declared.arxml", f'<?xml version="1.0" encoding="{encoding}"?><AUTOSAR/>'
    )

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--file", "declared.arxml"]
        + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _outcomes(payload) == {"candidate.arxml": "valid", "declared.arxml": "blocked"}
    refused = payload["data"]["record"]["documents"]["declared.arxml"]
    assert refused["reason"] == schema_validation.REASON_DOCUMENT_UNREADABLE
    assert refused["document_digest"]
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert "UTF-8" in payload["issues"][0]["message"]


def test_the_spelling_of_the_encoding_does_not_make_a_document_invalid(
    tmp_path, monkeypatch, capsys
):
    """Documents that are fine, and one that is not UTF-8 whatever its declaration is called."""
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    encoded = {
        "utf8.arxml": ("utf8", "utf-8", "\xfc"),
        "upper.arxml": ("UTF_8", "utf-8", "\u65e5"),
        "not-utf8.arxml": ("utf8", "windows-1252", "\xfc"),
        "iso-2022.arxml": ("ISO-2022-JP", "iso2022_jp", "\u65e5"),
        "utf-32.arxml": ("UTF-32", "utf-32", "\u65e5"),
        "ebcdic.arxml": ("IBM037", "cp037", "\xfc"),
    }
    arguments = ["arxml", "validate"]
    for name, (declared, saved_as, text) in encoded.items():
        document = _arxml_doubles.MINIMAL_ARXML.replace("UTF-8", declared, 1)
        document = document.replace("?>\n", f"?>\n<!-- {text} -->", 1)
        (tmp_path / name).write_bytes(document.encode(saved_as))
        arguments += ["--file", name]

    code, payload, err = json_run(arguments + _declaration(), capsys)

    assert (code, err) == (cli_main.EXIT_ISSUE, "")
    assert _outcomes(payload) == {
        "utf8.arxml": "valid",
        "upper.arxml": "valid",
        "not-utf8.arxml": "invalid",
        "iso-2022.arxml": "blocked",
        "utf-32.arxml": "blocked",
        "ebcdic.arxml": "blocked",
    }
    entry = payload["data"]["record"]["documents"]["utf8.arxml"]
    assert entry["document_digest"] == loading.document_digest(tmp_path / "utf8.arxml")


def test_a_document_that_is_a_symlink_loop_is_reported_not_crashed_into(
    tmp_path, monkeypatch, capsys
):
    """The whole path for the refusal `Path.resolve()` does not make an `OSError` of.

    A shell glob over a delivered artifact tree is how a cycle reaches `--file`, and the tree is the
    assessed party's. The loader always handled it (`ELOOP` -> `document-unreadable`); what did not
    was the *reporting* step, where `document_key` resolves the path to name the document. On Python
    3.9 and 3.10 that is a `RuntimeError` whose message embeds the absolute path -- so the verb took
    the exit-3 backstop, printed a traceback carrying the operator's filesystem, and reported no
    verdict for any document in the run. Here it is exit 1, a named block, and the file's own name.
    """
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    (tmp_path / "loop.arxml").symlink_to(tmp_path / "other.arxml")
    (tmp_path / "other.arxml").symlink_to(tmp_path / "loop.arxml")

    code, payload, out = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--file", "loop.arxml"] + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert payload["issues"][0]["location"] == "loop.arxml"
    # Both verdicts still arrive -- the whole run was lost before, not just the cyclic file. The
    # record itself is absent for the reason a document with no resolvable key always makes it
    # absent, which is the existing rule and not this failure.
    assert payload["data"]["summary"] == "1 valid, 0 invalid, 1 blocked"
    assert payload["data"]["record"] is None
    # And nothing printed carries the operator's filesystem.
    assert str(tmp_path) not in out


def test_a_mixed_valid_and_invalid_run_exits_on_its_worst_outcome(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "good.arxml", _arxml_doubles.MINIMAL_ARXML)
    _arxml_doubles.document(
        tmp_path,
        "bad.arxml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<AUTOSAR><AR-PACKAGES/></AUTOSAR>\n',
    )

    def build_errors(root):
        # One validator is shared by the whole run, so the discrimination has to come from the tree
        # it is handed: the good document carries an `AR-PACKAGE`, the bad one does not.
        if len(list(root.iter())) >= 3:
            return []
        return [_arxml_doubles.FakeError("unexpected child", root)]

    _install_validator(monkeypatch, build_errors)

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "good.arxml", "--file", "bad.arxml"] + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert _outcomes(payload) == {"good.arxml": "valid", "bad.arxml": "invalid"}
    assert issue_codes(payload) == [arxml_commands.ISSUE_DOCUMENT_INVALID]


# --------------------------------------------------------------------------
# The record: one per run, written only when asked, valid against the aggregate schema.
# --------------------------------------------------------------------------


def test_one_run_over_several_documents_yields_one_record(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "first.arxml")
    _arxml_doubles.document(tmp_path, "second/inner.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "first.arxml", "--file", "second/inner.arxml"]
        + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    built = payload["data"]["record"]
    assert set(built["documents"]) == {"first.arxml", "second/inner.arxml"}
    # One shared schema block, and no per-document one.
    assert built["schema"]["release"] == RELEASE
    assert all("schema" not in document for document in built["documents"].values())


def test_out_record_writes_a_record_validating_against_the_aggregate_schema(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "out/record.yaml"]
        + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_SUCCESS
    written = tmp_path / "out" / "record.yaml"
    assert written.is_file()
    loaded = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert loaded == payload["data"]["record"]
    assert assessment_schema.validate_data(
        loaded, record.RECORD_SCHEMA_NAME, source_label="<written record>"
    ).ok
    # And the file is exactly what `record.py` would write, byte for byte -- the canonical form CI
    # will diff and pin.
    assert written.read_text(encoding="utf-8") == record.render_record(loaded)
    # The path is reported as the operator wrote it, not resolved: a record's own location is the
    # one thing here that is theirs to name, and an absolute path printed back would be the
    # operator's filesystem travelling into output for no reason.
    assert payload["data"]["record_path"] == "out/record.yaml"


def test_a_run_with_no_schema_still_writes_a_record_with_a_null_schema(
    tmp_path, monkeypatch, capsys
):
    """The roadmap wants `blocked` recorded rather than skipped: "we tried and could not" is the
    evidence gate `G4` acts on, and the assessor must still know *which* document went unchecked."""
    monkeypatch.chdir(tmp_path)
    document = _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "record.yaml"], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    written = tmp_path / "record.yaml"
    assert written.is_file()
    loaded = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert loaded["schema"] is None
    entry = loaded["documents"]["candidate.arxml"]
    assert entry["outcome"] == "blocked"
    assert entry["reason"] == schema_validation.REASON_SCHEMA_UNAVAILABLE
    # The bytes are still hashed, which is what makes the record nameable evidence rather than a
    # note that nothing happened.
    assert entry["document_digest"] == loading.document_digest(document)
    assert loaded == payload["data"]["record"]


def test_omitting_out_record_prints_the_same_content_without_writing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    argv = ["arxml", "validate", "--file", "candidate.arxml"] + _declaration()

    printed_code, printed, _ = json_run(argv, capsys)

    # A dry run writes nothing at all: the only file in the tree is the document it was given.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["candidate.arxml"]

    written_code, written_payload, _ = json_run(argv + ["--out-record", "record.yaml"], capsys)

    assert printed_code == written_code == cli_main.EXIT_SUCCESS
    assert printed["data"]["record"] == written_payload["data"]["record"]
    assert printed["data"]["record_path"] is None
    assert sorted(path.name for path in tmp_path.iterdir()) == ["candidate.arxml", "record.yaml"]


def test_the_summary_line_counts_every_document_by_its_outcome(tmp_path, monkeypatch, capsys):
    """The sentence a human reads, which nothing asserted.

    It is derived from the run rather than counted beside it, so the line printed and the document
    committed cannot disagree -- which is a property worth one assertion over a run that reaches
    more than one outcome. Derived from the *run* rather than from the record specifically so that a
    record that could not be built cannot silence the answer the run reached.
    """
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "good.arxml")
    _arxml_doubles.document(
        tmp_path,
        "hostile.arxml",
        (HOSTILE_DIR / "dtd-internal-subset.arxml").read_text(encoding="utf-8"),
    )
    _install_validator(monkeypatch, _arxml_doubles.no_errors)

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "good.arxml", "--file", "hostile.arxml"] + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert payload["data"]["summary"] == "1 valid, 0 invalid, 1 blocked"
    # And the text renderer really does put it in front of a human.
    text_code, out, _ = run_cli(
        ["arxml", "validate", "--file", "good.arxml", "--file", "hostile.arxml"] + _declaration(),
        capsys,
    )
    assert text_code == cli_main.EXIT_ISSUE
    assert "1 valid, 0 invalid, 1 blocked" in out


def test_a_record_that_cannot_be_written_is_reported_rather_than_raised(
    tmp_path, monkeypatch, capsys
):
    """The second cause `ISSUE_RECORD_UNWRITABLE` documents, which had no test.

    An output path whose parent cannot be created is an ordinary operator mistake -- here a plain
    file where a directory would have to be -- and it must surface as an issue naming the file, not
    as an exit-3 traceback and not as the operator's filesystem printed back at them.
    """
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    (tmp_path / "occupied").write_text("not a directory\n", encoding="utf-8")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "occupied/record.yaml"]
        + _declaration(),
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_RECORD_UNWRITABLE]
    assert "record.yaml" in payload["issues"][0]["message"]
    assert str(tmp_path) not in payload["issues"][0]["message"]


def test_a_document_outside_the_key_directory_is_refused_a_record_not_a_verdict(
    tmp_path, monkeypatch, capsys
):
    """A key nobody else can resolve is worse than no record -- but only the *record* is lost.

    The verb's primary use is checking a candidate export supplied by the assessed party, which
    normally does not live under the assessor's checkout. Refusing the whole run for it would answer
    nothing about the document that was actually validated, and would exit 1 with a message
    indistinguishable from `invalid`.
    """
    inside = tmp_path / "inside"
    inside.mkdir()
    monkeypatch.chdir(inside)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(inside, "candidate.arxml")
    outside = _arxml_doubles.document(tmp_path, "elsewhere.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--file", str(outside)]
        + _declaration()
        + ["--out-record", "record.yaml"],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    # The record could not be built -- and that is *one* issue, beside the run's own answers rather
    # than instead of them.
    assert arxml_commands.ISSUE_RECORD_UNWRITABLE in issue_codes(payload)
    assert payload["data"]["summary"] == "2 valid, 0 invalid, 0 blocked"
    assert payload["data"]["record"] is None
    assert not (inside / "record.yaml").exists()
    (unwritable,) = [
        issue
        for issue in payload["issues"]
        if issue["code"] == arxml_commands.ISSUE_RECORD_UNWRITABLE
    ]
    assert "elsewhere.arxml" in unwritable["message"]
    assert str(tmp_path) not in unwritable["message"]


def test_a_document_outside_the_key_directory_is_no_failure_at_all_without_out_record(
    tmp_path, monkeypatch, capsys
):
    """Nothing is being committed, so the rule about committed keys does not apply.

    The run's verdicts are reported, the payload simply carries no record, and the exit code is the
    run's own -- here 0, because the document is valid. Under the previous behaviour this was exit 1
    carrying a single "the record could not be written" and no verdict at all.
    """
    inside = tmp_path / "inside"
    inside.mkdir()
    monkeypatch.chdir(inside)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    outside = _arxml_doubles.document(tmp_path, "elsewhere.arxml")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", str(outside)] + _declaration(), capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["issues"] == []
    assert payload["data"]["summary"] == "1 valid, 0 invalid, 0 blocked"
    assert payload["data"]["record"] is None
    assert payload["data"]["record_path"] is None


def test_an_unwritable_record_keeps_every_verdict_the_run_reached(tmp_path, monkeypatch, capsys):
    """The other half of the same rule, driven by an output path that cannot be written.

    One issue for the record, one per document that was not `valid`, and an exit code the run
    earned. A single `arxml-record-unwritable` in place of all of them would throw away work that
    was already done and cannot be told apart from `invalid`.

    And the record itself survives into the printed payload: it was *built* -- correctly, from the
    run -- and only the writing failed, so dropping it would discard a computed answer the operator
    can still copy out of the output by hand.
    """
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "good.arxml")
    _arxml_doubles.document(tmp_path, "bad.arxml")
    _install_validator(
        monkeypatch, lambda root: [_arxml_doubles.FakeError("not allowed here", root)]
    )
    (tmp_path / "occupied").write_text("not a directory\n", encoding="utf-8")

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "good.arxml", "--file", "bad.arxml"]
        + _declaration()
        + ["--out-record", "occupied/record.yaml"],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert set(issue_codes(payload)) == {
        arxml_commands.ISSUE_DOCUMENT_INVALID,
        arxml_commands.ISSUE_RECORD_UNWRITABLE,
    }
    assert payload["data"]["summary"] == "0 valid, 2 invalid, 0 blocked"
    # Built, therefore printed. Nothing was written, so the path stays null.
    built = payload["data"]["record"]
    assert set(built["documents"]) == {"good.arxml", "bad.arxml"}
    assert payload["data"]["record_path"] is None
    assert not (tmp_path / "record.yaml").exists()


def test_a_record_that_is_unusable_rather_than_unnameable_is_reported_without_out_record(
    tmp_path, monkeypatch, capsys
):
    """The silence belongs to one refusal only, and this is the other side of that line.

    A document with no key relative to the current directory is benign without `--out-record` --
    nothing is being committed, so nothing needs a name anyone else can resolve. Every *other* way
    a record fails to build says the record itself is unusable: two documents keyed alike with
    disagreeing outcomes, a document validated against another schema, a record that fails its own
    committed schema. Reporting those only when a file was going to be written would exit 0 with
    `record: null` and no message at all, hiding a defect in this project's own code behind a dry
    run.
    """
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _arxml_doubles.no_errors)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    def _refuse(*_args, **_kwargs):
        raise record.RecordError("the record is not a valid arxml-schema-validation-record")

    monkeypatch.setattr(record, "build_record", _refuse)

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml"] + _declaration(), capsys
    )

    # Exit 1 even though every document is `valid`: the run's answers are sound, but the artifact
    # that would carry them could not be produced and the operator is told so.
    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_RECORD_UNWRITABLE]
    assert payload["data"]["record"] is None
    assert payload["data"]["summary"] == "1 valid, 0 invalid, 0 blocked"


# --------------------------------------------------------------------------
# What must never reach the terminal or the record.
# --------------------------------------------------------------------------


def test_a_block_prints_an_actionable_message_naming_the_option_and_its_variable(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, out, _ = run_cli(["arxml", "validate", "--file", "candidate.arxml"], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert schema_validation.REASON_SCHEMA_UNAVAILABLE in out
    assert schema_source.ENV_SCHEMA_DIR in out
    assert "candidate.arxml" in out


def test_no_validator_text_reaches_stdout_stderr_or_the_written_record(
    tmp_path, monkeypatch, capsys
):
    """The boundary, restated at the command surface: a validator reports a violation by quoting the
    schema, and that text is licensed content that travels into reports and evidence bundles."""
    monkeypatch.chdir(tmp_path)
    _install_validator(monkeypatch, _one_error)
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    code, out, err = run_cli(
        ["arxml", "validate", "--file", "candidate.arxml", "--out-record", "record.yaml"]
        + _declaration()
        + ["--format", "json"],
        capsys,
    )

    assert code == cli_main.EXIT_ISSUE
    assert SENTINEL not in out
    assert SENTINEL not in err
    assert SENTINEL not in (tmp_path / "record.yaml").read_text(encoding="utf-8")
    # And the violation really was reported -- the sentinel is absent because it was dropped at the
    # boundary, not because nothing was found.
    assert json.loads(out)["data"]["record"]["documents"]["candidate.arxml"]["violations"]


def test_a_noisy_validator_leaves_the_verbs_stderr_empty_in_a_real_process(tmp_path):
    """The no-leak property at the surface an operator actually sees, in a process pytest is not
    managing.

    `test_arxml_schema_validation_messages.py` pins the same property one layer down, against
    `validate_documents` -- but the boundary that closes it lives in that module, and nothing there
    says the *verb* still routes through it. A future refactor that built the validator in the
    command layer, or a `catch_warnings` deleted as dead weight, would leave that suite green while
    an operator's terminal filled with text read out of a licensed schema.

    A subprocess rather than `capsys`, because pytest installs its own warning capture and its own
    root log handler around every test, so an in-process assertion cannot say what a terminal would
    show. The child runs under `-W always`, the loudest warning setting there is, and configures no
    logging -- which is what puts `logging.lastResort` in play for the second channel.
    """
    _arxml_doubles.document(tmp_path, "candidate.arxml")
    script = tmp_path / "drive.py"
    script.write_text(
        "import logging, warnings\n"
        "from tools.assessment.arxml import schema_validation\n"
        "from tools.assessment.tests._arxml_doubles import FakeValidator\n"
        "from tools.assessment.workbench.cli import main as cli_main\n"
        f"SENTINEL = {SENTINEL!r}\n"
        "def build_errors(root):\n"
        "    warnings.warn('type table between elements ' + SENTINEL)\n"
        "    logging.getLogger('xmlschema').warning('type table: ' + SENTINEL)\n"
        "    return []\n"
        "def factory(schema_path):\n"
        "    warnings.warn('Import of namespace failed: ' + SENTINEL)\n"
        "    logging.getLogger('xmlschema').warning('import failed: ' + SENTINEL)\n"
        "    return FakeValidator(build_errors)\n"
        # Assigned on the module rather than passed in: the command surface offers no way to name a
        # validator, which is the same seam `_install_validator` uses one layer up.
        "schema_validation.default_validator_factory = factory\n"
        "code = cli_main.main([\n"
        "    'arxml', 'validate', '--file', 'candidate.arxml',\n"
        "    '--out-record', 'record.yaml', '--format', 'json',\n"
        f"    {', '.join(repr(part) for part in _declaration())},\n"
        "])\n"
        "print('EXIT', code)\n",
        encoding="utf-8",
    )

    finished = subprocess.run(
        [sys.executable, "-W", "always", str(script)],
        cwd=str(tmp_path),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.stderr == "", finished.stderr
    assert SENTINEL not in finished.stdout
    assert SENTINEL not in (tmp_path / "record.yaml").read_text(encoding="utf-8")
    # Non-vacuous: the verb really ran the noisy validator all the way to a verdict.
    assert finished.stdout.strip().endswith("EXIT 0"), finished.stdout
    assert (
        json.loads(finished.stdout.split("\nEXIT", 1)[0])["data"]["record"]["documents"][
            "candidate.arxml"
        ]["outcome"]
        == "valid"
    )


# --------------------------------------------------------------------------
# Nothing from a workspace, and nothing from a later milestone.
# --------------------------------------------------------------------------


def test_the_verb_takes_no_schema_declaration_from_a_workspace(tmp_path, monkeypatch, capsys):
    """The rule for the service executable path, applied to the schema: an assessment
    workspace holds content the assessed party influenced, so a schema directory, entry or release
    read from one would let them choose what their own artifact is judged against.

    Instrumented with an `open()` recorder rather than asserted from the outcome alone. A poisoned
    file the verb could never have read produces exactly the same outcome as no workspace at all --
    so what is asserted is the stronger and only meaningful thing: **nothing under the workspace
    root was opened**, whatever the file happened to be called.
    """
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "ws"
    assert workspace.init_workspace(root, actor="assessor@example.test").ok
    # A workspace poisoned with exactly the declarations the verb needs -- both in its own manifest
    # directory and beside it, so the recorder below is not merely watching one guessed filename.
    poison = yaml.safe_dump(
        {
            "schema_dir": str(SCHEMA_FIXTURE_DIR / "self-contained"),
            "schema_entry": "root.xsd",
            "schema_release": "SOMETHING THE ASSESSED PARTY CHOSE",
            "schema_source": "a workspace file",
        }
    )
    (root / "arxml-schema.yaml").write_text(poison, encoding="utf-8")
    manifest_directory = root / ".xavet"
    manifest_directory.mkdir(exist_ok=True)
    (manifest_directory / "arxml-schema.yaml").write_text(poison, encoding="utf-8")
    _arxml_doubles.document(tmp_path, "candidate.arxml")

    opened = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)

    code, payload, _ = json_run(
        ["arxml", "validate", "--file", "candidate.arxml", "--workspace", str(root)], capsys
    )

    assert code == cli_main.EXIT_ISSUE
    assert payload["data"]["record"]["schema"] is None
    assert issue_codes(payload) == [arxml_commands.ISSUE_VALIDATION_BLOCKED]
    assert "SOMETHING THE ASSESSED PARTY CHOSE" not in json.dumps(payload)
    # The behavioural half: not one path under the workspace root was opened.
    assert [path for path in opened if str(root) in path] == []
    # Non-vacuous: the recorder really was in place, and the poison really is readable.
    assert [path for path in opened if path.endswith("candidate.arxml")]
    assert "SOMETHING THE ASSESSED PARTY CHOSE" in (root / "arxml-schema.yaml").read_text(
        encoding="utf-8"
    )


def test_the_command_modules_reach_no_workspace_service_at_all():
    """The structural half: no module of the group can read a workspace because none ever imports
    one, and none touches the shared `--workspace` option the tree attaches to every parser."""
    for path, source in _arxml_doubles.command_module_sources().items():
        imports = _imported_modules(source)

        assert not [name for name in imports if "workbench.workspace" in name], path
        assert not [
            name
            for name in imports
            if any(
                service in name for service in ("intake_service", "scope_service", "plan_service")
            )
        ], path
        # No name and no attribute access called `workspace` anywhere -- which is what reading the
        # shared `--workspace` option off the parsed namespace would have to look like. The verb's
        # own help text does say the word, in the sentence explaining that it is never read from
        # one; a literal scan would therefore forbid the module from documenting its own rule.
        assert "workspace" not in _arxml_doubles.identifiers(source), path
    # Non-vacuous: the identifier walk really did read the modules.
    assert {"schema_dir", "out_record", "files"} <= _arxml_doubles.command_module_identifiers()


def test_the_command_reaches_no_m3b2_capability():
    """M3B-1a validates a document against a schema and M3B-1b reads one into a graph; neither
    compares anything against anything, and no expected projection or unexpected-entity policy exists
    to reach. The three tokens `test_m2da_acceptance_inventory.py` keeps on
    `_ALWAYS_OUT_OF_SCOPE_TOKENS`, asserted here for the command surface that would be the convenient
    place to start.

    It was five tokens until M3B-1b Task 6. `normalized_graph` and `semantic_projection` came off
    this list when `read` joined the group, for the reason that plan's Task 3 took them off the
    always-banned list: reading an ARXML into a normalized graph and projecting it is now what this
    group is partly *for*, so banning the words here would ban the milestone. The import set below is
    the assertion that replaced them, and it is the sharper one -- it names every module this command
    surface may reach, so a workbench service or a comparison arriving here fails whatever it is
    called."""
    sources = _arxml_doubles.command_module_sources()

    for path, source in sources.items():
        assert _arxml_doubles.m3b2_tokens_reached(source) == [], path
    # Non-vacuous: the scan really did read the modules.
    assert "validate_documents" in _arxml_doubles.command_module_identifiers()
    # And the group reaches the two milestones only through the modules they define -- M3B-1a's
    # three, plus the three M3B-1b's `read` needs: the reader itself, the counting helpers its
    # summary line is derived from, and the refusal hierarchy both verbs map to an exit code. Names
    # under the command package are the group's own modules, every one of which is read here itself.
    imports = set().union(*(_imported_modules(source) for source in sources.values()))
    assert {
        name
        for name in imports
        if "arxml" in name and not name.startswith("tools.assessment.workbench.cli.")
    } == {
        "tools.assessment.arxml.candidate",
        "tools.assessment.arxml.entities",
        "tools.assessment.arxml.loading",
        "tools.assessment.arxml.record",
        "tools.assessment.arxml.schema_source",
        "tools.assessment.arxml.schema_validation",
    }
