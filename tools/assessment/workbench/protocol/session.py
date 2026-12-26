"""The handshake, the version check and the session state machine.

Framing (`framing.py`) answers "is this line a frame?". This module answers "is this frame a
*request*, and may it be served now?" -- and it is where six of the ten transport error codes are
produced: `request-invalid`, `protocol-version-unsupported`, `handshake-required`,
`handshake-duplicate`, `id-duplicate`, and `params-invalid` for the one method this layer serves
itself. `method-unknown`, the other `params-invalid`, and `internal-error` belong to the dispatcher
(task 6); `frame-invalid` and `frame-too-large` to framing.

Four decisions are worth stating, because each is a place where a defensible alternative would have
produced a subtly different contract:

**The frozen schemas do the validating, not a second hand-written opinion of them.** The request
envelope and the handshake's params are checked against the committed
`schemas/*.schema.json` documents, loaded through `importlib.resources` so they are read from
wherever the package really lives -- source tree or installed wheel alike. A hand-rolled
reimplementation would be a second statement of the contract, free to drift from the one the
TypeScript client is written against. The one thing the schema cannot do is *classify*: it cannot
tell a wrong protocol version from a missing `method`, and the error table draws that distinction.
So the version check runs first, explicitly, and everything the envelope schema then rejects is
`request-invalid`.

**Checks run in the contract's declared precedence** (`docs/assessor-workbench-protocol.md` section
4.2): the presence of `protocol`, then its value, then the rest of the request envelope -- including
the one requirement no JSON Schema can express, that the `id` be a string a UTF-8 frame can actually
carry -- then handshake state, then the id registry, then params. Order is contract-visible when a
frame is wrong in two ways at once, which is why section 4.2 states it rather than being read off
this file. Note that the *version gate precedes envelope validation*, the one place the precedence
departs from the order section 4.1's table happens to list its codes in: a peer speaking another
major version must be told *that*, not handed a critique of an envelope it never promised to write.
The most useful consequence of the rest of the order: a client that re-sends its handshake verbatim
is told `handshake-duplicate` -- the thing it actually did -- rather than `id-duplicate`.

**A frame refused *before the registry* consumes nothing.** The id registry is step 5 of section
4.2's precedence: a frame refused at steps 1-4 -- a bad envelope, an unsupported version, the wrong
handshake state -- never reaches it, so a client told `handshake-required` may initialize and retry
the identical frame. The alternative would make an ordinary recovery path impossible without
inventing new ids for frames that were never served. The converse is equally contract-visible and is
stated in section 4.2 for the same reason: `method-unknown` and `params-invalid` are decided at steps
6 and 7, *after* the id has been spent, so a client correcting such a request retries it under a new
id. That is what `id-duplicate` meaning "reused anywhere in this session" requires -- a request that
was answered has been answered, whether the answer was a result or a refusal.

**The capability list is injected, never hard-coded here.** `Session` is told which methods may be
called; task 7 wires it from the dispatcher's registry, which is the single place a method name is
matched (extensibility rule 2). A list spelled here would be a second method registry, and rule 6 --
"adding a method modifies none of the existing files" -- would already be broken by the time the
sixth method arrived.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import metadata, resources
from typing import Any, Optional, Sequence

from jsonschema import Draft202012Validator

from tools.assessment.workbench.protocol import framing

#: The wire contract's major version, on every frame in both directions.
PROTOCOL_TOKEN = "xavet/1"

#: The full contract version this server implements. Its major component always agrees with
#: `PROTOCOL_TOKEN`; the minor component moves when methods are added additively.
PROTOCOL_VERSION = "1.0"

#: The one method this layer serves itself: it is about the connection, not about an assessment, and
#: it dispatches onto no application service.
SESSION_INITIALIZE = "session.initialize"

#: The distribution whose version `server_version` reports.
DISTRIBUTION_NAME = "xavet"

#: What `server_version` reports when the distribution's metadata is not installed -- a source
#: checkout run without `pip install -e .`. A visibly non-numeric placeholder rather than a plausible
#: version: `server_version` is informational, and a *wrong* answer in a bug report is worse than an
#: obviously absent one. It is never used to gate a capability, so nothing depends on its value.
UNKNOWN_SERVER_VERSION = "0+unknown"

#: This package, for `importlib.resources`. The schemas are package data (`pyproject.toml`'s
#: `package-data` globs), so they are read from wherever the package really is -- source tree or
#: installed wheel -- rather than from a path computed relative to this file.
PACKAGE = "tools.assessment.workbench.protocol"
SCHEMAS_SUBDIR = "schemas"

REQUEST_INVALID = "request-invalid"
PROTOCOL_VERSION_UNSUPPORTED = "protocol-version-unsupported"
HANDSHAKE_REQUIRED = "handshake-required"
HANDSHAKE_DUPLICATE = "handshake-duplicate"
ID_DUPLICATE = "id-duplicate"
PARAMS_INVALID = "params-invalid"

#: Every code this layer can produce, so the closed set of the contract can be checked against the
#: closed set of the schema rather than against a reader's memory.
SESSION_ERROR_CODES: tuple[str, ...] = (
    REQUEST_INVALID,
    PROTOCOL_VERSION_UNSUPPORTED,
    HANDSHAKE_REQUIRED,
    HANDSHAKE_DUPLICATE,
    ID_DUPLICATE,
    PARAMS_INVALID,
)

#: The ceiling on an error message. A frame is untrusted input of unbounded size, and a validator
#: message embeds the value it rejected: without a cap, a client sending a 10 MiB `id` would be
#: answered with a 10 MiB diagnostic -- in one frame, and in the server's stderr log.
MAX_MESSAGE_CHARS = 200

_ELLIPSIS = "..."


def load_schema(name: str) -> dict[str, Any]:
    """One protocol schema by filename stem, read as package data.

    Raises `FileNotFoundError` for a name with no file behind it: a dispatcher registry pointing at
    a schema that does not exist is a defect in this server, and it should surface at load time
    rather than as a validation that silently passes.
    """
    target = resources.files(PACKAGE).joinpath(SCHEMAS_SUBDIR).joinpath(f"{name}.schema.json")
    if not target.is_file():
        raise FileNotFoundError(
            f"no protocol schema named {name!r} at {target}; the protocol schemas are package data "
            f"and must be declared in pyproject.toml's package-data globs"
        )
    return json.loads(target.read_text(encoding="utf-8"))


_VALIDATORS: dict[str, Draft202012Validator] = {}


def validator_for(name: str) -> Draft202012Validator:
    """A cached validator for one protocol schema.

    Cached because the alternative is re-reading and re-compiling a schema for every frame of every
    session, and a sequential server answering one frame at a time would pay that cost in the one
    place a client is waiting on. The schemas are immutable package data, so the cache cannot go
    stale within a process.
    """
    validator = _VALIDATORS.get(name)
    if validator is None:
        validator = Draft202012Validator(load_schema(name))
        _VALIDATORS[name] = validator
    return validator


def server_version() -> str:
    """This distribution's version, or `UNKNOWN_SERVER_VERSION` when its metadata is absent.

    Read from the installed metadata rather than restated here: a constant in this file would be a
    second place to bump at release, and the one that nobody remembers.
    """
    try:
        return metadata.version(DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return UNKNOWN_SERVER_VERSION


#: An alias, so `Session.__init__` can default a parameter named `server_version` from the function
#: of the same name without either shadowing the other.
_default_server_version = server_version


def encodable(text: str) -> bool:
    """Whether `text` can be carried by a frame at all.

    A frame is UTF-8 bytes (framing rule 8), and an unpaired surrogate has no UTF-8 encoding -- yet
    it is a perfectly ordinary `str` that arrives through a legal JSON escape (`"\\udcff"`) which
    both reference implementations decode without complaint. Everything peer-supplied that this
    layer *echoes* is therefore checked before it is echoed, because the alternative is discovering
    it inside the encoder, where the answer the client is owed has nowhere left to go.
    """
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _sanitized(message: str) -> str:
    """One bounded, single-line, encodable diagnostic.

    Newlines are collapsed as well as truncated: a frame is one line by contract, and a multi-line
    message would be an unreadable one no matter how the JSON encoder escaped it.

    Unencodable characters are spelled out as their `\\uXXXX` escapes rather than dropped, and that
    happens *before* the length cap so the cap still bounds what actually goes on the wire. A
    diagnostic quotes the value it rejected -- a method name, a params value -- and that value is the
    peer's, so without this an untellable message would make the fault it describes untellable too.
    """
    collapsed = " ".join(message.split())
    if not encodable(collapsed):
        collapsed = collapsed.encode("utf-8", "backslashreplace").decode("utf-8")
    if len(collapsed) <= MAX_MESSAGE_CHARS:
        return collapsed
    return collapsed[: MAX_MESSAGE_CHARS - len(_ELLIPSIS)] + _ELLIPSIS


def error_frame(id_: Optional[str], code: str, message: str) -> dict[str, Any]:
    """One response frame carrying a transport fault. `id_` is `None` -- serialized as JSON `null` --
    whenever the server could not determine a usable one; a client must tolerate that rather than
    treat it as a fatal parse failure."""
    return {
        "protocol": PROTOCOL_TOKEN,
        "id": id_,
        "error": {"code": code, "message": _sanitized(message)},
    }


def result_frame(id_: str, result: dict[str, Any]) -> dict[str, Any]:
    """One response frame carrying an answer. For a service method the `result` is the application
    service's own `Result` JSON verbatim, including when `ok` is false: a refusal is a legitimate
    answer about the assessment, not a transport fault."""
    return {"protocol": PROTOCOL_TOKEN, "id": id_, "result": result}


def usable_id(payload: dict[str, Any]) -> Optional[str]:
    """The frame's `id` if it is one a response can be correlated by, else `None`.

    "Usable" is narrower than "present": an `id` that is absent, `null`, not a string, the empty
    string, or a string with no UTF-8 encoding cannot correlate anything, and echoing it would
    invite a client to match a response against a request it never sent. The last of those is the
    least obvious and the only one that used to be fatal: an id holding an unpaired surrogate
    reaches this layer through a legal JSON escape, and a frame echoing it cannot be encoded at all
    -- so it is not a usable id, and `accept` refuses the request outright rather than trying to
    answer under it.

    Public, and shared with `server.py`, for the same reason `first_violation` is shared with
    `dispatch.py`: the loop's own `internal-error` backstop must correlate its answer by exactly the
    rule the rest of this layer uses. A second spelling of "which ids are usable?" would be a second
    contract, and the one the client is written against would be a coin toss.
    """
    value = payload.get("id")
    if not isinstance(value, str) or not value:
        return None
    return value if encodable(value) else None


def first_violation(schema_name: str, instance: Any) -> Optional[str]:
    """The first way `instance` fails the committed schema `schema_name`, or `None`.

    "First" is by instance location, so the report is stable across `jsonschema` versions and across
    dictionary ordering -- an unstable diagnostic for a deterministic input is a test that fails on
    somebody else's machine.

    Public, and shared with `dispatch.py`, because `params-invalid` is produced in two places -- here
    for `session.initialize`, there for the five service methods -- and the rule is the same in both.
    Two spellings of one diagnostic would be two contracts the TypeScript client could only be
    written against one of.
    """
    errors = sorted(
        validator_for(schema_name).iter_errors(instance),
        key=lambda error: (error.json_path, str(error.validator)),
    )
    if not errors:
        return None
    return f"{errors[0].json_path}: {errors[0].message}"


@dataclass(frozen=True)
class Call:
    """An accepted request, bound for the dispatcher.

    It carries only what dispatch needs: the correlation id to answer under, the method name to
    resolve, and the params to validate against that method's schema. Nothing about the session
    travels with it -- by the time a `Call` exists, every session-level question has been answered.
    """

    id: str
    method: str
    params: dict[str, Any]


@dataclass(frozen=True)
class SessionOutcome:
    """One response frame to write, or one call to dispatch -- exactly one, never both and never
    neither.

    The same shape and the same reason as :class:`framing.FrameOutcome`: a bare `Optional` would make
    "nothing to do" and "an empty response" the same value, and the caller would have to guess which
    it was holding.
    """

    response: Optional[dict[str, Any]]
    call: Optional[Call]

    def __post_init__(self) -> None:
        if (self.response is None) == (self.call is None):
            raise ValueError("a SessionOutcome carries exactly one of response/call")


class Session:
    """One client connection's state: whether it has handshaken, and which ids it has spent.

    The state is deliberately tiny, and that is a property of the contract rather than an omission.
    v1 is sequential and strictly request/response: there are no notifications, no in-flight
    registry, no cancellation and no shutdown drain, so there is nothing else for a session to
    remember. `id-duplicate` therefore means *reused anywhere in this session*, which is what makes
    the registry a set that only grows.

    That growth is unbounded by design and is deliberately not capped: an id evicted from the set is
    an id that can be reused, which is the one thing the contract says it cannot be, so a cap would
    trade a stated guarantee for memory a local-trust transport does not need to defend. The bound in
    practice is the session's own: one entry per accepted request, each at most one frame's worth of
    bytes (framing rule 10's 16 MiB cap applies to the whole frame, id included), released when the
    process ends -- and v1's process serves exactly one session. A future long-lived or multiplexed
    server is the point at which this becomes a real bound to state, and it will be `xavet/2`'s to
    state.

    `methods` is the capability list the handshake advertises. It is injected -- task 7 passes the
    dispatcher's registry keys -- so that the method surface is named in exactly one place.
    """

    def __init__(
        self,
        methods: Sequence[str],
        *,
        server_version: Optional[str] = None,
        protocol_version: str = PROTOCOL_VERSION,
    ) -> None:
        self._methods: tuple[str, ...] = tuple(methods)
        self._server_version = (
            server_version if server_version is not None else _default_server_version()
        )
        self._protocol_version = protocol_version
        self._initialized = False
        self._spent_ids: set[str] = set()

    @property
    def initialized(self) -> bool:
        """Whether the handshake has completed. A failed handshake leaves this false: the client is
        still expected to send one."""
        return self._initialized

    def handshake_result(self) -> dict[str, Any]:
        """What `session.initialize` answers with, in the contract's key order.

        Key order is not cosmetic here: the committed framing fixtures pin exact bytes, and both
        language implementations round-trip them.
        """
        return {
            "server_version": self._server_version,
            "protocol_version": self._protocol_version,
            "methods": list(self._methods),
        }

    def refuse_frame(self, error: framing.FrameError) -> dict[str, Any]:
        """Turn a framing refusal into the frame a client reads.

        `id` is `null` by necessity rather than by policy: a line that never became a JSON object
        carried no envelope, so there was no id to echo. The session is untouched -- a bad line is
        neither a handshake nor a spent id, and the next frame is served normally.
        """
        return error_frame(None, error.code, error.detail)

    def accept(self, payload: dict[str, Any]) -> SessionOutcome:
        """Judge one decoded frame: answer it here, or hand it on as a :class:`Call`.

        `payload` is what `framing.read_frames` yielded, so it is always a JSON object; anything else
        is a defect in the caller rather than in the peer, and is refused as such.
        """
        if not isinstance(payload, dict):
            raise TypeError(
                f"a frame payload is a JSON object, not {type(payload).__name__}; framing rejects "
                f"everything else before this layer sees it"
            )

        echo = usable_id(payload)

        # The numbering below is section 4.2's own: step 1 is framing, which `framing.py` already
        # applied before this layer saw a payload at all.
        #
        # Step 2. The version gate comes before the envelope's own shape: a peer speaking another
        #    major version must be told *that*, not handed a critique of an envelope it never
        #    promised to write. A missing `protocol` is a different fault -- there is no version to
        #    be unsupported -- and stays `request-invalid`.
        if "protocol" not in payload:
            return SessionOutcome(
                response=error_frame(
                    echo,
                    REQUEST_INVALID,
                    "a request envelope carries `protocol`; every frame in both directions does",
                ),
                call=None,
            )
        if payload["protocol"] != PROTOCOL_TOKEN:
            return SessionOutcome(
                response=error_frame(
                    echo,
                    PROTOCOL_VERSION_UNSUPPORTED,
                    f"this server speaks {PROTOCOL_TOKEN!r}; an incompatible contract is a new "
                    f"major version, never a reinterpretation of this one",
                ),
                call=None,
            )

        # Step 3. Everything else the committed envelope rejects is `request-invalid` -- including an
        #    unknown top-level key, which is how a response-shaped frame sent by mistake is caught.
        violation = first_violation("protocol-envelope-request", payload)
        if violation is not None:
            return SessionOutcome(response=error_frame(echo, REQUEST_INVALID, violation), call=None)

        # Step 3, continued -- the half of it no JSON Schema can express, and which section 4.2 names
        #     explicitly. The envelope now guarantees a non-empty string `id`, so the only way it
        #     can still be unusable is that it has no UTF-8 encoding -- an unpaired surrogate,
        #     arriving through the legal JSON escape `"\udcff"`. It is refused here, uncorrelated,
        #     because every answer to such a frame would have to echo an id no frame can carry: the
        #     request would be answered by a `UnicodeEncodeError` in the encoder rather than by a
        #     frame. `request-invalid` because the fault is the envelope's -- a frame is UTF-8
        #     (rule 8), so an id that is not is not a correlation identifier this contract can carry.
        if echo is None:
            return SessionOutcome(
                response=error_frame(
                    None,
                    REQUEST_INVALID,
                    "`id` must be a string a frame can carry; this one holds an unpaired surrogate, "
                    "which has no UTF-8 encoding, so no response could echo it",
                ),
                call=None,
            )

        identifier = payload["id"]
        method = payload["method"]
        params = payload.get("params", {})

        # Step 4. Handshake state before the id registry, per section 4.2's precedence: a client that
        #    re-sent its handshake verbatim is told what it did, not that it reused an id.
        if method == SESSION_INITIALIZE:
            if self._initialized:
                return SessionOutcome(
                    response=error_frame(
                        identifier,
                        HANDSHAKE_DUPLICATE,
                        "this session is already initialized; a session is negotiated once",
                    ),
                    call=None,
                )
        elif not self._initialized:
            return SessionOutcome(
                response=error_frame(
                    identifier,
                    HANDSHAKE_REQUIRED,
                    f"send {SESSION_INITIALIZE!r} first; a method call before the handshake has no "
                    f"negotiated contract to be answered under",
                ),
                call=None,
            )

        # Step 5. The id registry. Reached only by a frame that has passed everything above, so a
        #    frame refused above this line never spends an id and its identical retry is served.
        #    Below this line the id *is* spent -- including for the frames the dispatcher goes on to
        #    refuse at steps 6 and 7 as `method-unknown` or `params-invalid`, which are answered
        #    under the id they consumed. Section 4.2 states both halves.
        if identifier in self._spent_ids:
            return SessionOutcome(
                response=error_frame(
                    identifier,
                    ID_DUPLICATE,
                    "this id was already used in this session; an id correlates exactly one "
                    "request with exactly one response",
                ),
                call=None,
            )
        self._spent_ids.add(identifier)

        if method != SESSION_INITIALIZE:
            return SessionOutcome(
                response=None, call=Call(id=identifier, method=method, params=params)
            )

        # Step 7. The handshake's own params, against the handshake's own schema -- the same rule the
        #    dispatcher applies to the other five methods, through the same shared helper. Step 6,
        #    the method itself, has no work here: this layer serves exactly one method by name.
        violation = first_violation("method-session-initialize-params", params)
        if violation is not None:
            return SessionOutcome(
                response=error_frame(identifier, PARAMS_INVALID, violation),
                call=None,
            )

        self._initialized = True
        return SessionOutcome(response=result_frame(identifier, self.handshake_result()), call=None)
