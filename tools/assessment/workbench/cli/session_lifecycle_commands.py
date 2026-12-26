"""The lifecycle verbs of the `xavet session` group: `close`, `show`, `validate` and `repair`.

They end a session, show and diagnose it, and finish an interrupted commit of it. The properties the
whole group shares are documented by `session_commands`, which registers this module. One property
belongs to these verbs alone:

1. **`close` is the session's consequential act and the only one of the six verbs M3A-2b Task 17
   added -- here, in `session_outcome_commands` and in `session_setup_commands` -- that takes
   `--confirm`.** It follows `open` exactly -- without the flag the session is inspected, nothing is
   written, and the refusal carries the pre-transition summary, so an assessor who confirmed an
   unclosable session is told what is actually wrong with it rather than that they forgot a flag.
   `checkpoint`, `evidence-resolve` and `gate-record` take none: each is correctable by recording
   another, which is how a `Blocked` checkpoint becomes a `Pass` after a resolution, and the rule on
   explicit confirmation does not reach an act that becomes unrecordable nowhere. `checkpoint-show`
   reads and takes neither `--confirm` nor `--actor`.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import (
    session_close_service,
    session_repair_service,
    session_view_service,
)
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the four lifecycle verbs to the `session` group, in `--help` order."""
    _register_close(registrar)
    _register_show(registrar)
    _register_validate(registrar)
    _register_repair(registrar)


def _register_close(registrar: CommandRegistrar) -> None:
    close = registrar.add(
        "close",
        help_text="Record that this session's assessment is complete. Requires --confirm.",
        description=(
            "Close the session: its last transition and the counterpart of `open` at the other "
            "end of the recording phase. Judged against the bound plan rather than against a "
            "feeling -- the input checkpoint must be closed, no trial may still be in progress, "
            "every control point of every test case a trial was attempted for must have a "
            "recorded outcome, every trial whose export `session compare` can decide must have its "
            "comparison, and every current outcome must still be supportable by the "
            "evidence base: a recorded status the rules no longer carry, one resting on "
            "evidence that has since come into conflict, or a Pass the trial's comparison "
            "contradicts, refuses the close, and so does evidence that is damaged or missing and "
            "that no other item supersedes, because closing is "
            "the one act that takes the correction away. `session show` reports every check "
            "without attempting the close. Terminal: there is no re-opening, and the remedy for a "
            "session closed in error is a new session against the same frozen plan. Every read "
            "surface keeps working afterwards. Requires --confirm."
        ),
        handler=_close,
    )
    close.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "authorize the transition; without it the session is inspected and nothing is "
            "written. Checked last, so an assessor who confirmed an unclosable session is told "
            "what is actually wrong with it"
        ),
    )
    close.add_argument(
        "--accept-outstanding-gates",
        action="store_true",
        help=(
            "close although gates are still unrecorded or do not cover the planned scope, or the "
            "gate envelope cannot be derived; without it such a --confirm refuses with "
            "gates-outstanding and names them"
        ),
    )
    registrar.add_actor(close)


def _register_show(registrar: CommandRegistrar) -> None:
    registrar.add(
        "show",
        help_text="Show the session, its participant register and its declarations.",
        description=(
            "Show the session's descriptor, the participant register, the recorded developer "
            "declarations, how many records of each kind it holds, whether its report is published "
            "and which of the checks of `close` hold. Read-only: takes no lock and writes nothing."
        ),
        handler=_show,
    )


def _register_validate(registrar: CommandRegistrar) -> None:
    registrar.add(
        "validate",
        help_text="Diagnose a session. Never writes.",
        description=(
            "Diagnose the session: its tracked objects, whether its plan binding still verifies, "
            "what a repair would fix, and who holds the write lock. Strictly read-only -- not even "
            "the transient lock file is created -- so it is safe to run against a session another "
            "operation is writing."
        ),
        handler=_validate,
    )


def _register_repair(registrar: CommandRegistrar) -> None:
    repair = registrar.add(
        "repair",
        help_text="Finish an interrupted session commit.",
        description=(
            "Catch the audit trail up after an operation was interrupted between its manifest "
            "replace and its audit append, and adopt this session's own report when its publication "
            "was interrupted before the commit. Set a status that an earlier copy of the manifest "
            "put back to the one the session had reached. The recovered entry names the assessor who "
            "performed the original operation, never whoever runs the repair. Requires --confirm "
            "to write."
        ),
        handler=_repair,
    )
    repair.add_argument(
        "--confirm",
        action="store_true",
        help="apply the repair; without it the diagnosis is reported and nothing is written",
    )
    registrar.add_actor(repair)


def _close(args: argparse.Namespace) -> Result:
    return session_close_service.close_session(
        args.workspace,
        actor=args.actor,
        confirmed=args.confirm,
        accept_outstanding_gates=args.accept_outstanding_gates,
    )


def _show(args: argparse.Namespace) -> Result:
    return session_view_service.get_session_view(args.workspace)


def _validate(args: argparse.Namespace) -> Result:
    return session_view_service.validate_session(args.workspace)


def _repair(args: argparse.Namespace) -> Result:
    return session_repair_service.repair_session(
        args.workspace, actor=args.actor, confirmed=args.confirm
    )
