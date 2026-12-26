"""The session's participant register, and who a record may name.

This module answers two questions: **who is registered in this session**, and **who performed and
who reviewed a given record**.

:func:`load_participant_register` reads the register and checks it again on every load, because it
is the document every attribution resolves through. :func:`participant_by_id` is the single lookup
into it. :func:`resolve_attribution` is the single attribution entry point of every record kind, and
its docstring states the role policy in full; :class:`ResolvedAttribution` is its answer.

The verbs that write the register are services and are not here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from tools.assessment import review as review_module
from tools.assessment.workbench import assessment_session, session_manifest, storage
from tools.assessment.workbench.errors import WorkbenchError, validate_tree


def load_participant_register(layout: session_manifest.SessionLayout) -> dict:
    """The session's participant register, read content-addressed and re-checked on every load.

    Five checks, in order, and none of them skippable because the object was written by this same
    workbench a moment ago (root content is untrusted, and the register is the document
    every M3A-2 attribution resolves through):

    1. `storage.read_content_addressed_object` re-hashes the file against its own name, so an
       out-of-band edit is `content-hash-mismatch` rather than a register quietly read as edited;
    2. the schema, so a register that is not one is refused before anything reads `participants`;
    3. **that the register is this session's**, which content addressing cannot check by
       construction: a register copied whole out of another session hashes to its own name perfectly
       well, because it *is* a valid register -- of the wrong session. Without this comparison an
       `objects.participant_register` entry repointed at another session's object would resolve, and
       every M3A-2 record made here would attribute to that session's people. Checked on the load,
       which is where `session show` and `session open` -- the two verbs that read the register --
       catch it; `session validate` deliberately does not, because like `workspace validate` it
       answers whether every tracked object resolves and exists, not what any of them says.
       `participant-register.schema.json` says this check exists ("the binding is checked by the
       service that loads them together"); this is it;
    4. **id uniqueness**, which no lexical schema keyword can express -- `uniqueItems` compares whole
       items, so two participants differing only in `name` would satisfy it while colliding on the
       identity an attribution resolves through. Checked here, on the read, rather than only on the
       write that produced the object: a duplicate that reached disk any other way must not be
       readable;
    5. that it is the register the last operation to write it states:
       :func:`session_manifest._check_recorded`.

    Raises :class:`WorkbenchError` (`register-not-recorded` when the session tracks no register at
    all, `participant-register-invalid` for a malformed one and for one the session recorded otherwise
    or no longer tracks, `register-session-mismatch` for another
    session's register, `participant-id-duplicate` for a colliding id, plus whatever
    `path_for`/`storage` raise).
    """
    if assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME not in layout.objects:
        for lost in session_manifest._lost_register(layout):
            raise lost
        raise WorkbenchError(
            code="register-not-recorded",
            message=(
                f"this session tracks no {assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME}: no "
                "participant has been added yet, so there is nothing to attribute a record to"
            ),
            location=f"objects.{assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME}",
        )

    path = layout.path_for(assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME)
    register = storage.read_content_addressed_object(path)

    validation = validate_tree(
        register, assessment_session.PARTICIPANT_REGISTER_SCHEMA_NAME, source_label=str(path)
    )
    if not validation.ok:
        raise WorkbenchError(
            code="participant-register-invalid",
            message=(
                f"the participant register {path} is not schema-valid: "
                + validation.format_report()
            ),
            location=f"objects.{assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME}",
        )

    if register["session_id"] != layout.session_id:
        raise WorkbenchError(
            code="register-session-mismatch",
            message=(
                f"the participant register {path} belongs to session "
                f"{register['session_id']!r}, not to {layout.session_id!r}: a register that hashes "
                "to its own name is still the right register of the wrong session, and every "
                "record made here would attribute to people this session never registered"
            ),
            location=f"objects.{assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME}",
        )

    seen: set = set()
    duplicates = []
    for participant in register["participants"]:
        identifier = participant["id"]
        if identifier in seen:
            duplicates.append(identifier)
        seen.add(identifier)
    if duplicates:
        raise WorkbenchError(
            code="participant-id-duplicate",
            message=(
                f"the participant register {path} declares more than one participant with the "
                f"id(s) {sorted(set(duplicates))!r}; an attribution resolves through that id, so a "
                "register carrying two of them cannot say who performed a record"
            ),
            location=f"objects.{assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME}",
        )

    session_manifest._check_recorded(
        layout,
        assessment_session.PARTICIPANT_REGISTER_OBJECT_NAME,
        register,
        code="participant-register-invalid",
    )
    return register


def participant_by_id(register: Mapping[str, Any], identifier: str) -> Optional[dict]:
    """One participant out of `register`, or `None`. The single lookup every attribution uses.

    The shape of `register` is checked here rather than assumed, for the reason
    :func:`resolve_attribution` gives about its own guards: the signature takes **any** `Mapping`,
    so the register need not be one :func:`load_participant_register` schema-checked, and this is
    the *first* thing every attribution calls. A `participants` that is not a list, or an entry that
    is not a mapping, would otherwise raise `AttributeError` or `TypeError` here -- exit 3, "a
    genuine programming bug", for untrusted content -- and it would do so on every
    M3A-2 record kind at once, because this is the single lookup they all resolve through.

    A missing `participants` key is *not* an error: a register that carries none carries none, and
    the caller's `participant-unknown` says exactly that. A `participants` that is present and not a
    list is `participant-register-invalid`, which is a different statement and gets a different one.

    Raises :class:`WorkbenchError` (`participant-register-invalid`) for those two malformed shapes.
    """
    participants = register.get("participants", [])
    if not isinstance(participants, list):
        raise WorkbenchError(
            code="participant-register-invalid",
            message=(
                f"a participant register's participants must be a list, got "
                f"{type(participants).__name__}; there is no register here to resolve an "
                "attribution against"
            ),
            location="participants",
        )
    for index, participant in enumerate(participants):
        if not isinstance(participant, Mapping):
            raise WorkbenchError(
                code="participant-register-invalid",
                message=(
                    f"the participant register's participants[{index}] is a "
                    f"{type(participant).__name__}, not a participant record; an attribution "
                    "resolves through a participant's id, and an entry that carries none cannot "
                    "be one"
                ),
                location=f"participants[{index}]",
            )
        if participant.get("id") == identifier:
            return dict(participant)
    return None


@dataclass(frozen=True)
class ResolvedAttribution:
    """Who performed a record, who reviewed it, and how independent that review was.

    `independence` is `None` when no `review` was given -- the absence of a review is not a review
    that failed, and the report has to be able to tell those apart.
    """

    performed_by: dict
    reviewed_by: Optional[dict]
    independence: Optional[Any]


def _require_role(performer: Mapping[str, Any], performed_by: str, required_role: str) -> None:
    """Refuse a performer whose register entry does not hold `required_role`."""
    roles = performer.get("roles", [])
    if not isinstance(roles, list):
        raise WorkbenchError(
            code="participant-register-invalid",
            message=(
                f"the participant {performed_by!r} carries a roles of "
                f"{type(roles).__name__}, not a list; a role policy cannot be checked against "
                "it. participant.schema.json requires an array of participant_role members, so "
                "a register reaching here without one was not read through "
                "load_participant_register"
            ),
            location="performed_by.roles",
        )
    if required_role not in roles:
        raise WorkbenchError(
            code="role-not-held",
            message=(
                f"the participant {performed_by!r} does not hold the {required_role!r} role "
                f"(their frozen register entry holds {list(roles)!r}), so this record cannot "
                f"name them. The register was frozen when the session was opened and cannot be "
                "amended; a participant who should hold the role has to be registered before "
                "the session is opened"
            ),
            location="performed_by",
        )


def _require_review_pair(review: Any) -> None:
    """Refuse a `review` that is not the `{reviewed_by, execution_independent}` pair."""
    if not isinstance(review, Mapping):
        raise WorkbenchError(
            code="attribution-invalid",
            message=f"review must be a mapping, got {type(review).__name__}",
            location="review",
        )

    missing = [field for field in ("reviewed_by", "execution_independent") if field not in review]
    if missing:
        raise WorkbenchError(
            code="attribution-invalid",
            message=(
                "a review must carry both reviewed_by and execution_independent -- "
                f"missing: {missing}. The two are required together by "
                "operator-checkpoint.schema.json and gate-observation.schema.json, because a named "
                "reviewer without an attested execution-independence claim is half an attestation."
            ),
            location="review",
        )

    execution_independent = review["execution_independent"]
    if not isinstance(execution_independent, bool):
        raise WorkbenchError(
            code="attribution-invalid",
            message=(
                "review.execution_independent must be a boolean, got "
                f"{type(execution_independent).__name__}: it is an attested claim, and a value that "
                "is merely truthy would let an unattested one count as one"
            ),
            location="review.execution_independent",
        )


def _review_independence(
    performed_by: str, review: Mapping[str, Any], reviewer: Mapping[str, Any]
) -> Any:
    """The verdict of :func:`review.classify_independence` on a review by `reviewer`, or a refusal
    when their register entry declares no usable independence."""
    declared = reviewer.get("declared_independence")
    if (
        not isinstance(declared, Mapping)
        or "organizationally_independent_of_sut_vendor" not in declared
    ):
        raise WorkbenchError(
            code="participant-register-invalid",
            message=(
                f"the reviewing participant {review['reviewed_by']!r} declares no usable "
                "declared_independence.organizationally_independent_of_sut_vendor, so this "
                "review's independence cannot be classified. Every participant frozen into a "
                "register carries one -- participant.schema.json requires it -- so a register "
                "reaching here without it was not read through load_participant_register"
            ),
            location="review.reviewed_by",
        )

    return review_module.classify_independence(
        performed_by=performed_by,
        reviewed_by=review["reviewed_by"],
        execution_independent=review["execution_independent"],
        organizationally_independent=bool(declared["organizationally_independent_of_sut_vendor"]),
    )


def resolve_attribution(
    register: Mapping[str, Any],
    *,
    performed_by: str,
    review: Optional[Mapping[str, Any]] = None,
    required_role: Optional[str] = None,
) -> ResolvedAttribution:
    """Resolve one record's attribution against the frozen participant register, and classify it.

    **M3A-2's single attribution entry point**: the trial-execution record, the manifest-backed
    input checkpoint, the operator result and the G0-G5 gate observation all attribute through this
    one function, so "who may this record name" has one answer rather than four.

    `review` is the `{reviewed_by, execution_independent}` pair that
    `operator-checkpoint.schema.json` and `gate-observation.schema.json` both make **optional as a
    whole and required in both halves when present**. It is taken as that pair rather than as a bare
    `reviewed_by`, because that is the shape the frozen M1 records actually carry -- a resolver
    taking the two separately would document a contract this repository does not have.

    What it does **not** do, deliberately:

    - **It does not refuse a self-review.** `tools.assessment.review` and M1 Decision #9 model
      `reviewed_by == performed_by` as a *recordable* review that is not independent
      (`separate_reviewer=False`), and `review.py`'s own docstring states that
      `execution_independent` may be attested `True` for the same id. Refusing it here would make a
      branch M1 deliberately models unreachable in production. Deciding what a non-independent
      review is worth is the report's job, in M3C.
    - **It applies no role policy of its own.** `required_role` defaults to `None`, and with it this
      function resolves exactly as M3A-1 wrote it. Which roles may perform or review which act is
      still not stated by most roadmap deliverables, schemas or `catalog/vocabulary.yaml` terms, and
      the register is frozen at `session open` -- so a rule guessed here could never be relaxed. The
      rules that *are* stated by something other than a plan are the two below, and both reach this
      function through the same parameter.

    **The role policy, in full. It has four stated rules, and all four name the `operator` role.**

    *One (M3A-2a).* Every `performed_by` on a trial-execution record -- the record's own, and every
    `actions[].performed_by` -- must name a participant whose frozen register entry holds the
    `operator` role. It is checked by `trial-start`, `trial-action` and `trial-close` alike, because
    all three write a `performed_by` onto the trial: `trial-close` records the *observed final
    state*, which is an operator observation exactly as an action is. Refused as `role-not-held`,
    writing nothing.

    M3A's exit condition reads: *"an identified **operator** can create a session from a frozen
    architecture-only fixture test plan, follow the frozen open/load/change/validate/generate/export
    instructions, and produce a complete attributable evidence bundle"*, and the `participant_role`
    vocabulary defines `operator` as the one who "executes documented instructions and test-sheet
    actions" -- which is the act `trial-action` records, verbatim.

    *Two (M3A-2b).* The manifest-backed input checkpoint attributes the same way: the `performed_by`
    who starts it and the `recorded_by` of every observed fact must both hold `operator`, checked by
    `input-checkpoint-start` and `input-fact` through this same parameter. It is a second *stated*
    rule rather than a second invented one -- `docs/assessment-methodology.md`'s seven-step flow,
    step 4, says *"the operator ... records the input checkpoint"* -- and it is an **extension** of
    the rule above rather than a policy of its own: one act, one role, resolved through this one
    entry point.

    *Three (M3A-2b).* The **procedural** checkpoint attributes the same way in its one operator
    field: `checkpoint.performed_by`, the participant who performed the control-point check, must
    hold `operator`, checked by `session checkpoint` through this same parameter. It is the same
    extension again rather than a third policy -- recording what a control point did is an operator
    observation exactly as an action and an observed final state are, which is the act
    `participant_role` defines `operator` by. The record's own `recorded_by` -- who ran the
    recording act -- is resolved here with **no** `required_role`, because nothing states one for it
    and this function invents none.

    *Four (M3C).* A comparison's `performed_by`, the participant who ran the architecture oracle over
    a trial's export, must hold `operator`, checked by `session compare` through this same parameter:
    one more act carried out for a trial. Its optional `recorded_by` is held to no role.

    Those four are the whole policy, because they are the acts a document other than the plan that
    added them states a role for. Everything else is **recorded and not refused**:

    - **`reference.collected_by` on an evidence intake.** Anyone may hand over an artifact, including
      the SUT developer; that is what `source: sut` is *for*, and refusing it would make the weakest
      evidence class unrecordable rather than weak.
    - **`review.reviewed_by`.** M1 Decision #9 models a self-review as recorded-as-non-independent
      rather than refused, and a role rule over the reviewer would make that branch unreachable by a
      second route. `required_role` therefore constrains the performer only.

    It is an additive optional parameter on this one entry point rather than a second resolver
    because M3A-1's whole argument for this function was that "who may this record name" should have
    one answer rather than four, and a role check bolted on beside it would be the second answer.
    The check runs immediately after the performer is resolved and before anything else this
    function does, so a caller that resolves attribution before it writes -- which is the ordering
    every session verb follows -- refuses with nothing written.

    Independence itself is not computed here either: :func:`review.classify_independence` is called
    with the three explicit flags it requires -- a separate reviewer, the review's own attested
    `execution_independent`, and the reviewing participant's declared
    `organizationally_independent_of_sut_vendor` -- and its verdict is returned unchanged. This
    function resolves and delegates; it adds no judgement of its own.

    Raises :class:`WorkbenchError`: `participant-unknown` for either id the register does not carry,
    `role-not-held` for a performer whose entry does not hold `required_role`,
    `attribution-invalid` for a `review` that is not the required pair, and
    `participant-register-invalid` for a `roles` that is not a list or a reviewer entry that carries
    no usable `declared_independence` -- the signature takes any `Mapping`, so the register need not
    be one :func:`load_participant_register` schema-checked, and a `KeyError` escaping this function
    would reach the CLI as exit 3 ("a genuine programming bug") for what is untrusted content.
    """
    performer = participant_by_id(register, performed_by)
    if performer is None:
        raise WorkbenchError(
            code="participant-unknown",
            message=(
                f"the participant register carries no participant with the id {performed_by!r}, so "
                "this record cannot say who performed it. Every record attributes to a participant "
                "frozen into the register when the session was opened."
            ),
            location="performed_by",
        )

    if required_role is not None:
        _require_role(performer, performed_by, required_role)

    if review is None:
        return ResolvedAttribution(performed_by=performer, reviewed_by=None, independence=None)

    _require_review_pair(review)
    reviewer = participant_by_id(register, review["reviewed_by"])
    if reviewer is None:
        raise WorkbenchError(
            code="participant-unknown",
            message=(
                f"the participant register carries no participant with the id "
                f"{review['reviewed_by']!r}, so this record cannot say who reviewed it"
            ),
            location="review.reviewed_by",
        )

    return ResolvedAttribution(
        performed_by=performer,
        reviewed_by=reviewer,
        independence=_review_independence(performed_by, review, reviewer),
    )
