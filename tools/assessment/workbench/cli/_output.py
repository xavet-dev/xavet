"""Rendering of one :class:`~tools.assessment.workbench.errors.Result` for the `xavet` CLI.

Two output formats, **one source of truth**. Both :func:`render_json` and :func:`render_text` are
fed the same `result.to_json()` payload, and neither ever looks at the :class:`Result` object
itself. There is never a separate code path that could diverge from the JSON shape:

- `--format json` emits *exactly* the underlying result's JSON serialization -- no CLI-specific
  reshaping, no renamed keys, no dropped `data`, no flattened `issues`. M2Db's extension will call
  the same service functions directly and M2Dc's parity tests will compare the two; a CLI that
  reshaped the payload here would be comparing its own invention against the service layer rather
  than proving the two agree.
- `--format text` is a **strictly derived summary** of that same payload -- a short header plus one
  line per top-level `data` key and one line per issue. It can only ever say less than the JSON,
  never something different, because it has nothing else to read. A human-readable renderer that
  reached back into the service layer for "just one more field" would be the second, drifting
  description of a result this arrangement exists to prevent.

One exception, declared by the verb and not by its result: where the result **is** a document
(`session report`), :func:`render_document` prints that document instead of a summary of it. It reads
the same payload and adds nothing.

The text renderer deliberately summarises rather than pretty-prints: a `Result.data` here is
routinely a whole assessment plan or a reference-input payload, and dumping one to a terminal is
what `--format json` is for. Anything a script needs to *parse* it should take from the JSON.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional, Sequence

from tools.assessment.workbench.errors import Result

#: The two `--format` values, in the order `argparse` lists them; `TEXT_FORMAT` is the default.
TEXT_FORMAT = "text"
JSON_FORMAT = "json"
OUTPUT_FORMATS = (TEXT_FORMAT, JSON_FORMAT)

#: Longest string value reproduced verbatim on a text-format summary line before it is elided.
_MAX_TEXT_VALUE_CHARS = 120

#: Most `data` object keys named on a text-format summary line before the rest are elided.
_MAX_SUMMARISED_KEYS = 5


def render(result: Result, output_format: str) -> str:
    """Render `result` in `output_format`, returning the text to print (no trailing newline).

    `output_format` must be one of :data:`OUTPUT_FORMATS`; anything else is a programming error
    (`argparse`'s `choices` already rejects a bad value from the command line) and raises
    `ValueError`, which the CLI's top-level guard reports as exit code 3 rather than silently
    falling back to a format the caller did not ask for.
    """
    if output_format not in OUTPUT_FORMATS:
        raise ValueError(
            f"unknown output format {output_format!r}; expected one of {list(OUTPUT_FORMATS)}"
        )
    payload = result.to_json()
    if output_format == JSON_FORMAT:
        return render_json(payload)
    return render_text(payload)


def render_json(payload: Mapping[str, Any]) -> str:
    """Serialize `Result.to_json()`'s payload as indented, key-sorted JSON.

    Indented and sorted so a human can read a diff of two runs and a test can compare two
    invocations byte-for-byte; the *content* is the result's own serialization, untouched.
    """
    return json.dumps(payload, indent=2, sort_keys=True)


def render_text(payload: Mapping[str, Any]) -> str:
    """Summarise `Result.to_json()`'s payload for a terminal.

    One header line (`ok`/`failed`), then one indented line per top-level `data` key, then one
    indented line per issue. Every line is derived from `payload` alone -- see the module docstring.
    """
    lines = ["ok" if payload["ok"] else "failed"]
    lines.extend(_data_lines(payload.get("data")))
    lines.extend(_issue_line(issue) for issue in payload.get("issues", ()))
    return _encodable("\n".join(lines))


def render_document(result: Result, key: str) -> Optional[tuple[str, str]]:
    """The document `result` carries as `data[key]`, and its issue lines apart from it.

    `None` when there is no such document, as after a refusal: :func:`render` then says what
    happened.
    """
    payload = result.to_json()
    data = payload.get("data")
    document = data.get(key) if isinstance(data, Mapping) else None
    if not isinstance(document, str):
        return None
    issues = "\n".join(_issue_line(issue) for issue in payload.get("issues", ()))
    return document, _encodable(issues)


def _encodable(text: str) -> str:
    """`text` with each half of a surrogate pair spelled as its `\\uXXXX` escape.

    A document from outside can hold one, and a message quotes what it refuses. UTF-8 has no bytes
    for it, so printing it raises. JSON output needs no such step: its encoder writes the escape.
    """
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _data_lines(data: Any) -> list[str]:
    """The indented `data` summary lines: one per top-level key, or one for a non-object `data`."""
    if data is None:
        return []
    if isinstance(data, Mapping):
        return [f"  {key}: {_summarise(value)}" for key, value in data.items()]
    return [f"  {_summarise(data)}"]


#: How a line break is spelled when it reaches a `--format text` line. `\r` before `\n`, so the
#: substitution is injective and `\r\n` stays distinguishable from a bare `\n`.
_LINE_BREAK_ESCAPES = (("\\", "\\\\"), ("\r", "\\r"), ("\n", "\\n"))


def _one_line(text: str) -> str:
    """`text` with every line break spelled rather than emitted.

    `--format text` states one line per issue, and that is a contract about *the renderer*, not a
    hope about its inputs. An `Issue.location` is routinely a file name, and POSIX permits a line
    break in one -- so `xavet arxml read --file $'weird\\nname.arxml'` on a document the loader
    refuses used to print a single issue as two lines, the second of which parses as neither an issue
    nor a data line. Escaping here rather than at each producer is what keeps it one rule: every verb
    in the tree renders through this function, so none of them has to remember, and a location that
    is already a constrained key (`record.document_key`, a workspace-relative path) is unchanged by
    it. The backslash is escaped first, which is what makes the spelling reversible.
    """
    for character, escape in _LINE_BREAK_ESCAPES:
        text = text.replace(character, escape)
    return text


def _issue_line(issue: Mapping[str, Any]) -> str:
    """One issue rendered as `issue [<code>] <message> (at <location>)`, on exactly one line."""
    line = f"  issue [{issue['code']}] {_one_line(str(issue['message']))}"
    location = issue.get("location") or ""
    if location:
        line = f"{line} (at {_one_line(str(location))})"
    return line


def _summarise(value: Any) -> str:
    """A one-line summary of one JSON value: scalars verbatim, containers by shape.

    Containers are summarised rather than expanded because a workbench `Result.data` routinely
    holds a whole assessment plan; the full tree is what `--format json` is for.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        if len(value) > _MAX_TEXT_VALUE_CHARS:
            return value[: _MAX_TEXT_VALUE_CHARS - 3] + "..."
        return value
    if isinstance(value, Mapping):
        keys = list(value)
        shown = ", ".join(str(key) for key in keys[:_MAX_SUMMARISED_KEYS])
        if len(keys) > _MAX_SUMMARISED_KEYS:
            shown = f"{shown}, ..."
        return "{}" if not keys else "{" + shown + "}"
    if isinstance(value, Sequence):
        count = len(value)
        return f"[{count} item]" if count == 1 else f"[{count} items]"
    # Unreachable for a plain JSON tree; reported rather than hidden if one ever is not.
    return repr(value)
