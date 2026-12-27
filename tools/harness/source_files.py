"""The two files that are built from the official AUTOSAR archive and that the public copy leaves out.

Both hold AUTOSAR material, so whoever needs them downloads the archive under AUTOSAR's own terms and
builds them with ``python -m tools.harness.source --build <archive>``. This module says where they
belong, which bytes they are, and what a command answers when it needs one that is not there.

Like ``source_facts`` and ``source_emit``, it never imports ``source``: that one runs as
``__main__``, and importing it would load a second copy.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

UPSTREAM_URL = (
    "https://www.autosar.org/fileadmin/standards/R22-11/CP/AUTOSAR_MOD_AISpecification.zip"
)
BUILD_COMMAND = "python -m tools.harness.source --build <archive>"


class SourceFile(NamedTuple):
    """A path relative to the root of the repository, and the SHA-256 of the one right content."""

    path: str
    sha256: str


#: The digest is the one ``PROVENANCE.md`` records.
DERIVED_SUBSET = SourceFile(
    "reference/epb/arch/Epb_ConfigI.arxml",
    "88593016c26940b61ff03330fa4dbd235dc5ccade36ff9a9cb1bba4b6d6e3ad5",
)
#: The digest is the one the validation record of this file names.
KNOWN_GOOD_EXPORT = SourceFile(
    "tools/assessment/fixtures/arxml/epb/known-good-export.arxml",
    "41107264807d5487ddeb4d4a743355c4dcedb36971b21e7711b3729bbb877735",
)
SOURCE_FILES = (DERIVED_SUBSET, KNOWN_GOOD_EXPORT)


def missing_message(path: Path | str) -> str:
    """Why ``path``, one of the two files, is absent and how to build it."""
    return (
        f"{path} is missing. It is made from AUTOSAR material, so the public repository does not "
        f"hold it. Download {UPSTREAM_URL} (AUTOSAR's own terms apply) and run: {BUILD_COMMAND}"
    )


def require_derived_subset(reference_path: Path | str) -> None:
    """Stop a command that reads the architecture of the reference at ``reference_path`` when that
    reference lacks the derived subset: exit code 1 and one message, before any other output. A path
    that has no ``PROVENANCE.md`` either is no reference, and the message says that instead."""
    reference = Path(reference_path)
    subset = reference / "arch" / Path(DERIVED_SUBSET.path).name
    if os.path.lexists(subset):
        return
    if os.path.isfile(reference / "PROVENANCE.md"):
        raise SystemExit(missing_message(subset))
    raise SystemExit(
        f"{reference} is not a reference: neither PROVENANCE.md nor "
        f"{subset.relative_to(reference)} was found in it"
    )
