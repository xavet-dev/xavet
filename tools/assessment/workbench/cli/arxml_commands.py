"""`xavet arxml` -- check a document against the official schema, read one into a normalized graph,
and compare one against what a reference contract requires.

Three verbs, `validate`, `read` and `compare`, and this is the only group in the tree that touches no
workspace at all. Everything any of them needs is on its own command line or in the four
`XAVET_ARXML_SCHEMA_*` environment variables, which is the point rather than an omission: an
assessment workspace holds content the assessed party influenced, and a verb that took the
schema directory, the release, the entry, the reference contract, the identity map, the per-test
policy -- or the document -- from one would let them choose what their own artifact is judged
against, or which artifact is judged at all.

The three answer different questions and none stands in for another. `validate` asks whether a
document conforms to the official schema and concludes nothing about what it means; `read` asks what
the document *says*, in a shape a comparison can consume, and concludes nothing about whether it is
right; `compare` asks whether what it says is what the contract selected, and concludes nothing
about whether the assessment passes -- producing findings is not concluding an assessment, which is
M3C. A document that no schema blessed still reads -- both EPB reference files are invalid against
R22-11 and both read cleanly -- and a schema-valid document may still say something wrong.

Each verb module documents the properties of its own verb.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tools.assessment.workbench.cli import (
    arxml_compare_commands,
    arxml_read_commands,
    arxml_validate_commands,
)
from tools.assessment.workbench.cli._arxml_issues import (
    ISSUE_COMPARISON_FINDING,
    ISSUE_COMPARISON_REFUSED,
    ISSUE_COMPARISON_UNVERIFIED_CANDIDATE,
    ISSUE_DOCUMENT_INVALID,
    ISSUE_DOCUMENT_UNREADABLE,
    ISSUE_RECORD_UNWRITABLE,
    ISSUE_VALIDATION_BLOCKED,
)

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar

__all__ = [
    "ISSUE_COMPARISON_FINDING",
    "ISSUE_COMPARISON_REFUSED",
    "ISSUE_COMPARISON_UNVERIFIED_CANDIDATE",
    "ISSUE_DOCUMENT_INVALID",
    "ISSUE_DOCUMENT_UNREADABLE",
    "ISSUE_RECORD_UNWRITABLE",
    "ISSUE_VALIDATION_BLOCKED",
    "register",
]


def register(registrar: CommandRegistrar) -> None:
    """Add the `arxml` verbs to the command tree (Task 16's registration convention).

    `validate` first because it came first and because the group's help text is written round it;
    `read` second, and deliberately a sibling rather than an option on `validate` -- the two produce
    different artifacts from different inputs, and folding the reader into the validator would make
    one verb that sometimes needs a schema and sometimes does not. `compare` third, a sibling for
    the same reason twice over: it consumes what both of the others establish, and an option on
    either would make a verb that sometimes concludes something about a document and sometimes does
    not.
    """
    arxml_validate_commands.register(registrar)
    arxml_read_commands.register(registrar)
    arxml_compare_commands.register(registrar)
