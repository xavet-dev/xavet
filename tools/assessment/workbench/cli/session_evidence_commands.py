"""The evidence verbs of the `xavet session` group: `evidence-add` and `evidence-show`.

They take artifacts into the session and show what it holds. `evidence-resolve` is not one of them:
it records a resolution through `resolution_service`. The properties the whole group shares are
documented by `session_commands`, which registers this module. One property belongs to these verbs
alone:

1. **`evidence-add`'s closed sets are read from the vocabulary; its ids are not.** `--kind`,
   `--source` and `--completeness` take their `choices` from
   `evidence_service.evidence_kinds()` / `evidence_sources()` /
   `evidence_completeness_values()`, exactly as `declare`'s `--kind` takes them from
   `session_service.declaration_kinds()`: those sets are closed, both schemas `$ref` them, and a
   value outside one could only ever be a service refusal about a document the assessor never asked
   to see. `--collected-by`, `--trial`, `--checkpoint` and `--supersedes` carry no `choices` for
   the reason in point 5 of `session_commands` -- they name a participant, a trial, a recorded
   control-point outcome and an earlier intake this *session* holds, none of which is readable when
   the parser is built.
   `--checkpoint` is also the one option here `argparse` cannot state the arity of: it names exactly
   one outcome, and a second occurrence is refused as a usage error rather than silently discarding
   the first (`_session_options.one_checkpoint`), because the same flag on `gate-record` *is*
   repeatable.
   `--artifact-digest` is passed through untouched: it is the digest of the SUT artifact the claim
   is *about*, its `sha256:` shape is pinned by the schema, and there is nothing in the session it
   could be checked against until a checkpoint names the artifact -- which `checkpoint
   --subject-artifact-digest` now does. And `--completeness` stays optional here although a `log`
   requires one, because that is a relation between two arguments and the service answers it as
   `evidence-completeness-missing`.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import evidence_service
from tools.assessment.workbench.cli import _session_options
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the two evidence verbs to the `session` group, in the order `--help` lists them."""
    _register_evidence_add(registrar)
    _register_evidence_show(registrar)


def _register_evidence_add(registrar: CommandRegistrar) -> None:
    evidence_add = registrar.add(
        "evidence-add",
        help_text="Take one artifact into the session as evidence, bytes and all.",
        description=(
            "Copy an artifact's bytes into the session and record the intake beside them: what it "
            "is, where it came from, who collected it, and what it is bound to. The bytes are "
            "copied in rather than pointed at, so what was relied on stays re-checkable after the "
            "machine it came from is gone. Nothing is refused for being weak evidence -- a "
            "SUT-produced item with no completeness qualifier is recorded with what it is, and its "
            "admissibility is derived from that on every read."
        ),
        handler=_evidence_add,
    )
    evidence_add.add_argument(
        "--kind",
        required=True,
        choices=list(evidence_service.evidence_kinds()),
        help="what kind of artifact this evidence item is",
    )
    evidence_add.add_argument(
        "--file",
        metavar="PATH",
        required=True,
        help="the artifact to take in; any format, any name. Its bytes are copied into the session",
    )
    evidence_add.add_argument(
        "--source",
        required=True,
        choices=list(evidence_service.evidence_sources()),
        help=(
            "where this item came from, independently of what kind of artifact it is. The fact "
            "claim-relative precedence turns on: a SUT-produced item is corroborating only"
        ),
    )
    evidence_add.add_argument(
        "--collected-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant answerable for this artifact. Resolved against the frozen "
            "register by the service, and held to no role: anyone may hand over an artifact, "
            "including the SUT developer, which is what --source sut is for"
        ),
    )
    _add_evidence_binding_options(evidence_add)
    registrar.add_actor(evidence_add)


def _add_evidence_binding_options(evidence_add: argparse.ArgumentParser) -> None:
    """Add the options that say what an intake is bound to, how complete it is and what it corrects."""
    evidence_add.add_argument(
        "--trial",
        metavar="ID",
        help=(
            "the trial this item was collected during, when it was one. Optional: gate evidence is "
            "session-level rather than per-trial, and an item bound to no trial is recorded as "
            "such rather than refused"
        ),
    )
    evidence_add.add_argument(
        "--completeness",
        choices=list(evidence_service.evidence_completeness_values()),
        help=(
            "whether this item covers the whole of what it claims to. Required by the service for "
            "--kind log, because only a completeness-qualified log governs whether an operation ran"
        ),
    )
    evidence_add.add_argument(
        "--artifact-digest",
        metavar="DIGEST",
        help=(
            "the sha256: digest of the SUT artifact this item is evidence *about* -- a different "
            "fact from the digest of the evidence file itself, which the session computes. "
            "Recorded as given and checked against nothing until a checkpoint names the artifact"
        ),
    )
    evidence_add.add_argument(
        "--checkpoint",
        metavar="ID",
        action="append",
        help=(
            "the recorded checkpoint this item was collected *for*, when it was collected for one. "
            "Optional, and for one flow: evidence gathered against an already-recorded checkpoint, "
            "typically for the re-record that supersedes a Blocked one after a resolution. The "
            "first-record flow never carries it -- the chk- id is minted at record time and cannot "
            "be cited before it exists -- so an item bound to no checkpoint is the common case and "
            "is recorded as such rather than refused. May be given once: a second occurrence is a "
            "usage error rather than a silently discarded first one"
        ),
    )
    evidence_add.add_argument(
        "--supersedes",
        metavar="ID",
        help=(
            "the intake id of an earlier item this one corrects. Both stay on disk and in the "
            "manifest -- evidence is never deleted, because an earlier audit entry names it -- and "
            "the superseded one is reported as such by every read. Refused for an item that a trial's "
            "current comparison filed: `session compare --supersedes` replaces those"
        ),
    )


def _register_evidence_show(registrar: CommandRegistrar) -> None:
    evidence_show = registrar.add(
        "evidence-show",
        help_text="Show the session's evidence, with admissibility derived and conflicts named.",
        description=(
            "Show what this session holds as evidence: each item with its admissibility derived "
            "from the recorded facts at read time, whether a later intake supersedes it, and the "
            "conflicts the precedence rules leave unresolved. Decides nothing -- a claim belongs "
            "to a checkpoint -- and shows what the rules would say. Read-only: takes no lock and "
            "writes nothing."
        ),
        handler=_evidence_show,
    )
    evidence_show.add_argument(
        "--trial",
        metavar="ID",
        help=(
            "show only the evidence bound to this trial. An id this session tracks no trial for is "
            "refused rather than shown as an empty list"
        ),
    )


def _evidence_add(args: argparse.Namespace) -> Result:
    return evidence_service.add_evidence(
        args.workspace,
        kind=args.kind,
        file=args.file,
        source=args.source,
        collected_by=args.collected_by,
        actor=args.actor,
        trial_ref=args.trial,
        completeness=args.completeness,
        artifact_digest=args.artifact_digest,
        checkpoint_ref=_session_options.one_checkpoint(args.checkpoint),
        supersedes=args.supersedes,
    )


def _evidence_show(args: argparse.Namespace) -> Result:
    return evidence_service.get_evidence_view(args.workspace, trial_ref=args.trial)
