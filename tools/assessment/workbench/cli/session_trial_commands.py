"""The trial verbs of the `xavet session` group: `trial-start`, `trial-action` and `trial-close`.

They record one operator attempt at one test case of the bound plan. The properties the whole group
shares are documented by `session_commands`, which registers this module. One property belongs to
these verbs alone:

1. **`trial-close` is the only trial verb that takes `--confirm`.** Closing is terminal for that
   trial -- `trial-action` refuses with `trial-closed` afterwards -- and consequential actions
   require explicit confirmation, so it follows `open` and `repair` exactly: without the
   flag the service refuses with `confirmation-required` and writes nothing. `trial-start` and
   `trial-action` are additive and correctable by appending, exactly like `add-participant` and
   `declare`, and take none. Its review pair -- `--reviewed-by` with one of
   `--execution-independent` / `--not-execution-independent` -- is optional as a whole and required
   together, and the half-given case is the *service's* refusal (`review-incomplete`, exit 1) for
   the reason in point 3 of `session_commands`, which is why the flags are not an `argparse` group
   `--reviewed-by` requires.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import trial_service
from tools.assessment.workbench.cli import _session_options
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the three trial verbs to the `session` group, in the order `--help` lists them."""
    _register_trial_start(registrar)
    _register_trial_action(registrar)
    _register_trial_close(registrar)


def _register_trial_start(registrar: CommandRegistrar) -> None:
    trial_start = registrar.add(
        "trial-start",
        help_text="Begin one operator attempt at one test case of the bound plan.",
        description=(
            "Begin one trial: an operator attempt at one test case of the frozen plan of record. "
            "The record opens on the initial state `session open` froze -- the configuration "
            "baseline and the developer instructions the test case names -- and is built up from "
            "here by `trial-action` and closed by `trial-close`. A re-attempt is a new trial, not "
            "an edit of the old one."
        ),
        handler=_trial_start,
    )
    trial_start.add_argument(
        "--test-case",
        metavar="ID",
        required=True,
        help=(
            "the id of the test case being attempted. Checked against the bound plan of record by "
            "the service, so it is the frozen plan that answers and not the operator's memory"
        ),
    )
    trial_start.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant performing the trial. Resolved against the frozen register "
            "by the service, which also holds them to the operator role"
        ),
    )
    trial_start.add_argument(
        "--note", metavar="TEXT", help="optional note on the initial state this trial opens against"
    )
    registrar.add_actor(trial_start)


def _register_trial_action(registrar: CommandRegistrar) -> None:
    trial_action = registrar.add(
        "trial-action",
        help_text="Append one operator action, and the SUT's response, to an open trial.",
        description=(
            "Append one action to an open trial: what the operator did and how the system under "
            "test responded. The sequence number is assigned by the service, so the record's "
            "actions stay dense and 1-based however the commands were issued."
        ),
        handler=_trial_action,
    )
    trial_action.add_argument(
        "--trial", metavar="ID", required=True, help="the trial this action belongs to"
    )
    trial_action.add_argument(
        "--action", metavar="TEXT", required=True, help="what the operator did"
    )
    trial_action.add_argument(
        "--response", metavar="TEXT", required=True, help="how the system under test responded"
    )
    trial_action.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who performed this action. Need not be the trial's own: "
            "the work may be split between several people, and the protocol records who performed "
            "every action"
        ),
    )
    trial_action.add_argument(
        "--evidence",
        metavar="ID",
        action="append",
        dest="evidence_refs",
        help=(
            "the intake id of an evidence item this action produced; repeat for several. Each is "
            "checked to name an intake this session holds"
        ),
    )
    trial_action.add_argument("--note", metavar="TEXT", help="optional note on this action")
    registrar.add_actor(trial_action)


def _register_trial_close(registrar: CommandRegistrar) -> None:
    trial_close = registrar.add(
        "trial-close",
        help_text="Close a trial on its observed final state. Requires --confirm.",
        description=(
            "Close one trial on the state the operator observed at the end of it, recording any "
            "deviations from the instructions and the review when there was one. Terminal for that "
            "trial: no further action can be recorded against it afterwards, and a further attempt "
            "at the same test case is a new trial. Requires --confirm."
        ),
        handler=_trial_close,
    )
    trial_close.add_argument("--trial", metavar="ID", required=True, help="the trial to close")
    trial_close.add_argument(
        "--final-state",
        metavar="TEXT",
        required=True,
        help="the state the operator observed at the end of the trial",
    )
    trial_close.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who observed the final state. The observation is an "
            "operator act exactly as an action is, and is held to the same role"
        ),
    )
    trial_close.add_argument(
        "--deviation",
        metavar="TEXT",
        action="append",
        dest="deviations",
        help="a departure from the instructions as followed; repeat for several",
    )
    _session_options.add_review_pair(trial_close, subject="trial")
    trial_close.add_argument(
        "--confirm",
        action="store_true",
        help="authorize the close; without it the trial is summarized and nothing is written",
    )
    registrar.add_actor(trial_close)


def _trial_start(args: argparse.Namespace) -> Result:
    return trial_service.start_trial(
        args.workspace,
        test_case_ref=args.test_case,
        performed_by=args.performed_by,
        actor=args.actor,
        note=args.note,
    )


def _trial_action(args: argparse.Namespace) -> Result:
    return trial_service.record_action(
        args.workspace,
        trial_id=args.trial,
        action=args.action,
        response=args.response,
        performed_by=args.performed_by,
        actor=args.actor,
        evidence_refs=list(args.evidence_refs or ()),
        note=args.note,
    )


def _trial_close(args: argparse.Namespace) -> Result:
    return trial_service.close_trial(
        args.workspace,
        trial_id=args.trial,
        final_state=args.final_state,
        performed_by=args.performed_by,
        actor=args.actor,
        deviations=list(args.deviations or ()),
        reviewed_by=args.reviewed_by,
        execution_independent=args.execution_independent,
        confirmed=args.confirm,
    )
