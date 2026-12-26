"""Reference-internal expected-output primitives (Task 12 of
docs/plans/completed/20260718-golden-reference-epb-v1.md): the normalized
typed graph + expected symbol set + expected traceability chains for the
v1 EPB Config-I reference.

These projections prove reference consistency and provide reusable comparison
mechanics. They are **not yet a SUT-neutral acceptance oracle**. A real SUT
assessment additionally needs a scope-selected expected projection, a standard
candidate reader/normalizer, a frozen canonical-to-SUT identity map, and a
per-test unexpected-entity policy.

Design (plan-review-driven correction the plan's Technical Details section
records as "Expected-output semantic diff (not mere presence)"): a candidate
that reproduces every *name* but gets a port's P/R direction wrong, binds a
port to the wrong interface, or emits the wrong enum literal set for a type
fails this reference comparison. Presence-only comparison was rejected.

Everything this module treats as "expected" is **mechanically derived**,
never hand-duplicated, from the layers that already are the source of
truth:

* the typed graph  <- :func:`tools.harness.arxml.load_canonical_graph`
  (Task 4) -- the same combined extracted+authored ARXML graph the rest of
  the harness already uses;
* the symbol set   <- ``reference/epb/canonical/contracts.yaml`` (Task 8);
* the traceability chains <- ``reference/epb/canonical/traceability.yaml``
  (Task 11, now fully resolved, `status: complete` for all 17 chains).

``reference/epb/expected/expected_arxml_graph.yaml``,
``expected_symbols.yaml`` and ``expected_traceability.yaml`` are committed,
generated *projections* of those source layers (see :func:`regenerate`,
also runnable as ``python -m tools.harness.expected``) -- not a second,
independently hand-typed copy of the same facts. ``test_expected.py``'s
"derivable from the current real committed files" test re-runs the same
derivation and asserts it matches what is committed, so any future drift
between the ARXML/contracts/traceability sources and the committed expected
files is caught immediately rather than silently diverging.

Three comparison entrypoints, each returning a :class:`ComparisonResult`
(``.ok`` is True iff there are no ``error``-severity findings; ``.findings``
always includes everything, including ``warning``-severity extra-entity
findings, so an "extra" is reported, never silently dropped):

* :func:`compare_graph` -- candidate is a reference-shaped
  :class:`tools.harness.arxml.CanonicalGraph` (the same shape
  ``load_canonical_graph`` produces, so a mutated in-memory copy of the real
  graph; tests use a mutated in-memory copy of the real reference graph.
  This exercises comparison behavior, not general SUT interoperability. Checks entity
  presence, port DIRECTION, interface/type BINDING, connector ENDPOINTS
  (both sides), and enum-literal MAPPING; entities present in the candidate
  but absent from the expected set are reported as ``extra-*`` findings
  with ``severity="warning"`` (flagged, not silently ignored -- but also not
  automatically treated as a fatal mismatch. This warning-only behavior is
  reference-harness policy, not a universal assessment verdict; the future
  assessment runner must apply its predeclared per-test policy).
* :func:`compare_symbols` -- candidate is a plain ``{symbol: signature}``
  mapping. Missing, extra (``warning``), and
  signature-mismatched (``error``) symbols are all flagged.
* :func:`compare_traceability` -- candidate is a list of chain dicts (the
  same shape as ``traceability.yaml``'s ``chains``). Missing chains and any
  broken/mismatched link field (not just "does a chain with this id exist")
  are flagged as errors; unexpected extra chains are ``warning``-severity.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tools.harness import arxml as arxml_module
from tools.harness.arxml import CanonicalGraph
from tools.harness.source_files import require_derived_subset

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

ERROR = "error"
WARNING = "warning"


@dataclass
class Finding:
    """One concrete oracle finding: a category (which comparison produced
    it), a machine-matchable ``kind`` slug, a ``severity``, and a
    human-readable message."""

    category: str  # "graph" | "symbols" | "traceability"
    kind: str
    severity: str  # ERROR | WARNING
    message: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"[{self.category}/{self.kind}/{self.severity}] {self.message}"


@dataclass
class ComparisonResult:
    findings: list[Finding] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == WARNING]

    @property
    def ok(self) -> bool:
        """True iff there are no error-severity findings. Extra-entity
        warnings alone do not fail the oracle -- see the module docstring's
        extra-entity policy note."""
        return not self.errors


# --------------------------------------------------------------------------
# Loading the real source-of-truth layers
# --------------------------------------------------------------------------


def load_arxml_graph(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> CanonicalGraph:
    reference_path = Path(reference_path)
    extracted = reference_path / "arch" / "Epb_ConfigI.arxml"
    authored = reference_path / "arch" / "Epb_ConfigI_authored.arxml"
    return arxml_module.load_canonical_graph(extracted, authored)


def load_contracts_doc(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "contracts.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_traceability_doc(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "traceability.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_expected_graph_doc(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "expected" / "expected_arxml_graph.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_expected_symbols_doc(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "expected" / "expected_symbols.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_expected_traceability_doc(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "expected" / "expected_traceability.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# --------------------------------------------------------------------------
# Derivation: typed graph -> expected_arxml_graph.yaml shape
# --------------------------------------------------------------------------


def derive_expected_graph_doc(graph: CanonicalGraph) -> dict:
    """Project a :class:`CanonicalGraph` into the plain-dict/list shape
    ``expected_arxml_graph.yaml`` is serialized as. Every fact here comes
    straight from the graph's own dataclass fields -- nothing is invented or
    re-derived independently, so this function is the single place drift
    between ``arxml.py`` and the committed expected graph could occur, and
    ``test_expected.py`` asserts it does not (re-deriving from the real,
    committed ARXML files must equal what is committed here)."""
    return {
        "components": [
            {
                "name": c.name,
                "provenance": c.provenance,
                "ports": sorted(c.ports),
            }
            for c in sorted(graph.components, key=lambda c: (c.name, c.provenance))
        ],
        # Owned rows (ports, runnables, events) sort by name and then by
        # owner, so two same-named rows under two components land in one
        # deterministic order regardless of parse order -- the fact manifest
        # addresses these rows positionally. With no same-named rows, as in
        # the committed reference, this is exactly the by-name order.
        "ports": [
            {
                "name": p.name,
                "provenance": p.provenance,
                "kind": p.kind,
                "direction": p.direction,
                "interface": p.interface_name,
                "owner_component": p.owner_component,
            }
            for p in sorted(graph.ports, key=lambda p: (p.name, p.owner_component or ""))
        ],
        "interfaces": [
            {
                "name": i.name,
                "provenance": i.provenance,
                "kind": i.kind,
                "is_service": i.is_service,
                "data_element": i.data_element_name,
                "type": i.type_name,
            }
            for i in sorted(graph.interfaces, key=lambda i: i.name)
        ],
        "data_types": [
            {
                "name": d.name,
                "provenance": d.provenance,
                "category": d.category,
                "compu_method": d.compu_method,
                "unit": d.unit,
            }
            for d in sorted(graph.data_types, key=lambda d: d.name)
        ],
        "compu_methods": [
            {
                "name": cm.name,
                "provenance": cm.provenance,
                "category": cm.category,
                "enum_literals": list(cm.enum_literals),
            }
            for cm in sorted(graph.compu_methods, key=lambda cm: cm.name)
        ],
        "connectors": [
            {
                "name": c.name,
                "provenance": c.provenance,
                "kind": c.kind,
                "endpoints": [list(ep) for ep in c.endpoints],
            }
            for c in sorted(graph.connectors, key=lambda c: c.name)
        ],
        "runnables": [
            {
                "name": r.name,
                "provenance": r.provenance,
                "symbol": r.symbol,
                "owner_component": r.owner_component,
            }
            for r in sorted(graph.runnables, key=lambda r: (r.name, r.owner_component or ""))
        ],
        "events": [
            {
                "name": e.name,
                "provenance": e.provenance,
                "kind": e.kind,
                "runnable_ref": e.runnable_ref,
                "period": e.period,
                "owner_component": e.owner_component,
            }
            for e in sorted(graph.events, key=lambda e: (e.name, e.owner_component or ""))
        ],
    }


# --------------------------------------------------------------------------
# Derivation: contracts.yaml -> expected_symbols.yaml shape
# --------------------------------------------------------------------------


def derive_expected_symbols_doc(contracts_doc: dict) -> dict:
    """The expected C symbol set = exactly the distinct ``symbol`` values in
    contracts.yaml, each with its (single, consistent) ``signature``.

    contracts.yaml deliberately has many contract *entries* per symbol (one
    per behavior transition / port concern -- see contracts.yaml's header
    note) -- this collapses them to one row per distinct symbol, and raises
    if two entries for the same symbol ever disagree on the signature
    (a genuine authoring inconsistency the projection must not paper over).
    """
    signature_by_symbol: dict[str, str] = {}
    for contract in contracts_doc.get("contracts") or []:
        symbol = contract.get("symbol")
        signature = contract.get("signature")
        if not symbol:
            continue
        if symbol in signature_by_symbol and signature_by_symbol[symbol] != signature:
            raise ValueError(
                f"contracts.yaml declares conflicting signatures for symbol "
                f"{symbol!r}: {signature_by_symbol[symbol]!r} vs {signature!r}"
            )
        signature_by_symbol[symbol] = signature

    return {
        "symbols": [
            {"symbol": symbol, "signature": signature_by_symbol[symbol]}
            for symbol in sorted(signature_by_symbol)
        ]
    }


# --------------------------------------------------------------------------
# Derivation: traceability.yaml -> expected_traceability.yaml shape
# --------------------------------------------------------------------------


def derive_expected_traceability_doc(traceability_doc: dict) -> dict:
    """The required req -> arch -> behavior -> impl_symbol -> test_vector
    chains of this reference: a normalized, chain-by-chain expected-links
    table projected from traceability.yaml's ``chains``, keeping only the
    semantic fields and dropping
    ``note``/``status``, which are reference-authoring bookkeeping rather
    than reference semantic facts)."""
    chains = [
        {
            "id": chain["id"],
            "requirement_id": chain.get("requirement_id"),
            "architecture_element": chain.get("architecture_element"),
            "behavior_element": chain.get("behavior_element"),
            "impl_symbol": chain.get("impl_symbol"),
            "test_vector_id": chain.get("test_vector_id"),
        }
        for chain in traceability_doc.get("chains") or []
    ]
    return {"chains": sorted(chains, key=lambda c: c["id"])}


# --------------------------------------------------------------------------
# Comparison: typed graph
# --------------------------------------------------------------------------


def _compare_named_rows(
    expected_rows: list[dict],
    candidate_rows: list[dict],
    *,
    key_fields: tuple[str, ...],
    check_fields: tuple[str, ...],
    entity: str,
    findings: list[Finding],
) -> None:
    """Generic helper: match ``expected_rows``/``candidate_rows`` by
    ``key_fields`` (``("name",)`` for components and interfaces,
    ``("owner_component", "name")`` for ports, runnables and events); for
    every expected row that has a matching candidate, compare every field in
    ``check_fields`` and report a mismatch; expected rows with no candidate
    match are ``missing-<entity>`` errors; candidate rows with no expected
    match are ``extra-<entity>`` warnings. Two rows on one side sharing a key
    are a ``duplicate-<entity>`` error rather than a silent collapse: a
    defect on the collapsed row could otherwise go unreported."""

    def key_of(row: dict) -> tuple:
        return tuple(row.get(f) for f in key_fields)

    def group(rows: list[dict]) -> dict[tuple, list[dict]]:
        grouped: dict[tuple, list[dict]] = {}
        for row in rows:
            grouped.setdefault(key_of(row), []).append(row)
        return grouped

    exp_grouped, cand_grouped = group(expected_rows), group(candidate_rows)
    # A key that collides on either side cannot be matched meaningfully: the
    # collision is the finding, so keep the key out of the match on both
    # sides rather than comparing an arbitrary survivor or cascading into
    # missing/extra findings.
    collided: set[tuple] = set()
    for side, grouped in (("expected", exp_grouped), ("candidate", cand_grouped)):
        for key, rows in grouped.items():
            if len(rows) > 1:
                collided.add(key)
                findings.append(
                    Finding(
                        "graph",
                        f"duplicate-{entity}",
                        ERROR,
                        f"{side} graph lists {entity} {key!r} more than once; "
                        f"rows sharing a key cannot be compared",
                    )
                )
    exp_by_key = {key: rows[0] for key, rows in exp_grouped.items() if key not in collided}
    cand_by_key = {key: rows[0] for key, rows in cand_grouped.items() if key not in collided}

    for key, exp in exp_by_key.items():
        cand = cand_by_key.get(key)
        if cand is None:
            findings.append(
                Finding(
                    "graph",
                    f"missing-{entity}",
                    ERROR,
                    f"expected {entity} {key!r} is missing from the candidate graph",
                )
            )
            continue
        for check_field in check_fields:
            if cand.get(check_field) != exp.get(check_field):
                findings.append(
                    Finding(
                        "graph",
                        f"wrong-{entity}-{check_field.replace('_', '-')}",
                        ERROR,
                        f"{entity} {key!r}: expected {check_field}="
                        f"{exp.get(check_field)!r}, candidate has "
                        f"{cand.get(check_field)!r}",
                    )
                )

    for key in cand_by_key.keys() - exp_by_key.keys():
        findings.append(
            Finding(
                "graph",
                f"extra-{entity}",
                WARNING,
                f"candidate graph has an unexpected extra {entity} {key!r} "
                f"not present in the expected graph",
            )
        )


def compare_graph_docs(expected_doc: dict, candidate_doc: dict) -> list[Finding]:
    """Compare two already-projected graph docs (the shape
    :func:`derive_expected_graph_doc` produces) and return every finding.

    Finding kinds (all in category ``"graph"``):

    - ``missing-<entity>`` (ERROR): an expected row has no candidate row of
      the same key.
    - ``extra-<entity>`` (WARNING): a candidate row has no expected row of
      the same key.
    - ``wrong-<entity>-<field>`` (ERROR): the rows match by key but differ
      in a checked field, e.g. ``wrong-port-direction``.
    - ``duplicate-<entity>`` (ERROR): one side lists two rows of one key;
      the key is dropped from the match on both sides rather than compared
      through an arbitrary survivor.
    - ``missing-connector-endpoint`` / ``extra-connector-endpoint`` (ERROR):
      a matched connector's endpoint set differs.

    Rows are keyed by ``name`` (plus ``provenance`` for components); ports,
    runnables and events -- the entities a component owns, whose SHORT-NAME
    is unique only within that owner -- are keyed by
    ``(owner_component, name)``.
    """
    findings: list[Finding] = []

    _compare_named_rows(
        expected_doc.get("components") or [],
        candidate_doc.get("components") or [],
        key_fields=("name", "provenance"),
        check_fields=("ports",),
        entity="component",
        findings=findings,
    )
    _compare_named_rows(
        expected_doc.get("ports") or [],
        candidate_doc.get("ports") or [],
        # A SHORT-NAME is unique only within its parent: ports are keyed by
        # their owning component and name (every port of both reference files
        # is owned since the remediation; the key tolerates None so a
        # hand-written candidate row without an owner still collides by name).
        # The projection's row order (by name, then owner) is untouched --
        # the fact manifest addresses its rows positionally.
        key_fields=("owner_component", "name"),
        check_fields=("direction", "interface"),
        entity="port",
        findings=findings,
    )
    _compare_named_rows(
        expected_doc.get("interfaces") or [],
        candidate_doc.get("interfaces") or [],
        key_fields=("name",),
        check_fields=("type", "data_element"),
        entity="interface",
        findings=findings,
    )
    _compare_named_rows(
        expected_doc.get("data_types") or [],
        candidate_doc.get("data_types") or [],
        key_fields=("name",),
        check_fields=("compu_method",),
        entity="data-type",
        findings=findings,
    )
    _compare_named_rows(
        expected_doc.get("compu_methods") or [],
        candidate_doc.get("compu_methods") or [],
        key_fields=("name",),
        check_fields=("enum_literals",),
        entity="enum",
        findings=findings,
    )
    # Runnables and events are owned like ports: two components may each
    # declare a runnable ``Main``, so the owner is part of the key rather
    # than a checked field.
    _compare_named_rows(
        expected_doc.get("runnables") or [],
        candidate_doc.get("runnables") or [],
        key_fields=("owner_component", "name"),
        check_fields=("symbol",),
        entity="runnable",
        findings=findings,
    )
    _compare_named_rows(
        expected_doc.get("events") or [],
        candidate_doc.get("events") or [],
        key_fields=("owner_component", "name"),
        check_fields=("runnable_ref", "period"),
        entity="event",
        findings=findings,
    )

    # Connectors: endpoints are a *set* of (component, port) pairs -- order
    # within the endpoints list is not semantically meaningful, but which
    # pairs are present (both sides) is exactly what must match.
    exp_connectors = {c["name"]: c for c in expected_doc.get("connectors") or []}
    cand_connectors = {c["name"]: c for c in candidate_doc.get("connectors") or []}
    for name, exp in exp_connectors.items():
        cand = cand_connectors.get(name)
        if cand is None:
            findings.append(
                Finding(
                    "graph",
                    "missing-connector",
                    ERROR,
                    f"expected connector {name!r} is missing from the candidate graph",
                )
            )
            continue
        exp_eps = sorted(tuple(ep) for ep in exp.get("endpoints") or [])
        cand_eps = sorted(tuple(ep) for ep in cand.get("endpoints") or [])
        if exp_eps != cand_eps:
            findings.append(
                Finding(
                    "graph",
                    "wrong-connector-endpoints",
                    ERROR,
                    f"connector {name!r}: expected endpoints {exp_eps!r}, "
                    f"candidate has {cand_eps!r}",
                )
            )
    for name in cand_connectors.keys() - exp_connectors.keys():
        findings.append(
            Finding(
                "graph",
                "extra-connector",
                WARNING,
                f"candidate graph has an unexpected extra connector {name!r} "
                f"not present in the expected graph",
            )
        )

    return findings


def compare_graph(
    candidate: CanonicalGraph,
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
    expected_doc: dict | None = None,
) -> ComparisonResult:
    """Semantic comparison of a candidate typed graph against the expected
    graph. ``candidate`` must be a :class:`CanonicalGraph` (the same shape
    :func:`tools.harness.arxml.load_canonical_graph` produces) -- pass
    ``expected_doc`` explicitly to compare against an in-memory expected
    fixture instead of the committed ``expected_arxml_graph.yaml``."""
    if expected_doc is None:
        expected_doc = load_expected_graph_doc(reference_path)
    candidate_doc = derive_expected_graph_doc(candidate)
    return ComparisonResult(findings=compare_graph_docs(expected_doc, candidate_doc))


# --------------------------------------------------------------------------
# Comparison: symbol set
# --------------------------------------------------------------------------


def compare_symbols(
    candidate: dict[str, str],
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
    expected_doc: dict | None = None,
) -> ComparisonResult:
    """Compare a reference-shaped exported symbol table
    (``{symbol: signature}``) against the expected symbol set. A future SUT
    runner must first apply its scope and identity mapping. Missing, extra
    (warning), and signature-mismatched symbols are all flagged."""
    if expected_doc is None:
        expected_doc = load_expected_symbols_doc(reference_path)
    expected_symbols = {
        row["symbol"]: row["signature"] for row in expected_doc.get("symbols") or []
    }

    findings: list[Finding] = []
    for symbol, signature in expected_symbols.items():
        if symbol not in candidate:
            findings.append(
                Finding(
                    "symbols",
                    "missing-symbol",
                    ERROR,
                    f"expected symbol {symbol!r} is missing from the candidate exports",
                )
            )
            continue
        if candidate[symbol] != signature:
            findings.append(
                Finding(
                    "symbols",
                    "signature-mismatch",
                    ERROR,
                    f"symbol {symbol!r}: expected signature {signature!r}, "
                    f"candidate exports {candidate[symbol]!r}",
                )
            )

    for symbol in set(candidate) - set(expected_symbols):
        findings.append(
            Finding(
                "symbols",
                "extra-symbol",
                WARNING,
                f"candidate exports an unexpected extra symbol {symbol!r} not in the expected set",
            )
        )

    return ComparisonResult(findings=findings)


# --------------------------------------------------------------------------
# Comparison: traceability chains
# --------------------------------------------------------------------------

_TRACE_LINK_FIELDS = (
    "requirement_id",
    "architecture_element",
    "behavior_element",
    "impl_symbol",
    "test_vector_id",
)


def compare_traceability(
    candidate_chains: list[dict],
    reference_path: Path | str = DEFAULT_REFERENCE_PATH,
    expected_doc: dict | None = None,
) -> ComparisonResult:
    """Compare a candidate's traceability chains (same shape as
    traceability.yaml's ``chains``, keyed by chain ``id``) against the
    expected chains. A missing chain, or any one of the five link fields
    not matching, is flagged -- not merely "a chain with this id exists"."""
    if expected_doc is None:
        expected_doc = load_expected_traceability_doc(reference_path)

    expected_chains = expected_doc.get("chains") or []
    cand_by_id = {c["id"]: c for c in candidate_chains if c.get("id")}

    findings: list[Finding] = []
    for exp in expected_chains:
        cid = exp["id"]
        cand = cand_by_id.get(cid)
        if cand is None:
            findings.append(
                Finding(
                    "traceability",
                    "missing-chain",
                    ERROR,
                    f"expected traceability chain {cid!r} (requirement "
                    f"{exp.get('requirement_id')!r}) is absent from the "
                    f"candidate trace output",
                )
            )
            continue
        for link_field in _TRACE_LINK_FIELDS:
            if cand.get(link_field) != exp.get(link_field):
                findings.append(
                    Finding(
                        "traceability",
                        "broken-link",
                        ERROR,
                        f"chain {cid!r}: expected {link_field}="
                        f"{exp.get(link_field)!r}, candidate has "
                        f"{cand.get(link_field)!r}",
                    )
                )

    expected_ids = {c["id"] for c in expected_chains}
    for cid in cand_by_id.keys() - expected_ids:
        findings.append(
            Finding(
                "traceability",
                "extra-chain",
                WARNING,
                f"candidate trace output has an unexpected extra chain "
                f"{cid!r} not present in the expected chains",
            )
        )

    return ComparisonResult(findings=findings)


# --------------------------------------------------------------------------
# Regeneration entrypoint: (re)derive the three committed expected/*.yaml
# files from the real canonical sources. Re-running this must be a no-op
# on an unmodified checkout -- that idempotence is exactly what
# test_expected.py's "derivable from the current real committed files"
# tests assert (via the derive_* functions directly, without touching the
# committed files).
# --------------------------------------------------------------------------

_GRAPH_HEADER = """\
# reference/epb/expected/expected_arxml_graph.yaml
#
# GENERATED (Task 12 of docs/plans/completed/20260718-golden-reference-epb-v1.md) --
# do not hand-edit. Produced by
# `python -m tools.harness.expected` from
# tools.harness.arxml.load_canonical_graph()'s combined extracted+authored
# typed graph (reference/epb/arch/Epb_ConfigI.arxml +
# Epb_ConfigI_authored.arxml). This file only *projects* that graph into a
# serializable shape (see expected.py::derive_expected_graph_doc) -- it does
# not add or re-derive any fact of its own, so it cannot drift from arxml.py
# without tools/harness/tests/test_expected.py catching it.
#
# This is a reference-internal normalized typed-graph oracle and reusable
# comparison primitive (tools.harness.expected.compare_graph):
# entity presence, port DIRECTION, interface/type BINDING, connector
# ENDPOINTS (both sides), and enum-literal MAPPING are all checked -- not
# mere name presence (see the plan's "Expected-output semantic diff (not
# mere presence)" note). Entities the candidate has that are absent here are
# flagged as extra (severity "warning"), never silently ignored. It is not
# yet a SUT-neutral acceptance oracle: that additionally requires a scoped
# expected projection, standard candidate normalization, identity mapping,
# and a predeclared per-test policy for extra entities.
#
"""

_SYMBOLS_HEADER = """\
# reference/epb/expected/expected_symbols.yaml
#
# GENERATED (Task 12) -- do not hand-edit. Produced by
# `python -m tools.harness.expected` as a thin projection of
# reference/epb/canonical/contracts.yaml (Task 8): the distinct set of
# `symbol` values declared there, each with its `signature`. The expected
# reference C symbol set is exactly {Epb_Init, Epb_Tick}, with matching
# signatures. A SUT assessment decides separately whether exact names are
# required or mapped through its frozen identity manifest.
#
"""

_TRACEABILITY_HEADER = """\
# reference/epb/expected/expected_traceability.yaml
#
# GENERATED (Task 12) -- do not hand-edit. Produced by
# `python -m tools.harness.expected` as a normalized, chain-by-chain
# projection of reference/epb/canonical/traceability.yaml (Task 11, all 17
# chains `status: complete`): the req -> arch -> behavior -> impl_symbol ->
# test_vector links in the reference. `note`/`status` (reference-authoring
# bookkeeping) are dropped;
# every remaining field is a fact tools.harness.expected.compare_traceability
# checks -- a missing chain or any one broken link field is flagged, not
# just "a chain with this id exists somewhere".
#
"""


def _dump_yaml(doc: dict, path: Path, header: str) -> None:
    with path.open("w", encoding="utf-8") as fh:
        fh.write(header)
        yaml.safe_dump(doc, fh, sort_keys=False, default_flow_style=False)


def regenerate(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> None:
    """(Re)write the three committed ``expected/*.yaml`` files from the real
    canonical sources. Safe to re-run at any time; a clean checkout produces
    byte-identical output (derivation is fully deterministic -- every list is
    explicitly sorted)."""
    reference_path = Path(reference_path)
    expected_dir = reference_path / "expected"

    graph = load_arxml_graph(reference_path)
    _dump_yaml(
        derive_expected_graph_doc(graph),
        expected_dir / "expected_arxml_graph.yaml",
        _GRAPH_HEADER,
    )

    contracts_doc = load_contracts_doc(reference_path)
    _dump_yaml(
        derive_expected_symbols_doc(contracts_doc),
        expected_dir / "expected_symbols.yaml",
        _SYMBOLS_HEADER,
    )

    traceability_doc = load_traceability_doc(reference_path)
    _dump_yaml(
        derive_expected_traceability_doc(traceability_doc),
        expected_dir / "expected_traceability.yaml",
        _TRACEABILITY_HEADER,
    )


if __name__ == "__main__":
    _reference_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_REFERENCE_PATH
    require_derived_subset(_reference_path)
    regenerate(_reference_path)
