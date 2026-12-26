"""The setup verbs of the `xavet session` group: `init`, `add-participant`, `correct-participant`,
`declare` and `open`.

They create a session, fill its participant register and its developer declarations, and freeze
both. The properties the whole group shares are documented by `session_commands`, which registers
this module. One property belongs to these verbs alone:

1. **`correct-participant` reuses `add-participant`'s flags and states no rule of its own.** The
   same `--name` / `--organization` / `--role` / independence spellings, so one field is not named
   two ways across two verbs -- but every one of them optional, because a correction corrects the
   fields it is *given* and "leave this alone" must not be the same argument as "set this to
   nothing". The independence object is assembled from whatever of its three flags were named and
   validated *there*, point 4 of `session_commands` again. Every rule about it is the service's:
   that at least one field must actually change (`participant-correction-empty`), that an id is
   never renamed and an entry never removed, and that after `open` there is no correction at all --
   `session-open` for an opened session and `session-closed` for a closed one, from the one helper
   `add-participant` and `declare` already ask, re-spelled here in neither direction.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any, Optional

from tools.assessment.workbench import declaration_service, participant_service, session_service
from tools.assessment.workbench.errors import Result

if TYPE_CHECKING:  # pragma: no cover -- `main` imports this module, so a runtime import is a cycle.
    from tools.assessment.workbench.cli.main import CommandRegistrar


def register(registrar: CommandRegistrar) -> None:
    """Add the five setup verbs to the `session` group, in the order `--help` lists them."""
    _register_init(registrar)
    _register_add_participant(registrar)
    _register_correct_participant(registrar)
    _register_declare(registrar)
    _register_open(registrar)


def _register_init(registrar: CommandRegistrar) -> None:
    init = registrar.add(
        "init",
        help_text="Create a session bound to a workspace's frozen plan of record.",
        description=(
            "Create an assessment session at --workspace, bound by content hash to the plan of "
            "record published by the frozen workspace named with --from-frozen. The session is its "
            "own root: the workspace it binds to stays frozen and is never written."
        ),
        handler=_init,
    )
    init.add_argument(
        "--from-frozen",
        metavar="PATH",
        required=True,
        help=(
            "the frozen assessment workspace whose published plan this session is conducted "
            "against (its status must be 'frozen' and it must carry a complete frozen/ bundle)"
        ),
    )
    registrar.add_actor(init)


def _register_add_participant(registrar: CommandRegistrar) -> None:
    add_participant = registrar.add(
        "add-participant",
        help_text="Add one participant to the session's register.",
        description=(
            "Add one participant to the session's participant register. The register is frozen by "
            "`session open --confirm`, and from then on every recorded observation attributes to "
            "an entry in it."
        ),
        handler=_add_participant,
    )
    add_participant.add_argument("--id", metavar="ID", required=True, help="the participant's id")
    add_participant.add_argument("--name", metavar="NAME", required=True, help="their full name")
    add_participant.add_argument(
        "--organization", metavar="ORG", required=True, help="the organization they belong to"
    )
    add_participant.add_argument(
        "--role",
        metavar="ROLE",
        action="append",
        required=True,
        dest="roles",
        help=(
            "a role this participant holds; repeat for several. Validated against the frozen "
            "participant_role vocabulary by the service"
        ),
    )
    independence = add_participant.add_mutually_exclusive_group(required=True)
    independence.add_argument(
        "--independent-of-vendor",
        dest="independent_of_vendor",
        action="store_true",
        help="declare this participant organizationally independent of the SUT vendor",
    )
    independence.add_argument(
        "--not-independent-of-vendor",
        dest="independent_of_vendor",
        action="store_false",
        help="declare this participant NOT organizationally independent of the SUT vendor",
    )
    add_participant.add_argument(
        "--relationship-to-sut",
        metavar="TEXT",
        required=True,
        help=(
            "the participant's declared relationship to the SUT, in their own words. Required "
            "whichever way the independence flag goes: 'independent' is a claim, and the "
            "relationship is what makes it checkable"
        ),
    )
    add_participant.add_argument(
        "--independence-notes",
        metavar="TEXT",
        help="optional further detail on the declared independence",
    )
    registrar.add_actor(add_participant)


def _register_correct_participant(registrar: CommandRegistrar) -> None:
    correct_participant = registrar.add(
        "correct-participant",
        help_text="Correct one register entry's content, while the session is still declaring.",
        description=(
            "Correct what a register entry says -- the name, the organization, the roles or the "
            "declared independence -- before the register is frozen. It never renames an id and "
            "never removes an entry: the id is what every record attributes through, and the "
            "register is append-only as a position, so a mistyped id is remedied by discarding "
            "the session and running `session init` again. After `session open` there is no "
            "correction at all, because the register a record was attributed against would no "
            "longer be the register on disk; the remedy then is a new session against the same "
            "frozen plan."
        ),
        handler=_correct_participant,
    )
    correct_participant.add_argument(
        "--id",
        metavar="ID",
        required=True,
        help=(
            "the id of the participant to correct. Never changed by this verb -- what is "
            "corrected is the entry's content, and an id the register does not carry is refused"
        ),
    )
    correct_participant.add_argument("--name", metavar="NAME", help="their full name, corrected")
    correct_participant.add_argument(
        "--organization", metavar="ORG", help="the organization they belong to, corrected"
    )
    correct_participant.add_argument(
        "--role",
        metavar="ROLE",
        action="append",
        dest="roles",
        help=(
            "a role this participant holds; repeat for several. The roles given **replace** the "
            "entry's list rather than adding to it, so a correction states the whole of what they "
            "hold. Validated against the frozen participant_role vocabulary by the service"
        ),
    )
    correction_independence = correct_participant.add_mutually_exclusive_group()
    correction_independence.add_argument(
        "--independent-of-vendor",
        dest="independent_of_vendor",
        action="store_true",
        default=None,
        help="correct the declaration to organizationally independent of the SUT vendor",
    )
    correction_independence.add_argument(
        "--not-independent-of-vendor",
        dest="independent_of_vendor",
        action="store_false",
        default=None,
        help="correct the declaration to NOT organizationally independent of the SUT vendor",
    )
    correct_participant.add_argument(
        "--relationship-to-sut",
        metavar="TEXT",
        help=(
            "the participant's declared relationship to the SUT, corrected. The independence "
            "declaration is one object and is replaced whole, so a correction to any part of it "
            "states the parts that stay as well -- which is `participant.schema.json`'s rule, "
            "answered by the service"
        ),
    )
    correct_participant.add_argument(
        "--independence-notes",
        metavar="TEXT",
        help="further detail on the declared independence, corrected",
    )
    registrar.add_actor(correct_participant)


def _register_declare(registrar: CommandRegistrar) -> None:
    declare = registrar.add(
        "declare",
        help_text="Record a developer-supplied document the session is conducted under.",
        description=(
            "Record one developer-supplied document -- an instruction set the operator will follow, "
            "or the configuration baseline the trials run against. The file's bytes are copied into "
            "the session and content-addressed, so what was declared stays reproducible after the "
            "machine it came from is gone."
        ),
        handler=_declare,
    )
    declare.add_argument(
        "--kind",
        required=True,
        choices=list(session_service.declaration_kinds()),
        help="which developer-supplied document this is",
    )
    declare.add_argument(
        "--file", metavar="PATH", required=True, help="the file to record; any format, any name"
    )
    declare.add_argument(
        "--ref",
        metavar="REF",
        help=(
            "for --kind developer-instructions: the test case's developer_instructions_ref this "
            "instruction set answers. A session carries one instruction set per ref, so this is "
            "what tells them apart; required for that kind and refused for the other"
        ),
    )
    registrar.add_actor(declare)


def _register_open(registrar: CommandRegistrar) -> None:
    open_parser = registrar.add(
        "open",
        help_text="Freeze the session's register and declarations so recording can begin.",
        description=(
            "Freeze the participant register, the developer declarations and the plan binding. "
            "After this nothing can change them, and every recorded observation attributes to what "
            "was frozen. Requires --confirm."
        ),
        handler=_open,
    )
    open_parser.add_argument(
        "--confirm",
        action="store_true",
        help="authorize the transition; without it the session is inspected and nothing is written",
    )
    registrar.add_actor(open_parser)


def _init(args: argparse.Namespace) -> Result:
    return session_service.init_session(
        args.workspace, from_frozen=args.from_frozen, actor=args.actor
    )


def _add_participant(args: argparse.Namespace) -> Result:
    declared_independence = {
        "organizationally_independent_of_sut_vendor": args.independent_of_vendor,
        "relationship_to_sut": args.relationship_to_sut,
    }
    # Omitted rather than set to `None` when it was not given: `participant.schema.json` closes the
    # object, so a null `notes` is not an absent one.
    if args.independence_notes is not None:
        declared_independence["notes"] = args.independence_notes

    return participant_service.add_participant(
        args.workspace,
        participant={
            "id": args.id,
            "name": args.name,
            "organization": args.organization,
            "roles": list(args.roles),
            "declared_independence": declared_independence,
        },
        actor=args.actor,
    )


def _corrected_independence(args: argparse.Namespace) -> Optional[dict[str, Any]]:
    """The `declared_independence` object a correction supplies, or `None` when none was named.

    Assembled here and validated *there*, exactly as `_add_participant` assembles the same object:
    `participant.schema.json` -- M1's, frozen -- is what decides whether the result is well-formed,
    and an object missing a half is `participant-invalid` from the service rather than a usage
    error here.

    `None` when none of the three flags was given, because a correction corrects the fields it is
    *given*: "leave the independence declaration alone" and "replace it with nothing" are different
    instructions and only the first is what an omitted flag means.
    """
    named = {
        "organizationally_independent_of_sut_vendor": args.independent_of_vendor,
        "relationship_to_sut": args.relationship_to_sut,
        "notes": args.independence_notes,
    }
    supplied = {field: value for field, value in named.items() if value is not None}
    return supplied or None


def _correct_participant(args: argparse.Namespace) -> Result:
    return participant_service.correct_participant(
        args.workspace,
        participant_id=args.id,
        actor=args.actor,
        name=args.name,
        organization=args.organization,
        roles=None if args.roles is None else list(args.roles),
        declared_independence=_corrected_independence(args),
    )


def _declare(args: argparse.Namespace) -> Result:
    return declaration_service.declare(
        args.workspace,
        kind=args.kind,
        file=args.file,
        ref=args.ref,
        actor=args.actor,
    )


def _open(args: argparse.Namespace) -> Result:
    return session_service.open_session(args.workspace, actor=args.actor, confirmed=args.confirm)
