"""`audit-event.schema.json` / `freeze-record.schema.json` / `workbench/audit.py` tests.

The audit log is the workbench's only durable record that a consequential action happened, and the
commit protocol (Task 5) treats it as *evidence*: a commit refuses to proceed while the workspace's
current `last_operation` has no matching entry. Everything asserted here exists to make that
treatment sound:

- **Append-only and order-preserving** -- a log that could be rewritten, or read back in a different
  order than it was written, would make "this operation was audited" unverifiable.
- **Validated on write and again on read.** An invalid event never reaches the file (asserted by
  the file remaining *absent*, not merely unchanged); an entry corrupted out of band surfaces as an
  explicit read-time issue instead of flowing into a caller as if it were a record. The two failure
  modes carry distinct codes because `commit.py`'s precondition must distinguish "the log is
  readable and does not contain this operation" (repairable) from "the log cannot be read" (fail
  closed).
- **A faithful copy of the operation record, never a reconstruction** -- `audit_event_for_operation`
  is asserted here to be a pure field rename, agreeing byte-for-byte with the independently
  hand-written mapping in `_workbench_fixtures.audit_event_for`. That agreement is what lets
  `repair_workspace` (Task 8) catch up a lost entry with the *original* actor and instant.
- **One audit-log path, not two, and one operation record, not two.**
  `_workbench_fixtures.AUDIT_LOG_RELATIVE_PATH` had to exist before this module did (Task 3's
  scaffolding writes a fully audited workspace), and `audit._REQUIRED_OPERATION_KEYS` restates
  `commit.OPERATION_FIELDS` because `commit` imports `audit` and not the other way round; both
  pairs are asserted equal here so they can never drift apart.

`freeze-record.schema.json` is validated here rather than with `freeze_plan` (Task 15) because
`repair_workspace` (Task 8) is its first consumer: a freeze publishes `frozen/` with an atomic
rename and only then commits, so the operation record embedded in the freeze record is the only
place a crash in between leaves the original freeze provenance recoverable from.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.assessment import schema
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import audit, commit
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH, WorkbenchError

SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"
AUDIT_EVENT_SCHEMA_PATH = SCHEMAS_DIR / "audit-event.schema.json"
FREEZE_RECORD_SCHEMA_PATH = SCHEMAS_DIR / "freeze-record.schema.json"

SAMPLE_HASH = "sha256:" + "a" * 64


def _event(**overrides) -> dict:
    event = {
        "event_id": "op-00000001",
        "event_type": "workspace-init",
        "occurred_at": "2026-07-28T09:00:00Z",
        "actor": "assessor-1",
        "detail": {},
    }
    event.update(overrides)
    return event


def _validate_event(event: dict):
    return schema.validate_data(event, "audit-event", source_label="<test audit event>")


def _freeze_record(**overrides) -> dict:
    record = {
        "freeze_id": "freeze-00000001",
        "frozen_at": "2026-07-28T10:00:00Z",
        "actor": "assessor-1",
        "profile_id": "g0-chat-only",
        "review_id": "review-00000001",
        "content_hashes": {"assessment_plan": SAMPLE_HASH},
        "freeze_operation": {
            "operation_id": "op-00000009",
            "operation_type": "plan-frozen",
            "actor": "assessor-1",
            "occurred_at": "2026-07-28T10:00:00Z",
            "detail": {"review_id": "review-00000001", "profile_id": "g0-chat-only"},
        },
    }
    record.update(overrides)
    return record


def _validate_freeze_record(record: dict):
    return schema.validate_data(record, "freeze-record", source_label="<test freeze record>")


def _lines(root: Path) -> list[str]:
    return _workbench_fixtures.read_audit_log_lines(root)


# --------------------------------------------------------------------------
# `audit-event.schema.json`
# --------------------------------------------------------------------------


def test_audit_event_schema_id_uses_the_assessment_tag_namespace():
    document = json.loads(AUDIT_EVENT_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:audit-event:v1"


def test_minimal_valid_audit_event_passes():
    result = _validate_event(_event())
    assert result.ok, result.format_report()


@pytest.mark.parametrize("field_name", ["event_id", "event_type", "occurred_at", "actor", "detail"])
def test_missing_required_audit_event_field_fails(field_name):
    event = _event()
    del event[field_name]
    result = _validate_event(event)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_unknown_audit_event_property_fails():
    result = _validate_event(_event(surprise="not part of the contract"))
    assert not result.ok, result.format_report()


def test_audit_event_occurred_at_must_be_a_timestamp():
    result = _validate_event(_event(occurred_at="last tuesday"))
    assert not result.ok, result.format_report()


def test_audit_event_detail_accepts_arbitrary_properties():
    # `detail` is deliberately open (`additionalProperties: true` *plus*
    # `unevaluatedProperties: false`): every operation type records its own provenance shape there,
    # and closing it would mean a schema change per operation type.
    result = _validate_event(
        _event(
            detail={
                "objects": {"sut_profile": "intake/sut_profile-" + "b" * 64 + ".json"},
                "repairs": ["missing-audit-entry"],
                "nested": {"count": 2, "flags": [True, None]},
            }
        )
    )
    assert result.ok, result.format_report()


def test_audit_event_type_is_a_plain_string_at_the_schema_level():
    # No `schemas/*.json` document may declare an `enum` (repo-wide meta-test), so the closed set of
    # operation types is a Python-side concern, not this schema's.
    result = _validate_event(_event(event_type="a-type-no-workbench-operation-uses"))
    assert result.ok, result.format_report()


# --------------------------------------------------------------------------
# `freeze-record.schema.json`
# --------------------------------------------------------------------------


def test_freeze_record_schema_id_uses_the_assessment_tag_namespace():
    document = json.loads(FREEZE_RECORD_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert document["$id"] == "tag:tarandevich.org,2026:xavet:assessment:freeze-record:v1"


def _iter_dicts(node):
    """Every dict anywhere within `node`, recursively -- the same generic walk
    `test_schema_conventions.py` uses, since a schema document is a pure nested dict/list/scalar
    structure."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_dicts(item)


@pytest.mark.parametrize(
    "schema_path", [AUDIT_EVENT_SCHEMA_PATH, FREEZE_RECORD_SCHEMA_PATH], ids=lambda p: p.name
)
def test_new_schemas_declare_no_enum_keyword(schema_path):
    # Also covered generically by `test_schema_conventions.py`; asserted here too because this
    # plan's own design (`operation_type: "plan-frozen"` and `content_hashes`' key set enforced in
    # Python, not in the schema) depends on it directly. Checked as a *keyword* (a `enum` key on
    # some subschema), not as a substring of the file, so the schemas may still explain in prose
    # why they declare none.
    document = json.loads(schema_path.read_text(encoding="utf-8"))
    assert not [node for node in _iter_dicts(document) if "enum" in node]


def test_minimal_valid_freeze_record_passes():
    result = _validate_freeze_record(_freeze_record())
    assert result.ok, result.format_report()


@pytest.mark.parametrize(
    "field_name",
    [
        "freeze_id",
        "frozen_at",
        "actor",
        "profile_id",
        "review_id",
        "content_hashes",
        "freeze_operation",
    ],
)
def test_missing_required_freeze_record_field_fails(field_name):
    record = _freeze_record()
    del record[field_name]
    result = _validate_freeze_record(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


@pytest.mark.parametrize(
    "field_name", ["operation_id", "operation_type", "actor", "occurred_at", "detail"]
)
def test_freeze_operation_requires_the_full_five_field_operation_record(field_name):
    # The whole reason this schema exists in Task 4: `repair_workspace` recovers the original freeze
    # provenance from `freeze_operation`, which is only possible if all five fields are there.
    record = copy.deepcopy(_freeze_record())
    del record["freeze_operation"][field_name]
    result = _validate_freeze_record(record)
    assert not result.ok
    assert any(issue.validator == "required" for issue in result.issues), result.format_report()


def test_freeze_operation_shape_matches_the_workspace_last_operation_shape():
    # A freeze's prepared operation is committed verbatim as `workspace.yaml.last_operation`, so the
    # same record must satisfy both schemas -- otherwise the post-rename commit could publish a
    # manifest the workspace schema rejects.
    operation = _freeze_record()["freeze_operation"]
    manifest = {
        "workspace_version": 1,
        "status": "frozen",
        "objects": {},
        "last_operation": operation,
    }
    result = schema.validate_data(
        manifest, "assessment-workspace", source_label="<freeze operation as last_operation>"
    )
    assert result.ok, result.format_report()


def test_freeze_record_content_hash_must_be_a_full_sha256_digest():
    record = _freeze_record(content_hashes={"assessment_plan": "sha256:deadbeef"})
    result = _validate_freeze_record(record)
    assert not result.ok, result.format_report()


def test_freeze_record_content_hashes_accepts_any_artifact_name():
    # The key set is `plan_service.GENERATED_ARTIFACT_NAMES`, pinned in Python rather than as a
    # schema `enum`/`required` list (no `enum` may appear in any schema here).
    record = _freeze_record(
        content_hashes=dict.fromkeys(("assessment_plan", "evidence_request"), SAMPLE_HASH)
    )
    result = _validate_freeze_record(record)
    assert result.ok, result.format_report()


def test_unknown_freeze_record_property_fails():
    result = _validate_freeze_record(_freeze_record(surprise="not part of the contract"))
    assert not result.ok, result.format_report()


# --------------------------------------------------------------------------
# The audit-log path constant
# --------------------------------------------------------------------------


def test_audit_module_and_test_scaffolding_agree_on_the_log_path():
    # Task 3's scaffolding had to declare this constant before `audit.py` existed; this assertion is
    # what stops the two from ever drifting into two different logs.
    assert audit.AUDIT_LOG_RELATIVE_PATH == _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH


def test_audit_log_path_is_resolved_under_the_workspace_root(tmp_path):
    assert audit.audit_log_path(tmp_path) == tmp_path / "audit" / "audit-log.jsonl"


def test_audit_and_commit_agree_on_the_five_operation_fields():
    # `commit` imports `audit`, so `audit` restates the field names rather than importing them back;
    # this assertion is what stops the two statements of the operation record from drifting.
    assert audit._REQUIRED_OPERATION_KEYS == commit.OPERATION_FIELDS


# --------------------------------------------------------------------------
# `audit_event_for_operation`
# --------------------------------------------------------------------------


def test_event_for_operation_is_a_pure_field_rename():
    operation = _workbench_fixtures.make_operation(actor="assessor-1", detail={"note": "hello"})
    event = audit.audit_event_for_operation(operation)

    assert event == {
        "event_id": operation["operation_id"],
        "event_type": operation["operation_type"],
        "occurred_at": operation["occurred_at"],
        "actor": operation["actor"],
        "detail": operation["detail"],
    }
    # The independently hand-written mapping in the shared scaffolding must agree exactly, or a
    # fixture-built workspace and a production-built one would disagree about their own history.
    assert event == _workbench_fixtures.audit_event_for(operation)
    assert _validate_event(event).ok


def test_event_for_operation_copies_detail_rather_than_aliasing_it():
    operation = _workbench_fixtures.make_operation(actor="assessor-1", detail={"note": "before"})
    event = audit.audit_event_for_operation(operation)
    operation["detail"]["note"] = "after"
    assert event["detail"] == {"note": "before"}


@pytest.mark.parametrize(
    "operation",
    [
        "not-a-mapping",
        {"operation_type": "workspace-init", "actor": "a", "occurred_at": "x", "detail": {}},
        {},
    ],
)
def test_event_for_operation_rejects_a_malformed_operation_record(operation):
    with pytest.raises(WorkbenchError) as excinfo:
        audit.audit_event_for_operation(operation)
    assert excinfo.value.code == "audit-event-invalid"


# --------------------------------------------------------------------------
# `append_audit_event`
# --------------------------------------------------------------------------


def test_append_writes_one_canonical_json_line_and_creates_the_audit_directory(tmp_path):
    audit.append_audit_event(tmp_path, _event())

    log = audit.audit_log_path(tmp_path)
    assert log.parent.is_dir()
    assert log.read_bytes() == canonical_json_bytes(_event()) + b"\n"


def test_append_is_append_only_and_order_preserving(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    before = _lines(root)
    assert len(before) == 1

    appended = [
        _event(event_id=f"op-1000000{index}", event_type=kind)
        for index, kind in enumerate(("profile-imported", "reference-imported", "plan-generated"))
    ]
    for event in appended:
        audit.append_audit_event(root, event)

    lines = _lines(root)
    # Nothing already written was touched; the new entries are in exactly the order appended.
    assert lines[: len(before)] == before
    assert [json.loads(line) for line in lines[len(before) :]] == appended


def test_append_rejects_an_invalid_event_without_creating_the_log(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        audit.append_audit_event(tmp_path, _event(occurred_at="last tuesday"))
    assert excinfo.value.code == "audit-event-invalid"
    # Untouched, not merely unchanged: validation happens before the file is ever opened.
    assert not audit.audit_log_path(tmp_path).exists()


def test_append_rejects_an_invalid_event_without_disturbing_an_existing_log(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    before = audit.audit_log_path(root).read_bytes()

    with pytest.raises(WorkbenchError) as excinfo:
        audit.append_audit_event(root, {"event_id": "op-x"})
    assert excinfo.value.code == "audit-event-invalid"
    assert audit.audit_log_path(root).read_bytes() == before


def test_append_raises_when_the_log_cannot_be_written(tmp_path, monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError("simulated I/O failure")

    monkeypatch.setattr(Path, "mkdir", _boom)
    with pytest.raises(WorkbenchError) as excinfo:
        audit.append_audit_event(tmp_path, _event())
    assert excinfo.value.code == "audit-log-unwritable"


def test_append_audit_event_is_a_module_level_function():
    # `_workbench_fixtures.inject_crash_after_manifest_replace` patches this name as a module
    # attribute to simulate a crash between the manifest replace and the audit append (Tasks 5, 7,
    # 8). Keeping it a plain module-level function is therefore load-bearing, not incidental.
    assert callable(audit.append_audit_event)
    assert audit.append_audit_event.__module__ == "tools.assessment.workbench.audit"


# --------------------------------------------------------------------------
# `read_audit_log`
# --------------------------------------------------------------------------


def test_read_returns_every_event_in_append_order(tmp_path):
    events = [_event(event_id=f"op-2000000{index}") for index in range(3)]
    for event in events:
        audit.append_audit_event(tmp_path, event)

    result = audit.read_audit_log(tmp_path)
    assert result.ok, result.to_json()
    assert result.data == events


def test_read_of_a_missing_log_is_an_empty_success(tmp_path):
    # A *missing* log is not itself an error: an operation whose entry is absent is diagnosed by the
    # commit precondition as an unaudited operation, which is far more specific than "no log".
    result = audit.read_audit_log(tmp_path)
    assert result.ok
    assert result.data == []


def test_read_accepts_a_log_written_by_the_test_scaffolding(tmp_path):
    # The scaffolding writes non-compact JSON lines; reading is deliberately more permissive than
    # writing, so a differently-formatted (but valid) log still reads.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    manifest = _workbench_fixtures.read_manifest(root)

    result = audit.read_audit_log(root)
    assert result.ok, result.to_json()
    assert [event["event_id"] for event in result.data] == [
        manifest["last_operation"]["operation_id"]
    ]


def test_read_reports_a_corrupted_line_as_an_issue(tmp_path):
    audit.append_audit_event(tmp_path, _event(event_id="op-30000001"))
    with audit.audit_log_path(tmp_path).open("a", encoding="utf-8") as handle:
        handle.write("{ this line is not json\n")
    audit.append_audit_event(tmp_path, _event(event_id="op-30000003"))

    result = audit.read_audit_log(tmp_path)
    assert not result.ok
    assert [issue.code for issue in result.issues] == ["audit-entry-unparseable"]
    assert result.issues[0].location == f"{audit.AUDIT_LOG_RELATIVE_PATH}:2"
    # The untrusted line is never returned as if it were a record, but the entries around it are.
    assert [event["event_id"] for event in result.data] == ["op-30000001", "op-30000003"]


def test_read_reports_a_schema_invalid_line_as_a_distinct_issue(tmp_path):
    # Parseable JSON, but not an audit event -- the shape an out-of-band edit produces.
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        json.dumps({"event_id": "op-4", "note": "not an event"}) + "\n", encoding="utf-8"
    )

    result = audit.read_audit_log(tmp_path)
    assert not result.ok
    assert [issue.code for issue in result.issues] == ["audit-entry-invalid"]
    assert result.data == []


def test_read_reports_a_line_that_parses_and_validates_but_is_not_plain_json(tmp_path):
    # `json.loads` accepts the bare `NaN`/`Infinity` tokens, and `jsonschema` sees them as ordinary
    # numbers, so a hand-edited line clears both gates -- and `Result.data` would then carry a
    # value that re-serializes to something no strict reader (M2Db's stdio protocol) accepts. The
    # line is dropped from `data` like any other untrusted line, under the existing invalid code.
    audit.append_audit_event(tmp_path, _event(event_id="op-30000001"))
    with audit.audit_log_path(tmp_path).open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(_event(event_id="op-30000002", detail={"ratio": float("nan")})) + "\n"
        )

    result = audit.read_audit_log(tmp_path)

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["audit-entry-invalid"]
    assert result.issues[0].location == f"{audit.AUDIT_LOG_RELATIVE_PATH}:2"
    assert [event["event_id"] for event in result.data] == ["op-30000001"]
    assert json.dumps(result.to_json(), allow_nan=False)


def _deep_event_line(depth: int, leaf: str) -> str:
    """One audit-event line, hand-written so the fixture itself never recurses into `json.dumps`."""
    return (
        '{"event_id": "op-30000002", "event_type": "workspace-init", '
        '"occurred_at": "2026-07-28T09:00:00Z", "actor": "assessor-1", '
        '"detail": ' + '{"c": ' * depth + leaf + "}" * depth + "}"
    )


#: The depths a nesting sweep covers: from what every stage accepts to past the limit.
_NESTING_SWEEP = range(MAX_NESTING_DEPTH - 20, MAX_NESTING_DEPTH + 10)

#: The deepest `detail` a line may hold: the event around it and the leaf inside it are a level
#: each.
_DEEPEST_DETAIL = MAX_NESTING_DEPTH - 2


def _validator_out_of_stack(*args, **kwargs):
    """`schema.validate_data` for a caller that left it too little stack to reach the bottom."""
    raise RecursionError("maximum recursion depth exceeded")


def test_read_checks_the_json_tree_before_the_schema_validator_recurses_into_it(
    tmp_path, monkeypatch
):
    # An ordering test, not a second copy of the guard above. The validator can run out of stack,
    # and a guard placed *after* it then never runs. With an ordinary caller the validator now
    # reaches the bottom of every line that `parse_json` admits, so depth alone no longer shows the
    # order: here the validator gives out on every line, as it can for a caller that is itself deep
    # in the stack. Every line in this sweep carries a `NaN`, so with the guard running first there
    # are only two possible answers: past the nesting limit the parser refused the line, and up to
    # it the guard named the `NaN`. "Nested too deeply" is what the *validator* says, and it can
    # only be reached if the guard has been moved back behind it.
    monkeypatch.setattr(schema, "validate_data", _validator_out_of_stack)
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    seen = set()

    for depth in _NESTING_SWEEP:
        log.write_text(_deep_event_line(depth, '{"n": NaN}') + "\n", encoding="utf-8")
        result = audit.read_audit_log(tmp_path)
        assert not result.ok, depth
        assert result.data == [], depth
        issue = result.issues[0]
        if depth > _DEEPEST_DETAIL:
            assert issue.code == "audit-entry-unparseable", depth
            seen.add("unparseable")
            continue
        assert issue.code == "audit-entry-invalid", depth
        assert "not a plain JSON tree" in issue.message, depth
        seen.add("refused-as-non-json")

    # Both ends really were exercised.
    assert seen == {"unparseable", "refused-as-non-json"}


def test_read_never_lets_a_recursion_error_escape_at_any_line_depth(tmp_path):
    # The companion to the ordering test above, with a *plain* deep line: a genuine event up to the
    # nesting limit, and past it an unparseable line -- never raised out of a reader of untrusted
    # content, and at the same depth on every Python version.
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)

    for depth in _NESTING_SWEEP:
        log.write_text(_deep_event_line(depth, '{"n": 1}') + "\n", encoding="utf-8")
        result = audit.read_audit_log(tmp_path)
        if depth <= _DEEPEST_DETAIL:
            assert result.ok, depth
            assert [event["event_id"] for event in result.data] == ["op-30000002"], depth
            continue
        assert [issue.code for issue in result.issues] == ["audit-entry-unparseable"], depth
        assert result.data == [], depth


def test_read_reports_an_unreadable_log_file_as_a_distinct_issue(tmp_path):
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(b"\xff\xfe not utf-8 at all\n")

    result = audit.read_audit_log(tmp_path)
    assert not result.ok
    # Distinct from the per-entry codes on purpose: `commit.py`'s precondition must not offer
    # `repair_workspace` against a log it cannot actually read.
    assert [issue.code for issue in result.issues] == ["audit-log-unreadable"]
    assert result.data == []


@pytest.mark.parametrize("link", ["audit", audit.AUDIT_LOG_RELATIVE_PATH])
@pytest.mark.parametrize("there", [True, False], ids=["there", "not there yet"])
def test_a_log_that_leads_out_of_the_root_is_neither_read_nor_written(tmp_path, link, there):
    # The operation a repair catches up comes from the manifest, so its author would choose what is
    # appended to a file of their choice, or what a new one holds.
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / link).parent.mkdir(parents=True)
    target = outside if link == "audit" else outside / "log"
    outside.mkdir()
    (root / link).symlink_to(target)
    log = root / audit.AUDIT_LOG_RELATIVE_PATH
    if there:
        log.write_text("", encoding="utf-8")
    before = [(path.name, path.read_bytes()) for path in outside.iterdir()]

    result = audit.read_audit_log(root)
    assert [issue.code for issue in result.issues] == ["audit-log-unreadable"]
    with pytest.raises(WorkbenchError) as caught:
        audit.append_audit_event(root, _event())
    assert caught.value.code == "audit-log-unwritable"
    assert [(path.name, path.read_bytes()) for path in outside.iterdir()] == before


@pytest.mark.parametrize("link", ["audit", audit.AUDIT_LOG_RELATIVE_PATH])
def test_a_log_the_filesystem_cannot_be_asked_about_is_unreadable(tmp_path, link):
    (tmp_path / link).parent.mkdir(exist_ok=True)
    (tmp_path / link).symlink_to("a" * 300)

    result = audit.read_audit_log(tmp_path)

    assert [issue.code for issue in result.issues] == ["audit-log-unreadable"]


def test_a_log_behind_a_link_that_stays_in_the_root_is_one_log(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "audit").symlink_to("elsewhere")

    audit.append_audit_event(tmp_path, _event())

    assert audit.read_audit_log(tmp_path).data == [_event()]
    assert (tmp_path / "elsewhere" / "audit-log.jsonl").is_file()


def test_read_result_is_json_serializable(tmp_path):
    audit.append_audit_event(tmp_path, _event())
    result = audit.read_audit_log(tmp_path)
    assert json.loads(json.dumps(result.to_json())) == result.to_json()


# --------------------------------------------------------------------------
# Framing: writer and reader agree that a line ends at `\n` and nothing else
# --------------------------------------------------------------------------

#: The three characters JSON leaves raw (`ensure_ascii=False` escapes only what is below `0x20`)
#: and Unicode calls line terminators, so `str.splitlines` and `read_text`'s universal-newline
#: translation cut a valid event in two. Named, because a bare literal in an assertion is invisible
#: in a diff and indistinguishable from a stray space.
LINE_SEPARATOR_CHARACTERS = {
    "U+2028": "\u2028",
    "U+2029": "\u2029",
    "U+0085": "\u0085",
}


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_append_escapes_the_characters_that_are_line_terminators_to_other_readers(name, tmp_path):
    # The writer's half of the framing agreement. Without the escape the raw UTF-8 sequence lands in
    # the log and every line-oriented consumer downstream -- not merely this module's reader --
    # reads one event as two fragments.
    character = LINE_SEPARATOR_CHARACTERS[name]
    audit.append_audit_event(tmp_path, _event(actor="Alice" + character + "Smith"))

    raw = audit.audit_log_path(tmp_path).read_bytes()
    assert character.encode("utf-8") not in raw, name
    assert b"\\u" + name[2:].lower().encode("ascii") in raw, name
    # Exactly one record was written, under every framing anyone might apply.
    assert raw.count(b"\n") == 1
    assert len(raw.decode("utf-8").splitlines()) == 1


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_an_actor_carrying_a_line_separator_survives_the_log_round_trip_verbatim(name, tmp_path):
    # The defect end to end at this module's level: before the fix `workspace init --actor` with one
    # of these characters wrote a log whose very first line read back as two unparseable fragments,
    # putting the workspace into the terminal `audit-log-corrupt` state on its first command.
    character = LINE_SEPARATOR_CHARACTERS[name]
    actor = "Alice" + character + "Smith"
    audit.append_audit_event(tmp_path, _event(event_id="op-00000001", actor=actor))
    audit.append_audit_event(tmp_path, _event(event_id="op-00000002", actor=actor))

    result = audit.read_audit_log(tmp_path)
    assert result.ok, [issue.code for issue in result.issues]
    assert [event["event_id"] for event in result.data] == ["op-00000001", "op-00000002"]
    # Verbatim: the writer escapes the character, it does not drop or replace it.
    assert [event["actor"] for event in result.data] == [actor, actor]


@pytest.mark.parametrize("name", sorted(LINE_SEPARATOR_CHARACTERS))
def test_read_frames_a_foreign_writers_raw_line_separator_as_one_line(name, tmp_path):
    # The reader's half, and the reason both halves are needed: a log written by an older workbench
    # -- or by any writer using `ensure_ascii=False` -- already carries these characters raw. The
    # reader must frame it as JSON Lines defines it (a `\n` byte) rather than as Unicode's
    # line-breaking rules would, or those logs stay permanently unreadable.
    character = LINE_SEPARATOR_CHARACTERS[name]
    event = _event(actor="Alice" + character + "Smith")
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(json.dumps(event, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n")

    result = audit.read_audit_log(tmp_path)
    assert result.ok, [issue.code for issue in result.issues]
    assert result.data == [event]


def test_read_does_not_translate_newlines_the_way_read_text_would(tmp_path):
    # `Path.read_text` opens in universal-newline mode, which rewrites CR and CRLF *inside* the file
    # before the caller sees them. Reading bytes and decoding explicitly is what keeps the log's
    # framing the log's own; a CRLF-terminated line still reads, because CR is JSON whitespace.
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(
        canonical_json_bytes(_event(event_id="op-00000001"))
        + b"\r\n"
        + canonical_json_bytes(_event(event_id="op-00000002"))
        + b"\n"
    )

    result = audit.read_audit_log(tmp_path)
    assert result.ok, [issue.code for issue in result.issues]
    assert [event["event_id"] for event in result.data] == ["op-00000001", "op-00000002"]


def test_read_does_not_invent_a_carriage_return_framing_the_writer_never_produces(tmp_path):
    # The sharper half of reading bytes rather than `read_text`. `read_text` opens in
    # universal-newline mode, so two records separated by a lone CR are silently *re-framed* into
    # two lines -- a framing this module never writes, adopted on the reader's own authority, and
    # one that makes every subsequent "audit log line N" point at a line no `sed -n Np` would show.
    # Reading bytes keeps the file's own framing: that is one malformed line, and it is reported as
    # one, at the line number the file actually has.
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(
        canonical_json_bytes(_event(event_id="op-00000001"))
        + b"\r"
        + canonical_json_bytes(_event(event_id="op-00000002"))
        + b"\n"
    )

    result = audit.read_audit_log(tmp_path)
    assert not result.ok
    assert [issue.code for issue in result.issues] == ["audit-entry-unparseable"]
    assert result.issues[0].location == "audit/audit-log.jsonl:1"
    assert result.data == []


def test_a_blank_line_inside_the_log_is_still_reported_but_a_trailing_newline_is_not(tmp_path):
    # The framing change must not quietly start tolerating holes: only the terminator of the *last*
    # record is absorbed. A blank line anywhere else is a gap in an append-only history.
    log = audit.audit_log_path(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(
        canonical_json_bytes(_event(event_id="op-00000001"))
        + b"\n\n"
        + canonical_json_bytes(_event(event_id="op-00000002"))
        + b"\n"
    )

    result = audit.read_audit_log(tmp_path)
    assert not result.ok
    assert [issue.code for issue in result.issues] == ["audit-entry-unparseable"]
    # Numbered as `sed -n 2p` would number it, so the message points at the real line.
    assert result.issues[0].location == "audit/audit-log.jsonl:2"
    assert [event["event_id"] for event in result.data] == ["op-00000001", "op-00000002"]


def test_append_leaves_an_event_without_those_characters_byte_identical(tmp_path):
    # The escape is a targeted substitution, not a re-encode: every event that does not carry one of
    # the three characters keeps exactly the bytes `canonical_json_bytes` produced, so no existing
    # log's formatting changes and non-ASCII text is still written as itself.
    event = _event(actor="Zoë Ashbury-Guerin \U0001f600")
    audit.append_audit_event(tmp_path, event)

    assert audit.audit_log_path(tmp_path).read_bytes() == canonical_json_bytes(event) + b"\n"


def test_the_test_scaffolding_frames_the_log_exactly_as_the_reader_does(tmp_path):
    # `_workbench_fixtures.read_audit_log_lines` is what every test module inspecting the log by
    # hand goes through. If it kept the obvious `read_text(...).splitlines()` spelling it would
    # agree with the *broken* reader and keep asserting the buggy shape, so the two framings are
    # pinned equal on exactly the input that separates them.
    # Written through the scaffolding's *own* appender, which uses `ensure_ascii=False` and so puts
    # the characters in raw -- the one input on which `splitlines()` and `\n`-splitting differ, and
    # exactly what a log from an older workbench looks like.
    for index, character in enumerate(sorted(LINE_SEPARATOR_CHARACTERS.values()), start=1):
        _workbench_fixtures.append_audit_line(
            tmp_path, _event(event_id=f"op-0000000{index}", actor="A" + character + "B")
        )

    lines = _workbench_fixtures.read_audit_log_lines(tmp_path)
    result = audit.read_audit_log(tmp_path)
    assert result.ok, [issue.code for issue in result.issues]
    assert [json.loads(line) for line in lines] == result.data
    assert len(lines) == len(LINE_SEPARATOR_CHARACTERS)
