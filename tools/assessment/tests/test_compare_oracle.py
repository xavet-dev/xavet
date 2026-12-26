"""The comparison-result schema and the oracle.

Everything M3B-2a produced before this point states a fact. This is the module that judges, and the
schema that carries the judgement out of the process. Four claims are worth stating up front,
because each is a decision rather than mechanics and each has a test whose only job is to keep it
from being quietly reversed.

* **The kind set is closed in three places, and the three are held to being one.**
  `oracle.FINDING_KINDS` is the module's declaration, `catalog/vocabulary.yaml`'s
  `architecture_finding_kind` is the normative source an assessor reads and the one the committed
  result schema `$ref`s, and *what the oracle actually emits* is a third thing entirely. The
  equality is asserted in both directions, over all three: a member nothing emits is a promise
  nothing keeps, and an emission with no member is a term reaching a report that nobody agreed to.
  The second is also unconstructible -- `KindedFindingDraft` refuses an unknown kind -- and three of
  the eleven kinds are *aliased* from the producing module's own reason constant, so those cannot
  drift at all. This is the same treatment M3B-1b's `DEFECT_KINDS` got, and it exists because five
  separate errors in this plan were hand-written enumerations that nothing derived or checked.
* **The oracle reads five inputs, not one.** "Three sources" was a plan-review finding, so the five
  are separate parameters and each is driven with the other four empty. A difference that is
  *empty* still produces four kinds, which is the sharpest form the claim takes.
* **A collision suppresses the missing report, inside the oracle.** The collided key is by
  construction absent from `entities`, so the difference always also calls the fact missing.
  `produce_findings` applies `consistency.suppress_collided_missing` before `missing` becomes
  anything, which is what makes the rule non-optional rather than something a caller may forget.
* **A draft is unattributed.** No `id`, no `detected_at`. A timestamp taken inside the comparison
  would make one comparison produce different bytes on every run, which is the property M3B-1b's
  `read` already holds and a re-run of an assessment needs.

The `Difference` and `CandidateConsistency` values below are constructed **directly** rather than
computed by `diff.compute_difference`/`consistency.check_candidate`. That is deliberate: the
oracle's contract is over those two values, and driving eleven kinds out of one hand-built candidate
document would make each test's failure ambiguous between the oracle and its producers, which have
their own suites.

`test_compare_oracle_seeded.py` drives the oracle through the whole pipeline instead: one
integration test over the real producers, then the seeded-defect fixtures and the known-good bundle
of Task 8. `_seeded_reference` in `_oracle_inputs.py` authors, per run, the contract that the
identity maps of `fixtures/identity-map/seeded/` name.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from tools.assessment import applicability
from tools.assessment.catalog import render
from tools.assessment.compare import consistency, diff, oracle
from tools.assessment.tests import _arxml_doubles, _compare_doubles
from tools.assessment.tests._oracle_inputs import (
    ASSESSMENT_DIR,
    CANDIDATE_KEYS,
    COMPONENT,
    EXPECTED_KEYS,
    FIXTURE_DIR,
    INTERFACE,
    OTHER_PORT,
    PORT,
    SCHEMA_NAME,
    TEST_CASE,
    _blocked_validation,
    _defect,
    _policy,
)

SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / SCHEMA_NAME

#: The vocabulary term this milestone added, named once so that a rename has one place to fail.
VOCABULARY_CONCEPT = "architecture_finding_kind"

#: Each kind's `finding_category`, exactly as the plan's own "Finding kinds, their sources and their
#: categories" table assigns them. Written out by hand **here**, in the test, as the expectation the
#: module's `FINDING_CATEGORIES` mapping is checked against -- the same treatment Task 5 gave the
#: eleven reference positions, and for the same reason: correcting one hand-written list with
#: another proves nothing, so exactly one of the two is hand-written and it is this one.
EXPECTED_CATEGORIES = {
    "missing-required-entity": "artifact",
    "unexpected-entity": "artifact",
    "field-mismatch": "artifact",
    "unmapped-reference-target": "artifact",
    "dangling-reference": "artifact",
    "ambiguous-reference": "artifact",
    "duplicate-declaration": "artifact",
    "identity-collision": "artifact",
    "unmapped-canonical-id": "assessability",
    "candidate-repair": "artifact",
    "validation-not-clean": "artifact",
}

#: Every `invalid/` fixture with **every** error it is supposed to provoke, and no other, in
#: `_arxml_doubles.error_signature`'s reading. Same shape as M3B-1a's, M3B-1b's and Task 1's tables,
#: and for the same two reasons: a keyword plus a message substring names no *rule*, and pinning the
#: whole set is what notices a fixture that later becomes invalid for a second, accidental reason.
INVALID_FIXTURE_ERRORS = {
    "unrecognized-kind": {
        ("enum", "$.results[0].kind", ("items", "properties", "kind", "enum")),
    },
    "finding-missing-a-required-field": {
        ("required", "$.results[0].finding", ("items", "properties", "finding", "required")),
    },
}

#: The one id here that is *not* one of the real ones in `_oracle_inputs.py`, because its whole job
#: is to be a `canonical_id` the manifest does not carry.
NOT_A_FACT = "architecture:arxml-graph-entity:port/authored/NotAFact"

COLLECTIONS = {
    COMPONENT: "components",
    PORT: "ports",
    OTHER_PORT: "ports",
    INTERFACE: "interfaces",
}


# --------------------------------------------------------------------------
# Builders.
# --------------------------------------------------------------------------


def _empty_difference():
    return diff.Difference(missing=(), unexpected=(), differing=())


def _empty_consistency():
    return consistency.CandidateConsistency(references=(), collisions=())


def _candidate(defects=(), duplicates=()):
    """A candidate projection carrying the two blocks the oracle reads out of one.

    `defects` produces `candidate-repair`, and `duplicate_entities` produces
    `duplicate-declaration` -- the kind added so that a duplicated key is reported by something no
    policy and no identity map can narrow. Both are read from the projection *directly* rather than
    arriving as a `CandidateConsistency`, which is what makes that unsuppressability structural:
    there is no parameter on this path a policy could act through.

    Everything else the oracle needs about a candidate does arrive as a `CandidateConsistency`, so a
    fixture here that modelled entities would be modelling something this module never looks at.
    """
    return {
        "schema_version": "1",
        "entities": {},
        "duplicate_entities": [dict(group) for group in duplicates],
        "defects": list(defects),
    }


def _duplicate_group(key=None, collections=("ports",), occurrences=2):
    """`_compare_doubles.duplicate_group`, defaulted to the key `_collision()` collides on.

    The default is what makes the battery's two duplicate-driven kinds describe one condition of one
    document rather than two unrelated ones -- which is also what pins the decision that a *bound*
    duplicated key produces both. Only that default is this suite's; the group's shape is the shared
    builder's, after Task 5's suite and this one grew two incompatible signatures for it.

    No provenance: nothing here reads a `path` or a `location`, and a fixture carrying a line number
    no test reads is a fixture inviting one to be read.
    """
    return _compare_doubles.duplicate_group(
        CANDIDATE_KEYS[OTHER_PORT] if key is None else key,
        collections=collections,
        occurrences=occurrences,
    )


def _missing(canonical_id=PORT):
    return diff.MissingEntity(
        canonical_id=canonical_id,
        expected_key=EXPECTED_KEYS[canonical_id],
        collection=COLLECTIONS[canonical_id],
    )


def _unexpected(candidate_key="/Sut/Pkg/VendorOnly", collection="ports"):
    return diff.UnexpectedEntity(candidate_key=candidate_key, collection=collection)


def _differing(*fields, canonical_id=PORT):
    return diff.DifferingEntity(
        canonical_id=canonical_id,
        collection=COLLECTIONS[canonical_id],
        expected_key=EXPECTED_KEYS[canonical_id],
        candidate_key=CANDIDATE_KEYS[canonical_id],
        fields=tuple(fields),
    )


def _value_mismatch(name="direction", expected="required", candidate="provided"):
    return diff.FieldDifference(
        field=name,
        reason=diff.REASON_VALUE_MISMATCH,
        expected=expected,
        candidate=candidate,
    )


def _unmapped_field(name="interface_key"):
    return diff.FieldDifference(
        field=name,
        reason=diff.REASON_UNMAPPED_REFERENCE_TARGET,
        expected=INTERFACE,
        candidate=diff.UNMAPPED,
    )


def _reference_issue(reason, field="interface_key", target="/Sut/Pkg/If/NoSuchInterface"):
    return consistency.ReferenceIssue(
        candidate_key=CANDIDATE_KEYS[PORT],
        collection="ports",
        field=field,
        target_key=target,
        reason=reason,
    )


def _collision(canonical_id=PORT):
    return consistency.IdentityCollision(
        canonical_id=canonical_id,
        candidate_key=CANDIDATE_KEYS[canonical_id],
        collections=("ports",),
        occurrence_count=2,
    )


def _every_kind_drafts(policy=None):
    """One call to the oracle whose inputs provoke **every** kind, once each.

    The battery the closed-set claim is checked against, and the thing that makes "a member nothing
    emits fails a test" true rather than aspirational: adding a member to the catalog without
    teaching this fixture to provoke it fails the equality below.
    """
    difference = diff.Difference(
        missing=(_missing(),),
        unexpected=(_unexpected(),),
        differing=(_differing(_value_mismatch(), _unmapped_field()),),
    )
    checked = consistency.CandidateConsistency(
        references=(
            _reference_issue(consistency.REASON_DANGLING_REFERENCE),
            _reference_issue(
                consistency.REASON_AMBIGUOUS_REFERENCE,
                field="owner_key",
                target=CANDIDATE_KEYS[COMPONENT],
            ),
        ),
        collisions=(_collision(canonical_id=OTHER_PORT),),
    )
    return oracle.produce_findings(
        difference=difference,
        consistency=checked,
        candidate=_candidate(defects=(_defect(),), duplicates=(_duplicate_group(),)),
        unmapped_canonical_ids=(NOT_A_FACT,),
        validation=_blocked_validation(),
        policy=policy or _policy(),
    )


def _by_kind(drafts):
    index = {}
    for draft in drafts:
        index.setdefault(draft.kind, []).append(draft)
    return index


@pytest.fixture(scope="module")
def validator():
    return _arxml_doubles.schema_validator(SCHEMA_PATH)


@pytest.fixture(scope="module")
def vocabulary_members():
    vocabulary = render.load_vocabulary()
    return set(vocabulary["$defs"][VOCABULARY_CONCEPT]["enum"])


# --------------------------------------------------------------------------
# The closed kind set, in both directions, over all three statements of it.
# --------------------------------------------------------------------------


def test_the_kind_set_the_oracle_can_emit_equals_the_vocabulary_terms_members(
    vocabulary_members,
):
    """The task's spine. Three statements of one closed set, asserted equal in both directions.

    A member the vocabulary carries and nothing emits is a promise to a report that nothing keeps; a
    kind the oracle emits and the catalog does not carry is a term reaching an assessor that nobody
    agreed to -- and it would also make the committed result schema reject the oracle's own output,
    since `kind` `$ref`s that very term.
    """
    declared = set(oracle.FINDING_KINDS)
    emitted = set(oracle.emitted_kinds(_every_kind_drafts()))

    assert declared == vocabulary_members
    assert emitted == vocabulary_members
    assert emitted == declared
    assert len(oracle.FINDING_KINDS) == len(declared), "FINDING_KINDS repeats a member"


def test_an_emission_with_no_vocabulary_member_is_unconstructible():
    """The half of the closed-set claim no equality test can make.

    `KindedFindingDraft` refuses a kind outside `FINDING_KINDS`, exactly as `diff.FieldDifference`
    refuses a reason outside its own set -- so an unagreed term is not merely caught by a test that
    someone could delete, it cannot be built.
    """
    a_draft = _every_kind_drafts()[0].draft
    with pytest.raises(ValueError) as excinfo:
        oracle.KindedFindingDraft(kind="wrong-direction", draft=a_draft)
    assert "wrong-direction" in str(excinfo.value)


def test_three_kinds_are_aliased_from_their_producers_own_reason_constants():
    """Not tidiness: these three name one condition that two modules both have to spell.

    Aliasing rather than restating makes them one string, so the drift the equality test above
    detects cannot arise for these three in the first place.
    """
    assert oracle.KIND_DANGLING_REFERENCE is consistency.REASON_DANGLING_REFERENCE
    assert oracle.KIND_AMBIGUOUS_REFERENCE is consistency.REASON_AMBIGUOUS_REFERENCE
    assert oracle.KIND_UNMAPPED_REFERENCE_TARGET is diff.REASON_UNMAPPED_REFERENCE_TARGET
    # And every reason either producer can emit reaches a kind -- a reason with no kind would be a
    # condition detected and then silently dropped.
    assert set(oracle.REFERENCE_ISSUE_KINDS) == set(consistency.REFERENCE_ISSUE_REASONS)
    assert set(oracle.FIELD_DIFFERENCE_KINDS) == set(diff.FIELD_DIFFERENCE_REASONS)
    assert set(oracle.FIELD_DIFFERENCE_KINDS.values()) <= set(oracle.FINDING_KINDS)
    assert set(oracle.REFERENCE_ISSUE_KINDS.values()) <= set(oracle.FINDING_KINDS)


def test_the_unexpected_entity_policy_triple_is_the_catalogs_own(vocabulary_members):
    """The other closed set this module restates, checked against the catalog for the same reason.

    `applicability.py`'s rule ids are restated the same way and cross-checked the same way: the
    module keeps no import-time dependency on `catalog_loader`, and the copy is a *checked* one.
    """
    vocabulary = render.load_vocabulary()
    assert oracle.UNEXPECTED_ENTITY_POLICIES == set(
        vocabulary["$defs"]["unexpected_entity_policy"]["enum"]
    )


# --------------------------------------------------------------------------
# Five inputs, not one.
# --------------------------------------------------------------------------


def test_six_kinds_arise_from_inputs_whose_difference_is_empty():
    """The sharpest form of "five inputs, not one".

    If the oracle read only the difference -- or read the other four *through* it -- an empty
    difference would produce nothing at all. It produces four kinds from four different inputs, and
    the candidate projection's own `defects` and `duplicate_entities` produce two more.
    """
    drafts = oracle.produce_findings(
        difference=_empty_difference(),
        consistency=consistency.CandidateConsistency(
            references=(_reference_issue(consistency.REASON_DANGLING_REFERENCE),),
            collisions=(_collision(),),
        ),
        candidate=_candidate(defects=(_defect(),), duplicates=(_duplicate_group(),)),
        unmapped_canonical_ids=(NOT_A_FACT,),
        validation=_blocked_validation(),
        policy=_policy(),
    )

    assert oracle.emitted_kinds(drafts) == (
        oracle.KIND_DANGLING_REFERENCE,
        oracle.KIND_DUPLICATE_DECLARATION,
        oracle.KIND_IDENTITY_COLLISION,
        oracle.KIND_UNMAPPED_CANONICAL_ID,
        oracle.KIND_CANDIDATE_REPAIR,
        oracle.KIND_VALIDATION_NOT_CLEAN,
    )


@pytest.mark.parametrize(
    "kind,inputs",
    [
        (
            oracle.KIND_MISSING_REQUIRED_ENTITY,
            {"difference": diff.Difference(missing=(_missing(),), unexpected=(), differing=())},
        ),
        (
            oracle.KIND_UNEXPECTED_ENTITY,
            {"difference": diff.Difference(missing=(), unexpected=(_unexpected(),), differing=())},
        ),
        (
            oracle.KIND_FIELD_MISMATCH,
            {
                "difference": diff.Difference(
                    missing=(), unexpected=(), differing=(_differing(_value_mismatch()),)
                )
            },
        ),
        (
            oracle.KIND_UNMAPPED_REFERENCE_TARGET,
            {
                "difference": diff.Difference(
                    missing=(), unexpected=(), differing=(_differing(_unmapped_field()),)
                )
            },
        ),
        (
            oracle.KIND_DANGLING_REFERENCE,
            {
                "consistency": consistency.CandidateConsistency(
                    references=(_reference_issue(consistency.REASON_DANGLING_REFERENCE),),
                    collisions=(),
                )
            },
        ),
        (
            oracle.KIND_AMBIGUOUS_REFERENCE,
            {
                "consistency": consistency.CandidateConsistency(
                    references=(_reference_issue(consistency.REASON_AMBIGUOUS_REFERENCE),),
                    collisions=(),
                )
            },
        ),
        (
            oracle.KIND_IDENTITY_COLLISION,
            {
                "consistency": consistency.CandidateConsistency(
                    references=(), collisions=(_collision(),)
                )
            },
        ),
        (
            oracle.KIND_DUPLICATE_DECLARATION,
            {"candidate": _candidate(duplicates=(_duplicate_group(),))},
        ),
        (oracle.KIND_UNMAPPED_CANONICAL_ID, {"unmapped_canonical_ids": (NOT_A_FACT,)}),
        (oracle.KIND_CANDIDATE_REPAIR, {"candidate": _candidate(defects=(_defect(),))}),
        (oracle.KIND_VALIDATION_NOT_CLEAN, {"validation": _blocked_validation()}),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_each_kind_is_produced_by_exactly_one_input_with_the_others_empty(kind, inputs):
    """Every kind, produced on its own. This is Task 9's independence demonstration, written once
    here so that it is a property of the module rather than of a later verification pass."""
    call = {
        "difference": _empty_difference(),
        "consistency": _empty_consistency(),
        "candidate": _candidate(),
        "unmapped_canonical_ids": (),
        "validation": None,
        "policy": _policy(),
    }
    call.update(inputs)
    drafts = oracle.produce_findings(**call)

    assert oracle.emitted_kinds(drafts) == (kind,)


def _every_input_empty():
    return {
        "difference": _empty_difference(),
        "consistency": _empty_consistency(),
        "candidate": _candidate(),
        "unmapped_canonical_ids": (),
        "validation": None,
        "policy": _policy(),
    }


#: The five inputs, each mapped onto the call that carries it.
#:
#: The test above says every *kind* can be produced alone; this one says every *input* can, which is
#: the claim Task 9's checkbox actually makes and is not the same statement. Two of them share a
#: parameter -- the candidate read alone and the candidate read against the map both arrive as a
#: `CandidateConsistency` -- so "five inputs" is only true if those two are separable inside it, and
#: `test_the_two_readings_of_the_candidate_are_separable` below is what settles that.
FIVE_INPUTS = {
    "the difference": {
        "difference": diff.Difference(missing=(_missing(),), unexpected=(), differing=())
    },
    "the candidate projection alone": {
        "consistency": consistency.CandidateConsistency(
            references=(_reference_issue(consistency.REASON_DANGLING_REFERENCE),), collisions=()
        ),
        "candidate": _candidate(defects=(_defect(),), duplicates=(_duplicate_group(),)),
    },
    "the candidate joined with the identity map": {
        "consistency": consistency.CandidateConsistency(references=(), collisions=(_collision(),))
    },
    "the map joined with the fact manifest": {"unmapped_canonical_ids": (NOT_A_FACT,)},
    "the validation record": {"validation": _blocked_validation()},
}


def test_the_oracle_takes_exactly_the_five_inputs_and_the_policy():
    """Derived from the signature rather than counted by hand, because a hand-counted enumeration
    is what nine of this plan's own errors were. A sixth input, or a fifth folded into another,
    fails here before any of the independence tests below get to be misleading."""
    parameters = set(inspect.signature(oracle.produce_findings).parameters)

    assert parameters == {
        "difference",
        "consistency",
        "candidate",
        "unmapped_canonical_ids",
        "validation",
        "policy",
    }
    assert len(FIVE_INPUTS) == 5
    assert set(_every_input_empty()) == parameters


def test_all_five_inputs_empty_produces_nothing_at_all():
    """The floor the five tests below stand on: whatever each of them produces, it produced it from
    the one input it was given."""
    assert oracle.produce_findings(**_every_input_empty()) == ()


@pytest.mark.parametrize("input_name", sorted(FIVE_INPUTS))
def test_each_of_the_five_inputs_produces_a_finding_with_the_other_four_empty(input_name):
    call = _every_input_empty()
    call.update(FIVE_INPUTS[input_name])
    drafts = oracle.produce_findings(**call)

    assert drafts, f"{input_name} produced nothing on its own"


def test_the_two_readings_of_the_candidate_are_separable():
    """The one pair that could quietly make "five inputs" four.

    `references` is what one document says about itself and `collisions` is what it says once an
    identity map is laid over it; they travel in one `CandidateConsistency`, so if either could only
    be driven together with the other they would be one input wearing two names. Each is driven with
    the other empty, and neither produces the other's kind.
    """
    alone = _every_input_empty()
    alone.update(FIVE_INPUTS["the candidate projection alone"])
    joined = _every_input_empty()
    joined.update(FIVE_INPUTS["the candidate joined with the identity map"])

    alone_kinds = set(oracle.emitted_kinds(oracle.produce_findings(**alone)))
    joined_kinds = set(oracle.emitted_kinds(oracle.produce_findings(**joined)))

    assert alone_kinds == {
        oracle.KIND_DANGLING_REFERENCE,
        oracle.KIND_DUPLICATE_DECLARATION,
        oracle.KIND_CANDIDATE_REPAIR,
    }
    assert joined_kinds == {oracle.KIND_IDENTITY_COLLISION}
    assert alone_kinds & joined_kinds == set()


# --------------------------------------------------------------------------
# The three places `finding.schema.json` is tighter than it looks.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", oracle.FINDING_KINDS)
def test_each_kind_carries_the_category_the_plans_table_assigns(kind):
    drafts = _by_kind(_every_kind_drafts())[kind]

    assert drafts, f"the every-kind battery produced no {kind}"
    for draft in drafts:
        assert draft.draft.finding_category == EXPECTED_CATEGORIES[kind]


def test_the_modules_category_table_is_the_plans_table():
    """`FINDING_CATEGORIES` against the hand-written expectation above, as a whole mapping.

    Per-kind assertions alone would not notice a *surplus* entry, and a category for a kind that no
    longer exists is exactly the residue a rename leaves behind.
    """
    assert dict(oracle.FINDING_CATEGORIES) == EXPECTED_CATEGORIES


@pytest.mark.parametrize("kind", oracle.FINDING_KINDS)
def test_every_finding_is_scoped_to_the_architecture_layer_and_cites_a_test_case(kind):
    """`scope_entry` admits only `use_case_id`/`layer`/`operation` and closes the object, and
    `ref_kind` draws on a closed five-value vocabulary of which `test-case` is the only member a
    comparison legitimately cites. Both are asserted per kind rather than once, because the failure
    they guard against is one producer out of ten assembling its own dict."""
    for draft in _by_kind(_every_kind_drafts())[kind]:
        assert draft.draft.affected_scope == [{"layer": "architecture"}]
        assert draft.draft.source_refs == [{"ref_kind": "test-case", "ref": TEST_CASE}]


def test_the_canonical_id_leads_the_description_where_there_is_one():
    """The `canonical_id` has no schema-admitted home, so it leads the description in a stable form.

    Only the kinds that *have* one: an unexpected entity is unexpected precisely because no fact
    names it, so a finding claiming a `canonical_id` for it would be inventing one.
    """
    index = _by_kind(_every_kind_drafts())
    for kind, canonical_id in (
        (oracle.KIND_MISSING_REQUIRED_ENTITY, PORT),
        (oracle.KIND_FIELD_MISMATCH, PORT),
        (oracle.KIND_UNMAPPED_REFERENCE_TARGET, PORT),
        (oracle.KIND_IDENTITY_COLLISION, OTHER_PORT),
        (oracle.KIND_UNMAPPED_CANONICAL_ID, NOT_A_FACT),
    ):
        assert index[kind][0].draft.description.startswith(f"{canonical_id}: "), kind

    # And where there is none, the leading form still holds -- with the candidate key instead.
    assert index[oracle.KIND_UNEXPECTED_ENTITY][0].draft.description.startswith(
        "/Sut/Pkg/VendorOnly: "
    )


def test_a_policy_without_a_test_case_id_is_refused():
    """`source_refs` is required with `minItems: 1`, so a comparison with nothing to cite could
    produce no schema-valid finding at all. Refusing at the policy rather than at the finding is
    what makes that a statement about the input rather than a surprise ten findings later."""
    with pytest.raises(ValueError):
        oracle.ComparisonPolicy(test_case_id="")


# --------------------------------------------------------------------------
# The policy triple.
# --------------------------------------------------------------------------


def _unexpected_drafts(policy):
    return oracle.produce_findings(
        difference=diff.Difference(
            missing=(),
            unexpected=(_unexpected(), _unexpected(candidate_key="/Sut/Pkg/AgreedExtra")),
            differing=(),
        ),
        consistency=_empty_consistency(),
        candidate=_candidate(),
        policy=policy,
    )


def test_forbid_emits_an_unexpected_entity_for_every_one():
    drafts = _unexpected_drafts(_policy(unexpected_entity_policy=oracle.POLICY_FORBID))

    assert len(drafts) == 2
    assert {draft.kind for draft in drafts} == {oracle.KIND_UNEXPECTED_ENTITY}
    assert all("forbid" in draft.draft.description for draft in drafts)


def test_report_only_emits_the_same_findings_and_says_so():
    """`forbid` and `report-only` differ in what the finding *says*, not in whether it exists.

    The plan words that difference as severity; `finding.schema.json` carries no severity field and
    this plan consumes that contract rather than amending it, so the policy in force travels in the
    description -- the same schema-admitted home the `canonical_id` uses, and the only one there is.
    """
    forbidden = _unexpected_drafts(_policy(unexpected_entity_policy=oracle.POLICY_FORBID))
    reported = _unexpected_drafts(_policy(unexpected_entity_policy=oracle.POLICY_REPORT_ONLY))

    assert len(reported) == len(forbidden) == 2
    assert all("report-only" in draft.draft.description for draft in reported)
    assert [draft.draft.description for draft in reported] != [
        draft.draft.description for draft in forbidden
    ]


def test_allow_listed_consumes_its_allow_list():
    drafts = _unexpected_drafts(
        _policy(
            unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
            allow_list=("/Sut/Pkg/AgreedExtra",),
        )
    )

    assert len(drafts) == 1
    assert drafts[0].draft.description.startswith("/Sut/Pkg/VendorOnly: ")


def test_an_allow_list_is_inert_under_the_other_two_policies():
    """Non-vacuity for the allow-list, in the direction that matters.

    An allow-list consulted under `forbid` would silently weaken the strictest policy there is,
    which is precisely the failure an operator narrowing a policy for one run would never see.
    """
    drafts = _unexpected_drafts(
        _policy(
            unexpected_entity_policy=oracle.POLICY_FORBID,
            allow_list=("/Sut/Pkg/AgreedExtra",),
        )
    )

    assert len(drafts) == 2


def test_an_unknown_policy_is_refused():
    with pytest.raises(ValueError):
        _policy(unexpected_entity_policy="allow-everything")


# --------------------------------------------------------------------------
# The one kind no policy reaches.
#
# The route this section closes was live: a candidate declaring one key twice,
# with that key on the assessor's allow-list, produced **zero** findings. The
# difference filed the unbound duplicate under `unexpected`, the allow-list
# waived it, and `identity-collision` -- the other statement about a duplicated
# key -- cannot be made about a key the map binds to nothing. Both statements
# were contingent, and one line of policy silenced both.
# --------------------------------------------------------------------------


def _duplicate_only_drafts(policy, duplicates=None, difference=None):
    """The oracle over a candidate whose only content is a duplicated key."""
    return oracle.produce_findings(
        difference=difference or _empty_difference(),
        consistency=_empty_consistency(),
        candidate=_candidate(duplicates=duplicates or (_duplicate_group(),)),
        policy=policy,
    )


@pytest.mark.parametrize(
    "policy",
    [
        _policy(unexpected_entity_policy=oracle.POLICY_FORBID),
        _policy(unexpected_entity_policy=oracle.POLICY_REPORT_ONLY),
        _policy(
            unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
            allow_list=(CANDIDATE_KEYS[OTHER_PORT],),
        ),
        _policy(unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED, allow_list=()),
        _policy(
            unexpected_entity_policy=oracle.POLICY_FORBID,
            allow_list=(CANDIDATE_KEYS[OTHER_PORT],),
        ),
    ],
    ids=["forbid", "report-only", "allow-listed-naming-it", "allow-listed-not", "forbid+list"],
)
def test_no_policy_suppresses_a_duplicate_declaration(policy):
    """The regression. Every policy the catalog admits, including the one that closed the route.

    Parameterized over the *policies* rather than asserted once, because the defect was not that
    one policy was wrong -- it was that the reporting of a duplicated key went through a producer a
    policy could reach at all.
    """
    drafts = _duplicate_only_drafts(policy)

    assert oracle.emitted_kinds(drafts) == (oracle.KIND_DUPLICATE_DECLARATION,)
    assert drafts[0].draft.description.startswith(f"{CANDIDATE_KEYS[OTHER_PORT]}: ")


def test_the_allow_listed_route_that_produced_nothing_now_produces_exactly_one_finding():
    """The reported shape end to end through the two production functions.

    An unbound duplicated key that the difference files under `unexpected` and the allow-list then
    waives: the `unexpected-entity` is still waived -- that is what an allow-list is for -- and the
    duplication is reported anyway. An allow-list says an entity is permitted; it does not say that
    declaring it twice is.
    """
    key = "/Sut/Pkg/VendorOnly"
    unexpected_difference = diff.Difference(
        missing=(), unexpected=(_unexpected(candidate_key=key),), differing=()
    )
    waived = _policy(unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED, allow_list=(key,))

    drafts = _duplicate_only_drafts(
        waived,
        duplicates=(_duplicate_group(key=key),),
        difference=unexpected_difference,
    )

    assert oracle.emitted_kinds(drafts) == (oracle.KIND_DUPLICATE_DECLARATION,)


def test_a_duplicate_of_a_bound_key_produces_both_kinds_and_neither_suppresses_the_other():
    """The decision this milestone had to make, pinned.

    A duplicated key the identity map *binds* produces `duplicate-declaration` **and**
    `identity-collision`. The two say different things -- one that the document declares the key
    twice, the other which selected fact that put out of reach -- and restricting the first to the
    unbound case would put the identity map back in charge of whether the plainest fact about the
    document gets said, which is the same shape of hole one input further along.
    """
    drafts = oracle.produce_findings(
        difference=_empty_difference(),
        consistency=consistency.CandidateConsistency(
            references=(), collisions=(_collision(canonical_id=OTHER_PORT),)
        ),
        candidate=_candidate(duplicates=(_duplicate_group(),)),
        policy=_policy(
            unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
            allow_list=(CANDIDATE_KEYS[OTHER_PORT],),
        ),
    )

    assert oracle.emitted_kinds(drafts) == (
        oracle.KIND_DUPLICATE_DECLARATION,
        oracle.KIND_IDENTITY_COLLISION,
    )


def test_one_finding_per_duplicated_key_however_the_projection_spells_it():
    """The invariant the kind is worth having: one finding per duplicated *key*.

    Three shapes at once -- a triple declaration, two occurrences in different collections, and one
    key split across two groups, which `duplicate_entities` being an array makes representable and
    its schema does not forbid. The last is the one that would otherwise state one condition twice.
    """
    duplicates = (
        _duplicate_group(key="/Sut/Pkg/Triple", occurrences=3),
        _duplicate_group(key="/Sut/Pkg/Crossed", collections=("ports", "components")),
        _duplicate_group(key="/Sut/Pkg/Split"),
        _duplicate_group(key="/Sut/Pkg/Split"),
    )
    drafts = _duplicate_only_drafts(_policy(), duplicates=duplicates)

    assert [draft.draft.description.split(": ", 1)[0] for draft in drafts] == [
        "/Sut/Pkg/Crossed",
        "/Sut/Pkg/Split",
        "/Sut/Pkg/Triple",
    ]
    assert "3 times" in drafts[2].draft.description
    assert "in components, ports" in drafts[0].draft.description
    assert "4 times" in drafts[1].draft.description


def test_the_duplicate_producer_reads_the_candidate_and_takes_the_policy_only_to_cite_it():
    """The structural half of "no policy suppresses this", which no output assertion can make.

    A `ComparisonPolicy` differing in *everything but* the test case id produces byte-identical
    descriptions, so there is no branch in the producer for a future policy field to be threaded
    into. Compare `_unexpected_entities`, whose output legitimately changes with the policy.
    """
    strict = _duplicate_only_drafts(_policy(unexpected_entity_policy=oracle.POLICY_FORBID))
    lax = _duplicate_only_drafts(
        _policy(
            unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
            allow_list=(CANDIDATE_KEYS[OTHER_PORT], "/Sut/Anything"),
        )
    )

    assert [draft.draft.description for draft in strict] == [
        draft.draft.description for draft in lax
    ]


# --------------------------------------------------------------------------
# Repairs, the suppression and attribution.
# --------------------------------------------------------------------------


def test_two_differing_fields_of_one_reason_produce_two_findings():
    """One finding per differing **field**, not per differing entity, at the oracle as well.

    `_every_kind_drafts` differs in two fields of two *different* reasons, so each kind's loop emits
    one regardless of whether the loop stops after the first match -- and a `break` after the first
    emitted field in `_field_differences` passed every test in this suite. This is the entity that
    discriminates: two fields, one reason, and both have to be named.
    """
    entry = _differing(
        diff.FieldDifference(
            field="direction",
            reason=diff.REASON_VALUE_MISMATCH,
            expected="required",
            candidate="provided",
        ),
        diff.FieldDifference(
            field="interface_key",
            reason=diff.REASON_VALUE_MISMATCH,
            expected=INTERFACE,
            candidate="architecture:arxml-graph-entity:interface/authored/Other",
        ),
    )
    drafts = oracle.produce_findings(
        difference=diff.Difference(missing=(), unexpected=(), differing=(entry,)),
        consistency=_empty_consistency(),
        candidate=_candidate(),
        policy=_policy(),
    )

    assert [draft.kind for draft in drafts] == [oracle.KIND_FIELD_MISMATCH] * 2
    descriptions = [draft.draft.description for draft in drafts]
    assert "`direction`" in descriptions[0]
    assert "`interface_key`" in descriptions[1]
    # Both name the same entity, which is what makes "one finding per field" a statement about the
    # artifact rather than about the difference.
    assert all(entry.canonical_id in description for description in descriptions)


def test_every_defects_entry_becomes_a_candidate_repair_finding():
    """**Every** entry, including one naming an entity that matched perfectly and one whose `key` is
    `null`.

    The perfectly-matched case is the one a "report what differs" reading of the oracle would drop:
    the reader had to depart from the document's own bytes to read it, and whether the repaired
    entity then happened to compare equal says nothing about whether the departure mattered. The
    null key is an entry read from a structural node, which has no identity of its own.
    """
    defects = (
        _defect(key=CANDIDATE_KEYS[PORT], defect="short-name-escaped"),
        _defect(key=None, defect="short-name-dropped", field="short_name", raw="  "),
    )
    drafts = oracle.produce_findings(
        difference=_empty_difference(),
        consistency=_empty_consistency(),
        candidate=_candidate(defects=defects),
        policy=_policy(),
    )

    assert [draft.kind for draft in drafts] == [oracle.KIND_CANDIDATE_REPAIR] * 2
    descriptions = " | ".join(draft.draft.description for draft in drafts)
    assert CANDIDATE_KEYS[PORT] in descriptions
    assert "<structural node>" in descriptions


def test_an_identity_collision_suppresses_the_missing_report_for_the_same_fact():
    """One condition, one finding -- and the suppression lives inside `produce_findings`.

    A colliding key puts none of its occurrences in `entities`, so the difference *always* also
    reports the fact missing. Emitting both would describe one condition twice, misdirect the reader
    toward "the entity is not there" when it is there twice, and inflate the count Task 8's "and no
    others" fixtures are judged against.
    """
    difference = diff.Difference(
        missing=(_missing(PORT), _missing(OTHER_PORT)), unexpected=(), differing=()
    )
    drafts = oracle.produce_findings(
        difference=difference,
        consistency=consistency.CandidateConsistency(references=(), collisions=(_collision(PORT),)),
        candidate=_candidate(),
        policy=_policy(),
    )

    kinds = [draft.kind for draft in drafts]
    assert kinds.count(oracle.KIND_MISSING_REQUIRED_ENTITY) == 1
    assert kinds.count(oracle.KIND_IDENTITY_COLLISION) == 1
    missing = next(d for d in drafts if d.kind == oracle.KIND_MISSING_REQUIRED_ENTITY)
    assert missing.draft.description.startswith(f"{OTHER_PORT}: ")


def test_the_suppression_is_not_vacuous():
    """The same difference without the collision still reports both facts missing -- otherwise the
    test above would pass over an oracle that had simply lost one of them."""
    difference = diff.Difference(
        missing=(_missing(PORT), _missing(OTHER_PORT)), unexpected=(), differing=()
    )
    drafts = oracle.produce_findings(
        difference=difference,
        consistency=_empty_consistency(),
        candidate=_candidate(),
        policy=_policy(),
    )

    assert [draft.kind for draft in drafts] == [oracle.KIND_MISSING_REQUIRED_ENTITY] * 2


def test_the_oracle_emits_drafts_carrying_no_id_and_no_detected_at():
    """Unattributed, and the *dataclass* is what says so.

    `FindingDraft` declares no `id`, `detected_by` or `detected_at` field at all, so this is not a
    property of what the oracle happened to fill in -- it is one nothing here can express. The CLI
    stamps them from an injected clock, which is what keeps two runs byte-identical.
    """
    field_names = {f.name for f in dataclasses.fields(applicability.FindingDraft)}
    assert not (field_names & {"id", "detected_by", "detected_at", "finding_status"})
    for draft in _every_kind_drafts():
        assert isinstance(draft.draft, applicability.FindingDraft)
        assert not hasattr(draft.draft, "detected_at")


def test_a_clean_validation_record_produces_no_finding():
    """Non-vacuity for the fifth input: an oracle that fired on every record would make
    `validation-not-clean` meaningless as a signal."""
    drafts = oracle.produce_findings(
        difference=_empty_difference(),
        consistency=_empty_consistency(),
        candidate=_candidate(),
        validation=oracle.ValidationOutcome(document_key="a.arxml", outcome="valid"),
        policy=_policy(),
    )

    assert drafts == ()


def test_an_invalid_record_and_a_blocked_one_both_produce_the_finding():
    """`blocked` is the ordinary CI path, not an exception: it is a produced outcome that is never a
    silent skip, and the default install carries no licensed schema."""
    entry = {
        "document_digest": "0" * 64,
        "outcome": "invalid",
        "reason": None,
        "violations": [{"kind": "required-element-missing"}],
    }
    invalid = oracle.ValidationOutcome.from_record_entry("a.arxml", entry)
    assert invalid.violation_count == 1

    cases = (
        (invalid, "violations: 1"),
        (_blocked_validation(), "reason: validator-unavailable"),
    )
    for validation, needle in cases:
        drafts = oracle.produce_findings(
            difference=_empty_difference(),
            consistency=_empty_consistency(),
            candidate=_candidate(),
            validation=validation,
            policy=_policy(),
        )
        assert [draft.kind for draft in drafts] == [oracle.KIND_VALIDATION_NOT_CLEAN]
        assert needle in drafts[0].draft.description


def test_a_comparison_with_nothing_to_report_produces_nothing():
    """The known-good case. An oracle that fires on everything is as useless as one that fires on
    nothing, and this is the half of that sentence a suite of positive tests cannot make."""
    assert (
        oracle.produce_findings(
            difference=_empty_difference(),
            consistency=_empty_consistency(),
            candidate=_candidate(),
            policy=_policy(),
        )
        == ()
    )


def test_two_runs_over_the_same_inputs_produce_identical_drafts():
    """Not merely equal sets -- identical tuples, in one order.

    Determinism is an exit condition of this plan, and it is a property of the *sequence*: a result
    document whose findings came out in a different order on the second run is a different document,
    however equal its contents are as a set.
    """
    first, second = _every_kind_drafts(), _every_kind_drafts()

    assert first == second
    assert [draft.kind for draft in first] == [draft.kind for draft in second]
    assert list(oracle.emitted_kinds(first)) == list(oracle.FINDING_KINDS)


def test_the_drafts_come_out_in_finding_kinds_order():
    """The module docstring's claim, asserted against the drafts rather than against a helper that
    re-sorts them.

    `emitted_kinds` puts its answer into `FINDING_KINDS` order itself, so
    `emitted_kinds(drafts) == FINDING_KINDS` holds for *any* draft order at all -- swapping two of
    `produce_findings`' `extend` calls passed the whole suite. What has to be non-decreasing is the
    position of each draft's kind in the sequence the oracle actually emitted.
    """
    positions = [oracle.FINDING_KINDS.index(draft.kind) for draft in _every_kind_drafts()]

    assert positions == sorted(positions)
    # Non-vacuous: the battery really does provoke every kind, so the sequence above is the whole
    # order rather than a prefix of it.
    assert set(positions) == set(range(len(oracle.FINDING_KINDS)))


# --------------------------------------------------------------------------
# The committed schema and its fixtures.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(FIXTURE_DIR, "valid"), ids=lambda path: path.stem
)
def test_every_valid_fixture_validates_against_the_committed_schema(path, validator):
    errors = _arxml_doubles.all_errors(validator, _arxml_doubles.load_json(path))
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


@pytest.mark.parametrize(
    "path", _arxml_doubles.json_fixtures(FIXTURE_DIR, "invalid"), ids=lambda path: path.stem
)
def test_every_invalid_fixture_fails_for_its_intended_reason(path, validator):
    errors = _arxml_doubles.all_errors(validator, _arxml_doubles.load_json(path))
    assert errors, f"{path.stem} validates, so it pins nothing"
    assert {_arxml_doubles.error_signature(error) for error in errors} == (
        INVALID_FIXTURE_ERRORS[path.stem]
    )


def test_the_every_kind_fixture_really_holds_every_kind():
    """`one-of-every-kind.json` is named for a claim, and a name is not an assertion.

    Without this, a kind could join the catalog and the schema together and still reach no
    conformance fixture at all -- the exact gap M3B-1b found in its own `defects-of-every-kind`.
    """
    fixture = _arxml_doubles.load_json(FIXTURE_DIR / "valid" / "one-of-every-kind.json")

    assert {entry["kind"] for entry in fixture["results"]} == set(oracle.FINDING_KINDS)


def test_the_wrapper_is_closed_and_the_findings_own_closedness_does_not_leak_into_it(validator):
    """Two claims that pull in opposite directions, so both are asserted.

    The wrapper must reject a key it does not name -- `unevaluatedProperties: false` -- and the
    finding's own `unevaluatedProperties: false` must **not** reach up and reject `kind`, which the
    result object names and the finding does not. A schema where the second happened would reject
    every document this milestone produces.
    """
    document = _arxml_doubles.load_json(FIXTURE_DIR / "valid" / "one-of-every-kind.json")
    assert _arxml_doubles.all_errors(validator, document) == []

    stray = _arxml_doubles.load_json(FIXTURE_DIR / "valid" / "one-of-every-kind.json")
    stray["verdict"] = "Met"
    assert _arxml_doubles.all_errors(validator, stray)

    stray_result = _arxml_doubles.load_json(FIXTURE_DIR / "valid" / "one-of-every-kind.json")
    stray_result["results"][0]["severity"] = "high"
    assert _arxml_doubles.all_errors(validator, stray_result)


def test_the_oracles_own_output_validates_against_the_committed_schema(validator):
    """The tie between the two halves of this task.

    Every draft the oracle can emit, stamped exactly as Task 7's CLI will stamp it -- through
    `applicability.to_finding`, which was verified to copy a draft's fields verbatim -- and wrapped
    in the committed result shape. Without this, the schema and the oracle would be two independent
    descriptions of one artifact, and the first thing to notice a disagreement would be an operator.
    """
    drafts = _every_kind_drafts()
    document = {
        "schema_version": "1",
        "inputs": {
            "candidate": "a" * 64,
            "contract": "b" * 64,
            "identity_map": "c" * 64,
            "validation_record": "d" * 64,
            "policy": "e" * 64,
        },
        "results": [
            {
                "kind": draft.kind,
                "finding": applicability.to_finding(
                    draft.draft,
                    finding_id=f"sha256:{index:064d}",
                    detected_by="xavet arxml compare",
                    detected_at="2026-08-21T09:00:00Z",
                ),
            }
            for index, draft in enumerate(drafts)
        ],
    }

    errors = _arxml_doubles.all_errors(validator, document)
    assert errors == [], [f"{e.validator} at {e.json_path}: {e.message}" for e in errors]


def test_finding_draft_key_is_not_reusable_for_a_comparison_finding():
    """Why the comparator gets its own content-digest id function (Task 7), stated as a test.

    `applicability.finding_draft_key` indexes `source_refs` for an `applicability-rule` ref kind and
    `affected_scope[0]["operation"]`. A comparison finding cites `test-case` and carries no
    `operation`, so calling it raises rather than producing a wrong id -- which is the good failure
    mode, and worth pinning so that nobody "fixes" it by generalising a helper three other modules
    key their attribution on.
    """
    draft = _every_kind_drafts()[0].draft
    with pytest.raises((StopIteration, KeyError)):
        applicability.finding_draft_key(draft)
