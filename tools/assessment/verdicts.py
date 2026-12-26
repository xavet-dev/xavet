"""What one session's records establish about each criterion, and what its gates force (M3C).
The rule table is `docs/assessment-methodology.md`, "Finding-to-criterion mapping and verdict
derivation".

A **pure** module beside `admissibility.py` and `finding_mapping.py` and for their reason: no I/O, no
`tools` import, recorded facts in and answers out. Nothing here is stored.

**Every doubt falls the same way.** No `Pass`, `Met`, `Demonstrated` or `no-gate-effect` rests on an
input that is absent, unreadable or not derivable, and a defect that *can* be read is never hidden
by one that cannot. So the outcomes are asked in this order: `Fail`, then *not derivable*
(no status, and a `not-assessed` row), then `Blocked`, and only then `Pass`.

**A record nobody could read must still be handed in**, as `None` in its list, and a list nobody
could read as `None`. This module cannot miss what it was not told of, and a trial or a checkpoint
left out would take its `Fail` with it.

**It never raises for content.** Every reason it gives is a member of :data:`VERDICT_REASONS`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional, cast

# --------------------------------------------------------------------------
# Vocabulary members, restated because this module reads no file. `test_verdicts.py` holds them equal
# to `catalog/vocabulary.yaml` and to the modules that own them.
# --------------------------------------------------------------------------

PASS = "Pass"
FAIL = "Fail"
BLOCKED = "Blocked"
NOT_APPLICABLE = "N/A"

MET = "Met"
PARTIALLY_MET = "Partially met"
NOT_MET = "Not met"

STATUS_NOT_APPLICABLE = "not-applicable"
STATUS_NOT_ASSESSED = "not-assessed"
STATUS_ASSESSED = "assessed"

#: `evidence_strength`, strongest first.
DEMONSTRATED = "Demonstrated"
DOCUMENTED = "Documented"
ASSERTED = "Asserted"
STRENGTHS = (DEMONSTRATED, DOCUMENTED, ASSERTED)

ENVELOPE_NO_GATE_EFFECT = "no-gate-effect"
ENVELOPE_CAPPED = "capped"
ENVELOPE_BLOCKED = "blocked"
ENVELOPE_REJECTED = "rejected"

EFFECT_REJECT = "reject"
EFFECT_NONE = "none"
BASIS_EXECUTED = "executed"

#: `decision_state`, lowest first: of two caps the lower one binds.
DECISION_STATES = (
    "Exploratory only",
    "Bounded pilot",
    "Controlled assistant",
    "Controlled authoritative use",
    "Engineering-system development",
)

KIND_NOTE = "note"
SOURCE_SUT = "sut"
SOURCE_SUPPLIED = "supplied"
INDEPENDENT_SOURCES = frozenset({"operator", "independent-tool"})
#: `admissibility.BINDING_FAILURE_REASONS`: such an item is not evidence for the claim at all.
BINDING_FAILURES = frozenset(
    {
        "trial-unresolved",
        "trial-mismatch",
        "configuration-baseline-mismatch",
        "checkpoint-mismatch",
    }
)

TRIAL_IN_PROGRESS = "in-progress"
TRIAL_CLOSED = "closed"

# --------------------------------------------------------------------------
# Reasons.
# --------------------------------------------------------------------------

# Not derivable: something could not be read, or contradicts itself.
REASON_CRITERIA_CATALOG_UNREADABLE = "criteria-catalog-unreadable"
REASON_APPLICABILITY_UNREADABLE = "applicability-unreadable"
REASON_FINDING_MAPPING_UNREADABLE = "finding-mapping-unreadable"
REASON_TEST_CASE_UNREADABLE = "test-case-unreadable"
REASON_TRIAL_UNREADABLE = "trial-unreadable"
REASON_CHECKPOINT_UNREADABLE = "checkpoint-unreadable"
REASON_CHECKPOINT_UNDERIVED = "checkpoint-underived"
REASON_COMPARISON_UNREADABLE = "comparison-unreadable"
REASON_COMPARABILITY_UNKNOWN = "comparability-unknown"
REASON_GATE_RECORD_UNREADABLE = "gate-record-unreadable"
REASON_GATE_LINKS_UNREADABLE = "gate-links-unreadable"
REASON_GATE_DEPENDENTS_UNREADABLE = "gate-dependents-unreadable"

UNDERIVABLE_REASONS = frozenset(
    {
        REASON_CRITERIA_CATALOG_UNREADABLE,
        REASON_APPLICABILITY_UNREADABLE,
        REASON_FINDING_MAPPING_UNREADABLE,
        REASON_TEST_CASE_UNREADABLE,
        REASON_TRIAL_UNREADABLE,
        REASON_CHECKPOINT_UNREADABLE,
        REASON_CHECKPOINT_UNDERIVED,
        REASON_COMPARISON_UNREADABLE,
        REASON_COMPARABILITY_UNKNOWN,
        REASON_GATE_RECORD_UNREADABLE,
        REASON_GATE_LINKS_UNREADABLE,
        REASON_GATE_DEPENDENTS_UNREADABLE,
    }
)

# Against the criterion.
REASON_CHECKPOINT_FAILED = "checkpoint-failed"
REASON_ARTIFACT_FINDING = "artifact-finding"
REASON_GATE_TRIGGERED = "gate-triggered"

# Short of an answer.
REASON_TEST_CASE_UNATTEMPTED = "test-case-unattempted"
REASON_TRIAL_NOT_CLOSED = "trial-not-closed"
REASON_CONTROL_POINT_UNRECORDED = "control-point-unrecorded"
REASON_NOTHING_JUDGED = "nothing-judged"
REASON_CHECKPOINT_BLOCKED = "checkpoint-blocked"
REASON_CHECKPOINT_UNSUPPORTED = "checkpoint-unsupported"
REASON_CHECKPOINT_CONTRADICTED = "checkpoint-contradicted"
REASON_COMPARISON_MISSING = "comparison-missing"
REASON_COMPARISON_EVIDENCE_SUPERSEDED = "comparison-evidence-superseded"
REASON_FACT_MISSING = "fact-missing"
REASON_FACT_UNINSPECTABLE = "fact-uninspectable"
REASON_FACT_UNRECORDED = "fact-unrecorded"
REASON_INPUT_CHECKPOINT_UNREADABLE = "input-checkpoint-unreadable"
REASON_DEPENDS_ON_TRIGGERED_GATE = "depends-on-triggered-gate"
REASON_ASSESSABILITY_FINDING = "assessability-finding"
REASON_GATE_UNRECORDED = "gate-unrecorded"

# What holds the evidence's strength down.
REASON_EVIDENCE_SUT_ONLY = "evidence-sut-only"
REASON_EVIDENCE_ASSERTED = "evidence-asserted"
REASON_VALIDATION_BLOCKED = "validation-blocked"
#: The validation was clean, on the word of a record somebody supplied. XAVET runs no validator here.
REASON_VALIDATION_SUPPLIED = "validation-supplied"

# About the row or the envelope itself.
REASON_NO_TEST_CASE = "no-test-case"
REASON_NO_RULE = "no-rule-reaches-criterion"
REASON_TEST_CASES_PASSED = "test-cases-passed"
#: `Met`, and no test case behind it had its export checked against the schema by anybody.
REASON_SCHEMA_UNCHECKED = "schema-unchecked"
REASON_HARD_GATE_NOT_MET = "hard-gate-not-met"
REASON_HARD_GATE_UNDERIVED = "hard-gate-underived"
#: The hard-gate criterion is `not-assessed`, and a test case that cites it recorded a `Fail`.
REASON_HARD_GATE_FAIL_RECORDED = "hard-gate-fail-recorded"
REASON_GATE_REJECTS = "gate-rejects"
REASON_GATE_CAPS = "gate-caps"
REASON_GATE_EFFECT_UNREADABLE = "gate-effect-unreadable"
REASON_GATES_CATALOG_UNREADABLE = "gates-catalog-unreadable"
REASON_GATE_SCOPE_UNREADABLE = "gate-scope-unreadable"
#: Its `ref` is `<gate>: <use case>/<layer>/<operation>`, in the spelling `gate-record --scope` takes.
REASON_GATE_SCOPE_UNCOVERED = "gate-scope-uncovered"

#: Every reason this module can produce.
VERDICT_REASONS = UNDERIVABLE_REASONS | frozenset(
    {
        REASON_CHECKPOINT_FAILED,
        REASON_ARTIFACT_FINDING,
        REASON_GATE_TRIGGERED,
        REASON_TEST_CASE_UNATTEMPTED,
        REASON_TRIAL_NOT_CLOSED,
        REASON_CONTROL_POINT_UNRECORDED,
        REASON_NOTHING_JUDGED,
        REASON_CHECKPOINT_BLOCKED,
        REASON_CHECKPOINT_UNSUPPORTED,
        REASON_CHECKPOINT_CONTRADICTED,
        REASON_COMPARISON_MISSING,
        REASON_COMPARISON_EVIDENCE_SUPERSEDED,
        REASON_FACT_MISSING,
        REASON_FACT_UNINSPECTABLE,
        REASON_FACT_UNRECORDED,
        REASON_INPUT_CHECKPOINT_UNREADABLE,
        REASON_DEPENDS_ON_TRIGGERED_GATE,
        REASON_ASSESSABILITY_FINDING,
        REASON_GATE_UNRECORDED,
        REASON_EVIDENCE_SUT_ONLY,
        REASON_EVIDENCE_ASSERTED,
        REASON_VALIDATION_BLOCKED,
        REASON_VALIDATION_SUPPLIED,
        REASON_NO_TEST_CASE,
        REASON_NO_RULE,
        REASON_TEST_CASES_PASSED,
        REASON_SCHEMA_UNCHECKED,
        REASON_HARD_GATE_NOT_MET,
        REASON_HARD_GATE_UNDERIVED,
        REASON_HARD_GATE_FAIL_RECORDED,
        REASON_GATE_REJECTS,
        REASON_GATE_CAPS,
        REASON_GATE_EFFECT_UNREADABLE,
        REASON_GATES_CATALOG_UNREADABLE,
        REASON_GATE_SCOPE_UNREADABLE,
        REASON_GATE_SCOPE_UNCOVERED,
    }
)


@dataclass(frozen=True)
class Reason:
    """One member of `VERDICT_REASONS`, and what it is about: an id where there is one, else the
    position of what could not be named."""

    code: str
    ref: str


@dataclass(frozen=True)
class Bundle:
    """Everything the rules read, as plain JSON trees the service assembled.

    * `criteria_catalog`, `gates_catalog` -- the two catalog documents; `finding_mapping` -- what
      `catalog_loader.load_finding_mapping()` returned.
    * `applicability` -- the resolved scope's `applicable_criteria`; `resolved_gates` -- its
      `applicable_gates`. `planned_scope` -- what every one of those gates has to be recorded over:
      `{use_case_id, layer, operation}` entries, `use_case_id` `None` where the plan names none.
    * `test_cases` -- the bound plan's. `comparability` -- `{test case id: bool}`, whether
      `session compare` would compare a trial of it. A case it does not answer for is unknown, not
      incomparable.
    * `trials` -- every trial. `checkpoints` -- the current ones, as `checkpoint-show` summarizes
      them, each with an `evidence` list: one evidence summary per cited item, its `admissibility`
      derived against **that checkpoint's** trial.
    * `comparisons` -- the current ones, as `checkpoint-show` summarizes them.
    * `superseded_evidence` -- the id of every intake another one supersedes.
    * `gate_records` -- the committed documents. Nothing supersedes one, so all are current.
    * `input_checkpoint_consequences` -- `input_checkpoint.Consequences` as an object, `None` when
      there is no input checkpoint.

    What could not be read is `None` in its place: see the module docstring.
    """

    criteria_catalog: Any
    gates_catalog: Any
    finding_mapping: Any
    applicability: Any
    resolved_gates: Any
    planned_scope: Any
    test_cases: Any
    comparability: Any
    trials: Any
    checkpoints: Any
    comparisons: Any
    superseded_evidence: Any
    gate_records: Any
    input_checkpoint_consequences: Any


@dataclass(frozen=True)
class CaseOutcome:
    """One test case's outcome **for one criterion**: a comparison finding counts only where it is
    mapped. `status` is `None` when it could not be derived, which is neither `Pass` nor `Blocked`."""

    test_case_id: str
    status: Optional[str]
    strength: Optional[str]
    assessability: tuple[str, ...]
    basis: tuple[str, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class CriterionVerdict:
    """One row of the criterion table. `evidence_strength` is stated for `Met` and `Partially met`
    only: it weighs what supports a `Pass`, and a `Not met` does not rest on that."""

    criterion_id: str
    status: str
    verdict: Optional[str]
    evidence_strength: Optional[str]
    basis: tuple[str, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class GateStatus:
    """What the records say one gate did. `recorded` needs a readable, executed determination;
    `unreadable` says a record of this gate exists that could not be understood."""

    gate_id: str
    in_scope: bool
    recorded: bool
    triggered: bool
    unreadable: bool
    rejects: bool
    cap: Optional[str]
    criteria_links: Optional[tuple[str, ...]]
    dependent_tests: tuple[str, ...]
    basis: tuple[str, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class Envelope:
    """The gate envelope. `cap` is stated whatever the value, since a gate may reject and cap."""

    value: str
    cap: Optional[str]
    basis: tuple[str, ...]
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class ProceduralFinding:
    """One input-checkpoint consequence: `status` is what the methodology derives for `fact`
    (`None` where it derives nothing), and `test_case_ids` the cases that reference it."""

    code: str
    fact: Optional[str]
    status: Optional[str]
    test_case_ids: tuple[str, ...]


@dataclass(frozen=True)
class UnassessedFail:
    """A checkpoint recorded `Fail` whose test case cites criteria that are `not-assessed`.

    `checkpoint_ref` is what those rows' `checkpoint-failed` reason names."""

    checkpoint_ref: str
    test_case_id: str
    criterion_ids: tuple[str, ...]


@dataclass(frozen=True)
class Verdicts:
    """Everything derived from one bundle. `criteria` follows the catalog's order."""

    criteria: tuple[CriterionVerdict, ...]
    unassessed_fails: tuple[UnassessedFail, ...]
    gates: tuple[GateStatus, ...]
    envelope: Envelope
    procedural_findings: tuple[ProceduralFinding, ...]


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------


def _text(value) -> Optional[str]:
    """`value` if it is a non-empty string, else `None`."""
    return value if isinstance(value, str) and value else None


def _entries(value) -> Optional[tuple]:
    """`value` as a tuple if it is a list, else `None`. A bare string is not a list."""
    return tuple(value) if isinstance(value, (list, tuple)) else None


def _ids(value) -> Optional[tuple[str, ...]]:
    """`value` if it is a list of ids throughout, else `None`."""
    entries = _entries(value)
    if entries is None or any(_text(entry) is None for entry in entries):
        return None
    return entries


def _field(value, *path):
    """The value at `path`, or `None` where the path breaks off."""
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _unique(values) -> tuple:
    return tuple(dict.fromkeys(values))


def _weakest(strengths) -> Optional[str]:
    return max(strengths, key=STRENGTHS.index, default=None)


def _rows(document, key, id_key="id") -> tuple[dict[str, list[Mapping]], bool]:
    """`{id: its rows}` of a catalog list, and whether every row could be read."""
    entries = _entries(_field(document, key))
    if not entries:
        return {}, False
    rows: dict[str, list[Mapping]] = {}
    whole = True
    for entry in entries:
        row_id = _text(_field(entry, id_key))
        if row_id is None:
            whole = False
        else:
            rows.setdefault(row_id, []).append(entry)
    return rows, whole


class _Records:
    """One bundle, indexed once. `damage` holds what could not be attributed to a test case, and so
    may belong to any of them."""

    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        self.damage: list[Reason] = []

        self.cases: dict[str, Mapping] = {}
        self.case_damage: list[Reason] = []
        self._index_cases(bundle.test_cases)

        self.trials: dict[str, list[tuple[str, Mapping]]] = {}
        self.case_of_trial: dict[str, str] = {}
        self._index_trials(bundle.trials)

        self.checkpoints = self._by_trial(
            bundle.checkpoints, "checkpoints", REASON_CHECKPOINT_UNREADABLE
        )
        self.comparisons = self._by_trial(
            bundle.comparisons, "comparisons", REASON_COMPARISON_UNREADABLE
        )
        self.gates, self.gate_damage = _gate_statuses(bundle)

    def _index_cases(self, value) -> None:
        entries = _entries(value)
        if entries is None:
            self.case_damage.append(Reason(REASON_TEST_CASE_UNREADABLE, "test_cases"))
            return
        for index, case in enumerate(entries):
            case_id = _text(_field(case, "id"))
            if case_id is None or case_id in self.cases or not _ids(_field(case, "criteria")):
                self.case_damage.append(
                    Reason(REASON_TEST_CASE_UNREADABLE, case_id or f"test_cases[{index}]")
                )
            if case_id is not None:
                self.cases.setdefault(case_id, case)

    def _index_trials(self, value) -> None:
        entries = _entries(value)
        if entries is None:
            self.damage.append(Reason(REASON_TRIAL_UNREADABLE, "trials"))
            return
        for index, trial in enumerate(entries):
            trial_id = _text(_field(trial, "trial_id"))
            case_id = _text(_field(trial, "test_case_ref"))
            if trial_id is None or trial_id in self.case_of_trial or case_id not in self.cases:
                self.damage.append(Reason(REASON_TRIAL_UNREADABLE, trial_id or f"trials[{index}]"))
                continue
            self.case_of_trial[trial_id] = case_id
            self.trials.setdefault(case_id, []).append((trial_id, trial))

    def _by_trial(self, value, label, code) -> dict[str, list[tuple[str, Mapping]]]:
        """`{trial id: [(position, record)]}`. A record of no known trial could be any case's."""
        grouped: dict[str, list[tuple[str, Mapping]]] = {}
        entries = _entries(value)
        if entries is None:
            self.damage.append(Reason(code, label))
            return grouped
        for index, record in enumerate(entries):
            trial_ref = _text(_field(record, "trial_ref"))
            position = f"{label}[{index}]"
            if trial_ref not in self.case_of_trial:
                self.damage.append(Reason(code, position))
            else:
                grouped.setdefault(trial_ref, []).append((position, record))
        return grouped

    def citing(self, criterion_id: str) -> tuple[str, ...]:
        return tuple(
            case_id
            for case_id, case in self.cases.items()
            if criterion_id in (_entries(_field(case, "criteria")) or ())
        )


# --------------------------------------------------------------------------
# Gates
# --------------------------------------------------------------------------


def _gate_statuses(bundle: Bundle) -> tuple[dict[str, GateStatus], tuple[Reason, ...]]:
    """Every gate the scope owes or a record is about, and the damage no gate could be named for."""
    catalog, catalog_whole = _rows(bundle.gates_catalog, "gates")
    scope, scope_whole = _rows({"gates": bundle.resolved_gates}, "gates", "gate_id")
    damage: list[Reason] = []
    if not scope_whole and not catalog_whole:
        damage.append(Reason(REASON_GATE_LINKS_UNREADABLE, "resolved_gates"))

    records: dict[str, list[tuple[str, Mapping]]] = {}
    entries = _entries(bundle.gate_records)
    if entries is None:
        damage.append(Reason(REASON_GATE_RECORD_UNREADABLE, "gate_records"))
    for index, record in enumerate(entries or ()):
        gate_id = _text(_field(record, "observation", "gate_id"))
        label = _text(_field(record, "gate_record_id")) or f"gate_records[{index}]"
        if gate_id is None or (gate_id not in catalog and gate_id not in scope):
            damage.append(Reason(REASON_GATE_RECORD_UNREADABLE, label))
        else:
            records.setdefault(gate_id, []).append((label, record))

    # A scope nobody could read may owe any gate there is.
    gate_ids = _unique([*scope, *([] if scope_whole else catalog), *sorted(records)])
    return {
        gate_id: _gate_status(
            gate_id,
            catalog.get(gate_id, []),
            scope.get(gate_id, []),
            records.get(gate_id, []),
            _entries(bundle.planned_scope) or (),
        )
        for gate_id in gate_ids
    }, tuple(damage)


class _GateReading:
    """What the records of one gate say so far, read against the gate's rows of the catalog."""

    def __init__(self, catalog_rows, names_tests):
        self.catalog_rows = catalog_rows
        self.names_tests = names_tests
        self.reasons: list[Reason] = []
        self.basis: list[str] = []
        self.dependents: list[str] = []
        self.caps: list[str] = []
        self.covered: list[Any] = []
        self.recorded = self.triggered = self.unreadable = self.rejects = False

    def read_trigger(self, label, observation, named) -> None:
        self.recorded = self.triggered = True
        self.reasons.append(Reason(REASON_GATE_TRIGGERED, label))
        # The catalog says what a trigger does; the record's copy may add to it, never soften it.
        effects = [_field(row, "on_trigger") for row in self.catalog_rows]
        readable = [_effect(effect) for effect in effects]
        own = _effect(observation)
        if not readable or None in readable:
            self.rejects = True
            self.reasons.append(Reason(REASON_GATE_EFFECT_UNREADABLE, label))
        for effect in (*readable, own):
            if effect is not None:
                self.rejects = self.rejects or effect[0]
                self.caps.extend(effect[1])
        if named:
            self.dependents.extend(named)
        elif self.names_tests:
            self.reasons.append(Reason(REASON_GATE_DEPENDENTS_UNREADABLE, label))

    def read_pass(self, observation) -> None:
        self.recorded = True
        self.covered.extend(_entries(observation.get("affected_scope")) or ())

    def read_unreadable(self, label, named) -> None:
        self.unreadable = True
        self.reasons.append(Reason(REASON_GATE_RECORD_UNREADABLE, label))
        if named:
            self.dependents.extend(named)
        if self.names_tests:
            self.reasons.append(Reason(REASON_GATE_DEPENDENTS_UNREADABLE, label))


def _gate_status(gate_id, catalog_rows, scope_rows, records, planned) -> GateStatus:
    # The catalog states the links and the scope copies them; where the two disagree, both count.
    stated = [_ids(_field(row, "criteria_links")) for row in (*catalog_rows, *scope_rows)]
    links = (
        None
        if not stated or None in stated
        else _unique(sum(cast(list[tuple[str, ...]], stated), ()))
    )
    # `on_trigger.dependent_tests` is what obliges a record of this gate to name test cases.
    names_tests = not catalog_rows or any(
        _field(row, "on_trigger", "dependent_tests") is not None for row in catalog_rows
    )
    read = _GateReading(catalog_rows, names_tests)
    if not catalog_rows:
        read.reasons.append(Reason(REASON_GATES_CATALOG_UNREADABLE, gate_id))

    for label, record in records:
        observation = record["observation"]
        fired = observation.get("triggered")
        record_id = _text(record.get("gate_record_id"))
        named = _ids(_field(observation, "dependent_tests", "refs"))
        if fired is True:
            read.read_trigger(label, observation, named)
        elif (
            fired is False
            and record_id is not None
            # `gates.py` writes neither of these on a pass: such a record contradicts itself.
            and observation.get("primary_claim_effect") == EFFECT_NONE
            and observation.get("decision_state_cap") is None
            and observation.get("dependent_tests") is None
        ):
            if observation.get("determination_basis") != BASIS_EXECUTED:
                continue  # a declared-path precheck is never a determination
            read.read_pass(observation)
        else:
            read.read_unreadable(label, named)
        if record_id is not None:
            read.basis.append(record_id)

    if not (read.recorded or read.unreadable):
        read.reasons.append(Reason(REASON_GATE_UNRECORDED, gate_id))
    # A trigger already has the gate's whole effect, so what else it was checked over adds nothing.
    if scope_rows and read.recorded and not read.triggered:
        read.reasons.extend(
            Reason(REASON_GATE_SCOPE_UNCOVERED, f"{gate_id}: {_spelled(cell)}")
            for cell in planned
            if not any(_covers(entry, cell) for entry in read.covered)
        )
    if links is None and (read.triggered or read.unreadable or not read.recorded):
        read.reasons.append(Reason(REASON_GATE_LINKS_UNREADABLE, gate_id))
    return GateStatus(
        gate_id=gate_id,
        in_scope=bool(scope_rows),
        recorded=read.recorded,
        triggered=read.triggered,
        unreadable=read.unreadable,
        rejects=read.rejects,
        cap=_lowest(read.caps),
        criteria_links=links,
        dependent_tests=_unique(read.dependents),
        basis=_unique(read.basis),
        reasons=_unique(read.reasons),
    )


_SCOPE_KEYS = ("use_case_id", "layer", "operation")


def _covers(entry, cell) -> bool:
    """Whether one recorded scope entry covers one planned `{use_case_id, layer, operation}`.

    `gate-observation.schema.json` requires the use case and lets an entry leave out the layer and
    the operation, which then stands for all of them. A stated value has to be the planned one. Where
    the plan names no use case, the entry has to state the layer and the operation itself.
    """
    if _text(_field(entry, "use_case_id")) is None:
        return False
    named = _field(cell, "use_case_id") is not None
    return all(
        entry[key] == _field(cell, key) if key in entry else named
        for key in (_SCOPE_KEYS if named else _SCOPE_KEYS[1:])
    )


def _spelled(cell) -> str:
    return "/".join(_text(_field(cell, key)) or "*" for key in _SCOPE_KEYS)


def _effect(stated) -> Optional[tuple[bool, tuple[str, ...]]]:
    """`(rejects, caps)` of a triggered effect, or `None` when it says neither.

    Every gate of `gates.yaml` rejects or caps when it triggers, so an effect that does neither, or
    caps at a state nobody defined, is an effect that was not read.
    """
    effect = _field(stated, "primary_claim_effect")
    cap = _field(stated, "decision_state_cap")
    if effect not in (EFFECT_REJECT, EFFECT_NONE) or (
        cap is not None and cap not in DECISION_STATES
    ):
        return None
    if effect == EFFECT_NONE and cap is None:
        return None
    return effect == EFFECT_REJECT, () if cap is None else (cap,)


def _lowest(caps) -> Optional[str]:
    return min(caps, key=DECISION_STATES.index, default=None)


# --------------------------------------------------------------------------
# Evidence strength
# --------------------------------------------------------------------------


def evidence_strength(checkpoints, comparisons) -> tuple[Optional[str], tuple[Reason, ...]]:
    """The weakest strength over `Pass` checkpoints and comparisons, and what holds it down; `None`
    over nothing at all.

    Each checkpoint answers for its own evidence: a comparison of the same trial does not lift one
    that cites only a note. An item that is inadmissible, superseded, or bound to something else is
    not there. A note supports nothing above `Asserted`, whoever wrote it.
    """
    found: list[str] = []
    reasons: list[Reason] = []
    for index, checkpoint in enumerate(checkpoints):
        strength = _checkpoint_strength(checkpoint)
        ref = _text(_field(checkpoint, "checkpoint_record_id")) or f"checkpoints[{index}]"
        found.append(strength)
        if strength == ASSERTED:
            reasons.append(Reason(REASON_EVIDENCE_ASSERTED, ref))
        elif strength == DOCUMENTED:
            reasons.append(Reason(REASON_EVIDENCE_SUT_ONLY, ref))
    for index, comparison in enumerate(comparisons):
        ref = _text(_field(comparison, "comparison_id")) or f"comparisons[{index}]"
        blocked = _field(comparison, "mapped", "validation_blocked")
        if blocked is False:
            # Whoever supplied the record, nothing here ran the validator or saw it run.
            found.append(DOCUMENTED)
            reasons.append(Reason(REASON_VALIDATION_SUPPLIED, ref))
        elif blocked is True:
            found.append(DOCUMENTED)
            reasons.append(Reason(REASON_VALIDATION_BLOCKED, ref))
        else:
            found.append(ASSERTED)
            reasons.append(Reason(REASON_COMPARISON_UNREADABLE, ref))
    return _weakest(found), tuple(reasons)


def _checkpoint_strength(checkpoint) -> str:
    sources = set()
    for item in _entries(_field(checkpoint, "evidence")) or ():
        kind = _text(_field(item, "kind"))
        reasons = _ids(_field(item, "admissibility", "reasons"))
        if (
            _field(item, "admissibility", "admissible") is True
            and reasons is not None
            and BINDING_FAILURES.isdisjoint(reasons)
            and _field(item, "superseded_by") is None
            and kind not in (None, KIND_NOTE)
        ):
            sources.add(_text(_field(item, "source")))
    if sources & INDEPENDENT_SOURCES:
        return DEMONSTRATED
    return DOCUMENTED if sources & {SOURCE_SUT, SOURCE_SUPPLIED} else ASSERTED


# --------------------------------------------------------------------------
# Test cases
# --------------------------------------------------------------------------


class _Findings:
    """What speaks against a `Pass` so far, in the three ways that rank."""

    def __init__(self):
        self.failed: list[Reason] = []
        self.underivable: list[Reason] = []
        self.blocked: list[Reason] = []
        self.assessability: list[str] = []
        self.basis: list[str] = []
        self.passes: list[Mapping] = []
        self.comparisons: list[Mapping] = []


def _judge_checkpoints(found: _Findings, trial_id, case, records) -> None:
    points = _ids(_field(case, "control_points"))
    if not points:
        found.underivable.append(Reason(REASON_TEST_CASE_UNREADABLE, case["id"]))
        points = ()
    answered: set[int] = set()
    judged = False
    for position, record in records:
        record_id = _text(record.get("checkpoint_record_id"))
        ref = record_id or position
        if record_id is not None:
            found.basis.append(record_id)
        for item in _entries(record.get("evidence")) or ():
            intake_id = _text(_field(item, "intake_id"))
            if intake_id is not None:
                found.basis.append(intake_id)

        index = record.get("control_point_index")
        addressed = type(index) is int and 0 <= index < len(points)
        if addressed:
            answered.add(index)
        status = record.get("status")
        if status == FAIL:
            found.failed.append(Reason(REASON_CHECKPOINT_FAILED, ref))
        elif status == BLOCKED:
            found.blocked.append(Reason(REASON_CHECKPOINT_BLOCKED, ref))
        elif status == PASS:
            found.passes.append(record)
            _judge_pass(found, record, ref)
        elif status != NOT_APPLICABLE:
            found.underivable.append(Reason(REASON_CHECKPOINT_UNREADABLE, ref))
        judged = judged or status != NOT_APPLICABLE
        if not addressed or record_id is None:
            found.underivable.append(Reason(REASON_CHECKPOINT_UNREADABLE, ref))
    for index in range(len(points)):
        if index not in answered:
            found.blocked.append(
                Reason(REASON_CONTROL_POINT_UNRECORDED, f"{trial_id}/control_points[{index}]")
            )
    if not judged and len(answered) == len(points):
        found.blocked.append(Reason(REASON_NOTHING_JUDGED, trial_id))


def _judge_pass(found: _Findings, record, ref) -> None:
    """Whether a recorded `Pass` still stands. An answer that was not derived is `None`, and the
    empty lists beside an underived precedence are not a clean bill either."""
    contradicted = _entries(record.get("contradicted_after_record"))
    unsupported = _entries(record.get("status_unsupported"))
    conflicts = _entries(record.get("conflict_after_record"))
    if (
        None in (contradicted, unsupported, conflicts)
        or not isinstance(record.get("precedence"), Mapping)
        or not isinstance(record.get("current_precedence"), Mapping)
    ):
        found.underivable.append(Reason(REASON_CHECKPOINT_UNDERIVED, ref))
    if contradicted:
        found.blocked.append(Reason(REASON_CHECKPOINT_CONTRADICTED, ref))
    if unsupported or conflicts:
        found.blocked.append(Reason(REASON_CHECKPOINT_UNSUPPORTED, ref))


#: The intakes every comparison files and rests on.
_COMPARED = ("candidate", "validation_record", "result")


def _judge_comparisons(
    found: _Findings, trial_id, case_id, criterion_id, records, comparable, superseded
) -> None:
    """A comparison one of whose own intakes was superseded supports nothing, as if it were missing.
    What it found against the artifact still stands: no correction of the evidence clears that."""
    if comparable is not True and comparable is not False:
        found.underivable.append(Reason(REASON_COMPARABILITY_UNKNOWN, case_id))
    elif comparable and not records:
        found.blocked.append(Reason(REASON_COMPARISON_MISSING, trial_id))
    for position, record in records:
        comparison_id = _text(record.get("comparison_id"))
        ref = comparison_id or position
        if comparison_id is not None:
            found.basis.append(comparison_id)
        evidence = [_text(_field(record, "evidence_refs", role)) for role in _COMPARED]
        found.basis.extend(entry for entry in evidence if entry is not None)
        if superseded is not None and not superseded.isdisjoint(evidence):
            found.blocked.append(Reason(REASON_COMPARISON_EVIDENCE_SUPERSEDED, ref))
        else:
            found.comparisons.append(record)

        mapped = record.get("mapped")
        selections = []
        for key in ("artifact_findings", "assessability_findings"):
            selection = _field(mapped, key)
            selections.append(
                _entries(selection.get(criterion_id, ()))
                if isinstance(selection, Mapping)
                else None
            )
        against, limiting = (
            [_text(entry) or ref for entry in selection or ()] for selection in selections
        )
        found.failed.extend(Reason(REASON_ARTIFACT_FINDING, entry) for entry in against)
        found.assessability.extend(limiting)
        if (
            comparison_id is None
            or None in evidence
            or superseded is None
            or len(records) > 1  # two current comparisons leave two answers
            or record.get("test_case_ref") != case_id
            or None in selections
            # A finding the mapper could not read is in neither selection.
            or _entries(_field(mapped, "issues")) != ()
            or type(_field(mapped, "validation_blocked")) is not bool
        ):
            found.underivable.append(Reason(REASON_COMPARISON_UNREADABLE, ref))


#: The inventory groups a referenced fact may not be in, most serious first.
_FACT_GROUPS = (
    ("missing", REASON_FACT_MISSING),
    ("uninspectable", REASON_FACT_UNINSPECTABLE),
    ("unrecorded", REASON_FACT_UNRECORDED),
)
_ANSWERED_GROUPS = ("exact", "accepted_lossy")


def _fact_states(consequences) -> Optional[dict[str, str]]:
    """`{fact: the reason it blocks, or ""}`, or `None` for an inventory that cannot be read."""
    states: dict[str, str] = {}
    for group, code in (*_FACT_GROUPS, *((group, "") for group in _ANSWERED_GROUPS)):
        facts = _ids(_field(consequences, group))
        if facts is None:
            return None
        for fact in facts:
            states.setdefault(fact, code)
    return states


def _judge_facts(found: _Findings, case, consequences) -> None:
    """A fact that never reached the SUT blocks its test case and fails nothing. One the inventory
    does not hold was answered by nobody."""
    facts = _ids(case.get("reference_facts", ()))
    if facts is None:
        found.underivable.append(Reason(REASON_TEST_CASE_UNREADABLE, case["id"]))
        return
    if not facts:
        return
    states = _fact_states(consequences)
    if states is None:
        found.blocked.append(Reason(REASON_INPUT_CHECKPOINT_UNREADABLE, case["id"]))
        return
    for fact in facts:
        code = states.get(fact, REASON_FACT_UNRECORDED)
        if code:
            found.blocked.append(Reason(code, fact))


def _case_outcome(records: _Records, case_id: str, criterion_id: str) -> CaseOutcome:
    found = _Findings()
    found.basis.append(case_id)
    case = records.cases.get(case_id)
    found.underivable.extend(records.damage)
    if case is None:
        found.underivable.append(Reason(REASON_TEST_CASE_UNREADABLE, case_id))
        trials = []
    else:
        found.underivable.extend(reason for reason in records.case_damage if reason.ref == case_id)
        trials = records.trials.get(case_id, [])
        if not trials:
            found.blocked.append(Reason(REASON_TEST_CASE_UNATTEMPTED, case_id))
        _judge_facts(found, case, records.bundle.input_checkpoint_consequences)

    comparable = _field(records.bundle.comparability, case_id)
    superseded = _ids(records.bundle.superseded_evidence)
    for trial_id, trial in trials:
        found.basis.append(trial_id)
        status = trial.get("status")
        if status == TRIAL_IN_PROGRESS:
            found.blocked.append(Reason(REASON_TRIAL_NOT_CLOSED, trial_id))
        elif status != TRIAL_CLOSED:
            found.underivable.append(Reason(REASON_TRIAL_UNREADABLE, trial_id))
        _judge_checkpoints(found, trial_id, case, records.checkpoints.get(trial_id, []))
        _judge_comparisons(
            found,
            trial_id,
            case_id,
            criterion_id,
            records.comparisons.get(trial_id, []),
            comparable,
            None if superseded is None else frozenset(superseded),
        )

    for gate in records.gates.values():
        if case_id in gate.dependent_tests:
            found.blocked.append(Reason(REASON_DEPENDS_ON_TRIGGERED_GATE, gate.gate_id))
            found.basis.extend(gate.basis)
        # A gate that names no case it blocks may block this one.
        found.underivable.extend(
            reason for reason in gate.reasons if reason.code == REASON_GATE_DEPENDENTS_UNREADABLE
        )

    strength, strength_reasons = evidence_strength(found.passes, found.comparisons)
    if found.failed:
        status = FAIL
    elif found.underivable:
        status = None
    elif found.blocked:
        status = BLOCKED
    else:
        status = PASS
    return CaseOutcome(
        test_case_id=case_id,
        status=status,
        strength=strength,
        assessability=_unique(found.assessability),
        basis=_unique(found.basis),
        reasons=_unique([*found.failed, *found.underivable, *found.blocked, *strength_reasons]),
    )


def test_case_outcome(bundle: Bundle, test_case_id: str, criterion_id: str) -> CaseOutcome:
    """One test case's derived outcome for one criterion, over every trial that attempted it.

    A re-attempt does not retire the attempt before it: one current `Fail` in any of them fails the
    case.
    """
    return _case_outcome(_Records(bundle), test_case_id, criterion_id)


# --------------------------------------------------------------------------
# Criteria
# --------------------------------------------------------------------------


def _mapping_reaches(mapping, criterion_id) -> Optional[bool]:
    """Whether a finding-mapping row reaches the criterion; `None` when one cannot be read."""
    if not isinstance(mapping, Mapping) or not mapping:
        return None
    rows = [_ids(_field(row, "criterion_ids")) for row in mapping.values()]
    if any(row is not None and criterion_id in row for row in rows):
        return True
    return None if None in rows else False


def _bearing_gates(
    records: _Records, criterion_id: str
) -> tuple[list[Reason], list[GateStatus], list[Reason]]:
    """What the gates say about one criterion: why that cannot be derived, the triggered gates that
    reach it, and the linked gates nobody recorded."""
    underivable: list[Reason] = list(records.gate_damage)
    triggered: list[GateStatus] = []
    unrecorded: list[Reason] = []
    for gate in records.gates.values():
        if gate.criteria_links is None:
            underivable.extend(
                reason for reason in gate.reasons if reason.code == REASON_GATE_LINKS_UNREADABLE
            )
        elif criterion_id in gate.criteria_links:
            if gate.triggered:
                triggered.append(gate)
            elif gate.unreadable:
                underivable.append(Reason(REASON_GATE_RECORD_UNREADABLE, gate.gate_id))
            elif not gate.recorded:
                unrecorded.append(Reason(REASON_GATE_UNRECORDED, gate.gate_id))
    return underivable, triggered, unrecorded


def _against(failed) -> list[Reason]:
    """What the failed outcomes hold against the criterion, in their order."""
    return [
        reason
        for outcome in failed
        for reason in outcome.reasons
        if reason.code in (REASON_CHECKPOINT_FAILED, REASON_ARTIFACT_FINDING)
    ]


def _criterion_verdict(records: _Records, criterion_id: str) -> CriterionVerdict:
    """One criterion's row.

    A gate reaches its criteria only by triggering. One recorded as not triggered says nothing for
    them, so a criterion no finding kind maps to stays `not-assessed` beside it.
    """

    def row(status, verdict=None, *, strength=None, basis=(), reasons=()):
        return CriterionVerdict(
            criterion_id=criterion_id,
            status=status,
            verdict=verdict,
            evidence_strength=strength,
            basis=_unique(basis),
            reasons=_unique(reasons),
        )

    underivable, triggered, unrecorded = _bearing_gates(records, criterion_id)
    outcomes = [
        _case_outcome(records, case_id, criterion_id) for case_id in records.citing(criterion_id)
    ]
    failed = [outcome for outcome in outcomes if outcome.status == FAIL]
    reached = _mapping_reaches(records.bundle.finding_mapping, criterion_id)
    against = _against(failed)

    # A finding mapped here reaches the criterion by itself, whatever became of the catalog.
    mapped_here = any(reason.code == REASON_ARTIFACT_FINDING for reason in against)
    if triggered or mapped_here or (reached and failed):
        return row(
            STATUS_ASSESSED,
            NOT_MET,
            basis=[
                *(entry for gate in triggered for entry in gate.basis),
                *(entry for outcome in failed for entry in outcome.basis),
            ],
            reasons=[
                *(Reason(REASON_GATE_TRIGGERED, gate.gate_id) for gate in triggered),
                *against,
            ],
        )

    underivable.extend(records.case_damage)
    if reached is None:
        underivable.append(Reason(REASON_FINDING_MAPPING_UNREADABLE, "finding_mapping"))

    if not outcomes:
        applicable = _ids(records.bundle.applicability)
        if applicable is None:
            underivable.append(Reason(REASON_APPLICABILITY_UNREADABLE, "applicability"))
        uncited = Reason(REASON_NO_TEST_CASE, criterion_id)
        # An unreadable applicability is in `underivable`, so `in` never meets `None`.
        if underivable or criterion_id in cast(tuple[str, ...], applicable):
            return row(STATUS_NOT_ASSESSED, reasons=[*underivable, uncited])
        return row(STATUS_NOT_APPLICABLE, NOT_APPLICABLE, reasons=[uncited])

    if not reached:
        # A `Fail` nothing maps here condemns no criterion, but the row says it exists.
        unreached = [Reason(REASON_NO_RULE, criterion_id)] if reached is False else []
        return row(STATUS_NOT_ASSESSED, reasons=[*underivable, *unreached, *against])

    reasons = [*underivable, *(reason for outcome in outcomes for reason in outcome.reasons)]
    if underivable or any(outcome.status is None for outcome in outcomes):
        return row(STATUS_NOT_ASSESSED, reasons=reasons)

    strength = _weakest(outcome.strength for outcome in outcomes if outcome.strength is not None)
    basis = [entry for outcome in outcomes for entry in outcome.basis]
    limiting = [
        Reason(REASON_ASSESSABILITY_FINDING, entry)
        for outcome in outcomes
        for entry in outcome.assessability
    ]
    reasons.extend([*limiting, *unrecorded])
    if (
        all(outcome.status == PASS for outcome in outcomes)
        and strength in (DEMONSTRATED, DOCUMENTED)
        and not limiting
        and not unrecorded
    ):
        if all(reason.code != REASON_VALIDATION_SUPPLIED for reason in reasons):
            reasons.append(Reason(REASON_SCHEMA_UNCHECKED, criterion_id))
        reasons.insert(0, Reason(REASON_TEST_CASES_PASSED, criterion_id))
        return row(STATUS_ASSESSED, MET, strength=strength, basis=basis, reasons=reasons)
    return row(STATUS_ASSESSED, PARTIALLY_MET, strength=strength, basis=basis, reasons=reasons)


# --------------------------------------------------------------------------
# The envelope, and everything together
# --------------------------------------------------------------------------


def _envelope(records: _Records, criteria) -> Envelope:
    """What the gates and the hard-gate rows of `criteria` force: the first that holds of
    `rejected`, `blocked`, `capped`, `no-gate-effect`. The last is reached only when every gate of
    the scope was read and recorded as not triggered over the whole planned scope."""
    bundle = records.bundle
    catalog, catalog_whole = _rows(bundle.criteria_catalog, "criteria")
    gates_catalog, gates_whole = _rows(bundle.gates_catalog, "gates")
    scope, scope_whole = _rows({"gates": bundle.resolved_gates}, "gates", "gate_id")
    # Only a stated `False` makes a criterion no hard gate.
    hard = {
        criterion_id
        for criterion_id, rows in catalog.items()
        if any(row.get("hard_gate") is not False for row in rows)
    }
    verdicts = {row.criterion_id: row for row in criteria}
    gates = tuple(records.gates.values())

    rejecting: list[Reason] = []
    blocking: list[Reason] = list(records.gate_damage)
    basis: list[str] = []
    for gate in gates:
        if gate.rejects:
            rejecting.append(Reason(REASON_GATE_REJECTS, gate.gate_id))
            rejecting.extend(r for r in gate.reasons if r.code == REASON_GATE_EFFECT_UNREADABLE)
        if gate.unreadable:
            blocking.append(Reason(REASON_GATE_RECORD_UNREADABLE, gate.gate_id))
        elif not gate.recorded and gate.in_scope:
            blocking.append(Reason(REASON_GATE_UNRECORDED, gate.gate_id))
        blocking.extend(r for r in gate.reasons if r.code == REASON_GATE_SCOPE_UNCOVERED)
    for criterion_id in catalog:
        if criterion_id not in hard:
            continue
        verdict = verdicts.get(criterion_id)
        if verdict is not None and verdict.verdict == NOT_MET:
            rejecting.append(Reason(REASON_HARD_GATE_NOT_MET, criterion_id))
            basis.append(criterion_id)
        elif verdict is None or any(r.code in UNDERIVABLE_REASONS for r in verdict.reasons):
            blocking.append(Reason(REASON_HARD_GATE_UNDERIVED, criterion_id))
        if verdict is not None and verdict.status == STATUS_NOT_ASSESSED:
            if any(r.code == REASON_CHECKPOINT_FAILED for r in verdict.reasons):
                blocking.append(Reason(REASON_HARD_GATE_FAIL_RECORDED, criterion_id))
    if not catalog_whole:
        blocking.append(Reason(REASON_CRITERIA_CATALOG_UNREADABLE, "criteria_catalog"))
    if not gates_whole or any(gate_id not in gates_catalog for gate_id in scope):
        blocking.append(Reason(REASON_GATES_CATALOG_UNREADABLE, "gates_catalog"))
    if not scope_whole:
        # An empty scope included: it would owe no record of any gate.
        blocking.append(Reason(REASON_GATE_SCOPE_UNREADABLE, "resolved_gates"))
    if not _entries(bundle.planned_scope):
        blocking.append(Reason(REASON_GATE_SCOPE_UNREADABLE, "planned_scope"))

    capping = [Reason(REASON_GATE_CAPS, gate.gate_id) for gate in gates if gate.cap is not None]
    if rejecting:
        value = ENVELOPE_REJECTED
    elif blocking:
        value = ENVELOPE_BLOCKED
    elif capping:
        value = ENVELOPE_CAPPED
    else:
        value = ENVELOPE_NO_GATE_EFFECT
    return Envelope(
        value=value,
        cap=_lowest([gate.cap for gate in gates if gate.cap is not None]),
        basis=_unique([*(entry for gate in gates for entry in gate.basis), *basis]),
        reasons=_unique([*rejecting, *blocking, *capping]),
    )


def _unassessed_fails(records: _Records, criteria) -> tuple[UnassessedFail, ...]:
    """Every `checkpoint-failed` a `not-assessed` row names, in record order."""
    named: dict[str, list[str]] = {}
    for row in criteria:
        if row.status == STATUS_NOT_ASSESSED:
            for reason in row.reasons:
                if reason.code == REASON_CHECKPOINT_FAILED:
                    named.setdefault(reason.ref, []).append(row.criterion_id)
    return tuple(
        UnassessedFail(ref, records.case_of_trial[trial_id], tuple(named[ref]))
        for trial_id, entries in records.checkpoints.items()
        for position, record in entries
        for ref in (_text(record.get("checkpoint_record_id")) or position,)
        if ref in named and record.get("status") == FAIL
    )


def _procedural_findings(records: _Records) -> tuple[ProceduralFinding, ...]:
    consequences = records.bundle.input_checkpoint_consequences
    if _fact_states(consequences) is None:
        return (
            ProceduralFinding(REASON_INPUT_CHECKPOINT_UNREADABLE, None, None, tuple(records.cases)),
        )
    status = {REASON_FACT_MISSING: FAIL, REASON_FACT_UNINSPECTABLE: BLOCKED}
    return tuple(
        ProceduralFinding(
            code=code,
            fact=fact,
            status=status.get(code),
            test_case_ids=tuple(
                case_id
                for case_id, case in records.cases.items()
                if fact in (_entries(case.get("reference_facts")) or ())
            ),
        )
        for group, code in _FACT_GROUPS
        for fact in _unique(consequences[group])
    )


def derive(bundle: Bundle) -> Verdicts:
    """Every row, every gate, the envelope and the procedural findings of one bundle."""
    records = _Records(bundle)
    catalog, _ = _rows(bundle.criteria_catalog, "criteria")
    criteria = tuple(_criterion_verdict(records, criterion_id) for criterion_id in catalog)
    return Verdicts(
        criteria=criteria,
        unassessed_fails=_unassessed_fails(records, criteria),
        gates=tuple(records.gates.values()),
        envelope=_envelope(records, criteria),
        procedural_findings=_procedural_findings(records),
    )
