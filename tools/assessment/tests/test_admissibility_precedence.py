"""`tools/assessment/admissibility.py`'s claim-relative precedence rules (M3A-2a).

This is the rule table of `test_admissibility.py` one level up. The precedence rule is a three-row
table, transcribed here one test per row, plus the three rules that hold across all three rows --
precedence is claim-relative rather than a universal ranking; binding is a precondition rather than
a tiebreak, so an item bound to a *different* trial or configuration is *excluded from the claim*
rather than ranked below the others, while an item bound to **no** trial is demoted and never
excluded; and an unresolved conflict is recorded rather than resolved by assertion.
"""

from __future__ import annotations

import dataclasses

import pytest

from tools.assessment import admissibility
from tools.assessment.admissibility import (
    Admissibility,
    EvidenceItem,
    Precedence,
    precedence,
)
from tools.assessment.catalog import render
from tools.assessment.tests._admissibility import (
    DIGEST_ONE,
    DIGEST_THREE,
    DIGEST_TWO,
    ITEM_A,
    ITEM_B,
    ITEM_C,
    OTHER_BASELINE,
    OTHER_TRIAL_ID,
    _classify,
    _independent_artifact,
    _intake,
    _item,
    _sut_report,
)

# --------------------------------------------------------------------------
# Task 6: `precedence` -- the claim-relative rules
#
# The roadmap's precedence paragraph is the specification and the plan's three-row table is a direct
# transcription of it, so the tests below are one per row plus the three rules that hold across all
# three rows. Nothing here invents an ordering the roadmap does not state.
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Row 1: `artifact-correctness`
# --------------------------------------------------------------------------


def test_an_independently_checked_artifact_governs_over_a_sut_report():
    """Row 1 verbatim: an independently checked artifact -- `source: independent-tool`, bound to the
    trial and to the artifact digest -- governs, and a generated report from the SUT corroborates it
    and cannot override it."""
    checked = _independent_artifact(ITEM_A)
    generated = _sut_report(ITEM_B)

    result = precedence(claim_type="artifact-correctness", items=[generated, checked])

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    assert result.excluded == ()
    assert result.unresolved == ()


def test_an_operator_artifact_does_not_govern_artifact_correctness():
    """The row names `independent-tool` specifically. An operator's own export is bound and
    `Demonstrated` per item, and is still not an *independent check* of the artifact, so it
    corroborates rather than governs."""
    operator_export = _item(ITEM_A, source="operator", artifact_digest=DIGEST_ONE)

    result = precedence(claim_type="artifact-correctness", items=[operator_export])

    assert result.governing is None
    assert result.corroborating == (ITEM_A,)


@pytest.mark.parametrize("claim_type", ["artifact-correctness", "state"])
def test_a_supplied_record_is_documented_and_governs_neither_claim(claim_type):
    """Nobody established who produced it, so it ranks above a SUT's word and carries no claim."""
    supplied = _item(ITEM_A, source="supplied", kind="report", artifact_digest=DIGEST_ONE)

    assert supplied.admissibility.authority == "Documented"
    assert admissibility.REASON_SOURCE_IS_SUPPLIED in supplied.admissibility.reasons
    result = precedence(claim_type=claim_type, items=[supplied])
    assert (result.governing, result.corroborating) == (None, (ITEM_A,))


def test_an_independent_report_with_no_artifact_digest_does_not_govern():
    """ "bound to the trial **and to the artifact digest**" -- an independent check that does not say
    which artifact state it checked cannot govern a claim about that artifact."""
    unbound_to_a_digest = _item(ITEM_A, source="independent-tool", kind="report")

    result = precedence(claim_type="artifact-correctness", items=[unbound_to_a_digest])

    assert result.governing is None
    assert result.corroborating == (ITEM_A,)


# --------------------------------------------------------------------------
# Row 2: `state`
# --------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["operator", "independent-tool"])
def test_an_independently_observed_state_governs_over_a_sut_statement(source):
    """Row 2 verbatim: an independently observed state -- `operator` or `independent-tool`, bound to
    the trial -- governs; a SUT-produced statement about its own state corroborates only."""
    observed = _item(ITEM_A, source=source, kind="screenshot")
    sut_statement = _item(ITEM_B, source="sut", kind="note")

    result = precedence(claim_type="state", items=[sut_statement, observed])

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)


def test_a_sut_statement_alone_governs_nothing():
    """The corroborating column is not a fallback: with nothing but the SUT's word, no item governs
    the claim, and saying so is the truthful answer rather than promoting the only item there is."""
    result = precedence(claim_type="state", items=[_item(ITEM_B, source="sut", kind="note")])

    assert result.governing is None
    assert result.corroborating == (ITEM_B,)
    assert result.unresolved == ()


# --------------------------------------------------------------------------
# Row 3: `operation-executed`
# --------------------------------------------------------------------------


def test_a_complete_log_governs_over_a_partial_one_and_over_a_sut_message():
    """Row 3 verbatim: a **completeness-qualified** execution log governs whether an operation ran;
    a `partial` or `unknown` log, and a SUT message asserting the operation ran, corroborate only."""
    complete = _item(ITEM_A, kind="log", completeness="complete")
    partial = _item(ITEM_B, kind="log", completeness="partial")
    sut_message = _item(ITEM_C, source="sut", kind="note")

    result = precedence(claim_type="operation-executed", items=[partial, sut_message, complete])

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B, ITEM_C)


def test_an_unqualified_log_governs_nothing_and_is_not_even_admissible():
    """The schema requires `completeness` on a `log`, so an unqualified one reached disk by some
    route other than `evidence-add`. It is inadmissible, which excludes it -- and an unqualified log
    is exactly the thing the roadmap's rule says does not govern."""
    unqualified = _item(ITEM_A, kind="log")

    result = precedence(claim_type="operation-executed", items=[unqualified])

    assert unqualified.admissibility.admissible is False
    assert result.governing is None
    assert result.excluded == (ITEM_A,)


def test_a_non_log_item_never_governs_operation_executed():
    """A screenshot of a finished dialog is evidence that something happened; the roadmap's rule
    names a log, and a rule that quietly accepted the nearest thing available would be a different
    rule."""
    screenshot = _item(ITEM_A, kind="screenshot", source="operator")

    result = precedence(claim_type="operation-executed", items=[screenshot])

    assert result.governing is None
    assert result.corroborating == (ITEM_A,)


# --------------------------------------------------------------------------
# Rule 1: precedence is claim-relative, not a universal ranking
# --------------------------------------------------------------------------


def test_the_same_two_items_govern_different_claims():
    """ "There is no global ordering of evidence kinds; `precedence` takes the claim type as its first
    argument for that reason." The same pair, unchanged, produces two different governing answers --
    which is what makes the claim type load-bearing rather than decorative."""
    checked_artifact = _independent_artifact(ITEM_A)
    sut_log = _item(ITEM_B, source="sut", kind="log", completeness="complete")
    items = [checked_artifact, sut_log]

    artifact_claim = precedence(claim_type="artifact-correctness", items=items)
    operation_claim = precedence(claim_type="operation-executed", items=items)

    assert artifact_claim.governing == ITEM_A
    assert artifact_claim.corroborating == (ITEM_B,)
    assert operation_claim.governing == ITEM_B
    assert operation_claim.corroborating == (ITEM_A,)


def test_an_unrecognized_claim_type_is_a_caller_error():
    """`claim_type` is a closed vocabulary term and its one production caller iterates that term's
    members, so an unknown value is a programming bug rather than untrusted content -- the treatment
    `gates._gate_by_id_or_raise` gives an unknown gate id. Content is what never raises here."""
    with pytest.raises(ValueError) as excinfo:
        precedence(claim_type="vibes", items=[_item()])

    assert "vibes" in str(excinfo.value)


def test_the_claim_types_match_the_vocabulary():
    """The same tie `EVIDENCE_SOURCES` has: a pure module cannot `$ref` anything, so a test holds its
    Python-side membership equal to `catalog/vocabulary.yaml`'s."""
    vocabulary = render.load_vocabulary()

    assert admissibility.CLAIM_TYPES == frozenset(vocabulary["$defs"]["claim_type"]["enum"])


# --------------------------------------------------------------------------
# Rule 2: binding is a precondition, not a tiebreak
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"trial": None}, admissibility.REASON_TRIAL_UNRESOLVED),
        ({"trial_ref": OTHER_TRIAL_ID}, admissibility.REASON_TRIAL_MISMATCH),
        ({"baseline": OTHER_BASELINE}, admissibility.REASON_CONFIGURATION_BASELINE_MISMATCH),
    ],
    ids=["unresolved-trial", "other-trial", "other-baseline"],
)
def test_an_item_bound_elsewhere_is_excluded_from_the_claim(kwargs, reason):
    """ "An item not bound to the same trial and configuration is not weaker for that claim -- it is
    not evidence *for that claim* at all." Task 5 left every binding failure **admissible** and
    merely demoting, on the stated ground that the exclusion is this function's to express; this is
    where it is expressed."""
    unbound = _item(ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, **kwargs)
    corroborating = _sut_report(ITEM_B)

    result = precedence(claim_type="artifact-correctness", items=[unbound, corroborating])

    assert unbound.admissibility.admissible is True
    assert reason in unbound.admissibility.reasons
    assert result.excluded == (ITEM_A,)
    assert ITEM_A not in result.corroborating
    assert result.governing is None
    assert result.corroborating == (ITEM_B,)


def test_an_item_bound_elsewhere_is_excluded_rather_than_ranked_below_a_weaker_bound_one():
    """The distinction the rule turns on: exclusion is not "ranked last". A bound SUT report is
    corroborating for the claim; an independent check bound to *another* trial, stronger on every
    other axis, is not part of the claim at all."""
    bound_elsewhere = _item(
        ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, trial_ref=OTHER_TRIAL_ID
    )
    bound_sut = _sut_report(ITEM_B)

    result = precedence(claim_type="artifact-correctness", items=[bound_elsewhere, bound_sut])

    assert result.excluded == (ITEM_A,)
    assert result.corroborating == (ITEM_B,)


def test_an_item_bound_to_no_trial_takes_part_in_its_own_groups_claim():
    """Naming *no* trial is not naming a different one. `binding.trial_ref` is optional precisely so
    session-level gate evidence is recordable -- M3A-2b's G0-G5 observations require non-empty
    `evidence_refs` and belong to no trial -- and `evidence-show` groups such items under their own
    `trial_ref: None`. If `unbound-to-trial` excluded them, that group would be empty by
    construction: nothing trial-less could ever govern a claim or take part in a conflict, and the
    roadmap's third cross-cutting rule would be unreachable for the whole class."""
    trial_less = _item(
        ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, trial_ref=None
    )
    corroborating = _sut_report(ITEM_B, digest=DIGEST_ONE)
    corroborating.intake["binding"].pop("trial_ref")

    result = precedence(claim_type="artifact-correctness", items=[trial_less, corroborating])

    # Demoted, never excluded: `Demonstrated` needs the trial and its baseline, so the strongest a
    # trial-less item can be is `Documented` -- which is a rank, and rank is what precedence is for.
    assert admissibility.REASON_UNBOUND_TO_TRIAL in trial_less.admissibility.reasons
    assert trial_less.admissibility.authority == "Documented"
    assert result.excluded == ()
    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)


def test_two_trial_less_candidates_that_disagree_are_an_open_conflict():
    """The other half of the same point: the trial-less group can reach the roadmap's "an unresolved
    conflict is recorded, never resolved by assertion" rather than collapsing to nothing."""
    first = _item(ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, trial_ref=None)
    second = _item(ITEM_B, source="independent-tool", artifact_digest=DIGEST_TWO, trial_ref=None)

    result = precedence(claim_type="artifact-correctness", items=[first, second])

    assert result.governing is None
    assert result.unresolved == ((ITEM_A, ITEM_B),)


def test_an_inadmissible_item_never_governs():
    """Whatever else it is, an item that may not be relied on at all cannot be the item a claim
    rests on -- so it is excluded before the claim's own rule is ever consulted, and the answer is
    the same whichever axis failed."""
    broken_items = (
        _item(
            ITEM_A,
            source="independent-tool",
            artifact_digest=DIGEST_ONE,
            integrity_verified=False,
        ),
        _item(ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, session_id="ses-9999"),
        _item(ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE, baseline=""),
    )
    for broken in broken_items:
        result = precedence(claim_type="artifact-correctness", items=[broken])

        assert broken.admissibility.admissible is False
        assert result.governing is None
        assert result.excluded == (ITEM_A,)
        assert result.corroborating == ()


def test_a_superseded_item_is_excluded_likewise():
    """ "A superseded item is reported as such by every read and is **excluded** by `precedence`; it
    is never deleted, because an earlier audit entry names it." Supersession is a fact about a
    *sibling*, which is why it is this function's and not `classify_admissibility`'s."""
    corrected = _independent_artifact(ITEM_A)
    correction = _item(
        ITEM_B,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_ONE,
        supersedes=ITEM_A,
    )

    result = precedence(claim_type="artifact-correctness", items=[corrected, correction])

    assert corrected.admissibility.admissible is True
    assert result.excluded == (ITEM_A,)
    assert result.governing == ITEM_B


def test_supersession_chains_exclude_every_earlier_link():
    """Chains are allowed by `evidence-add --supersedes`, so the exclusion has to follow all of
    them: only the item nothing supersedes is left standing."""
    first = _independent_artifact(ITEM_A)
    second = _item(
        ITEM_B,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_ONE,
        supersedes=ITEM_A,
    )
    third = _item(
        ITEM_C,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_ONE,
        supersedes=ITEM_B,
    )

    result = precedence(claim_type="artifact-correctness", items=[first, second, third])

    assert result.excluded == (ITEM_A, ITEM_B)
    assert result.governing == ITEM_C


def test_a_supersession_naming_an_item_outside_the_set_excludes_nothing():
    """`precedence` sees only the set it is handed. An intake correcting one that was filtered out
    of this call cannot exclude what is not there, and inventing an exclusion for it would be a
    statement about a record this function never saw."""
    correction = _item(
        ITEM_B,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_ONE,
        supersedes=ITEM_C,
    )

    result = precedence(claim_type="artifact-correctness", items=[correction])

    assert result.excluded == ()
    assert result.governing == ITEM_B


# --------------------------------------------------------------------------
# Rule 3: an unresolved conflict is recorded, never resolved by assertion
# --------------------------------------------------------------------------


def test_two_equally_authoritative_items_that_disagree_leave_the_claim_unresolved():
    """ "`precedence` returns `governing=None` with the conflicting items named when two equally
    authoritative items disagree" -- and the disagreement is recorded rather than inferred: two
    independent checks binding **different artifact digests** are checks of two different artifact
    states, and no rule in the roadmap picks between them."""
    first = _independent_artifact(ITEM_A, digest=DIGEST_ONE)
    second = _independent_artifact(ITEM_B, digest=DIGEST_TWO)

    result = precedence(claim_type="artifact-correctness", items=[first, second])

    assert result.governing is None
    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert ITEM_A not in result.corroborating
    assert ITEM_B not in result.corroborating


def test_an_unresolved_conflict_is_never_silently_picked():
    """Input order is not a tiebreak: the same two items in the other order produce the same refusal
    to choose, which is what "never resolved by assertion" means operationally."""
    first = _independent_artifact(ITEM_A, digest=DIGEST_ONE)
    second = _independent_artifact(ITEM_B, digest=DIGEST_TWO)

    forwards = precedence(claim_type="artifact-correctness", items=[first, second])
    backwards = precedence(claim_type="artifact-correctness", items=[second, first])

    assert forwards.governing is None
    assert backwards.governing is None
    assert backwards.unresolved == ((ITEM_B, ITEM_A),)


def test_a_weaker_candidate_does_not_conflict_with_a_stronger_one():
    """ "Equally authoritative" is the condition. A `Documented` candidate disagreeing with a
    `Demonstrated` one is not a conflict -- the rules already rank them -- so the stronger governs
    and the weaker corroborates."""
    strong = _independent_artifact(ITEM_A, digest=DIGEST_ONE)
    weak = _item(
        ITEM_B,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_TWO,
        collected_by=None,
    )

    result = precedence(claim_type="artifact-correctness", items=[strong, weak])

    assert strong.admissibility.authority == "Demonstrated"
    assert weak.admissibility.authority == "Documented"
    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    assert result.unresolved == ()


def test_candidates_that_agree_corroborate_rather_than_conflict():
    """Two independent checks of the *same* artifact digest say the same thing. Reporting that as an
    unresolved conflict would block a claim nothing disputes, so the first in input order of a set
    of candidates whose recorded facts agree governs and the rest corroborate it."""
    first = _independent_artifact(ITEM_A, digest=DIGEST_ONE)
    second = _independent_artifact(ITEM_B, digest=DIGEST_ONE)

    result = precedence(claim_type="artifact-correctness", items=[first, second])

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    assert result.unresolved == ()


def test_the_governing_item_is_the_first_in_input_order_and_not_the_earliest_recorded():
    """Nothing in `precedence` reads a timestamp. When equally authoritative candidates agree, the
    **first in the caller's input order** governs -- which for the production caller is the session's
    tracked-object order, arbitrary but stable. It is deliberately not a recency rule: `load_intakes`
    imposes no chronological order for the reason it states, that a timestamp read out of untrusted
    content is not an ordering key a reader may rely on, and a governing item chosen by a field a
    hand-edited record controls would be worse than one chosen arbitrarily and stably."""
    later = _independent_artifact(ITEM_A, digest=DIGEST_ONE)
    earlier = _independent_artifact(ITEM_B, digest=DIGEST_ONE)
    later.intake["recorded_at"] = "2026-08-23T18:00:00Z"
    earlier.intake["recorded_at"] = "2026-08-23T06:00:00Z"
    earlier.intake["reference"]["collected_at"] = "2026-08-23T05:00:00Z"

    result = precedence(claim_type="artifact-correctness", items=[later, earlier])

    # The later-recorded item governs, because it was handed over first.
    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    # And handing the same two over in the other order moves the answer, which is what makes this
    # an input-order rule rather than an ordering read off the documents.
    assert precedence(claim_type="artifact-correctness", items=[earlier, later]).governing == ITEM_B


def test_conflict_detection_sees_only_digest_bearing_candidates():
    """The documented limit of what M3A-2a can detect, pinned so M3A-2b does not build on more.

    `binding.artifact_digest` is the only fact an intake carries about the state of the world its
    claim is about; everything else on the record is provenance. So two equally authoritative `state`
    candidates that record no digest are reported as agreement -- one governs and the other
    corroborates -- rather than as an unresolved conflict, whatever they may actually say. That is a
    limit of what this milestone *records*, not a rule about what conflicts: a claim's own content is
    recorded against a checkpoint, and checkpoints are M3A-2b."""
    first = _item(ITEM_A, source="operator", kind="screenshot")
    second = _item(ITEM_B, source="operator", kind="screenshot")

    result = precedence(claim_type="state", items=[first, second])

    assert result.unresolved == ()
    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)

    # The same two items, each binding a *different* artifact digest, do conflict -- so the
    # blindness is exactly and only the absence of the one recorded fact, not a property of the
    # `state` row.
    with_digests = precedence(
        claim_type="state",
        items=[
            _item(ITEM_A, source="operator", kind="screenshot", artifact_digest=DIGEST_ONE),
            _item(ITEM_B, source="operator", kind="screenshot", artifact_digest=DIGEST_TWO),
        ],
    )
    assert with_digests.unresolved == ((ITEM_A, ITEM_B),)
    assert with_digests.governing is None


def test_a_candidate_recording_no_digest_contradicts_nobody():
    """An absent `artifact_digest` is not a third opinion about the artifact: it is silence. Only two
    items that both name a digest, and name different ones, are in conflict."""
    silent = _item(ITEM_A, source="operator", kind="screenshot")
    digested = _item(ITEM_B, source="operator", kind="screenshot", artifact_digest=DIGEST_TWO)

    result = precedence(claim_type="state", items=[silent, digested])

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    assert result.unresolved == ()


def test_a_third_candidate_outside_the_disagreement_still_corroborates():
    """Only the pairs that actually disagree are named; a candidate contradicting nobody is reported
    as what it is rather than swept into the conflict."""
    first = _item(ITEM_A, source="operator", kind="screenshot", artifact_digest=DIGEST_ONE)
    second = _item(ITEM_B, source="operator", kind="screenshot", artifact_digest=DIGEST_TWO)
    third = _item(ITEM_C, source="operator", kind="screenshot")

    result = precedence(claim_type="state", items=[first, second, third])

    assert result.governing is None
    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.corroborating == (ITEM_C,)


def test_three_candidates_that_all_disagree_are_three_named_pairs_and_not_one():
    """Every disagreeing pair is reported, not the first one found.

    Which two items disagree is the fact an assessor reconciles, so three candidates over three
    artifact states are *three* open disagreements. Every other case in this section has exactly two
    candidates, and two candidates cannot tell a complete scan from one that stops at the first pair
    it appends: at `n == 2` the complete answer and the truncated answer are the same tuple. This is
    the smallest set where they differ.
    """
    first = _item(ITEM_A, source="operator", kind="screenshot", artifact_digest=DIGEST_ONE)
    second = _item(ITEM_B, source="operator", kind="screenshot", artifact_digest=DIGEST_TWO)
    third = _item(ITEM_C, source="operator", kind="screenshot", artifact_digest=DIGEST_THREE)

    result = precedence(claim_type="state", items=[first, second, third])

    assert result.governing is None
    # In input order, and both members of each pair in input order: `(A,B)` before `(A,C)` before
    # `(B,C)`, which is the order the report is read in.
    assert result.unresolved == ((ITEM_A, ITEM_B), (ITEM_A, ITEM_C), (ITEM_B, ITEM_C))
    # Nothing corroborates: every candidate is in the disagreement, and none is demoted for it.
    assert result.corroborating == ()
    for item in (first, second, third):
        assert item.admissibility.admissible is True


# --------------------------------------------------------------------------
# The shape of the result, and the same never-raises-for-content discipline
# --------------------------------------------------------------------------


def test_an_empty_set_governs_nothing():
    result = precedence(claim_type="state", items=[])

    assert result == Precedence(governing=None, corroborating=(), excluded=(), unresolved=())


def test_the_result_is_frozen_and_its_collections_are_tuples():
    """Frozen and tuple-valued for the reason `Admissibility` is: two reads of one session must
    produce byte-identical output, and a mutable result is one a caller can edit into disagreement
    with the rules that produced it."""
    result = precedence(claim_type="artifact-correctness", items=[_independent_artifact()])

    assert isinstance(result, Precedence)
    assert isinstance(result.corroborating, tuple)
    assert isinstance(result.excluded, tuple)
    assert isinstance(result.unresolved, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.governing = ITEM_B  # type: ignore[misc]


def test_the_result_is_deterministic_and_keeps_the_input_order():
    """Every tuple reports in the order the items were handed over, so `evidence-show` renders the
    same bytes on two consecutive reads of one session."""
    items = [
        _sut_report(ITEM_C),
        # Bound to another trial, so it is excluded rather than corroborating -- the one exclusion
        # this test needs, and `trial_ref=None` is no longer one of them.
        _item(ITEM_B, source="independent-tool", kind="report", trial_ref=OTHER_TRIAL_ID),
        _independent_artifact(ITEM_A),
    ]

    first = precedence(claim_type="artifact-correctness", items=items)
    second = precedence(claim_type="artifact-correctness", items=items)

    assert first == second
    assert first.governing == ITEM_A
    assert first.corroborating == (ITEM_C,)
    assert first.excluded == (ITEM_B,)


def test_precedence_accepts_any_iterable_of_items():
    """The service builds its groups by filtering, so a generator is as natural an input as a list;
    consuming it once and keeping the order is all the function owes the caller."""
    items = (item for item in [_independent_artifact(ITEM_A), _sut_report(ITEM_B)])

    result = precedence(claim_type="artifact-correctness", items=items)

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)


@pytest.mark.parametrize(
    "intake",
    [None, [], "an intake", 3, {}, {"binding": 5}, {"reference": 7, "source": 9}],
    ids=lambda value: repr(value)[:40],
)
def test_a_malformed_intake_never_raises_here_either(intake):
    """`precedence` runs in the same read path over the same untrusted root content, so it takes the
    same discipline: an item it cannot make sense of is excluded, never an exception reaching the
    CLI as exit 3."""
    item = EvidenceItem(
        intake_id=ITEM_A,
        intake=intake,
        admissibility=_classify(intake),
    )

    result = precedence(claim_type="artifact-correctness", items=[item])

    assert result.governing is None
    assert result.excluded == (ITEM_A,)


def test_a_malformed_but_admissible_intake_is_still_never_a_crash():
    """The belt-and-braces case: an item whose derived verdict says admissible but whose document
    the rules then have to read again. `precedence` re-reads it defensively rather than trusting the
    verdict to imply a shape."""
    item = EvidenceItem(
        intake_id=ITEM_A,
        intake={"binding": "not a mapping", "reference": 3, "completeness": 7},
        admissibility=Admissibility(admissible=True, authority="Demonstrated", reasons=()),
    )

    for claim_type in sorted(admissibility.CLAIM_TYPES):
        result = precedence(claim_type=claim_type, items=[item])

        assert result.governing is None
        assert result.corroborating == (ITEM_A,)


def test_an_authority_outside_the_frozen_scale_ranks_below_all_three():
    """`_authority_rank`'s out-of-scale branch, which nothing else builds. `Admissibility` is a plain
    frozen dataclass and a caller could hand over any string, so this runs over the same untrusted
    content the rest of the module does: an unrecognized authority ranks last rather than raising a
    `ValueError` that would reach the CLI as exit 3."""
    off_scale = EvidenceItem(
        intake_id=ITEM_A,
        intake=_intake(intake_id=ITEM_A, source="independent-tool", artifact_digest=DIGEST_ONE),
        admissibility=Admissibility(admissible=True, authority="Conclusive", reasons=()),
    )
    on_scale = _independent_artifact(ITEM_B, digest=DIGEST_ONE)

    result = precedence(claim_type="artifact-correctness", items=[off_scale, on_scale])

    # Both qualify for the row; the one on the scale outranks the one off it, whatever the invented
    # term suggests.
    assert result.governing == ITEM_B
    assert result.corroborating == (ITEM_A,)
    assert admissibility._authority_rank("Conclusive") == len(admissibility.AUTHORITY_VALUES)


def test_a_missing_baseline_is_not_reported_a_second_time_as_a_mismatch():
    """ "A second reason for one defect would read as two." An item whose `binding` carries no
    `configuration_baseline_declaration` is already `configuration-baseline-missing`; the comparison
    against the trial's baseline is then skipped rather than adding
    `configuration-baseline-mismatch` beside it."""
    intake = _intake()
    del intake["binding"]["configuration_baseline_declaration"]

    result = _classify(intake)

    assert admissibility.REASON_CONFIGURATION_BASELINE_MISSING in result.reasons
    assert admissibility.REASON_CONFIGURATION_BASELINE_MISMATCH not in result.reasons
    # And exactly one baseline reason in the whole list, not two spellings of one defect.
    assert len([reason for reason in result.reasons if "configuration-baseline" in reason]) == 1


def test_the_binding_failure_reasons_are_the_bindings_to_something_else():
    """The seam between the two functions, pinned so it cannot drift: those four are left admissible
    by Task 5 *because* this function excludes them, and a fifth demoting reason added to one side
    without the other would silently change which items reach a claim.

    `unbound-to-trial` is demoting and deliberately **not** a member: naming no trial is not naming a
    different one, and excluding it would make `evidence-show`'s trial-less group empty by
    construction. `unbound-to-checkpoint` (Task 7) is not a member for the same reason, and for a
    sharper one -- it is the *common* case, since a `chk-` id is minted at record time and cannot be
    cited by evidence collected before the record existed."""
    assert admissibility.BINDING_FAILURE_REASONS == frozenset(
        {
            admissibility.REASON_TRIAL_UNRESOLVED,
            admissibility.REASON_TRIAL_MISMATCH,
            admissibility.REASON_CONFIGURATION_BASELINE_MISMATCH,
            admissibility.REASON_CHECKPOINT_MISMATCH,
        }
    )
    for unbound in (
        admissibility.REASON_UNBOUND_TO_TRIAL,
        admissibility.REASON_UNBOUND_TO_CHECKPOINT,
    ):
        assert unbound not in admissibility.BINDING_FAILURE_REASONS
        assert unbound in admissibility.ADMISSIBILITY_REASONS
    assert admissibility.BINDING_FAILURE_REASONS <= admissibility.ADMISSIBILITY_REASONS


def test_the_module_docstring_names_precedences_production_caller():
    """Task 6's last checkbox. The rules ship in full here; what is deferred is the *record* of an
    assessor resolving a conflict, and a reader who does not find that written down would look for
    `evidence-resolve` and conclude it was forgotten."""
    docstring = admissibility.__doc__ or ""

    assert "evidence-show" in docstring
    assert "M3A-2b" in docstring
