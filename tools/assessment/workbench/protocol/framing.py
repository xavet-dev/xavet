"""The NDJSON framing codec -- the byte contract, server side.

This module is the whole of framing rules 1-3 and 6-10 of `docs/assessor-workbench-protocol.md` in
executable form: one UTF-8 JSON object per line, LF-terminated, read as a stream and written
compactly. Rules 5 and 11 -- flushing and single ownership of the output stream -- belong to
:class:`FrameWriter` below, because they are properties of *who holds the stream* rather than of how
a frame is spelled. Rule 4, stdout purity, is the server loop's (task 7): `FrameWriter` guarantees
that nothing reaches the stream through *it* except whole frames, which is the half of the rule a
codec can enforce; keeping every other component away from that stream is the process's business.

Three decisions here are worth the words, because each is a place where the obvious implementation is
wrong in a way that only shows up against a real peer:

**Reading is streaming up to LF, and one `read()` is not one message.** The reader accumulates bytes
and cuts frames at LF, so a frame split across many reads and many frames arriving in one read are
the same code path. It reads through `read1()` where the stream offers one: `BufferedReader.read(n)`
blocks until it has *n* bytes or EOF, which on a pipe means a client that sends one request and waits
for its response would deadlock against a server waiting for 64 KiB that will never come. `read1()`
returns whatever one underlying read produced. A raw, unbuffered stream has no `read1()` and needs
none -- its `read(n)` is already at most one syscall.

**The size cap is checked against the raw line before any decoding.** A hostile or runaway line is
rejected as `frame-too-large` without ever being handed to the UTF-8 decoder or the JSON parser, and
the reader then **resynchronizes by discarding bytes up to and including the next LF**. The bytes are
dropped as they arrive rather than buffered until the terminator, so an unterminated 4 GiB line costs
this process nothing but the time to scan it. That is also why the cap is enforced in two places: a
line already complete in the buffer is measured whole, while one still growing is measured as it
grows, and only the second can protect memory. The same cap is enforced on the **write** side by
`encode_frame`: framing rule 10 is symmetric even though the document states it from the reader's
side, and a frame emitted above the cap is one a conformant peer must discard -- leaving the request
it answered unanswered forever.

**An unterminated tail at EOF is not a rejected frame.** Until an LF arrives the reader has no
message at all; if EOF comes first the bytes are discarded with **nothing emitted** and the fact
logged to stderr (framing rule 9). Filing that under "invalid frame" would demand both a specific
error *and* no response for the same input -- see `docs/assessor-workbench-protocol.md` section 1.1,
and the separate `fixtures/framing/eof-tail/` fixture category both languages load.

`read_frames` therefore yields a :class:`FrameOutcome` rather than raising: a bad frame is answered
and the session continues, so an exception -- which would end the generator -- cannot express it. The
outcome carries exactly one of `payload`/`error`, mirroring the response envelope's exactly-one-of
`result`/`error`. `encode_frame` *does* raise, because the writer side has no peer to answer: a frame
this server cannot serialize is a defect in this server, caught before a single byte reaches stdout.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Iterator, Optional, TextIO, cast

from tools.assessment.workbench.errors import json_tree_defect, parse_json, refuse_deep_tree

#: The canonical frame terminator (framing rule 2). A writer emits exactly this and never a
#: preceding CR; a reader tolerates one, which is what `_decode_line` strips.
LINE_TERMINATOR = b"\n"

#: The CR a tolerant reader accepts immediately before the terminator.
CARRIAGE_RETURN = b"\r"

#: UTF-8 encoding of U+FEFF. A leading BOM is an invalid frame (framing rule 7) and is detected
#: explicitly rather than left to the JSON parser: "Expecting value: line 1 column 1" is a true but
#: useless answer to "why was my frame rejected?", and the client that emitted it needs to be told
#: which of its layers added the mark.
UTF8_BOM = b"\xef\xbb\xbf"

#: The frame-size cap of framing rule 10, applied to the raw line **excluding** its terminating LF.
#: A line of exactly this many bytes is accepted; one byte more is `frame-too-large`.
MAX_FRAME_BYTES = 16 * 1024 * 1024

#: How much the reader asks for per read. A ceiling on one read, never a promise about message
#: boundaries: see this module's docstring on `read1()`.
READ_CHUNK_BYTES = 65536

#: The two transport error codes framing can produce, spelled exactly as
#: `protocol-error.schema.json` enumerates them.
FRAME_INVALID = "frame-invalid"
FRAME_TOO_LARGE = "frame-too-large"

#: The specific reasons a frame is refused. These are finer-grained than the two wire codes above on
#: purpose: the code is what the client is told, the reason is what the *fixtures* are named after
#: (`fixtures/framing/reject/<reason>--<variant>.bin`), so both language implementations can be held
#: to the same classification rather than merely to "something failed". A single `frame-invalid`
#: covering seven distinct defects would let two implementations disagree about which input is which
#: while both passing their own suites.
REASON_EMPTY_LINE = "empty-line"
REASON_BYTE_ORDER_MARK = "byte-order-mark"
REASON_INVALID_UTF8 = "invalid-utf8"
REASON_MALFORMED_JSON = "malformed-json"
REASON_NOT_AN_OBJECT = "not-an-object"
REASON_NON_FINITE_NUMBER = "non-finite-number"
REASON_FRAME_TOO_LARGE = "frame-too-large"

#: Encode-side only, and therefore never seen on the wire: the payload this server was asked to send
#: is not a plain JSON tree. Reported with `json_tree_defect`'s message, which names the offending
#: path.
REASON_NOT_A_JSON_TREE = "not-a-json-tree"

#: Which wire code each reason is reported under. Every reason maps to `frame-invalid` except the
#: size cap, which has its own code because a client can act on it -- send less -- where the others
#: only tell it its serializer is broken. Public because it *is* the classification: a reason absent
#: from it has no wire code, and the code set is closed within a major version.
WIRE_CODES_BY_REASON = {
    REASON_EMPTY_LINE: FRAME_INVALID,
    REASON_BYTE_ORDER_MARK: FRAME_INVALID,
    REASON_INVALID_UTF8: FRAME_INVALID,
    REASON_MALFORMED_JSON: FRAME_INVALID,
    REASON_NOT_AN_OBJECT: FRAME_INVALID,
    REASON_NON_FINITE_NUMBER: FRAME_INVALID,
    REASON_NOT_A_JSON_TREE: FRAME_INVALID,
    REASON_FRAME_TOO_LARGE: FRAME_TOO_LARGE,
}


class FrameError(Exception):
    """A frame that is not a frame, classified.

    `code` is what goes on the wire (`frame-invalid` or `frame-too-large`); `reason` is the specific
    defect, and `detail` the human-readable explanation. `detail` never embeds the offending bytes --
    a frame is untrusted input of unbounded size, and echoing it back would put arbitrary content
    into a diagnostic that ends up in logs.
    """

    def __init__(self, reason: str, detail: str) -> None:
        # A reason absent from the table is a programming error in *this* module, not a bad frame:
        # fail immediately rather than inventing a code for it.
        code = WIRE_CODES_BY_REASON[reason]
        super().__init__(f"{code} ({reason}): {detail}")
        self.code = code
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class FrameOutcome:
    """One decoded frame, or one refusal -- exactly one of `payload`/`error`, never both and never
    neither.

    The shape mirrors the response envelope on purpose: a reader that must keep serving after a bad
    frame cannot report it by raising, and a bare `Optional[dict]` would make "no frame" and "an
    empty frame" the same value.
    """

    payload: Optional[dict[str, Any]]
    error: Optional[FrameError]

    def __post_init__(self) -> None:
        if (self.payload is None) == (self.error is None):
            raise ValueError("a FrameOutcome carries exactly one of payload/error")


def _failed(reason: str, detail: str) -> FrameOutcome:
    return FrameOutcome(payload=None, error=FrameError(reason, detail))


class _NonFiniteConstant(ValueError):
    """Raised out of `json.loads`'s `parse_constant` hook. A `ValueError` subclass so that a caller
    catching malformed JSON generically still catches it -- `_decode_line` catches it first, to
    classify it apart."""


def _reject_non_finite(constant: str) -> Any:
    """`json.loads` accepts the bare tokens `NaN`, `Infinity` and `-Infinity` by default. They are
    not JSON (RFC 8259 has no literal for them), framing rule 8 forbids them in both directions, and
    a strict parser on the other side of this wire rejects them outright -- so a Python-to-Python
    round trip that quietly accepted them would prove nothing about the contract."""
    raise _NonFiniteConstant(constant)


#: What `_plain_containers` pulls from an exhausted iterator. A dedicated sentinel rather than
#: `None`, which is a value a container may legitimately hold.
_EXHAUSTED = object()


def _plain_containers(payload: dict[str, Any]) -> dict[str, Any]:
    """Copy every container in `payload` into an exact `dict`/`list`, reading each **exactly once**.

    This is what makes "the bytes emitted are a serialization of the tree that was validated" true
    rather than merely likely. `json_tree_defect` walks the payload and `json.dumps` then walks it
    again, and nothing obliges two reads of the same object to agree: a `dict` subclass whose
    `items()` answers differently the second time, or a `list` subclass with its own `__iter__`,
    validates as one payload and serializes as another -- silently, since both readings are
    perfectly good JSON. Reading each container once and handing the *copy* to both makes the
    equality structural, exactly as `jsonTreeSnapshot` does on the TypeScript side, and it holds for
    mechanisms nobody has enumerated.

    **Containers only, and deliberately.** A leaf is passed through untouched, because in CPython a
    leaf cannot lie: `json.dumps` encodes an `int`/`float`/`str` subclass through the concrete
    type's own `repr`/data, never through an override, so no second read of a scalar can differ from
    the first. Passing leaves through is also what keeps every refusal exactly as it was -- a
    `Mapping` that is not a `dict`, `bytes`, a `Path`, a non-string key, a lone surrogate all reach
    `json_tree_defect` and `json.dumps` as themselves, under the same paths and the same messages.
    Only `dict`, `list` and `tuple` are copied, which is exactly the set `json_tree_defect` treats as
    a JSON container *and* `json.dumps` serializes.

    A container already copied is reused rather than copied again, keyed by `id`, with the original
    held alive alongside its copy so the key stays sound. That is what preserves a **cycle**: the
    copy closes on itself at the same position, so `json_tree_defect` reports it at the same path
    instead of walking forever. A shared but acyclic subtree is shared in the copy too, which costs
    one dict lookup and avoids copying a wide DAG once per reference.

    Iterative for the reason every other walk in this codebase is: recursion here would turn a
    deeply nested tree into a `RecursionError` raised *before* the encoder that is supposed to
    classify it.

    The cost is one extra walk and one allocation per container on a path that already walked every
    node twice -- measured at 168 ms to 243 ms for a 757 KB frame of 2,000 nested entries, on a
    server that answers one request at a time and whose largest real payload is a fraction of that.
    Skipping the copy for a container of exactly `dict`/`list` type (whose reads cannot lie) would
    keep the walk, which is most of that time, in exchange for a special case in the one function
    whose whole value is having none.
    """
    copies: dict[int, tuple[Any, Any]] = {}

    def copy_of(node: Any) -> tuple[Any, Any]:
        """The copy of `node` and the children still to be filled into it, or `(node, None)` for
        anything that is not a container this encoder rewrites."""
        known = copies.get(id(node))
        if known is not None:
            return known[1], None
        if isinstance(node, dict):
            copy: Any = {}
            copies[id(node)] = (node, copy)
            return copy, iter(node.items())
        if isinstance(node, (list, tuple)):
            copy = []
            copies[id(node)] = (node, copy)
            return copy, iter(node)
        return node, None

    root, children = copy_of(payload)
    pending: list[tuple[Any, Any]] = [] if children is None else [(root, children)]

    while pending:
        copy, children = pending[-1]
        entry = next(children, _EXHAUSTED)
        if entry is _EXHAUSTED:
            pending.pop()
            continue
        if isinstance(copy, list):
            child, grandchildren = copy_of(entry)
            copy.append(child)
        else:
            label, item = cast(Any, entry)
            child, grandchildren = copy_of(item)
            copy[label] = child
        if grandchildren is not None:
            pending.append((child, grandchildren))

    return root


def encode_frame(payload: dict[str, Any]) -> bytes:
    """Serialize `payload` as one frame: compact UTF-8 JSON plus a single trailing LF.

    Compact separators and `ensure_ascii=False` are both parts of the contract rather than taste.
    Compactness is framing rule 3 -- a pretty-printed object spans lines and is therefore not a
    frame at all. `ensure_ascii=False` is what makes the encoding identical to the TypeScript side's
    `JSON.stringify` **for every payload the v1 contract can carry**, so a fixture's bytes round-trip
    byte-for-byte in both languages; escaping non-ASCII would be equally valid JSON and would
    silently end that property.

    The qualifier is exact and not modesty. The two languages spell *numbers* differently -- Python
    writes `1.0`, `1e+16` and `-0.0` where JavaScript writes `1`, `10000000000000000` and `0`. No
    *protocol-defined* field is a number: every field the envelope, the error object, the handshake
    result and the `ok`/`issues` half of a service result declare is a string, a boolean, an object
    or an array of those, no committed fixture holds a number outside a `data` payload, and the
    TypeScript client only ever encodes string params. Byte identity for the committed fixtures is
    therefore a property of this contract's payloads, not of the two serializers, and a v2 that
    declared a numeric field would have to say which spelling is canonical.

    What that argument does **not** cover is `data`, which is the service's own tree carried
    verbatim and can hold any JSON number a workspace holds -- and this encoder emits an
    arbitrarily large integer exactly, digit for digit, where the TypeScript client reads it back
    into a double. The divergence is on the *decode* side, so nothing here can prevent it;
    `docs/assessor-workbench-protocol.md` section 1.2 states it, names the two reachable paths, and
    names what v2 owes it.

    Key order is the caller's, not sorted: the contract's envelope reads `protocol`, `id`, `method`,
    `params`, and re-ordering it would make every committed fixture's bytes unreproducible.

    Raises :class:`FrameError` for a payload that is not a JSON object or not a plain JSON tree --
    `NaN`, `Infinity`, non-string keys, cycles, `bytes`, `Path`. Checked with the workbench's own
    `json_tree_defect` rather than by attempting `json.dumps`, because `json.dumps` accepts the first
    two by default and stringifies the third: a "does it serialize?" test passes on exactly the
    payloads this rejects.

    What is checked and what is serialized are the **same tree**, not two reads of the caller's
    object: `_plain_containers` copies every container once up front, and the guard and the encoder
    then both walk the copy. Without that, a `dict`/`list` subclass whose `items()`/`__iter__`
    answers differently the second time validates as one payload and goes out as another, with both
    readings perfectly good JSON and nothing to notice -- the same defect the TypeScript encoder
    closed with `jsonTreeSnapshot`, reached there through getters, an inherited `toJSON` or a Proxy
    and here only through a subclass. Unreachable through v1's five read-only methods for the reason
    the `Mapping` case below is, and closed for the same reason: "the bytes are a serialization of
    exactly the tree that was validated" is either an invariant or it is a hope.

    A string holding an **unpaired surrogate** is refused for the same reason and under the same
    reason code, but it is caught one step later, at the encode: `json_tree_defect` checks types, and
    a lone surrogate is a perfectly ordinary `str` that `json.dumps` is happy to emit -- it is UTF-8
    that has no encoding for it. Classifying that here is what keeps it a *frame* fault rather than a
    `UnicodeEncodeError` escaping the writer: the ids and strings this server echoes come from the
    peer (`"\\udcff"` is a legal JSON escape, and a filename decoded with `surrogateescape` is
    another source), so an unclassified failure here would let a conformant request kill the process
    with the answer it was owed unwritten.

    Every other way `json.dumps` can fail is converted here too, and that is the point rather than
    belt-and-braces: `server._write_answer` answers an unserializable response with `internal-error`
    by catching :class:`FrameError`, so "everything this function refuses is a `FrameError`" has to
    be an invariant and not a description of the cases anyone happened to think of. Two escapes
    survived `json_tree_defect` until this guard existed. A `RecursionError` for a deeply nested
    tree -- the write-side twin of the one `_decode_line` catches: `refuse_deep_tree` raises it past
    `errors.MAX_NESTING_DEPTH`, on every Python version alike. And a
    `TypeError` for a `Mapping` that is not a `dict` (`MappingProxyType`, a custom mapping):
    `json_tree_defect` accepts any `Mapping`, `json.dumps` serializes only `dict`. Neither is
    reachable through v1's five read-only methods -- every `Result.data` there is parsed by
    `parse_json`/`yaml.safe_load` into plain `dict`s, and PyYAML gives up on a manifest well before
    this encoder would -- but both would become reachable the first time a service returns a tree it
    *built* rather than parsed, and either one escaping costs the session, not just the frame.

    Also raises :class:`FrameError` -- `frame-too-large` -- for a frame that exceeds the cap of
    framing rule 10. The rule is symmetric even though the document states it from the reader's side:
    a conformant peer *refuses* an oversized line, so a frame this side emits above the cap is a
    frame the other side is contractually obliged to throw away. Enforcing it only on read would let
    this process write a frame it would itself refuse -- and the request it answered would then never
    be answered at all, because the response carrying the news is the frame that was dropped. The cap
    is measured on the raw line, terminator excluded, exactly as the reader measures it.
    """
    if not isinstance(payload, dict):
        raise FrameError(
            REASON_NOT_AN_OBJECT,
            f"a frame is a JSON object, not {type(payload).__name__}",
        )

    try:
        tree = _plain_containers(payload)
    except (TypeError, ValueError) as exc:
        # Only a container that lies can get here: a `dict` subclass whose `items()` yields a key no
        # `dict` can hold, or something other than a pair. `json_tree_defect` would have named the
        # first a non-string key, but it never sees it -- the copy is what it walks. Classified
        # rather than left to escape, because "everything this function refuses is a `FrameError`"
        # is an invariant `_write_answer` depends on; the same two exception types the encoder guard
        # below converts, for the same reason.
        raise FrameError(
            REASON_NOT_A_JSON_TREE,
            f"a frame is a plain JSON tree; this payload's containers do not read as one: {exc}",
        ) from exc

    defect = json_tree_defect(tree)
    if defect is not None:
        raise FrameError(REASON_NOT_A_JSON_TREE, defect)

    try:
        refuse_deep_tree(tree)
        text = json.dumps(tree, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except RecursionError as exc:
        # Reported without quoting the exception, exactly as `_decode_line` does for the reading
        # side: the caller's business is that the frame was refused, not how deep this writer goes.
        raise FrameError(
            REASON_NOT_A_JSON_TREE,
            "a frame is a JSON tree this writer can serialize; this payload nests deeper than the "
            "encoder can reach the bottom of",
        ) from exc
    except (TypeError, ValueError) as exc:
        # What `json_tree_defect` screens for and what `json.dumps` refuses are two overlapping
        # sets, not one: the guard admits any `Mapping` while the encoder serializes only `dict`,
        # so a `MappingProxyType` or a custom mapping passes the first and raises `TypeError` in the
        # second. `ValueError` joins it for symmetry with the workbench's other encoder boundaries
        # (`storage.content_digest`, `commit._operation_issues`) rather than because a screened tree
        # is known to reach it. Neither message embeds payload content -- `json.dumps` names a type,
        # not a value.
        raise FrameError(
            REASON_NOT_A_JSON_TREE,
            f"a frame is a plain JSON tree; this writer's encoder refused it: {exc}",
        ) from exc

    try:
        line = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        # The position is the one in the *serialized* text, and the offending character is named by
        # its code point rather than reproduced: `detail` reaches the client and the log, and a frame
        # is untrusted input.
        raise FrameError(
            REASON_NOT_A_JSON_TREE,
            f"a frame is UTF-8 bytes; this payload holds U+{ord(exc.object[exc.start]):04X} at "
            f"position {exc.start} of its serialization, which has no UTF-8 encoding",
        ) from exc
    if len(line) > MAX_FRAME_BYTES:
        raise FrameError(
            REASON_FRAME_TOO_LARGE,
            f"a frame is at most {MAX_FRAME_BYTES} bytes; this one encodes to {len(line)}",
        )
    return line + LINE_TERMINATOR


def _decode_line(line: bytes) -> FrameOutcome:
    """Classify one complete raw line -- everything between two LFs, the terminator excluded.

    The order of the checks is the order of the contract's own list, and it is deliberate: each
    check names a defect the *next* one would report less usefully. A BOM would otherwise surface as
    "expecting value at column 1", invalid UTF-8 as a decode failure with no frame context, and a
    `NaN` as a perfectly successful parse.

    `RecursionError` is caught beside `ValueError` because `parse_json` raises it -- a
    `RuntimeError`, *not* a `ValueError` -- for a line nested past `errors.MAX_NESTING_DEPTH`. A 40
    kB line of `[` is well inside framing rule 10's 16 MiB, so it is a frame this reader is obliged
    to *answer*; left uncaught it unwound `read_frames`, `serve` and `main` into exit 3, with no
    error frame for that line and no service for any frame after it. RFC 8259 §9 allows a parser its
    own depth limit, so refusing the line is conformant -- killing the session over it is not. It is
    `malformed-json` because that is what "this reader could not parse it" means; see the note under
    framing rule 8 for the one place the two reference implementations consequently differ, and why
    it changes nothing a client can act on.
    """
    if line.endswith(CARRIAGE_RETURN):
        # Framing rule 2: a reader may tolerate a CR before the LF. Exactly one is stripped -- a
        # second is content, and content is the JSON parser's business.
        line = line[:-1]

    if not line:
        return _failed(REASON_EMPTY_LINE, "a frame is a JSON object; this line has no bytes")

    if line.startswith(UTF8_BOM):
        return _failed(
            REASON_BYTE_ORDER_MARK,
            "a frame must not begin with a byte-order mark; the encoding is UTF-8 by contract",
        )

    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        return _failed(REASON_INVALID_UTF8, f"a frame must be valid UTF-8: {exc}")

    try:
        payload = parse_json(text, parse_constant=_reject_non_finite)
    except _NonFiniteConstant as exc:
        return _failed(
            REASON_NON_FINITE_NUMBER,
            f"{exc.args[0]} is not a JSON number and is forbidden in both directions",
        )
    except RecursionError:
        # Reported without quoting the exception: the peer's business is that the frame was
        # refused, not how deep this reader goes.
        return _failed(
            REASON_MALFORMED_JSON,
            "a frame must be one JSON value: nesting too deep for this reader to parse",
        )
    except ValueError as exc:
        return _failed(REASON_MALFORMED_JSON, f"a frame must be one JSON value: {exc}")

    if not isinstance(payload, dict):
        # `null`, `true`, a number, a string and an array all land here. `payload is None` would
        # miss four of the five, and a falsy test would miss all of them.
        return _failed(
            REASON_NOT_AN_OBJECT,
            f"a frame is a JSON object, not {type(payload).__name__}",
        )

    return FrameOutcome(payload=payload, error=None)


def _too_large(size: int) -> FrameOutcome:
    return _failed(
        REASON_FRAME_TOO_LARGE,
        f"a frame is at most {MAX_FRAME_BYTES} bytes; this line reached {size}",
    )


def _chunk_reader(stream: BinaryIO) -> Callable[[int], bytes]:
    """`stream.read1` where the stream has it, `stream.read` otherwise -- see this module's
    docstring. Resolved once, so the choice costs nothing per chunk.

    The reader treats any falsy result as EOF, which is exact for the **blocking** stream v1 always
    uses (`sys.stdin.buffer`): there, `b""` means end of input and nothing else. A *non-blocking*
    stream returns `None` for "nothing available yet", and this loop would read that as a clean EOF
    and stop. v1 injects no such stream -- the process reads a real pipe, and the tests inject
    `BytesIO` -- so the distinction is recorded here rather than handled: a future server that takes
    its bytes from an event loop must not reuse this loop unchanged.
    """
    read1 = getattr(stream, "read1", None)
    return read1 if callable(read1) else stream.read


def read_frames(stream: BinaryIO, *, log: Optional[TextIO] = None) -> Iterator[FrameOutcome]:
    """Yield one :class:`FrameOutcome` per line read from `stream`, until EOF.

    Never raises for anything the peer can do: a bad line is yielded as a refusal and reading
    continues with the next one, which is what "the server answers, resynchronizes, and keeps
    serving" means in `docs/assessor-workbench-protocol.md` section 6.

    `log` receives the one event that is deliberately *not* a frame and *not* an error: bytes
    accumulated at EOF with no terminating LF, discarded per framing rule 9. It defaults to
    `sys.stderr`, resolved at call time rather than as a default argument so a caller that replaced
    `sys.stderr` -- the server does, to keep stdout pure -- is honoured.
    """
    log = sys.stderr if log is None else log
    read = _chunk_reader(stream)

    buffer = bytearray()
    searched = 0
    #: True between "this line has already exceeded the cap" and the LF that ends it. While set,
    #: every byte is discarded on arrival: the line has already been answered, and buffering the
    #: rest of it would be the memory exhaustion the cap exists to prevent.
    discarding = False

    while True:
        chunk = read(READ_CHUNK_BYTES)
        if not chunk:
            break
        buffer += chunk

        while True:
            index = buffer.find(LINE_TERMINATOR, searched)
            if index < 0:
                searched = len(buffer)
                if not discarding and searched > MAX_FRAME_BYTES:
                    yield _too_large(searched)
                    discarding = True
                if discarding:
                    del buffer[:]
                    searched = 0
                break

            line = bytes(buffer[:index])
            del buffer[: index + 1]
            searched = 0

            if discarding:
                # The LF that ends the oversized line: it was answered when the cap was crossed, so
                # resynchronization is complete and nothing is emitted for the remainder.
                discarding = False
                continue

            if len(line) > MAX_FRAME_BYTES:
                yield _too_large(len(line))
                continue

            yield _decode_line(line)

    if discarding:
        log.write("discarded the unterminated tail of an oversized frame at end of input\n")
    elif buffer:
        log.write(
            f"discarded {len(buffer)} byte(s) at end of input: "
            f"an unterminated frame is an incomplete read, not a rejected frame\n"
        )


#: Every stream a live :class:`FrameWriter` owns, keyed by identity. A plain dict rather than a
#: `weakref` structure on purpose: the strong reference is what makes the key *sound*, since an id
#: is only unique among objects that are alive, and a released-and-collected stream could otherwise
#: hand its address to an unrelated one and have that one refused. The cost is that a stream stays
#: reachable until its writer is released -- which for the one stdout a server owns for its whole
#: life is no cost at all, and for a caller that cares is what `release()` is for.
_CLAIMED_STREAMS: dict[int, BinaryIO] = {}


class StreamOwnershipError(RuntimeError):
    """A claim on a stream that is already owned, or a write through a writer that has released it.

    Not a :class:`FrameError`: nothing about the frame is wrong, no code goes on the wire, and no
    peer caused it. It is a defect in this process's own wiring (framing rule 11), and it is raised
    at the moment of the claim rather than at the first interleaved byte, because bytes from two
    writers are indistinguishable once they are in the stream.
    """


class FrameWriter:
    """The single owner of one output stream, writing whole frames and flushing after each.

    Three guarantees, each corresponding to a framing rule that a bare `stream.write(encode_frame(
    payload))` does not give:

    **Single ownership (rule 11).** Constructing a writer *claims* the stream, and a second claim on
    the same stream is refused. In a sequential v1 server this is an ownership invariant rather than
    a lock -- there is no concurrency for a lock to mediate -- but it is the invariant that lets a
    later concurrent server serialize frames behind one writer without any change to the contract.

    **Whole frames, never partial ones (rules 1 and 3).** The frame is serialized and validated in
    full before a single byte is offered to the stream, so a payload this server cannot serialize
    leaves nothing behind; and a stream that accepts fewer bytes than it is handed -- which the file
    protocol permits, and a raw pipe does -- is written to until the frame is out.

    **A flush per frame (rule 5).** The peer blocks on the response to the frame it just sent, so a
    frame resting in a buffer is a deadlock rather than a latency cost.

    Releasing gives the stream back and makes the writer unusable; it deliberately does **not**
    close the stream, because the writer owns *writing*, not the stream's lifetime, and a server
    that closed stdout at shutdown would take the interpreter's own final diagnostics with it.
    """

    def __init__(self, stream: BinaryIO) -> None:
        if id(stream) in _CLAIMED_STREAMS:
            raise StreamOwnershipError(
                "this stream is already owned by a FrameWriter; a frame stream has exactly one "
                "writer (framing rule 11)"
            )
        _CLAIMED_STREAMS[id(stream)] = stream
        self._stream: Optional[BinaryIO] = stream

    def write(self, payload: dict[str, Any]) -> int:
        """Encode `payload`, write it whole, flush, and return the number of bytes written.

        Raises :class:`FrameError` -- before touching the stream -- for a payload that is not a
        plain JSON object or that encodes to more than `MAX_FRAME_BYTES`, and
        :class:`StreamOwnershipError` if this writer has been released. None of them leaves anything
        on the stream, so a refused frame costs the session nothing and the writer remains usable;
        `server._write_answer` turns the refusal into the small, correlated `internal-error` the
        client is still owed.
        """
        stream = self._stream
        if stream is None:
            raise StreamOwnershipError(
                "this FrameWriter released its stream and can no longer write to it"
            )

        # Encoding first is what makes the write atomic: `encode_frame` raises on a payload that
        # would fail partway through serialization, and it raises with nothing emitted.
        frame = encode_frame(payload)

        written = 0
        while written < len(frame):
            count = stream.write(frame[written:])
            if count is None:
                # The file protocol's other convention, common among file-like objects: no count
                # reported means everything was consumed. Reading it as zero would stall below.
                break
            if count == 0:
                raise OSError(
                    f"the output stream accepted none of the remaining {len(frame) - written} "
                    f"byte(s) of a frame; a partial frame cannot be left on the wire"
                )
            written += count

        stream.flush()
        return len(frame)

    def release(self) -> None:
        """Give the stream back, without closing it. Idempotent: shutdown paths run more than
        once, and a second release is not a new fault."""
        stream = self._stream
        if stream is None:
            return
        _CLAIMED_STREAMS.pop(id(stream), None)
        self._stream = None

    def __enter__(self) -> FrameWriter:
        """Claim for the duration of a block -- the claim is already held; this only names it."""
        return self

    def __exit__(self, *_exc: Any) -> None:
        """Release on the way out, including when the block raised: a writer that kept its claim
        after an error would make the stream unusable for the recovery path."""
        self.release()
