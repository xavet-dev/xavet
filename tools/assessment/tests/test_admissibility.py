"""`tools/assessment/admissibility.py`'s per-item rules (M3A-2a).

The module is a **pure** one beside `review.py` and `gates.py`: no I/O, no workbench import,
functions from recorded facts to verdicts. Nothing it produces is ever stored, because the facts it
is computed over keep changing after intake -- a trial closes, a superseding record lands, a second
item arrives with a different digest for the same artifact -- and a stored verdict would then name a
conclusion nothing recomputes and nothing compares. So the tests below are the **rule table**, and
the implementation is what makes them hold:

* the five axes the roadmap's admissibility sentence names -- integrity, binding (same trial, same
  declared baseline), completeness, provenance (`source`, and whether the collector is a registered
  participant) and session membership -- each producing an ordered, *named* reason;
* `authority` taking only M1's frozen `evidence_strength` values (`Demonstrated`/`Documented`/
  `Asserted`), so no fourth term is invented for an axis M1 already has one for;
* the function **never raising for content**, because it runs inside a read path over untrusted root
  content and an escaping `KeyError` would reach the CLI as exit 3 -- "a genuine programming bug" --
  for a file an assessor hand-edited;
* `reasons` being deterministic and ordered, so two reads of one session produce byte-identical
  output.

The rules one level up have their own files:

- `test_admissibility_precedence.py`: `precedence`, which item governs a claim;
- `test_admissibility_resolutions.py`: the checkpoint as the fourth binding dimension, and
  `precedence_with_resolutions`.

`integrity_verified` and `collector_registered` are passed in rather than computed: the first needs
the stored object's bytes and the second the participant register, and neither is reachable from a
module with no I/O and no workbench import. A pure module whose rule table needs facts its signature
cannot see is not pure; it is a module about to grow an import.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from tools.assessment import admissibility
from tools.assessment.admissibility import (
    Admissibility,
    classify_admissibility,
)
from tools.assessment.catalog import render
from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._admissibility import (
    CHECKPOINT_ID,
    OTHER_BASELINE,
    OTHER_CHECKPOINT_ID,
    OTHER_TRIAL_ID,
    SESSION_ID,
    TRIAL_ID,
    _classify,
    _intake,
)

MODULE_PATH = Path(admissibility.__file__).resolve()


# --------------------------------------------------------------------------
# The authority mapping, one case per row
# --------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["operator", "independent-tool"])
def test_an_independently_obtained_bound_verified_item_is_demonstrated(source):
    """`Demonstrated` when `source` is `independent-tool` or `operator`, integrity is verified, and
    the item is bound to a trial and to the declared baseline. The vocabulary glosses
    `Demonstrated` as "the assessor independently executed/observed it", which per item means
    *independently obtained*."""
    result = _classify(_intake(source=source))

    assert result.admissible is True
    assert result.authority == "Demonstrated"
    assert result.reasons == (admissibility.REASON_INDEPENDENTLY_OBTAINED,)


def test_a_complete_log_is_demonstrated():
    """The `log` branch of the same row: a completeness-qualified log, bound and verified, is what
    the roadmap says governs an `operation-executed` claim."""
    result = _classify(_intake(kind="log", completeness="complete"))

    assert result.authority == "Demonstrated"


def test_a_sut_item_is_asserted_however_strong_the_rest_is():
    """ "A SUT message or generated report is corroborating evidence only" -- so `source: sut` fixes
    the authority at `Asserted` whatever else holds, matching the vocabulary's gloss of `Asserted`
    as "only a vendor/AI statement". It is still **admissible**: intake never refuses an item for
    being weak, and a corroborating item that could not be relied on at all would be unrecordable
    rather than weak."""
    result = _classify(_intake(source="sut", kind="report"))

    assert result.admissible is True
    assert result.authority == "Asserted"
    assert admissibility.REASON_SOURCE_IS_SUT in result.reasons
    assert admissibility.REASON_INDEPENDENTLY_OBTAINED not in result.reasons


def test_an_item_bound_to_no_trial_is_documented_and_says_so():
    """`binding.trial_ref` is optional -- G0-G5 gate evidence is session-level, not per-trial -- so
    an item with none is *unbound to any trial*, which the reasons state rather than treat as an
    error."""
    result = _classify(_intake(trial_ref=None))

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_UNBOUND_TO_TRIAL,)


def test_an_item_naming_another_trial_is_documented():
    result = _classify(_intake(trial_ref=OTHER_TRIAL_ID))

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_TRIAL_MISMATCH,)


def test_an_item_whose_trial_could_not_be_resolved_is_documented():
    """The service passes `trial=None` when the intake names a trial this session does not track.
    That is a binding failure, not a malformed record: `trial-unknown` is the service's refusal on
    *write*, and on read the item is simply not bound to anything the reader can see."""
    result = classify_admissibility(
        _intake(),
        trial=None,
        session_id=SESSION_ID,
        integrity_verified=True,
        collector_registered=True,
    )

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_TRIAL_UNRESOLVED,)


def test_an_item_bound_to_another_baseline_is_documented():
    """Binding is a precondition, not a tiebreak: an item recorded under a different configuration
    baseline than the trial ran against is not weaker for the claim, it is evidence within a
    different configuration -- which `precedence` (Task 6) turns into an exclusion."""
    result = _classify(_intake(baseline=OTHER_BASELINE))

    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_CONFIGURATION_BASELINE_MISMATCH,)


def test_a_partial_log_is_documented():
    """The `operation-executed` rule turns on a *completeness-qualified* log: a `partial` one is
    still evidence and no longer governs."""
    result = _classify(_intake(kind="log", completeness="partial"))

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_COMPLETENESS_PARTIAL,)


def test_a_log_of_unknown_completeness_is_documented():
    """`unknown` is a third value rather than a synonym for `partial` because "known to have gaps"
    and "nobody established whether it has gaps" are different facts -- but neither is `complete`,
    so neither is `Demonstrated`."""
    result = _classify(_intake(kind="log", completeness="unknown"))

    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_COMPLETENESS_UNKNOWN,)


def test_an_unregistered_collector_is_documented():
    """`collector_registered` is the service's answer from the frozen participant register. An item
    whose collector is not a registered participant is recorded and demoted, never refused: anyone
    may hand over an artifact, including the SUT developer, and that is what `source: sut` is for."""
    result = _classify(_intake(), collector_registered=False)

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_COLLECTOR_UNREGISTERED,)


def test_an_item_with_no_recorded_collector_is_documented():
    """`reference.collected_by` is required by M1's frozen schema, so its absence means a
    hand-edited record -- demoted with a reason of its own rather than confused with a collector who
    is merely unregistered."""
    result = _classify(_intake(collected_by=None))

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_COLLECTOR_UNRECORDED,)


def test_authority_is_never_stronger_than_the_weakest_axis():
    """Two demoting facts at once still land on `Documented`, and both are named: the reasons are an
    audit of the derivation, not the first thing that fired."""
    result = _classify(_intake(kind="log", completeness="partial", trial_ref=None))

    assert result.authority == "Documented"
    assert result.reasons == (
        admissibility.REASON_COMPLETENESS_PARTIAL,
        admissibility.REASON_UNBOUND_TO_TRIAL,
    )


# --------------------------------------------------------------------------
# Completeness outside `log` -- Task 4's schema has no `else` branch
# --------------------------------------------------------------------------


def test_a_non_log_item_needs_no_completeness():
    """Task 4's conditional requires `completeness` only when `reference.kind` is `log`, so its
    absence on any other kind is not a shortfall."""
    result = _classify(_intake(kind="exported-artifact"))

    assert result.authority == "Demonstrated"


def test_a_non_log_item_may_carry_completeness_and_a_partial_one_is_demoted():
    """Task 4 recorded that the `log` conditional deliberately has **no `else`**: a non-`log` intake
    may legitimately carry `completeness`. When it does and the value is not `complete`, the record
    states that the item does not cover the whole of what it claims, and an item recorded as partial
    cannot also be `Demonstrated`."""
    result = _classify(_intake(kind="screenshot", completeness="partial"))

    assert result.admissible is True
    assert result.authority == "Documented"
    assert result.reasons == (admissibility.REASON_COMPLETENESS_PARTIAL,)


def test_a_complete_non_log_item_is_demonstrated():
    result = _classify(_intake(kind="command-output", completeness="complete"))

    assert result.authority == "Demonstrated"


# --------------------------------------------------------------------------
# The fail-closed axes: an item that cannot be relied on at all
# --------------------------------------------------------------------------


def test_unverified_integrity_is_inadmissible():
    """The one flag the service computes by re-hashing the stored bytes. If they do not hash to what
    the record says, nothing else about the item matters."""
    result = _classify(_intake(), integrity_verified=False)

    assert result.admissible is False
    assert result.authority == "Asserted"
    assert admissibility.REASON_INTEGRITY_UNVERIFIED in result.reasons


def test_a_session_mismatch_is_inadmissible():
    """Content addressing proves only that bytes match the name they are filed under, so another
    session's intake would verify perfectly when copied in. The comparison the service makes on
    every read is repeated here, because a verdict derived from a foreign record would be derived
    from the wrong facts."""
    result = _classify(_intake(session_id="ses-9999"))

    assert result.admissible is False
    assert result.reasons[0] == admissibility.REASON_SESSION_MISMATCH


def test_a_missing_session_id_is_inadmissible():
    intake = _intake()
    del intake["session_id"]

    result = _classify(intake)

    assert result.admissible is False
    assert result.reasons[0] == admissibility.REASON_SESSION_ID_MISSING


def test_a_missing_source_is_inadmissible():
    """`source` is the fact claim-relative precedence turns on. Without it there is no answer to
    "how independent of the SUT was this", and guessing one would be inventing the fact."""
    intake = _intake()
    del intake["source"]

    result = _classify(intake)

    assert result.admissible is False
    assert result.authority == "Asserted"
    assert admissibility.REASON_SOURCE_MISSING in result.reasons


def test_a_source_outside_the_vocabulary_is_inadmissible():
    result = _classify(_intake(source="hearsay"))

    assert result.admissible is False
    assert admissibility.REASON_SOURCE_UNRECOGNIZED in result.reasons


def test_a_log_without_completeness_is_inadmissible():
    """The schema pins it with an `if`/`then`, so a `log` carrying no qualifier reached disk by some
    route other than `evidence-add` -- and an unqualified log is exactly the thing the roadmap's
    rule says does not govern."""
    result = _classify(_intake(kind="log"))

    assert result.admissible is False
    assert admissibility.REASON_LOG_COMPLETENESS_MISSING in result.reasons


def test_a_completeness_outside_the_vocabulary_is_inadmissible():
    result = _classify(_intake(kind="log", completeness="mostly"))

    assert result.admissible is False
    assert admissibility.REASON_COMPLETENESS_UNRECOGNIZED in result.reasons


def test_a_missing_reference_is_inadmissible():
    intake = _intake()
    del intake["reference"]

    result = _classify(intake)

    assert result.admissible is False
    assert admissibility.REASON_REFERENCE_MISSING in result.reasons


def test_a_reference_without_a_kind_is_inadmissible():
    intake = _intake()
    del intake["reference"]["kind"]

    result = _classify(intake)

    assert result.admissible is False
    assert admissibility.REASON_EVIDENCE_KIND_MISSING in result.reasons


def test_a_missing_binding_is_inadmissible():
    intake = _intake()
    del intake["binding"]

    result = _classify(intake)

    assert result.admissible is False
    assert admissibility.REASON_BINDING_MISSING in result.reasons


def test_a_binding_without_a_configuration_baseline_is_inadmissible():
    """The configuration dimension is the one binding every session has exactly one of, which is why
    the schema requires it on every item."""
    intake = _intake()
    del intake["binding"]["configuration_baseline_declaration"]

    result = _classify(intake)

    assert result.admissible is False
    assert admissibility.REASON_CONFIGURATION_BASELINE_MISSING in result.reasons


def test_an_inadmissible_item_is_never_stronger_than_asserted():
    """There is no fourth authority meaning "none": an item that may not be relied on is reported at
    the weakest of M1's three, which is what `Asserted` already means.

    `integrity_verified=True` throughout, deliberately: unverified integrity is inadmissible on its
    own, so classifying these four with it would make every one of them fail for that reason and the
    loop would pass identically for a perfectly valid intake. Each varied intake here has to be
    inadmissible *because of the defect it carries*."""
    for intake in (
        _intake(session_id="ses-9999"),
        _intake(kind="log"),
        _intake(source="hearsay"),
        {},
    ):
        result = _classify(intake, integrity_verified=True)
        assert result.admissible is False
        assert result.authority == "Asserted"
        assert admissibility.REASON_INTEGRITY_UNVERIFIED not in result.reasons

    # And the control: the same helper over an untouched intake is admissible, so the loop above is
    # pinning the four defects rather than a condition every input shares.
    assert _classify(_intake(), integrity_verified=True).admissible is True


# --------------------------------------------------------------------------
# Never raises for content
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "intake",
    [
        None,
        [],
        "an intake",
        3,
        {},
        {"session_id": SESSION_ID},
        {"session_id": 7, "reference": [], "binding": "x", "source": 5},
        {"session_id": SESSION_ID, "reference": {"kind": 4}, "binding": {}, "source": None},
        {"session_id": SESSION_ID, "reference": {"kind": "log"}, "binding": {"trial_ref": 9}},
        {"session_id": SESSION_ID, "completeness": 1, "reference": {"kind": "note"}},
    ],
    ids=lambda value: repr(value)[:40],
)
def test_a_malformed_intake_is_inadmissible_with_a_reason_and_never_raises(intake):
    """This runs inside a read path over untrusted root content, and an escaping
    `KeyError` reaches the CLI as exit 3 -- the code reserved for a genuine programming bug -- for a
    file somebody hand-edited. An item the rules cannot make sense of is inadmissible *with a
    reason*."""
    result = _classify(intake)

    assert isinstance(result, Admissibility)
    assert result.admissible is False
    assert result.authority == "Asserted"
    assert result.reasons
    assert all(isinstance(reason, str) and reason for reason in result.reasons)


@pytest.mark.parametrize("trial", [None, [], "tri-1", 5, {}, {"trial_id": 7}, {"initial_state": 3}])
def test_a_malformed_trial_never_raises_either(trial):
    """The trial is read out of the same untrusted root, so it gets the same treatment: an item
    whose trial cannot be read is unbound, not an exception."""
    result = classify_admissibility(
        _intake(),
        trial=trial,
        session_id=SESSION_ID,
        integrity_verified=True,
        collector_registered=True,
    )

    assert result.admissible is True
    assert result.authority == "Documented"


# --------------------------------------------------------------------------
# Determinism, and the frozen value sets
# --------------------------------------------------------------------------


def test_the_result_is_deterministic_and_ordered():
    """Two reads of one session must produce byte-identical output, so the reasons are a tuple in a
    fixed derivation order and the dataclass is frozen and comparable."""
    intake = _intake(kind="log", completeness="unknown", trial_ref=None, collected_by=None)

    first = _classify(intake, collector_registered=False)
    second = _classify(intake, collector_registered=False)

    assert first == second
    assert first.reasons == second.reasons
    assert first.reasons == (
        admissibility.REASON_COMPLETENESS_UNKNOWN,
        admissibility.REASON_COLLECTOR_UNRECORDED,
        admissibility.REASON_UNBOUND_TO_TRIAL,
    )
    assert isinstance(first.reasons, tuple)


def test_the_result_is_frozen():
    result = _classify(_intake())

    with pytest.raises(dataclasses.FrozenInstanceError):
        result.admissible = False  # type: ignore[misc]


def test_every_reason_the_module_can_produce_is_declared():
    """`ADMISSIBILITY_REASONS` is the declaration this function's whole output is held to, and this
    test is the only thing that reads it -- `evidence-show` copies `verdict.reasons` verbatim. That
    is what it is for: a reason minted inline fails here rather than reaching an assessor as a slug
    no rule table names."""
    matrix = [
        _classify(_intake()),
        _classify(_intake(source="sut")),
        _classify(_intake(source="supplied")),
        _classify(_intake(trial_ref=None)),
        _classify(_intake(trial_ref=OTHER_TRIAL_ID)),
        _classify(_intake(baseline=OTHER_BASELINE)),
        _classify(_intake(kind="log")),
        _classify(_intake(kind="log", completeness="partial")),
        _classify(_intake(kind="log", completeness="unknown")),
        _classify(_intake(kind="log", completeness="mostly")),
        _classify(_intake(collected_by=None)),
        _classify(_intake(), collector_registered=False),
        _classify(_intake(), integrity_verified=False),
        _classify(_intake(session_id="ses-9999")),
        _classify(_intake(source="hearsay")),
        _classify(
            {
                "session_id": SESSION_ID,
                "reference": {},
                "binding": {"trial_ref": TRIAL_ID},
                "source": "operator",
            }
        ),
        _classify({}),
        _classify(None),
        # Task 7's fourth binding dimension, which produces nothing unless it is consulted.
        _classify(_intake(), checkpoint_ref=CHECKPOINT_ID),
        _classify(_intake(checkpoint_ref=OTHER_CHECKPOINT_ID), checkpoint_ref=CHECKPOINT_ID),
        classify_admissibility(
            _intake(),
            trial=None,
            session_id=SESSION_ID,
            integrity_verified=True,
            collector_registered=True,
        ),
    ]

    produced = {reason for result in matrix for reason in result.reasons}

    assert produced == admissibility.ADMISSIBILITY_REASONS


def test_authority_values_are_exactly_m1s_frozen_evidence_strength():
    """No fourth term is invented for authority: `evidence_strength` already measures how supporting
    evidence was obtained, and the repo-wide rule is that a closed set lives in the vocabulary and is
    never spelled a second time with different members."""
    vocabulary = render.load_vocabulary()

    assert set(admissibility.AUTHORITY_VALUES) == set(
        vocabulary["$defs"]["evidence_strength"]["enum"]
    )
    assert admissibility.AUTHORITY_VALUES == ("Demonstrated", "Documented", "Asserted")


def test_the_source_and_completeness_members_match_the_vocabulary():
    """The module is pure, so it cannot `$ref` anything -- this test is the tie that keeps its
    Python-side membership equal to `catalog/vocabulary.yaml`'s, exactly as
    `assessment_session.STATUS_VALUES` is held to `assessment-session.schema.json`'s."""
    vocabulary = render.load_vocabulary()

    assert admissibility.EVIDENCE_SOURCES == frozenset(
        vocabulary["$defs"]["evidence_source"]["enum"]
    )
    assert admissibility.EVIDENCE_COMPLETENESS_VALUES == frozenset(
        vocabulary["$defs"]["evidence_completeness"]["enum"]
    )
    assert admissibility.LOG_KIND in vocabulary["$defs"]["evidence_kind"]["enum"]


# --------------------------------------------------------------------------
# The module stays pure, and is declared where a shipped module is declared
# --------------------------------------------------------------------------


def test_the_module_imports_no_workbench_and_does_no_io():
    """ "Pure" is a claim about the source, so it is asserted over the source. A rule table that
    reaches for the filesystem or the workbench is a rule table whose inputs its signature no longer
    names."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.MULTILINE)

    assert imports
    for imported in imports:
        assert not imported.startswith("tools."), imported
        assert imported.split(".")[0] not in {
            "os",
            "io",
            "json",
            "pathlib",
            "yaml",
            "urllib",
            "subprocess",
        }, imported
    assert re.search(r"\bopen\(", source) is None


def test_the_module_is_declared_in_the_packaging_inventory():
    """A top-level module is under neither `arxml/` nor `workbench/`, so it joins `REQUIRED_MODULES`
    through its own named delta -- the shape `EXPECTED_ARXML_SHARED_MODULES` already has -- and never
    by bumping the pinned literal the count is expressed against."""
    assert "tools/assessment/admissibility.py" in _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES
    assert _wheel_inventory.EXPECTED_ADMISSIBILITY_MODULES <= _wheel_inventory.REQUIRED_MODULES
