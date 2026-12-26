"""Traceability skeleton + full-chain completeness: req <-> arch <-> behavior
<-> impl_symbol <-> test_vector links (Task 7 + Task 11).

Loads ``reference/epb/canonical/traceability.yaml`` (already structurally
validated against ``traceability.schema.json`` by :mod:`tools.harness.schema`
-- this module does not repeat that check) and cross-checks every chain's
``requirement_id`` / ``architecture_element`` / ``behavior_element`` /
``impl_symbol`` / ``test_vector_id`` against the *real* ids in the other
canonical layers:

* ``requirement_id`` -> ``reference/epb/canonical/requirements.yaml`` ids
  (``REQ-EPB-NNN``);
* ``architecture_element`` -> the real element names in the canonical ARXML
  graph (:func:`tools.harness.arxml.load_canonical_graph`) -- port names,
  component names, runnable names, and event names, extracted **and**
  authored;
* ``behavior_element`` -> the real state and transition ids in
  ``reference/epb/canonical/behavior.yaml``;
* ``impl_symbol`` -> a real ``symbol`` value in
  ``reference/epb/canonical/contracts.yaml`` (Task 11);
* ``test_vector_id`` -> a real vector ``id`` in
  ``reference/epb/canonical/test_vectors.yaml`` (Task 11).

Four checks:

* **dangling-ref** -- every non-null ``requirement_id``/``architecture_element``/
  ``behavior_element`` ref in every chain must resolve to a real id in its
  target layer (Task 7).
* **skeleton-completeness** -- every requirement in ``requirements.yaml``
  must have at least one traceability chain, and (across all of that
  requirement's chains, combined) at least one non-null
  ``architecture_element`` and one non-null ``behavior_element``.
  ``impl_symbol`` / ``test_vector_id`` are **not** checked by this function:
  Task 7 only establishes the req/arch/behavior skeleton and deliberately
  leaves those two links as unresolved placeholders until Task 8 (contracts)
  and Task 10 (test vectors) exist for them to point at.
* **full-chain dangling-ref** (Task 11) -- every non-null ``impl_symbol``/
  ``test_vector_id`` in every chain must resolve to a real symbol/vector id
  (existence only; see :func:`check_dangling_refs`'s optional
  ``contract_symbols``/``vector_ids`` params).
* **full-chain completeness** (Task 11) -- every requirement must have >=1
  chain whose ``impl_symbol`` resolves to a real contract symbol AND whose
  ``test_vector_id`` resolves to a real test vector *whose own
  ``requirement_id`` equals this chain's ``requirement_id``* (cross-
  consistency, not mere existence) -- see
  :func:`check_full_chain_completeness`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tools.harness import arxml as arxml_module
from tools.harness.arxml import CanonicalGraph

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"


@dataclass
class Finding:
    """One concrete defect found by a check."""

    check: str
    message: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"[{self.check}] {self.message}"


@dataclass
class TraceResult:
    dangling: list[Finding] = field(default_factory=list)
    completeness: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.dangling or self.completeness)

    @property
    def findings(self) -> list[Finding]:
        return [*self.dangling, *self.completeness]


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def load_traceability(reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "traceability.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_requirement_ids(reference_path: Path = DEFAULT_REFERENCE_PATH) -> set[str]:
    """The real, unique requirement ids declared in requirements.yaml."""
    path = Path(reference_path) / "canonical" / "requirements.yaml"
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return {r["id"] for r in (data.get("requirements") or []) if r.get("id")}


def load_behavior_element_ids(reference_path: Path = DEFAULT_REFERENCE_PATH) -> set[str]:
    """The real behavior-layer ids a `behavior_element`/`behavior_ref` ref may
    point at: every declared state, every transition id, AND every
    `policy_elements` id (e.g. `fault_freeze`) in behavior.yaml. `policy_elements` ids are valid
    behavior-ref targets wherever a state or transition id would be valid;
    this is the single loader every consumer (this module's own
    `check_dangling_refs`, `resolver.py`'s contracts cross-check, and
    `tools/harness/tests/test_contracts.py`) calls, so updating it here keeps
    all of them consistent."""
    path = Path(reference_path) / "canonical" / "behavior.yaml"
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    ids: set[str] = set(data.get("states") or [])
    ids |= {t["id"] for t in (data.get("transitions") or []) if t.get("id")}
    ids |= {p["id"] for p in (data.get("policy_elements") or []) if p.get("id")}
    return ids


def architecture_element_names(graph: CanonicalGraph) -> set[str]:
    """The real architecture-layer names an `architecture_element` ref may
    point at: every port, component, runnable, and event name in the
    combined extracted+authored canonical graph."""
    names: set[str] = set()
    names |= {p.name for p in graph.ports}
    names |= {c.name for c in graph.components}
    names |= {r.name for r in graph.runnables}
    names |= {e.name for e in graph.events}
    return names


def load_architecture_element_names(reference_path: Path = DEFAULT_REFERENCE_PATH) -> set[str]:
    extracted_path = Path(reference_path) / "arch" / "Epb_ConfigI.arxml"
    authored_path = Path(reference_path) / "arch" / "Epb_ConfigI_authored.arxml"
    graph = arxml_module.load_canonical_graph(extracted_path, authored_path)
    return architecture_element_names(graph)


def load_contract_symbols(reference_path: Path = DEFAULT_REFERENCE_PATH) -> set[str]:
    """The real, known v1 C symbols an ``impl_symbol`` ref may point at:
    every distinct ``symbol`` value declared in contracts.yaml (Task 8)."""
    path = Path(reference_path) / "canonical" / "contracts.yaml"
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return {c["symbol"] for c in (data.get("contracts") or []) if c.get("symbol")}


def load_test_vectors_doc(reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "test_vectors.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_vector_requirement_map(reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict[str, str]:
    """Maps every real vector ``id`` in test_vectors.yaml (Task 10) to its
    own declared ``requirement_id`` -- the cross-consistency source of truth
    a chain's ``test_vector_id`` must agree with (not merely "this vector id
    exists somewhere")."""
    data = load_test_vectors_doc(reference_path)
    return {v["id"]: v.get("requirement_id") for v in (data.get("vectors") or []) if v.get("id")}


# --------------------------------------------------------------------------
# Dangling-reference check
# --------------------------------------------------------------------------


def check_dangling_refs(
    traceability: dict,
    requirement_ids: set[str],
    architecture_names: set[str],
    behavior_names: set[str],
    contract_symbols: set[str] | None = None,
    vector_ids: set[str] | None = None,
) -> list[Finding]:
    """Every non-null requirement_id/architecture_element/behavior_element
    ref in every chain must resolve to a real id in its target layer.

    ``contract_symbols``/``vector_ids`` are optional (Task 11): when given,
    every non-null ``impl_symbol``/``test_vector_id`` ref is also checked for
    plain existence (does a contract with this symbol / a vector with this
    id exist at all). This is existence-only -- the stronger cross-
    consistency requirement (does the *referenced vector's own*
    ``requirement_id`` match this chain's ``requirement_id``) is
    :func:`check_full_chain_completeness`'s job, not this function's. When
    left ``None`` (the Task 7 call sites/tests), impl_symbol/test_vector_id
    are not inspected at all, preserving Task 7's original behavior."""
    findings: list[Finding] = []
    for chain in traceability.get("chains") or []:
        cid = chain.get("id", "<unnamed>")

        req = chain.get("requirement_id")
        if req not in requirement_ids:
            findings.append(
                Finding(
                    "dangling-ref",
                    f"chain {cid!r}: requirement_id {req!r} does not exist in requirements.yaml",
                )
            )

        arch = chain.get("architecture_element")
        if arch is not None and arch not in architecture_names:
            findings.append(
                Finding(
                    "dangling-ref",
                    f"chain {cid!r}: architecture_element {arch!r} does not "
                    f"exist in the canonical ARXML graph (no port, component, "
                    f"runnable, or event with that name)",
                )
            )

        beh = chain.get("behavior_element")
        if beh is not None and beh not in behavior_names:
            findings.append(
                Finding(
                    "dangling-ref",
                    f"chain {cid!r}: behavior_element {beh!r} does not exist "
                    f"in behavior.yaml (no state or transition id with that "
                    f"name)",
                )
            )

        if contract_symbols is not None:
            impl_symbol = chain.get("impl_symbol")
            if impl_symbol is not None and impl_symbol not in contract_symbols:
                findings.append(
                    Finding(
                        "dangling-ref",
                        f"chain {cid!r}: impl_symbol {impl_symbol!r} does not "
                        f"exist in contracts.yaml (no contract with that "
                        f"symbol)",
                    )
                )

        if vector_ids is not None:
            test_vector_id = chain.get("test_vector_id")
            if test_vector_id is not None and test_vector_id not in vector_ids:
                findings.append(
                    Finding(
                        "dangling-ref",
                        f"chain {cid!r}: test_vector_id {test_vector_id!r} does "
                        f"not exist in test_vectors.yaml (no vector with that "
                        f"id)",
                    )
                )

    return findings


# --------------------------------------------------------------------------
# Skeleton-completeness check
# --------------------------------------------------------------------------


def check_skeleton_completeness(
    traceability: dict,
    requirement_ids: set[str],
) -> list[Finding]:
    """Every requirement must have >=1 traceability chain, and (across all of
    that requirement's chains) >=1 architecture_element ref and >=1
    behavior_element ref.

    ``impl_symbol``/``test_vector_id`` are deliberately NOT checked here --
    Task 7's skeleton allows them to be absent/null placeholders; Task 11
    adds the full-chain check that requires them once contracts.yaml and
    test_vectors.yaml exist.
    """
    findings: list[Finding] = []

    by_requirement: dict[str, list[dict]] = {}
    for chain in traceability.get("chains") or []:
        by_requirement.setdefault(chain.get("requirement_id"), []).append(chain)

    for req_id in sorted(requirement_ids):
        entries = by_requirement.get(req_id, [])
        if not entries:
            findings.append(
                Finding(
                    "skeleton-completeness",
                    f"requirement {req_id!r} has no traceability chain",
                )
            )
            continue

        has_architecture = any(e.get("architecture_element") for e in entries)
        has_behavior = any(e.get("behavior_element") for e in entries)

        if not has_architecture:
            findings.append(
                Finding(
                    "skeleton-completeness",
                    f"requirement {req_id!r} has no architecture_element ref "
                    f"across its {len(entries)} traceability chain(s)",
                )
            )
        if not has_behavior:
            findings.append(
                Finding(
                    "skeleton-completeness",
                    f"requirement {req_id!r} has no behavior_element ref "
                    f"across its {len(entries)} traceability chain(s)",
                )
            )

    return findings


# --------------------------------------------------------------------------
# Full-chain completeness check (Task 11)
# --------------------------------------------------------------------------


def check_full_chain_completeness(
    traceability: dict,
    requirement_ids: set[str],
    contract_symbols: set[str],
    vector_requirement_map: dict[str, str],
) -> list[Finding]:
    """Every requirement must have >=1 traceability chain whose:

    * ``impl_symbol`` is non-null and resolves to a real ``symbol`` in
      contracts.yaml, AND
    * ``test_vector_id`` is non-null, resolves to a real vector id in
      test_vectors.yaml, AND that vector's OWN ``requirement_id`` equals
      this requirement (cross-consistency -- a vector that merely *exists*
      but covers a *different* requirement does not satisfy this check).

    This is the full req -> arch -> behavior -> impl_symbol -> test_vector
    chain completeness Task 7 deferred (its ``check_skeleton_completeness``
    deliberately ignores impl_symbol/test_vector_id). Reports exactly which
    requirement(s) lack a fully-resolved, cross-consistent covering chain.
    """
    findings: list[Finding] = []

    by_requirement: dict[str, list[dict]] = {}
    for chain in traceability.get("chains") or []:
        by_requirement.setdefault(chain.get("requirement_id"), []).append(chain)

    for req_id in sorted(requirement_ids):
        entries = by_requirement.get(req_id, [])
        covered = False
        for chain in entries:
            impl_symbol = chain.get("impl_symbol")
            test_vector_id = chain.get("test_vector_id")

            if not impl_symbol or impl_symbol not in contract_symbols:
                continue
            if not test_vector_id or test_vector_id not in vector_requirement_map:
                continue
            if vector_requirement_map[test_vector_id] != req_id:
                continue

            covered = True
            break

        if not covered:
            findings.append(
                Finding(
                    "full-chain-completeness",
                    f"requirement {req_id!r} has no traceability chain with a "
                    f"resolved impl_symbol (existing in contracts.yaml) AND a "
                    f"covering test_vector_id (a test_vectors.yaml vector "
                    f"whose own requirement_id is {req_id!r})",
                )
            )

    return findings


# --------------------------------------------------------------------------
# Aggregate entrypoint
# --------------------------------------------------------------------------


def analyze(
    reference_path: Path = DEFAULT_REFERENCE_PATH,
    traceability: dict | None = None,
    requirement_ids: set[str] | None = None,
    architecture_names: set[str] | None = None,
    behavior_names: set[str] | None = None,
    contract_symbols: set[str] | None = None,
    vector_requirement_map: dict[str, str] | None = None,
) -> TraceResult:
    """Run all checks (Task 7 skeleton + Task 11 full-chain). Pass any of
    ``traceability``/``requirement_ids``/``architecture_names``/
    ``behavior_names``/``contract_symbols``/``vector_requirement_map``
    explicitly to analyze an in-memory (e.g. seeded-defect) fixture instead
    of the real, committed files for that one layer."""
    if traceability is None:
        traceability = load_traceability(reference_path)
    if requirement_ids is None:
        requirement_ids = load_requirement_ids(reference_path)
    if architecture_names is None:
        architecture_names = load_architecture_element_names(reference_path)
    if behavior_names is None:
        behavior_names = load_behavior_element_ids(reference_path)
    if contract_symbols is None:
        contract_symbols = load_contract_symbols(reference_path)
    if vector_requirement_map is None:
        vector_requirement_map = load_vector_requirement_map(reference_path)

    vector_ids = set(vector_requirement_map)

    dangling = check_dangling_refs(
        traceability,
        requirement_ids,
        architecture_names,
        behavior_names,
        contract_symbols=contract_symbols,
        vector_ids=vector_ids,
    )
    completeness = check_skeleton_completeness(traceability, requirement_ids)
    completeness = completeness + check_full_chain_completeness(
        traceability, requirement_ids, contract_symbols, vector_requirement_map
    )

    return TraceResult(dangling=dangling, completeness=completeness)
