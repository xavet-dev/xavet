"""`resolve_attribution` and the independence classifier it defers to.

This is M3A-2's single attribution entry point: the trial-execution record, the input checkpoint, the
operator result and the G0-G5 gate observation all resolve through it, so "who may this record name"
has one answer rather than four.

Two restraints are the point of the module, and both are asserted rather than assumed:

1. **A self-review is not refused.** `tools/assessment/review.py` and M1 Decision #9 model
   `reviewed_by == performed_by` as a recordable review that is not independent, and `review.py`'s
   own docstring says `execution_independent` may be attested `True` for the same id. An earlier
   draft of this plan refused it, which would have made a branch M1 deliberately models unreachable
   in production.

2. **No role policy by default.** `required_role` defaults to `None`, and with it every caller M3A-1
   wrote keeps exactly the resolver it had. M3A-2a Task 7 states the one rule something other than a
   plan states -- a trial's `performed_by` must hold the `operator` role -- as that additive
   optional parameter, and the section at the foot of this module asserts both halves: the rule where
   it applies, and the untouched M3A-1 behavior where it is not asked for.

The eight-combination table below asserts the resolver's verdict equals `classify_independence`
called directly. That is the whole claim: this function resolves and delegates, and adds no judgement
of its own.
"""

from __future__ import annotations

import builtins
import itertools
from pathlib import Path

import pytest

from tools.assessment import review as review_module
from tools.assessment.workbench.errors import WorkbenchError
from tools.assessment.workbench.participant_register import ResolvedAttribution, resolve_attribution


def _participant(identifier: str, *, organizationally_independent: bool = True, roles=None) -> dict:
    return {
        "id": identifier,
        "name": f"Participant {identifier}",
        "organization": "Independent Assessors Ltd",
        "roles": list(roles or ["operator"]),
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": organizationally_independent,
            "relationship_to_sut": "none declared",
        },
    }


def _register(*participants) -> dict:
    return {
        "register_id": "reg-1",
        "session_id": "ses-1",
        "declared_at": "2026-08-23T00:00:00Z",
        "participants": list(participants),
    }


# --------------------------------------------------------------------------
# Resolution
# --------------------------------------------------------------------------


def test_a_record_without_a_review_resolves_only_its_performer():
    register = _register(_participant("op-1"))

    attribution = resolve_attribution(register, performed_by="op-1")

    assert isinstance(attribution, ResolvedAttribution)
    assert attribution.performed_by["id"] == "op-1"
    assert attribution.reviewed_by is None
    # The absence of a review is not a review that failed, and the report has to tell them apart.
    assert attribution.independence is None


def test_a_reviewed_record_resolves_both_participants():
    register = _register(_participant("op-1"), _participant("rev-1", roles=["reviewer"]))

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "rev-1", "execution_independent": True},
    )

    assert attribution.performed_by["id"] == "op-1"
    assert attribution.reviewed_by["id"] == "rev-1"
    assert attribution.independence.independent is True


def test_the_resolved_participants_are_the_register_entries():
    # Whole entries, not just ids: a report naming an assessor needs their organization and their
    # declared independence, and re-looking them up would be a second place to get it wrong.
    register = _register(_participant("op-1", organizationally_independent=False))

    attribution = resolve_attribution(register, performed_by="op-1")

    assert attribution.performed_by["organization"] == "Independent Assessors Ltd"
    assert (
        attribution.performed_by["declared_independence"][
            "organizationally_independent_of_sut_vendor"
        ]
        is False
    )


# --------------------------------------------------------------------------
# The classifier is deferred to, not reimplemented
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "separate_reviewer,execution_independent,organizationally_independent",
    list(itertools.product([True, False], repeat=3)),
)
def test_the_verdict_equals_classify_independence_called_directly(
    separate_reviewer, execution_independent, organizationally_independent
):
    reviewer_id = "rev-1" if separate_reviewer else "op-1"
    register = _register(
        _participant("op-1", organizationally_independent=organizationally_independent),
        _participant(
            "rev-1",
            organizationally_independent=organizationally_independent,
            roles=["reviewer"],
        ),
    )

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={
            "reviewed_by": reviewer_id,
            "execution_independent": execution_independent,
        },
    )

    expected = review_module.classify_independence(
        performed_by="op-1",
        reviewed_by=reviewer_id,
        execution_independent=execution_independent,
        organizationally_independent=organizationally_independent,
    )
    assert attribution.independence == expected
    assert attribution.independence.independent == (
        separate_reviewer and execution_independent and organizationally_independent
    )


def test_the_reviewers_own_declaration_is_what_is_classified():
    # Not the performer's: `classify_independence` asks whether the *reviewing* participant is
    # organizationally independent, and a resolver that passed the wrong one would silently
    # strengthen or weaken every independence claim built on it.
    register = _register(
        _participant("op-1", organizationally_independent=True),
        _participant("rev-1", organizationally_independent=False, roles=["reviewer"]),
    )

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "rev-1", "execution_independent": True},
    )

    assert attribution.independence.organizationally_independent is False
    assert attribution.independence.independent is False


# --------------------------------------------------------------------------
# A self-review is recorded, not refused
# --------------------------------------------------------------------------


def test_a_self_review_is_classified_rather_than_refused():
    # M1 Decision #9. An earlier draft of the plan raised `attribution-self-review` here, which
    # would have made the `separate_reviewer=False` branch unreachable in production.
    register = _register(_participant("op-1"))

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "op-1", "execution_independent": True},
    )

    assert attribution.independence.separate_reviewer is False
    assert attribution.independence.execution_independent is True
    assert attribution.independence.independent is False
    assert attribution.reviewed_by["id"] == "op-1"


def test_no_role_is_required_of_either_participant():
    # A `developer` performing and an `approver` reviewing resolves cleanly when no `required_role`
    # is asked for. M3A-2a Task 7 states the one rule that exists as an opt-in parameter, so this
    # -- the shape every M3A-1 caller uses -- is unchanged by it.
    register = _register(
        _participant("dev-1", roles=["developer"]),
        _participant("app-1", roles=["approver"]),
    )

    attribution = resolve_attribution(
        register,
        performed_by="dev-1",
        review={"reviewed_by": "app-1", "execution_independent": False},
    )

    assert attribution.performed_by["roles"] == ["developer"]
    assert attribution.reviewed_by["roles"] == ["approver"]


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


def test_an_unknown_performer_is_refused():
    register = _register(_participant("op-1"))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="nobody")

    assert caught.value.issue.code == "participant-unknown"
    assert caught.value.issue.location == "performed_by"


def test_an_unknown_reviewer_is_refused():
    register = _register(_participant("op-1"))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            register,
            performed_by="op-1",
            review={"reviewed_by": "nobody", "execution_independent": True},
        )

    assert caught.value.issue.code == "participant-unknown"
    assert caught.value.issue.location == "review.reviewed_by"


@pytest.mark.parametrize(
    "review",
    [
        {"reviewed_by": "rev-1"},
        {"execution_independent": True},
        {},
    ],
)
def test_a_half_review_is_refused(review):
    # The two fields are required together by both frozen M1 record schemas: a named reviewer
    # without an attested execution-independence claim is half an attestation.
    register = _register(_participant("op-1"), _participant("rev-1", roles=["reviewer"]))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="op-1", review=review)

    assert caught.value.issue.code == "attribution-invalid"


@pytest.mark.parametrize("value", ["true", 1, 0, None, "", []])
def test_a_non_boolean_execution_independent_is_refused(value):
    # It is an attested claim; a merely truthy value would let an unattested one count as one.
    register = _register(_participant("op-1"), _participant("rev-1", roles=["reviewer"]))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            register,
            performed_by="op-1",
            review={"reviewed_by": "rev-1", "execution_independent": value},
        )

    assert caught.value.issue.code == "attribution-invalid"


def test_a_review_that_is_not_a_mapping_is_refused():
    register = _register(_participant("op-1"))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="op-1", review=["rev-1", True])

    assert caught.value.issue.code == "attribution-invalid"


def test_an_empty_register_refuses_every_attribution():
    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(_register(), performed_by="op-1")

    assert caught.value.issue.code == "participant-unknown"


@pytest.mark.parametrize("participants", ["abc", 7, {"op-1": {}}, None])
def test_a_participants_field_that_is_not_a_list_is_refused_not_an_attribute_error(participants):
    # `participant_by_id` is the *first* thing every attribution calls, and the signature takes any
    # `Mapping` -- a caller that assembles a register itself never went through
    # `load_participant_register`'s schema check. Iterating a string yields characters and iterating
    # an integer raises `TypeError`; either way what escapes is not a `WorkbenchError`, which the
    # CLI reports as exit 3, "a genuine programming bug", for untrusted content.
    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution({"participants": participants}, performed_by="op-1")

    assert caught.value.issue.code == "participant-register-invalid"


@pytest.mark.parametrize("entry", [1, "op-1", ["op-1"], None])
def test_a_participant_entry_that_is_not_a_mapping_is_refused_not_an_attribute_error(entry):
    # The same hole one level down: `participant.get("id")` over an entry that is not a mapping.
    # Refused rather than skipped -- an entry that cannot be read may be the participant this
    # record names, and silently passing over it would answer `participant-unknown` about a
    # register nobody could have read in the first place.
    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution({"participants": [entry, _participant("op-1")]}, performed_by="op-1")

    assert caught.value.issue.code == "participant-register-invalid"
    assert caught.value.issue.location == "participants[0]"


def test_a_register_carrying_no_participants_key_is_still_an_unknown_participant():
    # The one shape that is *not* malformed: a register with no participants carries none, and
    # "there is nobody here to attribute to" is what `participant-unknown` says. Kept beside the
    # refusals above so the guard cannot quietly widen into them.
    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution({}, performed_by="op-1")

    assert caught.value.issue.code == "participant-unknown"


def test_a_reviewer_with_no_declared_independence_is_refused_not_a_key_error():
    # The signature takes any `Mapping`, so a caller that assembles a register itself -- rather than
    # loading one through `load_participant_register`, which schema-checks it -- can reach here with
    # a participant `participant.schema.json` would have refused. Every other failure in this
    # function is a `WorkbenchError`; a bare `KeyError` would be exit 3 for untrusted content.
    register = {"participants": [{"id": "a"}, {"id": "b"}]}

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            register,
            performed_by="a",
            review={"reviewed_by": "b", "execution_independent": True},
        )

    assert caught.value.issue.code == "participant-register-invalid"
    assert caught.value.issue.location == "review.reviewed_by"


def test_a_reviewer_whose_declared_independence_is_not_a_mapping_is_refused():
    register = _register(_participant("op-1"), _participant("rev-1"))
    register["participants"][1]["declared_independence"] = "independent, honestly"

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            register,
            performed_by="op-1",
            review={"reviewed_by": "rev-1", "execution_independent": False},
        )

    assert caught.value.issue.code == "participant-register-invalid"


# --------------------------------------------------------------------------
# The role policy (M3A-2a Task 7)
# --------------------------------------------------------------------------
#
# One rule, stated against the one act something other than the plan states a role for: every
# `performed_by` on a trial-execution record -- the record's own and every action's -- must name a
# participant whose frozen register entry holds the `operator` role. It is an additive optional
# parameter on the one attribution entry point rather than a second resolver, because M3A-1's whole
# argument for `resolve_attribution` was that "who may this record name" should have one answer.


def test_a_required_role_the_participant_holds_resolves():
    register = _register(_participant("op-1", roles=["operator"]))

    attribution = resolve_attribution(register, performed_by="op-1", required_role="operator")

    assert attribution.performed_by["id"] == "op-1"
    assert attribution.reviewed_by is None
    assert attribution.independence is None


def test_a_required_role_held_beside_others_resolves():
    # `roles` is an array of the closed `participant_role` vocabulary, so holding the required one
    # among several is the ordinary case, not an edge one.
    register = _register(_participant("op-1", roles=["assessor", "operator", "reviewer"]))

    attribution = resolve_attribution(register, performed_by="op-1", required_role="operator")

    assert attribution.performed_by["roles"] == ["assessor", "operator", "reviewer"]


def test_a_required_role_the_participant_does_not_hold_is_refused():
    register = _register(_participant("dev-1", roles=["developer"]))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="dev-1", required_role="operator")

    assert caught.value.issue.code == "role-not-held"
    assert caught.value.issue.location == "performed_by"
    # The message names both the participant and the role: an operator reading a refusal needs to
    # know which id was rejected and which role it lacked, and neither half alone says that.
    message = caught.value.issue.message
    assert "dev-1" in message
    assert "operator" in message


def test_a_participant_holding_no_roles_at_all_is_refused_as_role_not_held():
    # A missing `roles` is not a malformed register -- `participant.schema.json` requires it, but
    # this signature takes any `Mapping`, and "holds no roles" is exactly what `role-not-held`
    # says. The same distinction `participant_by_id` draws for a missing `participants` key.
    register = {"participants": [{"id": "op-1"}]}

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="op-1", required_role="operator")

    assert caught.value.issue.code == "role-not-held"


@pytest.mark.parametrize("roles", ["operator", 7, {"operator": True}, None])
def test_a_roles_field_that_is_not_a_list_is_refused_not_an_attribute_error(roles):
    # The module's standing guard over untrusted register content: iterating a string yields
    # characters (so `"operator" in "cooperator"` would pass a check nobody made) and `in` over an
    # integer raises `TypeError` -- exit 3, "a genuine programming bug", for untrusted content. A
    # non-list `roles` is a malformed register, which is a different statement from
    # `role-not-held` and gets a different code.
    participant = _participant("op-1")
    participant["roles"] = roles

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            {"participants": [participant]}, performed_by="op-1", required_role="operator"
        )

    assert caught.value.issue.code == "participant-register-invalid"
    assert caught.value.issue.location == "performed_by.roles"


def test_the_role_policy_covers_the_performer_only_and_not_the_reviewer():
    # Stated in the docstring and asserted here: `review.reviewed_by` is recorded and not refused.
    # M1 Decision #9 models a self-review as recorded-as-non-independent, and a role rule over the
    # reviewer would make a branch M1 deliberately models unreachable by a second route.
    register = _register(
        _participant("op-1", roles=["operator"]),
        _participant("app-1", roles=["approver"]),
    )

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "app-1", "execution_independent": True},
        required_role="operator",
    )

    assert attribution.reviewed_by["roles"] == ["approver"]
    assert attribution.independence.independent is True


def test_a_self_review_is_still_classified_rather_than_refused_under_the_role_policy():
    register = _register(_participant("op-1", roles=["operator"]))

    attribution = resolve_attribution(
        register,
        performed_by="op-1",
        review={"reviewed_by": "op-1", "execution_independent": True},
        required_role="operator",
    )

    assert attribution.independence.separate_reviewer is False
    assert attribution.independence.independent is False


# --------------------------------------------------------------------------
# The default preserves M3A-1's behavior exactly
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "roles", [["developer"], ["approver"], ["assessor"], ["reviewer"], ["operator"], []]
)
def test_the_default_required_role_applies_no_role_policy(roles):
    # M3A-1's behavior, unchanged: `required_role` defaults to `None` and every existing caller
    # keeps the resolver it had. The policy is opt-in per record kind, which is what makes it
    # statable for the trial without also guessing one for the four records M3A-2b adds.
    participant = _participant("who-1")
    participant["roles"] = list(roles)

    attribution = resolve_attribution(_register(participant), performed_by="who-1")

    assert attribution.performed_by["roles"] == list(roles)


def test_the_default_still_resolves_and_classifies_a_self_review():
    # The one branch M1 Decision #9 turns on, asserted again beside the new parameter so a role
    # check cannot quietly become unconditional.
    register = _register(_participant("dev-1", roles=["developer"]))

    attribution = resolve_attribution(
        register,
        performed_by="dev-1",
        review={"reviewed_by": "dev-1", "execution_independent": True},
    )

    assert attribution.reviewed_by["id"] == "dev-1"
    assert attribution.independence.separate_reviewer is False
    assert attribution.independence.execution_independent is True
    assert attribution.independence.independent is False


def test_an_explicit_none_is_the_same_as_omitting_it():
    register = _register(_participant("dev-1", roles=["developer"]))

    assert resolve_attribution(
        register, performed_by="dev-1", required_role=None
    ) == resolve_attribution(register, performed_by="dev-1")


# --------------------------------------------------------------------------
# `role-not-held` is raised before anything is written
# --------------------------------------------------------------------------


def test_role_not_held_is_raised_before_any_later_resolution_work():
    # The check sits immediately after the performer is resolved and before the review is even
    # looked at: a `review` that is itself malformed would refuse as `attribution-invalid`, and the
    # code that comes back proves which check ran first. That ordering is what lets every trial
    # verb put the role refusal ahead of its own writes.
    register = _register(_participant("dev-1", roles=["developer"]))

    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(
            register,
            performed_by="dev-1",
            review=["not", "a", "mapping"],
            required_role="operator",
        )

    assert caught.value.issue.code == "role-not-held"


def test_the_role_check_writes_nothing_because_the_resolver_performs_no_io(monkeypatch, tmp_path):
    # The strongest statement available at this level, and the honest one: `resolve_attribution` is
    # a pure resolver over a register mapping, so a refusal cannot have written anything -- there is
    # no path through it that touches the filesystem at all. Every file-opening entry point the
    # module could reach is recorded (not blocked, so a failure still formats normally) and asserted
    # unused. The caller-level assertion -- that each trial verb refuses before its commit -- lands
    # with Task 8's `start_trial`, the first caller that passes `required_role`.
    touched = []

    def _recorder(name, original):
        def _wrapper(*args, **kwargs):
            touched.append(name)
            return original(*args, **kwargs)

        return _wrapper

    monkeypatch.setattr(builtins, "open", _recorder("builtins.open", builtins.open))
    for method in ("open", "read_text", "read_bytes", "write_text", "write_bytes"):
        monkeypatch.setattr(Path, method, _recorder("Path." + method, getattr(Path, method)))
    monkeypatch.chdir(tmp_path)

    register = _register(_participant("dev-1", roles=["developer"]))
    with pytest.raises(WorkbenchError) as caught:
        resolve_attribution(register, performed_by="dev-1", required_role="operator")

    assert touched == []
    assert caught.value.issue.code == "role-not-held"
    assert list(tmp_path.iterdir()) == []
