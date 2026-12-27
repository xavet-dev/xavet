"""`xavet arxml read` unit tests.

The verb is a thin one, and that is the property most of this suite is about: everything it can say
was decided in `arxml/candidate.py`, `arxml/canonical.py` and the two committed schemas, and the
command surface's whole job is to name a document, pick one of two shapes, and print what came back
without reshaping it. Five families:

1. **The signature.** `--file` exactly once and `--projection`, and nothing else -- no output path,
   no schema option, and nothing that could name an artifact to compare against. A second `--file` is
   a usage error rather than a silent replacement, because a graph is a property of one document and
   an operator generalizing from `validate`'s repeatable `--file` would otherwise be handed the graph
   of one of the documents they named with nothing saying which.

2. **The answer is the reader's own.** Every candidate fixture and both reference documents read
   through the real command line into a payload that is byte-identical to what `read_candidate` and
   `read_projection` return in-process, and validates against the schema for the shape that was
   asked for. A CLI that reshaped the payload here would be printing its own invention rather than
   the artifact M3B-2 consumes.

3. **Exit codes.** 0 for a read, 1 for a refusal with the refusal's own reason named, 2 for a usage
   error. The refusals are swept from `test_arxml_loading.py`'s hostile inventory rather than from a
   list restated here, so a hostile fixture added there is refused by this verb too or this suite
   fails -- which is what "the reader routes through M3B-1a's hardened loader" means at the command
   line.

4. **Nothing comes from a workspace, and nothing of the operator's filesystem goes out.** The
   document is named on the command line and nowhere else: a workspace holding a decoy is ignored
   even when `--workspace` points at it, and neither a graph nor a refusal ever prints the directory
   a document was read from.

5. **Two invocations agree, and neither reaches M3B-2.** The bytes are identical across runs -- the
   graph is an evidence artifact and a re-read that differed would make it uncommittable -- and no
   comparison, expected projection or unexpected-entity policy is reachable from this verb.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment.arxml import candidate, entities, loading
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_doubles import (
    CANDIDATE_DIR,
    GRAPH_SCHEMA,
    PROJECTION_SCHEMA,
    candidate_fixtures,
    every_document,
    issue_codes,
    json_run,
    run_cli,
    verb_options,
)
from tools.assessment.tests.test_arxml_loading import HOSTILE_DIR, HOSTILE_REFUSALS
from tools.assessment.workbench import workspace
from tools.assessment.workbench.cli import arxml_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.harness.tests._built_files import document_parameters

#: The verb's own options, exactly. Pinned because an option added here later is either a second way
#: to name the document -- which is what "no path from a workspace" forbids -- or a way to ask this
#: verb a question it has no business answering.
EXPECTED_OPTIONS = {"--file", "--projection"}


@pytest.fixture(scope="module")
def graph_validator():
    return _arxml_doubles.schema_validator(GRAPH_SCHEMA)


@pytest.fixture(scope="module")
def projection_validator():
    return _arxml_doubles.schema_validator(PROJECTION_SCHEMA)


def _read(path, capsys, *extra):
    """The verb's JSON payload for one document, with the exit code and stderr beside it."""
    return json_run(["arxml", "read", "--file", str(path), *extra], capsys)


# --------------------------------------------------------------------------
# The signature: one document, two shapes, and nothing else.
# --------------------------------------------------------------------------


def test_the_read_verb_is_registered_beside_validate():
    """A sibling verb rather than an option on `validate`: the two produce different artifacts from
    different inputs, and folding one into the other would make a verb that sometimes needs a schema
    and sometimes does not. M3B-2a's `compare` joined them for the same reason -- it consumes what
    both establish, and an option on either would make a verb that sometimes concludes something
    about a document and sometimes does not."""
    assert set(_arxml_doubles.verb_parsers()) == {"validate", "read", "compare"}


def test_the_verb_offers_exactly_the_two_options_it_needs():
    assert verb_options("read") == EXPECTED_OPTIONS


def test_the_verb_offers_no_output_path_and_no_schema_option():
    """It reads one file and writes none, and no schema is involved in a read at all. Stated over
    the option *spellings* rather than by re-listing them, so a `--write-graph` or a `--schema-dir`
    arriving under any name fails here."""
    options = verb_options("read")

    assert not [option for option in options if option.startswith("--out")]
    assert not [option for option in options if "schema" in option]
    assert not [option for option in options if "record" in option]


def test_file_is_required_and_carries_the_document_it_was_given():
    parsed = cli_main.build_parser().parse_args(["arxml", "read", "--file", "candidate.arxml"])

    assert parsed.files == [Path("candidate.arxml")]
    assert parsed.projection is False
    # Omitting it entirely is an ordinary `argparse` usage error, before anything is opened.
    with pytest.raises(SystemExit):
        cli_main.build_parser().parse_args(["arxml", "read"])


def test_a_second_file_is_a_usage_error_rather_than_a_silent_replacement(capsys):
    """`argparse` has no "required exactly once", and its `store` action would keep the last value --
    handing the operator the graph of one of the documents they named with nothing saying which. So
    the rule is a cross-argument check reported as the ordinary exit 2, like `validate`'s declaration
    rule, and it runs before anything is opened."""
    code, out, err = run_cli(
        [
            "arxml",
            "read",
            "--file",
            str(CANDIDATE_DIR / "component-without-ports.arxml"),
            "--file",
            str(CANDIDATE_DIR / "colliding-keys.arxml"),
        ],
        capsys,
    )

    assert code == cli_main.EXIT_USAGE
    assert out == ""
    assert "--file may be given once" in err


def test_the_verb_is_reachable_through_the_real_tree_and_documents_both_options(capsys):
    with pytest.raises(SystemExit):
        cli_main.build_parser().parse_args(["arxml", "read", "--help"])
    help_text = capsys.readouterr().out

    assert "--file" in help_text
    assert "--projection" in help_text
    assert "--format" in help_text


# --------------------------------------------------------------------------
# The answer is the reader's own graph, and it validates against the committed schema.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_every_document_reads_into_a_schema_conformant_graph(path, graph_validator, capsys):
    code, payload, err = _read(path, capsys)

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["ok"] is True and payload["issues"] == []
    assert _arxml_doubles.all_errors(graph_validator, payload["data"]["graph"]) == []
    assert payload["data"]["projection"] is None


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_projection_emits_the_projection_and_its_own_schema_accepts_it(
    path, projection_validator, capsys
):
    code, payload, err = _read(path, capsys, "--projection")

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert _arxml_doubles.all_errors(projection_validator, payload["data"]["projection"]) == []
    assert payload["data"]["graph"] is None


@pytest.mark.parametrize("path", document_parameters(every_document()), ids=lambda path: path.name)
def test_the_payload_is_the_readers_own_answer_untouched(path, capsys):
    """No CLI-specific reshaping, no renamed keys, nothing dropped: what the command line prints is
    what M3B-2 will consume, and a verb that summarised or rearranged it here would be publishing
    its own invention under the committed schema's name."""
    _, graph_payload, _ = _read(path, capsys)
    _, projection_payload, _ = _read(path, capsys, "--projection")

    assert graph_payload["data"]["graph"] == candidate.read_candidate(path)
    assert projection_payload["data"]["projection"] == candidate.read_projection(path)


@pytest.mark.parametrize("path", candidate_fixtures(), ids=lambda path: path.name)
def test_the_summary_line_counts_what_was_printed(path, capsys):
    """Derived from the emitted document rather than recomputed, so it can only ever describe what
    was printed. The `unmodelled node(s)` term is absent from a projection because `unmodelled_nodes`
    is provenance and the projection drops it -- a fact about the shape, not a zero to fabricate. The
    defect count is in **both** shapes, because `defects` survives the projection and because an
    operator reading the text output is otherwise the one consumer a repair is invisible to."""
    _, payload, _ = _read(path, capsys)
    graph = payload["data"]["graph"]
    summary = payload["data"]["summary"]

    assert summary.startswith(f"{entities.modelled_entity_count(graph)} modelled")
    assert f"{len(graph['unknown_entities'])} unknown" in summary
    assert f"{len(graph['duplicate_entities'])} duplicate key(s)" in summary
    assert f"{graph['unmodelled_nodes']['count']} unmodelled node(s)" in summary
    assert summary.endswith(f"{len(graph['defects'])} defect(s)")

    _, projected, _ = _read(path, capsys, "--projection")
    assert "unmodelled" not in projected["data"]["summary"]
    assert projected["data"]["summary"].endswith(f"{len(graph['defects'])} defect(s)")


def test_the_operator_reading_a_repaired_document_is_told_it_was_repaired(capsys):
    """The whole purpose of `defects` is that a repair cannot be made silently -- and it was silent
    on the surface an operator actually looks at: `--format text` printed `ok`, a count of entities
    and a truncated graph line for a document carrying five rewritten identities. Visible to whoever
    parses the JSON and invisible to whoever ran the verb is not visible."""
    code, out, _ = run_cli(
        ["arxml", "read", "--file", str(CANDIDATE_DIR / "repaired-identifiers.arxml")], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert "5 defect(s)" in out


def test_a_graph_names_its_document_by_basename_and_prints_no_directory(tmp_path, capsys):
    """The graph travels into evidence bundles, and the directory a document was read from names the
    machine it was read on. Asserted over the whole of stdout, not only over `source.file_name`."""
    document = tmp_path / "candidate-export.arxml"
    document.write_bytes((CANDIDATE_DIR / "component-without-ports.arxml").read_bytes())

    code, out, err = run_cli(["arxml", "read", "--file", str(document), "--format", "json"], capsys)
    payload = json.loads(out)

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["graph"]["source"]["file_name"] == "candidate-export.arxml"
    assert str(tmp_path) not in out
    assert err == ""


def test_the_text_format_summarises_the_same_payload_without_dumping_it(capsys):
    """`--format text` is a strictly derived summary -- one line per top-level `data` key -- so a
    graph is named by its shape there and printed in full only by `--format json`."""
    code, out, _ = run_cli(
        ["arxml", "read", "--file", str(CANDIDATE_DIR / "colliding-keys.arxml")], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert out.splitlines()[0] == "ok"
    assert [line.strip().split(":")[0] for line in out.splitlines()[1:]] == [
        "summary",
        "graph",
        "projection",
    ]


def test_a_refusal_stays_one_line_when_the_file_name_carries_a_line_break(tmp_path, capsys):
    """ "One line per issue" is a contract about the *renderer*, and an `Issue.location` here is a
    basename the operator chose. POSIX permits a line break in one, so the name went through
    unescaped and a single refusal printed as two lines -- the second parsing as neither an issue nor
    a data line, in output an assessor reads and a script may split.

    Escaped in `cli/_output.py`, once, for every verb rather than for this one: the location is still
    the bare basename (no directory travels with it), still points at the file, and now spells the
    break instead of emitting it."""
    document = tmp_path / "we\nird.arxml"
    document.write_text("not xml at all", encoding="utf-8")

    code, out, _ = run_cli(["arxml", "read", "--file", str(document)], capsys)

    lines = out.splitlines()

    assert code == cli_main.EXIT_ISSUE
    # One line per top-level `data` key plus the status line, and exactly ONE issue line -- five,
    # never six.
    assert len(lines) == 5
    assert len([line for line in lines if line.strip().startswith("issue [")]) == 1
    assert lines[-1].endswith("(at we\\nird.arxml)")
    assert str(tmp_path) not in out


# --------------------------------------------------------------------------
# Exit codes: 0 a read, 1 a refusal by its own name, 2 a usage error.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(HOSTILE_REFUSALS))
def test_every_hostile_document_is_refused_here_by_the_name_it_is_refused_by_there(name, capsys):
    """The reader has no parser of its own: it routes through M3B-1a's hardened loader, so the
    untrusted-input limits that defend `arxml validate` defend this verb too. Swept from that
    suite's own inventory rather than from a list restated here, so a hostile fixture added there is
    covered here by existing."""
    code, payload, _ = _read(HOSTILE_DIR / name, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert payload["ok"] is False
    issue = payload["issues"][0]
    assert issue["code"] == arxml_commands.ISSUE_DOCUMENT_UNREADABLE
    assert HOSTILE_REFUSALS[name] in issue["message"]
    assert issue["location"] == name


def test_a_root_in_an_unrecognized_namespace_is_refused_by_its_own_reason(tmp_path, capsys):
    """The root element is exactly right and the namespace is not, which is a refusal M3B-1a never
    had -- `entities.py` declares it, and it reaches the command line as an ordinary refusal because
    `CandidateLoadError` subclasses `LoadError`."""
    document = _arxml_doubles.document(
        tmp_path, "foreign-root.arxml", _arxml_doubles.FOREIGN_ROOT_ARXML
    )

    code, payload, _ = _read(document, capsys)

    assert code == cli_main.EXIT_ISSUE
    assert entities.REASON_ROOT_NAMESPACE_NOT_RECOGNIZED in payload["issues"][0]["message"]
    assert payload["issues"][0]["code"] == arxml_commands.ISSUE_DOCUMENT_UNREADABLE


def test_a_file_the_filesystem_does_not_hold_is_an_expected_failure_not_a_usage_error(
    tmp_path, capsys
):
    """The split M2Da's exit-code contract draws: a well-formed command line naming a file that is
    not there is exit 1, because nothing about the command line was wrong."""
    code, payload, err = _read(tmp_path / "absent.arxml", capsys)

    assert code == cli_main.EXIT_ISSUE
    assert loading.REASON_FILE_UNREADABLE in payload["issues"][0]["message"]
    assert err == ""


@pytest.mark.parametrize("encoding", ["foo", "shift_jis", "idna", "cp037"])
def test_a_declared_encoding_that_cannot_be_read_is_an_ordinary_refusal(tmp_path, encoding, capsys):
    document = _arxml_doubles.document(
        tmp_path, "declared.arxml", f'<?xml version="1.0" encoding="{encoding}"?><AUTOSAR/>'
    )

    code, payload, err = _read(document, capsys)

    assert (code, err) == (cli_main.EXIT_ISSUE, "")
    assert payload["issues"] == [
        {
            "code": arxml_commands.ISSUE_DOCUMENT_UNREADABLE,
            "location": "declared.arxml",
            "message": "not read: file-unreadable -- the encoding that the document declares is "
            "not supported; a document that is saved as UTF-8 and declares UTF-8 can be read",
        }
    ]


@pytest.mark.parametrize(
    ("declared", "saved_as", "text"),
    [
        ("ISO-2022-JP", "iso2022_jp", "\u65e5"),
        ("hz", "hz", "\u65e5"),
        ("UTF-32", "utf-32", "x"),
        ("cp037", "cp037", "x"),
    ],
)
def test_a_document_really_saved_in_such_an_encoding_is_the_same_refusal(
    tmp_path, declared, saved_as, text, capsys
):
    document = tmp_path / "saved.arxml"
    declaration = f'<?xml version="1.0" encoding="{declared}"?>'
    document.write_bytes(f"{declaration}<!-- {text} --><AUTOSAR/>".encode(saved_as))

    code, payload, err = _read(document, capsys)

    assert (code, err) == (cli_main.EXIT_ISSUE, "")
    (issue,) = payload["issues"]
    assert issue["code"] == arxml_commands.ISSUE_DOCUMENT_UNREADABLE
    assert issue["message"].startswith("not read: file-unreadable -- the encoding that ")


@pytest.mark.parametrize("spelling", ["utf8", "UTF8", "utf_8"])
def test_another_spelling_of_utf_8_gives_the_same_graph(tmp_path, spelling, capsys):
    text = (CANDIDATE_DIR / "nested-data-types.arxml").read_text(encoding="utf-8")
    assert text.count('encoding="UTF-8"?>\n') == 1
    usual = text.replace("?>\n", "?>\n<!-- \xfc -->", 1)
    spelled = usual.replace("UTF-8", spelling, 1)
    answers = []
    for content in (usual, spelled):
        document = _arxml_doubles.document(tmp_path, "spelled.arxml", content)
        code, graph, err = _read(document, capsys)
        assert (code, err) == (cli_main.EXIT_SUCCESS, "")
        _, projection, _ = _read(document, capsys, "--projection")
        source = graph["data"]["graph"].pop("source")
        assert loading.document_digest(document) in json.dumps(source)
        answers.append((graph["data"]["graph"], projection))

    assert answers[0] == answers[1]


def test_a_refusal_yields_no_partial_graph_and_no_operator_path(tmp_path, capsys):
    """Half a graph is the one thing an assessor must never be handed: a caller holding it could not
    tell which half is missing. Both shapes are `null` and so is the summary."""
    document = _arxml_doubles.document(
        tmp_path, "truncated.arxml", '<?xml version="1.0"?>\n<AUTOSAR><AR-PACKAGES>'
    )

    code, out, err = run_cli(["arxml", "read", "--file", str(document), "--format", "json"], capsys)
    payload = json.loads(out)

    assert code == cli_main.EXIT_ISSUE
    assert payload["data"] == {"summary": None, "graph": None, "projection": None}
    assert loading.REASON_NOT_WELL_FORMED in payload["issues"][0]["message"]
    assert payload["issues"][0]["location"] == "truncated.arxml"
    assert str(tmp_path) not in out + err


def test_an_unknown_option_is_a_usage_error(capsys):
    code, out, err = run_cli(
        ["arxml", "read", "--file", str(CANDIDATE_DIR / "colliding-keys.arxml"), "--compare"],
        capsys,
    )

    assert code == cli_main.EXIT_USAGE
    assert out == ""
    assert err != ""


# --------------------------------------------------------------------------
# Nothing from a workspace, in either direction.
# --------------------------------------------------------------------------


def test_the_verb_reads_the_document_it_was_given_and_never_one_from_a_workspace(
    tmp_path, monkeypatch, capsys
):
    """A workspace holds content the assessed party influenced. A verb that took the
    document from one would let them choose which artifact is read -- so the decoy below is ignored
    even with `--workspace` pointing straight at it, and even from inside it as the current
    directory."""
    root = tmp_path / "ws"
    workspace.init_workspace(root, actor="assessor")
    decoy = root / "candidate.arxml"
    decoy.write_bytes((CANDIDATE_DIR / "colliding-keys.arxml").read_bytes())
    named = tmp_path / "named.arxml"
    named.write_bytes((CANDIDATE_DIR / "component-without-ports.arxml").read_bytes())
    monkeypatch.chdir(root)

    code, payload, _ = json_run(
        ["arxml", "read", "--workspace", str(root), "--file", str(named)], capsys
    )

    assert code == cli_main.EXIT_SUCCESS
    assert payload["data"]["graph"]["source"]["file_name"] == "named.arxml"
    assert payload["data"]["graph"] == candidate.read_candidate(named)
    # And the decoy is still sitting there unread -- the assertion above is about which file was
    # opened, not about which one exists.
    assert decoy.exists()


def test_a_workspace_that_does_not_exist_changes_nothing_about_a_read(tmp_path, capsys):
    """The shared `--workspace` option is attached to every verb by the tree, and this one ignores
    it completely; a value that would refuse any other verb is simply irrelevant here."""
    code, payload, err = json_run(
        [
            "arxml",
            "read",
            "--workspace",
            str(tmp_path / "nowhere"),
            "--file",
            str(CANDIDATE_DIR / "prefixed-composition.arxml"),
        ],
        capsys,
    )

    assert (code, err) == (cli_main.EXIT_SUCCESS, "")
    assert payload["data"]["graph"] == candidate.read_candidate(
        CANDIDATE_DIR / "prefixed-composition.arxml"
    )


# --------------------------------------------------------------------------
# Determinism, and the M3B-2 boundary.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", candidate_fixtures(), ids=lambda path: path.name)
@pytest.mark.parametrize("extra", [(), ("--projection",)], ids=["graph", "projection"])
def test_two_invocations_over_one_file_produce_identical_bytes(path, extra, capsys):
    """The graph is an evidence artifact: it is committed, digested and compared. A second read that
    differed in a byte -- an iteration order, a float, a set -- would make it uncommittable, and the
    difference would be invisible until something downstream disagreed with itself."""
    _, first, _ = run_cli(
        ["arxml", "read", "--file", str(path), *extra, "--format", "json"], capsys
    )
    _, second, _ = run_cli(
        ["arxml", "read", "--file", str(path), *extra, "--format", "json"], capsys
    )

    assert first == second
    assert first.strip()


def test_the_read_verb_reaches_no_m3b2_capability():
    """Producing a normalized graph is not judging it. No comparison, no expected projection and no
    unexpected-entity policy is reachable from this verb -- asserted on the text of every module of
    the group for the three tokens `test_m2da_acceptance_inventory.py` keeps always-banned, and on
    the option surface for the input such a capability would need: a second artifact to compare the
    first against."""
    for path, source in _arxml_doubles.command_module_sources().items():
        assert _arxml_doubles.m3b2_tokens_reached(source) == [], path
    # Non-vacuous: the scan really did read the modules, and reached `read`'s own names.
    assert {"read_candidate", "read_projection"} <= _arxml_doubles.command_module_identifiers()
    # No option naming a second artifact, whatever it would be called. `--file` is the one document
    # this verb reads and there is deliberately nothing to read it *against*.
    assert not [
        option
        for option in verb_options("read")
        if any(word in option for word in ("expected", "against", "baseline", "compare", "diff"))
    ]


def test_a_refusal_of_a_path_with_no_basename_still_points_somewhere(tmp_path, monkeypatch, capsys):
    """`--file .` names a directory, which the loader refuses -- and `Path(".").name` is `""`, so the
    issue would otherwise point at nothing at all. The operator's own path is not the fallback:
    console output travels, and the directory a document was read from names the machine it was read
    on."""
    monkeypatch.chdir(tmp_path)
    code, payload, _ = json_run(["arxml", "read", "--file", "."], capsys)

    assert code == cli_main.EXIT_ISSUE
    assert issue_codes(payload) == [arxml_commands.ISSUE_DOCUMENT_UNREADABLE]
    assert payload["issues"][0]["location"]
    assert str(tmp_path) not in json.dumps(payload)
