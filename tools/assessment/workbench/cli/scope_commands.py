"""`xavet scope` -- show the assessment scope the imported SUT profile resolves to.

One verb, one service call:

- `show` -> :func:`scope_service.get_scope_view`

`scope_service` is already the smallest service in the workbench -- load the profile, call the frozen
M2a resolver, return what it returned -- and this group is the CLI's half of that same discipline.
Three properties are worth stating because they are the ones easy to lose from here:

1. **The resolver's four key names reach the caller unmodified.** `layers_in_scope`,
   `per_layer_operations`, `applicable_criteria`, `applicable_gates`
   (:data:`scope_service.SCOPE_KEYS`) are what M1/M2's fixtures, `reference_selector` and M2Db's
   protocol all already use. The plan's round-5 review caught a draft that had shortened two of
   them to `criteria`/`gates`; `--format json` emits the service `Result`'s own serialization byte
   for byte, so there is no place here for a rename, a flattening or a "convenient" extra count to
   appear -- and `test_cli_scope.py` asserts the exact key set rather than "some scope data is
   present". Note in particular that the scope lives at `data["scope"]`, *not* spread across the top
   level of `data`, which also carries `profile_id`.
2. **A pure read, so no `--actor` and no `--confirm`.** Task 17's convention is that `--actor` is a
   required per-verb option on every *mutating* verb, because an audited operation must be
   attributable to a named assessor. `get_scope_view` takes no lock, writes nothing and appends no
   audit entry -- there is no operation to attribute and nothing to authorize, so demanding either
   flag here would be theatre that made the CLI's own signal ("this verb writes") meaningless.
3. **A workspace with no profile yet is an ordinary issue, not an exception.** `get_scope_view`
   reports `profile-not-imported` (Task 9's code, reused rather than given a scope-flavoured
   synonym) and this group returns that `Result` untouched, so it renders like any other failure and
   exits 1.

Per the Task 16 convention, `scope_service` is called through the **module attribute**, never
through a name imported from it, so a test spy on `scope_service.get_scope_view` is actually the
function this module calls.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import scope_service
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the single `scope` verb to the command tree (Task 16's registration convention)."""
    registrar.add(
        "show",
        help_text="Show the assessment scope resolved from the imported SUT profile.",
        description=(
            "Resolve and show the assessment scope of the SUT profile the workspace has imported: "
            "the layers in scope, the operations per layer, and the applicable criteria and gates. "
            "Read-only, and recomputed from the profile on record on every call -- re-importing a "
            "different profile changes what this reports, with no cache to invalidate."
        ),
        handler=_show,
    )


def _show(args: argparse.Namespace) -> Result:
    return scope_service.get_scope_view(args.workspace)
