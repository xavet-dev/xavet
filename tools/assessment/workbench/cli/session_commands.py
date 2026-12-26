"""`xavet session` -- conduct an assessment against a frozen plan of record.

Twenty-four verbs, one service call each:

- `init`                   -> :func:`session_service.init_session`
- `add-participant`        -> :func:`participant_service.add_participant`
- `correct-participant`    -> :func:`participant_service.correct_participant`
- `declare`                -> :func:`declaration_service.declare`
- `open`                   -> :func:`session_service.open_session`
- `trial-start`            -> :func:`trial_service.start_trial`
- `trial-action`           -> :func:`trial_service.record_action`
- `trial-close`            -> :func:`trial_service.close_trial`
- `evidence-add`           -> :func:`evidence_service.add_evidence`
- `evidence-show`          -> :func:`evidence_service.get_evidence_view`
- `input-checkpoint-start` -> :func:`input_checkpoint_service.start_input_checkpoint`
- `input-fact`             -> :func:`input_checkpoint_service.record_input_fact`
- `input-checkpoint-close` -> :func:`input_checkpoint_service.close_input_checkpoint`
- `checkpoint`             -> :func:`checkpoint_service.record_checkpoint`
- `evidence-resolve`       -> :func:`resolution_service.record_resolution`
- `gate-record`            -> :func:`gate_service.record_gate`
- `checkpoint-show`        -> :func:`checkpoint_view_service.get_checkpoint_view`
- `compare`                -> :func:`comparison_service.run_comparison`
- `verdicts`               -> :func:`report_service.get_verdicts_view`
- `report`                 -> :func:`report_service.render_report`, or
  :func:`report_service.publish_report` with `--publish`
- `close`                  -> :func:`session_close_service.close_session`
- `show`                   -> :func:`session_view_service.get_session_view`
- `validate`               -> :func:`session_view_service.validate_session`
- `repair`                 -> :func:`session_repair_service.repair_session`

Five properties of this group are decisions rather than defaults. Each verb module documents the
properties of its own verbs; these five apply to more than one module:

1. **`add-participant` is one word.** `CommandRegistrar.add` registers exactly one verb level and no
   existing group nests, so `session participant add` would mean teaching the registrar nested
   subparsers, re-attaching the shared `--format`/`--workspace` parents at the new level, and being
   the only group in the tree shaped that way. The hyphenated verb costs nothing.

2. **`-w/--workspace` is reused as the session root.** It already means "the root", maps 1:1 onto
   every service function's `root`, and is attached to every parser in the tree; a second root flag
   would be two ways to say one thing. Its help text says both kinds.

3. **The kind/ref pairing is the service's rule, not `argparse`'s.** `--ref` is optional at the
   parser level and the service refuses a `developer-instructions` without one, or a
   `configuration-baseline` with one, as `declaration-ref-invalid` (exit 1). A cross-argument rule
   expressed in two places is a rule with two spellings, and the service's is the one the protocol
   and any later front end reach.

4. **The independence pair is assembled by the verb module and validated by the *service*.**
   `declared_independence` is an object with two required fields, so the handler builds it from the
   flags and hands it over; `participant.schema.json` -- M1's, frozen -- is what decides whether it
   is well-formed. The CLI contains no assessment logic.

5. **`--actor` and `--performed-by` are different facts and are two options.** `--actor` names who
   ran the command and is what the audit trail records; it is on every verb that writes, including
   those that run before any register exists. `--performed-by` names a **participant id**, resolved
   by the service against the register `session open` froze and held to the `operator` role the
   trial record requires. It carries no `argparse` `choices` for that reason: the register is not
   readable when the parser is built, and a cross-record rule expressed in two places is a rule with
   two spellings. An unregistered id is a service refusal (exit 1), never a usage error.

Per M2Da's Task 16 convention, `session_service`, `participant_service`, `declaration_service`,
`trial_service`, `evidence_service`, `input_checkpoint_service`, `checkpoint_service`,
`resolution_service`, `gate_service`, `checkpoint_view_service`, `comparison_service`,
`report_service`, `session_view_service`, `session_close_service` and `session_repair_service` are
called through the **module attribute**, never through a name imported from them, so a test spy on
`trial_service.start_trial` is the function the verb module calls.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tools.assessment.workbench.cli import (
    session_evidence_commands,
    session_input_checkpoint_commands,
    session_lifecycle_commands,
    session_outcome_commands,
    session_report_commands,
    session_setup_commands,
    session_trial_commands,
)

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the twenty-four flat `session` verbs to the command tree."""
    session_setup_commands.register(registrar)
    session_trial_commands.register(registrar)
    session_evidence_commands.register(registrar)
    session_input_checkpoint_commands.register(registrar)
    session_outcome_commands.register(registrar)
    session_report_commands.register(registrar)
    session_lifecycle_commands.register(registrar)
