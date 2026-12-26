"""`xavet`'s argparse tree, dispatch and exit-code contract.

The whole command line is one parser built here and four command *groups* -- `workspace`, `intake`,
`scope`, `plan` -- joined by a fifth, `arxml`, in M3B-1a. This module owns three things and
deliberately nothing else:

1. **The tree and the global options.** `--format {text,json}` (and `--workspace PATH`, which maps
   1:1 onto every service function's `root` parameter) are declared **once**, on a shared parent
   parser, and attached to the top-level parser, to every group parser and to every verb parser.
   That is why `xavet --format json scope show` and `xavet scope show --format json` both work, and
   why no group module ever redeclares either option. Making the two positions agree takes two
   deliberate choices, because `argparse` fights both: a subparser copies *its* namespace over the
   outer one (CPython's `_SubParsersAction.__call__`), so a per-parser default on the verb would
   silently overwrite a `--format json` given before the group; and `parser.set_defaults()` mutates
   the `Action` objects themselves, which `parents=` shares *by reference* across every parser in
   the tree, so setting the default on the top-level parser alone would reintroduce exactly that
   overwrite. Hence: every shared option's default is `argparse.SUPPRESS` (the attribute is absent
   unless typed), and the real defaults are applied once, after parsing, by
   :func:`_apply_global_defaults` -- so a handler always sees both attributes, whichever position
   they were given in.
2. **Dispatch.** Every verb is registered through :class:`CommandRegistrar`, which attaches the
   shared options and records the verb's `handler` -- a callable taking the parsed
   `argparse.Namespace` and returning a :class:`~tools.assessment.workbench.errors.Result`. The
   handler *is* the one application-service call for that invocation; this module never inspects,
   post-processes or second-guesses what comes back.
3. **The exit-code contract**, which is a contract precisely because scripts and M2Db's protocol
   will depend on it:

   - **0** -- the service returned a `Result` with no issues.
   - **1** -- an *expected* failure, by either of two distinct paths, both reported identically: a
     `Result` carrying issues, or a `WorkbenchError` escaping one of the three documented low-level
     primitives uncaught (:func:`_invoke` converts it with `as_result()`, so the rendered payload is
     still an ordinary result -- a JSON consumer cannot tell the two apart, which is the point).
   - **2** -- an `argparse` usage error: an unknown group or verb, a group named with no verb, a bad
     `--format`, a missing required option (`--actor` on every actor-attributed verb, `--profile`,
     `--fact-manifest`, `--rpc`, `--file`), or an intake invocation that named both
     reference-intake modes or neither. Produced by `argparse` itself; :func:`main` catches its
     `SystemExit` only so that it can *return* the code like every other path instead of raising out
     of a function typed `-> int`.

     One family of usage error `argparse` cannot express reaches the same code by the same wording:
     a **cross-argument** rule whose verdict depends on more than one option, and which a handler
     therefore raises as `argparse.ArgumentError` after parsing (`arxml validate`'s "a configured
     schema directory requires a declared entry, release and source label"). It is reported through
     `parser.error()` like any other usage error, so a caller sees no difference; what differs is
     only that such a check may have *read* the filesystem to reach its verdict, where `argparse`'s
     own checks run before anything is opened. It never writes.
   - **3** -- any other exception. A genuine programming bug, not expected in correct operation:
     the traceback goes to stderr rather than being flattened into an issue that would look, to a
     caller, exactly like a workspace problem it could act on.

Group modules are held as **modules** in :data:`COMMAND_GROUPS`, not as bound `register` functions,
and called through the module attribute (`group.module.register(...)`) for the reason the service
layer already documents: a captured function object defeats a test spy on the attribute.
"""

from __future__ import annotations

import argparse
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Callable, Optional, Sequence

from tools.assessment import _filesystem
from tools.assessment.workbench.cli import (
    _output,
    arxml_commands,
    intake_commands,
    plan_commands,
    scope_commands,
    session_commands,
    workspace_commands,
)
from tools.assessment.workbench.errors import Result, WorkbenchError

#: The installed console-script name (`[project.scripts] xavet` in `pyproject.toml`).
PROGRAM_NAME = "xavet"

#: The exit-code contract (module docstring). Named rather than inlined so tests, later command
#: groups and `docs/assessor-workbench-cli.md` all state the same four values once.
EXIT_SUCCESS = 0
EXIT_ISSUE = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3

_DESCRIPTION = (
    "Assessor workbench: create and inspect an assessment workspace, import a SUT profile and "
    "reference material, resolve scope, and build, review and freeze an assessment plan."
)


@dataclass(frozen=True)
class CommandGroup:
    """One top-level command group and the module that registers its verbs.

    The command tree is stated here, in one place, rather than assembled from whichever modules
    happen to import cleanly: a group exists because it is listed in :data:`COMMAND_GROUPS`, and its
    verbs exist because its `module` registered them. Invoking a group without naming one of its
    verbs is an ordinary usage error (exit 2), because every group's verb subparser is
    `required=True`.
    """

    name: str
    help_text: str
    module: ModuleType


#: The command groups, in the order `--help` lists them. Each names the module that registers its
#: verbs; adding a group is adding an entry here and nothing else. M2Da's four are the workspace
#: lifecycle; `arxml` is M3B-1a's official-schema check, which is last because it belongs to no
#: workspace at all -- it reads a document and a schema the operator names, and writes neither.
COMMAND_GROUPS = (
    CommandGroup(
        name="workspace",
        help_text="Create, inspect, validate and repair an assessment workspace.",
        module=workspace_commands,
    ),
    CommandGroup(
        name="intake",
        help_text="Import the SUT profile and reference material into a workspace.",
        module=intake_commands,
    ),
    CommandGroup(
        name="scope",
        help_text="Show the assessment scope resolved from the imported SUT profile.",
        module=scope_commands,
    ),
    CommandGroup(
        name="plan",
        help_text="Build, review and freeze the assessment plan.",
        module=plan_commands,
    ),
    CommandGroup(
        name="session",
        help_text="Conduct an assessment against a workspace's frozen plan of record.",
        module=session_commands,
    ),
    CommandGroup(
        name="arxml",
        help_text="Check documents against the official schema the operator supplies.",
        module=arxml_commands,
    ),
)


#: `--actor`'s help text. On the registrar rather than in each group module, so every verb that
#: writes states one obligation in one wording -- the same reason `--format`/`--workspace` are
#: declared once on the shared parent parser.
ACTOR_HELP = (
    "the assessor performing this operation, recorded verbatim in the workspace's audit trail "
    "(required: an audited operation is always attributable to a named assessor)"
)


class CommandRegistrar:
    """The only way a group module adds a verb to the tree.

    Handing each group module a registrar rather than the raw `argparse` subparsers action is what
    keeps the four groups from drifting: the shared global options and the `handler` default are
    attached here, once, so no group module can forget `--format`, invent a second spelling of
    `--workspace`, or register a verb the dispatcher cannot call. :meth:`add_actor` is here for the
    same reason -- three group modules attach `--actor`, and three spellings of the one obligation
    every audited operation carries would be three chances to drift.
    """

    def __init__(
        self,
        group_name: str,
        subparsers: argparse._SubParsersAction,
        parents: Sequence[argparse.ArgumentParser],
    ) -> None:
        self.group_name = group_name
        self._subparsers = subparsers
        self._parents = list(parents)

    @staticmethod
    def add_actor(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
        """Attach `--actor` to one verb's parser.

        `required=False` only for a verb whose unconfirmed form is a pure read (`plan review`);
        that verb's own pairing rule is what keeps the option from becoming a way to confirm
        anonymously.
        """
        parser.add_argument("--actor", metavar="NAME", required=required, help=ACTOR_HELP)

    def add(
        self,
        name: str,
        *,
        help_text: str,
        handler: Callable[[argparse.Namespace], Result],
        description: Optional[str] = None,
    ) -> argparse.ArgumentParser:
        """Register verb `name` and return its parser, for the group module to add arguments to.

        `handler` takes the parsed namespace and returns a `Result`; it is expected to make exactly
        one application-service call and return what that call returned.
        """
        parser = self._subparsers.add_parser(
            name,
            help=help_text,
            description=description or help_text,
            parents=self._parents,
        )
        parser.set_defaults(handler=handler)
        return parser


#: The value each global option takes when it is not given anywhere on the command line. Applied
#: after parsing (:func:`_apply_global_defaults`) rather than as an `argparse` default -- see the
#: module docstring, point 1.
GLOBAL_DEFAULTS = {
    "format": _output.TEXT_FORMAT,
    "workspace": Path("."),
}


def _shared_options_parser() -> argparse.ArgumentParser:
    """The global options every parser in the tree carries (module docstring, point 1).

    Both options use `argparse.SUPPRESS` as their default so that giving one *before* the group
    survives the subparser namespace copy; :data:`GLOBAL_DEFAULTS` supplies the real values.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--format",
        choices=list(_output.OUTPUT_FORMATS),
        default=argparse.SUPPRESS,
        help=(
            "output format: 'text' (default) prints a short summary, 'json' prints exactly the "
            "underlying service result's JSON"
        ),
    )
    parser.add_argument(
        "-w",
        "--workspace",
        type=Path,
        metavar="PATH",
        default=argparse.SUPPRESS,
        help=(
            "the root to operate on: an assessment workspace, or an assessment session for "
            "the `session` verbs (default: the current directory)"
        ),
    )
    return parser


def build_parser() -> argparse.ArgumentParser:
    """Build the full command tree from :data:`COMMAND_GROUPS`.

    Reads the module-level `COMMAND_GROUPS` attribute rather than taking it as a parameter, so a
    test can substitute a stub group and exercise the plumbing without a real command module.
    """
    shared = _shared_options_parser()
    parser = argparse.ArgumentParser(
        prog=PROGRAM_NAME,
        description=_DESCRIPTION,
        parents=[shared],
    )

    group_subparsers = parser.add_subparsers(dest="group", metavar="<group>", required=True)
    for group in COMMAND_GROUPS:
        group_parser = group_subparsers.add_parser(
            group.name,
            help=group.help_text,
            description=group.help_text,
            parents=[shared],
        )
        command_subparsers = group_parser.add_subparsers(
            dest="command", metavar="<command>", required=True
        )
        group.module.register(CommandRegistrar(group.name, command_subparsers, [shared]))
    return parser


def _apply_global_defaults(args: argparse.Namespace) -> argparse.Namespace:
    """Fill in any global option the command line did not carry, and return `args`.

    Every handler can therefore read `args.format`/`args.workspace` unconditionally, whether the
    option was given before the group, after the verb, or not at all.

    `--workspace` is additionally resolved to an absolute path, so that every service below this
    point reasons about one workspace root rather than a root whose meaning depends on the process's
    directory. Defence in depth rather than the fix for anything: `storage` already returns absolute
    object paths, so `commit` records correct manifest entries either way. It also makes every path
    a diagnostic prints name a place the assessor can act on. A path the OS refuses to resolve is
    passed through unresolved rather than failing the command here -- see the guard below.
    """
    for name, value in GLOBAL_DEFAULTS.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    try:
        args.workspace = _filesystem.resolve(args.workspace)
    except OSError:
        # A path that cannot be resolved -- a symlink loop -- is untrusted assessor input, not the
        # programming bug exit 3 is reserved for. Hand the unresolved path down instead: the
        # services below report it as the ordinary workspace issue it is, and exit 1 stays the
        # answer.
        args.workspace = Path(args.workspace)
    return args


def _invoke(handler: Callable[[argparse.Namespace], Result], args: argparse.Namespace) -> Result:
    """Call one verb's handler and return its `Result`, converting a `WorkbenchError`.

    The conversion is the CLI's half of the plan's "Result, never raise" boundary: the three
    documented low-level primitives (`workspace._load_layout`, `WorkspaceLayout.path_for`,
    `storage.read_content_addressed_object`) raise `WorkbenchError`, every public service function
    catches it, and this is the backstop for the one that did not -- an expected failure, rendered
    like any other and reported as exit 1.

    An `argparse.ArgumentError` is deliberately *not* caught here: it is a handler saying the
    command line itself is unusable -- a cross-argument rule `argparse` cannot declare -- and
    :func:`main` reports it as the usage error it is (exit 2) rather than as a result.

    Anything else propagates to :func:`main`'s guard (exit 3), including a handler that returns
    something other than a `Result`: that is a wiring bug in a group module, and pretending it is a
    workspace issue would hide it behind a code a caller might try to act on.
    """
    try:
        result = handler(args)
    except WorkbenchError as exc:
        return exc.as_result()
    if not isinstance(result, Result):
        raise TypeError(
            f"command handler {getattr(handler, '__name__', handler)!r} returned "
            f"{type(result).__name__}, expected a Result"
        )
    return result


def _report_usage_error(
    parser: argparse.ArgumentParser, usage_error: argparse.ArgumentError
) -> int:
    """Report a handler's cross-argument usage error exactly as `argparse` reports its own.

    `parser.error()` writes the usage line and the message to stderr and raises `SystemExit(2)`;
    that is caught here so the code is *returned* like every other path, which is the same reason
    :func:`main` catches `argparse`'s own. Going through `parser.error` rather than printing here is
    what keeps one wording and one stream for every exit-2 condition -- a caller cannot tell which
    of the two kinds of usage error it hit, and has no reason to.
    """
    try:
        parser.error(str(usage_error))
    except SystemExit as exit_error:
        return _exit_code_from(exit_error)
    return EXIT_USAGE  # pragma: no cover -- `parser.error` always exits


def _write_document(text: str) -> None:
    """`text` on stdout as UTF-8, whatever the terminal's encoding and line endings are: it is a
    file's content, and a locale that cannot spell it must not turn a publication that happened into
    a traceback."""
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:  # a text-only stand-in for stdout
        sys.stdout.write(text)
        return
    sys.stdout.flush()
    buffer.write(text.encode("utf-8"))
    buffer.flush()


def _exit_code_from(exit_error: SystemExit) -> int:
    """Map `argparse`'s own `SystemExit` to a return code (`--help` exits 0, usage errors 2)."""
    code = exit_error.code
    if code is None:
        return EXIT_SUCCESS
    if isinstance(code, int):
        return code
    return EXIT_USAGE


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse `argv` (default `sys.argv[1:]`), run one command, and return its exit code.

    Returns rather than exits, so the whole contract is testable in-process; the installed console
    script wraps this in `sys.exit(...)`.
    """
    try:
        # `build_parser()` is inside the exit-3 guard on purpose: it runs each group module's
        # `register`, so a wiring bug there is exactly the kind of programming error exit 3 exists
        # for -- not something that should escape a function typed `-> int`.
        try:
            parser = build_parser()
            args = _apply_global_defaults(
                parser.parse_args(list(sys.argv[1:] if argv is None else argv))
            )
            # Always present: every group's verb subparser is `required=True`, so parsing either
            # reached a verb -- and `CommandRegistrar.add` is the only way to register one, which
            # always sets `handler` -- or already exited 2.
            handler: Callable[[argparse.Namespace], Result] = args.handler
        except SystemExit as exit_error:
            # `SystemExit` is a `BaseException`, so it reaches this clause rather than the outer
            # `except Exception` -- `argparse`'s usage errors and `--help` stay 2 and 0.
            return _exit_code_from(exit_error)

        try:
            result = _invoke(handler, args)
        except argparse.ArgumentError as usage_error:
            # A cross-argument rule the parser could not declare, raised by the handler that owns
            # it. Exit 2, reported through the parser itself (see `_report_usage_error`).
            return _report_usage_error(parser, usage_error)
        # Rendered before anything is printed, so an unserializable result is exit 3 with clean
        # stdout rather than half a document followed by a traceback.
        document = None
        # Set by a verb whose result is a document (`session report`); its issues go to stderr, so
        # that stdout is the document and nothing else.
        document_key = getattr(args, "text_document", None)
        if document_key is not None and args.format == _output.TEXT_FORMAT:
            document = _output.render_document(result, document_key)
        if document is None:
            rendered = _output.render(result, args.format)
    except Exception:  # noqa: BLE001 -- deliberate: exit 3 surfaces bugs instead of hiding them
        traceback.print_exc(file=sys.stderr)
        return EXIT_INTERNAL

    if document is None:
        print(rendered)
    else:
        text, notes = document
        _write_document(text)
        if notes:
            print(notes, file=sys.stderr)
    return EXIT_SUCCESS if result.ok else EXIT_ISSUE


if __name__ == "__main__":  # pragma: no cover -- `python -m` convenience, mirrors the entry point
    sys.exit(main())
