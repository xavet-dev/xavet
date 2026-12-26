"""Tests for `tools/assessment/review.py`'s `classify_independence` (Task 10).

Per Decision #9: independence is three explicit flags -- `separate_reviewer`
(derived from performed_by != reviewed_by), `execution_independent`
(attested), and `organizationally_independent` (from the participant
register) -- all three required for an independent-review claim. No single
flag substitutes for another.
"""

from __future__ import annotations

from tools.assessment.review import classify_independence


def test_fails_on_same_ids():
    result = classify_independence(
        performed_by="participant-1",
        reviewed_by="participant-1",
        execution_independent=True,
        organizationally_independent=True,
    )
    assert result.separate_reviewer is False
    assert result.independent is False


def test_fails_on_non_organizationally_independent_reviewer():
    result = classify_independence(
        performed_by="participant-1",
        reviewed_by="participant-2",
        execution_independent=True,
        organizationally_independent=False,
    )
    assert result.organizationally_independent is False
    assert result.independent is False


def test_fails_on_execution_not_independent():
    result = classify_independence(
        performed_by="participant-1",
        reviewed_by="participant-2",
        execution_independent=False,
        organizationally_independent=True,
    )
    assert result.execution_independent is False
    assert result.independent is False


def test_fails_when_all_three_flags_are_false():
    result = classify_independence(
        performed_by="participant-1",
        reviewed_by="participant-1",
        execution_independent=False,
        organizationally_independent=False,
    )
    assert result.independent is False


def test_passes_when_all_three_hold():
    result = classify_independence(
        performed_by="participant-1",
        reviewed_by="participant-2",
        execution_independent=True,
        organizationally_independent=True,
    )
    assert result.separate_reviewer is True
    assert result.execution_independent is True
    assert result.organizationally_independent is True
    assert result.independent is True
