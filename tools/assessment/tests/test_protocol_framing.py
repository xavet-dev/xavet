"""The NDJSON framing codec, against the fixtures both languages load (M2Db-1).

Framing is where a wire contract is either identical in two implementations or quietly is not, so
this suite pins **exact bytes** rather than behaviour-in-general, and every case it drives comes from
a committed fixture that `clients/vscode/src/test/unit/framing.test.ts` (task 10) reads too. That
shared corpus is the mechanism which makes two implementations one contract rather than two guesses;
a test that generated its own inputs would prove only that Python agrees with Python.

The fixtures come in three categories because the contract distinguishes three outcomes, and
conflating any two of them produces a corpus that contradicts its own invariants:

* `accept/` -- well-formed bytes that decode to a specific object, and that `encode_frame`
  reproduces **byte for byte**. The round trip is the real conformance assertion: it pins compact
  separators, UTF-8 without `\\u` escaping, key order and the single trailing LF all at once, and it
  cannot be satisfied by a decoder that merely happens to parse the input.
* `reject/` -- a complete line that is not a valid frame. Each is asserted to fail **for the specific
  reason its filename names**, not merely to fail; and each fixture continues with one canonical
  well-formed frame after the offending line's LF, so **resynchronization is observable in the same
  input** rather than in a separate hand-built one.
* `eof-tail/` -- bytes with no terminating LF. The one category whose correct behaviour is silence:
  no frame, no error, and the discard logged to stderr (framing rule 9). Filing these under
  `reject/` would demand both a specific error *and* no response for the same input.

The 16 MiB cap is the one case with **no** committed fixture, deliberately: a >16 MiB file in the
repository would be paid for by every clone forever, to test a length comparison. It is generated in
the test instead, out of bytes that are simultaneously invalid UTF-8 *and* invalid JSON -- so
`frame-too-large` can only be reported by a check that ran before any decoding, which is exactly what
framing rule 10 requires.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Optional

import pytest
import yaml

from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._protocol_fixtures import FRAMING_DIR, PROTOCOL_DIR, REPO_ROOT
from tools.assessment.workbench import workspace
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH
from tools.assessment.workbench.protocol import framing

ACCEPT_DIR = FRAMING_DIR / "accept"
REJECT_DIR = FRAMING_DIR / "reject"
EOF_TAIL_DIR = FRAMING_DIR / "eof-tail"

#: The frame every `reject/` fixture ends with, after the offending line's LF. Resynchronization is
#: not a separate test here: a reject fixture that did not carry a following frame could not
#: distinguish "the reader reported the error and carried on" from "the reader gave up".
RESYNC_FRAME = {
    "protocol": "xavet/1",
    "id": "resync",
    "method": "workspace.show",
    "params": {"root": "/srv/assessments/ws-0001"},
}

#: What each `accept/` fixture decodes to, written out rather than derived from the file. Deriving it
#: with `json.loads` would make the assertion "this decoder agrees with `json.loads`", which is a
#: statement about the standard library, not about the contract. The TypeScript suite holds the same
#: table against the same bytes; the two agreeing is the conformance claim.
ACCEPT_EXPECTATIONS: dict[str, list[dict[str, Any]]] = {
    "handshake-request.bin": [
        {
            "protocol": "xavet/1",
            "id": "1",
            "method": "session.initialize",
            "params": {"client": "headless", "client_version": "0.1.0"},
        }
    ],
    "handshake-response.bin": [
        {
            "protocol": "xavet/1",
            "id": "1",
            "result": {
                "server_version": "0.1.0",
                "protocol_version": "1.0",
                "methods": [
                    "workspace.show",
                    "workspace.validate",
                    "intake.show",
                    "scope.show",
                    "plan.show",
                ],
            },
        }
    ],
    "service-request.bin": [
        {
            "protocol": "xavet/1",
            "id": "2",
            "method": "scope.show",
            "params": {"root": "/srv/assessments/ws-0001"},
        }
    ],
    "service-response-ok.bin": [
        {
            "protocol": "xavet/1",
            "id": "2",
            "result": {
                "ok": True,
                "data": {"profile_id": "sut-0001", "scope": {"in_scope": ["G1", "G2"]}},
                "issues": [],
            },
        }
    ],
    # The load-bearing distinction of section 4: a refused answer travels in a **successful**
    # response frame. Nothing about framing treats it differently, which is the point.
    "service-response-failed-result.bin": [
        {
            "protocol": "xavet/1",
            "id": "3",
            "result": {
                "ok": False,
                "data": None,
                "issues": [
                    {
                        "code": "workspace-not-initialized",
                        "message": "no workspace at /srv/assessments/ws-0002",
                        "location": "",
                    }
                ],
            },
        }
    ],
    "error-response.bin": [
        {
            "protocol": "xavet/1",
            "id": "4",
            "error": {"code": "method-unknown", "message": "no such method: plan.freeze"},
        }
    ],
    # `id: null` -- an uncorrelated error frame is a normal frame, not a parse failure.
    "error-response-uncorrelated.bin": [
        {
            "protocol": "xavet/1",
            "id": None,
            "error": {"code": "frame-invalid", "message": "frame is not a JSON object"},
        }
    ],
    "non-ascii-strings.bin": [
        {
            "protocol": "xavet/1",
            "id": "5",
            "method": "workspace.show",
            "params": {"root": "/srv/übersicht/ws-€-0003 — 測試"},
        }
    ],
    # An escaped newline inside a string is what makes a line-oriented format safe at all: the frame
    # carries the byte, the framing never sees it.
    "escaped-control-characters.bin": [
        {
            "protocol": "xavet/1",
            "id": "6",
            "error": {
                "code": "internal-error",
                "message": "first line\nsecond line\ttabbed",
            },
        }
    ],
    "several-frames-in-one-read.bin": [],  # filled below: three frames, one read
}
ACCEPT_EXPECTATIONS["several-frames-in-one-read.bin"] = [
    ACCEPT_EXPECTATIONS["handshake-request.bin"][0],
    ACCEPT_EXPECTATIONS["handshake-response.bin"][0],
    ACCEPT_EXPECTATIONS["service-request.bin"][0],
]

#: What each `eof-tail/` fixture yields **before** its unterminated tail is discarded. Two of the
#: three yield nothing at all; the third proves that a complete frame preceding the tail is still
#: delivered, so "discard the tail" never becomes "discard the read".
EOF_TAIL_EXPECTATIONS: dict[str, list[dict[str, Any]]] = {
    "complete-object-without-trailing-lf.bin": [],
    "truncated-object-without-trailing-lf.bin": [],
    "frame-then-unterminated-tail.bin": [RESYNC_FRAME],
}


def _names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.glob("*.bin"))


ACCEPT_NAMES = _names(ACCEPT_DIR)
REJECT_NAMES = _names(REJECT_DIR)
EOF_TAIL_NAMES = _names(EOF_TAIL_DIR)


class ChunkedStream:
    """A binary stream that hands out exactly the chunks it was given, one per `read()`.

    `io.BytesIO` returns everything asked for in one call, so it cannot exercise framing rule 6 --
    "one `read()` is not one message, and one message may span many reads". This can: a frame split
    down the middle, a frame plus half of the next one, and a zero-length chunk are all just entries
    in the list.
    """

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.read_calls = 0

    def read(self, size: int = -1) -> bytes:
        # `size` is a ceiling the caller offers, never a promise this stream keeps -- which is the
        # whole point of the class.
        self.read_calls += 1
        return self._chunks.pop(0) if self._chunks else b""


def _outcomes(data: bytes, *, log: Optional[io.StringIO] = None) -> list[framing.FrameOutcome]:
    return list(framing.read_frames(io.BytesIO(data), log=log or io.StringIO()))


def _payloads(outcomes: list[framing.FrameOutcome]) -> list[dict[str, Any]]:
    return [outcome.payload for outcome in outcomes if outcome.error is None]


# --------------------------------------------------------------------------
# Non-vacuity: every parameterized test below is worth exactly what the glob found.
# --------------------------------------------------------------------------


def test_all_three_framing_fixture_categories_are_populated():
    """An empty directory would make every case below pass by generating none at all -- and the
    three-way split is itself part of the contract (section 1.1), so a category quietly disappearing
    is a contract change."""
    assert len(ACCEPT_NAMES) == 10, ACCEPT_NAMES
    assert len(REJECT_NAMES) == 11, REJECT_NAMES
    assert len(EOF_TAIL_NAMES) == 3, EOF_TAIL_NAMES


def test_every_framing_fixture_has_a_declared_expectation():
    """Both directions: a fixture nobody wrote an expectation for would be loaded and never checked,
    and an expectation naming a fixture that does not exist would silently test nothing."""
    assert set(ACCEPT_NAMES) == set(ACCEPT_EXPECTATIONS)
    assert set(EOF_TAIL_NAMES) == set(EOF_TAIL_EXPECTATIONS)
    # A reject fixture declares its expectation in its own filename, `<reason>--<variant>.bin`, and
    # every reason must be one the codec can actually produce.
    for name in REJECT_NAMES:
        assert "--" in name, name
        assert name.split("--", 1)[0] in framing.WIRE_CODES_BY_REASON, name


# --------------------------------------------------------------------------
# `encode_frame` -- framing rules 2, 3 and 8
# --------------------------------------------------------------------------


def test_encode_frame_is_compact_utf8_with_exactly_one_trailing_lf():
    frame = framing.encode_frame({"protocol": "xavet/1", "id": "1", "params": {"root": "/w"}})

    assert frame == b'{"protocol":"xavet/1","id":"1","params":{"root":"/w"}}\n'
    assert frame.endswith(b"\n")
    assert frame.count(b"\n") == 1
    assert b"\r" not in frame
    # Compact: no separator whitespace anywhere outside string content.
    assert b", " not in frame and b": " not in frame


def test_encode_frame_preserves_key_order_rather_than_sorting():
    """The contract's envelope reads `protocol`, `id`, `method`, `params`, and every committed
    fixture is written that way. A sorting encoder would still emit valid JSON and would make every
    fixture's bytes unreproducible."""
    frame = framing.encode_frame({"protocol": "xavet/1", "id": "9", "method": "scope.show"})

    assert frame.index(b'"protocol"') < frame.index(b'"id"') < frame.index(b'"method"')


def test_encode_frame_emits_non_ascii_as_utf8_rather_than_escapes():
    """`ensure_ascii=False`, matching `JSON.stringify` on the TypeScript side exactly. Escaping would
    be equally valid JSON and would silently end byte-for-byte cross-language identity."""
    frame = framing.encode_frame({"root": "/srv/übersicht/測試"})

    assert frame == '{"root":"/srv/übersicht/測試"}\n'.encode()
    assert b"\\u" not in frame


def test_encode_frame_escapes_a_newline_inside_a_string_so_a_frame_stays_one_line():
    frame = framing.encode_frame({"message": "first\nsecond"})

    assert frame == b'{"message":"first\\nsecond"}\n'
    assert frame.count(b"\n") == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"n": float("nan")},
        {"n": float("inf")},
        {"n": float("-inf")},
        {"nested": {"list": [1, float("inf")]}},
    ],
    ids=["nan", "inf", "-inf", "nested-inf"],
)
def test_encode_frame_refuses_a_non_finite_number(payload):
    """Framing rule 8, on the writing side. `json.dumps` emits the bare tokens `NaN`/`Infinity` by
    default and `json.loads` reads them back, so a Python-to-Python round trip proves nothing; a
    strict reader on the far side of this wire rejects them outright."""
    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame(payload)

    assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE
    assert caught.value.code == framing.FRAME_INVALID


@pytest.mark.parametrize(
    "payload",
    [[], ["a"], "a string", 1, None, True],
    ids=["empty-array", "array", "string", "number", "null", "boolean"],
)
def test_encode_frame_refuses_a_payload_that_is_not_an_object(payload):
    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame(payload)

    assert caught.value.reason == framing.REASON_NOT_AN_OBJECT


def test_encode_frame_refuses_a_payload_that_is_not_a_plain_json_tree():
    """The defects `json.dumps` hides rather than reports: a non-string key it would stringify, and
    a type it cannot serialize at all. Both are caught before any byte is produced."""
    with pytest.raises(framing.FrameError) as numeric_key:
        framing.encode_frame({"data": {1: "one"}})
    with pytest.raises(framing.FrameError) as raw_bytes:
        framing.encode_frame({"data": b"\x00"})

    assert numeric_key.value.reason == framing.REASON_NOT_A_JSON_TREE
    assert raw_bytes.value.reason == framing.REASON_NOT_A_JSON_TREE
    # `json_tree_defect`'s message names where the defect is, so the diagnostic is actionable.
    assert "$.data" in numeric_key.value.detail


@pytest.mark.parametrize(
    "payload",
    [
        {"data": MappingProxyType({"a": 1})},
        {"data": {"nested": MappingProxyType({"a": 1})}},
        {"data": [MappingProxyType({"a": 1})]},
    ],
    ids=["value", "nested", "in-an-array"],
)
def test_encode_frame_refuses_a_mapping_that_is_not_a_dict(payload):
    """The gap between what the guard admits and what the encoder serializes.

    `json_tree_defect` accepts any `Mapping` -- which is right for its own callers, since a mapping
    is a JSON object in every sense that matters to them -- while `json.dumps` serializes `dict` and
    nothing else. A `MappingProxyType` (or any custom mapping) therefore passed the guard and raised
    a bare `TypeError` out of `encode_frame`, past `_write_answer`'s `except FrameError`, past
    `serve`, and out of `main` as exit 3: no answer for that request and no service for any frame
    after it. Unreachable through v1's five read-only methods, whose results are all parsed into
    plain `dict`s -- and one service returning a read-only view away from being reachable.
    """
    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame(payload)

    assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE
    assert caught.value.code == framing.FRAME_INVALID


def test_encode_frame_emits_the_tree_it_validated_whatever_the_containers_do():
    """The write-side twin of `jsonTreeSnapshot`'s guarantee on the TypeScript client.

    `json_tree_defect` and `json.dumps` are two reads of the caller's object, and nothing obliges
    them to agree: `json.dumps` calls `items()` on a `dict` subclass and iterates a `list` subclass,
    so either can answer the second read differently and go out as a payload that was never checked
    -- silently, since both readings are perfectly good JSON. `encode_frame` therefore copies every
    container once (`_plain_containers`) and hands the copy to both.

    Each container below is asserted to have been read **exactly once**, which is the property, and
    the bytes to be the *first* reading, which is what the property buys.
    """

    class TwoFacedDict(dict):
        def __init__(self) -> None:
            super().__init__()
            self.reads = 0

        def items(self):  # type: ignore[override]
            self.reads += 1
            return [("k", "first")] if self.reads == 1 else [("k", "second")]

    class TwoFacedList(list):
        def __init__(self) -> None:
            super().__init__(["first"])
            self.reads = 0

        def __iter__(self):
            self.reads += 1
            return iter(["first"] if self.reads == 1 else ["second"])

    mapping = TwoFacedDict()
    array = TwoFacedList()

    assert (
        framing.encode_frame({"id": "1", "data": mapping}) == b'{"id":"1","data":{"k":"first"}}\n'
    )
    assert framing.encode_frame({"id": "1", "data": array}) == b'{"id":"1","data":["first"]}\n'
    assert (mapping.reads, array.reads) == (1, 1)


def test_the_copy_preserves_every_refusal_and_every_ordinary_tree():
    """The non-vacuity of the case above: copying the containers must not change what is refused,
    what a refusal *says*, or what an ordinary payload encodes to.

    A leaf is passed through untouched -- in CPython a scalar cannot lie, because `json.dumps`
    encodes an `int`/`str` subclass through the concrete type's own data -- which is why `bytes`, a
    lone surrogate and a `Mapping` that is not a `dict` are still refused exactly as the cases above
    and below assert. What is asserted *here* is the part only the copy could break: a cycle, a
    shared subtree, and the container types the copy rewrites.
    """
    cycle: dict[str, Any] = {"id": "1"}
    cycle["self"] = cycle
    with pytest.raises(framing.FrameError) as circular:
        framing.encode_frame(cycle)
    # The path is the *copy's*, and it is the original's: a container already copied is reused, so
    # the cycle closes at the same place instead of being walked forever.
    assert circular.value.detail == "$.self is a circular reference back to $"

    with pytest.raises(framing.FrameError) as unhashable:
        # Only a lying container reaches this: a key no `dict` can hold, which `json_tree_defect`
        # would have named a non-string key had it been the one to see it first.
        framing.encode_frame({"data": type("Keys", (dict,), {"items": lambda _: [([], "v")]})()})
    assert unhashable.value.reason == framing.REASON_NOT_A_JSON_TREE

    shared = {"a": "one"}
    # A shared but acyclic subtree is shared in the copy, not mistaken for a cycle.
    assert (
        framing.encode_frame({"x": shared, "y": shared}) == b'{"x":{"a":"one"},"y":{"a":"one"}}\n'
    )
    # A tuple is an array in both the guard and the encoder, and stays one through the copy.
    assert framing.encode_frame({"t": ("a", "b")}) == b'{"t":["a","b"]}\n'


def test_a_json_number_wider_than_a_double_is_emitted_exactly(tmp_path):
    """Section 1.2, the server's half: this encoder writes every digit it was given.

    The client's half -- `JSON.parse` reading these same bytes back as `9007199254740992` -- is
    pinned in `clients/vscode/src/test/unit/framing.test.ts`. Neither side is wrong: RFC 8259 §6
    sets no limit on a JSON number and lets a reader impose its own. What makes the pair worth
    pinning is that the divergence is **reachable** on content this contract carries, so it is a
    written constraint on `xavet/2` rather than a surprise waiting in a workspace.
    """
    beyond_2_53 = 9007199254740993  # 2**53 + 1, the first integer a double cannot hold

    line = framing.encode_frame({"protocol": "xavet/1", "id": "1", "result": {"n": beyond_2_53}})

    assert line == b'{"protocol":"xavet/1","id":"1","result":{"n":9007199254740993}}\n'
    # And the reachability the section claims, run rather than argued: `last_operation.detail` is an
    # open subschema, so a workspace manifest carries such an integer into `workspace.show`'s data.
    root = tmp_path / "ws"
    assert workspace.init_workspace(root, actor="assessor-1").ok
    manifest_path = root / workspace.WORKSPACE_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["last_operation"]["detail"]["sut_measurement"] = beyond_2_53
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

    shown = workspace.open_workspace(root)

    assert shown.ok, shown.to_json()
    assert shown.data["last_operation"]["detail"]["sut_measurement"] == beyond_2_53
    assert b'"sut_measurement":9007199254740993' in framing.encode_frame(shown.to_json())


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "\udcff"},
        {"data": {"path": "caf\udce9.md"}},
        {"list": ["ok", "\ud800"]},
        {"\udfff": "a surrogate in a key"},
    ],
    ids=["id", "nested-value", "in-an-array", "key"],
)
def test_encode_frame_refuses_a_string_with_no_utf8_encoding(payload):
    """The one defect `json_tree_defect` cannot see, because it is not about types.

    A lone surrogate is an ordinary `str` that `json.dumps` serializes happily; the failure lands on
    the *encode*, as a `UnicodeEncodeError`. Unclassified, that exception escapes the writer, the
    server loop and the fallback that exists to answer exactly this -- so a peer that put `"\\udcff"`
    (a legal JSON escape, decoded by both implementations) in its `id` could kill the process with
    one frame. Classified, it is an ordinary refusal the three-tier fallback can act on.
    """
    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame(payload)

    assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE
    assert caught.value.code == framing.FRAME_INVALID
    # Named by code point, never reproduced: `detail` reaches the client and the log.
    assert "U+" in caught.value.detail
    assert caught.value.detail.encode("utf-8")


def test_encode_frame_accepts_a_well_formed_surrogate_pair():
    """The non-vacuity of the check above: an astral character is one code point with a perfectly
    good UTF-8 encoding, even though JavaScript spells it as a *pair* of surrogate code units. A
    check that refused surrogates by code-unit range rather than by pairing would refuse an emoji --
    and would do so on the TypeScript side only, which is the cross-language disagreement the shared
    corpus exists to catch."""
    line = framing.encode_frame({"id": "1", "note": "\U0001f600"})

    assert json.loads(line.decode("utf-8"))["note"] == "\U0001f600"


def test_a_frame_with_an_unencodable_string_leaves_the_stream_untouched():
    """The refusal happens before a byte is offered, so the writer stays usable -- the same
    guarantee the non-finite and over-large cases have."""
    stream = io.BytesIO()
    with framing.FrameWriter(stream) as writer:
        with pytest.raises(framing.FrameError):
            writer.write({"id": "\udcff"})
        assert stream.getvalue() == b""
        writer.write({"id": "1", "ok": True})

    assert stream.getvalue() == framing.encode_frame({"id": "1", "ok": True})


# --------------------------------------------------------------------------
# `accept/` -- exact bytes in both directions
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ACCEPT_NAMES)
def test_every_accept_fixture_decodes_to_its_declared_frames(name):
    data = (ACCEPT_DIR / name).read_bytes()

    outcomes = _outcomes(data)

    assert [outcome.error for outcome in outcomes] == [None] * len(outcomes)
    assert _payloads(outcomes) == ACCEPT_EXPECTATIONS[name]


@pytest.mark.parametrize("name", ACCEPT_NAMES)
def test_every_accept_fixture_is_reproduced_byte_for_byte_by_the_encoder(name):
    """The conformance assertion proper: encode(decode(bytes)) == bytes. It pins compact separators,
    UTF-8 without escapes, key order and the single trailing LF at once, and no decoder that merely
    parses the input can satisfy it."""
    data = (ACCEPT_DIR / name).read_bytes()

    reproduced = b"".join(framing.encode_frame(payload) for payload in _payloads(_outcomes(data)))

    assert reproduced == data


@pytest.mark.parametrize("name", ACCEPT_NAMES)
def test_every_accept_fixture_is_canonically_terminated(name):
    """Framing rules 2 and 3 asserted against the corpus itself, so a fixture cannot drift into
    carrying CRLF or a missing terminator and take both implementations with it."""
    data = (ACCEPT_DIR / name).read_bytes()

    assert data.endswith(b"\n")
    assert b"\r" not in data
    assert b"\n\n" not in data
    assert not data.startswith(framing.UTF8_BOM)
    for line in data.split(b"\n")[:-1]:
        assert line, name
        assert len(line) <= framing.MAX_FRAME_BYTES


# --------------------------------------------------------------------------
# Streaming -- framing rule 6
# --------------------------------------------------------------------------


def test_a_frame_split_across_many_reads_is_reassembled():
    data = (ACCEPT_DIR / "handshake-request.bin").read_bytes()
    stream = ChunkedStream([data[i : i + 7] for i in range(0, len(data), 7)])

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert _payloads(outcomes) == ACCEPT_EXPECTATIONS["handshake-request.bin"]
    assert stream.read_calls > 3, "the split was not actually exercised"


def test_several_frames_arriving_in_one_read_are_all_delivered():
    data = (ACCEPT_DIR / "several-frames-in-one-read.bin").read_bytes()
    stream = ChunkedStream([data])

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert _payloads(outcomes) == ACCEPT_EXPECTATIONS["several-frames-in-one-read.bin"]


def test_a_frame_boundary_falling_inside_a_read_is_honoured():
    """The awkward case a naive "one read is one message" reader gets wrong in both directions: a
    chunk holding one whole frame plus the first half of the next."""
    first = (ACCEPT_DIR / "handshake-request.bin").read_bytes()
    second = (ACCEPT_DIR / "service-request.bin").read_bytes()
    split = len(second) // 2
    stream = ChunkedStream([first + second[:split], second[split:]])

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert _payloads(outcomes) == [
        ACCEPT_EXPECTATIONS["handshake-request.bin"][0],
        ACCEPT_EXPECTATIONS["service-request.bin"][0],
    ]


def test_a_reader_tolerates_a_carriage_return_before_the_terminator():
    """Framing rule 2: a reader **may** tolerate a preceding CR, and this one does -- exactly one,
    immediately before the LF. A CR anywhere else is content."""
    line = (ACCEPT_DIR / "service-request.bin").read_bytes()[:-1]

    tolerated = _outcomes(line + b"\r\n")

    assert _payloads(tolerated) == ACCEPT_EXPECTATIONS["service-request.bin"]
    # And the writer never emits one, so the tolerance is one-directional.
    assert b"\r" not in framing.encode_frame(RESYNC_FRAME)


def test_a_zero_length_read_is_end_of_input():
    """A short read means "less than you asked for"; a zero-length one means EOF. The reader must
    stop at the second rather than spin on it -- and must not go on to read what a stream offered
    after claiming to be finished."""
    stream = ChunkedStream([(ACCEPT_DIR / "service-request.bin").read_bytes(), b"", b"ignored"])

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert _payloads(outcomes) == ACCEPT_EXPECTATIONS["service-request.bin"]
    assert stream.read_calls == 2


def test_a_buffered_stream_is_read_through_read1_so_a_waiting_client_cannot_deadlock():
    """`BufferedReader.read(n)` blocks until it has *n* bytes or EOF. On a pipe that means a client
    which sends one request and waits for its response would hang against a server waiting for
    64 KiB that will never arrive. `read1()` returns whatever one underlying read produced, and is
    preferred wherever the stream offers it."""

    class BufferedLikeStream:
        def __init__(self, chunks):
            self._chunks = list(chunks)

        def read(self, size=-1):
            raise AssertionError("read() would block until the buffer filled; read1() must be used")

        def read1(self, size=-1):
            return self._chunks.pop(0) if self._chunks else b""

    stream = BufferedLikeStream([(ACCEPT_DIR / "service-request.bin").read_bytes()])

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert _payloads(outcomes) == ACCEPT_EXPECTATIONS["service-request.bin"]


# --------------------------------------------------------------------------
# `reject/` -- a specific error, then resynchronization
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", REJECT_NAMES)
def test_every_reject_fixture_fails_for_the_reason_its_filename_names(name):
    """ "It failed" is not the claim. A negative fixture that stopped exercising its intended rule
    and started failing incidentally -- a typo, a stray comma -- would otherwise keep this suite
    green while testing nothing, and would let the TypeScript implementation classify the same bytes
    differently without either suite noticing."""
    expected_reason = name.split("--", 1)[0]
    data = (REJECT_DIR / name).read_bytes()

    outcomes = _outcomes(data)

    assert len(outcomes) == 2, [outcome.error for outcome in outcomes]
    error = outcomes[0].error
    assert error is not None and outcomes[0].payload is None
    assert error.reason == expected_reason
    assert error.code == framing.FRAME_INVALID
    assert error.detail
    # Untrusted input of unbounded size is never echoed back into a diagnostic. (Skipped for the
    # fixtures whose offending line is too short to be recognizable if it *were* echoed.)
    offending = data.split(b"\n", 1)[0].decode("utf-8", "replace")
    if len(offending) >= 12:
        assert offending[:12] not in error.detail


@pytest.mark.parametrize("name", REJECT_NAMES)
def test_every_reject_fixture_resynchronizes_past_the_next_lf(name):
    """The refusal does not end the session: the frame after the offending line's LF is delivered
    normally. Carried inside the same fixture on purpose -- a separately constructed follow-up could
    not distinguish "reported and carried on" from "gave up and was handed a fresh stream"."""
    data = (REJECT_DIR / name).read_bytes()

    outcomes = _outcomes(data)

    assert outcomes[-1].error is None
    assert outcomes[-1].payload == RESYNC_FRAME


def test_a_rejected_frame_reports_the_wire_code_the_error_schema_enumerates():
    """The reasons are finer-grained than the codes; the client only ever sees the code, and it must
    be one `protocol-error.schema.json` allows."""
    error_schema = json.loads(
        (PROTOCOL_DIR / "schemas" / "protocol-error.schema.json").read_text(encoding="utf-8")
    )
    allowed = set(error_schema["properties"]["code"]["enum"])

    assert set(framing.WIRE_CODES_BY_REASON.values()) <= allowed
    assert {framing.FRAME_INVALID, framing.FRAME_TOO_LARGE} <= allowed


# --------------------------------------------------------------------------
# Where a bare non-finite token is a non-finite frame, and where it is merely a malformed one
# --------------------------------------------------------------------------

#: The same table as `framing.test.ts`'s `NON_FINITE_CLASSIFICATION`, line for line.
#:
#: The wire code is `frame-invalid` for every row, so no client can observe the difference -- but the
#: *reason* is the classification the shared corpus holds the two implementations to, and the reason
#: both module docstrings say the explicit token scan exists for. This side is the reference: the
#: scanner behind `json.loads` calls `parse_constant` only where it would actually **consume** a
#: constant, which is a value position reached by a parse that had not already failed. A TypeScript
#: scan that merely looked for the token anywhere outside a string answered `non-finite-number` for
#: five of the rows below while this side answered `malformed-json`.
#:
#: Written out here rather than committed as `reject/` fixtures on purpose: the corpus and its
#: digests are frozen, every entry in it is a wire-behaviour pin, and none of these bytes changes the
#: wire.
NON_FINITE_CLASSIFICATION = [
    # Value positions: the constant is reached, exactly as `parse_constant` requires.
    ('{"value":NaN}', framing.REASON_NON_FINITE_NUMBER),
    ('{"value":Infinity}', framing.REASON_NON_FINITE_NUMBER),
    ('{"value":-Infinity}', framing.REASON_NON_FINITE_NUMBER),
    ("[NaN]", framing.REASON_NON_FINITE_NUMBER),
    ("[1,NaN]", framing.REASON_NON_FINITE_NUMBER),
    ('{"a":[1,NaN]}', framing.REASON_NON_FINITE_NUMBER),
    ("NaN", framing.REASON_NON_FINITE_NUMBER),
    ("-Infinity", framing.REASON_NON_FINITE_NUMBER),
    ('{"a":NaN', framing.REASON_NON_FINITE_NUMBER),  # Unterminated, but the constant came first.
    ('{"a":NaNx}', framing.REASON_NON_FINITE_NUMBER),  # Consumed, and only then complained about.
    ('{"a":NaN,"b":}', framing.REASON_NON_FINITE_NUMBER),  # Two defects; the constant is earlier.
    # Not value positions, or not reached: a malformed frame that happens to contain the token.
    ("{NaN}", framing.REASON_MALFORMED_JSON),  # A key position.
    (
        '{"a":1,NaN}',
        framing.REASON_MALFORMED_JSON,
    ),  # Also a key position -- the `,` is in an object.
    ('{"a":,"b":NaN}', framing.REASON_MALFORMED_JSON),  # The parse fails before reaching it.
    ('{"a":-NaN}', framing.REASON_MALFORMED_JSON),  # `-NaN` is not one of the three constants.
    ('{"a" NaN}', framing.REASON_MALFORMED_JSON),  # No `:` -- so no value position.
    ('{"a":"x"NaN}', framing.REASON_MALFORMED_JSON),
    ('{"a":1} NaN', framing.REASON_MALFORMED_JSON),  # Trailing data after a complete value.
    ("1,NaN", framing.REASON_MALFORMED_JSON),
    ('{"a":nan}', framing.REASON_MALFORMED_JSON),  # JSON is case-sensitive and so is the scan.
]


@pytest.mark.parametrize("line, expected", NON_FINITE_CLASSIFICATION)
def test_a_bare_non_finite_token_is_classified_by_where_it_stands(line, expected):
    outcomes = _outcomes(line.encode("utf-8") + b"\n")

    assert len(outcomes) == 1
    error = outcomes[0].error
    assert error is not None
    assert error.reason == expected, line
    assert error.code == framing.FRAME_INVALID


def test_the_non_finite_classification_table_covers_both_answers():
    """Neither branch may quietly empty out: a table that had drifted to one reason would still pass
    every row above while proving nothing about the boundary between them."""
    assert {reason for _line, reason in NON_FINITE_CLASSIFICATION} == {
        framing.REASON_NON_FINITE_NUMBER,
        framing.REASON_MALFORMED_JSON,
    }


# --------------------------------------------------------------------------
# Nesting deeper than this codec's parser or encoder can go -- a refusal,
# never a death, on both sides of the wire
# --------------------------------------------------------------------------

#: Far past `errors.MAX_NESTING_DEPTH` and comfortably inside framing rule 10's
#: 16 MiB, which is the whole point: a line this reader is *obliged* to answer, and cannot parse.
_TOO_DEEP = 20_000


def test_a_line_nested_deeper_than_the_parser_can_go_is_refused_rather_than_fatal():
    """Python 3.11's JSON scanner raises `RecursionError` for such a line, and `parse_json` on every
    version -- a `RuntimeError`, not a `ValueError`, so the generic malformed-JSON handler
    did not catch it. It unwound `read_frames`, `serve` and `main` into exit 3, with no error frame
    for the line and no service for any frame after it, on 40 kB of input.

    RFC 8259 section 9 lets a parser set its own depth limit, so refusing the line is conformant.
    Ending the session over it is not: framing rule 10's neighbours all say a bad line is answered
    and the reader carries on.
    """
    deep = b"[" * _TOO_DEEP + b"]" * _TOO_DEEP
    resync = framing.encode_frame(RESYNC_FRAME)

    outcomes = _outcomes(deep + b"\n" + resync)

    assert len(outcomes) == 2
    error = outcomes[0].error
    assert error is not None
    assert error.reason == framing.REASON_MALFORMED_JSON
    assert error.code == framing.FRAME_INVALID
    assert "nesting too deep" in error.detail
    # The interpreter's own limit is nobody's business but this reader's, so it is not quoted.
    assert "recursion" not in error.detail.lower()
    # And the next frame is served, which is the half that was actually broken.
    assert outcomes[1].error is None
    assert outcomes[1].payload == RESYNC_FRAME


def test_nesting_shallow_enough_to_parse_is_still_only_a_frame_if_it_is_an_object():
    """The complement, so the refusal above cannot quietly widen into "deep nesting is invalid".
    A depth this parser reaches is decoded normally and judged by framing rule 7 like any other
    line -- which is also what the TypeScript reader answers for the deep case, its parser being
    iterative and having no depth limit to hit."""
    shallow = b"[" * 100 + b"]" * 100

    outcomes = _outcomes(shallow + b"\n")

    assert len(outcomes) == 1
    error = outcomes[0].error
    assert error is not None
    assert error.reason == framing.REASON_NOT_AN_OBJECT


def _nested_dict(depth: int) -> dict[str, Any]:
    """A tree of `depth` nested single-key objects, built rather than parsed -- which is the only
    way to get one, since every reader this process owns refuses it."""
    tree: dict[str, Any] = {}
    node = tree
    for _ in range(depth):
        child: dict[str, Any] = {}
        node["a"] = child
        node = child
    return tree


def test_a_frame_may_be_nested_to_the_limit_and_not_a_level_more():
    deepest = _nested_dict(MAX_NESTING_DEPTH - 1)
    line = framing.encode_frame(deepest)
    assert _outcomes(line)[0].error is None

    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame({"a": deepest})
    assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE


def test_a_payload_nested_deeper_than_the_encoder_can_go_is_refused_rather_than_fatal():
    """The write-side twin of the refusal above, and it needed its own guard.

    `json_tree_defect` is iterative and returns cleanly at any depth, so it screens this tree and
    says nothing -- and `json.dumps` then recurses per level and raises `RecursionError`, which is a
    `RuntimeError` and crossed `_write_answer`'s `except FrameError` untouched. The consequence is
    the one `_write_answer` exists to prevent: the request unanswered and the session dead, from a
    defect in *this* process rather than in the peer's frame.
    """
    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame({"protocol": "xavet/1", "id": "1", "result": _nested_dict(_TOO_DEEP)})

    assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE
    assert caught.value.code == framing.FRAME_INVALID
    # The interpreter's own limit is nobody's business but this writer's, so it is not quoted --
    # the same restraint `_decode_line` shows on the reading side.
    assert "recursion" not in caught.value.detail.lower()


def test_a_payload_shallow_enough_to_encode_is_still_encoded():
    """The non-vacuity of the guard above: the refusal must be about the depth the encoder actually
    gives out at, not about nesting."""
    line = framing.encode_frame({"id": "1", "result": _nested_dict(50)})

    assert json.loads(line.decode("utf-8"))["id"] == "1"


def test_a_payload_the_encoder_refuses_leaves_the_stream_untouched():
    """A `RecursionError` mid-serialization is exactly the case where a naive writer would already
    have emitted a few hundred opening braces. `encode_frame` runs to completion before the writer
    offers a byte, so the stream is clean and the writer stays usable for the fallback answer."""
    stream = io.BytesIO()
    with framing.FrameWriter(stream) as writer:
        with pytest.raises(framing.FrameError):
            writer.write({"id": "1", "result": _nested_dict(_TOO_DEEP)})
        assert stream.getvalue() == b""
        assert writer.write(RESYNC_FRAME) > 0


# --------------------------------------------------------------------------
# The 16 MiB cap -- framing rule 10, the one case with no committed fixture
# --------------------------------------------------------------------------


def _oversized_line() -> bytes:
    """A line one byte past the cap, made of bytes that are simultaneously invalid UTF-8 and invalid
    JSON. If anything decoded it, the reported reason would be `invalid-utf8` or `malformed-json`
    rather than `frame-too-large` -- which is how this test proves the cap is checked *before* the
    line is parsed, without reaching into the implementation to observe it."""
    return b'{"pad":"' + b"\xff" * (framing.MAX_FRAME_BYTES + 1 - 8)


def test_a_line_past_the_cap_is_refused_without_being_decoded_and_then_resynchronizes():
    resync = framing.encode_frame(RESYNC_FRAME)

    outcomes = _outcomes(_oversized_line() + b"\n" + resync)

    assert len(outcomes) == 2
    assert outcomes[0].error is not None
    assert outcomes[0].error.reason == framing.REASON_FRAME_TOO_LARGE
    assert outcomes[0].error.code == framing.FRAME_TOO_LARGE
    assert outcomes[1].payload == RESYNC_FRAME


def test_an_oversized_line_is_refused_once_even_when_it_arrives_in_many_reads():
    """The memory half of rule 10: the bytes are discarded as they arrive rather than accumulated
    until the terminator, so an unterminated hostile line costs this process nothing but the scan --
    and the client is told once, not once per chunk."""
    oversized = _oversized_line()
    chunk = 1 << 20
    stream = ChunkedStream(
        [oversized[i : i + chunk] for i in range(0, len(oversized), chunk)]
        + [b"\n" + framing.encode_frame(RESYNC_FRAME)]
    )

    outcomes = list(framing.read_frames(stream, log=io.StringIO()))

    assert [outcome.error.reason for outcome in outcomes if outcome.error] == [
        framing.REASON_FRAME_TOO_LARGE
    ]
    assert _payloads(outcomes) == [RESYNC_FRAME]


def test_a_line_of_exactly_the_cap_is_still_a_frame():
    """The boundary is inclusive, and asserting it is what keeps the previous two tests from passing
    against an implementation that simply refused everything large."""
    prefix, suffix = b'{"pad":"', b'"}'
    line = prefix + b"x" * (framing.MAX_FRAME_BYTES - len(prefix) - len(suffix)) + suffix
    assert len(line) == framing.MAX_FRAME_BYTES

    outcomes = _outcomes(line + b"\n")

    assert len(outcomes) == 1
    assert outcomes[0].error is None
    assert outcomes[0].payload["pad"] == "x" * (framing.MAX_FRAME_BYTES - 10)


def test_a_frame_past_the_cap_is_refused_by_the_encoder_before_it_can_be_written():
    """Rule 10 is symmetric even though the document states it from the reader's side.

    A frame emitted above the cap is one a conformant peer must discard -- so the request it
    answered would never be answered at all, and the client would report an uncorrelated
    `frame-too-large` about a response it could not read. Refusing it at the encoder turns that
    deadlock into the small, correlated `internal-error` `server._write_answer` writes instead.
    """
    payload = {"protocol": "xavet/1", "id": "1", "result": {"pad": "x" * framing.MAX_FRAME_BYTES}}

    with pytest.raises(framing.FrameError) as caught:
        framing.encode_frame(payload)

    assert caught.value.reason == framing.REASON_FRAME_TOO_LARGE
    assert caught.value.code == framing.FRAME_TOO_LARGE


def test_a_frame_of_exactly_the_cap_is_encoded_and_reads_back():
    """The inclusive boundary on the write side, so the refusal above cannot be an encoder that gave
    up on large frames -- and the encoded line is fed straight back to the reader, which is the
    strongest available statement that both halves measure the same thing."""
    prefix, suffix = b'{"pad":"', b'"}'
    payload = {"pad": "x" * (framing.MAX_FRAME_BYTES - len(prefix) - len(suffix))}

    frame = framing.encode_frame(payload)

    assert len(frame) == framing.MAX_FRAME_BYTES + 1
    outcomes = _outcomes(frame)
    assert len(outcomes) == 1
    assert outcomes[0].error is None


def test_the_writer_refuses_an_oversized_frame_and_leaves_the_stream_untouched():
    """The refusal reaches the stream's owner the same way every other encode refusal does: nothing
    written, nothing flushed, and the writer still usable for the answer that replaces it."""
    stream = RecordingStream()
    payload = {"protocol": "xavet/1", "id": "1", "result": {"pad": "x" * framing.MAX_FRAME_BYTES}}

    with framing.FrameWriter(stream) as writer:
        with pytest.raises(framing.FrameError) as caught:
            writer.write(payload)

        assert caught.value.reason == framing.REASON_FRAME_TOO_LARGE
        assert stream.events == []
        assert stream.data == b""
        writer.write(RESYNC_FRAME)

    assert stream.data == framing.encode_frame(RESYNC_FRAME)


# --------------------------------------------------------------------------
# `eof-tail/` -- the category whose correct behaviour is silence
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", EOF_TAIL_NAMES)
def test_every_eof_tail_fixture_is_discarded_silently_and_logged(name):
    """Framing rule 9. No error frame, no response, nothing on the protocol stream -- and the fact
    recorded on stderr, because a client that was cut off mid-frame deserves a diagnosable server
    even though it gets no answer."""
    data = (EOF_TAIL_DIR / name).read_bytes()
    log = io.StringIO()

    outcomes = _outcomes(data, log=log)

    assert not data.endswith(b"\n"), f"{name} is not an unterminated tail"
    assert [outcome.error for outcome in outcomes] == [None] * len(outcomes)
    assert _payloads(outcomes) == EOF_TAIL_EXPECTATIONS[name]
    assert "discarded" in log.getvalue()


def test_a_clean_end_of_input_logs_nothing():
    """The other half: silence is only meaningful if the log is not written unconditionally."""
    log = io.StringIO()

    _outcomes((ACCEPT_DIR / "handshake-request.bin").read_bytes(), log=log)

    assert log.getvalue() == ""


def test_an_oversized_unterminated_tail_is_reported_once_and_then_discarded():
    """The two rules meeting: the line was already answered with `frame-too-large` when it crossed
    the cap, so EOF must not answer it a second time -- and must still say so on stderr."""
    log = io.StringIO()

    outcomes = list(framing.read_frames(io.BytesIO(_oversized_line()), log=log))

    assert [outcome.error.reason for outcome in outcomes] == [framing.REASON_FRAME_TOO_LARGE]
    assert "discarded" in log.getvalue()


def test_read_frames_defaults_its_log_to_the_current_stderr(capsys):
    """Resolved at call time rather than as a default argument, so the server's own stderr
    replacement is honoured -- and so nothing is ever written to stdout, which carries frames and
    nothing else (framing rule 4)."""
    list(framing.read_frames(io.BytesIO(b'{"protocol":"xavet/1"')))

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "discarded" in captured.err


# --------------------------------------------------------------------------
# `FrameWriter` -- framing rules 4, 5 and 11 (task 4)
# --------------------------------------------------------------------------


class RecordingStream:
    """A binary sink that records **what happened and in what order**, and optionally accepts only
    part of each write.

    `io.BytesIO` answers "what bytes ended up there", which is the one question these tests are not
    asking: flushing after every frame and never emitting a partial one are both properties of the
    *sequence* of calls, and a buffer that concatenates everything makes "write, write, flush" and
    "write, flush, write, flush" indistinguishable. `accept` reproduces the short write a raw pipe
    is allowed to perform, where `write()` consumes fewer bytes than it was handed and returns how
    many it took.
    """

    def __init__(self, *, accept: Optional[int] = None) -> None:
        self.events: list[Any] = []
        self.data = bytearray()
        self._accept = accept

    def write(self, data: bytes) -> int:
        taken = data if self._accept is None else data[: self._accept]
        self.events.append(("write", bytes(taken)))
        self.data += taken
        return len(taken)

    def flush(self) -> None:
        self.events.append(("flush",))


def test_a_second_frame_writer_cannot_claim_a_stream_that_one_already_owns():
    """Framing rule 11: `stdout` has exactly one writer. In a sequential v1 server the invariant is
    single ownership rather than a lock, and the failure it prevents is a second component -- a
    logger pointed at the wrong stream, a second server object in one process -- interleaving bytes
    into the middle of a frame. Refusing the *claim* fails at construction, where the mistake is,
    rather than at the first corrupted frame, where it is unattributable.
    """
    stream = RecordingStream()
    owner = framing.FrameWriter(stream)

    with pytest.raises(framing.StreamOwnershipError) as caught:
        framing.FrameWriter(stream)

    assert "already" in str(caught.value)
    # The refusal is per stream, not a global "one writer per process": a second stream is free.
    other = framing.FrameWriter(RecordingStream())
    # And the rightful owner is unaffected by the refused claim.
    owner.write(RESYNC_FRAME)
    assert stream.data == framing.encode_frame(RESYNC_FRAME)
    owner.release()
    other.release()


def test_releasing_a_stream_returns_it_and_makes_the_writer_unusable():
    """Release is what makes single ownership expressible rather than permanent: a process that
    hands the stream on -- or a test that reclaims it -- must be able to say so. It deliberately
    does **not** close the stream: the writer owns *writing*, not the stream's lifetime, and a
    server that closed stdout on shutdown would take the interpreter's own diagnostics with it.
    """
    stream = io.BytesIO()
    writer = framing.FrameWriter(stream)
    writer.write(RESYNC_FRAME)

    writer.release()

    assert not stream.closed
    assert stream.getvalue() == framing.encode_frame(RESYNC_FRAME)
    # The claim is gone, so the stream can be claimed again ...
    framing.FrameWriter(stream).release()
    # ... but this writer no longer owns anything and must not write through the reference it kept.
    with pytest.raises(framing.StreamOwnershipError):
        writer.write(RESYNC_FRAME)
    # Releasing twice is not an error: shutdown paths run more than once.
    writer.release()


def test_a_frame_writer_releases_its_claim_at_the_end_of_a_with_block():
    stream = RecordingStream()

    with framing.FrameWriter(stream) as writer:
        writer.write(RESYNC_FRAME)

    framing.FrameWriter(stream).release()
    assert stream.data == framing.encode_frame(RESYNC_FRAME)


def test_every_frame_is_flushed_before_the_next_one_is_written():
    """Framing rule 5. A client blocks on the response to the frame it just sent, so a frame that
    is written but sitting in a buffer is a deadlock, not a latency problem -- and the deadlock is
    invisible in any assertion made against the accumulated bytes, which is why this one is made
    against the call sequence.
    """
    stream = RecordingStream()
    first = {"protocol": "xavet/1", "id": "1", "result": {"ok": True, "data": {}, "issues": []}}

    with framing.FrameWriter(stream) as writer:
        writer.write(first)
        writer.write(RESYNC_FRAME)

    assert stream.events == [
        ("write", framing.encode_frame(first)),
        ("flush",),
        ("write", framing.encode_frame(RESYNC_FRAME)),
        ("flush",),
    ]


def test_a_frame_whose_serialization_fails_midway_puts_no_bytes_on_the_stream():
    """The payload below serializes cleanly for its first three keys and then cannot be serialized
    at all, which is exactly what an encoder streaming into the output -- `json.dump(payload,
    stream)` -- would leave behind: half a frame, no terminator, and a client whose next read
    concatenates the wreckage with the following response. The frame is built whole in memory and
    validated before a byte is offered to the stream, so a payload this server cannot serialize
    costs the session nothing.
    """
    stream = RecordingStream()
    doomed = {
        "protocol": "xavet/1",
        "id": "7",
        "method": "workspace.show",
        "params": {"root": object()},
    }

    with framing.FrameWriter(stream) as writer:
        with pytest.raises(framing.FrameError) as caught:
            writer.write(doomed)

        assert caught.value.reason == framing.REASON_NOT_A_JSON_TREE
        assert stream.events == []
        assert stream.data == b""
        # The writer is still usable: an unserializable payload is this server's defect, not a
        # reason to abandon a session that can still answer everything else.
        writer.write(RESYNC_FRAME)

    assert stream.data == framing.encode_frame(RESYNC_FRAME)


def test_a_short_write_is_carried_to_completion_rather_than_leaving_a_partial_frame():
    """The other half of "whole, never partially": a raw stream may accept fewer bytes than it was
    handed. `BufferedWriter.write` always takes everything, so an implementation that ignored the
    return value would pass every test run against `sys.stdout.buffer` and truncate frames on a
    stream that behaves the way the file protocol permits.
    """
    stream = RecordingStream(accept=5)

    with framing.FrameWriter(stream) as writer:
        writer.write(RESYNC_FRAME)

    frame = framing.encode_frame(RESYNC_FRAME)
    assert stream.data == frame
    assert len([event for event in stream.events if event[0] == "write"]) > 1
    # Still one flush, and it comes after the last chunk -- not after each of them.
    assert stream.events[-1] == ("flush",)
    assert [event[0] for event in stream.events].count("flush") == 1


def test_a_stream_that_accepts_no_bytes_is_reported_rather_than_spun_on():
    """A stream making no progress is an I/O fault; retrying it forever would hang the server with
    no diagnostic at all."""
    stream = RecordingStream(accept=0)

    with framing.FrameWriter(stream) as writer:
        with pytest.raises(OSError):
            writer.write(RESYNC_FRAME)


def test_a_stream_reporting_no_count_is_taken_at_its_word():
    """`write()` returning `None` is the file protocol's other convention -- widespread among
    file-like objects that consume everything they are given. Treating it as "zero bytes written"
    would turn every such stream into the stall above."""
    written: list[bytes] = []

    class CountlessStream:
        def write(self, data):
            written.append(bytes(data))
            return None

        def flush(self):
            pass

    with framing.FrameWriter(CountlessStream()) as writer:
        writer.write(RESYNC_FRAME)

    assert written == [framing.encode_frame(RESYNC_FRAME)]


def test_what_the_writer_emits_is_what_the_reader_reads_back():
    """The two halves of the codec against each other, over more than one frame: what `FrameWriter`
    puts on a stream is a valid NDJSON transcript, not merely a sequence of encodable objects."""
    payloads = [
        ACCEPT_EXPECTATIONS["handshake-request.bin"][0],
        ACCEPT_EXPECTATIONS["handshake-response.bin"][0],
        ACCEPT_EXPECTATIONS["non-ascii-strings.bin"][0],
        ACCEPT_EXPECTATIONS["escaped-control-characters.bin"][0],
    ]
    stream = io.BytesIO()

    with framing.FrameWriter(stream) as writer:
        for payload in payloads:
            writer.write(payload)

    assert stream.getvalue().count(b"\n") == len(payloads)
    assert _payloads(_outcomes(stream.getvalue())) == payloads


def test_the_writer_reports_the_byte_count_it_put_on_the_stream():
    """The server logs frame sizes to stderr; deriving them by re-encoding the payload would be a
    second serialization that could disagree with the first."""
    stream = io.BytesIO()

    with framing.FrameWriter(stream) as writer:
        written = writer.write(RESYNC_FRAME)

    assert written == len(framing.encode_frame(RESYNC_FRAME))
    assert written == len(stream.getvalue())


# --------------------------------------------------------------------------
# The outcome type itself
# --------------------------------------------------------------------------


def test_a_frame_outcome_carries_exactly_one_of_payload_and_error():
    """Mirrors the response envelope's exactly-one-of `result`/`error`. A both-or-neither outcome
    would let a caller silently read the half that is not there."""
    with pytest.raises(ValueError):
        framing.FrameOutcome(payload=None, error=None)
    with pytest.raises(ValueError):
        framing.FrameOutcome(payload={}, error=framing.FrameError(framing.REASON_EMPTY_LINE, "x"))


def test_a_frame_error_is_an_exception_carrying_its_wire_code_and_its_reason():
    error = framing.FrameError(framing.REASON_MALFORMED_JSON, "unterminated object")

    assert isinstance(error, Exception)
    assert error.code == framing.FRAME_INVALID
    assert error.reason == framing.REASON_MALFORMED_JSON
    assert error.detail == "unterminated object"
    assert framing.FRAME_INVALID in str(error) and "unterminated object" in str(error)


def test_an_unclassified_reason_is_a_programming_error_not_a_new_wire_code():
    """The code set is closed within a major version. A reason with no code is a defect in this
    module, and inventing `frame-unknown` on the spot would put an unenumerated code on the wire."""
    with pytest.raises(KeyError):
        framing.FrameError("no-such-reason", "x")


# --------------------------------------------------------------------------
# Declaration: "staged expectations, not deferred ones"
# --------------------------------------------------------------------------


def test_this_tasks_module_and_fixtures_are_declared_in_the_same_commit():
    """A module or fixture can only appear on disk by being named in a delta set in the same commit,
    and a declaration with nothing behind it is equally a failure -- the exact-set assertions live in
    `test_m2da_acceptance_inventory.py` and `test_protocol_contract.py`; this is task 3's own half
    of them."""
    module = "tools/assessment/workbench/protocol/framing.py"

    assert module in _wheel_inventory.EXPECTED_PROTOCOL_MODULES
    assert module in _wheel_inventory.REQUIRED_MODULES
    assert (REPO_ROOT / module).is_file()

    declared_framing_fixtures = {
        path
        for path in _wheel_inventory.EXPECTED_PROTOCOL_FIXTURES
        if path.startswith("fixtures/framing/")
    }
    on_disk = {
        str(path.relative_to(PROTOCOL_DIR)).replace("\\", "/")
        for path in FRAMING_DIR.rglob("*")
        if path.is_file()
    }

    assert declared_framing_fixtures == on_disk
    assert len(on_disk) == len(ACCEPT_NAMES) + len(REJECT_NAMES) + len(EOF_TAIL_NAMES)
