"""`tools/assessment/admissibility.py`'s fourth binding dimension, the checkpoint, and
`precedence_with_resolutions`, the precedence of a claim whose conflicts an assessor has resolved
(M3A-2b).
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from tools.assessment import admissibility
from tools.assessment.admissibility import (
    Precedence,
    classify_admissibility,
    precedence,
    precedence_with_resolutions,
)
from tools.assessment.catalog import render
from tools.assessment.tests._admissibility import (
    CHECKPOINT_ID,
    CHECKPOINT_SUPERSEDED,
    DIGEST_ONE,
    DIGEST_THREE,
    DIGEST_TWO,
    ITEM_A,
    ITEM_B,
    ITEM_C,
    OTHER_CHECKPOINT_ID,
    OTHER_TRIAL_ID,
    SESSION_ID,
    _classify,
    _independent_artifact,
    _intake,
    _item,
    _sut_report,
)

# --------------------------------------------------------------------------
# Task 7: the fourth binding dimension, and the one resolution-aware spelling
#
# The roadmap names four binding dimensions -- "the same trial, configuration, checkpoint, and
# artifact digest". M3A-2a implemented three and recorded that the fourth had nothing to bind to,
# because a `chk-` id is minted by a record that did not exist. M3A-2b mints it, so the dimension
# completes here, and it completes **additively**: `checkpoint_ref` defaults to `None`, and a caller
# that does not pass it gets byte-identical answers to the ones it got before this task.
# --------------------------------------------------------------------------


def test_an_item_bound_to_the_checkpoint_reports_neither_checkpoint_reason():
    """The dimension's success case: the item names the checkpoint the claim is being derived for,
    so nothing is recorded about it and the authority rows are reached exactly as before."""
    result = _classify(_intake(checkpoint_ref=CHECKPOINT_ID), checkpoint_ref=CHECKPOINT_ID)

    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in result.reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in result.reasons
    assert result.admissible
    assert result.authority == "Demonstrated"


def test_an_item_bound_to_a_different_checkpoint_is_a_binding_failure():
    """Rule 2 for the fourth dimension: an item collected against another control-point outcome is
    not *weaker* for this claim, it is not evidence for it -- so the reason joins
    `BINDING_FAILURE_REASONS` and `precedence` excludes it."""
    result = _classify(_intake(checkpoint_ref=OTHER_CHECKPOINT_ID), checkpoint_ref=CHECKPOINT_ID)

    assert admissibility.REASON_CHECKPOINT_MISMATCH in result.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in result.reasons
    # Recorded and excluded, never refused: the item is a perfectly good record of something else.
    assert result.admissible
    assert admissibility.REASON_CHECKPOINT_MISMATCH in admissibility.BINDING_FAILURE_REASONS


def test_an_item_bound_to_no_checkpoint_is_recorded_without_being_demoted():
    """`unbound-to-checkpoint` is **not** a binding failure, by the argument
    `REASON_UNBOUND_TO_TRIAL` already carries -- and it does not cap authority either, which is
    where the two part company. A `chk-` id is minted at record time, so the normal first-record
    flow cannot cite one and every item in it names none; demoting on that would put `Demonstrated`
    out of reach of the whole path this parameter exists for."""
    result = _classify(_intake(), checkpoint_ref=CHECKPOINT_ID)

    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT in result.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in admissibility.BINDING_FAILURE_REASONS
    assert result.admissible
    assert result.authority == "Demonstrated"


def test_a_checkpoint_mismatch_does_not_cap_authority_either():
    """The other half of the same decision: a mismatched item is *excluded* by `precedence`, so
    ranking it below the others here would be the binding-as-tiebreak the roadmap forbids -- one
    rule applied twice, once as an exclusion and once as a demotion."""
    result = _classify(_intake(checkpoint_ref=OTHER_CHECKPOINT_ID), checkpoint_ref=CHECKPOINT_ID)

    assert result.authority == "Demonstrated"


def test_an_id_in_the_supersedes_chain_matches():
    """Owner decision, 2026-08-24. A checkpoint re-recorded after a resolution carries a new `chk-`
    id, and the evidence collected against the superseded one is the same evidence for the same
    control-point outcome -- the chain is one outcome under correction, not a parade of
    strangers."""
    result = _classify(
        _intake(checkpoint_ref=CHECKPOINT_SUPERSEDED),
        checkpoint_ref=(CHECKPOINT_ID, CHECKPOINT_SUPERSEDED),
    )

    assert admissibility.REASON_CHECKPOINT_MISMATCH not in result.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in result.reasons


def test_an_id_outside_the_supersedes_chain_still_mismatches():
    """The chain widens what matches; it does not stop the dimension refusing."""
    result = _classify(
        _intake(checkpoint_ref=OTHER_CHECKPOINT_ID),
        checkpoint_ref=(CHECKPOINT_ID, CHECKPOINT_SUPERSEDED),
    )

    assert admissibility.REASON_CHECKPOINT_MISMATCH in result.reasons


@pytest.mark.parametrize(
    "accepted",
    [
        CHECKPOINT_ID,
        (CHECKPOINT_ID,),
        [CHECKPOINT_ID],
        frozenset({CHECKPOINT_ID}),
        # A *factory*, not `iter((CHECKPOINT_ID,))`. A bare iterator in a parametrize list is
        # constructed once at collection time and consumed by the first run of the case, so any
        # re-run -- `--lf`, a rerun plugin, a second collection in one process -- would hand the
        # function an exhausted iterator and silently test the empty set instead.
        lambda: iter((CHECKPOINT_ID,)),
    ],
    ids=["one-id", "tuple", "list", "frozenset", "iterator"],
)
def test_the_argument_takes_one_id_or_any_iterable_of_them(accepted):
    """ "It accepts one `chk-` id **or a tuple of them**". A caller with a chain of one should not
    have to spell it as a collection, and a caller building the chain by filtering should not have
    to materialize it into a particular type."""
    result = _classify(
        _intake(checkpoint_ref=CHECKPOINT_ID),
        checkpoint_ref=accepted() if callable(accepted) else accepted,
    )

    assert admissibility.REASON_CHECKPOINT_MISMATCH not in result.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in result.reasons


@pytest.mark.parametrize(
    "intake_checkpoint_ref",
    [None, CHECKPOINT_ID, OTHER_CHECKPOINT_ID],
    ids=["unbound", "bound-here", "bound-elsewhere"],
)
def test_the_dimension_is_not_consulted_without_the_argument(intake_checkpoint_ref):
    """The additive claim, stated as a test rather than as a comment: an item classified the way
    every M3A-2a caller classifies it produces neither new reason, whatever its `binding` says. A
    parameter that changed an existing caller's answer would not be additive, it would be a rewrite
    of M3A-2a's derived verdicts wearing a default."""
    intake = _intake(checkpoint_ref=intake_checkpoint_ref)

    without_argument = _classify(intake)
    with_none = _classify(intake, checkpoint_ref=None)

    assert without_argument == with_none
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in without_argument.reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in without_argument.reasons


def test_an_empty_accepted_set_consults_the_dimension_and_matches_nothing():
    """`None` means *not asked*; an empty collection means *asked, and nothing is acceptable*. They
    are different questions, so they get different answers -- fail-closed, which is the only safe
    reading of a caller that thought it had a chain and did not."""
    bound = _classify(_intake(checkpoint_ref=CHECKPOINT_ID), checkpoint_ref=())
    unbound = _classify(_intake(), checkpoint_ref=())

    assert admissibility.REASON_CHECKPOINT_MISMATCH in bound.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT in unbound.reasons


def test_a_missing_binding_is_not_also_reported_unbound_to_a_checkpoint():
    """One defect, one reason -- the discipline `binding-missing` already applies to `trial_ref`. A
    record with no `binding` object does not also *name no checkpoint*; it has nowhere to name
    one."""
    intake = _intake()
    del intake["binding"]

    result = _classify(intake, checkpoint_ref=CHECKPOINT_ID)

    assert admissibility.REASON_BINDING_MISSING in result.reasons
    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT not in result.reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in result.reasons


@pytest.mark.parametrize(
    "recorded",
    [None, "", 3, [], {}, ["chk-" + "d" * 32]],
    ids=lambda value: repr(value)[:24],
)
def test_a_checkpoint_ref_the_rules_cannot_read_is_unbound_and_never_raises(recorded):
    """Same discipline as every other field: "absent", "null", "the empty string" and "a number
    somebody hand-edited in" are one condition with one answer, and none of them is an exception
    reaching the CLI as exit 3."""
    intake = _intake()
    intake["binding"]["checkpoint_ref"] = recorded

    result = _classify(intake, checkpoint_ref=CHECKPOINT_ID)

    assert admissibility.REASON_UNBOUND_TO_CHECKPOINT in result.reasons
    assert admissibility.REASON_CHECKPOINT_MISMATCH not in result.reasons


@pytest.mark.parametrize("accepted", [3, 4.5], ids=["int", "float"])
def test_an_unreadable_accepted_set_matches_nothing_rather_than_raising(accepted):
    """The argument is the caller's, not content -- but this function's whole contract is that it
    never raises inside a read path, and a `TypeError` escaping a `tuple()` call would reach the CLI
    as exit 3 just as a `KeyError` would."""
    result = _classify(_intake(checkpoint_ref=CHECKPOINT_ID), checkpoint_ref=accepted)

    assert admissibility.REASON_CHECKPOINT_MISMATCH in result.reasons


def test_the_checkpoint_ref_parameter_is_keyword_only_and_defaults_to_none():
    """The shape of the additive promise, pinned: a positional parameter would have shifted every
    existing call, and a default other than `None` would have consulted the dimension for callers
    that never asked about it."""
    parameter = inspect.signature(classify_admissibility).parameters["checkpoint_ref"]

    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is None


@pytest.mark.parametrize("claim_type", sorted(admissibility.CLAIM_TYPES))
def test_precedence_excludes_a_checkpoint_mismatched_item_for_every_claim_type(claim_type):
    """The other half of the seam, for the new member: `classify_admissibility` demotes nothing and
    leaves the item admissible *because* `precedence` excludes it, and that has to hold for all
    three rows -- exclusion is claim-relative in what it removes the item from, never in whether it
    applies."""
    mismatched = _item(
        ITEM_A,
        source="independent-tool",
        kind="log",
        completeness="complete",
        artifact_digest=DIGEST_ONE,
        checkpoint_ref=OTHER_CHECKPOINT_ID,
        against_checkpoint=CHECKPOINT_ID,
    )

    result = precedence(claim_type=claim_type, items=[mismatched])

    assert result.excluded == (ITEM_A,)
    assert result.governing is None
    assert result.corroborating == ()


def test_precedence_still_considers_an_item_bound_to_no_checkpoint():
    """The common case must not be the excluded case. Evidence collected before the `chk-` id
    existed carries none, and excluding it would make the first record of every control point rest
    on nothing."""
    unbound = _item(
        ITEM_A,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_ONE,
        against_checkpoint=CHECKPOINT_ID,
    )

    result = precedence(claim_type="artifact-correctness", items=[unbound])

    assert result.governing == ITEM_A
    assert result.excluded == ()


# --------------------------------------------------------------------------
# `precedence_with_resolutions` -- the one resolution-aware spelling
#
# The writer (`record_checkpoint`) and the readers (`get_checkpoint_view`, `session validate`) all
# call this one function, so a recorded checkpoint and the view of it cannot disagree about which
# conflicts still stand. That is the whole reason it is a function here and not a subtraction each
# caller performs for itself.
# --------------------------------------------------------------------------


RESOLUTION_ID = "res-" + "9" * 32

#: `_resolution`'s way of telling "name the first item of the pair, as a verified `subject-mismatch`
#: resolution does" from "name nothing".
_DEFAULT_GOVERNING = object()


def _resolution(
    *,
    first: str = ITEM_A,
    second: str = ITEM_B,
    basis: str = "subject-mismatch",
    governing=_DEFAULT_GOVERNING,
    claim_type: str = "artifact-correctness",
    resolution_id: str = RESOLUTION_ID,
) -> dict:
    """An `evidence-resolution-record` document in the shape Task 4's schema validates.

    `governing` defaults to the first of the pair, which is what `record_resolution` writes for a
    verified `subject-mismatch`: the one of the two that binds the cited checkpoint's
    `subject_artifact_digest`. It is never supplied by the resolver and never taken on trust -- but
    this module is pure and sees only the finished record, so what it can check is that the field
    names one of the pair."""
    document = {
        "resolution_id": resolution_id,
        "session_id": SESSION_ID,
        "checkpoint_ref": CHECKPOINT_ID,
        "claim_type": claim_type,
        "conflict": {"first": first, "second": second},
        "basis": basis,
        "rationale": "The two items describe two different exports of the same model.",
        "resolved_by": "par-assessor-1",
        "resolved_at": "2026-08-24T10:00:00Z",
    }
    named = first if governing is _DEFAULT_GOVERNING else governing
    if basis == "subject-mismatch" and named is not None:
        document["governing"] = named
    return document


def _disagreeing_pair() -> list:
    """Two equally authoritative admissible candidates binding different digests: exactly what
    `precedence` reports as one `unresolved` pair, and the only input a resolution has anything to
    say about."""
    return [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        _independent_artifact(ITEM_B, digest=DIGEST_TWO),
    ]


@pytest.mark.parametrize("claim_type", sorted(admissibility.CLAIM_TYPES))
def test_no_resolutions_at_all_is_identical_to_bare_precedence(claim_type):
    """The identity that makes this one spelling of one rule rather than two rules that happen to
    agree today: with nothing to apply, the resolution-aware function *is* `precedence`."""
    items = _disagreeing_pair() + [_sut_report(ITEM_C, digest=DIGEST_ONE)]

    assert precedence_with_resolutions(
        claim_type=claim_type, items=items, resolutions=[]
    ) == precedence(claim_type=claim_type, items=items)


def test_a_covering_resolution_removes_the_pair_and_the_named_item_governs():
    """The sequence the plan spells out: a `Blocked` checkpoint, a resolution recorded against it,
    and a re-record that may now reach `Pass` -- which it may only because the same function that
    refused the pass now reports no uncovered pair **and** a governing item. Subtracting the pair
    without naming a winner would leave `Pass` refused as `checkpoint-ungoverned` forever."""
    items = _disagreeing_pair()

    blocked = precedence(claim_type="artifact-correctness", items=items)
    resolved = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=[_resolution(first=ITEM_A, second=ITEM_B, governing=ITEM_A)],
    )

    assert blocked.unresolved == ((ITEM_A, ITEM_B),)
    assert blocked.governing is None
    assert resolved.unresolved == ()
    assert resolved.governing == ITEM_A


def test_the_item_a_subject_mismatch_rules_against_is_excluded_not_corroborating():
    """What `subject-mismatch` *says* is that the loser is a statement about a **different state of
    the artifact** than the checkpoint's claim -- which is the definition of not being evidence for
    that claim. Reporting it as corroborating would report it as supporting a claim it is not
    about, which is the assertion the whole record exists to prevent."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(governing=ITEM_A)],
    )

    assert result.excluded == (ITEM_B,)
    assert result.corroborating == ()
    assert result.governing == ITEM_A


def test_the_loser_is_excluded_in_input_order_beside_every_other_exclusion():
    """Every tuple keeps the order the items were handed over in -- the guarantee two reads of one
    unchanged session rest on -- and an item excluded by a resolution is excluded in its own
    position, not appended after the ones the rules excluded."""
    bound_elsewhere = _item(
        ITEM_C,
        source="independent-tool",
        kind="report",
        artifact_digest=DIGEST_THREE,
        trial_ref=OTHER_TRIAL_ID,
    )
    items = [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        bound_elsewhere,
        _independent_artifact(ITEM_B, digest=DIGEST_TWO),
    ]

    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=[_resolution(first=ITEM_A, second=ITEM_B, governing=ITEM_B)],
    )

    assert result.governing == ITEM_B
    assert result.excluded == (ITEM_A, ITEM_C)


def test_an_uncovered_pair_is_kept():
    """A resolution about some other pair settles nothing here, and the claim stays blocked."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(first=ITEM_A, second=ITEM_C, governing=ITEM_A)],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.governing is None


def test_a_pair_named_in_the_other_order_is_still_covered():
    """A conflict between two items is one conflict, whichever way round the pair was reported. The
    order `precedence` reports comes from the caller's item order, and the checkpoint judges a
    *subset* of what `evidence-show` walks -- so an order-sensitive match would leave a resolved
    conflict standing for one caller and settled for the other, which is exactly the divergence this
    function exists to make impossible."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(first=ITEM_B, second=ITEM_A, governing=ITEM_A)],
    )

    assert result.unresolved == ()
    assert result.governing == ITEM_A


def test_an_unresolvable_resolution_covers_nothing():
    """`unresolvable` records that neither the rules nor the recorded facts settle it -- it confirms
    the conflict rather than covering it, so the pair stays reported. What it *additionally* does is
    pin every checkpoint citing it to `Blocked` (`checkpoint-blocked-by-resolution`), which is the
    service's rule about a status and not this function's about a pair."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(basis="unresolvable", governing=None)],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.governing is None


def test_an_unresolvable_resolution_covers_nothing_even_when_it_names_a_winner():
    """The basis gate is what does the work here, and this is the input that proves it.

    :func:`_resolution` writes `governing` only for a `subject-mismatch`, so an `unresolvable`
    document built through it never reaches `_covering_loser`'s `governing` test at all -- the pair
    would stay reported even if the basis check were deleted, which makes the sibling test above
    vacuous about the thing it is named for. This document carries a `governing` naming one of the
    pair, which no verb writes (`record_resolution` refuses it, `resolution-basis-unsupported`) and
    the record schema refuses too -- precisely so that the only thing between it and a covered pair
    is the basis."""
    document = _resolution(basis="subject-mismatch")
    document["basis"] = "unresolvable"
    assert document["governing"] == ITEM_A

    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[document],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.governing is None


def test_a_resolution_for_another_claim_type_covers_nothing():
    """Precedence is claim-relative, and so is its resolution: the same two items conflict for one
    claim and not for another, so a resolution carries the claim it settled and only settles that
    one."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(claim_type="state")],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)


def test_a_resolution_naming_neither_item_as_governing_covers_nothing():
    """A `subject-mismatch` whose winner is not one of the pair settles nothing it could settle, and
    a function that dropped the pair anyway would have removed a conflict without naming what
    survived it."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[_resolution(governing=ITEM_C)],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.governing is None


def test_three_mutually_disagreeing_items_need_three_resolutions():
    """Three candidates that all disagree are three pairs, and each is its own question with its own
    rationale. Covering two of them leaves the third standing, and the claim with it."""
    items = [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        _independent_artifact(ITEM_B, digest=DIGEST_TWO),
        _independent_artifact(ITEM_C, digest=DIGEST_THREE),
    ]
    two_of_three = [
        _resolution(first=ITEM_A, second=ITEM_B, governing=ITEM_A, resolution_id="res-" + "1" * 32),
        _resolution(first=ITEM_A, second=ITEM_C, governing=ITEM_A, resolution_id="res-" + "2" * 32),
    ]

    partial = precedence_with_resolutions(
        claim_type="artifact-correctness", items=items, resolutions=two_of_three
    )
    complete = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=two_of_three
        + [
            _resolution(
                first=ITEM_B, second=ITEM_C, governing=ITEM_B, resolution_id="res-" + "3" * 32
            )
        ],
    )

    assert partial.unresolved == ((ITEM_B, ITEM_C),)
    assert partial.governing is None
    # An item still named in a standing conflict is reported there and nowhere else, even though a
    # covered pair ruled against it: `unresolved` wins, so the four groups stay a partition.
    assert ITEM_B not in partial.excluded
    assert complete.unresolved == ()
    assert complete.governing == ITEM_A
    assert complete.excluded == (ITEM_B, ITEM_C)


def test_contradictory_resolutions_leave_the_claim_ungoverned_rather_than_picking_one():
    """Three resolutions that between them rule against every candidate. Nothing survives to govern,
    and the honest answer is that nothing does -- picking the first would be the pass by assertion
    the whole record exists to forbid."""
    items = [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        _independent_artifact(ITEM_B, digest=DIGEST_TWO),
        _independent_artifact(ITEM_C, digest=DIGEST_THREE),
    ]

    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=[
            _resolution(first=ITEM_A, second=ITEM_B, governing=ITEM_A),
            _resolution(first=ITEM_B, second=ITEM_C, governing=ITEM_B),
            _resolution(first=ITEM_A, second=ITEM_C, governing=ITEM_C),
        ],
    )

    assert result.unresolved == ()
    assert result.governing is None
    assert result.excluded == (ITEM_A, ITEM_B, ITEM_C)


def test_a_resolution_settles_nothing_where_the_rules_reported_no_conflict():
    """Candidates that agree are not in conflict, so there is nothing for a resolution to cover and
    the answer is the one the rules already gave. A function that let a record change an answer the
    rules did not ask about would be the free-text basis this milestone deliberately does not
    have."""
    items = [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        _independent_artifact(ITEM_B, digest=DIGEST_ONE),
    ]

    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=[_resolution(governing=ITEM_B)],
    )

    assert result.governing == ITEM_A
    assert result.corroborating == (ITEM_B,)
    assert result.excluded == ()


@pytest.mark.parametrize(
    "resolution",
    [
        None,
        "a resolution",
        3,
        [],
        {},
        {"basis": "subject-mismatch"},
        {"basis": "subject-mismatch", "claim_type": "artifact-correctness", "conflict": 5},
        {
            "basis": "subject-mismatch",
            "claim_type": "artifact-correctness",
            "conflict": {"first": ITEM_A},
        },
        {
            "basis": 7,
            "claim_type": "artifact-correctness",
            "conflict": {"first": ITEM_A, "second": ITEM_B},
            "governing": ITEM_A,
        },
        {
            "basis": "subject-mismatch",
            "claim_type": "artifact-correctness",
            "conflict": {"first": ITEM_A, "second": ITEM_B},
            "governing": "",
        },
    ],
    ids=lambda value: repr(value)[:40],
)
def test_a_malformed_resolution_covers_nothing_and_never_raises(resolution):
    """Resolutions are read out of the same untrusted root as everything else, so a record the rules
    cannot make sense of covers nothing -- fail-closed, and never an exception reaching the CLI as
    exit 3 for a document somebody hand-edited."""
    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=_disagreeing_pair(),
        resolutions=[resolution],
    )

    assert result.unresolved == ((ITEM_A, ITEM_B),)
    assert result.governing is None


def test_the_resolution_aware_spelling_accepts_any_iterable():
    """The service builds the cited set by filtering, exactly as it builds the item set."""
    resolutions = (item for item in [_resolution(governing=ITEM_A)])

    result = precedence_with_resolutions(
        claim_type="artifact-correctness", items=_disagreeing_pair(), resolutions=resolutions
    )

    assert result.governing == ITEM_A


def test_an_unrecognized_claim_type_is_a_caller_error_here_too():
    """The one thing this module raises for is a closed vocabulary term supplied by the caller, and
    the resolution-aware spelling is the same function -- a second entry point that answered where
    the first raised would be a way round the guard."""
    with pytest.raises(ValueError, match="unknown claim type"):
        precedence_with_resolutions(claim_type="vibes", items=[], resolutions=[])


def test_the_resolution_aware_result_is_the_same_frozen_shape():
    """Same dataclass, same tuples, same determinism: the two functions are one answer with one
    reader, and a second result type would be a second thing for `session validate` to render."""
    items = _disagreeing_pair()
    resolutions = [_resolution(governing=ITEM_A)]

    first = precedence_with_resolutions(
        claim_type="artifact-correctness", items=items, resolutions=resolutions
    )
    second = precedence_with_resolutions(
        claim_type="artifact-correctness", items=items, resolutions=resolutions
    )

    assert first == second
    assert isinstance(first, Precedence)
    assert isinstance(first.excluded, tuple)
    assert isinstance(first.unresolved, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.governing = ITEM_C  # type: ignore[misc]


def test_the_four_groups_still_partition_the_input_set():
    """`Precedence`'s stated shape invariant, re-asserted for the path that moves an item between
    groups: an item appears in exactly one of `{governing}`, `corroborating`, `excluded` and the ids
    named in `unresolved`."""
    items = [
        _independent_artifact(ITEM_A, digest=DIGEST_ONE),
        _independent_artifact(ITEM_B, digest=DIGEST_TWO),
        _sut_report(ITEM_C, digest=DIGEST_ONE),
    ]

    result = precedence_with_resolutions(
        claim_type="artifact-correctness",
        items=items,
        resolutions=[_resolution(governing=ITEM_A)],
    )

    groups = [
        {result.governing} if result.governing is not None else set(),
        set(result.corroborating),
        set(result.excluded),
        {intake_id for pair in result.unresolved for intake_id in pair},
    ]
    seen = [intake_id for group in groups for intake_id in group]

    assert sorted(seen) == sorted([ITEM_A, ITEM_B, ITEM_C])


def test_the_conflict_resolution_bases_match_the_vocabulary():
    """The module is pure, so it cannot `$ref` anything -- this is the tie that keeps its
    Python-side spelling of `conflict_resolution_basis` equal to `catalog/vocabulary.yaml`'s,
    exactly as `EVIDENCE_SOURCES` is held to `evidence_source`'s."""
    vocabulary = render.load_vocabulary()

    assert admissibility.CONFLICT_RESOLUTION_BASES == frozenset(
        vocabulary["$defs"]["conflict_resolution_basis"]["enum"]
    )
    assert (
        admissibility.RESOLUTION_BASIS_SUBJECT_MISMATCH in admissibility.CONFLICT_RESOLUTION_BASES
    )
    assert admissibility.RESOLUTION_BASIS_UNRESOLVABLE in admissibility.CONFLICT_RESOLUTION_BASES


def test_the_module_docstring_states_the_fourth_binding_dimension_and_its_one_spelling():
    """Two claims a reader must find written down: that the roadmap's four binding dimensions are
    complete here, and that the resolution-aware answer has exactly one spelling both the writer and
    the readers call."""
    docstring = admissibility.__doc__ or ""

    assert "precedence_with_resolutions" in docstring
    assert "four binding dimensions" in docstring
