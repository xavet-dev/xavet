"""Shared pytest fixtures for `tools/assessment/tests`.

Session scope means once per process: once in a plain run, once per worker that needs the fixture
with `-n`. A fixture that comes from a support module is imported here and nowhere else, which makes
it one fixture for all modules: pytest builds a fixture that test modules import from each other
once per importing module. A module that defines a fixture of the same name gets its own.

`built_wheel`/`wheel_names` are session-scoped: `test_packaging.py` and the M1, M2Da and M2Db
acceptance suites all inspect a real wheel of this project, and building one is expensive. Sharing the
fixture means one build per process instead of one per consuming module. See `_wheel_inventory.py` for
the build, which takes turns with the builds of other processes, and for the expected contents.

`sessions`/`_met`/`recorded` are session-scoped and `closed`/`met` function-scoped. They are defined
in `_report_session.py`. A test reads the shared sessions and changes only a copy, which is what
`closed` and `met` hand out; a guard at the end of the process fails if a shared directory changed.

The plan tests' workspaces work in the same way, in `_plan_workspace.py`: the `_*_template` fixtures
are session-scoped, and the function-scoped `raw_workspace`, `materialized_workspace`, `built_raw`,
`reviewed_raw` and `reviewed_materialized` hand out functions that copy one. `raw_profile`,
`materialized_profile` and `materialized_pair`, the inputs of those workspaces, are module-scoped.

`recorded_session` and the `source_docs_dir` it uses are session-scoped too, for the
`test_m3a2b_acceptance*.py` files. They are defined in `_m3a2b_session.py`, and the same guard
watches them.

The other imported fixtures each serve the files of one split:

- `graph_validator` and `projection_validator` (`_arxml_candidate.py`), module-scoped: validators
  for the two schemas of the ARXML reader's output
- `join`, `manifest`, `reference_projections`, `merged` and `projection` (`_expected_join.py`),
  module-scoped: the real join configuration and fact manifest, and what is derived from them
- `profile` (`_intake.py`), module-scoped: a committed SUT Profile
- `bundle` (`_cli_arxml_compare.py`), function-scoped: the input files of one `arxml compare` run

`unreadable_links` is function-scoped and runs a test twice: for symlinks that the kernel follows and
a program cannot read, and for those that it cannot even recognize as links.

`epb_rpc`/`epb_manifest` are module-scoped: they give the modules that run the real pipeline the
committed EPB reference-project-contract/fact-manifest YAML. The objects are mutable and cheap to
load, so each module gets its own. A session-scoped fixture cannot take them and calls the loaders
instead. See `_epb_selection.py` for the rest of that shared scaffolding (path
constants, profile loading, selection helpers), which modules import directly.

`epb_manifest_bytes`/`epb_source_docs`/`epb_arxml_resolver`/`epb_rules` are the same pattern for
`build_reference_input_package(...)`'s additional real inputs. See `_epb_reference_input.py` for the
loader functions these wrap, plus the `build_package`/`serialize_fixture` helpers, which modules
import directly.

`response_validator` is session-scoped: `test_protocol_{session,dispatch,server}.py` each validate
every frame their layer emits against the committed response envelope, and compiling that schema plus
the sibling registry its `$ref`s resolve through is the same work in all three. See
`_protocol_fixtures.py` for the loader it wraps, plus the path constants and the request-envelope
builder those modules import directly.

`protocol_stream_claims` is autouse and costs a dict copy per test: `framing.FrameWriter` records
the stream it owns in process-global state (framing rule 11, single ownership), and a test that
fails between claiming a stream and releasing it would otherwise leak that claim into every test
after it -- turning one failure into an unrelated `StreamOwnershipError` somewhere else. Snapshot and
restore make the suite order-safe by construction rather than by every writer remembering a
`try/finally`.

The `register_assert_rewrite` call covers every support module (`_*.py`) in this directory, so that a
failed `assert` in one shows the compared values as it does in a test module. It has to stand before
the first import of a support module, which is why the imports after it carry `# noqa: E402`. Those
marked `F401` as well are fixtures: pytest finds them here by name, and this file does not use them.
"""

from __future__ import annotations

import errno
import os
import stat
import zipfile
from pathlib import Path
from typing import Iterator

import pytest
from jsonschema import Draft202012Validator

# Before the imports below: a support module that is already loaded shows no compared values in a
# failed `assert`.
pytest.register_assert_rewrite(
    *(f"{__package__}.{path.stem}" for path in Path(__file__).parent.glob("_[a-z]*.py"))
)

from tools.assessment.tests import (  # noqa: E402
    _epb_reference_input,
    _epb_selection,
    _protocol_fixtures,
)
from tools.assessment.tests._arxml_candidate import graph_validator, projection_validator  # noqa: E402, F401
from tools.assessment.tests._cli_arxml_compare import bundle  # noqa: E402, F401
from tools.assessment.tests._expected_join import (  # noqa: E402, F401
    join,
    manifest,
    merged,
    projection,
    reference_projections,
)
from tools.assessment.tests._intake import profile  # noqa: E402, F401
from tools.assessment.tests._m3a2b_session import recorded_session, source_docs_dir  # noqa: E402, F401
from tools.assessment.tests._plan_workspace import (  # noqa: E402, F401
    _built_raw_template,
    _materialized_template,
    _raw_template,
    _reviewed_materialized_template,
    _reviewed_raw_template,
    built_raw,
    materialized_pair,
    materialized_profile,
    materialized_workspace,
    raw_profile,
    raw_workspace,
    reviewed_materialized,
    reviewed_raw,
)
from tools.assessment.tests._report_session import _met, closed, met, recorded, sessions  # noqa: E402, F401
from tools.assessment.tests._wheel_inventory import build_wheel  # noqa: E402
from tools.assessment.workbench.protocol import framing  # noqa: E402


@pytest.fixture(scope="session")
def response_validator() -> Draft202012Validator:
    """The committed response envelope, with every protocol schema pre-loaded so its `$ref` to the
    error object resolves offline. Built from the files rather than from the implementation: a suite
    validating against the schema the implementation chose would prove only self-consistency."""
    return _protocol_fixtures.validator_for("protocol-envelope-response")


@pytest.fixture(autouse=True)
def protocol_stream_claims() -> Iterator[None]:
    snapshot = dict(framing._CLAIMED_STREAMS)
    try:
        yield
    finally:
        framing._CLAIMED_STREAMS.clear()
        framing._CLAIMED_STREAMS.update(snapshot)


@pytest.fixture(scope="session")
def built_wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest_dir = tmp_path_factory.mktemp("wheel-build")
    return build_wheel(dest_dir)


@pytest.fixture(scope="session")
def wheel_names(built_wheel: Path) -> list[str]:
    with zipfile.ZipFile(built_wheel) as zf:
        return zf.namelist()


@pytest.fixture(scope="module")
def epb_rpc() -> dict:
    return _epb_selection.load_yaml(_epb_selection.RPC_PATH)


@pytest.fixture(scope="module")
def epb_manifest() -> dict:
    return _epb_selection.load_yaml(_epb_selection.MANIFEST_PATH)


@pytest.fixture(scope="module")
def epb_manifest_bytes() -> bytes:
    return _epb_reference_input.load_manifest_bytes()


@pytest.fixture(scope="module")
def epb_source_docs() -> dict:
    return _epb_reference_input.load_source_docs()


@pytest.fixture(scope="module")
def epb_arxml_resolver():
    return _epb_reference_input.build_arxml_resolver()


@pytest.fixture(scope="module")
def epb_rules() -> dict:
    return _epb_reference_input.load_rules()


@pytest.fixture(params=["not read", "not seen"])
def unreadable_links(request, monkeypatch):
    """Symlinks with "unreadable" in their name are followed by the kernel and not read by us.

    macOS has them: `chmod -h 000`, and an ACL that denies `readattr` hides from `lstat` that there
    is a link at all. The refusal is injected, so that every system can test it.
    """
    readlink, lstat, status = os.readlink, os.lstat, os.stat

    def check(path):
        if "unreadable" in os.path.basename(os.fspath(path)) and stat.S_ISLNK(lstat(path).st_mode):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(path))

    def refuse_readlink(path, *args, **kwargs):
        check(path)
        return readlink(path, *args, **kwargs)

    def refuse_lstat(path, *args, **kwargs):
        check(path)
        return lstat(path, *args, **kwargs)

    def refuse_stat(path, *args, follow_symlinks=True, **kwargs):
        if not follow_symlinks:
            check(path)
        return status(path, *args, follow_symlinks=follow_symlinks, **kwargs)

    monkeypatch.setattr(os, "readlink", refuse_readlink)
    if request.param == "not seen":
        monkeypatch.setattr(os, "lstat", refuse_lstat)
        monkeypatch.setattr(os, "stat", refuse_stat)
