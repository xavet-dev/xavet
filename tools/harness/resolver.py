"""Cross-layer semantic resolver + registry.

Structural JSON-Schema validation (``tools.harness.schema``) deliberately
never resolves references across canonical files and never checks
ARXML-derived enum membership -- see ``schema.py``'s own module docstring,
which defers both to this module. This module is the single place that
loads **every** canonical YAML layer (``requirements``, ``behavior``,
``behavior_semantics``, ``traceability``, ``contracts``, ``test_vectors``)
plus the canonical ARXML graph (:func:`tools.harness.arxml.load_canonical_graph`)
into one :class:`Registry`, and performs the two classes of semantic check
JSON-Schema cannot express:

* **dangling-reference resolution**: this module owns
  :func:`check_contracts_cross_check` (the contracts.yaml
  ``symbol``/``behavior_ref``/``port_ref`` cross-check -- the logic
  ``tools/harness/tests/test_contracts.py``'s local ``_cross_check`` helper
  already established and tests, promoted here to production code) and
  :func:`check_vectors_requirement_refs` (test_vectors.yaml's
  ``requirement_id`` dangling-ref check, previously only asserted inline in
  ``tools/harness/tests/test_vectors.py``). :func:`analyze` below only runs
  the latter -- the requirement/architecture/behavior/impl-symbol/test-vector
  dangling-ref + skeleton + full-chain-completeness picture
  (:func:`tools.harness.trace.analyze`, Task 7 + 11) and the contracts
  cross-check are each already surfaced as their own named CheckResult by
  ``validate.py`` (the ``trace`` and ``contracts`` checks respectively);
  re-running them again from inside this module's ``analyze`` would silently
  duplicate that work under a third name rather than adding coverage --
  exactly the kind of drift a round-2 code review found had already caused
  one real regression (this module's own ``_GUARD_ENUM_PORTS``/
  ``_VECTOR_INPUT_ENUM_PORTS`` tuples going stale after a port rename).
  ``check_contracts_cross_check`` remains here, importable, for
  ``validate.py``'s ``contracts`` check to call directly.
* **ARXML-derived enum-membership checks**: every enum literal referenced
  anywhere in the canonical YAML layers -- inside ``behavior.yaml``'s
  free-text ``guard`` strings (e.g. ``VehHldSt == VehHldByEsc``),
  ``behavior_semantics.yaml``'s ``oper_mod.literals`` keys and
  ``state_outputs``/``fault_recovery.outputs`` values, and
  ``test_vectors.yaml``'s per-tick ``inputs``/``outputs`` values -- must
  actually be a member of the real enum (TEXTTABLE compu-method) literal set
  the ARXML graph defines for that port's bound type. A typo'd or invented
  literal (e.g. ``NoVehHldTypo``) passes ``behavior.schema.json`` cleanly
  (``guard`` is just a non-empty string; ``behavior_semantics.schema.json``'s
  ``oper_mod.literals`` keys are just strings) but is caught here.

Every finding names the specific file/field and the offending value -- never
just "something is wrong" -- per the plan's Task 13 requirement.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tools.harness import arxml as arxml_module
from tools.harness.arxml import CanonicalGraph
from tools.harness.source_facts import EPB_COMPONENT
from tools.harness.source_files import require_derived_subset
from tools.harness.trace import Finding

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: The authored component: it owns the two authored ports, the runnable and the timing event. It
#: was named `Epb`, like the extracted composition, until the rename of 2026-12-19
#: (reference/epb/PROVENANCE.md, "Rename (2026-12-19)").
AUTHORED_EPB_COMPONENT = "EpbCtrl"

#: The components a port name in the canonical YAML layer resolves against: the extracted `Epb`
#: composition, which owns the 14 corroborated ports, and the authored component, which owns
#: `EpbSwitchPos` and `EpbActrDiagRaw`. Before the rename one owner name covered both; their port
#: sets are disjoint (tools/harness/tests/test_arxml.py), so a name resolves to at most one port.
EPB_PORT_OWNERS = (EPB_COMPONENT, AUTHORED_EPB_COMPONENT)

_SYMBOL_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Input ports whose real-enum-literal-valued comparisons appear inside
#: behavior.yaml's free-text `guard` strings (`OperMod` deliberately
#: excluded: it never appears as a direct `OperMod ==/!= <literal>`
#: comparison in v1 -- it is always dereferenced via
#: `oper_mod.literals[OperMod]`, a behavior_semantics.yaml category lookup,
#: not a direct ARXML-literal comparison; its own literal set is checked via
#: `oper_mod.literals`' keys instead, see
#: :func:`check_behavior_semantics_enum_literals`).
#:
#: `SsmReqTypToEpb` (bound to interface/type `BrkReqTyp1` =
#: {NoReq, CmdToEpbSet, SpclMod}) is included even though no real v1
#: transition's guard references it today (see behavior.yaml's header note
#: on the 5 guard-input ports actually used) -- it is a corroborated,
#: extracted required port (see PROVENANCE.md), and widening this scan to
#: cover it costs nothing for the 4 ports that ARE used while letting
#: Task 14's negative-suite BrkReqTyp1 out-of-enum variant
#: (reference/epb/suite/negative/manifest.yaml) exercise this exact check
#: against a real ARXML-derived enum, not an invented one.
_GUARD_ENUM_PORTS = ("EpbSwitchPos", "EpbActrDiagRaw", "EpbActvn", "VehHldSt", "SsmReqTypToEpb")

#: The 4 provided/output ports whose per-state values are declared in
#: behavior_semantics.yaml's `state_outputs`/`fault_recovery.outputs`.
_OUTPUT_ENUM_PORTS = ("EpbActrMod", "EpbActrFltSt", "EpbBtnCtrlSt", "EpbDrvrActvnIndcn")

#: The 5 Epb_TickInputs + 4 Epb_TickOutputs fields test_vectors.yaml's
#: per-tick `inputs`/`outputs` maps use -- same field sets
#: tools/harness/vectors.py's driver contract fixes.
_VECTOR_INPUT_ENUM_PORTS = ("EpbSwitchPos", "EpbActrDiagRaw", "EpbActvn", "VehHldSt", "OperMod")
_VECTOR_OUTPUT_ENUM_PORTS = _OUTPUT_ENUM_PORTS


class ResolverLoadError(ValueError):
    """Raised when a canonical layer or the ARXML graph cannot be loaded at
    all. Distinct from the *findings* the checks below report, which
    describe defects in an otherwise well-formed set of documents."""


@dataclass
class ResolverResult:
    """Every finding from the resolver's two check classes."""

    dangling: list[Finding] = field(default_factory=list)
    enum_membership: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.dangling or self.enum_membership)

    @property
    def findings(self) -> list[Finding]:
        return [*self.dangling, *self.enum_membership]


@dataclass
class Registry:
    """Every canonical YAML layer + the canonical ARXML graph, loaded into
    one place -- the cross-layer registry Task 13 calls for."""

    requirements: dict
    behavior: dict
    behavior_semantics: dict
    traceability: dict
    contracts: dict
    test_vectors: dict
    graph: CanonicalGraph


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def _load_canonical_yaml(reference_path: Path, name: str) -> dict:
    path = reference_path / "canonical" / f"{name}.yaml"
    try:
        with path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except OSError as exc:
        raise ResolverLoadError(f"could not read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ResolverLoadError(f"{path} is not valid YAML: {exc}") from exc


def load_registry(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> Registry:
    """Load all six canonical YAML layers plus the combined extracted+
    authored ARXML graph into one :class:`Registry`."""
    reference_path = Path(reference_path)

    extracted = reference_path / "arch" / "Epb_ConfigI.arxml"
    authored = reference_path / "arch" / "Epb_ConfigI_authored.arxml"
    try:
        graph = arxml_module.load_canonical_graph(extracted, authored)
    except Exception as exc:  # surfaced as a load error
        raise ResolverLoadError(f"could not load canonical ARXML graph: {exc}") from exc

    return Registry(
        requirements=_load_canonical_yaml(reference_path, "requirements"),
        behavior=_load_canonical_yaml(reference_path, "behavior"),
        behavior_semantics=_load_canonical_yaml(reference_path, "behavior_semantics"),
        traceability=_load_canonical_yaml(reference_path, "traceability"),
        contracts=_load_canonical_yaml(reference_path, "contracts"),
        test_vectors=_load_canonical_yaml(reference_path, "test_vectors"),
        graph=graph,
    )


# --------------------------------------------------------------------------
# ARXML-derived enum literal resolution: port -> interface -> type ->
# compu-method -> literals.
# --------------------------------------------------------------------------


def enum_literals_for_port(
    graph: CanonicalGraph,
    port_name: str,
    owner: str | tuple[str, ...] | None = EPB_PORT_OWNERS,
) -> list[str] | None:
    """Resolve a port's real ARXML enum (TEXTTABLE compu-method) literal
    set. Returns ``None`` if the port does not exist, or any link in the
    port -> interface -> data-type -> compu-method chain is missing/not
    enum-typed (e.g. a continuous/measured-quantity port) -- callers treat
    ``None`` as "cannot check", not as "empty set".

    The lookup is scoped to ``owner`` (by default the EPB components,
    :data:`EPB_PORT_OWNERS`): every port name the canonical YAML layer refers
    to is a port of the extracted ``Epb`` or of the authored component, and
    the reference's peer ports on ``Ssm``/``Susp`` and the composition's
    outer ports carry the same names, so a bare-name lookup would be
    ambiguous (:meth:`CanonicalGraph.port` raises ``ValueError`` for one).
    A tuple of owners raises the same error if two of them own the name.
    ``owner=None`` is the bare-name lookup, and that error then propagates
    uncaught."""
    port = _port_of_owners(graph, port_name, owner)
    if port is None:
        return None
    interface = next((i for i in graph.interfaces if i.name == port.interface_name), None)
    if interface is None:
        return None
    data_type = next((d for d in graph.data_types if d.name == interface.type_name), None)
    if data_type is None or not data_type.compu_method:
        return None
    return graph.enum_literals(data_type.compu_method)


def _port_of_owners(graph: CanonicalGraph, port_name: str, owner: str | tuple[str, ...] | None):
    if owner is None or isinstance(owner, str):
        return graph.port(port_name, owner=owner)
    matches = [port for port in (graph.port(port_name, owner=o) for o in owner) if port is not None]
    if len(matches) > 1:
        owners = ", ".join(str(port.owner_component) for port in matches)
        raise ValueError(f"port name {port_name!r} is ambiguous among the owners {owners}")
    return matches[0] if matches else None


# --------------------------------------------------------------------------
# Dangling-reference checks not already exposed by an existing module
# --------------------------------------------------------------------------


def check_contracts_cross_check(
    contracts_doc: dict,
    behavior_ids: set[str],
    port_names: set[str],
    known_symbols: set[str],
) -> list[Finding]:
    """The Task 8 cross-check, promoted from
    ``tools/harness/tests/test_contracts.py``'s local ``_cross_check`` helper
    to production code: does each contract's ``symbol`` name a real, known
    v1 C symbol; does its ``behavior_ref`` resolve to a real behavior.yaml
    state/transition id; does its ``port_ref`` resolve to a real port
    short-name in the canonical ARXML graph. Deliberately NOT a schema
    concern (contracts.schema.json only checks shape/`anyOf` presence, never
    existence -- see that schema's own docstring)."""
    findings: list[Finding] = []
    for contract in contracts_doc.get("contracts") or []:
        label = contract.get("id") or contract.get("symbol") or "<unnamed contract>"

        symbol = contract.get("symbol")
        if not symbol or not _SYMBOL_PATTERN.match(symbol) or symbol not in known_symbols:
            findings.append(
                Finding(
                    "contracts-cross-check",
                    f"contracts.yaml contract {label!r}: symbol {symbol!r} is "
                    f"not a known v1 C symbol (known: {sorted(known_symbols)})",
                )
            )

        behavior_ref = contract.get("behavior_ref")
        if behavior_ref is not None and behavior_ref not in behavior_ids:
            findings.append(
                Finding(
                    "contracts-cross-check",
                    f"contracts.yaml contract {label!r}: behavior_ref "
                    f"{behavior_ref!r} does not exist in behavior.yaml (no "
                    f"state or transition id with that name)",
                )
            )

        port_ref = contract.get("port_ref")
        if port_ref is not None and port_ref not in port_names:
            findings.append(
                Finding(
                    "contracts-cross-check",
                    f"contracts.yaml contract {label!r}: port_ref {port_ref!r} "
                    f"does not exist in the canonical ARXML graph (no port "
                    f"with that short name)",
                )
            )

    return findings


def check_vectors_requirement_refs(
    test_vectors_doc: dict,
    requirement_ids: set[str],
) -> list[Finding]:
    """Every test_vectors.yaml vector's ``requirement_id`` must resolve to a
    real id in requirements.yaml (previously only asserted inline in
    ``tools/harness/tests/test_vectors.py``; exposed here so ``resolver.py``
    is the single place this cross-check runs from)."""
    findings: list[Finding] = []
    for vector in test_vectors_doc.get("vectors") or []:
        vid = vector.get("id", "<unnamed>")
        req = vector.get("requirement_id")
        if req not in requirement_ids:
            findings.append(
                Finding(
                    "dangling-ref",
                    f"test_vectors.yaml vector {vid!r}: requirement_id "
                    f"{req!r} does not exist in requirements.yaml",
                )
            )
    return findings


# --------------------------------------------------------------------------
# ARXML-derived enum-membership checks
# --------------------------------------------------------------------------


def check_behavior_guard_enum_literals(
    behavior_doc: dict,
    graph: CanonicalGraph,
) -> list[Finding]:
    """Every ``<port> ==/!= <literal>`` comparison inside behavior.yaml's
    free-text ``guard`` strings must name a literal that is a real member of
    that port's ARXML enum literal set. ``behavior.py`` deliberately never
    parses these guard strings as boolean formulas (see its module
    docstring) -- this is the one place that does, specifically to check
    literal validity, not to evaluate the expression."""
    findings: list[Finding] = []
    literal_cache = {p: enum_literals_for_port(graph, p) for p in _GUARD_ENUM_PORTS}

    pattern = re.compile(
        r"\b(" + "|".join(re.escape(p) for p in _GUARD_ENUM_PORTS) + r")\b"
        r"\s*(==|!=)\s*([A-Za-z_][A-Za-z0-9_]*)"
    )

    for transition in behavior_doc.get("transitions") or []:
        tid = transition.get("id", "<unnamed>")
        guard = transition.get("guard") or ""
        for match in pattern.finditer(guard):
            port_name, _op, literal = match.groups()
            literals = literal_cache.get(port_name)
            if literals is None:
                findings.append(
                    Finding(
                        "enum-membership",
                        f"behavior.yaml transition {tid!r} guard references "
                        f"port {port_name!r}, but its ARXML enum literal set "
                        f"could not be resolved from the canonical graph",
                    )
                )
                continue
            if literal not in literals:
                findings.append(
                    Finding(
                        "enum-membership",
                        f"behavior.yaml transition {tid!r} guard: "
                        f"{port_name!r} literal {literal!r} is not a member "
                        f"of its real ARXML enum literal set {literals} "
                        f"(guard text: {guard.strip()!r})",
                    )
                )

    return findings


def check_behavior_semantics_enum_literals(
    semantics_doc: dict,
    graph: CanonicalGraph,
) -> list[Finding]:
    """Every literal value in behavior_semantics.yaml's ``oper_mod.literals``
    keys, ``state_outputs``, and ``fault_recovery.outputs`` must be a real
    member of the corresponding port's ARXML enum literal set."""
    findings: list[Finding] = []

    oper_mod_literals = enum_literals_for_port(graph, "OperMod")
    oper_mod_keys = (semantics_doc.get("oper_mod") or {}).get("literals") or {}
    if oper_mod_literals is not None:
        for key in oper_mod_keys:
            if key not in oper_mod_literals:
                findings.append(
                    Finding(
                        "enum-membership",
                        f"behavior_semantics.yaml oper_mod.literals key "
                        f"{key!r} is not a member of the real ARXML "
                        f"OperModSt1 enum literal set {oper_mod_literals} "
                        f"(port OperMod)",
                    )
                )

    literal_cache = {p: enum_literals_for_port(graph, p) for p in _OUTPUT_ENUM_PORTS}

    state_outputs = semantics_doc.get("state_outputs") or {}
    for state_name, outputs in state_outputs.items():
        if not isinstance(outputs, dict):
            continue
        for field_name, value in outputs.items():
            literals = literal_cache.get(field_name)
            if literals is not None and value not in literals:
                findings.append(
                    Finding(
                        "enum-membership",
                        f"behavior_semantics.yaml state_outputs.{state_name}."
                        f"{field_name} = {value!r} is not a member of the "
                        f"real ARXML enum literal set {literals} for port "
                        f"{field_name!r}",
                    )
                )

    fault_outputs = (semantics_doc.get("fault_recovery") or {}).get("outputs") or {}
    for field_name, value in fault_outputs.items():
        literals = literal_cache.get(field_name)
        if literals is not None and value not in literals:
            findings.append(
                Finding(
                    "enum-membership",
                    f"behavior_semantics.yaml fault_recovery.outputs."
                    f"{field_name} = {value!r} is not a member of the real "
                    f"ARXML enum literal set {literals} for port "
                    f"{field_name!r}",
                )
            )

    return findings


def check_test_vectors_enum_literals(
    test_vectors_doc: dict,
    graph: CanonicalGraph,
) -> list[Finding]:
    """Every per-tick ``inputs``/``outputs`` value in test_vectors.yaml must
    be a real member of its port's ARXML enum literal set."""
    findings: list[Finding] = []
    literal_cache = {
        p: enum_literals_for_port(graph, p)
        for p in {*_VECTOR_INPUT_ENUM_PORTS, *_VECTOR_OUTPUT_ENUM_PORTS}
    }

    for vector in test_vectors_doc.get("vectors") or []:
        vid = vector.get("id", "<unnamed>")
        for tick in vector.get("ticks") or []:
            tick_num = tick.get("tick")

            for field_name, value in (tick.get("inputs") or {}).items():
                literals = literal_cache.get(field_name)
                if literals is not None and value not in literals:
                    findings.append(
                        Finding(
                            "enum-membership",
                            f"test_vectors.yaml vector {vid!r} tick "
                            f"{tick_num}: input {field_name}={value!r} is "
                            f"not a member of its real ARXML enum literal "
                            f"set {literals}",
                        )
                    )

            for field_name, value in (tick.get("outputs") or {}).items():
                literals = literal_cache.get(field_name)
                if literals is not None and value not in literals:
                    findings.append(
                        Finding(
                            "enum-membership",
                            f"test_vectors.yaml vector {vid!r} tick "
                            f"{tick_num}: output {field_name}={value!r} is "
                            f"not a member of its real ARXML enum literal "
                            f"set {literals}",
                        )
                    )

    return findings


# --------------------------------------------------------------------------
# Aggregate entrypoint
# --------------------------------------------------------------------------


def analyze(reference_path: Path | str = DEFAULT_REFERENCE_PATH) -> ResolverResult:
    """Run this module's own checks over the registry loaded from
    ``reference_path``: the test_vectors.yaml requirement-ref check (the one
    dangling-ref class no other harness module exposes) plus all three
    ARXML-derived enum-membership checks.

    Deliberately does NOT re-invoke :func:`tools.harness.trace.analyze` or
    :func:`check_contracts_cross_check` here: ``validate.py``'s own ``trace``
    and ``contracts`` CheckResults already run those exact checks over the
    same tree (via ``trace_module.analyze`` and this module's
    ``check_contracts_cross_check`` respectively) -- calling them again from
    inside this function would recompute and re-report the same findings
    under a third name, which is exactly the duplicate-logic pattern a
    round-2 code review flagged (it had already caused one real regression:
    this module's own ``_GUARD_ENUM_PORTS``/``_VECTOR_INPUT_ENUM_PORTS``
    tuples silently drifting out of sync with a port rename). Callers that
    want the full req/arch/behavior/impl-symbol/test-vector dangling-ref +
    completeness picture should call :func:`tools.harness.trace.analyze`
    directly, as ``validate.py``'s ``trace`` check already does."""
    reference_path = Path(reference_path)
    registry = load_registry(reference_path)

    requirement_ids = {
        r["id"] for r in (registry.requirements.get("requirements") or []) if r.get("id")
    }

    dangling: list[Finding] = list(
        check_vectors_requirement_refs(registry.test_vectors, requirement_ids)
    )

    enum_membership: list[Finding] = []
    enum_membership.extend(check_behavior_guard_enum_literals(registry.behavior, registry.graph))
    enum_membership.extend(
        check_behavior_semantics_enum_literals(registry.behavior_semantics, registry.graph)
    )
    enum_membership.extend(check_test_vectors_enum_literals(registry.test_vectors, registry.graph))

    return ResolverResult(dangling=dangling, enum_membership=enum_membership)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _cli(argv: list[str]) -> int:
    reference_path = Path(argv[0]) if argv else DEFAULT_REFERENCE_PATH
    require_derived_subset(reference_path)
    result = analyze(reference_path)
    for f in result.findings:
        print(str(f))
    if result.ok:
        print("[PASS] resolver: 0 dangling-ref findings, 0 enum-membership findings")
    else:
        print(
            f"[FAIL] resolver: {len(result.dangling)} dangling-ref finding(s), "
            f"{len(result.enum_membership)} enum-membership finding(s)"
        )
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
