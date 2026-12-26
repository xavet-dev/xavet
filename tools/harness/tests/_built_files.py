"""How a test of either suite says that it needs one of the two files of `tools.harness.source_files`.

The public copy does not have these files until a reader builds them. A test that needs one is skipped
where it is absent, and only there: a file with wrong content is a failure. A shared helper or fixture
that reads a file calls `built_file`, which skips the tests that use it. A test that comes to the
file on its own way carries `needs_derived_subset` or `needs_known_good_export`. A test that runs once
for each of several documents takes them from `document_parameters`, which skips one alone.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Union

import pytest

from tools.harness.source_files import (
    DERIVED_SUBSET,
    KNOWN_GOOD_EXPORT,
    SourceFile,
    missing_message,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _absent(file: SourceFile) -> bool:
    return not os.path.lexists(REPO_ROOT / file.path)


def built_file(file: SourceFile) -> Path:
    """The path of `file`. Without the file, the running test or fixture is skipped."""
    if _absent(file):
        pytest.skip(missing_message(file.path))
    return REPO_ROOT / file.path


needs_derived_subset = pytest.mark.skipif(
    _absent(DERIVED_SUBSET), reason=missing_message(DERIVED_SUBSET.path)
)
needs_known_good_export = pytest.mark.skipif(
    _absent(KNOWN_GOOD_EXPORT), reason=missing_message(KNOWN_GOOD_EXPORT.path)
)


def document_parameters(documents: Iterable[Union[Path, str]]) -> list:
    """`documents`, absolute or relative to the repository, for `parametrize`."""
    derived = REPO_ROOT / DERIVED_SUBSET.path
    return [
        pytest.param(document, marks=needs_derived_subset)
        if REPO_ROOT / document == derived
        else document
        for document in documents
    ]
