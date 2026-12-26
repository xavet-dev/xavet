"""The `validate` verb of the `xavet arxml` group: check documents against the official schema.

What the whole group shares is documented by `arxml_commands`, which registers this module.

Five properties of `validate` are load-bearing, and each is the CLI's half of a decision made further
down.

1. **One run over several documents yields one record.** `--file` is repeatable and the whole
   invocation produces a single aggregate: a record is the result of one run against one schema, and
   letting its documents disagree about which schema validated them would make the aggregate
   meaningless. The record is built and printed whether or not `--out-record` is given -- omitting
   the flag is a dry run, not a different computation.

2. **A missing declaration is a usage error, never a default.** Once a schema directory resolves,
   the entry, the release and the source label are all required, because a default here would
   fabricate provenance: `valid` means *valid against the release the operator named* and nothing
   stronger. The condition and the wording both come from
   :func:`~tools.assessment.arxml.schema_source.resolve_schema_source` -- it is the one place that
   knows which option is undeclared and whether a directory resolved at all -- and this module only
   adds the names of its own flags to it. Reported by raising `argparse.ArgumentError`, which
   `cli/main.py` turns into the ordinary exit 2.

3. **No schema configured at all is an answer, not an error.** It is `blocked` /
   `schema-unavailable`: the record is still written, still names every document and still carries
   each document's digest, because "we tried and could not" is exactly the evidence gate `G4` acts
   on and a silent skip is what the roadmap forbids. That is the path CI exercises on every run,
   since CI has neither the schema nor the optional extra.

4. **The exit code is the run's worst outcome.** `valid` alone exits 0; anything else exits 1
   through the ordinary `Result`-carrying-issues path, one issue per document that was not `valid`
   so that a mixed run names *which* document failed and which was merely blocked. Those issues come
   from the **run**, never from the record, so a record that could not be built or written degrades
   the record alone: the verdicts the run computed are reported either way, and the failure to write
   is its own separate issue rather than a silence that swallows every answer beside it.

5. **Nothing here quotes the schema.** The issues carry this project's own vocabulary -- an outcome,
   a blocked reason, a violation count and the release the operator declared -- and the `detail` a
   refusal travels with is written in the same words. No validator message and no fragment of a
   schema document reaches console output, for the same reason neither may reach a finding.

Document keys are relative to the **current directory**, because the record is committed beside the
documents it describes and a key nobody else can resolve is worse than no record at all. A document
outside it is never filed under an absolute path -- with `--out-record` that is a reported failure to
write the record, and without one there is no record to commit and the run simply reports its
verdicts without it.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional

from tools.assessment.arxml import record, schema_source, schema_validation
from tools.assessment.workbench.cli._arxml_issues import (
    ISSUE_DOCUMENT_INVALID,
    ISSUE_RECORD_UNWRITABLE,
    ISSUE_VALIDATION_BLOCKED,
)
from tools.assessment.workbench.errors import Issue, Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar

#: Appended to the resolver's own wording when a declaration is missing or unusable, so the message
#: names this command's flags as well as the environment variables. The *decision* stays where it
#: was made; only the spelling of the options is added here, because only this module knows them.
#: Phrased to fit both cases the resolver reports this way -- an option not supplied at all, and an
#: entry supplied in a form no record could carry.
_DECLARATION_REQUIRED = (
    "once a schema directory is configured, --schema-entry, --schema-release and --schema-source "
    "must each be supplied, and supplied usably: a default or a guess would fabricate the "
    "provenance the record exists to hold"
)


def register(registrar: CommandRegistrar) -> None:
    """`arxml validate` -- M3B-1a's official-schema check."""
    parser = registrar.add(
        "validate",
        help_text="Check documents against the official schema the operator supplies.",
        description=(
            "Check one or more documents against the official schema named by trusted "
            "configuration -- an explicit option or its own environment variable, never a "
            "workspace file and never anything derived from assessed content. One invocation "
            "produces one record covering every document it was given, with the digest of each "
            "document and of every file in the resolved import closure. The outcome is 'valid', "
            "'invalid' or 'blocked'; 'valid' means valid against the release the operator named, "
            "which is why that release is never guessed."
        ),
        handler=_validate,
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "a document to check. Repeatable: one run over several documents yields one record, "
            "because a record is the result of a single run against a single schema"
        ),
    )
    parser.add_argument(
        "--schema-dir",
        type=Path,
        metavar="DIR",
        help=(
            "the directory holding the official schema, which is never committed to this "
            f"repository (default: the {schema_source.ENV_SCHEMA_DIR} environment variable; with "
            "neither, the run is blocked rather than skipped)"
        ),
    )
    parser.add_argument(
        "--schema-entry",
        metavar="PATH",
        help=(
            "the entry document of the schema, as a path relative to the schema directory "
            f"(default: the {schema_source.ENV_SCHEMA_ENTRY} environment variable). Never guessed "
            "from the directory's contents: a directory holding several releases is a normal "
            "working state"
        ),
    )
    parser.add_argument(
        "--schema-release",
        metavar="NAME",
        help=(
            "the release the schema is, in the operator's own words, e.g. 'AUTOSAR R22-11' "
            f"(default: the {schema_source.ENV_SCHEMA_RELEASE} environment variable). Recorded "
            "verbatim and never inferred from the documents, which declare no release"
        ),
    )
    parser.add_argument(
        "--schema-source",
        metavar="LABEL",
        help=(
            "where that schema came from, in the operator's own words (default: the "
            f"{schema_source.ENV_SCHEMA_SOURCE} environment variable)"
        ),
    )
    parser.add_argument(
        "--out-record",
        type=Path,
        metavar="PATH",
        help=(
            "write the record to this path in its canonical form. Omitted, the same record is "
            "printed and nothing is written"
        ),
    )


def _validate(args: argparse.Namespace) -> Result:
    """Run one validation over every `--file`, and return the record it produced.

    The resolution is performed here rather than left to
    :func:`~tools.assessment.arxml.schema_validation.validate_documents` because it is what
    distinguishes "no schema was configured" -- an answer, recorded as `blocked` -- from "a schema
    directory was configured and the operator did not say which release it is", which is a usage
    error and must not reach a record at all. Only the resolver knows the difference, and asking it
    is cheaper than restating its rules here. The answer is then *handed on* rather than thrown
    away: resolving twice would walk the whole import closure twice per invocation, parsing and
    hashing every file of a real release for a result that was already in hand.

    **The verdicts survive a record that cannot be built or written.** They are reported from the
    run itself, so an unwritable output path or a document that has no repository-relative key
    degrades the *record* and nothing else: the outcome of every document, and the exit code the
    worst of them earns, are reported either way. Throwing them away would be the worse failure --
    the run was performed, the answers exist, and an exit 1 carrying only "the record could not be
    written" is indistinguishable from an exit 1 meaning `invalid`.

    The repo-relative key rule is a rule about a **committed** artifact, so it is enforced where the
    record is committed: with `--out-record`, a document that cannot be keyed is reported as
    :data:`ISSUE_RECORD_UNWRITABLE`. Without it there is nothing to commit, no key anyone has to
    resolve, and the printed payload simply carries no record -- the summary and the per-document
    issues say everything the run established.

    That silence belongs to **that one refusal** and to nothing else. Every other way a record can
    fail to build says the record itself is unusable rather than unnameable, so it is reported with
    or without `--out-record`; and a record that built and then could not be *written* is still
    printed, because it was correctly computed and the failure was the path, not the answer.
    """
    resolution = schema_source.resolve_schema_source(
        schema_dir=args.schema_dir,
        entry=args.schema_entry,
        release=args.schema_release,
        source_label=args.schema_source,
    )
    if (
        resolution.reason == schema_source.REASON_SCHEMA_UNAVAILABLE
        and resolution.directory is not None
    ):
        raise argparse.ArgumentError(None, f"{resolution.detail}. {_DECLARATION_REQUIRED}")

    run = schema_validation.validate_documents(args.files, resolution=resolution)
    base_dir = Path.cwd()
    issues = _issues(run, base_dir)

    built: Optional[Mapping[str, Any]] = None
    written: Optional[Path] = None
    try:
        built = record.build_record(run, base_dir=base_dir)
    except record.DocumentKeyError as exc:
        # The one benign refusal: a document outside the directory the keys are stated against. It
        # matters only where something is being committed, so it is an issue with `--out-record`
        # and silence without one -- there is no record to commit and no key anyone has to resolve.
        if args.out_record is not None:
            issues.append(Issue(code=ISSUE_RECORD_UNWRITABLE, message=str(exc)))
    except record.RecordError as exc:
        # Every other build failure says the record itself is unusable -- two documents keyed alike
        # with disagreeing outcomes, a document validated against another schema, a record that
        # fails its own committed schema. None of those is a normal working state, so each is
        # reported whether or not a file was going to be written: exiting 0 with `record: null` and
        # no message would hide a defect in this project's own code behind a dry run.
        issues.append(Issue(code=ISSUE_RECORD_UNWRITABLE, message=str(exc)))
    else:
        if args.out_record is not None:
            try:
                written = record.write_record(built, args.out_record)
            except record.RecordError as exc:
                # The record was computed; only the writing failed. It stays in the printed payload
                # -- discarding a correctly built record because a path could not be written would
                # throw away the very answer the operator can still copy out by hand.
                issues.append(Issue(code=ISSUE_RECORD_UNWRITABLE, message=str(exc)))

    return Result(
        data={
            "summary": _summary(run),
            "record": built,
            "record_path": None if written is None else str(written),
        },
        issues=tuple(issues),
    )


def _summary(run: schema_validation.ValidationRun) -> str:
    """One line naming how many documents reached each outcome.

    Derived from the run rather than from the record, because the run is what happened: a record
    that could not be built must not be able to silence the answer, and the two cannot disagree
    while the record is built from the same object.
    """
    outcomes = [validation.outcome for validation in run.documents.values()]
    return ", ".join(
        f"{outcomes.count(outcome)} {outcome}"
        for outcome in (
            schema_validation.OUTCOME_VALID,
            schema_validation.OUTCOME_INVALID,
            schema_validation.OUTCOME_BLOCKED,
        )
    )


def _issues(run: schema_validation.ValidationRun, base_dir: Path) -> list[Issue]:
    """One issue per document that is not `valid`, in sorted key order.

    A blocked document is an issue rather than a silent pass: the check could not be performed, so
    nothing may be concluded from its absence, and the assessor is owed the reason for it.
    """
    issues: list[Issue] = []
    # Sorted by the location alone: two `--file` arguments naming the same document resolve to the
    # same key, and a tuple comparison would fall through to the outcomes, which are not orderable.
    located = sorted(
        (
            (_issue_location(path, base_dir), validation)
            for path, validation in run.documents.items()
        ),
        key=lambda item: item[0],
    )
    for location, validation in located:
        if validation.outcome == schema_validation.OUTCOME_INVALID:
            release = "" if validation.schema is None else validation.schema.release
            found = len(validation.violations)
            issues.append(
                Issue(
                    code=ISSUE_DOCUMENT_INVALID,
                    message=f"invalid against the declared release {release!r}: {found} violation(s)",
                    location=location,
                )
            )
        elif validation.outcome == schema_validation.OUTCOME_BLOCKED:
            issues.append(
                Issue(
                    code=ISSUE_VALIDATION_BLOCKED,
                    message=_blocked_message(validation, run.detail),
                    location=location,
                )
            )
    return issues


def _issue_location(path: str, base_dir: Path) -> str:
    """Where an issue points: the record's own key for the document, or its bare file name.

    The record's key is used wherever there is one, so an issue and the record it accompanies name
    the same thing. A document outside `base_dir` has no such key -- and its absolute path is
    exactly what must not be printed, for the reason every refusal in this package names only a file
    name: console output travels, and the operator's filesystem must not travel with it.

    A line break in that bare name -- POSIX permits one -- is not escaped here either. Keeping
    `--format text` to one line per issue is the renderer's job (`cli/_output.py`), stated once for
    every verb, and a second escape applied here would be a second rule free to disagree with it.
    """
    try:
        return record.document_key(path, base_dir)
    except record.RecordError:
        return Path(path).name


def _blocked_message(validation: schema_validation.SchemaValidation, detail: Optional[str]) -> str:
    """Why one document went unchecked, in words the operator can act on.

    Three classes, kept apart because they send an operator to three different places. A run-scoped
    reason carries the run's own `detail`, which names the option and the environment variable that
    would resolve the block. A document the loader refused carries the loader's sentence for *that*
    refusal -- a missing file, a document type declaration, or the specific limit it breached -- so
    that a typo'd path is not reported as a size or depth problem, which was the one thing the
    single blanket sentence this replaced always got wrong. Anything else is named by its reason
    alone.

    Every word of it comes from this package: a refusal's `detail` never quotes a schema, a
    validator message or a path on the operator's machine, which is what makes it safe to print.
    """
    message = f"not checked: {validation.reason}"
    if validation.reason in schema_validation.RUN_SCOPED_REASONS and detail:
        return f"{message} -- {detail}"
    if validation.reason == schema_validation.REASON_DOCUMENT_UNREADABLE:
        refusal = validation.detail or "the document could not be read"
        return f"{message} -- {refusal}, so nothing was concluded from it"
    return message
