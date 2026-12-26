"""Every link of the open documents leads somewhere, and every file and command that they name exists.

`faults(path, text)` names each link and each repository path of one document that leads nowhere, or to
a Markdown document that is not open. The tests at the end ask it about texts with a planted fault.

`_open_documents.py` lists the documents. The commands that the text of each one names are looked up in
the parser here, and so are those in the blocks of the README and of the extension document.
`test_user_guide.py` checks the blocks of the guide.
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Iterator

import pytest

from tools.assessment.tests._documented_commands import (
    COMMAND_LANGUAGE,
    blocks,
    command_lines,
    commands_in,
    inline_code,
    problems_in,
    prose_faults,
    without_blocks,
)
from tools.assessment.tests._open_documents import OPEN_DOCUMENTS, REFERENCE_DOCUMENTS
from tools.assessment.tests._wheel_inventory import REPO_ROOT
from tools.harness.source_files import SOURCE_FILES

README = "README.md"
EXTENSION = "docs/assessor-workbench-extension.md"
GUIDE = "docs/user-guide.md"
CLI_REFERENCE = "docs/assessor-workbench-cli.md"

#: The documents whose code spans name no option of another program: in them an option of no command
#: is a fault too. And how many commands each names at least, so that a reader that finds none fails.
EVERY_OPTION = {GUIDE: 15, CLI_REFERENCE: 150}

#: In the examples these are files of the system under assessment.
SUT_FOLDER = "docs/dev/"

#: The public copy does not have these until its reader builds them.
BUILT_FILES = {file.path for file in SOURCE_FILES}

_PATH = re.compile(r"(?:docs|tools|reference|clients)/[^\s\"'`]*")
#: In the prose a path is a word with an extension or a final `/`: `tools/instructions` is a phrase.
_PROSE_PATH = re.compile(r"(?<![\w/.-])(?:docs|tools|reference|clients)/[\w./*-]*(?:\.\w+|/)")
_EXTERNAL = re.compile(r"(?:https?|mailto):")


# --------------------------------------------------------------------------
# Reading a document
# --------------------------------------------------------------------------


def _anchors(markdown: str) -> set[str]:
    """The anchor that GitHub gives to each heading."""
    found: set[str] = set()
    for title in re.findall(r"(?m)^#{1,6} +(.+?) *$", without_blocks(markdown)):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        number, anchor = 0, slug
        while anchor in found:
            number += 1
            anchor = f"{slug}-{number}"
        found.add(anchor)
    return found


def _prose(markdown: str) -> str:
    """The text outside the blocks, each code span replaced by a word."""
    return re.sub(r"(`+)(?!`).+?(?<!`)\1(?!`)", "code", without_blocks(markdown), flags=re.DOTALL)


def _links(markdown: str) -> Iterator[tuple[str, str]]:
    """What each link is written as, and its target; `""` for a reference that nothing defines."""
    prose = _prose(markdown)
    for target in re.findall(r"\]\(\s*<?([^)\s>]*)", prose):
        yield f"link ({target})", target
    for target in re.findall(r"<(?:a|img)\b[^>]*?\b(?:href|src)=[\"']([^\"']*)", prose):
        yield f"link ({target})", target
    defined = {
        " ".join(label.lower().split()): target
        for label, target in re.findall(r"(?m)^ {0,3}\[([^\]]+)\]:\s*<?([^\s>]+)", prose)
    }
    for label, target in defined.items():
        yield f"link [{label}]: {target}", target
    for text, label in re.findall(r"\[([^\[\]]*)\]\[([^\[\]]*)\]", prose):
        name = " ".join((label or text).lower().split())
        if name not in defined:
            yield f"link [{name}]", ""


def _paths(markdown: str) -> set[str]:
    """The repository paths in code spans, in `sh` blocks and in the prose outside links. A path with
    `<...>` is a pattern."""
    words = [word for span in inline_code(markdown) for word in span]
    words += [
        word
        for block in blocks(markdown)
        if block.language == COMMAND_LANGUAGE
        for word in block.text.split()
    ]
    words += _PROSE_PATH.findall(re.sub(r"\]\([^)]*\)", "]", _prose(markdown)))
    return {
        word
        for word in words
        if _PATH.fullmatch(word) and "<" not in word and not word.startswith(SUT_FOLDER)
    }


# --------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------


def _closed(path: str) -> bool:
    return path.endswith(".md") and path not in OPEN_DOCUMENTS + REFERENCE_DOCUMENTS


def _problem_with_link(document: str, markdown: str, target: str) -> str:
    if not target:
        return "has no target"
    if _EXTERNAL.match(target):
        return ""
    path, _, anchor = target.partition("#")
    name = (
        posixpath.normpath(posixpath.join(posixpath.dirname(document), path)) if path else document
    )
    if path.startswith("/") or name.startswith("../"):
        return "leads out of the repository"
    if not (REPO_ROOT / name).exists():
        return "no such file"
    if _closed(name):
        return "not an open document"
    if anchor:
        text = markdown if name == document else (REPO_ROOT / name).read_text(encoding="utf-8")
        if anchor not in _anchors(text):
            return "no such heading"
    return ""


def link_faults(document: str, markdown: str) -> list[str]:
    return [
        f"{document}: {written}: {problem}"
        for written, target in _links(markdown)
        if (problem := _problem_with_link(document, markdown, target))
    ]


def path_faults(document: str, markdown: str) -> list[str]:
    found = []
    for path in sorted(_paths(markdown)):
        if path not in BUILT_FILES and not any(REPO_ROOT.glob(path.rstrip("/"))):
            found.append(f"{document}: {path}: no such file")
        elif _closed(path):
            found.append(f"{document}: {path}: not an open document")
    return found


def faults(document: str, markdown: str) -> list[str]:
    return link_faults(document, markdown) + path_faults(document, markdown)


def _read(document: str) -> str:
    return (REPO_ROOT / document).read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# The documents
# --------------------------------------------------------------------------


@pytest.mark.parametrize("document", OPEN_DOCUMENTS)
def test_every_link_and_path_of_an_open_document_exists(document):
    assert faults(document, _read(document)) == []


@pytest.mark.parametrize("document", REFERENCE_DOCUMENTS)
def test_every_link_of_a_reference_document_exists(document):
    assert link_faults(document, _read(document)) == []


def test_the_documents_hold_links_anchors_and_paths():
    """A reader that finds nothing would pass the tests above."""
    links = [target for name in OPEN_DOCUMENTS for _, target in _links(_read(name))]
    assert len(links) > 25
    assert any("#" in target for target in links)
    without_a_path = {name for name in OPEN_DOCUMENTS if not list(_paths(_read(name)))}
    assert without_a_path == {"CONTRIBUTING.md", "SECURITY.md"}


def test_the_readme_links_every_open_document_of_docs():
    linked = {target.partition("#")[0] for _, target in _links(_read(README))}
    assert {name for name in OPEN_DOCUMENTS if name.startswith("docs/")} <= linked


@pytest.mark.parametrize("document", [README, EXTENSION])
def test_the_program_accepts_every_command_shown(document):
    assert problems_in(commands_in(_read(document)), document) == []


@pytest.mark.parametrize("document", [README, EXTENSION])
def test_the_reading_finds_every_command_of_the_blocks(document):
    """Counted a second way: the lines that hold the word `xavet`."""
    text = _read(document)
    assert sorted({command.line for command in commands_in(text)}) == command_lines(text)


@pytest.mark.parametrize("document", OPEN_DOCUMENTS)
def test_every_command_and_option_named_in_the_text_exists(document):
    assert prose_faults(_read(document), every_option=document in EVERY_OPTION).faults == []


def test_the_text_names_commands():
    """A reading that finds nothing would pass the test above."""
    seen = {
        name: prose_faults(_read(name), every_option=True).commands_seen for name in EVERY_OPTION
    }
    assert all(seen[name] > least for name, least in EVERY_OPTION.items()), seen
    assert prose_faults(_read(README), every_option=False).commands_seen


def test_the_readme_shows_a_command():
    assert commands_in(_read(README))


def test_every_npm_script_shown_exists():
    scripts = json.loads(_read("clients/vscode/package.json"))["scripts"]
    shown = {
        name
        for document in (README, EXTENSION, "clients/vscode/README.md")
        for name in re.findall(r"npm --prefix clients/vscode run ([\w:-]+)", _read(document))
    }
    assert shown
    assert shown <= set(scripts), sorted(shown - set(scripts))


def test_the_extension_document_names_what_the_manifest_contributes():
    """Every command with its title, every view and every setting, and no other `xavet.` name."""
    contributed = json.loads(_read("clients/vscode/package.json"))["contributes"]
    commands = {
        f"| `{entry['category']}: {entry['title']}` | `{entry['command']}` |"
        for entry in contributed["commands"]
    }
    views = {f"| {entry['name']} | `{entry['id']}` |" for entry in contributed["views"]["xavet"]}
    settings = set(contributed["configuration"]["properties"])
    text = _read(EXTENSION)

    assert sorted(row for row in commands | views if f"\n{row}" not in text) == []
    known = {re.findall(r"`(xavet\.\w+)`", row)[0] for row in commands | views} | settings
    assert set(re.findall(r"`(xavet\.\w+)`", text)) == known | {"xavet.state"}


# --------------------------------------------------------------------------
# The check itself: a planted fault is reported by name
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "report"),
    [
        pytest.param("[a](gone.md)", "link (gone.md): no such file", id="a missing file"),
        pytest.param(
            "[`a`](gone.md 'title')", "link (gone.md): no such file", id="a link with a title"
        ),
        pytest.param("![a](gone.png)", "link (gone.png): no such file", id="an image"),
        pytest.param('<img src="gone.png">', "link (gone.png): no such file", id="an HTML image"),
        pytest.param(
            "[a](user-guide.md#nowhere)",
            "link (user-guide.md#nowhere): no such heading",
            id="an anchor",
        ),
        pytest.param("# Here\n[a](#there)", "link (#there): no such heading", id="an own anchor"),
        pytest.param(
            "[a][b]\n\n[b]: gone.md", "link [b]: gone.md: no such file", id="a definition"
        ),
        pytest.param("[a][b]", "link [b]: has no target", id="an undefined reference"),
        pytest.param("[a][]", "link [a]: has no target", id="an undefined short reference"),
        pytest.param(
            "[a](../../x.md)",
            "link (../../x.md): leads out of the repository",
            id="a link outside the repository",
        ),
        pytest.param(
            "[a](/README.md)",
            "link (/README.md): leads out of the repository",
            id="an absolute link",
        ),
        pytest.param("see `docs/gone.md`", "docs/gone.md: no such file", id="a path"),
        pytest.param("see `docs/gone-*.md`", "docs/gone-*.md: no such file", id="a pattern"),
        pytest.param(
            "```sh\npython tools/gone.py\n```", "tools/gone.py: no such file", id="a block"
        ),
        pytest.param("see docs/gone.md.", "docs/gone.md: no such file", id="a path in the prose"),
    ],
)
def test_a_fault_is_reported_by_name(text, report):
    assert faults(EXTENSION, text) == [f"{EXTENSION}: {report}"]


@pytest.mark.parametrize(
    ("document", "old", "new", "wrong"),
    [
        pytest.param(
            GUIDE, "`session compare`", "`session compere`", "session compere", id="a bare verb"
        ),
        pytest.param(
            CLI_REFERENCE,
            "`xavet arxml read`",
            "`xavet arxmls read`",
            "xavet arxmls read",
            id="an unknown group",
        ),
        pytest.param(
            README,
            "`xavet arxml validate`",
            "`xavet arxml valid`",
            "xavet arxml valid",
            id="an unknown verb in the README",
        ),
        pytest.param(
            "docs/assessment-methodology.md",
            "`xavet session verdicts`",
            "`xavet session verdict`",
            "xavet session verdict",
            id="an unknown verb in the methodology",
        ),
        pytest.param(GUIDE, "`--actor`", "`--acter`", "--acter", id="an option of no command"),
    ],
)
def test_a_wrong_command_in_the_text_is_reported(document, old, new, wrong):
    text = _read(document)
    assert old in text
    found = prose_faults(text.replace(old, new, 1), every_option=document in EVERY_OPTION)
    assert wrong in found.faults


def test_a_document_that_exists_but_is_not_open_is_reported(monkeypatch):
    """The working repository holds closed documents too, so there it is not enough that a file exists."""
    opened = tuple(name for name in OPEN_DOCUMENTS if name != GUIDE)
    monkeypatch.setitem(globals(), "OPEN_DOCUMENTS", opened)
    assert faults(EXTENSION, "[a](user-guide.md) and `docs/user-guide.md`") == [
        f"{EXTENSION}: link (user-guide.md): not an open document",
        f"{EXTENSION}: docs/user-guide.md: not an open document",
    ]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("[a](https://example.test/gone.md)", id="an address"),
        pytest.param("[a](user-guide.md#3-terms) [b](../README.md)", id="relative links"),
        pytest.param(
            "# A `b`: c, d\n# A `b`: c, d\n[a](#a-b-c-d-1)", id="the anchor of a second heading"
        ),
        pytest.param("[a][B c]\n\n[b  C]: user-guide.md", id="a reference"),
        pytest.param(
            "`[a](gone.md)`, ``[a][`b`]``\n```text\n[a](gone.md)\n```", id="links inside code"
        ),
        pytest.param(
            "`docs/dev/create-arxml.md` `tools/<name>.py` `tools/assessment/*.py`",
            id="a SUT file, a placeholder and a glob",
        ),
        pytest.param("the tools/instructions, and [a](user-guide.md)", id="words in the prose"),
    ],
)
def test_a_correct_text_has_no_fault(text):
    assert faults(EXTENSION, text) == []
