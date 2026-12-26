"""The participant register and `session add-participant`.

The register is the document every M3A-2 record attributes through, so two properties carry the
weight here:

1. **One register, many versions.** `register_id` is minted once and carried forward unchanged;
   every addition writes a *whole* new content-addressed object under that same identifier. So a
   record citing the register cites something stable, while the object's content hash changes with
   each addition -- which is exactly what makes a tampered register detectable.

2. **Id uniqueness is checked on the read, not only on the write.** No lexical schema keyword can
   express it (`uniqueItems` compares whole items, so two participants differing only in `name`
   would satisfy it while colliding on the identity an attribution resolves through), so it is a
   Python-side invariant -- and one applied whenever the register is loaded, because a duplicate
   that reached disk by any other route must not be readable either.

`participant.schema.json` is M1's and frozen. Nothing here restates it: `declared_independence`'s two
required fields and the closed `participant_role` set have exactly one definition, and these tests
assert that the service defers to it rather than re-implementing a shape.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import ACTOR, _session
from tools.assessment.workbench import (
    assessment_session,
    commit,
    participant_register,
    participant_service,
    session_close_service,
    session_manifest,
    session_service,
    session_view_service,
)
from tools.assessment.workbench.errors import WorkbenchError


def _participant(identifier: str = "op-1", **overrides) -> dict:
    participant = {
        "id": identifier,
        "name": "Alex Operator",
        "organization": "Independent Assessors Ltd",
        "roles": ["operator"],
        "declared_independence": {
            "organizationally_independent_of_sut_vendor": True,
            "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
        },
    }
    participant.update(overrides)
    return participant


def _register(root: Path) -> dict:
    layout = session_manifest._load_layout(root)
    return participant_register.load_participant_register(layout)


# --------------------------------------------------------------------------
# The register grows, under one identifier
# --------------------------------------------------------------------------


def test_the_first_addition_mints_a_register_with_one_participant(tmp_path):
    root = _session(tmp_path)

    result = participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    assert result.ok, result.to_json()
    assert result.data["participant_count"] == 1
    assert result.data["register_id"].startswith("reg-")
    register = _register(root)
    assert [p["id"] for p in register["participants"]] == ["op-1"]


def test_the_register_is_schema_valid(tmp_path):
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    validation = schema.validate_data(
        _register(root), "participant-register", source_label="<register>"
    )

    assert validation.ok, validation.format_report()


def test_a_second_addition_appends_under_the_same_register_id(tmp_path):
    # The register a record cites stays one register while its content -- and so its content hash --
    # changes with each addition.
    root = _session(tmp_path)
    first = participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)

    second = participant_service.add_participant(
        root, participant=_participant("rev-1", roles=["reviewer"]), actor=ACTOR
    )

    assert second.ok, second.to_json()
    assert second.data["register_id"] == first.data["register_id"]
    assert second.data["content_hash"] != first.data["content_hash"]
    assert second.data["participant_count"] == 2
    assert [p["id"] for p in _register(root)["participants"]] == ["op-1", "rev-1"]


def test_the_reported_path_is_root_relative(tmp_path):
    # The M2Da convention every service follows (`intake_service.import_profile`): a manifest entry
    # is relative to its root, so a session stays movable, and the service reports the entry it
    # recorded rather than a second spelling of it.
    root = _session(tmp_path)

    result = participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    reported = Path(result.data["path"])
    assert not reported.is_absolute()
    assert (root / reported).is_file()
    assert (
        session_manifest._load_layout(root).objects["participant_register"] == result.data["path"]
    )


def test_each_addition_writes_a_whole_register_not_a_delta(tmp_path):
    # Any version of the object can be read and verified on its own, which is what makes an archived
    # register meaningful without the session around it.
    root = _session(tmp_path)
    first = participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)
    earlier = root / first.data["path"]
    participant_service.add_participant(
        root, participant=_participant("rev-1", roles=["reviewer"]), actor=ACTOR
    )

    from tools.assessment.workbench import storage

    superseded = storage.read_content_addressed_object(earlier)
    assert [p["id"] for p in superseded["participants"]] == ["op-1"]


def test_the_register_records_the_session_it_belongs_to(tmp_path):
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    layout = session_manifest._load_layout(root)
    assert _register(root)["session_id"] == layout.session_id


def test_adding_a_participant_moves_the_session_to_declaring(tmp_path):
    root = _session(tmp_path)

    result = participant_service.add_participant(root, participant=_participant(), actor=ACTOR)

    assert result.data["session"]["status"] == "declaring"


def test_the_audit_entry_names_the_participant_and_the_register(tmp_path):
    root = _session(tmp_path)

    participant_service.add_participant(
        root, participant=_participant(), actor="assessor-registrar"
    )

    # Through the shared helper, which frames the log exactly as `audit.read_audit_log` does:
    # `read_text(...).splitlines()` is the spelling the production reader used to share, and it cuts
    # a valid event in two on characters that do not end a JSON-Lines record.
    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == "participant-added"
    assert event["actor"] == "assessor-registrar"
    assert event["detail"]["participant_id"] == "op-1"
    assert event["detail"]["participant_count"] == 1


def test_relationship_to_sut_survives_the_round_trip_unmodified(tmp_path):
    # It is what `review.classify_independence` and `docs/assessment-report-template.md` read; a
    # register that normalized or dropped it would silently weaken every independence claim built
    # on it.
    root = _session(tmp_path)
    declared = {
        "organizationally_independent_of_sut_vendor": False,
        "relationship_to_sut": "employed by the SUT vendor's parent company since 2024",
        "notes": "declared under the independence rules of this assessment",
    }

    participant_service.add_participant(
        root, participant=_participant(declared_independence=declared), actor=ACTOR
    )

    assert _register(root)["participants"][0]["declared_independence"] == declared


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


def test_a_duplicate_id_is_refused_and_nothing_is_written(tmp_path):
    root = _session(tmp_path)
    first = participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)

    result = participant_service.add_participant(
        root, participant=_participant("op-1", name="Someone Else"), actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["participant-id-duplicate"]
    register = _register(root)
    assert [p["id"] for p in register["participants"]] == ["op-1"]
    assert register["participants"][0]["name"] == "Alex Operator"
    assert session_manifest._load_layout(root).objects["participant_register"] == first.data["path"]


@pytest.mark.parametrize(
    "broken,reason",
    [
        (
            {"declared_independence": {"organizationally_independent_of_sut_vendor": True}},
            "declared_independence missing relationship_to_sut",
        ),
        (
            {
                "declared_independence": {
                    "organizationally_independent_of_sut_vendor": "yes",
                    "relationship_to_sut": "none",
                }
            },
            "organizationally_independent_of_sut_vendor is not a boolean",
        ),
        ({"roles": ["auditor"]}, "roles carries a value the vocabulary does not define"),
        ({"roles": []}, "roles is empty"),
        ({"organization": ""}, "organization is empty"),
    ],
)
def test_a_participant_that_is_not_schema_valid_is_refused(tmp_path, broken, reason):
    # Validated against M1's frozen participant.schema.json, never against a shape restated here --
    # so the two required independence fields and the closed role vocabulary have one definition.
    root = _session(tmp_path)

    result = participant_service.add_participant(
        root, participant=_participant(**broken), actor=ACTOR
    )

    assert not result.ok, reason
    assert [issue.code for issue in result.issues] == ["participant-invalid"]
    assert "participant_register" not in session_manifest._load_layout(root).objects


def test_an_unknown_participant_property_is_refused(tmp_path):
    root = _session(tmp_path)

    result = participant_service.add_participant(
        root, participant=_participant(clearance="secret"), actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["participant-invalid"]


def test_a_root_that_is_not_a_session_is_refused_without_creating_a_lock_file(tmp_path):
    # The lock file is created *in* the root, so a lock taken on a path that is not a session would
    # leave a stray file in whatever directory the assessor named.
    (tmp_path / "elsewhere").mkdir()

    result = participant_service.add_participant(
        tmp_path / "elsewhere", participant=_participant(), actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_an_unusable_actor_is_refused(tmp_path):
    root = _session(tmp_path)

    result = participant_service.add_participant(root, participant=_participant(), actor="")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["operation-invalid"]


# --------------------------------------------------------------------------
# load_participant_register
# --------------------------------------------------------------------------


def test_loading_a_register_the_session_does_not_track_is_refused(tmp_path):
    root = _session(tmp_path)
    layout = session_manifest._load_layout(root)

    with pytest.raises(WorkbenchError) as caught:
        participant_register.load_participant_register(layout)

    assert caught.value.issue.code == "register-not-recorded"


def test_a_register_tampered_with_on_disk_fails_the_hash_check(tmp_path):
    root = _session(tmp_path)
    result = participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    (root / result.data["path"]).write_text(
        json.dumps(
            {
                "register_id": "reg-x",
                "session_id": "ses-x",
                "declared_at": "2026-08-22T00:00:00Z",
                "participants": [],
            }
        ),
        encoding="utf-8",
    )

    layout = session_manifest._load_layout(root)
    with pytest.raises(WorkbenchError) as caught:
        participant_register.load_participant_register(layout)

    assert caught.value.issue.code == "content-hash-mismatch"


def test_a_duplicate_that_reached_disk_another_way_is_refused_on_the_read(tmp_path):
    # The uniqueness invariant lives on the *read* precisely so a register that never passed through
    # `add_participant` cannot be trusted either.
    from tools.assessment.workbench import storage

    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)
    layout = session_manifest._load_layout(root)
    register = participant_register.load_participant_register(layout)
    register["participants"].append(_participant("op-1", name="Impostor"))
    path = storage.write_content_addressed_object(
        root / "participants", "participant_register", register
    )
    tampered = session_manifest.SessionLayout(
        root=layout.root,
        session_version=layout.session_version,
        session_id=layout.session_id,
        status=layout.status,
        plan_binding=layout.plan_binding,
        objects={"participant_register": str(path.relative_to(root))},
        last_operation=layout.last_operation,
    )

    with pytest.raises(WorkbenchError) as caught:
        participant_register.load_participant_register(tampered)

    assert caught.value.issue.code == "participant-id-duplicate"


def test_a_register_that_is_not_schema_valid_is_refused_on_the_read(tmp_path):
    from tools.assessment.workbench import storage

    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant(), actor=ACTOR)
    layout = session_manifest._load_layout(root)
    path = storage.write_content_addressed_object(
        root / "participants", "participant_register", {"register_id": "reg-x"}
    )
    broken = session_manifest.SessionLayout(
        root=layout.root,
        session_version=layout.session_version,
        session_id=layout.session_id,
        status=layout.status,
        plan_binding=layout.plan_binding,
        objects={"participant_register": str(path.relative_to(root))},
        last_operation=layout.last_operation,
    )

    with pytest.raises(WorkbenchError) as caught:
        participant_register.load_participant_register(broken)

    assert caught.value.issue.code == "participant-register-invalid"


@pytest.mark.parametrize(
    "register",
    [
        {"participants": "abc"},
        {"participants": 7},
        {"participants": [1, 2]},
        {"participants": ["op-1"]},
    ],
)
def test_participant_by_id_refuses_a_register_it_cannot_read(register):
    # The lookup takes any `Mapping`, so it is reachable with a register no reader schema-checked --
    # and it is the single entry point every M3A-2 attribution resolves through, so a shape it
    # cannot read must be a `WorkbenchError` here rather than an `AttributeError` or a `TypeError`
    # escaping to the CLI as exit 3 on every record kind at once.
    with pytest.raises(WorkbenchError) as caught:
        participant_register.participant_by_id(register, "op-1")

    assert caught.value.issue.code == "participant-register-invalid"


def test_participant_by_id_finds_and_misses(tmp_path):
    register = {"participants": [_participant("op-1"), _participant("rev-1")]}

    assert participant_register.participant_by_id(register, "rev-1")["id"] == "rev-1"
    assert participant_register.participant_by_id(register, "nobody") is None


def test_an_unusable_actor_leaves_the_store_untouched(tmp_path):
    # The operation record is minted before the register is written, so an actor refusal happens
    # while `participants/` is still empty rather than after an unreferenced register has landed
    # there.
    root = _session(tmp_path)

    result = participant_service.add_participant(root, participant=_participant(), actor="")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    assert list((root / "participants").iterdir()) == []
    assert session_manifest._load_layout(root).objects == {}


# --------------------------------------------------------------------------
# The register belongs to *this* session -- the one thing content addressing cannot say
# --------------------------------------------------------------------------


def test_another_sessions_register_is_refused_even_though_it_hashes_perfectly(tmp_path):
    # The forgery content addressing cannot catch by construction: session B's register IS a valid
    # register, so it verifies against its own name when copied into session A and repointed at.
    # It is the right register of the wrong session, and every record A made would then attribute
    # to people A never registered. `participant-register.schema.json` says this check exists;
    # this is the test that it does.
    import shutil

    first = _session(tmp_path)
    participant_service.add_participant(first, participant=_participant("op-1"), actor=ACTOR)

    second_source = _workbench_fixtures.make_bare_workspace(
        tmp_path, actor=ACTOR, status="frozen", name="workspace-2"
    )
    _workbench_fixtures.publish_frozen_bundle(second_source)
    second = tmp_path / "session-2"
    assert session_service.init_session(second, from_frozen=second_source, actor=ACTOR).ok
    participant_service.add_participant(second, participant=_participant("p-B"), actor=ACTOR)

    donor = session_manifest._load_layout(second)
    donor_object = donor.objects["participant_register"]
    shutil.copyfile(second / donor_object, first / donor_object)

    victim_layout = session_manifest._load_layout(first)
    victim = session_manifest.SessionLayout(
        root=victim_layout.root,
        session_version=victim_layout.session_version,
        session_id=victim_layout.session_id,
        status=victim_layout.status,
        plan_binding=victim_layout.plan_binding,
        objects={"participant_register": donor_object},
        last_operation=victim_layout.last_operation,
    )

    with pytest.raises(WorkbenchError) as caught:
        participant_register.load_participant_register(victim)

    assert caught.value.issue.code == "register-session-mismatch"
    assert donor.session_id in caught.value.issue.message
    assert victim_layout.session_id in caught.value.issue.message


def test_a_swapped_register_is_refused_by_the_two_verbs_that_read_it(tmp_path):
    # `session show` and `session open` are the verbs that *read* the register, and both refuse.
    # `session validate` is not among them by design: like `workspace validate`, it answers whether
    # every tracked object resolves and exists, not what any of them says -- so the check that
    # matters lives where the register is actually loaded, on every load, rather than in one
    # diagnostic an assessor may never run.
    root = _session(tmp_path)
    participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)
    layout = session_manifest._load_layout(root)
    register = participant_register.load_participant_register(layout)
    register["session_id"] = "ses-" + "0" * 32
    from tools.assessment.workbench import storage

    path = storage.write_content_addressed_object(
        root / "participants", "participant_register", register
    )
    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"]["participant_register"] = str(path.relative_to(root))
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")

    view = session_view_service.get_session_view(root)
    opened = session_service.open_session(root, actor=ACTOR, confirmed=True)

    assert [issue.code for issue in view.issues] == ["register-session-mismatch"]
    assert view.data["participants"] is None
    assert [issue.code for issue in opened.issues] == ["register-session-mismatch"]


# --------------------------------------------------------------------------
# `session correct-participant` -- the contract M3A-1 left as a gap
#
# M3A-2b Task 14. `add_participant`'s own docstring calls the missing correction "a known gap, not
# a decision this milestone defends", and says the contract would be stated "against the records
# that resolve through it" once they existed. They exist now, so the gap closes as a **position**:
# the content of an entry is correctable while the session is still declaring, the `id` never is,
# there is no removal, and after `open` there is no correction at all.
# --------------------------------------------------------------------------


def _declaring_with(root: Path, *participants: dict) -> None:
    for participant in participants:
        assert participant_service.add_participant(root, participant=participant, actor=ACTOR).ok


def _correct(root: Path, **kwargs):
    kwargs.setdefault("participant_id", "op-1")
    kwargs.setdefault("actor", ACTOR)
    return participant_service.correct_participant(root, **kwargs)


def _entry(root: Path, identifier: str) -> dict:
    return participant_register.participant_by_id(_register(root), identifier)


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "Alexandra Operator"),
        ("organization", "Independent Assessors GmbH"),
        ("roles", ["operator", "reviewer"]),
        (
            "declared_independence",
            {
                "organizationally_independent_of_sut_vendor": False,
                "relationship_to_sut": "contracted by the SUT vendor since 2025",
            },
        ),
    ],
)
def test_each_correctable_field_is_corrected_on_its_own(tmp_path, field, value):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))

    result = _correct(root, **{field: value})

    assert result.ok, result.to_json()
    assert _entry(root, "op-1")[field] == value
    assert result.data["corrected_fields"] == [field]


def test_the_four_fields_are_corrected_together_in_one_act(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    declared = {
        "organizationally_independent_of_sut_vendor": False,
        "relationship_to_sut": "employed by the SUT vendor",
    }

    result = _correct(
        root,
        name="Alexandra Operator",
        organization="Independent Assessors GmbH",
        roles=["reviewer"],
        declared_independence=declared,
    )

    assert result.ok, result.to_json()
    assert _entry(root, "op-1") == {
        "id": "op-1",
        "name": "Alexandra Operator",
        "organization": "Independent Assessors GmbH",
        "roles": ["reviewer"],
        "declared_independence": declared,
    }
    assert result.data["corrected_fields"] == [
        "name",
        "organization",
        "roles",
        "declared_independence",
    ]


def test_the_corrected_register_is_still_schema_valid(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))

    assert _correct(root, name="Alexandra Operator").ok

    validation = schema.validate_data(
        _register(root), "participant-register", source_label="<register>"
    )
    assert validation.ok, validation.format_report()


def test_the_register_id_is_stable_across_a_correction(tmp_path):
    # `register_id` identifies the register, not its version -- exactly as it does across an
    # addition. What changes is the content hash, and therefore the tracked object's path.
    root = _session(tmp_path)
    added = participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)

    result = _correct(root, name="Alexandra Operator")

    assert result.data["register_id"] == added.data["register_id"]
    assert _register(root)["register_id"] == added.data["register_id"]
    assert result.data["content_hash"] != added.data["content_hash"]
    assert result.data["path"] != added.data["path"]
    assert (
        session_manifest._load_layout(root).objects["participant_register"] == result.data["path"]
    )


def test_the_id_is_never_renamed_and_no_field_can_ask_for_it(tmp_path):
    # The id is what every record attributes *through*: a verb that changed it would have to say
    # what happens to the records naming the old one, and the register is append-only as a position.
    import inspect

    parameters = inspect.signature(participant_service.correct_participant).parameters

    assert "id" not in parameters
    assert "new_id" not in parameters
    assert not hasattr(participant_service, "remove_participant")
    assert set(participant_service.CORRECTABLE_PARTICIPANT_FIELDS) == {
        "name",
        "organization",
        "roles",
        "declared_independence",
    }


def test_every_other_entry_survives_byte_identical(tmp_path, monkeypatch):
    # `declared_at` is the one named exception: the register document re-mints it on every write,
    # exactly as an addition does, so it is expected to move while nothing else does.
    #
    # And it must actually *move*. `after >= before` is satisfied by a field that never changes at
    # all -- which is the one outcome that would make this the wrong exception to name -- so the
    # clock is stepped for the correcting write and the two values asserted different, before the
    # `>=` that says which way.
    root = _session(tmp_path)
    _declaring_with(
        root,
        _participant("op-1"),
        _participant("rev-1", name="Robin Reviewer", roles=["reviewer"]),
        _participant("dev-1", name="Dana Developer", roles=["developer"]),
    )
    before = _register(root)
    later = "2099-01-01T00:00:00Z"
    monkeypatch.setattr(commit, "_now_utc_iso", lambda: later)

    assert _correct(root, participant_id="rev-1", name="Robin Corrected").ok

    after = _register(root)
    assert after["register_id"] == before["register_id"]
    assert after["session_id"] == before["session_id"]
    assert after["declared_at"] == later
    assert after["declared_at"] != before["declared_at"]
    assert after["declared_at"] >= before["declared_at"]
    assert set(after) == set(before)
    assert [p["id"] for p in after["participants"]] == ["op-1", "rev-1", "dev-1"]
    untouched_before = [p for p in before["participants"] if p["id"] != "rev-1"]
    untouched_after = [p for p in after["participants"] if p["id"] != "rev-1"]
    assert json.dumps(untouched_after, sort_keys=True) == json.dumps(
        untouched_before, sort_keys=True
    )
    assert _entry(root, "rev-1") == {**before["participants"][1], "name": "Robin Corrected"}


def test_the_corrected_entry_keeps_its_position_in_the_register(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"), _participant("rev-1", roles=["reviewer"]))

    assert _correct(root, participant_id="op-1", organization="Elsewhere Ltd").ok

    assert [p["id"] for p in _register(root)["participants"]] == ["op-1", "rev-1"]


def test_the_audit_entry_carries_both_register_content_hashes(tmp_path):
    # A correction that cannot be seen in the audit trail is an edit, and edits are forbidden.
    root = _session(tmp_path)
    added = participant_service.add_participant(root, participant=_participant("op-1"), actor=ACTOR)

    result = _correct(root, name="Alexandra Operator", actor="assessor-registrar")

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == "participant-corrected"
    assert event["actor"] == "assessor-registrar"
    assert event["detail"]["participant_id"] == "op-1"
    assert event["detail"]["register_id"] == added.data["register_id"]
    assert event["detail"]["corrected_fields"] == ["name"]
    assert event["detail"]["content_hash_before"] == added.data["content_hash"]
    assert event["detail"]["content_hash_after"] == result.data["content_hash"]
    assert event["detail"]["content_hash_before"] != event["detail"]["content_hash_after"]


def test_the_operation_type_has_one_spelling(tmp_path):
    assert assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE == "participant-corrected"

    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    assert _correct(root, name="Alexandra Operator").ok

    manifest_operation = _workbench_fixtures.read_session_manifest(root)["last_operation"]
    assert (
        manifest_operation["operation_type"]
        == assessment_session.PARTICIPANT_CORRECTED_OPERATION_TYPE
    )


def test_a_correction_leaves_the_session_declaring(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))

    result = _correct(root, name="Alexandra Operator")

    assert result.data["session"]["status"] == "declaring"
    assert result.data["participant_count"] == 1


def test_an_attribution_resolves_against_the_corrected_entry(tmp_path):
    # The point of the verb: what an opened session's records attribute to is the corrected content.
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1", roles=["developer"]))

    assert _correct(root, roles=["operator"]).ok

    resolved = participant_register.resolve_attribution(
        _register(root), performed_by="op-1", required_role="operator"
    )
    assert resolved.performed_by["id"] == "op-1"
    assert resolved.performed_by["roles"] == ["operator"]


# --------------------------------------------------------------------------
# Refusals -- each writes nothing
# --------------------------------------------------------------------------


def _unchanged(root: Path) -> tuple:
    manifest = _workbench_fixtures.read_session_manifest(root)
    return (
        manifest["last_operation"],
        manifest["objects"],
        _workbench_fixtures.read_audit_log_lines(root),
    )


def test_a_correction_after_open_is_refused(tmp_path):
    # The register's frozen-ness is what every attribution rests on: correcting an entry after
    # `open` would mean the register a record was attributed against is no longer the register on
    # disk. The remedy is a new session against the same frozen plan.
    root = _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR)
    before = _unchanged(root)

    result = participant_service.correct_participant(
        root, participant_id="op-1", name="Alexandra Operator", actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-open"]
    assert _unchanged(root) == before


def test_a_correction_on_a_closed_session_is_refused_with_its_own_code(tmp_path):
    # A closed session is *more* frozen than an open one, so it answers `session-closed` rather than
    # `session-open`: telling an assessor "this session is open" about a session that is not is the
    # one thing a status message must never do (`_session_open_issue` delegates for that reason).
    root = _workbench_fixtures.make_session_with_input_checkpoint(
        tmp_path, actor=ACTOR, closed=True
    )
    assert session_close_service.close_session(root, actor=ACTOR, confirmed=True).ok
    before = _unchanged(root)

    result = participant_service.correct_participant(
        root, participant_id="op-1", name="Alexandra Operator", actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-closed"]
    assert _unchanged(root) == before


def test_an_id_the_register_does_not_carry_is_refused(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    before = _unchanged(root)

    result = _correct(root, participant_id="op-2", name="Nobody")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["participant-unknown"]
    assert "op-2" in result.issues[0].message
    assert _unchanged(root) == before


def test_a_correction_naming_no_field_at_all_is_refused(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    before = _unchanged(root)

    result = _correct(root)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["participant-correction-empty"]
    assert _unchanged(root) == before


def test_a_correction_that_changes_nothing_is_refused(tmp_path):
    # "At least one field to *change*". Re-stating what the register already carries would move the
    # register's content hash and write an audit entry recording a correction that corrected
    # nothing -- which is worse than useless in the one trail an assessor reconstructs the session
    # from.
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    before = _unchanged(root)

    result = _correct(
        root,
        name="Alex Operator",
        organization="Independent Assessors Ltd",
        roles=["operator"],
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["participant-correction-empty"]
    assert _unchanged(root) == before


def test_a_partially_redundant_correction_is_accepted_and_names_only_what_moved(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))

    result = _correct(root, name="Alex Operator", organization="Elsewhere Ltd")

    assert result.ok, result.to_json()
    assert result.data["corrected_fields"] == ["organization"]


@pytest.mark.parametrize(
    "correction,reason",
    [
        ({"roles": ["auditor"]}, "a role the frozen vocabulary does not define"),
        ({"roles": []}, "roles is empty"),
        ({"organization": ""}, "organization is empty"),
        ({"name": ""}, "name is empty"),
        (
            {"declared_independence": {"organizationally_independent_of_sut_vendor": True}},
            "declared_independence missing relationship_to_sut",
        ),
        ({"roles": "operator"}, "roles is not an array"),
    ],
)
def test_a_correction_that_would_not_be_schema_valid_is_refused(tmp_path, correction, reason):
    # Validated against M1's frozen participant.schema.json, exactly as `add-participant` validates
    # -- one definition of what a participant is, not a second one for corrections.
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    before = _unchanged(root)

    result = _correct(root, **correction)

    assert not result.ok, reason
    assert [issue.code for issue in result.issues] == ["participant-invalid"]
    assert _unchanged(root) == before
    assert _entry(root, "op-1")["roles"] == ["operator"]


def test_a_root_that_is_not_a_session_is_refused_before_a_lock_is_taken(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = participant_service.correct_participant(
        tmp_path / "elsewhere", participant_id="op-1", name="X", actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_a_session_with_no_register_at_all_is_refused_on_the_read(tmp_path):
    # `register-not-recorded` rather than `participant-unknown`: there is no register here to look
    # an id up in, which is a different statement and already has its own code.
    root = _session(tmp_path)

    result = _correct(root, name="Alexandra Operator")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["register-not-recorded"]


def test_an_unusable_actor_leaves_the_corrected_register_unwritten(tmp_path):
    # The operation record is minted before the register is written, so an actor refusal happens
    # while the corrected register has not landed.
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    before = _unchanged(root)

    result = _correct(root, name="Alexandra Operator", actor="")

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    assert _unchanged(root) == before
    assert _entry(root, "op-1")["name"] == "Alex Operator"


def test_a_roles_tuple_is_accepted_because_the_signature_takes_a_sequence(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))

    result = _correct(root, roles=("operator", "reviewer"))

    assert result.ok, result.to_json()
    assert _entry(root, "op-1")["roles"] == ["operator", "reviewer"]


def test_the_callers_mapping_cannot_alias_the_stored_entry(tmp_path):
    root = _session(tmp_path)
    _declaring_with(root, _participant("op-1"))
    declared = {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "none",
    }

    assert _correct(root, declared_independence=declared).ok
    declared["relationship_to_sut"] = "mutated after the call"

    assert _entry(root, "op-1")["declared_independence"]["relationship_to_sut"] == "none"


def test_the_docstring_states_what_the_verb_deliberately_does_not_do():
    # The gap SS 4.2 recorded closes with a *position*, and the position has to be readable where
    # the verb is: it does not rename an id, it does not remove an entry, and it does not exist
    # after `open`.
    doc = participant_service.correct_participant.__doc__ or ""

    assert "does not rename" in doc
    assert "append-only" in doc
    assert "M4" in doc
    assert "session init" in doc
    assert "declared_by" in doc
