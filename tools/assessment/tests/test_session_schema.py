"""`assessment-session.schema.json`'s shape.

The session manifest's half of the same two-faced contract `test_workspace_schema.py` describes:
this module tests what the schema *expresses*, and `test_session_layout.py` tests what it
deliberately does not -- `status`'s closed membership, the loadable `session_version`, and the
containment of `objects` values, each a Python-side invariant for the reason the schema's own
description states.

The one shape worth reading closely is `plan_binding`. It is what makes a session manifest a
different document from a workspace manifest rather than an optional half of one: it names the
frozen bundle this session is conducted against **by that bundle's own content hashes**, so the
question "is this still the plan I was bound to" is answerable without trusting a path. Its
`content_hashes` is a data-keyed map for the same reason `freeze-record.schema.json`'s is -- the key
set is `plan_service.GENERATED_ARTIFACT_NAMES`, and a schema restating it would be a second place to
change it.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment.workbench.assessment_session import SESSION_VERSION
from tools.assessment.workbench.commit import OPERATION_FIELDS

SCHEMA_NAME = "assessment-session"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / f"{SCHEMA_NAME}.schema.json"

#: The six artifact names a real binding carries. Written out here rather than imported so this
#: module states what it expects to be *accepted*, not what the plan service happens to generate --
#: the schema's whole claim about this map is that it accepts arbitrary names.
_ARTIFACTS = (
    "assessment_plan",
    "reference_input_manifest",
    "reference_input_payload",
    "operator_test_sheet",
    "control_point_list",
    "evidence_request",
)


def _digest(seed: int) -> str:
    return "sha256:" + f"{seed:x}".rjust(64, "0")


# `plan_binding` and `minimal_valid_session` are this module's two named-without-underscore
# helpers, because `test_session_layout.py` builds the same manifest to exercise the *Python-side*
# invariants the schema deliberately cannot express. One definition, so the two halves of that
# contract cannot drift; public, so the import is of something this module means to offer rather
# than a reach into its internals.
def plan_binding() -> dict:
    return {
        "freeze_id": "frz-0001",
        "frozen_at": "2026-08-22T10:15:00Z",
        "frozen_by": "assessor-freezer",
        "profile_id": "epb-architecture-only",
        "review_id": "rev-0001",
        "content_hashes": {name: _digest(index) for index, name in enumerate(_ARTIFACTS, 1)},
        "source_root": "/abs/path/to/assessment-ws",
        "bound_at": "2026-08-22T11:00:00Z",
        "bound_by": "assessor-1",
    }


def minimal_valid_session() -> dict:
    return {
        "session_version": SESSION_VERSION,
        "session_id": "ses-0001",
        "status": "new",
        "plan_binding": plan_binding(),
        "objects": {},
        "last_operation": {
            "operation_id": "op-0001",
            "operation_type": "session-init",
            "actor": "assessor-1",
            "occurred_at": "2026-08-22T11:00:00Z",
            "detail": {},
        },
    }


def _validate(document: dict):
    return schema.validate_data(document, SCHEMA_NAME, source_label="<session manifest>")


def test_the_minimal_valid_session_manifest_validates():
    result = _validate(minimal_valid_session())

    assert result.ok, result.format_report()


def test_the_schema_id_is_the_versioned_tag_uri_for_its_own_filename():
    document = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:assessment-session:v1"


@pytest.mark.parametrize(
    "field",
    ["session_version", "session_id", "status", "plan_binding", "objects", "last_operation"],
)
def test_every_top_level_field_is_required(field):
    document = minimal_valid_session()
    del document[field]

    assert not _validate(document).ok


def test_an_unknown_top_level_field_is_rejected():
    document = minimal_valid_session()
    document["frozen_bundle"] = {"anything": True}

    assert not _validate(document).ok


@pytest.mark.parametrize(
    "field",
    [
        "freeze_id",
        "frozen_at",
        "frozen_by",
        "profile_id",
        "review_id",
        "content_hashes",
        "source_root",
        "bound_at",
        "bound_by",
    ],
)
def test_every_plan_binding_field_is_required(field):
    document = minimal_valid_session()
    del document["plan_binding"][field]

    assert not _validate(document).ok


def test_an_unknown_plan_binding_field_is_rejected():
    document = minimal_valid_session()
    document["plan_binding"]["frozen_bundle_path"] = "frozen/"

    assert not _validate(document).ok


def test_content_hashes_accepts_arbitrary_artifact_names():
    # The key set is `plan_service.GENERATED_ARTIFACT_NAMES` and lives in Python; a schema restating
    # it would be a second place to change it. So an artifact this milestone has never heard of
    # validates, and only its *value* is constrained.
    document = minimal_valid_session()
    document["plan_binding"]["content_hashes"]["some_future_artifact"] = _digest(99)

    assert _validate(document).ok, _validate(document).format_report()


@pytest.mark.parametrize(
    "bad",
    [
        "sha256:" + "0" * 63,
        "sha256:" + "0" * 65,
        "sha256:" + "G" * 64,
        "sha256:" + "A" * 64,
        "0" * 64,
        "",
    ],
)
def test_a_content_hash_must_be_a_whole_lowercase_sha256_digest(bad):
    # Untruncated and lowercase, exactly what `canonical_json_digest` emits -- so comparing two
    # recorded hashes is a real content comparison rather than a prefix match.
    document = minimal_valid_session()
    document["plan_binding"]["content_hashes"]["assessment_plan"] = bad

    assert not _validate(document).ok


def test_objects_maps_names_to_non_empty_relative_paths():
    document = minimal_valid_session()
    document["objects"] = {"participant_register": "participants/participant_register-abc.json"}

    assert _validate(document).ok, _validate(document).format_report()


def test_an_empty_object_path_is_rejected():
    document = minimal_valid_session()
    document["objects"] = {"participant_register": ""}

    assert not _validate(document).ok


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_an_object_name_that_is_not_a_non_empty_string_is_rejected(key):
    # `objects` is free-form in the names it carries, but a name is still a string: a manifest is
    # YAML, and `1: declarations/x.json` parses to an integer key that a values-only constraint
    # would accept. `propertyNames` says so here; `SessionLayout.from_manifest` says it again in
    # Python, because a schema is only one of the two gates a manifest passes through.
    document = minimal_valid_session()
    document["objects"] = {key: "declarations/x.json"}

    assert not _validate(document).ok


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_a_bound_artifact_name_that_is_not_a_non_empty_string_is_rejected(key):
    # The same reasoning as `objects` above, on the other free-keyed map this manifest carries.
    # Which names appear is `plan_service.GENERATED_ARTIFACT_NAMES`, deliberately not restated here,
    # but their *shape* is this schema's to pin: `verify_plan_binding` sorts these keys against six
    # string artifact names, and a non-string key makes that `sorted()` raise `TypeError` -- CLI
    # exit 3 for an out-of-band manifest edit. `SessionLayout.from_manifest` says it again in Python.
    document = minimal_valid_session()
    document["plan_binding"]["content_hashes"] = {key: _digest(1)}

    assert not _validate(document).ok


@pytest.mark.parametrize("field", OPERATION_FIELDS)
def test_last_operation_requires_the_same_five_fields_the_audit_event_does(field):
    # The audit entry appended immediately after a commit is a *copy* of this record, not a
    # reconstruction of it, so the two shapes cannot drift apart. The parametrization is
    # `commit.OPERATION_FIELDS` -- the very tuple the commit protocol copies the record through --
    # and the coupling the name claims is asserted below rather than left to five literals.
    document = minimal_valid_session()
    del document["last_operation"][field]

    assert not _validate(document).ok


def test_the_five_fields_are_exactly_the_audit_events_own_required_fields():
    # `audit_event_for_operation` is a pure rename of two of them (`operation_id` to `event_id`,
    # `operation_type` to `event_type`) and a verbatim copy of the other three, which is what makes
    # the appended entry a faithful copy rather than a reconstruction. A field added to either
    # document alone would break that silently, so the correspondence is stated here.
    audit_schema = json.loads(
        (SCHEMA_PATH.parent / "audit-event.schema.json").read_text(encoding="utf-8")
    )
    renamed = {"operation_id": "event_id", "operation_type": "event_type"}

    assert sorted(renamed.get(field, field) for field in OPERATION_FIELDS) == sorted(
        audit_schema["required"]
    )


def test_the_session_and_workspace_operation_record_subschemas_impose_the_same_constraints():
    # `commit._operation_issues` validates *every* operation record -- a session's included --
    # inside a probe `assessment-workspace.schema.json` manifest, because `prepare_operation` mints
    # a record before any layout is in hand and so has no governing `schema_name` to ask for. That
    # is only sound while the two manifests constrain an operation record identically. Descriptions
    # are stripped before the comparison: they name the root's own repair verb and its own kinds of
    # provenance, which is prose the two documents are *meant* to differ in.
    workspace_schema = json.loads(
        (SCHEMA_PATH.parent / "assessment-workspace.schema.json").read_text(encoding="utf-8")
    )
    session_schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def constraints(node):
        if isinstance(node, dict):
            return {
                key: constraints(value)
                for key, value in node.items()
                if key not in ("description", "$comment")
            }
        if isinstance(node, list):
            return [constraints(item) for item in node]
        return node

    # The referenced definitions too: an operation record is a chain of references, so comparing
    # only its own node would pass a divergence one level below it.
    for name in ("operation_record", "detail", "non_empty_string"):
        assert constraints(workspace_schema["$defs"][name]) == constraints(
            session_schema["$defs"][name]
        ), name


def test_last_operation_detail_stays_open():
    document = minimal_valid_session()
    document["last_operation"]["detail"] = {
        "participant_id": "op-1",
        "nested": {"anything": [1, 2, {"at": "all"}]},
    }

    assert _validate(document).ok, _validate(document).format_report()


def test_an_unknown_last_operation_field_is_rejected():
    document = minimal_valid_session()
    document["last_operation"]["reason"] = "because"

    assert not _validate(document).ok


@pytest.mark.parametrize("version", [0, -1, "1", True])
def test_session_version_must_be_a_positive_integer(version):
    document = minimal_valid_session()
    document["session_version"] = version

    assert not _validate(document).ok


def test_a_float_valued_version_is_the_schemas_business_only_up_to_a_point():
    # `1.0` *is* an integer to JSON Schema (zero fractional part), so the schema accepts it and the
    # Python side is what refuses it -- the same division of labour the schema's own description
    # states for `status` and for the supported version. Pinned here so a reader of this file is not
    # left believing the schema catches it; `test_session_layout.py` holds the other half.
    document = minimal_valid_session()
    document["session_version"] = 1.0

    assert _validate(document).ok, _validate(document).format_report()


def test_the_schema_expresses_no_status_membership():
    # Deliberate: the repo forbids `enum` in `schemas/*.json`, and a workbench *lifecycle* status is
    # not an assessment-vocabulary term either. Membership is `assessment_session.STATUS_VALUES`,
    # asserted in `test_session_layout.py`. Here we only pin that the schema does not quietly grow
    # one, which would put the closed set in two places.
    document = minimal_valid_session()
    document["status"] = "a status no session lifecycle has"

    assert _validate(document).ok, _validate(document).format_report()


def test_the_schema_declares_no_enum_anywhere():
    document = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def _walk(node):
        if isinstance(node, dict):
            assert "enum" not in node, f"{SCHEMA_NAME} declares an enum: {node!r}"
            for value in node.values():
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(document)


def test_a_deep_copy_of_the_minimal_manifest_is_unchanged_by_validation():
    document = minimal_valid_session()
    before = copy.deepcopy(document)

    _validate(document)

    assert document == before
