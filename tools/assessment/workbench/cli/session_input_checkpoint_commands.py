"""The input-checkpoint verbs of the `xavet session` group: `input-checkpoint-start`, `input-fact`
and `input-checkpoint-close`.

They record which of the reference facts the bound plan selects reached the SUT. The properties the
whole group shares are documented by `session_commands`, which registers this module. One property
belongs to these verbs alone:

1. **The input checkpoint is built by three verbs, and none of them takes `--confirm`.** No
   supported workflow requires hand-editing a machine-readable artifact, which is why
   the inventory is assembled by `input-checkpoint-start`, `input-fact` and
   `input-checkpoint-close` rather than handed over as a file -- exactly as the trial record is.
   The two lifecycle verbs take **no id**: there is one input checkpoint per session and they act
   on the current one, so a `--checkpoint` here would be an option with one legal value. And no
   `--confirm`, unlike `trial-close`: what the close ends is one record's own lifecycle, and an
   input checkpoint is re-runnable by superseding it, so nothing it does becomes unrecordable --
   the consequential act this session builds towards is `session close`. `--state` takes its
   `choices` from `input_checkpoint_service.input_checkpoint_states()`, the treatment of a closed
   vocabulary set in point 1 of `session_evidence_commands`; `--canonical-id`, `--evidence`,
   `--tolerance-claim`, `--expected-sut-id`, `--mapping-rule`, `--performed-by`, `--recorded-by`
   and `--supersedes` carry none, because what the bound manifest selects, what limitations the
   bundle declared before scope freeze and what this session holds are none of them readable when
   the parser is built. Every rule *between* those options is the service's for the reason in point
   3 of `session_commands` -- "an `expected_sut_id` or a `mapping_rule`, and both together is not a
   contradiction", "at least one evidence reference", and "a `tolerance_claim` for `accepted-lossy`
   and for no other state" are `tools/assessment/input_checkpoint.py`'s table, reported as
   `input-fact-invalid` / `input-fact-tolerance-invalid`. `--tolerance-claim` is the one value this
   module *assembles*: it is written `<layer>/<operation>` and handed over as the `{layer,
   operation}` pair M2's frozen `coverage_gap` shape carries, which is the treatment of
   `declared_independence` in point 4 of `session_commands` -- the CLI builds the object, and the
   service is what decides whether the pair names a limitation the frozen bundle actually declared.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Optional

from tools.assessment.workbench import input_checkpoint_service
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the three input-checkpoint verbs to the `session` group, in `--help` order."""
    _register_input_checkpoint_start(registrar)
    _register_input_fact(registrar)
    _register_input_checkpoint_close(registrar)


def _register_input_checkpoint_start(registrar: CommandRegistrar) -> None:
    input_checkpoint_start = registrar.add(
        "input-checkpoint-start",
        help_text="Seed the session's manifest-backed inventory of the reference facts.",
        description=(
            "Begin the input checkpoint: one entry per reference fact the bound plan's "
            "reference_input_manifest selects, each seeded with that fact's canonical id, layer, "
            "fact kind and content digest and no observed state. The manifest is read through the "
            "plan binding, so a bundle edited after the freeze is refused rather than silently "
            "producing a different inventory -- and the manifest is what decides how much must be "
            "answered before the checkpoint can close."
        ),
        handler=_input_checkpoint_start,
    )
    input_checkpoint_start.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant conducting the input checkpoint. Resolved against the "
            "frozen register by the service, which also holds them to the operator role"
        ),
    )
    input_checkpoint_start.add_argument(
        "--supersedes",
        metavar="ID",
        help=(
            "the input-checkpoint id of an earlier inventory this run replaces. A re-run is a new "
            "record seeded afresh, which becomes the session's current input checkpoint; both stay "
            "tracked and on disk, because an earlier audit entry names the bytes of the old one. "
            "It must name the record that is currently in force"
        ),
    )
    registrar.add_actor(input_checkpoint_start)


def _register_input_fact(registrar: CommandRegistrar) -> None:
    input_fact = registrar.add(
        "input-fact",
        help_text="Record what the operator observed of one selected reference fact in the SUT.",
        description=(
            "Answer one entry of the session's current input checkpoint: whether the reference "
            "fact reached the SUT exactly, with a declared and accepted loss, not at all, or in a "
            "form nothing could inspect -- together with the SUT-native id it was found under (or "
            "the rule that produces it), how it was inspected, and the evidence that shows it. A "
            "canonical id the bound manifest does not select is refused: the manifest decides what "
            "must be answered, not the operator's memory."
        ),
        handler=_input_fact,
    )
    input_fact.add_argument(
        "--canonical-id",
        metavar="ID",
        required=True,
        help=(
            "the canonical id of the reference fact being answered. Checked against the bound "
            "reference_input_manifest by the service, so it is the frozen bundle that answers"
        ),
    )
    input_fact.add_argument(
        "--state",
        required=True,
        choices=list(input_checkpoint_service.input_checkpoint_states()),
        help="what the operator observed of this fact in the SUT",
    )
    input_fact.add_argument(
        "--inspection-method",
        metavar="TEXT",
        required=True,
        help=(
            "how the fact was inspected in the SUT. Required whatever the state, 'exact' included: "
            "'we looked and it was there' is not reproducible unless it says how it was looked at"
        ),
    )
    _add_input_fact_mapping_options(input_fact)
    input_fact.add_argument(
        "--evidence",
        metavar="ID",
        action="append",
        dest="evidence_refs",
        help=(
            "the intake id of an evidence item supporting this observation; repeat for several. "
            "Every state needs at least one -- the service refuses a fact without one -- and "
            "nothing here restricts the kind: what an item may be relied on for is the "
            "admissibility rules' answer, derived on every read"
        ),
    )
    input_fact.add_argument(
        "--recorded-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who made this observation. Resolved against the frozen "
            "register by the service, and held to the operator role the methodology's own "
            "seven-step flow names for the input checkpoint"
        ),
    )
    input_fact.add_argument("--note", metavar="TEXT", help="optional note on this observation")
    registrar.add_actor(input_fact)


def _add_input_fact_mapping_options(input_fact: argparse.ArgumentParser) -> None:
    """Add the options that say how the fact maps into the SUT and which declared loss it took."""
    input_fact.add_argument(
        "--expected-sut-id",
        metavar="ID",
        help=(
            "the SUT-native id this reference fact was expected under. Give this, or "
            "--mapping-rule, or both -- a rule and the id it produced for this fact are different "
            "facts, and recording each is not a contradiction. Neither is a service refusal"
        ),
    )
    input_fact.add_argument(
        "--mapping-rule",
        metavar="TEXT",
        help=(
            "the one-to-one canonical-to-SUT mapping rule this fact's id follows, where the test "
            "does not make exact naming part of the oracle"
        ),
    )
    input_fact.add_argument(
        "--tolerance-claim",
        metavar="LAYER/OPERATION",
        help=(
            "for --state accepted-lossy: the layer/operation claim pair of a coverage_gaps[] entry "
            "the frozen bundle declares, which is what makes the loss one declared before scope "
            "freeze. The frozen coverage_gap shape carries no id, so the pair is the reference; "
            "every matching gap's reason is copied into the record verbatim. Required for that "
            "state and refused for the others, by the service"
        ),
    )


def _register_input_checkpoint_close(registrar: CommandRegistrar) -> None:
    input_checkpoint_close = registrar.add(
        "input-checkpoint-close",
        help_text="Close the input checkpoint, once every selected fact has been answered.",
        description=(
            "Close this session's input checkpoint and report what the observed states mean: a "
            "missing fact is a transfer or preparation failure, an uninspectable one leaves the "
            "tests that depend on it blocked. Refuses while any selected fact is unrecorded and "
            "names every one, which is the whole of what makes this a manifest-backed control "
            "rather than a generic checkbox. Terminal for that record; a re-run of the inventory "
            "is a new one started with --supersedes."
        ),
        handler=_input_checkpoint_close,
    )
    registrar.add_actor(input_checkpoint_close)


def _input_checkpoint_start(args: argparse.Namespace) -> Result:
    return input_checkpoint_service.start_input_checkpoint(
        args.workspace,
        performed_by=args.performed_by,
        actor=args.actor,
        supersedes=args.supersedes,
    )


def _tolerance_claim(value: Optional[str]) -> Optional[dict[str, str]]:
    """`--tolerance-claim`'s `<layer>/<operation>` text as the pair the record carries, or `None`.

    Assembled here and validated *there*, exactly as
    `session_setup_commands._add_participant` assembles `declared_independence`: `{layer,
    operation}` is the shape M2's frozen `coverage_gap` declares its claim in, and whether the pair
    names a limitation the frozen bundle actually carries is the service's question -- it holds the
    manifest, which is not readable when the parser is built.

    A value with no separator keeps the whole text as the `layer` and supplies no `operation`, so
    the half that is missing stays missing and the service reports it as a malformed claim rather
    than as something else. Nothing about such a command line is *wrong*, which is why it is a
    refusal (exit 1) and not an `argparse` usage error.
    """
    if value is None:
        return None
    layer, separator, operation = value.partition("/")
    claim = {"layer": layer}
    if separator:
        claim["operation"] = operation
    return claim


def _input_fact(args: argparse.Namespace) -> Result:
    return input_checkpoint_service.record_input_fact(
        args.workspace,
        canonical_id=args.canonical_id,
        state=args.state,
        inspection_method=args.inspection_method,
        evidence_refs=list(args.evidence_refs or ()),
        recorded_by=args.recorded_by,
        actor=args.actor,
        expected_sut_id=args.expected_sut_id,
        mapping_rule=args.mapping_rule,
        tolerance_claim=_tolerance_claim(args.tolerance_claim),
        note=args.note,
    )


def _input_checkpoint_close(args: argparse.Namespace) -> Result:
    return input_checkpoint_service.close_input_checkpoint(args.workspace, actor=args.actor)
