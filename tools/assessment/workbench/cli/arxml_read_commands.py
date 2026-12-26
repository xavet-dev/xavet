"""The `read` verb of the `xavet arxml` group: read one document into the normalized graph.

What the whole group shares is documented by `arxml_commands`, which registers this module.

`read` is smaller than `validate`, and four properties carry it.

1. **One document, one graph.** `--file` is *not* repeatable here, unlike on `validate`. A record is
   the result of one run and can therefore aggregate several documents; a normalized graph is a
   property of one document -- it carries that document's own digest, byte count and file name --
   and this milestone commits no schema for a collection of them. Several documents are several
   invocations, each with an answer that validates against the committed schema on its own. A second
   `--file` is a usage error rather than a silent replacement, because an operator generalizing from
   `validate` would otherwise be handed the graph of one of the documents they named with nothing
   saying which.

2. **`--projection` chooses the shape, and nothing else about the read.** Without it the verb emits
   the full graph, provenance included; with it, the provenance-free projection that two documents
   differing only in element order, namespace prefix or insignificant whitespace agree on. Both come
   from `arxml/candidate.py`'s own two entry points rather than from a reshaping performed here, so
   the bytes a caller pipes out of this verb are the bytes M3B-2 will consume. The unchosen shape is
   `null` in `data` rather than absent, so a consumer reads one payload shape whichever it asked for.

3. **A refusal is an answer with a name.** The reader routes every document through M3B-1a's hardened
   loader, so a hostile document is refused here by exactly the name it is refused by under
   `validate`; this verb reports that name and exits 1. There is no partial graph and no second,
   weaker parser -- a caller holding half a graph could not tell which half is missing.

4. **Nothing from the operator's filesystem is printed, and nothing is written.** A graph names its
   document by basename because the graph travels into evidence bundles, and a refusal is reported
   the same way for the same reason. The verb has no output path at all: it reads one file and
   writes none.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

from tools.assessment.arxml import candidate, entities, loading
from tools.assessment.workbench.cli._arxml_issues import ISSUE_DOCUMENT_UNREADABLE, UNNAMED_DOCUMENT
from tools.assessment.workbench.errors import Issue, Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so the runtime import would
    # be a cycle; the annotation is a string under `from __future__ import annotations`.
    from tools.assessment.workbench.cli.main import CommandRegistrar

#: `read` takes one document, and a second `--file` is refused rather than silently overwritten.
#: Another **cross-argument** rule `argparse` cannot state -- it has no "exactly once" for an option
#: -- so it is raised as `argparse.ArgumentError` and reported as the ordinary exit 2, exactly as
#: `arxml_validate_commands`' schema declaration is. The alternative is what a plain `store` action
#: does: keep the last value and read one of the documents the operator named, which is the mistake
#: an operator generalizing from `validate`'s repeatable `--file` would make, and the one this verb
#: could not report afterwards.
_ONE_DOCUMENT_ONLY = (
    "--file may be given once: a normalized graph is a property of one document and carries that "
    "document's own digest, byte count and file name, so several documents are several invocations "
    "rather than one aggregate nothing has a schema for"
)


def register(registrar: CommandRegistrar) -> None:
    """`arxml read` -- M3B-1b's candidate reader, one document at a time."""
    parser = registrar.add(
        "read",
        help_text="Read one document into the normalized graph, assuming nothing about its origin.",
        description=(
            "Read a single ARXML document -- one this project did not write, and about whose "
            "producing tool nothing is assumed -- into the normalized graph the comparator "
            "consumes. The document is named on the command line and nowhere else: there is no "
            "default path, nothing is taken from a workspace, and nothing is written. No schema is "
            "involved and none is needed; a document no schema blessed still reads, and reading one "
            "is neither validating it nor judging what it says."
        ),
        handler=_read,
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        type=Path,
        metavar="PATH",
        required=True,
        help=(
            "the document to read. Exactly one, and a second is a usage error rather than a silent "
            "replacement: a graph carries its own document's digest, byte count and file name, so "
            "several documents are several invocations rather than one aggregate nothing has a "
            "schema for"
        ),
    )
    parser.add_argument(
        "--projection",
        action="store_true",
        help=(
            "emit the provenance-free projection instead of the full graph -- the shape two "
            "documents differing only in element order, namespace prefix or insignificant "
            "whitespace agree on, with the structural address, the source line and column and the "
            "document's own identity all dropped"
        ),
    )


def _read(args: argparse.Namespace) -> Result:
    """Read one document into the normalized graph, or into its provenance-free projection.

    The whole handler, and it makes exactly one call into the reader: `--projection` selects *which*
    of `candidate.py`'s two entry points is called and changes nothing else about the read. Both are
    already spelled there, once, so this verb and the reader's own suite project the same way -- a
    projection assembled here would be this module's opinion of what provenance is, free to drift
    from the definition the committed schema states.

    A refusal is caught and reported rather than raised. `loading.LoadError` covers
    `entities.CandidateLoadError` too, by subclassing, which is why that hierarchy exists: the exit
    code and the named reason are decided once, here, for both. Exit 1 through the ordinary
    `Result`-carrying-issues path, so a caller cannot tell a refused document from any other expected
    failure by its exit code alone -- the code in `issues` is what says which.

    Both shapes appear in `data` whichever was asked for, with the unchosen one `null`. A consumer
    that reads `data.graph` therefore never has to ask whether the key exists, and a `null` there is
    the honest statement that this invocation produced no graph -- either because a projection was
    asked for, or because the document was refused and neither shape exists.

    The "exactly one document" check is here rather than on the parser because `argparse` has no way
    to say it: an option is optional, required, or repeatable, and "required exactly once" is none of
    the three. It is the same cross-argument shape as `validate`'s declaration rule and takes the
    same route -- `argparse.ArgumentError`, reported by `main` as the ordinary exit 2 -- and, like
    that one, it runs before anything is opened.
    """
    if len(args.files) != 1:
        raise argparse.ArgumentError(None, _ONE_DOCUMENT_ONLY)
    document_path = args.files[0]

    reader = candidate.read_projection if args.projection else candidate.read_candidate
    try:
        # `payload`, not `document`: what comes back is the *graph* (or its projection), and
        # everywhere else in this package `document` names the loaded XML. One word for two things
        # is how a later edit passes the wrong one.
        payload = reader(document_path)
    except loading.LoadError as exc:
        return Result(
            data={"summary": None, "graph": None, "projection": None},
            issues=(
                Issue(
                    code=ISSUE_DOCUMENT_UNREADABLE,
                    message=f"not read: {exc.reason} -- {exc.detail}",
                    # The file's own name and never the path it was given: this verb prints what a
                    # graph is allowed to carry, and the directory a document was read from names
                    # the machine it was read on. A path with no basename -- `--file .` is the one
                    # an operator reaches by accident -- would leave `location` empty, so it falls
                    # back to a literal rather than to a path or to nothing at all. A line break in
                    # the name -- POSIX permits one -- is not escaped *here*: `--format text`'s
                    # one-line-per-issue contract belongs to the renderer that makes the line, and
                    # `cli/_output.py` keeps it for every verb rather than each verb keeping it for
                    # itself.
                    location=document_path.name or UNNAMED_DOCUMENT,
                ),
            ),
        )
    return Result(
        data={
            "summary": _read_summary(payload),
            "graph": None if args.projection else payload,
            "projection": payload if args.projection else None,
        }
    )


def _read_summary(payload: Mapping[str, Any]) -> str:
    """One line counting what the read accounted for, in the completeness invariant's own terms.

    Every element carrying a `SHORT-NAME` in a recognized AUTOSAR namespace is modelled, unknown, or
    one occurrence of a duplicate; everything else is an unmodelled node. The counts are read off the
    emitted document rather than recomputed, so the line can only ever describe what was printed --
    and the `unmodelled node(s)` term is absent from a projection because `unmodelled_nodes` is
    provenance and the projection drops it, which is a fact about the shape rather than a value to
    fabricate a zero for.

    The `defect(s)` term is not optional and is stated last, where a reader stops. Every repair this
    reader had to make to spell a document in the graph's own vocabulary is listed in `defects` -- an
    identity rewritten, a reference anchored, a value the document asked to be left alone -- and a
    summary that omitted the count would leave the operator running the verb the one consumer who
    cannot see them, while a JSON consumer sees them all. `defects` survives into the projection for
    exactly this reason, so the term needs no shape-dependent branch.
    """
    parts = [
        f"{entities.modelled_entity_count(payload)} modelled",
        f"{len(payload['unknown_entities'])} unknown",
        f"{len(payload['duplicate_entities'])} duplicate key(s)",
    ]
    unmodelled = payload.get("unmodelled_nodes")
    if unmodelled is not None:
        parts.append(f"{unmodelled['count']} unmodelled node(s)")
    parts.append(f"{len(payload['defects'])} defect(s)")
    return ", ".join(parts)
