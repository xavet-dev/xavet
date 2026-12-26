"""Shared EPB-loading scaffolding for `build_reference_input_package(...)`
integration tests.

`_epb_selection.py` already owns the EPB `fact-manifest.yaml`/
`reference-project-contract.yaml` dict loading and the four SUT-profile
fixtures (`SUT_PROFILE_NAMES`) M2b1's tests use. `build_reference_input_package`
needs a few more real, committed inputs beyond those dicts -- this module is
the single source of truth for them, following the same
one-shared-scaffolding-module convention `_epb_selection.py`'s own docstring
documents:

* the fact-manifest's **raw bytes** (`manifest_conformance.check` verifies
  the RPC's declared `content_hash` against bytes, never re-derives it from
  the parsed dict -- see `_epb_selection.py`'s `MANIFEST_PATH`);
* `source_docs`: a `path -> already-loaded document` mapping covering every
  `canonical/*.yaml` file a real `fact_role: input` fact's RFC 6901
  JSON-Pointer selectors resolve against (`expected/*.yaml` paths carry only
  `expected-output` facts -- never selected as input -- and are deliberately
  omitted; the two `arch/*.arxml` paths use non-JSON-Pointer selectors,
  handled separately below);
* an `arxml_resolver` callback for the ARXML-selector architecture-layer
  input facts, built from `tools.harness.arxml`'s typed graph reader and
  `tools.harness.epb_manifest_builder`'s own selector construction -- reused,
  never reimplemented, so the resolver's selector->node mapping is
  guaranteed to agree with `fact-manifest.yaml`'s own selectors (the same
  code produces both);
* the real, committed `reference-selection-rules.yaml` catalog.

This module is test code, free to import `tools.harness`;
`reference_input_builder.py` itself never does (reference-neutrality
discipline -- see that module's docstring).

Beyond the plain loader functions above, this module is also the single
source of truth for the `build_package` helper that runs the real atomic
`build_reference_input_package(...)` pipeline for a named SUT-profile
fixture, and the `serialize_fixture` committed-fixture serialization
(`_FIXTURE_HEADER` + `yaml.safe_dump`). `test_reference_input_builder_epb.py`
and `test_m2b2_acceptance.py` both import these directly rather than
duplicating them -- the same one-shared-scaffolding-module convention as the
loader functions above (and as `_epb_selection.py`'s own docstring documents
for M2b1). The pytest fixtures wrapping the loaders (`epb_manifest_bytes`,
`epb_source_docs`, `epb_arxml_resolver`, `epb_rules`) live in `conftest.py`
instead, next to the pre-existing `epb_rpc`/`epb_manifest` fixtures they
pair with -- `conftest.py` fixtures are auto-available to every test module
in this directory with no import needed, the same sharing mechanism this
repo already uses for `epb_rpc`/`epb_manifest`.
"""

from __future__ import annotations

from typing import Any

import yaml

from tools.assessment import catalog_loader
from tools.assessment import reference_input_builder as rib
from tools.assessment.tests._epb_selection import MANIFEST_PATH, REFERENCE_PATH, load_profile
from tools.harness import arxml, epb_manifest_builder
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file

CANONICAL_DIR = REFERENCE_PATH / "canonical"

#: Every `source.path` a real `fact_role: input` fact can point at that uses RFC 6901
#: JSON-Pointer selectors (verified directly against `fact-manifest.yaml`: the two
#: `arch/*.arxml` paths are the only input-fact sources with non-JSON-Pointer selectors, and the
#: `expected/*.yaml` paths carry only `expected-output` facts, never selected as input).
CANONICAL_JSON_SOURCE_NAMES = (
    "behavior.yaml",
    "behavior_semantics.yaml",
    "contracts.yaml",
    "requirements.yaml",
    "test_vectors.yaml",
    "traceability.yaml",
)


def load_manifest_bytes() -> bytes:
    """The committed `fact-manifest.yaml`'s raw bytes -- `manifest_conformance.check`'s (and
    hence `build_reference_input_package`'s) third positional argument."""
    return MANIFEST_PATH.read_bytes()


def load_source_docs() -> dict[str, Any]:
    """`path -> already-loaded document` for every `canonical/*.yaml` file a real input fact's
    JSON-Pointer selectors resolve against; `materialize_payload` looks these up by each fact's
    own `source.path` (e.g. `"canonical/behavior.yaml"`)."""
    docs: dict[str, Any] = {}
    for name in CANONICAL_JSON_SOURCE_NAMES:
        with (CANONICAL_DIR / name).open("r", encoding="utf-8") as fh:
            docs[f"canonical/{name}"] = yaml.safe_load(fh)
    return docs


def build_arxml_resolver():
    """Build a `(path, selector) -> node` callable for the real EPB architecture-layer input
    facts' ARXML entity-locator selectors (`"<locator_kind>/<short_name_path>"`, e.g.
    `"ATOMIC-SW-COMPONENT-TYPE/Epb"` -- see `epb_manifest_builder.py`'s module docstring).

    `epb_manifest_builder._arxml_fact` is the single place that builds an ARXML input fact's
    `(path, selector, node)` triple from `tools.harness.arxml`'s typed graph. This temporarily
    wraps it to capture every triple while it builds the real fact set from the real, committed
    ARXML files, then restores the original -- so the captured mapping is guaranteed to agree
    with `fact-manifest.yaml`'s own selectors (the same code produces both), with no separate
    reimplementation of the entity->selector construction to drift out of sync.

    Without the derived subset it skips the test, and with it every test of a real input package.
    """
    built_file(DERIVED_SUBSET)
    graph = arxml.load_canonical_graph()
    captured: dict[tuple[str, str], Any] = {}
    original_arxml_fact = epb_manifest_builder._arxml_fact

    def _capturing_arxml_fact(*, fact_kind, provenance, locator_kind, short_name_path, node):
        path = epb_manifest_builder._ARCH_FILE_BY_PROVENANCE[provenance]
        selector = f"{locator_kind}/{short_name_path}"
        captured[(path, selector)] = node
        return original_arxml_fact(
            fact_kind=fact_kind,
            provenance=provenance,
            locator_kind=locator_kind,
            short_name_path=short_name_path,
            node=node,
        )

    epb_manifest_builder._arxml_fact = _capturing_arxml_fact
    try:
        epb_manifest_builder._arxml_input_facts(graph)
    finally:
        epb_manifest_builder._arxml_fact = original_arxml_fact

    def resolver(path: str, selector: str) -> Any:
        try:
            return captured[(path, selector)]
        except KeyError:
            raise KeyError(
                f"no ARXML node captured for path={path!r} selector={selector!r} -- either the "
                "real EPB architecture facts changed shape or this resolver's capture is stale"
            ) from None

    return resolver


def load_rules() -> dict[str, Any]:
    """The real, committed `reference-selection-rules.yaml` catalog (the same one
    `select_scoped_facts` loads by default when `rules=None`)."""
    return catalog_loader.load_reference_selection_rules()


def build_package(
    name: str,
    epb_manifest: dict,
    epb_rpc: dict,
    epb_manifest_bytes: bytes,
    epb_source_docs: dict,
    epb_rules: dict,
    epb_arxml_resolver,
) -> tuple[dict, dict]:
    """Run the real atomic `build_reference_input_package(...)` pipeline for the named SUT-profile
    fixture (`tools/assessment/fixtures/sut-profiles/<name>.yaml`) against the real, committed EPB
    inputs. Shared by `test_reference_input_builder_epb.py` and `test_m2b2_acceptance.py`."""
    profile = load_profile(name)
    return rib.build_reference_input_package(
        profile,
        fact_manifest=epb_manifest,
        rpc=epb_rpc,
        source_manifest_bytes=epb_manifest_bytes,
        source_docs=epb_source_docs,
        rules=epb_rules,
        arxml_resolver=epb_arxml_resolver,
    )


#: `# GENERATED -- do not hand-edit` header prefixed to every committed
#: `fixtures/reference-input/*.{manifest,payload}.yaml`, mirroring
#: `reference/epb/contract/fact-manifest.yaml`'s own `_MANIFEST_HEADER`
#: convention (`tools/harness/epb_manifest_builder.py`).
_FIXTURE_HEADER = """\
# GENERATED -- do not hand-edit. Produced by running the real
# `build_reference_input_package(...)` pipeline
# (tools/assessment/reference_input_builder.py) against the real, committed
# reference/epb fact-manifest.yaml/reference-project-contract.yaml and this
# SUT-profile fixture (tools/assessment/fixtures/sut-profiles/), per
# docs/plans/20260724-m2b2-reference-input-package-and-manifest.md (Task 4).
# Re-running the pipeline against an unmodified checkout reproduces this file
# byte-for-byte -- see
# tools/assessment/tests/test_reference_input_builder_epb.py's drift test.
#
"""


def serialize_fixture(doc: dict) -> bytes:
    """The exact serialization the committed fixtures use: `_FIXTURE_HEADER` followed by
    `yaml.safe_dump(doc, sort_keys=False, ...)` -- `sort_keys=False` because the manifest/payload
    builders already emit each dict in a fixed, documented key order (schema-order), so preserving
    insertion order is what makes a fresh build byte-identical to the committed file, not an
    accidental byte-stability crutch."""
    body = yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)
    return (_FIXTURE_HEADER + body).encode("utf-8")
