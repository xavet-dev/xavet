"""The workspace audit trail: an append-only JSON-Lines log.

The roadmap's per-milestone requirement is that *all consequential assessor actions enter the audit
trail*, and M2Da's commit protocol turns that into a checkable invariant rather than a convention:
every mutating operation writes its five-field record into `workspace.yaml.last_operation` and then
appends the matching event here, and every subsequent commit **refuses to proceed** until it can see
that the current `last_operation` was in fact audited (`commit.py`, Task 5). This module is the only
writer and the only reader of that log.

Three design points the rest of M2Da leans on:

- **Append-only, in one place.** :func:`append_audit_event` opens the log for append and writes one
  line; nothing here rewrites, reorders, truncates or deletes. There is no "amend" path, because a
  corrected history is indistinguishable from a tampered one.
- **A faithful copy, never a reconstruction.** :func:`audit_event_for_operation` is a pure field
  rename (`operation_id` -> `event_id`, `operation_type` -> `event_type`) over an operation record
  that already exists; it captures no timestamp, mints no id, and consults no clock. That is what
  makes `repair_workspace`'s catch-up append after a crash carry the *original* operation's actor
  and instant rather than the repair's.
- **A read that reports rather than raises.** :func:`read_audit_log` returns a
  :class:`~tools.assessment.workbench.errors.Result`, because its caller is the commit
  precondition, which must distinguish "the log is readable and this operation is not in it"
  (repairable) from "the log itself cannot be read" (fail closed, and *do not* repair -- appending a
  catch-up entry against data one cannot read risks double-recording an operation that is already
  there). :func:`log_refusal_issue` is where that fail-closed refusal is worded once, and where "the
  file cannot be opened" and "one line is corrupt" keep their distinct codes instead of both being
  reported as an unreadable log.
  :func:`append_audit_event` raises
  :class:`~tools.assessment.workbench.errors.WorkbenchError` instead, like `storage.py`'s write
  helpers and for the same reason: it sits below the service boundary, and every public service
  function converts it at its own boundary.

Each line is the canonical-JSON serialization (`_canonical_json.canonical_json_bytes`: sorted keys,
compact separators) of one event, so an event's line is a deterministic function of its content --
the same property content addressing rests on, and the reason a hand-diffed log is stable across
machines. Reading is deliberately more permissive than writing: any valid JSON object per line is
parsed, then schema-validated, so a log written by a differently-formatting writer still reads.
Permissive about *formatting*, not about what JSON is -- a line is also checked against
`errors.json_tree_defect`, because `json.loads` accepts the bare `NaN`/`Infinity` tokens that no
strict reader does and no schema keyword rejects.

**Writer and reader agree on one framing, stated once here: a line ends at a `0x0a` byte, and
nothing else.** JSON Lines is the one place in the workbench where the *bytes between records*
carry meaning, so the two halves cannot each pick their own notion of "a line" -- and left to their
defaults they do not agree. `canonical_json_bytes` uses `ensure_ascii=False`, which escapes only
what is below `0x20`, so U+2028 (LINE SEPARATOR), U+2029 (PARAGRAPH SEPARATOR) and U+0085 (NEL) are
emitted **raw**; `str.splitlines` -- and `Path.read_text`'s universal-newline translation before it
-- treat all three as line terminators. One valid event then reads back as two fragments, neither
parseable, and a workspace whose `--actor` merely contained text pasted from a PDF is reported
`audit-log-corrupt` on its first command, with `commit`, `_inspect` and `repair_workspace` all
failing closed on a log that was never actually corrupt. Both halves are pinned:
:func:`append_audit_event` substitutes the JSON escape for those three characters before appending
(:data:`_LINE_SAFE_ESCAPES`), so a line stays a line for *any* consumer and not merely for this
reader; :func:`read_audit_log` reads bytes and splits on `0x0a` alone, so a log written by an older
version -- or by a foreign writer -- is framed the way JSON Lines defines it rather than the way
Unicode's line-breaking rules would. Neither half is sufficient alone: the reader is what makes
already-written logs readable, the writer is what keeps this log honest downstream.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.assessment import _filesystem
from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.workbench.errors import (
    Issue,
    Result,
    WorkbenchError,
    json_tree_defect,
    parse_json,
    validate_tree,
)

#: Where the append-only log lives inside a workspace, relative to its root. The test scaffolding
#: `tools/assessment/tests/_workbench_fixtures.py` declares the same constant (it had to write a
#: fully audited workspace before this module existed); `test_audit.py` asserts the two agree, so
#: they cannot drift.
AUDIT_LOG_RELATIVE_PATH = "audit/audit-log.jsonl"

#: The schema every event is validated against -- on write (before a single byte is appended) and
#: again on read (so an out-of-band edit surfaces as an issue instead of flowing into a caller).
AUDIT_EVENT_SCHEMA_NAME = "audit-event"

#: The operation-record field names that become audit-event field names. `occurred_at`, `actor` and
#: `detail` keep their names; only these two are renamed.
_OPERATION_TO_EVENT_KEYS = {"operation_id": "event_id", "operation_type": "event_type"}

#: `commit.OPERATION_FIELDS`, restated rather than imported: `commit` imports *this* module, so a
#: module-level import here would close an import cycle, and this tuple is consulted on every
#: event minted, where a deferred import per call would be the more expensive of the two
#: duplications. `test_audit.py` asserts the two agree, so they cannot drift.
_REQUIRED_OPERATION_KEYS = ("operation_id", "operation_type", "actor", "occurred_at", "detail")

#: The three characters that are line terminators to some readers and ordinary text to JSON, keyed
#: by the UTF-8 bytes `json.dumps(..., ensure_ascii=False)` emits for them and valued by the JSON
#: escape that means the same character to every reader. `canonical_json_bytes` escapes only what is
#: below `0x20`, so without this substitution U+2028, U+2029 and U+0085 land in the log **raw** --
#: and `str.splitlines`, the Unicode line-breaking rules it implements, and every line-oriented
#: consumer downstream of this file then cut one valid event into two unparseable fragments. The
#: escape is applied to the encoded bytes rather than by re-encoding with `ensure_ascii=True`, so an
#: event free of these three characters keeps exactly the bytes `canonical_json_bytes` produced and
#: no existing log's formatting changes.
_LINE_SAFE_ESCAPES = (
    ("\u2028".encode("utf-8"), b"\\u2028"),
    ("\u2029".encode("utf-8"), b"\\u2029"),
    ("\u0085".encode("utf-8"), b"\\u0085"),
)

#: The log *file* could not be read at all -- missing permissions, a bad encoding, a directory where
#: the log should be. Nothing about the trail's contents can be asserted.
LOG_UNREADABLE_CODE = "audit-log-unreadable"

#: The log file read fine but at least one *line* in it is not a valid audit event. A different
#: problem from :data:`LOG_UNREADABLE_CODE` with a different remedy, and kept distinct for exactly
#: that reason: collapsing the two told an assessor their log was unreadable when in fact every line
#: but one had parsed, and pointed them at no way out.
LOG_CORRUPT_CODE = "audit-log-corrupt"

#: The two codes under which every caller of :func:`read_audit_log` fails closed. `commit.py`'s
#: precondition and `workspace._inspect` both refuse on either, and `repair_workspace` treats both
#: as blocking -- see :func:`log_refusal_issue`.
LOG_REFUSAL_CODES = (LOG_UNREADABLE_CODE, LOG_CORRUPT_CODE)


def audit_log_path(root: Union[str, Path]) -> Path:
    """The absolute path of `root`'s audit log (which need not exist yet)."""
    return Path(root) / AUDIT_LOG_RELATIVE_PATH


def audit_event_for_operation(operation: Mapping[str, Any]) -> dict[str, Any]:
    """The audit event that records `operation` -- a pure field rename, no value ever regenerated.

    Both writers of an audit entry go through here: the commit protocol's normal
    append-immediately-after-the-manifest-replace, and `repair_workspace`'s catch-up append for an
    operation whose entry a crash lost. Because nothing is recomputed, the two produce identical
    bytes for the same operation, which is exactly what makes a recovered history
    indistinguishable from an uninterrupted one.

    Raises :class:`WorkbenchError` (`audit-event-invalid`) if `operation` is not a five-field
    operation record -- the same code an invalid event is rejected with, since that is what a
    malformed operation would have produced.
    """
    if not isinstance(operation, Mapping):
        raise WorkbenchError(
            code="audit-event-invalid",
            message=f"operation record must be a mapping, got {type(operation).__name__}",
            location=AUDIT_LOG_RELATIVE_PATH,
        )
    missing = [key for key in _REQUIRED_OPERATION_KEYS if key not in operation]
    if missing:
        raise WorkbenchError(
            code="audit-event-invalid",
            message=("operation record is missing required field(s): " + ", ".join(missing)),
            location=AUDIT_LOG_RELATIVE_PATH,
        )
    event = {_OPERATION_TO_EVENT_KEYS.get(key, key): operation[key] for key in operation}
    detail = event.get("detail")
    if isinstance(detail, Mapping):
        # Copied, so a later mutation of the operation's `detail` cannot retroactively change what
        # was (or is about to be) written to an append-only log.
        event["detail"] = dict(detail)
    return event


def append_audit_event(root: Union[str, Path], event: Mapping[str, Any]) -> None:
    """Append one schema-valid event to `root`'s audit log, creating `audit/` if needed.

    Validation happens **before** the file is opened, so a rejected event leaves the log untouched
    (not merely unchanged in content -- untouched, with no empty file created where none existed).
    Raises :class:`WorkbenchError` (`audit-event-invalid` for a malformed event,
    `audit-log-unwritable` for an I/O failure); it never returns a `Result`, because it sits below
    the service boundary -- see the module docstring.

    The write is a single `O_APPEND` write of one line, then an `fsync`: POSIX guarantees appends
    are atomic with respect to concurrent appenders, and the workspace lock (`lock.py`, Task 6)
    already serializes writers within one host, so the log cannot interleave partial lines.

    One line means one line for every reader, not just this module's: the canonical encoding is
    passed through :data:`_LINE_SAFE_ESCAPES` first, so the three characters JSON leaves raw but
    Unicode calls line terminators go in as `\\uXXXX` escapes (module docstring). The substitution
    is byte-for-byte identity for every event without them, so it changes no existing log's
    formatting and no already-written line's bytes.
    """
    # `validate_tree`, so an event too deeply nested for `jsonschema` to walk is refused here --
    # before the log file is opened -- rather than raising `RecursionError` out of
    # `commit_workspace_change`'s append, which happens *after* the commit point (`errors` module
    # docstring).
    validation = validate_tree(
        event, AUDIT_EVENT_SCHEMA_NAME, source_label=f"<audit event for {Path(root)}>"
    )
    if not validation.ok:
        raise WorkbenchError(
            code="audit-event-invalid",
            message="refusing to append an invalid audit event: " + validation.format_report(),
            location=AUDIT_LOG_RELATIVE_PATH,
        )

    line = canonical_json_bytes(event)
    for raw, escape in _LINE_SAFE_ESCAPES:
        # Safe as a flat byte substitution: JSON's structural characters are all ASCII and a UTF-8
        # multi-byte sequence never contains an ASCII byte, so these three sequences can only occur
        # *inside* a string literal, where `\uXXXX` denotes the identical character. A preceding
        # backslash is already doubled by the encoder, so the escape cannot be absorbed into one.
        line = line.replace(raw, escape)

    path = audit_log_path(root)
    try:
        # An append follows a link where every other write replaces it, and a repair appends what the
        # manifest says. So a log that leads out of the root would let whoever made the workspace
        # write a line of theirs into a file of the assessor's.
        path = _filesystem.resolve_inside(root, path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with _filesystem.open_regular(path, "ab") as handle:
            handle.write(line + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
    except (OSError, _filesystem.PathEscape) as exc:
        raise WorkbenchError(
            code="audit-log-unwritable",
            message=f"cannot append to the audit log at {path}: {exc}",
            location=AUDIT_LOG_RELATIVE_PATH,
        ) from exc


def _append_missing_entries(
    root: Path, operations: Sequence[Mapping[str, Any]]
) -> tuple[list[str], Optional[Issue]]:
    """Append the audit entry of each operation, in order, up to the first that cannot be written.

    The catch-up of both repairs, `repair_workspace` and `repair_session`. Returns the ids whose
    entry was written, and the issue that stopped it, if any.
    """
    recovered: list[str] = []
    for operation in operations:
        try:
            append_audit_event(root, audit_event_for_operation(operation))
        except WorkbenchError as exc:
            return recovered, exc.issue
        recovered.append(operation["operation_id"])
    return recovered, None


def log_refusal_issue(root: Union[str, Path], log: Result, *, consequence: str) -> Issue:
    """The single issue a caller fails closed under when :func:`read_audit_log` did not come back ok.

    Both callers -- `commit._precondition_issues` and `workspace._inspect` -- fail closed on an
    audit log they could not read cleanly: a trail whose contents cannot be asserted cannot be shown
    to be missing an entry, and a catch-up append against it risks double-recording an operation
    that is already there.

    What they must **not** do is give the same diagnosis to two different problems. A log file that
    cannot be opened is :data:`LOG_UNREADABLE_CODE`; a log that opened and parsed line by line but
    carries a corrupt line is :data:`LOG_CORRUPT_CODE`, and its message names the log path and the
    only remedy there is, because the workbench itself offers none: the log is append-only, nothing
    here rewrites or truncates it, and `repair_workspace` fails closed on it too. Saying so is the
    difference between a workspace an assessor can get out of and one that merely looks bricked.

    `consequence` is the caller's own one-clause statement of what is being refused, so the message
    reads as one sentence from wherever it surfaced.
    """
    detail = "; ".join(f"{issue.code}: {issue.message}" for issue in log.issues)
    path = audit_log_path(root)
    if any(issue.code == LOG_UNREADABLE_CODE for issue in log.issues):
        return Issue(
            code=LOG_UNREADABLE_CODE,
            message=(
                f"{consequence}: the audit log at {path} cannot be read at all, so whether this "
                f"workspace's operations were audited is unknowable ({detail})"
            ),
            location=AUDIT_LOG_RELATIVE_PATH,
        )
    return Issue(
        code=LOG_CORRUPT_CODE,
        message=(
            f"{consequence}: the audit log at {path} was read but carries corrupt line(s), so its "
            f"history cannot be trusted to be complete ({detail}). The log is append-only and "
            "nothing in the workbench rewrites, reorders or truncates it -- including "
            "a repair, which fails closed here for the same reason -- so the named line(s) "
            "must be corrected out of band, against a copy of the workspace, before any further "
            "operation on it is accepted."
        ),
        location=AUDIT_LOG_RELATIVE_PATH,
    )


def _framed_lines(text: str) -> list[str]:
    """`text` cut into JSON-Lines records: a line ends at `\\n`, and at nothing else.

    Not `str.splitlines`, which is the other half of the framing bug this module's docstring
    describes: it also breaks on U+2028, U+2029, U+0085, `\\r`, `\\v`, `\\f`, U+001C-U+001E and
    U+2028's relatives, none of which terminate a record in JSON Lines and all of which are ordinary
    characters inside a JSON string. Splitting on `\\n` alone is what makes one written event read
    back as one event.

    The one trailing empty field a file ending in `\\n` produces is dropped -- that newline is the
    last record's terminator, not the start of a blank record. An empty field anywhere *else* is
    kept and reported as an unparseable line, exactly as before: a blank line in the middle of an
    append-only log is a hole in it, not whitespace. Line numbers therefore match a `sed -n Np` on
    the same file.
    """
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _unreadable_log(path: Path, reason: Exception) -> Result:
    return Result.failure(
        Issue(
            code=LOG_UNREADABLE_CODE,
            message=f"cannot read the audit log at {path}: {reason}",
            location=AUDIT_LOG_RELATIVE_PATH,
        ),
        data=[],
    )


def read_audit_log(root: Union[str, Path]) -> Result:
    """Read `root`'s audit log in file (append) order and return it as a :class:`Result`.

    `data` is the list of events that are both parseable and schema-valid, in the order they were
    appended -- an untrusted line is *never* returned as if it were a record, so a caller matching
    on `event_id`s can trust every id it sees. A missing log is not an error: an operation whose
    entry is absent is reported by the commit precondition as an unaudited operation, which is a
    much more specific diagnosis than "no log".

    Issues carry one code per failure mode, kept distinct on purpose:
    `audit-log-unreadable` for the file itself (one that a link leads out of the root to is not read
    either), `audit-entry-unparseable` for a line that is not
    JSON, `audit-entry-invalid` for a line that parses but is not an audit event. Callers that must
    fail closed check `Result.ok` and report through :func:`log_refusal_issue`, which preserves that
    distinction rather than collapsing it.
    """
    path = audit_log_path(root)
    try:
        path = _filesystem.resolve_inside(root, path)
        if not _filesystem.exists(path):
            return Result.success([])
    except (OSError, _filesystem.PathEscape) as exc:
        return _unreadable_log(path, exc)

    # `read_bytes` plus an explicit decode, never `read_text`: `read_text` opens in universal-newline
    # mode, which rewrites a CR or CRLF inside the file before this function ever sees it. The
    # decode's own failure keeps reporting the whole *file* as unreadable, as it always has -- a log
    # that is not UTF-8 is not a log with one bad line in it.
    try:
        text = _filesystem.read_bytes(path).decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _unreadable_log(path, exc)

    events: list[dict[str, Any]] = []
    issues: list[Issue] = []
    for number, line in enumerate(_framed_lines(text), start=1):
        location = f"{AUDIT_LOG_RELATIVE_PATH}:{number}"
        try:
            event = parse_json(line)
        # `RecursionError`, not a `ValueError`, is what a line nested past `MAX_NESTING_DEPTH`
        # raises; from here it is an unparseable entry like any other, and catching
        # it keeps this reader returning a `Result` for every audit log an untrusted workspace can
        # hold (`storage.read_content_addressed_object` catches it for the same reason).
        except (ValueError, RecursionError) as exc:
            issues.append(
                Issue(
                    code="audit-entry-unparseable",
                    message=f"audit log line {number} is not parseable JSON: {exc}",
                    location=location,
                )
            )
            continue
        # Parseable still is not *plain JSON*: `parse_json` accepts the bare tokens
        # `NaN`/`Infinity` (which are not JSON, and which no schema keyword rejects -- they are
        # numbers to `jsonschema`), so a hand-edited log line can put a value in `data` that
        # re-serializes to something a strict reader on the far side of M2Db's stdio protocol
        # refuses. `data` is documented as never carrying an untrusted line as if it were a record;
        # this keeps that true for the line's *values* and not just its shape. (Non-string keys
        # cannot arrive this way -- `parse_json` only ever produces string keys -- so this is the
        # `NaN`/`Infinity` half of the same check `_load_layout` and `content_digest` apply.)
        #
        # It runs **before** the schema validation below, not after it: `jsonschema` walks the
        # instance recursively, so for a line it cannot reach the bottom of, a guard placed after
        # the validator never runs at all. This one is iterative and returns cleanly at any depth
        # (`errors` module docstring), so putting it first is what makes the refusal reachable for
        # exactly the lines it exists to catch.
        defect = json_tree_defect(event)
        if defect is not None:
            issues.append(
                Issue(
                    code="audit-entry-invalid",
                    message=(
                        f"audit log line {number} is not a plain JSON tree and cannot be "
                        f"reported or transported: {defect}"
                    ),
                    location=location,
                )
            )
            continue
        # The guard above answers "can JSON *represent* this line?", not "can a recursive validator
        # *reach* the bottom of it?" -- a line of plain nested objects that `parse_json` accepted
        # can still exhaust the stack inside `iter_errors`. `validate_tree` owns that translation for
        # the whole workbench (`errors` module docstring), so such a line is an invalid entry like
        # any other, never an exception leaving a reader of untrusted content.
        validation = validate_tree(event, AUDIT_EVENT_SCHEMA_NAME, source_label=location)
        if not validation.ok:
            issues.append(
                Issue(
                    code="audit-entry-invalid",
                    message=(
                        f"audit log line {number} is not a valid audit event: "
                        + validation.format_report()
                    ),
                    location=location,
                )
            )
            continue
        events.append(event)

    return Result(data=events, issues=tuple(issues))
