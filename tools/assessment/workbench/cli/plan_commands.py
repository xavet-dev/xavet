"""`xavet plan` -- build, review and freeze the assessment plan.

Three verbs over the workspace's whole terminal lifecycle, and **four** service calls, because
`review` is the one verb whose two forms are two different functions:

- `build` -> :func:`plan_service.build_plan`
- `review` -> :func:`plan_service.get_plan_review_view` (a pure read)
- `review --confirm --actor NAME` -> :func:`plan_service.review_plan` (the state transition)
- `freeze [--confirm] --actor NAME` -> :func:`plan_freeze_service.freeze_plan`

This is the group where the CLI's exit codes stop being a formality, because `plan freeze` is the
only command in the workbench that publishes something immutable. Five properties are load-bearing:

1. **`plan review` without `--confirm` mutates nothing, and it is a different function -- not the
   same one with a flag turned off.** `get_plan_review_view` takes no lock, writes not even the lock
   file, and takes no `actor` because there is no operation to attribute. Looking at a plan and
   accepting it are separate acts; the plan's round-1 review found a draft in which the review view
   *was* the transition, so a freshly built, never-examined bundle could be frozen. Splitting them
   here is the CLI's half of that fix.
2. **`--actor` and `--confirm` on `review` are supplied together or not at all.** Task 17's
   convention makes `--actor` required on every *mutating* verb, and `review` is mutating only in
   its confirmed form -- a conditional `argparse` cannot express. So the pairing is checked here and
   either half alone is refused as `review-mode-invalid` (exit 1, nothing touched), rather than the
   two ways a CLI usually gets this wrong: confirming under an invented identity, or silently
   discarding an `--actor` an assessor typed **believing it was confirming a review**. Refusing the
   half-supplied pair is the same discipline `intake import-reference` applies to its own
   half-supplied materialized pair, under a deliberately parallel code.
3. **`plan freeze` always takes `--actor`, with or without `--confirm`.** Unlike `review`, both
   forms are one function: `freeze_plan(confirmed=False)` is a *refusal by the service*, reported
   with its own `confirmation-required` issue after every substantive precondition has been checked,
   not a read-only preview invented here. So the verb is mutating-shaped in both forms and demands
   an identity in both. Note the consequence, which is deliberate: on a workspace that is not
   freezable for some *other* reason, `plan freeze` without `--confirm` reports that other reason --
   `plan-not-reviewed`, `stale-review`, a bundle integrity issue -- because `confirmed` is checked
   **last**, so an assessor who confirmed an unfreezable bundle is told what is actually wrong with
   it instead of that they forgot a flag.
4. **The four freeze exit codes are the service's state machine, reported unchanged.** Ordered as
   `freeze_plan` itself orders them (`status == "frozen"` **first**):

   - already frozen, current content unchanged -> **exit 0**, `idempotent: true`, nothing written.
     Not exit 1: re-freezing a frozen, unchanged workspace is the operation already having succeeded,
     and a script that runs `plan freeze --confirm` twice must not see a failure the second time.
     The plan's round-2 review found a draft whose service ordering made this branch unreachable
     while a CLI test demanded it; the tests beside this module are the CLI-level proof that the
     contradiction is gone.
   - already frozen, current content drifted -> **exit 1**, `freeze-conflict`, `frozen/` untouched.
   - not yet frozen, `--confirm` absent or a precondition unmet -> **exit 1**, nothing written.
   - not yet frozen, everything satisfied -> **exit 0**, the bundle published.
5. **No `--arxml-resolver`, on `build` or anywhere else.** Resolving ARXML selectors needs a
   callable, and accepting one on a command line means importing caller-named code, which is
   never allowed. `intake import-reference`'s materialized mode is what makes the flag
   unnecessary rather than merely missing: the imported package already carries the resolved facts,
   so an ARXML-dependent, architecture-scope profile is buildable through this CLI end to end.

`--detected-at` is `build`'s one optional argument and exists for reproducibility: it fixes the
`detected_at` every derived `finding_attribution` entry carries, so two builds of the same profile
and reference material are byte-identical. Omitted, `build_plan` captures the current instant once
and shares it across every finding of that call. It is passed through verbatim -- validating the
timestamp format here would be a second, drifting opinion of what the service accepts.

Per the Task 16 convention, `plan_service` and `plan_freeze_service` are called through their
**module attributes**, never through names imported from them, so a test spy on
`plan_freeze_service.freeze_plan` is actually the function this module calls.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import plan_freeze_service, plan_service
from tools.assessment.workbench.errors import Result, WorkbenchError

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar

#: The issue code `review` refuses a half-supplied `--actor`/`--confirm` pair under, named after
#: `intake import-reference`'s `reference-mode-invalid` because it is the same kind of refusal: a
#: combination `argparse` cannot express, rejected explicitly rather than half-honoured.
REVIEW_MODE_INVALID = "review-mode-invalid"


def register(registrar: CommandRegistrar) -> None:
    """Add the three `plan` verbs to the command tree (Task 16's registration convention)."""
    build_parser = registrar.add(
        "build",
        help_text="Build the six-artifact assessment bundle from the imported profile and reference.",
        description=(
            "Build the assessment plan and its five companion artifacts from the profile and "
            "reference material this workspace has imported, and record them as the workspace's "
            "generated content. Whichever intake mode was used is what the build follows; no "
            "resolver implementation is ever loaded. Refused once the workspace is frozen."
        ),
        handler=_build,
    )
    registrar.add_actor(build_parser, required=True)
    build_parser.add_argument(
        "--detected-at",
        metavar="TIMESTAMP",
        help=(
            "the RFC 3339 UTC instant every derived finding is attributed to, shared by all of "
            "them. Supply it to make the build reproducible: two builds of the same profile and "
            "reference material with the same value are byte-identical. Default: the current "
            "instant, captured once"
        ),
    )

    review_parser = registrar.add(
        "review",
        help_text="Show the built bundle and everything wrong with it; --confirm to accept it.",
        description=(
            "Without --confirm, show the built bundle -- every artifact's content, hash and tracked "
            "path -- together with every integrity, freshness and cross-document problem found in "
            "it, changing nothing. With --confirm and --actor, record that named assessor's "
            "explicit acceptance of exactly that content, which is what a later freeze is checked "
            "against. A bundle with any issue at all cannot be confirmed, and rebuilding a plan "
            "invalidates the review of the bundle it replaced."
        ),
        handler=_review,
    )
    registrar.add_actor(review_parser, required=False)
    review_parser.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "record an explicit acceptance of the bundle as it stands (requires --actor). Without "
            "this flag the bundle is only shown and nothing is written."
        ),
    )

    freeze_parser = registrar.add(
        "freeze",
        help_text="Publish the reviewed bundle as the immutable plan of record (requires --confirm).",
        description=(
            "Publish the confirmed bundle as this workspace's immutable plan of record and close "
            "the workspace to every further change. Requires a prior review of exactly the content "
            "being frozen. Without --confirm nothing is published and the reason the freeze would "
            "or would not proceed is reported instead. Re-running against an already-frozen, "
            "unchanged workspace succeeds without writing anything; against one whose generated "
            "content has since drifted it reports a conflict and leaves the published bundle alone."
        ),
        handler=_freeze,
    )
    registrar.add_actor(freeze_parser, required=True)
    freeze_parser.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "authorize publication. Without this flag nothing is published and the workspace is "
            "left exactly as it was."
        ),
    )


def _build(args: argparse.Namespace) -> Result:
    return plan_service.build_plan(args.workspace, actor=args.actor, detected_at=args.detected_at)


def _review(args: argparse.Namespace) -> Result:
    """Show the bundle, or -- given both halves of the confirmation pair -- record its acceptance.

    The two halves are checked before either service function is reached, so a rejected pairing
    touches nothing at all: no lock, no read, no manifest (module docstring, point 2).
    """
    if args.confirm and args.actor is None:
        return WorkbenchError(
            code=REVIEW_MODE_INVALID,
            message=(
                "--confirm records an explicit assessor confirmation in this workspace's audit "
                "trail, so it requires --actor: a confirmation nobody is named for is not a "
                "confirmation. Nothing was read or written."
            ),
            location="--actor",
        ).as_result()
    if args.actor is not None and not args.confirm:
        return WorkbenchError(
            code=REVIEW_MODE_INVALID,
            message=(
                "--actor names the assessor confirming this bundle, so it requires --confirm. "
                "Re-run with --confirm to record the confirmation, or without --actor to only "
                "show the bundle. Nothing was read or written."
            ),
            location="--confirm",
        ).as_result()

    if args.confirm:
        return plan_service.review_plan(args.workspace, actor=args.actor, confirmed=True)
    return plan_service.get_plan_review_view(args.workspace)


def _freeze(args: argparse.Namespace) -> Result:
    return plan_freeze_service.freeze_plan(args.workspace, actor=args.actor, confirmed=args.confirm)
