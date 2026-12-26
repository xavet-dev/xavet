"""The outcome verbs of the `xavet session` group: `checkpoint`, `evidence-resolve`, `gate-record`
and `checkpoint-show`.

They record what the session's trials and evidence mean for the assessment, and show it. The
properties the whole group shares are documented by `session_commands`, which registers this module.
Two properties belong to these verbs alone:

1. **The four closed sets the recording verbs offer are the vocabulary's; everything they cite is
   not.** `checkpoint --status` / `--claim-type`, `evidence-resolve --basis` and `gate-record
   --gate` take their `choices` from `checkpoint_service.checkpoint_statuses()` /
   `checkpoint_service.claim_types()` / `resolution_service.resolution_bases()` /
   `gate_service.gate_ids()`, the treatment of a closed set in point 1 of
   `session_evidence_commands`. `--trial`, `--evidence`, `--resolution`, `--checkpoint`,
   `--supersedes`, `--governing`, `--conflict-first`, `--conflict-second`,
   `--subject-artifact-digest`, `--performed-by`, `--recorded-by` and `--resolved-by` carry none,
   for the reason in point 5 of `session_commands`: what this *session* holds and who is in the
   frozen register are not readable when the parser is built. `--control-point` is the one
   in-between: `type=int` is a **conversion**, not a rule -- which indexes exist is the bound plan's
   answer and arrives as `control-point-unknown` (exit 1), while a value that is not a number at all
   is a usage error, because something about that command line is genuinely wrong.

2. **`--scope` is assembled here and validated there**, which is the treatment in point 4 of
   `session_commands` a third time. A gate determination's `affected_scope` is a list of
   `{use_case_id, layer?, operation?}` entries, so each `--scope` is written
   `<use_case_id>[/<layer>[/<operation>]]` and split on the first two separators; whether the result
   is a usable factual basis is `gates.py`'s question and arrives as `gate-invalid` (exit 1) -- an
   entry with no `use_case_id`, and no `--scope` at all, both reach it. `--evidence` is optional
   here for the same reason it is on `input-fact`: "a passed gate must prove what scope was checked
   and on what basis" is `to_observation`'s own rule, and a `required=True` would be a second
   spelling of it that made the reason unreachable.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, cast

from tools.assessment.workbench import (
    checkpoint_service,
    checkpoint_view_service,
    gate_service,
    resolution_service,
)
from tools.assessment.workbench.cli import _session_options
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the four outcome verbs to the `session` group, in `--help` order."""
    _register_checkpoint(registrar)
    _register_evidence_resolve(registrar)
    _register_gate_record(registrar)
    _register_checkpoint_show(registrar)


def _register_checkpoint(registrar: CommandRegistrar) -> None:
    checkpoint = registrar.add(
        "checkpoint",
        help_text="Record what one control point of one test case of one trial actually did.",
        description=(
            "Record one control-point outcome: what the operator observed at one control point of "
            "the test case a trial is an attempt at, together with the evidence it rests on. The "
            "control point is identified by its index into the bound plan's own control_points, "
            "so which ones exist is the frozen plan's answer. A checkpoint whose cited evidence "
            "carries an unresolved conflict may not be recorded Pass -- the conflict answer is "
            "derived from the recorded facts and never supplied -- and neither may one no "
            "admissible evidence governs. A correction is a new record carrying --supersedes."
        ),
        handler=_checkpoint,
    )
    checkpoint.add_argument(
        "--trial",
        metavar="ID",
        required=True,
        help="the trial whose control point this record answers",
    )
    checkpoint.add_argument(
        "--control-point",
        metavar="INDEX",
        type=int,
        required=True,
        help=(
            "the index of the control point in the bound test case's control_points -- 0 is the "
            "first. An index outside them is a service refusal (control-point-unknown), because "
            "how many there are is the plan of record's answer and not the operator's"
        ),
    )
    checkpoint.add_argument(
        "--status",
        required=True,
        choices=list(checkpoint_service.checkpoint_statuses()),
        help="the outcome the operator observed at this control point",
    )
    checkpoint.add_argument(
        "--claim-type",
        required=True,
        choices=list(checkpoint_service.claim_types()),
        help=(
            "what the cited evidence is offered as evidence *of*. Evidence precedence is "
            "claim-relative rather than a universal ranking, so there is no admissibility answer "
            "without one"
        ),
    )
    checkpoint.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who performed the observation. Resolved against the frozen "
            "register by the service, which also holds them to the operator role"
        ),
    )
    checkpoint.add_argument(
        "--recorded-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who recorded it. A different fact from --performed-by and "
            "held to no role: recording an observation is not itself an SUT operation"
        ),
    )
    _add_checkpoint_basis_options(checkpoint)
    registrar.add_actor(checkpoint)


def _add_checkpoint_basis_options(checkpoint: argparse.ArgumentParser) -> None:
    """Add the options that say what the outcome rests on, who reviewed it and what it corrects."""
    checkpoint.add_argument(
        "--evidence",
        metavar="ID",
        action="append",
        dest="evidence_refs",
        help=(
            "the intake id of an evidence item this checkpoint rests on; repeat for several. "
            "These are exactly what the conflict answer is derived over -- a Pass needs one of "
            "them to govern the claim -- and each is checked to name an intake this session holds"
        ),
    )
    checkpoint.add_argument(
        "--resolution",
        metavar="ID",
        action="append",
        dest="resolution_refs",
        help=(
            "the id of a recorded conflict resolution this record cites; repeat for several. A "
            "subject-mismatch resolution covers its pair and is what lets a re-record reach Pass; "
            "an unresolvable one pins this record to Blocked"
        ),
    )
    checkpoint.add_argument(
        "--subject-artifact-digest",
        metavar="DIGEST",
        help=(
            "the sha256: digest of the SUT artifact this checkpoint's claim is about. Optional "
            "here and required by a later subject-mismatch resolution citing this record: it is "
            "the fact the service checks such a resolution against. Supplying it can also REFUSE "
            "this command: a Pass whose governing evidence is bound to a different digest is "
            "checkpoint-subject-mismatch, because the outcome would rest on evidence about "
            "another state of the artifact than the record says it is about"
        ),
    )
    _session_options.add_review_pair(checkpoint, subject="observation")
    checkpoint.add_argument(
        "--supersedes",
        metavar="ID",
        help=(
            "the checkpoint record this one corrects -- typically the Blocked one made before a "
            "conflict was resolved. Both stay tracked and on disk, and the whole chain is one "
            "control-point outcome under correction, so evidence bound to any id in it binds here"
        ),
    )
    checkpoint.add_argument("--note", metavar="TEXT", help="optional note on this observation")


def _register_evidence_resolve(registrar: CommandRegistrar) -> None:
    evidence_resolve = registrar.add(
        "evidence-resolve",
        help_text="Record an assessor's resolution of one evidence conflict.",
        description=(
            "Record how one conflict between two equally authoritative admissible items -- two "
            "that bind different artifact digests for the same claim -- was resolved, against the "
            "checkpoint whose claim it is about. The conflict is verified rather than accepted: "
            "unless the rules currently report the named pair as unresolved for that checkpoint, "
            "this refuses. So is the basis -- subject-mismatch requires exactly one of the pair to "
            "bind the checkpoint's subject digest -- and there are deliberately only two, because "
            "an instrument whose operator may assert a conflict away fails the standard it applies "
            "to the SUT. Nothing here edits the checkpoint: the correction is a new record of it."
        ),
        handler=_evidence_resolve,
    )
    evidence_resolve.add_argument(
        "--checkpoint",
        metavar="ID",
        action="append",
        required=True,
        help=(
            "the recorded checkpoint whose conflict this resolves. The claim being resolved is "
            "that checkpoint's, copied from it rather than supplied, so the two cannot drift. May "
            "be given once: a second occurrence is a usage error rather than a silently discarded "
            "first one"
        ),
    )
    evidence_resolve.add_argument(
        "--conflict-first",
        metavar="ID",
        required=True,
        help="one of the two conflicting intakes, as the precedence rules report the pair",
    )
    evidence_resolve.add_argument(
        "--conflict-second",
        metavar="ID",
        required=True,
        help=(
            "the other. The pair is matched whichever way round it is named -- a conflict between "
            "two items is one conflict -- and written back in the rules' own reported order"
        ),
    )
    evidence_resolve.add_argument(
        "--basis",
        required=True,
        choices=list(resolution_service.resolution_bases()),
        help="on what basis the conflict was resolved; each is verified rather than accepted",
    )
    evidence_resolve.add_argument(
        "--rationale",
        metavar="TEXT",
        required=True,
        help=(
            "why. Required for both bases: an unresolvable record with none says only that "
            "someone gave up, and a subject-mismatch record with none leaves a reader of the two "
            "digests unable to tell which state the claim was about"
        ),
    )
    evidence_resolve.add_argument(
        "--governing",
        metavar="ID",
        help=(
            "for --basis subject-mismatch: which of the pair binds the checkpoint's subject "
            "digest. Verified against the digests rather than taken on trust -- a nomination they "
            "do not bear out is refused, and the field records the outcome of a check"
        ),
    )
    evidence_resolve.add_argument(
        "--resolved-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who resolved it. Resolved against the frozen register by "
            "the service, and held to no role"
        ),
    )
    registrar.add_actor(evidence_resolve)


def _register_gate_record(registrar: CommandRegistrar) -> None:
    gate_record = registrar.add(
        "gate-record",
        help_text="Record one G0-G5 gate determination made in this session.",
        description=(
            "Record a mandatory-gate determination: which gate, whether it triggered, over what "
            "scope, on what reason, and on which recorded control-point outcomes it rests. The "
            "caller states the observed factual basis and nothing else -- the gate's effect, its "
            "decision-state cap and its dependent-test consequence are looked up from the frozen "
            "gate catalog and can be supplied by no argument here. Every determination this "
            "records is on the executed basis, and a passed gate must prove what scope was checked "
            "and on what basis, so it needs its evidence exactly as a triggered one does."
        ),
        handler=_gate_record,
    )
    gate_record.add_argument(
        "--gate",
        required=True,
        choices=list(gate_service.gate_ids()),
        help="which of the minimum mandatory gates this determination is about",
    )
    gate_triggered = gate_record.add_mutually_exclusive_group(required=True)
    gate_triggered.add_argument(
        "--triggered",
        action="store_true",
        help="the gate's condition was met and its on_trigger effect applies",
    )
    gate_triggered.add_argument(
        "--not-triggered",
        dest="triggered",
        action="store_false",
        help="the gate was checked and held, so its on_pass effect applies",
    )
    gate_record.add_argument(
        "--scope",
        metavar="USE_CASE[/LAYER[/OPERATION]]",
        action="append",
        dest="affected_scope",
        help=(
            "one entry of the scope this determination was made over; repeat for several. Written "
            "use case first, optionally narrowed to a layer and an operation. A determination that "
            "checked nothing is refused by the gate rules (gate-invalid), which is also what "
            "answers an entry naming no use case"
        ),
    )
    gate_record.add_argument(
        "--reason",
        metavar="TEXT",
        required=True,
        help="what was observed that makes this determination true",
    )
    _add_gate_reference_options(gate_record)
    gate_record.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who made the determination. Resolved against the frozen "
            "register by the service, and held to no role: nothing states one for judging a gate"
        ),
    )
    gate_record.add_argument(
        "--recorded-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who ran the recording act. Resolved against the frozen "
            "register and held to no role: nothing states one for recording, and the register is "
            "frozen, so a rule guessed here could never be relaxed"
        ),
    )
    _session_options.add_review_pair(gate_record, subject="determination")
    registrar.add_actor(gate_record)


def _add_gate_reference_options(gate_record: argparse.ArgumentParser) -> None:
    """Add the options that name the records the determination rests on and the tests it affects."""
    gate_record.add_argument(
        "--evidence",
        metavar="ID",
        action="append",
        dest="evidence_refs",
        help=(
            "the intake id of an evidence item this determination rests on; repeat for several. "
            "At least one is required -- by the gate rules, not by this parser -- because a "
            "passed gate must prove what scope was checked and on what basis, not only a "
            "rejected one"
        ),
    )
    gate_record.add_argument(
        "--checkpoint",
        metavar="ID",
        action="append",
        dest="checkpoint_refs",
        help=(
            "a recorded control-point outcome this determination rests on; repeat for several. "
            "May be none: G0's independent-path check is made against the SUT's operator-invocable "
            "surface rather than against any test case"
        ),
    )
    gate_record.add_argument(
        "--dependent-test",
        metavar="REF",
        action="append",
        dest="dependent_test_refs",
        help=(
            "a test whose result this gate's triggered effect makes dependent; repeat for "
            "several. Required by the one gate whose triggered effect carries dependent_tests, "
            "and never consulted for the others -- which of those it is, is the gate catalog's "
            "answer"
        ),
    )


def _register_checkpoint_show(registrar: CommandRegistrar) -> None:
    checkpoint_show = registrar.add(
        "checkpoint-show",
        help_text="Show what this session has judged, with the rules re-derived on this read.",
        description=(
            "Show the session's input checkpoint with what its observed states mean, its recorded "
            "control-point outcomes with the conflict answer derived over the evidence each cites "
            "and over the evidence bound to its trial now, its recorded resolutions, its gate "
            "determinations and its comparisons, each finding with the criteria it bears on. Every "
            "derived value is computed on this read and stored nowhere, so a later rule change "
            "cannot be silently contradicted by a stored one -- and a conflict that arrived after "
            "a record was made is flagged rather than allowed to invalidate it. "
            "Read-only: takes no lock and writes nothing."
        ),
        handler=_checkpoint_show,
    )
    checkpoint_show.add_argument(
        "--trial",
        metavar="ID",
        help=(
            "show only the checkpoints and comparisons of this trial, and the resolutions that "
            "cite those checkpoints. The input checkpoint and the gate determinations do not "
            "narrow: the first is about the manifest and the second is session-level. Nor does the "
            "issue of a comparison that cannot be read. An id this session tracks no trial for is "
            "refused rather than shown as an empty view"
        ),
    )


def _checkpoint(args: argparse.Namespace) -> Result:
    return checkpoint_service.record_checkpoint(
        args.workspace,
        trial_ref=args.trial,
        control_point_index=args.control_point,
        status=args.status,
        claim_type=args.claim_type,
        performed_by=args.performed_by,
        recorded_by=args.recorded_by,
        actor=args.actor,
        evidence_refs=list(args.evidence_refs or ()),
        resolution_refs=list(args.resolution_refs or ()),
        subject_artifact_digest=args.subject_artifact_digest,
        reviewed_by=args.reviewed_by,
        execution_independent=args.execution_independent,
        supersedes=args.supersedes,
        note=args.note,
    )


def _evidence_resolve(args: argparse.Namespace) -> Result:
    return resolution_service.record_resolution(
        args.workspace,
        # a required option
        checkpoint_ref=cast(str, _session_options.one_checkpoint(args.checkpoint)),
        conflict_first=args.conflict_first,
        conflict_second=args.conflict_second,
        basis=args.basis,
        rationale=args.rationale,
        resolved_by=args.resolved_by,
        actor=args.actor,
        governing=args.governing,
    )


def _scope_entry(value: str) -> dict[str, str]:
    """One `--scope` value as the `{use_case_id, layer?, operation?}` entry the observation carries.

    Assembled here and validated *there*, exactly as
    `session_input_checkpoint_commands._tolerance_claim` assembles the claim pair and
    `session_setup_commands._add_participant` the independence object:
    `gate-observation.schema.json`'s `scope_entry` is what the shape has to satisfy, and `gates.py`
    is what refuses an entry naming no use case -- which it does for a caller of the service as well
    as for a command line, so the rule has one spelling.

    Split on the first two separators, so an operation containing one keeps it, and the halves that
    were not written stay absent rather than becoming empty strings: a scope narrowed to a layer and
    a scope narrowed to a layer and an operation are different statements, and only the parts
    actually given are recorded.
    """
    use_case_id, separator, rest = value.partition("/")
    entry = {"use_case_id": use_case_id}
    if not separator:
        return entry
    layer, separator, operation = rest.partition("/")
    entry["layer"] = layer
    if separator:
        entry["operation"] = operation
    return entry


def _gate_record(args: argparse.Namespace) -> Result:
    return gate_service.record_gate(
        args.workspace,
        gate_id=args.gate,
        triggered=args.triggered,
        affected_scope=[_scope_entry(value) for value in args.affected_scope or ()],
        reason=args.reason,
        evidence_refs=list(args.evidence_refs or ()),
        performed_by=args.performed_by,
        recorded_by=args.recorded_by,
        actor=args.actor,
        checkpoint_refs=list(args.checkpoint_refs or ()),
        # `None` rather than `[]` when none were named: `record_gate` hands this to `gates.py`,
        # where "no refs" and "an empty list of refs" are the caller's two different statements
        # about the one gate whose triggered effect needs them.
        dependent_test_refs=(
            None if args.dependent_test_refs is None else list(args.dependent_test_refs)
        ),
        reviewed_by=args.reviewed_by,
        execution_independent=args.execution_independent,
    )


def _checkpoint_show(args: argparse.Namespace) -> Result:
    return checkpoint_view_service.get_checkpoint_view(args.workspace, trial_ref=args.trial)
