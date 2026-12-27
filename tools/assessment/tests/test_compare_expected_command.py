"""What `python -m tools.assessment.compare.expected` answers when it cannot make the identity map.

Each command runs as a real process on a small reference in a temporary directory, so the tests need
none of the files that the public copy leaves out. A refusal is one message on stderr that names the
file, exit code 1, no traceback, and nothing is changed.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
import yaml

from tools.assessment.compare import comparison
from tools.assessment.compare import expected as expected_module
from tools.assessment.tests import _compare_doubles, _wheel_inventory
from tools.assessment.tests._cli_arxml_compare import DOCUMENT, _reference

DOCUMENT_PATH = "arch/authored.arxml"
JOIN = "contract/architecture-join.yaml"
MANIFEST = "contract/fact-manifest.yaml"
OUT = "map.yaml"
BEFORE = "# what stood here before\n"


@pytest.fixture
def reference(tmp_path):
    root = _reference(tmp_path).parents[1]
    (root / OUT).write_text(BEFORE, encoding="utf-8")
    return root


def _arguments(root, **changes):
    options = {
        "join": root / JOIN,
        "manifest": root / MANIFEST,
        "reference-root": root,
        "out": root / OUT,
        "capability": comparison.CAPABILITY_ID,
        **changes,
    }
    return [word for name, value in options.items() for word in (f"--{name}", str(value))]


def _run(root, **changes):
    return subprocess.run(
        [sys.executable, "-m", "tools.assessment.compare.expected", *_arguments(root, **changes)],
        cwd=_wheel_inventory.REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _content(root):
    return {path: path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


def _refusal(root, **changes):
    """The message of a run that is refused in the one form every refusal has."""
    before = _content(root)

    result = _run(root, **changes)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    assert _content(root) == before
    return result.stderr


def _write(path, text):
    return lambda root: (root / path).write_text(text, encoding="utf-8")


def _remove(path):
    return lambda root: (root / path).unlink()


def _join(**changes):
    def change(root):
        document = yaml.safe_load((root / JOIN).read_text(encoding="utf-8"))
        _compare_doubles.write_yaml(root / JOIN, {**document, **changes})

    return change


def _one_fact(local_key, tags=("authored",)):
    fact = _compare_doubles.fact(f"architecture:arxml-graph-entity:{local_key}", tags=tags)
    return lambda root: _compare_doubles.write_yaml(root / MANIFEST, {"facts": [fact]})


def _directory_instead_of_the_document(root):
    (root / DOCUMENT_PATH).unlink()
    (root / DOCUMENT_PATH).mkdir()


#: The vendor package holds an interface of the same name as the one in the other package.
AMBIGUOUS_DOCUMENT = DOCUMENT.replace("UNIT>", "SENDER-RECEIVER-INTERFACE>").replace(
    "VendorUnit", "Iface"
)

#: The reason, the file or directory that the message begins with, and what is wrong.
REFUSALS = [
    ("join-unreadable", JOIN, _remove(JOIN)),
    ("join-not-yaml", JOIN, _write(JOIN, "sources: [\n")),
    ("join-not-a-mapping", JOIN, _write(JOIN, "- sources\n")),
    ("join-malformed", JOIN, _join(sources={})),
    ("capability-mismatch", JOIN, _join(capability_id="another-capability")),
    ("manifest-not-a-manifest", MANIFEST, _remove(MANIFEST)),
    ("manifest-not-a-manifest", MANIFEST, _write(MANIFEST, "facts: [\n")),
    ("manifest-not-a-manifest", MANIFEST, _write(MANIFEST, "- facts\n")),
    ("manifest-not-a-manifest", MANIFEST, _write(MANIFEST, "no_facts: 1\n")),
    ("unknown-collection-token", MANIFEST, _one_fact("port/authored/P")),
    ("unknown-source-tag", MANIFEST, _one_fact("interface/authored/Iface", tags=())),
    ("malformed-canonical-id", MANIFEST, _one_fact("interface/authored/a/b/c")),
    ("reference-unreadable", "", _write(DOCUMENT_PATH, "<AUTOSAR>")),
    ("reference-unreadable", "", _write(DOCUMENT_PATH, '<?xml version="1.0" encoding="foo"?><A/>')),
    ("reference-unreadable", "", _directory_instead_of_the_document),
    ("reference-unreadable", "", _join(sources={"authored": "arch/a\0b.arxml"})),
    ("ambiguous-expected-entity", "", _write(DOCUMENT_PATH, AMBIGUOUS_DOCUMENT)),
    ("expected-key-collision", "", _join(sources={"one": DOCUMENT_PATH, "two": DOCUMENT_PATH})),
]


@pytest.mark.parametrize(("reason", "about", "spoil"), REFUSALS)
def test_an_input_that_cannot_be_used_is_refused_with_its_reason_and_its_path(
    reference, reason, about, spoil
):
    spoil(reference)

    message = _refusal(reference)

    assert message.startswith(f"{reference / about}: {reason}: ")
    if reason == "reference-unreadable":
        assert "the reference document tagged 'authored' at 'arch/" in message


def test_every_reason_of_the_module_is_tried_above():
    assert {reason for reason, _, _ in REFUSALS} == set(
        expected_module.EXPECTED_PROJECTION_REFUSAL_REASONS
    )


def test_a_wrong_capability_is_refused_with_both_names(reference):
    message = _refusal(reference, capability="another-capability")

    assert message.startswith(f"{reference / JOIN}: capability-mismatch: ")
    assert repr("another-capability") in message
    assert repr(comparison.CAPABILITY_ID) in message


def test_an_absent_reference_document_is_named_and_the_message_says_how_to_go_on(reference):
    (reference / DOCUMENT_PATH).unlink()

    assert _refusal(reference) == (
        f"{reference / DOCUMENT_PATH} is missing. The join configuration names it as a document of "
        "the reference. If --reference-root is right, see the README of the project: it says how "
        "to get the files that are not included.\n"
    )


def test_a_reference_root_that_does_not_exist_is_refused_in_the_same_way(reference):
    root = reference / "nowhere"

    message = _refusal(reference, **{"reference-root": root})

    assert message.startswith(f"{root / DOCUMENT_PATH} is missing. ")


@pytest.mark.parametrize("out", ["contract", "nowhere/map.yaml", f"{OUT}/map.yaml"])
def test_an_output_that_cannot_be_written_is_refused_with_its_path(reference, out):
    message = _refusal(reference, out=reference / out)

    assert message.startswith(f"{reference / out} could not be written: ")
    assert message.count("\n") == 1


def test_the_same_reference_with_nothing_wrong_gives_the_map(reference):
    """Without this the tests above would pass for a command that refuses everything."""
    result = _run(reference)

    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == f"wrote {reference / OUT} with 2 entries\n"
    assert len(yaml.safe_load((reference / OUT).read_text(encoding="utf-8"))["entries"]) == 2


@pytest.mark.parametrize("name", ["read_manifest", "derive_expected_projection"])
@pytest.mark.parametrize("bug", [KeyError, ValueError, OSError])
def test_a_bug_is_not_taken_for_a_refusal(reference, monkeypatch, name, bug):
    def broken(*_arguments, **_options):
        raise bug("a bug")

    monkeypatch.setattr(expected_module, name, broken)

    with pytest.raises(bug, match="a bug"):
        expected_module._regenerate(_arguments(reference))
    assert (reference / OUT).read_text(encoding="utf-8") == BEFORE


def test_text_that_cannot_be_encoded_does_not_empty_the_output(reference):
    _join(reference_id="a\ud800b")(reference)

    with pytest.raises(UnicodeEncodeError):
        expected_module._regenerate(_arguments(reference))
    assert (reference / OUT).read_text(encoding="utf-8") == BEFORE
