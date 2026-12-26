"""The `compare` verb of the `xavet arxml` group: compare one document against a contract.

What the whole group shares is documented by `arxml_commands`, which registers this module.

`compare` is M3B-2a's, and it is the verb the other two exist for: it reads one candidate document
and says whether it holds what the reference contract requires, in machine-readable findings. Five
properties carry it, and every one of them is the command surface's half of a decision made in
`tools/assessment/compare/`.

1. **The whole comparison lives in its own package.** This handler reads no document, joins nothing
   and judges nothing: it hands five paths to `compare/comparison.py` and maps what comes back onto
   an issue code and an exit code, exactly as `validate` hands its files to `schema_validation` and
   `read` hands its one file to the reader. A pipeline written here would be a second place the
   comparator's rules live.

2. **A validation record is required, and a comparison whose provenance is unknown is refused.**
   `read` establishes nothing about a document's validity, so requiring a digest-matched record is
   what turns a composition rule stated in six documents into a data dependency a test can check.
   The refusal covers an absent record, one that is not a record, one naming no such document, one
   filing it with no digest, and one whose digest is other bytes -- one code for all five, because
   the consequence is identical and it is that nothing may be concluded. The candidate is located
   inside the record by the record's **own** directory, which is what its keys are stated against; a
   SUT export outside this repository has no repository-relative key, and that is the ordinary case.

3. **`invalid` and `blocked` are findings, not refusals.** `blocked` is a produced
   outcome that is never a silent skip, and the licensed schema is gitignored -- so a default
   install and CI have no validator and `blocked` is the ordinary path here. Refusing it would make
   a comparison impossible everywhere the schema is absent, which is everywhere but one machine.

4. **A finding is an issue, so a comparison that found something exits 1.** One issue per finding,
   named by its kind, for the reason `validate` emits one per document that was not `valid`: an
   exit code says *that* something is wrong and the issues say *what*. A refusal exits 1 too, and
   the two are told apart by the issue's code rather than by the code the process returns.

5. **Nothing is written, and nothing comes from a workspace.** The five inputs are named on the
   command line and nowhere else, for the reason `validate`'s schema is: an assessment workspace
   holds content the assessed party influenced, and a verb that took the contract, the identity map
   or the per-test policy from one would let them choose what their own artifact is judged against.
   The result is printed and never written -- there is no output path.

`--detected-at` is `compare`'s one optional argument, and it is `plan build`'s -- the same argument
for the same reason, so it is stated where its sibling verb states it rather than in a comment
halfway down the file. It fixes the one value in the output a second run cannot otherwise reproduce:
every other byte of a comparison is a function of its five inputs, since a finding's `id` is a digest
of its own content rather than a counter, so with this supplied the whole invocation is
byte-reproducible. That is what an operator assembling an evidence bundle needs and what pinning the
library's clock from a test cannot give them. Omitted, `compare_documents` captures the current
instant once and shares it across every finding of that call. It is passed through verbatim --
validating the timestamp format here would be a second, drifting opinion of what the comparator
accepts. It names no input and asks for no verdict, which is why the properties above still describe
a verb whose inputs are five paths.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from tools.assessment.arxml import loading
from tools.assessment.compare import comparison
from tools.assessment.workbench.cli._arxml_issues import (
    ISSUE_COMPARISON_FINDING,
    ISSUE_COMPARISON_REFUSED,
    ISSUE_COMPARISON_UNVERIFIED_CANDIDATE,
    ISSUE_DOCUMENT_UNREADABLE,
    UNNAMED_DOCUMENT,
)
from tools.assessment.workbench.errors import Issue, Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """`arxml compare` -- M3B-2a's comparison, one candidate document at a time."""
    parser = registrar.add(
        "compare",
        help_text="Compare one document against what a reference contract requires.",
        description=(
            "Compare a single candidate ARXML document against the entities the reference "
            "project contract selects, and report every condition found as a machine-readable "
            "finding. Five inputs, all named on the command line and none taken from a workspace: "
            "the document, the contract, the authored identity map binding the contract's facts to "
            "keys in that document, the schema-validation record establishing what is known about "
            "the document's validity, and the per-test policy. This produces findings and no "
            "verdict: nothing here maps a finding to a criterion or to a gate, and producing "
            "findings is not concluding an assessment."
        ),
        handler=_compare,
    )
    _add_comparison_input_options(parser)
    # Spelled exactly as `plan build`'s is; this module's own docstring says why, where
    # `plan_commands.py` says it for the sibling verb.
    parser.add_argument(
        "--detected-at",
        metavar="TIMESTAMP",
        help=(
            "the RFC 3339 UTC instant every finding this comparison produces is attributed to, "
            "shared by all of them. Supply it to make the run reproducible: two comparisons of the "
            "same five inputs with the same value produce identical bytes. Default: the current "
            "instant, captured once"
        ),
    )


def _add_comparison_input_options(parser: argparse.ArgumentParser) -> None:
    """Add the five inputs of a comparison, every one of them required."""
    parser.add_argument(
        "--candidate",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the document to compare. Exactly one: a comparison is a statement about one "
            "document, and this milestone commits no schema for a collection of them"
        ),
    )
    parser.add_argument(
        "--contract",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the reference project contract to compare against. Its fact manifest is read from "
            "the path the contract itself declares, and the join configuration beside it supplies "
            "the reference-specific knowledge the comparison needs -- so one path names the whole "
            "reference rather than four"
        ),
    )
    parser.add_argument(
        "--identity-map",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the authored map binding each of the contract's facts to a key in the candidate "
            "document. It is not required to be total: a fact bound to nothing is reported "
            "missing, which is what the comparison is for"
        ),
    )
    parser.add_argument(
        "--validation-record",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the record of the official-schema check over the candidate, as `arxml validate` "
            "writes one. Required, and required to describe these exact bytes: a comparison whose "
            "input provenance is unknown is refused rather than performed. A record reporting "
            "'invalid' or 'blocked' does not refuse -- it produces a finding"
        ),
    )
    parser.add_argument(
        "--policy",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the per-test policy: which test case this comparison is run as -- every finding "
            "cites it, so it is checked to name a test case the document declares -- and what to "
            "do about an entity the contract does not select"
        ),
    )


def _compare(args: argparse.Namespace) -> Result:
    """Compare one document against a contract, and report what the comparison produced.

    The whole handler, and it makes exactly one call into the comparator: five paths and an optional
    clock in, one result document out. Everything the comparison decides -- which documents are
    read, how the expected side is derived, what a difference is, which conditions become findings
    and in what order -- is in `tools/assessment/compare/`, where a suite can drive each part on its
    own. A pipeline assembled here would be this module's opinion of what a comparison is, free to
    drift from the one that package's own tests are written against.

    Two refusal classes and one finding class, and the split is the point. `loading.LoadError`
    covers `entities.CandidateLoadError` too, by subclassing, so a hostile candidate is refused here
    by exactly the name and code `read` refuses it by -- one hierarchy, one mapping.
    :class:`comparison.ComparisonError` carries a reason from a closed set, and the *set* decides
    the code: a reason naming the candidate's provenance is one code, every other named refusal is
    the other. Deriving the code from a declared set rather than from a chain of comparisons is what
    keeps a reason added later from silently landing in the wrong bucket.

    A finding is neither: the comparison ran and its result is in the payload. One issue per finding
    is what makes the run exit 1 and what lets the operator running the verb see what it found
    without reading the JSON, exactly as `validate` emits one issue per document that was not
    `valid`. The issue's `location` is the candidate's key **inside the record** rather than the
    path that was given: console output travels, and the directory a document was read from names
    the machine it was read on.
    """
    empty = {"summary": None, "result": None}
    try:
        run = comparison.compare_documents(
            candidate=args.candidate,
            contract=args.contract,
            identity_map=args.identity_map,
            validation_record=args.validation_record,
            policy=args.policy,
            detected_at=args.detected_at,
        )
    except loading.LoadError as exc:
        return Result(
            data=empty,
            issues=(
                Issue(
                    code=ISSUE_DOCUMENT_UNREADABLE,
                    message=f"not read: {exc.reason} -- {exc.detail}",
                    location=args.candidate.name or UNNAMED_DOCUMENT,
                ),
            ),
        )
    except comparison.ComparisonError as exc:
        return Result(
            data=empty,
            issues=(
                Issue(
                    code=(
                        ISSUE_COMPARISON_UNVERIFIED_CANDIDATE
                        if exc.reason in comparison.PROVENANCE_REASONS
                        else ISSUE_COMPARISON_REFUSED
                    ),
                    message=f"not compared: {exc.reason} -- {exc.detail}",
                    location=args.candidate.name or UNNAMED_DOCUMENT,
                ),
            ),
        )
    return Result(
        data={"summary": run.summary, "result": dict(run.result)},
        issues=tuple(
            Issue(
                code=ISSUE_COMPARISON_FINDING,
                message=f"{entry['kind']}: {entry['finding']['description']}",
                location=run.document_key,
            )
            for entry in run.results
        ),
    )
