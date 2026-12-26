"""`comparison-record.schema.json`'s shape, and the readers in `session_comparisons.py` that track the
record (M3C).

The embedded result is the comparison package's own `one-of-every-kind` fixture with
`inputs.policy` set to the digest of the policy the record states. The readers check that, and that
the record is the one its three intakes and its audit entry describe: no schema can do either.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.compare import comparison
from tools.assessment.tests import _epb_candidate, _wheel_inventory, _workbench_fixtures
from tools.assessment.workbench import (
    assessment_session,
    commit,
    session_comparisons,
    session_manifest,
    storage,
)
from tools.assessment.workbench.errors import WorkbenchError

SCHEMA_NAME = "comparison-record"
ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ASSESSMENT_DIR / "schemas" / f"{SCHEMA_NAME}.schema.json"
INTAKE_SCHEMA_PATH = SCHEMA_PATH.parent / "evidence-intake-record.schema.json"
RESULT_FIXTURE = ASSESSMENT_DIR / "fixtures/comparison-result/valid/one-of-every-kind.json"

RESULT_ID = "tag:tarandevich.org,2026:xavet:assessment:architecture-comparison-result:v1"
VOCABULARY_ID = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"

ACTOR = "kta"
CANDIDATE, VALIDATION_RECORD = b"<AUTOSAR/>", b'{"outcome": "blocked"}'
TRIAL = "tri-" + "b" * 32
OTHER_TRIAL = "tri-" + "c" * 32
A, B, C = ("cmp-" + digit * 32 for digit in "123")
REQUIRED = [
    "comparison_id",
    "session_id",
    "trial_ref",
    "test_case_ref",
    "capability_id",
    "contract_ref",
    "policy",
    "evidence_refs",
    "result",
    "performed_by",
    "recorded_at",
]


def _record(comparison_id=A, *, session_id="ses-0001", trial_ref=TRIAL, supersedes=None) -> dict:
    policy = _epb_candidate.policy_for({"id": "tc-1", "unexpected_entity_policy": "forbid"})
    digest = storage.bytes_digest(policy)
    result = json.loads(RESULT_FIXTURE.read_text(encoding="utf-8"))
    for name, value in (
        ("policy", digest),
        ("candidate", storage.bytes_digest(CANDIDATE)),
        ("validation_record", storage.bytes_digest(VALIDATION_RECORD)),
    ):
        result["inputs"][name] = value[len(storage.DIGEST_PREFIX) :]
    record = {
        "comparison_id": comparison_id,
        "session_id": session_id,
        "trial_ref": trial_ref,
        "test_case_ref": "tc-1",
        "capability_id": comparison.CAPABILITY_ID,
        "contract_ref": {
            "reference_id": "reference-1",
            "version": "0.1.0",
            "fact_manifest_content_hash": "sha256:" + "ab" * 32,
        },
        "policy": {
            "unexpected_entity_policy": "forbid",
            "derived_from": "bound-test-case",
            "document": policy.decode("utf-8"),
            "content_hash": digest,
        },
        "evidence_refs": {
            role: f"evi-{digit}{comparison_id[5:]}"
            for role, digit in (("candidate", "a"), ("validation_record", "b"), ("result", "c"))
        },
        "result": result,
        "performed_by": "par-operator-1",
        "recorded_at": "2026-12-13T11:05:00Z",
    }
    if supersedes is not None:
        record["supersedes"] = supersedes
    return record


def _document() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _validate(record):
    return schema.validate_data(record, SCHEMA_NAME, source_label="<test comparison record>")


def _assert_refused(record, validator):
    result = _validate(record)
    assert not result.ok
    assert validator in {issue.validator for issue in result.issues}, result.format_report()


def _at(record, path):
    for key in path[:-1]:
        record = record[key]
    return record, path[-1]


# --------------------------------------------------------------------------
# The schema
# --------------------------------------------------------------------------


def test_a_minimal_record_passes():
    result = _validate(_record())
    assert result.ok, result.format_report()


def test_a_record_with_every_optional_passes():
    record = _record(supersedes=B)
    record["recorded_by"] = "par-assessor-1"
    result = _validate(record)
    assert result.ok, result.format_report()


def test_the_property_set_and_the_required_list_are_exactly_these():
    document = _document()
    assert document["required"] == REQUIRED
    assert set(document["properties"]) == {*REQUIRED, "recorded_by", "supersedes"}


@pytest.mark.parametrize(
    "path",
    [(field,) for field in REQUIRED]
    + [("contract_ref", key) for key in ("reference_id", "version", "fact_manifest_content_hash")]
    + [
        ("policy", key)
        for key in ("unexpected_entity_policy", "derived_from", "document", "content_hash")
    ]
    + [("evidence_refs", key) for key in ("candidate", "validation_record", "result")]
    + [("result", "inputs")],
    ids=".".join,
)
def test_every_required_field_is_required(path):
    record = _record()
    parent, key = _at(record, path)
    del parent[key]
    _assert_refused(record, "required")


@pytest.mark.parametrize(
    "path",
    [
        ("status",),
        ("verdict",),
        ("criterion_refs",),
        ("contract_ref", "path"),
        ("policy", "allow_list"),
        ("evidence_refs", "identity_map"),
        ("result", "verdict"),
    ],
    ids=".".join,
)
def test_an_undeclared_field_is_refused_at_every_level(path):
    """`evidence_refs` names exactly three intakes, and neither a state, a mapping nor a verdict has
    anywhere to be stored."""
    record = _record()
    parent, key = _at(record, path)
    parent[key] = "evi-" + "d" * 32
    _assert_refused(record, "unevaluatedProperties")


_HEX = "0" * 32


@pytest.mark.parametrize(
    ("path", "prefix", "wrong"),
    [
        (("comparison_id",), "cmp-", "chk-"),
        (("supersedes",), "cmp-", "evi-"),
        (("evidence_refs", "candidate"), "evi-", "cmp-"),
        (("evidence_refs", "validation_record"), "evi-", "cmp-"),
        (("evidence_refs", "result"), "evi-", "cmp-"),
    ],
    ids=lambda value: ".".join(value) if isinstance(value, tuple) else value,
)
def test_an_identifier_outside_its_namespace_is_refused(path, prefix, wrong):
    for value in (
        wrong + _HEX,
        prefix + "0" * 31,
        prefix + "A" * 32,
        prefix + _HEX + "\n",
        "\n" + prefix + _HEX,
        "",
    ):
        record = _record()
        parent, key = _at(record, path)
        parent[key] = value
        _assert_refused(record, "pattern")


@pytest.mark.parametrize(
    "path",
    [("policy", "content_hash"), ("contract_ref", "fact_manifest_content_hash")],
    ids=".".join,
)
@pytest.mark.parametrize(
    "value",
    ["ab" * 32, "sha256:" + "ab" * 31, "sha256:" + "AB" * 32, "sha256:" + "ab" * 32 + "\n"],
    ids=["bare-hex", "short", "upper-case", "trailing-newline"],
)
def test_a_malformed_digest_is_refused(path, value):
    record = _record()
    parent, key = _at(record, path)
    parent[key] = value
    _assert_refused(record, "pattern")


@pytest.mark.parametrize(
    ("path", "value", "validator"),
    [
        (("capability_id",), "behavior-diff", "const"),
        (("policy", "derived_from"), "operator", "const"),
        (("policy", "unexpected_entity_policy"), "ignore", "enum"),
        (("policy", "document"), "", "minLength"),
        (("policy", "document"), {"schema_version": "1"}, "type"),
        (("recorded_at",), "this morning", "format"),
        (("trial_ref",), None, "type"),
        (("performed_by",), "", "minLength"),
        (("recorded_by",), "", "minLength"),
        (("evidence_refs",), ["evi-" + _HEX], "type"),
    ],
)
def test_a_malformed_value_is_refused(path, value, validator):
    record = _record()
    parent, key = _at(record, path)
    parent[key] = value
    _assert_refused(record, validator)


@pytest.mark.parametrize("document", [[], "a comparison", None], ids=["list", "string", "null"])
def test_a_record_that_is_not_an_object_is_refused(document):
    _assert_refused(document, "type")


def test_the_result_is_the_comparators_schema_whole_and_live():
    result = _document()["properties"]["result"]
    assert set(result) == {"$ref", "description"}
    assert result["$ref"] == RESULT_ID

    record = _record()
    record["result"]["results"][0]["kind"] = "looks-wrong"
    _assert_refused(record, "enum")

    record = _record()
    del record["result"]["results"][0]["finding"]["description"]
    _assert_refused(record, "required")


def test_the_policy_vocabulary_is_referenced_and_every_member_is_recordable():
    policy = _document()["$defs"]["policy"]["properties"]["unexpected_entity_policy"]
    assert policy["$ref"] == f"{VOCABULARY_ID}#/$defs/unexpected_entity_policy"
    for member in ("forbid", "allow-listed", "report-only"):
        record = _record()
        record["policy"]["unexpected_entity_policy"] = member
        assert _validate(record).ok


def test_the_intake_pattern_is_the_intake_records_own():
    intake = json.loads(INTAKE_SCHEMA_PATH.read_text(encoding="utf-8"))
    mine = _document()["$defs"]
    assert mine["intake_ref"]["pattern"] == intake["$defs"]["intake_ref"]["pattern"]
    assert mine["sha256_digest"]["pattern"] == intake["$defs"]["artifact_digest"]["pattern"]


def test_the_schema_is_declared_and_named_by_the_session_constants():
    assert SCHEMA_PATH.name in _wheel_inventory.EXPECTED_SESSION_SCHEMAS
    assert SCHEMA_PATH.name not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    assert assessment_session.COMPARISON_SCHEMA_NAME == SCHEMA_NAME
    assert assessment_session.COMPARISON_ID_PREFIX == "cmp-"
    assert assessment_session.COMPARISONS_CATEGORY == "comparisons"
    assert assessment_session.COMPARISON_RECORDED_OPERATION_TYPE == "comparison-recorded"
    assert _document()["properties"]["capability_id"]["const"] == comparison.CAPABILITY_ID


# --------------------------------------------------------------------------
# The readers
# --------------------------------------------------------------------------


@pytest.fixture
def root(tmp_path):
    return _workbench_fixtures.make_open_session(tmp_path, actor=ACTOR)


def _intakes(record) -> dict:
    """`{role: (intake record, its stored bytes)}`, as `session compare` files them."""
    payloads = {
        "candidate": CANDIDATE,
        "validation_record": VALIDATION_RECORD,
        "result": canonical_json_bytes(record.get("result")),
    }
    return {
        role: (
            {
                "intake_id": intake_id,
                "session_id": record["session_id"],
                "reference": {
                    "id": intake_id,
                    "kind": "report",
                    "locator": role,
                    "hash": storage.bytes_digest(payloads[role]),
                    "collected_by": "par-operator-1",
                    "collected_at": record["recorded_at"],
                },
                "object": f"evidence-{intake_id}_bytes",
                "source": "independent-tool",
                "binding": {
                    "configuration_baseline_declaration": "dec-" + "0" * 32,
                    "trial_ref": record["trial_ref"],
                    "artifact_digest": storage.bytes_digest(CANDIDATE),
                },
                "recorded_by": ACTOR,
                "recorded_at": record["recorded_at"],
            },
            payloads[role],
        )
        for role, intake_id in record["evidence_refs"].items()
    }


def _stored(root, category, name, document) -> str:
    path = storage.write_content_addressed_object(root / category, name, document)
    return f"{category}/{path.name}"


def _repoint(root, **objects) -> None:
    """Edit the manifest by hand: no operation, no audit entry."""
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"].update(objects)
    _workbench_fixtures.write_session_manifest(root, manifest)


def _track(root, *records, slots=None, edit_intakes=None):
    """Commit each of `records` with its three intakes as `session compare` does, in its own slot
    unless `slots` says otherwise, and return the reloaded layout. A trial is a tracked name here:
    these readers ask no more of one."""
    names = slots or [
        assessment_session.comparison_object_name(record["comparison_id"]) for record in records
    ]
    for name, record in zip(names, records):
        intakes = _intakes(record)
        if edit_intakes is not None:
            edit_intakes(intakes)
        trial = assessment_session._trial_object_name(record["trial_ref"])
        paths = {
            name: storage.write_content_addressed_object(
                root / assessment_session.COMPARISONS_CATEGORY, name, record
            ),
            trial: storage.write_content_addressed_object(root / "trials", trial, {}),
        }
        for document, payload in intakes.values():
            slot = assessment_session._evidence_object_name(document["intake_id"])
            directory = root / assessment_session.EVIDENCE_CATEGORY
            paths[slot] = storage.write_content_addressed_object(directory, slot, document)
            paths[document["object"]] = storage.write_bytes_object(
                directory, document["object"], payload
            )
        result = commit.commit_workspace_change(
            root,
            layout=_workbench_fixtures.session_layout(root),
            prepared_operation=commit.prepare_operation(
                operation_type=assessment_session.COMPARISON_RECORDED_OPERATION_TYPE,
                actor=ACTOR,
                detail={
                    "comparison_id": record["comparison_id"],
                    "content_hash": storage.content_digest(record),
                    "evidence": {
                        role: {
                            "intake_id": document["intake_id"],
                            "content_hash": storage.content_digest(document),
                        }
                        for role, (document, _) in intakes.items()
                    },
                },
            ),
            updated_objects=paths,
        )
        assert result.ok, result.to_json()
    return _workbench_fixtures.session_layout(root)


def _of(root, comparison_id=A, **fields) -> dict:
    session_id = _workbench_fixtures.session_layout(root).session_id
    return _record(comparison_id, session_id=session_id, **fields)


def _refusal(read, layout) -> WorkbenchError:
    with pytest.raises(WorkbenchError) as caught:
        read(layout)
    return caught.value


def test_a_session_that_compared_nothing_reads_empty(root):
    layout = _workbench_fixtures.session_layout(root)
    assert layout.objects, "non-vacuity: the session tracks other record kinds"
    assert session_manifest.comparison_objects(layout) == ()
    assert session_comparisons.load_comparison_records(layout) == []
    assert session_comparisons.current_comparisons(layout) == {}


def test_one_comparison_is_its_trials_current_one(root):
    record = _of(root)
    layout = _track(root, record)
    assert session_manifest.comparison_objects(layout) == (f"comparison-{A}",)
    assert layout.objects[f"comparison-{A}"].startswith("comparisons/")
    assert session_comparisons.load_comparison_records(layout) == [record]
    assert session_comparisons.current_comparisons(layout) == {TRIAL: record}


def test_a_superseded_comparison_stays_loaded_and_is_not_current(root):
    """The successor sorts *first*, so neither order nor recency stands in for `supersedes`."""
    first, second = _of(root, B), _of(root, A, supersedes=B)
    layout = _track(root, first, second)
    assert session_comparisons.load_comparison_records(layout) == [second, first]
    assert session_comparisons.current_comparisons(layout) == {TRIAL: second}


def test_a_chain_of_three_has_one_current_record(root):
    last = _of(root, A, supersedes=C)
    layout = _track(root, _of(root, B), _of(root, C, supersedes=B), last)
    assert session_comparisons.current_comparisons(layout) == {TRIAL: last}


def test_each_trial_has_its_own_current_comparison(root):
    one, other = _of(root, A), _of(root, B, trial_ref=OTHER_TRIAL)
    layout = _track(root, one, other)
    assert session_comparisons.current_comparisons(layout) == {TRIAL: one, OTHER_TRIAL: other}


@pytest.mark.parametrize(
    "shapes",
    [
        [(A, TRIAL, None), (B, TRIAL, None)],
        [(A, TRIAL, None), (B, TRIAL, A), (C, TRIAL, A)],
        [(A, TRIAL, A)],
        [(A, TRIAL, B), (B, TRIAL, A)],
        [(A, TRIAL, B), (B, TRIAL, A), (C, TRIAL, None)],
        [(A, TRIAL, B), (B, TRIAL, A), (C, TRIAL, A)],
        [(A, TRIAL, B)],
        [(A, TRIAL, None), (B, OTHER_TRIAL, A)],
    ],
    ids=[
        "two-heads",
        "a-fork",
        "itself",
        "a-cycle",
        "a-cycle-beside-a-head",
        "a-head-into-a-cycle",
        "an-untracked-record",
        "another-trials-record",
    ],
)
def test_records_that_form_no_single_chain_are_refused(root, shapes):
    """Every shape that would hide a comparison: a cycle has no head and would read as a trial
    never compared, and a record superseded from another trial would vanish from its own."""
    layout = _track(
        root, *(_of(root, key, trial_ref=trial, supersedes=old) for key, trial, old in shapes)
    )
    assert len(session_comparisons.load_comparison_records(layout)) == len(shapes)
    error = _refusal(session_comparisons.current_comparisons, layout)
    assert error.code == "comparison-record-invalid"
    assert "supersession chain" in error.issue.message


READERS = [session_comparisons.load_comparison_records, session_comparisons.current_comparisons]


@pytest.mark.parametrize("read", READERS, ids=lambda fn: fn.__name__)
def test_one_unreadable_record_is_a_refusal_and_never_a_shorter_list(root, read):
    damaged = _of(root, B, trial_ref=OTHER_TRIAL)
    del damaged["result"]
    error = _refusal(read, _track(root, _of(root), damaged))
    assert error.code == "comparison-record-invalid"
    assert error.issue.location == f"objects.comparison-{B}"
    assert "not schema-valid" in error.issue.message


def test_a_record_in_another_comparisons_slot_is_refused(root):
    layout = _track(root, _of(root, A), slots=[f"comparison-{B}"])
    error = _refusal(session_comparisons.load_comparison_records, layout)
    assert error.code == "comparison-record-invalid"
    assert "slot" in error.issue.message


def test_another_sessions_record_is_refused(root):
    layout = _track(root, _record(session_id="ses-" + "9" * 32))
    error = _refusal(session_comparisons.load_comparison_records, layout)
    assert error.code == "comparison-session-mismatch"
    assert error.issue.location == f"objects.comparison-{A}"


def _edit_document(record):
    record["policy"]["document"] = record["policy"]["document"].replace("forbid", "report-only")


def _edit_document_and_hash(record):
    _edit_document(record)
    record["policy"]["content_hash"] = storage.bytes_digest(
        record["policy"]["document"].encode("utf-8")
    )


def _edit_result_digest(record):
    record["result"]["inputs"]["policy"] = "0" * 64


@pytest.mark.parametrize(
    "edit",
    [_edit_document, _edit_document_and_hash, _edit_result_digest],
    ids=lambda fn: fn.__name__.strip("_"),
)
def test_a_policy_the_result_was_not_computed_under_is_refused(root, edit):
    record = _of(root)
    edit(record)
    assert _validate(record).ok, "non-vacuity: the schema cannot see this"
    error = _refusal(session_comparisons.load_comparison_records, _track(root, record))
    assert error.code == "comparison-record-invalid"
    assert "policy" in error.issue.message


# --------------------------------------------------------------------------
# The record is the one that was filed with its intakes
# --------------------------------------------------------------------------


def _replace(root, record) -> None:
    """`record` in its slot under its own new address, as only a hand edit puts it there."""
    name = assessment_session.comparison_object_name(record["comparison_id"])
    _repoint(root, **{name: _stored(root, assessment_session.COMPARISONS_CATEGORY, name, record)})


def _refused_by_every_reader(root, *, code="comparison-record-invalid", location=None) -> str:
    layout = _workbench_fixtures.session_layout(root)
    errors = [_refusal(read, layout) for read in READERS]
    records, current, failures = session_comparisons._comparison_records_with_failures(layout)
    assert current == {}
    summaries, shown_current, issues = session_comparisons._comparison_view(layout)
    assert shown_current is None
    assert code in {issue.code for issue in issues}
    assert len(summaries) == len(records)
    for error in [*errors, *failures]:
        assert error.code == code
        assert error.issue.location == (location or f"objects.comparison-{A}")
    return errors[0].issue.message


def _drop_a_finding(record):
    del record["result"]["results"][0]


def _reword_a_finding(record):
    """What turns an `invalid` validation into a `blocked` one, which excuses it."""
    record["result"]["results"][-1]["finding"]["description"] += " (reworded)"


@pytest.mark.parametrize("edit", [_drop_a_finding, _reword_a_finding], ids=["drop", "reword"])
def test_a_result_edited_in_the_record_alone_is_refused(root, edit):
    record = _of(root)
    _track(root, record)
    edit(record)
    _replace(root, record)
    assert "'evi-c" in _refused_by_every_reader(root)


def test_a_record_and_its_intakes_edited_together_are_not_what_was_recorded(root):
    """Everything on disk agrees, and only the audit entry still holds the first digests."""
    record = _of(root)
    _track(root, record)
    _drop_a_finding(record)
    objects = {}
    for document, payload in _intakes(record).values():
        slot = assessment_session._evidence_object_name(document["intake_id"])
        objects[slot] = _stored(root, "evidence", slot, document)
        path = storage.write_bytes_object(root / "evidence", document["object"], payload)
        objects[document["object"]] = f"evidence/{path.name}"
    _replace(root, record)
    _repoint(root, **objects)
    assert "is not what the operation" in _refused_by_every_reader(root)


@pytest.mark.parametrize("role", ["candidate", "validation_record", "result"])
@pytest.mark.parametrize("suffix", ["", "_bytes"], ids=["document", "stored-bytes"])
def test_an_unreadable_intake_leaves_the_comparison_unreadable(root, role, suffix):
    record = _of(root)
    layout = _track(root, record)
    (root / layout.objects[f"evidence-{record['evidence_refs'][role]}{suffix}"]).write_bytes(b"x")
    assert f"the {role} intake" in _refused_by_every_reader(root)


@pytest.mark.parametrize("role", ["candidate", "validation_record", "result"])
def test_stored_bytes_replaced_under_their_own_new_address_are_refused(root, role):
    """The file is intact and the manifest names it; only the intake's digest says it is another."""
    record = _of(root)
    _track(root, record)
    name = f"evidence-{record['evidence_refs'][role]}_bytes"
    path = storage.write_bytes_object(root / "evidence", name, b"something else")
    _repoint(root, **{name: f"evidence/{path.name}"})
    assert f"the {role} intake" in _refused_by_every_reader(root)


@pytest.mark.parametrize("role", ["candidate", "validation_record", "result"])
@pytest.mark.parametrize(
    "field, value",
    [("trial_ref", OTHER_TRIAL), ("trial_ref", None), ("artifact_digest", "sha256:" + "0" * 64)],
)
def test_an_intake_bound_to_something_else_is_refused(root, role, field, value):
    def rebind(intakes):
        binding = intakes[role][0]["binding"]
        binding.pop(field)
        if value is not None:
            binding[field] = value

    _track(root, _of(root), edit_intakes=rebind)
    assert f"the {role} intake" in _refused_by_every_reader(root)


@pytest.mark.parametrize("role", ["candidate", "validation_record"])
def test_an_intake_of_other_bytes_than_the_result_names_is_refused(root, role):
    record = _of(root)
    record["result"]["inputs"][role] = "0" * 64
    _track(root, record)
    _refused_by_every_reader(root)


def test_a_comparison_no_operation_recorded_supersedes_nothing(root):
    """Planted whole, with its intakes, over the one that holds the findings."""
    recorded = _of(root, B)
    _track(root, recorded)
    log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    audited = log.read_bytes()
    manifest = _workbench_fixtures.read_session_manifest(root)
    _track(root, _of(root, A, supersedes=B))
    planted = _workbench_fixtures.read_session_manifest(root)
    planted["last_operation"] = manifest["last_operation"]
    _workbench_fixtures.write_session_manifest(root, planted)
    log.write_bytes(audited)
    assert "is in no operation" in _refused_by_every_reader(root)


def test_a_recorded_comparison_nobody_tracks_is_missed(root):
    """Without it, the comparison it superseded would be its trial's current one again."""
    _track(root, _of(root, B), _of(root, A, supersedes=B))
    manifest = _workbench_fixtures.read_session_manifest(root)
    del manifest["objects"][f"comparison-{A}"]
    _workbench_fixtures.write_session_manifest(root, manifest)
    assert "does not track it" in _refused_by_every_reader(root)


def test_a_comparison_whose_audit_entry_was_lost_is_read_by_the_last_operation(root):
    record = _of(root)
    _track(root, record)
    log = root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    log.write_text("".join(lines[:-1]), encoding="utf-8")
    layout = _workbench_fixtures.session_layout(root)
    assert session_comparisons.load_comparison_records(layout) == [record]
    _drop_a_finding(record)
    _replace(root, record)
    _refused_by_every_reader(root)


@pytest.mark.parametrize(
    "prefix, code, location",
    [
        ("trial-", "trial-unknown", f"comparisons.{A}.trial_ref"),
        ("evidence-", "evidence-unknown", f"comparisons.{A}.evidence_refs"),
    ],
)
def test_a_reference_to_nothing_this_session_tracks_is_refused(root, prefix, code, location):
    _track(root, _of(root))
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"] = {
        name: path for name, path in manifest["objects"].items() if not name.startswith(prefix)
    }
    _workbench_fixtures.write_session_manifest(root, manifest)
    _refused_by_every_reader(root, code=code, location=location)


def test_only_both_prefixes_together_name_a_comparison():
    for name in ("comparison-chk-" + _HEX, "checkpoint-cmp-" + _HEX, "comparison-"):
        assert not assessment_session._is_comparison_object_name(name)
    assert assessment_session._is_comparison_object_name("comparison-cmp-" + _HEX)
