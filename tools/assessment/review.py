"""Review independence classification (Task 10).

Per Decision #9, an independent-review claim requires three explicit facts to
hold together, with a single owner for each:

- `separate_reviewer` -- the reviewing participant is not the same
  participant who performed the checkpoint/gate observation
  (`reviewed_by != performed_by`). Derived here from the two ids.
- `execution_independent` -- the reviewer's own attested claim that the
  review activity was conducted independently of the original execution.
  Carried on the checkpoint's/observation's optional `review` object
  (`operator-checkpoint.schema.json` / `gate-observation.schema.json`) and
  passed through here as an already-known fact.
- `organizationally_independent` -- the reviewing participant's own declared
  `organizationally_independent_of_sut_vendor` flag from the participant
  register (`participant.schema.json`'s `declared_independence`). Also
  passed through as an already-known fact.

None of these three substitutes for another: a reviewer who is a different
person may still work for the SUT vendor (not organizationally independent);
an organizationally independent reviewer may still have been involved in the
original execution (not execution independent); `execution_independent` may
be attested `True` for the same id as `performed_by` (not a separate
reviewer at all). `classify_independence` requires all three to hold before a
review counts as independent -- no partial credit.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IndependenceClassification:
    """The three explicit independence flags evaluated for one review, and
    their combined verdict (`independent`)."""

    separate_reviewer: bool
    execution_independent: bool
    organizationally_independent: bool

    @property
    def independent(self) -> bool:
        """`True` iff all three explicit flags hold. No single flag is
        sufficient on its own (Decision #9)."""
        return (
            self.separate_reviewer
            and self.execution_independent
            and self.organizationally_independent
        )


def classify_independence(
    *,
    performed_by: str,
    reviewed_by: str,
    execution_independent: bool,
    organizationally_independent: bool,
) -> IndependenceClassification:
    """Classify whether a review qualifies as independent.

    `separate_reviewer` is derived here from `performed_by`/`reviewed_by`;
    `execution_independent` and `organizationally_independent` are passed
    through as already-known facts (respectively: the review object's
    attested flag, and the reviewing participant's
    `declared_independence.organizationally_independent_of_sut_vendor`).
    """
    return IndependenceClassification(
        separate_reviewer=bool(performed_by) and bool(reviewed_by) and reviewed_by != performed_by,
        execution_independent=execution_independent,
        organizationally_independent=organizationally_independent,
    )
