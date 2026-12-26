"""The report verbs of the `xavet session` group: `compare`, `verdicts` and `report`.

They compare a trial's export against the reference, derive the verdicts the session's records
support, and render or publish the assessment report. The properties the whole group shares are
documented by `session_commands`, which registers this module. Two properties belong to these verbs
alone:

1. **A read never audits, so `report` takes `--actor` with `--publish` and refuses it without.**
   `--publish` selects another service function, as `--confirm` does on `plan review`: a draft is a
   pure read in any session status, and an `--actor` on it would promise an audit entry nobody
   writes. `--confirm` without `--publish` is refused for the same reason, and `--publish` with
   `--out` because a publication writes into the session and nowhere else: `report --out` afterwards
   copies the published files. These are rules about the command line, so each is an
   `argparse.ArgumentError` (exit 2), raised before anything is read. `--publish` **without**
   `--confirm` is the case in point 1 of `session_lifecycle_commands` and not one of them: the
   service refuses it last (`confirmation-required`, exit 1), after whatever is actually wrong with
   the session.

2. **A document may be text output.** `--format text` of `report` is the Markdown itself, byte for
   byte the `assessment-report.md` that `--out` writes, where every other verb prints a summary. The
   issues of such a result go to stderr, so the document can be redirected whole and a publication
   whose commit failed is still not silent. A refusal has no document and prints the ordinary
   summary. `--format json` is the service `Result`, as everywhere, with the document under
   `data.document`.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tools.assessment.workbench import comparison_service, report_service
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the three report verbs to the `session` group, in `--help` order."""
    _register_compare(registrar)
    _register_verdicts(registrar)
    _register_report(registrar)


def _register_compare(registrar: CommandRegistrar) -> None:
    compare = registrar.add(
        "compare",
        help_text="Compare one trial's exported ARXML against the reference, and record it.",
        description=(
            "Run the architecture comparison for one trial and record what it found: the export, its "
            "schema-validation record and the result as evidence, and one comparison record naming "
            "them, in one commit. The policy is derived from the bound test case, and the contract "
            "must be the one the plan was frozen against. Findings are recorded, not refused: an "
            "export with defects is a successful comparison. Only a test case the plan gave this "
            "check, with unmodified reference input, can be compared. A refusal writes nothing."
        ),
        handler=_compare,
    )
    compare.add_argument(
        "--trial", metavar="ID", required=True, help="the trial whose export this is"
    )
    compare.add_argument(
        "--candidate", metavar="PATH", required=True, help="the ARXML document the SUT exported"
    )
    compare.add_argument(
        "--validation-record",
        metavar="PATH",
        required=True,
        help=(
            "the schema-validation record `arxml validate` made of that document. It must describe "
            "these bytes; a `blocked` one is accepted and is reported as a finding"
        ),
    )
    compare.add_argument(
        "--identity-map",
        metavar="PATH",
        required=True,
        help="the authored map from canonical ids to the paths the export uses",
    )
    compare.add_argument(
        "--contract",
        metavar="PATH",
        required=True,
        help=(
            "the reference project contract to compare against. Its reference id, version and fact "
            "manifest must be the ones the plan of record was frozen against"
        ),
    )
    compare.add_argument(
        "--performed-by",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant who ran the comparison. Resolved against the frozen register "
            "by the service, which also holds them to the operator role"
        ),
    )
    compare.add_argument(
        "--recorded-by",
        metavar="ID",
        help="the id of the participant who recorded it, when somebody else did; held to no role",
    )
    compare.add_argument(
        "--supersedes",
        metavar="ID",
        help=(
            "the trial's current comparison, which this one corrects. Required once the trial has "
            "one; the earlier comparison stays on disk, and its evidence is superseded with it"
        ),
    )
    registrar.add_actor(compare)


def _register_verdicts(registrar: CommandRegistrar) -> None:
    registrar.add(
        "verdicts",
        help_text="Show the criterion verdicts and the gate envelope, derived on this read.",
        description=(
            "Show what the session's records support: each criterion's status, verdict, evidence "
            "strength, basis and reasons, the gates, the envelope they force and the procedural "
            "findings. No verb records a verdict; this derives them anew, over a published session "
            "too. Read-only: takes no lock and writes nothing."
        ),
        handler=_verdicts,
    )


def _register_report(registrar: CommandRegistrar) -> None:
    report = registrar.add(
        "report",
        help_text="Render the assessment report, or publish it once with --publish --confirm.",
        description=(
            "Render the assessment report of a session in any status, as a draft until one is "
            "published and as the published document from then on. --format text prints the whole "
            "Markdown document, with any issues on stderr; --format json prints the service result, "
            "with the document under data.document. With --publish, --actor and --confirm, publish "
            "the report of a closed session: the one irreversible act here, refused a second time. "
            "Without --publish this is read-only towards the session and takes no --actor."
        ),
        handler=_report,
    )
    report.add_argument(
        "--out",
        metavar="DIR",
        help=(
            "also write assessment-report.json and assessment-report.md into this directory, which "
            "must be outside the session. Not with --publish, which writes into the session itself"
        ),
    )
    report.add_argument(
        "--publish",
        action="store_true",
        help="publish the report as this session's immutable one; requires --actor and --confirm",
    )
    report.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "authorize the publication; without it the session is inspected and nothing is written. "
            "Checked last, and only meaningful with --publish"
        ),
    )
    registrar.add_actor(report, required=False)
    report.set_defaults(text_document="markdown")


def _compare(args: argparse.Namespace) -> Result:
    return comparison_service.run_comparison(
        args.workspace,
        trial_ref=args.trial,
        candidate=args.candidate,
        validation_record=args.validation_record,
        identity_map=args.identity_map,
        contract=args.contract,
        performed_by=args.performed_by,
        actor=args.actor,
        recorded_by=args.recorded_by,
        supersedes=args.supersedes,
    )


def _verdicts(args: argparse.Namespace) -> Result:
    return report_service.get_verdicts_view(args.workspace)


def _report(args: argparse.Namespace) -> Result:
    """Render, or publish with `--publish` (module docstring, point 1)."""
    if args.publish:
        if args.actor is None:
            raise argparse.ArgumentError(
                None, "--publish requires --actor: a published report names who signed it off"
            )
        if args.out is not None:
            raise argparse.ArgumentError(
                None,
                "--out is not allowed with --publish, which writes into the session; "
                "`session report --out DIR` afterwards copies the published files",
            )
        return report_service.publish_report(
            args.workspace, actor=args.actor, confirmed=args.confirm
        )
    for option, given in (("--actor", args.actor is not None), ("--confirm", args.confirm)):
        if given:
            raise argparse.ArgumentError(
                None,
                f"{option} is only allowed with --publish: rendering a draft is a read, which "
                "records nobody and confirms nothing",
            )
    return report_service.render_report(args.workspace, out=args.out)
