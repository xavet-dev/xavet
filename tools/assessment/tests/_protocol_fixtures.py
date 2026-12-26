"""Shared scaffolding for the protocol test modules (M2Db-1).

The same role `_workbench_fixtures.py`, `_epb_selection.py` and `_wheel_inventory.py` play for the
milestones before it: the *path to the contract*, the *shape of a request*, the *walk over the
frozen corpus* and the *spelling of a registry row* are one answer each, so
`test_protocol_{contract,framing,session,dispatch,server}.py`, `test_m2db1_acceptance.py` and
`test_m2db_acceptance.py` cannot drift into several of them. The `response_validator` fixture built
on top of `validator_for` lives in `conftest.py`, where pytest can share one compiled validator
across the whole run.

Two boundaries this module keeps, because they are what the suites above it are worth:

* **The schemas are read from disk, never from the implementation.** `validator_for` compiles the
  committed `schemas/*.schema.json` documents with every sibling pre-loaded into a `referencing`
  registry, so a `$ref` resolves offline and a suite validating a server's frame is validating it
  against the *file*. A validator borrowed from `session.validator_for` would prove only that the
  server agrees with itself.
* **What each suite *claims* stays in that suite.** The v1 method list, the expectation tables and
  the digests are deliberately restated per module -- a shared copy of an expectation is a shared
  place to edit it, which is exactly how an acceptance suite stops being independent evidence. Only
  the plumbing is here.

`request` spells the envelope with `session.PROTOCOL_TOKEN` rather than with a literal, which is the
right way round for the two suites that drive the server through it: they are asserting what the
server does with a frame, not what the token is. The suites that assert the token itself
(`test_protocol_contract.py`, `test_packaging.py`) spell it out independently and do not use this
builder.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from tools.assessment.workbench.protocol import session

REPO_ROOT = Path(__file__).resolve().parents[3]
PROTOCOL_DIR = REPO_ROOT / "tools" / "assessment" / "workbench" / "protocol"
SCHEMAS_DIR = PROTOCOL_DIR / "schemas"
FIXTURES_DIR = PROTOCOL_DIR / "fixtures"
FRAMING_DIR = FIXTURES_DIR / "framing"
CONTRACT_DOC = REPO_ROOT / "docs" / "assessor-workbench-protocol.md"

SCHEMA_FILE_SUFFIX = ".schema.json"

#: The actor a materialized test workspace is created under.
ACTOR = "assessor@example.test"

#: The identity the committed `fixtures/framing/accept/handshake-request.bin` was written with, so a
#: suite building a handshake by hand builds the one the corpus pins.
HANDSHAKE_PARAMS = {"client": "headless", "client_version": "0.1.0"}


class _Omitted:
    def __repr__(self) -> str:  # pragma: no cover - diagnostic only
        return "<omitted>"


#: Removes a key from a built envelope entirely, which is a different fault from carrying it with a
#: bad value -- and the difference is contract-visible (a missing `protocol` is `request-invalid`, a
#: wrong one is `protocol-version-unsupported`).
OMIT = _Omitted()


def digest_of(path: Path) -> str:
    """One file's SHA-256, hex. The spelling both acceptance suites' freeze tables are written in."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_files() -> dict[str, Path]:
    """Every committed schema and fixture, keyed by its path relative to the protocol package.

    Derived from the directories rather than from either suite's digest table, so a file a plan
    *added* to the frozen corpus shows up as an extra key rather than being invisible to a lookup.
    Plumbing, not an expectation: what each suite claims about the result stays in that suite.
    """
    found: dict[str, Path] = {}
    for root in (SCHEMAS_DIR, FIXTURES_DIR):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                found[str(path.relative_to(PROTOCOL_DIR)).replace("\\", "/")] = path
    return found


def binding_of(method: Any) -> str:
    """One registry row as `<service module>.<function>` -- the spelling the document's table uses."""
    return f"{method.module.__name__.rsplit('.', 1)[-1]}.{method.function}"


def schema_registry() -> Registry:
    """Every committed protocol schema, pre-loaded by `$id` so a `$ref` resolves offline."""
    registry: Registry = Registry()
    for path in sorted(SCHEMAS_DIR.glob(f"*{SCHEMA_FILE_SUFFIX}")):
        document = json.loads(path.read_text(encoding="utf-8"))
        registry = registry.with_resource(
            document["$id"], Resource.from_contents(document, default_specification=DRAFT202012)
        )
    return registry


def validator_for(stem: str) -> Draft202012Validator:
    """A validator for one committed schema, by filename stem, resolvable against its siblings."""
    schema = json.loads((SCHEMAS_DIR / f"{stem}{SCHEMA_FILE_SUFFIX}").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, registry=schema_registry())


def request(
    id_: Any = "1",
    method: Any = "workspace.show",
    params: Optional[dict[str, Any]] = None,
    protocol: Any = session.PROTOCOL_TOKEN,
    **extra: Any,
) -> dict[str, Any]:
    """One request envelope, spelled in the contract's own key order.

    Every field is overridable -- including with a value of the wrong type -- because much of what
    the session suite asserts is what happens when one of them is missing or malformed. `OMIT`
    removes a key entirely.
    """
    frame: dict[str, Any] = {"protocol": protocol, "id": id_, "method": method}
    if params is not None:
        frame["params"] = params
    frame.update(extra)
    return {key: value for key, value in frame.items() if value is not OMIT}


def handshake(id_: str = "1") -> dict[str, Any]:
    """The one frame every session starts with."""
    return request(id_, session.SESSION_INITIALIZE, HANDSHAKE_PARAMS)
