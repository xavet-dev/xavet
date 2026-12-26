"""Behavior state-machine analysis.

Loads ``reference/epb/canonical/behavior.yaml`` +
``reference/epb/canonical/behavior_semantics.yaml`` (already structurally
validated against their schemas by :mod:`tools.harness.schema` -- this module
does not repeat that check) and performs six semantic analyses, none
of which JSON-Schema can express:

* **reachability** -- every declared state must be reachable from
  ``initial_state`` via the declared transitions.
* **determinism** -- no state may have two outgoing transitions in the same
  guard ``category`` (``auto-apply`` / ``manual-request`` / ``transient``),
  because the ``guard_priority`` table only orders *categories*, not
  individual transitions within one category; two same-category siblings
  from the same state would be an ambiguity the priority table cannot
  resolve.
* **guard-totality** -- the ``guard_priority`` table must be exactly the 3
  required categories in fault > auto-apply > manual-request order; every
  transition's ``category`` must resolve to one of the 4 known categories
  and, for the priority categories it actually uses, must appear in the
  table; and every one of the 12 ``OperModSt1`` literals must be classified
  in ``oper_mod.literals`` (an unclassified literal would leave the
  ``auto-apply`` guard undefined for that input value).
* **fault-freeze invariant** -- per behavior.yaml's header comment, fault is no longer modeled as
  its own transition category/edge (the pre-remediation ``fault_from_*`` transitions targeting a
  single fail-locked state are retired). Instead, fault is a cross-cutting
  inhibitor: no transition may declare ``category: fault``, and every
  declared transition's guard must textually require
  ``EpbActrDiagRaw == Nominal``. Given ``EpbActrDiagRaw`` is a binary
  abstraction ({Nominal, Fault}), this guarantees every guard is false
  whenever ``EpbActrDiagRaw == Fault``, so the tick model's universal
  "no transition fires -> hold state, freeze ticks_in_state" fallback is
  the total, sole freeze behavior for every state, with no separate
  fault-transition bookkeeping required.
* **id-uniqueness** -- ``states``, ``transitions``, and
  ``policy_elements`` (e.g. ``fault_freeze``) are three separate id
  namespaces that other canonical layers (contracts.yaml ``behavior_ref``,
  traceability.yaml ``behavior_element``) may all resolve against
  interchangeably. No id may appear in more than one of these three lists --
  a collision would make a `behavior_ref`/`behavior_element` pointing at
  that id ambiguous about which kind of behavior element it names.
* **deprecated-fields** -- `fault_recovery.target_state` was removed entirely (not set to null);
  because the schema's `fault_recovery` object deliberately allows additional properties, this check
  is the one mechanism that would catch a schema-valid PR re-adding it.

This module deliberately does **not** attempt to parse or evaluate the
free-text ``guard`` expression strings as boolean formulas -- those are
human-readable pseudocode, not a formal guard language (see
``behavior.schema.json``, ``guard`` is just a non-empty string). The
mechanical checks instead operate on the structured metadata (``category``,
``guard_priority``, ``oper_mod.literals``) and, for the fault-freeze
invariant specifically, a textual substring check on ``guard`` (the one
guard-content check this module makes, because Resolution 2 is precisely
about what every guard must textually require) that this canonical layer
commits to as its load-bearing disambiguation facts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tools.harness.trace import Finding

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"

#: The 3 categories that make up the required, total, ordered guard-priority
#: table (highest to lowest). This table shape is schema-mandated
#: (behavior_semantics.schema.json's `guard_priority` is fixed at exactly
#: these 3 names) and is unchanged by the Resolution-2 rework below --
#: "fault" remains a legal category *name* for this table even though (see
#: below) no transition in behavior.yaml is permitted to use it any more.
PRIORITY_CATEGORIES = ("fault", "auto-apply", "manual-request")

#: `transient` is a 4th, valid transition category -- timer/condition-driven
#: state completion -- that is not itself part of the 3-tier priority table.
#: `fault` remains in this known-categories set structurally (a transition
#: declaring it is recognized, not silently ignored as "unknown"), but
#: because fault freezes the state, no transition in the committed behavior.yaml may actually use
#: category "fault" any more -- fault is now a cross-cutting inhibitor
#: embedded in every other transition's guard, not a transition-edge
#: category of its own. See `check_fault_freeze_invariant` below, which
#: fails the build if a "fault"-category transition reappears, and
#: behavior_semantics.yaml `guard_priority_notes`.
KNOWN_CATEGORIES = PRIORITY_CATEGORIES + ("transient",)

#: The full, fixed 12-literal OperModSt1 enum (extracted subset -- see
#: reference/epb/arch/Epb_ConfigI.arxml and
#: reference/epb/schema/behavior_semantics.schema.json's `oper_mod.literals`
#: `propertyNames.enum`). Every one of these must be classified for the
#: guard-totality check to pass.
OPER_MOD_ST1_LITERALS = (
    "PrepIdle",
    "Idle",
    "PrepIdn",
    "IdAprvd",
    "AcsyPost",
    "Acsy",
    "IgnOnPost",
    "IgnOn",
    "EngRunng",
    "CrkPre",
    "Crk",
    "Invld",
)


@dataclass
class AnalysisResult:
    reachability: list[Finding] = field(default_factory=list)
    determinism: list[Finding] = field(default_factory=list)
    totality: list[Finding] = field(default_factory=list)
    fault_freeze: list[Finding] = field(default_factory=list)
    id_uniqueness: list[Finding] = field(default_factory=list)
    deprecated_fields: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.reachability
            or self.determinism
            or self.totality
            or self.fault_freeze
            or self.id_uniqueness
            or self.deprecated_fields
        )

    @property
    def findings(self) -> list[Finding]:
        return [
            *self.reachability,
            *self.determinism,
            *self.totality,
            *self.fault_freeze,
            *self.id_uniqueness,
            *self.deprecated_fields,
        ]


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def load_behavior(reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "behavior.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_behavior_semantics(reference_path: Path = DEFAULT_REFERENCE_PATH) -> dict:
    path = Path(reference_path) / "canonical" / "behavior_semantics.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# --------------------------------------------------------------------------
# Reachability
# --------------------------------------------------------------------------


def check_reachability(behavior: dict) -> list[Finding]:
    """Every declared state must be reachable from ``initial_state`` via the
    declared transitions (BFS over the transition graph)."""
    states = list(behavior.get("states") or [])
    initial = behavior.get("initial_state")
    transitions = behavior.get("transitions") or []

    findings: list[Finding] = []
    if initial not in states:
        findings.append(
            Finding("reachability", f"initial_state {initial!r} is not in declared states {states}")
        )
        return findings

    adjacency: dict[str, list[str]] = {s: [] for s in states}
    for t in transitions:
        src, dst = t.get("from"), t.get("to")
        if src in adjacency:
            adjacency[src].append(dst)

    seen = {initial}
    frontier: list[Any] = [initial]
    while frontier:
        nxt: list[str] = []
        for s in frontier:
            for d in adjacency.get(s, []):
                if d not in seen:
                    seen.add(d)
                    nxt.append(d)
        frontier = nxt

    for s in states:
        if s not in seen:
            findings.append(
                Finding(
                    "reachability", f"state {s!r} is not reachable from initial_state {initial!r}"
                )
            )
    return findings


# --------------------------------------------------------------------------
# Determinism
# --------------------------------------------------------------------------


def check_determinism(behavior: dict) -> list[Finding]:
    """No state may have two outgoing transitions that share the same
    guard ``category`` -- the priority table only orders categories, so two
    same-category siblings from one state are an unresolvable ambiguity."""
    transitions = behavior.get("transitions") or []
    by_state: dict[str, dict[str, list[str]]] = {}
    for t in transitions:
        src = t.get("from")
        category = t.get("category")
        tid = t.get("id", "<unnamed>")
        by_state.setdefault(src, {}).setdefault(category, []).append(tid)

    findings: list[Finding] = []
    for state, by_category in by_state.items():
        for category, ids in by_category.items():
            if len(ids) > 1:
                findings.append(
                    Finding(
                        "determinism",
                        f"state {state!r} has {len(ids)} transitions in category "
                        f"{category!r} ({ids}) -- the priority table cannot "
                        f"disambiguate two transitions in the same category",
                    )
                )
    return findings


# --------------------------------------------------------------------------
# Guard-totality
# --------------------------------------------------------------------------


def check_guard_totality(behavior: dict, semantics: dict) -> list[Finding]:
    """The guard-priority table must be a total, 3-entry, correctly-ordered
    permutation of the 3 priority categories; every transition's category
    must be known and (for the 3 priority tiers) present in the table; and
    every OperModSt1 literal must be classified in ``oper_mod.literals``."""
    findings: list[Finding] = []

    priority = list(semantics.get("guard_priority") or [])
    if priority != list(PRIORITY_CATEGORIES):
        findings.append(
            Finding(
                "guard-totality",
                f"guard_priority must be exactly {list(PRIORITY_CATEGORIES)} "
                f"in that order, found {priority}",
            )
        )

    transitions = behavior.get("transitions") or []
    for t in transitions:
        category = t.get("category")
        tid = t.get("id", "<unnamed>")
        if category not in KNOWN_CATEGORIES:
            findings.append(
                Finding(
                    "guard-totality",
                    f"transition {tid!r} has unknown category {category!r} "
                    f"(known: {KNOWN_CATEGORIES})",
                )
            )
        elif category in PRIORITY_CATEGORIES and category not in priority:
            findings.append(
                Finding(
                    "guard-totality",
                    f"transition {tid!r} uses category {category!r}, which is "
                    f"not present in guard_priority {priority} -- this "
                    f"priority tier is undefined, leaving this transition's "
                    f"precedence unresolved for any input combination where "
                    f"it competes with another category",
                )
            )

    oper_mod = (semantics.get("oper_mod") or {}).get("literals") or {}
    missing_literals = [lit for lit in OPER_MOD_ST1_LITERALS if lit not in oper_mod]
    if missing_literals:
        findings.append(
            Finding(
                "guard-totality",
                f"oper_mod.literals does not classify OperModSt1 literal(s) "
                f"{missing_literals} -- the auto-apply guard's truth value is "
                f"undefined for these input values",
            )
        )

    return findings


# --------------------------------------------------------------------------
# Fault-freeze invariant (Resolution 2)
# --------------------------------------------------------------------------

#: The exact guard substring every non-fault transition must contain so that
#: EpbActrDiagRaw == Fault is guaranteed to make every transition's guard
#: false (see behavior.yaml's header comment and behavior_semantics.yaml
#: `tick_model`).
REQUIRED_FAULT_INHIBITOR_CLAUSE = "EpbActrDiagRaw == Nominal"


def check_fault_freeze_invariant(behavior: dict) -> list[Finding]:
    """Resolution 2 (freeze-on-fault): fault must NOT be modeled as its own
    transition category/edge in v1 -- it must instead be a cross-cutting
    inhibitor embedded in every other transition's guard. This check
    verifies, mechanically:

    (a) no transition declares ``category: fault`` (that category is
        retired as a transition-edge category in v1 -- freezing is achieved
        by the tick model's universal hold-fallback, not by a dedicated
        transition target);
    (b) every declared transition's ``guard`` textually contains
        ``"EpbActrDiagRaw == Nominal"``, which -- given EpbActrDiagRaw is a
        binary abstraction ({Nominal, Fault}) -- guarantees the guard is
        false whenever EpbActrDiagRaw == Fault, so no transition can ever
        fire during a fault, from any state.

    Both are genuine, checkable facts about the committed YAML, not merely
    narrative claims: a future edit that reintroduces a `fault_from_*`-style
    transition, or that drops the inhibitor clause from some transition's
    guard (e.g. a newly-added transition that forgets it), would silently
    reintroduce the pre-remediation "any fault forces/claims a state"
    defect this check exists to catch.
    """
    findings: list[Finding] = []
    transitions = behavior.get("transitions") or []
    for t in transitions:
        tid = t.get("id", "<unnamed>")
        category = t.get("category")
        guard = t.get("guard") or ""

        if category == "fault":
            findings.append(
                Finding(
                    "fault-freeze",
                    f"transition {tid!r} declares category 'fault' -- "
                    f"Resolution 2 retires 'fault' as a transition-edge "
                    f"category in v1; fault must be expressed as an "
                    f"inhibitor (the required "
                    f"{REQUIRED_FAULT_INHIBITOR_CLAUSE!r} guard clause) on "
                    f"every other transition instead, not as its own "
                    f"transition",
                )
            )

        if REQUIRED_FAULT_INHIBITOR_CLAUSE not in guard:
            findings.append(
                Finding(
                    "fault-freeze",
                    f"transition {tid!r} guard does not contain the "
                    f"required {REQUIRED_FAULT_INHIBITOR_CLAUSE!r} clause -- "
                    f"without it, this transition could fire while "
                    f"EpbActrDiagRaw == Fault, violating the freeze-on-fault "
                    f"invariant (Resolution 2); guard was: {guard.strip()!r}",
                )
            )

    return findings


# --------------------------------------------------------------------------
# Id-uniqueness across states/transitions/policy_elements (Correction 2)
# --------------------------------------------------------------------------

#: The three id namespaces that must be collision-free with each other.
#: ``states`` are plain string literals (see behavior.schema.json's
#: ``state`` enum); ``transitions`` and ``policy_elements`` are objects with
#: an ``id`` field.
ID_NAMESPACES = ("states", "transitions", "policy_elements")


def check_id_uniqueness(behavior: dict) -> list[Finding]:
    """``states``, ``transitions``, and ``policy_elements`` are three separate id
    namespaces that other canonical layers (contracts.yaml ``behavior_ref``,
    traceability.yaml ``behavior_element``) may resolve against
    interchangeably -- so no id may appear more than once across the three
    lists combined.

    Note this ALSO (by construction, not merely incidentally) catches two
    entries sharing an id WITHIN the same single list -- e.g. two
    transitions both using id ``"foo"`` -- because every occurrence of an
    id is appended to that id's namespace list without deduplicating, so a
    same-list duplicate shows up as e.g. ``["transitions", "transitions"]``
    (length > 1) exactly like a cross-namespace collision does. This
    matters because neither ``behavior.schema.json`` nor any other check
    enforces uniqueness of ``transitions[].id`` on its own (the schema's
    ``uniqueItems`` is only declared on ``states`` and ``policy_elements``,
    and even there it compares whole-item equality, not a derived id key)
    -- so this function is the ONLY structural guard against a duplicate
    transition id anywhere in the pipeline. See
    ``tools/harness/tests/test_behavior.py``'s
    ``test_duplicate_transition_id_within_transitions_is_detected`` for a
    regression test pinning this down explicitly."""
    findings: list[Finding] = []

    occurrences: dict[str, list[str]] = {}
    for namespace in ID_NAMESPACES:
        for entry in behavior.get(namespace) or []:
            # ``states`` are bare strings; the other two namespaces hold objects with an ``id``.
            id_ = entry if namespace == "states" else entry.get("id")
            if id_ is not None:
                occurrences.setdefault(id_, []).append(namespace)

    for id_, namespaces in occurrences.items():
        if len(namespaces) > 1:
            if len(set(namespaces)) == 1:
                detail = (
                    f"id {id_!r} is used by {len(namespaces)} separate entries "
                    f"within the same {namespaces[0]!r} list -- ids must be "
                    f"unique within a list as well as across states/"
                    f"transitions/policy_elements, since behavior_ref/"
                    f"behavior_element consumers resolve against them "
                    f"interchangeably and an ambiguous id cannot be resolved"
                )
            else:
                detail = (
                    f"id {id_!r} appears in more than one behavior-element "
                    f"namespace: {namespaces} -- states/transitions/"
                    f"policy_elements ids must be unique across all three "
                    f"lists combined, since behavior_ref/behavior_element "
                    f"consumers resolve against them interchangeably"
                )
            findings.append(Finding("id-uniqueness", detail))

    return findings


# --------------------------------------------------------------------------
# Deprecated-field regression guard
# --------------------------------------------------------------------------

#: Fields that were deliberately removed from `fault_recovery` and must never
#: reappear there. `target_state` preserved the retired "fail-locked to
#: Appld" concept as a structural field, contradicting the actual freeze
#: policy declared in `fault_recovery.policy`; it must be absent, not set
#: to null.
DEPRECATED_FAULT_RECOVERY_FIELDS = ("target_state",)


def check_no_deprecated_fields(semantics: dict) -> list[Finding]:
    """`fault_recovery.target_state` was removed entirely, but
    `behavior_semantics.schema.json`'s `fault_recovery` object deliberately
    keeps `additionalProperties: true` (so authors can extend it -- e.g. the
    `policy` sub-key) -- so the schema alone would silently ACCEPT a schema-valid PR that re-adds
    `target_state`. This check closes that gap: it fails the build if any deprecated
    `fault_recovery` field reappears, independent of (and in addition to)
    any single test that merely asserts the currently-committed file lacks
    it."""
    findings: list[Finding] = []
    fault_recovery = semantics.get("fault_recovery") or {}
    for field_name in DEPRECATED_FAULT_RECOVERY_FIELDS:
        if field_name in fault_recovery:
            findings.append(
                Finding(
                    "deprecated-fields",
                    f"fault_recovery.{field_name!r} has reappeared -- "
                    f"REMEDIATION_SPEC_2026-07-19.md Correction 1 requires "
                    f"it be removed entirely (not merely set to null); "
                    f"the whole fault_recovery block (outputs + policy) is "
                    f"the sole machine-readable source of fault semantics",
                )
            )
    return findings


# --------------------------------------------------------------------------
# Aggregate entrypoint
# --------------------------------------------------------------------------


def analyze(
    behavior: dict | None = None,
    semantics: dict | None = None,
    reference_path: Path = DEFAULT_REFERENCE_PATH,
) -> AnalysisResult:
    """Run all checks. Pass ``behavior``/``semantics`` explicitly to analyze
    an in-memory (e.g. seeded-defect) fixture instead of the real, committed
    files."""
    if behavior is None:
        behavior = load_behavior(reference_path)
    if semantics is None:
        semantics = load_behavior_semantics(reference_path)

    return AnalysisResult(
        reachability=check_reachability(behavior),
        determinism=check_determinism(behavior),
        totality=check_guard_totality(behavior, semantics),
        fault_freeze=check_fault_freeze_invariant(behavior),
        id_uniqueness=check_id_uniqueness(behavior),
        deprecated_fields=check_no_deprecated_fields(semantics),
    )
