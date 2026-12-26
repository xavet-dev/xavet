"""Option helpers that more than one module of the `xavet session` group uses.

- :func:`add_review_pair` declares `--reviewed-by` and its independence pair, for `trial-close`,
  `checkpoint` and `gate-record`.
- :func:`one_checkpoint` reads a `--checkpoint` that may be given only once, for `evidence-add` and
  `evidence-resolve`.

This module registers no verb and calls no service. What the options mean is documented by the
modules that own the verbs.
"""

from __future__ import annotations

import argparse
from typing import Optional, Sequence


def add_review_pair(parser: argparse.ArgumentParser, *, subject: str) -> None:
    """Attach `--reviewed-by` and the `--execution-independent` mutex pair to one verb's parser.

    **The one obligation `--reviewed-by` carries, in one wording.** Three verbs record a review pair
    (`trial-close`, `checkpoint`, `gate-record`) and each states the same two facts about it: the
    pair is required *together* and the service refuses half of one as `review-incomplete`, and a
    reviewer who performed what they reviewed is recorded as non-independent rather than refused.
    `CommandRegistrar.add_actor`'s argument, applied across the `session` modules -- three
    hand-copies of one obligation are three chances to drift, and they had already drifted:
    `gate-record`'s copy had lost both clauses, so its `--help` under-described a refusal the
    service does make and dropped exactly the reassurance an operator needs before attesting to a
    self-review.

    `subject` names what was reviewed, in the noun each verb uses for its own record ("trial",
    "observation", "determination"); nothing else varies between the three.
    """
    parser.add_argument(
        "--reviewed-by",
        metavar="ID",
        help=(
            f"the id of the participant who reviewed this {subject}, when one did. Requires "
            "exactly one of --execution-independent / --not-execution-independent; the service "
            "refuses half a pair as review-incomplete"
        ),
    )
    independence = parser.add_mutually_exclusive_group()
    independence.add_argument(
        "--execution-independent",
        dest="execution_independent",
        action="store_true",
        default=None,
        help="attest that the reviewer did not perform the execution they reviewed",
    )
    independence.add_argument(
        "--not-execution-independent",
        dest="execution_independent",
        action="store_false",
        default=None,
        help=(
            "attest that the reviewer did perform the execution they reviewed. Recorded as "
            "non-independent rather than refused: a self-review is a fact about the review"
        ),
    )


#: `--checkpoint`'s refusal on the two verbs that take exactly one. Another **cross-argument** rule
#: `argparse` cannot state -- it has no "exactly once" for an option -- so it takes
#: `arxml read --file`'s route: `action="append"` plus an explicit check in the handler, raised as
#: `argparse.ArgumentError` and reported as the ordinary exit 2. The alternative is what a plain
#: `store` does, and it is worse here than anywhere else in the tree: `gate-record --checkpoint` IS
#: repeatable, so an operator generalizing from it would have the first id silently discarded and
#: an intake bound to the wrong outcome, with nothing in the record to say so.
_ONE_CHECKPOINT_ONLY = (
    "--checkpoint may be given once here: an intake is collected for one recorded outcome and a "
    "resolution settles one checkpoint's conflict. It is repeatable on gate-record alone, where a "
    "determination genuinely rests on several outcomes"
)


def one_checkpoint(values: Optional[Sequence[str]]) -> Optional[str]:
    """The single `--checkpoint` id, or `None` when the option was not given."""
    if not values:
        return None
    if len(values) != 1:
        raise argparse.ArgumentError(None, _ONE_CHECKPOINT_ONLY)
    return values[0]
