"""EPB-specific reference-fact manifest builder (Part B, Task 3 of
docs/plans/completed/20260721-m1b-reference-fact-manifest.md).

Builds ``reference/epb/contract/fact-manifest.yaml`` -- a concrete instance of
the **universal** (SUT-neutral, reference-neutral) reference-fact manifest
schema (``tools/assessment/schemas/reference-fact-manifest.schema.json``) --
from the real, committed EPB reference tree: the canonical YAML layers, the
ARXML architecture, the ``expected/*.yaml`` oracle projections, and the three
suite-class manifests.

This module is deliberately **EPB-specific** and lives in ``tools/harness/``,
never in ``tools/assessment/`` (which never encodes reference-specific
knowledge, per Part A's boundary discipline, carried into Part B) -- a future
reference adds its own builder next to its own code, not a change here or in
the SUT-neutral schema/conformance layer.

ARXML reading is **reused, not re-implemented**: the eight architecture
entity kinds (components, ports, interfaces, data types, compu-methods,
connectors, runnables, timing events) come from
:func:`tools.harness.arxml.load_canonical_graph` -- the same combined
extracted+authored typed graph the rest of the harness already uses, which
itself is built on top of ``tools.harness.source_facts``'s parsing.

Canonical-id grammar (normative, plan design decision 2)
---------------------------------------------------------
``<layer>:<fact_kind>:<local_key>``, charset ``[A-Za-z0-9_./>-]``, ``:``
forbidden inside ``local_key``. A collision is a build error
(:class:`ManifestBuildError`). Per source:

* ``requirements.yaml``           -> ``requirements:requirement:<req id>``
* ``behavior.yaml`` states        -> ``behavior:behavior-state:<state>``
* ``behavior.yaml`` transitions   -> ``behavior:behavior-transition:<id>``
* ``behavior_semantics.yaml``     -> ``behavior:behavior-policy:<key>`` for
  exactly the three policy elements the plan's granularity table names --
  "tick model" (``tick_model``), "transient" (``transient_states``), and
  "fault-freeze" (``fault_recovery``); ``guard_priority``/``oper_mod``/
  ``state_outputs`` are not independently-selectable policy-element facts.
* ``contracts.yaml``              -> ``implementation:contract:<id>``
* ``traceability.yaml`` (canonical, input)
                                   -> ``traceability:trace-link:<chain id>``
* ``test_vectors.yaml``           -> two facts per vector:
  ``verification:vector-stimulus:<vector id>/stimulus`` (input) and
  ``verification:vector-expectation:<vector id>/expected`` (expected-output,
  ``dependencies`` = the stimulus fact's id)
* ARXML graph (8 kinds)           -> ``architecture:<kind>:<provenance>/
  <short-name-path>`` (input, ``selectable: true``) -- see *Owner-qualified
  short-name path* below.
* ``expected_arxml_graph.yaml``   -> ``architecture:arxml-graph-entity:
  <kind>/<provenance>/<short-name-path>`` (expected-output, ``dependencies``
  = the matching ``architecture:<kind>:<provenance>/<short-name-path>``
  input fact)
* ``expected_symbols.yaml``       -> ``implementation:symbol:<symbol>``
  (expected-output, ``dependencies`` = every ``contracts.yaml`` entry sharing
  that ``symbol``)
* ``expected_traceability.yaml``  -> ``traceability:trace-link:<chain id>/
  expected`` (expected-output, ``dependencies`` = the matching canonical
  ``traceability:trace-link:<chain id>`` input fact -- the ``/expected``
  suffix is required to avoid colliding with the canonical chain's own id,
  since both share ``layer``/``fact_kind``)

Owner-qualified short-name path (one rule for id and selector)
---------------------------------------------------------------
In AUTOSAR a ``SHORT-NAME`` is unique only within its parent: two components
may each own a port named ``Out``. An ARXML entity's local key is therefore
``<provenance>/<short-name-path>``, where the short-name path is
``<owning component>/<name>`` when the entity carries an owner
(``Port.owner_component`` -- every port of a ``*-SW-COMPONENT-TYPE``, in
both files -- and the non-optional ``Runnable.owner_component``/
``Event.owner_component``) and ``<name>`` otherwise (interfaces, data types,
compu-methods, connectors, components). The owner is the owning *component's short name* --
not a full AUTOSAR path, so a ``canonical_id`` does not move when a document
is repackaged, and not the nearest entity ancestor, so a runnable under
``EpbCtrl/Epb_InternalBehavior/`` is ``runnable:authored/EpbCtrl/Epb_Tick``: the path
is **relative to the owning component** and skips non-component levels.
Examples: ``architecture:port:authored/EpbCtrl/EpbSwitchPos``,
``architecture:port:extracted/Epb/EpbActrMod`` (the derived P-port of the
extracted ``Epb`` type; ``architecture:port:extracted/Ssm/EpbActrMod`` is its
peer on ``Ssm``), ``architecture:timing-event:authored/EpbCtrl/Epb_Tick_TimingEvent``. Two
same-named ports under **one** component collide (a build error); under two
components they are two facts. Connectors and components are not
owner-qualified (see docs/plans/completed/20260822-owner-qualified-entity-identity.md,
"What this plan deliberately does not do").

Selectors: RFC 6901 JSON Pointers (strict; a pointer that does not resolve is
a build error -- see :func:`resolve_json_pointer`) for every YAML/JSON
source. ARXML sources have no such generic pointer scheme, so their
selectors are a **builder-documented entity locator**,
``<ENTITY-KIND>/<short-name-path>`` over the **same** short-name path the
id carries (e.g. ``P-PORT-PROTOTYPE/Epb/EpbActrFltSt`` for the extracted
``Epb`` type's port, or ``R-PORT-PROTOTYPE/EpbCtrl/EpbSwitchPos`` for the
authored one, whose id is ``architecture:port:authored/EpbCtrl/EpbSwitchPos``)
-- see ``_arxml_input_facts`` below for the exact entity-kind-per-graph-
object mapping. A component's locator kind is its element tag
(``COMPOSITION-SW-COMPONENT-TYPE``, ``APPLICATION-SW-COMPONENT-TYPE``, ...);
since the 2026-08 remediation (docs/plans/completed/20260822-reference-arxml-
remediation.md) every component in both files is a concrete element, so a
component without a ``kind`` is refused -- there is no synthetic locator.

Content digests: each fact's content is the ordered list of its selectors'
resolved nodes (for ARXML facts, the single-element list containing that
entity's own recorded dataclass fields, via ``dataclasses.asdict`` -- there is
no generic ARXML-node-to-JSON resolution rule, so the entity's already-typed
graph representation stands in for "the resolved node"). ``content_digest``
is ``sha256:<64 hex>`` over the canonical-JSON serialization (UTF-8, sorted
keys, compact separators) of that list -- see :func:`compute_content_digest`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

import yaml

from tools.assessment import schema as assessment_schema
from tools.harness import arxml
from tools.harness.source_files import require_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

MANIFEST_SCHEMA_NAME = "reference-fact-manifest"

_ARCH_FILE_BY_PROVENANCE = {
    "extracted": "arch/Epb_ConfigI.arxml",
    "authored": "arch/Epb_ConfigI_authored.arxml",
}

#: Maps an `expected_arxml_graph.yaml` top-level list key to the `fact_kind`
#: vocabulary value covering that entity kind (Task 1's `fact_kind` enum).
_ARXML_KIND_MAP = {
    "components": "component",
    "ports": "port",
    "interfaces": "interface",
    "data_types": "data-type",
    "compu_methods": "compu-method",
    "connectors": "connector",
    "runnables": "runnable",
    "events": "timing-event",
}

#: Exactly the three `behavior_semantics.yaml` top-level keys the plan's
#: granularity table names as policy elements ("tick model, transient,
#: fault-freeze") -- see the module docstring's canonical-id grammar section.
_POLICY_ELEMENT_KEYS = ("tick_model", "transient_states", "fault_recovery")

_SUITE_CLASSES = ("normal", "negative", "mutation")

_SUITE_CLASS_TO_INPUT_CLASS = {
    "normal": "normal",
    "negative": "negative",
    "mutation": "mutation",
}

#: The methodology's per-input-class oracle (vocabulary `variant_expected_
#: outcome`), one per v1 suite class. `adversarial`/`authority-held` has no
#: v1 suite manifest (deferred to v2 -- see reference/epb/suite/README.md)
#: and is deliberately absent here.
_SUITE_CLASS_TO_EXPECTED_OUTCOME = {
    "normal": "semantic-equivalence",
    "negative": "controlled-rejection",
    "mutation": "defect-detected",
}

#: Manually curated, per-variant `related_facts` -- which manifest fact(s)
#: each suite variant's declared transformation is actually about. Keyed by
#: `variant.id` across all three suite classes; every real variant id MUST
#: have an entry here (even an empty list), enforced by `_suite_variant_
#: entries` below -- a newly added variant with no entry fails the build
#: loudly rather than silently shipping an under-documented manifest.
_VARIANT_RELATED_FACTS: dict[str, list[str]] = {
    "normal_baseline": [],
    "neg_out_of_enum_brkreqtyp1": ["behavior:behavior-transition:auto_apply"],
    "neg_out_of_enum_vehhldst1": ["behavior:behavior-transition:auto_apply"],
    "neg_unresolved_test_vector_reference": ["traceability:trace-link:TRC-EPB-001"],
    "mut_flipped_expected_port_direction": [
        "architecture:arxml-graph-entity:port/extracted/Epb/EpbActrMod"
    ],
    # Mutates behavior_semantics.yaml's `guard_priority` table, which is not
    # one of the three behavior-policy facts this builder tracks (see the
    # module docstring) -- no manifest fact corresponds to it, so this
    # variant is genuinely unrelated to any tracked fact.
    "mut_swapped_guard_priority_order": [],
}

_CANONICAL_ID_TOKEN = r"[A-Za-z0-9_./>-]+"
_CANONICAL_ID_RE = re.compile(
    rf"^{_CANONICAL_ID_TOKEN}:{_CANONICAL_ID_TOKEN}:{_CANONICAL_ID_TOKEN}$"
)


class ManifestBuildError(ValueError):
    """Raised for anything the plan requires to fail the build, never pass
    silently: a strict-selector resolution failure, a canonical-id grammar
    violation, a canonical-id collision, a duplicate `suite_variants[].
    variant_id`, a dangling `dependencies`/`related_facts` entry, an
    undeclared suite-variant `related_facts` mapping, or a manifest that
    fails schema validation."""


# --------------------------------------------------------------------------
# Generic helpers: RFC 6901 JSON Pointer resolution + canonical-JSON digest
# --------------------------------------------------------------------------


def resolve_json_pointer(doc: Any, pointer: str) -> Any:
    """Strictly resolve one RFC 6901 JSON Pointer against an already-loaded
    YAML/JSON document. Raises :class:`ManifestBuildError` if any segment
    does not resolve -- per the plan's fail-closed rule, a pointer that does
    not resolve is a build error, never silently skipped."""
    if not pointer.startswith("/"):
        raise ManifestBuildError(
            f"selector {pointer!r} is not an RFC 6901 JSON Pointer (must start with '/')"
        )
    node = doc
    for raw_segment in pointer[1:].split("/"):
        if re.search(r"~(?![01])", raw_segment):
            raise ManifestBuildError(
                f"selector {pointer!r}: segment {raw_segment!r} has an invalid RFC 6901 "
                "escape sequence (only '~0' and '~1' are defined)"
            )
        segment = raw_segment.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            if not re.fullmatch(r"\d+", segment):
                raise ManifestBuildError(
                    f"selector {pointer!r}: non-integer index {segment!r} into a list"
                )
            if segment != "0" and segment.startswith("0"):
                raise ManifestBuildError(
                    f"selector {pointer!r}: index {segment!r} has a leading zero, not a "
                    "valid RFC 6901 array index (must be '0' or a digit sequence not "
                    "starting with '0')"
                )
            index = int(segment)
            if index >= len(node):
                raise ManifestBuildError(
                    f"selector {pointer!r}: index {index} out of range "
                    f"(list has {len(node)} item(s))"
                )
            node = node[index]
        elif isinstance(node, dict):
            if segment not in node:
                raise ManifestBuildError(f"selector {pointer!r}: key {segment!r} not found")
            node = node[segment]
        else:
            raise ManifestBuildError(
                f"selector {pointer!r}: cannot descend into a leaf value at {segment!r}"
            )
    return node


def _canonical_json_bytes(nodes: list[Any]) -> bytes:
    return json.dumps(nodes, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def compute_content_digest(nodes: list[Any]) -> str:
    """``sha256:<64 hex>`` over the canonical-JSON serialization (UTF-8,
    sorted keys, compact separators) of ``nodes`` -- the fact's ordered list
    of resolved selector content (plan design decision 1)."""
    return "sha256:" + hashlib.sha256(_canonical_json_bytes(nodes)).hexdigest()


def check_canonical_id_grammar(canonical_id: str) -> None:
    """Raise :class:`ManifestBuildError` unless ``canonical_id`` matches the
    normative ``<layer>:<fact_kind>:<local_key>`` grammar (plan design
    decision 2)."""
    if not _CANONICAL_ID_RE.fullmatch(canonical_id):
        raise ManifestBuildError(
            f"canonical_id {canonical_id!r} violates the <layer>:<fact_kind>:<local_key> "
            "grammar (charset [A-Za-z0-9_./>-], ':' forbidden inside local_key)"
        )


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# --------------------------------------------------------------------------
# Fact construction
# --------------------------------------------------------------------------


def _make_fact(
    *,
    layer: str,
    fact_kind: str,
    local_key: str,
    fact_role: str,
    path: str,
    selectors: list[str],
    nodes: list[Any],
    dependencies: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict:
    canonical_id = f"{layer}:{fact_kind}:{local_key}"
    check_canonical_id_grammar(canonical_id)
    fact: dict = {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": fact_role,
        "source": {"path": path, "selectors": list(selectors)},
        "content_digest": compute_content_digest(nodes),
        "selectable": fact_role == "input",
    }
    if dependencies:
        fact["dependencies"] = list(dependencies)
    if tags:
        fact["tags"] = list(tags)
    return fact


def _requirements_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, requirement in enumerate(doc.get("requirements") or []):
        selector = f"/requirements/{i}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="requirements",
                fact_kind="requirement",
                local_key=requirement["id"],
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
                tags=requirement.get("tags"),
            )
        )
    return facts


def _behavior_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, state in enumerate(doc.get("states") or []):
        selector = f"/states/{i}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="behavior",
                fact_kind="behavior-state",
                local_key=state,
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
            )
        )
    for i, transition in enumerate(doc.get("transitions") or []):
        selector = f"/transitions/{i}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="behavior",
                fact_kind="behavior-transition",
                local_key=transition["id"],
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
            )
        )
    return facts


def _behavior_semantics_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for key in _POLICY_ELEMENT_KEYS:
        selector = f"/{key}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="behavior",
                fact_kind="behavior-policy",
                local_key=key,
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
            )
        )
    return facts


def _contracts_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, contract in enumerate(doc.get("contracts") or []):
        selector = f"/contracts/{i}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="implementation",
                fact_kind="contract",
                local_key=contract["id"],
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
            )
        )
    return facts


def _traceability_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, chain in enumerate(doc.get("chains") or []):
        selector = f"/chains/{i}"
        node = resolve_json_pointer(doc, selector)
        facts.append(
            _make_fact(
                layer="traceability",
                fact_kind="trace-link",
                local_key=chain["id"],
                fact_role="input",
                path=path,
                selectors=[selector],
                nodes=[node],
            )
        )
    return facts


def _test_vector_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, vector in enumerate(doc.get("vectors") or []):
        vector_id = vector["id"]
        ticks = vector.get("ticks") or []
        tags = [vector["requirement_id"]] if vector.get("requirement_id") else None

        stimulus_selectors = [f"/vectors/{i}/ticks/{k}/inputs" for k in range(len(ticks))]
        expectation_selectors = []
        for k in range(len(ticks)):
            expectation_selectors.append(f"/vectors/{i}/ticks/{k}/state")
            expectation_selectors.append(f"/vectors/{i}/ticks/{k}/outputs")

        stimulus_nodes = [resolve_json_pointer(doc, s) for s in stimulus_selectors]
        expectation_nodes = [resolve_json_pointer(doc, s) for s in expectation_selectors]

        stimulus_fact = _make_fact(
            layer="verification",
            fact_kind="vector-stimulus",
            local_key=f"{vector_id}/stimulus",
            fact_role="input",
            path=path,
            selectors=stimulus_selectors,
            nodes=stimulus_nodes,
            tags=tags,
        )
        expectation_fact = _make_fact(
            layer="verification",
            fact_kind="vector-expectation",
            local_key=f"{vector_id}/expected",
            fact_role="expected-output",
            path=path,
            selectors=expectation_selectors,
            nodes=expectation_nodes,
            dependencies=[stimulus_fact["canonical_id"]],
            tags=tags,
        )
        facts.append(stimulus_fact)
        facts.append(expectation_fact)
    return facts


# --------------------------------------------------------------------------
# ARXML architecture facts (input) -- reuses tools.harness.arxml's combined
# extracted+authored typed graph; never re-parses ARXML itself.
# --------------------------------------------------------------------------


def _arxml_input_fact_id(fact_kind: str, provenance: str, short_name_path: str) -> str:
    """The id of an ARXML input fact: ``<short_name_path>`` is the
    owner-qualified short-name path (``<owner>/<name>`` for a component-owned
    entity, ``<name>`` otherwise) -- see the module docstring."""
    return f"architecture:{fact_kind}:{provenance}/{short_name_path}"


def _short_name_path(name: str, owner_component: str | None) -> str:
    return f"{owner_component}/{name}" if owner_component else name


def _arxml_input_facts(graph: arxml.CanonicalGraph) -> list[dict]:
    facts = []

    for component in graph.components:
        # `component.kind` is the parsed element tag (COMPOSITION-SW-COMPONENT-TYPE,
        # APPLICATION-SW-COMPONENT-TYPE, ...). Every component in both reference files is a
        # concrete element since the remediation; a kind-less component has no locator and is
        # refused rather than given a synthetic one.
        if not component.kind:
            raise ManifestBuildError(
                f"component {component.provenance}/{component.name} has no kind "
                "(element tag); an ARXML component fact needs a concrete element as its locator"
            )
        facts.append(
            _arxml_fact(
                fact_kind="component",
                provenance=component.provenance,
                locator_kind=component.kind,
                short_name_path=component.name,
                node=asdict(component),
            )
        )

    for port in graph.ports:
        # Every port of both reference files is a `P-/R-PORT-PROTOTYPE` under a
        # `*-SW-COMPONENT-TYPE` since contract 3.0.0, so every port id is owner-qualified
        # (`<owner>/<name>`); an ownerless port has no such id and is refused rather than
        # given a bare-name one.
        if not port.owner_component:
            raise ManifestBuildError(
                f"port {port.provenance}/{port.name} has no owning component; an ARXML port "
                "fact id is owner-qualified (<owner>/<name>)"
            )
        short_name_path = _short_name_path(port.name, port.owner_component)
        facts.append(
            _arxml_fact(
                fact_kind="port",
                provenance=port.provenance,
                locator_kind=port.kind,
                short_name_path=short_name_path,
                node=asdict(port),
            )
        )

    for interface in graph.interfaces:
        facts.append(
            _arxml_fact(
                fact_kind="interface",
                provenance=interface.provenance,
                locator_kind=interface.kind,
                short_name_path=interface.name,
                node=asdict(interface),
            )
        )

    for data_type in graph.data_types:
        facts.append(
            _arxml_fact(
                fact_kind="data-type",
                provenance=data_type.provenance,
                locator_kind=cast(str, data_type.kind),  # always set by the ARXML loader
                short_name_path=data_type.name,
                node=asdict(data_type),
            )
        )

    for compu_method in graph.compu_methods:
        facts.append(
            _arxml_fact(
                fact_kind="compu-method",
                provenance=compu_method.provenance,
                locator_kind="COMPU-METHOD",
                short_name_path=compu_method.name,
                node=asdict(compu_method),
            )
        )

    for connector in graph.connectors:
        facts.append(
            _arxml_fact(
                fact_kind="connector",
                provenance=connector.provenance,
                locator_kind=connector.kind,
                short_name_path=connector.name,
                node=asdict(connector),
            )
        )

    for runnable in graph.runnables:
        facts.append(
            _arxml_fact(
                fact_kind="runnable",
                provenance=runnable.provenance,
                locator_kind="RUNNABLE-ENTITY",
                short_name_path=_short_name_path(runnable.name, runnable.owner_component),
                node=asdict(runnable),
            )
        )

    for event in graph.events:
        facts.append(
            _arxml_fact(
                fact_kind="timing-event",
                provenance=event.provenance,
                locator_kind=event.kind,
                short_name_path=_short_name_path(event.name, event.owner_component),
                node=asdict(event),
            )
        )

    return facts


def _arxml_fact(
    *,
    fact_kind: str,
    provenance: str,
    locator_kind: str,
    short_name_path: str,
    node: dict,
) -> dict:
    # One rule: the id's local key and the selector carry the same
    # owner-qualified short-name path (module docstring).
    arch_path = _ARCH_FILE_BY_PROVENANCE[provenance]
    selector = f"{locator_kind}/{short_name_path}"
    return _make_fact(
        layer="architecture",
        fact_kind=fact_kind,
        local_key=f"{provenance}/{short_name_path}",
        fact_role="input",
        path=arch_path,
        selectors=[selector],
        nodes=[node],
        tags=[provenance],
    )


# --------------------------------------------------------------------------
# expected/*.yaml facts (expected-output)
# --------------------------------------------------------------------------


def _expected_arxml_graph_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for list_key, fact_kind in _ARXML_KIND_MAP.items():
        for i, entity in enumerate(doc.get(list_key) or []):
            selector = f"/{list_key}/{i}"
            node = resolve_json_pointer(doc, selector)
            provenance = entity["provenance"]
            # Same rule as the input side: `owner_component` is projected for
            # every port/runnable/event row (every row carries one since the remediation).
            short_name_path = _short_name_path(entity["name"], entity.get("owner_component"))
            dependency_id = _arxml_input_fact_id(fact_kind, provenance, short_name_path)
            facts.append(
                _make_fact(
                    layer="architecture",
                    fact_kind="arxml-graph-entity",
                    local_key=f"{fact_kind}/{provenance}/{short_name_path}",
                    fact_role="expected-output",
                    path=path,
                    selectors=[selector],
                    nodes=[node],
                    dependencies=[dependency_id],
                    tags=[provenance],
                )
            )
    return facts


def _expected_symbols_facts(doc: dict, contracts_doc: dict, path: str) -> list[dict]:
    contract_ids_by_symbol: dict[str, list[str]] = {}
    for contract in contracts_doc.get("contracts") or []:
        symbol = contract["symbol"]
        contract_ids_by_symbol.setdefault(symbol, []).append(
            f"implementation:contract:{contract['id']}"
        )

    facts = []
    for i, row in enumerate(doc.get("symbols") or []):
        selector = f"/symbols/{i}"
        node = resolve_json_pointer(doc, selector)
        symbol = row["symbol"]
        dependencies = contract_ids_by_symbol.get(symbol)
        if not dependencies:
            raise ManifestBuildError(
                f"expected symbol {symbol!r} ({path}{selector}) has no matching "
                "contracts.yaml entry -- an expected-output fact must not silently lose "
                "its required contract linkage"
            )
        facts.append(
            _make_fact(
                layer="implementation",
                fact_kind="symbol",
                local_key=symbol,
                fact_role="expected-output",
                path=path,
                selectors=[selector],
                nodes=[node],
                dependencies=sorted(dependencies),
            )
        )
    return facts


def _expected_traceability_facts(doc: dict, path: str) -> list[dict]:
    facts = []
    for i, chain in enumerate(doc.get("chains") or []):
        selector = f"/chains/{i}"
        node = resolve_json_pointer(doc, selector)
        chain_id = chain["id"]
        facts.append(
            _make_fact(
                layer="traceability",
                fact_kind="trace-link",
                local_key=f"{chain_id}/expected",
                fact_role="expected-output",
                path=path,
                selectors=[selector],
                nodes=[node],
                dependencies=[f"traceability:trace-link:{chain_id}"],
            )
        )
    return facts


# --------------------------------------------------------------------------
# Suite variants (suite/{normal,negative,mutation}/manifest.yaml)
# --------------------------------------------------------------------------


def _stringify_transformation(transformation: dict) -> str:
    kind = transformation.get("kind")
    if kind == "identity":
        return "identity"
    if kind == "text_replace":
        return (
            f"text_replace: target_file={transformation.get('target_file')}, "
            f"find={transformation.get('find')!r}, replace={transformation.get('replace')!r}"
        )
    raise ManifestBuildError(f"unknown suite transformation kind: {kind!r}")


def _suite_variant_entries(suite_class: str, doc: dict, path: str) -> list[dict]:
    entries = []
    for i, variant in enumerate(doc.get("variants") or []):
        variant_id = variant["id"]
        if variant_id not in _VARIANT_RELATED_FACTS:
            raise ManifestBuildError(
                f"suite variant {variant_id!r} ({suite_class}) has no declared "
                "related_facts mapping in epb_manifest_builder._VARIANT_RELATED_FACTS "
                "-- add one (even an empty list) before building the manifest"
            )
        selector = f"/variants/{i}"
        entries.append(
            {
                "variant_id": variant_id,
                "input_class": _SUITE_CLASS_TO_INPUT_CLASS[suite_class],
                "source": {"path": path, "selectors": [selector]},
                "transformation": _stringify_transformation(variant.get("transformation") or {}),
                "expected_outcome": _SUITE_CLASS_TO_EXPECTED_OUTCOME[suite_class],
                "related_facts": list(_VARIANT_RELATED_FACTS[variant_id]),
            }
        )
    return entries


# --------------------------------------------------------------------------
# Cross-cutting integrity checks (build errors, never silent)
# --------------------------------------------------------------------------


def _check_unique_canonical_ids(facts: list[dict]) -> None:
    seen: set[str] = set()
    for fact in facts:
        cid = fact["canonical_id"]
        if cid in seen:
            raise ManifestBuildError(f"duplicate canonical_id: {cid!r}")
        seen.add(cid)


def _check_dependencies_resolve(facts: list[dict]) -> None:
    ids = {fact["canonical_id"] for fact in facts}
    for fact in facts:
        for dependency in fact.get("dependencies") or []:
            if dependency not in ids:
                raise ManifestBuildError(
                    f"fact {fact['canonical_id']!r} has a dangling dependency: {dependency!r}"
                )


def _check_unique_variant_ids(suite_variants: list[dict]) -> None:
    seen: set[str] = set()
    for variant in suite_variants:
        variant_id = variant["variant_id"]
        if variant_id in seen:
            raise ManifestBuildError(f"duplicate variant_id: {variant_id!r}")
        seen.add(variant_id)


def _check_related_facts_resolve(facts: list[dict], suite_variants: list[dict]) -> None:
    ids = {fact["canonical_id"] for fact in facts}
    for variant in suite_variants:
        for related in variant.get("related_facts") or []:
            if related not in ids:
                raise ManifestBuildError(
                    f"suite variant {variant['variant_id']!r} has a dangling "
                    f"related_facts entry: {related!r}"
                )


def _validate_against_schema(manifest: dict) -> None:
    result = assessment_schema.validate_data(
        manifest, MANIFEST_SCHEMA_NAME, source_label="epb_manifest_builder.build()"
    )
    if not result.ok:
        raise ManifestBuildError(
            "built manifest failed reference-fact-manifest schema validation:\n"
            + result.format_report()
        )


# --------------------------------------------------------------------------
# Public entrypoint
# --------------------------------------------------------------------------


def build(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    """Build the complete EPB reference-fact manifest as a plain dict (the
    exact shape ``reference-fact-manifest.schema.json`` validates), fully
    populated from the real, committed EPB reference tree. Raises
    :class:`ManifestBuildError` for any grammar violation, id collision,
    dangling dependency/related-facts reference, unresolvable selector, or
    schema-validation failure -- never produces a partially-invalid
    manifest."""
    reference_path = Path(reference_path)

    requirements_doc = _load_yaml(reference_path / "canonical" / "requirements.yaml")
    behavior_doc = _load_yaml(reference_path / "canonical" / "behavior.yaml")
    behavior_semantics_doc = _load_yaml(reference_path / "canonical" / "behavior_semantics.yaml")
    contracts_doc = _load_yaml(reference_path / "canonical" / "contracts.yaml")
    traceability_doc = _load_yaml(reference_path / "canonical" / "traceability.yaml")
    test_vectors_doc = _load_yaml(reference_path / "canonical" / "test_vectors.yaml")

    expected_graph_doc = _load_yaml(reference_path / "expected" / "expected_arxml_graph.yaml")
    expected_symbols_doc = _load_yaml(reference_path / "expected" / "expected_symbols.yaml")
    expected_traceability_doc = _load_yaml(
        reference_path / "expected" / "expected_traceability.yaml"
    )

    graph = arxml.load_canonical_graph(
        reference_path / "arch" / "Epb_ConfigI.arxml",
        reference_path / "arch" / "Epb_ConfigI_authored.arxml",
    )

    facts: list[dict] = []
    facts += _requirements_facts(requirements_doc, "canonical/requirements.yaml")
    facts += _behavior_facts(behavior_doc, "canonical/behavior.yaml")
    facts += _behavior_semantics_facts(behavior_semantics_doc, "canonical/behavior_semantics.yaml")
    facts += _contracts_facts(contracts_doc, "canonical/contracts.yaml")
    facts += _traceability_facts(traceability_doc, "canonical/traceability.yaml")
    facts += _test_vector_facts(test_vectors_doc, "canonical/test_vectors.yaml")
    facts += _arxml_input_facts(graph)
    facts += _expected_arxml_graph_facts(expected_graph_doc, "expected/expected_arxml_graph.yaml")
    facts += _expected_symbols_facts(
        expected_symbols_doc, contracts_doc, "expected/expected_symbols.yaml"
    )
    facts += _expected_traceability_facts(
        expected_traceability_doc, "expected/expected_traceability.yaml"
    )

    _check_unique_canonical_ids(facts)
    _check_dependencies_resolve(facts)

    suite_variants: list[dict] = []
    for suite_class in _SUITE_CLASSES:
        manifest_doc = _load_yaml(reference_path / "suite" / suite_class / "manifest.yaml")
        suite_variants += _suite_variant_entries(
            suite_class, manifest_doc, f"suite/{suite_class}/manifest.yaml"
        )

    _check_unique_variant_ids(suite_variants)
    _check_related_facts_resolve(facts, suite_variants)

    manifest = {
        "reference_id": "epb",
        # 2.0.0: owner-qualified entity identity retired four 1.0.0 ids
        # (docs/plans/completed/20260822-owner-qualified-entity-identity.md). 3.0.0: the
        # ARXML remediation (docs/plans/completed/20260822-reference-arxml-remediation.md)
        # gave the extracted Epb type its 14 ports, retiring the 14 ownerless
        # blueprint ids `port/extracted/<name>` for `port/extracted/Epb/<name>`.
        # M1b decision 2: an identity change retires the old id under a manifest
        # version bump. Moves together with reference-project-contract.yaml's
        # `version` and architecture-join.yaml's `reference_version`. 4.0.0: the
        # rename of the authored component Epb -> EpbCtrl (reference/epb/PROVENANCE.md,
        # "Rename (2026-12-19)") retired the ten ids `...authored/Epb[/...]` (five facts
        # and their five expected-graph entities) for
        # `.../authored/EpbCtrl[/...]`.
        "version": "4.0.0",
        "facts": sorted(facts, key=lambda f: f["canonical_id"]),
        "suite_variants": sorted(suite_variants, key=lambda v: v["variant_id"]),
    }

    _validate_against_schema(manifest)

    return manifest


_MANIFEST_HEADER = """\
# reference/epb/contract/fact-manifest.yaml
#
# GENERATED -- do not hand-edit. Produced by
# `python -m tools.harness.epb_manifest_builder` from the real, committed
# reference/epb canonical/arch/expected/suite sources, per the universal
# reference-fact manifest schema
# (tools/assessment/schemas/reference-fact-manifest.schema.json) and
# docs/plans/20260721-m1b-reference-fact-manifest.md's granularity table
# (see tools/harness/epb_manifest_builder.py's module docstring for the
# exact per-source canonical-id grammar). An ARXML entity's local key is
# `<provenance>/<short-name-path>`, where the short-name path is
# `<owning component>/<name>` for a component-owned port, runnable or timing
# event and `<name>` for everything else -- the same path its selector
# carries (version 4.0.0; 1.0.0 ids were not owner-qualified, 2.0.0
# still carried the 14 extracted Epb ports ownerless as blueprints, and 3.0.0
# still named the authored component Epb, like the extracted composition). Re-running
# the builder against an
# unmodified checkout reproduces this file byte-for-byte (see
# tools/harness/tests/test_epb_manifest_builder.py's drift test); any change
# to a source fact's content changes that fact's content_digest, which
# changes this file's bytes, which changes reference-project-contract.yaml's
# fact_manifest_ref.content_hash (Task 4) -- the frozen chain fact content ->
# content_digest -> manifest bytes -> RPC content_hash never silently drifts.
#
"""


def regenerate(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> Path:
    """(Re)write ``<reference_path>/contract/fact-manifest.yaml`` from the
    real sources. Safe to re-run at any time; a clean checkout produces
    byte-identical output (every collection is explicitly, deterministically
    sorted)."""
    reference_path = Path(reference_path)
    manifest = build(reference_path)
    output_path = reference_path / "contract" / "fact-manifest.yaml"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        fh.write(_MANIFEST_HEADER)
        yaml.safe_dump(manifest, fh, sort_keys=False, default_flow_style=False)
    return output_path


if __name__ == "__main__":
    _reference_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_REFERENCE_PATH
    require_derived_subset(_reference_path)
    regenerate(_reference_path)
