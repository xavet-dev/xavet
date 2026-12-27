"""Tests for `tools/assessment/_yaml_loading.py`: every document that cannot be read is a
`yaml.YAMLError`.

Whether there is an integer that the interpreter will not print depends on its settings:
`PYTHONINTMAXSTRDIGITS=0` switches the limit off. The tests therefore set the answer of the
interpreter themselves, and one asks the real one.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

from tools.assessment import _yaml_loading
from tools.assessment.arxml import record
from tools.assessment.compare import reading
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import session_manifest, workspace
from tools.assessment.workbench.assessment_session import SESSION_MANIFEST_NAME
from tools.assessment.workbench.cli import intake_commands
from tools.assessment.workbench.cli import main as cli_main
from tools.assessment.workbench.errors import WorkbenchError

ASSESSMENT_DIR = Path(_yaml_loading.__file__).resolve().parent

HUGE = ("1" * 5000, "0x" + "f" * 5000)


class _Refused(Exception):
    """A refusal of the shape `reading.read_yaml_document` is given: a reason and a detail."""


@pytest.fixture
def digit_limit(monkeypatch):
    """The refusal of an interpreter that has the limit, whatever its settings."""

    def refuse(loader, node):
        raise ValueError("Exceeds the limit (4300 digits) for integer string conversion")

    monkeypatch.setattr(_yaml_loading.SafeLoader, "construct_yaml_int", refuse)


@pytest.mark.parametrize("number", HUGE, ids=["decimal", "hexadecimal"])
def test_a_huge_integer_is_read_whole_or_refused_as_yaml(number):
    # Both answers are safe: a number that was read can be written again, and one that could not be
    # is an unreadable document like any other. What may not happen is the bare `ValueError`.
    try:
        value = _yaml_loading.safe_load(f"a: {number}")["a"]
    except yaml.YAMLError as exc:
        assert "too many digits" in str(exc)
    else:
        assert value == int(number, 0)
        assert str(value)


def test_every_reader_of_an_outside_document_reports_it_in_its_own_words(tmp_path, digit_limit):
    path = tmp_path / "document.yaml"
    path.write_text("a: 1\n", encoding="utf-8")

    with pytest.raises(record.RecordError, match="not valid YAML"):
        record.read_record(path)
    with pytest.raises(WorkbenchError) as caught:
        intake_commands._load_document(path, "--profile")
    assert caught.value.code == "input-file-invalid"
    with pytest.raises(_Refused) as refused:
        reading.read_yaml_document(
            path,
            error=_Refused,
            unreadable="unreadable",
            not_yaml="not-yaml",
            label="map",
        )
    assert refused.value.args[0] == "not-yaml"


def test_a_manifest_holding_one_is_invalid(tmp_path, digit_limit):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor@example.com")
    manifest = root / workspace.WORKSPACE_MANIFEST_NAME
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\nmore: 1\n", encoding="utf-8")
    codes = [issue.code for issue in workspace.validate_workspace(root).issues]
    assert codes == ["workspace-manifest-invalid"]

    (tmp_path / SESSION_MANIFEST_NAME).write_text("a: 1\n", encoding="utf-8")
    with pytest.raises(WorkbenchError, match="not parseable YAML"):
        session_manifest._load_layout(tmp_path)


#: Scalars that PyYAML takes for a type and cannot convert to it, by the error it lets through.
UNREADABLE = {
    "2020-99-99": ValueError,
    "2020-01-01T25:00:00": ValueError,
    "2020-01-01T00:00:00+99:99": ValueError,
    "!!timestamp today": AttributeError,
    "!!timestamp {=: 2020-99-99}": TypeError,
    "0x_": ValueError,
    "0b_": ValueError,
    "!!int many": ValueError,
    "!!int ''": IndexError,
    "!!float much": ValueError,
    "!!float ''": IndexError,
    "1" + ":0" * 200 + ".5": OverflowError,
    "!!bool maybe": KeyError,
    '"\\U00110000"': ValueError,
}


@pytest.mark.parametrize("scalar", UNREADABLE, ids=lambda text: text[:30])
def test_a_scalar_that_cannot_be_converted_is_refused_as_yaml(scalar):
    with pytest.raises(UNREADABLE[scalar]):
        yaml.safe_load(scalar)

    for text in (scalar, f"a:\n  - b: {scalar}\n", f"{{? {scalar} : 1}}", f"--- {scalar}\n..."):
        with pytest.raises(yaml.YAMLError):
            _yaml_loading.safe_load(text)
        with pytest.raises(yaml.YAMLError):
            _yaml_loading.safe_load(text.encode())


@pytest.mark.parametrize("scalar", ["2020-99-99", "!!bool maybe", '"\\U00110000"'])
def test_the_refusal_says_where_the_scalar_stands(scalar):
    with pytest.raises(yaml.YAMLError, match="line 3, column"):
        _yaml_loading.safe_load(f"a: 1\nb: 2020-01-01\nc: {scalar}\nd: 1\n")


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
def test_an_error_that_is_not_about_the_document_keeps_its_name(monkeypatch, error):
    def fail(loader, node):
        raise error

    monkeypatch.setattr(_yaml_loading.SafeLoader, "construct_yaml_int", fail)

    with pytest.raises(error):
        _yaml_loading.safe_load("a: 1")


@pytest.mark.parametrize("scalar", ["2020-99-99", "!!bool maybe", '"\\U00110000"'])
def test_no_reader_lets_the_conversion_error_through(tmp_path, scalar):
    path = tmp_path / "document.yaml"
    path.write_text(f"a: {scalar}\n", encoding="utf-8")
    (tmp_path / SESSION_MANIFEST_NAME).write_text(f"a: {scalar}\n", encoding="utf-8")

    with pytest.raises(record.RecordError, match="not valid YAML"):
        record.read_record(path)
    with pytest.raises(WorkbenchError) as caught:
        intake_commands._load_document(path, "--profile")
    assert caught.value.code == "input-file-invalid"
    with pytest.raises(_Refused) as refused:
        reading.read_yaml_document(
            path, error=_Refused, unreadable="unreadable", not_yaml="not-yaml", label="map"
        )
    assert refused.value.args[0] == "not-yaml"
    with pytest.raises(WorkbenchError) as caught:
        session_manifest._load_layout(tmp_path)
    assert caught.value.code == "workspace-manifest-invalid"


def test_a_manifest_with_an_impossible_date_is_invalid_and_not_a_crash(tmp_path, capsys):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor@example.com")
    manifest = root / workspace.WORKSPACE_MANIFEST_NAME
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + "\nzz: 2020-99-99\n", encoding="utf-8"
    )

    assert cli_main.main(["-w", str(root), "workspace", "validate"]) == cli_main.EXIT_ISSUE
    assert "workspace-manifest-invalid" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    ["0", "-17", "0x1F", "0b101", "017", "1_000", "1:30", "2.5", "x", "2020-02-29", "yes", "~"],
)
def test_everything_else_reads_as_yaml_reads_it(text):
    assert _yaml_loading.safe_load(text) == yaml.safe_load(text)


def test_only_package_data_and_own_output_are_read_with_the_plain_loader():
    plain = {
        path.relative_to(ASSESSMENT_DIR).as_posix()
        for path in ASSESSMENT_DIR.rglob("*.py")
        if "tests" not in path.relative_to(ASSESSMENT_DIR).parts
        and any(
            isinstance(node, ast.Attribute)
            and node.attr in {"safe_load", "SafeLoader"}
            and isinstance(node.value, ast.Name)
            and node.value.id == "yaml"
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        )
    }

    assert plain == {
        "_yaml_loading.py",
        # Package data.
        "catalog/render.py",
        "catalog_loader.py",
        "resolver.py",
        # `validate_yaml_file`, which no module of the program calls.
        "schema.py",
        # Reads back the manifest it has just written.
        "workbench/storage.py",
    }
