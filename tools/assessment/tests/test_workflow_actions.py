"""Every action that a workflow uses is pinned by a full commit SHA, with its version in a comment.

A tag can be moved to other code after it was read. A commit cannot.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOW_DIR = Path(__file__).resolve().parents[3] / ".github" / "workflows"
#: `uses` in any form of YAML: after a dash, in quotes, or inside braces.
USES = re.compile(r"""\buses["']?\s*:""")
PINNED = re.compile(r"\s*(?:- )?uses: [\w.-]+/[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+")


def _unpinned(text: str) -> list[str]:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return [line.strip() for line in lines if USES.search(line) and not PINNED.fullmatch(line)]


def test_every_action_is_pinned_by_a_full_commit_sha():
    texts = {path.name: path.read_text(encoding="utf-8") for path in WORKFLOW_DIR.glob("*.y*ml")}

    assert USES.search(texts["ci.yml"])
    assert {name: _unpinned(text) for name, text in texts.items() if _unpinned(text)} == {}


def test_one_action_has_one_version():
    """Two pins of one action are a raise that missed a place."""
    text = "\n".join(path.read_text(encoding="utf-8") for path in WORKFLOW_DIR.glob("*.y*ml"))
    pins = set(re.findall(r"uses: (\S+)@(\S+)  # (\S+)", text))

    assert len(pins) == len({name for name, _, _ in pins})


@pytest.mark.parametrize(
    "line",
    [
        "        uses: actions/checkout@v6.0.2",
        "        uses: actions/checkout@main  # v6.0.2",
        "        uses: actions/checkout@de0fac2  # v6.0.2",
        "        uses: actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd",
        "        uses: docker://alpine:3.20",
        '      - "uses": actions/checkout@v6.0.2',
        "      - {uses: actions/checkout@v6.0.2}",
    ],
)
def test_the_guard_rejects_a_line_that_is_not_pinned(line):
    assert _unpinned(line) == [line.strip()]
