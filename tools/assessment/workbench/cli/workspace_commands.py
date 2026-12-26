"""`xavet workspace` -- create, inspect, diagnose and repair a workspace.

Four verbs, four one-line service calls, and deliberately no logic of its own:

- `init` -> :func:`workspace.init_workspace`
- `show` -> :func:`workspace.open_workspace`
- `validate` -> :func:`workspace.validate_workspace`
- `repair` -> :func:`workspace_repair.repair_workspace`

Every handler translates a parsed namespace into exactly one service call and returns what that call
returned. Nothing here inspects a `Result`, decides an exit code, re-orders issues or adds a field:
`main.py` owns the exit-code contract and `_output.py` owns rendering, so `--format json` emits the
service `Result`'s own serialization byte for byte. That is what makes M2Db's extension -- which
will call these same functions directly -- and M2Dc's parity tests a comparison of two callers of
one implementation rather than of two implementations.

Three properties are worth stating because they are easy to break from here:

1. **`--confirm` is an authorization boundary, not a hint.** `repair_workspace` rewrites a manifest
   and appends to an audit log, so the roadmap requires an explicit confirmation; the flag is an
   `argparse` `store_true`, which is what makes `confirmed` arrive as a real `bool`. The service
   layer compares it with `is True`, so a stringly-typed value could not authorize the repair even
   if one got this far -- but the flag is declared here so that it never can.
2. **`validate` is read-only and offers no way to become otherwise.** It takes no `--confirm` and no
   `--actor`, because a diagnosis performs no operation there would be anyone to attribute or
   anything to authorize. Diagnose with `validate`, then act with `repair`.
3. **Every mutating verb requires `--actor`, and there is no default.** Both `init` and `repair`
   write an audit entry naming who performed the operation; inventing an identity from the
   environment would put an unverified name into the assessment record, and the roadmap requires
   consequential assessor actions to be *attributable*. Omitting it is an ordinary usage error
   (exit 2), before anything touches the filesystem.

Per the Task 16 convention, `workspace` and `workspace_repair` are called through the **module
attribute**, never through names imported from them, so a test spy on
`workspace_repair.repair_workspace` is actually the function this module calls.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import workspace, workspace_repair
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the four `workspace` verbs to the command tree (Task 16's registration convention)."""
    init_parser = registrar.add(
        "init",
        help_text="Create a new assessment workspace.",
        description=(
            "Create a new assessment workspace: the lifecycle subdirectories and a first, already-"
            "audited workspace.yaml. Refuses a directory that already holds a workspace or that "
            "holds anything else."
        ),
        handler=_init,
    )
    registrar.add_actor(init_parser)

    registrar.add(
        "show",
        help_text="Show the workspace descriptor: version, status, tracked objects, last operation.",
        handler=_show,
    )

    registrar.add(
        "validate",
        help_text="Diagnose the workspace. Read-only: reports inconsistencies, never fixes them.",
        description=(
            "Diagnose the workspace and report every inconsistency found, together with the repairs "
            "'workspace repair' would apply. Strictly read-only: this command never writes."
        ),
        handler=_validate,
    )

    repair_parser = registrar.add(
        "repair",
        help_text="Fix what 'workspace validate' diagnosed (requires --confirm).",
        description=(
            "Fix the inconsistencies 'workspace validate' reports: catch the audit trail up with an "
            "interrupted operation, and adopt a published-but-uncommitted freeze. Rewrites the "
            "manifest and appends to the audit log, so it requires --confirm; without it, nothing "
            "is changed and the repairs that would be applied are reported instead."
        ),
        handler=_repair,
    )
    registrar.add_actor(repair_parser)
    repair_parser.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "authorize the repair. Without this flag the command reports what it would do and "
            "changes nothing."
        ),
    )


def _init(args: argparse.Namespace) -> Result:
    return workspace.init_workspace(args.workspace, actor=args.actor)


def _show(args: argparse.Namespace) -> Result:
    return workspace.open_workspace(args.workspace)


def _validate(args: argparse.Namespace) -> Result:
    return workspace.validate_workspace(args.workspace)


def _repair(args: argparse.Namespace) -> Result:
    return workspace_repair.repair_workspace(
        args.workspace, actor=args.actor, confirmed=args.confirm
    )
