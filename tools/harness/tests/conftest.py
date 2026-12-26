"""Shared pytest setup for `tools/harness/tests`.

The `register_assert_rewrite` call covers every support module (`_*.py`) in this directory, so that
a failed `assert` in one shows the compared values as it does in a test module. The `conftest.py` of
`tools/assessment/tests` does the same for its own directory. It also imports `_built_files.py` from here,
which holds no `assert`; pytest warns about a module that is registered after its import.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.register_assert_rewrite(
    *(
        name
        for path in Path(__file__).parent.glob("_[a-z]*.py")
        if (name := f"{__package__}.{path.stem}") not in sys.modules
    )
)
